"""
Hybrid retrieval: keyword search + vector search, merged with Reciprocal Rank Fusion.

- Vector search (pgvector, HNSW index, cosine distance) finds passages that MEAN the same
  thing even with different words ("time off for a new baby" ~ "parental leave").
- Keyword search (Postgres full-text, ts_rank_cd) catches exact terms that embeddings
  blur: product codes, names, numbers, rare jargon.
- RRF merges the two ranked lists using only ranks: score = sum(1 / (k + rank)). Raw
  scores from the two systems are on different scales and can't be added directly;
  ranks can. k=60 is the value from the original RRF paper and damps the effect of top ranks.
"""

import asyncio
import hashlib
import re
import time
import uuid
from dataclasses import dataclass, field

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from ..config import Settings
from ..llm.base import Embedder

RRF_K = 60
WORD = re.compile(r"[A-Za-z0-9]+")


@dataclass
class Retrieved:
    chunk_id: int
    document_id: uuid.UUID
    document_title: str
    ordinal: int
    page: int | None
    heading: str | None
    content: str
    suspicious: bool
    score: float = 0.0
    vector_rank: int | None = None
    keyword_rank: int | None = None


@dataclass
class RetrievalResult:
    chunks: list[Retrieved]
    timings_ms: dict[str, float] = field(default_factory=dict)


_SELECT = """c.id AS chunk_id, c.document_id, d.title AS document_title, c.ordinal, c.page,
             c.heading, c.content, c.suspicious"""


def _scope(document_ids: list[uuid.UUID] | None) -> tuple[str, list]:
    if document_ids:
        return " AND c.document_id = ANY(%s)", [document_ids]
    return "", []


def _embedding_key(embedder: Embedder, text: str) -> str:
    return hashlib.sha256(f"{embedder.model}|{embedder.dim}|query|{text}".encode()).hexdigest()


async def _cached_embedding(pool: AsyncConnectionPool, key: str) -> list[float] | None:
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT embedding FROM embedding_cache WHERE key = %s", (key,))
        row = await cur.fetchone()
    if not row:
        return None
    vec = row["embedding"]
    return vec.tolist() if hasattr(vec, "tolist") else vec.to_list()


async def _store_embedding(pool: AsyncConnectionPool, key: str, vec: list[float]) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO embedding_cache (key, embedding) VALUES (%s, %s) ON CONFLICT DO NOTHING", (key, vec)
        )


async def embed_query(pool: AsyncConnectionPool, embedder: Embedder, text: str) -> list[float]:
    """Query embeddings are cached: the same question asked again skips an API call."""
    key = _embedding_key(embedder, text)
    if (vec := await _cached_embedding(pool, key)) is not None:
        return vec
    [vec] = await embedder.embed([text], "query")
    await _store_embedding(pool, key, vec)
    return vec


async def vector_search(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    qvec: list[float],
    document_ids: list[uuid.UUID] | None,
    limit: int,
) -> list[Retrieved]:
    scope_sql, scope_args = _scope(document_ids)
    # HNSW returns its nearest candidates first and THEN the WHERE filter (this user's
    # documents) is applied, so a small user in a big table could get too few results.
    # Iterative scans (pgvector >= 0.8) keep searching until `limit` rows pass the filter.
    #
    # The settings must be SET LOCAL inside a transaction (so they can't leak to other users
    # of a pooled connection). Pipeline mode queues BEGIN, the settings, the query and COMMIT
    # and sends them together: 2 network round trips instead of 6. If the query fails the
    # rest of the pipeline is skipped and the pool rolls the connection back.
    async with conn.pipeline() as pipeline:
        await conn.execute("BEGIN")
        await conn.execute("SET LOCAL hnsw.ef_search = 100")
        await conn.execute("SET LOCAL hnsw.iterative_scan = 'relaxed_order'")
        cur = await conn.execute(
            f"""SELECT {_SELECT}, c.embedding <=> %s::vector AS distance
                  FROM chunks c JOIN documents d ON d.id = c.document_id
                 WHERE c.user_id = %s AND d.status = 'ready'{scope_sql}
                 ORDER BY c.embedding <=> %s::vector
                 LIMIT %s""",
            [qvec, user_id, *scope_args, qvec, limit],
        )
        await conn.execute("COMMIT")
        await pipeline.sync()
        rows = await cur.fetchall()
    return [Retrieved(**{k: v for k, v in r.items() if k != "distance"}) for r in rows]


def to_or_tsquery(question: str) -> str | None:
    """'What is the leave policy?' -> 'what | is | the | leave | policy' (stop words are dropped by Postgres).

    websearch_to_tsquery would AND every word, so one missing word means no match.
    OR + ts_rank_cd ranks passages by how many terms they contain and how close together.
    """
    words = [w.lower() for w in WORD.findall(question)][:32]
    return " | ".join(dict.fromkeys(words)) or None


async def keyword_search(
    conn: AsyncConnection, user_id: uuid.UUID, question: str, document_ids: list[uuid.UUID] | None, limit: int
) -> list[Retrieved]:
    tsq = to_or_tsquery(question)
    if not tsq:
        return []
    scope_sql, scope_args = _scope(document_ids)
    cur = await conn.execute(
        f"""SELECT {_SELECT}, ts_rank_cd(c.tsv, q) AS rank
              FROM chunks c JOIN documents d ON d.id = c.document_id,
                   to_tsquery('english', %s) q
             WHERE c.tsv @@ q AND c.user_id = %s AND d.status = 'ready'{scope_sql}
             ORDER BY rank DESC, c.id
             LIMIT %s""",
        [tsq, user_id, *scope_args, limit],
    )
    rows = await cur.fetchall()
    return [Retrieved(**{k: v for k, v in r.items() if k != "rank"}) for r in rows]


def reciprocal_rank_fusion(
    vector: list[Retrieved], keyword: list[Retrieved], top_k: int, k: int = RRF_K
) -> list[Retrieved]:
    merged: dict[int, Retrieved] = {}
    for rank, item in enumerate(vector, start=1):
        entry = merged.setdefault(item.chunk_id, item)
        entry.vector_rank = rank
        entry.score += 1 / (k + rank)
    for rank, item in enumerate(keyword, start=1):
        entry = merged.setdefault(item.chunk_id, item)
        entry.keyword_rank = rank
        entry.score += 1 / (k + rank)
    return sorted(merged.values(), key=lambda r: (-r.score, r.chunk_id))[:top_k]


async def retrieve(
    pool: AsyncConnectionPool,
    embedder: Embedder,
    settings: Settings,
    *,
    user_id: uuid.UUID,
    question: str,
    document_ids: list[uuid.UUID] | None = None,
    mode: str | None = None,
    top_k: int | None = None,
) -> RetrievalResult:
    mode = mode or settings.retrieval_mode
    top_k = top_k or settings.retrieval_top_k
    n = settings.retrieval_candidates
    timings: dict[str, float] = {}

    async def run_vector() -> list[Retrieved]:
        t = time.perf_counter()
        key = _embedding_key(embedder, question)
        qvec = await _cached_embedding(pool, key)
        store = None
        if qvec is None:
            [qvec] = await embedder.embed([question], "query")
            store = _store_embedding(pool, key, qvec)
        timings["embed_ms"] = (time.perf_counter() - t) * 1000
        t = time.perf_counter()

        async def search() -> list[Retrieved]:
            async with pool.connection() as conn:
                return await vector_search(conn, user_id, qvec, document_ids, n)

        # Saving the new embedding doesn't need to finish before the search starts.
        if store is not None:
            found, _ = await asyncio.gather(search(), store)
        else:
            found = await search()
        timings["vector_ms"] = (time.perf_counter() - t) * 1000
        return found

    async def run_keyword() -> list[Retrieved]:
        t = time.perf_counter()
        async with pool.connection() as conn:
            found = await keyword_search(conn, user_id, question, document_ids, n)
        timings["keyword_ms"] = (time.perf_counter() - t) * 1000
        return found

    async def nothing() -> list[Retrieved]:
        return []

    # The two searches are independent, so they run at the same time on separate connections.
    vector, keyword = await asyncio.gather(
        run_vector() if mode in ("hybrid", "vector") else nothing(),
        run_keyword() if mode in ("hybrid", "keyword") else nothing(),
    )

    if mode == "vector":
        chunks = vector[:top_k]
        for i, c in enumerate(chunks, 1):
            c.vector_rank = i
    elif mode == "keyword":
        chunks = keyword[:top_k]
        for i, c in enumerate(chunks, 1):
            c.keyword_rank = i
    else:
        chunks = reciprocal_rank_fusion(vector, keyword, top_k)
    return RetrievalResult(chunks, timings)
