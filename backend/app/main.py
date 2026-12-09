import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import Settings, get_settings
from .context import AppContext
from .db import create_pool, migrate
from .llm.factory import build_models
from .routes import ask, auth, documents, stats

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("lumen")

FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        applied = await migrate(settings.database_url, settings.embedding_dim)
        for name in applied:
            log.info("applied migration %s", name)
        pool = create_pool(settings.database_url)
        await pool.open()
        chat, embedder, client = build_models(settings)
        ctx = AppContext(settings=settings, pool=pool, chat=chat, embedder=embedder)
        app.state.ctx = ctx
        # Ingestion runs in-process; documents that were mid-ingest when the process
        # stopped can't be resumed (the upload isn't stored), so mark them failed.
        async with pool.connection() as conn:
            await conn.execute(
                """UPDATE documents SET status = 'failed', error = 'Processing was interrupted. Please upload again.'
                    WHERE status = 'processing' AND updated_at < now() - interval '10 minutes'"""
            )
        yield
        for task in list(ctx.tasks):
            task.cancel()
        if client:
            await client.aclose()
        await pool.close()

    app = FastAPI(title="Lumen", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        try:
            async with app.state.ctx.pool.connection() as conn:
                await conn.execute("SELECT 1")
            return JSONResponse({"ok": True})
        except Exception:  # noqa: BLE001
            return JSONResponse({"ok": False}, status_code=503)

    app.include_router(auth.router)
    app.include_router(documents.router)
    app.include_router(ask.router)
    app.include_router(stats.router)

    # Serve the built frontend from the same origin (no CORS; cookie is first-party).
    if FRONTEND_DIST.exists():
        app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str):
            if path.startswith("api/"):
                return JSONResponse({"detail": "Not found"}, status_code=404)
            file = FRONTEND_DIST / path
            if path and file.is_file() and FRONTEND_DIST in file.resolve().parents:
                return FileResponse(file)
            return FileResponse(FRONTEND_DIST / "index.html")

    return app
