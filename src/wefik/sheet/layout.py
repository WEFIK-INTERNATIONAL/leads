"""Turn the schema into Sheets API batchUpdate requests + value writes. Pure: no network.

build_layout(existing) returns a Layout with:
  requests: list[dict]                  -> spreadsheets.batchUpdate
  values:   list[(a1_range, rows)]      -> spreadsheets.values.batchUpdate (USER_ENTERED)
Re-running on an existing sheet first removes the formatting objects this tool owns (never data).
"""
from __future__ import annotations

import re

from dataclasses import dataclass, field
from typing import Any

from ..vocab import Auto, Confidence, Contact, Dnd, LeadType, Review, Web
from .schema import (BREAKDOWN_HEADERS, COL, DAILY_HEADERS, DNC_HEADERS, FIRST_ROW, HEADER_ROW, LAST_COL,
                     LEAD_COLUMNS, LEADS, LOG_HEADERS, REJECTED_HEADERS, SHEET_SETTINGS, TAB_COLORS, TAB_ID,
                     TAB_ORDER, USAGE_HEADERS, L, col_letter, config_lists)
from .views import CITY_COLS, city_explorer_formula, header_of, view_defs, view_formula

FONT = "Roboto"
NAVY, TEAL, GREY_TXT = "#1E3A5F", "#0F766E", "#5F6368"
MACHINE_HDR, TEAM_HDR, FORMULA_HDR, APPS_HDR = "#E8EAED", "#D9EAD3", "#DCE6F1", "#EDE7F6"
GREEN_BG, GREEN_FG = "#D9F2E3", "#14532D"
AMBER_BG, AMBER_FG = "#FEF3C7", "#78350F"
RED_BG, RED_FG = "#FDE2E1", "#7F1D1D"
SAMPLE_FG = "#9AA0A6"
LIST_ROWS = 100
LEADS_ROWS = 2000
VIEW_ROWS = 1000

GREEN_WORDS = [Contact.VERIFIED, Auto.VERIFIED, Review.APPROVED, Dnd.CLEAR, Web.OFFICIAL, Web.NONE_CONFIRMED,
               Confidence.HIGH, "Ready to call", "Won", LeadType.A, LeadType.B]
AMBER_WORDS = [Contact.UNCONFIRMED, Review.PENDING, Auto.NEEDS_REVIEW, Auto.PENDING, Review.MORE, Dnd.NOT_CHECKED,
               Web.NONE_UNCONFIRMED, Web.SOCIAL_ONLY, Confidence.MEDIUM, LeadType.A_UNCONFIRMED, "Check DND first",
               "Waiting for review", "Stale"]
RED_WORDS = [Contact.INVALID, Contact.BOUNCED, Auto.FAILED, Review.REJECTED, Dnd.ON_DND, "Do Not Contact",
             Web.BROKEN, Confidence.LOW, "No - number is on DND", "No - on Do Not Contact", "Lost"]


def rgb(hexs: str) -> dict:
    h = hexs.lstrip("#")
    return {k: round(int(h[i:i + 2], 16) / 255, 3) for k, i in (("red", 0), ("green", 2), ("blue", 4))}


def grid(sheet: str, r0: int, r1: int | None, c0: int, c1: int | None) -> dict:
    g: dict[str, Any] = {"sheetId": TAB_ID[sheet], "startRowIndex": r0, "startColumnIndex": c0}
    if r1 is not None:
        g["endRowIndex"] = r1
    if c1 is not None:
        g["endColumnIndex"] = c1
    return g


def a1(sheet: str, ref: str) -> str:
    return f"'{sheet}'!{ref}"


@dataclass
class Layout:
    requests: list[dict] = field(default_factory=list)
    values: list[tuple[str, list[list[Any]]]] = field(default_factory=list)

    def fmt(self, g: dict, fmt: dict, fields: str) -> None:
        fmt.get("textFormat", {}).pop("fontFamily", None)     # the spreadsheet default font (Roboto) applies
        self.requests.append({"repeatCell": {"range": g, "cell": {"userEnteredFormat": fmt}, "fields": fields}})

    def width(self, sheet: str, c0: int, c1: int, px: int) -> None:
        self.requests.append({"updateDimensionProperties": {
            "range": {"sheetId": TAB_ID[sheet], "dimension": "COLUMNS", "startIndex": c0, "endIndex": c1},
            "properties": {"pixelSize": px}, "fields": "pixelSize"}})

    def validation_list(self, g: dict, list_name: str, strict: bool = True) -> None:
        self.requests.append({"setDataValidation": {"range": g, "rule": {
            "condition": {"type": "ONE_OF_RANGE", "values": [{"userEnteredValue": f"={list_range(list_name)}"}]},
            "strict": strict, "showCustomUi": True}}})

    def protect(self, g: dict, desc: str, warning: bool = True, unprotected: list[dict] | None = None) -> None:
        pr: dict[str, Any] = {"range": g, "description": "WEFIK: " + desc, "warningOnly": warning}
        if unprotected:
            pr["unprotectedRanges"] = unprotected
        self.requests.append({"addProtectedRange": {"protectedRange": pr}})

    def chips(self, g: dict) -> None:
        """Status chips: one regex rule per colour (relative to the range's top-left cell)."""
        ref = f"{col_letter(g['startColumnIndex'])}{g['startRowIndex'] + 1}"
        for words, bg, fg in ((RED_WORDS, RED_BG, RED_FG), (AMBER_WORDS, AMBER_BG, AMBER_FG),
                              (GREEN_WORDS, GREEN_BG, GREEN_FG)):
            pat = "^(" + "|".join(re.escape(w).replace('"', '""') for w in words) + ")$"
            self.requests.append({"addConditionalFormatRule": {"rule": {"ranges": [g], "booleanRule": {
                "condition": {"type": "CUSTOM_FORMULA", "values": [{"userEnteredValue": f'=REGEXMATCH(TO_TEXT({ref}),"{pat}")'}]},
                "format": {"backgroundColor": rgb(bg), "textFormat": {"foregroundColor": rgb(fg)}}}}}})

    def widths(self, sheet: str, ws: list[int]) -> None:
        """Set many column widths, one request per run of equal widths."""
        i = 0
        while i < len(ws):
            j = i
            while j + 1 < len(ws) and ws[j + 1] == ws[i]:
                j += 1
            self.width(sheet, i, j + 1, ws[i])
            i = j + 1


# --------------------------------------------------------------- Config geometry
def list_col(name: str) -> int:
    names = [d.name for d in config_lists()]
    return 4 + names.index(name)       # column E onwards


def list_range(name: str) -> str:
    c = col_letter(list_col(name))
    return f"Config!${c}$4:${c}${3 + LIST_ROWS}"


def setting_rows() -> dict[str, int]:
    out, r = {}, 4
    for s in SHEET_SETTINGS:
        if s[0] != "__H":
            out[s[0]] = r
        r += 1
    return out


# --------------------------------------------------------------- Leads formulas
def lead_formulas() -> dict[str, str]:
    def c(k: str) -> str:
        x = L(k)
        return f"{x}{FIRST_ROW}:{x}"
    idr = f"A{FIRST_ROW}:A"
    log = "'Outreach Log'!A2:B"
    stale_cell = f"Config!$B${setting_rows()['STALE_DAYS']}"
    return {
        "score_bar": f'={{"Score Bar";ARRAYFORMULA(IF({c("score")}="","",IFERROR(REPT("█",ROUND({c("score")}/10))'
                     f'&REPT("░",10-ROUND({c("score")}/10)),"")))}}',
        "stale": f'={{"Stale";ARRAYFORMULA(IF({idr}="","",IF({c("last_verified")}="","Stale",'
                 f'IF(TODAY()-{c("last_verified")}>{stale_cell},"Stale","Fresh"))))}}',
        "last_contact": f'={{"Last Contact";ARRAYFORMULA(IF({idr}="","",IFERROR(VLOOKUP({idr},QUERY({log},'
                        f'"select B, max(A) where B is not null group by B label max(A) \'\'",0),2,FALSE),"")))}}',
        "attempts": f'={{"Attempts";ARRAYFORMULA(IF({idr}="","",IFERROR(VLOOKUP({idr},QUERY({log},'
                    f'"select B, count(A) where B is not null group by B label count(A) \'\'",0),2,FALSE),0)))}}',
        "ready_to_call": (
            f'={{"Ready To Call";ARRAYFORMULA(IF({idr}="","",IF({c("phone_status")}<>"{Contact.VERIFIED}","No verified phone",'
            f"IF(COUNTIF('Do Not Contact'!A:A,{c('phone')})>0,\"No - on Do Not Contact\","
            f'IF(({c("lead_status")}="Do Not Contact")+({c("lead_status")}="Won")+({c("lead_status")}="Lost"),"No - "&{c("lead_status")},'
            f'IF(({c("auto_status")}<>"{Auto.VERIFIED}")+({c("human_review")}<>"{Review.APPROVED}"),"Waiting for review",'
            f'IF({c("dnd_checked")}="{Dnd.ON_DND}","No - number is on DND",IF({c("dnd_checked")}<>"{Dnd.CLEAR}",'
            f'"Check DND first","Ready to call"))))))))}}'),
    }


# --------------------------------------------------------------- builder
def build_layout(existing: dict | None = None, with_samples: bool = True) -> Layout:
    """existing = spreadsheets.get(fields=sheets(properties,conditionalFormats,protectedRanges,bandedRanges,charts),namedRanges)"""
    lay = Layout()
    have = {s["properties"]["title"]: s["properties"]["sheetId"] for s in (existing or {}).get("sheets", [])}
    _reset(lay, existing)
    # Tabs: keep the first existing sheet as "Start Here" (id 0), add the rest with fixed ids.
    for name in TAB_ORDER:
        sid = TAB_ID[name]
        cols = len(LEAD_COLUMNS) + 2 if name == LEADS else 40
        rows = LEADS_ROWS if name == LEADS else VIEW_ROWS
        props = {"sheetId": sid, "title": name, "index": TAB_ORDER.index(name),
                 "gridProperties": {"rowCount": rows, "columnCount": cols},
                 "tabColorStyle": {"rgbColor": rgb(TAB_COLORS.get(name, "#0F766E"))}}
        if name == "Start Here" and 0 in have.values():
            lay.requests.append({"updateSheetProperties": {"properties": {**props, "gridProperties": {
                "rowCount": 200, "columnCount": 12}}, "fields": "title,index,tabColorStyle,gridProperties"}})
        elif name in have:
            lay.requests.append({"updateSheetProperties": {"properties": {"sheetId": have[name], "index": props["index"],
                                 "tabColorStyle": props["tabColorStyle"]}, "fields": "index,tabColorStyle"}})
        else:
            lay.requests.append({"addSheet": {"properties": props}})
    lay.requests.append({"updateSpreadsheetProperties": {"properties": {"defaultFormat": {
        "textFormat": {"fontFamily": FONT, "fontSize": 10}, "verticalAlignment": "MIDDLE"}},
        "fields": "defaultFormat"}})
    _config(lay)
    _leads(lay)
    for v in view_defs():
        _view(lay, v)
    _city_explorer(lay)
    _simple_tab(lay, "Outreach Log", LOG_HEADERS, "Append-only: one row per call, message or email. Type the Lead ID; "
                "business, date and 'logged by' fill in. Rows lock 15 minutes after entry.", team=True)
    _outreach_log_rules(lay)
    _simple_tab(lay, "Do Not Contact", DNC_HEADERS, "Permanent list. Never delete rows. Anything here is never "
                "called, emailed or added as a lead.", team=True)
    _simple_tab(lay, "Rejected", REJECTED_HEADERS, "Nothing is silently dropped: every duplicate, closed or failed "
                "record lands here with the reason.", team=False)
    _daily_report(lay)
    _simple_tab(lay, "AI & Cost Usage", USAGE_HEADERS, "Per day: AI calls and tokens per provider, cache hits, "
                "failures, and paid API calls against their caps.", team=False)
    _dashboard(lay)
    _start_here(lay)
    if with_samples:
        _samples(lay)
    _expand_masks(lay.requests)
    return lay


def _expand_masks(obj: Any) -> None:
    """'userEnteredFormat(a,b)' -> 'userEnteredFormat.a,userEnteredFormat.b' (some API clients reject the short form)."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "fields" and isinstance(v, str) and "(" in v:
                obj[k] = re.sub(r"(\w+)\(([^)]*)\)",
                                lambda m: ",".join(f"{m.group(1)}.{x.strip()}" for x in m.group(2).split(",")), v)
            else:
                _expand_masks(v)
    elif isinstance(obj, list):
        for v in obj:
            _expand_masks(v)


def _reset(lay: Layout, existing: dict | None) -> None:
    if not existing:
        return
    for s in existing.get("sheets", []):
        sid = s["properties"]["sheetId"]
        for _ in s.get("conditionalFormats", []) or []:
            lay.requests.append({"deleteConditionalFormatRule": {"sheetId": sid, "index": 0}})
        for p in s.get("protectedRanges", []) or []:
            if str(p.get("description", "")).startswith("WEFIK:"):
                lay.requests.append({"deleteProtectedRange": {"protectedRangeId": p["protectedRangeId"]}})
        for b in s.get("bandedRanges", []) or []:
            lay.requests.append({"deleteBanding": {"bandedRangeId": b["bandedRangeId"]}})
        for ch in s.get("charts", []) or []:
            lay.requests.append({"deleteEmbeddedObject": {"objectId": ch["chartId"]}})
    for nr in existing.get("namedRanges", []) or []:
        if nr["name"].startswith(("LIST_", "CFG_")):
            lay.requests.append({"deleteNamedRange": {"namedRangeId": nr["namedRangeId"]}})


def _title(lay: Layout, sheet: str, title: str, help_: str, ncols: int) -> None:
    lay.values.append((a1(sheet, "A1"), [[title]]))
    lay.values.append((a1(sheet, "A2"), [[help_]]))
    lay.fmt(grid(sheet, 0, 1, 0, ncols), {"backgroundColor": rgb(NAVY), "textFormat": {
        "foregroundColor": rgb("#FFFFFF"), "bold": True, "fontSize": 13}},
            "userEnteredFormat(backgroundColor,textFormat)")
    lay.fmt(grid(sheet, 1, 2, 0, ncols), {"textFormat": {"foregroundColor": rgb(GREY_TXT), "italic": True,
                                                         "fontFamily": FONT}}, "userEnteredFormat.textFormat")
    lay.requests.append({"updateDimensionProperties": {"range": {"sheetId": TAB_ID[sheet], "dimension": "ROWS",
                         "startIndex": 0, "endIndex": 1}, "properties": {"pixelSize": 34}, "fields": "pixelSize"}})


def _header_row(lay: Layout, sheet: str, row0: int, headers: list[str], colors: list[str] | None = None) -> None:
    lay.values.append((a1(sheet, f"A{row0 + 1}"), [headers]))
    _color_runs(lay, sheet, row0, colors or [NAVY] * len(headers))
    lay.requests.append({"updateSheetProperties": {"properties": {"sheetId": TAB_ID[sheet], "gridProperties": {
        "frozenRowCount": row0 + 1}}, "fields": "gridProperties.frozenRowCount"}})


def _color_runs(lay: Layout, sheet: str, row0: int, colors: list[str], offset: int = 0) -> None:
    i = 0
    while i < len(colors):
        j = i
        while j + 1 < len(colors) and colors[j + 1] == colors[i]:
            j += 1
        bg = colors[i]
        fg = "#FFFFFF" if bg in (NAVY, TEAL) else "#202124"
        lay.fmt(grid(sheet, row0, row0 + 1, offset + i, offset + j + 1), {"backgroundColor": rgb(bg), "wrapStrategy": "WRAP",
                "textFormat": {"bold": True, "foregroundColor": rgb(fg)}, "verticalAlignment": "MIDDLE"},
                "userEnteredFormat(backgroundColor,textFormat,wrapStrategy,verticalAlignment)")
        i = j + 1


def _config(lay: Layout) -> None:
    sh = "Config"
    _title(lay, sh, "Config — admins only. Lists feed every dropdown; worker settings mirror config.yaml.",
           "Change values in column B only. Do not rename keys in column A.", 22)
    lay.values.append((a1(sh, "A3"), [["Setting", "Value", "What it does"]]))
    rows, r = [], 4
    for s in SHEET_SETTINGS:
        if s[0] == "__H":
            rows.append([s[1], "", ""])
            lay.fmt(grid(sh, r - 1, r, 0, 3), {"backgroundColor": rgb(TEAL), "textFormat": {
                "bold": True, "foregroundColor": rgb("#FFFFFF")}},
                    "userEnteredFormat(backgroundColor,textFormat)")
        else:
            rows.append([s[0], s[1], s[2]])
            lay.requests.append({"addNamedRange": {"namedRange": {"name": f"CFG_{s[0]}",
                                 "range": grid(sh, r - 1, r, 1, 2)}}})
            if isinstance(s[1], bool):
                lay.requests.append({"setDataValidation": {"range": grid(sh, r - 1, r, 1, 2),
                                     "rule": {"condition": {"type": "BOOLEAN"}}}})
            if not s[3]:
                lay.fmt(grid(sh, r - 1, r, 0, 3), {"textFormat": {"foregroundColor": rgb(GREY_TXT),
                        "fontFamily": FONT}}, "userEnteredFormat.textFormat")
        r += 1
    lay.values.append((a1(sh, "A4"), rows))
    _header_row(lay, sh, 2, ["Setting", "Value", "What it does"], [NAVY, NAVY, NAVY])
    lists = config_lists()
    lay.values.append((a1(sh, f"{col_letter(4)}3"), [[d.title + ("" if d.editable else " (fixed)") for d in lists]]))
    for d in lists:
        c = list_col(d.name)
        lay.values.append((a1(sh, f"{col_letter(c)}4"), [[v] for v in d.values]))
        lay.requests.append({"addNamedRange": {"namedRange": {"name": f"LIST_{d.name}",
                             "range": grid(sh, 3, 3 + LIST_ROWS, c, c + 1)}}})

    _color_runs(lay, sh, 2, [TEAM_HDR if d.editable else MACHINE_HDR for d in lists], offset=4)
    lay.width(sh, 4, 4 + len(lists), 150)
    lay.width(sh, 0, 1, 200)
    lay.width(sh, 1, 2, 220)
    lay.width(sh, 2, 3, 460)
    lay.width(sh, 3, 4, 24)
    lay.fmt(grid(sh, 3, 3 + len(rows), 2, 3), {"wrapStrategy": "WRAP"}, "userEnteredFormat.wrapStrategy")
    lay.protect(grid(sh, 0, None, 0, None), "Config is admin-only", warning=False)


def _leads(lay: Layout) -> None:
    sh = LEADS
    n = len(LEAD_COLUMNS)
    # Row 1: group band
    band, start = [], 0
    groups = [c.g for c in LEAD_COLUMNS]
    lay.values.append((a1(sh, "A1"), [[g if i == 0 or groups[i - 1] != g else "" for i, g in enumerate(groups)]]))
    i = 0
    while i < n:
        j = i
        while j + 1 < n and groups[j + 1] == groups[i]:
            j += 1
        # Columns A:B are frozen, so a merge may not straddle column B/C.
        a = max(i, 2) if i < 2 <= j else i
        if j > a:
            lay.requests.append({"mergeCells": {"range": grid(sh, 0, 1, a, j + 1), "mergeType": "MERGE_ALL"}})
        i = j + 1
    lay.fmt(grid(sh, 0, 1, 0, n), {"backgroundColor": rgb(NAVY), "horizontalAlignment": "CENTER", "textFormat": {
        "bold": True, "foregroundColor": rgb("#FFFFFF")}},
            "userEnteredFormat(backgroundColor,horizontalAlignment,textFormat)")
    # Row 2: headers (formula columns get their header from the formula itself)
    formulas = lead_formulas()
    hdr_vals = [formulas.get(c.key, c.h) for c in LEAD_COLUMNS]
    lay.values.append((a1(sh, f"A{HEADER_ROW}"), [hdr_vals]))
    color = {"M": MACHINE_HDR, "T": TEAM_HDR, "D": TEAM_HDR, "A": APPS_HDR, "F": FORMULA_HDR}
    _color_runs(lay, sh, 1, [color[c.o] for c in LEAD_COLUMNS])
    lay.widths(sh, [c.w for c in LEAD_COLUMNS])
    for i, c in enumerate(LEAD_COLUMNS):
        g = grid(sh, FIRST_ROW - 1, LEADS_ROWS, i, i + 1)
        if c.f == "date":
            lay.fmt(g, {"numberFormat": {"type": "DATE", "pattern": "dd-mmm-yyyy"}}, "userEnteredFormat.numberFormat")
        elif c.f == "text":
            lay.fmt(g, {"numberFormat": {"type": "TEXT"}}, "userEnteredFormat.numberFormat")
        elif c.f == "int":
            lay.fmt(g, {"numberFormat": {"type": "NUMBER", "pattern": "0"}}, "userEnteredFormat.numberFormat")
        elif c.f == "rating":
            lay.fmt(g, {"numberFormat": {"type": "NUMBER", "pattern": "0.0"}}, "userEnteredFormat.numberFormat")
        elif c.f == "wrap":
            lay.fmt(g, {"wrapStrategy": "CLIP"}, "userEnteredFormat.wrapStrategy")
        elif c.f == "check":
            lay.requests.append({"setDataValidation": {"range": g, "rule": {"condition": {"type": "BOOLEAN"}}}})
        if c.lst:
            lay.validation_list(g, c.lst)
        if c.hide:
            lay.requests.append({"updateDimensionProperties": {"range": {"sheetId": TAB_ID[sh], "dimension": "COLUMNS",
                                 "startIndex": i, "endIndex": i + 1}, "properties": {"hiddenByUser": True},
                                 "fields": "hiddenByUser"}})
        if c.o == "F":
            lay.fmt(g, {"backgroundColor": rgb("#F8FAFC")}, "userEnteredFormat.backgroundColor")
    lay.requests.append({"updateDimensionProperties": {"range": {"sheetId": TAB_ID[sh], "dimension": "ROWS",
                         "startIndex": 1, "endIndex": 2}, "properties": {"pixelSize": 48}, "fields": "pixelSize"}})
    lay.requests.append({"updateSheetProperties": {"properties": {"sheetId": TAB_ID[sh], "gridProperties": {
        "frozenRowCount": 2, "frozenColumnCount": 2}}, "fields": "gridProperties(frozenRowCount,frozenColumnCount)"}})
    data = grid(sh, FIRST_ROW - 1, LEADS_ROWS, 0, n)
    _sample_rule(lay, data, "$A3")
    lay.chips(data)
    sc = COL["score"]
    lay.requests.append({"addConditionalFormatRule": {"rule": {"ranges": [grid(sh, FIRST_ROW - 1, LEADS_ROWS, sc, sc + 1)],
                         "gradientRule": {"minpoint": {"type": "NUMBER", "value": "0", "color": rgb("#FFFFFF")},
                                          "midpoint": {"type": "NUMBER", "value": "50", "color": rgb("#BBF7D0")},
                                          "maxpoint": {"type": "NUMBER", "value": "100", "color": rgb("#22C55E")}}}}})
    sb = COL["score_bar"]
    lay.fmt(grid(sh, FIRST_ROW - 1, LEADS_ROWS, sb, sb + 1), {"textFormat": {"foregroundColor": rgb("#16A34A"),
            "fontFamily": FONT}}, "userEnteredFormat.textFormat.foregroundColor")
    lay.requests.append({"addBanding": {"bandedRange": {"range": grid(sh, 1, LEADS_ROWS, 0, n), "rowProperties": {
        "headerColorStyle": {"rgbColor": rgb(MACHINE_HDR)}, "firstBandColorStyle": {"rgbColor": rgb("#FFFFFF")},
        "secondBandColorStyle": {"rgbColor": rgb("#F8FAFC")}}}}})
    lay.requests.append({"setBasicFilter": {"filter": {"range": grid(sh, 1, LEADS_ROWS, 0, n)}}})
    lay.protect(grid(sh, 0, 2, 0, n), "Leads headers and formulas", warning=True)
    i = 0
    while i < n:
        if LEAD_COLUMNS[i].o in ("M", "F", "A"):
            j = i
            while j + 1 < n and LEAD_COLUMNS[j + 1].o in ("M", "F", "A"):
                j += 1
            lay.protect(grid(sh, 2, LEADS_ROWS, i, j + 1), "machine columns (worker / formulas / Apps Script)")
            i = j + 1
        else:
            i += 1


def _sample_rule(lay: Layout, g: dict, ref: str) -> None:
    lay.requests.append({"addConditionalFormatRule": {"index": 0, "rule": {"ranges": [g], "booleanRule": {
        "condition": {"type": "CUSTOM_FORMULA", "values": [{"userEnteredValue": f'=LEFT({ref},6)="SAMPLE"'}]},
        "format": {"textFormat": {"foregroundColor": rgb(SAMPLE_FG), "italic": True}}}}}})


def _view(lay: Layout, v) -> None:
    sh = v.name
    headers = ([v.input_header] if v.input_header else []) + [header_of(c) for c in v.cols]
    n = len(headers)
    _title(lay, sh, v.title, v.help, n)
    _header_row(lay, sh, 2, headers, [TEAM_HDR if (v.input_header and i == 0) else NAVY for i in range(n)])
    start_col = "B" if v.input_header else "A"
    lay.values.append((a1(sh, f"{start_col}4"), [[view_formula(v)]]))
    off = 1 if v.input_header else 0
    lay.width(sh, 0, n, 135)                       # uniform widths keep the request small; name column wider
    lay.width(sh, off + 1, off + 2, 230)
    for i, c in enumerate(v.cols):
        if c.key and LEAD_COLUMNS[COL[c.key]].f == "date" or c.key == "next_followup":
            lay.fmt(grid(sh, 3, VIEW_ROWS, i + off, i + off + 1),
                    {"numberFormat": {"type": "DATE", "pattern": "dd-mmm-yyyy"}}, "userEnteredFormat.numberFormat")
    unprot = []
    if v.input_header:
        g = grid(sh, 3, VIEW_ROWS, 0, 1)
        lay.validation_list(g, v.input_list)
        lay.fmt(g, {"backgroundColor": rgb("#F0FDF4")}, "userEnteredFormat.backgroundColor")
        unprot.append(g)
    if v.name_cell:
        lay.values.append((a1(sh, "A2:C2"), [["Your name:", "", v.help]]))
        lay.validation_list(grid(sh, 1, 2, 1, 2), "AGENTS", strict=False)
        lay.fmt(grid(sh, 1, 2, 1, 2), {"backgroundColor": rgb("#F0FDF4"), "textFormat": {"italic": False,
                "bold": True, "foregroundColor": rgb("#202124")}}, "userEnteredFormat(backgroundColor,textFormat)")
        unprot.append(grid(sh, 1, 2, 1, 2))
    data = grid(sh, 3, VIEW_ROWS, 0, n)
    _sample_rule(lay, data, "$A4" if not v.input_header else "$B4")
    lay.chips(data)
    lay.requests.append({"addBanding": {"bandedRange": {"range": grid(sh, 2, VIEW_ROWS, 0, n), "rowProperties": {
        "headerColorStyle": {"rgbColor": rgb(NAVY)}, "firstBandColorStyle": {"rgbColor": rgb("#FFFFFF")},
        "secondBandColorStyle": {"rgbColor": rgb("#F8FAFC")}}}}})
    lay.requests.append({"updateSheetProperties": {"properties": {"sheetId": TAB_ID[sh], "gridProperties": {
        "frozenRowCount": 3, "frozenColumnCount": 2 + off}}, "fields": "gridProperties(frozenRowCount,frozenColumnCount)"}})
    lay.protect(grid(sh, 0, None, 0, None), f"{sh} is a formula view", warning=True, unprotected=unprot or None)


def _city_explorer(lay: Layout) -> None:
    sh = "City Explorer"
    headers = [LEAD_COLUMNS[COL[k]].h for k in CITY_COLS]
    n = len(headers)
    _title(lay, sh, "City Explorer — choose a city and a category", "", n)
    lay.values.append((a1(sh, "A2:E2"), [["City:", "Pune", "Category:", "All", "← choose a city and a category"]]))
    lay.validation_list(grid(sh, 1, 2, 1, 2), "CITIES")
    lay.values.append((a1(sh, "AH1"), [["All"]] + [[c] for c in __import__("wefik.vocab", fromlist=["x"]).CATEGORIES]))
    lay.requests.append({"setDataValidation": {"range": grid(sh, 1, 2, 3, 4), "rule": {"condition": {
        "type": "ONE_OF_RANGE", "values": [{"userEnteredValue": "='City Explorer'!$AH$1:$AH$9"}]},
        "strict": True, "showCustomUi": True}}})
    lay.requests.append({"updateDimensionProperties": {"range": {"sheetId": TAB_ID[sh], "dimension": "COLUMNS",
                         "startIndex": 33, "endIndex": 34}, "properties": {"hiddenByUser": True}, "fields": "hiddenByUser"}})
    for cidx in (1, 3):
        lay.fmt(grid(sh, 1, 2, cidx, cidx + 1), {"backgroundColor": rgb("#F0FDF4"), "textFormat": {"bold": True,
                "italic": False, "foregroundColor": rgb("#202124")}}, "userEnteredFormat(backgroundColor,textFormat)")
    _header_row(lay, sh, 2, headers)
    lay.values.append((a1(sh, "A4"), [[city_explorer_formula()]]))
    lay.width(sh, 0, n, 135)
    lay.width(sh, 1, 2, 230)
    data = grid(sh, 3, VIEW_ROWS, 0, n)
    _sample_rule(lay, data, "$A4")
    lay.chips(data)
    lay.protect(grid(sh, 0, None, 0, None), "City Explorer is a formula view", True,
                [grid(sh, 1, 2, 1, 2), grid(sh, 1, 2, 3, 4)])


def _simple_tab(lay: Layout, sh: str, headers: list[str], help_: str, team: bool) -> None:
    lay.values.append((a1(sh, "A1"), [headers]))
    _color_runs(lay, sh, 0, [TEAM_HDR if team else NAVY] * len(headers))
    lay.width(sh, 0, len(headers), 150)
    lay.requests.append({"updateSheetProperties": {"properties": {"sheetId": TAB_ID[sh], "gridProperties": {
        "frozenRowCount": 1}}, "fields": "gridProperties.frozenRowCount"}})
    lay.requests.append({"addBanding": {"bandedRange": {"range": grid(sh, 0, VIEW_ROWS, 0, len(headers)), "rowProperties": {
        "headerColorStyle": {"rgbColor": rgb(TEAM_HDR if team else NAVY)}, "firstBandColorStyle": {"rgbColor": rgb("#FFFFFF")},
        "secondBandColorStyle": {"rgbColor": rgb("#F8FAFC")}}}}})
    # A note on the header explains the tab (keeps row 1 = headers so formulas and appends stay simple)
    lay.requests.append({"updateCells": {"rows": [{"values": [{"note": help_}]}], "fields": "note",
                                         "start": {"sheetId": TAB_ID[sh], "rowIndex": 0, "columnIndex": 0}}})
    if not team:
        lay.protect(grid(sh, 0, None, 0, None), f"{sh} is written by the worker")
    else:
        lay.protect(grid(sh, 0, 1, 0, len(headers)), f"{sh} headers")


def _outreach_log_rules(lay: Layout) -> None:
    sh = "Outreach Log"
    for c, lst in ((3, "CHANNELS"), (4, "AGENTS"), (5, "OUTCOMES")):
        lay.validation_list(grid(sh, 1, VIEW_ROWS, c, c + 1), lst)
    for c in (0, 7):
        g = grid(sh, 1, VIEW_ROWS, c, c + 1)
        lay.fmt(g, {"numberFormat": {"type": "DATE", "pattern": "dd-mmm-yyyy"}}, "userEnteredFormat.numberFormat")
        lay.requests.append({"setDataValidation": {"range": g, "rule": {"condition": {"type": "DATE_IS_VALID"}, "strict": True}}})
    lay.fmt(grid(sh, 1, VIEW_ROWS, 8, 9), {"numberFormat": {"type": "DATE_TIME", "pattern": "dd-mmm-yyyy hh:mm"}},
            "userEnteredFormat.numberFormat")
    lay.width(sh, 6, 7, 300)
    _sample_rule(lay, grid(sh, 1, VIEW_ROWS, 0, len(LOG_HEADERS)), "$B2")
    lay.fmt(grid("Do Not Contact", 1, VIEW_ROWS, 0, 1), {"numberFormat": {"type": "TEXT"}}, "userEnteredFormat.numberFormat")
    lay.fmt(grid("Do Not Contact", 1, VIEW_ROWS, 4, 5), {"numberFormat": {"type": "DATE", "pattern": "dd-mmm-yyyy"}},
            "userEnteredFormat.numberFormat")


def _daily_report(lay: Layout) -> None:
    sh = "Daily Report"
    _simple_tab(lay, sh, DAILY_HEADERS + [""] + BREAKDOWN_HEADERS, "Written by every worker run: counts per stage, "
                "rejection reasons, per-source/city/category yield, AI usage and cost.", team=False)
    off = len(DAILY_HEADERS) + 1
    lay.width(sh, len(DAILY_HEADERS), off, 20)
    lay.width(sh, 10, 12, 260)
    lay.fmt(grid(sh, 1, VIEW_ROWS, 0, 1), {"numberFormat": {"type": "DATE", "pattern": "dd-mmm-yyyy"}}, "userEnteredFormat.numberFormat")
    lay.fmt(grid(sh, 1, VIEW_ROWS, off, off + 1), {"numberFormat": {"type": "DATE", "pattern": "dd-mmm-yyyy"}}, "userEnteredFormat.numberFormat")
    lay.fmt(grid("AI & Cost Usage", 1, VIEW_ROWS, 0, 1), {"numberFormat": {"type": "DATE", "pattern": "dd-mmm-yyyy"}}, "userEnteredFormat.numberFormat")
    lay.fmt(grid("AI & Cost Usage", 1, VIEW_ROWS, 10, 11), {"numberFormat": {"type": "CURRENCY", "pattern": "$0.0000"}}, "userEnteredFormat.numberFormat")


# --------------------------------------------------------------- Dashboard
def _dashboard(lay: Layout) -> None:
    sh = "Dashboard"
    def c(k: str) -> str:
        x = L(k)
        return f"Leads!${x}${FIRST_ROW}:${x}"
    real = f'{c("lead_id")},"<>SAMPLE*",{c("lead_id")},"<>"'
    lay.requests.append({"updateSheetProperties": {"properties": {"sheetId": TAB_ID[sh], "gridProperties": {
        "hideGridlines": True}}, "fields": "gridProperties.hideGridlines"}})
    lay.values.append((a1(sh, "B1"), [["WEFIK Lead Engine — Dashboard"]]))
    lay.values.append((a1(sh, "B2"), [["Real leads only: grey [SAMPLE] rows are never counted. Updates by itself."]]))
    lay.fmt(grid(sh, 0, 1, 1, 16), {"textFormat": {"bold": True, "fontSize": 18, "foregroundColor": rgb(NAVY),
            "fontFamily": FONT}}, "userEnteredFormat.textFormat")
    lay.fmt(grid(sh, 1, 2, 1, 16), {"textFormat": {"italic": True, "foregroundColor": rgb(GREY_TXT)}},
            "userEnteredFormat.textFormat")
    V = Contact.VERIFIED
    kpis = [
        ("Leads in sheet", f"=COUNTIFS({real})", NAVY),
        ("Auto-Verified", f'=COUNTIFS({real},{c("auto_status")},"{Auto.VERIFIED}")', TEAL),
        ("Verified + Approved", f'=COUNTIFS({real},{c("auto_status")},"{Auto.VERIFIED}",{c("human_review")},"{Review.APPROVED}")', "#15803D"),
        ("Waiting for review", f"=MAX(0,COUNTA('Needs Review'!B4:B)-COUNTIF('Needs Review'!B4:B,\"SAMPLE*\")-COUNTIF('Needs Review'!B4:B,\"Nothing*\"))", "#D97706"),
        ("Verified phones", f'=COUNTIFS({real},{c("phone_status")},"{V}")', "#2563EB"),
        ("Verified emails", f'=COUNTIFS({real},{c("email_status")},"{V}")', "#7C3AED"),
        ("Ready to call", f'=COUNTIFS({real},{c("ready_to_call")},"Ready to call")', "#15803D"),
    ]
    quality = [
        ("Leads without source URL (must be 0)", f'=COUNTIFS({real},{c("sources")},"")', "zero"),
        ("Verified contacts without evidence (must be 0)",
         f'=COUNTIFS({real},{c("phone_status")},"{V}",{c("evidence_note")},"")+COUNTIFS({real},{c("email_status")},"{V}",{c("evidence_note")},"")', "zero"),
        ("Stale leads", f'=COUNTIFS({real},{c("stale")},"Stale")', "info"),
        ("Invalid or bounced emails", f'=COUNTIFS({real},{c("email_status")},"{Contact.INVALID}")+COUNTIFS({real},{c("email_status")},"{Contact.BOUNCED}")', "info"),
        ("Rejected records (all time)", "=MAX(0,COUNTA(Rejected!A2:A))", "info"),
        ("Do Not Contact entries", "=MAX(0,COUNTA('Do Not Contact'!A2:A)+COUNTA('Do Not Contact'!B2:B)-COUNTIFS('Do Not Contact'!A2:A,\"<>\",'Do Not Contact'!B2:B,\"<>\"))", "info"),
    ]
    _tiles(lay, sh, 3, "Pipeline", kpis)
    _tiles(lay, sh, 7, "Data quality", [(t, f, "#B91C1C" if k == "zero" else "#475569") for t, f, k in quality])
    for i in range(len(quality)):
        col = 1 + i * 2
        lay.requests.append({"addConditionalFormatRule": {"rule": {"ranges": [grid(sh, 8, 9, col, col + 2)], "booleanRule": {
            "condition": {"type": "CUSTOM_FORMULA", "values": [{"userEnteredValue": f"=AND({col_letter(col)}$10>0,{i}<2)"}]},
            "format": {"backgroundColor": rgb(RED_BG)}}}}})
    lay.widths(sh, [24] + [92] * 15)
    # chart data (columns S..AF), formulas only
    cats = __import__("wefik.vocab", fromlist=["x"]).CATEGORIES
    lay.values.append((a1(sh, "S3"), [["Chart data (formulas — do not edit)"]]))
    lay.values.append((a1(sh, "S4"), [["Category", "Leads"]] + [[k, f'=COUNTIFS({real},{c("category")},"{k}")'] for k in cats]))
    lay.values.append((a1(sh, "V4"), [["City", "Leads"]]))
    lay.values.append((a1(sh, "V5"), [[f'=IFERROR(QUERY(FILTER({{{c("city")}}},{c("city")}<>"",LEFT({c("lead_id")},6)<>"SAMPLE"),'
                                       f'"select Col1, count(Col1) group by Col1 order by count(Col1) desc limit 10 label count(Col1) \'\'",0),"")', ""]]))
    funnel = [["Stage", "Count"],
              ["Discovered (all time)", "=SUM('Daily Report'!B2:B)"],
              ["Pushed to Sheet", f"=COUNTIFS({real})"],
              ["Auto-Verified", f'=COUNTIFS({real},{c("auto_status")},"{Auto.VERIFIED}")'],
              ["Approved", f'=COUNTIFS({real},{c("human_review")},"{Review.APPROVED}")'],
              ["Contacted", f'=COUNTIFS({real},{c("attempts")},">0")'],
              ["Won", f'=COUNTIFS({real},{c("lead_status")},"Won")']]
    lay.values.append((a1(sh, "Y4"), funnel))
    lay.values.append((a1(sh, "AB4"), [["Date", "Pushed"]]))
    lay.values.append((a1(sh, "AB5"), [["=IFERROR(SORT(FILTER({'Daily Report'!A2:A,'Daily Report'!I2:I},'Daily Report'!A2:A<>\"\"),1,TRUE),\"\")", ""]]))
    lay.fmt(grid(sh, 4, 400, 27, 28), {"numberFormat": {"type": "DATE", "pattern": "dd-mmm"}}, "userEnteredFormat.numberFormat")
    lay.fmt(grid(sh, 2, 400, 18, 32), {"textFormat": {"foregroundColor": rgb(GREY_TXT), "fontSize": 8}},
            "userEnteredFormat.textFormat")
    _chart(lay, sh, "Leads by category", "COLUMN", 18, 4, 5 + len(cats), 12, 1)
    _chart(lay, sh, "Top 10 cities", "BAR", 21, 4, 15, 12, 9)
    _chart(lay, sh, "Funnel", "BAR", 24, 4, 11, 31, 1)
    _chart(lay, sh, "Leads pushed per day", "LINE", 27, 4, 400, 31, 9)
    lay.protect(grid(sh, 0, None, 0, None), "Dashboard is formulas")


def _tiles(lay: Layout, sh: str, row: int, section: str, tiles: list[tuple[str, str, str]]) -> None:
    lay.values.append((a1(sh, f"B{row}"), [[section.upper()]]))
    lay.fmt(grid(sh, row - 1, row, 1, 2), {"textFormat": {"bold": True, "foregroundColor": rgb(TEAL)}},
            "userEnteredFormat.textFormat")
    for i, (label, formula, color) in enumerate(tiles):
        col = 1 + i * 2
        lay.requests.append({"mergeCells": {"range": grid(sh, row, row + 1, col, col + 2), "mergeType": "MERGE_ALL"}})
        lay.requests.append({"mergeCells": {"range": grid(sh, row + 1, row + 2, col, col + 2), "mergeType": "MERGE_ALL"}})
        lay.values.append((a1(sh, f"{col_letter(col)}{row + 1}"), [[label]]))
        lay.values.append((a1(sh, f"{col_letter(col)}{row + 2}"), [[formula]]))
        lay.fmt(grid(sh, row, row + 1, col, col + 2), {"backgroundColor": rgb(color), "wrapStrategy": "WRAP",
                "horizontalAlignment": "CENTER", "textFormat": {"bold": True, "fontSize": 9,
                "foregroundColor": rgb("#FFFFFF")}},
                "userEnteredFormat(backgroundColor,wrapStrategy,horizontalAlignment,textFormat)")
        lay.fmt(grid(sh, row + 1, row + 2, col, col + 2), {"backgroundColor": rgb("#F8FAFC"), "horizontalAlignment": "CENTER",
                "textFormat": {"bold": True, "fontSize": 22, "foregroundColor": rgb(color)},
                "numberFormat": {"type": "NUMBER", "pattern": "#,##0"}},
                "userEnteredFormat(backgroundColor,horizontalAlignment,textFormat,numberFormat)")
    lay.requests.append({"updateDimensionProperties": {"range": {"sheetId": TAB_ID[sh], "dimension": "ROWS",
                         "startIndex": row, "endIndex": row + 1}, "properties": {"pixelSize": 36}, "fields": "pixelSize"}})
    lay.requests.append({"updateDimensionProperties": {"range": {"sheetId": TAB_ID[sh], "dimension": "ROWS",
                         "startIndex": row + 1, "endIndex": row + 2}, "properties": {"pixelSize": 52}, "fields": "pixelSize"}})


def _chart(lay: Layout, sh: str, title: str, kind: str, col0: int, row0: int, row1: int, anchor_row: int, anchor_col: int) -> None:
    sid = TAB_ID[sh]
    dom = {"sourceRange": {"sources": [{"sheetId": sid, "startRowIndex": row0, "endRowIndex": row1,
                                        "startColumnIndex": col0, "endColumnIndex": col0 + 1}]}}
    ser = {"sourceRange": {"sources": [{"sheetId": sid, "startRowIndex": row0, "endRowIndex": row1,
                                        "startColumnIndex": col0 + 1, "endColumnIndex": col0 + 2}]}}
    lay.requests.append({"addChart": {"chart": {"spec": {
        "title": title, "fontName": FONT,
        "basicChart": {"chartType": kind, "legendPosition": "NO_LEGEND", "headerCount": 0,
                       "domains": [{"domain": dom}],
                       "series": [{"series": ser, "targetAxis": "LEFT_AXIS" if kind != "BAR" else "BOTTOM_AXIS",
                                   "colorStyle": {"rgbColor": rgb(TEAL)}}]}},
        "position": {"overlayPosition": {"anchorCell": {"sheetId": sid, "rowIndex": anchor_row, "columnIndex": anchor_col},
                                         "widthPixels": 720, "heightPixels": 300}}}}})


# --------------------------------------------------------------- Start Here
START_TEXT = [
    ("WEFIK Lead Sheet — start here", "title"),
    ("This sheet is your whole tool. A worker program fills it with checked business leads every day.", ""),
    ("The golden rule: never type a guess. An empty cell is fine; a wrong one costs us trust.", "bold"),
    ("", ""),
    ("YOUR DAY", "head"),
    ("1. Follow-ups Due — call back everyone you promised, most overdue first.", ""),
    ("2. Needs Review — open the Maps / Site / Source links, then pick Approve, Reject or Need more info in column A. "
     "Put your name in B2 once.", ""),
    ("3. Phone Contacts — check the number on the DND register, then set column A to Clear or On DND. "
     "Call only rows that say 'Ready to call'.", ""),
    ("4. Outreach Log — add one row after every call, WhatsApp or email: type the Lead ID, pick Channel, Agent and Outcome.", ""),
    ("5. Won or lost? Change Lead Status in the Leads tab.", ""),
    ("", ""),
    ("WHAT THE COLOURS MEAN", "head"),
    ("Green = verified / approved / ready.  Amber = pending, needs a person, or stale.  Red = failed, rejected, invalid, DND.", ""),
    ("Grey italic rows starting with [SAMPLE] are demo data. They are never counted and never contacted.", ""),
    ("Column headers: grey = filled by the worker (don't type there), green = yours to edit, blue = formulas.", ""),
    ("", ""),
    ("WHERE THINGS ARE", "head"),
    ("Verified Prospects and the 8 category tabs: leads that passed every automatic check AND a person approved.", ""),
    ("Email Contacts / Phone Contacts: only contacts found on the business's own website or listing, with the exact "
     "text as proof (column 'Evidence' in Leads).", ""),
    ("City Explorer: pick a city in B2 and a category in D2.", ""),
    ("Do Not Contact: permanent. If someone asks not to be contacted, choose Outcome 'Asked not to contact' "
     "or type their number/email here. Never delete rows from it.", ""),
    ("Rejected: duplicates, closed businesses and records that failed checks, each with a reason.", ""),
    ("Daily Report and AI & Cost Usage: what the worker did each day and what it cost.", ""),
    ("", ""),
    ("EMAILS", "head"),
    ("Drafts are written only from verified facts. Read every draft, fix anything wrong, then tick Approved To Email. "
     "Sending stays OFF until an admin switches it on in Config.", ""),
    ("", ""),
    ("SOMETHING LOOKS WRONG?", "head"),
    ("Don't delete rows or columns. Tell the sheet owner: running 'wefik sheet init' on the worker repairs the layout "
     "without touching your data.", ""),
    ("First time here? Use the menu WEFIK → Install edit helper (once per person) so reviews and log rows record your name.", ""),
    ("", ""),
    ("Data: Overture Maps Foundation; Foursquare Open Source Places (Apache 2.0); © OpenStreetMap contributors (ODbL).", ""),
]


def _start_here(lay: Layout) -> None:
    sh = "Start Here"
    lay.values.append((a1(sh, "B2"), [[t] for t, _ in START_TEXT]))
    lay.requests.append({"updateSheetProperties": {"properties": {"sheetId": TAB_ID[sh], "gridProperties": {
        "hideGridlines": True}}, "fields": "gridProperties.hideGridlines"}})
    lay.width(sh, 0, 1, 30)
    lay.width(sh, 1, 2, 900)
    lay.fmt(grid(sh, 1, 1 + len(START_TEXT), 1, 2), {"wrapStrategy": "WRAP", "textFormat": {"fontSize": 11,
            "fontFamily": FONT}}, "userEnteredFormat(wrapStrategy,textFormat)")
    for i, (_, kind) in enumerate(START_TEXT):
        r = 1 + i
        if kind == "title":
            lay.fmt(grid(sh, r, r + 1, 1, 2), {"textFormat": {"bold": True, "fontSize": 20, "foregroundColor": rgb(NAVY),
                    "fontFamily": FONT}}, "userEnteredFormat.textFormat")
        elif kind == "head":
            lay.fmt(grid(sh, r, r + 1, 1, 2), {"textFormat": {"bold": True, "fontSize": 11, "foregroundColor": rgb(TEAL),
                    "fontFamily": FONT}}, "userEnteredFormat.textFormat")
        elif kind == "bold":
            lay.fmt(grid(sh, r, r + 1, 1, 2), {"textFormat": {"bold": True, "fontSize": 11, "foregroundColor": rgb("#B91C1C"),
                    "fontFamily": FONT}}, "userEnteredFormat.textFormat")
    lay.protect(grid(sh, 0, None, 0, None), "Start Here guide")


# --------------------------------------------------------------- SAMPLE rows
def sample_leads() -> list[dict[str, Any]]:
    from .samples import SAMPLE_LEADS
    return SAMPLE_LEADS


def _samples(lay: Layout) -> None:
    from .samples import sample_log_rows, sample_rows
    rows = sample_rows()
    lay.values.append((a1(LEADS, f"A{FIRST_ROW}"), rows))
    lay.values.append((a1("Outreach Log", "A2"), sample_log_rows()))
