"""
Telemetry views for Monitor Dashboard: Inbox triage, KPI cards, Waterfall Inspector,
and Annotation qualitative coding engine.
"""

import json
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_http_methods
from src.apps.projects.models import Project
from src.apps.telemetry.models import AxialTaxonomyTag, RAGTraceLog, TraceAnnotation
from src.apps.telemetry.services import TelemetryQueryService


def _get_project_or_404(request, store_id: str) -> Project:
    if request.user.is_superuser:
        return get_object_or_404(Project, project_id=store_id)
    return get_object_or_404(Project, project_id=store_id, user=request.user)


@login_required
@require_http_methods(["GET"])
def telemetry_inbox_view(request, store_id: str):
    """
    Renders the Monitor Inbox containing KPI summary cards, filter toolbar,
    and filtered trace list. Supports HTMX partial updates for live filtering.
    """
    project = _get_project_or_404(request, store_id)

    anomaly_filter = request.GET.get("anomaly", "")
    status_filter = request.GET.get("status", "")
    search_query = request.GET.get("q", "")
    session_filter = request.GET.get("session_id", "")

    # KPI summary metrics
    kpis = TelemetryQueryService.get_kpi_metrics(project)

    # Filtered traces
    if search_query and request.GET.get("semantic") == "true":
        traces = TelemetryQueryService.semantic_search(project, query_text=search_query, limit=50)
    else:
        traces = TelemetryQueryService.filter_traces(
            project=project,
            anomaly_filter=anomaly_filter,
            status=status_filter,
            search_query=search_query,
            session_id=session_filter,
            limit=50,
        )

    context = {
        "current_project": project,
        "kpis": kpis,
        "traces": traces,
        "anomaly_filter": anomaly_filter,
        "status_filter": status_filter,
        "search_query": search_query,
        "session_filter": session_filter,
    }

    # If HTMX request targeting only the table/inbox content
    if request.headers.get("HX-Request") and request.GET.get("table_only") == "true":
        return render(request, "dashboard/partials/monitor_inbox_table.html", context)

    if request.headers.get("HX-Request"):
        return render(request, "dashboard/partials/monitor_inbox.html", context)

    return render(request, "dashboard/partials/monitor.html", context)


@login_required
@require_http_methods(["GET"])
def telemetry_trace_detail_view(request, store_id: str, trace_id: str):
    """
    Renders the Two-Pane Drilldown View:
    - Left Pane: Waterfall Trace Inspector (timeline & context viewer)
    - Right Pane: Annotation Engine (Open & Axial qualitative coding)
    """
    project = _get_project_or_404(request, store_id)
    trace = get_object_or_404(RAGTraceLog, trace_id=trace_id, project=project)

    # Fetch existing annotation if present
    annotation = trace.annotations.first()

    # Fetch available project & default axial tags
    axial_tags = AxialTaxonomyTag.objects.filter(
        Q(project=project) | Q(is_default=True)
    ).order_by("name")

    # Ensure default axial tags exist if none found
    if not axial_tags.exists():
        AxialTaxonomyTag.seed_default_tags(project=project)
        axial_tags = AxialTaxonomyTag.objects.filter(
            Q(project=project) | Q(is_default=True)
        ).order_by("name")

    context = {
        "current_project": project,
        "trace": trace,
        "spans": trace.spans,
        "retrieved_chunks": trace.retrieved_chunks,
        "annotation": annotation,
        "axial_tags": axial_tags,
    }

    return render(request, "dashboard/partials/monitor_drilldown.html", context)


@login_required
@require_http_methods(["POST"])
def telemetry_annotate_view(request, store_id: str, trace_id: str):
    """
    Creates or updates qualitative evaluation annotation for a trace or specific span.
    """
    project = _get_project_or_404(request, store_id)
    trace = get_object_or_404(RAGTraceLog, trace_id=trace_id, project=project)

    span_id = request.POST.get("span_id", "").strip()
    open_coding_notes = request.POST.get("open_coding_notes", "").strip()
    axial_tags = request.POST.getlist("axial_tags")

    annotation, created = TraceAnnotation.objects.update_or_create(
        trace=trace,
        defaults={
            "span_id": span_id,
            "reviewer": request.user,
            "open_coding_notes": open_coding_notes,
            "axial_tags": axial_tags,
        },
    )

    context = {
        "current_project": project,
        "trace": trace,
        "annotation": annotation,
        "saved_success": True,
    }

    # Fetch updated axial tags list
    context["axial_tags"] = AxialTaxonomyTag.objects.filter(
        Q(project=project) | Q(is_default=True)
    ).order_by("name")

    return render(request, "dashboard/partials/monitor_annotation.html", context)


@login_required
@require_http_methods(["POST"])
def telemetry_create_taxonomy_tag_view(request, store_id: str):
    """
    Dynamically creates a new project-scoped axial failure mode tag from the UI.
    """
    project = _get_project_or_404(request, store_id)

    name = request.POST.get("name", "").strip().lower().replace(" ", "_")
    label = request.POST.get("label", "").strip()
    description = request.POST.get("description", "").strip()

    if not name:
        return HttpResponseBadRequest("Tag name is required")
    if not label:
        label = name.replace("_", " ").title()

    tag, _ = AxialTaxonomyTag.objects.get_or_create(
        project=project,
        name=name,
        defaults={
            "label": label,
            "description": description,
            "is_default": False,
        },
    )

    all_tags = AxialTaxonomyTag.objects.filter(
        Q(project=project) | Q(is_default=True)
    ).order_by("name")

    context = {
        "current_project": project,
        "axial_tags": all_tags,
        "selected_tag": tag.name,
    }
    return render(request, "dashboard/partials/monitor_tag_options.html", context)
