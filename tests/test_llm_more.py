"""Tests for parallel provider racing, circuit breaker, and expand cache.

No real network: ``httpx.AsyncClient`` / ``call_free_llm`` are faked.
"""

import asyncio
import json
import time

import pytest

import llm_tailor


@pytest.fixture(autouse=True)
def _reset_llm_state():
    llm_tailor._PROVIDER_COOLDOWNS.clear()
    llm_tailor._EXPAND_QUERY_CACHE.clear()
    llm_tailor._OR_KEY_INDEX = 0
    yield
    llm_tailor._PROVIDER_COOLDOWNS.clear()
    llm_tailor._EXPAND_QUERY_CACHE.clear()
    llm_tailor._OR_KEY_INDEX = 0


def _clear_provider_env(monkeypatch):
    for name in (
        "GROQ_API_KEY",
        "GROQ_MODEL",
        "OPENROUTER_API_KEYS",
        "OPENROUTER_API_KEY",
        "OPENROUTER_MODEL",
        "OPENROUTER_MODELS",
        "GEMINI_API_KEY",
        "GEMINI_MODEL",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)


class _FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeAsyncClient:
    """Configurable fake: class attrs map model/key -> (delay, status)."""

    behaviour = {}
    calls = []
    cancelled = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, headers=None, json=None, **kwargs):
        headers = headers or {}
        payload = json or {}
        model = payload.get("model", "")
        auth = headers.get("Authorization", "")
        self.__class__.calls.append((url, model, auth))
        ident = model or auth
        delay, status = self.__class__.behaviour.get(ident, (0.0, 200))
        # OpenRouter attempts are keyed by bearer token, optionally
        # scoped per model as "model|token" (for failover tests).
        if "openrouter" in url:
            token = auth.removeprefix("Bearer ")
            ident = token
            delay, status = self.__class__.behaviour.get(
                f"{model}|{token}", self.__class__.behaviour.get(token, (0.0, 200))
            )
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            self.__class__.cancelled.append(ident)
            raise
        if status != 200:
            return _FakeResponse(status, {})
        content = f"ok:{ident}"
        return _FakeResponse(200, {"choices": [{"message": {"content": content}}]})


def _install_fake_client(monkeypatch):
    _FakeAsyncClient.behaviour = {}
    _FakeAsyncClient.calls = []
    _FakeAsyncClient.cancelled = []
    monkeypatch.setattr(llm_tailor.httpx, "AsyncClient", _FakeAsyncClient)


def test_expand_search_query_cache(monkeypatch):
    calls = []

    async def fake_call(system_prompt, user_prompt, preferred_provider="auto"):
        calls.append((user_prompt, preferred_provider))
        return (
            json.dumps(
                {
                    "keywords": ["python", "django"],
                    "work_mode": "Remote",
                    "intent_summary": "backend roles",
                }
            ),
            "groq/openai/gpt-oss-120b",
        )

    monkeypatch.setattr(llm_tailor, "call_free_llm", fake_call)
    resume = {
        "name": "Raw Name Should Not Be In Key",
        "summary": "raw summary ignored",
        "skills": ["Python", "Django"],
        "target_roles": ["Backend Engineer"],
    }

    async def run():
        first = await llm_tailor.expand_search_query(
            "  Python Backend Remote ", resume_json=resume, preferred_provider="auto"
        )
        assert first["keywords"] == ["python", "django"]
        assert first["provider_used"] == "groq/openai/gpt-oss-120b"
        # Caller mutation must not poison the cached entry.
        first["keywords"].append("mutated")

        # Same normalized query + skills/target_roles (different raw resume
        # fields and query casing/spacing) -> cache hit, no new upstream call.
        resume2 = {**resume, "name": "Someone Else", "summary": "different"}
        second = await llm_tailor.expand_search_query(
            "python backend remote", resume_json=resume2, preferred_provider="auto"
        )
        assert second["keywords"] == ["python", "django"]
        assert len(calls) == 1

        # A different query misses the cache.
        third = await llm_tailor.expand_search_query(
            "data analyst remote", resume_json=resume, preferred_provider="auto"
        )
        assert third["provider_used"] == "groq/openai/gpt-oss-120b"
        assert len(calls) == 2

    asyncio.run(run())


def test_expand_search_query_does_not_cache_local_fallback(monkeypatch):
    calls = []

    async def failing_call(system_prompt, user_prompt, preferred_provider="auto"):
        calls.append(user_prompt)
        raise RuntimeError("boom")

    monkeypatch.setattr(llm_tailor, "call_free_llm", failing_call)

    async def run():
        first = await llm_tailor.expand_search_query("python remote", resume_json=None)
        second = await llm_tailor.expand_search_query("python remote", resume_json=None)
        assert first["provider_used"] == "local-fallback"
        assert second["provider_used"] == "local-fallback"
        # Local keyword path is not cached, so each call retries upstream.
        assert len(calls) == 2

    asyncio.run(run())


def test_groq_race_first_valid_wins(monkeypatch):
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    _install_fake_client(monkeypatch)
    models = llm_tailor._GROQ_DEFAULT_MODELS
    _FakeAsyncClient.behaviour = {
        models[0]: (0.6, 200),  # A: slow-valid
        models[1]: (0.01, 404),  # B: fast-404
        models[2]: (0.05, 200),  # C: fast-valid
    }

    async def run():
        started = time.monotonic()
        text, label = await llm_tailor.call_free_llm("sys", "user")
        elapsed = time.monotonic() - started
        return text, label, elapsed

    text, label, elapsed = asyncio.run(run())
    assert label == f"groq/{models[2]}"
    assert text == f"ok:{models[2]}"
    # C (0.05s) won; the slow A (0.6s) was cancelled, not awaited.
    assert elapsed < 0.5
    assert models[0] in _FakeAsyncClient.cancelled


def test_groq_circuit_breaker_skips_404_model(monkeypatch):
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    _install_fake_client(monkeypatch)
    models = llm_tailor._GROQ_DEFAULT_MODELS
    _FakeAsyncClient.behaviour = {
        models[0]: (0.6, 200),
        models[1]: (0.01, 404),
        models[2]: (0.05, 200),
    }

    def groq_calls():
        return [model for url, model, _auth in _FakeAsyncClient.calls if "groq" in url]

    async def run():
        await llm_tailor.call_free_llm("sys", "user")
        first_counts = {m: groq_calls().count(m) for m in models}
        assert first_counts[models[1]] == 1
        assert ("groq", models[1]) in llm_tailor._PROVIDER_COOLDOWNS

        # Second call: cooled-down B is skipped (no new request for it),
        # A/C are still attempted and C wins again.
        _text, label = await llm_tailor.call_free_llm("sys", "user")
        assert label == f"groq/{models[2]}"
        assert groq_calls().count(models[1]) == 1
        assert groq_calls().count(models[2]) == 2

        # Expired cooldowns are ignored lazily: backdate B and it is retried.
        llm_tailor._PROVIDER_COOLDOWNS[("groq", models[1])] = time.monotonic() - 1
        await llm_tailor.call_free_llm("sys", "user")
        assert groq_calls().count(models[1]) == 2

    asyncio.run(run())


def test_openrouter_race_and_sticky_key(monkeypatch):
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEYS", "key-one,key-two")
    _install_fake_client(monkeypatch)
    _FakeAsyncClient.behaviour = {
        "key-one": (0.6, 200),  # slow-valid
        "key-two": (0.05, 200),  # fast-valid wins
    }

    text, label = asyncio.run(llm_tailor.call_free_llm("sys", "user"))
    assert label == "openrouter/openrouter/free/key#2"
    assert text == "ok:key-two"
    assert llm_tailor._OR_KEY_INDEX == 1
    assert "key-one" in _FakeAsyncClient.cancelled


def test_openrouter_model_failover_on_daily_limit(monkeypatch):
    """Model A exhausts its daily quota (429) on every key; model B must
    still be tried with the same keys (cooldowns are per model+key)."""
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEYS", "key-one,key-two")
    monkeypatch.setenv("OPENROUTER_MODELS", "model-a,model-b")
    _install_fake_client(monkeypatch)
    _FakeAsyncClient.behaviour = {
        "model-a|key-one": (0.0, 429),
        "model-a|key-two": (0.0, 429),
        "model-b|key-one": (0.6, 200),  # slow-valid
        "model-b|key-two": (0.01, 200),  # fast-valid wins
    }

    text, label = asyncio.run(llm_tailor.call_free_llm("sys", "user", preferred_provider="openrouter"))
    assert text == "ok:key-two"
    assert label == "openrouter/model-b/key#2"
    assert ("openrouter", 0, "model-a") in llm_tailor._PROVIDER_COOLDOWNS
    assert ("openrouter", 1, "model-a") in llm_tailor._PROVIDER_COOLDOWNS
    assert ("openrouter", 1, "model-b") not in llm_tailor._PROVIDER_COOLDOWNS

    # Next call: model-a is in cooldown, so it is not even attempted.
    _FakeAsyncClient.calls.clear()
    text2, label2 = asyncio.run(llm_tailor.call_free_llm("sys", "user", preferred_provider="openrouter"))
    assert text2 == "ok:key-two"
    assert label2 == "openrouter/model-b/key#2"
    assert all(model != "model-a" for _url, model, _auth in _FakeAsyncClient.calls)


def test_call_free_llm_outer_timeout_cancels_attempts(monkeypatch):
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    _install_fake_client(monkeypatch)
    models = llm_tailor._GROQ_DEFAULT_MODELS
    _FakeAsyncClient.behaviour = {m: (1.0, 200) for m in models}

    async def run():
        with pytest.raises((asyncio.TimeoutError, TimeoutError)):
            await asyncio.wait_for(llm_tailor.call_free_llm("sys", "user"), timeout=0.1)
        # No orphan child tasks survive the cancellation.
        current = asyncio.current_task()
        leftovers = [t for t in asyncio.all_tasks() if t is not current and not t.done()]
        assert leftovers == []
        return list(_FakeAsyncClient.cancelled)

    cancelled = asyncio.run(run())
    assert set(cancelled) == set(models)
