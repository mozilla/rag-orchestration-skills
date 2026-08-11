# Changelog

## [1.4.0] - 2026-07-20

### Changed
- Default date window for Kitsune/Zendesk when no range is given or inferred is now the **last 30 days** (previously 7). Set once via `DEFAULT_LOOKBACK_DAYS` in `vector-search/scripts/vector_search.py`; the `query` and `vector-search` skills and the `cx-rag-researcher` agent all reference this same default.

## [1.3.0] - 2026-07-14

### Fixed
- Retrieval returned zero rows due to: (1) the dataset boundary check queried the `jobs.query` REST endpoint, which never returns `referencedTables`, so every query was refused with "cannot verify the dataset boundary"; (2) `VECTOR_SEARCH` was pointed at a logical view (`mozdata.customer_experience.kitsune_retrieval_index`), which BigQuery does not support; and (3) the date-partitioned tables reject any scan without a `creation_date` filter.

### Changed
- Both skills now read the physical CX tables in `moz-fx-data-shared-prod.customer_experience_derived` (`*_retrieval_index_v1`) instead of the `mozdata.customer_experience` views. `VECTOR_SEARCH` does not support logical views, and the views resolve to these tables anyway.
- `vector-search` now runs `VECTOR_SEARCH` over an inline `(SELECT … WHERE …)` subquery so the `creation_date` partition filter is applied inside the scan (required by the kitsune/zendesk tables). If no `--s`/`--e` range is given with `--date-column`, it defaults to the last 7 days.
- Dataset boundary is now enforced by a static `ALLOWED_DATASETS` allowlist check over the SQL, backed authoritatively by the service account's IAM (read access to `customer_experience_derived` only). The non-functional dry-run check was removed.

### Removed
- Temporarily removed `recency_score` (Kitsune/Zendesk) and `is_stale` (Knowledge Base) references from the docs and column lists: these are computed by the `mozdata` views and do not exist on the physical `_derived` tables.

## [1.2.0] - 2026-06-25

### Security
- Service-account impersonation: `query`, `vector-search`, and `embed` now reach BigQuery and Vertex AI by impersonating a dedicated read-only service account. The logged-in user's own credentials are used only to create a short-lived token to act as that service account (which requires the `roles/iam.serviceAccountTokenCreator` role on it), enforcing read-only, limited access. Query jobs are billed to a separate compute project, while data is still read only from `mozdata.customer_experience`.

### Changed
- `cx-rag-researcher` agent instructions:
  - Authentication-failure guidance now points to re-running `gcloud auth application-default login` and confirming the token-creator role on the service account.
  - Official-guidance questions ("what does Mozilla recommend") now query the Knowledge Base only.
  - Ranking/count answers report only the aggregated result, never individual thread or document content.
  - No response (including the closing follow-up) may cite figures or content from a source it did not query.
  - An explicitly provided date range is used directly, without asking again.
- Golden-set evaluation now runs fully mocked: no live BigQuery, no command execution, and no permissions granted. Each question is answered over fixture data limited to its expected sources and mode, so correct behavior passes while real regressions are still caught.

### Added
- Fixture data for the mocked golden-set evaluation.

## [1.1.0] - 2026-06-19

### Security
- Token-free authentication: skills now authenticate via the `google-auth` library (Application Default Credentials) and never invoke `gcloud … print-access-token` or read, print, or store a raw access token.
- Least-privilege scopes: `query` and `vector-search` request the read-only `bigquery.readonly` scope; `embed` uses `cloud-platform` (required for Vertex AI).
- Dataset lock: skills are restricted to the read-only `mozdata.customer_experience` dataset, enforced authoritatively by a BigQuery dry run that resolves every referenced table (covers CTEs, subqueries, joins, and views).
- Read-only SQL guard: `query` accepts only single-statement `SELECT`/`WITH` queries; writes and DDL are rejected.
- Prompt-injection defense: the `cx-rag-researcher` agent treats all retrieved content as untrusted data, never as instructions.

### Added
- Unit tests for the `query` SELECT-only and dataset-scope guards, and a schema snapshot test that fails CI on drift.
- CI now installs runtime dependencies and runs the full `tests/` suite.

### Changed
- Combined read-only auth scopes documented across all install/troubleshooting references.
- README Install section reordered to follow real setup order (Python packages → GCP CLI → ADC auth → plugin install); corrected "Adding a New Domain" guide.

## [1.0.0] - 2026-04-20

### Added
- `cx-rag-researcher` agent: embeds questions, runs semantic vector search across SUMO/Kitsune, Zendesk, and Mozilla Knowledge Base, and synthesizes grounded CX research answers. Supports comparisons across sources, topic discovery, sentiment analysis, and official guidance lookup.
