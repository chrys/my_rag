"""Unit tests for Task 7: Dashboard Parameters tab, Create Project modal, and Django Admin for Reranking."""

from types import SimpleNamespace

import pytest
from django.contrib.auth.models import User
from django.template.loader import render_to_string
from django.test import Client
from django.urls import reverse

from src.apps.projects.admin import ProjectAdmin, ProjectAdminForm, custom_admin_site
from src.apps.projects.models import Project


@pytest.mark.django_db
def test_project_parameters_view_renders_and_validates_reranking_for_owner():
    """Parameters tab renders reranking only for postgres, saves valid inputs, and rejects invalid inputs cleanly."""
    owner = User.objects.create_user(username="rrk_owner", password="pw")
    pg_proj = Project.objects.create(project_id="pg_param_rrk", display_name="PG Rerank", storage_type="postgres", user=owner)
    gfs_proj = Project.objects.create(
        project_id="gfs_param_rrk",
        display_name="GFS Rerank",
        storage_type="google",
        external_store_id="fileSearchStores/rrk",
        user=owner,
    )

    client = Client()
    client.force_login(owner)

    # Hidden for Google project
    resp_gfs = client.get(
        reverse("projects:parameters", kwargs={"store_id": gfs_proj.project_id}),
        HTTP_HX_REQUEST="true",
    )
    assert resp_gfs.status_code == 200
    assert 'name="enable_reranking"' not in resp_gfs.content.decode()

    # Rendered for Postgres project
    resp_pg_get = client.get(
        reverse("projects:parameters", kwargs={"store_id": pg_proj.project_id}),
        HTTP_HX_REQUEST="true",
    )
    assert resp_pg_get.status_code == 200
    html_get = resp_pg_get.content.decode()
    assert 'name="enable_reranking"' in html_get
    assert 'name="reranker_provider"' in html_get
    assert 'name="rerank_initial_top_k"' in html_get
    assert 'name="rerank_top_n"' in html_get
    assert 'name="rerank_min_score"' in html_get

    # Valid POST as owner updates all 5 fields
    base_payload = {
        "display_name": "PG Rerank",
        "llm_model": "gemini/gemini-2.5-flash-lite",
        "response_mode": "compact",
        "is_active": "on",
        "enable_reranking": "on",
        "reranker_provider": "litellm",
        "rerank_initial_top_k": "20",
        "rerank_top_n": "6",
        "rerank_min_score": "2.0",
    }
    resp_ok = client.post(
        reverse("projects:parameters", kwargs={"store_id": pg_proj.project_id}),
        data=base_payload,
        HTTP_HX_REQUEST="true",
    )
    assert resp_ok.status_code == 200
    pg_proj.refresh_from_db()
    assert pg_proj.enable_reranking is True
    assert pg_proj.reranker_provider == "litellm"
    assert pg_proj.rerank_initial_top_k == 20
    assert pg_proj.rerank_top_n == 6
    assert pg_proj.rerank_min_score == pytest.approx(2.0)

    # Invalid top_n > initial_top_k rejected without overwriting valid 20 / 6
    resp_bad_pair = client.post(
        reverse("projects:parameters", kwargs={"store_id": pg_proj.project_id}),
        data={**base_payload, "rerank_initial_top_k": "10", "rerank_top_n": "12"},
        HTTP_HX_REQUEST="true",
    )
    assert resp_bad_pair.status_code == 200
    pg_proj.refresh_from_db()
    assert pg_proj.rerank_initial_top_k == 20
    assert pg_proj.rerank_top_n == 6
    assert "top-n" in resp_bad_pair.content.decode().lower() or "rerank" in resp_bad_pair.content.decode().lower()

    # Invalid score (5.0 / NaN) and invalid provider rejected without overwriting
    resp_bad_score = client.post(
        reverse("projects:parameters", kwargs={"store_id": pg_proj.project_id}),
        data={**base_payload, "rerank_min_score": "5.0", "reranker_provider": "bogus"},
        HTTP_HX_REQUEST="true",
    )
    assert resp_bad_score.status_code == 200
    pg_proj.refresh_from_db()
    assert pg_proj.rerank_min_score == pytest.approx(2.0)
    assert pg_proj.reranker_provider == "litellm"
    assert "rerank" in resp_bad_score.content.decode().lower()

    # min_score=0.0 persists and renders 0.0
    resp_zero = client.post(
        reverse("projects:parameters", kwargs={"store_id": pg_proj.project_id}),
        data={**base_payload, "rerank_min_score": "0.0"},
        HTTP_HX_REQUEST="true",
    )
    assert resp_zero.status_code == 200
    pg_proj.refresh_from_db()
    assert pg_proj.rerank_min_score == 0.0
    assert 'value="0.0"' in resp_zero.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("storage_choice", ["postgres", "website"])
def test_create_project_persists_reranking_for_postgres_and_website(monkeypatch, storage_choice):
    """create_project persists enable_reranking across postgres and website branches, and modal renders checkbox."""
    modal_html = render_to_string("dashboard/partials/create_project_modal.html", {"available_models": []})
    assert 'name="enable_reranking"' in modal_html

    user = User.objects.create_user(username=f"rrk_creator_{storage_choice}", password="pw")
    client = Client()
    client.force_login(user)

    monkeypatch.setattr("src.apps.projects.views.test_postgres_connection", lambda: (True, "OK"))
    monkeypatch.setattr("threading.Thread", lambda *a, **kw: SimpleNamespace(start=lambda: None))

    payload = {
        "display_name": f"New Rerank {storage_choice}",
        "storage_type": storage_choice,
        "llm_model": "gemini/gemini-2.5-flash-lite",
        "response_mode": "compact",
        "enable_reranking": "on",
    }
    if storage_choice == "website":
        payload["web_root_url"] = "https://docs.example.com"
        payload["web_max_pages"] = "50"

    resp = client.post(reverse("projects:create"), data=payload)
    assert resp.status_code in (200, 302)
    created = Project.objects.get(display_name=f"New Rerank {storage_choice}")
    assert created.storage_type == "postgres"
    assert created.enable_reranking is True


@pytest.mark.django_db
def test_project_admin_exposes_reranking_fields_validates_and_coerces_non_postgres():
    """ProjectAdmin exposes all 5 reranking fields in Parameters and ProjectAdminForm enforces bounds + coercion."""
    pa = ProjectAdmin(Project, custom_admin_site)
    param_fields = pa.fieldsets[0][1]["fields"]
    for fname in (
        "enable_reranking",
        "reranker_provider",
        "rerank_initial_top_k",
        "rerank_top_n",
        "rerank_min_score",
    ):
        assert fname in param_fields

    # Coerces google -> enable_reranking=False
    form_gfs = ProjectAdminForm(
        data={
            "project_id": "gfs_admin_rrk",
            "display_name": "GFS Admin RRK",
            "storage_type": "google",
            "response_mode": "compact",
            "embedding_model": "models/gemini-embedding-001",
            "llm_model": "gemini/gemini-2.5-flash-lite",
            "document_count": 0,
            "enable_reranking": True,
        }
    )
    assert form_gfs.is_valid(), form_gfs.errors
    assert form_gfs.cleaned_data["enable_reranking"] is False

    # Rejects rerank_top_n > rerank_initial_top_k
    form_bad = ProjectAdminForm(
        data={
            "project_id": "pg_admin_bad_rrk",
            "display_name": "PG Admin Bad RRK",
            "storage_type": "postgres",
            "response_mode": "compact",
            "embedding_model": "models/gemini-embedding-001",
            "llm_model": "gemini/gemini-2.5-flash-lite",
            "document_count": 0,
            "enable_reranking": True,
            "reranker_provider": "decisions",
            "rerank_initial_top_k": 5,
            "rerank_top_n": 10,
            "rerank_min_score": 1.5,
        }
    )
    assert not form_bad.is_valid()
    assert "rerank_top_n" in form_bad.errors
