"""Models for per-project Gemini Decisions API configuration."""

from __future__ import annotations

from typing import Dict

from django.conf import settings
from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver

from src.apps.projects.models import Project

DEFAULT_DOCUMENT_CATEGORY_CHOICES: Dict[str, str] = {
    "policy": "Corporate policies, governance rules, compliance guidelines",
    "technical_doc": "Engineering architecture, API specifications, code documentation",
    "financial_report": "Financial statements, budgets, invoices, earnings reports",
    "contract_legal": "Legal agreements, contracts, terms of service, NDAs",
    "sop_manual": "Standard operating procedures, user guides, training manuals",
    "general_reference": "General informational notes, articles, miscellaneous documents",
}

DEFAULT_TARGET_AUDIENCE_CHOICES: Dict[str, str] = {
    "all_employees": "General workforce and all internal staff",
    "engineering": "Software engineers, DevOps, technical architects",
    "executive_leadership": "Board members, executives, department heads",
    "legal_compliance": "Legal counsel, auditors, compliance officers",
    "external_customers": "End users, clients, external partners",
    "hr_operations": "Human resources, people operations, recruiting",
}

DEFAULT_SENSITIVITY_LEVEL_CHOICES: Dict[str, str] = {
    "public": "Approved for public external distribution",
    "internal": "Internal company use only",
    "confidential": "Sensitive business or customer information",
    "restricted": "Highly restricted executive, legal, or security data",
}

DEFAULT_APPLICABLE_JURISDICTION_CHOICES: Dict[str, str] = {
    "global": "Global or multi-national applicability",
    "us": "United States federal or state jurisdiction",
    "eu_gdpr": "European Union / EEA / GDPR jurisdiction",
    "uk": "United Kingdom jurisdiction",
    "apac": "Asia-Pacific regional jurisdiction",
    "other": "Other specific local or regional jurisdiction",
}


def default_document_category_choices() -> Dict[str, str]:
    """Return a copy of default document category taxonomy options."""
    return dict(DEFAULT_DOCUMENT_CATEGORY_CHOICES)


def default_target_audience_choices() -> Dict[str, str]:
    """Return a copy of default target audience taxonomy options."""
    return dict(DEFAULT_TARGET_AUDIENCE_CHOICES)


def default_sensitivity_level_choices() -> Dict[str, str]:
    """Return a copy of default sensitivity level taxonomy options."""
    return dict(DEFAULT_SENSITIVITY_LEVEL_CHOICES)


def default_applicable_jurisdiction_choices() -> Dict[str, str]:
    """Return a copy of default applicable jurisdiction taxonomy options."""
    return dict(DEFAULT_APPLICABLE_JURISDICTION_CHOICES)


def default_chunk_quality_threshold() -> float:
    """Return default chunk quality threshold configured in Django settings."""
    return float(getattr(settings, "DECISIONS_CHUNK_QUALITY_THRESHOLD", 2.2))


class ProjectDecisionConfig(models.Model):
    """Per-project feature toggles, calibrated thresholds, and taxonomy enums for Decisions API."""

    project = models.OneToOneField(
        Project,
        on_delete=models.CASCADE,
        related_name="decision_config",
        help_text="Postgres project governed by this Decisions API configuration.",
    )

    is_enabled = models.BooleanField(
        default=True,
        help_text="Master switch to enable or disable all Gemini Decisions API functionality for this project.",
    )

    # 2.1 Batch Metadata Tagging
    enable_batch_metadata_tagging = models.BooleanField(
        default=True,
        help_text="Automatically tag uploaded Postgres documents with taxonomy metadata in one pass.",
    )

    # 2.2 Chunk Quality & Information Density Filtering
    enable_chunk_quality_filter = models.BooleanField(
        default=True,
        help_text="Filter low-density boilerplate chunks before generating embeddings.",
    )
    chunk_quality_threshold = models.FloatField(
        default=default_chunk_quality_threshold,
        help_text="Minimum 0-4 density rubric score required for chunk embedding ingestion (default 2.2).",
    )

    # 2.3 Pre-Retrieval Metadata Filter Construction
    enable_pre_retrieval_filters = models.BooleanField(
        default=True,
        help_text="Deterministically select pgvector metadata WHERE filters prior to similarity search.",
    )
    metadata_filter_confidence = models.FloatField(
        default=0.60,
        help_text="Minimum choice confidence required to attach a taxonomy filter (default 0.60).",
    )

    # 2.4 Ambiguity Detection & Clarification Trigger
    enable_ambiguity_check = models.BooleanField(
        default=True,
        help_text="Evaluate query specificity on 0-4 rubric before retrieval and ask clarifying questions.",
    )
    ambiguity_threshold = models.FloatField(
        default=1.5,
        help_text="Minimum specificity score required to proceed with retrieval (default 1.5).",
    )

    # 2.5 Corrective RAG (CRAG) Sufficiency Gate
    enable_crag_gate = models.BooleanField(
        default=True,
        help_text="Verify retrieved context sufficiency and trigger query rewrite / broadened re-retrieval.",
    )
    crag_sufficiency_threshold = models.FloatField(
        default=0.70,
        help_text="Minimum sufficiency probability required without query rewrite (default 0.70).",
    )
    enable_crag_web_fallback = models.BooleanField(
        default=False,
        help_text="Enable web search fallback if rewritten pgvector retrieval remains insufficient.",
    )

    # 2.6 Pre-Flight Hallucination & Groundedness Check
    enable_groundedness_check = models.BooleanField(
        default=True,
        help_text="Verify groundedness and citation accuracy before streaming or returning answers.",
    )
    groundedness_threshold = models.FloatField(
        default=0.70,
        help_text="Minimum groundedness probability required to emit answer (default 0.70).",
    )
    citation_accuracy_threshold = models.FloatField(
        default=2.0,
        help_text="Minimum 0-4 citation accuracy score required to emit answer (default 2.0).",
    )

    # 2.7 Prompt Injection & Jailbreak Shield
    enable_injection_shield = models.BooleanField(
        default=True,
        help_text="Evaluate 4 boolean safety primitives against incoming payloads before retrieval.",
    )
    injection_threshold = models.FloatField(
        default=0.70,
        help_text="Minimum noul probability triggering prompt injection refusal (default 0.70).",
    )

    # Configurable Enterprise Taxonomy Choices (used by 2.1 and 2.3)
    document_category_choices = models.JSONField(
        default=default_document_category_choices,
        blank=True,
        help_text="Mapping of document_category enum keys to semantic descriptions.",
    )
    target_audience_choices = models.JSONField(
        default=default_target_audience_choices,
        blank=True,
        help_text="Mapping of target_audience enum keys to semantic descriptions.",
    )
    sensitivity_level_choices = models.JSONField(
        default=default_sensitivity_level_choices,
        blank=True,
        help_text="Mapping of sensitivity_level enum keys to semantic descriptions.",
    )
    applicable_jurisdiction_choices = models.JSONField(
        default=default_applicable_jurisdiction_choices,
        blank=True,
        help_text="Mapping of applicable_jurisdiction enum keys to semantic descriptions.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Project Decision Config"
        verbose_name_plural = "Project Decision Configs"

    def __str__(self) -> str:
        return f"Decisions Config for {self.project.display_name} ({self.project.project_id})"

    @classmethod
    def get_for_project(cls, project: Project) -> "ProjectDecisionConfig":
        """Return existing config for a project or create one with current settings defaults."""
        config, _ = cls.objects.get_or_create(
            project=project,
            defaults={
                "chunk_quality_threshold": default_chunk_quality_threshold(),
            },
        )
        return config


@receiver(post_save, sender=Project)
def _auto_provision_postgres_decision_config(sender, instance: Project, created: bool, **kwargs) -> None:
    """Auto-provision ProjectDecisionConfig when a Postgres project is created."""
    if created and instance.storage_type == "postgres":
        ProjectDecisionConfig.get_for_project(instance)
