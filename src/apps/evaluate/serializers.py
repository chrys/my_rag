from rest_framework import serializers
from .models import (
    EvalCase,
    EvalDataset,
    EvalResult,
    EvalRun,
    EvaluationDataset,
    EvaluationResultMetrics,
    EvaluationRun,
    FeedbackTriage,
    VerifiedCorrection,
)


class EvaluationDatasetSerializer(serializers.ModelSerializer):
    """Legacy serializer for EvaluationDataset QA items."""

    class Meta:
        model = EvaluationDataset
        fields = [
            "id",
            "project",
            "document",
            "question",
            "ground_truth",
            "source",
            "created_at",
        ]
        read_only_fields = ["created_at"]


class EvaluationRunSerializer(serializers.ModelSerializer):
    """Legacy serializer for EvaluationRun instances."""

    class Meta:
        model = EvaluationRun
        fields = [
            "id",
            "project",
            "started_at",
            "completed_at",
            "status",
            "decisions_enabled",
            "error_message",
        ]
        read_only_fields = ["started_at", "completed_at"]


class EvaluationResultMetricsSerializer(serializers.ModelSerializer):
    """Legacy serializer for EvaluationResultMetrics."""

    class Meta:
        model = EvaluationResultMetrics
        fields = [
            "id",
            "run",
            "dataset_item",
            "context_recall",
            "context_precision",
            "faithfulness",
            "answer_relevancy",
        ]


class EvalDatasetSerializer(serializers.ModelSerializer):
    """Serializer for unified EvalDataset collections."""

    case_count = serializers.IntegerField(source="cases.count", read_only=True)

    class Meta:
        model = EvalDataset
        fields = [
            "id",
            "project",
            "name",
            "dataset_type",
            "description",
            "case_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at", "case_count"]


class EvalCaseSerializer(serializers.ModelSerializer):
    """Serializer for unified EvalCase test items."""

    class Meta:
        model = EvalCase
        fields = [
            "id",
            "dataset",
            "question",
            "ground_truth",
            "expected_document_names",
            "expected_chunk_ids",
            "expected_behavior",
            "source",
            "origin_feedback",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]


class EvalRunSerializer(serializers.ModelSerializer):
    """Serializer for unified EvalRun execution records."""

    progress_pct = serializers.IntegerField(read_only=True)

    class Meta:
        model = EvalRun
        fields = [
            "id",
            "project",
            "dataset",
            "eval_type",
            "status",
            "total_cases",
            "processed_cases",
            "progress_pct",
            "current_stage",
            "error_message",
            "config_snapshot",
            "summary_metrics",
            "triggered_by",
            "started_at",
            "completed_at",
        ]
        read_only_fields = [
            "status",
            "total_cases",
            "processed_cases",
            "progress_pct",
            "current_stage",
            "error_message",
            "summary_metrics",
            "triggered_by",
            "started_at",
            "completed_at",
        ]


class EvalResultSerializer(serializers.ModelSerializer):
    """Serializer for unified EvalResult per-case metrics."""

    class Meta:
        model = EvalResult
        fields = [
            "id",
            "run",
            "case",
            "generated_answer",
            "retrieved_contexts",
            "hit_at_k",
            "recall_at_k",
            "reciprocal_rank",
            "faithfulness",
            "answer_correctness",
            "context_recall",
            "abstained",
            "passed",
            "regressed",
            "judge_rationale",
            "latency_ms",
            "error_message",
            "created_at",
        ]
        read_only_fields = ["created_at"]


class FeedbackTriageSerializer(serializers.ModelSerializer):
    """Serializer for FeedbackTriage queue items."""

    query = serializers.CharField(source="feedback.query", read_only=True)
    reply = serializers.CharField(source="feedback.reply", read_only=True)

    class Meta:
        model = FeedbackTriage
        fields = [
            "id",
            "project",
            "feedback",
            "trace_id",
            "triage_status",
            "category",
            "confidence",
            "rationale",
            "retrieved_chunks_snapshot",
            "decision_spans_snapshot",
            "trace_latency_ms",
            "reviewed_by",
            "reviewed_at",
            "query",
            "reply",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at", "query", "reply"]


class VerifiedCorrectionSerializer(serializers.ModelSerializer):
    """Serializer for VerifiedCorrection records."""

    approved_by_username = serializers.CharField(
        source="approved_by.username",
        read_only=True,
        default=None,
    )

    class Meta:
        model = VerifiedCorrection
        fields = [
            "id",
            "project",
            "triage",
            "feedback",
            "document",
            "regression_case",
            "question",
            "rag_answer",
            "right_answer",
            "approved_by",
            "approved_by_username",
            "is_active",
            "approved_at",
            "rolled_back_at",
        ]
        read_only_fields = [
            "approved_at",
            "rolled_back_at",
            "document",
            "regression_case",
            "approved_by",
            "approved_by_username",
        ]
