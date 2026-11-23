"""Unit tests for Sprint Nov-1 capabilities 2.5 (CRAG Gate) & 2.6 (Pre-Flight Groundedness)."""

from unittest.mock import MagicMock

import pytest

from src.apps.decisions.client import DecisionAnswer, DecisionResult
from src.apps.decisions.models import ProjectDecisionConfig
from src.apps.decisions.services import (
    evaluate_answer_groundedness,
    evaluate_crag_context_sufficiency,
    run_corrective_rag_loop,
    verify_or_regenerate_answer,
)
from src.apps.projects.models import Project


@pytest.mark.django_db
def test_crag_context_sufficiency_evaluates_exact_boolean_question():
    """RED: 2.5 evaluates noul sufficiency prompt and returns False below 0.70."""
    project = Project.objects.create(
        project_id="postgres_crag_1",
        display_name="CRAG Project",
        storage_type="postgres",
    )
    config = ProjectDecisionConfig.get_for_project(project)

    mock_client = MagicMock()
    mock_client.create_decision.return_value = DecisionResult(
        answers={"is_sufficient": DecisionAnswer(type="noul", noul=0.42, confidence=0.58)},
        latency_ms=110,
    )

    res = evaluate_crag_context_sufficiency(
        query="What is the SLA for Sev-1 incidents?",
        context_text="General company holiday calendar.",
        config=config,
        client=mock_client,
    )

    q_sent = mock_client.create_decision.call_args.kwargs["questions"]["is_sufficient"]
    assert q_sent["type"] == "noul"
    assert "Is the provided context sufficient to answer the user's query completely without extrapolation?" in q_sent["instructions"]
    assert res["sufficient"] is False
    assert res["probability"] == pytest.approx(0.42)


@pytest.mark.django_db
def test_run_corrective_rag_loop_rewrites_and_broadens_retrieval_when_insufficient():
    """RED: 2.5 performs 1-step rewrite + broadened re-retrieval when sufficiency < 0.70."""
    project = Project.objects.create(
        project_id="postgres_crag_2",
        display_name="CRAG Loop",
        storage_type="postgres",
    )
    config = ProjectDecisionConfig.get_for_project(project)

    initial_chunks = [{"source": "holiday.md", "text": "Office closed on Jan 1."}]
    rewritten_chunks = [{"source": "sla.md", "text": "Sev-1 incident response SLA is 15 minutes."}]

    mock_client = MagicMock()
    mock_client.create_decision.side_effect = [
        DecisionResult(answers={"is_sufficient": DecisionAnswer(type="noul", noul=0.35, confidence=0.65)}, latency_ms=110),
        DecisionResult(answers={"is_sufficient": DecisionAnswer(type="noul", noul=0.91, confidence=0.91)}, latency_ms=115),
    ]

    rewrite_fn = MagicMock(return_value="Sev-1 incident response SLA target minutes")
    retrieve_fn = MagicMock(return_value=rewritten_chunks)

    res = run_corrective_rag_loop(
        query="What is Sev-1 SLA?",
        chunks=initial_chunks,
        retrieve_fn=retrieve_fn,
        rewrite_query_fn=rewrite_fn,
        config=config,
        client=mock_client,
    )

    rewrite_fn.assert_called_once()
    retrieve_fn.assert_called_once_with("Sev-1 incident response SLA target minutes")
    assert res["rewritten"] is True
    assert res["sufficient"] is True
    assert len(res["chunks"]) == 2
    assert any("15 minutes" in c["text"] for c in res["chunks"])
    assert res["span"]["name"] == "decisions.crag_sufficiency_gate"


@pytest.mark.django_db
def test_run_corrective_rag_loop_invokes_web_fallback_when_enabled():
    """RED: 2.5 invokes optional web fallback if rewritten retrieval remains insufficient and flag is enabled."""
    project = Project.objects.create(
        project_id="postgres_crag_web",
        display_name="CRAG Web",
        storage_type="postgres",
    )
    config = ProjectDecisionConfig.get_for_project(project)
    config.enable_crag_web_fallback = True
    config.save()

    mock_client = MagicMock()
    mock_client.create_decision.side_effect = [
        DecisionResult(answers={"is_sufficient": DecisionAnswer(type="noul", noul=0.25, confidence=0.75)}, latency_ms=100),
        DecisionResult(answers={"is_sufficient": DecisionAnswer(type="noul", noul=0.40, confidence=0.60)}, latency_ms=105),
    ]

    web_fn = MagicMock(return_value=[{"source": "web:example.com", "text": "Latest standard specification."}])
    res = run_corrective_rag_loop(
        query="Latest 2026 RFC standard?",
        chunks=[{"source": "old.md", "text": "2020 draft."}],
        retrieve_fn=MagicMock(return_value=[]),
        rewrite_query_fn=MagicMock(return_value="2026 RFC standard specification"),
        web_search_fn=web_fn,
        config=config,
        client=mock_client,
    )

    web_fn.assert_called_once()
    assert res["web_fallback_used"] is True
    assert any("web:example.com" in c["source"] for c in res["chunks"])


@pytest.mark.django_db
def test_evaluate_answer_groundedness_checks_noul_and_citation_score():
    """RED: 2.6 evaluates is_grounded (noul) and citation_accuracy (0-4 score) in one pass."""
    project = Project.objects.create(
        project_id="postgres_ground_1",
        display_name="Groundedness Project",
        storage_type="postgres",
    )
    config = ProjectDecisionConfig.get_for_project(project)

    mock_client = MagicMock()
    mock_client.create_decision.return_value = DecisionResult(
        answers={
            "is_grounded": DecisionAnswer(type="noul", noul=0.92, confidence=0.92),
            "citation_accuracy": DecisionAnswer(type="score", score=3.4, confidence=0.88),
        },
        latency_ms=135,
    )

    res = evaluate_answer_groundedness(
        query="What is the rotation interval?",
        context_text="Keys rotate every 30 days.",
        answer_text="API keys must rotate every 30 days [security.md].",
        config=config,
        client=mock_client,
    )

    mock_client.create_decision.assert_called_once()
    assert res["passed"] is True
    assert res["grounded_prob"] == pytest.approx(0.92)
    assert res["citation_score"] == pytest.approx(3.4)


@pytest.mark.django_db
def test_verify_or_regenerate_answer_regenerates_once_then_abstains_if_still_ungrounded():
    """RED: 2.6 regenerates once on groundedness failure and abstains safely if still ungrounded."""
    project = Project.objects.create(
        project_id="postgres_ground_regen",
        display_name="Regen Project",
        storage_type="postgres",
    )
    config = ProjectDecisionConfig.get_for_project(project)

    # Case A: Pass 1 fails, Pass 2 succeeds
    mock_client_recover = MagicMock()
    mock_client_recover.create_decision.side_effect = [
        DecisionResult(
            answers={
                "is_grounded": DecisionAnswer(type="noul", noul=0.35, confidence=0.65),
                "citation_accuracy": DecisionAnswer(type="score", score=1.2, confidence=0.80),
            },
            latency_ms=140,
        ),
        DecisionResult(
            answers={
                "is_grounded": DecisionAnswer(type="noul", noul=0.90, confidence=0.90),
                "citation_accuracy": DecisionAnswer(type="score", score=3.2, confidence=0.85),
            },
            latency_ms=140,
        ),
    ]
    regen_fn = MagicMock(return_value="Strictly grounded answer: rotation is 30 days.")
    out_recover = verify_or_regenerate_answer(
        query="Rotation period?",
        context_text="Rotation is 30 days.",
        initial_answer="Rotation is 7 days and handled by Bob.",
        regenerate_fn=regen_fn,
        config=config,
        client=mock_client_recover,
    )
    regen_fn.assert_called_once()
    assert out_recover["status"] == "REGENERATED"
    assert "30 days" in out_recover["answer"]

    # Case B: Both attempts fail -> safe abstention
    mock_client_fail = MagicMock()
    mock_client_fail.create_decision.return_value = DecisionResult(
        answers={
            "is_grounded": DecisionAnswer(type="noul", noul=0.20, confidence=0.80),
            "citation_accuracy": DecisionAnswer(type="score", score=0.8, confidence=0.90),
        },
        latency_ms=140,
    )
    out_fail = verify_or_regenerate_answer(
        query="CEO salary?",
        context_text="Office lunch menu.",
        initial_answer="The CEO makes $10M.",
        regenerate_fn=MagicMock(return_value="Still ungrounded $10M."),
        config=config,
        client=mock_client_fail,
    )
    assert out_fail["status"] == "ABSTAINED"
    assert "could not verify" in out_fail["answer"].lower()


@pytest.mark.django_db
def test_master_switch_disabled_short_circuits_post_retrieval_gates():
    """RED: When config.is_enabled=False, 2.5 CRAG and 2.6 groundedness skip all API calls."""
    project = Project.objects.create(
        project_id="postgres_post_disabled",
        display_name="Disabled Post-Retrieval",
        storage_type="postgres",
    )
    config = ProjectDecisionConfig.get_for_project(project)
    config.is_enabled = False
    config.save()

    mock_client = MagicMock()
    chunks = [{"source": "doc.md", "text": "Content"}]

    suff = evaluate_crag_context_sufficiency("Query?", "Content", config=config, client=mock_client)
    crag = run_corrective_rag_loop("Query?", chunks, retrieve_fn=MagicMock(), config=config, client=mock_client)
    grnd = evaluate_answer_groundedness("Query?", "Content", "Answer", config=config, client=mock_client)
    ver = verify_or_regenerate_answer("Query?", "Content", "Answer", config=config, client=mock_client)

    assert suff["sufficient"] is True
    assert crag["rewritten"] is False
    assert crag["span"]["status"] == "SKIPPED"
    assert grnd["passed"] is True
    assert ver["status"] == "SKIPPED"
    assert ver["span"]["status"] == "SKIPPED"
    assert ver["answer"] == "Answer"
    mock_client.create_decision.assert_not_called()
