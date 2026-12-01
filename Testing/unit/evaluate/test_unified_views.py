"""Unit tests for unified Evaluation HTMX views, dataset CSV upload, paraphrasing, diffing, and HITL triage."""

from unittest.mock import MagicMock
import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile

from src.apps.chat.models import ChatFeedback
from src.apps.decisions.client import DecisionAnswer, DecisionResult
from src.apps.evaluate.models import EvalCase, EvalDataset, EvalResult, EvalRun, FeedbackTriage, VerifiedCorrection
from src.apps.projects.models import Project


@pytest.mark.django_db
class TestUnifiedEvaluateViews:
    def test_evaluate_tab_and_subtabs_enforce_ownership(self, client):
        owner = User.objects.create_user(username="ev_owner", password="pw")
        other = User.objects.create_user(username="ev_other", password="pw")
        project = Project.objects.create(project_id="ev_view_proj", display_name="EV View", storage_type="postgres", user=owner)

        client.login(username="ev_other", password="pw")
        denied = client.get(f"/rag/projects/{project.project_id}/evaluate-tab/")
        assert denied.status_code == 403

        client.login(username="ev_owner", password="pw")
        ok = client.get(f"/rag/projects/{project.project_id}/evaluate-tab/")
        assert ok.status_code == 200
        assert b"Continuous Improvement" in ok.content

        triage_tab = client.get(f"/rag/evaluate/workspace/{project.project_id}/?subtab=triage&partial=subtab")
        assert triage_tab.status_code == 200
        assert b"Thumbs-Down Triage Queue" in triage_tab.content

        triage_full = client.get(f"/rag/evaluate/workspace/{project.project_id}/?subtab=triage")
        assert triage_full.status_code == 200
        html = triage_full.content.decode("utf-8")
        assert 'hx-target="#evaluate-section"' in html
        triage_btn_chunk = html.split("Triage Queue")[0].rsplit("<button", 1)[1]
        runs_btn_chunk = html.split("Runs &amp; Scorecards")[0].rsplit("<button", 1)[1]
        assert 'class="primary"' in triage_btn_chunk
        assert 'class="outline secondary"' in runs_btn_chunk

    def test_create_dataset_import_bom_csv_add_case_paraphrase_and_trigger_run(self, client, monkeypatch):
        owner = User.objects.create_user(username="ev_owner2", password="pw")
        client.login(username="ev_owner2", password="pw")
        project = Project.objects.create(project_id="ev_ds_proj", display_name="EV DS", storage_type="postgres", user=owner)

        create_resp = client.post(
            f"/rag/evaluate/datasets/{project.project_id}/create/",
            {"name": "Client FAQ", "dataset_type": "GOLDEN_QA", "description": "Onboarding"},
        )
        assert create_resp.status_code == 200
        ds = EvalDataset.objects.get(project=project, name="Client FAQ")

        bom_csv = SimpleUploadedFile(
            "faq.csv",
            "\ufeffQuestion,Answer\nWhat is SLA?,99.9% uptime.".encode("utf-8"),
            content_type="text/csv",
        )
        imp_resp = client.post(f"/rag/evaluate/datasets/{ds.id}/import-csv/", {"csv_file": bom_csv})
        assert imp_resp.status_code == 200
        assert ds.cases.filter(question="What is SLA?", source="CSV_UPLOAD").exists()

        add_resp = client.post(
            f"/rag/evaluate/datasets/{ds.id}/add-case/",
            {"question": "Can I export?", "ground_truth": "Yes, CSV.", "expected_behavior": "ANSWER"},
        )
        assert add_resp.status_code == 200
        assert ds.cases.filter(question="Can I export?", source="MANUAL").exists()
        assert b"Can I export?" in add_resp.content
        assert b"Download Sample CSV" in add_resp.content

        sample_resp = client.get(f"/rag/evaluate/datasets/{ds.id}/sample-csv/")
        assert sample_resp.status_code == 200
        assert "text/csv" in sample_resp["Content-Type"]
        from src.apps.evaluate.unified_services import parse_eval_csv
        parsed_sample = parse_eval_csv(sample_resp.content)
        assert len(parsed_sample) >= 1

        case_to_del = ds.cases.get(question="Can I export?")
        del_resp = client.post(f"/rag/evaluate/cases/{case_to_del.id}/delete/")
        assert del_resp.status_code == 200
        assert not ds.cases.filter(id=case_to_del.id).exists()

        monkeypatch.setattr(
            "src.apps.evaluate.unified_services.generate_llm_response",
            lambda **kwargs: f"Paraphrased: {kwargs.get('prompt', '')[-15:]}",
        )
        para_resp = client.post(f"/rag/evaluate/datasets/{ds.id}/paraphrase/")
        assert para_resp.status_code == 200
        assert ds.cases.filter(source="FAQ_PARAPHRASED").exists()

        run_resp = client.post(f"/rag/evaluate/datasets/{ds.id}/run/", {"top_k": "5"})
        assert run_resp.status_code == 200
        run = EvalRun.objects.get(project=project, dataset=ds)
        assert run.config_snapshot["top_k"] == 5

        ret_ds = EvalDataset.objects.create(project=project, name="Core Retrieval", dataset_type="RETRIEVAL")
        bad_ret_add = client.post(
            f"/rag/evaluate/datasets/{ret_ds.id}/add-case/",
            {"question": "Where are POS docs?", "ground_truth": "", "expected_behavior": "ANSWER"},
        )
        assert bad_ret_add.status_code == 400
        assert b"Expected documents are required" in bad_ret_add.content

        ok_ret_add = client.post(
            f"/rag/evaluate/datasets/{ret_ds.id}/add-case/",
            {
                "question": "Where are POS docs?",
                "ground_truth": "",
                "expected_document_names": "article/pos.md, article/faq.md",
                "expected_behavior": "ANSWER",
            },
        )
        assert ok_ret_add.status_code == 200
        ret_case = ret_ds.cases.get(question="Where are POS docs?")
        assert ret_case.expected_document_names == ["article/pos.md", "article/faq.md"]

    def test_run_status_detail_diff_and_csv_export_views(self, client):
        owner = User.objects.create_user(username="ev_owner3", password="pw")
        client.login(username="ev_owner3", password="pw")
        project = Project.objects.create(project_id="ev_run_v_proj", display_name="EV Run", storage_type="postgres", user=owner)
        ds = EvalDataset.objects.create(project=project, name="Reg", dataset_type="REGRESSION")
        c1 = EvalCase.objects.create(dataset=ds, question="Q1", ground_truth="A1")

        r1 = EvalRun.objects.create(project=project, dataset=ds, eval_type="REGRESSION", status="SUCCESS", total_cases=1, processed_cases=1)
        EvalResult.objects.create(run=r1, case=c1, generated_answer="A1", passed=True)
        r2 = EvalRun.objects.create(project=project, dataset=ds, eval_type="REGRESSION", status="SUCCESS", total_cases=1, processed_cases=1)
        EvalResult.objects.create(run=r2, case=c1, generated_answer="Wrong", passed=False, regressed=True)

        status_resp = client.get(f"/rag/evaluate/runs/{r2.id}/status/")
        assert status_resp.status_code == 200
        assert b"REGRESSED" in status_resp.content

        diff_resp = client.get(f"/rag/evaluate/runs/{project.project_id}/diff/?baseline_id={r1.id}&candidate_id={r2.id}")
        assert diff_resp.status_code == 200
        assert b"REGRESSED" in diff_resp.content

        csv_resp = client.get(f"/rag/evaluate/runs/{r2.id}/export-csv/")
        assert csv_resp.status_code == 200
        assert "text/csv" in csv_resp["Content-Type"]
        assert b"Q1" in csv_resp.content

    def test_triage_approve_dismiss_retry_manual_and_rollback_views(self, client, monkeypatch):
        owner = User.objects.create_user(username="ev_owner4", password="pw")
        client.login(username="ev_owner4", password="pw")
        project = Project.objects.create(project_id="ev_tri_proj", display_name="EV Tri", storage_type="postgres", user=owner)
        fb1 = ChatFeedback.objects.create(project=project, message_id="m1", value="down", query="Q1?", reply="Bad")
        t1 = FeedbackTriage.objects.create(project=project, feedback=fb1, triage_status="TRIAGE_FAILED")
        fb2 = ChatFeedback.objects.create(project=project, message_id="m2", value="down", query="Q2?", reply="Okay")
        t2 = FeedbackTriage.objects.create(project=project, feedback=fb2, triage_status="TRIAGED", category="FALSE_ALARM")

        monkeypatch.setattr(
            "src.apps.evaluate.feedback_triage_services.DecisionsAPIClient.create_decision",
            lambda self, input_data, questions: DecisionResult(
                answers={"root_cause": DecisionAnswer(type="choice", confidence=0.9, choice="KNOWLEDGE_GAP")}
            ),
        )
        retry_resp = client.post(f"/rag/evaluate/triage/{t1.id}/retry/")
        assert retry_resp.status_code == 200
        t1.refresh_from_db()
        assert t1.triage_status == "TRIAGED"
        assert t1.category == "KNOWLEDGE_GAP"

        monkeypatch.setattr("src.apps.evaluate.feedback_triage_services._purge_verified_corrections_vectors", MagicMock())
        monkeypatch.setattr("src.apps.evaluate.feedback_triage_services._index_verified_corrections_file", MagicMock(return_value=None))

        app_resp = client.post(f"/rag/evaluate/triage/{t1.id}/approve/", {"right_answer": "Verified A1."})
        assert app_resp.status_code == 200
        corr = VerifiedCorrection.objects.get(project=project, triage=t1)
        assert corr.is_active is True

        dis_resp = client.post(f"/rag/evaluate/triage/{t2.id}/dismiss/")
        assert dis_resp.status_code == 200
        t2.refresh_from_db()
        assert t2.triage_status == "DISMISSED"

        man_resp = client.post(
            f"/rag/evaluate/corrections/{project.project_id}/manual/",
            {"question": "Manual Q?", "rag_answer": "Old", "right_answer": "Manual A."},
        )
        assert man_resp.status_code == 200
        assert VerifiedCorrection.objects.filter(project=project, question="Manual Q?", is_active=True).exists()

        exp_resp = client.post(
            f"/rag/evaluate/triage/{project.project_id}/export-csv/",
            {"triage_ids": str(t1.id), "correction_ids": str(corr.id)},
        )
        assert exp_resp.status_code == 200
        assert "text/csv" in exp_resp["Content-Type"]
        assert b"Q1?" in exp_resp.content

        bulk_csv = SimpleUploadedFile(
            "edited.csv",
            (
                "\ufefftriage_id,correction_id,question,current_rag_answer,right_answer\n"
                f",{corr.id},Q1?,Bad,Bulk Updated A1.\n"
                ",,Bulk Added Q?,,Bulk Added A.\n"
            ).encode("utf-8"),
            content_type="text/csv",
        )
        imp_resp = client.post(
            f"/rag/evaluate/triage/{project.project_id}/bulk-import/",
            {"csv_file": bulk_csv},
        )
        assert imp_resp.status_code == 200
        assert b"Bulk import complete" in imp_resp.content
        corr.refresh_from_db()
        assert corr.right_answer == "Bulk Updated A1."
        assert VerifiedCorrection.objects.filter(project=project, question="Bulk Added Q?").exists()

        rb_resp = client.post(f"/rag/evaluate/corrections/{corr.id}/rollback/")
        assert rb_resp.status_code == 200
        corr.refresh_from_db()
        assert corr.is_active is False
