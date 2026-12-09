from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass
class Usage:
    prompt_tokens: int
    completion_tokens: int
    # True when the provider didn't report usage and we estimated from text length.
    estimated: bool = False


@dataclass
class TextDelta:
    text: str


@dataclass
class StreamDone:
    usage: Usage


StreamEvent = TextDelta | StreamDone
Message = dict[str, str]  # {"role": "system" | "user" | "assistant", "content": "..."}
EmbedKind = Literal["document", "query"]


class ChatModel(Protocol):
    name: str

    def stream(
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> AsyncIterator[StreamEvent]:
        """Yield TextDelta events, then exactly one StreamDone."""
        ...

    async def complete(
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> tuple[str, Usage]: ...


class Embedder(Protocol):
    model: str
    dim: int

    async def embed(self, texts: list[str], kind: EmbedKind) -> list[list[float]]: ...


class LLMError(Exception):
    """The provider failed after retries, or returned something unusable."""


def estimate_tokens(text: str) -> int:
    # ~4 characters per token for English text. Only used when the provider omits usage.
    return max(1, len(text) // 4)
