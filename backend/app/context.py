import asyncio
from dataclasses import dataclass, field

from psycopg_pool import AsyncConnectionPool

from .config import Settings
from .llm.base import ChatModel, Embedder


@dataclass
class AppContext:
    settings: Settings
    pool: AsyncConnectionPool
    chat: ChatModel
    embedder: Embedder
    # Strong references to background ingestion tasks (asyncio only keeps weak ones).
    tasks: set[asyncio.Task] = field(default_factory=set)
