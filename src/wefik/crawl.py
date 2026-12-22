"""Polite fetcher: robots.txt (cached), per-host delay, clear User-Agent, page cache, hard host blocklist.

Never fetches Google Maps / Google search pages or Facebook/Instagram pages (terms + hard rule).
No logins, no captcha handling, no cookies carried between sites.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

from .db import DB
from .normalize import host_of

BLOCKED_DOMAINS = ("goo.gl", "g.page", "facebook.com", "fb.com", "fb.me", "instagram.com")
ROBOTS_TTL_DAYS = 7
PAGE_TTL_DAYS = 30
FAILED_PAGE_TTL_DAYS = 1                # a bad day for a website must not follow it around for a month
REFUSED = {401, 403, 406, 429, 451}     # the site answered but does not want bots: it works, we just may not look


def is_blocked(url: str) -> bool:
    """Google properties (Maps, search, business.site redirects) and Facebook/Instagram are never fetched."""
    h = host_of(url)
    if not h:
        return True
    if h.startswith("google.") or ".google." in "." + h:
        return True
    return any(h == d or h.endswith("." + d) for d in BLOCKED_DOMAINS)


class BlockedRedirect(httpx.RequestError):
    """A page tried to send us to a host we never fetch."""


async def _refuse_blocked_hosts(request: httpx.Request) -> None:
    """Runs before every request, including each redirect hop, so a redirect cannot get around the blocklist."""
    if is_blocked(str(request.url)):
        raise BlockedRedirect(str(request.url), request=request)


@dataclass
class Page:
    url: str
    final_url: str = ""
    status: int = 0
    ms: int = 0
    ssl_ok: int | None = None
    html: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 400 and not self.error

    @property
    def refused(self) -> bool:
        """We were not allowed to look (robots.txt, policy, 403...). That says nothing about whether the site works."""
        return self.status in REFUSED or self.error.startswith("Blocked by")

    @property
    def may_recover(self) -> bool:
        """Timeouts, connection problems and server errors deserve a second look."""
        return not self.ok and not self.refused and (self.status == 0 or self.status >= 500)


class Fetcher:
    def __init__(self, cfg, db: DB, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg, self.db = cfg, db
        self.delay = float(cfg.get("crawl.per_host_delay_seconds", 2.0))
        self.respect_robots = bool(cfg.get("crawl.respect_robots", True))
        self.sem = asyncio.Semaphore(int(cfg.get("crawl.concurrency", 8)))
        self._host_locks: dict[str, asyncio.Lock] = {}
        self._last: dict[str, float] = {}
        self.client = httpx.AsyncClient(
            headers={"User-Agent": cfg.user_agent, "Accept-Language": "en-IN,en;q=0.8"},
            timeout=float(cfg.get("crawl.timeout_seconds", 20)), follow_redirects=True,
            max_redirects=int(cfg.get("crawl.max_redirects", 8)), transport=transport,
            event_hooks={"request": [_refuse_blocked_hosts]})
        self.requests_made = 0

    async def close(self) -> None:
        await self.client.aclose()

    async def _polite(self, host: str):
        lock = self._host_locks.setdefault(host, asyncio.Lock())
        await lock.acquire()
        wait = self._last.get(host, 0) + self.delay - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        return lock

    def _done(self, host: str, lock: asyncio.Lock) -> None:
        self._last[host] = time.monotonic()
        lock.release()

    # ------------------------------------------------------------ robots
    async def allowed(self, url: str) -> bool:
        if is_blocked(url):
            return False
        if not self.respect_robots:
            return True
        p = urlparse(url)
        host = p.netloc.lower()
        row = self.db.one("SELECT body, fetched_at FROM robots WHERE host=?", [host])
        fresh = row and datetime.fromisoformat(row["fetched_at"]) > datetime.now() - timedelta(days=ROBOTS_TTL_DAYS)
        if not fresh:
            body = ""
            lock = await self._polite(host)
            try:
                r = await self.client.get(f"{p.scheme}://{host}/robots.txt")
                self.requests_made += 1
                if r.status_code in (401, 403):
                    body = "User-agent: *\nDisallow: /"      # access-restricted robots = stay out
                elif r.status_code < 400:
                    body = r.text[:200_000]
            except httpx.HTTPError:
                body = ""                                  # unreachable robots.txt = no restrictions stated
            finally:
                self._done(host, lock)
            self.db.x("INSERT OR REPLACE INTO robots(host, body, fetched_at) VALUES(?,?,?)",
                      [host, body, datetime.now().isoformat(timespec="seconds")])
            row = {"body": body}
        rp = RobotFileParser()
        rp.parse((row["body"] or "").splitlines())
        return rp.can_fetch(self.cfg.user_agent.split("/")[0], url) and rp.can_fetch("*", url)

    # ------------------------------------------------------------ pages
    async def get(self, url: str, use_cache: bool = True) -> Page:
        if use_cache:
            row = self.db.one("SELECT * FROM pages WHERE url=?", [url])
            if row:
                pg = Page(url, row["final_url"] or "", row["status"] or 0, row["ms"] or 0, row["ssl_ok"],
                          row["html"] or "", row["error"] or "")
                ttl = timedelta(days=PAGE_TTL_DAYS if pg.ok else FAILED_PAGE_TTL_DAYS)
                if datetime.fromisoformat(row["fetched_at"]) > datetime.now() - ttl:
                    return pg
        if not await self.allowed(url):
            pg = Page(url, error="Blocked by robots.txt or by policy (no Google Maps / Facebook scraping)")
            self._store(pg)
            return pg
        host = urlparse(url).netloc.lower()
        async with self.sem:
            lock = await self._polite(host)
            t0 = time.monotonic()
            try:
                r = await self.client.get(url)
                self.requests_made += 1
                ctype = r.headers.get("content-type", "")
                html = r.text[:1_500_000] if ("html" in ctype or not ctype) else ""
                pg = Page(url, str(r.url), r.status_code, int((time.monotonic() - t0) * 1000),
                          1 if str(r.url).startswith("https://") else 0, html)
            except BlockedRedirect as e:
                pg = Page(url, final_url=str(e), error="Blocked by policy: redirects to a site we never fetch")
            except httpx.ConnectError as e:
                ssl_bad = "SSL" in str(e) or "CERTIFICATE" in str(e).upper()
                pg = Page(url, error=("SSL certificate problem: " if ssl_bad else "Could not connect: ") + str(e)[:150],
                          ssl_ok=0 if ssl_bad else None, ms=int((time.monotonic() - t0) * 1000))
            except httpx.HTTPError as e:
                pg = Page(url, error=f"{type(e).__name__}: {str(e)[:150]}", ms=int((time.monotonic() - t0) * 1000))
            finally:
                self._done(host, lock)
        self._store(pg)
        return pg

    async def head_ok(self, url: str) -> tuple[bool, int, str]:
        """Link check: HEAD, then GET if HEAD is refused. Returns (ok, status, note)."""
        if is_blocked(url):
            return True, 0, "not checked (policy)"
        if not await self.allowed(url):
            return True, 0, "not checked (robots.txt)"
        host = urlparse(url).netloc.lower()
        async with self.sem:
            lock = await self._polite(host)
            try:
                r = await self.client.head(url)
                if r.status_code >= 400:              # many servers answer HEAD wrongly
                    r = await self.client.get(url)
                self.requests_made += 1
                if r.status_code in REFUSED:
                    return True, r.status_code, "not checked (the site refuses bots)"
                return r.status_code < 400, r.status_code, ""
            except BlockedRedirect:
                return True, 0, "not checked (policy)"
            except httpx.HTTPError as e:
                return False, 0, type(e).__name__
            finally:
                self._done(host, lock)

    def _store(self, pg: Page) -> None:
        self.db.x("INSERT OR REPLACE INTO pages(url, final_url, status, ms, ssl_ok, text, html, error, fetched_at) "
                  "VALUES(?,?,?,?,?,?,?,?,?)", [pg.url, pg.final_url, pg.status, pg.ms, pg.ssl_ok, "", pg.html, pg.error,
                                                datetime.now().isoformat(timespec="seconds")])


def same_site(a: str, b: str) -> bool:
    return host_of(a) == host_of(b)


def absolutize(base: str, href: str) -> str:
    try:
        return urljoin(base, href)
    except ValueError:
        return ""
