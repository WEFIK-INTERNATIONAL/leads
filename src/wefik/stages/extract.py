"""S3 contact extraction: deterministic first, AI only as a fallback, everything through the evidence gate.

Sources, in order of trust:
  1. The business's own website: tel:/mailto: links, visible text, schema.org JSON-LD. -> "Verified from official source"
  2. Open datasets (Overture / Foursquare / OSM raw record).                         -> "Found, unconfirmed"
     A dataset value becomes Verified only when the same number/address is also found on the official site.
  3. AI fallback (only when 1 found nothing on a fetched page): the model must quote the snippet; code confirms the
     snippet exists in the page and contains the value, otherwise the proposal is discarded.
Nothing is guessed: if nothing passes, the field stays empty with status "Not available".
"""
from __future__ import annotations

import json
import logging
import re

from .. import evidence
from ..crawl import Fetcher, absolutize, is_blocked, same_site
from ..db import DB, jl
from ..normalize import (classify_url, email_type, extract_emails, extract_phones, normalize_phone, social_kind,
                         visible_text)
from ..vocab import Contact, Web
from .ingest import lead_candidates

log = logging.getLogger(__name__)
CONTACT_LINK_RE = re.compile(r"contact|about|reach|location|find-us|enquir|appointment|branches", re.I)
HREF_RE = re.compile(r"""<a\b[^>]*href\s*=\s*["']([^"'#]+)["'][^>]*>(.*?)</a>""", re.I | re.S)


def links_of(base: str, html: str) -> list[tuple[str, str]]:
    out = []
    for href, label in HREF_RE.findall(html or ""):
        u = absolutize(base, href.strip())
        if u.startswith(("http://", "https://")):
            out.append((u, re.sub(r"<[^>]+>", " ", label)))
    return out


def jsonld_contacts(html: str, url: str) -> list[tuple[str, str, str]]:
    """[(field, value, snippet)] from schema.org JSON-LD telephone/email (snippet is the raw JSON text)."""
    out = []
    for block in re.findall(r'(?is)<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html or ""):
        for m in re.finditer(r'"(telephone|email)"\s*:\s*"([^"]{5,80})"', block):
            field = "phone" if m.group(1) == "telephone" else "email"
            val = m.group(2).replace("mailto:", "").strip()
            out.append((field, val, m.group(0)))
    return out


async def site_pages(cfg, fetcher: Fetcher, website: str) -> list:
    home = await fetcher.get(website)
    if not home.ok:
        return []
    pages = [home]
    base = home.final_url or website
    maxp = int(cfg.get("crawl.max_pages_per_site", 4))
    seen = {base}
    for u, label in links_of(base, home.html):
        if len(pages) >= maxp:
            break
        if u in seen or not same_site(u, base) or not (CONTACT_LINK_RE.search(u) or CONTACT_LINK_RE.search(label)):
            continue
        seen.add(u)
        pg = await fetcher.get(u)
        if pg.ok:
            pages.append(pg)
    return pages


def from_pages(db: DB, lead_key: str, pages: list) -> dict[str, list[dict]]:
    found: dict[str, list[dict]] = {"phone": [], "email": [], "facebook": [], "instagram": []}
    for pg in pages:
        url = pg.final_url or pg.url
        cands = [("phone", v, s) for v, s in extract_phones(pg.html)]
        cands += [("email", v, s) for v, s in extract_emails(pg.html)]
        cands += jsonld_contacts(pg.html, url)
        for u, _ in links_of(url, pg.html):
            k = social_kind(u)
            if k in ("facebook", "instagram"):
                cands.append((k, u, u))
        for field, value, snip in cands:
            if field == "phone":
                p = normalize_phone(value)
                if not p.valid:
                    continue
                value = p.display
            if any(f["value"] == value for f in found[field]):
                continue
            if evidence.add(db, lead_key, field, value, url, snip, "official site", pg.html):
                found[field].append({"value": value, "url": url, "snippet": snip})
    return found


def from_dataset(db: DB, lead_key: str, cands: list[dict]) -> dict[str, list[dict]]:
    found: dict[str, list[dict]] = {"phone": [], "email": []}
    for c in cands:
        raw = evidence.record_text(c["raw"])
        for ph in jl(c["phones"]):
            p = normalize_phone(str(ph))
            if not p.valid or any(normalize_phone(f["value"]).digits10 == p.digits10 for f in found["phone"]):
                continue
            if evidence.add(db, lead_key, "phone", p.display, c["source_url"], str(ph), f"dataset:{c['source']}", raw):
                found["phone"].append({"value": p.display, "url": c["source_url"], "snippet": str(ph), "src": c["source"]})
        for em in jl(c["emails"]):
            em = str(em).strip().lower()
            if any(f["value"] == em for f in found["email"]):
                continue
            if evidence.add(db, lead_key, "email", em, c["source_url"], em, f"dataset:{c['source']}", raw.lower()):
                found["email"].append({"value": em, "url": c["source_url"], "snippet": em, "src": c["source"]})
    return found


EXTRACT_SCHEMA = {"type": "object", "required": ["contacts"], "properties": {"contacts": {"type": "array", "items": {
    "type": "object", "required": ["field", "value", "snippet"],
    "properties": {"field": {"type": "string", "enum": ["phone", "email"]}, "value": {"type": "string"},
                   "snippet": {"type": "string"}}}}}}


async def ai_fallback(db: DB, router, lead_key: str, pages: list) -> dict[str, list[dict]]:
    """Public business web page text only. Every proposal must pass the evidence gate or it is discarded."""
    found: dict[str, list[dict]] = {"phone": [], "email": []}
    if router is None:
        return found
    for pg in pages[:2]:
        text = visible_text(pg.html)[:6000]
        if not re.search(r"contact|call|phone|email|mail|reach", text, re.I):
            continue
        res = await router.run("extract_contacts", {"page_text": text}, EXTRACT_SCHEMA)
        for c in (res or {}).get("contacts", []):
            field, value, snip = c.get("field"), str(c.get("value", "")), str(c.get("snippet", ""))
            if field == "phone":
                p = normalize_phone(value)
                if not p.valid:
                    continue
                value = p.display
            if field in found and evidence.add(db, lead_key, field, value, pg.final_url or pg.url, snip,
                                               "AI proposal, snippet confirmed", pg.html):
                found[field].append({"value": value, "url": pg.final_url or pg.url, "snippet": snip})
    return found


def choose(site: list[dict], data: list[dict], field: str) -> tuple[str, str, str, str]:
    """(value, status, type, source_url). Verified if on the official site; dataset-only = unconfirmed."""
    if field == "phone":
        site_d = {normalize_phone(f["value"]).digits10: f for f in site}
        ranked = sorted(site, key=lambda f: normalize_phone(f["value"]).type != "Mobile")
        if ranked:
            f = ranked[0]
            return f["value"], Contact.VERIFIED, normalize_phone(f["value"]).type, f["url"]
        for f in sorted(data, key=lambda f: normalize_phone(f["value"]).type != "Mobile"):
            d = normalize_phone(f["value"]).digits10
            st = Contact.VERIFIED if d in site_d else Contact.UNCONFIRMED
            return f["value"], st, normalize_phone(f["value"]).type, f["url"]
        return "", Contact.NOT_AVAILABLE, "", ""
    if site:
        f = sorted(site, key=lambda f: email_type(f["value"]) != "Role-based")[0]
        return f["value"], Contact.VERIFIED, email_type(f["value"]), f["url"]
    if data:
        f = data[0]
        return f["value"], Contact.UNCONFIRMED, email_type(f["value"]), f["url"]
    return "", Contact.NOT_AVAILABLE, "", ""


async def extract_lead(cfg, db: DB, fetcher: Fetcher, lead: dict, router=None) -> dict:
    lk = lead["lead_key"]
    cands = lead_candidates(db, lk)
    pages = []
    if lead.get("website_status") == Web.OFFICIAL and lead.get("website") and not is_blocked(lead["website"]):
        pages = await site_pages(cfg, fetcher, lead["website"])
    site = from_pages(db, lk, pages)
    data = from_dataset(db, lk, cands)
    if pages and not site["phone"] and not site["email"]:
        ai = await ai_fallback(db, router, lk, pages)
        site["phone"] += ai["phone"]
        site["email"] += ai["email"]
    phone, pst, ptype, _ = choose(site["phone"], data["phone"], "phone")
    email, est, etype, esrc = choose(site["email"], data["email"], "email")
    upd = dict(phone=phone, phone_status=pst, phone_type=ptype, email=email, email_status=est, email_type=etype,
               email_source_url=esrc, evidence_note=evidence.note_for(db, lk), stage="CONTACTS")
    for k in ("facebook", "instagram"):
        if site.get(k) and not lead.get(k):
            upd[k] = site[k][0]["value"]
    db.update_lead(lk, **upd)
    return upd


def dump(o) -> str:
    return json.dumps(o, ensure_ascii=False)
