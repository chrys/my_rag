"""Unit tests for Task 8 + Admin Toggles: Admin UI, Parameters UI, DRF API, & OpenAPI sync."""

import json
from pathlib import Path

import pytest
import yaml
from django.contrib.auth.models import User
from django.test import RequestFactory
from rest_framework.test import APIClient

from src.apps.decisions.admin import ProjectDecisionConfigAdmin
from src.apps.decisions.models import ProjectDecisionConfig
from src.apps.my_rag_project.admin import custom_admin_site
from src.apps.projects.admin import ProjectAdmin, ProjectAdminForm
from src.apps.projects.models import Project


@pytest.mark.django_db
def test_dashboard_parameters_renders_decisions_panel_for_postgres_admin_only(client):
    """RED: Parameters tab renders editable Gemini Decisions API controls for staff/admin on postgres projects."""
    admin_user = User.objects.create_user(username="pg_param_admin", password="password123", is_staff=True)
    regular_user = User.objects.create_user(username="pg_param_regular", password="password123")

    pg_project = Project.objects.create(
        project_id="postgres_ui_param",
        display_name="PG UI Project",
        user=regular_user,
        storage_type="postgres",
    )
    gfs_project = Project.objects.create(
        project_id="google_ui_param",
        display_name="GFS UI Project",
        user=regular_user,
        storage_type="google",
        external_store_id="fileSearchStores/ui-test",
    )

    client.force_login(admin_user)
    resp_pg = client.get(f"/rag/projects/{pg_project.project_id}/parameters/")
    assert resp_pg.status_code == 200
    assert b"Gemini Decisions API" in resp_pg.content
    assert b'name="is_enabled"' in resp_pg.content
    assert b'name="chunk_quality_threshold"' in resp_pg.content

    resp_gfs = client.get(f"/rag/projects/{gfs_project.project_id}/parameters/")
    assert resp_gfs.status_code == 200
    assert b'name="chunk_quality_threshold"' not in resp_gfs.content

    # Regular project owner also sees editable toggle inputs
    client.force_login(regular_user)
    resp_regular = client.get(f"/rag/projects/{pg_project.project_id}/parameters/")
    assert resp_regular.status_code == 200
    assert b"Gemini Decisions API" in resp_regular.content
    assert b'name="decisions_section_present"' in resp_regular.content
    assert b'name="is_enabled"' in resp_regular.content


@pytest.mark.django_db
def test_dashboard_parameters_saves_decision_config_fields_for_admin(client):
    """RED: Admin Parameters POST updates ProjectDecisionConfig master switch, toggles, thresholds, and taxonomy JSON."""
    admin_user = User.objects.create_user(username="pg_save_admin", password="password123", is_staff=True)
    client.force_login(admin_user)

    project = Project.objects.create(
        project_id="postgres_ui_save",
        display_name="PG Save Project",
        user=admin_user,
        storage_type="postgres",
    )

    custom_categories = {
        "policy": "Corporate policies",
        "runbook": "Production incident runbooks",
    }

    resp = client.post(
        f"/rag/projects/{project.project_id}/parameters/",
        {
            "display_name": "PG Save Project",
            "llm_model": "gemini/gemini-2.5-flash-lite",
            "response_mode": "compact",
            "is_active": "on",
            "decisions_section_present": "1",
            # is_enabled omitted (unchecked -> False)
            "enable_batch_metadata_tagging": "on",
            "enable_chunk_quality_filter": "on",
            "chunk_quality_threshold": "2.6",
            "enable_pre_retrieval_filters": "on",
            "metadata_filter_confidence": "0.75",
            "enable_ambiguity_check": "on",
            "ambiguity_threshold": "1.8",
            "enable_crag_gate": "on",
            "crag_sufficiency_threshold": "0.80",
            "enable_crag_web_fallback": "on",
            "enable_groundedness_check": "on",
            "groundedness_threshold": "0.78",
            "citation_accuracy_threshold": "2.5",
            # enable_injection_shield intentionally omitted (unchecked -> False)
            "injection_threshold": "0.85",
            "document_category_choices": json.dumps(custom_categories),
        },
        HTTP_HX_REQUEST="true",
    )

    assert resp.status_code == 200
    config = ProjectDecisionConfig.objects.get(project=project)
    assert config.is_enabled is False
    assert config.chunk_quality_threshold == pytest.approx(2.6)
    assert config.metadata_filter_confidence == pytest.approx(0.75)
    assert config.ambiguity_threshold == pytest.approx(1.8)
    assert config.crag_sufficiency_threshold == pytest.approx(0.80)
    assert config.enable_crag_web_fallback is True
    assert config.groundedness_threshold == pytest.approx(0.78)
    assert config.citation_accuracy_threshold == pytest.approx(2.5)
    assert config.enable_injection_shield is False
    assert config.injection_threshold == pytest.approx(0.85)
    assert config.document_category_choices == custom_categories


@pytest.mark.django_db
def test_dashboard_parameters_owner_can_toggle_decision_config_and_non_owner_cannot(client):
    """Regular project owner can toggle ProjectDecisionConfig; unrelated non-owner is denied."""
    owner = User.objects.create_user(username="pg_nonadmin_owner", password="password123")
    other_user = User.objects.create_user(username="pg_other_user", password="password123")

    project = Project.objects.create(
        project_id="postgres_ui_nonadmin",
        display_name="PG NonAdmin Project",
        user=owner,
        storage_type="postgres",
    )

    # Non-owner cannot mutate
    client.force_login(other_user)
    resp_other = client.post(
        f"/rag/projects/{project.project_id}/parameters/",
        {
            "display_name": "Hijacked",
            "llm_model": "gemini/gemini-2.5-flash-lite",
            "response_mode": "compact",
            "decisions_section_present": "1",
        },
        HTTP_HX_REQUEST="true",
    )
    assert resp_other.status_code in (403, 404)

    # Owner can disable Decisions API
    client.force_login(owner)
    resp = client.post(
        f"/rag/projects/{project.project_id}/parameters/",
        {
            "display_name": "PG NonAdmin Updated",
            "llm_model": "gemini/gemini-2.5-flash-lite",
            "response_mode": "compact",
            "is_active": "on",
            "decisions_section_present": "1",
            # is_enabled omitted -> False
            "chunk_quality_threshold": "1.9",
        },
        HTTP_HX_REQUEST="true",
    )

    assert resp.status_code == 200
    project.refresh_from_db()
    assert project.display_name == "PG NonAdmin Updated"

    config = ProjectDecisionConfig.objects.get(project=project)
    assert config.is_enabled is False
    assert config.chunk_quality_threshold == pytest.approx(1.9)


@pytest.mark.django_db
def test_drf_decisions_config_get_and_patch_by_admin():
    """RED: Staff/admin user can GET and PATCH /rag/api/projects/<project_id>/decisions-config/."""
    admin_user = User.objects.create_user(username="api_dec_admin", password="password123", is_staff=True)
    owner = User.objects.create_user(username="api_dec_owner", password="password123")
    project = Project.objects.create(
        project_id="postgres_api_cfg",
        display_name="API Config Project",
        user=owner,
        storage_type="postgres",
    )

    api_client = APIClient()
    api_client.force_authenticate(user=admin_user)

    get_resp = api_client.get(f"/rag/api/projects/{project.project_id}/decisions-config/")
    assert get_resp.status_code == 200
    assert get_resp.json()["is_enabled"] is True
    assert get_resp.json()["chunk_quality_threshold"] == pytest.approx(2.2)

    patch_resp = api_client.patch(
        f"/rag/api/projects/{project.project_id}/decisions-config/",
        data={
            "is_enabled": False,
            "chunk_quality_threshold": 2.9,
            "enable_crag_web_fallback": True,
            "ambiguity_threshold": 1.7,
        },
        format="json",
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["is_enabled"] is False
    assert patch_resp.json()["chunk_quality_threshold"] == pytest.approx(2.9)
    assert patch_resp.json()["enable_crag_web_fallback"] is True

    config = ProjectDecisionConfig.objects.get(project=project)
    assert config.is_enabled is False
    assert config.chunk_quality_threshold == pytest.approx(2.9)
    assert config.ambiguity_threshold == pytest.approx(1.7)


@pytest.mark.django_db
def test_drf_decisions_config_rejects_non_admin_even_owner():
    """RED: Non-admin user (even project owner) receives 403 Forbidden on decisions-config."""
    owner = User.objects.create_user(username="cfg_owner_2", password="password123")
    project = Project.objects.create(
        project_id="postgres_api_cfg_owned",
        display_name="Owned Config Project",
        user=owner,
        storage_type="postgres",
    )

    api_client = APIClient()
    api_client.force_authenticate(user=owner)

    get_resp = api_client.get(f"/rag/api/projects/{project.project_id}/decisions-config/")
    assert get_resp.status_code == 403

    patch_resp = api_client.patch(
        f"/rag/api/projects/{project.project_id}/decisions-config/",
        data={"is_enabled": False},
        format="json",
    )
    assert patch_resp.status_code == 403
    assert ProjectDecisionConfig.objects.get(project=project).is_enabled is True


@pytest.mark.django_db
def test_project_admin_form_exposes_and_toggles_decisions_api_tab():
    """RED: ProjectAdmin includes a 'Decisions API' tab and ProjectAdminForm saves toggles to ProjectDecisionConfig."""
    fieldset_names = [name for name, _ in ProjectAdmin.fieldsets]
    assert "Decisions API" in fieldset_names

    project = Project.objects.create(
        project_id="postgres_admin_form_test",
        display_name="Admin Form Project",
        storage_type="postgres",
    )

    form = ProjectAdminForm(
        data={
            "project_id": project.project_id,
            "display_name": project.display_name,
            "storage_type": "postgres",
            "response_mode": "compact",
            "document_parsing": "markitdown",
            "embedding_model": "models/gemini-embedding-001",
            "llm_model": "gemini/gemini-2.5-flash-lite",
            "is_active": True,
            "document_count": 0,
            # Toggle master switch OFF and CRAG OFF, keep others ON
            "decisions_is_enabled": False,
            "decisions_enable_batch_metadata_tagging": True,
            "decisions_enable_chunk_quality_filter": True,
            "decisions_chunk_quality_threshold": 2.4,
            "decisions_enable_pre_retrieval_filters": True,
            "decisions_metadata_filter_confidence": 0.65,
            "decisions_enable_ambiguity_check": True,
            "decisions_ambiguity_threshold": 1.6,
            "decisions_enable_crag_gate": False,
            "decisions_crag_sufficiency_threshold": 0.75,
            "decisions_enable_crag_web_fallback": True,
            "decisions_enable_groundedness_check": True,
            "decisions_groundedness_threshold": 0.72,
            "decisions_citation_accuracy_threshold": 2.1,
            "decisions_enable_injection_shield": True,
            "decisions_injection_threshold": 0.80,
        },
        instance=project,
    )
    assert form.is_valid(), form.errors
    form.save()

    cfg = ProjectDecisionConfig.objects.get(project=project)
    assert cfg.is_enabled is False
    assert cfg.enable_crag_gate is False
    assert cfg.enable_crag_web_fallback is True
    assert cfg.chunk_quality_threshold == pytest.approx(2.4)
    assert cfg.injection_threshold == pytest.approx(0.80)


@pytest.mark.django_db
def test_project_decision_config_admin_bulk_actions_and_list_editable():
    """RED: ProjectDecisionConfigAdmin exposes is_enabled in list_editable and bulk enable/disable actions."""
    project = Project.objects.create(
        project_id="postgres_admin_bulk",
        display_name="Bulk Action Project",
        storage_type="postgres",
    )
    model_admin = ProjectDecisionConfigAdmin(ProjectDecisionConfig, custom_admin_site)
    assert "is_enabled" in model_admin.list_editable

    request = RequestFactory().post("/rag/admin/")
    request.user = User.objects.create_user(username="bulk_staff", password="pw", is_staff=True)
    from django.contrib.messages.storage.fallback import FallbackStorage
    setattr(request, "session", "session")
    setattr(request, "_messages", FallbackStorage(request))

    qs = ProjectDecisionConfig.objects.filter(project=project)
    model_admin.disable_decisions_api(request, qs)
    assert ProjectDecisionConfig.objects.get(project=project).is_enabled is False

    model_admin.enable_decisions_api(request, qs)
    assert ProjectDecisionConfig.objects.get(project=project).is_enabled is True


def test_openapi_swagger_files_include_decisions_config_endpoint():
    """RED: Both external_swagger.yaml and swgger.yaml document /projects/{id}/decisions-config/ and is_enabled."""
    root = Path(__file__).resolve().parents[3]
    swgger_spec = yaml.safe_load((root / "Documentation/API/swgger.yaml").read_text(encoding="utf-8"))
    assert "/projects/{id}/decisions-config/" in swgger_spec["paths"]
    assert "ProjectDecisionConfig" in swgger_spec["components"]["schemas"]
    assert "is_enabled" in swgger_spec["components"]["schemas"]["ProjectDecisionConfig"]["properties"]

    external_text = (root / "Documentation/API/external_swagger.yaml").read_text(encoding="utf-8")
    assert "/projects/{id}/decisions-config/:" in external_text
    assert "ProjectDecisionConfig:" in external_text
    assert "is_enabled:" in external_text
