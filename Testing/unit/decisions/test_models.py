"""Unit tests for ProjectDecisionConfig model and admin registration."""

import pytest
from django.contrib import admin
from django.test import override_settings

from src.apps.decisions.models import (
    DEFAULT_APPLICABLE_JURISDICTION_CHOICES,
    DEFAULT_DOCUMENT_CATEGORY_CHOICES,
    DEFAULT_SENSITIVITY_LEVEL_CHOICES,
    DEFAULT_TARGET_AUDIENCE_CHOICES,
    ProjectDecisionConfig,
)
from src.apps.my_rag_project.admin import custom_admin_site
from src.apps.projects.models import Project


@pytest.mark.django_db
def test_project_decision_config_auto_created_for_postgres_project():
    """RED: Creating a postgres project automatically provisions ProjectDecisionConfig."""
    project = Project.objects.create(
        project_id="postgres_decisions_auto_1",
        display_name="Postgres Decisions Project",
        storage_type="postgres",
    )

    assert hasattr(project, "decision_config")
    config = ProjectDecisionConfig.objects.get(project=project)
    assert config.project == project


@pytest.mark.django_db
def test_project_decision_config_defaults():
    """RED: Default toggles, thresholds, and taxonomy enums match Sprint Nov-1 specs."""
    project = Project.objects.create(
        project_id="postgres_decisions_defaults",
        display_name="Defaults Project",
        storage_type="postgres",
    )
    config = ProjectDecisionConfig.get_for_project(project)

    assert config.is_enabled is True
    assert config.enable_batch_metadata_tagging is True
    assert config.enable_chunk_quality_filter is True
    assert config.chunk_quality_threshold == pytest.approx(2.2)
    assert config.enable_pre_retrieval_filters is True
    assert config.metadata_filter_confidence == pytest.approx(0.60)
    assert config.enable_ambiguity_check is True
    assert config.ambiguity_threshold == pytest.approx(1.5)
    assert config.enable_crag_gate is True
    assert config.crag_sufficiency_threshold == pytest.approx(0.70)
    assert config.enable_crag_web_fallback is False
    assert config.enable_groundedness_check is True
    assert config.groundedness_threshold == pytest.approx(0.70)
    assert config.citation_accuracy_threshold == pytest.approx(2.0)
    assert config.enable_injection_shield is True
    assert config.injection_threshold == pytest.approx(0.70)

    assert config.document_category_choices == DEFAULT_DOCUMENT_CATEGORY_CHOICES
    assert config.target_audience_choices == DEFAULT_TARGET_AUDIENCE_CHOICES
    assert config.sensitivity_level_choices == DEFAULT_SENSITIVITY_LEVEL_CHOICES
    assert config.applicable_jurisdiction_choices == DEFAULT_APPLICABLE_JURISDICTION_CHOICES


@pytest.mark.django_db
def test_get_for_project_respects_settings_chunk_threshold_for_new_config():
    """RED: Lazy config creation uses settings.DECISIONS_CHUNK_QUALITY_THRESHOLD."""
    project = Project.objects.create(
        project_id="google_no_auto_signal",
        display_name="Google Project",
        storage_type="google",
        external_store_id="fileSearchStores/test-1",
    )
    assert not ProjectDecisionConfig.objects.filter(project=project).exists()

    with override_settings(DECISIONS_CHUNK_QUALITY_THRESHOLD=2.8):
        config = ProjectDecisionConfig.get_for_project(project)

    assert config.chunk_quality_threshold == pytest.approx(2.8)


@pytest.mark.django_db
def test_project_decision_config_cascade_delete():
    """RED: Deleting a Project removes its ProjectDecisionConfig."""
    project = Project.objects.create(
        project_id="postgres_decisions_cascade",
        display_name="Cascade Project",
        storage_type="postgres",
    )
    config_id = project.decision_config.id
    project.delete()

    assert not ProjectDecisionConfig.objects.filter(id=config_id).exists()


def test_project_decision_config_registered_in_admin():
    """RED: ProjectDecisionConfig is registered in default and custom admin sites."""
    assert ProjectDecisionConfig in admin.site._registry
    assert ProjectDecisionConfig in custom_admin_site._registry
