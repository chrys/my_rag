"""
Telemetry models for capturing RAG execution traces, spans, and qualitative annotations.
"""

import uuid
from django.db import models
from django.contrib.auth.models import User
from pgvector.django import VectorField
from src.apps.projects.models import Project


class RAGTraceLog(models.Model):
    """
    Represents an end-to-end execution trace of a RAG query (multi-turn reasoning,
    retrieval chunks, tool calls, token usage, and latency).
    """

    STATUS_CHOICES = [
        ("SUCCESS", "Success"),
        ("ERROR", "Error"),
        ("MAX_TURNS_EXCEEDED", "Max Turns Exceeded"),
        ("TIMED_OUT", "Timed Out"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="traces",
        help_text="The project this trace belongs to",
    )
    session_id = models.CharField(
        max_length=100,
        db_index=True,
        help_text="Session identifier for grouping multi-turn conversations",
    )
    trace_id = models.CharField(
        max_length=100,
        unique=True,
        db_index=True,
        help_text="Unique execution trace identifier",
    )
    user_query = models.TextField(help_text="Original user prompt / question")
    query_embedding = VectorField(
        dimensions=768,
        null=True,
        blank=True,
        help_text="pgvector embedding of the user query for semantic triage",
    )
    response_text = models.TextField(
        blank=True,
        default="",
        help_text="Final assistant generated response text",
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="SUCCESS",
        db_index=True,
        help_text="Execution outcome status",
    )
    turn_count = models.IntegerField(
        default=1,
        help_text="Number of reasoning/tool turns executed in this trace",
    )
    total_tokens = models.IntegerField(
        default=0,
        help_text="Total tokens consumed across all model calls",
    )
    prompt_tokens = models.IntegerField(
        default=0,
        help_text="Total input/prompt tokens consumed",
    )
    completion_tokens = models.IntegerField(
        default=0,
        help_text="Total output/generation tokens consumed",
    )
    latency_ms = models.IntegerField(
        default=0,
        help_text="End-to-end execution duration in milliseconds",
    )
    error_details = models.TextField(
        blank=True,
        default="",
        help_text="Exception message and Python traceback if status is not SUCCESS",
    )
    spans = models.JSONField(
        default=list,
        blank=True,
        help_text="Hierarchical JSON tree of execution spans for waterfall visualization",
    )
    retrieved_chunks = models.JSONField(
        default=list,
        blank=True,
        help_text="Array of retrieved context chunks with text, source, and scores",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["project", "-created_at"]),
            models.Index(fields=["session_id", "created_at"]),
            models.Index(fields=["status"]),
        ]

    def __str__(self) -> str:
        return f"Trace {self.trace_id[:16]} ({self.status}) - {self.user_query[:40]}"


class TraceAnnotation(models.Model):
    """
    Qualitative evaluation annotation (Open & Axial coding) attached to a trace or specific span.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trace = models.ForeignKey(
        RAGTraceLog,
        on_delete=models.CASCADE,
        related_name="annotations",
        help_text="The trace this annotation evaluates",
    )
    span_id = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="ID of the specific failed turn or span (first-failure point)",
    )
    reviewer = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="trace_annotations",
        help_text="Reviewing engineer who recorded this annotation",
    )
    open_coding_notes = models.TextField(
        blank=True,
        default="",
        help_text="Plain-language description of the observed failure mechanism",
    )
    axial_tags = models.JSONField(
        default=list,
        blank=True,
        help_text="List of selected axial taxonomy tags (e.g. ['hallucinated_tool_arg'])",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["trace", "-created_at"]),
        ]

    def __str__(self) -> str:
        return f"Annotation for {self.trace.trace_id[:12]} by {self.reviewer or 'anonymous'}"


class AxialTaxonomyTag(models.Model):
    """
    Represents an axial coding failure mode category (e.g., hallucinated_tool_arg).
    Can be scoped to a specific project or defined as a global system default.
    """

    DEFAULT_TAGS = [
        ("hallucinated_tool_arg", "Hallucinated Tool Argument", "Model fabricated a parameter or passed invalid data types to a tool."),
        ("ignored_system_prompt", "Ignored System Prompt", "Model violated explicit system instructions or behavioral constraints."),
        ("retrieval_miss", "Retrieval Miss", "Retrieval failed to find relevant context chunks present in the knowledge base."),
        ("infinite_loop_max_turns", "Infinite Loop / Max Turns", "Agent entered repetitive tool invocation loop until hitting turn limits."),
        ("context_truncation", "Context Truncation", "Relevant context was discarded or truncated due to token context limits."),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="axial_tags",
        null=True,
        blank=True,
        help_text="Project scope (null indicates a system default tag)",
    )
    name = models.CharField(
        max_length=100,
        db_index=True,
        help_text="Machine tag name (e.g. hallucinated_tool_arg)",
    )
    label = models.CharField(
        max_length=150,
        help_text="Human-readable display label",
    )
    description = models.TextField(
        blank=True,
        default="",
        help_text="Detailed failure mode description",
    )
    is_default = models.BooleanField(
        default=False,
        help_text="True for seeded system-wide tags",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.label} ({self.name})"

    @classmethod
    def seed_default_tags(cls, project=None) -> list["AxialTaxonomyTag"]:
        """
        Seeds default axial taxonomy tags for a project or as global defaults.
        """
        seeded = []
        for name, label, description in cls.DEFAULT_TAGS:
            tag, _ = cls.objects.get_or_create(
                project=project,
                name=name,
                defaults={
                    "label": label,
                    "description": description,
                    "is_default": True,
                },
            )
            seeded.append(tag)
        return seeded
