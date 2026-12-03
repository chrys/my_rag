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

    def test_project_owner_full_access_and_isolation_on_eval_corrections(self, monkeypatch):
        """Project owners can list active corrections, submit direct corrections, and rollback on their own projects."""
        owner_a = User.objects.create_user(username="corr_owner_a", password="pw")
        owner_b = User.objects.create_user(username="corr_owner_b", password="pw")

        proj_a = Project.objects.create(project_id="pg_corr_a", display_name="Corr A", storage_type="postgres", user=owner_a)
        proj_b = Project.objects.create(project_id="pg_corr_b", display_name="Corr B", storage_type="postgres", user=owner_b)
        proj_unassigned = Project.objects.create(project_id="pg_corr_unassigned", display_name="Unassigned", storage_type="postgres", user=None)

        corr_a_active = VerifiedCorrection.objects.create(
            project=proj_a,
            question="Active A?",
            rag_answer="Old A",
            right_answer="Right A",
            is_active=True,
        )
        corr_a_inactive = VerifiedCorrection.objects.create(
            project=proj_a,
            question="Rolled back A?",
            rag_answer="Old A2",
            right_answer="Right A2",
            is_active=False,
        )
        corr_b = VerifiedCorrection.objects.create(
            project=proj_b,
            question="Secret B?",
            rag_answer="Old B",
            right_answer="Right B",
            is_active=True,
        )

        client = APIClient()
        assert client.get("/api/eval-corrections/").status_code == 403

        client.force_authenticate(user=owner_a)

        # List scoped strictly to owner_a
        list_res = client.get("/api/eval-corrections/")
        assert list_res.status_code == 200
        assert {row["id"] for row in list_res.data["results"]} == {str(corr_a_active.id), str(corr_a_inactive.id)}

        # Optional is_active=true filter returns only active corrections
        active_res = client.get(f"/api/eval-corrections/?project_id={proj_a.project_id}&is_active=true")
        assert active_res.status_code == 200
        assert [row["id"] for row in active_res.data["results"]] == [str(corr_a_active.id)]

        # Cross-tenant list/detail/create/rollback blocked
        cross_list = client.get(f"/api/eval-corrections/?project_id={proj_b.project_id}")
        assert cross_list.status_code == 200
        assert cross_list.data["results"] == []
        assert client.get(f"/api/eval-corrections/{corr_b.id}/").status_code in (403, 404)
        assert client.post(f"/api/eval-corrections/{corr_b.id}/rollback/").status_code in (403, 404)
        assert client.post(
            "/api/eval-corrections/",
            {"project": proj_b.project_id, "question": "Hijack?", "right_answer": "No"},
            format="json",
        ).status_code == 403
        assert client.post(
            "/api/eval-corrections/",
            {"project": proj_unassigned.project_id, "question": "Unassigned?", "right_answer": "No"},
            format="json",
        ).status_code == 403

        # Direct correction creation & rollback on owned project
        monkeypatch.setattr("src.apps.evaluate.feedback_triage_services._purge_verified_corrections_vectors", MagicMock())
        monkeypatch.setattr("src.apps.evaluate.feedback_triage_services._index_verified_corrections_file", MagicMock(return_value=None))

        create_res = client.post(
            "/api/eval-corrections/",
            {
                "project": proj_a.project_id,
                "question": "What is Happy Payments?",
                "rag_answer": "Wrong draft",
                "right_answer": "Authoritative Happy Payments answer.",
            },
            format="json",
        )
        assert create_res.status_code == 201
        created_id = create_res.data["id"]
        assert create_res.data["is_active"] is True
        assert create_res.data["approved_by_username"] == "corr_owner_a"

        rb_res = client.post(f"/api/eval-corrections/{created_id}/rollback/")
        assert rb_res.status_code == 200
        assert rb_res.data["is_active"] is False
        assert VerifiedCorrection.objects.get(id=created_id).is_active is False

    def test_project_owner_full_access_and_isolation_on_eval_triage(self, monkeypatch):
        """Project owners can GET, approve, and dismiss their own triage items, and are isolated from other projects."""
        owner_a = User.objects.create_user(username="triage_owner_a", password="pw")
        owner_b = User.objects.create_user(username="triage_owner_b", password="pw")

        proj_a = Project.objects.create(project_id="pg_triage_a", display_name="Proj A", storage_type="postgres", user=owner_a)
        proj_b = Project.objects.create(project_id="pg_triage_b", display_name="Proj B", storage_type="postgres", user=owner_b)

        fb_a1 = ChatFeedback.objects.create(project=proj_a, message_id="ma1", value="down", query="Q A1?", reply="R A1")
        fb_a2 = ChatFeedback.objects.create(project=proj_a, message_id="ma2", value="down", query="Q A2?", reply="R A2")
        fb_b1 = ChatFeedback.objects.create(project=proj_b, message_id="mb1", value="down", query="Q B1?", reply="R B1")

        triage_a1 = FeedbackTriage.objects.create(project=proj_a, feedback=fb_a1, triage_status="TRIAGED", category="KNOWLEDGE_GAP")
        triage_a2 = FeedbackTriage.objects.create(project=proj_a, feedback=fb_a2, triage_status="TRIAGED", category="FALSE_ALARM")
        triage_b1 = FeedbackTriage.objects.create(project=proj_b, feedback=fb_b1, triage_status="TRIAGED", category="RETRIEVAL_MISS")

        client = APIClient()
        # Unauthenticated rejected
        assert client.get("/api/eval-triage/").status_code == 403

        client.force_authenticate(user=owner_a)

        # GET lists only owner A's items (even when requesting project_id=proj_b)
        list_res = client.get("/api/eval-triage/")
        assert list_res.status_code == 200
        returned_ids = {row["id"] for row in list_res.data["results"]}
        assert returned_ids == {str(triage_a1.id), str(triage_a2.id)}

        cross_list_res = client.get(f"/api/eval-triage/?project_id={proj_b.project_id}")
        assert cross_list_res.status_code == 200
        assert cross_list_res.data["results"] == []

        fb_b2 = ChatFeedback.objects.create(project=proj_b, message_id="mb2", value="down", query="Q B2?", reply="R B2")

        # Cross-tenant detail, approve, dismiss, and create on proj_b are blocked
        assert client.get(f"/api/eval-triage/{triage_b1.id}/").status_code in (403, 404)
        assert client.post(f"/api/eval-triage/{triage_b1.id}/approve/", {"right_answer": "Hijack"}, format="json").status_code in (403, 404)
        assert client.post(f"/api/eval-triage/{triage_b1.id}/dismiss/").status_code in (403, 404)
        assert client.post("/api/eval-triage/", {"project": proj_b.id, "feedback": fb_b2.id}, format="json").status_code == 403

        # Owner A can approve & dismiss their own triage items
        monkeypatch.setattr("src.apps.evaluate.feedback_triage_services._purge_verified_corrections_vectors", MagicMock())
        monkeypatch.setattr("src.apps.evaluate.feedback_triage_services._index_verified_corrections_file", MagicMock(return_value=None))

        approve_res = client.post(
            f"/api/eval-triage/{triage_a1.id}/approve/",
            {"right_answer": "Verified A1 answer."},
            format="json",
        )
        assert approve_res.status_code == 201
        assert approve_res.data["right_answer"] == "Verified A1 answer."
        triage_a1.refresh_from_db()
        assert triage_a1.triage_status == "APPROVED"

        dismiss_res = client.post(f"/api/eval-triage/{triage_a2.id}/dismiss/")
        assert dismiss_res.status_code == 200
        triage_a2.refresh_from_db()
        assert triage_a2.triage_status == "DISMISSED"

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
