"""LLM providers for the rule compiler: Gemini and Groq over plain HTTPS.

Async only, temperature 0, JSON output mode. A provider that answers 429,
fails, or stays silent is put on a short cooldown so the next ruleset goes
straight to the other one.
"""
from __future__ import annotations

import asyncio
import logging
import time

import httpx

from .. import config

log = logging.getLogger("nightwatch.llm")

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


class ProviderError(Exception):
    """A provider could not give a usable reply. `cooldown_s` says how long to avoid it."""

    def __init__(self, message: str, cooldown_s: float = 0.0):
        super().__init__(message)
        self.cooldown_s = cooldown_s


_client: httpx.AsyncClient | None = None
_cooldown_until: dict[str, float] = {}


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(limits=httpx.Limits(max_connections=20, max_keepalive_connections=10))
    return _client


async def close() -> None:
    global _client
    if _client is not None and not _client.is_closed:
        await _client.aclose()
    _client = None


def _models(kind: str) -> list[str]:
    if kind == "gemini" and config.GEMINI_API_KEY:
        return config.GEMINI_MODELS
    if kind == "groq" and config.GROQ_API_KEY:
        return config.GROQ_MODELS
    return []


def providers() -> list[str]:
    """Usable "kind:model" entries: kinds in the order of LLM_ORDER, each with its models in order.

    Entries on cooldown go last, so the next ruleset starts with one that works.
    """
    entries = [f"{kind}:{model}" for kind in dict.fromkeys(config.LLM_ORDER) for model in _models(kind)]
    now = time.monotonic()
    return sorted(entries, key=lambda entry: _cooldown_until.get(entry, 0.0) > now)   # stable


def _status_error(name: str, response: httpx.Response) -> ProviderError:
    status = response.status_code
    detail = response.text[:200].replace("\n", " ")
    if status == 429:
        return ProviderError(f"{name}: 429 rate limited: {detail}", config.LLM_COOLDOWN_RATE_LIMIT_S)
    if status in (400, 401, 403, 404):
        return ProviderError(f"{name}: {status} (key, model or request): {detail}", config.LLM_COOLDOWN_CONFIG_S)
    return ProviderError(f"{name}: HTTP {status}: {detail}", config.LLM_COOLDOWN_ERROR_S)


async def _gemini(model: str, system: str, user: str, timeout: float) -> str:
    generation: dict = {"responseMimeType": "application/json"}
    if config.GEMINI_TEMPERATURE != "":
        generation["temperature"] = float(config.GEMINI_TEMPERATURE)
    thinking = {}
    if config.GEMINI_THINKING_LEVEL:
        thinking["thinkingLevel"] = config.GEMINI_THINKING_LEVEL
    elif config.GEMINI_THINKING_BUDGET != "":
        thinking["thinkingBudget"] = int(config.GEMINI_THINKING_BUDGET)
    if thinking:
        generation["thinkingConfig"] = thinking
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": generation,
    }
    response = await _http().post(
        GEMINI_URL.format(model=model), json=body, timeout=timeout,
        headers={"x-goog-api-key": config.GEMINI_API_KEY, "Content-Type": "application/json"})
    if response.status_code != 200:
        raise _status_error(f"gemini:{model}", response)
    try:
        parts = response.json()["candidates"][0]["content"]["parts"]
        return "".join(part.get("text", "") for part in parts if not part.get("thought"))
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ProviderError(f"gemini:{model}: unexpected reply shape: {exc!r}", config.LLM_COOLDOWN_ERROR_S)


def _groq_reasoning(model: str) -> dict:
    """Keep reasoning short and out of the reply. The fields differ per model family."""
    if config.GROQ_REASONING_EFFORT:
        return {"reasoning_effort": config.GROQ_REASONING_EFFORT}
    if model.startswith("openai/gpt-oss"):
        return {"reasoning_effort": "low", "include_reasoning": False}     # cannot be switched off
    if model.startswith("qwen/"):
        return {"reasoning_effort": "none"}
    return {}


async def _groq(model: str, system: str, user: str, timeout: float) -> str:
    body = {
        "model": model,
        # The fixed system prompt comes first so the provider's prompt cache can reuse it.
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "stream": False,
        **_groq_reasoning(model),
    }
    response = await _http().post(
        GROQ_URL, json=body, timeout=timeout,
        headers={"Authorization": f"Bearer {config.GROQ_API_KEY}", "Content-Type": "application/json"})
    if response.status_code != 200:
        raise _status_error(f"groq:{model}", response)
    try:
        return response.json()["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ProviderError(f"groq:{model}: unexpected reply shape: {exc!r}", config.LLM_COOLDOWN_ERROR_S)


_CALLS = {"gemini": _gemini, "groq": _groq}


async def complete(name: str, system: str, user: str, timeout: float) -> str:
    """The reply text of one "kind:model" entry, or ProviderError. Never waits past `timeout` seconds."""
    kind, _, model = name.partition(":")
    started = time.monotonic()
    try:
        text = await asyncio.wait_for(_CALLS[kind](model, system, user, timeout), timeout)
    except ProviderError as exc:
        _rest(name, exc.cooldown_s)
        raise
    except (asyncio.TimeoutError, httpx.TimeoutException):
        _rest(name, config.LLM_COOLDOWN_TIMEOUT_S)
        raise ProviderError(f"{name}: no reply in {timeout:.1f} s")
    except httpx.HTTPError as exc:
        _rest(name, config.LLM_COOLDOWN_ERROR_S)
        raise ProviderError(f"{name}: {exc!r}")
    log.info("%s replied in %.0f ms (%d chars)", name, (time.monotonic() - started) * 1000, len(text))
    return text


def _rest(name: str, seconds: float) -> None:
    if seconds > 0:
        _cooldown_until[name] = time.monotonic() + seconds
