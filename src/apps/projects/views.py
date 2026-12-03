"""
Project views for managing file search stores and projects
"""

import math
from typing import Any

from django.shortcuts import render, redirect
from django.http import HttpResponse
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth.decorators import login_required
from django.db import models

# Add src to path to import Flask modules (temporarily)
from src.local_project_storage import get_local_project_storage
from src.optional_dependencies import LazyModuleProxy

from .models import Project
from .db_utils import test_postgres_connection



gfs = LazyModuleProxy(
    "src.google_file_search",
    "Google File Search dependencies are not installed in this environment.",
)


def _user_can_access_project(project, user):
    """Return whether the current user can access the given project."""
    if not project or project.user_id is None:
        return True

    if bool(getattr(user, 'is_authenticated', False)):
        if getattr(user, 'is_superuser', False) or getattr(user, 'is_staff', False):
            return True
        return user.id == project.user_id

    return False


def get_combined_stores(request=None):
    """Get list of projects for the current user from Django database"""
    if request and getattr(request.user, 'is_authenticated', False):
        if getattr(request.user, 'is_superuser', False) or getattr(request.user, 'is_staff', False):
            projects = Project.objects.all().order_by('-created_at')
        else:
            projects = Project.objects.filter(
                models.Q(user=request.user) | models.Q(user__isnull=True)
            ).order_by('-created_at')
    else:
        # Show projects without an owner for unauthenticated users (legacy behavior)
        projects = Project.objects.filter(user__isnull=True).order_by('-created_at')
    
    # Convert to store-like objects for template compatibility
    stores = [
        type('Store', (), {
            'name': project.project_id,  # Use project_id consistently for both types
            'display_name': project.display_name,
            'create_time': project.created_at,
            'storage_type': project.storage_type
        })()
        for project in projects
    ]
    
    return stores


@login_required
@require_http_methods(["GET"])
def list_projects(request):
    """List all projects/stores"""
    stores = get_combined_stores(request)
    list_type = request.GET.get('type', 'admin')
    
    if list_type == 'chat':
        return render(request, 'partials/chat_project_list.html', {'stores': stores})
    elif list_type == 'evaluate':
        return render(request, 'partials/evaluate_project_list.html', {'stores': stores})
    
    return render(request, 'partials/project_list.html', {'stores': stores})


def _create_postgres_project_from_post(request, display_name: str, user) -> Project:
    """Create a storage_type='postgres' Project from create_project POST parameters."""
    from datetime import datetime
    import time
    from src.apps.projects.hybrid_services import sync_project_hybrid_schema

    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    microseconds = int(time.time() * 1000000) % 1000000
    safe_name = display_name.lower().replace(' ', '_')[:30]
    project_id = f"postgres_{timestamp}_{microseconds}_{safe_name}"
    llm_model = request.POST.get('llm_model', '').strip() or 'gemini/gemini-3.5-flash-lite'
    response_mode = request.POST.get('response_mode', 'compact').strip() or 'compact'
    if response_mode not in ('compact', 'refine', 'tree_summarize'):
        response_mode = 'compact'
    use_hyde = request.POST.get('use_hyde') in ('on', 'true', True)
    enable_hybrid_search = request.POST.get('enable_hybrid_search') in ('on', 'true', True)
    enable_reranking = request.POST.get('enable_reranking') in ('on', 'true', True)
    project = Project.objects.create(
        project_id=project_id,
        display_name=display_name,
        storage_type='postgres',
        llm_model=llm_model,
        response_mode=response_mode,
        use_hyde=use_hyde,
        enable_hybrid_search=enable_hybrid_search,
        enable_reranking=enable_reranking,
        user=user,
    )
    if project.enable_hybrid_search:
        sync_project_hybrid_schema(project)
    return project


@require_http_methods(["POST"])
@csrf_exempt
def create_project(request):
    """Create a new project"""
    storage = get_local_project_storage()
    
    display_name = request.POST.get('display_name')
    storage_type = request.POST.get('storage_type', 'google')
    user = request.user if request.user.is_authenticated else None
    
    if display_name:
        if storage_type == 'local':
            error_html = (
                '<div id="project-error-container" hx-swap-oob="true" '
                'class="mb-4 p-3 bg-red-50 text-red-700 rounded-md border border-red-200 text-sm">'
                '<strong>Error:</strong> This functionality has not been implemented yet.'
                '</div>'
            )
            return HttpResponse(error_html)
        elif storage_type == 'google':
            from src.apps.chat.model_discovery import is_valid_gfs_model
            llm_model = request.POST.get('llm_model', 'gemini-3.5-flash-lite').strip()
            if not is_valid_gfs_model(llm_model):
                llm_model = 'gemini-3.5-flash-lite'

            try:
                external_store_id = gfs.create_file_search_store(display_name=display_name)
            except Exception as e:
                error_html = (
                    f'<div id="project-error-container" hx-swap-oob="true" '
                    f'class="mb-4 p-3 bg-red-50 text-red-700 rounded-md border border-red-200 text-sm">'
                    f'<strong>Google File Search Provisioning Failed:</strong> {str(e)}'
                    f'</div>'
                )
                return HttpResponse(error_html)

            from datetime import datetime
            import time
            import uuid
            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            microseconds = int(time.time() * 1000000) % 1000000
            safe_name = display_name.lower().replace(' ', '_')[:30]
            rand_suffix = uuid.uuid4().hex[:6]
            project_id = f"google_{timestamp}_{microseconds}_{safe_name}_{rand_suffix}"
            project = Project.objects.create(
                project_id=project_id,
                display_name=display_name,
                storage_type='google',
                external_store_id=external_store_id,
                llm_model=llm_model,
                user=user
            )
        elif storage_type == 'postgres':
            success, error_message = test_postgres_connection()
            if not success:
                error_html = (
                    f'<div id="project-error-container" hx-swap-oob="true" '
                    f'class="mb-4 p-3 bg-red-50 text-red-700 rounded-md border border-red-200 text-sm">'
                    f'<strong>Connection failed:</strong> {error_message}'
                    f'</div>'
                )
                return HttpResponse(error_html)

            project = _create_postgres_project_from_post(request, display_name, user)
        elif storage_type == 'website':
            success, error_message = test_postgres_connection()
            if not success:
                error_html = (
                    f'<div id="project-error-container" hx-swap-oob="true" '
                    f'class="mb-4 p-3 bg-red-50 text-red-700 rounded-md border border-red-200 text-sm">'
                    f'<strong>Connection failed:</strong> {error_message}'
                    f'</div>'
                )
                return HttpResponse(error_html)

            web_root_url = request.POST.get('web_root_url', '').strip()
            if not web_root_url:
                error_html = (
                    '<div id="project-error-container" hx-swap-oob="true" '
                    'class="mb-4 p-3 bg-red-50 text-red-700 rounded-md border border-red-200 text-sm">'
                    '<strong>Error:</strong> Website entrypoint URL is required for Website Projects.'
                    '</div>'
                )
                return HttpResponse(error_html)

            import urllib.parse
            parsed = urllib.parse.urlparse(web_root_url)
            if parsed.scheme.lower() not in ('http', 'https') or not parsed.netloc:
                error_html = (
                    '<div id="project-error-container" hx-swap-oob="true" '
                    'class="mb-4 p-3 bg-red-50 text-red-700 rounded-md border border-red-200 text-sm">'
                    '<strong>Error:</strong> Please provide a valid HTTP or HTTPS website URL.'
                    '</div>'
                )
                return HttpResponse(error_html)

            try:
                web_max_pages = int(request.POST.get('web_max_pages', 100))
            except (ValueError, TypeError):
                web_max_pages = 100
            web_max_pages = min(max(web_max_pages, 1), 500)

            subpath_raw = request.POST.get('web_subpath_only')
            web_subpath_only = subpath_raw in ('on', 'true', True)

            project = _create_postgres_project_from_post(request, display_name, user)

            from src.apps.documents.models import WebSource
            web_source = WebSource.objects.create(
                project=project,
                root_url=web_root_url,
                allowed_domain=parsed.netloc.lower(),
                subpath_only=web_subpath_only,
                max_pages=web_max_pages,
                sync_status="DISCOVERING",
            )

            # Detached asynchronous crawl thread
            import threading
            from src.apps.documents.web_crawler_services import run_web_lifecycle

            def _background_crawl_and_index(ws_id):
                try:
                    from django.db import connection
                    connection.close()
                    ws = WebSource.objects.get(id=ws_id)
                    run_web_lifecycle(ws, mode="full")
                except Exception as exc:
                    import logging
                    logging.getLogger(__name__).error(f"Background web crawl failed for WebSource {ws_id}: {exc}")

            crawl_thread = threading.Thread(
                target=_background_crawl_and_index,
                args=(web_source.id,),
                daemon=True,
            )
            crawl_thread.start()

    if 'project' in locals() and project:
        if hasattr(request, 'session'):
            request.session["active_project_id"] = project.project_id

    stores = get_combined_stores(request)
    response_content = (
        '<div id="project-error-container" hx-swap-oob="true"></div>\n'
        + render(request, "partials/project_list.html", {"stores": stores}).content.decode("utf-8")
    )
    response = HttpResponse(response_content)
    response["HX-Trigger"] = "projectCreated"
    if 'project' in locals() and project:
        response["X-Project-Id"] = project.project_id
    return response



def _perform_project_deletion(project: Project) -> None:
    """Clean up external/vector artifacts for a project and cascade-delete its DB records."""
    storage = get_local_project_storage()
    try:
        if project.storage_type == 'local':
            storage.delete_project(project.project_id)
        elif project.storage_type == 'postgres':
            from src.postgres_rag import cleanup_project_artifacts

            document_names = sorted(project.documents.values_list('document_name', flat=True))
            cleanup_project_artifacts(project.project_id, document_names)
        else:
            if project.external_store_id:
                gfs.delete_file_search_store(project.external_store_id)
    except Exception as cleanup_error:
        import logging
        logging.getLogger(__name__).warning("External cleanup failed for %s: %s", project.project_id, cleanup_error)

    project.delete()


@require_http_methods(["DELETE"])
@csrf_exempt
def delete_project(request, store_id):
    """Delete a project (legacy HTMX list endpoint, hardened with ownership check)."""
    try:
        project = Project.objects.filter(
            models.Q(project_id=store_id) | models.Q(external_store_id=store_id)
        ).first()

        if project:
            if not _user_can_access_project(project, request.user):
                return HttpResponse("Forbidden", status=403)
            _perform_project_deletion(project)
            if hasattr(request, 'session') and request.session.get("active_project_id") == project.project_id:
                request.session.pop("active_project_id", None)
    except Exception as e:
        import logging
        logging.getLogger(__name__).error("Error deleting project %s: %s", store_id, e)

    stores = get_combined_stores(request)
    return render(request, 'partials/project_list.html', {'stores': stores})


@login_required
@require_http_methods(["POST", "DELETE"])
def project_delete_confirm_view(request, store_id):
    """Delete a project and all related sources from Project Parameters after exact name confirmation."""
    from django.shortcuts import get_object_or_404
    from django.urls import reverse

    project = get_object_or_404(Project, project_id=store_id)
    if not _user_can_access_project(project, request.user):
        return HttpResponse("Forbidden", status=403)

    confirm_name = (request.POST.get("confirm_name") or "").strip()
    if confirm_name != project.display_name.strip():
        return HttpResponse(
            "Confirmation name does not match project display name.",
            status=400,
        )

    deleted_id = project.project_id
    _perform_project_deletion(project)
    if hasattr(request, "session") and request.session.get("active_project_id") == deleted_id:
        request.session.pop("active_project_id", None)

    dashboard_url = reverse("projects:dashboard")
    if request.headers.get("HX-Request"):
        response = HttpResponse("", status=200)
        response["HX-Redirect"] = dashboard_url
        return response
    return redirect(dashboard_url)


@login_required
@require_http_methods(["GET"])
def project_api_keys(request, store_id):
    """Render the API Keys section for a specific project"""
    from django.shortcuts import get_object_or_404
    from src.apps.api.models import APIKey
    
    project = get_object_or_404(Project, project_id=store_id)
    if not _user_can_access_project(project, request.user):
        return HttpResponse("Forbidden", status=403)
    
    api_keys = APIKey.objects.filter(project=project).order_by('-created_at')
    
    return render(request, 'partials/project_apikey_section.html', {
        'project': project,
        'api_keys': api_keys,
    })


@login_required
@require_http_methods(["POST"])
def create_project_api_key(request, store_id):
    """Generate a new API key scoped to this project"""
    from django.shortcuts import get_object_or_404
    from src.apps.api.models import APIKey
    
    project = get_object_or_404(Project, project_id=store_id)
    if not _user_can_access_project(project, request.user):
        return HttpResponse("Forbidden", status=403)
    
    key_name = request.POST.get('name', '').strip() or f"{project.display_name} API Key"
    new_key = APIKey.objects.create(
        user=request.user if project.user is None else project.user,
        project=project,
        name=key_name,
        is_active=True
    )
    
    api_keys = APIKey.objects.filter(project=project).order_by('-created_at')
    
    return render(request, 'dashboard/partials/api_keys.html', {
        'project': project,
        'current_project': project,
        'projects': _get_user_projects(request),
        'active_tab': 'api_keys',
        'api_keys': api_keys,
        'just_created_key': new_key,
    })


@login_required
@require_http_methods(["POST"])
def toggle_project_api_key(request, store_id, key_id):
    """Toggle an API key between active and inactive"""
    from django.shortcuts import get_object_or_404
    from src.apps.api.models import APIKey
    
    project = get_object_or_404(Project, project_id=store_id)
    if not _user_can_access_project(project, request.user):
        return HttpResponse("Forbidden", status=403)
    
    api_key = get_object_or_404(APIKey, id=key_id, project=project)
    api_key.is_active = not api_key.is_active
    api_key.save(update_fields=['is_active'])
    
    api_keys = APIKey.objects.filter(project=project).order_by('-created_at')
    
    return render(request, 'dashboard/partials/api_keys.html', {
        'project': project,
        'current_project': project,
        'projects': _get_user_projects(request),
        'active_tab': 'api_keys',
        'api_keys': api_keys,
    })


@login_required
@require_http_methods(["POST", "DELETE"])
def delete_project_api_key(request, store_id, key_id):
    """Revoke and delete an API key"""
    from django.shortcuts import get_object_or_404
    from src.apps.api.models import APIKey
    
    project = get_object_or_404(Project, project_id=store_id)
    if not _user_can_access_project(project, request.user):
        return HttpResponse("Forbidden", status=403)
    
    api_key = get_object_or_404(APIKey, id=key_id, project=project)
    api_key.delete()
    
    api_keys = APIKey.objects.filter(project=project).order_by('-created_at')
    
    return render(request, 'dashboard/partials/api_keys.html', {
        'project': project,
        'current_project': project,
        'projects': _get_user_projects(request),
        'active_tab': 'api_keys',
        'api_keys': api_keys,
    })


def _filter_feedback_queryset(project, request):
    """Helper to apply date and rating filters on ChatFeedback queryset"""
    from django.utils.dateparse import parse_date, parse_datetime
    from django.utils import timezone
    import datetime
    from src.apps.chat.models import ChatFeedback

    start_date_str = request.GET.get('start_date', '').strip()
    end_date_str = request.GET.get('end_date', '').strip()
    rating_filter = request.GET.get('rating', '').strip().lower()

    queryset = ChatFeedback.objects.filter(project=project)

    if start_date_str:
        parsed_start = parse_datetime(start_date_str)
        if not parsed_start:
            d = parse_date(start_date_str)
            if d:
                parsed_start = timezone.make_aware(datetime.datetime.combine(d, datetime.time.min))
        elif timezone.is_naive(parsed_start):
            parsed_start = timezone.make_aware(parsed_start)

        if parsed_start:
            queryset = queryset.filter(
                models.Q(timestamp__gte=parsed_start) | (models.Q(timestamp__isnull=True) & models.Q(created_at__gte=parsed_start))
            )

    if end_date_str:
        parsed_end = parse_datetime(end_date_str)
        if not parsed_end:
            d = parse_date(end_date_str)
            if d:
                parsed_end = timezone.make_aware(datetime.datetime.combine(d, datetime.time.max))
        elif timezone.is_naive(parsed_end):
            parsed_end = timezone.make_aware(parsed_end)

        if parsed_end:
            queryset = queryset.filter(
                models.Q(timestamp__lte=parsed_end) | (models.Q(timestamp__isnull=True) & models.Q(created_at__lte=parsed_end))
            )

    if rating_filter in ['up', 'down']:
        queryset = queryset.filter(value=rating_filter)

    return queryset, start_date_str, end_date_str, rating_filter


@login_required
@require_http_methods(["GET"])
def project_feedback(request, store_id):
    """Render the Feedback section and metrics for a specific project with date and rating filters"""
    from django.shortcuts import get_object_or_404
    
    project = get_object_or_404(Project, project_id=store_id)
    if not _user_can_access_project(project, request.user):
        return HttpResponse("Forbidden", status=403)
    
    queryset, start_date_str, end_date_str, rating_filter = _filter_feedback_queryset(project, request)

    feedbacks = queryset.order_by('-created_at')
    total_count = feedbacks.count()
    up_count = feedbacks.filter(value='up').count()
    down_count = feedbacks.filter(value='down').count()
    up_pct = round((up_count / total_count * 100), 1) if total_count > 0 else 0
    down_pct = round((down_count / total_count * 100), 1) if total_count > 0 else 0

    from src.apps.chat.models import ChatMessage
    feedback_list = list(feedbacks)
    for fb in feedback_list:
        if not fb.query or not fb.reply:
            if fb.conversation_id:
                c_msgs = ChatMessage.objects.filter(session_id=fb.conversation_id).order_by('-created_at')
                for m in c_msgs:
                    if not fb.reply and m.message_type == 'assistant':
                        fb.reply = m.content
                    elif not fb.query and m.message_type == 'user':
                        fb.query = m.content
            if (not fb.query or not fb.reply) and str(fb.message_id).isdigit():
                m = ChatMessage.objects.filter(id=int(fb.message_id)).first()
                if m:
                    if not fb.reply and m.message_type == 'assistant':
                        fb.reply = m.content
                    elif not fb.query and m.message_type == 'user':
                        fb.query = m.content
            if (not fb.query or not fb.reply) and fb.message_id:
                c_msgs = ChatMessage.objects.filter(session_id=fb.message_id).order_by('-created_at')
                for m in c_msgs:
                    if not fb.reply and m.message_type == 'assistant':
                        fb.reply = m.content
                    elif not fb.query and m.message_type == 'user':
                        fb.query = m.content

    return render(request, 'partials/project_feedback_section.html', {
        'project': project,
        'feedbacks': feedback_list,
        'total_count': total_count,
        'up_count': up_count,
        'down_count': down_count,
        'up_pct': up_pct,
        'down_pct': down_pct,
        'start_date': start_date_str,
        'end_date': end_date_str,
        'rating': rating_filter,
    })


@login_required
@require_http_methods(["GET"])
def export_feedback_csv(request, store_id):
    """Export feedback entries to CSV format (all feedback or filtered)"""
    import csv
    from django.http import HttpResponse
    from django.shortcuts import get_object_or_404
    from django.utils import timezone
    from src.apps.chat.models import ChatMessage

    project = get_object_or_404(Project, project_id=store_id)
    if not _user_can_access_project(project, request.user):
        return HttpResponse("Forbidden", status=403)

    queryset, _, _, _ = _filter_feedback_queryset(project, request)
    feedbacks = list(queryset.order_by('-created_at'))
    for fb in feedbacks:
        if not fb.query or not fb.reply:
            if fb.conversation_id:
                c_msgs = ChatMessage.objects.filter(session_id=fb.conversation_id).order_by('-created_at')
                for m in c_msgs:
                    if not fb.reply and m.message_type == 'assistant':
                        fb.reply = m.content
                    elif not fb.query and m.message_type == 'user':
                        fb.query = m.content
            if (not fb.query or not fb.reply) and str(fb.message_id).isdigit():
                m = ChatMessage.objects.filter(id=int(fb.message_id)).first()
                if m:
                    if not fb.reply and m.message_type == 'assistant':
                        fb.reply = m.content
                    elif not fb.query and m.message_type == 'user':
                        fb.query = m.content

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    timestamp_tag = timezone.now().strftime('%Y%m%d_%H%M%S')
    filename = f"feedback_{project.project_id}_{timestamp_tag}.csv"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    writer = csv.writer(response)
    writer.writerow([
        'Feedback',
        'Customer ID',
        'Client Timestamp',
        'Recorded At',
        'Query',
        'Reply',
        'Message ID',
        'Conversation ID'
    ])

    for item in feedbacks:
        writer.writerow([
            item.value,
            item.customer_id,
            item.timestamp.isoformat() if item.timestamp else '',
            item.created_at.isoformat() if item.created_at else '',
            item.query,
            item.reply,
            item.message_id,
            item.conversation_id
        ])

    return response


def _get_project_or_404(request, store_id):
    """Helper to retrieve project by project_id and check access permissions"""
    from django.shortcuts import get_object_or_404
    project = get_object_or_404(Project, project_id=store_id)
    if not _user_can_access_project(project, request.user):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Access denied.")
    return project


def _get_user_projects(request):
    """Get all projects accessible to the current user"""
    if request.user.is_authenticated:
        if request.user.is_superuser or request.user.is_staff:
            return Project.objects.all().order_by("-created_at")
        return Project.objects.filter(
            models.Q(user=request.user) | models.Q(user__isnull=True)
        ).order_by("-created_at")
    return Project.objects.filter(user__isnull=True).order_by("-created_at")


def _get_discovered_models() -> list[dict]:
    """Return discovered LLM models safely for dashboard templates."""
    try:
        from src.apps.chat.model_discovery import discover_available_models
        return discover_available_models()
    except Exception:
        return []


def _build_dashboard_context(request, current_project: Project | None, active_tab: str, **extra) -> dict:
    """Build shared Pico.css dashboard context including discovered LLM models."""
    context = {
        "projects": _get_user_projects(request),
        "current_project": current_project,
        "active_tab": active_tab,
        "available_models": _get_discovered_models(),
    }
    context.update(extra)
    return context


@login_required
def dashboard_view(request):
    """
    Main Pico.css dashboard view. Resolves the active project and active tab.
    Admins are routed to the Django admin UI, while regular users use Pico.css.
    """
    if (request.user.is_staff or request.user.is_superuser) and not request.GET.get("preview"):
        return redirect("/rag/admin/")

    projects = _get_user_projects(request)
    project_id = request.GET.get("project_id") or request.session.get("active_project_id")
    
    current_project = None
    if project_id:
        current_project = projects.filter(project_id=project_id).first()
    if not current_project and projects.exists():
        current_project = projects.first()
        
    if current_project:
        request.session["active_project_id"] = current_project.project_id
        
    active_tab = request.GET.get("tab", "parameters")
    
    context = _build_dashboard_context(request, current_project, active_tab)
    context["projects"] = projects
    
    # Add tab-specific data if needed
    if current_project:
        if active_tab == "parameters":
            context.update(_build_decision_config_context(current_project))
        elif active_tab == "prompt":
            from .models import SystemPrompt
            prompt_obj = SystemPrompt.objects.filter(project=current_project).first()
            context["prompt_content"] = prompt_obj.content if prompt_obj else ""
        elif active_tab == "api_keys":
            from src.apps.api.models import APIKey
            context["api_keys"] = APIKey.objects.filter(project=current_project).order_by("-created_at")
        elif active_tab == "sources":
            context["documents"] = current_project.documents.all().order_by("-created_at")
            context["store_id"] = current_project.project_id
            web_source = getattr(current_project, 'web_source', None)
            if not web_source:
                from src.apps.documents.models import WebSource
                web_source = WebSource.objects.filter(project=current_project).first()
            if web_source:
                from src.apps.documents.views import get_web_source_context
                context.update(get_web_source_context(web_source))
            else:
                context["web_source"] = None
                context["web_pages"] = []
        elif active_tab == "monitor":
            from src.apps.telemetry.models import RAGTraceLog
            from src.apps.telemetry.monitor_services import IntegrationHealthService
            from src.apps.telemetry.views import build_monitor_errors_context, build_monitor_queries_context
            subtab = request.GET.get("subtab", "integrations").strip()
            if subtab not in ("integrations", "errors", "queries"):
                subtab = "integrations"
            context["monitor_subtab"] = subtab
            context["total_traces_count"] = RAGTraceLog.objects.filter(project=current_project).count()
            if subtab == "errors":
                context.update(build_monitor_errors_context(request, current_project))
            elif subtab == "queries":
                context.update(build_monitor_queries_context(request, current_project))
            else:
                context["pg_health"] = IntegrationHealthService.check_postgres_health(current_project)
                context["gemini_health"] = IntegrationHealthService.check_gemini_health(current_project)
            from src.apps.evaluate.views import build_evaluate_workspace_context
            context.update(
                build_evaluate_workspace_context(
                    current_project,
                    subtab=request.GET.get("subtab", "runs"),
                )
            )
            
    if request.headers.get("HX-Request") and not request.GET.get("project_id"):
        return render(request, "dashboard/workspace.html", context)
    return render(request, "dashboard/base.html", context)


def _build_decision_config_context(project: Project) -> dict:
    """Return template context for Postgres ProjectDecisionConfig fields."""
    if not project or project.storage_type != "postgres":
        return {"decision_config": None}

    import json
    from src.apps.decisions.models import ProjectDecisionConfig

    cfg = ProjectDecisionConfig.get_for_project(project)
    return {
        "decision_config": cfg,
        "decision_category_choices_json": json.dumps(cfg.document_category_choices, indent=2),
        "decision_audience_choices_json": json.dumps(cfg.target_audience_choices, indent=2),
        "decision_sensitivity_choices_json": json.dumps(cfg.sensitivity_level_choices, indent=2),
        "decision_jurisdiction_choices_json": json.dumps(cfg.applicable_jurisdiction_choices, indent=2),
    }


def _update_decision_config_from_post(project: Project, post_data, user=None) -> None:
    """Persist ProjectDecisionConfig toggles, thresholds, and taxonomy JSON for authorized project users."""
    can_edit = user is None or _user_can_access_project(project, user)
    if not can_edit or not project or project.storage_type != "postgres" or not post_data.get("decisions_section_present"):
        return

    import json
    from src.apps.decisions.models import ProjectDecisionConfig

    cfg = ProjectDecisionConfig.get_for_project(project)
    bool_fields = [
        "is_enabled",
        "enable_batch_metadata_tagging",
        "enable_chunk_quality_filter",
        "enable_pre_retrieval_filters",
        "enable_ambiguity_check",
        "enable_crag_gate",
        "enable_crag_web_fallback",
        "enable_groundedness_check",
        "enable_injection_shield",
    ]
    for field_name in bool_fields:
        setattr(cfg, field_name, bool(post_data.get(field_name)))

    float_bounds = {
        "chunk_quality_threshold": (0.0, 4.0),
        "metadata_filter_confidence": (0.0, 1.0),
        "ambiguity_threshold": (0.0, 4.0),
        "crag_sufficiency_threshold": (0.0, 1.0),
        "groundedness_threshold": (0.0, 1.0),
        "citation_accuracy_threshold": (0.0, 4.0),
        "injection_threshold": (0.0, 1.0),
    }
    for field_name, (low, high) in float_bounds.items():
        raw_val = post_data.get(field_name)
        if raw_val not in (None, ""):
            try:
                parsed_val = float(raw_val)
                if low <= parsed_val <= high:
                    setattr(cfg, field_name, parsed_val)
            except (TypeError, ValueError):
                pass

    taxonomy_fields = [
        "document_category_choices",
        "target_audience_choices",
        "sensitivity_level_choices",
        "applicable_jurisdiction_choices",
    ]
    for field_name in taxonomy_fields:
        raw_json = post_data.get(field_name)
        if raw_json and str(raw_json).strip():
            try:
                parsed_json = json.loads(raw_json)
                if isinstance(parsed_json, dict) and len(parsed_json) >= 2:
                    cleaned = {
                        str(k).strip(): str(v).strip()
                        for k, v in parsed_json.items()
                        if str(k).strip() and str(k).strip() != "any"
                    }
                    if len(cleaned) >= 2:
                        setattr(cfg, field_name, dict(list(cleaned.items())[:254]))
            except (TypeError, ValueError):
                pass

    cfg.save()


def _parse_bounded_value(raw_value, caster, min_value, max_value=None):
    """Parse and bounds-check a numeric POST value, returning (value, error_kind)."""
    if raw_value in (None, ""):
        return None, None
    try:
        parsed = caster(raw_value)
    except (TypeError, ValueError):
        return None, "type"
    if not math.isfinite(parsed) or parsed < min_value or (max_value is not None and parsed > max_value):
        return None, "range"
    return parsed, None


def _apply_hybrid_parameters_from_post(project: Project, post_data) -> list[str]:
    """Apply Hybrid Search POST parameters to project and return non-fatal warning strings."""
    if project.storage_type != "postgres":
        project.enable_hybrid_search = False
        return []

    from src.apps.documents.hybrid_search import VALID_FTS_CONFIGS

    warnings = []
    project.enable_hybrid_search = bool(post_data.get("enable_hybrid_search"))

    numeric_specs = (
        (
            "hybrid_search_alpha",
            float,
            0.0,
            1.0,
            "Hybrid search alpha must be a valid number between 0.0 and 1.0.",
            "Hybrid search alpha must be between 0.0 and 1.0.",
        ),
        (
            "hybrid_sparse_top_k",
            int,
            1,
            50,
            "Hybrid sparse top-K must be an integer between 1 and 50.",
            "Hybrid sparse top-K must be between 1 and 50.",
        ),
    )
    for field_name, caster, min_val, max_val, type_msg, range_msg in numeric_specs:
        parsed, err = _parse_bounded_value(post_data.get(field_name), caster, min_val, max_val)
        if err == "type":
            warnings.append(type_msg)
        elif err == "range":
            warnings.append(range_msg)
        elif parsed is not None:
            setattr(project, field_name, parsed)

    raw_fts_cfg = post_data.get("hybrid_text_search_config")
    if raw_fts_cfg not in (None, ""):
        if raw_fts_cfg in VALID_FTS_CONFIGS:
            project.hybrid_text_search_config = raw_fts_cfg
        else:
            warnings.append("Invalid FTS language dictionary selection.")

    return warnings


def _apply_rerank_parameters_from_post(project: Project, post_data: Any) -> list[str]:
    """Validate and apply Post-Retrieval Reranking POST inputs, returning any warnings."""
    if project.storage_type != "postgres":
        project.enable_reranking = False
        return []

    from src.apps.decisions.reranker import VALID_RERANKER_PROVIDERS

    warnings: list[str] = []
    project.enable_reranking = bool(post_data.get("enable_reranking"))

    raw_provider = post_data.get("reranker_provider")
    if raw_provider not in (None, ""):
        if raw_provider in VALID_RERANKER_PROVIDERS:
            project.reranker_provider = raw_provider
        else:
            warnings.append("Invalid reranker provider selection.")

    parsed_init_k, init_k_err = _parse_bounded_value(post_data.get("rerank_initial_top_k"), int, 3, 50)
    if init_k_err == "type":
        warnings.append("Rerank initial top-K must be an integer between 3 and 50.")
    elif init_k_err == "range":
        warnings.append("Rerank initial top-K must be between 3 and 50.")

    parsed_top_n, top_n_err = _parse_bounded_value(post_data.get("rerank_top_n"), int, 1, 20)
    if top_n_err == "type":
        warnings.append("Rerank top-N must be an integer between 1 and 20.")
    elif top_n_err == "range":
        warnings.append("Rerank top-N must be between 1 and 20.")

    effective_init_k = parsed_init_k if (init_k_err is None and parsed_init_k is not None) else project.rerank_initial_top_k
    effective_top_n = parsed_top_n if (top_n_err is None and parsed_top_n is not None) else project.rerank_top_n
    if effective_top_n > effective_init_k:
        warnings.append("Rerank top-N cannot exceed Rerank initial top-K.")
    else:
        if init_k_err is None and parsed_init_k is not None:
            project.rerank_initial_top_k = parsed_init_k
        if top_n_err is None and parsed_top_n is not None:
            project.rerank_top_n = parsed_top_n

    parsed_min_score, min_score_err = _parse_bounded_value(post_data.get("rerank_min_score"), float, 0.0, 4.0)
    if min_score_err == "type":
        warnings.append("Rerank min score must be a valid number between 0.0 and 4.0.")
    elif min_score_err == "range":
        warnings.append("Rerank min score must be between 0.0 and 4.0.")
    elif parsed_min_score is not None:
        project.rerank_min_score = parsed_min_score

    return warnings


@login_required
@require_http_methods(["GET", "POST"])
def project_parameters_view(request, store_id):
    """1.1 Parameters tab view"""
    project = _get_project_or_404(request, store_id)
    request.session["active_project_id"] = project.project_id
    success_message = None
    hybrid_search_warning = None

    if request.method == "POST":
        from src.apps.projects.hybrid_services import sync_project_hybrid_schema

        previous_fts_config = project.hybrid_text_search_config

        display_name = request.POST.get("display_name", "").strip()
        if display_name:
            project.display_name = display_name
        
        llm_model = request.POST.get("llm_model", "").strip()
        if llm_model:
            project.llm_model = llm_model
            
        response_mode = request.POST.get("response_mode")
        if response_mode and project.storage_type != "google":
            project.response_mode = response_mode
            
        project.use_hyde = bool(request.POST.get("use_hyde")) if project.storage_type != "google" else False
        project.disable_thinking = bool(request.POST.get("disable_thinking"))
        project.is_active = bool(request.POST.get("is_active"))

        warning_parts = _apply_hybrid_parameters_from_post(project, request.POST)
        warning_parts.extend(_apply_rerank_parameters_from_post(project, request.POST))

        parsed_threshold, threshold_err = _parse_bounded_value(
            request.POST.get("thumbs_down_spike_threshold"), float, 0.0, 100.0
        )
        if threshold_err is None and parsed_threshold is not None:
            project.thumbs_down_spike_threshold = parsed_threshold

        parsed_min_votes, votes_err = _parse_bounded_value(
            request.POST.get("thumbs_down_min_daily_votes"), int, 1
        )
        if votes_err is None and parsed_min_votes is not None:
            project.thumbs_down_min_daily_votes = parsed_min_votes

        project.save()
        _update_decision_config_from_post(project, request.POST, user=request.user)
        schema_msg, schema_warn = sync_project_hybrid_schema(project, previous_config=previous_fts_config)
        if schema_warn:
            warning_parts.append(schema_warn)
        hybrid_search_warning = " ".join(warning_parts) if warning_parts else None
        success_message = "Project parameters saved successfully."
        if schema_msg:
            success_message = f"{success_message} {schema_msg}"

    context = _build_dashboard_context(
        request,
        project,
        "parameters",
        success_message=success_message,
        hybrid_search_warning=hybrid_search_warning,
        **_build_decision_config_context(project),
    )
    if request.headers.get("HX-Request"):
        return render(request, "dashboard/partials/parameters.html", context)
    return render(request, "dashboard/base.html", context)


@login_required
@require_http_methods(["GET", "POST"])
def project_prompt_view(request, store_id):
    """1.2 Prompt tab view"""
    project = _get_project_or_404(request, store_id)
    request.session["active_project_id"] = project.project_id
    from .models import SystemPrompt
    prompt_obj = SystemPrompt.objects.filter(project=project).first()
    success_message = None

    if request.method == "POST":
        custom_enabled = bool(request.POST.get("custom_prompt"))
        allow_api_custom_prompt = bool(request.POST.get("allow_api_custom_prompt")) if custom_enabled else False
        prompt_text = request.POST.get("prompt_text", "").strip()
        project.custom_prompt = custom_enabled
        project.allow_api_custom_prompt = allow_api_custom_prompt
        project.save()

        if custom_enabled:
            SystemPrompt.objects.update_or_create(
                project=project,
                defaults={"content": prompt_text}
            )
        prompt_obj = SystemPrompt.objects.filter(project=project).first()
        success_message = "System prompt saved successfully."

    context = _build_dashboard_context(
        request,
        project,
        "prompt",
        prompt_content=prompt_obj.content if prompt_obj else "",
        success_message=success_message,
    )
    if request.headers.get("HX-Request"):
        return render(request, "dashboard/partials/prompt.html", context)
    return render(request, "dashboard/base.html", context)


@login_required
@require_http_methods(["GET"])
def project_api_keys_view(request, store_id):
    """1.3 API Keys tab view"""
    project = _get_project_or_404(request, store_id)
    request.session["active_project_id"] = project.project_id
    from src.apps.api.models import APIKey
    api_keys = APIKey.objects.filter(project=project).order_by("-created_at")

    context = _build_dashboard_context(
        request,
        project,
        "api_keys",
        api_keys=api_keys,
    )
    if request.headers.get("HX-Request"):
        return render(request, "dashboard/partials/api_keys.html", context)
    return render(request, "dashboard/base.html", context)


@login_required
@require_http_methods(["GET"])
def project_sources_view(request, store_id):
    """2.1 Sources tab view"""
    project = _get_project_or_404(request, store_id)
    request.session["active_project_id"] = project.project_id
    documents = project.documents.all().order_by("-created_at")

    context = _build_dashboard_context(
        request,
        project,
        "sources",
        documents=documents,
        store_id=project.project_id,
    )
    web_source = getattr(project, 'web_source', None)
    if not web_source:
        from src.apps.documents.models import WebSource
        web_source = WebSource.objects.filter(project=project).first()
    if web_source:
        from src.apps.documents.views import get_web_source_context
        context.update(get_web_source_context(web_source))
    else:
        context["web_source"] = None
        context["web_pages"] = []

    if request.headers.get("HX-Request"):
        return render(request, "dashboard/partials/sources.html", context)
    return render(request, "dashboard/base.html", context)


@login_required
@require_http_methods(["GET"])
def project_chat_view(request, store_id):
    """3. Chat tab view"""
    project = _get_project_or_404(request, store_id)
    request.session["active_project_id"] = project.project_id

    context = _build_dashboard_context(request, project, "chat")
    if request.headers.get("HX-Request"):
        return render(request, "dashboard/partials/chat.html", context)
    return render(request, "dashboard/base.html", context)


@login_required
@require_http_methods(["GET"])
def project_evaluate_view(request, store_id):
    """4. Evaluate tab view"""
    project = _get_project_or_404(request, store_id)
    request.session["active_project_id"] = project.project_id

    from src.apps.evaluate.views import build_evaluate_workspace_context

    eval_ctx = build_evaluate_workspace_context(
        project,
        subtab=request.GET.get("subtab", "runs"),
    )
    eval_ctx.pop("current_project", None)
    context = _build_dashboard_context(request, project, "evaluate", **eval_ctx)
    if request.headers.get("HX-Request"):
        return render(request, "dashboard/partials/evaluate.html", context)
    return render(request, "dashboard/base.html", context)


@login_required
@require_http_methods(["GET"])
def project_monitor_view(request, store_id):
    """5. Monitor tab view (v1 3-Tab Operational Hub)"""
    project = _get_project_or_404(request, store_id)
    request.session["active_project_id"] = project.project_id

    from src.apps.telemetry.models import RAGTraceLog
    from src.apps.telemetry.monitor_services import IntegrationHealthService
    from src.apps.telemetry.views import build_monitor_errors_context, build_monitor_queries_context

    subtab = request.GET.get("subtab", "integrations").strip()
    if subtab not in ("integrations", "errors", "queries"):
        subtab = "integrations"

    extra_ctx = {
        "monitor_subtab": subtab,
        "total_traces_count": RAGTraceLog.objects.filter(project=project).count(),
    }
    if subtab == "errors":
        err_ctx = build_monitor_errors_context(request, project)
        err_ctx.pop("current_project", None)
        extra_ctx.update(err_ctx)
    elif subtab == "queries":
        qry_ctx = build_monitor_queries_context(request, project)
        qry_ctx.pop("current_project", None)
        extra_ctx.update(qry_ctx)
    else:
        extra_ctx["pg_health"] = IntegrationHealthService.check_postgres_health(project)
        extra_ctx["gemini_health"] = IntegrationHealthService.check_gemini_health(project)

    context = _build_dashboard_context(request, project, "monitor", **extra_ctx)
    if request.headers.get("HX-Request"):
        return render(request, "dashboard/partials/monitor.html", context)
    return render(request, "dashboard/base.html", context)







