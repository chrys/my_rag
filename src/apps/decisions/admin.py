"""Django Admin registration for ProjectDecisionConfig."""

from django.contrib import admin

from src.apps.decisions.models import ProjectDecisionConfig
from src.apps.my_rag_project.admin import custom_admin_site


@admin.action(description="Enable Gemini Decisions API (master switch ON)")
def enable_decisions_api(modeladmin, request, queryset):
    """Bulk enable the master Gemini Decisions API switch for selected projects."""
    updated = queryset.update(is_enabled=True)
    modeladmin.message_user(request, f"Enabled Gemini Decisions API for {updated} project(s).")


@admin.action(description="Disable Gemini Decisions API (master switch OFF)")
def disable_decisions_api(modeladmin, request, queryset):
    """Bulk disable the master Gemini Decisions API switch for selected projects."""
    updated = queryset.update(is_enabled=False)
    modeladmin.message_user(request, f"Disabled Gemini Decisions API for {updated} project(s).")


@admin.register(ProjectDecisionConfig)
class ProjectDecisionConfigAdmin(admin.ModelAdmin):
    """Admin interface for inspecting and toggling per-project Decisions API settings."""

    list_display = (
        "project",
        "is_enabled",
        "enable_batch_metadata_tagging",
        "enable_chunk_quality_filter",
        "enable_pre_retrieval_filters",
        "enable_ambiguity_check",
        "enable_crag_gate",
        "enable_groundedness_check",
        "enable_injection_shield",
        "chunk_quality_threshold",
        "updated_at",
    )
    list_editable = (
        "is_enabled",
        "enable_batch_metadata_tagging",
        "enable_chunk_quality_filter",
        "enable_pre_retrieval_filters",
        "enable_ambiguity_check",
        "enable_crag_gate",
        "enable_groundedness_check",
        "enable_injection_shield",
    )
    list_filter = (
        "is_enabled",
        "enable_batch_metadata_tagging",
        "enable_chunk_quality_filter",
        "enable_pre_retrieval_filters",
        "enable_ambiguity_check",
        "enable_crag_gate",
        "enable_groundedness_check",
        "enable_injection_shield",
    )
    actions = (enable_decisions_api, disable_decisions_api)
    search_fields = ("project__display_name", "project__project_id")
    readonly_fields = ("created_at", "updated_at")
    fieldsets = (
        (
            "Master Toggle",
            {
                "fields": ("project", "is_enabled"),
            },
        ),
        (
            "Ingestion Gates (2.1 & 2.2)",
            {
                "fields": (
                    "enable_batch_metadata_tagging",
                    "enable_chunk_quality_filter",
                    "chunk_quality_threshold",
                ),
            },
        ),
        (
            "Pre-Retrieval Gates (2.3, 2.4 & 2.7)",
            {
                "fields": (
                    "enable_pre_retrieval_filters",
                    "metadata_filter_confidence",
                    "enable_ambiguity_check",
                    "ambiguity_threshold",
                    "enable_injection_shield",
                    "injection_threshold",
                ),
            },
        ),
        (
            "Post-Retrieval & Groundedness (2.5 & 2.6)",
            {
                "fields": (
                    "enable_crag_gate",
                    "crag_sufficiency_threshold",
                    "enable_crag_web_fallback",
                    "enable_groundedness_check",
                    "groundedness_threshold",
                    "citation_accuracy_threshold",
                ),
            },
        ),
        (
            "Taxonomy Enum Choices",
            {
                "fields": (
                    "document_category_choices",
                    "target_audience_choices",
                    "sensitivity_level_choices",
                    "applicable_jurisdiction_choices",
                ),
            },
        ),
        (
            "Timestamps",
            {
                "fields": ("created_at", "updated_at"),
            },
        ),
    )

    def enable_decisions_api(self, request, queryset):
        return enable_decisions_api(self, request, queryset)

    def disable_decisions_api(self, request, queryset):
        return disable_decisions_api(self, request, queryset)


if ProjectDecisionConfig not in custom_admin_site._registry:
    custom_admin_site.register(ProjectDecisionConfig, ProjectDecisionConfigAdmin)
