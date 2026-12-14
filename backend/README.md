# Backend — data layer and API

Python · FastAPI · PostgreSQL 16 + pgvector. Loads open Indian legal datasets and serves sources, hybrid search and citation checks to the verification pipeline and the frontend.

## Setup

```bash
# PostgreSQL 16 with pgvector (Debian/Ubuntu: apt install postgresql-16 postgresql-16-pgvector)
sudo -u postgres psql -c "CREATE ROLE legal LOGIN PASSWORD 'legal'" -c "CREATE DATABASE legal_integrity OWNER legal"
sudo -u postgres psql -d legal_integrity -c "CREATE EXTENSION vector; CREATE EXTENSION pg_trgm"

python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m legal_data init
```

Load data as described in [../docs/DATASETS.md](../docs/DATASETS.md), then:

```bash
uvicorn app.main:app --reload --port 8000     # interactive docs at http://localhost:8000/docs
python -m pytest -q
```

## API

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/v1/health` | Database reachable |
| GET | `/api/v1/datasets` | Each dataset's status, licence and counts |
| GET | `/api/v1/data/sources?q=&dataset=&kind=&year_from=&year_to=` | Find authorities by title, party or citation |
| GET | `/api/v1/data/sources/{id}` | One authority with its paragraphs (the Source Viewer) |
| GET | `/api/v1/search?q=` | Hybrid paragraph search (full-text + vectors, RRF) |
| POST | `/api/v1/citations/check` | Parse every citation in a passage and check existence, case name, court, year and reference |

`/citations/check` returns checks in the frontend's vocabulary (`pass`, `warn`, `fail`, `not_checked`, `not_applicable`) so results can fill the Citation Integrity checklist directly.

## Layout

```
legal_data/
  schema.sql        tables: datasets, authorities, paragraphs (tsvector + vector), citation_index, eval_*
  citations.py      INSC / SCR / SCC / AIR parsing and normalisation
  text.py           PDF → numbered paragraphs
  ingest/           one loader per dataset
  embed.py          fastembed (ONNX, CPU) → pgvector
  search.py         hybrid retrieval
  verify.py         citation checks
  evaluate.py       Recall@k / MRR against benchmark judgments
  cli.py            python -m legal_data …
app/main.py         FastAPI routes
```

### Workspace (verification pipeline)

`app/workspace.py` serves everything the frontend's HTTP adapter calls: `POST /documents` (PDF/DOCX upload), `POST /verifications` (upload id or pasted text), `GET /verifications/{id}`, `POST /verifications/{id}/cancel`, `/dashboard`, `/reports[/{id}[/claims[/{n}]|/citations]]`, `/sources[/{id}]`, `/activity`, `/search-index`.

`legal_data/pipeline.py` runs each job through the eight stages: extract text → identify claims → parse citations → check them (`verify.py`) → hybrid search for evidence (`search.py`) → judge support → (legal status: no treatment data yet) → store the ReportBundle.

Claims and support use heuristics by default (citation/legal-cue sentences, bge-small cosine ≥ 0.82 supported, ≥ 0.72 partially; below that *Unable to Verify*, never *Unsupported*). Set `LLM_BASE_URL` (+ `LLM_API_KEY`, `LLM_MODEL`) to any OpenAI-compatible endpoint (Groq, Gemini, OpenRouter, Ollama) to have an LLM extract claims and judge support; failures fall back to the heuristics. See `.env.example`.

### Local run with Docker

```bash
docker compose up -d                       # pgvector on port 5433
export DATABASE_URL=postgresql://legal:legal@localhost:5433/legal_integrity
python -m legal_data init && python -m legal_data sc-metadata && python -m legal_data sc-text --years 2024 --limit 200
uvicorn app.main:app --port 8000
# frontend: NEXT_PUBLIC_API_MODE=http npm run dev
```

Environment variables are read from the process environment; `.env` is not loaded automatically.

### Deploy to Hugging Face Space

`Dockerfile` builds the API on `python:3.11-slim`, bakes the bge-small embedding model into the image and serves on port 7860 as uid 1000. Create a Docker Space, push the contents of `backend/` to it, and start its `README.md` with:

```yaml
---
title: AI Legal Integrity API
sdk: docker
app_port: 7860
---
```

Set these under the Space's *Settings → Variables and secrets* (keep `DATABASE_URL` and `LLM_API_KEY` as secrets):

| Name | Value |
|---|---|
| `DATABASE_URL` | Neon connection string (`postgresql://…?sslmode=require`) |
| `CORS_ORIGINS` | Frontend origin(s), comma-separated, e.g. `https://your-app.vercel.app` |
| `LLM_BASE_URL` | `https://api.groq.com/openai/v1` |
| `LLM_API_KEY` | Groq API key |
| `LLM_MODEL` | Groq model id, e.g. `openai/gpt-oss-120b` |

Check it with `GET https://<space>.hf.space/api/v1/health`. Local test of the image:

```bash
docker build -t legal-api .
docker run --rm -p 7860:7860 -e DATABASE_URL=postgresql://legal:legal@host.docker.internal:5433/legal_integrity legal-api
```
