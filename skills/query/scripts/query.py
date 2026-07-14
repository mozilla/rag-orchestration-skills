#!/usr/bin/env python3
r"""
Runs a direct read-only SQL query against the Customer Experience tables.

This skill can only ever read tables and views in the datasets listed in
ALLOWED_DATASETS (the physical CX tables); any reference to another project or
dataset is rejected, and only read-only SELECT queries are accepted. A static check
rejects any out-of-allowlist reference before the query runs; the authoritative read
boundary is the service account's IAM, which grants read access to that dataset only,
so BigQuery rejects any out-of-bounds read no matter how the SQL is written.

Usage:
    python scripts/query.py --sql "SELECT topic, COUNT(*) AS count
        FROM \`moz-fx-data-shared-prod.customer_experience_derived.kitsune_retrieval_index_v1\`
        WHERE creation_date BETWEEN '2026-03-01' AND '2026-03-31'
        GROUP BY topic ORDER BY count DESC LIMIT 10"

    (The kitsune_ and zendesk_ retrieval indexes are date-partitioned and REQUIRE a
    creation_date filter for partition elimination; a query without one is rejected
    by BigQuery.)

    ({project} may be used as a placeholder for the project — it is replaced with
    the locked project at runtime.)

Prerequisites:
    Python packages: google-auth, requests  ->  pip install google-auth requests
    The Google Cloud account currently authenticated via `gcloud auth application-default
    login` is used only to impersonate the service account defined in SERVICE_ACCOUNT and
    requires the roles/iam.serviceAccountTokenCreator role on that service account. Using
    the service account enforces a read only limited access.

    Authentication is delegated to the google-auth library: it loads and refreshes
    the credentials and attaches them to each request. This script never invokes
    `print-access-token` and never reads, prints, or stores an access token.
"""

import argparse
import re
import sys

# Data boundary: the only project / dataset this skill may ever READ. Any table or
# view inside this dataset is allowed; anything outside it is rejected. These are the
# physical CX tables (the mozdata.customer_experience views resolve here, and
# VECTOR_SEARCH does not support logical views, so both skills read the base tables).
PROJECT = "moz-fx-data-shared-prod"
DATASET = "customer_experience_derived"

# The only (project, dataset) pairs this skill may read. This static allowlist is a
# fast, clear first check; the authoritative boundary is the service account's IAM,
# which grants read access to this dataset only — BigQuery rejects any read outside it
# no matter how the SQL is written.
ALLOWED_DATASETS = {
    (PROJECT, DATASET),
}

# Compute / billing project: query jobs are created and billed here (the service
# account's bigquery.jobUser role lives in this project). Data is still read
# exclusively from PROJECT.DATASET above, cross-project into mozdata.
JOB_PROJECT = "moz-fx-data-proto"

# Least-privilege scope: read-only BigQuery access (no write/DDL at the token level).
SCOPES = ["https://www.googleapis.com/auth/bigquery.readonly"]

# This skill connects to BigQuery using a service account.
# Your own BigQuery credentials are only used to create a new and temporary read-only
# access token on behalf of the service account.
SERVICE_ACCOUNT = "bq-dev-sandbox@moz-fx-data-proto.iam.gserviceaccount.com"

# Cost / size guards. maximumBytesBilled makes BigQuery cancel (and not bill) any
# query that would scan more than this, capping runaway-cost scans. maxResults
# caps how many rows a single response returns, bounding client memory.
MAX_BYTES_BILLED = 50 * 2**30   # 50 GiB
MAX_RESULT_ROWS = 10_000

# Write / DDL / DCL keywords that must never appear anywhere in an accepted query.
# (REPLACE and EXCEPT are intentionally omitted — they are read-only SELECT modifiers.)
_FORBIDDEN_SQL = re.compile(
    r"\b(INSERT|UPDATE|DELETE|MERGE|CREATE|DROP|ALTER|TRUNCATE|GRANT|REVOKE|"
    r"CALL|LOAD|EXPORT)\b",
    re.IGNORECASE,
)


def _strip_sql(sql: str) -> str:
    """Remove comments and string literals so the guards can't be fooled or tripped
    by keywords/identifiers that appear inside a comment or a quoted value."""
    sql = re.sub(r"--[^\n]*", " ", sql)                      # line comments
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)    # block comments
    sql = re.sub(r"'(?:[^'\\]|\\.)*'", "''", sql)            # single-quoted strings
    sql = re.sub(r'"(?:[^"\\]|\\.)*"', '""', sql)            # double-quoted strings
    return sql


def assert_select_only(sql: str) -> None:
    """Exit unless `sql` is a single read-only SELECT (optionally WITH ... SELECT).

    Rejects multiple statements and any write/DDL keyword anywhere — including
    inside a CTE, subquery, or EXISTS clause."""
    stripped = _strip_sql(sql).strip()
    if ";" in stripped.rstrip().rstrip(";"):
        print("Only a single statement is allowed (no ';'-separated statements).", file=sys.stderr)
        sys.exit(1)
    if not re.match(r"^\(*\s*(SELECT|WITH)\b", stripped, re.IGNORECASE):
        print("Only read-only SELECT queries are allowed.", file=sys.stderr)
        sys.exit(1)
    if _FORBIDDEN_SQL.search(stripped):
        print("Only read-only SELECT queries are allowed (write/DDL keywords are not permitted).", file=sys.stderr)
        sys.exit(1)


def out_of_scope_datasets(sql: str) -> list[str]:
    """Return the fully-qualified `project.dataset` of any table the SQL references
    that is not in ALLOWED_DATASETS. Empty list means every reference is in-bounds.

    This reads the SQL text rather than asking BigQuery: comments and string literals
    are stripped first, then every fully-qualified `project.dataset.table` reference is
    checked against the allowlist. It is a fast first check, not the authoritative
    boundary — the service account's IAM (read access to the allowed dataset only) is
    what ultimately prevents any out-of-bounds read."""
    text = _strip_sql(sql).replace("`", "")
    # A fully-qualified reference is project.dataset.table; INFORMATION_SCHEMA and the
    # like add trailing parts, but project.dataset are still the first two.
    refs = re.findall(r"\b([A-Za-z0-9-]+)\.([A-Za-z0-9_]+)\.[A-Za-z0-9_]+", text)
    return sorted({f"{p}.{d}" for p, d in refs if (p, d) not in ALLOWED_DATASETS})


def get_auth() -> "object":
    """Return an authorized HTTP session that impersonates a service account.

    Your Application Default Credentials are used only to mint a short-lived,
    read-only access token for the service account defined in SERVICE_ACCOUNT; every
    request is signed with that token, so BigQuery is reached as the service
    account, not as you. No token is ever read, printed, or stored.
    """
    try:
        import google.auth
        from google.auth import impersonated_credentials
        from google.auth.exceptions import DefaultCredentialsError
        from google.auth.transport.requests import AuthorizedSession
    except ImportError:
        print("Missing dependency. Install with: pip install google-auth requests", file=sys.stderr)
        sys.exit(1)

    try:
        source, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    except DefaultCredentialsError:
        print("GCP authentication required. Run: gcloud auth application-default login", file=sys.stderr)
        sys.exit(1)

    credentials = impersonated_credentials.Credentials(
        source_credentials=source,
        target_principal=SERVICE_ACCOUNT,
        target_scopes=SCOPES,
    )
    return AuthorizedSession(credentials)


def _request(session, url: str, payload: dict | None = None) -> dict:
    try:
        resp = session.post(url, json=payload, timeout=60) if payload is not None \
            else session.get(url, timeout=60)
    except Exception as e:
        print(f"Network error: {e}", file=sys.stderr)
        sys.exit(1)

    if resp.status_code == 401:
        print("Authentication rejected (401). Run: gcloud auth application-default login", file=sys.stderr)
        sys.exit(1)
    if resp.status_code >= 400:
        try:
            msg = resp.json().get("error", {}).get("message", f"HTTP {resp.status_code}")
        except Exception:
            msg = f"HTTP {resp.status_code}"
        print(f"API error: {msg}", file=sys.stderr)
        sys.exit(1)
    return resp.json()


def assert_query_in_scope(sql: str) -> None:
    """Refuse the query unless every fully-qualified table it references lives in an
    allowed (project, dataset).

    This is a static check over the SQL text. The authoritative read boundary is the
    service account's IAM: it is granted read access to the allowed dataset only, so
    BigQuery itself rejects any read outside it regardless of how the SQL is written.
    This guard just fails fast with a clear message before the query runs."""
    bad = out_of_scope_datasets(sql)
    if bad:
        allowed = ", ".join(f"{p}.{d}" for p, d in sorted(ALLOWED_DATASETS))
        print(
            f"Refusing to run: query references {', '.join(bad)}, outside the allowed "
            f"dataset(s) ({allowed}). This skill may only read tables and views there.",
            file=sys.stderr,
        )
        sys.exit(1)


def run_query(sql: str, session) -> list[dict]:
    assert_query_in_scope(sql)
    url = f"https://bigquery.googleapis.com/bigquery/v2/projects/{JOB_PROJECT}/queries"
    resp = _request(session, url, {
        "query": sql,
        "useLegacySql": False,
        "timeoutMs": 30000,
        "maximumBytesBilled": str(MAX_BYTES_BILLED),
        "maxResults": MAX_RESULT_ROWS,
    })
    while not resp.get("jobComplete"):
        job_id = resp["jobReference"]["jobId"]
        resp = _request(
            session,
            f"https://bigquery.googleapis.com/bigquery/v2/projects/{JOB_PROJECT}"
            f"/queries/{job_id}?timeoutMs=30000",
        )
    fields = resp.get("schema", {}).get("fields", [])
    rows = resp.get("rows", [])
    col_names = [f["name"] for f in fields]
    return [dict(zip(col_names, (cell.get("v") for cell in row["f"]))) for row in rows]


def format_results(rows: list[dict]) -> str:
    if not rows:
        return "No results."
    headers = list(rows[0].keys())
    col_widths = {
        h: max(len(h), max((len(str(r.get(h) or "")) for r in rows), default=0))
        for h in headers
    }
    sep = "  ".join("-" * col_widths[h] for h in headers)
    lines = [
        "  ".join(h.ljust(col_widths[h]) for h in headers),
        sep,
    ]
    for row in rows:
        lines.append("  ".join(str(row.get(h) or "").ljust(col_widths[h]) for h in headers))
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a read-only SQL query against the CX tables.")
    parser.add_argument("--sql", required=True,
                        help=f"Read-only SELECT over {PROJECT}.{DATASET}.<index>. {{project}} is allowed as a placeholder.")
    args = parser.parse_args()

    sql = args.sql.replace("{project}", PROJECT)
    assert_select_only(sql)

    session = get_auth()
    print("Running query...", file=sys.stderr, flush=True)
    rows = run_query(sql, session)
    print(f"  {len(rows)} rows returned.", file=sys.stderr)
    print(format_results(rows))


if __name__ == "__main__":
    main()
