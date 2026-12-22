"""S2 website presence.

For each NEW lead:
  1. Websites already in the open datasets are classified (official / social / directory).
  2. An official site is fetched (robots.txt respected). Reachable -> "Official site found"; not reachable twice in a
     row -> "Site not working"; it refuses bots (robots.txt, 403, 429) -> "Not checked", because it may work fine.
  3. Only social / directory links -> "Directory or social only".
  4. No website at all -> a budget-capped Brave web search for "<name> <city>". A result counts as the official
     site only if its page names the business AND shows the same phone or the same city. If the search ran and found
     nothing -> "No official website (confirmed)". If it could not run (no key, cap, dry-run) ->
     "No website in dataset (not fully confirmed)".
Social links are taken only from open datasets or the business's own site; Facebook/Instagram pages are never fetched.
"""
from __future__ import annotations

import logging
import re

import httpx
from rapidfuzz import fuzz

from ..budget import Budget
from ..crawl import Fetcher, is_blocked
from ..db import DB, jl
from ..normalize import classify_url, normalize_phone, normalize_url, social_kind, squash, visible_text
from ..vocab import Web
from .ingest import lead_candidates

log = logging.getLogger(__name__)
BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"


def dataset_links(cands: list[dict]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"official": [], "social": [], "directory": []}
    for c in cands:
        for u in jl(c["websites"]) + jl(c["socials"]):
            u = normalize_url(str(u))
            k = classify_url(u)
            if k in out and u not in out[k]:
                out[k].append(u)
    return out


def page_matches_business(html: str, name: str, city: str, phones: list[str]) -> tuple[bool, str]:
    """A search result is accepted as the official site only with on-page proof. Returns (ok, snippet)."""
    text = visible_text(html)
    low = squash(text)
    nm = squash(name)
    if not nm or fuzz.partial_ratio(nm, low) < 90:
        return False, ""
    digits = re.sub(r"\D", "", text)
    for p in phones:
        d = normalize_phone(p).digits10
        if d and d in digits:
            i = text.find(d[-4:])
            return True, text[max(0, i - 60): i + 20].strip()
    if city and squash(city) in low:
        i = low.find(squash(city))
        return True, text[max(0, i - 80): i + 40].strip()
    return False, ""


async def brave_search(cfg, budget: Budget, query: str, client: httpx.AsyncClient | None = None) -> list[dict] | None:
    """None = search not run (no key / cap / dry-run). [] = ran, no results."""
    key = cfg.secret("BRAVE_SEARCH_API_KEY")
    if not key or not budget.allow("brave_search"):
        return None
    own = client is None
    client = client or httpx.AsyncClient(timeout=20)
    try:
        r = await client.get(BRAVE_URL, params={"q": query, "count": 10, "country": "IN", "safesearch": "strict"},
                             headers={"X-Subscription-Token": key, "Accept": "application/json"})
        budget.spend("brave_search")
        if r.status_code == 429:
            budget.pause("brave_search", "day", "HTTP 429 from Brave")
            return None
        r.raise_for_status()
        return [{"url": w.get("url", ""), "title": w.get("title", "")} for w in r.json().get("web", {}).get("results", [])]
    except httpx.HTTPError as e:
        log.warning("brave search failed: %s", e)
        return None
    finally:
        if own:
            await client.aclose()


async def check_lead(cfg, db: DB, fetcher: Fetcher, budget: Budget, lead: dict, today: str,
                     search_client: httpx.AsyncClient | None = None) -> dict:
    cands = lead_candidates(db, lead["lead_key"])
    links = dataset_links(cands)
    phones = [p for c in cands for p in jl(c["phones"])]
    upd: dict = {"website_checked": today, "stage": "PRESENCE"}
    for s in links["social"]:
        k = social_kind(s)
        if k in ("facebook", "instagram") and not upd.get(k):
            upd[k] = s                                 # from an open dataset: allowed, never fetched
    for site in links["official"]:
        if is_blocked(site):
            continue
        pg = await fetcher.get(site)
        if pg.may_recover:
            pg = await fetcher.get(site, use_cache=False)     # never call a site broken after one bad answer
        if pg.ok and pg.html:
            upd.update(website=pg.final_url or site, website_status=Web.OFFICIAL, issues="")
            db.update_lead(lead["lead_key"], **upd)
            return upd
        if pg.refused and pg.final_url and classify_url(pg.final_url) == "social":
            links["social"].append(pg.final_url)              # the "website" only forwards to a social page
            k = social_kind(pg.final_url)
            if k in ("facebook", "instagram"):
                upd.setdefault(k, pg.final_url)
        elif pg.ok or pg.refused:
            upd.update(website=site, website_status=Web.NOT_CHECKED, issues="")
        elif upd.get("website_status") != Web.NOT_CHECKED:
            upd.update(website=site, website_status=Web.BROKEN, issues=f"Website not loading: {pg.error or pg.status}")
    if upd.get("website_status") in (Web.BROKEN, Web.NOT_CHECKED):
        db.update_lead(lead["lead_key"], **upd)
        return upd
    if links["social"] or links["directory"]:
        upd["website_status"] = Web.SOCIAL_ONLY
    results = await brave_search(cfg, budget, f'"{lead["name"]}" {lead["city"]}', search_client)
    if results is None:
        upd.setdefault("website_status", Web.NONE_UNCONFIRMED)
        db.update_lead(lead["lead_key"], **upd)
        return upd
    for res in results[:5]:
        u = res["url"]
        if classify_url(u) != "official" or is_blocked(u):
            continue
        pg = await fetcher.get(u)
        ok, snip = page_matches_business(pg.html, lead["name"], lead["city"], phones) if pg.ok else (False, "")
        if ok:
            db.x("INSERT INTO evidence(lead_key, field, value, source_url, snippet, method, verified) "
                 "VALUES(?,?,?,?,?,?,1)", [lead["lead_key"], "website", pg.final_url or u, pg.final_url or u, snip,
                                          "search + on-page match"])
            upd.update(website=pg.final_url or u, website_status=Web.OFFICIAL)
            db.update_lead(lead["lead_key"], **upd)
            return upd
    if upd.get("website_status") != Web.SOCIAL_ONLY:
        upd["website_status"] = Web.NONE_CONFIRMED
    db.update_lead(lead["lead_key"], **upd)
    return upd
