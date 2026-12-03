"""Unit tests for Task 8: Post-Retrieval Reranking DRF serializers, ProjectViewSet, and OpenAPI sync."""

import math
from pathlib import Path

import pytest
import yaml
from django.contrib.auth.models import User
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from src.apps.projects.models import Project
from src.apps.projects.serializers import ProjectCreateSerializer, ProjectSerializer, ProjectUpdateSerializer


@pytest.mark.django_db
def test_project_serializer_exposes_reranking_fields():
    """ProjectSerializer outputs all five reranking fields."""
    proj = Project.objects.create(
        project_id="pg_ser_rrk_read",
        display_name="Rerank Read",
        storage_type="postgres",
        enable_reranking=True,
        reranker_provider="litellm",
        rerank_initial_top_k=20,
        rerank_top_n=6,
        rerank_min_score=2.2,
    )
    data = ProjectSerializer(proj).data
    assert data["enable_reranking"] is True
    assert data["reranker_provider"] == "litellm"
    assert data["rerank_initial_top_k"] == 20
    assert data["rerank_top_n"] == 6
    assert data["rerank_min_score"] == 2.2


@pytest.mark.django_db
@pytest.mark.parametrize(
    "bad_payload,field_key",
    [
        ({"reranker_provider": "cohere"}, "reranker_provider"),
        ({"rerank_initial_top_k": 2}, "rerank_initial_top_k"),
        ({"rerank_initial_top_k": 51}, "rerank_initial_top_k"),
        ({"rerank_top_n": 0}, "rerank_top_n"),
        ({"rerank_top_n": 21}, "rerank_top_n"),
        ({"rerank_initial_top_k": 5, "rerank_top_n": 6}, "rerank_top_n"),
        ({"rerank_min_score": -0.1}, "rerank_min_score"),
        ({"rerank_min_score": 4.1}, "rerank_min_score"),
        ({"rerank_min_score": math.nan}, "rerank_min_score"),
        ({"rerank_min_score": math.inf}, "rerank_min_score"),
    ],
)
def test_project_create_and_update_serializers_validate_reranking_bounds(bad_payload, field_key):
    """Both write serializers reject invalid provider, bounds, NaN/Inf, and top_n > initial_top_k."""
    base = {
        "project_id": "pg_ser_rrk_val",
        "display_name": "Val RRK",
        "storage_type": "postgres",
    }
    create_ser = ProjectCreateSerializer(data={**base, **bad_payload})
    assert not create_ser.is_valid()
    assert field_key in create_ser.errors

    proj = Project.objects.create(
        project_id="pg_ser_rrk_upd",
        display_name="Upd RRK",
        storage_type="postgres",
        rerank_initial_top_k=15,
        rerank_top_n=5,
    )
    update_ser = ProjectUpdateSerializer(instance=proj, data=bad_payload, partial=True)
    assert not update_ser.is_valid()
    assert field_key in update_ser.errors


@pytest.mark.django_db
def test_partial_patch_validates_cross_field_top_n_vs_initial_top_k():
    """Partial PATCH validates rerank_top_n <= rerank_initial_top_k using instance fallbacks."""
    admin = User.objects.create_user(username="api_rrk_patch_admin", password="pw", is_staff=True)
    proj = Project.objects.create(
        project_id="pg_patch_cross",
        display_name="Cross Field Patch",
        storage_type="postgres",
        rerank_initial_top_k=15,
        rerank_top_n=5,
    )

    client = APIClient()
    client.force_authenticate(user=admin)

    # Patch only top_n=20 against instance initial_top_k=15 -> HTTP 400
    resp_high_n = client.patch(
        reverse("project-detail", kwargs={"pk": proj.project_id}),
        data={"rerank_top_n": 20},
        format="json",
    )
    assert resp_high_n.status_code == status.HTTP_400_BAD_REQUEST
    assert "rerank_top_n" in resp_high_n.data

    # Patch only initial_top_k=3 against instance top_n=5 -> HTTP 400
    resp_low_k = client.patch(
        reverse("project-detail", kwargs={"pk": proj.project_id}),
        data={"rerank_initial_top_k": 3},
        format="json",
    )
    assert resp_low_k.status_code == status.HTTP_400_BAD_REQUEST
    assert "rerank_top_n" in resp_low_k.data


@pytest.mark.django_db
def test_project_viewset_reranking_crud_permissions_and_non_postgres_400():
    """API enforces IsAdminOrProjectReadOnly, rejects non-postgres enable_reranking=True with 400, and reads/writes cleanly."""
    admin = User.objects.create_user(username="api_rrk_admin", password="pw", is_staff=True)
    owner = User.objects.create_user(username="api_rrk_owner", password="pw")

    client = APIClient()
    client.force_authenticate(user=admin)

    # Create Google project with enable_reranking=True -> HTTP 400
    resp_gfs = client.post(
        reverse("project-list"),
        data={
            "project_id": "gfs_api_rrk_bad",
            "display_name": "GFS Bad RRK",
            "storage_type": "google",
            "enable_reranking": True,
        },
        format="json",
    )
    assert resp_gfs.status_code == status.HTTP_400_BAD_REQUEST
    assert "enable_reranking" in resp_gfs.data

    # Create Postgres project with valid reranking fields -> HTTP 201
    resp_create = client.post(
        reverse("project-list"),
        data={
            "project_id": "pg_api_rrk_ok",
            "display_name": "PG OK RRK",
            "storage_type": "postgres",
            "enable_reranking": True,
            "reranker_provider": "litellm",
            "rerank_initial_top_k": 18,
            "rerank_top_n": 4,
            "rerank_min_score": 1.8,
        },
        format="json",
    )
    assert resp_create.status_code == status.HTTP_201_CREATED
    assert resp_create.data["enable_reranking"] is True
    assert resp_create.data["reranker_provider"] == "litellm"

    # GET exposes all 5 fields
    resp_get = client.get(reverse("project-detail", kwargs={"pk": "pg_api_rrk_ok"}))
    assert resp_get.status_code == status.HTTP_200_OK
    for key in ("enable_reranking", "reranker_provider", "rerank_initial_top_k", "rerank_top_n", "rerank_min_score"):
        assert key in resp_get.data

    # Non-staff user denied PATCH (403)
    client.force_authenticate(user=owner)
    resp_forbidden = client.patch(
        reverse("project-detail", kwargs={"pk": "pg_api_rrk_ok"}),
        data={"enable_reranking": False},
        format="json",
    )
    assert resp_forbidden.status_code == status.HTTP_403_FORBIDDEN


def test_openapi_specs_include_all_reranking_fields():
    """Both external_swagger.yaml and swgger.yaml parse cleanly and document all 5 reranking fields."""
    root = Path(__file__).resolve().parents[3]
    expected_keys = {
        "enable_reranking",
        "reranker_provider",
        "rerank_initial_top_k",
        "rerank_top_n",
        "rerank_min_score",
    }

    ext_spec = yaml.safe_load((root / "Documentation/API/external_swagger.yaml").read_text(encoding="utf-8"))
    ext_props = set(ext_spec["components"]["schemas"]["Project"]["properties"].keys())
    assert expected_keys.issubset(ext_props)

    internal_spec = yaml.safe_load((root / "Documentation/API/swgger.yaml").read_text(encoding="utf-8"))
    for schema_name in ("Project", "ProjectCreate", "ProjectUpdate"):
        props = set(internal_spec["components"]["schemas"][schema_name]["properties"].keys())
        assert expected_keys.issubset(props), f"Missing reranking properties on {schema_name}"
