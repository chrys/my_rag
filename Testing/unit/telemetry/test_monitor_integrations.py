"""TDD tests for Monitor 3-Tab Shell & Tab 1 (Integrations Health)."""

from unittest.mock import MagicMock
import httpx
import pytest
from django.contrib.auth.models import User
from django.core.cache import cache

from src.apps.projects.models import Project
from src.apps.telemetry.monitor_services import IntegrationHealthService


@pytest.fixture(autouse=True)
def _clear_monitor_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.mark.django_db
class TestIntegrationHealthService:
    def test_postgres_health_up_and_15s_cache(self, monkeypatch):
        project = Project.objects.create(project_id="mon_pg_1", display_name="Mon PG", storage_type="postgres")
        calls = {"count": 0}

        def _fake_pg():
            calls["count"] += 1
            return True, ""

        monkeypatch.setattr("src.apps.telemetry.monitor_services.test_postgres_connection", _fake_pg)

        first = IntegrationHealthService.check_postgres_health(project)
        second = IntegrationHealthService.check_postgres_health(project)

        assert first["status"] == "UP"
        assert first["storage_mode"] == "postgres"
        assert isinstance(first["latency_ms"], int)
        assert second["status"] == "UP"
        assert calls["count"] == 1

    def test_postgres_health_down_sanitizes_credentials(self, monkeypatch):
        project = Project.objects.create(project_id="mon_pg_down", display_name="Mon PG Down", storage_type="postgres")
        monkeypatch.setattr(
            "src.apps.telemetry.monitor_services.test_postgres_connection",
            lambda: (False, "FATAL: password authentication failed for user 'secret_user' at postgres://u:supersecret@db.host:5432/prod"),
        )

        res = IntegrationHealthService.check_postgres_health(project, force_refresh=True)
        assert res["status"] == "DOWN"
        assert "supersecret" not in res["error_message"]

    def test_gemini_health_states_and_60s_cache(self, monkeypatch):
        project = Project.objects.create(
            project_id="mon_gem_1",
            display_name="Mon Gem",
            storage_type="postgres",
            llm_model="gemini-3.7-flash",
        )

        # UNCONFIGURED when keys missing
        monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        unconf = IntegrationHealthService.check_gemini_health(project, force_refresh=True)
        assert unconf["status"] == "UNCONFIGURED"
        assert unconf["configured_model"] == "gemini-3.7-flash"

        # ACTIVE on 200 and cached for 60s
        monkeypatch.setenv("GOOGLE_API_KEY", "AIza_TOP_SECRET_KEY_12345")
        calls = {"count": 0}

        def _ok_get(*args, **kwargs):
            calls["count"] += 1
            resp = MagicMock()
            resp.status_code = 200
            return resp

        monkeypatch.setattr("src.apps.telemetry.monitor_services.httpx.get", _ok_get)
        active1 = IntegrationHealthService.check_gemini_health(project, force_refresh=True)
        active2 = IntegrationHealthService.check_gemini_health(project)
        assert active1["status"] == "ACTIVE"
        assert active2["status"] == "ACTIVE"
        assert calls["count"] == 1

        # 401 Unauthorized -> DOWN without leaking key
        def _unauth_get(*args, **kwargs):
            resp = MagicMock()
            resp.status_code = 401
            return resp

        monkeypatch.setattr("src.apps.telemetry.monitor_services.httpx.get", _unauth_get)
        unauth = IntegrationHealthService.check_gemini_health(project, force_refresh=True)
        assert unauth["status"] == "DOWN"
        assert "401" in unauth["error_message"] or "Invalid" in unauth["error_message"]
        assert "AIza_TOP_SECRET_KEY_12345" not in unauth["error_message"]

        # 429 Quota -> DEGRADED
        def _quota_get(*args, **kwargs):
            resp = MagicMock()
            resp.status_code = 429
            return resp

        monkeypatch.setattr("src.apps.telemetry.monitor_services.httpx.get", _quota_get)
        degraded = IntegrationHealthService.check_gemini_health(project, force_refresh=True)
        assert degraded["status"] == "DEGRADED"
        assert "429" in degraded["error_message"] or "Rate" in degraded["error_message"]

        # Timeout -> DOWN
        monkeypatch.setattr(
            "src.apps.telemetry.monitor_services.httpx.get",
            MagicMock(side_effect=httpx.TimeoutException("Timed out")),
        )
        timed_out = IntegrationHealthService.check_gemini_health(project, force_refresh=True)
        assert timed_out["status"] == "DOWN"
        assert "timeout" in timed_out["error_message"].lower()

    def test_manual_recheck_5s_cooldown_and_view_permissions(self, client, monkeypatch):
        owner = User.objects.create_user(username="mon_owner", password="pw")
        other = User.objects.create_user(username="mon_other", password="pw")
        project = Project.objects.create(project_id="mon_view_p1", display_name="Mon View", storage_type="postgres", user=owner)

        monkeypatch.setattr("src.apps.telemetry.monitor_services.test_postgres_connection", lambda: (True, ""))
        monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)

        client.login(username="mon_other", password="pw")
        assert client.get(f"/rag/projects/{project.project_id}/monitor/integrations/").status_code == 403

        client.login(username="mon_owner", password="pw")
        resp = client.get(f"/rag/projects/{project.project_id}/monitor/integrations/?force=1")
        assert resp.status_code == 200
        assert b"PostgreSQL" in resp.content
        assert b"Gemini API" in resp.content

        # Second immediate force refresh hits 5s cooldown notice
        resp2 = client.get(f"/rag/projects/{project.project_id}/monitor/integrations/?force=1")
        assert resp2.status_code == 200
        assert b"Please wait" in resp2.content or b"cooldown" in resp2.content.lower()
