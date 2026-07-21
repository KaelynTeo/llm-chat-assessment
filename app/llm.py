"""LLM provider abstraction.

Each provider exposes an async `stream_completion(messages)` that yields
response tokens as strings. The route layer talks to the abstract interface;
`get_provider()` picks a concrete implementation from `LLM_PROVIDER`.

Messages use the shared `{"role": ..., "content": ...}` shape — Anthropic
and Ollama both accept it, so no per-provider translation is needed beyond
lifting a system prompt out for Anthropic.
"""
from __future__ import annotations

import json
import os
from typing import AsyncIterator, Protocol

Message = dict[str, str]


class LLMProvider(Protocol):
    def stream_completion(self, messages: list[Message]) -> AsyncIterator[str]: ...


class AnthropicProvider:
    def __init__(self, model: str | None = None, api_key: str | None = None) -> None:
        from anthropic import AsyncAnthropic

        self._model = model or os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6")
        self._client = AsyncAnthropic(api_key=api_key or os.getenv("ANTHROPIC_API_KEY"))

    async def stream_completion(self, messages: list[Message]) -> AsyncIterator[str]:
        system, chat = _split_system(messages)
        kwargs: dict = {
            "model": self._model,
            "messages": chat,
            "max_tokens": 4096,
        }
        if system:
            kwargs["system"] = system

        async with self._client.messages.stream(**kwargs) as stream:
            async for text in stream.text_stream:
                yield text


class OllamaProvider:
    def __init__(self, model: str | None = None, host: str | None = None) -> None:
        self._model = model or os.getenv("OLLAMA_MODEL", "llama3")
        self._host = (host or os.getenv("OLLAMA_HOST", "http://localhost:11434")).rstrip("/")

    async def stream_completion(self, messages: list[Message]) -> AsyncIterator[str]:
        import httpx

        payload = {
            "model": self._model,
            "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
            "stream": True,
        }

        async with httpx.AsyncClient(timeout=None) as client:
            async with client.stream("POST", f"{self._host}/api/chat", json=payload) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    chunk = json.loads(line)
                    token = chunk.get("message", {}).get("content", "")
                    if token:
                        yield token
                    if chunk.get("done"):
                        return


class FakeLLM:
    """Deterministic provider for tests. Yields a fixed token sequence and
    records each call's input messages for later assertion."""

    DEFAULT_TOKENS: tuple[str, ...] = ("Hello", ", ", "world", "!")

    def __init__(self, tokens: list[str] | tuple[str, ...] | None = None) -> None:
        self._tokens = tuple(tokens) if tokens is not None else self.DEFAULT_TOKENS
        self.calls: list[list[Message]] = []

    async def stream_completion(self, messages: list[Message]) -> AsyncIterator[str]:
        self.calls.append([dict(m) for m in messages])
        for token in self._tokens:
            yield token


def _split_system(messages: list[Message]) -> tuple[str | None, list[Message]]:
    system_parts = [m["content"] for m in messages if m["role"] == "system"]
    chat = [m for m in messages if m["role"] != "system"]
    system = "\n\n".join(system_parts) if system_parts else None
    return system, chat


def get_provider() -> LLMProvider:
    name = os.getenv("LLM_PROVIDER", "ollama").lower()
    if name == "ollama":
        return OllamaProvider()
    if name == "anthropic":
        return AnthropicProvider()
    raise ValueError(
        f"Unknown LLM_PROVIDER: {name!r} (expected 'ollama' or 'anthropic')"
    )
