# Chat & Retrieval Domain (`src/apps/chat`)

## Scope & Responsibilities
- Owns conversational RAG querying, pre-retrieval intent classification, Adaptive HyDE query transformation, system prompt composition/sandboxing, multi-provider LiteLLM routing, SSE streaming, and user feedback capture.
- Dispatches retrieval across `src/postgres_rag.py`, `src/local_rag.py`, and `src/google_file_search.py`, and emits execution traces to `src/apps/telemetry`.

## Domain Invariants
- **Pre-Retrieval Intent Routing:** Run queries through `intent_service.classify_query_intent` (fast regex heuristics under 5ms followed by LiteLLM classification) to short-circuit `GREETING_OR_CHITCHAT`, `CLARIFICATION_NEEDED`, and `OUT_OF_SCOPE` before triggering vector search.
- **Adaptive HyDE Transformation:** For `VECTOR_SEARCH` queries, `services.generate_adaptive_hyde_passage` classifies queries as `DIRECT_LOOKUP` (bypasses HyDE for exact SKUs, error codes, identifiers) or `CONCEPTUAL` (generates a hypothetical passage for embedding retrieval).
- **Prompt Hierarchy & Sandboxing:** Always compose prompts via `prompt_service.compose_rag_prompts`. Enforce Strategy A (Project Guardrails as Priority 1 over conditional Client Request Instructions as Priority 2) and Strategy C (sandbox runtime API instructions inside the user query envelope when `allow_api_custom_prompt` is enabled).
- **Unified LiteLLM Routing:** Route all model calls through `llm_router.py` (`normalize_model_id`, `generate_llm_response`, `stream_llm_response`) supporting `gemini/`, `openai/`, `anthropic/`, and local `ollama/` models, honoring `Project.disable_thinking` for local reasoning models.
- **Tenant & Session Isolation:** Scope `ChatMessage` and `ChatFeedback` records to the active `Project` and `session_id`, verifying user access before reading or mutating conversation history.

## Service & Module Interfaces
- `models.py`: `ChatMessage` (stores user/assistant messages, rendered HTML, retrieved `context_documents`, `system_prompt_used`, and `session_id`) and `ChatFeedback` (thumbs up/down ratings per message and project).
- `intent_service.py`: `IntentType` enum, `evaluate_fast_heuristics`, and `classify_query_intent`.
- `services.py`: `generate_adaptive_hyde_passage` for single-turn query routing and HyDE generation.
- `prompt_service.py`: `get_base_project_prompt` (ORM `SystemPrompt` with legacy `src/prompt_storage.py` fallback) and `compose_rag_prompts`.
- `llm_router.py`: Multi-provider LiteLLM normalization, synchronous completion, and streaming generators with Ollama fallback handling.
- `views.py` & `api_views.py`: Web chat views, SSE streaming (`chat_stream_view`), external REST chat endpoint (`chat`), feedback endpoints, and `ChatMessageViewSet`.

## Verification Commands
```bash
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/chat Testing/regression/test_api_custom_prompt_strategy.py -q --tb=short
```
