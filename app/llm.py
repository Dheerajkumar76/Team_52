"""LLM client. Owner: Member 2.

One OpenAI-compatible client with two providers: Gemini (primary) and Groq (fallback).
- Temperature 0, JSON-only answers.
- The fallback is used when the primary is rate-limited (429) or unreachable.
- Every answer is cached on disk, keyed by a hash of the prompt, so a rerun is free and
  gives the same result. The cache is what makes predictions reproducible.

Configuration comes from the environment (see .env.example). With no API key set,
`chat_json` raises LLMUnavailable and callers fall back to rules-only behaviour.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

import app.config  # noqa: F401  (loads .env)

log = logging.getLogger(__name__)


class LLMUnavailable(RuntimeError):
    """No provider is configured, or every configured provider failed."""


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    api_key: str
    model: str


def providers() -> list[Provider]:
    """Configured providers in order: primary first, then fallback."""
    found = []
    for name, prefix in (("primary", "LLM_PRIMARY"), ("fallback", "LLM_FALLBACK")):
        key = os.getenv(f"{prefix}_API_KEY", "").strip()
        model = os.getenv(f"{prefix}_MODEL", "").strip()
        base_url = os.getenv(f"{prefix}_BASE_URL", "").strip()
        if key and model and base_url:
            found.append(Provider(name, base_url, key, model))
    return found


def _cache_dir() -> Path:
    return Path(os.getenv("LLM_CACHE_DIR", ".llm_cache"))


def cache_key(system: str, user: str, model: str) -> str:
    payload = json.dumps([model, system, user], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def parse_json_object(text: str) -> dict:
    """Parse a model answer as a JSON object, tolerating code fences and extra prose."""
    text = text.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise
        value = json.loads(text[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("model answer is not a JSON object")
    return value


def _call(provider: Provider, system: str, user: str) -> str:
    # Imported here so the rest of the app (and the tests) work without the SDK configured.
    from openai import OpenAI

    client = OpenAI(base_url=provider.base_url, api_key=provider.api_key, max_retries=0, timeout=30)
    response = client.chat.completions.create(
        model=provider.model,
        temperature=0,
        response_format={"type": "json_object"},
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
    )
    return response.choices[0].message.content or ""


def chat_json(system: str, user: str) -> dict:
    """Ask the model for a JSON object. Cached; falls back from primary to fallback.

    Raises LLMUnavailable if nothing is configured or every provider fails.
    """
    configured = providers()
    if not configured:
        raise LLMUnavailable("no LLM provider configured (set the LLM_* variables in .env)")

    path = _cache_dir() / f"{cache_key(system, user, configured[0].model)}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))

    errors = []
    for provider in configured:
        try:
            answer = parse_json_object(_call(provider, system, user))
        except Exception as exc:  # 429, timeout, bad JSON: try the next provider
            log.warning("LLM %s failed: %s: %s", provider.name, type(exc).__name__, exc)
            errors.append(f"{provider.name}: {type(exc).__name__}")
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(answer, ensure_ascii=False, indent=2), encoding="utf-8")
        return answer
    raise LLMUnavailable("all LLM providers failed (" + "; ".join(errors) + ")")
