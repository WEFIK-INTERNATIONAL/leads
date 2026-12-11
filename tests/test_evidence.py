import asyncio

from wefik import evidence
from wefik.stages.extract import ai_fallback

PAGE = '<p>Call us: <a href="tel:+919876543210">+91 98765 43210</a></p><p>Mail: hello@glow.in</p>'


def test_snippet_must_exist_in_page():
    assert evidence.check("phone", "+91 98765 43210", "Call us: +91 98765 43210", PAGE)[0]
    ok, why = evidence.check("phone", "+91 98765 43210", "Phone: +91 98765 43210", PAGE)
    assert not ok and "snippet" in why


def test_value_must_exist_in_snippet():
    ok, why = evidence.check("phone", "+91 91234 56789", "Call us: +91 98765 43210", PAGE)
    assert not ok and "value" in why
    assert evidence.check("email", "hello@glow.in", "Mail: hello@glow.in", PAGE)[0]


def test_rejected_evidence_is_logged_not_stored_as_verified(db):
    assert not evidence.add(db, "L1", "email", "owner@glow.in", "https://glow.in", "owner@glow.in", "x", PAGE)
    r = db.one("SELECT * FROM evidence")
    assert r["verified"] == 0 and r["snippet"].startswith("REJECTED")
    assert evidence.best(db, "L1", "email") == []


class FakeRouter:
    claude_on = False

    def __init__(self, out):
        self.out = out

    async def run(self, task, payload, schema):
        return self.out


class Pg:
    url = final_url = "https://glow.in/contact"
    html = "<p>Contact us. Call 98765 43210 today.</p>"


def test_ai_hallucination_is_discarded(db):
    router = FakeRouter({"contacts": [
        {"field": "phone", "value": "9876543210", "snippet": "Call 98765 43210 today."},      # real
        {"field": "phone", "value": "9123456780", "snippet": "WhatsApp 91234 56780"},         # invented
        {"field": "email", "value": "owner@glow.in", "snippet": "Contact us."}]})             # value not in snippet
    got = asyncio.run(ai_fallback(db, router, "L1", [Pg()]))
    assert [f["value"] for f in got["phone"]] == ["+91 98765 43210"]
    assert got["email"] == []
    assert db.one("SELECT COUNT(*) n FROM evidence WHERE verified=0")["n"] == 2
