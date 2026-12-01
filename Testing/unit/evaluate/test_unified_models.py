"""TDD tests for the unified Sprint Nov2 Evaluation & Feedback Triage schema."""

import pytest
from django.contrib.auth.models import User
from src.apps.chat.models import ChatFeedback
from src.apps.documents.models import Document
from src.apps.evaluate.models import (
    EvalCase,
    EvalDataset,
    EvalResult,
    EvalRun,
    FeedbackTriage,
    VerifiedCorrection,
)
from src.apps.projects.models import Project


@pytest.mark.django_db
class TestUnifiedEvaluationModels:
    def test_create_dataset_and_cases(self):
        project = Project.objects.create(
            project_id="eval_schema_proj",
            display_name="Eval Schema Proj",
            storage_type="postgres",
        )
        dataset = EvalDataset.objects.create(
            project=project,
            name="Core T&Cs Retrieval",
            dataset_type="RETRIEVAL",
            description="Benchmark retrieval on T&Cs PDF",
        )
        case = EvalCase.objects.create(
            dataset=dataset,
            question="What is the cancellation window?",
            ground_truth="You may cancel within 14 days.",
            expected_document_names=["terms_and_conditions.pdf"],
            expected_behavior="ANSWER",
            source="CSV_UPLOAD",
        )

        assert dataset.cases.count() == 1
        assert case.dataset == dataset
        assert case.expected_behavior == "ANSWER"
        assert case.expected_document_names == ["terms_and_conditions.pdf"]

    def test_eval_run_config_snapshot_and_progress_fields(self):
        project = Project.objects.create(
            project_id="eval_run_proj",
            display_name="Eval Run Proj",
            storage_type="postgres",
        )
        dataset = EvalDataset.objects.create(
            project=project,
            name="Golden QA",
            dataset_type="GOLDEN_QA",
        )
        case = EvalCase.objects.create(
            dataset=dataset,
            question="Is support 24/7?",
            ground_truth="Support is 9am-5pm UTC.",
            expected_behavior="ANSWER",
        )
        run = EvalRun.objects.create(
            project=project,
            dataset=dataset,
            eval_type="GOLDEN_QA",
            status="RUNNING",
            total_cases=10,
            processed_cases=4,
            current_stage="Scoring case 4/10",
            config_snapshot={
                "llm_model": "gemini-2.5-flash-lite",
                "response_mode": "compact",
                "use_hyde": False,
                "decisions_enabled": True,
                "system_prompt_hash": "abc123",
                "top_k": 5,
            },
        )
        result = EvalResult.objects.create(
            run=run,
            case=case,
            generated_answer="Support is available 9am-5pm UTC.",
            retrieved_contexts=[{"source": "faq.md", "text": "Support hours 9am-5pm UTC"}],
            faithfulness=0.95,
            answer_correctness=0.92,
            context_recall=1.0,
            passed=True,
            judge_rationale="Grounded and accurate.",
        )

        assert run.progress_pct == 40
        assert run.results.count() == 1
        assert result.passed is True
        assert run.config_snapshot["top_k"] == 5

    def test_feedback_triage_and_verified_correction_linkage(self):
        reviewer = User.objects.create_user(username="eval_reviewer", password="pw", is_staff=True)
        project = Project.objects.create(
            project_id="triage_schema_proj",
            display_name="Triage Schema Proj",
            storage_type="postgres",
        )
        feedback = ChatFeedback.objects.create(
            project=project,
            message_id="msg-123",
            conversation_id="conv-456",
            value="down",
            query="Can I transfer my license?",
            reply="No.",
        )
        triage = FeedbackTriage.objects.create(
            project=project,
            feedback=feedback,
            triage_status="TRIAGED",
            category="KNOWLEDGE_GAP",
            confidence=0.88,
            rationale="No license transfer chunk retrieved.",
            retrieved_chunks_snapshot=[],
        )
        doc = Document.objects.create(
            project=project,
            document_name="verified_corrections.md",
            state="INDEXED",
        )
        correction = VerifiedCorrection.objects.create(
            project=project,
            triage=triage,
            feedback=feedback,
            document=doc,
            question=feedback.query,
            rag_answer=feedback.reply,
            right_answer="Yes, enterprise licenses are transferable upon written request.",
            approved_by=reviewer,
        )

        assert triage.category == "KNOWLEDGE_GAP"
        assert correction.is_active is True
        assert correction.approved_by == reviewer
        assert feedback.triage_record == triage
