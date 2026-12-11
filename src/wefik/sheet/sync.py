"""S7 Sheet sync (service account, batched writes).

Rules
  - Read back first: every run reads the Leads tab (team columns) and the Do Not Contact tab before writing.
  - The worker writes ONLY machine columns (contiguous blocks from schema.machine_blocks()); team (T), Apps Script (A)
    and formula (F) columns are never written. Draft columns (D) are written only when the Sheet cell is empty.
  - DNC entries from the Sheet are copied into SQLite and never removed (the list is permanent).
  - New leads are appended; existing ones are updated in place by Lead ID.
  - Rejected rows, Daily Report and AI & Cost Usage are appended.
  - Stale refresh: leads last verified more than stale_days ago go back through S2-S5 and are updated in place.
"""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Protocol

from ..db import DB, jl
from ..normalize import normalize_phone, root_domain, safe_cell
from ..vocab import Contact, Reject
from .schema import (COL, DRAFT_KEYS, FIRST_ROW, LAST_COL, LEAD_COLUMNS, LEADS, REJECTED_HEADERS, TEAM_KEYS,
                     col_letter, machine_blocks)

log = logging.getLogger(__name__)
CLOSED_STATUSES = {"Won", "Lost", "Do Not Contact"}


class SheetAPI(Protocol):
    def get(self, rng: str) -> list[list[Any]]: ...
    def write(self, data: list[tuple[str, list[list[Any]]]]) -> None: ...
    def append(self, rng: str, rows: list[list[Any]]) -> None: ...
    def batch(self, requests: list[dict]) -> None: ...
    def meta(self) -> dict: ...


class GoogleSheet:
    """Thin wrapper over the Sheets v4 API with a service account (JSON key kept outside the repo)."""

    def __init__(self, spreadsheet_id: str, key_file: str):
        from google.oauth2 import service_account
        from googleapiclient.discovery import build
        creds = service_account.Credentials.from_service_account_file(
            str(Path(key_file).expanduser()), scopes=["https://www.googleapis.com/auth/spreadsheets"])
        self.sid = spreadsheet_id
        self.api = build("sheets", "v4", credentials=creds, cache_discovery=False).spreadsheets()

    def get(self, rng: str) -> list[list[Any]]:
        return self.api.values().get(spreadsheetId=self.sid, range=rng, valueRenderOption="FORMATTED_VALUE"
                                     ).execute().get("values", [])

    def write(self, data: list[tuple[str, list[list[Any]]]]) -> None:
        for i in range(0, len(data), 200):
            body = {"valueInputOption": "USER_ENTERED", "data": [{"range": r, "values": v} for r, v in data[i:i + 200]]}
            self.api.values().batchUpdate(spreadsheetId=self.sid, body=body).execute()

    def append(self, rng: str, rows: list[list[Any]]) -> None:
        if rows:
            self.api.values().append(spreadsheetId=self.sid, range=rng, valueInputOption="USER_ENTERED",
                                     insertDataOption="INSERT_ROWS", body={"values": rows}).execute()

    def batch(self, requests: list[dict]) -> None:
        for i in range(0, len(requests), 400):
            self.api.batchUpdate(spreadsheetId=self.sid, body={"requests": requests[i:i + 400]}).execute()

    def meta(self) -> dict:
        return self.api.get(spreadsheetId=self.sid, fields="sheets(properties,conditionalFormats,protectedRanges,"
                                                            "bandedRanges,charts),namedRanges").execute()


def open_sheet(cfg) -> GoogleSheet:
    return GoogleSheet(cfg.get("sheet.spreadsheet_id"), cfg.get("sheet.service_account_file"))


# ------------------------------------------------------------------ init
def init_sheet(api: SheetAPI, with_samples: bool = True) -> int:
    from .layout import build_layout
    lay = build_layout(api.meta(), with_samples=with_samples)
    api.batch(lay.requests)
    api.write(lay.values)
    return len(lay.requests)


# ------------------------------------------------------------------ read back
def read_leads(api: SheetAPI, db: DB) -> dict[str, int]:
    """lead_id -> sheet row number. Stores team-owned values in team_state (never overwritten by the worker)."""
    rows = api.get(f"{LEADS}!A{FIRST_ROW}:{LAST_COL}")
    pos: dict[str, int] = {}
    for i, r in enumerate(rows):
        lid = (r[0] if r else "").strip()
        if not lid:
            continue
        pos[lid] = FIRST_ROW + i
        team = {k: (r[COL[k]] if COL[k] < len(r) else "") for k in TEAM_KEYS}
        db.x("INSERT OR REPLACE INTO team_state(lead_id, data) VALUES(?,?)", [lid, json.dumps(team, ensure_ascii=False)])
    db.commit()
    return pos


def read_dnc(api: SheetAPI, db: DB) -> int:
    n = 0
    for r in api.get("'Do Not Contact'!A2:C"):
        r = (r + ["", "", ""])[:3]
        for kind, v in (("phone", normalize_phone(r[0]).digits10 if r[0] else ""), ("email", r[1].strip().lower()),
                        ("domain", root_domain(r[2]) if r[2] else "")):
            if v:
                n += db.x("INSERT OR IGNORE INTO dnc(kind, value) VALUES(?,?)", [kind, v]).rowcount
    db.commit()
    return n


def team(db: DB, lead_id: str) -> dict:
    r = db.one("SELECT data FROM team_state WHERE lead_id=?", [lead_id])
    return json.loads(r["data"]) if r else {}


# ------------------------------------------------------------------ lead -> row
def machine_values(lead: dict) -> dict[str, Any]:
    v = {k: lead.get(k) for k in COL if k in lead}
    v["sources"] = "\n".join(jl(lead.get("sources")))
    v["gbp_link"] = f"https://www.google.com/maps/place/?q=place_id:{lead['place_id']}" if lead.get("place_id") else ""
    for k in ("phone", "email"):
        if not lead.get(k):
            v[k] = ""
            v[f"{k}_status"] = lead.get(f"{k}_status") or Contact.NOT_AVAILABLE
    return v


def row_blocks(lead: dict, row: int) -> list[tuple[str, list[list[Any]]]]:
    vals = machine_values(lead)
    out = []
    for s, e in machine_blocks():
        cells = [safe_cell("" if vals.get(c.key) is None else vals.get(c.key)) for c in LEAD_COLUMNS[s:e + 1]]
        out.append((f"{LEADS}!{col_letter(s)}{row}:{col_letter(e)}{row}", [cells]))
    return out


def draft_blocks(lead: dict, row: int, current: dict) -> list[tuple[str, list[list[Any]]]]:
    out = []
    for k in DRAFT_KEYS:
        if lead.get(k) and not str(current.get(k) or "").strip():
            out.append((f"{LEADS}!{col_letter(COL[k])}{row}", [[safe_cell(lead[k])]]))
    return out


# ------------------------------------------------------------------ push
def push(cfg, api: SheetAPI, db: DB, today: date, limit: int | None = None) -> dict[str, int]:
    stats = {"appended": 0, "updated": 0, "drafts": 0, "rejected": 0, "samples_removed": 0}
    pos = read_leads(api, db)
    read_dnc(api, db)
    stats["samples_removed"] = remove_samples(api, pos)
    if stats["samples_removed"]:
        pos = read_leads(api, db)
    next_row = max(pos.values(), default=FIRST_ROW - 1) + 1
    data: list[tuple[str, list[list[Any]]]] = []
    q = ("SELECT * FROM leads WHERE stage='VERIFIED' OR (stage IN ('PUSHED','REJECTED') AND lead_id IS NOT NULL "
         "AND updated_at > COALESCE(pushed_at,'')) ORDER BY score DESC")
    leads = db.all(q)[: limit or None]
    for lead in leads:
        if not lead.get("lead_id"):
            lead["lead_id"] = db.next_lead_id()
            db.update_lead(lead["lead_key"], lead_id=lead["lead_id"])
        row = pos.get(lead["lead_id"])
        if row is None:
            row = next_row
            next_row += 1
            stats["appended"] += 1
        else:
            stats["updated"] += 1
        data += row_blocks(lead, row)
        d = draft_blocks(lead, row, team(db, lead["lead_id"]))
        stats["drafts"] += len(d)
        data += d
    if cfg.dry_run:
        log.info("dry-run: would write %d ranges", len(data))
        return stats
    if data:
        api.write(data)
    now = today.isoformat()
    for lead in leads:
        if lead["stage"] == "REJECTED":     # a pushed lead that failed re-verification: row updated, stays rejected
            db.x("UPDATE leads SET pushed_at=updated_at WHERE lead_key=?", [lead["lead_key"]])
            continue
        db.x("UPDATE leads SET stage='PUSHED', pushed_at=updated_at WHERE lead_key=?", [lead["lead_key"]])
    stats["rejected"] = push_rejected(api, db)
    db.log_stage(now, "pushed", stats["appended"] + stats["updated"])
    db.commit()
    return stats


def remove_samples(api: SheetAPI, pos: dict[str, int]) -> int:
    """SAMPLE-xx demo rows are deleted the first time real leads are pushed."""
    rows = sorted((r for lid, r in pos.items() if lid.startswith("SAMPLE-")), reverse=True)
    if not rows:
        return 0
    from .schema import TAB_ID
    api.batch([{"deleteDimension": {"range": {"sheetId": TAB_ID[LEADS], "dimension": "ROWS", "startIndex": r - 1,
                                              "endIndex": r}}} for r in rows])
    return len(rows)


def push_rejected(api: SheetAPI, db: DB, max_rows: int = 2000) -> int:
    """Duplicates, closed and failed records with their reason. 'Existing Lead ID' is resolved to the WL- id."""
    rows = db.all("SELECT * FROM rejected WHERE pushed=0 AND reason<>? ORDER BY id LIMIT ?", [Reject.NOT_TARGET, max_rows])
    out = []
    for r in rows:
        existing = r["existing_lead_id"] or ""
        if existing and not existing.startswith("WL-"):
            m = db.one("SELECT lead_id FROM leads WHERE lead_key=?", [existing])
            existing = (m or {}).get("lead_id") or f"(not pushed: {existing})"
        out.append([safe_cell(x) for x in (r["at"], r["reason"], r["detail"], existing, r["name"], r["city"], r["phone"],
                                           r["website"], r["source"], r["source_url"])])
    if out:
        api.append(f"Rejected!A2:{col_letter(len(REJECTED_HEADERS) - 1)}", out)
        db.many("UPDATE rejected SET pushed=1 WHERE id=?", [[r["id"]] for r in rows])
    return len(out)


# ------------------------------------------------------------------ stale refresh
def mark_stale(cfg, db: DB, today: date) -> int:
    """Pushed leads not verified for stale_days go back through S2-S5. Won/Lost/DNC leads are left alone."""
    cutoff = (today - timedelta(days=int(cfg.get("verify.stale_days", 90)))).isoformat()
    n = 0
    for lead in db.all("SELECT lead_key, lead_id FROM leads WHERE stage='PUSHED' AND COALESCE(last_verified,'') < ?",
                       [cutoff]):
        if team(db, lead["lead_id"] or "").get("lead_status") in CLOSED_STATUSES:
            continue
        db.update_lead(lead["lead_key"], stage="NEW")
        n += 1
    db.commit()
    return n


def write_settings(cfg, api: SheetAPI, last_run: str) -> None:
    from .layout import setting_rows
    rows = setting_rows()
    pilot = f'{", ".join(cfg.get("pilot.categories", []))} x {", ".join(cfg.get("pilot.cities", []))}'
    budgets = "; ".join(f"{k}: {v}" for k, v in (cfg.get("budgets", {}) or {}).items())
    weights = ", ".join(f"{k}={v}" for k, v in (cfg.get("scoring_weights", {}) or {}).items())
    vals = {"STALE_DAYS": cfg.get("verify.stale_days", 90), "PILOT": pilot, "BUDGETS": budgets, "WEIGHTS": weights,
            "LAST_RUN": last_run}
    api.write([(f"Config!B{rows[k]}", [[safe_cell(v)]]) for k, v in vals.items() if k in rows])
