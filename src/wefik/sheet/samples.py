"""25 clearly fake SAMPLE leads so the team can try every view. IDs start with SAMPLE-, names with [SAMPLE],
phones are +91 00000 000xx and sites are example.com. They are excluded from every total and never contacted."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from ..normalize import safe_cell
from ..vocab import Auto, CATEGORIES, Confidence, Contact, Dnd, LeadType, Review, Web
from .schema import COL, LEAD_COLUMNS

CITIES = ["Pune", "Bengaluru", "Hyderabad"]
STATES = {"Pune": "Maharashtra", "Bengaluru": "Karnataka", "Hyderabad": "Telangana"}
KINDS = ["Salon", "Clinic", "Coaching", "Cafe", "Spa", "Pet Clinic", "Store", "Gym"]


def _d(days_ago: int) -> str:
    return (date.today() - timedelta(days=days_ago)).isoformat()


def build_sample_leads() -> list[dict[str, Any]]:
    out = []
    for i in range(1, 26):
        cat = CATEGORIES[i % len(CATEGORIES)]
        city = CITIES[i % 3]
        no_site = i % 3 == 0
        verified = i % 5 in (1, 2, 3)
        approved = verified and i % 5 != 3
        lead = {
            "lead_id": f"SAMPLE-{i:02d}", "name": f"[SAMPLE] Demo {KINDS[i % len(KINDS)]} {i}", "category": cat,
            "city": city, "state": STATES[city], "pin": f"4110{i:02d}" if city == "Pune" else "",
            "address": f"[SAMPLE] {i} Demo Road, {city}",
            "phone": f"+91 00000 000{i:02d}", "phone_status": Contact.VERIFIED if i % 4 else Contact.UNCONFIRMED,
            "phone_type": "Mobile" if i % 2 else "Landline",
            "email": f"sample{i}@example.com" if i % 2 else "",
            "email_status": (Contact.VERIFIED if i % 4 == 1 else Contact.UNCONFIRMED) if i % 2 else Contact.NOT_AVAILABLE,
            "email_type": "Role-based" if i % 2 else "",
            "email_source_url": f"https://example.com/sample{i}/contact" if i % 2 else "",
            "website": "" if no_site else f"https://example.com/sample{i}",
            "website_status": Web.NONE_UNCONFIRMED if no_site else Web.OFFICIAL,
            "gbp_link": "", "facebook": f"https://www.facebook.com/example-sample-{i}" if no_site else "",
            "instagram": "", "rating": "", "reviews": "",
            "lead_type": LeadType.A_UNCONFIRMED if no_site else LeadType.B,
            "issues": "" if no_site else "Mobile performance 34/100 (Lighthouse, demo); no meta description (demo)",
            "issue_evidence": "" if no_site else "[SAMPLE] lighthouse mobile performance=0.34 on demo date",
            "service": "New website" if no_site else "Speed and mobile fix",
            "score": 40 + (i * 7) % 55, "confidence": [Confidence.HIGH, Confidence.MEDIUM, Confidence.LOW][i % 3],
            "sources": f"https://example.com/sample{i}\noverture:SAMPLE-{i}", "source_count": 1 + i % 3,
            "date_found": _d(i), "last_verified": _d(120 if i % 7 == 0 else i),
            "auto_status": Auto.VERIFIED if verified else Auto.NEEDS_REVIEW,
            "evidence_note": f'[SAMPLE] phone: "tel:+910000000{i:03d}" on https://example.com/sample{i}',
            "human_review": Review.APPROVED if approved else Review.PENDING,
            "reviewed_by": "Demo" if approved else "", "reviewed_date": _d(1) if approved else "",
            "lead_status": ["New", "Contacted", "Interested", "Meeting Set", "New"][i % 5] if approved else "New",
            "assigned_to": "Agent 1" if approved else "",
            "next_followup": _d(i % 4 - 2) if approved and i % 2 else "",
            "notes": "[SAMPLE] demo row", "dnd_checked": [Dnd.CLEAR, Dnd.NOT_CHECKED, Dnd.ON_DND][i % 3],
            "draft_subject": "", "draft_body": "", "approved_to_email": False,
        }
        out.append(lead)
    return out


SAMPLE_LEADS = build_sample_leads()


def sample_rows() -> list[list[Any]]:
    """Full-width rows; formula columns are left as None and written around (see blocks_for_rows)."""
    rows = []
    for lead in SAMPLE_LEADS:
        rows.append([None if c.o == "F" else safe_cell(lead.get(c.key, "")) for c in LEAD_COLUMNS])
    return rows


def sample_log_rows() -> list[list[Any]]:
    out = []
    for lead in SAMPLE_LEADS[:6]:
        if lead["human_review"] != Review.APPROVED:
            continue
        out.append([_d(2), lead["lead_id"], lead["name"], "Call", "Agent 1", "No answer", "[SAMPLE] demo log row",
                    "", _d(2), "Demo"])
    return out
