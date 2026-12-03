"""Shared save-time Hybrid Search schema synchronization helper."""

import logging
from typing import Optional, Tuple

from src.apps.projects.models import Project

logger = logging.getLogger(__name__)

HYBRID_SCHEMA_READY_MSG = "Full-text search index ready — no re-embedding required"


def sync_project_hybrid_schema(
    project: Optional[Project],
    previous_config: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Synchronize PostgreSQL FTS column/GIN index when Hybrid Search is enabled.

    Returns (confirmation_message, warning_message). On failure during a dictionary
    change, restores previous_config on the Project row so Django and Postgres never drift.
    """
    if project is None or project.storage_type != "postgres" or not project.enable_hybrid_search:
        return None, None

    from src.apps.documents.hybrid_search import ensure_hybrid_search_schema

    try:
        res = ensure_hybrid_search_schema(project.project_id, project.hybrid_text_search_config)
        if res.get("status") in {"created", "rebuilt", "ensured"}:
            return HYBRID_SCHEMA_READY_MSG, None
        return None, None
    except Exception as exc:
        logger.warning("Hybrid schema backfill failed for %s: %s", project.project_id, exc)
        if previous_config and previous_config != project.hybrid_text_search_config:
            project.hybrid_text_search_config = previous_config
            project.save(update_fields=["hybrid_text_search_config"])
            return (
                None,
                f"Hybrid Search schema rebuild failed ({exc}); kept '{previous_config}' dictionary.",
            )
        return (
            None,
            f"Hybrid Search schema backfill failed ({exc}). Queries will fail open to dense retrieval until the next save.",
        )
