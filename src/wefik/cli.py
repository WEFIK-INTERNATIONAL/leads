"""Command line.

  wefik sheet init [--no-samples]      build/repair every tab, format, validation and protection
  wefik run [--dry-run] [--limit N]    one full worker run (what cron/systemd calls)
  wefik stage NAME [--limit N]         run one stage (import, dedupe, presence, extract, audit, verify, score,
                                       places, push, drafts, report)
  wefik status                         counts per stage (short)
Output is kept short on purpose; details go to logs/worker-YYYY-MM-DD.log.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

from .config import load_config


def _sheet(cfg):
    from .sheet.sync import open_sheet
    try:
        return open_sheet(cfg)
    except Exception as e:  # noqa: BLE001
        print(f"Sheet not available ({type(e).__name__}): set sheet.service_account_file. Continuing without Sheet.")
        return None


def _router(cfg, db, sheet):
    from .ai.router import Router
    claude_sheet = False
    if sheet is not None:
        try:
            from .sheet.layout import setting_rows
            v = sheet.get(f"Config!B{setting_rows()['CLAUDE_ENABLED']}")
            claude_sheet = bool(v and str(v[0][0]).upper() == "TRUE")
        except Exception:  # noqa: BLE001
            claude_sheet = False
    return Router(cfg, db, sheet_claude_enabled=claude_sheet)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="wefik")
    ap.add_argument("--config", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sheet"); s.add_argument("action", choices=["init"]); s.add_argument("--no-samples", action="store_true")
    r = sub.add_parser("run"); r.add_argument("--dry-run", action="store_true"); r.add_argument("--limit", type=int, default=200)
    st = sub.add_parser("stage"); st.add_argument("name"); st.add_argument("--limit", type=int, default=200)
    st.add_argument("--dry-run", action="store_true")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    if getattr(a, "dry_run", False):
        cfg.raw["dry_run"] = True

    from .db import DB
    from .pipeline import STAGES, run, setup_logging
    logf = setup_logging(cfg)

    if a.cmd == "sheet":
        from .sheet.sync import init_sheet, open_sheet
        n = init_sheet(open_sheet(cfg), with_samples=not a.no_samples)
        print(f"Sheet initialised: {n} formatting requests applied.")
        return 0
    db = DB(cfg.data_dir / "wefik.sqlite")
    if a.cmd == "status":
        for row in db.all("SELECT stage, COUNT(*) n FROM leads GROUP BY stage ORDER BY n DESC"):
            print(f"{row['stage']:<10} {row['n']}")
        return 0
    if a.cmd == "stage" and a.name not in STAGES:
        print(f"Unknown stage. Choose from: {', '.join(STAGES)}")
        return 2
    sheet = _sheet(cfg) if (a.cmd == "run" or a.name in ("push", "report")) else None
    router = _router(cfg, db, sheet)
    stages = None if a.cmd == "run" else [a.name]
    try:
        stats = asyncio.run(run(cfg, stages, a.limit, db=db, sheet=sheet, router=router))
    finally:
        asyncio.run(router.close())
    short = {k: v for k, v in stats.items() if not isinstance(v, dict) or len(json.dumps(v)) < 200}
    print(json.dumps(short, default=str)[:600])
    print(f"Log: {logf}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
