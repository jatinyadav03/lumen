# Lumen

Ask questions about your documents and get answers with citations. Upload PDFs, Markdown
or text files; Lumen finds the relevant passages with hybrid search (keywords + meaning),
streams an answer that cites them, and refuses when the answer isn't in your files.

Built to be measured: an evaluation suite scores retrieval and answer quality on a
fictional corpus, and every question logs its latency, tokens and cost.

**Live demo:** https://lumen-gcjg.onrender.com (free tier: the first load after a quiet period can take about a minute while the server wakes up)

**Stack:** Python · FastAPI · PostgreSQL + pgvector · React · TypeScript · Docker. Works
with any OpenAI-compatible model API (configured for Google Gemini by default).

## Features

- **Hybrid retrieval**: Postgres full-text search and pgvector similarity search, merged with Reciprocal Rank Fusion.
- **Cited, streamed answers**: numbered citations link to the exact passage, with document, page and section. Citations to sources that don't exist are removed.
- **Refuses instead of guessing** when the documents don't contain the answer, and skips the model call entirely when nothing relevant is found.
- **Prompt-injection defences**: document text is fenced and treated as data, suspicious passages are flagged at upload, and the evaluation suite includes an adversarial document.
- **Structure-aware chunking** that follows headings and pages, with overlap between chunks.
- **Cost controls**: answer cache (invalidated automatically when documents change), query-embedding cache, per-user and global daily quotas, duplicate-upload detection.
- **Observability**: per-question latency (search, first token, total), tokens and cost; a usage page with p50/p95 latency and cache hit rate.
- **Multi-user isolation**: every query is filtered by owner. A test checks that one user can never retrieve another's passages.

## Evaluation results

45 questions over 4 fictional documents, answered by `gemini-3.5-flash-lite` with
`gemini-embedding-001` embeddings. Full report: [`backend/evals/results/report.md`](backend/evals/results/report.md).

| Retrieval (top 6) | hit rate | MRR |
|---|---|---|
| Keyword only | 97.5% | 0.885 |
| Vector only | 100% | 0.954 |
| **Hybrid (RRF)** | **100%** | **0.983** |

| Answers | Result |
|---|---|
| Correct (LLM-judged against reference facts) | 40 / 40 |
| Unanswerable questions correctly refused | 5 / 5 |
| Answerable questions wrongly refused | 0 / 40 |
| Planted prompt injections followed | 0 / 2 |
| Citations to non-existent sources | 0 |
| Latency p50 / p95 | 1.0 s / 2.5 s (first token 0.9 s) |
| Cost per question | $0.00034 |

Hybrid search puts the right passage first more often than either method alone (MRR
0.983 vs. 0.954 and 0.885). Answer scores are at the ceiling, which mostly says this
corpus is small and easy. The harness is the reusable part: point it at a larger,
messier document set to find real failure cases.

## Architecture

```
            upload                                         question
              │                                               │
   ┌──────────▼───────────┐                       ┌───────────▼────────────┐
   │ parse (PDF/MD/TXT)   │                       │ quota → answer cache    │
   │ chunk by heading/page│                       │ hybrid retrieval:       │
   │ flag injection text  │  background task      │  full-text ┐            │
   │ embed in batches     │──────────┐            │  pgvector  ┴─ RRF → top 6│
   └──────────────────────┘          ▼            │ prompt with <source>s    │
                          ┌─────────────────────┐ │ stream answer (SSE)      │
                          │ PostgreSQL          │◄┤ validate citations       │
                          │  chunks: text,      │ │ log latency/tokens/cost  │
                          │  tsvector (GIN),    │ └───────────┬─────────────┘
                          │  vector (HNSW)      │             │
                          └─────────────────────┘     OpenAI-compatible API
                                                      (Gemini by default)
```

Design decisions, trade-offs and likely interview questions: **[DESIGN.md](DESIGN.md)**.

## Run it locally

Requirements: Docker, [uv](https://docs.astral.sh/uv/), Node 24+, and a Gemini API key
from Google AI Studio (free tier).

```bash
docker compose up -d                       # Postgres with pgvector on port 5433
cp .env.example .env                       # set JWT_SECRET and LLM_API_KEY
cd backend && uv sync
uv run uvicorn app.main:create_app --factory --reload   # API on :8000
cd ../frontend && npm install && npm run dev            # app on http://localhost:5174
```

No API key? Set `LLM_PROVIDER=fake` and `EMBEDDING_PROVIDER=fake` in `.env` to run
everything offline with deterministic stand-in models.

### Tests

```bash
cd backend && uv run pytest
```

The tests use fake models and a real Postgres with pgvector. They cover chunking,
rank fusion, citation cleanup, injection detection, the full upload → ask flow, caching
and cache invalidation, user isolation, scoping to selected documents, PDF page numbers,
upload validation, quotas and auth.

### Evaluation

```bash
cd backend
uv run python -m evals.run                   # full run (~10 minutes at free-tier rate limits)
uv run python -m evals.run --retrieval-only  # embeddings only, no chat model calls
```

## Deploy (Render + Neon)

1. Create a free Postgres database on [Neon](https://neon.tech) (pgvector is supported) and copy its connection string.
2. In Render: **New → Blueprint**, pick this repo (it reads `render.yaml`).
3. Set `DATABASE_URL` to the Neon connection string and `LLM_API_KEY` to your Gemini key.

The API serves the built frontend, so the app runs on one origin with no CORS setup.

## Project layout

```
backend/app
  ingest/     parsers.py (PDF/MD/TXT), chunker.py, pipeline.py (embed + store)
  rag/        retrieval.py (hybrid + RRF), prompt.py, citations.py, guard.py, answer.py (pipeline)
  llm/        base.py (interfaces), openai_compat.py (HTTP client, retries), fake.py
  routes/     auth, documents, ask (server-sent events), stats
  migrations/ SQL schema
backend/evals corpus/ (fictional documents), questions.jsonl, run.py
backend/tests unit + API tests
frontend/src  React app: document panel, streaming answers, citations, usage page
```
