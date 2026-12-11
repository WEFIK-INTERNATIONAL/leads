from conftest import TODAY, cand
from wefik.stages.ingest import dedupe, import_candidates

DAY = TODAY.isoformat()


def run(db, cfg, cands):
    import_candidates(db, cands, DAY)
    return dedupe(db, cfg, "Pune", ["Salons & Beauty"], DAY)


def test_same_business_two_sources_merges(db, cfg):
    st = run(db, cfg, [cand("a", "Glow Studio Salon", phones=["+91 98765 43210"]),
                       cand("b", "Glow Studio Unisex Salon", phones=["9876543210"], lon=73.7805, source="osm")])
    assert st["new_leads"] == 1 and st["merged"] == 1
    lead = db.one("SELECT * FROM leads")
    assert lead["source_count"] == 2
    rej = db.one("SELECT * FROM rejected WHERE reason='Duplicate'")
    assert rej["existing_lead_id"] == lead["lead_key"]          # nothing silently dropped


def test_chain_branches_sharing_website_and_helpline_stay_separate(db, cfg):
    st = run(db, cfg, [
        cand("x1", "Naturals Salon Baner", phones=["1800 123 4567"], websites=["https://naturals.example.in"],
             lat=18.56, lon=73.78, pin="411045"),
        cand("x2", "Naturals Salon Kothrud", phones=["1800 123 4567"], websites=["https://naturals.example.in"],
             lat=18.50, lon=73.81, pin="411038")])
    assert st["new_leads"] == 2 and st["merged"] == 0


def test_closed_goes_to_rejected_not_leads(db, cfg):
    run(db, cfg, [cand("c", "Old Salon", closed=1), cand("d", "Open Salon", lat=18.60)])
    assert db.one("SELECT COUNT(*) n FROM leads")["n"] == 1
    assert db.one("SELECT reason FROM rejected WHERE ref='overture:c'")["reason"] == "Closed"


def test_reimport_does_not_duplicate(db, cfg):
    cs = [cand("a", "Glow Studio Salon")]
    run(db, cfg, cs)
    st = run(db, cfg, cs)
    assert st["new_leads"] == 0 and db.one("SELECT COUNT(*) n FROM leads")["n"] == 1


def test_not_target_counted_not_lead(db, cfg):
    st = import_candidates(db, [cand("z", "State Bank ATM", category=None)], DAY)
    assert st["not_target"] == 1
