"""
Chat views for handling conversations
"""

from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt
from django.template.loader import render_to_string
from django.utils.html import escape
import markdown
import json
import time
import uuid
import logging

logger = logging.getLogger(__name__)

from src.optional_dependencies import LazyModuleProxy
from src.prompt_storage import get_prompt_storage

from .models import ChatMessage
from src.apps.projects.models import Project, SystemPrompt


gfs = LazyModuleProxy(
    "src.google_file_search",
    "Google File Search dependencies are not installed in this environment.",
)


def get_rag_engine(*args, **kwargs):
    from src.local_rag import get_rag_engine as local_get_rag_engine

    return local_get_rag_engine(*args, **kwargs)


def _user_can_access_project(project: Project | None, user, store_id: str = "") -> bool:
    """Return whether the current user can access the given project."""
    if not project:
        return bool(store_id and store_id.startswith('local_'))

    if getattr(user, 'is_superuser', False) or getattr(user, 'is_staff', False):
        return True

    if project.user_id is None:
        return True

    if not getattr(user, 'is_authenticated', False):
        return False

    return user.id == project.user_id


def _get_project_system_prompt(project: Project | None, store_id: str) -> str:
    """Return the persisted system prompt for the given project/store."""
    if project and project.storage_type == 'postgres':
        prompt = SystemPrompt.objects.filter(project=project).values_list('content', flat=True).first()
        return prompt or ''

    prompt_storage = get_prompt_storage()
    return prompt_storage.get_prompt(store_id)


def _extract_source_documents(source_nodes) -> list[str]:
    """Return a deduplicated list of document names from engine source metadata."""
    document_names: list[str] = []

    for source in source_nodes or []:
        if isinstance(source, dict):
            document_name = (
                source.get('document') 
                or source.get('name') 
                or source.get('id') 
                or source.get('file_name')
            )
        else:
            document_name = str(source) if source else ''

        if document_name and document_name not in document_names:
            document_names.append(str(document_name))

    return document_names





def _save_chat_messages(project, user, session_id: str, query: str, bot_response: str, bot_response_html: str = None, system_prompt_used: str = ""):
    """Persist user and assistant ChatMessage records."""
    from django.db import transaction
    user_for_msg = user if getattr(user, 'is_authenticated', False) else None
    bot_msg = None
    try:
        html_content = bot_response_html or markdown.markdown(bot_response)
        with transaction.atomic():
            ChatMessage.objects.create(
                project=project,
                user=user_for_msg,
                session_id=session_id,
                message_type='user',
                content=query
            )
            bot_msg = ChatMessage.objects.create(
                project=project,
                user=user_for_msg,
                session_id=session_id,
                message_type='assistant',
                content=bot_response,
                response_html=html_content,
                system_prompt_used=system_prompt_used
            )
    except Exception as db_err:
        import logging
        logging.getLogger(__name__).warning("Failed to store ChatMessage: %s", db_err)
    return bot_msg


@require_http_methods(["POST"])
@csrf_exempt
def chat(request):
    """Handle chat messages and generate responses"""
    # Extract API Key from headers (X-API-Key or Bearer token)
    api_key_value = request.META.get('HTTP_X_API_KEY')
    if not api_key_value and 'HTTP_AUTHORIZATION' in request.META:
        auth_header = request.META.get('HTTP_AUTHORIZATION', '').strip()
        if auth_header.startswith('Bearer ') or auth_header.startswith('Api-Key '):
            api_key_value = auth_header.split(' ', 1)[1].strip()

    # Programmatic fallback for Basic Authentication
    if not api_key_value and not getattr(request.user, 'is_authenticated', False) and 'HTTP_AUTHORIZATION' in request.META:
        import base64
        from django.contrib.auth import authenticate
        auth_header = request.META.get('HTTP_AUTHORIZATION', '')
        if auth_header.startswith('Basic '):
            try:
                encoded_credentials = auth_header.split(' ', 1)[1]
                decoded_credentials = base64.b64decode(encoded_credentials).decode('utf-8')
                username, password = decoded_credentials.split(':', 1)
                user = authenticate(username=username, password=password)
                if user is not None:
                    request.user = user
            except Exception:
                pass

    try:
        start_time = time.time()
        data = json.loads(request.body)
        store_id = data.get('store_id')
        query = data.get('query')
        system_prompt = data.get('system_prompt', '')
        additional_instructions = data.get('additional_instructions', '') or data.get('additional_prompt', '')
        api_instructions_parts = []
        if additional_instructions and str(additional_instructions).strip():
            api_instructions_parts.append(str(additional_instructions).strip())
        if system_prompt and str(system_prompt).strip() and str(system_prompt).strip() != str(additional_instructions).strip():
            api_instructions_parts.append(str(system_prompt).strip())
        api_instructions = "\n".join(api_instructions_parts)
        customer_profile = data.get('customer_profile')
        
        if not store_id or not query:
            return JsonResponse({'error': 'Missing store_id or query'}, status=400)

        # Look up project for storage type
        project = Project.objects.filter(project_id=store_id).first()

        from .prompt_service import compose_rag_prompts
        effective_system_prompt, effective_query, prompt_log = compose_rag_prompts(
            project=project,
            query=query,
            api_instructions=api_instructions,
            store_id=store_id
        )

        # If API key was provided, validate it and enforce project scoping
        if api_key_value:
            from src.apps.api.models import APIKey
            from django.utils import timezone
            api_key_obj = APIKey.objects.filter(key=api_key_value, is_active=True).select_related('user', 'project').first()
            if not api_key_obj:
                return JsonResponse({'error': 'Invalid or inactive API key'}, status=401)
            
            # Enforce project scoping
            if api_key_obj.project and api_key_obj.project.project_id != store_id:
                return JsonResponse({'error': 'API key is not authorized for this project store.'}, status=403)
            
            # Enforce strict key scoping (non-admin keys MUST be tied to a project)
            if not api_key_obj.project and not (getattr(api_key_obj.user, 'is_staff', False) or getattr(api_key_obj.user, 'is_superuser', False)):
                return JsonResponse({'error': 'API key is not authorized for this project store.'}, status=403)
            
            request.user = api_key_obj.user
            APIKey.objects.filter(id=api_key_obj.id).update(last_used_at=timezone.now())

        if not _user_can_access_project(project, request.user, store_id=store_id):
            return JsonResponse({'error': 'You do not have permission to perform this action. Administrator privileges required.'}, status=403)
        
        is_stream = bool(data.get('stream', False) or 'text/event-stream' in request.META.get('HTTP_ACCEPT', ''))
        session_id = (
            data.get('session_id')
            or data.get('conversation_id')
            or request.META.get('HTTP_X_SESSION_ID')
            or request.META.get('HTTP_X_CONVERSATION_ID')
            or ''
        )

        # Pre-Retrieval Intent Classification & Disambiguation
        from .intent_service import classify_query_intent
        target_llm = getattr(project, 'llm_model', 'gemini/gemini-2.5-flash-lite') if project else 'gemini/gemini-2.5-flash-lite'
        intent_result = classify_query_intent(query, model_id=target_llm)

        if not intent_result.get('requires_retrieval', True) and intent_result.get('response'):
            bot_response = intent_result['response']
            source_documents = []
            if is_stream:
                from django.http import StreamingHttpResponse
                def greeting_stream():
                    yield f"data: {json.dumps({'token': bot_response, 'done': False})}\n\n"
                    elapsed = round(time.time() - start_time, 2)
                    _save_chat_messages(project, request.user, session_id, query, bot_response)
                    yield f"data: {json.dumps({'done': True, 'sources': [], 'citations': [], 'response_time': f'{elapsed:.2f}s', 'response_time_seconds': elapsed})}\n\n"
                return StreamingHttpResponse(greeting_stream(), content_type="text/event-stream")
        # Query the appropriate backend
        elif store_id.startswith('local_'):
            try:
                rag_engine = get_rag_engine(store_id)
                bot_response = rag_engine.query(effective_query, system_prompt=effective_system_prompt)
                source_documents = _extract_source_documents(bot_response.get('source_nodes', [])) if isinstance(bot_response, dict) else []
                if isinstance(bot_response, dict):
                    bot_response = bot_response.get('response', 'Error generating response.')
            except Exception:
                from .llm_router import generate_llm_response
                bot_response = generate_llm_response(prompt=effective_query, model_id=target_llm, system_prompt=effective_system_prompt)
                source_documents = []
        elif store_id.startswith('rag_') or store_id.startswith('postgres_') or (project and project.storage_type == 'postgres'):
            from llama_index.core import VectorStoreIndex, Settings
            from llama_index.embeddings.google import GeminiEmbedding
            from src.apps.documents.services import get_vector_store
            from .llm_router import generate_llm_response, normalize_model_id
            import os
            
            vector_store = get_vector_store(store_id)
            embed_model = GeminiEmbedding(
                model_name="models/gemini-embedding-001",
                api_key=os.getenv("GOOGLE_API_KEY")
            )
            target_llm = getattr(project, 'llm_model', 'gemini/gemini-2.5-flash-lite') if project else 'gemini/gemini-2.5-flash-lite'
            disable_thinking = getattr(project, 'disable_thinking', False) if project else False
            canonical_model = normalize_model_id(target_llm)

            try:
                from llama_index.llms.litellm import LiteLLM
                litellm_kwargs = {
                    "model": canonical_model,
                    "temperature": 0.2,
                    "timeout": 60.0,
                }
                if disable_thinking and any(k in canonical_model.lower() for k in ["gemma", "deepseek", "mlx"]):
                    litellm_kwargs["additional_kwargs"] = {"thinking": False}
                llm = LiteLLM(**litellm_kwargs)
            except Exception:
                from llama_index.llms.google_genai import GoogleGenAI
                llm = GoogleGenAI(model=target_llm, api_key=os.getenv("GOOGLE_API_KEY"))

            from llama_index.core.embeddings import BaseEmbedding
            from llama_index.core.llms import LLM
            if isinstance(embed_model, BaseEmbedding):
                Settings.embed_model = embed_model
            if isinstance(llm, LLM):
                Settings.llm = llm
            
            index = VectorStoreIndex.from_vector_store(vector_store, embed_model=embed_model)
            mode = getattr(project, 'response_mode', 'compact') if project else 'compact'
            query_engine = index.as_query_engine(llm=llm, response_mode=mode)
            
            from .services import generate_adaptive_hyde_passage
            use_hyde = bool(project and getattr(project, 'use_hyde', False))
            if use_hyde:
                hyde_passage = generate_adaptive_hyde_passage(query, model_id=target_llm, disable_thinking=disable_thinking)
                engine_query_text = f"System Context: {effective_system_prompt}\n\nQuery: {effective_query}\n\nReference Context: {hyde_passage}"
            else:
                engine_query_text = f"System Context: {effective_system_prompt}\n\nQuery: {effective_query}"

            prompt = effective_system_prompt
            response = None
            try:
                response = query_engine.query(engine_query_text)
                bot_response = str(response)
            except Exception as q_err:
                err_str = str(q_err).lower()
                if "5432" in err_str or "psycopg" in err_str:
                    raise RuntimeError("PostgreSQL database connection failure: PostgreSQL server is not running or accessible on port 5432. Please ensure PostgreSQL is running (e.g. `brew services start postgresql@14`).") from q_err
                if "ollama" in err_str or "11434" in err_str or ("ollama" in canonical_model.lower() and "connection refused" in err_str):
                    raise RuntimeError(f"Local LLM service failure ({canonical_model}): Local Ollama server is not running or accessible. Please start Ollama on your machine (http://localhost:11434).") from q_err
                bot_response = "Empty Response"

            # If vector store yields no matching nodes (LlamaIndex returns "Empty Response"), fall back to LLM router
            if not bot_response or bot_response.strip().lower() == "empty response":
                bot_response = generate_llm_response(prompt=effective_query, model_id=target_llm, system_prompt=prompt, disable_thinking=disable_thinking)

            source_documents = []
            if response and hasattr(response, 'source_nodes'):
                source_documents = _extract_source_documents([node.node.metadata for node in response.source_nodes])
        else:
            google_store_id = project.external_store_id if project and project.external_store_id else store_id
            target_model = getattr(project, 'llm_model', 'gemini/gemini-2.5-flash-lite') if project else 'gemini/gemini-2.5-flash-lite'
            bot_response = gfs.ask_store_question(
                google_store_id,
                effective_query,
                system_prompt=effective_system_prompt,
                model=target_model
            )
            source_documents = []

        # Handle SSE Streaming response
        if is_stream:
            from django.http import StreamingHttpResponse
            from .llm_router import stream_llm_response
            def rag_sse_stream():
                full_text_parts = []
                system_instruction = effective_system_prompt
                augmented_prompt = effective_query
                if source_documents:
                    augmented_prompt = f"Context documents: {', '.join(source_documents)}\n\nQuery: {effective_query}"

                for chunk_event in stream_llm_response(prompt=augmented_prompt, model_id=target_llm, system_prompt=system_instruction, disable_thinking=getattr(project, 'disable_thinking', False) if project else False):
                    try:
                        raw_data = chunk_event.replace("data: ", "").strip()
                        parsed = json.loads(raw_data)
                        if "token" in parsed:
                            full_text_parts.append(parsed["token"])
                    except Exception:
                        pass
                    yield chunk_event

                final_text = "".join(full_text_parts) if full_text_parts else bot_response
                elapsed = round(time.time() - start_time, 2)
                _save_chat_messages(project, request.user, session_id, query, final_text, system_prompt_used=prompt_log)

                # Enqueue telemetry trace asynchronously
                try:
                    from src.apps.telemetry.instrumentation.buffer import enqueue_trace
                    chunks_payload = [{"source": s, "text": s} for s in source_documents] if source_documents else []
                    enqueue_trace({
                        "project": project,
                        "session_id": session_id,
                        "trace_id": f"trace_{uuid.uuid4().hex[:16]}",
                        "user_query": query,
                        "response_text": final_text,
                        "status": "SUCCESS",
                        "turn_count": 1,
                        "latency_ms": max(1, int(elapsed * 1000)),
                        "retrieved_chunks": chunks_payload,
                    })
                except Exception as trace_exc:
                    logger.warning("Failed to enqueue streaming telemetry trace: %s", trace_exc)

                final_payload = json.dumps({
                    "done": True,
                    "sources": source_documents,
                    "citations": source_documents,
                    "response_time": f"{elapsed:.2f}s",
                    "response_time_seconds": elapsed
                })
                yield f"data: {final_payload}\n\n"

            return StreamingHttpResponse(rag_sse_stream(), content_type="text/event-stream")

        # Convert markdown to HTML
        bot_response_html = markdown.markdown(bot_response)
        
        elapsed_seconds = round(time.time() - start_time, 2)
        response_time_str = f"{elapsed_seconds:.2f}s"
        
        # Store in database
        bot_msg = _save_chat_messages(project, request.user, session_id, query, bot_response, bot_response_html, system_prompt_used=prompt_log)

        # Enqueue telemetry trace asynchronously
        try:
            from src.apps.telemetry.instrumentation.buffer import enqueue_trace
            chunks_payload = [{"source": s, "text": s} for s in source_documents] if source_documents else []
            enqueue_trace({
                "project": project,
                "session_id": session_id,
                "trace_id": f"trace_{uuid.uuid4().hex[:16]}",
                "user_query": query,
                "response_text": bot_response,
                "status": "SUCCESS",
                "turn_count": 1,
                "latency_ms": max(1, int(elapsed_seconds * 1000)),
                "retrieved_chunks": chunks_payload,
            })
        except Exception as trace_exc:
            logger.warning("Failed to enqueue telemetry trace: %s", trace_exc)
        
        return JsonResponse({
            'message_id': str(bot_msg.id) if bot_msg else '',
            'conversation_id': session_id,
            'user_message': query,
            'bot_response': bot_response,
            'response': bot_response,
            'bot_response_html': bot_response_html,
            'source_documents': source_documents,
            'response_time': response_time_str,
            'response_time_seconds': elapsed_seconds,
        })
    
    except Exception as e:
        import traceback
        traceback.print_exc()

        try:
            from src.apps.telemetry.instrumentation.buffer import enqueue_trace
            if 'project' in locals() and project:
                enqueue_trace({
                    "project": project,
                    "session_id": session_id if 'session_id' in locals() else 'error_session',
                    "trace_id": f"trace_{uuid.uuid4().hex[:16]}",
                    "user_query": query if 'query' in locals() else "",
                    "response_text": "",
                    "status": "ERROR",
                    "latency_ms": max(1, int((time.time() - start_time) * 1000)),
                    "error_details": traceback.format_exc(),
                })
        except Exception as trace_exc:
            logger.warning("Failed to enqueue error telemetry trace: %s", trace_exc)

        err_msg = str(e)
        err_lower = err_msg.lower()
        if "5432" in err_lower or "psycopg" in err_lower or "postgresql" in err_lower:
            err_msg = "⚠️ PostgreSQL database connection failure: PostgreSQL server is not running or accessible on port 5432. Please ensure PostgreSQL is running (e.g. `brew services start postgresql@14`)."
        elif "ollama" in err_lower or "11434" in err_lower:
            err_msg = "⚠️ Local Ollama server is not running or accessible. Please start Ollama on your machine (http://localhost:11434) and try again."
        return JsonResponse({'error': err_msg}, status=500)


@require_http_methods(["POST"])
@csrf_exempt
def chat_submit(request):
    """
    Handle HTMX/form chat submissions and return rendered HTML partials.
    Supports local, postgres, and google-backed projects.
    """
    start_time = time.time()
    # Standard POST or JSON extraction
    if request.content_type == "application/json":
        try:
            data = json.loads(request.body)
        except Exception:
            data = {}
    else:
        data = request.POST

    store_id = data.get("store_id")
    query = data.get("query")
    system_prompt = data.get("system_prompt", "")
    additional_instructions = data.get("additional_instructions", "") or data.get("additional_prompt", "")
    api_instructions_parts = []
    if additional_instructions and str(additional_instructions).strip():
        api_instructions_parts.append(str(additional_instructions).strip())
    if system_prompt and str(system_prompt).strip() and str(system_prompt).strip() != str(additional_instructions).strip():
        api_instructions_parts.append(str(system_prompt).strip())
    api_instructions = "\n".join(api_instructions_parts)

    if not store_id or not query:
        from django.http import HttpResponse
        return HttpResponse("Missing store_id or query", status=400)

    # Look up project
    project = Project.objects.filter(project_id=store_id).first()

    if not _user_can_access_project(project, request.user, store_id=store_id):
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden("Forbidden")

    from .prompt_service import compose_rag_prompts
    effective_system_prompt, effective_query, prompt_log = compose_rag_prompts(
        project=project,
        query=query,
        api_instructions=api_instructions,
        store_id=store_id
    )

    # Query the appropriate backend
    try:
        # Pre-Retrieval Intent Classification & Disambiguation
        from .intent_service import classify_query_intent
        target_llm = getattr(project, 'llm_model', 'gemini-2.5-flash-lite') if project else 'gemini-2.5-flash-lite'
        intent_model = target_llm if not ("gemma" in str(target_llm).lower() or ":" in str(target_llm)) else "gemini-2.5-flash-lite"
        intent_result = classify_query_intent(query, model_id=intent_model)

        if not intent_result.get('requires_retrieval', True) and intent_result.get('response'):
            bot_response = intent_result['response']
            source_documents = []
        elif store_id.startswith("local_"):
            rag_engine = get_rag_engine(store_id)
            bot_response = rag_engine.query(effective_query, system_prompt=effective_system_prompt)
            source_documents = _extract_source_documents(bot_response.get("source_nodes", [])) if isinstance(bot_response, dict) else []
            if isinstance(bot_response, dict):
                bot_response = bot_response.get("response", "Error generating response.")
        elif store_id.startswith("rag_") or store_id.startswith("postgres_") or (project and project.storage_type == "postgres"):
            from llama_index.core import VectorStoreIndex, Settings
            from llama_index.embeddings.google import GeminiEmbedding
            from src.apps.documents.services import get_vector_store
            from .llm_router import generate_llm_response, normalize_model_id
            import os
            
            vector_store = get_vector_store(store_id)
            embed_model = GeminiEmbedding(
                model_name="models/gemini-embedding-001",
                api_key=os.getenv("GOOGLE_API_KEY")
            )
            target_llm = getattr(project, 'llm_model', 'gemini/gemini-2.5-flash-lite') if project else 'gemini/gemini-2.5-flash-lite'
            disable_thinking = getattr(project, 'disable_thinking', False) if project else False
            canonical_model = normalize_model_id(target_llm)

            try:
                from llama_index.llms.litellm import LiteLLM
                litellm_kwargs = {
                    "model": canonical_model,
                    "temperature": 0.2,
                    "timeout": 60.0,
                }
                if disable_thinking and any(k in canonical_model.lower() for k in ["gemma", "deepseek", "mlx"]):
                    litellm_kwargs["additional_kwargs"] = {"thinking": False}
                llm = LiteLLM(**litellm_kwargs)
            except Exception:
                from llama_index.llms.google_genai import GoogleGenAI
                llm = GoogleGenAI(model=target_llm, api_key=os.getenv("GOOGLE_API_KEY"))

            from llama_index.core.embeddings import BaseEmbedding
            from llama_index.core.llms import LLM
            if isinstance(embed_model, BaseEmbedding):
                Settings.embed_model = embed_model
            if isinstance(llm, LLM):
                Settings.llm = llm
            
            index = VectorStoreIndex.from_vector_store(vector_store, embed_model=embed_model)
            mode = getattr(project, 'response_mode', 'compact') if project else 'compact'
            query_engine = index.as_query_engine(llm=llm, response_mode=mode)
            
            from .services import generate_adaptive_hyde_passage
            use_hyde = bool(project and getattr(project, 'use_hyde', False))
            if use_hyde:
                hyde_passage = generate_adaptive_hyde_passage(query, model_id=target_llm, disable_thinking=disable_thinking)
                engine_query_text = f"System Context: {effective_system_prompt}\n\nQuery: {effective_query}\n\nReference Context: {hyde_passage}"
            else:
                engine_query_text = f"System Context: {effective_system_prompt}\n\nQuery: {effective_query}"

            prompt = effective_system_prompt
            response = None
            try:
                response = query_engine.query(engine_query_text)
                bot_response = str(response)
            except Exception as q_err:
                err_str = str(q_err).lower()
                if "5432" in err_str or "psycopg" in err_str:
                    raise RuntimeError("PostgreSQL database connection failure: PostgreSQL server is not running or accessible on port 5432. Please ensure PostgreSQL is running (e.g. `brew services start postgresql@14`).") from q_err
                if "ollama" in err_str or "11434" in err_str or ("ollama" in canonical_model.lower() and "connection refused" in err_str):
                    raise RuntimeError(f"Local LLM service failure ({canonical_model}): Local Ollama server is not running or accessible. Please start Ollama on your machine (http://localhost:11434).") from q_err
                bot_response = "Empty Response"

            if not bot_response or bot_response.strip().lower() == "empty response":
                from .llm_router import generate_llm_response
                bot_response = generate_llm_response(prompt=effective_query, model_id=target_llm, system_prompt=prompt, disable_thinking=disable_thinking)

            source_documents = []
            if response and hasattr(response, "source_nodes"):
                source_documents = _extract_source_documents([node.node.metadata for node in response.source_nodes])
        else:
            google_store_id = project.external_store_id if project and project.external_store_id else store_id
            bot_response = gfs.ask_store_question(
                google_store_id,
                effective_query,
                system_prompt=effective_system_prompt
            )
            source_documents = []

        # Convert markdown to HTML
        bot_response_html = markdown.markdown(bot_response)

        elapsed_seconds = round(time.time() - start_time, 2)
        response_time_str = f"{elapsed_seconds:.2f}s"

        # Append source attribution if we have sources
        sources_meta = ""
        if source_documents:
            sources_meta += f'<div class="mt-2 text-xs text-gray-500"><strong>Sources:</strong> {", ".join(source_documents)}</div>'
        sources_meta += f'<div class="mt-1 text-xs text-gray-400 font-mono">⏱️ Response Time: {response_time_str}</div>'
        bot_response_html += sources_meta

        # Store in database if user is authenticated
        if request.user.is_authenticated:
            from django.db import transaction
            with transaction.atomic():
                ChatMessage.objects.create(
                    project=project,
                    user=request.user,
                    message_type="user",
                    content=query
                )
                ChatMessage.objects.create(
                    project=project,
                    user=request.user,
                    message_type="assistant",
                    content=bot_response,
                    response_html=bot_response_html,
                    system_prompt_used=prompt_log
                )

        # Enqueue telemetry trace asynchronously
        try:
            from src.apps.telemetry.instrumentation.buffer import enqueue_trace
            elapsed_ms = max(1, int((time.time() - start_time) * 1000))
            chunks_payload = [{"source": s, "text": s} for s in source_documents] if 'source_documents' in locals() and source_documents else []
            enqueue_trace({
                "project": project,
                "session_id": f"session_{project.project_id}" if project else "default_session",
                "trace_id": f"trace_{uuid.uuid4().hex[:16]}",
                "user_query": query,
                "response_text": bot_response,
                "status": "SUCCESS",
                "turn_count": 1,
                "latency_ms": elapsed_ms,
                "retrieved_chunks": chunks_payload,
            })
        except Exception as trace_exc:
            logger.warning("Failed to enqueue chat_submit telemetry trace: %s", trace_exc)

        from django.http import HttpResponse
        
        user_html = render_to_string("partials/chat_message.html", {
            "sender": "user",
            "message": escape(query),
        })
        
        bot_html = render_to_string("partials/chat_message.html", {
            "sender": "bot",
            "message": bot_response_html,
        })

        return HttpResponse(user_html + bot_html)

    except Exception as e:
        import traceback
        traceback.print_exc()

        try:
            from src.apps.telemetry.instrumentation.buffer import enqueue_trace
            if 'project' in locals() and project:
                enqueue_trace({
                    "project": project,
                    "session_id": f"session_{project.project_id}",
                    "trace_id": f"trace_{uuid.uuid4().hex[:16]}",
                    "user_query": query if 'query' in locals() else "",
                    "response_text": "",
                    "status": "ERROR",
                    "latency_ms": max(1, int((time.time() - start_time) * 1000)),
                    "error_details": traceback.format_exc(),
                })
        except Exception as trace_exc:
            logger.warning("Failed to enqueue chat_submit error telemetry trace: %s", trace_exc)

        from django.http import HttpResponse
        return HttpResponse(f"Error: {str(e)}", status=500)


@require_http_methods(["POST"])
@csrf_exempt
def chatbot_feedback(request):
    """
    Ingest user feedback (thumbs up / thumbs down) for chat messages.
    Supports authentication via X-API-Key, Authorization: Bearer <key>, Basic Auth, or Session.
    """
    # Extract API Key from headers if provided
    api_key_value = request.META.get('HTTP_X_API_KEY')
    if not api_key_value and 'HTTP_AUTHORIZATION' in request.META:
        auth_header = request.META.get('HTTP_AUTHORIZATION', '').strip()
        if auth_header.startswith('Bearer ') or auth_header.startswith('Api-Key '):
            api_key_value = auth_header.split(' ', 1)[1].strip()

    # Programmatic fallback for Basic Authentication
    if not api_key_value and not getattr(request.user, 'is_authenticated', False) and 'HTTP_AUTHORIZATION' in request.META:
        import base64
        from django.contrib.auth import authenticate
        auth_header = request.META.get('HTTP_AUTHORIZATION', '')
        if auth_header.startswith('Basic '):
            try:
                encoded_credentials = auth_header.split(' ', 1)[1]
                decoded_credentials = base64.b64decode(encoded_credentials).decode('utf-8')
                username, password = decoded_credentials.split(':', 1)
                user = authenticate(username=username, password=password)
                if user is not None:
                    request.user = user
            except Exception:
                pass

    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON body'}, status=400)

    message_id = data.get('message_id')
    value = (data.get('value') or '').lower().strip()
    conversation_id = data.get('conversation_id', '')
    customer_id = str(data.get('customer_id', '') or '')
    timestamp_str = data.get('timestamp')
    store_id = (
        data.get('store_id')
        or data.get('project_id')
        or request.GET.get('store_id')
        or request.GET.get('project_id')
        or request.META.get('HTTP_X_STORE_ID')
        or request.META.get('HTTP_X_PROJECT_ID')
    )

    if not message_id:
        return JsonResponse({'error': 'Missing required field: message_id'}, status=400)

    if value not in ['up', 'down']:
        return JsonResponse({'error': 'Invalid feedback value. Expected "up" or "down"'}, status=400)

    # Resolve project
    project = None
    if api_key_value:
        from src.apps.api.models import APIKey
        from django.utils import timezone
        api_key_obj = APIKey.objects.filter(key=api_key_value, is_active=True).select_related('user', 'project').first()
        if not api_key_obj:
            return JsonResponse({'error': 'Invalid or inactive API key'}, status=401)
        if api_key_obj.project:
            project = api_key_obj.project
            if store_id and project.project_id != store_id:
                return JsonResponse({'error': 'API key is not authorized for this project'}, status=403)
        APIKey.objects.filter(id=api_key_obj.id).update(last_used_at=timezone.now())

    if not project and store_id:
        project = Project.objects.filter(project_id=store_id).first()

    # Fallback: check if message_id exists in ChatMessage to get its project
    if not project and str(message_id).isdigit():
        msg_obj = ChatMessage.objects.filter(id=int(message_id)).select_related('project').first()
        if msg_obj:
            project = msg_obj.project

    # Fallback: if only 1 project exists in the system
    if not project:
        projects_count = Project.objects.count()
        if projects_count == 1:
            project = Project.objects.first()

    if not project:
        if store_id:
            return JsonResponse({'error': f'Project "{store_id}" not found'}, status=404)
        return JsonResponse({'error': 'Could not identify target project. Please provide store_id or use a project-scoped API key.'}, status=400)

    # Extract query and reply if sent in payload
    user_query = (
        data.get('query')
        or data.get('user_message')
        or data.get('prompt')
        or data.get('question')
        or data.get('message')
        or ''
    )
    bot_reply = (
        data.get('reply')
        or data.get('response')
        or data.get('bot_response')
        or data.get('answer')
        or data.get('assistant_message')
        or ''
    )

    # 1. Fallback by numeric message_id
    if (not user_query or not bot_reply) and str(message_id).isdigit():
        msg_obj = ChatMessage.objects.filter(id=int(message_id)).first()
        if msg_obj:
            if not bot_reply and msg_obj.message_type == 'assistant':
                bot_reply = msg_obj.content
            elif not user_query and msg_obj.message_type == 'user':
                user_query = msg_obj.content
            if msg_obj.session_id:
                if not user_query:
                    umsg = ChatMessage.objects.filter(session_id=msg_obj.session_id, message_type='user', created_at__lte=msg_obj.created_at).order_by('-created_at').first()
                    if umsg:
                        user_query = umsg.content
                if not bot_reply:
                    bmsg = ChatMessage.objects.filter(session_id=msg_obj.session_id, message_type='assistant', created_at__gte=msg_obj.created_at).order_by('created_at').first()
                    if bmsg:
                        bot_reply = bmsg.content

    # 2. Fallback by conversation_id
    if (not user_query or not bot_reply) and conversation_id:
        conv_msgs = ChatMessage.objects.filter(session_id=conversation_id).order_by('-created_at')
        for m in conv_msgs:
            if not bot_reply and m.message_type == 'assistant':
                bot_reply = m.content
            elif not user_query and m.message_type == 'user':
                user_query = m.content

    # 3. Fallback by message_id as session_id string
    if (not user_query or not bot_reply) and message_id:
        conv_msgs = ChatMessage.objects.filter(session_id=message_id).order_by('-created_at')
        for m in conv_msgs:
            if not bot_reply and m.message_type == 'assistant':
                bot_reply = m.content
            elif not user_query and m.message_type == 'user':
                user_query = m.content

    # 4. Fallback: most recent messages in this project
    if (not user_query or not bot_reply) and project:
        latest_msgs = ChatMessage.objects.filter(project=project).order_by('-created_at')[:4]
        for m in latest_msgs:
            if not bot_reply and m.message_type == 'assistant':
                bot_reply = m.content
            elif not user_query and m.message_type == 'user':
                user_query = m.content

    # Parse timestamp if given
    parsed_timestamp = None
    if timestamp_str:
        try:
            from django.utils.dateparse import parse_datetime
            parsed_timestamp = parse_datetime(timestamp_str)
        except Exception:
            pass

    from src.apps.chat.models import ChatFeedback
    feedback = ChatFeedback.objects.create(
        project=project,
        message_id=message_id,
        conversation_id=conversation_id,
        customer_id=customer_id,
        value=value,
        query=user_query,
        reply=bot_reply,
        timestamp=parsed_timestamp
    )

    return JsonResponse({
        'status': 'success',
        'feedback_id': feedback.id,
        'project_id': project.project_id,
        'message_id': feedback.message_id,
        'value': feedback.value,
        'query': feedback.query,
        'reply': feedback.reply,
        'created_at': feedback.created_at.isoformat()
    }, status=201)


