"""Hard daily/monthly caps for paid or rate-limited APIs, plus dry-run.

Every paid call asks `allow()` first and calls `spend()` after. When a cap is hit the API is paused until the
next day (or month), the stage stops cleanly, and the pause shows up in the Daily Report.
In dry-run mode `allow()` always answers False and records what *would* have been called.
"""
from __future__ import annotations

from datetime import date, datetime

from .db import DB


class Budget:
    def __init__(self, cfg, db: DB, today: date | None = None):
        self.cfg, self.db = cfg, db
        self.today = today or date.today()
        self.would_call: dict[str, int] = {}

    @property
    def day(self) -> str:
        return self.today.isoformat()

    @property
    def month(self) -> str:
        return self.today.strftime("%Y-%m")

    def caps(self, api: str) -> dict:
        return self.cfg.get(f"budgets.{api}", {}) or {}

    def used(self, api: str, period: str) -> dict:
        like = self.day if period == "day" else self.month + "-%"
        op = "=" if period == "day" else "LIKE"
        r = self.db.one(f"SELECT COALESCE(SUM(calls),0) calls, COALESCE(SUM(usd),0) usd, COALESCE(SUM(units),0) units "
                        f"FROM usage WHERE api=? AND day {op} ?", [api, like])
        return r or {"calls": 0, "usd": 0, "units": 0}

    def paused(self, api: str) -> str:
        r = self.db.one("SELECT until, reason FROM pauses WHERE api=?", [api])
        if r and r["until"] >= self.day:
            return r["reason"]
        return ""

    def allow(self, api: str, calls: int = 1) -> bool:
        if self.cfg.dry_run:
            self.would_call[api] = self.would_call.get(api, 0) + calls
            return False
        if self.paused(api):
            return False
        c = self.caps(api)
        d, m = self.used(api, "day"), self.used(api, "month")
        per = float(c.get("usd_per_call", 0) or 0)
        checks = [
            ("daily_calls", d["calls"] + calls, "day"), ("monthly_calls", m["calls"] + calls, "month"),
            ("daily_usd", d["usd"] + per * calls, "day"), ("monthly_usd", m["usd"] + per * calls, "month"),
            ("daily_tokens", d["units"], "day"),
        ]
        for key, value, period in checks:
            cap = c.get(key)
            if cap is not None and value > float(cap):
                self.pause(api, period, f"{key} cap {cap} reached")
                return False
        return True

    def spend(self, api: str, calls: int = 1, units: float = 0, usd: float | None = None) -> None:
        if usd is None:
            usd = float(self.caps(api).get("usd_per_call", 0) or 0) * calls
        self.db.x("INSERT INTO usage(day, api, calls, units, usd) VALUES(?,?,?,?,?) ON CONFLICT(day, api) DO UPDATE SET "
                  "calls=calls+excluded.calls, units=units+excluded.units, usd=usd+excluded.usd",
                  [self.day, api, calls, units, usd])

    def pause(self, api: str, period: str, reason: str) -> None:
        if period == "day":
            until = self.day
        else:
            nxt = date(self.today.year + (self.today.month == 12), self.today.month % 12 + 1, 1)
            until = date.fromordinal(nxt.toordinal() - 1).isoformat()
        self.db.x("INSERT OR REPLACE INTO pauses(api, until, reason) VALUES(?,?,?)", [api, until, reason])
        self.db.x("INSERT INTO stage_events VALUES (?,?,?,?,?,?)", [self.day, f"PAUSED {api}: {reason}", "", "", "", 1])


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")
