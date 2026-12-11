"""Evidence-or-reject.

Every contact value is stored together with the URL it came from and the exact snippet it was found in.
Before anything is stored, this module checks:
  1. the snippet really occurs in the fetched page (or in the raw dataset record), and
  2. the value really occurs in the snippet (digits for phones, the address for emails, the URL for links).
If either check fails the value is discarded and the failure is logged. AI proposals go through the same gate.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .db import DB
from .normalize import normalize_phone, squash, visible_text


def snippet_in_source(snippet: str, source_text: str) -> bool:
    s = squash(snippet)
    if len(s) < 4:
        return False
    if s in squash(source_text):
        return True
    # HTML attributes vs visible text: also try against the visible text of the page
    return s in squash(visible_text(source_text))


def value_in_snippet(field: str, value: str, snippet: str) -> bool:
    if not value or not snippet:
        return False
    if field == "phone":
        want = normalize_phone(value).digits10 or re.sub(r"\D", "", value)[-10:]
        got = re.sub(r"\D", "", snippet)
        return bool(want) and want in got
    if field == "email":
        return value.lower() in squash(snippet).replace("[at]", "@").replace("(at)", "@").replace(" ", "")
    if field in ("website", "facebook", "instagram", "social"):
        v = re.sub(r"^https?://(www\.)?", "", value.lower()).rstrip("/")
        return v in squash(snippet)
    return squash(value) in squash(snippet)


def check(field: str, value: str, snippet: str, source_text: str) -> tuple[bool, str]:
    if not snippet_in_source(snippet, source_text):
        return False, "snippet not found in the source"
    if not value_in_snippet(field, value, snippet):
        return False, "value not present in the snippet"
    return True, ""


def record_text(raw: Any) -> str:
    """The text a dataset snippet is checked against: the raw record exactly as imported."""
    if isinstance(raw, str):
        return raw
    return json.dumps(raw, ensure_ascii=False)


def add(db: DB, lead_key: str, field: str, value: str, source_url: str, snippet: str, method: str,
        source_text: str) -> bool:
    """Store evidence only if it passes the check. Returns True when stored."""
    ok, why = check(field, value, snippet, source_text)
    db.x("INSERT INTO evidence(lead_key, field, value, source_url, snippet, method, verified) VALUES(?,?,?,?,?,?,?)",
         [lead_key, field, value, source_url, snippet[:500] if ok else f"REJECTED ({why}): {snippet[:300]}", method,
          1 if ok else 0])
    return ok


def best(db: DB, lead_key: str, field: str) -> list[dict]:
    return db.all("SELECT * FROM evidence WHERE lead_key=? AND field=? AND verified=1 ORDER BY id", [lead_key, field])


def note_for(db: DB, lead_key: str, limit: int = 6) -> str:
    """Human-readable 'Evidence (exact snippets)' cell."""
    rows = db.all("SELECT field, value, source_url, snippet, method FROM evidence WHERE lead_key=? AND verified=1 "
                  "ORDER BY id", [lead_key])
    seen, out = set(), []
    for r in rows:
        k = (r["field"], r["value"], r["source_url"])
        if k in seen:
            continue
        seen.add(k)
        out.append(f'{r["field"]}: "{r["snippet"][:120]}" — {r["source_url"]} ({r["method"]})')
        if len(out) >= limit:
            break
    return "\n".join(out)
