# Documents & Ingestion Domain (`src/apps/documents`)

## Scope & Responsibilities
- Owns document upload, hygiene validation, deduplication, chunking, structural grading, and multi-backend indexing across `postgres`, `google`, and `local` stores.
- Manages external knowledge connectors: Obsidian vaults (`ObsidianVaultSource`, `ObsidianNote`), Google Calendar (`GoogleCalendarSource`, `GoogleCalendarEvent`), and Web Crawling (`WebSource`, `WebCrawledPage`).
- Interfaces with root RAG engines (`src/postgres_rag.py`, `src/local_rag.py`, `src/google_file_search.py`).

## Domain Invariants
- **Document Hygiene & Deduplication:** All uploaded files must pass hygiene checks (zero-byte rejection, supported extension validation, UTF-8/binary verification) and SHA-256 `content_hash` calculation before indexing. Handle duplicates and revisions explicitly through the duplicate/revision modal flow.
- **Chunking Strategies:** Respect document-level or project-level chunking configuration (`auto_detect`, `markdown`, `code`, `hierarchical`, `sentence`) and enrich all chunk metadata with `folder`, `file_name`, and `project_id`.
- **Obsidian Vault Hygiene:** `scan_obsidian_vault` must prune reserved directories (`_resources`, `Templates`, `.obsidian`, `.git`), exclude binary/media and proprietary extensions (`.canvas`, `.base`), skip draft notes starting with `Untitled`, and sanitize wikilinks via `sanitize_obsidian_markdown`.
- **Web Crawler Boundaries:** `web_crawler_services.py` must normalize URLs via `sanitize_url` (stripping fragments and tracking params like `utm_*`, `fbclid`), enforce domain/subpath boundaries (`is_within_boundary`), and strip boilerplate via Trafilatura before vector ingestion.
- **Google File Search Resource Names:** Track both `external_document_id` and `store_file_id` on `Document` records for clean deletion and synchronization with Google File Search stores.

## Service & Module Interfaces
- `models.py`: `Document`, `ObsidianVaultSource`, `ObsidianNote`, `GoogleCalendarSource`, `GoogleCalendarEvent`, `WebSource`, `WebCrawledPage`.
- `services.py`: Obsidian scanning/sync lifecycle, structural grading, LlamaIndex `PGVectorStore` ingestion, and safe PostgreSQL table naming (`get_safe_table_name`, `get_vector_store`).
- `google_calendar_services.py`: OAuth2 authorization URL builder, token exchange/refresh using `git_ignore/client_secret_*.json`, event-to-Markdown conversion with YAML frontmatter, and sync lifecycle.
- `web_crawler_services.py`: Sitemap discovery, BFS spidering, HTML extraction, and vector indexing.
- `views.py` & `api_views.py`: Upload/delete endpoints, source synchronization triggers, document inspection modals, and `DocumentViewSet`.

## Verification Commands
```bash
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/documents -q --tb=short
```
