"""S6 scoring: transparent points from config.yaml `scoring_weights`; the note says where every point came from."""
from __future__ import annotations

from ..db import DB
from ..vocab import Contact, LeadType, Web


def score(cfg, lead: dict) -> tuple[int, str]:
    w = cfg.get("scoring_weights", {}) or {}
    parts: list[tuple[str, int]] = []
    lt = lead.get("lead_type") or ""
    if lt == LeadType.A and lead.get("website_status") in (Web.NONE_CONFIRMED, Web.SOCIAL_ONLY):
        parts.append(("no website (confirmed)", int(w.get("no_website_confirmed", 30))))
    elif lt.startswith("A"):
        parts.append(("no website (unconfirmed)", int(w.get("no_website_unconfirmed", 15))))
    elif lt == LeadType.B:
        n = len([x for x in (lead.get("issues") or "").split("\n") if x.strip()])
        parts.append((f"{n} website issue(s)", min(n * int(w.get("per_audit_issue", 6)), int(w.get("audit_max", 30)))))
    if lead.get("phone_status") == Contact.VERIFIED:
        parts.append(("verified phone", int(w.get("verified_phone", 10))))
        if lead.get("phone_type") == "Mobile":
            parts.append(("mobile number", int(w.get("mobile_phone", 5))))
    if lead.get("email_status") == Contact.VERIFIED:
        parts.append(("verified email", int(w.get("verified_email", 10))))
    extra = max(0, int(lead.get("source_count") or 1) - 1)
    if extra:
        parts.append((f"{extra} extra source(s)", min(extra * int(w.get("corroboration_per_extra_source", 5)),
                                                      int(w.get("corroboration_max", 10)))))
    fit = int((cfg.get("category_fit", {}) or {}).get(lead.get("category") or "Other", 3))
    parts.append((f"category fit ({lead.get('category')})", min(fit, int(w.get("category_fit_max", 15)))))
    total = min(100, sum(p for _, p in parts))
    return total, " + ".join(f"{n} {p}" for n, p in parts if p)


def score_all(cfg, db: DB, stage: str = "VERIFIED") -> int:
    n = 0
    for lead in db.all("SELECT * FROM leads WHERE stage=?", [stage]):
        s, note = score(cfg, lead)
        db.update_lead(lead["lead_key"], score=s, score_note=note)
        n += 1
    db.commit()
    return n
