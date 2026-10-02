from django.contrib import admin
from src.apps.telemetry.models import RAGTraceLog, TraceAnnotation, AxialTaxonomyTag


@admin.register(RAGTraceLog)
class RAGTraceLogAdmin(admin.ModelAdmin):
    list_display = ("trace_id", "project", "session_id", "status", "turn_count", "latency_ms", "created_at")
    list_filter = ("status", "project")
    search_fields = ("trace_id", "session_id", "user_query")
    readonly_fields = ("id", "created_at")


@admin.register(TraceAnnotation)
class TraceAnnotationAdmin(admin.ModelAdmin):
    list_display = ("trace", "span_id", "reviewer", "created_at")
    list_filter = ("reviewer",)
    search_fields = ("trace__trace_id", "open_coding_notes")
    readonly_fields = ("id", "created_at", "updated_at")


@admin.register(AxialTaxonomyTag)
class AxialTaxonomyTagAdmin(admin.ModelAdmin):
    list_display = ("name", "label", "project", "is_default", "created_at")
    list_filter = ("is_default", "project")
    search_fields = ("name", "label", "description")
    readonly_fields = ("id", "created_at")
