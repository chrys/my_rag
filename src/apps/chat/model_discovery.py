"""Cached model-discovery helper for Google Gemini and local Ollama models."""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List
import httpx
from django.core.cache import cache

try:
    from google import genai
except ImportError:
    genai = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

MODEL_DISCOVERY_CACHE_KEY = "my_rag:discovered_models:v1"
MODEL_DISCOVERY_TTL_SECONDS = 12 * 60 * 60  # 12 hours
OLLAMA_TAGS_URL = os.getenv("OLLAMA_TAGS_URL", "http://localhost:11434/api/tags")

STATIC_GEMINI_MODELS: List[Dict[str, Any]] = [
    {
        "id": "gemini-2.5-flash-lite",
        "display_name": "Gemini 2.5 Flash-Lite",
        "description": "Cheapest & fastest Gemini model for high-throughput RAG.",
        "is_local": False,
    },
    {
        "id": "gemini-3.5-flash-lite",
        "display_name": "Gemini 3.5 Flash-Lite",
        "description": "Next-gen lightweight Flash model with strong speed/quality balance.",
        "is_local": False,
    },
    {
        "id": "gemini-3.7-flash",
        "display_name": "Gemini 3.7 Flash",
        "description": "Hybrid reasoning and advanced retrieval synthesis model.",
        "is_local": False,
    },
]

STATIC_OLLAMA_MODELS: List[Dict[str, Any]] = [
    {
        "id": "gemma4:12b-mlx",
        "display_name": "gemma4:12b-mlx",
        "description": "Local Ollama 12B MLX model (offline private inference).",
        "is_local": True,
    },
    {
        "id": "gemma4:e4b-mlx",
        "display_name": "gemma4:e4b-mlx",
        "description": "Local Ollama balanced MLX model.",
        "is_local": True,
    },
    {
        "id": "gemma4:e2b-mlx",
        "display_name": "gemma4:e2b-mlx",
        "description": "Local Ollama ultra-fast edge MLX model.",
        "is_local": True,
    },
]


def _is_testing_env() -> bool:
    """Return True when running under DJANGO_ENV=testing."""
    return os.getenv("DJANGO_ENV", "").strip().lower() == "testing"


def _create_genai_client(api_key: str) -> Any:
    """Instantiate Google GenAI client for model listing."""
    if genai is None:
        raise RuntimeError("google-genai package is not installed")
    return genai.Client(api_key=api_key)


def _supports_generate_content(model_obj: Any) -> bool:
    """Return True if a GenAI model metadata object supports generateContent."""
    actions = (
        getattr(model_obj, "supported_actions", None)
        or getattr(model_obj, "supported_generation_methods", None)
        or []
    )
    if not actions:
        return True
    return any("generateContent" in str(action) for action in actions)


def _fetch_gemini_models(api_key: str) -> List[Dict[str, Any]]:
    """Query Google GenAI models.list() and filter to gemini-* models supporting generateContent."""
    if not api_key:
        return [dict(m) for m in STATIC_GEMINI_MODELS]

    try:
        client = _create_genai_client(api_key)
        discovered: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for model_obj in client.models.list():
            raw_name = str(getattr(model_obj, "name", "") or "")
            model_id = raw_name.removeprefix("models/").strip()
            if not model_id.startswith("gemini-"):
                continue
            if not _supports_generate_content(model_obj):
                continue
            if model_id in seen:
                continue
            seen.add(model_id)
            display_name = str(getattr(model_obj, "display_name", "") or model_id)
            description = str(getattr(model_obj, "description", "") or "").strip()
            discovered.append(
                {
                    "id": model_id,
                    "display_name": display_name,
                    "description": description or f"Google Gemini cloud model ({model_id}).",
                    "is_local": False,
                }
            )
        return discovered if discovered else [dict(m) for m in STATIC_GEMINI_MODELS]
    except Exception as exc:
        logger.warning("Gemini model discovery failed; falling back to static list: %s", exc)
        return [dict(m) for m in STATIC_GEMINI_MODELS]


def _fetch_ollama_models() -> List[Dict[str, Any]]:
    """Query local Ollama /api/tags with a 1s timeout, falling back to static gemma4 entries."""
    try:
        response = httpx.get(OLLAMA_TAGS_URL, timeout=1.0)
        if response.status_code != 200:
            return [dict(m) for m in STATIC_OLLAMA_MODELS]
        payload = response.json() or {}
        items = payload.get("models") or []
        discovered: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for item in items:
            name = str(item.get("name", "") or "").strip()
            if not name or name in seen:
                continue
            seen.add(name)
            details = item.get("details") or {}
            param_size = details.get("parameter_size") or ""
            family = details.get("family") or ""
            detail_parts = [p for p in [family, param_size] if p]
            desc = (
                f"Local Ollama model ({', '.join(detail_parts)})."
                if detail_parts
                else "Local Ollama model running on localhost:11434."
            )
            discovered.append(
                {
                    "id": name,
                    "display_name": name,
                    "description": desc,
                    "is_local": True,
                }
            )
        return discovered if discovered else [dict(m) for m in STATIC_OLLAMA_MODELS]
    except Exception:
        return [dict(m) for m in STATIC_OLLAMA_MODELS]


def discover_available_models(force_refresh: bool = False) -> List[Dict[str, Any]]:
    """Return cached list of Gemini cloud and local Ollama models with static fallbacks."""
    if _is_testing_env():
        return [dict(m) for m in STATIC_GEMINI_MODELS] + [dict(m) for m in STATIC_OLLAMA_MODELS]

    if not force_refresh:
        cached = cache.get(MODEL_DISCOVERY_CACHE_KEY)
        if isinstance(cached, list) and cached:
            return cached

    api_key = os.getenv("GOOGLE_API_KEY", "").strip() or os.getenv("GEMINI_API_KEY", "").strip()
    gemini_models = _fetch_gemini_models(api_key)
    ollama_models = _fetch_ollama_models()
    combined = gemini_models + ollama_models
    cache.set(MODEL_DISCOVERY_CACHE_KEY, combined, timeout=MODEL_DISCOVERY_TTL_SECONDS)
    return combined


def is_valid_gfs_model(model_id: str) -> bool:
    """Return True when model_id is a non-local Google Gemini model compatible with Google File Search."""
    if not model_id or not isinstance(model_id, str):
        return False
    clean = model_id.strip()
    if clean.startswith("gemini/"):
        clean = clean[len("gemini/"):]
    if "/" in clean or ":" in clean:
        return False
    return clean.startswith("gemini-")
