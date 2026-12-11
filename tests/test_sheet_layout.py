import json

from conftest import TODAY, FakeSheet
from wefik import report
from wefik.sheet import sync
from wefik.sheet.layout import build_layout
from wefik.sheet.schema import COL, LEAD_COLUMNS, TAB_ORDER, machine_blocks


def test_layout_builds_all_tabs_and_masks_are_expanded():
    lay = build_layout({"sheets": [{"properties": {"title": "Sheet1", "sheetId": 0}}]})
    added = {r["addSheet"]["properties"]["title"] for r in lay.requests if "addSheet" in r}
    assert added | {"Start Here"} == set(TAB_ORDER) and len(TAB_ORDER) == 23
    assert "(" not in "".join(json.dumps(r.get("repeatCell", {}).get("fields", "")) for r in lay.requests)


def test_no_merge_straddles_frozen_columns():
    lay = build_layout(None)
    for r in lay.requests:
        m = r.get("mergeCells")
        if m and m["range"]["sheetId"] == 2:          # Leads
            assert not (m["range"]["startColumnIndex"] < 2 < m["range"]["endColumnIndex"])


def test_machine_blocks_exclude_team_and_formula_columns():
    cols = {i for s, e in machine_blocks() for i in range(s, e + 1)}
    for c in LEAD_COLUMNS:
        assert (COL[c.key] in cols) == (c.o == "M"), c.key


def test_init_sheet_uses_api(cfg):
    s = FakeSheet()
    n = sync.init_sheet(s)
    assert n == len(s.requests) > 100 and s.writes


def test_daily_report_row(cfg, db):
    db.log_stage(TODAY.isoformat(), "discovered", 10)
    db.x("INSERT INTO rejected(reason, at) VALUES('Duplicate', ?)", [TODAY.isoformat() + " 10:00:00"])
    s = FakeSheet()
    report.write(cfg, s, db, TODAY)
    row = s.appends["'Daily Report'"][0]
    assert row[1] == 10 and row[9] == 1 and "Duplicate 1" in row[10]
