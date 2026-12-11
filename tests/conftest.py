"""Shared fixtures. No test touches the network: HTTP goes through httpx.MockTransport, DNS is monkeypatched."""
from __future__ import annotations

import copy
import json
import sys
from datetime import date
from pathlib import Path

import httpx
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from wefik.config import config_from_dict  # noqa: E402
from wefik.db import DB  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
TODAY = date(2026, 12, 11)
BASE_CFG = yaml.safe_load((ROOT / "config.yaml.example").read_text())


@pytest.fixture
def cfg(tmp_path):
    raw = copy.deepcopy(BASE_CFG)
    raw["data_dir"] = str(tmp_path / "data")
    raw["log_dir"] = str(tmp_path / "logs")
    raw["crawl"]["per_host_delay_seconds"] = 0
    raw["audit"]["lighthouse"] = False
    raw["bot_contact_url"] = "https://example.org/bot"
    c = config_from_dict(raw)
    return c


@pytest.fixture
def db():
    return DB(":memory:")


@pytest.fixture(autouse=True)
def no_dns(monkeypatch):
    from wefik.stages import verify
    monkeypatch.setattr(verify, "has_mx", lambda d: not d.endswith(".invalid"))


def site_handler(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    if host == "glowstudio.example.in":
        files = {"/": "home.html", "/contact-us": "contact.html", "/robots.txt": "robots.txt"}
        if path in files:
            ctype = "text/plain" if path.endswith(".txt") else "text/html"
            return httpx.Response(200, text=(FIX / "site" / files[path]).read_text(), headers={"content-type": ctype})
        if path == "/services":
            return httpx.Response(200, text="<html><title>s</title></html>", headers={"content-type": "text/html"})
        return httpx.Response(404, text="not found")
    if host == "blocked.example.in":
        if path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /", headers={"content-type": "text/plain"})
        return httpx.Response(200, text="<html>secret</html>", headers={"content-type": "text/html"})
    return httpx.Response(404)


@pytest.fixture
def transport():
    calls: list[str] = []

    def h(req):
        calls.append(str(req.url))
        return site_handler(req)
    t = httpx.MockTransport(h)
    t.calls = calls
    return t


def cand(cid: str, name: str, *, phones=(), websites=(), emails=(), socials=(), lat=18.56, lon=73.78, pin="411045",
         category="Salons & Beauty", city="Pune", closed=0, source="overture") -> dict:
    raw = {"id": cid, "names": {"primary": name}, "phones": list(phones), "websites": list(websites),
           "emails": list(emails), "socials": list(socials)}
    return {"cand_id": f"{source}:{cid}", "source": source, "source_record_id": cid, "source_date": "2026-11-01",
            "source_url": f"https://explore.overturemaps.org/?feature=places.place.{cid}", "name": name,
            "category": category, "raw_category": "beauty_salon", "city": city, "state": "Maharashtra", "pin": pin,
            "address": "Baner Road", "lat": lat, "lon": lon, "phones": list(phones), "websites": list(websites),
            "emails": list(emails), "socials": list(socials), "closed": closed, "src_confidence": 0.9,
            "raw": json.dumps(raw)}


class FakeSheet:
    """In-memory stand-in for the Sheets API (same methods as sync.GoogleSheet)."""

    def __init__(self, leads_rows=None, dnc_rows=None):
        self.leads = leads_rows or []        # rows from row 3
        self.dnc = dnc_rows or []
        self.writes: list[tuple[str, list]] = []
        self.appends: dict[str, list] = {}
        self.requests: list[dict] = []
        self.cells: dict[str, object] = {}

    def get(self, rng):
        if rng.startswith("Leads!"):
            return self.leads
        if "Do Not Contact" in rng:
            return self.dnc
        return [[self.cells.get(rng, "")]]

    def write(self, data):
        self.writes += data
        for rng, vals in data:
            self.cells[rng] = vals

    def append(self, rng, rows):
        self.appends.setdefault(rng.split("!")[0], []).extend(rows)

    def batch(self, reqs):
        self.requests += reqs

    def meta(self):
        return {"sheets": [{"properties": {"title": "Sheet1", "sheetId": 0}}]}
