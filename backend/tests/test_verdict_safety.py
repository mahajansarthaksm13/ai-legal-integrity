"""Verdict safety: AI verdicts need a usable passage, the deciding judge is recorded, interrupted jobs fail cleanly."""

import httpx
import psycopg
import pytest
from psycopg.types.json import Jsonb

from legal_data import pipeline
from legal_data.config import get_settings
from legal_data.llm import _retry_after

HIT = {"authority_id": 1, "paragraph_id": 10, "title": "Asha Rao v. State", "label": "¶4", "text": "Bail is the rule and jail the exception."}


def _claim() -> dict:
    return {"id": "c1", "text": "Bail is the rule.", "evidenceIds": [], "contradictions": []}


def _verify(monkeypatch, judged, hits):
    monkeypatch.setattr(pipeline, "candidate_paragraphs", lambda text, ids: hits)
    monkeypatch.setattr(pipeline, "judge_llm", lambda text, h: judged)
    monkeypatch.setattr(pipeline, "_cosines", lambda text, texts: [0.0] * len(texts))  # no embedding model needed
    claim, evidence = _claim(), []
    pipeline.verify_claim(claim, [], evidence, "r1")
    return claim, evidence


def test_llm_verdict_without_usable_evidence_is_not_accepted(monkeypatch):
    judged = {"status": "supported", "evidence": [{"n": 7, "relationship": "supports"}], "reason": [{"text": "Fine.", "evidence": [7]}]}
    claim, evidence = _verify(monkeypatch, judged, [HIT])
    assert claim["status"] == "unable_to_verify"
    assert claim["judgedBy"] == "llm"
    assert evidence == []
    assert any("not accepted" in r["text"] for r in claim["reason"])


def test_llm_verdict_with_evidence_is_kept(monkeypatch):
    judged = {"status": "unsupported", "evidence": [{"n": 1, "relationship": "contradicts", "note": "Differs."}], "reason": []}
    claim, evidence = _verify(monkeypatch, judged, [HIT])
    assert claim["status"] == "unsupported"
    assert claim["judgedBy"] == "llm"
    assert len(evidence) == 1 and "contradicting_evidence" in claim["flags"]


def test_similarity_fallback_is_recorded(monkeypatch):
    claim, _ = _verify(monkeypatch, None, [HIT])
    assert claim["judgedBy"] == "similarity"
    assert claim["status"] == "unable_to_verify"  # the fallback never claims "unsupported"


def test_retry_after_honours_header_with_cap():
    assert _retry_after(httpx.Response(429, headers={"retry-after": "3"})) == 3.0
    assert _retry_after(httpx.Response(429, headers={"retry-after": "120"})) == 10.0
    assert _retry_after(httpx.Response(429)) == 2.0
    assert _retry_after(httpx.Response(429, headers={"retry-after": "soon"})) == 2.0


def _db() -> bool:
    try:
        psycopg.connect(get_settings().database_url, connect_timeout=2).close()
        return True
    except psycopg.OperationalError:
        return False


@pytest.mark.skipif(not _db(), reason="PostgreSQL not available")
def test_interrupted_jobs_are_marked_failed():
    from legal_data.db import connection

    doc, job, rpt = pipeline.new_id("doc"), pipeline.new_id("job"), pipeline.new_id("rpt")
    stages = [{"key": "a", "state": "done"}, {"key": "b", "state": "active"}, {"key": "c", "state": "pending"}]
    with connection() as conn:
        conn.execute("INSERT INTO documents (id, name, format) VALUES (%s, 'interrupted', 'text')", (doc,))
        conn.execute(
            "INSERT INTO verifications (id, document_id, input, stages, report_id, state) VALUES (%s, %s, %s, %s, %s, 'processing')",
            (job, doc, Jsonb({}), Jsonb(stages), rpt),
        )
        conn.execute("INSERT INTO reports (id, verification_id, document_id, state) VALUES (%s, %s, %s, 'processing')", (rpt, job, doc))
    try:
        assert pipeline.fail_interrupted() >= 1
        with connection() as conn:
            v = conn.execute("SELECT state, error, stages FROM verifications WHERE id = %s", (job,)).fetchone()
            r = conn.execute("SELECT state FROM reports WHERE id = %s", (rpt,)).fetchone()
        assert v["state"] == "failed" and v["error"] == pipeline.INTERRUPTED
        assert v["stages"][1] == {"key": "b", "state": "failed", "error": pipeline.INTERRUPTED}
        assert r["state"] == "failed"
    finally:
        with connection() as conn:
            conn.execute("DELETE FROM activity WHERE report_id = %s", (rpt,))
            conn.execute("DELETE FROM reports WHERE id = %s", (rpt,))
            conn.execute("DELETE FROM verifications WHERE id = %s", (job,))
            conn.execute("DELETE FROM documents WHERE id = %s", (doc,))
