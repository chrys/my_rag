"""Unit tests for cached Gemini & Ollama model discovery and GFS validation."""

from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from django.core.cache import cache

from src.apps.chat import model_discovery
from src.apps.chat.llm_router import discover_available_models, is_valid_gfs_model


@pytest.fixture(autouse=True)
def _clear_discovery_cache():
    cache.clear()
    yield
    cache.clear()


def test_discover_returns_static_fallbacks_in_testing_env(monkeypatch):
    """In DJANGO_ENV=testing, discovery skips live network calls and returns static lists."""
    called = False

    def _boom(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("Should not call live SDK in testing env")

    monkeypatch.setattr(model_discovery, "_fetch_gemini_models", _boom)
    monkeypatch.setattr(model_discovery, "_fetch_ollama_models", _boom)

    models = discover_available_models()

    assert not called
    ids = [m["id"] for m in models]
    assert "gemini-2.5-flash-lite" in ids
    assert "gemma4:12b-mlx" in ids
    for m in models:
        assert {"id", "display_name", "description", "is_local"}.issubset(m.keys())


def test_discover_filters_gemini_models_and_merges_ollama(monkeypatch):
    """Live discovery keeps only gemini-* supporting generateContent and merges Ollama tags."""
    monkeypatch.setattr(model_discovery, "_is_testing_env", lambda: False)
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")

    fake_models = [
        SimpleNamespace(
            name="models/gemini-2.5-flash",
            display_name="Gemini 2.5 Flash",
            description="Fast multimodal model",
            supported_actions=["generateContent", "countTokens"],
        ),
        SimpleNamespace(
            name="models/gemini-embedding-001",
            display_name="Gemini Embedding",
            description="Embedding only",
            supported_actions=["embedContent"],
        ),
        SimpleNamespace(
            name="models/imagen-3.0",
            display_name="Imagen 3",
            description="Image gen",
            supported_actions=["generateImages"],
        ),
        SimpleNamespace(
            name="models/gemini-4.0-pro",
            display_name="Gemini 4.0 Pro",
            description="Next-gen reasoning",
            supported_generation_methods=["generateContent"],
        ),
    ]
    fake_client = MagicMock()
    fake_client.models.list.return_value = fake_models
    monkeypatch.setattr(model_discovery, "_create_genai_client", lambda api_key: fake_client)

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {
        "models": [
            {"name": "gemma4:12b-mlx", "details": {"parameter_size": "12B", "family": "gemma4"}},
            {"name": "qwen2.5:7b", "details": {"parameter_size": "7B", "family": "qwen2"}},
        ]
    }
    monkeypatch.setattr(model_discovery.httpx, "get", lambda *args, **kwargs: fake_resp)

    models = discover_available_models(force_refresh=True)
    by_id = {m["id"]: m for m in models}

    assert "gemini-2.5-flash" in by_id
    assert by_id["gemini-2.5-flash"]["is_local"] is False
    assert by_id["gemini-2.5-flash"]["description"] == "Fast multimodal model"

    assert "gemini-4.0-pro" in by_id
    assert "gemini-embedding-001" not in by_id
    assert "imagen-3.0" not in by_id

    assert "gemma4:12b-mlx" in by_id
    assert by_id["gemma4:12b-mlx"]["is_local"] is True
    assert "qwen2.5:7b" in by_id
    assert by_id["qwen2.5:7b"]["is_local"] is True


def test_discover_uses_cache_on_subsequent_calls(monkeypatch):
    """Second call returns cached result without re-querying APIs."""
    monkeypatch.setattr(model_discovery, "_is_testing_env", lambda: False)
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")

    call_count = {"gemini": 0, "ollama": 0}

    def _fake_gemini(api_key):
        call_count["gemini"] += 1
        return [{"id": "gemini-3.0-flash", "display_name": "Gemini 3.0 Flash", "description": "Cached", "is_local": False}]

    def _fake_ollama():
        call_count["ollama"] += 1
        return []

    monkeypatch.setattr(model_discovery, "_fetch_gemini_models", _fake_gemini)
    monkeypatch.setattr(model_discovery, "_fetch_ollama_models", _fake_ollama)

    first = discover_available_models()
    second = discover_available_models()

    assert first == second
    assert call_count["gemini"] == 1
    assert call_count["ollama"] == 1


def test_discover_falls_back_when_api_key_missing_or_offline(monkeypatch):
    """Falls back to static lists when GOOGLE_API_KEY is unset and Ollama times out."""
    monkeypatch.setattr(model_discovery, "_is_testing_env", lambda: False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    def _timeout(*args, **kwargs):
        raise TimeoutError("Ollama unreachable")

    monkeypatch.setattr(model_discovery.httpx, "get", _timeout)

    models = discover_available_models()
    ids = [m["id"] for m in models]

    assert "gemini-2.5-flash-lite" in ids
    assert "gemma4:12b-mlx" in ids


def test_is_valid_gfs_model():
    """Accepts any non-local gemini-* model and rejects local/non-Gemini models."""
    assert is_valid_gfs_model("gemini-2.5-flash-lite") is True
    assert is_valid_gfs_model("gemini-4.0-pro") is True
    assert is_valid_gfs_model("gemini/gemini-3.7-flash") is True
    assert is_valid_gfs_model("gemma4:12b-mlx") is False
    assert is_valid_gfs_model("ollama/llama3.3") is False
    assert is_valid_gfs_model("openai/gpt-4o") is False
    assert is_valid_gfs_model("") is False
