import asyncio
import logging
import uuid

from psycopg_pool import AsyncConnectionPool

from ..config import Settings
from ..llm.base import Embedder
from ..rag.guard import looks_like_injection
from .chunker import chunk_sections
from .parsers import Section

log = logging.getLogger("lumen.ingest")

# Bound concurrent ingestion jobs: each one holds a parsed document in memory and calls
# the embedding API, which is rate limited.
_slots = asyncio.Semaphore(2)


async def ingest(
    pool: AsyncConnectionPool,
    embedder: Embedder,
    settings: Settings,
    *,
    document_id: uuid.UUID,
    user_id: uuid.UUID,
    sections: list[Section],
    markdown: bool,
) -> None:
    """Chunk, embed and store a document. Sets status to ready or failed; never raises."""
    async with _slots:
        try:
            chunks = chunk_sections(
                sections,
                markdown=markdown,
                target_tokens=settings.chunk_target_tokens,
                overlap_tokens=settings.chunk_overlap_tokens,
            )
            if not chunks:
                raise ValueError("No text found in this document")
            # Embed heading + content: the heading often carries the topic the text omits.
            texts = [f"{c.heading}\n\n{c.content}" if c.heading else c.content for c in chunks]
            vectors = await embedder.embed(texts, "document")
            num_pages = max((s.page or 0) for s in sections) or None

            async with pool.connection() as conn, conn.transaction():
                async with conn.cursor() as cur:
                    await cur.executemany(
                        """INSERT INTO chunks (document_id, user_id, ordinal, page, heading, content,
                                               token_count, suspicious, embedding)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                        [
                            (
                                document_id,
                                user_id,
                                i,
                                c.page,
                                c.heading,
                                c.content,
                                c.token_count,
                                looks_like_injection(c.content),
                                vec,
                            )
                            for i, (c, vec) in enumerate(zip(chunks, vectors, strict=True))
                        ],
                    )
                await conn.execute(
                    """UPDATE documents SET status = 'ready', num_chunks = %s, num_pages = %s,
                              updated_at = now() WHERE id = %s""",
                    (len(chunks), num_pages, document_id),
                )
            log.info("ingested document %s: %d chunks", document_id, len(chunks))
        except Exception as err:  # noqa: BLE001 - recorded on the document for the user to see
            log.exception("ingest failed for %s", document_id)
            message = str(err) if isinstance(err, ValueError) else "Processing failed. Please try again."
            async with pool.connection() as conn:
                await conn.execute(
                    "UPDATE documents SET status = 'failed', error = %s, updated_at = now() WHERE id = %s",
                    (message[:500], document_id),
                )
