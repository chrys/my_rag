"""Unit tests for Sprint Nov-1 capabilities 2.1 (Batch Metadata Tagging) & 2.2 (Chunk Quality Filter)."""

from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from llama_index.core.schema import Document as LlamaDocument, TextNode

from src.apps.decisions.client import DecisionAnswer, DecisionResult
from src.apps.decisions.models import ProjectDecisionConfig
from src.apps.decisions.services import (
    analyze_and_filter_document_chunks,
    extract_batch_taxonomy_metadata,
    filter_chunks_by_information_density,
)
from src.apps.documents.models import Document
from src.apps.documents.services import LlamaIndexIngestionPipeline
from src.apps.projects.models import Project


@pytest.mark.django_db
def test_extract_batch_taxonomy_metadata_returns_four_dimensions():
    """RED: 2.1 evaluates document_category, target_audience, sensitivity_level, applicable_jurisdiction in 1 pass."""
    project = Project.objects.create(
        project_id="postgres_ingest_1",
        display_name="Ingest Test",
        storage_type="postgres",
    )
    config = ProjectDecisionConfig.get_for_project(project)

    mock_client = MagicMock()
    mock_client.create_decision.return_value = DecisionResult(
        answers={
            "document_category": DecisionAnswer(type="choice", choice="policy", confidence=0.91),
            "target_audience": DecisionAnswer(type="choice", choice="all_employees", confidence=0.87),
            "sensitivity_level": DecisionAnswer(type="choice", choice="internal", confidence=0.82),
            "applicable_jurisdiction": DecisionAnswer(type="choice", choice="eu_gdpr", confidence=0.79),
        },
        latency_ms=145,
        transport="sdk",
    )

    tags = extract_batch_taxonomy_metadata(
        text="GDPR Employee Data Retention Policy effective across EU subsidiaries.",
        config=config,
        client=mock_client,
    )

    mock_client.create_decision.assert_called_once()
    questions_sent = mock_client.create_decision.call_args.kwargs["questions"]
    assert set(questions_sent.keys()) == {
        "document_category",
        "target_audience",
        "sensitivity_level",
        "applicable_jurisdiction",
    }
    assert tags == {
        "document_category": "policy",
        "target_audience": "all_employees",
        "sensitivity_level": "internal",
        "applicable_jurisdiction": "eu_gdpr",
    }


@pytest.mark.django_db
def test_filter_chunks_by_information_density_prunes_below_threshold():
    """RED: 2.2 drops boilerplate chunks < 2.2 and keeps substantive chunks >= 2.2."""
    project = Project.objects.create(
        project_id="postgres_ingest_2",
        display_name="Density Test",
        storage_type="postgres",
    )
    config = ProjectDecisionConfig.get_for_project(project)

    nodes = [
        TextNode(text="Copyright 2026 Acme Corp. All rights reserved. Page 1 of 12."),
        TextNode(text="Table of Contents: Section 1 ... 3, Section 2 ... 8"),
        TextNode(text="Encryption at rest uses AES-256-GCM with automated 90-day KMS key rotation."),
    ]

    mock_client = MagicMock()
    mock_client.create_decision.return_value = DecisionResult(
        answers={
            "chunk_0": DecisionAnswer(type="score", score=0.4, confidence=0.95),
            "chunk_1": DecisionAnswer(type="score", score=1.2, confidence=0.88),
            "chunk_2": DecisionAnswer(type="score", score=3.6, confidence=0.92),
        },
        latency_ms=130,
    )

    kept_nodes, stats = filter_chunks_by_information_density(nodes, config=config, client=mock_client)

    assert len(kept_nodes) == 1
    assert "AES-256-GCM" in kept_nodes[0].text
    assert stats["total_chunks"] == 3
    assert stats["kept_chunks"] == 1
    assert stats["dropped_chunks"] == 2
    assert stats["fallback_used"] is False


@pytest.mark.django_db
def test_filter_chunks_retains_highest_scoring_chunk_when_all_below_threshold():
    """RED: 2.2 retains the single highest-scoring chunk when every chunk scores < 2.2."""
    project = Project.objects.create(
        project_id="postgres_ingest_fallback",
        display_name="Fallback Test",
        storage_type="postgres",
    )
    config = ProjectDecisionConfig.get_for_project(project)

    nodes = [
        TextNode(text="Header: Confidential Draft"),
        TextNode(text="Brief note: Refer to onboarding wiki for laptop setup."),
        TextNode(text="Footer: Page 1"),
    ]

    mock_client = MagicMock()
    mock_client.create_decision.return_value = DecisionResult(
        answers={
            "chunk_0": DecisionAnswer(type="score", score=0.5, confidence=0.9),
            "chunk_1": DecisionAnswer(type="score", score=1.9, confidence=0.8),
            "chunk_2": DecisionAnswer(type="score", score=0.2, confidence=0.95),
        },
        latency_ms=120,
    )

    kept_nodes, stats = filter_chunks_by_information_density(nodes, config=config, client=mock_client)

    assert len(kept_nodes) == 1
    assert "onboarding wiki" in kept_nodes[0].text
    assert stats["fallback_used"] is True


@pytest.mark.django_db
def test_filter_chunks_batches_over_100_chunks():
    """RED: 2.2 splits >100 chunks into batches of <=100 per Decisions API call."""
    project = Project.objects.create(
        project_id="postgres_ingest_batch",
        display_name="Batch Test",
        storage_type="postgres",
    )
    config = ProjectDecisionConfig.get_for_project(project)

    nodes = [TextNode(text=f"Substantive technical rule number {i}.") for i in range(105)]

    def fake_create_decision(input_data, questions):
        return DecisionResult(
            answers={
                qid: DecisionAnswer(type="score", score=3.0, confidence=0.9)
                for qid in questions
            },
            latency_ms=100,
        )

    mock_client = MagicMock()
    mock_client.create_decision.side_effect = fake_create_decision

    kept_nodes, stats = filter_chunks_by_information_density(nodes, config=config, client=mock_client)

    assert mock_client.create_decision.call_count == 2
    assert len(kept_nodes) == 105
    assert stats["kept_chunks"] == 105


@pytest.mark.django_db
def test_analyze_and_filter_document_chunks_combines_2_1_and_2_2_in_single_pass():
    """RED: Combined ingestion evaluates 2.1 taxonomy + 2.2 chunk scores in 1 call and enriches node metadata."""
    project = Project.objects.create(
        project_id="postgres_ingest_combined",
        display_name="Combined Test",
        storage_type="postgres",
    )
    config = ProjectDecisionConfig.get_for_project(project)

    nodes = [
        TextNode(text="Page 1 of 5 - Confidential", metadata={"file_name": "security.md"}),
        TextNode(text="All API keys must rotate every 30 days under SOC2.", metadata={"file_name": "security.md"}),
    ]

    mock_client = MagicMock()
    mock_client.create_decision.return_value = DecisionResult(
        answers={
            "document_category": DecisionAnswer(type="choice", choice="policy", confidence=0.93),
            "target_audience": DecisionAnswer(type="choice", choice="engineering", confidence=0.89),
            "sensitivity_level": DecisionAnswer(type="choice", choice="confidential", confidence=0.91),
            "applicable_jurisdiction": DecisionAnswer(type="choice", choice="global", confidence=0.85),
            "chunk_0": DecisionAnswer(type="score", score=0.7, confidence=0.95),
            "chunk_1": DecisionAnswer(type="score", score=3.8, confidence=0.96),
        },
        latency_ms=155,
    )

    kept_nodes, taxonomy_meta, stats = analyze_and_filter_document_chunks(
        nodes,
        config=config,
        client=mock_client,
    )

    mock_client.create_decision.assert_called_once()
    assert len(kept_nodes) == 1
    assert kept_nodes[0].metadata["document_category"] == "policy"
    assert kept_nodes[0].metadata["target_audience"] == "engineering"
    assert kept_nodes[0].metadata["sensitivity_level"] == "confidential"
    assert kept_nodes[0].metadata["applicable_jurisdiction"] == "global"
    assert kept_nodes[0].metadata["file_name"] == "security.md"
    assert taxonomy_meta["document_category"] == "policy"
    assert stats["dropped_chunks"] == 1


@pytest.mark.django_db
def test_pipeline_and_upload_persist_taxonomy_metadata_and_prune_chunks(client, tmp_path):
    """RED: Postgres upload via LlamaIndexIngestionPipeline indexes filtered enriched chunks and updates Document.custom_metadata."""
    project = Project.objects.create(
        project_id="postgres_upload_decisions",
        display_name="Postgres Upload",
        storage_type="postgres",
    )
    sample_file = tmp_path / "policy.txt"
    sample_file.write_text("Boilerplate header.\n\nDetailed incident response SLA is 15 minutes.", encoding="utf-8")

    mock_decisions_client = MagicMock()
    mock_decisions_client.create_decision.return_value = DecisionResult(
        answers={
            "document_category": DecisionAnswer(type="choice", choice="sop_manual", confidence=0.90),
            "target_audience": DecisionAnswer(type="choice", choice="engineering", confidence=0.85),
            "sensitivity_level": DecisionAnswer(type="choice", choice="internal", confidence=0.88),
            "applicable_jurisdiction": DecisionAnswer(type="choice", choice="global", confidence=0.82),
            "chunk_0": DecisionAnswer(type="score", score=1.0, confidence=0.90),
            "chunk_1": DecisionAnswer(type="score", score=3.5, confidence=0.95),
        },
        latency_ms=140,
    )

    doc_0 = LlamaDocument(text="Page 1 footer boilerplate")
    doc_1 = LlamaDocument(text="Incident response SLA is 15 minutes for Sev-1 outages.")

    with patch("src.apps.documents.services.GeminiEmbedding"), \
         patch("src.apps.documents.services.PGVectorStore.from_params"), \
         patch("src.apps.documents.services.VectorStoreIndex") as mock_index, \
         patch("src.apps.documents.services.SimpleDirectoryReader") as mock_reader, \
         patch("src.apps.documents.services.select_node_parser") as mock_parser_factory, \
         patch("src.apps.decisions.services.get_decisions_client", return_value=mock_decisions_client), \
         patch("src.apps.documents.views.test_postgres_connection", return_value=(True, None)):

        mock_reader.return_value.load_data.return_value = [doc_0, doc_1]
        mock_parser = MagicMock()
        mock_parser.get_nodes_from_documents.return_value = [
            TextNode(text="Page 1 footer boilerplate", metadata={"file_name": "policy.txt"}),
            TextNode(text="Incident response SLA is 15 minutes for Sev-1 outages.", metadata={"file_name": "policy.txt"}),
        ]
        mock_parser_factory.return_value = mock_parser

        uploaded = SimpleUploadedFile("policy.txt", b"Incident response SLA is 15 minutes.", content_type="text/plain")
        resp = client.post(
            reverse("documents:upload", kwargs={"store_id": project.project_id}),
            data={"file": uploaded},
        )

    assert resp.status_code == 200
    mock_index.from_documents.assert_called_once()
    indexed_docs = mock_index.from_documents.call_args.args[0]
    assert len(indexed_docs) == 1
    assert "Sev-1 outages" in indexed_docs[0].text
    assert indexed_docs[0].metadata["document_category"] == "sop_manual"

    db_doc = Document.objects.get(project=project, document_name="policy.txt")
    assert db_doc.custom_metadata["document_category"] == "sop_manual"
    assert db_doc.custom_metadata["target_audience"] == "engineering"
    assert db_doc.custom_metadata["sensitivity_level"] == "internal"
    assert db_doc.custom_metadata["applicable_jurisdiction"] == "global"


@pytest.mark.django_db
def test_master_switch_disabled_short_circuits_ingestion_decisions():
    """RED: When config.is_enabled=False, 2.1 and 2.2 skip all Decisions API calls."""
    project = Project.objects.create(
        project_id="postgres_ingest_disabled",
        display_name="Disabled Ingest",
        storage_type="postgres",
    )
    config = ProjectDecisionConfig.get_for_project(project)
    config.is_enabled = False
    config.save()

    nodes = [TextNode(text="Page 1 footer"), TextNode(text="Substantive SLA")]
    mock_client = MagicMock()

    assert extract_batch_taxonomy_metadata("Sample text", config=config, client=mock_client) == {}
    kept, stats = filter_chunks_by_information_density(nodes, config=config, client=mock_client)
    assert len(kept) == 2
    assert stats["dropped_chunks"] == 0

    kept_all, meta_all, stats_all = analyze_and_filter_document_chunks(nodes, config=config, client=mock_client)
    assert len(kept_all) == 2
    assert meta_all == {}
    assert stats_all["kept_chunks"] == 2
    mock_client.create_decision.assert_not_called()
