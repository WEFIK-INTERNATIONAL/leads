from conftest import TODAY
from wefik.budget import Budget


def test_daily_cap_pauses(cfg, db):
    cfg.raw["budgets"]["brave_search"]["daily_calls"] = 2
    b = Budget(cfg, db, TODAY)
    for _ in range(2):
        assert b.allow("brave_search")
        b.spend("brave_search")
    assert not b.allow("brave_search")
    assert "daily_calls" in b.paused("brave_search")


def test_monthly_usd_cap(cfg, db):
    cfg.raw["budgets"]["google_places"].update(daily_calls=10_000, monthly_calls=10_000, daily_usd=100,
                                               monthly_usd=0.02, usd_per_call=0.01)
    b = Budget(cfg, db, TODAY)
    assert b.allow("google_places"); b.spend("google_places")
    assert b.allow("google_places"); b.spend("google_places")
    assert not b.allow("google_places")


def test_dry_run_never_allows_paid_calls(cfg, db):
    cfg.raw["dry_run"] = True
    b = Budget(cfg, db, TODAY)
    assert not b.allow("brave_search") and not b.allow("google_places", 2)
    assert b.would_call == {"brave_search": 1, "google_places": 2}
