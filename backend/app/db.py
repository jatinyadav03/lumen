from collections.abc import AsyncIterator
from pathlib import Path

from pgvector.psycopg import register_vector_async
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
MIGRATION_LOCK_ID = 727_002


async def _configure(conn: AsyncConnection) -> None:
    await register_vector_async(conn)
    conn.row_factory = dict_row  # type: ignore[assignment]


def create_pool(url: str, max_size: int = 10) -> AsyncConnectionPool:
    # Autocommit: a single query costs one network round trip instead of three
    # (BEGIN, query, COMMIT). Code that needs atomicity opens `conn.transaction()`.
    return AsyncConnectionPool(
        url,
        min_size=1,
        max_size=max_size,
        open=False,
        configure=_configure,
        kwargs={"autocommit": True},
    )


async def migrate(url: str, embedding_dim: int) -> list[str]:
    """Apply pending SQL migrations. An advisory lock stops two instances migrating at once."""
    applied_now: list[str] = []
    async with await AsyncConnection.connect(url, autocommit=False) as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK_ID,))
            await conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
            )
            cur = await conn.execute("SELECT name FROM schema_migrations")
            done = {row[0] for row in await cur.fetchall()}
            for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
                if path.name in done:
                    continue
                sql = path.read_text().replace("{EMBEDDING_DIM}", str(int(embedding_dim)))
                await conn.execute(sql)  # type: ignore[arg-type]
                await conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
                applied_now.append(path.name)
    return applied_now


async def connection(pool: AsyncConnectionPool) -> AsyncIterator[AsyncConnection]:
    async with pool.connection() as conn:
        yield conn
