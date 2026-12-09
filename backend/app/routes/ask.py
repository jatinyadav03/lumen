import json
import uuid

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..auth import UserDep
from ..deps import CtxDep
from ..rag.answer import answer_stream

router = APIRouter(prefix="/api", tags=["ask"])


class Question(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    # Restrict to these documents; omit to search all of the user's documents.
    document_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)


@router.post("/ask")
async def ask(body: Question, user: UserDep, ctx: CtxDep) -> StreamingResponse:
    async def events():
        async for event in answer_stream(ctx, user.id, body.question, body.document_ids or None):
            yield f"event: {event['type']}\ndata: {json.dumps(event, default=str)}\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        # Disable proxy buffering so tokens reach the browser as they are generated.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
