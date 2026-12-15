"""LLM client: cache, fallback on 429, and JSON parsing. No network is used."""

import pytest

from app import llm


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CACHE_DIR", str(tmp_path / "cache"))
    for prefix, name in (("PRIMARY", "gemini"), ("FALLBACK", "groq")):
        monkeypatch.setenv(f"LLM_{prefix}_BASE_URL", f"https://{name}.example/v1")
        monkeypatch.setenv(f"LLM_{prefix}_API_KEY", "key")
        monkeypatch.setenv(f"LLM_{prefix}_MODEL", f"{name}-model")


def test_no_provider_raises(monkeypatch):
    monkeypatch.setenv("LLM_PRIMARY_API_KEY", "")
    monkeypatch.setenv("LLM_FALLBACK_API_KEY", "")
    with pytest.raises(llm.LLMUnavailable):
        llm.chat_json("s", "u")


def test_primary_is_used_first(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "_call", lambda p, s, u: calls.append(p.name) or '{"a": 1}')
    assert llm.chat_json("s", "u") == {"a": 1}
    assert calls == ["primary"]


def test_fallback_is_used_when_primary_is_rate_limited(monkeypatch):
    calls = []

    def fake(provider, system, user):
        calls.append(provider.name)
        if provider.name == "primary":
            raise RuntimeError("429 Too Many Requests")
        return '{"ok": true}'

    monkeypatch.setattr(llm, "_call", fake)
    assert llm.chat_json("s", "u") == {"ok": True}
    assert calls == ["primary", "fallback"]


def test_all_providers_failing_raises(monkeypatch):
    def fail(*args):
        raise RuntimeError("down")

    monkeypatch.setattr(llm, "_call", fail)
    with pytest.raises(llm.LLMUnavailable):
        llm.chat_json("s", "u")


def test_second_identical_call_is_served_from_cache(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "_call", lambda p, s, u: calls.append(1) or '{"a": 1}')
    llm.chat_json("s", "u")
    llm.chat_json("s", "u")
    assert len(calls) == 1


def test_different_prompt_is_not_cached(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "_call", lambda p, s, u: calls.append(1) or '{"a": 1}')
    llm.chat_json("s", "u1")
    llm.chat_json("s", "u2")
    assert len(calls) == 2


def test_bad_json_from_primary_falls_back(monkeypatch):
    monkeypatch.setattr(
        llm, "_call", lambda p, s, u: "not json" if p.name == "primary" else '{"x": 2}'
    )
    assert llm.chat_json("s", "u") == {"x": 2}


@pytest.mark.parametrize(
    "text", ['{"a": 1}', '```json\n{"a": 1}\n```', 'Sure! {"a": 1} Hope that helps']
)
def test_parse_json_object_tolerates_fences_and_prose(text):
    assert llm.parse_json_object(text) == {"a": 1}


def test_parse_json_object_rejects_a_list():
    with pytest.raises(ValueError):
        llm.parse_json_object("[1, 2]")
