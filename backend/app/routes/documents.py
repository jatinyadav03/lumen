import asyncio
import hashlib
import uuid

from fastapi import APIRouter, HTTPException, Response, UploadFile

from ..auth import UserDep
from ..deps import CtxDep
from ..ingest.parsers import UnsupportedDocument, detect_type, extract
from ..ingest.pipeline import ingest

router = APIRouter(prefix="/api/documents", tags=["documents"])

DOC_COLUMNS = """id, title, filename, mime_type, size_bytes, status, error, num_pages, num_chunks,
                 created_at, updated_at"""


def _title_from(filename: str) -> str:
    stem = filename.rsplit(".", 1)[0]
    return stem.replace("_", " ").replace("-", " ").strip()[:200] or "Untitled"


@router.get("")
async def list_documents(user: UserDep, ctx: CtxDep) -> dict:
    async with ctx.pool.connection() as conn:
        cur = await conn.execute(
            f"SELECT {DOC_COLUMNS} FROM documents WHERE user_id = %s ORDER BY created_at DESC", (user.id,)
        )
        return {"documents": await cur.fetchall()}


@router.post("", status_code=202)
async def upload(file: UploadFile, user: UserDep, ctx: CtxDep, response: Response) -> dict:
    s = ctx.settings
    limit = s.max_upload_mb * 1024 * 1024
    # Read at most limit+1 bytes: never buffer an arbitrarily large upload in memory.
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"Files must be under {s.max_upload_mb} MB")
    if not data:
        raise HTTPException(400, "The file is empty")
    filename = (file.filename or "document.txt").replace("/", "_")[-200:]
    try:
        mime = detect_type(filename, data)
        # Parse now (fast, local) so format errors are reported immediately; the slow
        # part (embedding API calls) runs in the background.
        sections = await asyncio.to_thread(extract, mime, data)
    except UnsupportedDocument as err:
        raise HTTPException(415, str(err)) from err

    content_hash = hashlib.sha256(data).hexdigest()
    async with ctx.pool.connection() as conn:
        cur = await conn.execute(
            f"SELECT {DOC_COLUMNS} FROM documents WHERE user_id = %s AND content_hash = %s",
            (user.id, content_hash),
        )
        existing = await cur.fetchone()
        if existing:
            response.status_code = 200
            return {"document": existing, "duplicate": True}
        cur = await conn.execute("SELECT count(*) AS n FROM documents WHERE user_id = %s", (user.id,))
        row = await cur.fetchone()
        if row and row["n"] >= s.max_documents_per_user:
            raise HTTPException(
                409, f"You can have up to {s.max_documents_per_user} documents. Delete one first."
            )
        cur = await conn.execute(
            f"""INSERT INTO documents (user_id, title, filename, mime_type, size_bytes, content_hash)
                VALUES (%s, %s, %s, %s, %s, %s) RETURNING {DOC_COLUMNS}""",
            (user.id, _title_from(filename), filename, mime, len(data), content_hash),
        )
        doc = await cur.fetchone()
    assert doc is not None

    task = asyncio.create_task(
        ingest(
            ctx.pool,
            ctx.embedder,
            s,
            document_id=doc["id"],
            user_id=user.id,
            sections=sections,
            markdown=mime == "text/markdown",
        )
    )
    ctx.tasks.add(task)
    task.add_done_callback(ctx.tasks.discard)
    return {"document": doc, "duplicate": False}


@router.get("/{document_id}")
async def get_document(document_id: uuid.UUID, user: UserDep, ctx: CtxDep) -> dict:
    async with ctx.pool.connection() as conn:
        cur = await conn.execute(
            f"SELECT {DOC_COLUMNS} FROM documents WHERE id = %s AND user_id = %s", (document_id, user.id)
        )
        doc = await cur.fetchone()
    if not doc:
        raise HTTPException(404, "Document not found")
    return {"document": doc}


@router.get("/{document_id}/chunks")
async def get_chunks(
    document_id: uuid.UUID, user: UserDep, ctx: CtxDep, limit: int = 50, offset: int = 0
) -> dict:
    """Inspect how a document was split. Useful for debugging retrieval."""
    limit = max(1, min(limit, 200))
    async with ctx.pool.connection() as conn:
        cur = await conn.execute(
            """SELECT ordinal, page, heading, content, token_count, suspicious FROM chunks
                WHERE document_id = %s AND user_id = %s ORDER BY ordinal LIMIT %s OFFSET %s""",
            (document_id, user.id, limit, max(0, offset)),
        )
        return {"chunks": await cur.fetchall()}


@router.delete("/{document_id}", status_code=204)
async def delete_document(document_id: uuid.UUID, user: UserDep, ctx: CtxDep) -> None:
    async with ctx.pool.connection() as conn:
        cur = await conn.execute(
            "DELETE FROM documents WHERE id = %s AND user_id = %s", (document_id, user.id)
        )
        if cur.rowcount == 0:
            raise HTTPException(404, "Document not found")
