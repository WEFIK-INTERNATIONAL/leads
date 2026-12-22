"""One worker run: S0 import -> S1 dedupe -> S2..S6 -> S7 push -> S8 drafts -> report.

Each stage works on leads in the stage before it, in pilot cities/categories only, with a per-run limit so a run
always finishes. Re-running is safe: every stage is idempotent and resumes where the last run stopped.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date
from pathlib import Path

from .budget import Budget
from .crawl import Fetcher
from .db import DB

log = logging.getLogger("wefik")
STAGES = ["import", "dedupe", "presence", "extract", "audit", "verify", "score", "places", "push", "drafts", "report"]


def pilot_filter(cfg) -> tuple[str, list]:
    cats, cities = cfg.get("pilot.categories", []), cfg.get("pilot.cities", [])
    sql = f" AND category IN ({','.join('?' * len(cats))}) AND city IN ({','.join('?' * len(cities))})"
    return sql, [*cats, *cities]


def run_import(cfg, db: DB, today: date, cities: list[str]) -> dict:
    from .sources import foursquare, osm, overture
    from .stages.ingest import import_candidates
    out = {}
    cache = cfg.data_dir / "sources"
    for city in cities:
        if cfg.get("sources.overture.enabled", True):
            try:
                pq = overture.download_city(cfg, city, cache)
                out[f"overture:{city}"] = import_candidates(db, overture.iter_candidates(cfg, city, pq), today.isoformat())
            except Exception as e:                                  # one source failing never stops the run
                log.warning("overture %s failed: %s", city, e)
        if cfg.get("sources.foursquare.enabled", True) and cfg.secret("HF_TOKEN"):
            try:
                rows = foursquare.fetch(cfg, city)
                out[f"foursquare:{city}"] = import_candidates(db, foursquare.iter_candidates(cfg, city, rows,
                                                                                         today.isoformat()), today.isoformat())
            except Exception as e:
                log.warning("foursquare %s failed: %s", city, e)
        if cfg.get("sources.osm.enabled", True):
            try:
                els = osm.fetch(cfg, city)
                out[f"osm:{city}"] = import_candidates(db, osm.iter_candidates(cfg, city, els), today.isoformat())
            except Exception as e:
                log.warning("osm %s failed: %s", city, e)
    return out


async def _each(db: DB, leads: list[dict], fn, concurrency: int) -> int:
    sem = asyncio.Semaphore(concurrency)
    done = 0

    async def one(lead):
        nonlocal done
        async with sem:
            try:
                await fn(lead)
                done += 1
            except Exception as e:      # a single bad site never stops the stage
                log.warning("lead %s failed: %s", lead["lead_key"], e)
                # Leads that keep failing go to the back of the queue instead of using up every run's limit.
                db.x("UPDATE leads SET fail_count=COALESCE(fail_count,0)+1 WHERE lead_key=?", [lead["lead_key"]])

    await asyncio.gather(*(one(lead) for lead in leads))
    return done


async def run(cfg, stages: list[str] | None = None, limit: int = 200, today: date | None = None,
              db: DB | None = None, sheet=None, router=None, transport=None) -> dict:
    from .stages import audit, drafts, extract, presence, score, verify
    from .stages.ingest import dedupe
    today = today or date.today()
    day = today.isoformat()
    stages = stages or STAGES
    db = db or DB(cfg.data_dir / "wefik.sqlite")
    budget = Budget(cfg, db, today)
    fetcher = Fetcher(cfg, db, transport=transport)
    conc = int(cfg.get("crawl.concurrency", 8))
    where, params = pilot_filter(cfg)
    stats: dict = {}

    def pick(stage: str) -> list[dict]:
        return db.all(f"SELECT * FROM leads WHERE stage=? {where} ORDER BY COALESCE(fail_count,0), date_found LIMIT ?", [stage, *params, limit])

    try:
        if "import" in stages:
            stats["import"] = run_import(cfg, db, today, cfg.get("pilot.cities", []))
        if "dedupe" in stages:
            stats["dedupe"] = {c: dedupe(db, cfg, c, cfg.get("pilot.categories", []), day)
                               for c in cfg.get("pilot.cities", [])}
        if sheet is not None and "push" in stages:
            from .sheet import sync
            sync.read_leads(sheet, db)
            sync.read_dnc(sheet, db)
            stats["stale"] = sync.mark_stale(cfg, db, today)
        if "presence" in stages:
            n = await _each(db, pick("NEW"), lambda l: presence.check_lead(cfg, db, fetcher, budget, l, day), conc)
            db.log_stage(day, "presence", n); db.commit(); stats["presence"] = n
        if "extract" in stages:
            n = await _each(db, pick("PRESENCE"), lambda l: extract.extract_lead(cfg, db, fetcher, l, router), conc)
            db.log_stage(day, "contacts", n); db.commit(); stats["extract"] = n
        if "audit" in stages:
            n = await _each(db, pick("CONTACTS"), lambda l: audit.audit_lead(cfg, db, fetcher, budget, l, today), conc)
            db.log_stage(day, "audited", n); db.commit(); stats["audit"] = n
        if "verify" in stages:
            n = await _each(db, pick("AUDITED"), lambda l: verify.verify_lead(cfg, db, budget, l, today), conc)
            db.commit(); stats["verify"] = n
        if "score" in stages:
            stats["score"] = score.score_all(cfg, db)
        if "places" in stages and cfg.secret("GOOGLE_PLACES_API_KEY"):
            import httpx
            top = int(cfg.get("verify.places_live_check_top_n", 50))
            cands = db.all(f"SELECT * FROM leads WHERE stage='VERIFIED' AND COALESCE(place_id,'')='' {where} "
                           "ORDER BY score DESC LIMIT ?", [*params, top])
            async with httpx.AsyncClient(timeout=20) as pc:
                await _each(db, cands, lambda l: verify.verify_lead(cfg, db, budget, l, today, places_client=pc), 1)
            stats["places"] = len(cands)
            score.score_all(cfg, db)
        for status, ev in (("Auto-Verified", "auto_verified"), ("Needs human review", "needs_review")):
            r = db.one("SELECT COUNT(*) n FROM leads WHERE stage='VERIFIED' AND auto_status=?", [status])
            db.log_stage(day, ev, r["n"] if r else 0)
        if "drafts" in stages:
            stats["drafts"] = await drafts.draft_all(cfg, db, router)
        if "push" in stages and sheet is not None:
            from .sheet import sync
            stats["push"] = sync.push(cfg, sheet, db, today)
            sync.write_settings(cfg, sheet, day)
        if "report" in stages:
            from . import report
            report.write(cfg, sheet, db, today)
        db.commit()
    finally:
        await fetcher.close()
    stats["http_requests"] = fetcher.requests_made
    if budget.would_call:
        stats["dry_run_would_call"] = budget.would_call
    return stats


def setup_logging(cfg) -> Path:
    log_dir = Path(cfg.get("log_dir", "logs"))
    if not log_dir.is_absolute():
        log_dir = cfg.data_dir.parent / log_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    f = log_dir / f"worker-{date.today().isoformat()}.log"
    logging.basicConfig(filename=f, level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    return f
