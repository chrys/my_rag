"""Unit tests for Project Hybrid Search fields, validation, and storage-type locks."""

import math
import pytest
from django.core.exceptions import ValidationError

from src.apps.projects.models import Project


@pytest.mark.django_db
def test_project_hybrid_search_defaults():
    """Verify safe defaults on newly created Postgres projects."""
    project = Project.objects.create(
        project_id="postgres_20261202_defaults",
        display_name="Defaults Project",
        storage_type="postgres",
    )

    assert project.enable_hybrid_search is False
    assert project.hybrid_search_alpha == 0.5
    assert project.hybrid_sparse_top_k == 10
    assert project.hybrid_text_search_config == "english"


@pytest.mark.django_db
@pytest.mark.parametrize("bad_alpha", [-0.1, 1.1, math.nan, math.inf, -math.inf])
def test_project_clean_rejects_invalid_alpha(bad_alpha):
    """Project.clean() rejects out-of-range or non-finite hybrid_search_alpha."""
    project = Project(
        project_id="postgres_20261202_bad_alpha",
        display_name="Bad Alpha",
        storage_type="postgres",
        enable_hybrid_search=True,
        hybrid_search_alpha=bad_alpha,
    )

    with pytest.raises(ValidationError) as exc_info:
        project.clean()
    assert "hybrid_search_alpha" in exc_info.value.message_dict


@pytest.mark.django_db
@pytest.mark.parametrize("bad_k", [0, 51])
def test_project_clean_rejects_invalid_sparse_top_k(bad_k):
    """Project.clean() rejects hybrid_sparse_top_k outside 1..50."""
    project = Project(
        project_id="postgres_20261202_bad_k",
        display_name="Bad Sparse K",
        storage_type="postgres",
        hybrid_sparse_top_k=bad_k,
    )

    with pytest.raises(ValidationError) as exc_info:
        project.clean()
    assert "hybrid_sparse_top_k" in exc_info.value.message_dict


@pytest.mark.django_db
def test_project_clean_rejects_invalid_text_search_config():
    """Project.clean() rejects FTS dictionaries outside allowed set."""
    project = Project(
        project_id="postgres_20261202_bad_cfg",
        display_name="Bad Config",
        storage_type="postgres",
        hybrid_text_search_config="french",
    )

    with pytest.raises(ValidationError) as exc_info:
        project.clean()
    assert "hybrid_text_search_config" in exc_info.value.message_dict


@pytest.mark.django_db
def test_project_clean_coerces_non_postgres_hybrid_false(monkeypatch):
    """Project.clean() silently coerces enable_hybrid_search=False for google projects."""
    monkeypatch.setattr("src.apps.chat.model_discovery.is_valid_gfs_model", lambda m: True)
    project = Project(
        project_id="google_20261202_coerce",
        display_name="Google Project",
        storage_type="google",
        llm_model="gemini/gemini-2.5-flash-lite",
        enable_hybrid_search=True,
    )

    project.clean()
    assert project.enable_hybrid_search is False


@pytest.mark.django_db
@pytest.mark.parametrize("storage_type", ["google", "local"])
def test_project_save_coerces_non_postgres_hybrid_false(monkeypatch, storage_type):
    """Project.save() coerces enable_hybrid_search=False for google and local without raising."""
    if storage_type == "google":
        monkeypatch.setattr("src.google_file_search.create_file_search_store", lambda **kw: "fileSearchStores/test")

    project = Project.objects.create(
        project_id=f"{storage_type}_20261202_save_coerce",
        display_name=f"{storage_type} Project",
        storage_type=storage_type,
        enable_hybrid_search=True,
    )
    project.refresh_from_db()
    assert project.enable_hybrid_search is False
