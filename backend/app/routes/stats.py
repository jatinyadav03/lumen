from fastapi import APIRouter

from ..auth import UserDep
from ..deps import CtxDep

router = APIRouter(prefix="/api", tags=["stats"])


@router.get("/stats")
async def stats(user: UserDep, ctx: CtxDep) -> dict:
    """Usage, latency, cost and quality signals for the current user."""
    async with ctx.pool.connection() as conn:
        cur = await conn.execute(
            """SELECT count(*)                                                    AS questions,
                      count(*) FILTER (WHERE cache_hit)                           AS cache_hits,
                      count(*) FILTER (WHERE error IS NOT NULL)                   AS errors,
                      count(*) FILTER (WHERE refused)                             AS refusals,
                      count(*) FILTER (WHERE grounded IS FALSE)                   AS ungrounded,
                      coalesce(sum(cost_usd), 0)::float                           AS cost_usd,
                      coalesce(sum(prompt_tokens), 0)                             AS prompt_tokens,
                      coalesce(sum(completion_tokens), 0)                         AS completion_tokens,
                      percentile_cont(0.5)  WITHIN GROUP (ORDER BY total_ms)
                        FILTER (WHERE NOT cache_hit AND error IS NULL)            AS p50_total_ms,
                      percentile_cont(0.95) WITHIN GROUP (ORDER BY total_ms)
                        FILTER (WHERE NOT cache_hit AND error IS NULL)            AS p95_total_ms,
                      percentile_cont(0.5)  WITHIN GROUP (ORDER BY first_token_ms) AS p50_first_token_ms,
                      percentile_cont(0.5)  WITHIN GROUP (ORDER BY retrieval_ms)   AS p50_retrieval_ms,
                      count(*) FILTER (WHERE created_at > now() - interval '1 day'
                                         AND NOT cache_hit AND error IS NULL)     AS today
                 FROM query_logs WHERE user_id = %s""",
            (user.id,),
        )
        summary = await cur.fetchone()
        cur = await conn.execute(
            """SELECT question, cache_hit, total_ms, first_token_ms, prompt_tokens, completion_tokens,
                      cost_usd::float, grounded, refused, error, created_at
                 FROM query_logs WHERE user_id = %s ORDER BY created_at DESC LIMIT 20""",
            (user.id,),
        )
        recent = await cur.fetchall()
    assert summary is not None
    summary["daily_limit"] = ctx.settings.daily_questions_per_user
    summary["model"] = ctx.chat.name
    summary["embedding_model"] = ctx.embedder.model
    return {"summary": summary, "recent": recent}
