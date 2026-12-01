"""Unit tests for DecisionsAPIClient (SDK + REST fallback + fail-open)."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from src.apps.decisions.client import (
    DECISION_MODEL_NAME,
    DECISIONS_REST_URL,
    DecisionAnswer,
    DecisionResult,
    DecisionsAPIClient,
)


def test_client_sdk_path_normalizes_noul_choice_score():
    """RED: SDK client.decisions.create normalizes noul, choice, and score answers."""
    mock_sdk_response = SimpleNamespace(
        answers={
            "is_override": SimpleNamespace(
                type="noul",
                noul=0.92,
                confidence=0.92,
            ),
            "category": SimpleNamespace(
                type="choice",
                choice="policy",
                confidence=0.88,
                probabilities={"policy": 0.88, "technical_doc": 0.12},
            ),
            "density": SimpleNamespace(
                type="score",
                score=3.45,
                confidence=0.75,
                probabilities={"0": 0.0, "1": 0.0, "2": 0.05, "3": 0.45, "4": 0.50},
                legend={"0": "Boilerplate", "3": "Substantive", "4": "High density"},
            ),
        }
    )

    mock_genai_client = MagicMock()
    mock_genai_client.decisions.create.return_value = mock_sdk_response

    with patch("src.apps.decisions.client.genai") as mock_genai:
        mock_genai.Client.return_value = mock_genai_client
        client = DecisionsAPIClient(api_key="test-key")
        result = client.create_decision(
            input_data="Sample policy document text",
            questions={
                "is_override": {"type": "noul", "instructions": "Override?"},
                "category": {
                    "type": "choice",
                    "instructions": "Category?",
                    "criteria": {"policy": "Policy", "technical_doc": "Tech"},
                },
                "density": {
                    "type": "score",
                    "instructions": "Density?",
                    "criteria": ["0", "1", "2", "3", "4"],
                },
            },
        )

    assert isinstance(result, DecisionResult)
    assert result.error == ""
    assert result.transport == "sdk"
    assert result.latency_ms >= 0

    mock_genai.Client.assert_called_once_with(
        api_key="test-key",
        http_options={"api_version": "v1beta"},
    )
    mock_genai_client.decisions.create.assert_called_once()
    call_kwargs = mock_genai_client.decisions.create.call_args.kwargs
    assert call_kwargs["model"] == DECISION_MODEL_NAME

    assert isinstance(result.answers["is_override"], DecisionAnswer)
    assert result.answers["is_override"].type == "noul"
    assert result.answers["is_override"].noul == pytest.approx(0.92)
    assert result.answers["is_override"].confidence == pytest.approx(0.92)

    assert result.answers["category"].type == "choice"
    assert result.answers["category"].choice == "policy"
    assert result.answers["category"].probabilities["policy"] == pytest.approx(0.88)

    assert result.answers["density"].type == "score"
    assert result.answers["density"].score == pytest.approx(3.45)
    assert result.answers["density"].legend["3"] == "Substantive"


def test_client_rest_fallback_when_sdk_decisions_missing():
    """RED: Falls back to httpx POST v1beta/decisions when SDK lacks .decisions."""
    mock_genai_client = SimpleNamespace()  # No .decisions attribute

    mock_http_response = MagicMock()
    mock_http_response.status_code = 200
    mock_http_response.json.return_value = {
        "answers": {
            "is_grounded": {"type": "noul", "noul": 0.85, "confidence": 0.85},
            "citation_accuracy": {
                "type": "score",
                "score": 3.1,
                "confidence": 0.8,
                "probabilities": {"3": 0.9, "4": 0.1},
                "legend": {"3": "Good", "4": "Exact"},
            },
        }
    }

    with patch("src.apps.decisions.client.genai") as mock_genai, patch(
        "src.apps.decisions.client.httpx.post", return_value=mock_http_response
    ) as mock_post:
        mock_genai.Client.return_value = mock_genai_client
        client = DecisionsAPIClient(api_key="rest-key")
        result = client.create_decision(
            input_data="Context + Answer",
            questions={
                "is_grounded": {"type": "noul", "instructions": "Grounded?"},
                "citation_accuracy": {
                    "type": "score",
                    "instructions": "Citations?",
                    "criteria": ["0", "1", "2", "3", "4"],
                },
            },
        )

    assert result.error == ""
    assert result.transport == "rest"
    mock_post.assert_called_once()
    args, kwargs = mock_post.call_args
    assert args[0] == DECISIONS_REST_URL
    assert kwargs["headers"]["x-goog-api-key"] == "rest-key"
    assert kwargs["json"]["model"] == DECISION_MODEL_NAME
    assert result.answers["is_grounded"].noul == pytest.approx(0.85)
    assert result.answers["citation_accuracy"].score == pytest.approx(3.1)


def test_client_fails_open_when_api_key_missing(monkeypatch):
    """RED: Missing GOOGLE_API_KEY and GEMINI_API_KEY returns empty DecisionResult without raising."""
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    client = DecisionsAPIClient(api_key="")
    result = client.create_decision(
        input_data="Hello",
        questions={"q1": {"type": "noul", "instructions": "Test?"}},
    )

    assert result.answers == {}
    assert "GOOGLE_API_KEY" in result.error


def test_client_fails_open_on_upstream_exception():
    """RED: Upstream SDK and REST errors fail open gracefully with error string."""
    mock_genai_client = MagicMock()
    mock_genai_client.decisions.create.side_effect = RuntimeError("429 Quota exceeded")

    with patch("src.apps.decisions.client.genai") as mock_genai:
        mock_genai.Client.return_value = mock_genai_client
        client = DecisionsAPIClient(api_key="test-key")
        result = client.create_decision(
            input_data="Hello",
            questions={"q1": {"type": "noul", "instructions": "Test?"}},
        )

    assert result.answers == {}
    assert "429 Quota exceeded" in result.error


def test_client_empty_questions_returns_empty_result():
    """RED: Passing no questions skips API calls and returns empty DecisionResult."""
    client = DecisionsAPIClient(api_key="test-key")
    result = client.create_decision(input_data="Hello", questions={})

    assert result.answers == {}
    assert result.error == ""


def test_client_coerces_dict_input_and_legacy_question_keys_to_genai_schema():
    """Dict inputs and legacy prompt/choices keys are coerced into valid google-genai Decisions schemas."""
    from google.genai._gaos import utils
    from google.genai._gaos.types.decisions import createdecisionrequest as req_types, question as q_types
    from typing import Dict

    mock_genai_client = MagicMock()
    mock_genai_client.decisions.create.return_value = SimpleNamespace(
        answers={
            "faithfulness": SimpleNamespace(
                type="choice",
                choice="grounded",
                confidence=0.95,
                probabilities={"grounded": 0.95, "hallucinated": 0.05},
            )
        }
    )

    with patch("src.apps.decisions.client.genai") as mock_genai:
        mock_genai.Client.return_value = mock_genai_client
        client = DecisionsAPIClient(api_key="test-key")
        res = client.create_decision(
            input_data={"question": "Q?", "context": "Doc", "answer": "A"},
            questions={
                "faithfulness": {
                    "type": "choice",
                    "prompt": "Grounded?",
                    "choices": {"grounded": "Yes", "hallucinated": "No"},
                }
            },
        )

    assert res.error == ""
    assert res.answers["faithfulness"].choice == "grounded"
    sent_kwargs = mock_genai_client.decisions.create.call_args.kwargs
    assert isinstance(sent_kwargs["input"], str)
    assert "[QUESTION]\nQ?" in sent_kwargs["input"]
    validated_input = utils.get_pydantic_model(sent_kwargs["input"], req_types.Input)
    validated_qs = utils.get_pydantic_model(sent_kwargs["questions"], Dict[str, q_types.Question])
    assert isinstance(validated_input, str)
    assert validated_qs["faithfulness"].instructions == "Grounded?"
