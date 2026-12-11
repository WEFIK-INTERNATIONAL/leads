import asyncio
import json

import httpx
import pytest

from conftest import TODAY
from wefik.ai.router import Router, SchemaError, load_providers, validate

SCHEMA = {"type": "object", "required": ["contacts"], "properties": {"contacts": {"type": "array"}}}
GOOD = {"contacts": []}


def providers():
    p = load_providers()
    for name in ("groq", "gemini", "openrouter"):
        p["providers"][name]["enabled"] = True
    return p


def mk(cfg, db, handler, **kw):
    for k in ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"):
        cfg.secrets[k] = "test-" + k.lower()
    calls = []

    def h(req):
        calls.append(req.url.host)
        return handler(req, len(calls))
    r = Router(cfg, db, providers(), transport=httpx.MockTransport(h), today=TODAY, **kw)
    return r, calls


def ok(body=GOOD):
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(body)}}],
                                     "usage": {"prompt_tokens": 50, "completion_tokens": 10}})


def go(r, payload=None):
    async def f():
        try:
            return await r.run("extract_contacts", payload or {"page_text": "hello"}, SCHEMA)
        finally:
            await r.close()
    return asyncio.run(f())


def test_429_fails_over_to_another_provider_and_cools_down(cfg, db):
    r, calls = mk(cfg, db, lambda req, n: httpx.Response(429, headers={"retry-after": "30"}) if n == 1 else ok())
    assert go(r) == GOOD
    assert len(calls) == 2 and calls[0] != calls[1]
    first = {"api.groq.com": "groq", "generativelanguage.googleapis.com": "gemini"}[calls[0]]
    assert db.one("SELECT cooldown_until FROM provider_state WHERE provider=?", [first])["cooldown_until"] > 0
    led = db.all("SELECT provider, ok, error FROM ai_calls ORDER BY id")
    assert led[0]["ok"] == 0 and "429" in led[0]["error"] and led[1]["ok"] == 1


def test_gives_up_after_one_retry_needs_human(cfg, db):
    r, calls = mk(cfg, db, lambda req, n: httpx.Response(503))
    assert go(r) is None
    assert len(calls) == 2                       # first try + exactly one retry


def test_invalid_json_or_schema_counts_as_failure(cfg, db):
    r, calls = mk(cfg, db, lambda req, n: ok({"wrong": 1}) if n == 1 else ok())
    assert go(r) == GOOD and len(calls) == 2
    assert "bad output" in db.one("SELECT error FROM ai_calls WHERE ok=0")["error"]


def test_cache_hit_makes_no_call(cfg, db):
    r, calls = mk(cfg, db, lambda req, n: ok())
    assert go(r) == GOOD
    r2, calls2 = mk(cfg, db, lambda req, n: ok({"contacts": [1]}))
    assert go(r2) == GOOD and calls2 == []
    assert db.one("SELECT COUNT(*) n FROM ai_calls WHERE cached=1")["n"] == 1


def test_daily_limit_per_provider_not_per_key(cfg, db):
    p = providers()
    r, _ = mk(cfg, db, lambda req, n: ok())
    r.p["providers"]["groq"]["key_envs"] = ["GROQ_API_KEY", "GROQ_API_KEY_2"]
    cfg.secrets["GROQ_API_KEY_2"] = "second-key"
    r.p["providers"]["groq"]["limits"]["rpd"] = 1
    db.x("INSERT INTO ai_calls(ts, day, provider, task, ok, cached) VALUES(datetime('now'), ?, 'groq', 't', 1, 0)",
         [TODAY.isoformat()])
    assert r.available("groq") == (False, "daily limit")      # a second key does not add capacity
    asyncio.run(r.close())


def test_claude_off_by_default_and_needs_both_switches(cfg, db):
    r, _ = mk(cfg, db, lambda req, n: ok())
    assert r.available("claude") == (False, "Claude is off")
    cfg.raw["ai"]["claude_enabled"] = True
    r2, _ = mk(cfg, db, lambda req, n: ok(), sheet_claude_enabled=False)
    assert r2.available("claude")[0] is False
    asyncio.run(r.close()); asyncio.run(r2.close())


def test_dry_run_calls_nothing(cfg, db):
    cfg.raw["dry_run"] = True
    r, calls = mk(cfg, db, lambda req, n: ok())
    assert go(r) is None and calls == []


def test_batching_packs_items(cfg, db):
    cfg.raw["ai"]["batch_size"] = 2
    def h(req, n):
        items = json.loads(json.loads(req.content)["messages"][1]["content"])["items"]
        return ok({"results": [{"id": it["id"], "label": "x"} for it in items]})
    r, calls = mk(cfg, db, h)
    r.p["tasks"]["classify"] = {"tiers": [1], "system": "s"}

    async def f():
        try:
            return await r.run_batch("classify", [{"id": i} for i in range(5)],
                                     {"type": "object", "properties": {"label": {"type": "string"}}})
        finally:
            await r.close()
    out = asyncio.run(f())
    assert len(calls) == 3 and all(v and v["label"] == "x" for v in out.values())


def test_validator():
    validate({"a": [1, 2]}, {"type": "object", "required": ["a"], "properties": {"a": {"type": "array",
             "items": {"type": "integer"}}}})
    with pytest.raises(SchemaError):
        validate({"a": ["x"]}, {"type": "object", "properties": {"a": {"type": "array", "items": {"type": "integer"}}}})
    with pytest.raises(SchemaError):
        validate({"f": "fax"}, {"type": "object", "properties": {"f": {"enum": ["phone", "email"]}}})
