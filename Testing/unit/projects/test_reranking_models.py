"""Unit tests for Project Post-Retrieval Reranking fields, validation, and storage-type locks."""

import math
import pytest
from django.core.exceptions import ValidationError

from src.apps.projects.models import Project


@pytest.mark.django_db
def test_project_reranking_defaults():
    """Verify safe defaults on newly created Postgres projects."""
    project = Project.objects.create(
        project_id="postgres_20261202_rerank_defaults",
        display_name="Rerank Defaults Project",
        storage_type="postgres",
    )

    assert project.enable_reranking is False
    assert project.reranker_provider == "decisions"
    assert project.rerank_initial_top_k == 15
    assert project.rerank_top_n == 5
    assert project.rerank_min_score == 1.5


@pytest.mark.django_db
def test_project_clean_rejects_invalid_reranker_provider():
    """Project.clean() rejects reranker_provider outside allowed set."""
    project = Project(
        project_id="postgres_20261202_bad_provider",
        display_name="Bad Provider",
        storage_type="postgres",
        reranker_provider="cohere",
    )

    with pytest.raises(ValidationError) as exc_info:
        project.clean()
    assert "reranker_provider" in exc_info.value.message_dict


@pytest.mark.django_db
@pytest.mark.parametrize("bad_k", [2, 51])
def test_project_clean_rejects_invalid_initial_top_k(bad_k):
    """Project.clean() rejects rerank_initial_top_k outside 3..50."""
    project = Project(
        project_id="postgres_20261202_bad_init_k",
        display_name="Bad Initial K",
        storage_type="postgres",
        rerank_initial_top_k=bad_k,
        rerank_top_n=2,
    )

    with pytest.raises(ValidationError) as exc_info:
        project.clean()
    assert "rerank_initial_top_k" in exc_info.value.message_dict


@pytest.mark.django_db
@pytest.mark.parametrize("bad_n", [0, 21])
def test_project_clean_rejects_invalid_top_n(bad_n):
    """Project.clean() rejects rerank_top_n outside 1..20."""
    project = Project(
        project_id="postgres_20261202_bad_top_n",
        display_name="Bad Top N",
        storage_type="postgres",
        rerank_initial_top_k=25,
        rerank_top_n=bad_n,
    )

    with pytest.raises(ValidationError) as exc_info:
        project.clean()
    assert "rerank_top_n" in exc_info.value.message_dict


@pytest.mark.django_db
def test_project_clean_rejects_top_n_exceeding_initial_top_k():
    """Project.clean() rejects rerank_top_n > rerank_initial_top_k."""
    project = Project(
        project_id="postgres_20261202_n_gt_k",
        display_name="N > K",
        storage_type="postgres",
        rerank_initial_top_k=5,
        rerank_top_n=6,
    )

    with pytest.raises(ValidationError) as exc_info:
        project.clean()
    assert "rerank_top_n" in exc_info.value.message_dict


@pytest.mark.django_db
@pytest.mark.parametrize("bad_score", [-0.1, 4.1, math.nan, math.inf, -math.inf])
def test_project_clean_rejects_invalid_min_score(bad_score):
    """Project.clean() rejects out-of-range or non-finite rerank_min_score."""
    project = Project(
        project_id="postgres_20261202_bad_score",
        display_name="Bad Min Score",
        storage_type="postgres",
        rerank_min_score=bad_score,
    )

    with pytest.raises(ValidationError) as exc_info:
        project.clean()
    assert "rerank_min_score" in exc_info.value.message_dict


@pytest.mark.django_db
def test_project_clean_coerces_non_postgres_reranking_false(monkeypatch):
    """Project.clean() silently coerces enable_reranking=False for google projects."""
    monkeypatch.setattr("src.apps.chat.model_discovery.is_valid_gfs_model", lambda m: True)
    project = Project(
        project_id="google_20261202_rerank_coerce",
        display_name="Google Project",
        storage_type="google",
        llm_model="gemini/gemini-2.5-flash-lite",
        enable_reranking=True,
    )

    project.clean()
    assert project.enable_reranking is False


@pytest.mark.django_db
@pytest.mark.parametrize("storage_type", ["google", "local"])
def test_project_save_coerces_non_postgres_reranking_false(monkeypatch, storage_type):
    """Project.save() coerces enable_reranking=False for google and local without raising."""
    if storage_type == "google":
        monkeypatch.setattr("src.google_file_search.create_file_search_store", lambda **kw: "fileSearchStores/test")

    project = Project.objects.create(
        project_id=f"{storage_type}_20261202_rerank_save_coerce",
        display_name=f"{storage_type} Project",
        storage_type=storage_type,
        enable_reranking=True,
    )
    project.refresh_from_db()
    assert project.enable_reranking is False
