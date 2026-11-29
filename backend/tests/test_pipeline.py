"""Pipeline tests. Text helpers run anywhere; the end-to-end job needs PostgreSQL with SC judgments loaded."""

import psycopg
import pytest

from legal_data.config import get_settings
from legal_data.pipeline import best_sentence, extract_pages, identify_claims, sentences


def test_sentences_keep_case_names_and_section_abbreviations_whole():
    text = "In Asha Rao v. State of Northbridge, the Court held so. Under s. 63 of the Act, certificates are required."
    assert sentences(text) == [
        "In Asha Rao v. State of Northbridge, the Court held so.",
        "Under s. 63 of the Act, certificates are required.",
    ]


def test_heuristic_claims_and_highlight_are_exact_substrings():
    pages = extract_pages("text", None, "Intro words only here.\n\nThe Court held in 2023 INSC 1043 that bail is the rule. Thanks.")
    claims = identify_claims(pages)
    assert [c["text"] for c in claims] == ["The Court held in 2023 INSC 1043 that bail is the rule."]
    para = "Facts were stated. Bail is the rule and jail the exception. Appeal dismissed."
    assert best_sentence(para, "bail is the rule") in para


def _db_ready() -> bool:
    try:
        with psycopg.connect(get_settings().database_url, connect_timeout=2) as conn:
            return conn.execute("SELECT count(*) FROM citation_index").fetchone()[0] > 0
    except psycopg.Error:
        return False


@pytest.mark.skipif(not _db_ready(), reason="PostgreSQL with SC judgments not available")
def test_job_end_to_end():
    from fastapi.testclient import TestClient

    from app.main import app
    from legal_data.db import connection

    with connection() as conn:
        real = conn.execute(
            "SELECT raw FROM citation_index WHERE key LIKE 'INSC:%%' ORDER BY authority_id LIMIT 1"
        ).fetchone()["raw"]
    text = (
        f"The Supreme Court in {real} considered the scope of judicial review of administrative action.\n\n"
        "The Court in Fake Party v. Union of India, 2021 INSC 99999, held that every contract is void."
    )
    client = TestClient(app)  # BackgroundTasks run before the response returns
    job_id = client.post("/api/v1/verifications", json={"name": "Test", "inputKind": "text", "text": text}).json()["jobId"]
    try:
        job = client.get(f"/api/v1/verifications/{job_id}").json()
        assert job["state"] == "complete", job
        bundle = client.get(f"/api/v1/reports/{job['reportId']}").json()
        assert [c["resolution"] for c in bundle["citations"]] == ["located", "not_found"]
        assert all(len({k["key"] for k in c["checks"]}) == 9 for c in bundle["citations"])
        fake = bundle["claims"][1]
        assert fake["status"] == "unable_to_verify" and fake["unableReason"] == "citation_not_found"
        paragraphs = {p["id"]: p["text"] for a in bundle["authorities"] for p in a["paragraphs"]}
        assert all(e["highlight"] in paragraphs[e["paragraphId"]] for e in bundle["evidence"])
        assert client.get("/api/v1/dashboard").status_code == 200
        assert client.get("/api/v1/sources").status_code == 200
    finally:  # leave the user's workspace as it was
        with connection() as conn:
            row = conn.execute("SELECT report_id, document_id FROM verifications WHERE id = %s", (job_id,)).fetchone()
            conn.execute("DELETE FROM activity WHERE report_id = %s", (row["report_id"],))
            conn.execute("DELETE FROM reports WHERE verification_id = %s", (job_id,))
            conn.execute("DELETE FROM verifications WHERE id = %s", (job_id,))
            conn.execute("DELETE FROM documents WHERE id = %s", (row["document_id"],))


def test_pdf_line_wraps_are_rejoined_into_paragraphs():
    block = (
        "1. Right to privacy\n"
        "In Anvar P.V. v. P.K. Basheer, (2014) 10 SCC 473, the Supreme Court held that a certificate under\n"
        "Section 65B(4) is mandatory where secondary evidence of an electronic record is produced.\n"
        "Conclusion"
    )
    paras = extract_pages("text", None, block)[0]["paragraphs"]
    assert paras == [
        "1. Right to privacy",
        "In Anvar P.V. v. P.K. Basheer, (2014) 10 SCC 473, the Supreme Court held that a certificate under "
        "Section 65B(4) is mandatory where secondary evidence of an electronic record is produced.",
        "Conclusion",
    ]
