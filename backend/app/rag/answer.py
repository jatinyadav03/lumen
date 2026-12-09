"""
The question-answering pipeline, as a stream of events for server-sent events:

  sources  -> the passages the answer will be based on (shown immediately)
  token    -> answer text as it is generated
  done     -> cleaned answer, citations, grounding flags, latency/tokens/cost
  error    -> something failed (quota, provider, ...)

Order of checks is chosen to spend money last: quota -> answer cache -> retrieval ->
(no sources? refuse without calling the model) -> model.
"""

import asyncio
import hashlib
import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from ..context import AppContext
from ..llm.base import LLMError, StreamDone, TextDelta, Usage
from ..llm.factory import cost_usd
from .citations import is_refusal, parse_citations
from .prompt import PROMPT_VERSION, REFUSAL, build_messages
from .retrieval import Retrieved, retrieve


class QuotaExceeded(Exception):
    pass


def source_payload(n: int, s: Retrieved) -> dict[str, Any]:
    return {
        "n": n,
        "chunk_id": s.chunk_id,
        "document_id": str(s.document_id),
        "document_title": s.document_title,
        "page": s.page,
        "heading": s.heading,
        "content": s.content,
        "suspicious": s.suspicious,
        "vector_rank": s.vector_rank,
        "keyword_rank": s.keyword_rank,
    }


async def quota_usage(ctx: AppContext, user_id: uuid.UUID) -> dict[str, int]:
    async with ctx.pool.connection() as conn:
        cur = await conn.execute(
            """SELECT count(*) FILTER (WHERE user_id = %s) AS mine, count(*) AS everyone
                 FROM query_logs
                WHERE created_at > now() - interval '1 day' AND NOT cache_hit AND error IS NULL""",
            (user_id,),
        )
        row = await cur.fetchone()
    assert row is not None
    return row


def enforce_quota(ctx: AppContext, row: dict[str, int]) -> int:
    """Raise if over the daily limit; return questions left today. Cache hits are free and don't count.

    Check-then-act: two simultaneous requests can both pass at the limit. Overshooting
    by a request or two is acceptable for a demo budget guard; a strict limit would use
    an atomic counter (e.g. UPDATE ... RETURNING on a per-user row).
    """
    s = ctx.settings
    if row["everyone"] >= s.daily_questions_global:
        raise QuotaExceeded("The demo's daily question limit has been reached. Try again tomorrow.")
    if row["mine"] >= s.daily_questions_per_user:
        raise QuotaExceeded(
            f"You've used today's {s.daily_questions_per_user} questions. Try again tomorrow."
        )
    return s.daily_questions_per_user - row["mine"]


async def cache_key(
    ctx: AppContext, user_id: uuid.UUID, question: str, document_ids: list[uuid.UUID] | None
) -> str:
    """
    The key covers everything that could change the answer: the normalised question, the
    exact set of documents in scope and when each last changed, the model, the prompt
    version and retrieval settings. Uploading or deleting a document changes the set, so
    stale answers are never served (no explicit invalidation needed).
    """
    async with ctx.pool.connection() as conn:
        cur = await conn.execute(
            """SELECT id, updated_at FROM documents
                WHERE user_id = %s AND status = 'ready' AND (%s::uuid[] IS NULL OR id = ANY(%s::uuid[]))
                ORDER BY id""",
            (user_id, document_ids, document_ids),
        )
        docs = [(str(r["id"]), r["updated_at"].isoformat()) for r in await cur.fetchall()]
    s = ctx.settings
    material = json.dumps(
        {
            "q": " ".join(question.lower().split()),
            "docs": docs,
            "model": ctx.chat.name,
            "prompt": PROMPT_VERSION,
            "retrieval": [s.retrieval_mode, s.retrieval_top_k, s.retrieval_candidates, ctx.embedder.model],
            "user": str(user_id),
        },
        sort_keys=True,
    )
    return hashlib.sha256(material.encode()).hexdigest()


async def answer_stream(
    ctx: AppContext, user_id: uuid.UUID, question: str, document_ids: list[uuid.UUID] | None
) -> AsyncIterator[dict[str, Any]]:
    s = ctx.settings
    started = time.perf_counter()
    log: dict[str, Any] = {"user_id": user_id, "question": question, "model": ctx.chat.name}

    def elapsed_ms() -> int:
        return int((time.perf_counter() - started) * 1000)

    try:
        key = await cache_key(ctx, user_id, question, document_ids)

        async def lookup() -> dict | None:
            async with ctx.pool.connection() as conn:
                cur = await conn.execute(
                    """SELECT answer, sources FROM answer_cache
                        WHERE key = %s AND created_at > now() - make_interval(hours => %s)""",
                    (key, s.answer_cache_ttl_hours),
                )
                return await cur.fetchone()

        # Fetch the quota counts at the same time as the cache lookup (saves a round trip);
        # they are only enforced on a cache miss, so cached answers stay free.
        cached, usage = await asyncio.gather(lookup(), quota_usage(ctx, user_id))
        if cached:
            log.update(cache_hit=True, answer=cached["answer"], num_sources=len(cached["sources"]))
            cleaned, cited, _ = parse_citations(cached["answer"], len(cached["sources"]))
            refused = is_refusal(cleaned)
            log.update(grounded=refused or bool(cited), refused=refused, total_ms=elapsed_ms())
            yield {"type": "sources", "sources": cached["sources"]}
            yield {"type": "token", "text": cached["answer"]}
            yield {
                "type": "done",
                "answer": cleaned,
                "citations": cited,
                "grounded": log["grounded"],
                "refused": refused,
                "cached": True,
                "metrics": {
                    "total_ms": log["total_ms"],
                    "cost_usd": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                },
            }
            return

        remaining = enforce_quota(ctx, usage)

        result = await retrieve(
            ctx.pool, ctx.embedder, s, user_id=user_id, question=question, document_ids=document_ids
        )
        log["retrieval_ms"] = elapsed_ms()
        sources = [source_payload(i, c) for i, c in enumerate(result.chunks, start=1)]
        log["num_sources"] = len(sources)
        yield {
            "type": "sources",
            "sources": sources,
            "retrieval": {k: round(v, 1) for k, v in result.timings_ms.items()},
        }

        if not result.chunks:
            # Nothing to ground an answer in: refuse without paying for a model call.
            answer, usage = REFUSAL, Usage(0, 0)
            yield {"type": "token", "text": answer}
        else:
            parts: list[str] = []
            usage = Usage(0, 0, estimated=True)
            async for event in ctx.chat.stream(
                build_messages(question, result.chunks),
                temperature=s.llm_temperature,
                max_tokens=s.llm_max_output_tokens,
            ):
                if isinstance(event, TextDelta):
                    if not parts:
                        log["first_token_ms"] = elapsed_ms()
                    parts.append(event.text)
                    yield {"type": "token", "text": event.text}
                elif isinstance(event, StreamDone):
                    usage = event.usage
            answer = "".join(parts).strip() or REFUSAL

        cleaned, cited, invalid = parse_citations(answer, len(sources))
        refused = is_refusal(cleaned)
        # Grounded = a refusal, or an answer that cites at least one real source and no fake ones.
        grounded = refused or (bool(cited) and invalid == 0)
        cost = cost_usd(s, usage.prompt_tokens, usage.completion_tokens)
        log.update(
            answer=cleaned,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            cost_usd=cost,
            grounded=grounded,
            refused=refused,
            total_ms=elapsed_ms(),
        )
        async with ctx.pool.connection() as conn:
            await conn.execute(
                """INSERT INTO answer_cache (key, user_id, answer, sources) VALUES (%s, %s, %s, %s)
                   ON CONFLICT (key) DO UPDATE SET answer = EXCLUDED.answer, sources = EXCLUDED.sources,
                                                   created_at = now()""",
                (key, user_id, cleaned, json.dumps(sources, default=str)),
            )
        yield {
            "type": "done",
            "answer": cleaned,
            "citations": cited,
            "invalid_citations": invalid,
            "grounded": grounded,
            "refused": refused,
            "cached": False,
            "remaining_today": remaining - 1,
            "metrics": {
                "retrieval_ms": log.get("retrieval_ms"),
                "first_token_ms": log.get("first_token_ms"),
                "total_ms": log["total_ms"],
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "tokens_estimated": usage.estimated,
                "cost_usd": round(cost, 6),
            },
        }
    except QuotaExceeded as err:
        log["error"] = "quota"
        yield {"type": "error", "code": "quota", "message": str(err)}
    except LLMError as err:
        log["error"] = str(err)[:500]
        yield {
            "type": "error",
            "code": "llm",
            "message": "The language model is unavailable right now. Please try again.",
        }
    finally:
        log.setdefault("total_ms", elapsed_ms())
        # Shielded: if the client disconnected, this generator is being cancelled, but we
        # still want the log row (it feeds quotas and the stats page).
        await asyncio.shield(_write_log(ctx, log))


async def _write_log(ctx: AppContext, log: dict[str, Any]) -> None:
    if log.get("error") == "quota":
        return  # rejected before doing any work; don't count it
    cols = [
        "user_id", "question", "answer", "model", "cache_hit", "retrieval_ms", "first_token_ms", "total_ms",
        "prompt_tokens", "completion_tokens", "cost_usd", "num_sources", "grounded", "refused", "error",
    ]  # fmt: skip
    values = [log.get(c) for c in cols]
    values[cols.index("cache_hit")] = bool(log.get("cache_hit"))
    for c in ("prompt_tokens", "completion_tokens", "num_sources", "cost_usd"):
        values[cols.index(c)] = log.get(c) or 0
    try:
        async with ctx.pool.connection() as conn:
            await conn.execute(
                f"INSERT INTO query_logs ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})", values
            )
    except Exception:  # noqa: BLE001 - logging must never break a response
        import logging

        logging.getLogger("lumen").exception("failed to write query log")
