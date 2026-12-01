from django.contrib import admin
from .models import (
    EvalCase,
    EvalDataset,
    EvalResult,
    EvalRun,
    EvaluationDataset,
    EvaluationResultMetrics,
    EvaluationRun,
    FeedbackTriage,
    LocalLLMEvaluationRun,
    LocalLLMResultMetric,
    VerifiedCorrection,
)


@admin.register(EvalDataset)
class EvalDatasetAdmin(admin.ModelAdmin):
    list_display = ("name", "project", "dataset_type", "created_at")
    list_filter = ("dataset_type", "project", "created_at")
    search_fields = ("name", "description", "project__display_name")
    readonly_fields = ("created_at", "updated_at")


@admin.register(EvalCase)
class EvalCaseAdmin(admin.ModelAdmin):
    list_display = ("question_preview", "dataset", "expected_behavior", "source", "is_active", "created_at")
    list_filter = ("expected_behavior", "source", "is_active", "dataset__project")
    search_fields = ("question", "ground_truth")
    readonly_fields = ("created_at", "updated_at")

    def question_preview(self, obj):
        return obj.question[:50] + "..." if len(obj.question) > 50 else obj.question
    question_preview.short_description = "Question"


@admin.register(EvalRun)
class EvalRunAdmin(admin.ModelAdmin):
    list_display = ("id", "project", "dataset", "eval_type", "status", "processed_cases", "total_cases", "started_at")
    list_filter = ("eval_type", "status", "project", "started_at")
    search_fields = ("id", "project__display_name", "current_stage")
    readonly_fields = ("started_at", "completed_at")


@admin.register(EvalResult)
class EvalResultAdmin(admin.ModelAdmin):
    list_display = ("run", "case", "passed", "regressed", "faithfulness", "answer_correctness", "hit_at_k", "created_at")
    list_filter = ("passed", "regressed", "run__eval_type", "run__project")
    readonly_fields = ("created_at",)


@admin.register(FeedbackTriage)
class FeedbackTriageAdmin(admin.ModelAdmin):
    list_display = ("project", "category", "triage_status", "confidence", "reviewed_by", "created_at")
    list_filter = ("triage_status", "category", "project", "created_at")
    search_fields = ("feedback__query", "rationale", "trace_id")
    readonly_fields = ("created_at", "updated_at")


@admin.register(VerifiedCorrection)
class VerifiedCorrectionAdmin(admin.ModelAdmin):
    list_display = ("question_preview", "project", "approved_by", "is_active", "approved_at")
    list_filter = ("is_active", "project", "approved_at")
    search_fields = ("question", "right_answer")
    readonly_fields = ("approved_at", "rolled_back_at")

    def question_preview(self, obj):
        return obj.question[:50] + "..." if len(obj.question) > 50 else obj.question
    question_preview.short_description = "Question"


class _ReadOnlyLegacyEvalAdmin(admin.ModelAdmin):
    """Legacy evaluation models retained read-only for historical data safety."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(EvaluationDataset)
class EvaluationDatasetAdmin(_ReadOnlyLegacyEvalAdmin):
    list_display = ("question", "project", "document", "source", "created_at")
    list_filter = ("source", "project", "created_at")
    search_fields = ("question", "ground_truth", "project__display_name")
    readonly_fields = ("created_at",)


@admin.register(EvaluationRun)
class EvaluationRunAdmin(_ReadOnlyLegacyEvalAdmin):
    list_display = ("id", "project", "decisions_enabled", "status", "started_at", "completed_at")
    list_filter = ("status", "decisions_enabled", "project", "started_at")
    search_fields = ("id", "project__display_name")
    readonly_fields = ("started_at",)


@admin.register(EvaluationResultMetrics)
class EvaluationResultMetricsAdmin(_ReadOnlyLegacyEvalAdmin):
    list_display = ("run", "dataset_item", "context_recall", "context_precision", "faithfulness", "answer_relevancy")
    list_filter = ("run__project",)


@admin.register(LocalLLMEvaluationRun)
class LocalLLMEvaluationRunAdmin(_ReadOnlyLegacyEvalAdmin):
    list_display = ("id", "project", "decisions_enabled", "dataset_name", "total_questions", "best_model", "best_overall_score", "status", "started_at")
    list_filter = ("status", "decisions_enabled", "project", "started_at")
    search_fields = ("id", "project__display_name", "best_model")
    readonly_fields = ("started_at", "completed_at")


@admin.register(LocalLLMResultMetric)
class LocalLLMResultMetricAdmin(_ReadOnlyLegacyEvalAdmin):
    list_display = ("model_name", "run", "question_preview", "overall_score", "tokens_per_second", "reply_time", "created_at")
    list_filter = ("model_name", "run__project", "created_at")
    search_fields = ("model_name", "question", "ground_truth", "model_answer")
    readonly_fields = ("created_at",)

    def question_preview(self, obj):
        return obj.question[:40] + "..." if len(obj.question) > 40 else obj.question
    question_preview.short_description = "Question"
