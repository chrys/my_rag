"""Unit tests for optional timeout and response_format kwargs on llm_router."""

from types import SimpleNamespace

from src.apps.chat.llm_router import generate_llm_response


def test_generate_llm_response_preserves_defaults(monkeypatch):
    """By default generate_llm_response uses timeout=60 and omits response_format."""
    captured = {}

    def _fake_completion(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))])

    monkeypatch.setattr("src.apps.chat.llm_router.litellm.completion", _fake_completion)

    out = generate_llm_response(prompt="Hello", model_id="openai/gpt-4o-mini")

    assert out == "ok"
    assert captured["timeout"] == 60
    assert "response_format" not in captured


def test_generate_llm_response_forwards_timeout_and_response_format(monkeypatch):
    """Passing timeout and response_format forwards them into litellm.completion."""
    captured = {}

    def _fake_completion(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"scores": {}}'))])

    monkeypatch.setattr("src.apps.chat.llm_router.litellm.completion", _fake_completion)

    out = generate_llm_response(
        prompt="Score these chunks",
        model_id="openai/gpt-4o-mini",
        temperature=0.0,
        timeout=8.0,
        response_format={"type": "json_object"},
    )

    assert out == '{"scores": {}}'
    assert captured["timeout"] == 8.0
    assert captured["response_format"] == {"type": "json_object"}
    assert captured["temperature"] == 0.0


def test_generate_llm_response_disable_thinking_on_local_gemma(monkeypatch):
    """disable_thinking=True attaches extra_body={'thinking': False} on local Gemma/MLX models."""
    captured = {}

    def _fake_completion(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"scores": {"0": 4}}'))])

    monkeypatch.setattr("src.apps.chat.llm_router.litellm.completion", _fake_completion)

    generate_llm_response(
        prompt="Score",
        model_id="ollama/gemma4:12b-mlx",
        disable_thinking=True,
        timeout=8.0,
        response_format={"type": "json_object"},
    )

    assert captured["extra_body"] == {"thinking": False}
    assert captured["timeout"] == 8.0
    assert captured["response_format"] == {"type": "json_object"}
