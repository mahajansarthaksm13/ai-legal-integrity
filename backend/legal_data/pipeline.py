"""Verification pipeline: document → claims → citations → authorities → evidence → report.

Runs one job through the eight stages the frontend shows (see
frontend/src/lib/domain/pipeline.ts) and stores the result as a ReportBundle in
the frontend's domain shape (frontend/src/lib/types/domain.ts).

Claims and support are judged by heuristics (citation parsing, hybrid search,
embedding similarity). When an OpenAI-compatible LLM is configured (llm.py) it
extracts claims and judges support instead, with the heuristics as fallback.
"""

import html
import io
import re
import uuid
import zipfile
from datetime import datetime

import numpy as np
from psycopg.types.json import Jsonb
from pypdf import PdfReader

from . import llm
from .citations import extract_case_name, parse_citations
from .db import connection
from .search import SearchFilters, search
from .text import _chunks
from .verify import check_citation

STAGES = [
    ("uploaded", "Document uploaded", "Receiving the document."),
    ("extract_text", "Extracting text", "Reading text and structure from the document."),
    ("identify_claims", "Identifying legal claims", "Finding the propositions of law the document asserts."),
    ("extract_citations", "Extracting citations", "Detecting cited cases, constitutional and statutory provisions, and other authorities."),
    ("search_authorities", "Searching authorities", "Locating cited authorities in available sources."),
    ("verify_evidence", "Verifying evidence", "Comparing each claim with the text of its cited authority."),
    ("check_legal_status", "Checking legal status", "Looking for later treatment of cited cases."),
    ("generate_report", "Generating report", "Assembling the verification report."),
]

# ponytail: fixed cosine thresholds for bge-small; calibrate on labelled claims before trusting them.
SUPPORTED_AT = 0.82
PARTIAL_AT = 0.72
EVIDENCE_AT = 0.65
CHECK_KEYS = ("existence", "case_name", "court", "year", "reference", "paragraph", "quote", "support", "legal_status")
MAX_CLAIMS = 60
MAX_EVIDENCE = 4

_LEGAL_CUE = re.compile(
    r"\b(Article|Art\.|Section|s\.|ss\.|held|holds|court|Act|Code|Constitution|judgment|statute|provision|"
    r"right|liable|guarantee|mandatory|INSC|SCC|SCR|AIR|v\.|vs\.)",
    re.I,
)
_ABBREV = re.compile(
    r"(?:\b(?:v|vs|s|ss|no|nos|art|arts|sec|cl|para|paras|ors|anr|mr|mrs|dr|j|jj|cr|crl|co|ltd|pvt|st|viz|cf|i\.e|e\.g|r|c|s\.c)\.|\b[A-Z]\.)$",
    re.I,
)
_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = set("the a an of and or to in on for by with is are was were be been that this it as at from which its their under".split())


class Cancelled(Exception):
    pass


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def iso(dt: datetime | None) -> str | None:
    """The frontend's ISO-like local timestamp (no timezone)."""
    return dt.astimezone().strftime("%Y-%m-%dT%H:%M:%S") if dt else None


# ---- text ----------------------------------------------------------------


def sentences(text: str) -> list[str]:
    """Sentences as exact substrings of ``text``; abbreviations such as "v." and "s." do not end one."""
    out, start = [], 0
    for m in re.finditer(r"[.?!;]\s+(?=[A-Z\"“(\[])", text):
        if _ABBREV.search(text[start : m.start() + 1]):
            continue
        out.append(text[start : m.start() + 1].strip())
        start = m.end()
    tail = text[start:].strip()
    if tail:
        out.append(tail)
    return [s for s in out if s]


def _join_wrapped_lines(block: str) -> list[str]:
    """PDF text has a line break at every printed line. Rejoin lines into paragraphs: a paragraph ends after a
    line ending in . ? ! or :, or after a short line (a heading)."""
    # ponytail: punctuation/length heuristic; a layout-aware extractor would be exact.
    paras, buf = [], []
    for line in (" ".join(l.split()) for l in block.split("\n")):
        if not line:
            continue
        buf.append(line)
        if line[-1] in ".?!:" or len(line) < 40:
            paras.append(" ".join(buf))
            buf = []
    if buf:
        paras.append(" ".join(buf))
    return paras


def _paragraphs(block: str) -> list[str]:
    parts = [" ".join(p.split()) for p in re.split(r"\n\s*\n", block)]
    if len(parts) == 1 and "\n" in block.strip():  # no blank lines: lines are wrapped paragraphs
        parts = _join_wrapped_lines(block)
    out: list[str] = []
    for p in parts:
        if len(p) > 3000:
            out.extend(t for _, t in _chunks(p, "c"))
        elif p:
            out.append(p)
    return out


def extract_pages(fmt: str, raw: bytes | None, text: str | None) -> list[dict]:
    """Document text as DocumentPage dicts; pages without text are dropped."""
    if fmt == "pdf":
        blocks = []
        for page in PdfReader(io.BytesIO(raw)).pages:
            try:
                blocks.append(page.extract_text() or "")
            except Exception:
                blocks.append("")
    elif fmt == "docx":
        xml = zipfile.ZipFile(io.BytesIO(raw)).read("word/document.xml").decode("utf8")
        paras = [
            html.unescape("".join(re.findall(r"<w:t(?:\s[^>]*)?>([^<]*)</w:t>", p)))
            for p in re.findall(r"<w:p[\s>].*?</w:p>", xml, re.S)
        ]
        blocks = ["\n\n".join(p for p in paras if p.strip())]
    else:
        blocks = [text or ""]
    pages = [{"number": i + 1, "paragraphs": _paragraphs(b)} for i, b in enumerate(blocks)]
    return [p for p in pages if p["paragraphs"]]


# ---- claims --------------------------------------------------------------


def _locate(pages: list[dict], claim: str) -> dict | None:
    for page in pages:
        for i, para in enumerate(page["paragraphs"]):
            if claim in para:
                return {"page": page["number"], "paragraph": i + 1}
    return None


def _heuristic_claims(pages: list[dict], cited_only: bool = False) -> list[dict]:
    found = []
    for page in pages:
        for i, para in enumerate(page["paragraphs"]):
            for s in sentences(para):
                if len(s) >= 40 and (parse_citations(s) or (not cited_only and _LEGAL_CUE.search(s))):
                    found.append({"text": s, "location": {"page": page["number"], "paragraph": i + 1}})
    return found


def identify_claims(pages: list[dict]) -> list[dict]:
    if not llm.enabled():
        return _heuristic_claims(pages)[:MAX_CLAIMS]
    doc = "\n\n".join(p for page in pages for p in page["paragraphs"])[:30_000]
    out = llm.chat_json(
        "You extract checkable claims from legal documents. A claim is one sentence that asserts a proposition of "
        "law, or states what a cited case, statute or provision says, held or concerned (including its facts). "
        "Copy each sentence exactly as written, character for character.",
        f'Return JSON {{"claims": ["exact sentence", ...]}} (at most {MAX_CLAIMS}).\n\nDOCUMENT:\n{doc}',
    )
    if out is None:  # LLM unavailable: fall back entirely
        return _heuristic_claims(pages)[:MAX_CLAIMS]
    found = []
    for text in out.get("claims", []):
        text = " ".join(str(text).split())
        loc = _locate(pages, text)
        if loc and all(c["text"] != text for c in found):
            found.append({"text": text, "location": loc})
    # Safety net: every sentence carrying a citation is checked, whatever the LLM picked.
    for c in _heuristic_claims(pages, cited_only=True):
        if not any(c["text"] in f["text"] or f["text"] in c["text"] for f in found):
            found.append(c)
    order = {id(c): (c["location"]["page"], c["location"]["paragraph"]) for c in found}
    return sorted(found, key=lambda c: order[id(c)])[:MAX_CLAIMS]


# ---- evidence ------------------------------------------------------------


def _tokens(text: str) -> set[str]:
    return {t for t in _TOKEN.findall(text.lower()) if t not in _STOP}


def best_sentence(paragraph: str, claim: str) -> str:
    """The paragraph sentence sharing most terms with the claim (an exact substring of the paragraph)."""
    want = _tokens(claim)
    return max(sentences(paragraph) or [paragraph], key=lambda s: len(want & _tokens(s)))


def _cosines(claim: str, texts: list[str]) -> list[float]:
    if not texts:
        return []
    from .embed import embed_query, embed_texts

    q = embed_query(claim)
    vs = embed_texts([t[:1000] for t in texts])
    return [float(np.dot(q, v) / ((np.linalg.norm(q) * np.linalg.norm(v)) or 1)) for v in vs]


def _opening_paragraphs(authority_id: int, n: int = 2) -> list[dict]:
    """A judgment's first substantial paragraphs (headnote, facts): what a claim about the case must match."""
    with connection() as conn:
        return conn.execute(
            """SELECT p.id AS paragraph_id, p.label, p.text, a.id AS authority_id, a.dataset_id, a.kind, a.title,
                      a.court, a.year, a.neutral_citation, a.reporter_citation
               FROM paragraphs p JOIN authorities a ON a.id = p.authority_id
               WHERE p.authority_id = %s AND length(p.text) >= 200 ORDER BY p.ordinal LIMIT %s""",
            (authority_id, n),
        ).fetchall()


def _has_text(authority_id: int) -> bool:
    with connection() as conn:
        return conn.execute("SELECT text_available FROM authorities WHERE id = %s", (authority_id,)).fetchone()["text_available"]


def candidate_paragraphs(claim: str, authority_ids: list[int]) -> list[dict]:
    hits: list[dict] = []
    for aid in authority_ids:
        hits += search(claim, SearchFilters(authority_id=aid), limit=3) + _opening_paragraphs(aid)
    hits += search(claim, limit=5)
    seen, out = set(), []
    for h in hits:
        if h["paragraph_id"] not in seen:
            seen.add(h["paragraph_id"])
            out.append(h)
    return out[:10]


def judge_llm(claim: str, hits: list[dict]) -> dict | None:
    if not llm.enabled() or not hits:
        return None
    passages = "\n\n".join(f"[{i + 1}] {h['title']} {h['label']}: {h['text'][:1500]}" for i, h in enumerate(hits))
    out = llm.chat_json(
        "You verify legal claims against source passages. Judge only from the passages given; never use outside "
        "knowledge. Quotes must be copied exactly from a passage.",
        "Return JSON {\"status\": \"supported|partially_supported|unsupported|unable_to_verify\", "
        "\"evidence\": [{\"n\": 1, \"relationship\": \"supports|partially_supports|contradicts|context\", "
        "\"quote\": \"exact sentence from passage n\", \"note\": \"one short sentence\"}], "
        "\"reason\": [{\"text\": \"sentence\", \"evidence\": [1]}]}.\n"
        "Use unsupported when the passages describe the same case, facts or rule incompatibly with the claim (e.g. a "
        "different cause of death, place, date, party, outcome or holding); the claim's exact wording need not appear "
        "anywhere. Mark those passages contradicts. Use unable_to_verify only when no passage addresses the subject "
        "of the claim at all.\n\n"
        f"CLAIM: {claim}\n\nPASSAGES:\n{passages}",
    )
    if not out or out.get("status") not in {"supported", "partially_supported", "unsupported", "unable_to_verify"}:
        return None
    return out


# ---- authorities ---------------------------------------------------------

_AUTHORITY_TYPE = {"case": "case", "statute": "statutory_provision", "provision": "statutory_provision"}


def authority_dict(row: dict, paragraphs: list[dict]) -> dict:
    """A DB authority row in the frontend's Authority shape. Paragraph ids are paragraphs.id as text."""
    citation = row.get("neutral_citation") or row.get("reporter_citation") or ""
    decided = row.get("decided_on")
    return {
        "id": str(row["id"]),
        "type": _AUTHORITY_TYPE.get(row["kind"], "case"),
        "title": row["title"],
        "shortTitle": row["title"] if len(row["title"]) <= 60 else row["title"][:57] + "…",
        "court": row.get("court"),
        "decidedOn": decided.isoformat() if decided else (f"{row['year']}-01-01" if row.get("year") else None),
        "citation": citation,
        "jurisdiction": row.get("jurisdiction") or "India",
        "textNature": "official_text",
        "isDemo": False,
        "sourceUrl": (row.get("meta") or {}).get("url"),
        "paragraphs": [{"id": str(p["id"]), "label": p["label"], "text": p["text"]} for p in paragraphs],
        "treatments": [],
        "treatmentDataAvailable": False,
        "interprets": [],
        "related": [],
    }


AUTHORITY_COLUMNS = "id, kind, title, court, jurisdiction, year, decided_on, neutral_citation, reporter_citation, meta"


def load_authorities(ids: set[int], paragraph_ids: set[int]) -> list[dict]:
    if not ids:
        return []
    with connection() as conn:
        rows = conn.execute(f"SELECT {AUTHORITY_COLUMNS} FROM authorities WHERE id = ANY(%s)", (list(ids),)).fetchall()
        paras = conn.execute(
            "SELECT id, authority_id, label, text FROM paragraphs WHERE id = ANY(%s) ORDER BY ordinal",
            (list(paragraph_ids),),
        ).fetchall()
    return [authority_dict(r, [p for p in paras if p["authority_id"] == r["id"]]) for r in rows]


def sources_as_of() -> str | None:
    with connection() as conn:
        row = conn.execute("SELECT max(loaded_at) AS t FROM datasets").fetchone()
    return iso(row["t"])


def document_dict(doc: dict) -> dict:
    return {
        "id": doc["id"], "name": doc["name"], "type": doc["type"], "format": doc["format"],
        "pageCount": doc["page_count"], "uploadedAt": iso(doc["uploaded_at"]), "isDemo": False,
        **({"pages": doc["pages"]} if doc.get("pages") else {}),
    }


# ---- the job -------------------------------------------------------------


def initial_stages() -> list[dict]:
    return [
        {"key": k, "label": label, "state": "active" if i == 0 else "waiting", "activeDescription": d}
        for i, (k, label, d) in enumerate(STAGES)
    ]


class Job:
    def __init__(self, job_id: str):
        with connection() as conn:
            self.row = conn.execute(
                """SELECT v.*, d.name, d.format, d.raw, d.pages, d.page_count
                   FROM verifications v JOIN documents d ON d.id = v.document_id WHERE v.id = %s""",
                (job_id,),
            ).fetchone()
        self.id = job_id
        self.stages = self.row["stages"]
        self.claims_seen: list[dict] = []

    def save(self, **cols) -> None:
        """Persist progress; raises Cancelled once the user has cancelled the job."""
        cols = {"stages": Jsonb(self.stages), "discovered_claims": Jsonb(self.claims_seen), **cols}
        sets = ", ".join(f"{k} = %({k})s" for k in cols)
        with connection() as conn:
            if conn.execute("SELECT state FROM verifications WHERE id = %s", (self.id,)).fetchone()["state"] == "cancelled":
                raise Cancelled
            conn.execute(f"UPDATE verifications SET {sets} WHERE id = %(id)s", {**cols, "id": self.id})

    def start(self, i: int) -> None:
        self.stages[i]["state"] = "active"
        self.save(current_stage=i, state="processing")

    def done(self, i: int, result: str | None, state: str = "done") -> None:
        self.stages[i]["state"] = state
        if result:
            self.stages[i]["result"] = result


def run(job_id: str) -> None:
    """Background entry point: never raises."""
    job = None
    try:
        job = Job(job_id)
        _run(job)
    except Cancelled:
        pass
    except Exception as e:  # report the failure on the stage that raised it
        if job is None:
            return
        i = next((n for n, s in enumerate(job.stages) if s["state"] == "active"), 0)
        job.stages[i].update(state="failed", error=str(e) or e.__class__.__name__)
        with connection() as conn:
            conn.execute(
                "UPDATE verifications SET state = 'failed', error = %s, stages = %s, completed_at = now() WHERE id = %s",
                (job.stages[i]["error"], Jsonb(job.stages), job_id),
            )
            conn.execute("UPDATE reports SET state = 'failed' WHERE verification_id = %s", (job_id,))
            conn.execute(
                "INSERT INTO activity (kind, report_id, detail) VALUES ('verification_failed', %s, %s)",
                (job.row["report_id"], f"{job.row['name']}: {job.stages[i]['error']}"),
            )


INTERRUPTED = "Interrupted by a server restart. Please start the verification again."


def fail_interrupted() -> int:
    """Mark jobs left queued/processing by a previous server process as failed; return how many.

    Jobs run in-process (FastAPI BackgroundTasks), so a restart, sleep or redeploy kills them mid-way and
    nothing else would ever finish them: without this they show "Processing" forever.
    ponytail: assumes one API process; with several workers/instances, restrict to jobs idle for some minutes.
    """
    with connection() as conn:
        rows = conn.execute(
            "SELECT id, stages, report_id FROM verifications WHERE state IN ('queued', 'processing')"
        ).fetchall()
        for r in rows:
            stages = r["stages"]
            i = next((n for n, s in enumerate(stages) if s["state"] == "active"), 0)
            stages[i].update(state="failed", error=INTERRUPTED)
            conn.execute(
                "UPDATE verifications SET state = 'failed', error = %s, stages = %s, completed_at = now() WHERE id = %s",
                (INTERRUPTED, Jsonb(stages), r["id"]),
            )
            conn.execute("UPDATE reports SET state = 'failed' WHERE verification_id = %s", (r["id"],))
            conn.execute(
                "INSERT INTO activity (kind, report_id, detail) VALUES ('verification_failed', %s, %s)",
                (r["report_id"], INTERRUPTED),
            )
        return len(rows)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _run(job: Job) -> None:
    row, opts = job.row, job.row["input"]
    report_id = row["report_id"]

    job.start(0)
    job.done(0, row["name"] + (f" · {row['page_count']} pages" if row["page_count"] else ""))

    job.start(1)
    pages = row["pages"] or extract_pages(row["format"], row["raw"], None)
    if not pages:
        raise ValueError(f"Text could not be extracted from {row['name']}. The file may be a scanned image or password-protected.")
    with connection() as conn:
        conn.execute(
            "UPDATE documents SET pages = %s, page_count = %s, raw = NULL WHERE id = %s",
            (Jsonb(pages), len(pages), row["document_id"]),
        )
    job.done(1, f"Text extracted from {_plural(len(pages), 'page')}")

    job.start(2)
    claims = [
        {
            "id": f"{report_id}-c{n}", "reportId": report_id, "index": n, "text": c["text"], "location": c["location"],
            "status": "unable_to_verify", "citationIds": [], "evidenceIds": [], "reason": [], "flags": [],
            "contradictions": [], "related": [],
        }
        for n, c in enumerate(identify_claims(pages), 1)
    ]
    job.claims_seen = [
        {"index": c["index"], "page": c["location"]["page"], "text": c["text"], "phase": "awaiting", "status": None} for c in claims
    ]
    job.done(2, f"{_plural(len(claims), 'claim')} identified")

    job.start(3)
    parsed = {c["id"]: parse_citations(c["text"]) for c in claims}
    job.done(3, f"{_plural(sum(len(v) for v in parsed.values()), 'citation')} extracted")

    job.start(4)
    citations: list[dict] = []
    for claim in claims:
        name = extract_case_name(claim["text"])
        for pc in parsed[claim["id"]]:
            res = check_citation(pc, name)
            n = len(citations) + 1
            cit = {
                "id": f"{report_id}-cit{n}", "reportId": report_id, "claimId": claim["id"], "index": n, "rawText": pc.raw,
                "parsed": {k: v for k, v in {"caseName": name, "year": str(pc.year), "reference": pc.display}.items() if v},
                "resolution": {"located": "located", "not_found": "not_found"}.get(res["resolution"], "source_not_available"),
                "authorityId": str(res["matches"][0]["id"]) if res["matches"] else None,
                "paragraphId": None,
                "isShortForm": False,
                "checks": [{k: v for k, v in ch.items() if v is not None and k != "similarity"} for ch in res["checks"]],
            }
            citations.append(cit)
            claim["citationIds"].append(cit["id"])
    located = sum(c["resolution"] == "located" for c in citations)
    job.done(4, f"{located} of {len(citations)} citations located")

    job.start(5)
    evidence: list[dict] = []
    for claim, seen in zip(claims, job.claims_seen):
        seen["phase"] = "verifying"
        job.save()
        verify_claim(claim, [c for c in citations if c["claimId"] == claim["id"]], evidence, report_id)
        seen.update(phase="assessed", status=claim["status"])
    assessed = sum(c["status"] != "unable_to_verify" for c in claims)
    job.done(5, f"{assessed} of {len(claims)} claims assessed")

    job.start(6)
    if opts.get("checkLegalStatus", True):
        for cit in citations:
            cit["checks"].append({"key": "legal_status", "result": "not_checked", "label": "No treatment data available"})
        job.done(6, "Treatment data not available in current sources")
    else:
        job.done(6, None, state="skipped")

    job.start(7)
    for cit in citations:  # the UI expects every check key on every citation
        have = {ch["key"]: ch for ch in cit["checks"]}
        cit["checks"] = [have.get(k) or {"key": k, "result": "not_checked"} for k in CHECK_KEYS]
    authorities = load_authorities(
        {int(c["authorityId"]) for c in citations if c["authorityId"]} | {int(e["authorityId"]) for e in evidence},
        {int(e["paragraphId"]) for e in evidence},
    )
    with connection() as conn:
        doc = conn.execute("SELECT * FROM documents WHERE id = %s", (row["document_id"],)).fetchone()
        verified_at = conn.execute("SELECT now() AS t").fetchone()["t"]
    bundle = {
        "report": {
            "id": report_id, "documentId": row["document_id"], "jobId": job.id, "state": "complete",
            "verifiedAt": iso(verified_at), "sourcesAsOf": sources_as_of(),
        },
        "document": document_dict(doc),
        "claims": claims,
        "citations": citations,
        "evidence": evidence,
        "authorities": authorities,
    }
    job.done(7, "Report ready")
    job.save(state="complete", completed_at=verified_at, current_stage=7)
    with connection() as conn:
        conn.execute(
            "UPDATE reports SET state = 'complete', verified_at = %s, bundle = %s WHERE id = %s",
            (verified_at, Jsonb(bundle), report_id),
        )
        conn.execute(
            "INSERT INTO activity (kind, report_id, detail) VALUES ('verification_completed', %s, %s)",
            (report_id, f"{row['name']}: {_plural(len(claims), 'claim')}, {assessed} assessed"),
        )


def verify_claim(claim: dict, cites: list[dict], evidence: list[dict], report_id: str) -> None:
    """Fill status, evidence, reason and flags for one claim (mutates claim, cites and evidence)."""
    text = claim["text"]
    hits = candidate_paragraphs(text, [int(c["authorityId"]) for c in cites if c["authorityId"]])
    reason: list[dict] = []
    flags: list[str] = []

    def add_evidence(hit: dict, relationship: str, note: str, quote: str | None = None) -> str:
        eid = f"{report_id}-e{len(evidence) + 1}"
        highlight = quote if quote and quote in hit["text"] else best_sentence(hit["text"], text)
        evidence.append({
            "id": eid, "claimId": claim["id"], "authorityId": str(hit["authority_id"]),
            "paragraphId": str(hit["paragraph_id"]), "highlight": highlight, "relationship": relationship, "note": note,
        })
        claim["evidenceIds"].append(eid)
        return eid

    judged = judge_llm(text, hits)
    if judged:
        status = judged["status"]
        ids: dict[int, str] = {}
        for ev in judged.get("evidence", [])[:MAX_EVIDENCE]:
            n = ev.get("n")
            if isinstance(n, int) and 1 <= n <= len(hits) and n not in ids and ev.get("relationship") in {
                "supports", "partially_supports", "contradicts", "context",
            }:
                ids[n] = add_evidence(hits[n - 1], ev["relationship"], str(ev.get("note") or ""), ev.get("quote"))
                if ev["relationship"] == "contradicts":
                    flags.append("contradicting_evidence")
                    hit = hits[n - 1]
                    claim["contradictions"].append({
                        "authorityId": str(hit["authority_id"]), "paragraphId": str(hit["paragraph_id"]),
                        "summary": str(ev.get("note") or "This passage is inconsistent with the claim."),
                    })
        for r in judged.get("reason", []):
            reason.append({"text": str(r.get("text", "")), "evidenceIds": [ids[n] for n in r.get("evidence", []) if n in ids]})
        # A verdict must rest on a passage we can show. The model naming a status but no usable passage
        # (bad index, unknown relationship) is not evidence: never print a tick or a cross on its word alone.
        if status != "unable_to_verify" and not ids:
            status = "unable_to_verify"
            reason.append({"text": "The analysis gave a verdict without citing a usable source passage, so it was not accepted.", "evidenceIds": []})
        claim["judgedBy"] = "llm"
    else:
        claim["judgedBy"] = "similarity"
        scored = sorted(zip(_cosines(text, [h["text"] for h in hits]), range(len(hits))), reverse=True)
        best = scored[0][0] if scored else 0.0
        for cos, i in scored[:MAX_EVIDENCE]:
            if cos < EVIDENCE_AT:
                break
            rel = "supports" if cos >= SUPPORTED_AT else "partially_supports" if cos >= PARTIAL_AT else "context"
            eid = add_evidence(hits[i], rel, f"Similarity {cos:.2f} to the claim.")
            if len(claim["evidenceIds"]) == 1:
                verb = {"supports": "closely matches", "partially_supports": "addresses part of", "context": "relates to"}[rel]
                reason.append({"text": f"{hits[i]['label']} of {hits[i]['title']} {verb} the proposition.", "evidenceIds": [eid]})
        # The heuristic never says "unsupported": low similarity means retrieval missed, not that the law is wrong.
        status = "supported" if best >= SUPPORTED_AT else "partially_supported" if best >= PARTIAL_AT else "unable_to_verify"

    for c in cites:
        checks = {ch["key"]: ch for ch in c["checks"]}
        if c["resolution"] == "not_found":
            reason.append({"text": f"The citation {c['parsed'].get('reference', c['rawText'])} was not found in available sources.", "evidenceIds": []})
            flags.append("citation_not_found")
        elif c["resolution"] == "source_not_available":
            reason.append({"text": f"{c['rawText']} is in a reporter not covered by the available open sources.", "evidenceIds": []})
            flags.append("source_not_available")
        elif any(checks.get(k, {}).get("result") in {"warn", "fail"} for k in ("year", "case_name")):
            flags.append("citation_details_mismatch")
        mine = [e for e in evidence if e["claimId"] == claim["id"] and e["authorityId"] == c["authorityId"]]
        if mine:
            c["paragraphId"] = mine[0]["paragraphId"]
        elif c["resolution"] == "located" and not _has_text(int(c["authorityId"])):
            reason.append({
                "text": f"{c['parsed'].get('caseName') or c['rawText']} was found, but its full text is not loaded in "
                        "available sources, so the claim could not be compared with the judgment.",
                "evidenceIds": [],
            })
            flags.append("source_not_available")
        c["checks"].append({
            "key": "support",
            "result": {"supported": "pass", "partially_supported": "warn", "unsupported": "fail"}.get(status, "not_checked"),
        })
    if not cites:
        flags.append("no_citation")

    if status == "unable_to_verify":
        if "citation_not_found" in flags:
            claim["unableReason"] = "citation_not_found"
            claim["whatYouCanDo"] = "Check the citation against the official reporter or court website."
        elif "source_not_available" in flags:
            claim["unableReason"] = "source_not_available"
            claim["whatYouCanDo"] = "Verify this authority manually in a source that covers the cited reporter."
        elif not cites:
            claim["unableReason"] = "no_citation"
            claim["whatYouCanDo"] = "Add a citation for this proposition, or verify it manually."
        else:
            claim["unableReason"] = "retrieval_incomplete"
            claim["whatYouCanDo"] = "Read the cited authority directly; no passage in available sources closely matched."
        if not reason:
            reason.append({"text": "No passage in available sources closely matches this claim.", "evidenceIds": []})
    claim.update(status=status, reason=reason, flags=list(dict.fromkeys(flags)))
