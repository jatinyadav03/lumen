"""
Minimal client for OpenAI-compatible APIs (Gemini's compatibility endpoint, OpenAI,
Groq, Together, Ollama, ...). Written against plain HTTP so the app doesn't depend on any
vendor SDK and switching provider is a config change.
"""

import asyncio
import json
import random
from collections.abc import AsyncIterator

import httpx
import numpy as np

from .base import EmbedKind, LLMError, Message, StreamDone, StreamEvent, TextDelta, Usage, estimate_tokens

RETRYABLE_STATUS = {408, 409, 429, 500, 502, 503, 504}
MAX_ATTEMPTS = 5


def _backoff_seconds(attempt: int, retry_after: str | None) -> float:
    if retry_after:
        try:
            return min(30.0, float(retry_after))
        except ValueError:
            pass
    # Exponential backoff with full jitter: spreads retries from many clients apart.
    return random.uniform(0, min(20.0, 0.5 * 2**attempt))


class OpenAICompatClient:
    def __init__(self, base_url: str, api_key: str, timeout_s: float) -> None:
        if not api_key:
            raise LLMError("LLM_API_KEY is not set")
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=httpx.Timeout(timeout_s, connect=10.0),
        )

    async def post_json(self, path: str, body: dict) -> dict:
        for attempt in range(MAX_ATTEMPTS):
            try:
                resp = await self._http.post(path, json=body)
            except httpx.TransportError as err:
                if attempt == MAX_ATTEMPTS - 1:
                    raise LLMError(f"network error: {err}") from err
                await asyncio.sleep(_backoff_seconds(attempt, None))
                continue
            if resp.status_code in RETRYABLE_STATUS and attempt < MAX_ATTEMPTS - 1:
                await asyncio.sleep(_backoff_seconds(attempt, resp.headers.get("retry-after")))
                continue
            if resp.status_code >= 400:
                raise LLMError(f"provider returned {resp.status_code}: {resp.text[:300]}")
            return resp.json()
        raise LLMError("unreachable")

    async def stream_sse(self, path: str, body: dict) -> AsyncIterator[dict]:
        """POST and yield each `data:` JSON object of a server-sent-events response."""
        for attempt in range(MAX_ATTEMPTS):
            try:
                async with self._http.stream("POST", path, json=body) as resp:
                    if resp.status_code in RETRYABLE_STATUS and attempt < MAX_ATTEMPTS - 1:
                        await resp.aread()
                        await asyncio.sleep(_backoff_seconds(attempt, resp.headers.get("retry-after")))
                        continue
                    if resp.status_code >= 400:
                        text = (await resp.aread()).decode(errors="replace")
                        raise LLMError(f"provider returned {resp.status_code}: {text[:300]}")
                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            return
                        yield json.loads(data)
                    return
            except httpx.TransportError as err:
                # Only safe to retry before anything was yielded; after that the caller
                # has already shown partial output, so surface the error instead.
                if attempt == MAX_ATTEMPTS - 1:
                    raise LLMError(f"network error: {err}") from err
                await asyncio.sleep(_backoff_seconds(attempt, None))

    async def aclose(self) -> None:
        await self._http.aclose()


class OpenAICompatChat:
    def __init__(self, client: OpenAICompatClient, model: str) -> None:
        self._client = client
        self.name = model

    async def stream(
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> AsyncIterator[StreamEvent]:
        body = {
            "model": self.name,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        text_parts: list[str] = []
        usage: Usage | None = None
        async for chunk in self._client.stream_sse("chat/completions", body):
            for choice in chunk.get("choices") or []:
                delta = (choice.get("delta") or {}).get("content")
                if delta:
                    text_parts.append(delta)
                    yield TextDelta(delta)
            if chunk.get("usage"):
                u = chunk["usage"]
                usage = Usage(int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0))
        if usage is None:
            prompt = "".join(m["content"] for m in messages)
            usage = Usage(estimate_tokens(prompt), estimate_tokens("".join(text_parts)), estimated=True)
        yield StreamDone(usage)

    async def complete(
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> tuple[str, Usage]:
        data = await self._client.post_json(
            "chat/completions",
            {"model": self.name, "messages": messages, "temperature": temperature, "max_tokens": max_tokens},
        )
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError) as err:
            raise LLMError(f"unexpected response shape: {str(data)[:300]}") from err
        u = data.get("usage") or {}
        usage = Usage(int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0), estimated=not u)
        return text, usage


class OpenAICompatEmbedder:
    def __init__(self, client: OpenAICompatClient, model: str, dim: int, batch_size: int) -> None:
        self._client = client
        self.model = model
        self.dim = dim
        self._batch = batch_size

    async def embed(self, texts: list[str], kind: EmbedKind) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self._batch):
            batch = texts[i : i + self._batch]
            data = await self._client.post_json(
                "embeddings", {"model": self.model, "input": batch, "dimensions": self.dim}
            )
            # Some servers (Gemini) omit fields whose value is the default, so the first
            # item may have no "index". Fall back to position in the list.
            rows = [r for _, r in sorted(enumerate(data["data"]), key=lambda p: p[1].get("index", p[0]))]
            if len(rows) != len(batch):
                raise LLMError(f"expected {len(batch)} embeddings, got {len(rows)}")
            out.extend(_fit_dimension(r["embedding"], self.dim) for r in rows)
        return out


def _fit_dimension(vec: list[float], dim: int) -> list[float]:
    """
    Some providers ignore the `dimensions` parameter. Models trained with Matryoshka
    representation learning (like gemini-embedding-001) keep most of their quality when
    truncated to a prefix, as long as the result is re-normalised to unit length.
    """
    arr = np.asarray(vec, dtype=np.float32)
    if arr.shape[0] < dim:
        raise LLMError(f"embedding has {arr.shape[0]} dimensions, need {dim}")
    arr = arr[:dim]
    norm = float(np.linalg.norm(arr))
    return (arr / norm).tolist() if norm > 0 else arr.tolist()
