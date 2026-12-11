import asyncio

from wefik.crawl import Fetcher, is_blocked


def test_policy_blocklist():
    for u in ("https://www.google.com/maps/place/x", "https://maps.google.co.in/x", "https://goo.gl/maps/x",
              "https://www.facebook.com/glow", "https://m.facebook.com/x", "https://instagram.com/glow"):
        assert is_blocked(u), u
    assert not is_blocked("https://glowstudio.example.in/")


def test_robots_respected_and_ua_sent(cfg, db, transport):
    async def go():
        f = Fetcher(cfg, db, transport=transport)
        ok = await f.get("https://glowstudio.example.in/")
        blocked = await f.get("https://blocked.example.in/page")
        fb = await f.get("https://www.facebook.com/glowstudiopune")
        await f.close()
        return ok, blocked, fb
    ok, blocked, fb = asyncio.run(go())
    assert ok.ok and "Glow Studio" in ok.html
    assert not blocked.ok and "robots" in blocked.error
    assert not fb.ok
    assert not any("facebook" in c for c in transport.calls)            # never even requested
    assert not any(c == "https://blocked.example.in/page" for c in transport.calls)
    assert "WEFIKLeadBot/2.0 (+https://example.org/bot)" == cfg.user_agent.split(" checks")[0]


def test_page_cache(cfg, db, transport):
    async def go():
        f = Fetcher(cfg, db, transport=transport)
        await f.get("https://glowstudio.example.in/")
        n = len(transport.calls)
        await f.get("https://glowstudio.example.in/")
        await f.close()
        return n, len(transport.calls)
    a, b = asyncio.run(go())
    assert a == b
