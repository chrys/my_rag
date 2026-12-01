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

    return render(request, "dashboard/partials/monitor_inbox_page.html", context)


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


def _get_accessible_monitor_project(request, store_id: str) -> Project:
    """Resolve Project by project_id and enforce _user_can_access_project (403 on unauthorized)."""
    from django.core.exceptions import PermissionDenied
    from src.apps.projects.views import _user_can_access_project

    project = get_object_or_404(Project, project_id=store_id)
    if not _user_can_access_project(project, request.user):
        raise PermissionDenied("Access denied.")
    return project


@login_required
@require_http_methods(["GET"])
def monitor_integrations_view(request, store_id: str):
    """Render Monitor Tab 1 (Integrations Health) with cached probes and 5s manual refresh cooldown."""
    from src.apps.telemetry.monitor_services import IntegrationHealthService

    project = _get_accessible_monitor_project(request, store_id)
    force = request.GET.get("force") == "1"
    cooldown_warning = ""
    effective_force = False

    if force:
        if IntegrationHealthService.can_force_recheck(request.user.id):
            effective_force = True
        else:
            cooldown_warning = "Please wait 5 seconds between manual health re-checks (cooldown active)."

    pg_health = IntegrationHealthService.check_postgres_health(project, force_refresh=effective_force)
    gemini_health = IntegrationHealthService.check_gemini_health(project, force_refresh=effective_force)

    return render(
        request,
        "dashboard/partials/monitor_integrations.html",
        {
            "current_project": project,
            "pg_health": pg_health,
            "gemini_health": gemini_health,
            "cooldown_warning": cooldown_warning,
        },
    )


def build_monitor_errors_context(request, project: Project) -> dict:
    """Build template context for Monitor Tab 2 (Errors & Daily Thumbs-Down Spike Detector)."""
    from src.apps.telemetry.monitor_services import MonitorErrorService, _parse_date_bounds

    preset = request.GET.get("range", "7d").strip()
    start_str = request.GET.get("start_date", "").strip()
    end_str = request.GET.get("end_date", "").strip()
    error_type = request.GET.get("error_type", "all").strip()
    if error_type not in ("all", "chat", "ingestion"):
        error_type = "all"

    try:
        page = max(1, int(request.GET.get("page", 1)))
    except (TypeError, ValueError):
        page = 1

    start_dt, end_dt = _parse_date_bounds(preset=preset, start_str=start_str, end_str=end_str)
    is_staff = bool(getattr(request.user, "is_staff", False) or getattr(request.user, "is_superuser", False))

    kpis = MonitorErrorService.get_error_kpis(project, start_dt=start_dt, end_dt=end_dt)
    trend = MonitorErrorService.get_daily_thumbs_down_trend(project, days=14)
    feed = MonitorErrorService.get_error_feed(
        project,
        error_type=error_type,
        start_dt=start_dt,
        end_dt=end_dt,
        page=page,
        is_staff=is_staff,
    )
    return {
        "current_project": project,
        "error_kpis": kpis,
        "spike_trend": trend,
        "error_feed": feed,
        "range_preset": preset,
        "start_date": start_str,
        "end_date": end_str,
        "error_type": error_type,
        "is_staff_viewer": is_staff,
    }


@login_required
@require_http_methods(["GET"])
def monitor_errors_view(request, store_id: str):
    """Render Monitor Tab 2 (Per-Project Errors & Thumbs-Down Spike Detector)."""
    project = _get_accessible_monitor_project(request, store_id)
    context = build_monitor_errors_context(request, project)
    return render(request, "dashboard/partials/monitor_errors.html", context)


def build_monitor_queries_context(request, project: Project) -> dict:
    """Build template context for Monitor Tab 3 (Queries Explorer)."""
    from src.apps.telemetry.monitor_services import MonitorQueryService

    preset = request.GET.get("range", "all").strip()
    start_date = request.GET.get("start_date", "").strip()
    end_date = request.GET.get("end_date", "").strip()
    search = request.GET.get("q", "").strip()
    feedback_filter = request.GET.get("feedback", "all").strip()
    status_filter = request.GET.get("status", "all").strip()
    try:
        page = max(1, int(request.GET.get("page", 1)))
    except (TypeError, ValueError):
        page = 1

    queries_page = MonitorQueryService.get_queries_page(
        project=project,
        preset=preset,
        start_str=start_date,
        end_str=end_date,
        search=search,
        feedback_filter=feedback_filter,
        status_filter=status_filter,
        page=page,
        per_page=25,
    )
    return {
        "current_project": project,
        "queries_page": queries_page,
        "range_preset": preset,
        "start_date": start_date,
        "end_date": end_date,
        "search_query": search,
        "feedback_filter": feedback_filter,
        "status_filter": status_filter,
    }


@login_required
@require_http_methods(["GET"])
def monitor_queries_view(request, store_id: str):
    """Render Monitor Tab 3 (Queries Explorer) or table-only partial on HTMX filter swaps."""
    project = _get_accessible_monitor_project(request, store_id)
    context = build_monitor_queries_context(request, project)
    if request.headers.get("HX-Request") and request.GET.get("table_only") == "1":
        return render(request, "dashboard/partials/monitor_queries_table.html", context)
    return render(request, "dashboard/partials/monitor_queries.html", context)


@login_required
@require_http_methods(["GET"])
def monitor_queries_export_csv_view(request, store_id: str):
    """Export filtered Queries Explorer slice as UTF-8 CSV."""
    from src.apps.telemetry.monitor_services import MonitorQueryService

    project = _get_accessible_monitor_project(request, store_id)
    csv_text = MonitorQueryService.export_queries_csv(
        project=project,
        preset=request.GET.get("range", "all").strip(),
        start_str=request.GET.get("start_date", "").strip(),
        end_str=request.GET.get("end_date", "").strip(),
        search=request.GET.get("q", "").strip(),
        feedback_filter=request.GET.get("feedback", "all").strip(),
        status_filter=request.GET.get("status", "all").strip(),
    )
    response = HttpResponse(csv_text, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="queries_{project.project_id}.csv"'
    return response
