"""TDD tests for Sprint Nov2 Tasks 1, 2, 3 (Model discovery UI, create persistence, Project Parameters & Deletion)."""

import pytest
from unittest.mock import MagicMock
from django.contrib.auth.models import User
from src.apps.projects.models import Project
from src.apps.documents.models import Document, WebSource


@pytest.mark.django_db
class TestNov2ProjectFeatures:
    def test_dashboard_renders_discovered_models_and_project_parameters_label(self, client):
        user = User.objects.create_user(username="nov2_u1", password="password123")
        client.login(username="nov2_u1", password="password123")
        Project.objects.create(
            project_id="nov2_proj_1",
            display_name="Nov2 Proj 1",
            storage_type="postgres",
            user=user,
        )

        resp = client.get("/rag/dashboard/")
        assert resp.status_code == 200
        html = resp.content.decode("utf-8")

        # Task 3: renamed sidebar item
        assert "Project Parameters" in html
        # Task 1: dynamic model options with data-description and data-local
        assert 'data-description="' in html
        assert 'data-local="true"' in html
        assert 'data-local="false"' in html
        assert 'id="modal-llm-model-description"' in html
        # Task 2: dead chunking and synthesizer inputs removed from create modal
        assert 'name="chunking"' not in html
        assert 'name="synthesizer"' not in html

    def test_create_postgres_project_persists_llm_response_mode_and_hyde(self, client, monkeypatch):
        user = User.objects.create_user(username="nov2_u2", password="password123")
        client.login(username="nov2_u2", password="password123")
        monkeypatch.setattr("src.apps.projects.views.test_postgres_connection", MagicMock(return_value=(True, "")))

        resp = client.post(
            "/rag/projects/create/",
            {
                "display_name": "Custom Params Postgres",
                "storage_type": "postgres",
                "llm_model": "gemini-3.7-flash",
                "response_mode": "tree_summarize",
                "use_hyde": "on",
            },
        )
        assert resp.status_code == 200
        project = Project.objects.get(display_name="Custom Params Postgres")
        assert project.llm_model == "gemini-3.7-flash"
        assert project.response_mode == "tree_summarize"
        assert project.use_hyde is True

    def test_create_website_project_persists_llm_response_mode_and_hyde(self, client, monkeypatch):
        user = User.objects.create_user(username="nov2_u3", password="password123")
        client.login(username="nov2_u3", password="password123")
        monkeypatch.setattr("src.apps.projects.views.test_postgres_connection", MagicMock(return_value=(True, "")))
        monkeypatch.setattr("threading.Thread.start", MagicMock())

        resp = client.post(
            "/rag/projects/create/",
            {
                "display_name": "Custom Params Website",
                "storage_type": "website",
                "llm_model": "gemma4:12b-mlx",
                "response_mode": "refine",
                "use_hyde": "on",
                "web_root_url": "https://docs.example.com",
            },
        )
        assert resp.status_code == 200
        project = Project.objects.get(display_name="Custom Params Website")
        assert project.llm_model == "gemma4:12b-mlx"
        assert project.response_mode == "refine"
        assert project.use_hyde is True

    def test_create_google_project_accepts_new_gemini_models(self, client, monkeypatch):
        user = User.objects.create_user(username="nov2_u4", password="password123")
        client.login(username="nov2_u4", password="password123")
        monkeypatch.setattr(
            "src.apps.projects.views.gfs.create_file_search_store",
            MagicMock(return_value="fileSearchStores/dynamic-gemini"),
        )

        resp = client.post(
            "/rag/projects/create/",
            {
                "display_name": "New Gemini GFS",
                "storage_type": "google",
                "llm_model": "gemini-4.0-pro",
            },
        )
        assert resp.status_code == 200
        project = Project.objects.get(display_name="New Gemini GFS")
        assert project.llm_model == "gemini-4.0-pro"

    def test_parameters_view_renders_danger_zone_and_saves_spike_thresholds(self, client):
        user = User.objects.create_user(username="nov2_u5", password="password123")
        client.login(username="nov2_u5", password="password123")
        project = Project.objects.create(
            project_id="nov2_params_proj",
            display_name="Spike Threshold Proj",
            storage_type="postgres",
            user=user,
        )

        get_resp = client.get(f"/rag/projects/{project.project_id}/parameters/")
        assert get_resp.status_code == 200
        html = get_resp.content.decode("utf-8")
        assert "Danger Zone" in html
        assert "Delete Project" in html
        assert 'id="document_parsing"' not in html
        assert 'list="discovered-llm-models"' in html

        post_resp = client.post(
            f"/rag/projects/{project.project_id}/parameters/",
            {
                "display_name": "Spike Threshold Proj",
                "llm_model": "gemini-3.7-flash",
                "response_mode": "compact",
                "thumbs_down_spike_threshold": "15.5",
                "thumbs_down_min_daily_votes": "8",
                "is_active": "on",
            },
            HTTP_HX_REQUEST="true",
        )
        assert post_resp.status_code == 200
        project.refresh_from_db()
        assert project.thumbs_down_spike_threshold == 15.5
        assert project.thumbs_down_min_daily_votes == 8

    def test_delete_project_from_parameters_requires_confirmation_and_ownership(self, client, monkeypatch):
        owner = User.objects.create_user(username="owner_del", password="password123")
        other = User.objects.create_user(username="other_del", password="password123")
        project = Project.objects.create(
            project_id="del_confirm_proj",
            display_name="Delete Me Safely",
            storage_type="postgres",
            user=owner,
        )
        Document.objects.create(project=project, document_name="terms.pdf", state="INDEXED")
        WebSource.objects.create(project=project, root_url="https://example.com", allowed_domain="example.com")

        mock_cleanup = MagicMock()
        monkeypatch.setattr("src.postgres_rag.cleanup_project_artifacts", mock_cleanup)

        # Unauthenticated blocked
        anon_resp = client.post(f"/rag/projects/{project.project_id}/delete/", {"confirm_name": "Delete Me Safely"})
        assert anon_resp.status_code in (302, 403)
        assert Project.objects.filter(project_id=project.project_id).exists()

        # Wrong user blocked
        client.login(username="other_del", password="password123")
        other_resp = client.post(f"/rag/projects/{project.project_id}/delete/", {"confirm_name": "Delete Me Safely"})
        assert other_resp.status_code == 403
        assert Project.objects.filter(project_id=project.project_id).exists()

        # Owner with mismatched confirmation name rejected
        client.login(username="owner_del", password="password123")
        bad_confirm = client.post(f"/rag/projects/{project.project_id}/delete/", {"confirm_name": "Wrong Name"})
        assert bad_confirm.status_code == 400
        assert Project.objects.filter(project_id=project.project_id).exists()

        # Owner with exact confirmation deletes project, sources, and calls cleanup
        ok_resp = client.post(
            f"/rag/projects/{project.project_id}/delete/",
            {"confirm_name": "Delete Me Safely"},
            HTTP_HX_REQUEST="true",
        )
        assert ok_resp.status_code == 200
        assert ok_resp.headers.get("HX-Redirect") == "/rag/dashboard/"
        mock_cleanup.assert_called_once_with("del_confirm_proj", ["terms.pdf"])
        assert not Project.objects.filter(project_id=project.project_id).exists()
        assert not Document.objects.filter(project__project_id=project.project_id).exists()
        assert not WebSource.objects.filter(project__project_id=project.project_id).exists()
