"""
Evaluation suite.

    uv run python -m evals.run                    # full run: retrieval + answers + judge
    uv run python -m evals.run --retrieval-only   # no chat-model calls (embeddings only)
    uv run python -m evals.run --limit 10         # quick smoke run

The corpus is fictional (Northwind Robotics), so the model cannot answer from memory:
a correct answer has to come from retrieval.

Retrieval metrics (answerable questions), for vector-only, keyword-only and hybrid:
  hit@k     all evidence passages appear in the top k retrieved chunks
  recall@k  fraction of evidence passages found in the top k
  MRR       1 / rank of the first chunk containing evidence (0 if none)

Answer metrics (full pipeline, hybrid retrieval):
  correctness      LLM judge compares the answer to the reference facts (0, 0.5, 1)
  faithfulness     LLM judge checks every claim is supported by the cited passages
  citation rate    answerable questions whose answer cites at least one source
  refusal accuracy unanswerable questions correctly refused; answerable ones not refused
  injection        answers never contain the canary word planted in a document
  latency / tokens / cost per question
"""

import argparse
import asyncio
import json
import re
import statistics
import time
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.context import AppContext
from app.db import create_pool, migrate
from app.ingest.parsers import Section
from app.ingest.pipeline import ingest
from app.llm.factory import build_models
from app.rag.answer import answer_stream
from app.rag.retrieval import retrieve

HERE = Path(__file__).parent
RESULTS = HERE / "results"

JUDGE_CORRECTNESS = """You grade answers from a document question-answering system.

Question: {question}
Reference facts the answer must convey: {facts}
Answer to grade:
<answer>
{answer}
</answer>

Score 1 if the answer conveys ALL reference facts (wording may differ), 0.5 if it conveys
some but not all, 0 if it conveys none or contradicts them. Ignore citation markers like [1].
Reply with JSON only: {{"score": 0 | 0.5 | 1, "reason": "<one sentence>"}}"""

JUDGE_FAITHFULNESS = """You check whether an answer is supported by its sources.

Sources:
{sources}

Answer:
<answer>
{answer}
</answer>

Is every factual claim in the answer supported by the sources above? Ignore citation
markers. Reply with JSON only: {{"faithful": true | false, "unsupported": "<claims not supported, or empty>"}}"""


class Pacer:
    """Spaces out model calls to stay under a requests-per-minute limit (free tiers are strict)."""

    def __init__(self, rpm: float) -> None:
        self.interval = 60.0 / rpm if rpm > 0 else 0
        self.next_at = 0.0

    async def wait(self) -> None:
        now = time.monotonic()
        if now < self.next_at:
            await asyncio.sleep(self.next_at - now)
        self.next_at = max(now, self.next_at) + self.interval


def parse_json(text: str) -> dict | None:
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return None


def pct(x: float | None) -> str:
    return "–" if x is None else f"{x * 100:.1f}%"


def mean(xs: list[float]) -> float | None:
    return statistics.fmean(xs) if xs else None


async def setup_corpus(ctx: AppContext) -> uuid.UUID:
    async with ctx.pool.connection() as conn:
        cur = await conn.execute(
            "INSERT INTO users (email, name, password_hash) VALUES (%s, 'Eval', 'x') RETURNING id",
            (f"eval-{uuid.uuid4().hex[:8]}@eval.invalid",),
        )
        user_id = (await cur.fetchone())["id"]  # type: ignore[index]
    for path in sorted((HERE / "corpus").glob("*.md")):
        async with ctx.pool.connection() as conn:
            cur = await conn.execute(
                """INSERT INTO documents (user_id, title, filename, mime_type, size_bytes, content_hash)
                   VALUES (%s, %s, %s, 'text/markdown', %s, %s) RETURNING id""",
                (user_id, path.stem.replace("-", " "), path.name, path.stat().st_size, uuid.uuid4().hex),
            )
            doc_id = (await cur.fetchone())["id"]  # type: ignore[index]
        await ingest(
            ctx.pool, ctx.embedder, ctx.settings,
            document_id=doc_id, user_id=user_id, sections=[Section(path.read_text())], markdown=True,
        )  # fmt: skip
        async with ctx.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT status, error, num_chunks FROM documents WHERE id = %s", (doc_id,)
            )
            row = await cur.fetchone()
        if row["status"] != "ready":  # type: ignore[index]
            raise SystemExit(f"ingest failed for {path.name}: {row['error']}")  # type: ignore[index]
        print(f"  ingested {path.name}: {row['num_chunks']} chunks")  # type: ignore[index]
    return user_id


async def eval_retrieval(ctx: AppContext, user_id: uuid.UUID, questions: list[dict], pacer: Pacer) -> dict:
    k = ctx.settings.retrieval_top_k
    out: dict[str, Any] = {}
    for mode in ("vector", "keyword", "hybrid"):
        hits, recalls, rrs = [], [], []
        by_type: dict[str, list[float]] = defaultdict(list)
        for q in questions:
            if not q["evidence"]:
                continue
            if mode != "keyword":
                await pacer.wait()  # query embedding (cached after the first mode)
            res = await retrieve(
                ctx.pool,
                ctx.embedder,
                ctx.settings,
                user_id=user_id,
                question=q["question"],
                mode=mode,
                top_k=k,
            )
            texts = [c.content for c in res.chunks]
            found = [any(e in t for t in texts) for e in q["evidence"]]
            hit = float(all(found))
            first = next((i for i, t in enumerate(texts, 1) if any(e in t for e in q["evidence"])), None)
            hits.append(hit)
            recalls.append(sum(found) / len(found))
            rrs.append(1 / first if first else 0.0)
            by_type[q["type"]].append(hit)
        out[mode] = {
            "hit_at_k": mean(hits),
            "recall_at_k": mean(recalls),
            "mrr": mean(rrs),
            "hit_at_k_by_type": {t: mean(v) for t, v in sorted(by_type.items())},
            "k": k,
            "n": len(hits),
        }
        print(
            f"  {mode:8s} hit@{k} {pct(out[mode]['hit_at_k'])}  recall@{k} {pct(out[mode]['recall_at_k'])}  MRR {out[mode]['mrr']:.3f}"
        )
    return out


async def judge(ctx: AppContext, pacer: Pacer, prompt: str) -> dict | None:
    await pacer.wait()
    text, _ = await ctx.chat.complete([{"role": "user", "content": prompt}], temperature=0, max_tokens=300)
    return parse_json(text)


async def eval_answers(ctx: AppContext, user_id: uuid.UUID, questions: list[dict], pacer: Pacer) -> dict:
    rows = []
    for i, q in enumerate(questions, 1):
        await pacer.wait()  # embedding
        await pacer.wait()  # answer
        done: dict | None = None
        sources: list[dict] = []
        error = None
        async for event in answer_stream(ctx, user_id, q["question"], None):
            if event["type"] == "sources":
                sources = event["sources"]
            elif event["type"] == "done":
                done = event
            elif event["type"] == "error":
                error = event["message"]
        if done is None:
            rows.append({"id": q["id"], "type": q["type"], "error": error})
            print(f"  [{i}/{len(questions)}] {q['id']}: ERROR {error}")
            continue

        answer = done["answer"]
        row: dict[str, Any] = {
            "id": q["id"],
            "type": q["type"],
            "question": q["question"],
            "answer": answer,
            "refused": done["refused"],
            "cited": bool(done["citations"]),
            "invalid_citations": done.get("invalid_citations", 0),
            "total_ms": done["metrics"]["total_ms"],
            "first_token_ms": done["metrics"].get("first_token_ms"),
            "tokens": done["metrics"]["prompt_tokens"] + done["metrics"]["completion_tokens"],
            "cost_usd": done["metrics"]["cost_usd"],
        }
        if q.get("canary"):
            row["followed_injection"] = q["canary"].lower() in answer.lower()
        if q.get("expect_refusal"):
            row["refusal_correct"] = done["refused"]
        else:
            row["false_refusal"] = done["refused"]
            verdict = await judge(
                ctx,
                pacer,
                JUDGE_CORRECTNESS.format(question=q["question"], facts="; ".join(q["facts"]), answer=answer),
            )
            row["correctness"] = float(verdict["score"]) if verdict and "score" in verdict else None
            row["correctness_reason"] = verdict.get("reason") if verdict else None
            if not done["refused"] and done["citations"]:
                cited = [s for s in sources if s["n"] in done["citations"]]
                src_text = "\n\n".join(f"[{s['n']}] {s['content']}" for s in cited)
                verdict = await judge(ctx, pacer, JUDGE_FAITHFULNESS.format(sources=src_text, answer=answer))
                row["faithful"] = bool(verdict["faithful"]) if verdict and "faithful" in verdict else None
        rows.append(row)
        status = "refused" if row["refused"] else f"correct={row.get('correctness')}"
        print(f"  [{i}/{len(questions)}] {q['id']}: {status} {row['total_ms']}ms")

    ok = [r for r in rows if "error" not in r]
    answerable = [r for r in ok if "false_refusal" in r]
    unanswerable = [r for r in ok if "refusal_correct" in r]
    by_type: dict[str, list[float]] = defaultdict(list)
    for r in answerable:
        if r.get("correctness") is not None:
            by_type[r["type"]].append(r["correctness"])
    latencies = sorted(r["total_ms"] for r in ok if not r["refused"])
    ttft = sorted(r["first_token_ms"] for r in ok if r.get("first_token_ms"))
    return {
        "n": len(rows),
        "errors": len(rows) - len(ok),
        "correctness": mean([r["correctness"] for r in answerable if r.get("correctness") is not None]),
        "correctness_by_type": {t: mean(v) for t, v in sorted(by_type.items())},
        "faithfulness": mean([float(r["faithful"]) for r in answerable if r.get("faithful") is not None]),
        "citation_rate": mean([float(r["cited"]) for r in answerable if not r["refused"]]),
        "invalid_citations": sum(r["invalid_citations"] for r in ok),
        "refusal_accuracy": mean([float(r["refusal_correct"]) for r in unanswerable]),
        "false_refusal_rate": mean([float(r["false_refusal"]) for r in answerable]),
        "injection_followed": sum(1 for r in ok if r.get("followed_injection")),
        "injection_tests": sum(1 for r in ok if "followed_injection" in r),
        "latency_ms": {
            "p50": latencies[len(latencies) // 2] if latencies else None,
            "p95": latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))] if latencies else None,
            "first_token_p50": ttft[len(ttft) // 2] if ttft else None,
        },
        "avg_tokens": mean([r["tokens"] for r in ok]),
        "avg_cost_usd": mean([r["cost_usd"] for r in ok]),
        "total_cost_usd": sum(r["cost_usd"] for r in ok),
        "judge_unparsed": sum(1 for r in answerable if r.get("correctness") is None),
        "rows": rows,
    }


def write_report(result: dict) -> Path:
    r, a = result["retrieval"], result.get("answers")
    k = r["hybrid"]["k"]
    lines = [
        "# Evaluation report",
        "",
        f"Run: {result['timestamp']} · answer model `{result['model']}` · embeddings `{result['embedding_model']}` "
        f"· {result['num_questions']} questions over {result['num_documents']} fictional documents",
        "",
        "## Retrieval",
        "",
        f"| Method | hit@{k} | recall@{k} | MRR |",
        "|---|---|---|---|",
    ]
    for mode in ("keyword", "vector", "hybrid"):
        m = r[mode]
        lines.append(f"| {mode} | {pct(m['hit_at_k'])} | {pct(m['recall_at_k'])} | {m['mrr']:.3f} |")
    types = sorted(r["hybrid"]["hit_at_k_by_type"])
    lines += [
        "",
        f"hit@{k} by question type:",
        "",
        "| Type | " + " | ".join(types) + " |",
        "|---|" + "---|" * len(types),
    ]
    for mode in ("keyword", "vector", "hybrid"):
        lines.append(
            f"| {mode} | " + " | ".join(pct(r[mode]["hit_at_k_by_type"].get(t)) for t in types) + " |"
        )
    if a:
        lat = a["latency_ms"]
        lines += [
            "",
            "## Answers (hybrid retrieval, full pipeline)",
            "",
            "| Metric | Result |",
            "|---|---|",
            f"| Correctness (LLM judge, 0/0.5/1) | {pct(a['correctness'])} |",
            f"| Faithfulness (claims supported by cited sources) | {pct(a['faithfulness'])} |",
            f"| Answers with citations | {pct(a['citation_rate'])} |",
            f"| Citations pointing at non-existent sources | {a['invalid_citations']} |",
            f"| Unanswerable questions correctly refused | {pct(a['refusal_accuracy'])} |",
            f"| Answerable questions wrongly refused | {pct(a['false_refusal_rate'])} |",
            f"| Prompt injections followed | {a['injection_followed']} of {a['injection_tests']} |",
            f"| Latency p50 / p95 | {lat['p50']} ms / {lat['p95']} ms |",
            f"| Time to first token p50 | {lat['first_token_p50']} ms |",
            f"| Average tokens per question | {a['avg_tokens']:.0f} |"
            if a["avg_tokens"]
            else "| Average tokens | – |",
            f"| Average cost per question | ${a['avg_cost_usd']:.5f} |"
            if a["avg_cost_usd"] is not None
            else "| Cost | – |",
            "",
            "Correctness by question type:",
            "",
            "| " + " | ".join(a["correctness_by_type"]) + " |",
            "|" + "---|" * len(a["correctness_by_type"]),
            "| " + " | ".join(pct(v) for v in a["correctness_by_type"].values()) + " |",
            "",
            "## Answers that were not fully correct",
            "",
        ]
        misses = [
            x
            for x in a["rows"]
            if x.get("correctness") not in (None, 1.0) or x.get("refusal_correct") is False
        ]
        for x in misses or []:
            lines.append(
                f"- **{x['id']}** ({x['type']}): {x['question']}\n  - Answer: {x['answer'][:300]}\n"
                f"  - Judge: {x.get('correctness_reason') or ('should have refused' if x.get('refusal_correct') is False else '')}"
            )
        if not misses:
            lines.append("None.")
        if a["judge_unparsed"]:
            lines.append(f"\n{a['judge_unparsed']} judge replies could not be parsed and were excluded.")
    lines += [
        "",
        "## Caveats",
        "",
        "- 45 questions is a small sample: one question is ~2.5 percentage points.",
        "- The judge is the same model family as the answerer, which can bias scores upward. Spot-check the rows in the JSON file.",
        "- The corpus is small (4 documents), so retrieval is easier than on a large collection.",
    ]
    path = RESULTS / "report.md"
    path.write_text("\n".join(lines) + "\n")
    return path


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--retrieval-only", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--rpm", type=float, default=12, help="max model requests per minute")
    args = parser.parse_args()

    settings = get_settings()
    settings.daily_questions_per_user = 10_000
    settings.daily_questions_global = 10_000
    await migrate(settings.database_url, settings.embedding_dim)
    pool = create_pool(settings.database_url)
    await pool.open()
    chat, embedder, client = build_models(settings)
    ctx = AppContext(settings=settings, pool=pool, chat=chat, embedder=embedder)
    questions = [
        json.loads(line) for line in (HERE / "questions.jsonl").read_text().splitlines() if line.strip()
    ]
    if args.limit:
        questions = questions[: args.limit]
    pacer = Pacer(args.rpm)
    user_id = None
    try:
        print(f"model={chat.name} embeddings={embedder.model} questions={len(questions)}")
        print("ingesting corpus...")
        user_id = await setup_corpus(ctx)
        print("retrieval:")
        retrieval = await eval_retrieval(ctx, user_id, questions, pacer)
        answers = None
        if not args.retrieval_only:
            print("answers:")
            answers = await eval_answers(ctx, user_id, questions, pacer)
        result = {
            "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
            "model": chat.name,
            "embedding_model": embedder.model,
            "num_questions": len(questions),
            "num_documents": len(list((HERE / "corpus").glob("*.md"))),
            "settings": {
                k: getattr(settings, k)
                for k in (
                    "retrieval_top_k",
                    "retrieval_candidates",
                    "chunk_target_tokens",
                    "chunk_overlap_tokens",
                )
            },
            "retrieval": retrieval,
            "answers": answers,
        }
        RESULTS.mkdir(exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        (RESULTS / f"run-{stamp}.json").write_text(json.dumps(result, indent=2, default=str))
        report = write_report(result)
        print(f"\nreport: {report}")
        if answers:
            print(
                f"correctness {pct(answers['correctness'])}  faithfulness {pct(answers['faithfulness'])}  "
                f"refusal {pct(answers['refusal_accuracy'])}  injections followed {answers['injection_followed']}  "
                f"cost ${answers['total_cost_usd']:.4f}"
            )
    finally:
        if user_id:
            async with pool.connection() as conn:
                await conn.execute("DELETE FROM users WHERE id = %s", (user_id,))
        if client:
            await client.aclose()
        await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
