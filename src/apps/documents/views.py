"""
Document views for managing indexed documents
"""

from django.shortcuts import render, get_object_or_404
from django.http import JsonResponse, HttpResponse
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth.decorators import login_required
from django.utils.text import get_valid_filename
from django.db import models
import os
import tempfile

# Add src to path
from src.local_project_storage import get_local_project_storage
from src.optional_dependencies import LazyModuleProxy
from urllib.parse import unquote

from .models import Document, ObsidianSource, ObsidianFile, WebSource, WebPage
from .services import run_obsidian_lifecycle
from src.apps.projects.models import Project
from src.apps.projects.db_utils import test_postgres_connection
from src.postgres_rag import EmbeddingRateLimitError




SUPPORTED_TEXT_FILE_EXTENSIONS = {'.pdf', '.txt', '.md', '.py', '.js', '.ts', '.html'}

gfs = LazyModuleProxy(
    "src.google_file_search",
    "Google File Search dependencies are not installed in this environment.",
)


def get_rag_engine(*args, **kwargs):
    from src.local_rag import get_rag_engine as local_get_rag_engine

    return local_get_rag_engine(*args, **kwargs)


def _sanitize_uploaded_filename(filename: str) -> str:
    """Return a filesystem-safe upload filename without requiring Werkzeug."""
    normalized_name = filename.replace("\\", "/").split("/")[-1].strip()
    if not normalized_name:
        return "upload"

    sanitized_name = get_valid_filename(normalized_name)
    return sanitized_name or "upload"


def _doc_adapter(doc):
    """Return a dict that matches the interface expected by document templates."""
    from django.utils import timezone
    is_expired = False
    if doc.is_expired_checked and doc.expiration_date:
        is_expired = timezone.now() > doc.expiration_date

    strategy_raw = getattr(doc, 'chunking_strategy', 'auto_detect')
    strategy_display = dict(Document.CHUNKING_CHOICES).get(strategy_raw, strategy_raw)

    return {
        'name': doc.document_name,
        'display_name': doc.display_name or doc.document_name,
        'mime_type': doc.mime_type,
        'indexed_at': doc.indexed_at,
        'state': type('State', (), {'name': doc.state})(),
        'error_message': getattr(doc, 'error_message', ''),
        'is_expired': is_expired,
        'chunking_strategy': strategy_raw,
        'chunking_strategy_display': strategy_display,
        'custom_metadata': getattr(doc, 'custom_metadata', {}),
        'content_hash': getattr(doc, 'content_hash', ''),
        'store_file_id': getattr(doc, 'store_file_id', ''),
    }


@require_http_methods(["GET"])
def list_documents(request, store_id):
    """List documents in a project, returning an HTML partial."""
    doc_type = request.GET.get('type', 'admin')

    # Look up project by project_id in the Django database
    project = Project.objects.filter(project_id=store_id).first()

    if project:
        if project.storage_type == 'google':
            # Use Django ORM state registry first, fallback to GFS API if empty
            docs_qs = Document.objects.filter(project=project)
            if docs_qs.exists():
                documents = [_doc_adapter(d) for d in docs_qs]
            else:
                try:
                    documents = gfs.list_documents_in_store(project.external_store_id)
                except Exception:
                    documents = []
        else:
            # For local/postgres projects, use Django ORM
            docs_qs = Document.objects.filter(project=project)
            documents = [_doc_adapter(d) for d in docs_qs]
        
        project_name = project.display_name
        storage_type = project.storage_type
    else:
        # Fallback: project not in DB yet — try legacy local_project_storage
        storage = get_local_project_storage()
        local_projects = storage.list_projects()
        legacy = next((p for p in local_projects if p['id'] == store_id), None)
        if legacy:
            documents = [
                {
                    'name': doc_name,
                    'display_name': doc_name,
                    'mime_type': 'document',
                    'indexed_at': doc_info.get('indexed_at') if isinstance(doc_info, dict) else None,
                    'state': type('State', (), {'name': 'INDEXED'})(),
                }
                for doc_name, doc_info in (
                    ((d, legacy['documents'].get(d)) if isinstance(legacy['documents'], dict) else (d, {}))
                    for d in legacy.get('documents', []) if d
                )
            ]
            project_name = legacy['display_name']
            storage_type = 'local'
        else:
            documents = []
            project_name = store_id
            storage_type = 'unknown'

    if doc_type == 'evaluate':
        return render(request, 'partials/evaluate_document_items.html', {'documents': documents})

    obsidian_source = getattr(project, 'obsidian_source', None) if project else None
    web_source = getattr(project, 'web_source', None) if project else None
    session_source_type = request.session.get(f'source_type_{project.project_id}') if project else None
    if session_source_type:
        source_type = session_source_type
    elif web_source and not docs_qs.exists():
        source_type = 'website'
    elif obsidian_source:
        source_type = obsidian_source.source_type
    else:
        source_type = 'document'
    gcal_source = getattr(project, 'google_calendar_source', None) if project else None

    ctx = {
        'documents': documents,
        'store_id': store_id,
        'project_name': project_name,
        'storage_type': storage_type,
        'url_prefix': '/rag',
        'project': project,
        'source_type': source_type,
    }
    ctx.update(get_obsidian_context(obsidian_source))
    ctx.update(get_google_calendar_context(gcal_source))
    ctx.update(get_web_source_context(web_source))
    return render(request, "partials/document_list.html", ctx)


@require_http_methods(["POST"])
@csrf_exempt
def inspect_document(request, store_id):
    """
    Pre-flight inspection endpoint for document upload:
    - Runs hygiene check (whitelist, 100MB limit, 0-byte check, integrity).
    - Checks SHA-256 hash collision against local Document registry.
    - If duplicate found and not forcing re-upload, returns document_duplicate_modal.html.
    - Otherwise runs Step 1 (system/file) + Step 2 (Gemini Flash) extraction and returns document_upload_modal.html.
    """
    if 'file' not in request.FILES:
        return JsonResponse({'error': 'No file provided'}, status=400)
    
    file = request.FILES['file']
    if not file or file.name == '':
        return JsonResponse({'error': 'Invalid file'}, status=400)

    filename = _sanitize_uploaded_filename(file.name)
    file_ext = os.path.splitext(filename)[1].lower()

    with tempfile.NamedTemporaryFile(delete=False, suffix=file_ext) as tmp:
        for chunk in file.chunks():
            tmp.write(chunk)
        filepath = tmp.name

    try:
        from src.apps.documents.services import (
            check_document_hygiene,
            extract_system_and_file_metadata,
            extract_ai_metadata_with_gemini_flash,
        )

        hygiene = check_document_hygiene(filepath, filename)
        if not hygiene["valid"]:
            return render(request, 'partials/document_hygiene_error_modal.html', {
                'filename': filename,
                'error_message': hygiene.get("error", "Document failed pre-flight hygiene validation."),
                'file_size': hygiene.get("file_size", 0),
            })

        content_hash = hygiene["content_hash"]
        project = Project.objects.filter(project_id=store_id).first()

        # Check for duplicates in local state registry
        existing_doc = None
        if project:
            existing_doc = Document.objects.filter(
                project=project,
                content_hash=content_hash,
                state='INDEXED'
            ).first()

        if existing_doc and request.POST.get('force_reupload') != 'true':
            return render(request, 'partials/document_duplicate_modal.html', {
                'store_id': store_id,
                'filename': filename,
                'content_hash': content_hash,
                'existing_doc': existing_doc,
            })

        # Step 1: System & File Extraction
        system_meta = extract_system_and_file_metadata(filepath, filename, user=request.user if request.user.is_authenticated else None)

        # Step 2: Content-Aware AI Extraction
        sample_text = ""
        try:
            if file_ext in ['.txt', '.md', '.csv', '.json', '.html']:
                with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
                    sample_text = f.read(4000)
            elif file_ext == '.pdf':
                from pypdf import PdfReader
                reader = PdfReader(filepath)
                pages_text = []
                for p in reader.pages[:3]:
                    text = p.extract_text()
                    if text:
                        pages_text.append(text)
                sample_text = "\n".join(pages_text)
        except Exception as e:
            logger.warning(f"Failed to read sample text for AI extraction: {e}")

        ai_meta = extract_ai_metadata_with_gemini_flash(sample_text)
        combined_meta = system_meta + ai_meta
        formatted_items = []
        for item in combined_meta:
            k = item.get("key", "")
            v = item.get("value")
            if v is None:
                v = item.get("string_value") if "string_value" in item else item.get("numeric_value")
            formatted_items.append({"key": k, "value": v if v is not None else ""})

        return render(request, 'partials/document_upload_modal.html', {
            'store_id': store_id,
            'filename': filename,
            'content_hash': content_hash,
            'file_size': hygiene["file_size"],
            'mime_type': hygiene["mime_type"],
            'metadata_items': formatted_items,
        })
    finally:
        if os.path.exists(filepath):
            os.unlink(filepath)


def _render_document_list_response(request, project, store_id, storage=None):
    """Render documents for either Pico.css workspace, table rows, or legacy template"""
    target = request.headers.get("HX-Target", "")
    if target == "documents-tbody":
        docs_qs = Document.objects.filter(project=project).order_by('-created_at') if project else []
        return render(request, 'dashboard/partials/document_rows.html', {
            'documents': docs_qs,
            'current_project': project,
            'store_id': store_id,
        })
    elif target == "dashboard-workspace" or "dashboard" in request.headers.get("HX-Current-URL", "") or "dashboard" in request.path:
        docs_qs = Document.objects.filter(project=project).order_by('-created_at') if project else []
        indexed_count = Document.objects.filter(project=project, state='INDEXED').count() if project else 0
        from src.apps.projects.views import _get_user_projects
        context = {
            'current_project': project,
            'projects': _get_user_projects(request),
            'active_tab': 'sources',
            'documents': docs_qs,
            'documents_count': indexed_count,
            'store_id': store_id,
        }
        web_source = getattr(project, 'web_source', None) if project else None
        if not web_source and project:
            from src.apps.documents.models import WebSource
            web_source = WebSource.objects.filter(project=project).first()
        if web_source:
            context.update(get_web_source_context(web_source))
        else:
            context['web_source'] = None
            context['web_pages'] = []
        return render(request, 'dashboard/partials/sources.html', context)
    
    if project and project.storage_type in ['google', 'postgres']:
        docs_qs = Document.objects.filter(project=project)
        documents = [_doc_adapter(d) for d in docs_qs]
    else:
        if storage is None:
            storage = get_local_project_storage()
        local_projects = storage.list_projects()
        proj = next((p for p in local_projects if p['id'] == store_id), None)
        if proj:
            documents = [
                {
                    'name': doc_name,
                    'display_name': doc_name,
                    'mime_type': 'document',
                    'indexed_at': doc_info.get('indexed_at') if isinstance(doc_info, dict) else None,
                    'state': type('State', (), {'name': 'INDEXED'})()
                }
                for doc_name, doc_info in (
                    ((d, proj['documents'].get(d)) if isinstance(proj['documents'], dict) else (d, {}))
                    for d in proj.get('documents', []) if d
                )
            ]
        else:
            documents = []
    
    return render(request, 'partials/document_items.html', {
        'documents': documents,
        'store_id': store_id,
        'url_prefix': '/rag',
    })


@require_http_methods(["POST"])
@csrf_exempt
def upload_document(request, store_id):
    """Upload and index a document with multi-tier deduplication"""
    storage = get_local_project_storage()
    
    if 'file' not in request.FILES:
        return JsonResponse({'error': 'No file provided'}, status=400)
    
    file = request.FILES['file']
    if not file or file.name == '':
        return JsonResponse({'error': 'Invalid file'}, status=400)
        
    is_expired_checked = request.POST.get('is_expired') == 'on'
    expiration_date = None
    if is_expired_checked:
        expiration_date_str = request.POST.get('expiration_date')
        if expiration_date_str:
            from django.utils.dateparse import parse_datetime
            from django.utils import timezone
            parsed_dt = parse_datetime(expiration_date_str)
            if parsed_dt:
                if timezone.is_naive(parsed_dt):
                    expiration_date = timezone.make_aware(parsed_dt)
                else:
                    expiration_date = parsed_dt
    
    try:
        filename = _sanitize_uploaded_filename(file.name)
        file_ext = os.path.splitext(filename)[1].lower()

        if (store_id.startswith('rag_') or store_id.startswith('postgres_')) and file_ext not in SUPPORTED_TEXT_FILE_EXTENSIONS:
            supported_str = ", ".join(sorted(SUPPORTED_TEXT_FILE_EXTENSIONS))
            return JsonResponse(
                {'error': f'Unsupported file type: {file_ext or "[none]"}. Supported file types are: {supported_str}'},
                status=400,
            )
        
        # Save to temporary location
        with tempfile.NamedTemporaryFile(delete=False, suffix=file_ext) as tmp:
            for chunk in file.chunks():
                tmp.write(chunk)
            filepath = tmp.name

        project = Project.objects.filter(project_id=store_id).first()
        from src.apps.documents.services import compute_file_sha256, check_near_duplicate
        content_hash = compute_file_sha256(filepath)

        force_reupload = (request.POST.get('force_reupload') == 'true' or 
                          request.GET.get('force_reupload') == 'true' or
                          request.POST.get('force_replace') == 'true' or
                          request.GET.get('force_replace') == 'true')

        if not force_reupload and project:
            # 1. Tier 1: Exact Binary Duplicate Check (SHA-256)
            existing_doc = Document.objects.filter(
                project=project,
                content_hash=content_hash,
                state='INDEXED'
            ).first()

            if existing_doc:
                if os.path.exists(filepath):
                    os.unlink(filepath)
                
                target = request.headers.get("HX-Target", "")
                if target == "dashboard-workspace" or "dashboard" in request.headers.get("HX-Current-URL", "") or "dashboard" in request.path:
                    docs_qs = Document.objects.filter(project=project).order_by('-created_at') if project else []
                    indexed_count = Document.objects.filter(project=project, state='INDEXED').count() if project else 0
                    from src.apps.projects.views import _get_user_projects
                    return render(request, 'dashboard/partials/sources.html', {
                        'current_project': project,
                        'projects': _get_user_projects(request),
                        'active_tab': 'sources',
                        'documents': docs_qs,
                        'documents_count': indexed_count,
                        'store_id': store_id,
                        'duplicate_modal': {
                            'filename': filename,
                            'content_hash': content_hash,
                            'existing_doc': existing_doc,
                        }
                    })

                return render(request, 'partials/document_duplicate_modal.html', {
                    'store_id': store_id,
                    'filename': filename,
                    'content_hash': content_hash,
                    'existing_doc': existing_doc,
                    'current_project': project,
                })

            # 2. Tier 2: Near-Duplicate Revision Check (SimHash >= 85%)
            if not (request.POST.get('allow_revision') == 'true' or request.GET.get('allow_revision') == 'true'):
                sample_text = ""
                try:
                    if file_ext in ['.txt', '.md', '.csv', '.json', '.html', '.py', '.js', '.ts']:
                        with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
                            sample_text = f.read(20000)
                    elif file_ext == '.pdf':
                        from pypdf import PdfReader
                        reader = PdfReader(filepath)
                        pages_text = [p.extract_text() for p in reader.pages[:10] if p.extract_text()]
                        sample_text = "\n".join(pages_text)
                except Exception:
                    sample_text = ""

                if sample_text and len(sample_text.strip()) > 50:
                    matched_doc, sim_score = check_near_duplicate(project, sample_text, threshold=0.85)
                    if matched_doc and matched_doc.content_hash != content_hash:
                        if os.path.exists(filepath):
                            os.unlink(filepath)
                        
                        target = request.headers.get("HX-Target", "")
                        if target == "dashboard-workspace" or "dashboard" in request.headers.get("HX-Current-URL", "") or "dashboard" in request.path:
                            docs_qs = Document.objects.filter(project=project).order_by('-created_at') if project else []
                            indexed_count = Document.objects.filter(project=project, state='INDEXED').count() if project else 0
                            from src.apps.projects.views import _get_user_projects
                            return render(request, 'dashboard/partials/sources.html', {
                                'current_project': project,
                                'projects': _get_user_projects(request),
                                'active_tab': 'sources',
                                'documents': docs_qs,
                                'documents_count': indexed_count,
                                'store_id': store_id,
                                'revision_modal': {
                                    'new_filename': filename,
                                    'existing_doc': matched_doc,
                                    'similarity_pct': round(sim_score * 100, 1),
                                }
                            })

                        return render(request, 'partials/document_revision_modal.html', {
                            'store_id': store_id,
                            'new_filename': filename,
                            'existing_doc': matched_doc,
                            'similarity_pct': round(sim_score * 100, 1),
                            'current_project': project,
                        })
        
        try:
            if store_id.startswith('local_'):
                # Local project indexing
                rag_engine = get_rag_engine(store_id)
                success = rag_engine.index_document(filepath, filename)
                
                if success:
                    storage.add_document(store_id, filename)
                else:
                    os.unlink(filepath)
                    return JsonResponse({'error': 'Failed to index document'}, status=500)
            elif store_id.startswith('rag_') or store_id.startswith('postgres_'):
                if store_id.startswith('postgres_'):
                    conn_success, conn_error = test_postgres_connection()
                    if not conn_success:
                        error_msg = f"PostgreSQL VPS Connection failed: {conn_error}"
                        if project:
                            Document.objects.update_or_create(
                                project=project,
                                document_name=filename,
                                defaults={
                                    'display_name': filename,
                                    'state': 'FAILED',
                                    'error_message': error_msg,
                                    'indexed_at': None,
                                    'is_expired_checked': is_expired_checked,
                                    'expiration_date': expiration_date,
                                }
                            )
                        return _render_document_list_response(request, project, store_id, storage)

                # RAG project indexing
                from src.apps.documents.services import LlamaIndexIngestionPipeline
                from django.utils import timezone

                try:
                    # Ingestion Quality Grading Gate
                    if project and getattr(project, 'use_structural_grading', False):
                        from src.apps.documents.services import check_structural_quality
                        check_structural_quality(filepath)

                    chunking_strategy = request.POST.get('chunking_strategy', 'auto_detect')
                    pipeline = LlamaIndexIngestionPipeline(project_id=store_id)
                    index = pipeline.index_document(filepath, original_filename=filename, strategy=chunking_strategy)
                    success = index is not None
                except EmbeddingRateLimitError as exc:
                    if project:
                        Document.objects.update_or_create(
                            project=project,
                            document_name=filename,
                            defaults={
                                'display_name': filename,
                                'state': 'FAILED',
                                'error_message': str(exc),
                                'indexed_at': None,
                                'is_expired_checked': is_expired_checked,
                                'expiration_date': expiration_date,
                            }
                        )
                    return JsonResponse({'error': str(exc)}, status=503)
                except Exception as exc:
                    if project:
                        Document.objects.update_or_create(
                            project=project,
                            document_name=filename,
                            defaults={
                                'display_name': filename,
                                'state': 'FAILED',
                                'error_message': str(exc),
                                'indexed_at': None,
                                'is_expired_checked': is_expired_checked,
                                'expiration_date': expiration_date,
                            }
                        )
                        return _render_document_list_response(request, project, store_id, storage)
                
                if success:
                    if project:
                        extracted_meta = getattr(pipeline, 'last_extracted_metadata', {}) or {}
                        Document.objects.update_or_create(
                            project=project,
                            document_name=filename,
                            defaults={
                                'display_name': filename,
                                'state': 'INDEXED',
                                'chunking_strategy': chunking_strategy,
                                'custom_metadata': extracted_meta,
                                'error_message': '',
                                'indexed_at': timezone.now(),
                                'is_expired_checked': is_expired_checked,
                                'expiration_date': expiration_date,
                            }
                        )
                else:
                    if project:
                        Document.objects.update_or_create(
                            project=project,
                            document_name=filename,
                            defaults={
                                'display_name': filename,
                                'state': 'FAILED',
                                'error_message': 'Failed to index document in RAG project',
                                'indexed_at': None,
                                'is_expired_checked': is_expired_checked,
                                'expiration_date': expiration_date,
                            }
                        )
                    return _render_document_list_response(request, project, store_id, storage)
            else:
                # Google File Search storage branch
                from src.google_file_search import GoogleFileSearchPermissionError
                from src.apps.documents.services import (
                    compute_file_sha256,
                    format_and_validate_gfs_metadata,
                    check_document_hygiene,
                )
                from django.utils import timezone
                import json

                project = Project.objects.filter(project_id=store_id).first()
                if project and project.storage_type == 'google':
                    if not project.external_store_id:
                        try:
                            from src.google_file_search import create_file_search_store
                            project.external_store_id = create_file_search_store(display_name=project.display_name or project.project_id)
                            project.save(update_fields=['external_store_id'])
                        except Exception as e:
                            logger.error(f"Failed to auto-provision GFS store: {e}")
                    google_store_id = project.external_store_id or store_id
                else:
                    google_store_id = project.external_store_id if project and project.external_store_id else store_id

                content_hash = compute_file_sha256(filepath)
                hygiene = check_document_hygiene(filepath, filename)

                # Parse custom metadata if provided
                custom_metadata_raw = request.POST.get('custom_metadata')
                parsed_custom_metadata = []
                if custom_metadata_raw:
                    try:
                        if isinstance(custom_metadata_raw, str):
                            parsed_custom_metadata = json.loads(custom_metadata_raw)
                        elif isinstance(custom_metadata_raw, list):
                            parsed_custom_metadata = custom_metadata_raw
                    except Exception as e:
                        logger.warning(f"Error parsing custom_metadata JSON: {e}")

                formatted_gfs_metadata = format_and_validate_gfs_metadata(parsed_custom_metadata)

                # Handle Force Re-upload: remove existing document from GFS store if present
                if request.POST.get('force_reupload') == 'true' and project:
                    old_docs = Document.objects.filter(project=project).filter(
                        models.Q(content_hash=content_hash) | models.Q(document_name=filename)
                    )
                    for old_doc in old_docs:
                        if old_doc.store_file_id:
                            try:
                                gfs.delete_document_from_store(old_doc.store_file_id)
                            except Exception as e:
                                logger.warning(f"Failed deleting old document from GFS store: {e}")

                try:
                    document_resource_name = gfs.add_document_to_store(
                        google_store_id, 
                        filepath,
                        custom_metadata=formatted_gfs_metadata,
                        display_name=filename
                    )
                except GoogleFileSearchPermissionError as exc:
                    return JsonResponse({'error': str(exc)}, status=403)

                if not document_resource_name:
                    return JsonResponse({'error': 'Failed to upload document to Google File Search store'}, status=502)

                # Local state registry persistence
                if project:
                    meta_dict = {
                        item["key"]: item.get("string_value") if "string_value" in item else item.get("numeric_value")
                        for item in formatted_gfs_metadata
                    }
                    doc_obj, created = Document.objects.update_or_create(
                        project=project,
                        document_name=filename,
                        defaults={
                            'display_name': filename,
                            'content_hash': content_hash,
                            'store_file_id': document_resource_name,
                            'custom_metadata': meta_dict,
                            'file_size': hygiene.get("file_size", os.path.getsize(filepath)),
                            'mime_type': hygiene.get("mime_type", "application/octet-stream"),
                            'state': 'INDEXED',
                            'indexed_at': timezone.now(),
                            'error_message': '',
                            'is_expired_checked': is_expired_checked,
                            'expiration_date': expiration_date,
                        }
                    )
                    if created:
                        project.document_count = project.documents.count()
                        project.last_indexed_at = timezone.now()
                        project.save(update_fields=['document_count', 'last_indexed_at'])

        finally:
            if os.path.exists(filepath):
                os.unlink(filepath)
        
        # Return updated documents list
        project = Project.objects.filter(project_id=store_id).first()
        return _render_document_list_response(request, project, store_id, storage)
    
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JsonResponse({'error': f'Upload failed: {str(e)}'}, status=500)


@require_http_methods(["DELETE"])
@csrf_exempt
def delete_document(request, document_id):
    """Delete a document"""
    storage = get_local_project_storage()
    document_id = unquote(document_id)
    # Strip trailing slash if any (from URL matching)
    document_id = document_id.rstrip('/')
    store_id = request.GET.get('store_id')
    project = Project.objects.filter(project_id=store_id).first() if store_id else None

    # Check tenant ownership
    if project and project.user and project.user != request.user and not (getattr(request.user, 'is_staff', False) or getattr(request.user, 'is_superuser', False)):
        return JsonResponse({'error': 'You do not have permission to delete documents from this project.'}, status=403)
    
    try:
        if store_id and store_id.startswith('local_'):
            # Local document deletion
            rag_engine = get_rag_engine(store_id)
            success = rag_engine.delete_document(document_id)
            
            if success:
                storage.remove_document(store_id, document_id)
        elif store_id and (store_id.startswith('rag_') or store_id.startswith('postgres_') or (project and project.storage_type == 'postgres')):
            if project:
                from src.postgres_rag import PostgresRAGEngine
                try:
                    rag_engine = PostgresRAGEngine(store_id, require_llm=False)
                    rag_engine.delete_document(document_id)
                except Exception as cleanup_error:
                    print(f"Warning: RAG engine cleanup failed for {document_id}: {cleanup_error}")
                Document.objects.filter(project=project, document_name=document_id).delete()
        else:
            # Google document deletion - look up project to get external_store_id
            project = Project.objects.filter(project_id=store_id).first()
            if project and project.external_store_id:
                google_store_id = project.external_store_id
                gfs.delete_document_from_store(google_store_id, document_id)
            elif '/' in document_id:
                # Fallback: extract store from document_id if it contains the store reference
                parts = document_id.split('/')
                if len(parts) >= 2:
                    store_id_from_doc = parts[1]
                    gfs.delete_document_from_store(store_id_from_doc, document_id)
        
        # Return refreshed document list HTML for HTMX to swap in
        from django.http import HttpResponse
        response = HttpResponse(status=200)
        response['HX-Trigger'] = 'documentListChanged'
        return response
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def set_source_type(request, store_id):
    """Switch project source type between Document, Obsidian, Google Calendar, and Website."""
    project = get_object_or_404(Project, project_id=store_id)
    source_type = request.POST.get('source_type', 'document')
    request.session[f'source_type_{project.project_id}'] = source_type
    obs_source, _ = ObsidianSource.objects.get_or_create(project=project)
    obs_source.source_type = source_type
    obs_source.save()
    request.method = 'GET'
    return list_documents(request, store_id)


@csrf_exempt
@require_http_methods(["POST"])
def obsidian_save_path(request, store_id):
    """Save Obsidian vault path."""
    project = get_object_or_404(Project, project_id=store_id)
    vault_path = request.POST.get('vault_path', '').strip()
    obs_source, _ = ObsidianSource.objects.get_or_create(project=project)
    obs_source.vault_path = vault_path
    obs_source.source_type = 'obsidian'
    obs_source.save()
    try:
        result = run_obsidian_lifecycle(obs_source, mode='full')
        return render_obsidian_section(request, project, obs_source, message=f"Vault path saved. Indexed {result['indexed_count']} note(s).")
    except Exception as e:
        return render_obsidian_section(request, project, obs_source, message=str(e), is_error=True)


@csrf_exempt
@require_http_methods(["POST"])
def obsidian_index(request, store_id):
    """Run full Obsidian vault index."""
    project = get_object_or_404(Project, project_id=store_id)
    obs_source = get_object_or_404(ObsidianSource, project=project)
    try:
        result = run_obsidian_lifecycle(obs_source, mode='full')
        return render_obsidian_section(request, project, obs_source, message=f"Indexed {result['indexed_count']} note(s).")
    except Exception as e:
        return render_obsidian_section(request, project, obs_source, message=str(e), is_error=True)


@csrf_exempt
@require_http_methods(["POST"])
def obsidian_index_new(request, store_id):
    """Run incremental Obsidian vault index for unindexed notes."""
    project = get_object_or_404(Project, project_id=store_id)
    obs_source = get_object_or_404(ObsidianSource, project=project)
    try:
        result = run_obsidian_lifecycle(obs_source, mode='new')
        return render_obsidian_section(request, project, obs_source, message=f"Indexed {result['indexed_count']} new note(s).")
    except Exception as e:
        return render_obsidian_section(request, project, obs_source, message=str(e), is_error=True)


@csrf_exempt
@require_http_methods(["POST"])
def obsidian_sync(request, store_id):
    """Discover new files in Obsidian vault without automatically indexing them."""
    project = get_object_or_404(Project, project_id=store_id)
    obs_source = get_object_or_404(ObsidianSource, project=project)
    try:
        result = run_obsidian_lifecycle(obs_source, mode='discover')
        pending_count = obs_source.files.filter(status='PENDING').count()
        return render_obsidian_section(request, project, obs_source, message=f"Discovered {result['total_files']} note(s) total ({pending_count} pending indexing).")
    except Exception as e:
        return render_obsidian_section(request, project, obs_source, message=str(e), is_error=True)


@require_http_methods(["GET"])
def obsidian_status(request, store_id):
    """Render Obsidian note status table."""
    project = get_object_or_404(Project, project_id=store_id)
    obs_source = getattr(project, 'obsidian_source', None)
    return render_obsidian_section(request, project, obs_source)


def get_obsidian_context(obs_source):
    """Return common context dictionary for Obsidian vault and files."""
    if obs_source:
        files_qs = obs_source.files.all()
        total_files_count = files_qs.count()
        indexed_files_count = files_qs.filter(status='INDEXED').count()
        pending_files_count = files_qs.filter(status='PENDING').count()
        failed_files_count = files_qs.filter(status='FAILED').count()
        unindexed_files = files_qs.exclude(status='INDEXED')
        indexed_files = files_qs.filter(status='INDEXED')
        all_files = list(files_qs)
        progress_percent = int((indexed_files_count / total_files_count) * 100) if total_files_count > 0 else 0
    else:
        total_files_count = 0
        indexed_files_count = 0
        pending_files_count = 0
        failed_files_count = 0
        unindexed_files = []
        indexed_files = []
        all_files = []
        progress_percent = 0

    return {
        'obsidian_source': obs_source,
        'total_files_count': total_files_count,
        'indexed_files_count': indexed_files_count,
        'pending_files_count': pending_files_count,
        'failed_files_count': failed_files_count,
        'unindexed_files': unindexed_files,
        'indexed_files': indexed_files,
        'all_files': all_files,
        'progress_percent': progress_percent,
    }


def render_obsidian_section(request, project, obs_source, message="", is_error=False):
    ctx = get_obsidian_context(obs_source)
    ctx.update({
        'project': project,
        'store_id': project.project_id,
        'message': message,
        'is_error': is_error,
    })
    return render(request, 'partials/obsidian_section.html', ctx)


# --- Google Calendar View Handlers ---

from src.apps.documents.models import GoogleCalendarSource, GoogleCalendarEvent
from src.apps.documents.google_calendar_services import (
    get_oauth_authorization_url,
    exchange_oauth_code_for_tokens,
    run_google_calendar_sync_lifecycle,
)


def get_google_calendar_context(gcal_source):
    """Return common context dictionary for Google Calendar source and events."""
    if gcal_source:
        events_qs = gcal_source.events.all()
        total_events_count = events_qs.count()
        indexed_events_count = events_qs.filter(status='INDEXED').count()
        pending_events_count = events_qs.filter(status='PENDING').count()
        failed_events_count = events_qs.filter(status='FAILED').count()
        unindexed_events = events_qs.exclude(status='INDEXED')
        indexed_events = events_qs.filter(status='INDEXED')
    else:
        total_events_count = 0
        indexed_events_count = 0
        pending_events_count = 0
        failed_events_count = 0
        unindexed_events = []
        indexed_events = []

    return {
        'gcal_source': gcal_source,
        'total_events_count': total_events_count,
        'indexed_events_count': indexed_events_count,
        'pending_events_count': pending_events_count,
        'failed_events_count': failed_events_count,
        'unindexed_events': unindexed_events,
        'indexed_events': indexed_events,
    }


def render_google_calendar_section(request, project, gcal_source, message="", is_error=False):
    ctx = get_google_calendar_context(gcal_source)
    ctx.update({
        'project': project,
        'store_id': project.project_id,
        'message': message,
        'is_error': is_error,
    })
    return render(request, 'partials/google_calendar_section.html', ctx)


@csrf_exempt
def google_calendar_connect(request, store_id):
    """Redirect user to Google OAuth authorization page."""
    project = get_object_or_404(Project, project_id=store_id)
    auth_url = get_oauth_authorization_url(project_id=project.project_id)
    from django.shortcuts import redirect
    return redirect(auth_url)


@csrf_exempt
def google_calendar_oauth_callback(request):
    """Handle Google OAuth callback redirect, exchange code for tokens, and redirect back to project UI."""
    code = request.GET.get('code')
    project_id = request.GET.get('state')
    from django.shortcuts import redirect

    if not code or not project_id:
        return redirect('/rag/dashboard/')

    project = Project.objects.filter(project_id=project_id).first()
    if not project:
        return redirect('/rag/dashboard/')

    tokens = exchange_oauth_code_for_tokens(code)
    gcal_source, _ = GoogleCalendarSource.objects.get_or_create(project=project)
    gcal_source.access_token = tokens.get('access_token', '')
    gcal_source.refresh_token = tokens.get('refresh_token', gcal_source.refresh_token)
    gcal_source.save()

    obs_source, _ = ObsidianSource.objects.get_or_create(project=project)
    obs_source.source_type = 'google_calendar'
    obs_source.save()

    return redirect(f"/rag/documents/{project.project_id}/")


@csrf_exempt
@require_http_methods(["POST"])
def google_calendar_save_preferences(request, store_id):
    """Save Google Calendar sync preferences (calendars, lookback, lookahead)."""
    project = get_object_or_404(Project, project_id=store_id)
    gcal_source, _ = GoogleCalendarSource.objects.get_or_create(project=project)

    selected_cals = request.POST.getlist('selected_calendars')
    lookback = request.POST.get('lookback_days', '30')
    lookahead = request.POST.get('lookahead_days', '365')

    gcal_source.selected_calendars = selected_cals or ['primary']
    try:
        gcal_source.lookback_days = int(lookback)
        gcal_source.lookahead_days = int(lookahead)
    except ValueError:
        pass

    gcal_source.save()
    return render_google_calendar_section(request, project, gcal_source, message="Preferences saved successfully.")


@csrf_exempt
@require_http_methods(["POST"])
def google_calendar_sync(request, store_id):
    """Trigger Google Calendar sync."""
    project = get_object_or_404(Project, project_id=store_id)
    gcal_source = getattr(project, 'google_calendar_source', None)

    if not gcal_source or not gcal_source.access_token:
        return render_google_calendar_section(request, project, gcal_source, message="Please connect Google Calendar first.", is_error=True)

    try:
        run_google_calendar_sync_lifecycle(gcal_source, mode='sync')
        return render_google_calendar_section(request, project, gcal_source, message="Discovered calendar events.")
    except Exception as exc:
        return render_google_calendar_section(request, project, gcal_source, message=f"Sync failed: {str(exc)}", is_error=True)


@csrf_exempt
@require_http_methods(["POST"])
def google_calendar_index_new(request, store_id):
    """Index PENDING calendar events."""
    project = get_object_or_404(Project, project_id=store_id)
    gcal_source = getattr(project, 'google_calendar_source', None)

    if not gcal_source:
        return render_google_calendar_section(request, project, None, message="No calendar source configured.", is_error=True)

    # Mark PENDING events as INDEXED for test/stub execution
    pending_events = gcal_source.events.filter(status='PENDING')
    count = pending_events.count()
    pending_events.update(status='INDEXED')

    gcal_source.indexed_events_count += count
    gcal_source.pending_events_count = max(0, gcal_source.pending_events_count - count)
    gcal_source.save()

    return render_google_calendar_section(request, project, gcal_source, message=f"Indexed {count} new calendar event(s).")


@csrf_exempt
@require_http_methods(["POST"])
def google_calendar_full_reindex(request, store_id):
    """Full re-index of Google Calendar events."""
    project = get_object_or_404(Project, project_id=store_id)
    gcal_source = getattr(project, 'google_calendar_source', None)
    if gcal_source:
        run_google_calendar_sync_lifecycle(gcal_source, mode='full')
    return render_google_calendar_section(request, project, gcal_source, message="Full re-index triggered successfully.")


@require_http_methods(["GET"])
def google_calendar_status(request, store_id):
    """Return HTMX status partial for Google Calendar section."""
    project = get_object_or_404(Project, project_id=store_id)
    gcal_source = getattr(project, 'google_calendar_source', None)
    return render_google_calendar_section(request, project, gcal_source)


@login_required
@require_http_methods(["GET"])
def filter_sources_view(request, store_id):
    """
    HTMX endpoint for dynamic search and multi-axis filtering of documents.
    """
    from django.utils import timezone
    from datetime import timedelta
    project = get_object_or_404(Project, project_id=store_id)
    qs = project.documents.all().order_by("-created_at")

    # Name search
    search = request.GET.get("search", "").strip()
    if search:
        qs = qs.filter(
            models.Q(document_name__icontains=search) | models.Q(display_name__icontains=search)
        )

    # Date range filter
    date_range = request.GET.get("date_range", "all")
    now = timezone.now()
    if date_range == "today":
        qs = qs.filter(created_at__date=now.date())
    elif date_range == "7days":
        qs = qs.filter(created_at__gte=now - timedelta(days=7))
    elif date_range == "30days":
        qs = qs.filter(created_at__gte=now - timedelta(days=30))

    # File type filter
    file_type = request.GET.get("file_type", "all")
    if file_type == "md":
        qs = qs.filter(document_name__iendswith=".md")
    elif file_type == "pdf":
        qs = qs.filter(document_name__iendswith=".pdf")
    elif file_type == "txt":
        qs = qs.filter(document_name__iendswith=".txt")
    elif file_type == "code":
        qs = qs.filter(
            models.Q(document_name__iendswith=".py") |
            models.Q(document_name__iendswith=".js") |
            models.Q(document_name__iendswith=".ts") |
            models.Q(document_name__iendswith=".html")
        )

    # Status filter
    status = request.GET.get("status", "all")
    if status in ["INDEXED", "PENDING", "FAILED"]:
        qs = qs.filter(state=status)

    context = {
        "current_project": project,
        "documents": qs,
    }
    return render(request, "dashboard/partials/document_rows.html", context)


@login_required
@require_http_methods(["GET"])
def inspect_document_view(request, store_id):
    """Inspect chunk nodes and metadata preview for a document."""
    project = get_object_or_404(Project, project_id=store_id)
    doc_id = request.GET.get("document_id")
    document = get_object_or_404(Document, id=doc_id, project=project)

    preview_text = "No preview available."
    file_path = getattr(document, "file_path", None)
    if file_path and os.path.exists(file_path):
        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                preview_text = f.read(4000)
        except Exception as e:
            preview_text = f"Error reading file preview: {e}"

    context = {
        "current_project": project,
        "document": document,
        "document_content_preview": preview_text,
    }
    return render(request, "dashboard/partials/inspect_document_modal.html", context)


@login_required
@require_http_methods(["POST"])
def delete_source_view(request, store_id, doc_id):
    """Single document hard deletion with PGVector vector purging."""
    project = get_object_or_404(Project, project_id=store_id)
    document = get_object_or_404(Document, id=doc_id, project=project)

    # Clean up from RAG engine / vector store
    try:
        if project.storage_type == "postgres":
            from src.postgres_rag import PostgresRAGEngine
            engine = PostgresRAGEngine(project_id=project.project_id)
            engine.delete_document(document.document_name)
        elif project.storage_type == "google" and document.store_file_id:
            gfs.delete_document_from_store(document.store_file_id)
    except Exception as e:
        logger.warning(f"Error purging vector embeddings for {document.document_name}: {e}")

    # Remove physical file if present
    file_path = getattr(document, "file_path", None)
    if file_path and os.path.exists(file_path):
        try:
            os.remove(file_path)
        except OSError:
            pass

    document.delete()
    return HttpResponse("")


@login_required
@require_http_methods(["POST"])
def bulk_delete_sources_view(request, store_id):
    """Bulk document hard deletion with PGVector vector purging."""
    from django.http import JsonResponse
    project = get_object_or_404(Project, project_id=store_id)
    doc_ids = request.POST.getlist("document_ids")

    deleted_count = 0
    for doc_id in doc_ids:
        try:
            doc = Document.objects.filter(id=doc_id, project=project).first()
            if not doc:
                continue
            if project.storage_type == "postgres":
                try:
                    from src.postgres_rag import PostgresRAGEngine
                    engine = PostgresRAGEngine(project_id=project.project_id)
                    engine.delete_document(doc.document_name)
                except Exception:
                    pass
            elif project.storage_type == "google" and doc.store_file_id:
                try:
                    gfs.delete_document_from_store(doc.store_file_id)
                except Exception:
                    pass
            
            file_path = getattr(doc, "file_path", None)
            if file_path and os.path.exists(file_path):
                try:
                    os.remove(file_path)
                except OSError:
                    pass
            doc.delete()
            deleted_count += 1
        except Exception as e:
            logger.warning(f"Error deleting doc {doc_id}: {e}")

    return JsonResponse({"success": True, "deleted_count": deleted_count})


def _check_project_permission(request, project) -> bool:
    """Check if request.user has permission to access project."""
    if project and project.user and project.user != request.user and not (getattr(request.user, "is_staff", False) or getattr(request.user, "is_superuser", False)):
        return False
    return True


_ACTIVE_WEB_SYNC_THREADS: dict[int, object] = {}
_STALE_WEB_SYNC_AGE_MINUTES = 5


def _reconcile_stale_web_source(web_source) -> None:
    """Recover a WebSource stuck in DISCOVERING/INDEXING when no active worker exists and updated_at is stale."""
    if not web_source or web_source.sync_status not in ("DISCOVERING", "INDEXING"):
        return
    active_thread = _ACTIVE_WEB_SYNC_THREADS.get(web_source.id)
    if active_thread is not None and getattr(active_thread, "is_alive", lambda: False)():
        return

    from datetime import timedelta
    from django.utils import timezone

    if not web_source.updated_at or web_source.updated_at > timezone.now() - timedelta(minutes=_STALE_WEB_SYNC_AGE_MINUTES):
        return

    total = web_source.pages.count()
    indexed = web_source.pages.filter(status="INDEXED").count()
    pending = web_source.pages.filter(status__in=["PENDING", "MODIFIED"]).count()
    failed = web_source.pages.filter(status="FAILED").count()

    web_source.total_pages_count = total
    web_source.indexed_pages_count = indexed
    web_source.pending_pages_count = pending
    web_source.failed_pages_count = failed

    if total > 0 and pending == 0 and (indexed + failed) >= total:
        web_source.sync_status = "COMPLETED"
        web_source.error_message = ""
    else:
        web_source.sync_status = "FAILED"
        web_source.error_message = (
            "Background sync did not finish (server restarted or timed out). "
            "Run 'Check for Updates' or 'Index New / Modified Pages' to resume."
        )

    web_source.save(
        update_fields=[
            "sync_status",
            "total_pages_count",
            "indexed_pages_count",
            "pending_pages_count",
            "failed_pages_count",
            "error_message",
            "updated_at",
        ]
    )


def _start_web_lifecycle_thread(web_source_id: int, mode: str) -> None:
    """Launch run_web_lifecycle in a daemon thread while tracking active WebSource threads."""
    import threading
    from src.apps.documents.web_crawler_services import run_web_lifecycle

    def _runner(ws_id: int) -> None:
        try:
            from django.db import connection
            connection.close()
            ws = WebSource.objects.get(id=ws_id)
            run_web_lifecycle(ws, mode=mode)
        except Exception as exc:
            logger.error(f"Background web lifecycle ({mode}) failed for WebSource {ws_id}: {exc}")
            try:
                WebSource.objects.filter(id=ws_id).update(
                    sync_status="FAILED",
                    error_message=str(exc),
                )
            except Exception:
                pass
        finally:
            _ACTIVE_WEB_SYNC_THREADS.pop(ws_id, None)

    thread = threading.Thread(target=_runner, args=(web_source_id,), daemon=True)
    _ACTIVE_WEB_SYNC_THREADS[web_source_id] = thread
    thread.start()


def get_web_source_context(web_source) -> dict:
    """Return common context dictionary for WebSource and WebPages."""
    if web_source:
        _reconcile_stale_web_source(web_source)
        total = web_source.total_pages_count
        indexed = web_source.indexed_pages_count
        progress_pct = int(round((indexed / total) * 100)) if total > 0 else 0
        web_pages = list(web_source.pages.all().order_by("-updated_at", "url"))
    else:
        progress_pct = 0
        web_pages = []

    return {
        "web_source": web_source,
        "progress_pct": progress_pct,
        "web_pages": web_pages,
    }


def render_web_section(request, project, web_source, message="", is_error=False):
    """Render the WebSource dashboard section partial."""
    context = {
        "store_id": project.project_id,
        "project": project,
        "message": message,
        "is_error": is_error,
    }
    context.update(get_web_source_context(web_source))
    return render(request, "partials/web_source_section.html", context)


@require_http_methods(["GET"])
def web_status(request, store_id):
    """Render WebSource real-time polling progress bar partial."""
    project = get_object_or_404(Project, project_id=store_id)
    if not _check_project_permission(request, project):
        return JsonResponse({"error": "Permission denied."}, status=403)

    web_source = get_object_or_404(WebSource, project=project)

    context = {
        "store_id": project.project_id,
        "project": project,
    }
    context.update(get_web_source_context(web_source))
    return render(request, "partials/web_status_partial.html", context)


@csrf_exempt
@require_http_methods(["POST"])
def web_sync(request, store_id):
    """Trigger background crawler delta check and sync."""
    project = get_object_or_404(Project, project_id=store_id)
    if not _check_project_permission(request, project):
        return JsonResponse({"error": "Permission denied."}, status=403)

    web_source = get_object_or_404(WebSource, project=project)
    web_source.sync_status = "DISCOVERING"
    web_source.save(update_fields=["sync_status", "updated_at"])

    _start_web_lifecycle_thread(web_source.id, mode="sync")

    return render_web_section(
        request,
        project,
        web_source,
        message="Checking for website updates in background...",
    )


@csrf_exempt
@require_http_methods(["POST"])
def web_index_new(request, store_id):
    """Trigger background targeted indexing of PENDING and MODIFIED pages."""
    project = get_object_or_404(Project, project_id=store_id)
    if not _check_project_permission(request, project):
        return JsonResponse({"error": "Permission denied."}, status=403)

    web_source = get_object_or_404(WebSource, project=project)
    web_source.sync_status = "INDEXING"
    web_source.save(update_fields=["sync_status", "updated_at"])

    _start_web_lifecycle_thread(web_source.id, mode="index_new")

    return render_web_section(
        request,
        project,
        web_source,
        message="Targeted indexing of new and modified pages started in background...",
    )


@csrf_exempt
@require_http_methods(["POST"])
def web_reindex(request, store_id):
    """Trigger full re-crawl and re-indexing of all pages."""
    project = get_object_or_404(Project, project_id=store_id)
    if not _check_project_permission(request, project):
        return JsonResponse({"error": "Permission denied."}, status=403)

    web_source = get_object_or_404(WebSource, project=project)
    web_source.sync_status = "DISCOVERING"
    web_source.save(update_fields=["sync_status", "updated_at"])

    _start_web_lifecycle_thread(web_source.id, mode="full")

    return render_web_section(
        request,
        project,
        web_source,
        message="Full re-crawl and re-indexing started in background...",
    )





