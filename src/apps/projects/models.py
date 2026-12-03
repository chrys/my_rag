"""
Project models for managing file search stores and projects
"""

import math

from django.db import models
from django.contrib.auth.models import User
from django.utils.safestring import mark_safe


def parse_hybrid_alpha(value) -> float:
    """Parse and validate Hybrid Search alpha within [0.0, 1.0]."""
    try:
        alpha = float(value)
        if math.isfinite(alpha) and 0.0 <= alpha <= 1.0:
            return alpha
    except (TypeError, ValueError):
        pass
    raise ValueError("Hybrid search alpha must be a finite number between 0.0 and 1.0.")


def parse_hybrid_sparse_top_k(value) -> int:
    """Parse and validate Hybrid Search sparse top-K within [1, 50]."""
    try:
        sparse_k = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Hybrid sparse top-K must be an integer between 1 and 50.") from exc
    if not (1 <= sparse_k <= 50):
        raise ValueError("Hybrid sparse top-K must be between 1 and 50.")
    return sparse_k


class Project(models.Model):
    """
    Represents a project/store for document indexing and retrieval.
    Can be backed by either Google File Search or local indexing.
    """
    
    STORAGE_TYPES = [
        ('local', 'Local'),
        ('google', 'Google File Search'),
        ('postgres', 'Postgres RAG'),
    ]
    
    # Identifiers
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='projects',
        null=True,
        blank=True,
        help_text="The user who owns this project"
    )
    project_id = models.CharField(
        max_length=255,
        unique=True,
        help_text="Unique project identifier (e.g., 'local_20250120_143000_my_project')"
    )
    display_name = models.CharField(
        max_length=255,
        help_text="Human-friendly name for the project"
    )
    
    # Storage configuration
    storage_type = models.CharField(
        max_length=20,
        choices=STORAGE_TYPES,
        default='local',
        help_text="Type of storage backend (local or Google File Search)"
    )
    external_store_id = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        help_text="ID from external service (e.g., Google Store ID)"
    )
    
    # Metadata
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    description = models.TextField(
        blank=True,
        help_text="Optional description of the project"
    )
    
    # Status
    is_active = models.BooleanField(
        default=True,
        help_text="Whether this project is active"
    )

    # Configuration Parameters
    embedding_model = models.CharField(
        max_length=100,
        choices=[
            ("models/gemini-embedding-001", "Gemini Embedding 001 (768-dim)"),
            ("gemini-1", "Gemini embedding 1"),
        ],
        default="models/gemini-embedding-001",
        help_text="Embedding model to use (cannot be changed after first source is indexed)."
    )
    llm_model = models.CharField(
        max_length=255,
        default="gemini/gemini-2.5-flash-lite",
        verbose_name="Model",
        help_text=mark_safe('LiteLLM model identifier used for synthesis, chat, and evaluation (e.g. <code>gemini/gemini-2.5-flash</code>, <code>anthropic/claude-3-5-sonnet</code>, <code>openai/gpt-4o-mini</code>, <code>ollama/gemma4:12b-mlx</code>). See <a href="https://models.litellm.ai/" target="_blank" style="color: #3b82f6; text-decoration: underline;">LiteLLM Model Directory</a>.')
    )
    disable_thinking = models.BooleanField(
        default=False,
        help_text="Disable reasoning/thinking mode for local Gemma models to accelerate response time."
    )
    custom_prompt = models.BooleanField(
        default=False,
        help_text="Whether to use a custom prompt"
    )
    allow_api_custom_prompt = models.BooleanField(
        default=False,
        help_text="Whether to allow the API to append additional instructions to the system prompt"
    )
    RESPONSE_MODE_CHOICES = [
        ("compact", "Compact (Fastest - Stuffs Context into 1 Call)"),
        ("refine", "Refine (Iterative - Thorough for Multi-Chunk Deep Analysis)"),
        ("tree_summarize", "Tree Summarize (Hierarchical Summary for Broad Queries)"),
    ]

    response_mode = models.CharField(
        max_length=50,
        choices=RESPONSE_MODE_CHOICES,
        default="compact",
        help_text="LlamaIndex response synthesis mode. 'Compact' maximizes speed and cuts LLM API calls."
    )
    use_hyde = models.BooleanField(
        default=False,
        help_text="Enable Adaptive HyDE (Hypothetical Document Embeddings)"
    )

    HYBRID_TEXT_SEARCH_CONFIG_CHOICES = [
        ("english", "English"),
        ("simple", "Simple (Language-Agnostic)"),
        ("greek", "Greek"),
        ("spanish", "Spanish"),
    ]

    enable_hybrid_search = models.BooleanField(
        default=False,
        help_text="Enable PostgreSQL Hybrid Search (dense vector + GIN full-text search with RRF).",
    )
    hybrid_search_alpha = models.FloatField(
        default=0.5,
        help_text="Weight between dense semantic rank (1.0) and sparse keyword rank (0.0) in RRF (0.0 to 1.0).",
    )
    hybrid_sparse_top_k = models.PositiveIntegerField(
        default=10,
        help_text="Candidate chunks fetched from PostgreSQL full-text search (1 to 50).",
    )
    hybrid_text_search_config = models.CharField(
        max_length=32,
        choices=HYBRID_TEXT_SEARCH_CONFIG_CHOICES,
        default="english",
        help_text="PostgreSQL FTS text search configuration dictionary.",
    )

    RERANKER_PROVIDER_CHOICES = [
        ("decisions", "Gemini Decisions API"),
        ("litellm", "LiteLLM JSON Judge"),
    ]

    enable_reranking = models.BooleanField(
        default=False,
        help_text="Enable Post-Retrieval Reranking over retrieved PostgreSQL candidate chunks.",
    )
    reranker_provider = models.CharField(
        max_length=32,
        choices=RERANKER_PROVIDER_CHOICES,
        default="decisions",
        help_text="Reranker backend provider: 'decisions' (gemini-decision-1) or 'litellm' (JSON judge).",
    )
    rerank_initial_top_k = models.PositiveIntegerField(
        default=15,
        help_text="Initial candidate chunks retrieved before reranking (3 to 50).",
    )
    rerank_top_n = models.PositiveIntegerField(
        default=5,
        help_text="Maximum top reranked chunks passed to CRAG and synthesis (1 to 20).",
    )
    rerank_min_score = models.FloatField(
        default=1.5,
        help_text="Minimum relevance score (0.0 to 4.0) to retain a chunk (top-1 always preserved as fallback).",
    )

    # Monitor Alerting Thresholds
    thumbs_down_spike_threshold = models.FloatField(
        default=20.0,
        help_text="Daily thumbs-down percentage threshold (0-100) above which a spike alert is triggered."
    )
    thumbs_down_min_daily_votes = models.PositiveIntegerField(
        default=5,
        help_text="Minimum total feedback votes in a UTC day required before triggering a thumbs-down spike alert."
    )

    # Statistics (denormalized for performance)
    document_count = models.IntegerField(
        default=0,
        help_text="Number of documents in this project"
    )
    last_indexed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When documents were last indexed"
    )
    
    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['storage_type', 'is_active']),
            models.Index(fields=['-created_at']),
        ]
    
    def clean(self):
        """
        Validate model fields before saving.
        """
        from django.core.exceptions import ValidationError
        super().clean()
        if self.storage_type == "local":
            raise ValidationError({
                "storage_type": "This functionality has not been implemented yet."
            })
        if self.storage_type == "google":
            from src.apps.chat.model_discovery import is_valid_gfs_model
            if not is_valid_gfs_model(self.llm_model):
                raise ValidationError({
                    "llm_model": "Only non-local Gemini models (gemini-*) are supported for Google File Search projects."
                })
            # GFS parameter locks
            self.use_hyde = False
            self.response_mode = "compact"
            self.embedding_model = "models/gemini-embedding-001"

        if not (0.0 <= float(self.thumbs_down_spike_threshold) <= 100.0):
            raise ValidationError({
                "thumbs_down_spike_threshold": "Spike threshold must be between 0 and 100."
            })
        if int(self.thumbs_down_min_daily_votes) < 1:
            raise ValidationError({
                "thumbs_down_min_daily_votes": "Minimum daily votes must be at least 1."
            })

        if not self.custom_prompt:
            self.allow_api_custom_prompt = False

        if self.storage_type != "postgres":
            self.enable_hybrid_search = False
            self.enable_reranking = False

        for field_name, validator in (
            ("hybrid_search_alpha", parse_hybrid_alpha),
            ("hybrid_sparse_top_k", parse_hybrid_sparse_top_k),
        ):
            try:
                validator(getattr(self, field_name))
            except ValueError as exc:
                raise ValidationError({field_name: str(exc)})

        allowed_fts_configs = {choice[0] for choice in self.HYBRID_TEXT_SEARCH_CONFIG_CHOICES}
        if self.hybrid_text_search_config not in allowed_fts_configs:
            raise ValidationError({
                "hybrid_text_search_config": "Hybrid text search config must be one of: english, simple, greek, spanish."
            })

        allowed_rerankers = {choice[0] for choice in self.RERANKER_PROVIDER_CHOICES}
        if self.reranker_provider not in allowed_rerankers:
            raise ValidationError({
                "reranker_provider": "Reranker provider must be one of: decisions, litellm."
            })

        try:
            rerank_init_k = int(self.rerank_initial_top_k)
        except (TypeError, ValueError):
            raise ValidationError({
                "rerank_initial_top_k": "Rerank initial top-K must be an integer between 3 and 50."
            })
        if not (3 <= rerank_init_k <= 50):
            raise ValidationError({
                "rerank_initial_top_k": "Rerank initial top-K must be between 3 and 50."
            })

        try:
            rerank_n = int(self.rerank_top_n)
        except (TypeError, ValueError):
            raise ValidationError({
                "rerank_top_n": "Rerank top-N must be an integer between 1 and 20."
            })
        if not (1 <= rerank_n <= 20):
            raise ValidationError({
                "rerank_top_n": "Rerank top-N must be between 1 and 20."
            })
        if rerank_n > rerank_init_k:
            raise ValidationError({
                "rerank_top_n": "Rerank top-N cannot exceed Rerank initial top-K."
            })

        try:
            min_score = float(self.rerank_min_score)
        except (TypeError, ValueError):
            raise ValidationError({
                "rerank_min_score": "Rerank min score must be a finite number between 0.0 and 4.0."
            })
        if not math.isfinite(min_score) or not (0.0 <= min_score <= 4.0):
            raise ValidationError({
                "rerank_min_score": "Rerank min score must be a finite number between 0.0 and 4.0."
            })

        if self.pk:
            original = Project.objects.filter(pk=self.pk).values("embedding_model", "document_count").first()
            if original and (original["document_count"] > 0 or self.document_count > 0):
                if original["embedding_model"] != self.embedding_model:
                    raise ValidationError({
                        "embedding_model": "Embedding model cannot be changed once documents are indexed."
                    })

    def save(self, *args, **kwargs):
        """
        Overridden to automatically generate a unique, backend-compliant project_id
        if it is left blank or empty (e.g., when created via the Django Admin).
        """
        if self.storage_type == "google":
            self.use_hyde = False
            self.response_mode = "compact"
            self.embedding_model = "models/gemini-embedding-001"
            if not self.external_store_id:
                try:
                    from src.google_file_search import create_file_search_store
                    self.external_store_id = create_file_search_store(display_name=self.display_name or "GFS Project")
                except Exception as e:
                    import logging
                    logging.getLogger(__name__).warning(f"Could not auto-provision GFS store during save: {e}")

        if not self.project_id:
            from datetime import datetime
            import time
            import uuid
            
            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            microseconds = int(time.time() * 1000000) % 1000000
            safe_name = (self.display_name or "project").lower().replace(' ', '_')[:30]
            rand_suffix = uuid.uuid4().hex[:6]
            
            prefix = self.storage_type or "local"
            self.project_id = f"{prefix}_{timestamp}_{microseconds}_{safe_name}_{rand_suffix}"
            
        if not self.custom_prompt:
            self.allow_api_custom_prompt = False

        if self.storage_type != "postgres":
            self.enable_hybrid_search = False
            self.enable_reranking = False

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.display_name} ({self.storage_type})"


class SystemPrompt(models.Model):
    """
    Custom system prompt associated with a project.
    Used to guide the AI behavior when chatting with documents in this project.
    """
    
    project = models.OneToOneField(
        Project,
        on_delete=models.CASCADE,
        related_name='system_prompt',
        help_text="The project this prompt is associated with"
    )
    
    content = models.TextField(
        blank=True,
        help_text="The system prompt content for this project"
    )
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "System Prompt"
        verbose_name_plural = "System Prompts"
    
    def __str__(self):
        return f"Prompt for {self.project.display_name}"
