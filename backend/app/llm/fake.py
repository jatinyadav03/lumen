"""
Deterministic stand-ins for tests and offline development. No network, no API key.

- FakeEmbedder: hashed bag-of-words vectors, so texts sharing words are close in cosine
  space. Crude, but it makes vector search behave meaningfully in tests.
- FakeChat: answers by quoting the first sentence of source [1], or refuses when the
  prompt contains no sources.
"""

import asyncio
import hashlib
import re
from collections.abc import AsyncIterator

import numpy as np

from .base import EmbedKind, Message, StreamDone, StreamEvent, TextDelta, Usage, estimate_tokens

WORD = re.compile(r"[a-z0-9]+")
REFUSAL = "I couldn't find this in your documents."


class FakeEmbedder:
    def __init__(self, dim: int) -> None:
        self.model = "fake-embedding"
        self.dim = dim

    async def embed(self, texts: list[str], kind: EmbedKind) -> list[list[float]]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> list[float]:
        vec = np.zeros(self.dim, dtype=np.float32)
        for word in WORD.findall(text.lower()):
            h = int.from_bytes(hashlib.blake2b(word.encode(), digest_size=8).digest(), "little")
            vec[h % self.dim] += 1.0 if (h >> 32) & 1 else -1.0
        norm = float(np.linalg.norm(vec))
        if norm == 0:
            vec[0] = 1.0
            norm = 1.0
        return (vec / norm).tolist()


class FakeChat:
    name = "fake-chat"

    def __init__(self, delay_s: float = 0.0) -> None:
        self.delay_s = delay_s
        self.calls = 0

    def _answer(self, messages: list[Message]) -> str:
        prompt = messages[-1]["content"]
        match = re.search(r'<source id="1"[^\n]*>\n(.+?)\n</source>', prompt, re.S)
        if not match:
            return REFUSAL
        first_sentence = re.split(r"(?<=[.!?])\s", match.group(1).strip())[0]
        return f"{first_sentence} [1]"

    async def stream(
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> AsyncIterator[StreamEvent]:
        self.calls += 1
        answer = self._answer(messages)
        for word in re.findall(r"\S+\s*", answer):
            if self.delay_s:
                await asyncio.sleep(self.delay_s)
            yield TextDelta(word)
        prompt = "".join(m["content"] for m in messages)
        yield StreamDone(Usage(estimate_tokens(prompt), estimate_tokens(answer), estimated=True))

    async def complete(
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> tuple[str, Usage]:
        self.calls += 1
        answer = self._answer(messages)
        prompt = "".join(m["content"] for m in messages)
        return answer, Usage(estimate_tokens(prompt), estimate_tokens(answer), estimated=True)
