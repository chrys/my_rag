"""Unit tests for Hybrid Search shared helper, Dashboard UI views, and Django Admin."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from django.contrib import messages
from django.contrib.auth.models import User
from django.test import Client, RequestFactory
from django.urls import reverse

from src.apps.projects.admin import ProjectAdmin, ProjectAdminForm, custom_admin_site
from src.apps.projects.models import Project


def _raise_ddl_error(message: str):
    """Return a stub DDL sync callable that raises RuntimeError with ``message``."""

    def _raiser(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError(message)

    return _raiser


@pytest.mark.django_db
def test_sync_project_hybrid_schema_success_and_dictionary_rollback(monkeypatch):
    """Shared helper returns confirmation on created/rebuilt/ensured and restores previous_config on DDL failure."""
    from src.apps.projects.hybrid_services import sync_project_hybrid_schema

    project = Project.objects.create(
        project_id="pg_sync_1",
        display_name="Sync Project",
        storage_type="postgres",
        enable_hybrid_search=True,
        hybrid_text_search_config="greek",
    )

    monkeypatch.setattr(
        "src.apps.documents.hybrid_search.ensure_hybrid_search_schema",
        lambda pid, cfg: {"status": "created", "rebuilt": True},
    )
    msg, warn = sync_project_hybrid_schema(project, previous_config="english")
    assert "no re-embedding required" in (msg or "")
    assert warn is None

    # Failure on dictionary change restores previous_config
    monkeypatch.setattr("src.apps.documents.hybrid_search.ensure_hybrid_search_schema", _raise_ddl_error("lock timeout"))
    msg2, warn2 = sync_project_hybrid_schema(project, previous_config="english")
    project.refresh_from_db()
    assert msg2 is None
    assert warn2 is not None and "lock timeout" in warn2
    assert project.hybrid_text_search_config == "english"
    assert project.enable_hybrid_search is True


@pytest.mark.django_db
def test_project_parameters_view_renders_toggles_and_warnings(monkeypatch):
    """Parameters view renders Hybrid Search only for postgres, saves valid inputs, warns on DDL fail, rejects bad input."""
    user = User.objects.create_user(username="hyb_owner", password="pw")
    pg_proj = Project.objects.create(project_id="pg_param_hyb", display_name="PG Params", storage_type="postgres", user=user)
    gfs_proj = Project.objects.create(
        project_id="gfs_param_hyb",
        display_name="GFS Params",
        storage_type="google",
        external_store_id="fileSearchStores/x",
        user=user,
    )

    client = Client()
    client.force_login(user)

    # Hidden for Google project
    resp_gfs = client.get(
        reverse("projects:parameters", kwargs={"store_id": gfs_proj.project_id}),
        HTTP_HX_REQUEST="true",
    )
    assert resp_gfs.status_code == 200
    assert 'name="enable_hybrid_search"' not in resp_gfs.content.decode()

    # Shown for Postgres project & warns on DDL failure
    monkeypatch.setattr(
        "src.apps.documents.hybrid_search.ensure_hybrid_search_schema",
        _raise_ddl_error("5s lock timeout"),
    )
    base_payload = {
        "display_name": "PG Params",
        "llm_model": "gemini/gemini-2.5-flash-lite",
        "response_mode": "compact",
        "is_active": "on",
        "enable_hybrid_search": "on",
        "hybrid_sparse_top_k": "20",
    }
    resp_post = client.post(
        reverse("projects:parameters", kwargs={"store_id": pg_proj.project_id}),
        data={**base_payload, "hybrid_search_alpha": "0.25", "hybrid_text_search_config": "simple"},
        HTTP_HX_REQUEST="true",
    )
    assert resp_post.status_code == 200
    pg_proj.refresh_from_db()
    assert pg_proj.enable_hybrid_search is True
    assert pg_proj.hybrid_search_alpha == pytest.approx(0.25)
    assert pg_proj.hybrid_sparse_top_k == 20
    html = resp_post.content.decode()
    assert "5s lock timeout" in html

    # Invalid alpha rejected cleanly without overwriting valid 0.25
    resp_bad = client.post(
        reverse("projects:parameters", kwargs={"store_id": pg_proj.project_id}),
        data={**base_payload, "hybrid_search_alpha": "2.5", "hybrid_text_search_config": "english"},
        HTTP_HX_REQUEST="true",
    )
    pg_proj.refresh_from_db()
    assert pg_proj.hybrid_search_alpha == pytest.approx(0.25)
    assert "alpha" in resp_bad.content.decode().lower()

    # alpha=0.0 persists and renders value="0.0" rather than falling back to 0.5
    resp_zero = client.post(
        reverse("projects:parameters", kwargs={"store_id": pg_proj.project_id}),
        data={**base_payload, "hybrid_search_alpha": "0.0", "hybrid_text_search_config": "english"},
        HTTP_HX_REQUEST="true",
    )
    assert resp_zero.status_code == 200
    pg_proj.refresh_from_db()
    assert pg_proj.hybrid_search_alpha == 0.0
    resp_get_zero = client.get(
        reverse("projects:parameters", kwargs={"store_id": pg_proj.project_id}),
        HTTP_HX_REQUEST="true",
    )
    assert 'name="hybrid_search_alpha"' in resp_get_zero.content.decode()
    assert 'value="0.0"' in resp_get_zero.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("storage_choice", ["postgres", "website"])
def test_create_project_persists_hybrid_toggle_for_postgres_and_website(monkeypatch, storage_choice):
    """create_project persists enable_hybrid_search across both postgres and website branches."""
    user = User.objects.create_user(username=f"creator_{storage_choice}", password="pw")
    client = Client()
    client.force_login(user)

    monkeypatch.setattr("src.apps.projects.views.test_postgres_connection", lambda: (True, "OK"))
    monkeypatch.setattr("src.apps.documents.hybrid_search.ensure_hybrid_search_schema", lambda pid, cfg: {"status": "noop", "rebuilt": False})
    monkeypatch.setattr("threading.Thread", lambda *a, **kw: SimpleNamespace(start=lambda: None))

    payload = {
        "display_name": f"New {storage_choice} Proj",
        "storage_type": storage_choice,
        "llm_model": "gemini/gemini-2.5-flash-lite",
        "response_mode": "compact",
        "enable_hybrid_search": "on",
    }
    if storage_choice == "website":
        payload["web_root_url"] = "https://docs.example.com"
        payload["web_max_pages"] = "50"

    resp = client.post(reverse("projects:create"), data=payload)
    assert resp.status_code in (200, 302)
    created = Project.objects.get(display_name=f"New {storage_choice} Proj")
    assert created.storage_type == "postgres"
    assert created.enable_hybrid_search is True


@pytest.mark.django_db
def test_project_admin_exposes_hybrid_fields_coerces_non_postgres_and_warns_on_fail(monkeypatch):
    """ProjectAdmin includes Hybrid Search fields in fieldsets, coerces google, and emits WARNING on backfill failure."""
    pa = ProjectAdmin(Project, custom_admin_site)
    param_fields = pa.fieldsets[0][1]["fields"]
    for fname in ("enable_hybrid_search", "hybrid_search_alpha", "hybrid_sparse_top_k", "hybrid_text_search_config"):
        assert fname in param_fields

    form = ProjectAdminForm(
        data={
            "project_id": "gfs_admin_hyb",
            "display_name": "GFS Admin",
            "storage_type": "google",
            "response_mode": "compact",
            "embedding_model": "models/gemini-embedding-001",
            "llm_model": "gemini/gemini-2.5-flash-lite",
            "document_count": 0,
            "enable_hybrid_search": True,
            "hybrid_search_alpha": 0.5,
            "hybrid_sparse_top_k": 10,
            "hybrid_text_search_config": "english",
        }
    )
    assert form.is_valid(), form.errors
    assert form.cleaned_data["enable_hybrid_search"] is False

    pg_proj = Project.objects.create(
        project_id="pg_admin_warn",
        display_name="PG Admin Warn",
        storage_type="postgres",
        enable_hybrid_search=True,
    )
    monkeypatch.setattr(
        "src.apps.documents.hybrid_search.ensure_hybrid_search_schema",
        _raise_ddl_error("admin ddl fail"),
    )
    warned = []
    monkeypatch.setattr(pa, "message_user", lambda req, msg, level=None, **kw: warned.append((msg, level)))
    rf = RequestFactory()
    req = rf.post("/admin/")
    pa.save_model(req, pg_proj, MagicMock(), change=True)
    assert len(warned) == 1
    assert warned[0][1] == messages.WARNING
