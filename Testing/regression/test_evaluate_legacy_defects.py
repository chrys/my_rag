"""Regression tests for legacy evaluation defects fixed in Sprint Nov2."""

import inspect
from unittest.mock import MagicMock
import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import Http404
from django.test import RequestFactory

from src.apps.evaluate.admin_views import (
    CreateManualEvaluationRunView,
    QaSetupWorkflowView,
    RunEvaluationView,
)
from src.apps.evaluate.eval_services import _get_postgres_chunks
from src.apps.evaluate.models import EvaluationDataset, ManualEvaluationRun
from src.apps.projects.models import Project


@pytest.mark.django_db
class TestLegacyEvaluationDefects:
    def test_run_evaluation_view_raises_http404_instead_of_nameerror(self):
        """Missing project in RunEvaluationView must raise Http404, not NameError."""
        staff = User.objects.create_user(username="eval_staff_404", password="pw", is_staff=True)
        factory = RequestFactory()
        request = factory.post(
            "/rag/admin/evaluate/run/",
            {"project_id": "nonexistent_proj_xyz", "document_id": "doc.pdf"},
        )
        request.user = staff

        view = RunEvaluationView.as_view(model_admin=MagicMock())
        with pytest.raises(Http404):
            view(request)

    def test_get_postgres_chunks_returns_empty_when_no_indexed_documents(self, monkeypatch):
        """Empty INDEXED allowlist must return [] instead of leaking orphaned chunks."""
        project = Project.objects.create(
            project_id="orphan_chunk_proj",
            display_name="Orphan Chunk Proj",
            storage_type="postgres",
        )
        monkeypatch.setattr(
            "django.conf.settings.REMOTE_POSTGRES_CONFIG",
            {"NAME": "db", "USER": "u", "PASSWORD": "p", "HOST": "localhost", "PORT": "5432"},
        )

        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = [True]
        mock_cursor.fetchall.return_value = [
            ("Leaked orphan chunk text", {"file_name": "deleted_or_failed.pdf"}),
        ]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        monkeypatch.setattr("psycopg2.connect", MagicMock(return_value=mock_conn))

        chunks = _get_postgres_chunks(project.project_id)
        assert chunks == []

    def test_qa_setup_accepts_utf8_bom_csv(self):
        """QaSetupWorkflowView must decode Excel UTF-8 BOM CSVs cleanly."""
        staff = User.objects.create_user(username="eval_staff_bom1", password="pw", is_staff=True)
        project = Project.objects.create(
            project_id="bom_qa_proj",
            display_name="BOM QA Proj",
            storage_type="postgres",
        )
        csv_bytes = ("\ufeffQuestion,Answer\nWhat is SLA?,99.9% uptime.").encode("utf-8")
        uploaded = SimpleUploadedFile("excel_bom.csv", csv_bytes, content_type="text/csv")

        factory = RequestFactory()
        request = factory.post(
            f"/rag/dashboard/evaluate/qa-setup/{project.project_id}/",
            {"input_method": "csv", "csv_file": uploaded},
            HTTP_HX_REQUEST="true",
        )
        request.user = staff

        view = QaSetupWorkflowView.as_view(model_admin=MagicMock())
        resp = view(request, project_id=project.project_id)

        assert resp.status_code == 200
        assert EvaluationDataset.objects.filter(project=project, question="What is SLA?").exists()

    def test_manual_eval_accepts_utf8_bom_csv(self):
        """CreateManualEvaluationRunView must decode Excel UTF-8 BOM CSVs cleanly."""
        staff = User.objects.create_user(username="eval_staff_bom2", password="pw", is_staff=True)
        project = Project.objects.create(
            project_id="bom_manual_proj",
            display_name="BOM Manual Proj",
            storage_type="postgres",
        )
        csv_bytes = ("\ufeffquestion\nHow do I cancel?").encode("utf-8")
        uploaded = SimpleUploadedFile("manual_bom.csv", csv_bytes, content_type="text/csv")

        factory = RequestFactory()
        request = factory.post(
            "/rag/admin/evaluate/manual/create/",
            {"project_id": project.project_id, "input_method": "csv", "csv_file": uploaded},
        )
        request.user = staff

        view = CreateManualEvaluationRunView.as_view(model_admin=MagicMock())
        resp = view(request)

        assert resp.status_code == 200
        run = ManualEvaluationRun.objects.filter(project=project).first()
        assert run is not None
        assert run.items.filter(question="How do I cancel?").exists()

    def test_run_evaluation_view_does_not_hold_select_for_update_across_llm_calls(self):
        """RunEvaluationView must not hold a Project select_for_update lock across external calls."""
        source = inspect.getsource(RunEvaluationView.post)
        assert "select_for_update" not in source
