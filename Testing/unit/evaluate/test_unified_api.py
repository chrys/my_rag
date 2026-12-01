"""Unit tests for unified Evaluation & Feedback Triage DRF ViewSets and RBAC."""

from unittest.mock import MagicMock
import pytest
from django.contrib.auth.models import User
from rest_framework.test import APIClient

from src.apps.chat.models import ChatFeedback
from src.apps.evaluate.models import EvalCase, EvalDataset, EvalRun, FeedbackTriage, VerifiedCorrection
from src.apps.projects.models import Project


@pytest.mark.django_db
class TestUnifiedEvaluateAPI:
    def test_non_admin_denied_on_unified_eval_endpoints(self):
        regular = User.objects.create_user(username="api_reg", password="pw")
        client = APIClient()
        client.force_authenticate(user=regular)

        assert client.get("/api/eval-datasets/").status_code == 403
        assert client.get("/api/eval-runs/").status_code == 403
        assert client.get("/api/eval-triage/").status_code == 403
        assert client.get("/api/eval-corrections/").status_code == 403

    def test_admin_crud_eval_datasets_cases_runs_triage_and_corrections(self, monkeypatch):
        admin = User.objects.create_user(username="api_admin", password="pw", is_staff=True)
        project = Project.objects.create(project_id="api_eval_proj", display_name="API Eval", storage_type="postgres", user=admin)

        client = APIClient()
        client.force_authenticate(user=admin)

        ds_res = client.post(
            "/api/eval-datasets/",
            {"project": project.id, "name": "API Retrieval", "dataset_type": "RETRIEVAL"},
            format="json",
        )
        assert ds_res.status_code == 201
        ds_id = ds_res.data["id"]

        case_res = client.post(
            "/api/eval-cases/",
            {"dataset": ds_id, "question": "Find T&Cs", "expected_document_names": ["terms.pdf"]},
            format="json",
        )
        assert case_res.status_code == 201

        monkeypatch.setattr(
            "src.apps.evaluate.unified_services.retrieve_project_chunks",
            lambda proj, q, top_k=5: [{"source": "terms.pdf", "text": "Terms", "chunk_id": "c1", "score": 0.9}],
        )
        run_res = client.post(
            "/api/eval-runs/?sync=true",
            {"project": project.id, "dataset": ds_id, "eval_type": "RETRIEVAL"},
            format="json",
        )
        assert run_res.status_code == 201
        run_id = run_res.data["id"]
        assert EvalRun.objects.get(id=run_id).status == "SUCCESS"

        results_res = client.get(f"/api/eval-results/?run_id={run_id}")
        assert results_res.status_code == 200
        assert len(results_res.data["results"]) == 1 if "results" in results_res.data else len(results_res.data) == 1

        # Triage approve & rollback via DRF
        fb = ChatFeedback.objects.create(project=project, message_id="m-api", value="down", query="SLA?", reply="Unknown")
        triage = FeedbackTriage.objects.create(project=project, feedback=fb, triage_status="TRIAGED", category="KNOWLEDGE_GAP")

        monkeypatch.setattr("src.apps.evaluate.feedback_triage_services._purge_verified_corrections_vectors", MagicMock())
        monkeypatch.setattr("src.apps.evaluate.feedback_triage_services._index_verified_corrections_file", MagicMock(return_value=None))

        app_res = client.post(
            f"/api/eval-triage/{triage.id}/approve/",
            {"right_answer": "99.9% SLA guaranteed."},
            format="json",
        )
        assert app_res.status_code == 201
        corr_id = app_res.data["id"]

        rb_res = client.post(f"/api/eval-corrections/{corr_id}/rollback/")
        assert rb_res.status_code == 200
        assert VerifiedCorrection.objects.get(id=corr_id).is_active is False

        # Bulk export & bulk import via DRF API (CSV + JSON)
        exp_res = client.get(f"/api/eval-corrections/bulk-export/?project_id={project.project_id}")
        assert exp_res.status_code == 200
        assert "text/csv" in exp_res["Content-Type"]
        assert b"triage_id,correction_id,question" in exp_res.content

        from django.core.files.uploadedfile import SimpleUploadedFile

        csv_upload = SimpleUploadedFile(
            "api_bulk.csv",
            "\ufeffquestion,right_answer\nAPI Bulk CSV Q?,API Bulk CSV A.\n".encode("utf-8"),
            content_type="text/csv",
        )
        imp_csv_res = client.post(
            "/api/eval-corrections/bulk-import/",
            {"project_id": project.project_id, "file": csv_upload},
            format="multipart",
        )
        assert imp_csv_res.status_code == 200
        assert imp_csv_res.data["applied"] == 1
        assert VerifiedCorrection.objects.filter(project=project, question="API Bulk CSV Q?").exists()

        imp_json_res = client.post(
            "/api/eval-corrections/bulk-import/",
            {
                "project_id": project.project_id,
                "items": [
                    {"question": "API Bulk JSON Q?", "right_answer": "API Bulk JSON A."},
                    {"question": "Blank Answer Q?", "right_answer": ""},
                ],
            },
            format="json",
        )
        assert imp_json_res.status_code == 200
        assert imp_json_res.data["applied"] == 1
        assert imp_json_res.data["skipped"] == 1
        assert VerifiedCorrection.objects.filter(project=project, question="API Bulk JSON Q?").exists()
