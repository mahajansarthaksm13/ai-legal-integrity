"""Rate limiting and retention cleanup. Skipped when PostgreSQL is not reachable."""

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from legal_data.config import get_settings

try:
    psycopg.connect(get_settings().database_url, connect_timeout=2).close()
except psycopg.OperationalError:  # pragma: no cover
    pytest.skip("PostgreSQL not available", allow_module_level=True)

from app import workspace  # noqa: E402
from app.main import app  # noqa: E402
from legal_data.db import connection  # noqa: E402
from legal_data.pipeline import new_id  # noqa: E402

client = TestClient(app)


def test_rate_limit_returns_429_per_forwarded_ip():
    # An empty body fails validation (422) after the limiter has counted the request, so no jobs are created.
    first = {"X-Forwarded-For": "203.0.113.7, 10.0.0.1"}
    try:
        codes = [client.post("/api/v1/verifications", json={}, headers=first).status_code for _ in range(workspace.RATE_LIMIT)]
        assert codes == [422] * workspace.RATE_LIMIT
        blocked = client.post("/api/v1/verifications", json={}, headers=first)
        assert blocked.status_code == 429
        assert "Rate limit" in blocked.json()["detail"] and int(blocked.headers["Retry-After"]) > 0
        # Another address, and another endpoint for the same address, are counted separately.
        assert client.post("/api/v1/verifications", json={}, headers={"X-Forwarded-For": "203.0.113.8"}).status_code == 422
        assert client.post("/api/v1/documents", headers=first).status_code == 422
    finally:
        workspace._hits.clear()


def test_purge_expired_deletes_old_uploads_and_their_rows():
    old_doc, new_doc, job, rpt = new_id("doc"), new_id("doc"), new_id("job"), new_id("rpt")
    with connection() as conn:
        conn.execute(
            "INSERT INTO documents (id, name, format, uploaded_at) VALUES (%s, 'old', 'text', now() - interval '8 days'), (%s, 'new', 'text', now())",
            (old_doc, new_doc),
        )
        conn.execute(
            "INSERT INTO verifications (id, document_id, input, stages, report_id) VALUES (%s, %s, %s, %s, %s)",
            (job, old_doc, Jsonb({}), Jsonb([]), rpt),
        )
        conn.execute("INSERT INTO reports (id, verification_id, document_id, state) VALUES (%s, %s, %s, 'complete')", (rpt, job, old_doc))
        conn.execute("INSERT INTO activity (kind, report_id, detail) VALUES ('verification_started', %s, 'old')", (rpt,))
    try:
        workspace.purge_expired(7)  # count not asserted: a concurrent run on the shared DB may purge these rows first
        with connection() as conn:
            left = conn.execute(
                """SELECT (SELECT count(*) FROM documents WHERE id = %(old)s) + (SELECT count(*) FROM verifications WHERE id = %(job)s)
                        + (SELECT count(*) FROM reports WHERE id = %(rpt)s) + (SELECT count(*) FROM activity WHERE report_id = %(rpt)s) AS n,
                          (SELECT count(*) FROM documents WHERE id = %(new)s) AS kept""",
                {"old": old_doc, "new": new_doc, "job": job, "rpt": rpt},
            ).fetchone()
        assert left == {"n": 0, "kept": 1}
    finally:
        with connection() as conn:
            conn.execute("DELETE FROM documents WHERE id = %s", (new_doc,))
