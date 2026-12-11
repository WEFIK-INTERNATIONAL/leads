"""Daily Report + AI & Cost Usage rows (also written to logs/report-YYYY-MM-DD.txt)."""
from __future__ import annotations

from datetime import date

from .db import DB
from .normalize import safe_cell
from .vocab import Auto


def _ev(db: DB, day: str, stage: str) -> int:
    r = db.one("SELECT COALESCE(SUM(n),0) n FROM stage_events WHERE day=? AND stage=?", [day, stage])
    return int(r["n"]) if r else 0


def daily_row(db: DB, day: date) -> list:
    d = day.isoformat()
    rej = db.all("SELECT reason, COUNT(*) n FROM rejected WHERE substr(at,1,10)=? GROUP BY reason ORDER BY n DESC", [d])
    by_src = db.all("SELECT c.source s, COUNT(*) cand, SUM(l.auto_status=?) ver FROM candidates c LEFT JOIN leads l "
                    "ON l.lead_key=c.lead_key GROUP BY c.source ORDER BY ver DESC", [Auto.VERIFIED])
    by_city = db.all("SELECT city, SUM(auto_status=?) ver FROM leads GROUP BY city ORDER BY ver DESC LIMIT 1", [Auto.VERIFIED])
    ai = db.one("SELECT COUNT(*) n, SUM(cached) c FROM ai_calls WHERE day=?", [d]) or {"n": 0, "c": 0}
    usd = db.one("SELECT COALESCE(SUM(usd),0) u FROM usage WHERE day=?", [d])["u"]
    tasks = db.one("SELECT COUNT(*) n FROM stage_events WHERE day=? AND stage IN ('contacts','audited')", [d])["n"] or 0
    ai_tasks = db.one("SELECT COUNT(DISTINCT task||provider) n FROM ai_calls WHERE day=? AND cached=0", [d])["n"] or 0
    zero_ai = f"{100 * (1 - ai_tasks / tasks):.0f}%" if tasks else "100%"
    return [d, _ev(db, d, "discovered"), _ev(db, d, "merged"), _ev(db, d, "presence"), _ev(db, d, "contacts"),
            _ev(db, d, "audited"), _ev(db, d, "auto_verified"), _ev(db, d, "needs_review"), _ev(db, d, "pushed"),
            sum(r["n"] for r in rej), ", ".join(f"{r['reason']} {r['n']}" for r in rej[:3]),
            ", ".join(f"{r['s']} {r['ver'] or 0}/{r['cand']}" for r in by_src[:3]),
            (by_city[0]["city"] if by_city else ""), zero_ai, ai["n"] or 0, round(usd, 4)]


def usage_rows(cfg, db: DB, day: date) -> list[list]:
    d = day.isoformat()
    rows = []
    for r in db.all("SELECT provider, model, COUNT(*) calls, SUM(tokens_in) ti, SUM(tokens_out) tout, SUM(cached) hits, "
                    "SUM(ok=0) fails, SUM(usd) usd FROM ai_calls WHERE day=? GROUP BY provider, model", [d]):
        rows.append([d, "AI", r["provider"], r["model"], r["calls"], r["ti"] or 0, r["tout"] or 0, r["hits"] or 0,
                     r["fails"] or 0, "", round(r["usd"] or 0, 4)])
    for r in db.all("SELECT api, calls, units, usd FROM usage WHERE day=?", [d]):
        cap = (cfg.get(f"budgets.{r['api']}", {}) or {}).get("daily_calls", "")
        rows.append([d, "API", r["api"], "", r["calls"], r["units"] or 0, 0, 0, 0, cap, round(r["usd"] or 0, 4)])
    return rows


def write(cfg, api, db: DB, day: date) -> None:
    row = daily_row(db, day)
    log_dir = cfg.data_dir.parent / cfg.get("log_dir", "logs") if not str(cfg.get("log_dir", "logs")).startswith("/") \
        else cfg.get("log_dir")
    try:
        from pathlib import Path
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        Path(log_dir, f"report-{day.isoformat()}.txt").write_text("\t".join(str(x) for x in row) + "\n")
    except OSError:
        pass
    if api is None or cfg.dry_run:
        return
    api.append("'Daily Report'!A2:P", [[safe_cell(x) for x in row]])
    u = usage_rows(cfg, db, day)
    if u:
        api.append("'AI & Cost Usage'!A2:K", u)
