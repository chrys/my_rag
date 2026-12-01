"""Client wrapper for the Google Gemini Decisions API (`gemini-decision-1`)."""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

import httpx

try:
    from google import genai
except ImportError:
    genai = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

DECISION_MODEL_NAME = "gemini-decision-1"
DECISIONS_REST_URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
DEFAULT_DECISION_TIMEOUT_SECONDS = 15.0


@dataclass
class DecisionAnswer:
    """Normalized structured answer for a single Decisions API question."""

    type: str
    confidence: float = 0.0
    noul: Optional[float] = None
    choice: Optional[str] = None
    score: Optional[float] = None
    probabilities: Dict[str, float] = field(default_factory=dict)
    legend: Dict[str, str] = field(default_factory=dict)


@dataclass
class DecisionResult:
    """Normalized result container returned by `DecisionsAPIClient.create_decision`."""

    answers: Dict[str, DecisionAnswer] = field(default_factory=dict)
    latency_ms: int = 0
    transport: str = ""
    error: str = ""
    raw: Any = None


def _read_attr_or_key(obj: Any, key: str, default: Any = None) -> Any:
    """Safely extract attribute or dict key from SDK or JSON response objects."""
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _normalize_answer(raw_answer: Any) -> DecisionAnswer:
    """Convert an SDK Pydantic answer or REST dict into a `DecisionAnswer`."""
    ans_type = str(_read_attr_or_key(raw_answer, "type", "") or "").lower()
    noul_val = _read_attr_or_key(raw_answer, "noul")
    choice_val = _read_attr_or_key(raw_answer, "choice")
    score_val = _read_attr_or_key(raw_answer, "score")
    confidence_val = float(_read_attr_or_key(raw_answer, "confidence", 0.0) or 0.0)

    raw_probs = _read_attr_or_key(raw_answer, "probabilities") or {}
    probs = {str(k): float(v) for k, v in dict(raw_probs).items()}

    raw_legend = _read_attr_or_key(raw_answer, "legend") or {}
    legend = {str(k): str(v) for k, v in dict(raw_legend).items()}

    if not ans_type:
        if noul_val is not None:
            ans_type = "noul"
        elif choice_val is not None:
            ans_type = "choice"
        elif score_val is not None:
            ans_type = "score"

    return DecisionAnswer(
        type=ans_type,
        confidence=confidence_val,
        noul=float(noul_val) if noul_val is not None else None,
        choice=str(choice_val) if choice_val is not None else None,
        score=float(score_val) if score_val is not None else None,
        probabilities=probs,
        legend=legend,
    )


def _normalize_answers_map(raw_answers: Any) -> Dict[str, DecisionAnswer]:
    """Normalize a mapping of question IDs to raw answer objects."""
    if not isinstance(raw_answers, dict):
        return {}
    return {str(qid): _normalize_answer(ans) for qid, ans in raw_answers.items()}


def _coerce_decision_input(input_data: Any) -> Any:
    """Coerce plain key-value dicts (without a Content `type` discriminator) into structured text."""
    if isinstance(input_data, dict) and "type" not in input_data:
        parts = []
        for key, val in input_data.items():
            rendered = ", ".join(str(v) for v in val) if isinstance(val, (list, tuple)) else str(val)
            parts.append(f"[{str(key).upper()}]\n{rendered}")
        return "\n\n".join(parts)
    return input_data


def _coerce_decision_questions(questions: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize legacy `prompt`/`choices` keys to `instructions`/`criteria` expected by `google-genai`."""
    normalized: Dict[str, Any] = {}
    for qid, q in questions.items():
        if not isinstance(q, dict):
            normalized[qid] = q
            continue
        item = dict(q)
        if "prompt" in item and "instructions" not in item:
            item["instructions"] = item.pop("prompt")
        if "choices" in item and "criteria" not in item:
            item["criteria"] = item.pop("choices")
        normalized[qid] = item
    return normalized


class DecisionsAPIClient:
    """Wrapper around `gemini-decision-1` supporting SDK and v1beta REST transports."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = DECISION_MODEL_NAME,
        timeout: float = DEFAULT_DECISION_TIMEOUT_SECONDS,
    ) -> None:
        self._explicit_api_key = api_key is not None
        if api_key is not None:
            self.api_key = api_key.strip()
        else:
            self.api_key = (
                os.getenv("GOOGLE_API_KEY", "").strip()
                or os.getenv("GEMINI_API_KEY", "").strip()
            )
        self.model = model
        self.timeout = timeout

    def _call_via_sdk(self, input_data: Any, questions: Dict[str, Any]) -> tuple[Dict[str, DecisionAnswer], Any]:
        """Execute decision call using `google.genai.Client.decisions.create`."""
        sdk_client = genai.Client(
            api_key=self.api_key,
            http_options={"api_version": "v1beta"},
        )
        decisions_resource = getattr(sdk_client, "decisions", None)
        if decisions_resource is None or not hasattr(decisions_resource, "create"):
            raise AttributeError("Installed google-genai SDK does not expose client.decisions.create")

        response = decisions_resource.create(
            model=self.model,
            input=input_data,
            questions=questions,
        )
        raw_answers = _read_attr_or_key(response, "answers", {}) or {}
        return _normalize_answers_map(raw_answers), response

    def _call_via_rest(self, input_data: Any, questions: Dict[str, Any]) -> tuple[Dict[str, DecisionAnswer], Any]:
        """Execute decision call directly against the `v1beta/decisions` REST endpoint."""
        payload = {
            "model": self.model,
            "input": input_data,
            "questions": questions,
        }
        headers = {
            "x-goog-api-key": self.api_key,
            "Content-Type": "application/json",
        }
        response = httpx.post(
            DECISIONS_REST_URL,
            headers=headers,
            json=payload,
            timeout=self.timeout,
        )
        if response.status_code >= 400:
            raise RuntimeError(f"Decisions REST API error {response.status_code}: {response.text}")
        data = response.json()
        raw_answers = data.get("answers", {}) if isinstance(data, dict) else {}
        return _normalize_answers_map(raw_answers), data

    def create_decision(self, input_data: Any, questions: Dict[str, Any]) -> DecisionResult:
        """
        Evaluate structured `questions` against a shared `input_data` payload.

        Fails open gracefully when the API key is missing, disabled in testing, or an upstream error occurs.
        """
        if not questions:
            return DecisionResult(answers={}, latency_ms=0, transport="none")

        if not self._explicit_api_key:
            try:
                from django.conf import settings

                if getattr(settings, "configured", False) and not getattr(settings, "DECISIONS_LIVE_API_ENABLED", True):
                    return DecisionResult(answers={}, latency_ms=0, transport="disabled_in_test")
            except Exception:
                pass

        if not self.api_key:
            logger.warning("Skipping Gemini Decisions API call: GOOGLE_API_KEY/GEMINI_API_KEY is not set.")
            return DecisionResult(
                answers={},
                latency_ms=0,
                transport="none",
                error="Missing GOOGLE_API_KEY / GEMINI_API_KEY for Decisions API.",
            )

        started_at = time.perf_counter()
        norm_input = _coerce_decision_input(input_data)
        norm_questions = _coerce_decision_questions(questions)
        if genai is not None:
            try:
                answers, raw = self._call_via_sdk(norm_input, norm_questions)
                latency_ms = max(0, int((time.perf_counter() - started_at) * 1000))
                return DecisionResult(
                    answers=answers,
                    latency_ms=latency_ms,
                    transport="sdk",
                    raw=raw,
                )
            except AttributeError as sdk_missing_err:
                logger.debug("Falling back to Decisions REST API: %s", sdk_missing_err)
            except Exception as sdk_err:
                latency_ms = max(0, int((time.perf_counter() - started_at) * 1000))
                logger.warning("Gemini Decisions SDK call failed (failing open): %s", sdk_err)
                return DecisionResult(
                    answers={},
                    latency_ms=latency_ms,
                    transport="sdk",
                    error=str(sdk_err),
                )

        try:
            answers, raw = self._call_via_rest(norm_input, norm_questions)
            latency_ms = max(0, int((time.perf_counter() - started_at) * 1000))
            return DecisionResult(
                answers=answers,
                latency_ms=latency_ms,
                transport="rest",
                raw=raw,
            )
        except Exception as rest_err:
            latency_ms = max(0, int((time.perf_counter() - started_at) * 1000))
            logger.warning("Gemini Decisions REST call failed (failing open): %s", rest_err)
            return DecisionResult(
                answers={},
                latency_ms=latency_ms,
                transport="rest",
                error=str(rest_err),
            )


def get_decisions_client(api_key: Optional[str] = None) -> DecisionsAPIClient:
    """Factory returning a configured `DecisionsAPIClient` instance."""
    return DecisionsAPIClient(api_key=api_key)
