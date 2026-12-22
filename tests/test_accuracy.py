"""Regressions for claims that were not true: a site we may not read is not a broken site, a slow DNS answer is not an
invalid email, and a page that has a description must never be reported as missing one."""
import asyncio

import dns.exception
import dns.resolver
import httpx
import pytest
from conftest import TODAY, cand
from wefik.crawl import Fetcher
from wefik.pipeline import run
from wefik.stages import verify
from wefik.stages.audit import static_checks
from wefik.stages.ingest import dedupe, import_candidates
from wefik.vocab import LeadType, Web

REAL_HAS_MX = verify.has_mx
HTML = {"content-type": "text/html"}


def lead_after(cfg, db, handler, site="https://shop.example.in/"):
    import_candidates(db, [cand("x", "Lotus Salon", phones=["+91 98765 43210"], websites=[site])], TODAY.isoformat())
    dedupe(db, cfg, "Pune", ["Salons & Beauty"], TODAY.isoformat())
    asyncio.run(run(cfg, ["presence", "extract", "audit"], today=TODAY, db=db, transport=httpx.MockTransport(handler)))
    return db.one("SELECT * FROM leads")


@pytest.mark.parametrize("robots,status", [("User-agent: *\nDisallow: /", 200), ("", 403), ("", 429)])
def test_a_site_that_refuses_bots_is_not_called_broken(cfg, db, robots, status):
    def h(req):
        return httpx.Response(200, text=robots) if req.url.path == "/robots.txt" else httpx.Response(status, text="no")
    lead = lead_after(cfg, db, h)
    assert lead["website_status"] == Web.NOT_CHECKED
    assert lead["website"] == "https://shop.example.in/"
    assert lead["lead_type"] == LeadType.NONE and not lead["issues"]


def test_one_failed_load_is_checked_again(cfg, db):
    seen = []

    def h(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        seen.append(1)
        if len(seen) == 1:
            raise httpx.ReadTimeout("slow", request=req)
        return httpx.Response(200, text="<html><title>Lotus</title></html>", headers=HTML)
    assert lead_after(cfg, db, h)["website_status"] == Web.OFFICIAL


def test_a_dead_site_is_still_reported(cfg, db):
    def h(req):
        raise httpx.ConnectError("name not known", request=req)
    assert lead_after(cfg, db, h)["website_status"] == Web.BROKEN


def test_redirect_to_facebook_is_never_followed(cfg, db):
    calls = []

    def h(req):
        calls.append(req.url.host)
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(302, headers={"location": "https://www.facebook.com/lotus"})
    lead = lead_after(cfg, db, h)
    assert "www.facebook.com" not in calls
    assert lead["website_status"] == Web.SOCIAL_ONLY


def test_failed_pages_are_not_cached_for_a_month(cfg, db):
    answers = iter([httpx.Response(500), httpx.Response(200, text="<html>ok</html>", headers=HTML)])

    def h(req):
        return httpx.Response(404) if req.url.path == "/robots.txt" else next(answers)

    async def go():
        f = Fetcher(cfg, db, transport=httpx.MockTransport(h))
        first = await f.get("https://shop.example.in/")
        db.x("UPDATE pages SET fetched_at=strftime('%Y-%m-%dT%H:%M:%S','now','-2 days')")
        second = await f.get("https://shop.example.in/")
        await f.close()
        return first, second
    first, second = asyncio.run(go())
    assert not first.ok and second.ok


@pytest.mark.parametrize("meta", [
    '<meta name="description" content="Pune\'s favourite salon since 2010">',
    '<meta content="Haircuts and colour in Baner, Pune" name="description">',
    '<meta name=description content="Haircuts and colour in Baner, Pune">',
])
def test_a_description_that_exists_is_found(cfg, meta):
    html = f"<title>x</title><meta name=viewport content=width=device-width>{meta}"
    assert static_checks(cfg, html, "https://x.in/", 100, TODAY) == []


def test_missing_tags_are_still_reported(cfg):
    names = [i for i, _ in static_checks(cfg, "<title>x</title>", "https://x.in/", 100, TODAY)]
    assert names == ["Not mobile-friendly (no viewport tag)", "Missing meta description"]


def test_forbidden_link_is_not_a_broken_link(cfg, db):
    codes = {"/a": 403, "/b": 404}

    def h(req):
        return httpx.Response(codes.get(req.url.path, 404 if req.url.path == "/robots.txt" else 200))

    async def go():
        f = Fetcher(cfg, db, transport=httpx.MockTransport(h))
        r = [(await f.head_ok(f"https://shop.example.in{p}"))[0] for p in ("/a", "/b", "/c")]
        await f.close()
        return r
    assert asyncio.run(go()) == [True, False, True]


@pytest.mark.parametrize("error,expected", [(dns.resolver.NXDOMAIN(), False), (dns.resolver.NoAnswer(), False),
                                            (dns.exception.Timeout(), None)])
def test_dns_timeout_is_not_an_invalid_email(monkeypatch, error, expected):
    def resolve(*a, **k):
        raise error
    verify._mx_cache.clear()
    monkeypatch.setattr(verify.dns.resolver, "resolve", resolve)
    if expected is None:
        with pytest.raises(dns.exception.Timeout):
            REAL_HAS_MX("slow.example")
        assert "slow.example" not in verify._mx_cache
    else:
        assert REAL_HAS_MX("gone.example") is expected


def test_leads_that_keep_failing_do_not_block_the_queue(cfg, db, monkeypatch):
    from wefik.stages import presence
    import_candidates(db, [cand("a", "Alpha Salon", lat=18.51), cand("b", "Beta Parlour", lat=18.55)], TODAY.isoformat())
    dedupe(db, cfg, "Pune", ["Salons & Beauty"], TODAY.isoformat())
    tried = []

    async def boom(cfg, db, fetcher, budget, lead, day):
        tried.append(lead["name"])
        raise RuntimeError("bad data")
    monkeypatch.setattr(presence, "check_lead", boom)
    for _ in range(2):
        asyncio.run(run(cfg, ["presence"], limit=1, today=TODAY, db=db))
    assert sorted(tried) == ["Alpha Salon", "Beta Parlour"]
