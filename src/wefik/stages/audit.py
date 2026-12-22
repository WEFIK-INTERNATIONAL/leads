"""S4 website audit. Each issue is a measured fact with its own evidence string.

Checks: Lighthouse performance/SEO (if installed, daily cap), up to 15 broken links, HTTPS/SSL, mobile viewport,
<title>, meta description, CMS version (generator tag), copyright year, response time.
Lead type: A = no website (confirmed or not), B = official site with >= min_issues_for_type_b issues.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
from datetime import date
from html.parser import HTMLParser

from ..budget import Budget
from ..crawl import Fetcher, same_site
from ..db import DB
from ..vocab import LeadType, Web
from .extract import links_of

log = logging.getLogger(__name__)


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)


class _MetaTags(HTMLParser):
    """name -> content of every <meta name=...>, whatever the attribute order or quoting."""

    def __init__(self) -> None:
        super().__init__()
        self.found: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta" and a.get("name"):
            self.found.setdefault(a["name"].strip().lower(), a.get("content") or "")


def meta_tags(html: str) -> dict[str, str]:
    p = _MetaTags()
    p.feed(html or "")
    return p.found


def static_checks(cfg, html: str, url: str, ms: int, today: date) -> list[tuple[str, str]]:
    """[(issue, evidence)] from the homepage HTML alone (pure function, unit-tested)."""
    issues: list[tuple[str, str]] = []
    if url.startswith("http://"):
        issues.append(("No HTTPS", f"Site served over plain http: {url}"))
    meta = meta_tags(html)
    if "viewport" not in meta:
        issues.append(("Not mobile-friendly (no viewport tag)", "No <meta name=\"viewport\"> in the homepage HTML"))
    t = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
    if not t or not t.group(1).strip():
        issues.append(("Missing page title", "Homepage has no <title>"))
    if len(meta.get("description", "").strip()) < 10:
        issues.append(("Missing meta description", "No <meta name=\"description\"> with content"))
    gen = meta.get("generator", "")
    if gen:
        for cms, minv in (cfg.get("audit.min_versions", {}) or {}).items():
            m = re.search(cms + r"\s*([\d.]+)", gen, re.I)
            if m and _ver(m.group(1)) < _ver(str(minv)):
                issues.append((f"Outdated {cms} {m.group(1)}", f'generator tag: "{gen}" (current minimum {minv})'))
    years = [int(y) for y in re.findall(r"(?:©|&copy;|copyright)\s*(?:\d{4}\s*[-–]\s*)?((?:19|20)\d{2})", html, re.I)]
    if years and max(years) <= today.year - int(cfg.get("audit.old_copyright_years", 2)):
        issues.append((f"Copyright year {max(years)}", f"Footer shows © {max(years)}"))
    if ms and ms > int(cfg.get("audit.slow_ms", 4000)):
        issues.append((f"Slow response ({ms / 1000:.1f}s)", f"Homepage took {ms} ms to load"))
    return issues


async def broken_links(cfg, fetcher: Fetcher, base: str, html: str) -> list[tuple[str, str]]:
    maxn = int(cfg.get("audit.max_links", 15))
    urls = []
    for u, _ in links_of(base, html):
        if u not in urls and same_site(u, base):
            urls.append(u)
        if len(urls) >= maxn:
            break
    bad = []
    for u in urls:
        ok, status, _ = await fetcher.head_ok(u)
        if not ok:
            bad.append(f"{u} ({status or 'no response'})")
    if bad:
        return [(f"{len(bad)} broken link(s) of {len(urls)} checked", "; ".join(bad[:5]))]
    return []


async def lighthouse(cfg, budget: Budget, url: str) -> list[tuple[str, str]]:
    if not cfg.get("audit.lighthouse", True) or not shutil.which("lighthouse"):
        return []
    caps = {"daily_calls": cfg.get("audit.lighthouse_daily_cap", 150)}
    used = budget.used("lighthouse", "day")["calls"]
    if cfg.dry_run or used >= caps["daily_calls"]:
        return []
    proc = await asyncio.create_subprocess_exec(
        "lighthouse", url, "--quiet", "--output=json", "--output-path=stdout", "--only-categories=performance,seo",
        "--chrome-flags=--headless=new --no-sandbox", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=120)
    except asyncio.TimeoutError:
        proc.kill()
        return []
    budget.spend("lighthouse", usd=0)
    try:
        cats = json.loads(out)["categories"]
    except (ValueError, KeyError):
        return []
    res = []
    perf = round((cats.get("performance", {}).get("score") or 0) * 100)
    seo = round((cats.get("seo", {}).get("score") or 0) * 100)
    if perf < int(cfg.get("audit.perf_threshold", 50)):
        res.append((f"Low mobile performance score {perf}/100", f"Lighthouse performance {perf} on {url}"))
    if seo < int(cfg.get("audit.seo_threshold", 80)):
        res.append((f"Low SEO score {seo}/100", f"Lighthouse SEO {seo} on {url}"))
    return res


async def audit_lead(cfg, db: DB, fetcher: Fetcher, budget: Budget, lead: dict, today: date) -> dict:
    ws = lead.get("website_status")
    upd: dict = {"stage": "AUDITED"}
    if ws == Web.OFFICIAL and lead.get("website"):
        pg = await fetcher.get(lead["website"])
        if not pg.ok or not pg.html:        # nothing was measured, so nothing may be claimed
            raise RuntimeError(f"homepage not available for the audit: {pg.error or pg.status}")
        issues = static_checks(cfg, pg.html, pg.final_url or lead["website"], pg.ms, today)
        issues += await broken_links(cfg, fetcher, pg.final_url or lead["website"], pg.html)
        issues += await lighthouse(cfg, budget, pg.final_url or lead["website"])
        upd["issues"] = "\n".join(f"• {i}" for i, _ in issues)
        upd["issue_evidence"] = "\n".join(f"• {e}" for _, e in issues)
        upd["lead_type"] = LeadType.B if len(issues) >= int(cfg.get("audit.min_issues_for_type_b", 1)) else LeadType.NONE
        upd["service"] = "Website redesign" if len(issues) >= 3 else ("Speed and mobile fix" if issues else "")
    elif ws == Web.BROKEN:
        upd.update(lead_type=LeadType.B, service="Website redesign",
                   issues=lead.get("issues") or "• Website not loading",
                   issue_evidence=lead.get("issues") or "Homepage did not load")
    elif ws == Web.NOT_CHECKED:
        upd.update(lead_type=LeadType.NONE, service="", issues="", issue_evidence="")
    elif ws == Web.NONE_CONFIRMED:
        upd.update(lead_type=LeadType.A, service="New website", issues="", issue_evidence="")
    else:   # social/directory only, or not fully confirmed
        upd.update(lead_type=LeadType.A_UNCONFIRMED if ws != Web.SOCIAL_ONLY else LeadType.A, service="New website",
                   issues="", issue_evidence="")
    db.update_lead(lead["lead_key"], **upd)
    return upd
