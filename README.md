# AI Legal Integrity & Verification Platform

*From AI-generated answers to verifiable legal reasoning.*

**Minor Project** · Department of `<Your Department>` · `<Your College / University>` · `<Academic Year>`

**Live demo:** [ai-legal-integrity.vercel.app](https://ai-legal-integrity.vercel.app) · API docs: [ai-legal-integrity-api.onrender.com/docs](https://ai-legal-integrity-api.onrender.com/docs)

> Public demo workspace: anyone can see documents verified there, and uploads are deleted after 7 days. Don't upload confidential documents. The free backend sleeps when idle, so the first request after a pause can take 30–60 seconds.

---

## Abstract

AI tools can draft legal text quickly, but they sometimes produce citations that do not exist, change the words of a judgment, or overstate what a case decided. This project builds a verification layer for AI-assisted legal research. A legal document is broken into individual claims. Each citation is checked against open Indian legal data, the relevant passage of the cited authority is retrieved, and each claim is given one of four statuses: **Supported**, **Partially Supported**, **Unsupported** or **Unable to Verify**. The reasoning is never hidden. Every result is shown as a traceable chain: **Claim → Authority → Evidence → Reason → Status**.

## Problem statement

- **Fabricated citations.** A case name, year or reference is generated rather than retrieved (for example, `2024 INSC 9999`).
- **Altered quotations.** "Ordinarily impermissible" becomes "always impermissible".
- **Overstated or outdated authority.** A real case is cited for more than it held, or it was later overruled.

Checking these by hand is slow. A single "accuracy score" hides which line is wrong.

## Objectives

1. Split a legal document into individual, checkable legal claims.
2. Detect and normalise Indian citations (INSC, SCR, SCC, AIR), and check that each one exists and that its details are correct.
3. Retrieve the exact passage of the cited authority, using hybrid (keyword + semantic) search.
4. Assign each claim one of four defined statuses, with a reason linked to evidence.
5. Present the results in an explainable interface (report, claim chain, citation checklist, evidence graph) and as an exportable PDF.
6. Measure retrieval quality on a standard benchmark (AILA 2019).

## Features

| Feature | Answers the question |
|---|---|
| Claim Verification | Does the authority support this claim? |
| Citation Integrity | Is this citation accurate: existence, name, court, year, reference, paragraph? |
| Evidence Traceability | Which exact paragraph does this result come from? |
| Contradiction Detection | Is there authority pointing the other way? |
| Legal Status Awareness | Has the cited case since been followed, distinguished or overruled? |
| Evidence Graph | How do claims, authorities, paragraphs and evidence connect? |
| Report Export | A printable PDF report with a responsible-use notice |

## System architecture

```
┌────────────────────────────────────────────────────────────┐
│ Presentation   Next.js · React · TypeScript · Tailwind     │
│                Dashboard · Upload · Report · Graph · PDF   │
└──────────────────────────┬─────────────────────────────────┘
                           │ REST / JSON
┌──────────────────────────▼─────────────────────────────────┐
│ Application    FastAPI (Python)                            │
└───────┬────────────────────┬────────────────────┬──────────┘
┌───────▼────────┐  ┌────────▼─────────┐  ┌───────▼──────────┐
│ Analysis (LLM) │  │ Verification     │  │ Retrieval        │
│ claim finding, │  │ citation parsing │  │ full-text +      │
│ status, reason │  │ & rule checks    │  │ pgvector + RRF   │
└───────┬────────┘  └────────┬─────────┘  └───────┬──────────┘
        └────────────────────┼────────────────────┘
┌────────────────────────────▼───────────────────────────────┐
│ Data           PostgreSQL 16 + pgvector + pg_trgm          │
└────────────────────────────┬───────────────────────────────┘
┌────────────────────────────▼───────────────────────────────┐
│ Sources        SC judgments (AWS) · open-india-law · AILA  │
└────────────────────────────────────────────────────────────┘
```

## Workflow

```
Prepare (once): download open law → extract text → split into paragraphs
                → store with metadata + citation index → embed (bge-small)

Per document:   upload → extract text → find claims → find citations
                → check citations → retrieve evidence → decide status + reason
                → report (claim chain, citations, evidence graph, PDF)
```

## Technology stack

| Layer | Technology | Why |
|---|---|---|
| Frontend | Next.js 16, React 19, TypeScript | Server-rendered pages; every screen has a shareable URL; strict types |
| Styling and UI | Tailwind CSS 4, Framer Motion, Radix UI, lucide-react | Consistent design tokens, accessible components, reduced-motion support |
| Graph | React Flow (`@xyflow/react`) | Interactive evidence graph |
| API | FastAPI (Python 3.11) | Validated endpoints with automatic `/docs` |
| Database | PostgreSQL 16 + pgvector + pg_trgm | Storage, full-text search, vector search and fuzzy name matching in one database |
| Embeddings | fastembed (BAAI bge-small-en-v1.5) | Free; runs on CPU; documents stay local |
| Data tools | pypdf, pyarrow, pandas, httpx | PDF text extraction, Parquet reading, downloads |
| Testing | pytest, ESLint, TypeScript | Automated checks |

## Datasets

| Dataset | Licence | Loaded |
|---|---|---|
| Indian Supreme Court Judgments (AWS Open Data) | CC-BY-4.0 | 38,366 judgments (metadata), 782 full texts (2024), 68,962 citation keys |
| open-india-law (central legislation) | CC-BY-4.0 | 1,568 Acts, 74,484 provisions |
| AILA 2019 (FIRE) | CC-BY-4.0 | 2,914 cases, 197 statutes, 50 benchmark queries |
| IL-PCSR (EMNLP 2025) | CC-BY-NC-SA-4.0 | Loader ready; requires a Hugging Face token |

Details: [docs/DATASETS.md](docs/DATASETS.md).

## Results so far

Retrieval on AILA 2019 (statute task, 50 queries):

| Method | Recall@10 | MRR |
|---|---|---|
| Keyword only (PostgreSQL full-text) | 0.111 | 0.173 |
| Hybrid (keyword + embeddings, RRF) | **0.186** | **0.296** |

## Project status

| Module | Status |
|---|---|
| Frontend (all screens, export, responsive, accessible, neo-brutalist theme) | Done |
| Data ingestion, chunking, citation index | Done |
| Citation parsing and checks (INSC, SCR; SCC and AIR recognised as "not checked") | Done |
| Hybrid search and data API (`/search`, `/citations/check`, `/data/sources`) | Done |
| Verification pipeline (8 stages) and workspace API (upload, verify, reports, sources) | Done |
| Frontend connected to the backend (live mode, labelled demo reports layered on top) | Done |
| LLM claim extraction and status decision (Groq or any OpenAI-compatible API) | Done in code; enabled when `LLM_BASE_URL` is set |
| Embedding coverage | Partial (loaded subset only) |
| Legal-status (later treatment) data | Future scope; the stage reports "not available" |
| Deployment (Vercel frontend, Render backend, Neon Postgres + pgvector, Groq LLM) | Done — [live](https://ai-legal-integrity.vercel.app) |

## Project structure

```
frontend/   Next.js app (screens, components, mock + HTTP service adapters)
backend/    FastAPI app and legal_data package (ingest, search, verify, evaluate)
docs/       Datasets and implementation notes
```

## Getting started

**Frontend**
```bash
cd frontend
npm install
npm run dev                 # http://localhost:3000
```

**Backend** (needs PostgreSQL 16 with pgvector; see [backend/README.md](backend/README.md))
```bash
cd backend
pip install -r requirements.txt
cp .env.example .env
python -m legal_data init
python -m legal_data sc-metadata && python -m legal_data open-india-law && python -m legal_data aila2019
uvicorn app.main:app --port 8000     # http://localhost:8000/docs
```

## Future scope

- An LLM-based claim extractor and status decision, with outputs checked against the retrieved evidence
- Word-for-word quote verification, and later-treatment ("overruled by") data from judgment text
- Full embedding coverage, more judgment years, IL-PCSR and High Court judgments
- Re-ranking, evaluation of LLM faithfulness, and deployment with CI

## Team

| Name | Roll No. | Role |
|---|---|---|
| `<Name>` | `<Roll No.>` | `<Role>` |
| `<Name>` | `<Roll No.>` | `<Role>` |

**Project guide:** `<Guide name>`, `<Designation>`

## Responsible use

The platform assists legal professionals by checking claims and citations against available sources. It does not provide legal advice. Results depend on the sources available to the platform, and final legal judgment remains with a qualified professional. Demo reports use fictional authorities and are labelled "Demo Data".
