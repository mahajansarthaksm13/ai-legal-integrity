"""Workspace routes the frontend's HTTP adapter calls (frontend/src/lib/services/http.ts).

Responses are plain dicts in the frontend's domain shape (frontend/src/lib/types/domain.ts).
Reports store their whole ReportBundle, so dashboard, lists, sources and search
are derived from the bundles. ``include_demo`` is accepted and ignored: the
backend holds no demo content.
"""

import io
import threading
import time
from collections import defaultdict, deque

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Request, UploadFile
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field
from pypdf import PdfReader

from legal_data import pipeline
from legal_data.db import connection
from legal_data.pipeline import authority_dict, document_dict, iso, new_id

router = APIRouter(prefix="/api/v1")

MAX_UPLOAD = 25 * 1024 * 1024
STATUSES = ("supported", "partially_supported", "unsupported", "unable_to_verify")


class StartVerification(BaseModel):
    name: str = Field(..., min_length=1, max_length=300)
    documentType: str = "other"
    inputKind: str = Field(..., pattern="^(file|text)$")
    checkLegalStatus: bool = True
    pageCount: int | None = None
    uploadId: str | None = None
    text: str | None = Field(None, max_length=50_000)


# ---- abuse protection and retention -------------------------------------

RATE_LIMIT = 10          # POSTs per client IP, per endpoint, per window
RATE_WINDOW = 3600.0     # seconds
_hits: dict[tuple[str, str], deque] = defaultdict(deque)
_hits_lock = threading.Lock()


def client_ip(request: Request) -> str:
    """First X-Forwarded-For entry (the app sits behind the Hugging Face proxy), else the socket peer."""
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return forwarded or (request.client.host if request.client else "unknown")


def rate_limit(request: Request) -> None:
    # ponytail: in-memory, per process; resets on restart and is not shared across workers. Use Redis if scaled out.
    key, now = (client_ip(request), request.url.path), time.monotonic()
    with _hits_lock:
        hits = _hits[key]
        while hits and now - hits[0] >= RATE_WINDOW:
            hits.popleft()
        if len(hits) >= RATE_LIMIT:
            retry = int(RATE_WINDOW - (now - hits[0])) + 1
            raise HTTPException(
                429,
                f"Rate limit reached: up to {RATE_LIMIT} requests an hour from one address. Try again in {retry // 60 + 1} minutes.",
                headers={"Retry-After": str(retry)},
            )
        hits.append(now)
        for k in [k for k, v in _hits.items() if not v or now - v[-1] >= RATE_WINDOW]:
            del _hits[k]  # drop idle addresses so the table stays small


_EXPIRED = "SELECT id FROM documents WHERE uploaded_at < now() - make_interval(days => %(days)s)"


def purge_expired(days: int) -> int:
    """Delete documents older than ``days`` with their verifications, reports and activity; return documents deleted.

    One transaction, children first to respect the foreign keys; now() is fixed per transaction, so every
    statement sees the same cutoff.
    """
    p = {"days": days}
    with connection() as conn:
        conn.execute(f"DELETE FROM activity WHERE report_id IN (SELECT id FROM reports WHERE document_id IN ({_EXPIRED}))", p)
        conn.execute(f"DELETE FROM reports WHERE document_id IN ({_EXPIRED})", p)
        conn.execute(f"DELETE FROM verifications WHERE document_id IN ({_EXPIRED})", p)
        return conn.execute(f"DELETE FROM documents WHERE id IN ({_EXPIRED})", p).rowcount


# ---- helpers ------------------------------------------------------------


def _report_rows(conn, report_id: str | None = None) -> list[dict]:
    return conn.execute(
        """SELECT r.*, v.current_stage, v.error AS job_error, v.started_at, d.name, d.type, d.format, d.page_count,
                  d.uploaded_at, d.id AS doc_id
           FROM reports r JOIN verifications v ON v.id = r.verification_id JOIN documents d ON d.id = r.document_id
           WHERE (%(id)s::text IS NULL OR r.id = %(id)s) ORDER BY v.started_at DESC""",
        {"id": report_id},
    ).fetchall()


def _bundle(row: dict) -> dict:
    """The stored bundle, or an empty one for reports still in progress / failed / cancelled."""
    if row["bundle"]:
        return row["bundle"]
    stage = pipeline.STAGES[min(row["current_stage"], len(pipeline.STAGES) - 1)][1]
    report = {
        "id": row["id"], "documentId": row["document_id"], "jobId": row["verification_id"], "state": row["state"],
        "verifiedAt": None, "sourcesAsOf": None,
        **({"progressLabel": f"Step {row['current_stage'] + 1} of {len(pipeline.STAGES)} · {stage}"} if row["state"] == "processing" else {}),
        **({"error": row["job_error"]} if row["job_error"] else {}),
    }
    doc = {"id": row["doc_id"], "name": row["name"], "type": row["type"], "format": row["format"],
           "page_count": row["page_count"], "uploaded_at": row["uploaded_at"]}
    return {"report": report, "document": document_dict(doc), "claims": [], "citations": [], "evidence": [], "authorities": []}


def _bundles() -> list[dict]:
    with connection() as conn:
        return [_bundle(r) for r in _report_rows(conn)]


def _get_bundle(report_id: str) -> dict:
    with connection() as conn:
        rows = _report_rows(conn, report_id)
    if not rows:
        raise HTTPException(404, "Report not found")
    return _bundle(rows[0])


def _list_item(b: dict) -> dict:
    counts = None
    if b["report"]["state"] == "complete":
        counts = {s: sum(c["status"] == s for c in b["claims"]) for s in STATUSES}
    document = {k: v for k, v in b["document"].items() if k != "pages"}
    return {"report": b["report"], "document": document, "statusCounts": counts}


def _authority_label(b: dict, claim: dict) -> str:
    cites = [c for c in b["citations"] if c["id"] in claim["citationIds"]]
    if not cites:
        return "No authority cited"
    a = next((x for x in b["authorities"] if x["id"] == cites[0]["authorityId"]), None)
    first = cites[0]["rawText"] if not a else f"{a['title']} {a['citation']}" if a["type"] == "case" else a["title"]
    return f"{first} +{len(cites) - 1} more" if len(cites) > 1 else first


def _claim_items(bundles: list[dict]) -> list[dict]:
    return [
        {"claim": c, "report": b["report"], "document": _list_item(b)["document"], "authorityLabel": _authority_label(b, c)}
        for b in bundles
        if b["report"]["state"] == "complete"
        for c in b["claims"]
    ]


def _activity(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM activity ORDER BY at DESC LIMIT 50").fetchall()
    return [{"id": str(r["id"]), "kind": r["kind"], "reportId": r["report_id"], "detail": r["detail"], "at": iso(r["at"])} for r in rows]


def _verification(row: dict) -> dict:
    return {
        "id": row["id"], "documentName": row["name"], "documentType": row["type"],
        "inputKind": row["input"].get("inputKind", "text"), "pageCount": row["page_count"], "state": row["state"],
        "stages": row["stages"], "currentStageIndex": row["current_stage"], "startedAt": iso(row["started_at"]),
        "completedAt": iso(row["completed_at"]) if row["state"] == "complete" else None,
        "reportId": row["report_id"] if row["state"] == "complete" else None,
        "error": row["error"], "discoveredClaims": row["discovered_claims"], "isSimulated": False,
    }


# ---- documents and jobs -------------------------------------------------


@router.post("/documents", dependencies=[Depends(rate_limit)])
async def upload_document(file: UploadFile = File(...)) -> dict:
    data = await file.read()
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "Files can be up to 25 MB.")
    name = file.filename or "document"
    fmt = "pdf" if data[:5] == b"%PDF-" else "docx" if data[:2] == b"PK" and name.lower().endswith(".docx") else None
    if not fmt:
        raise HTTPException(415, "Upload a PDF or DOCX file.")
    pages = None
    if fmt == "pdf":
        try:
            pages = len(PdfReader(io.BytesIO(data)).pages)
        except Exception:
            raise HTTPException(422, "The PDF could not be read. It may be damaged or password-protected.")
    doc_id = new_id("doc")
    with connection() as conn:
        conn.execute(
            "INSERT INTO documents (id, name, format, size_bytes, page_count, raw) VALUES (%s, %s, %s, %s, %s, %s)",
            (doc_id, name, fmt, len(data), pages, data),
        )
    return {"uploadId": doc_id, "name": name, "sizeBytes": len(data), "format": fmt, "pageCount": pages}


@router.post("/verifications", dependencies=[Depends(rate_limit)])
def start_verification(body: StartVerification, tasks: BackgroundTasks) -> dict:
    job_id, report_id = new_id("job"), new_id("rpt")
    with connection() as conn:
        if body.inputKind == "text":
            if not body.text or not body.text.strip():
                raise HTTPException(422, "Paste some text to verify.")
            doc_id = new_id("doc")
            conn.execute(
                "INSERT INTO documents (id, name, type, format, size_bytes, pages) VALUES (%s, %s, %s, 'text', %s, %s)",
                (doc_id, body.name, body.documentType, len(body.text), Jsonb(pipeline.extract_pages("text", None, body.text))),
            )
        else:
            doc_id = body.uploadId
            updated = conn.execute(
                "UPDATE documents SET type = %s WHERE id = %s AND raw IS NOT NULL", (body.documentType, doc_id)
            ).rowcount
            if not updated:
                raise HTTPException(404, "Upload not found. Upload the file again.")
        conn.execute(
            "INSERT INTO verifications (id, document_id, input, stages, report_id, state) VALUES (%s, %s, %s, %s, %s, 'processing')",
            (job_id, doc_id, Jsonb(body.model_dump(exclude={"text"})), Jsonb(pipeline.initial_stages()), report_id),
        )
        conn.execute(
            "INSERT INTO reports (id, verification_id, document_id, state) VALUES (%s, %s, %s, 'processing')",
            (report_id, job_id, doc_id),
        )
        conn.execute(
            "INSERT INTO activity (kind, report_id, detail) VALUES ('verification_started', %s, %s)", (report_id, body.name)
        )
    tasks.add_task(pipeline.run, job_id)
    return {"jobId": job_id}


@router.get("/verifications/{job_id}")
def get_verification(job_id: str) -> dict:
    with connection() as conn:
        row = conn.execute(
            """SELECT v.*, d.name, d.type, d.page_count FROM verifications v JOIN documents d ON d.id = v.document_id
               WHERE v.id = %s""",
            (job_id,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Verification not found")
    return _verification(row)


@router.post("/verifications/{job_id}/cancel")
def cancel_verification(job_id: str) -> dict:
    with connection() as conn:
        n = conn.execute(
            "UPDATE verifications SET state = 'cancelled' WHERE id = %s AND state IN ('queued', 'processing')", (job_id,)
        ).rowcount
        conn.execute("UPDATE reports SET state = 'cancelled' WHERE verification_id = %s AND state = 'processing'", (job_id,))
    return {"cancelled": bool(n)}


# ---- reports ------------------------------------------------------------


@router.get("/dashboard")
def dashboard(include_demo: bool = True) -> dict:
    bundles = _bundles()
    with connection() as conn:
        activity = _activity(conn)
    return {
        "completedReports": [_list_item(b) for b in bundles if b["report"]["state"] == "complete"],
        "recentReports": [_list_item(b) for b in bundles[:5]],
        "claims": _claim_items(bundles),
        "activity": activity,
    }


@router.get("/reports")
def reports(include_demo: bool = True) -> list[dict]:
    return [_list_item(b) for b in _bundles()]


@router.get("/reports/{report_id}")
def report(report_id: str, include_demo: bool = True) -> dict:
    return _get_bundle(report_id)


@router.get("/reports/{report_id}/claims")
def report_claims(report_id: str, include_demo: bool = True) -> list[dict]:
    return _get_bundle(report_id)["claims"]


@router.get("/reports/{report_id}/claims/{index}")
def report_claim(report_id: str, index: int, include_demo: bool = True) -> dict:
    claim = next((c for c in _get_bundle(report_id)["claims"] if c["index"] == index), None)
    if not claim:
        raise HTTPException(404, "Claim not found")
    return claim


@router.get("/reports/{report_id}/citations")
def report_citations(report_id: str, include_demo: bool = True) -> list[dict]:
    return _get_bundle(report_id)["citations"]


@router.get("/activity")
def activity(include_demo: bool = True) -> list[dict]:
    with connection() as conn:
        return _activity(conn)


# ---- sources ------------------------------------------------------------


def _coverage(conn) -> dict:
    rows = conn.execute(
        """SELECT d.name, d.status, d.loaded_at, (SELECT count(*) FROM authorities a WHERE a.dataset_id = d.id) AS n
           FROM datasets d ORDER BY d.id"""
    ).fetchall()
    return {
        "collections": [
            {"label": r["name"], "detail": f"{r['n']:,} authorities · {r['status'].replace('_', ' ')}", "available": r["status"] in ("loaded", "partial")}
            for r in rows
        ],
        "updatedAt": iso(max((r["loaded_at"] for r in rows if r["loaded_at"]), default=None)),
    }


def _uses(bundles: list[dict], authority_id: str) -> tuple[list[dict], list[dict], list[dict]]:
    """Claims, citations and evidence across completed reports that rely on an authority."""
    claims, citations, evidence = [], [], []
    for b in bundles:
        if b["report"]["state"] != "complete":
            continue
        cits = [c for c in b["citations"] if c["authorityId"] == authority_id]
        evs = [e for e in b["evidence"] if e["authorityId"] == authority_id]
        ids = {c["claimId"] for c in cits} | {e["claimId"] for e in evs}
        claims += [i for i in _claim_items([b]) if i["claim"]["id"] in ids]
        citations += cits
        evidence += evs
    return claims, citations, evidence


@router.get("/sources")
def sources(include_demo: bool = True) -> dict:
    bundles = _bundles()
    authorities: dict[str, dict] = {}
    for b in bundles:
        for a in b["authorities"]:
            authorities.setdefault(a["id"], a)
    with connection() as conn:
        coverage = _coverage(conn)
    return {
        "items": [{"authority": a, "citedInClaims": len(_uses(bundles, a["id"])[0])} for a in authorities.values()],
        "coverage": coverage,
    }


@router.get("/sources/{authority_id}")
def source(authority_id: str, include_demo: bool = True) -> dict:
    if not authority_id.isdigit():
        raise HTTPException(404, "Source not found")
    with connection() as conn:
        row = conn.execute(f"SELECT {pipeline.AUTHORITY_COLUMNS} FROM authorities WHERE id = %s", (int(authority_id),)).fetchone()
        if not row:
            raise HTTPException(404, "Source not found")
        paras = conn.execute(
            "SELECT id, label, text FROM paragraphs WHERE authority_id = %s ORDER BY ordinal LIMIT 500", (row["id"],)
        ).fetchall()
    claims, citations, evidence = _uses(_bundles(), authority_id)
    return {
        "authority": authority_dict(row, paras), "linked": [], "citedBy": claims,
        "citations": citations, "evidence": evidence, "sourcesAsOf": pipeline.sources_as_of(),
    }


@router.get("/search-index")
def search_index(include_demo: bool = True) -> list[dict]:
    bundles = _bundles()
    entries = [{"kind": "report", "label": b["document"]["name"], "detail": "Report", "href": f"/reports/{b['report']['id']}"} for b in bundles]
    for item in _claim_items(bundles):
        c = item["claim"]
        entries.append({
            "kind": "claim", "label": c["text"], "detail": f"Claim {c['index']} · {item['document']['name']}",
            "href": f"/reports/{item['report']['id']}?claim={c['index']}",
        })
    seen = set()
    for b in bundles:
        for a in b["authorities"]:
            if a["id"] not in seen:
                seen.add(a["id"])
                entries.append({"kind": "authority", "label": a["title"], "detail": a["citation"], "href": f"/sources/{a['id']}"})
    return entries
