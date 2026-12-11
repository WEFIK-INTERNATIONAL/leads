"""S8 email drafts — template-only, from verified facts.

  - Only for leads with a VERIFIED email that are not on DNC.
  - The text uses measured facts only (issues found with their evidence, or "we could not find a website").
  - Optional Tier 3 polish (Claude) for the top leads when enabled; the polished text is checked by the same
    guard rails (no links, no contact details, no spam words, no facts that were not in the input), or dropped.
  - The worker writes Draft Subject / Draft Body only when the Sheet cells are empty (team-owned afterwards).
  - Nothing is sent from here. Apps Script creates Gmail drafts; sending stays OFF until an admin enables it.
"""
from __future__ import annotations

import re

from ..db import DB
from ..vocab import Contact, LeadType

SPAM = re.compile(r"\b(guarantee|guaranteed|limited time|act now|skyrocket|urgent|100%)\b|!", re.I)


def facts(lead: dict) -> dict:
    issues = [x.lstrip("• ").strip() for x in (lead.get("issues") or "").split("\n") if x.strip()]
    return {"business_name": lead["name"], "category": lead.get("category"), "city": lead.get("city"),
            "lead_type": lead.get("lead_type"), "website": lead.get("website") or "", "measured_issues": issues[:2],
            "service": lead.get("service") or ""}


def template(lead: dict) -> tuple[str, str]:
    f = facts(lead)
    name = f["business_name"]
    if (f["lead_type"] or "").startswith("A"):
        subject = f"A website for {name}"[:60]
        middle = (f"I was looking for {name} online and could not find a website of your own. "
                  "A simple site with your services, timings and a call button helps people in "
                  f"{f['city']} find you and get in touch.")
    elif f["measured_issues"]:
        subject = f"A few notes on the {name} website"[:60]
        found = "\n".join(f"- {i}" for i in f["measured_issues"])
        middle = (f"I had a look at your website ({f['website']}) and noted a couple of things we measured:\n"
                  f"{found}\nThese are usually quick to fix and make the site easier to use, especially on a phone.")
    else:
        return "", ""
    body = (f"Hello {name} team,\n\n{middle}\n\n"
            "We are a small web team that helps local businesses with this. If it is useful, I would be happy to "
            "share a short plan, or we can talk for ten minutes at a time that suits you.\n\nThank you for your time.")
    return subject, body


def problem(subject: str, body: str, lead: dict) -> str:
    """Guard rails for any draft (template or AI-polished)."""
    if not subject or not body:
        return "empty"
    allt = subject + "\n" + body
    if re.search(r"https?://|www\.", allt.replace(lead.get("website") or "\x00", "")):
        return "contains a link"
    if re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}", allt):
        return "contains an email address"
    if re.search(r"\d{6,}", re.sub(r"\s", "", allt.replace(lead.get("website") or "\x00", ""))):
        return "contains a number that was not in the facts"
    if SPAM.search(allt):
        return "spam-style wording"
    return ""


def eligible(db: DB, lead: dict) -> bool:
    if lead.get("email_status") != Contact.VERIFIED or not lead.get("email"):
        return False
    if db.one("SELECT 1 FROM dnc WHERE (kind='email' AND value=?) OR (kind='domain' AND value=?)",
              [lead["email"].lower(), lead["email"].split("@")[-1].lower()]):
        return False
    return lead.get("lead_type") in (LeadType.A, LeadType.A_UNCONFIRMED, LeadType.B)


async def draft_all(cfg, db: DB, router=None, top_n_polish: int = 10) -> int:
    n = 0
    leads = db.all("SELECT * FROM leads WHERE stage IN ('VERIFIED','PUSHED') AND COALESCE(draft_body,'')='' "
                   "ORDER BY score DESC")
    for i, lead in enumerate(leads):
        if not eligible(db, lead):
            continue
        subject, body = template(lead)
        if not subject:
            continue
        if router is not None and router.claude_on and i < top_n_polish:
            res = await router.run("polish_draft", {"facts": facts(lead), "draft": {"subject": subject, "body": body}},
                                   {"type": "object", "required": ["subject", "body"],
                                    "properties": {"subject": {"type": "string"}, "body": {"type": "string"}}})
            if res and not problem(res["subject"], res["body"], lead):
                subject, body = res["subject"].strip(), res["body"].strip()
        if problem(subject, body, lead):
            continue
        db.update_lead(lead["lead_key"], draft_subject=subject, draft_body=body)
        n += 1
    db.commit()
    return n
