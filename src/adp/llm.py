"""LLM providers behind one small protocol.

Agents only call ``complete_json``. Providers are plain HTTPS clients so the
dependency footprint stays small and the request shape is auditable.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from typing import Protocol

import httpx


class LLM(Protocol):
    name: str

    def complete(self, system: str, user: str) -> str: ...


class LLMError(RuntimeError):
    pass


def complete_json(llm: LLM, system: str, user: str) -> dict:
    """Ask for JSON and parse the first JSON object in the reply."""
    raw = llm.complete(system + "\nReply with one JSON object only. No prose.", user)
    match = re.search(r"\{.*\}", raw, flags=re.DOTALL)
    if not match:
        raise LLMError(f"No JSON object in model reply: {raw[:200]!r}")
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError as e:
        raise LLMError(f"Invalid JSON from model: {e}") from e


class AnthropicLLM:
    name = "anthropic"

    def __init__(self, model: str | None = None, api_key: str | None = None, timeout: float = 60):
        self.model = model or os.getenv("ADP_LLM_MODEL", "claude-sonnet-5-5")
        self.api_key = api_key or os.environ["ANTHROPIC_API_KEY"]
        self.timeout = timeout

    def complete(self, system: str, user: str) -> str:
        r = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                     "content-type": "application/json"},
            json={"model": self.model, "max_tokens": 1500, "temperature": 0,
                  "system": system, "messages": [{"role": "user", "content": user}]},
            timeout=self.timeout,
        )
        if r.status_code != 200:
            raise LLMError(f"Anthropic API {r.status_code}: {r.text[:300]}")
        return "".join(b.get("text", "") for b in r.json()["content"])


class GeminiLLM:
    name = "gemini"

    def __init__(self, model: str | None = None, api_key: str | None = None, timeout: float = 60):
        self.model = model or os.getenv("ADP_LLM_MODEL", "gemini-2.5-flash")
        self.api_key = api_key or os.environ["GEMINI_API_KEY"]
        self.timeout = timeout

    def complete(self, system: str, user: str) -> str:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        r = httpx.post(
            url,
            headers={"x-goog-api-key": self.api_key},
            json={"systemInstruction": {"parts": [{"text": system}]},
                  "contents": [{"role": "user", "parts": [{"text": user}]}],
                  "generationConfig": {"temperature": 0}},
            timeout=self.timeout,
        )
        if r.status_code != 200:
            raise LLMError(f"Gemini API {r.status_code}: {r.text[:300]}")
        parts = r.json()["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts)


class ScriptedLLM:
    """Deterministic stand-in for tests and offline CI.

    ``handler`` receives (system, user) and returns the reply text. This lets tests
    pin exact model behaviour, including malformed or malicious replies.
    """

    name = "scripted"

    def __init__(self, handler: Callable[[str, str], str]):
        self.handler = handler
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        return self.handler(system, user)


def from_env() -> LLM:
    provider = os.getenv("ADP_LLM_PROVIDER", "anthropic")
    if provider == "anthropic":
        return AnthropicLLM()
    if provider == "gemini":
        return GeminiLLM()
    raise ValueError(f"Unknown ADP_LLM_PROVIDER: {provider}")
