"""AI router: cheapest tier first, ledger, cache, cooldown/failover, balancing, strict JSON validation.

  - Cache: key = sha256(task + canonical JSON input); hits cost nothing and are logged as cached.
  - Ledger: every call (ok or not) is a row in ai_calls -> Daily Report and the AI & Cost Usage tab.
  - Limits: rpm / rpd per PROVIDER (not per key: limits are per organization/project), counted from the ledger.
  - 429 / 5xx / timeout: the provider cools down (Retry-After if given), the task retries ONCE on another provider,
    then gives up and returns None so the caller marks the record "needs human".
  - Output must be valid JSON and match the task schema, or it counts as a failure.
  - Claude (Tier 3) is used only when ai.claude_enabled is true AND the Sheet's CLAUDE_ENABLED is TRUE, and within
    the daily token cap.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import yaml

from ..budget import Budget
from ..db import DB

log = logging.getLogger(__name__)


class SchemaError(ValueError):
    pass


def validate(obj: Any, schema: dict, path: str = "$") -> None:
    """Small JSON-schema subset: type, required, properties, items, enum."""
    t = schema.get("type")
    types = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int, "number": (int, float)}
    if t and not isinstance(obj, types[t]) or (t in ("integer", "number") and isinstance(obj, bool)):
        raise SchemaError(f"{path}: expected {t}")
    if "enum" in schema and obj not in schema["enum"]:
        raise SchemaError(f"{path}: {obj!r} not in {schema['enum']}")
    if t == "object":
        for k in schema.get("required", []):
            if k not in obj:
                raise SchemaError(f"{path}: missing {k}")
        for k, sub in schema.get("properties", {}).items():
            if k in obj:
                validate(obj[k], sub, f"{path}.{k}")
    if t == "array" and "items" in schema:
        for i, v in enumerate(obj):
            validate(v, schema["items"], f"{path}[{i}]")


def parse_json(text: str) -> Any:
    text = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    return json.loads(text)


def load_providers(path: str | Path | None = None) -> dict:
    from ..config import ROOT
    p = Path(path) if path else ROOT / "providers.yaml"
    if not p.exists():
        p = ROOT / "providers.yaml.example"
    return yaml.safe_load(p.read_text()) or {}


class ProviderError(Exception):
    def __init__(self, msg: str, status: int = 0, retry_after: float = 0):
        super().__init__(msg)
        self.status, self.retry_after = status, retry_after


class Router:
    def __init__(self, cfg, db: DB, providers: dict | None = None, transport: httpx.AsyncBaseTransport | None = None,
                 sheet_claude_enabled: bool = False, today: date | None = None, anthropic_client=None):
        self.cfg, self.db = cfg, db
        self.p = providers if providers is not None else load_providers()
        self.today = today or date.today()
        self.budget = Budget(cfg, db, self.today)
        self.client = httpx.AsyncClient(timeout=float(self.p.get("timeout_seconds", 45)), transport=transport)
        self.claude_on = bool(cfg.get("ai.claude_enabled", False)) and sheet_claude_enabled
        self._anthropic = anthropic_client
        self._key_idx: dict[str, int] = {}

    async def close(self) -> None:
        await self.client.aclose()

    # ------------------------------------------------------------------ selection
    def keys(self, name: str) -> list[str]:
        envs = self.p["providers"][name].get("key_envs", [])
        return [v for v in (os.environ.get(e) or self.cfg.secret(e) for e in envs) if v]

    def _count(self, name: str, since: str) -> int:
        r = self.db.one("SELECT COUNT(*) n FROM ai_calls WHERE provider=? AND cached=0 AND ts>=?", [name, since])
        return r["n"] if r else 0

    def available(self, name: str) -> tuple[bool, str]:
        pc = self.p["providers"][name]
        if not pc.get("enabled", True):
            return False, "disabled"
        if pc.get("tier") == 3 and not self.claude_on:
            return False, "Claude is off"
        if pc.get("key_envs") and not self.keys(name):
            return False, "no key"
        st = self.db.one("SELECT cooldown_until FROM provider_state WHERE provider=?", [name])
        if st and st["cooldown_until"] > time.time():
            return False, "cooling down"
        lim = pc.get("limits", {}) or {}
        now = datetime.now(timezone.utc)
        if lim.get("rpd") and self._count(name, now.strftime("%Y-%m-%d 00:00:00")) >= lim["rpd"]:
            return False, "daily limit"
        if lim.get("rpm") and self._count(name, (now - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")) >= lim["rpm"]:
            return False, "minute limit"
        if pc.get("tier") == 3:
            cap = self.cfg.get("budgets.claude.daily_tokens")
            if cap and self.budget.used("claude", "day")["units"] >= cap:
                return False, "Claude daily token cap"
        return True, ""

    def candidates(self, task: str) -> list[str]:
        tiers = self.p["tasks"][task]["tiers"]
        names = [n for n, pc in self.p["providers"].items() if pc.get("tier") in tiers and self.available(n)[0]]
        if self.p.get("balancing", "least_used") == "round_robin":
            last = {r["provider"]: r["last_used"] for r in self.db.all("SELECT * FROM provider_state")}
            key = lambda n: (self.p["providers"][n]["tier"], last.get(n, 0))       # noqa: E731
        else:
            key = lambda n: (self.p["providers"][n]["tier"], self._count(n, self.today.isoformat()))  # noqa: E731
        return sorted(names, key=key)

    # ------------------------------------------------------------------ calls
    async def _openai_compat(self, name: str, system: str, user: str, max_tokens: int) -> tuple[str, int, int]:
        pc = self.p["providers"][name]
        ks = self.keys(name)
        headers = {"Content-Type": "application/json"}
        if ks:
            i = self._key_idx.get(name, 0) % len(ks)
            self._key_idx[name] = i + 1
            headers["Authorization"] = f"Bearer {ks[i]}"
        body = {"model": pc["model"], "temperature": 0, "max_tokens": max_tokens,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        try:
            r = await self.client.post(pc["base_url"].rstrip("/") + "/chat/completions", headers=headers, json=body)
        except httpx.HTTPError as e:
            raise ProviderError(f"{type(e).__name__}", 0) from e
        if r.status_code == 429 or r.status_code >= 500:
            ra = r.headers.get("retry-after", "")
            raise ProviderError(f"HTTP {r.status_code}", r.status_code, float(ra) if ra.replace(".", "").isdigit() else 0)
        if r.status_code >= 400:
            raise ProviderError(f"HTTP {r.status_code}: {r.text[:120]}", r.status_code)
        try:
            j = r.json()
            u = j.get("usage", {}) or {}
            return (j["choices"][0]["message"]["content"] or "", int(u.get("prompt_tokens") or 0),
                    int(u.get("completion_tokens") or 0))
        except (KeyError, IndexError, TypeError, AttributeError) as e:      # some providers put errors in a 200
            raise ProviderError(f"unexpected answer: {r.text[:120]}", 502) from e

    async def _claude(self, name: str, system: str, user: str, max_tokens: int) -> tuple[str, int, int]:
        import anthropic
        client = self._anthropic or anthropic.AsyncAnthropic(api_key=self.keys(name)[0])
        try:
            msg = await client.messages.create(model=self.p["providers"][name]["model"], max_tokens=max_tokens,
                                               system=system, messages=[{"role": "user", "content": user}])
        except anthropic.RateLimitError as e:
            raise ProviderError("HTTP 429", 429) from e
        except anthropic.APIStatusError as e:
            raise ProviderError(f"HTTP {e.status_code}", e.status_code) from e
        except anthropic.APIConnectionError as e:
            raise ProviderError("connection error", 0) from e
        if msg.stop_reason == "refusal":
            raise ProviderError("refused", 400)
        text = "".join(b.text for b in msg.content if b.type == "text")
        self.budget.spend("claude", units=msg.usage.input_tokens + msg.usage.output_tokens, usd=0)
        return text, msg.usage.input_tokens, msg.usage.output_tokens

    def _ledger(self, name: str, task: str, tin: int, tout: int, ok: bool, cached: bool, err: str = "") -> None:
        model = self.p["providers"].get(name, {}).get("model", "") if name != "cache" else ""
        self.db.x("INSERT INTO ai_calls(ts, day, provider, model, task, tokens_in, tokens_out, usd, ok, cached, error) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?)", [datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                                                   self.today.isoformat(), name, model, task, tin, tout, 0.0,
                                                   int(ok), int(cached), err[:200]])
        self.db.x("INSERT INTO provider_state(provider, last_used) VALUES(?,?) ON CONFLICT(provider) DO UPDATE SET "
                  "last_used=excluded.last_used", [name, time.time()])

    def _cooldown(self, name: str, seconds: float) -> None:
        until = time.time() + (seconds or float(self.p.get("cooldown_seconds", 120)))
        self.db.x("INSERT INTO provider_state(provider, cooldown_until) VALUES(?,?) ON CONFLICT(provider) DO UPDATE SET "
                  "cooldown_until=excluded.cooldown_until", [name, until])

    # ------------------------------------------------------------------ public
    def cache_key(self, task: str, payload: Any) -> str:
        return hashlib.sha256((task + "\n" + json.dumps(payload, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()

    async def run(self, task: str, payload: dict, schema: dict) -> dict | None:
        """One task call. Returns validated JSON, or None = needs human."""
        key = self.cache_key(task, payload)
        days = int(self.cfg.get("ai.cache_days", 30))
        hit = self.db.one("SELECT response FROM ai_cache WHERE key=? AND created >= datetime('now', ?)", [key, f"-{days} days"])
        if hit:
            self._ledger("cache", task, 0, 0, True, True)
            return json.loads(hit["response"])
        if self.cfg.dry_run:
            return None
        tc = self.p["tasks"][task]
        user = json.dumps(payload, ensure_ascii=False)
        tried: list[str] = []
        for _ in range(2):                                  # first provider + one retry on another provider
            names = [n for n in self.candidates(task) if n not in tried]
            if not names:
                break
            name = names[0]
            tried.append(name)
            call = self._claude if self.p["providers"][name].get("kind") == "anthropic" else self._openai_compat
            try:
                text, tin, tout = await call(name, tc["system"], user, int(tc.get("max_tokens", 400)))
                out = parse_json(text)
                validate(out, schema)
            except ProviderError as e:
                if e.status == 429 or e.status >= 500 or e.status == 0:
                    self._cooldown(name, e.retry_after)
                self._ledger(name, task, 0, 0, False, False, str(e))
                continue
            except (ValueError, SchemaError) as e:
                self._ledger(name, task, 0, 0, False, False, f"bad output: {e}")
                continue
            self._ledger(name, task, tin, tout, True, False)
            self.db.x("INSERT OR REPLACE INTO ai_cache(key, task, response) VALUES(?,?,?)", [key, task, json.dumps(out)])
            self.db.commit()
            return out
        self.db.commit()
        return None

    async def run_batch(self, task: str, items: list[dict], item_schema: dict) -> dict[str, dict | None]:
        """Pack up to ai.batch_size items (each with an 'id') per call. Missing/invalid items -> None (needs human)."""
        size = int(self.cfg.get("ai.batch_size", 5))
        out: dict[str, dict | None] = {}
        schema = {"type": "object", "required": ["results"], "properties": {"results": {"type": "array", "items": {
            **item_schema, "required": sorted(set(item_schema.get("required", [])) | {"id"})}}}}
        for i in range(0, len(items), size):
            chunk = items[i:i + size]
            res = await self.run(task, {"items": chunk}, schema)
            got = {str(r.get("id")): r for r in (res or {}).get("results", [])}
            for it in chunk:
                out[str(it["id"])] = got.get(str(it["id"]))
        return out
