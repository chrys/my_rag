"""
Unit tests for Telemetry ORM models: RAGTraceLog, TraceAnnotation, AxialTaxonomyTag.
"""

import pytest
from django.contrib.auth.models import User
from src.apps.projects.models import Project
from src.apps.telemetry.models import RAGTraceLog, TraceAnnotation, AxialTaxonomyTag


@pytest.mark.django_db
class TestRAGTraceLogModel:
    """Test suite for RAGTraceLog."""

    def test_create_rag_trace_log_success(self):
        project = Project.objects.create(
            project_id="test_proj_telemetry_01",
            display_name="Telemetry Test Project",
            storage_type="local",
        )
        trace = RAGTraceLog.objects.create(
            project=project,
            session_id="session_123",
            trace_id="trace_abc_001",
            user_query="What is the refund policy?",
            response_text="The refund policy is 30 days.",
            status="SUCCESS",
            turn_count=2,
            total_tokens=150,
            prompt_tokens=100,
            completion_tokens=50,
            latency_ms=1250,
            spans=[
                {
                    "span_id": "span_root",
                    "parent_id": None,
                    "span_type": "QUERY",
                    "duration_ms": 1250,
                    "status": "SUCCESS",
                },
                {
                    "span_id": "span_tool_1",
                    "parent_id": "span_root",
                    "span_type": "TOOL_CALL",
                    "duration_ms": 200,
                    "status": "SUCCESS",
                },
            ],
            retrieved_chunks=[
                {
                    "doc_id": "doc_1",
                    "source": "terms.md",
                    "text": "Refunds are processed within 30 days.",
                    "score": 0.88,
                }
            ],
        )

        assert trace.id is not None
        assert trace.project == project
        assert trace.session_id == "session_123"
        assert trace.status == "SUCCESS"
        assert len(trace.spans) == 2
        assert len(trace.retrieved_chunks) == 1
        assert "trace_abc_001" in str(trace)

    def test_cascade_delete_with_project(self):
        project = Project.objects.create(
            project_id="test_proj_telemetry_02",
            display_name="Telemetry Cascade Project",
            storage_type="local",
        )
        trace = RAGTraceLog.objects.create(
            project=project,
            session_id="session_cascade",
            trace_id="trace_cascade_001",
            user_query="Hello",
        )
        assert RAGTraceLog.objects.filter(id=trace.id).exists()

        project.delete()
        assert not RAGTraceLog.objects.filter(id=trace.id).exists()


@pytest.mark.django_db
class TestTraceAnnotationModel:
    """Test suite for TraceAnnotation."""

    def test_create_annotation(self):
        project = Project.objects.create(
            project_id="test_proj_telemetry_03",
            display_name="Annotation Project",
            storage_type="local",
        )
        trace = RAGTraceLog.objects.create(
            project=project,
            session_id="session_ann",
            trace_id="trace_ann_001",
            user_query="Can I return an opened item?",
            status="ERROR",
            error_details="KeyError: 'item_status'",
        )
        user = User.objects.create_user(username="annotator_jane", password="securepassword123")

        annotation = TraceAnnotation.objects.create(
            trace=trace,
            span_id="span_tool_fail",
            reviewer=user,
            open_coding_notes="Model passed invalid item_id payload causing KeyError.",
            axial_tags=["hallucinated_tool_arg"],
        )

        assert annotation.id is not None
        assert annotation.trace == trace
        assert annotation.reviewer == user
        assert annotation.span_id == "span_tool_fail"
        assert annotation.axial_tags == ["hallucinated_tool_arg"]
        assert "trace_ann_001" in str(annotation)

    def test_cascade_delete_with_trace(self):
        project = Project.objects.create(
            project_id="test_proj_telemetry_04",
            display_name="Trace Delete Cascade",
            storage_type="local",
        )
        trace = RAGTraceLog.objects.create(
            project=project,
            session_id="session_del",
            trace_id="trace_del_001",
            user_query="Delete test",
        )
        annotation = TraceAnnotation.objects.create(
            trace=trace,
            open_coding_notes="To be deleted",
        )
        assert TraceAnnotation.objects.filter(id=annotation.id).exists()

        trace.delete()
        assert not TraceAnnotation.objects.filter(id=annotation.id).exists()


@pytest.mark.django_db
class TestAxialTaxonomyTagModel:
    """Test suite for AxialTaxonomyTag."""

    def test_seed_default_tags(self):
        project = Project.objects.create(
            project_id="test_proj_telemetry_05",
            display_name="Tag Seeding Project",
            storage_type="local",
        )
        seeded = AxialTaxonomyTag.seed_default_tags(project=project)
        assert len(seeded) == 5
        tag_names = [t.name for t in seeded]
        assert "hallucinated_tool_arg" in tag_names
        assert "ignored_system_prompt" in tag_names
        assert "retrieval_miss" in tag_names
        assert "infinite_loop_max_turns" in tag_names
        assert "context_truncation" in tag_names

        # Idempotence: calling again shouldn't duplicate
        second_call = AxialTaxonomyTag.seed_default_tags(project=project)
        assert len(second_call) == 5
        assert AxialTaxonomyTag.objects.filter(project=project).count() == 5

    def test_custom_project_tag_creation(self):
        project = Project.objects.create(
            project_id="test_proj_telemetry_06",
            display_name="Custom Tag Project",
            storage_type="local",
        )
        tag = AxialTaxonomyTag.objects.create(
            project=project,
            name="schema_version_mismatch",
            label="Schema Version Mismatch",
            description="Agent used v1 schema parameters on v2 tool endpoint.",
            is_default=False,
        )
        assert tag.id is not None
        assert tag.project == project
        assert tag.name == "schema_version_mismatch"
        assert "Schema Version Mismatch" in str(tag)
