"""S5 verification -> confidence + Auto-Verification status.

Checks
  - Email: syntax (done at extraction), MX record for the domain, source = the business's own site?, role vs personal.
  - Phone: valid Indian number (done at extraction), on the official site?, corroborated by >1 dataset?
  - DNC: phone, email or domain on Do Not Contact -> Rejected ("On Do Not Contact").
  - Optional Google Places live check, top-scored candidates only, budget-capped. Per the Places terms we store
    ONLY place_id and the result of the check (operational yes/no, phone matched yes/no, date) - no Google content.

Confidence
  High   = a contact verified on the official site AND (2+ independent sources OR Places check matched)
  Medium = a contact verified on the official site, OR an unconfirmed contact backed by 2+ sources
  Low    = everything else that still has a valid contact

Auto-Verification
  Auto-Verified      = High confidence, a verified contact, not closed, not on DNC
  Needs human review = Medium or Low (Low can never become Verified without a person approving it)
  Rejected           = no valid contact at all ("No valid contact"), on DNC, or Places says closed
"""
from __future__ import annotations

import logging
from datetime import date

import dns.exception
import dns.resolver
import httpx

from ..budget import Budget
from ..db import DB
from ..normalize import normalize_phone, root_domain
from ..vocab import Auto, Confidence, Contact, Reject

log = logging.getLogger(__name__)
PLACES_SEARCH = "https://places.googleapis.com/v1/places:searchText"
PLACES_DETAILS = "https://places.googleapis.com/v1/places/{id}"
_mx_cache: dict[str, bool] = {}


def has_mx(domain: str) -> bool:
    if domain in _mx_cache:
        return _mx_cache[domain]
    try:
        ok = len(dns.resolver.resolve(domain, "MX", lifetime=8)) > 0
    except dns.exception.Timeout:
        raise                       # no answer is not a "no": the lead stays in its stage and is tried again
    except (dns.exception.DNSException, OSError):
        ok = False
    _mx_cache[domain] = ok
    return ok


def on_dnc(db: DB, lead: dict) -> str:
    d10 = normalize_phone(lead.get("phone") or "").digits10
    checks = [("phone", d10), ("email", (lead.get("email") or "").lower()),
              ("domain", root_domain(lead.get("website") or "") if lead.get("website") else "")]
    for kind, v in checks:
        if v and db.one("SELECT 1 FROM dnc WHERE kind=? AND value=?", [kind, v]):
            return f"{kind} {v} is on Do Not Contact"
    return ""


def confidence(lead: dict, places_match: bool | None = None) -> str:
    verified = Contact.VERIFIED in (lead.get("phone_status"), lead.get("email_status"))
    any_contact = lead.get("phone_status") in (Contact.VERIFIED, Contact.UNCONFIRMED) or \
        lead.get("email_status") in (Contact.VERIFIED, Contact.UNCONFIRMED)
    multi = int(lead.get("source_count") or 0) >= 2
    if verified and (multi or places_match):
        return Confidence.HIGH
    if verified or (any_contact and (multi or places_match)):
        return Confidence.MEDIUM
    return Confidence.LOW


def decide(lead: dict, conf: str, dnc_hit: str, closed: bool) -> tuple[str, str, str]:
    """-> (auto_status, reject_reason, reject_detail)"""
    if dnc_hit:
        return Auto.FAILED, Reject.DNC, dnc_hit
    if closed:
        return Auto.FAILED, Reject.CLOSED, "Google Places reports the business as closed"
    valid = [s for s in (lead.get("phone_status"), lead.get("email_status")) if s in (Contact.VERIFIED, Contact.UNCONFIRMED)]
    if not valid:
        return Auto.FAILED, Reject.INVALID_CONTACT, "No phone or email passed the checks"
    if conf == Confidence.HIGH:
        return Auto.VERIFIED, "", ""
    return Auto.NEEDS_REVIEW, "", ""


async def places_check(cfg, budget: Budget, lead: dict, client: httpx.AsyncClient) -> dict | None:
    """ID-only Text Search, then one Details call (businessStatus, nationalPhoneNumber) used only to compute
    yes/no answers. Returns {place_id, operational, phone_match} or None when not run."""
    key = cfg.secret("GOOGLE_PLACES_API_KEY")
    if not key or not budget.allow("google_places", calls=2):
        return None
    h = {"X-Goog-Api-Key": key, "Content-Type": "application/json"}
    try:
        r = await client.post(PLACES_SEARCH, headers={**h, "X-Goog-FieldMask": "places.id"},
                              json={"textQuery": f'{lead["name"]}, {lead.get("address") or ""} {lead["city"]}',
                                    "regionCode": "IN", "pageSize": 1})
        budget.spend("google_places", usd=0)
        places = r.json().get("places", []) if r.status_code == 200 else []
        if not places:
            return {"place_id": "", "operational": None, "phone_match": None}
        pid = places[0]["id"]
        d = await client.get(PLACES_DETAILS.format(id=pid),
                             headers={**h, "X-Goog-FieldMask": "id,businessStatus,nationalPhoneNumber"})
        budget.spend("google_places")
        if d.status_code != 200:
            return {"place_id": pid, "operational": None, "phone_match": None}
        j = d.json()
        g_digits = normalize_phone(j.get("nationalPhoneNumber", "")).digits10
        mine = normalize_phone(lead.get("phone") or "").digits10
        res = {"place_id": pid, "operational": j.get("businessStatus") == "OPERATIONAL",
               "phone_match": (bool(mine) and mine == g_digits) if g_digits else None}
        del j                       # Google content is not kept
        return res
    except (httpx.HTTPError, ValueError, KeyError) as e:
        log.warning("places check failed: %s", e)
        return None


async def verify_lead(cfg, db: DB, budget: Budget, lead: dict, today: date, places_client=None) -> dict:
    upd: dict = {}
    if lead.get("email") and lead.get("email_status") in (Contact.VERIFIED, Contact.UNCONFIRMED):
        dom = lead["email"].split("@")[-1]
        if not has_mx(dom):
            upd.update(email_status=Contact.INVALID, email_type=lead.get("email_type"))
            lead = {**lead, **upd}
    places = None
    if places_client is not None:
        places = await places_check(cfg, budget, lead, places_client)
        if places is not None:
            check = (f'Places check {today.isoformat()}: operational='
                     f'{ {True: "yes", False: "no", None: "unknown"}[places["operational"]] }, phone matched='
                     f'{ {True: "yes", False: "no", None: "unknown"}[places["phone_match"]] }')
            upd["place_id"] = places["place_id"]
            upd["evidence_note"] = ((lead.get("evidence_note") or "") + "\n" + check).strip()
    conf = confidence(lead, places_match=bool(places and places.get("phone_match")))
    auto, reason, detail = decide(lead, conf, on_dnc(db, lead), closed=bool(places and places.get("operational") is False))
    upd.update(confidence=conf, auto_status=auto, last_verified=today.isoformat())
    if reason:
        upd.update(stage="REJECTED", reject_reason=reason, reject_detail=detail)
        db.x("INSERT INTO rejected (reason, detail, ref, existing_lead_id, name, city, phone, website, source, source_url) "
             "VALUES (?,?,?,?,?,?,?,?,?,?)", [reason, detail, lead["lead_key"], lead.get("lead_id") or "", lead["name"],
                                              lead["city"], lead.get("phone") or "", lead.get("website") or "",
                                              "verify", ""])
    else:
        upd["stage"] = "VERIFIED"
    db.update_lead(lead["lead_key"], **upd)
    return upd
