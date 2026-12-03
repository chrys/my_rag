"""
Dynamic LiteLLM Router for unified inference across model providers:
- Google Gemini Cloud API (gemini/gemini-2.5-flash-lite, gemini/gemini-3.7-flash)
- OpenAI (openai/gpt-4o, openai/gpt-4o-mini)
- Anthropic Claude (anthropic/claude-3-5-sonnet)
- Local Ollama (ollama/gemma4:12b-mlx, ollama/llama3.3)
- DeepSeek / Groq / Mistral
"""

import os
import json
import logging
import re
from typing import Any, Dict, Generator, Optional
import litellm
from src.apps.chat.model_discovery import discover_available_models, is_valid_gfs_model

logger = logging.getLogger(__name__)

# Configure LiteLLM global settings
litellm.drop_params = True
litellm.set_verbose = False

# Fix Pydantic 2.13+ forward reference issue in LiteLLM Message/Choices/ModelResponse
try:
    import litellm.types.utils as _litellm_utils
    from litellm.types.llms.openai import ChatCompletionReasoningSummaryTextBlock as _ReasoningBlock
    if not hasattr(_litellm_utils, "ChatCompletionReasoningSummaryTextBlock"):
        setattr(_litellm_utils, "ChatCompletionReasoningSummaryTextBlock", _ReasoningBlock)
    if hasattr(_litellm_utils, "Message"):
        _litellm_utils.Message.model_rebuild()
    if hasattr(_litellm_utils, "Choices"):
        _litellm_utils.Choices.model_rebuild()
    if hasattr(_litellm_utils, "ModelResponse"):
        _litellm_utils.ModelResponse.model_rebuild()
except Exception as _rebuild_err:
    logger.debug(f"LiteLLM model rebuild notice: {_rebuild_err}")

OLLAMA_ENDPOINT = os.getenv("OLLAMA_ENDPOINT", "http://localhost:11434/api/generate")



def normalize_model_id(model_id: str) -> str:
    """
    Normalize model identifiers into LiteLLM canonical provider/model format.
    """
    if not model_id:
        return "gemini/gemini-2.5-flash-lite"
    model_str = model_id.strip()
    if "/" in model_str:
        return model_str
    if model_str.startswith("gemini-") or model_str.startswith("models/"):
        return f"gemini/{model_str}"
    if ":" in model_str or "gemma" in model_str.lower() or "llama" in model_str.lower() or "mlx" in model_str.lower():
        return f"ollama/{model_str}"
    if model_str.startswith("gpt-") or model_str.startswith("o1") or model_str.startswith("o3"):
        return f"openai/{model_str}"
    if model_str.startswith("claude-"):
        return f"anthropic/{model_str}"
    return f"gemini/{model_str}"


def is_gemini_3_or_newer(model_id: str) -> bool:
    """Return True for Gemini 3+ models where explicit temperature < 1.0 or sampling params trigger warnings."""
    canonical = normalize_model_id(model_id).lower()
    model_name = canonical.split("/", 1)[-1].removeprefix("models/")
    match = re.match(r"^gemini-(\d+)", model_name)
    return bool(match and int(match.group(1)) >= 3)


def _build_completion_kwargs(
    prompt: str,
    model_id: str,
    system_prompt: str,
    temperature: float,
    max_tokens: int,
    disable_thinking: bool,
    extra_headers: Optional[Dict[str, Any]] = None,
    stream: bool = False,
    timeout: float = 60,
    response_format: Optional[Dict[str, Any]] = None,
) -> tuple[str, Dict[str, Any]]:
    """Build shared LiteLLM completion keyword arguments."""
    canonical_model = normalize_model_id(model_id)
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    kwargs: Dict[str, Any] = {
        "model": canonical_model,
        "messages": messages,
        "max_tokens": max_tokens,
        "timeout": timeout,
    }
    if not is_gemini_3_or_newer(canonical_model):
        kwargs["temperature"] = temperature
    if stream:
        kwargs["stream"] = True
    if response_format is not None:
        kwargs["response_format"] = response_format
    if disable_thinking and any(k in canonical_model.lower() for k in ["gemma", "deepseek", "mlx"]):
        kwargs["extra_body"] = {"thinking": False}
    if extra_headers:
        kwargs["extra_headers"] = extra_headers
    return canonical_model, kwargs


def generate_llm_response(
    prompt: str,
    model_id: str = "gemini-2.5-flash-lite",
    system_prompt: str = "",
    temperature: float = 0.2,
    max_tokens: int = 1024,
    disable_thinking: bool = False,
    extra_headers: Optional[Dict[str, Any]] = None,
    timeout: float = 60,
    response_format: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Generate synchronous response text using LiteLLM.
    """
    canonical_model, kwargs = _build_completion_kwargs(
        prompt=prompt,
        model_id=model_id,
        system_prompt=system_prompt,
        temperature=temperature,
        max_tokens=max_tokens,
        disable_thinking=disable_thinking,
        extra_headers=extra_headers,
        stream=False,
        timeout=timeout,
        response_format=response_format,
    )

    try:
        response = litellm.completion(**kwargs)
        if response and response.choices:
            return response.choices[0].message.content or ""
        return ""
    except Exception as exc:
        err_str = str(exc)
        is_ollama_model = canonical_model.startswith("ollama/") or ":" in canonical_model
        if is_ollama_model and any(k in err_str.lower() for k in ["ollama", "11434", "connection refused", "failed to connect"]):
            logger.error(f"Error invoking local Ollama model '{canonical_model}': {exc}")
            raise RuntimeError(
                f"Local LLM service failure ({canonical_model}): Local Ollama server is not running or accessible. Please start Ollama on your machine (http://localhost:11434)."
            ) from exc
        logger.error(f"Error invoking model '{canonical_model}': {exc}")
        raise exc


def stream_llm_response(
    prompt: str,
    model_id: str = "gemini-2.5-flash-lite",
    system_prompt: str = "",
    temperature: float = 0.2,
    max_tokens: int = 1024,
    disable_thinking: bool = False,
) -> Generator[str, None, None]:
    """
    Generator yielding SSE-formatted token chunks for streaming HTTP responses.
    """
    canonical_model, kwargs = _build_completion_kwargs(
        prompt=prompt,
        model_id=model_id,
        system_prompt=system_prompt,
        temperature=temperature,
        max_tokens=max_tokens,
        disable_thinking=disable_thinking,
        stream=True,
    )

    try:
        response_stream = litellm.completion(**kwargs)
        for chunk in response_stream:
            if chunk and chunk.choices and hasattr(chunk.choices[0], "delta"):
                delta = getattr(chunk.choices[0].delta, "content", None)
                if delta:
                    payload = json.dumps({"token": delta, "done": False})
                    yield f"data: {payload}\n\n"
    except Exception as exc:
        err_str = str(exc)
        logger.error(f"Streaming error on model '{canonical_model}': {exc}")
        is_ollama_model = canonical_model.startswith("ollama/") or ":" in canonical_model
        if is_ollama_model and any(k in err_str.lower() for k in ["ollama", "11434", "connection refused", "failed to connect"]):
            err_msg = f"Local LLM service failure ({canonical_model}): Local Ollama server is not running or accessible (http://localhost:11434)."
        else:
            err_msg = str(exc)
        err_payload = json.dumps({"error": err_msg, "done": True})
        yield f"data: {err_payload}\n\n"
