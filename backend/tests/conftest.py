import asyncio
import os
import uuid

import httpx
import psycopg
import pytest

from app.config import Settings
from app.main import create_app

TEST_DB = os.environ.get("TEST_DATABASE_URL", "postgresql://lumen:lumen@localhost:5433/lumen_test")


def make_settings(**overrides) -> Settings:
    values = {
        "DATABASE_URL": TEST_DB,
        "JWT_SECRET": "test-secret-test-secret-test-secret",
        "LLM_PROVIDER": "fake",
        "EMBEDDING_PROVIDER": "fake",
        "EMBEDDING_DIM": 768,
        "DAILY_QUESTIONS_PER_USER": 50,
        **overrides,
    }
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


@pytest.fixture(scope="session")
async def app():
    application = create_app(make_settings())
    async with application.router.lifespan_context(application):
        with psycopg.connect(TEST_DB) as conn:
            conn.execute(
                "TRUNCATE users, documents, chunks, embedding_cache, answer_cache, query_logs CASCADE"
            )
        yield application


@pytest.fixture
async def client(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def new_user(app) -> httpx.AsyncClient:
    """A separate client (cookie jar) signed in as a fresh user."""
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    r = await c.post(
        "/api/auth/register",
        json={"email": f"u{uuid.uuid4().hex[:10]}@example.test", "password": "password123", "name": "Tester"},
    )
    assert r.status_code == 201, r.text
    return c


async def upload(c: httpx.AsyncClient, name: str, content: bytes | str) -> dict:
    data = content.encode() if isinstance(content, str) else content
    r = await c.post("/api/documents", files={"file": (name, data)})
    assert r.status_code in (200, 202), r.text
    doc = r.json()["document"]
    for _ in range(200):
        r = await c.get(f"/api/documents/{doc['id']}")
        doc = r.json()["document"]
        if doc["status"] != "processing":
            return doc
        await asyncio.sleep(0.02)
    raise AssertionError("document never finished processing")


async def ask(c: httpx.AsyncClient, question: str, **body) -> dict[str, list[dict]]:
    """POST /api/ask and collect the server-sent events by type."""
    import json

    events: dict[str, list[dict]] = {}
    async with c.stream("POST", "/api/ask", json={"question": question, **body}) as r:
        assert r.status_code == 200
        async for line in r.aiter_lines():
            if line.startswith("data: "):
                e = json.loads(line[6:])
                events.setdefault(e["type"], []).append(e)
    return events
