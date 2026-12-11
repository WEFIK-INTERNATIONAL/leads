"""End to end S2-S8 on fixtures: website lead, dataset-only lead, no-contact lead, DNC lead; then Sheet push rules."""
import asyncio
import json
import re

from conftest import TODAY, FakeSheet, cand
from wefik.pipeline import run
from wefik.sheet import sync
from wefik.sheet.schema import COL, DRAFT_KEYS, LEAD_COLUMNS, col_letter, machine_blocks
from wefik.stages.ingest import dedupe, import_candidates
from wefik.vocab import Auto, Confidence, Contact, LeadType, Web

DAY = TODAY.isoformat()


def seed(db, cfg):
    import_candidates(db, [
        cand("site", "Glow Studio Salon", phones=["+91 98765 43210"], websites=["https://glowstudio.example.in/"]),
        cand("site2", "Glow Studio Salon Baner", phones=["9876543210"], lon=73.7801, source="osm"),
        cand("dataonly", "Shine Beauty Parlour", phones=["+91 99887 76655"], lat=18.52, lon=73.85, pin="411004"),
        cand("nocontact", "Nameless Beauty Point", lat=18.53, lon=73.86, pin="411005"),
        cand("dnc", "Blocked Beauty Lounge", phones=["+91 97654 32109"], lat=18.54, lon=73.87, pin="411006"),
    ], DAY)
    dedupe(db, cfg, "Pune", ["Salons & Beauty"], DAY)
    db.x("INSERT INTO dnc(kind, value) VALUES('phone','9765432109')")


def stages(cfg, db, transport, sheet=None, names=None):
    return asyncio.run(run(cfg, names or ["presence", "extract", "audit", "verify", "score", "drafts"],
                           today=TODAY, db=db, sheet=sheet, transport=transport))


def lead(db, name):
    return db.one("SELECT * FROM leads WHERE name=?", [name])


def test_full_flow(cfg, db, transport):
    seed(db, cfg)
    stages(cfg, db, transport)
    g = lead(db, "Glow Studio Salon") or lead(db, "Glow Studio Salon Baner")
    assert g["website_status"] == Web.OFFICIAL
    assert g["phone"] == "+91 98765 43210" and g["phone_status"] == Contact.VERIFIED and g["phone_type"] == "Mobile"
    assert g["email"] == "hello@glowstudio.example.in" and g["email_status"] == Contact.VERIFIED
    assert g["email_type"] == "Role-based"
    assert g["facebook"].startswith("https://www.facebook.com/")          # taken from the business's own site
    assert g["lead_type"] == LeadType.B
    for issue in ("Outdated WordPress 5.8.2", "Copyright year 2019", "Missing meta description", "broken link"):
        assert issue in g["issues"], issue
    assert g["confidence"] == Confidence.HIGH and g["auto_status"] == Auto.VERIFIED   # official site + 2 sources
    assert "official site" in g["evidence_note"] and "tel:" in g["evidence_note"]
    assert g["score"] > 0 and "verified phone" in g["score_note"]
    assert g["draft_subject"] and "- Not mobile-friendly" in g["draft_body"] and "!" not in g["draft_body"]

    d = lead(db, "Shine Beauty Parlour")
    assert d["website_status"] == Web.NONE_UNCONFIRMED                  # no Brave key -> not claimed as confirmed
    assert d["phone_status"] == Contact.UNCONFIRMED and d["email_status"] == Contact.NOT_AVAILABLE
    assert d["email"] == ""                                              # never guessed
    assert d["confidence"] == Confidence.LOW and d["auto_status"] == Auto.NEEDS_REVIEW
    assert d["lead_type"] == LeadType.A_UNCONFIRMED

    n = lead(db, "Nameless Beauty Point")
    assert n["stage"] == "REJECTED" and n["reject_reason"] == "No valid contact"
    b = lead(db, "Blocked Beauty Lounge")
    assert b["stage"] == "REJECTED" and b["reject_reason"] == "On Do Not Contact"


def written_cols(sheet):
    cols = set()
    for rng, _ in sheet.writes:
        if not rng.startswith("Leads!"):
            continue
        a, *b = rng.split("!")[1].split(":")
        c0 = re.match(r"[A-Z]+", a).group(0)
        c1 = re.match(r"[A-Z]+", b[0]).group(0) if b else c0
        idx = {col_letter(i): i for i in range(len(LEAD_COLUMNS))}
        cols |= set(range(idx[c0], idx[c1] + 1))
    return cols


def test_push_writes_only_machine_columns_and_keeps_team_work(cfg, db, transport):
    seed(db, cfg)
    stages(cfg, db, transport)
    sheet = FakeSheet(leads_rows=[["SAMPLE-01", "Demo"]])
    st = sync.push(cfg, sheet, db, TODAY)
    assert st["appended"] == 2 and st["samples_removed"] == 1
    machine = {i for s, e in machine_blocks() for i in range(s, e + 1)}
    drafts = {COL[k] for k in DRAFT_KEYS}
    assert written_cols(sheet) <= machine | drafts
    # Phones are written as text, never as a formula
    flat = [v for _, rows in sheet.writes for r in rows for v in r]
    assert "'+91 98765 43210" in flat
    # Rejected tab gets the duplicate with the resolved WL- id, and the failed leads
    rej = sheet.appends["Rejected"]
    reasons = {r[1] for r in rej}
    assert {"Duplicate", "No valid contact", "On Do Not Contact"} <= reasons
    dup = next(r for r in rej if r[1] == "Duplicate")
    assert dup[3].startswith("WL-")

    # Second run: the team edited notes, status and the draft; the worker must not overwrite them
    g = db.one("SELECT * FROM leads WHERE lead_id IS NOT NULL AND auto_status=?", [Auto.VERIFIED])
    row = [""] * len(LEAD_COLUMNS)
    row[0] = g["lead_id"]
    row[COL["notes"]] = "Owner asked to call after 5pm"
    row[COL["lead_status"]] = "Contacted"
    row[COL["draft_subject"]] = "My own subject"
    row[COL["draft_body"]] = ""
    sheet2 = FakeSheet(leads_rows=[row])
    db.update_lead(g["lead_key"], issues=g["issues"] + "\n• Slow response (5.0s)")   # machine data changed
    st2 = sync.push(cfg, sheet2, db, TODAY)
    assert st2["updated"] >= 1
    rngs = [r for r, _ in sheet2.writes]
    assert not any(r.startswith(f"Leads!{col_letter(COL['draft_subject'])}") for r in rngs)   # team text kept
    assert any(r.startswith(f"Leads!{col_letter(COL['draft_body'])}") for r in rngs)          # empty -> filled
    assert written_cols(sheet2) <= machine | drafts
    assert json.loads(db.one("SELECT data FROM team_state WHERE lead_id=?", [g["lead_id"]])["data"])["notes"]


def test_dnc_from_sheet_is_permanent(cfg, db):
    sheet = FakeSheet(dnc_rows=[["+91 91234 56789", "x@shop.in", "https://www.shop.in/about"]])
    sync.read_dnc(sheet, db)
    sync.read_dnc(FakeSheet(dnc_rows=[]), db)          # row deleted in the Sheet by mistake
    kinds = {(r["kind"], r["value"]) for r in db.all("SELECT * FROM dnc")}
    assert kinds == {("phone", "9123456789"), ("email", "x@shop.in"), ("domain", "shop.in")}


def test_stale_refresh(cfg, db, transport):
    seed(db, cfg)
    stages(cfg, db, transport)
    sync.push(cfg, FakeSheet(), db, TODAY)
    db.x("UPDATE leads SET last_verified='2026-01-01' WHERE stage='PUSHED'")
    db.x("INSERT INTO team_state(lead_id, data) SELECT lead_id, '{\"lead_status\": \"Won\"}' FROM leads "
         "WHERE stage='PUSHED' LIMIT 1")
    n = sync.mark_stale(cfg, db, TODAY)
    assert n == 1                                          # the Won lead is left alone
    assert db.one("SELECT COUNT(*) n FROM leads WHERE stage='NEW'")["n"] == 1


def test_dry_run_writes_nothing(cfg, db, transport):
    seed(db, cfg)
    stages(cfg, db, transport)
    cfg.raw["dry_run"] = True
    sheet = FakeSheet()
    sync.push(cfg, sheet, db, TODAY)
    assert [w for w in sheet.writes if w[0].startswith("Leads!")] == []
