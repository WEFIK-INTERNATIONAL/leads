"""SQLite staging store: raw candidates, merged leads, evidence, page cache, budgets, AI ledger/cache."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS candidates (
  cand_id TEXT PRIMARY KEY,            -- source:record_id
  source TEXT NOT NULL, source_record_id TEXT NOT NULL, source_date TEXT, source_url TEXT,
  name TEXT, name_key TEXT, category TEXT, raw_category TEXT,
  city TEXT, state TEXT, pin TEXT, address TEXT, lat REAL, lon REAL,
  phones TEXT, websites TEXT, emails TEXT, socials TEXT,
  closed INTEGER DEFAULT 0, src_confidence REAL, raw TEXT,
  imported_at TEXT DEFAULT (datetime('now')), lead_key TEXT
);
CREATE INDEX IF NOT EXISTS ix_cand_lead ON candidates(lead_key);
CREATE INDEX IF NOT EXISTS ix_cand_city ON candidates(city, category);

CREATE TABLE IF NOT EXISTS leads (
  lead_key TEXT PRIMARY KEY,           -- stable merge key (first candidate id)
  lead_id TEXT UNIQUE,                 -- WL-000001, assigned when first pushed
  name TEXT, category TEXT, city TEXT, state TEXT, pin TEXT, address TEXT, lat REAL, lon REAL,
  phone TEXT, phone_status TEXT, phone_type TEXT,
  email TEXT, email_status TEXT, email_type TEXT, email_source_url TEXT,
  website TEXT, website_status TEXT, website_checked TEXT,
  place_id TEXT, facebook TEXT, instagram TEXT, rating REAL, reviews INTEGER,
  lead_type TEXT, issues TEXT, issue_evidence TEXT, service TEXT,
  score INTEGER, score_note TEXT, confidence TEXT, sources TEXT, source_count INTEGER,
  date_found TEXT, last_verified TEXT, auto_status TEXT, evidence_note TEXT,
  stage TEXT DEFAULT 'NEW',            -- NEW, PRESENCE, CONTACTS, AUDITED, VERIFIED, PUSHED, REJECTED
  reject_reason TEXT, reject_detail TEXT,
  draft_subject TEXT, draft_body TEXT,
  updated_at TEXT DEFAULT (datetime('now')), pushed_at TEXT, fail_count INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_leads_stage ON leads(stage);

CREATE TABLE IF NOT EXISTS evidence (
  id INTEGER PRIMARY KEY, lead_key TEXT, field TEXT, value TEXT, source_url TEXT, snippet TEXT,
  method TEXT, verified INTEGER, checked_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_ev_lead ON evidence(lead_key, field);

CREATE TABLE IF NOT EXISTS pages (
  url TEXT PRIMARY KEY, final_url TEXT, status INTEGER, ms INTEGER, ssl_ok INTEGER,
  text TEXT, html TEXT, error TEXT, fetched_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS robots (host TEXT PRIMARY KEY, body TEXT, fetched_at TEXT DEFAULT (datetime('now')));

CREATE TABLE IF NOT EXISTS usage (
  day TEXT, api TEXT, calls INTEGER DEFAULT 0, units REAL DEFAULT 0, usd REAL DEFAULT 0,
  PRIMARY KEY (day, api)
);
CREATE TABLE IF NOT EXISTS pauses (api TEXT PRIMARY KEY, until TEXT, reason TEXT);

CREATE TABLE IF NOT EXISTS ai_calls (
  id INTEGER PRIMARY KEY, ts TEXT DEFAULT (datetime('now')), day TEXT, provider TEXT, model TEXT, task TEXT,
  tokens_in INTEGER, tokens_out INTEGER, usd REAL, ok INTEGER, cached INTEGER, error TEXT
);
CREATE TABLE IF NOT EXISTS ai_cache (key TEXT PRIMARY KEY, task TEXT, response TEXT, created TEXT DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS provider_state (provider TEXT PRIMARY KEY, cooldown_until REAL DEFAULT 0, last_used REAL DEFAULT 0);

CREATE TABLE IF NOT EXISTS rejected (
  id INTEGER PRIMARY KEY, at TEXT DEFAULT (datetime('now')), reason TEXT, detail TEXT,
  ref TEXT, existing_lead_id TEXT, name TEXT, city TEXT, phone TEXT, website TEXT,
  source TEXT, source_url TEXT, pushed INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS stage_events (day TEXT, stage TEXT, source TEXT, category TEXT, city TEXT, n INTEGER);
CREATE TABLE IF NOT EXISTS dnc (kind TEXT, value TEXT, PRIMARY KEY (kind, value));
CREATE TABLE IF NOT EXISTS team_state (lead_id TEXT PRIMARY KEY, data TEXT, read_at TEXT DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""


class DB:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def x(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        return self.conn.execute(sql, tuple(params))

    def many(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        self.conn.executemany(sql, [tuple(r) for r in rows])

    def all(self, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute(sql, tuple(params)).fetchall()]

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict[str, Any] | None:
        r = self.conn.execute(sql, tuple(params)).fetchone()
        return dict(r) if r else None

    def commit(self) -> None:
        self.conn.commit()

    # --- meta ---
    def meta_get(self, k: str, default: str = "") -> str:
        r = self.one("SELECT v FROM meta WHERE k=?", [k])
        return r["v"] if r else default

    def meta_set(self, k: str, v: str) -> None:
        self.x("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", [k, v])

    def next_lead_id(self) -> str:
        n = int(self.meta_get("lead_seq", "0")) + 1
        self.meta_set("lead_seq", str(n))
        return f"WL-{n:06d}"

    def update_lead(self, lead_key: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = _now()
        cols = ", ".join(f"{k}=?" for k in fields)
        self.x(f"UPDATE leads SET {cols} WHERE lead_key=?", [*_enc(fields.values()), lead_key])

    def log_stage(self, day: str, stage: str, n: int, source: str = "", category: str = "", city: str = "") -> None:
        if n:
            self.x("INSERT INTO stage_events VALUES (?,?,?,?,?,?)", [day, stage, source, category, city, n])


def _enc(vals: Iterable[Any]) -> list[Any]:
    out = []
    for v in vals:
        out.append(json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v)
    return out


def _now() -> str:
    from datetime import datetime
    return datetime.now().isoformat(sep=" ", timespec="microseconds")


def jl(v: Any) -> list:
    """Decode a JSON list column."""
    if not v:
        return []
    if isinstance(v, list):
        return v
    try:
        r = json.loads(v)
        return r if isinstance(r, list) else [r]
    except (ValueError, TypeError):
        return [v]
