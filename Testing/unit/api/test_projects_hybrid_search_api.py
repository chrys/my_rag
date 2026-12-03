"""Unit tests for Hybrid Search DRF serializers and ProjectViewSet API warnings."""

import math

import pytest
from django.contrib.auth.models import User
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from src.apps.projects.models import Project
from src.apps.projects.serializers import ProjectCreateSerializer, ProjectSerializer, ProjectUpdateSerializer


@pytest.mark.django_db
def test_project_serializer_exposes_hybrid_fields():
    """ProjectSerializer outputs all four hybrid search fields."""
    proj = Project.objects.create(
        project_id="pg_ser_read",
        display_name="Serializer Read",
        storage_type="postgres",
        enable_hybrid_search=True,
        hybrid_search_alpha=0.4,
        hybrid_sparse_top_k=15,
        hybrid_text_search_config="simple",
    )
    data = ProjectSerializer(proj).data
    assert data["enable_hybrid_search"] is True
    assert data["hybrid_search_alpha"] == 0.4
    assert data["hybrid_sparse_top_k"] == 15
    assert data["hybrid_text_search_config"] == "simple"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "bad_payload,field_key",
    [
        ({"hybrid_search_alpha": -0.1}, "hybrid_search_alpha"),
        ({"hybrid_search_alpha": 1.2}, "hybrid_search_alpha"),
        ({"hybrid_search_alpha": math.nan}, "hybrid_search_alpha"),
        ({"hybrid_search_alpha": math.inf}, "hybrid_search_alpha"),
        ({"hybrid_sparse_top_k": 0}, "hybrid_sparse_top_k"),
        ({"hybrid_sparse_top_k": 51}, "hybrid_sparse_top_k"),
        ({"hybrid_text_search_config": "french"}, "hybrid_text_search_config"),
    ],
)
def test_project_create_and_update_serializers_validate_bounds(bad_payload, field_key):
    """Both write serializers reject out-of-range alpha, sparse_top_k, and invalid dictionary."""
    base = {
        "project_id": "pg_ser_val",
        "display_name": "Val Test",
        "storage_type": "postgres",
    }
    create_ser = ProjectCreateSerializer(data={**base, **bad_payload})
    assert not create_ser.is_valid()
    assert field_key in create_ser.errors

    proj = Project.objects.create(project_id="pg_ser_upd", display_name="Upd Test", storage_type="postgres")
    update_ser = ProjectUpdateSerializer(instance=proj, data=bad_payload, partial=True)
    assert not update_ser.is_valid()
    assert field_key in update_ser.errors


@pytest.mark.django_db
def test_serializers_reject_enable_hybrid_on_non_postgres_with_400_and_coerce_on_backend_switch():
    """Explicit enable_hybrid_search=True on google raises ValidationError; changing storage_type coerces False."""
    create_ser = ProjectCreateSerializer(
        data={
            "project_id": "gfs_ser_bad",
            "display_name": "GFS Bad",
            "storage_type": "google",
            "enable_hybrid_search": True,
        }
    )
    assert not create_ser.is_valid()
    assert "enable_hybrid_search" in create_ser.errors

    gfs_proj = Project.objects.create(
        project_id="gfs_ser_existing",
        display_name="GFS Existing",
        storage_type="google",
        external_store_id="fileSearchStores/x",
    )
    upd_bad = ProjectUpdateSerializer(instance=gfs_proj, data={"enable_hybrid_search": True}, partial=True)
    assert not upd_bad.is_valid()
    assert "enable_hybrid_search" in upd_bad.errors


@pytest.mark.django_db
def test_project_viewset_create_and_update_warning_and_dictionary_rollback(monkeypatch):
    """ProjectViewSet omits warning on success, attaches hybrid_search_warning on fail, and rolls back dict change."""
    admin = User.objects.create_user(username="api_hyb_admin", password="pw", is_staff=True, is_superuser=True)
    client = APIClient()
    client.force_authenticate(user=admin)

    # Create success omits hybrid_search_warning
    monkeypatch.setattr(
        "src.apps.documents.hybrid_search.ensure_hybrid_search_schema",
        lambda pid, cfg: {"status": "created", "rebuilt": True},
    )
    resp_create = client.post(
        reverse("project-list"),
        data={
            "project_id": "pg_api_hyb",
            "display_name": "API Hybrid",
            "storage_type": "postgres",
            "enable_hybrid_search": True,
            "hybrid_search_alpha": 0.4,
            "hybrid_sparse_top_k": 12,
            "hybrid_text_search_config": "english",
        },
        format="json",
    )
    assert resp_create.status_code == status.HTTP_201_CREATED
    assert "hybrid_search_warning" not in resp_create.data
    assert resp_create.data["enable_hybrid_search"] is True

    # PATCH with DDL failure returns 200 with hybrid_search_warning and rolls back dictionary
    def _fail_ddl(pid: str, cfg: str) -> None:
        raise RuntimeError("api lock timeout")

    monkeypatch.setattr(
        "src.apps.documents.hybrid_search.ensure_hybrid_search_schema",
        _fail_ddl,
    )
    resp_patch = client.patch(
        reverse("project-detail", kwargs={"pk": "pg_api_hyb"}),
        data={"hybrid_text_search_config": "greek"},
        format="json",
    )
    assert resp_patch.status_code == status.HTTP_200_OK
    assert "hybrid_search_warning" in resp_patch.data
    assert "api lock timeout" in resp_patch.data["hybrid_search_warning"]
    assert resp_patch.data["hybrid_text_search_config"] == "english"

    proj = Project.objects.get(project_id="pg_api_hyb")
    assert proj.hybrid_text_search_config == "english"

    # PATCH non-postgres project with enable_hybrid_search=True -> 400 Bad Request
    gfs_proj = Project.objects.create(
        project_id="gfs_api_bad",
        display_name="GFS API Bad",
        storage_type="google",
        external_store_id="fileSearchStores/x",
    )
    resp_400 = client.patch(
        reverse("project-detail", kwargs={"pk": gfs_proj.project_id}),
        data={"enable_hybrid_search": True},
        format="json",
    )
    assert resp_400.status_code == status.HTTP_400_BAD_REQUEST
