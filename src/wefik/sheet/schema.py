"""Single source of truth for the Sheet: tabs, Leads columns, ownership, views.

Ownership:
  M = machine (written only by the worker; grey header; warning-protected)
  T = team (never written by the worker after the row exists; green header)
  D = team-owned draft: the worker fills it ONLY when the cell is empty (Draft Subject / Body)
  A = written by Apps Script (Gmail ids and send results)
  F = formula column (header-row ARRAYFORMULA; nobody types here)
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..vocab import CATEGORIES

LEADS = "Leads"
HEADER_ROW = 2          # row 1 = group band, row 2 = headers
FIRST_ROW = 3           # data starts here
VIEW_FIRST_ROW = 4      # views: row 1 title, row 2 help/selectors, row 3 headers


@dataclass(frozen=True)
class Col:
    key: str
    h: str
    g: str
    o: str = "M"
    w: int = 120
    lst: str = ""        # dropdown list name (Config named range LIST_<lst>)
    f: str = ""          # format: date, datetime, int, rating, check, wrap, text
    hide: bool = False
    status: str = ""     # chip colouring family: contact/web/auto/review/conf/dnd/stale/ready/type/status


LEAD_COLUMNS: list[Col] = [
    Col("lead_id", "Lead ID", "Business", w=95),
    Col("name", "Business Name", "Business", w=220),
    Col("category", "Category", "Business", w=150),
    Col("city", "City", "Business", w=100),
    Col("state", "State", "Business", w=110),
    Col("pin", "PIN", "Business", w=70, f="text"),
    Col("address", "Address", "Business", w=240),
    Col("phone", "Phone", "Contacts", w=140, f="text"),
    Col("phone_status", "Phone Status", "Contacts", w=190, status="contact"),
    Col("phone_type", "Phone Type", "Contacts", w=90),
    Col("email", "Email", "Contacts", w=200),
    Col("email_status", "Email Status", "Contacts", w=190, status="contact"),
    Col("email_type", "Email Type", "Contacts", w=120),
    Col("email_source_url", "Email Source URL", "Contacts", w=180),
    Col("owner_name", "Owner Name", "Contacts", o="T", w=140),
    Col("owner_status", "Owner Name Status", "Contacts", o="T", w=150, lst="OWNER_STATUS"),
    Col("website", "Website URL", "Online presence", w=200),
    Col("website_status", "Website Status", "Online presence", w=210, status="web"),
    Col("gbp_link", "Google Maps Link", "Online presence", w=150),
    Col("facebook", "Facebook", "Online presence", w=150),
    Col("instagram", "Instagram", "Online presence", w=150),
    Col("rating", "Rating", "Online presence", w=60, f="rating"),
    Col("reviews", "Reviews", "Online presence", w=70, f="int"),
    Col("lead_type", "Lead Type", "Opportunity", w=200, status="type"),
    Col("issues", "Issues Found", "Opportunity", w=260, f="wrap"),
    Col("issue_evidence", "Issue Evidence", "Opportunity", w=260, f="wrap"),
    Col("service", "Recommended Service", "Opportunity", w=170),
    Col("score", "Score", "Opportunity", w=60, f="int"),
    Col("score_bar", "Score Bar", "Opportunity", o="F", w=95),
    Col("confidence", "Confidence", "Opportunity", w=90, status="conf"),
    Col("sources", "Sources (URLs)", "Proof", w=220, f="wrap"),
    Col("source_count", "Source Count", "Proof", w=70, f="int"),
    Col("date_found", "Date Found", "Proof", w=95, f="date"),
    Col("last_verified", "Last Verified", "Proof", w=95, f="date"),
    Col("auto_status", "Auto-Verification Status", "Proof", w=170, status="auto"),
    Col("evidence_note", "Evidence (exact snippets)", "Proof", w=300, f="wrap"),
    Col("stale", "Stale", "Proof", o="F", w=60, status="stale"),
    Col("human_review", "Human Review", "Review", o="T", w=120, lst="REVIEW_STATUS", status="review"),
    Col("reviewed_by", "Reviewed By", "Review", o="T", w=120),
    Col("reviewed_date", "Reviewed Date", "Review", o="T", w=100, f="date"),
    Col("lead_status", "Lead Status", "Team", o="T", w=120, lst="LEAD_STATUS", status="status"),
    Col("assigned_to", "Assigned To", "Team", o="T", w=110, lst="AGENTS"),
    Col("last_contact", "Last Contact", "Team", o="F", w=100, f="date"),
    Col("attempts", "Attempts", "Team", o="F", w=75, f="int"),
    Col("next_followup", "Next Follow-up", "Team", o="T", w=110, f="date"),
    Col("notes", "Notes", "Team", o="T", w=220, f="wrap"),
    Col("dnd_checked", "DND Checked", "Team", o="T", w=105, lst="DND", status="dnd"),
    Col("ready_to_call", "Ready To Call", "Team", o="F", w=170, status="ready"),
    Col("draft_subject", "Draft Subject", "Email", o="D", w=200),
    Col("draft_body", "Draft Body", "Email", o="D", w=300, f="wrap"),
    Col("approved_to_email", "Approved To Email", "Email", o="T", w=90, f="check"),
    Col("email_sent_date", "Email Sent Date", "Email", o="A", w=100, f="date"),
    Col("email_result", "Email Result", "Email", o="A", w=120),
    Col("gmail_draft_id", "Gmail Draft ID", "Email", o="A", w=110, hide=True),
    Col("thread_id", "Gmail Thread ID", "Email", o="A", w=110, hide=True),
]

COL = {c.key: i for i, c in enumerate(LEAD_COLUMNS)}           # 0-based index
MACHINE_KEYS = [c.key for c in LEAD_COLUMNS if c.o == "M"]
TEAM_KEYS = [c.key for c in LEAD_COLUMNS if c.o in ("T", "D", "A")]
DRAFT_KEYS = [c.key for c in LEAD_COLUMNS if c.o == "D"]


def col_letter(i0: int) -> str:
    n, s = i0 + 1, ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def L(key: str) -> str:
    return col_letter(COL[key])


LAST_COL = col_letter(len(LEAD_COLUMNS) - 1)


def machine_blocks() -> list[tuple[int, int]]:
    """Contiguous runs of machine columns [(start0, end0)] so writes never touch team/formula columns."""
    blocks, s = [], None
    for i, c in enumerate(LEAD_COLUMNS):
        if c.o == "M":
            s = i if s is None else s
        elif s is not None:
            blocks.append((s, i - 1))
            s = None
    if s is not None:
        blocks.append((s, len(LEAD_COLUMNS) - 1))
    return blocks


# --------------------------------------------------------------- other tabs
LOG_HEADERS = ["Date", "Lead ID", "Business", "Channel", "Agent", "Outcome", "Notes", "Next follow-up date", "Logged At", "Logged By"]
DNC_HEADERS = ["Phone", "Email", "Domain", "Reason", "Date Added", "Added By", "Lead ID"]
REJECTED_HEADERS = ["Rejected At", "Reason", "Detail", "Existing Lead ID", "Business Name", "City", "Phone", "Website", "Source", "Source URL"]
DAILY_HEADERS = ["Date", "Discovered", "Merged duplicates", "Website checked", "Contacts extracted", "Audited",
                 "Auto-Verified", "Needs review", "Pushed to Sheet", "Rejected", "Top rejection reasons",
                 "Best source (verified / candidates)", "Best city", "Tasks with zero AI %", "AI calls", "Est. spend USD"]
BREAKDOWN_HEADERS = ["Date", "Breakdown", "Name", "Candidates", "Verified", "Yield %"]
USAGE_HEADERS = ["Date", "Kind", "Provider / API", "Model", "Calls", "Tokens In", "Tokens Out", "Cache Hits",
                 "Failures", "Daily Cap", "Est. USD"]

CATEGORY_TABS = CATEGORIES

TAB_ORDER = (["Start Here", "Dashboard", LEADS, "Needs Review", "Verified Prospects", "Email Contacts", "Phone Contacts"]
             + CATEGORY_TABS + ["City Explorer", "Outreach Log", "Follow-ups Due", "Do Not Contact", "Rejected",
                                "Daily Report", "AI & Cost Usage", "Config"])
TAB_ID = {name: i for i, name in enumerate(TAB_ORDER)}     # "Start Here" keeps id 0 (the original Sheet1)

TAB_COLORS = {"Start Here": "#0F766E", "Dashboard": "#1E3A5F", LEADS: "#1E3A5F", "Needs Review": "#D97706",
              "Verified Prospects": "#15803D", "Email Contacts": "#15803D", "Phone Contacts": "#15803D",
              "City Explorer": "#0F766E", "Outreach Log": "#7C3AED", "Follow-ups Due": "#7C3AED",
              "Do Not Contact": "#B91C1C", "Rejected": "#6B7280", "Daily Report": "#334155",
              "AI & Cost Usage": "#334155", "Config": "#6B7280"}


# --------------------------------------------------------------- Config tab
@dataclass
class ListDef:
    name: str
    title: str
    values: list
    editable: bool = True


def config_lists() -> list[ListDef]:
    from ..vocab import (Auto, CHANNELS, Confidence, Contact, Dnd, LeadStatus, LeadType, OUTCOMES, OWNER_STATUS,
                         Reject, Review, SERVICES, Web)
    return [
        ListDef("CATEGORIES", "Categories", CATEGORIES, False),
        ListDef("CITIES", "Cities", ["Pune", "Bengaluru", "Hyderabad", "Mumbai", "Chennai", "Delhi"]),
        ListDef("AGENTS", "Agents (team names)", ["Agent 1", "Agent 2", "Agent 3"]),
        ListDef("CHANNELS", "Channels", CHANNELS),
        ListDef("OUTCOMES", "Outcomes", OUTCOMES),
        ListDef("LEAD_STATUS", "Lead Status", LeadStatus.ALL, False),
        ListDef("REVIEW_STATUS", "Human Review", Review.ALL, False),
        ListDef("REVIEW_CHOICES", "Review choices", Review.CHOICES, False),
        ListDef("DND", "DND Checked", Dnd.ALL, False),
        ListDef("OWNER_STATUS", "Owner Name Status", OWNER_STATUS, False),
        ListDef("CONTACT_STATUS", "Contact status", Contact.ALL, False),
        ListDef("WEBSITE_STATUS", "Website Status", Web.ALL, False),
        ListDef("AUTO_STATUS", "Auto-Verification", Auto.ALL, False),
        ListDef("CONFIDENCE", "Confidence", Confidence.ALL, False),
        ListDef("LEAD_TYPES", "Lead Type", LeadType.ALL, False),
        ListDef("REJECT_REASONS", "Reject reasons", Reject.ALL, False),
        ListDef("SERVICES", "Services", SERVICES, False),
    ]


# (key, default, description, editable_in_sheet)
SHEET_SETTINGS = [
    ("__H", "Email sending (admins only)"),
    ("SEND_ENABLED", False, "TRUE lets Apps Script send approved emails. FALSE = Gmail drafts only.", True),
    ("SEND_DAILY_CAP", 20, "Most emails sent per day (a free Gmail account allows ~100 recipients/day in total).", True),
    ("SEND_MIN_GAP_SECONDS", 45, "Shortest random pause between two sends.", True),
    ("SEND_MAX_GAP_SECONDS", 120, "Longest random pause between two sends.", True),
    ("SENDER_NAME", "", "Name that signs every email (required before sending).", True),
    ("SENDER_COMPANY", "WEFIK", "Company name in the signature.", True),
    ("SENDER_ADDRESS", "", "Business postal address shown in every email (required before sending).", True),
    ("SENDER_PHONE", "", "Phone in the signature (optional).", True),
    ("SENDER_WEBSITE", "", "Website in the signature (optional).", True),
    ("UNSUBSCRIBE_LINE", 'If you would rather not hear from us, reply "unsubscribe" and we will not email you again.',
     "Added to the end of every email.", True),
    ("GMAIL_LABEL", "WEFIK Outreach", "Gmail label on every sent outreach thread.", True),
    ("REPLY_SCAN_DAYS", 14, "How many days back 'Check replies and bounces' looks.", True),
    ("__H", "AI (admins only)"),
    ("CLAUDE_ENABLED", False, "Tier 3 (Claude) polishes drafts for top leads only. Needs ai.claude_enabled in config.yaml too.", True),
    ("ADMIN_EMAILS", "", "Comma-separated emails allowed to edit this tab (the owner always can).", True),
    ("__H", "Worker settings (copied from config.yaml each run; change them there)"),
    ("STALE_DAYS", 90, "A lead is stale when last verified more than this many days ago.", False),
    ("PILOT", "", "Pilot categories x cities.", False),
    ("BUDGETS", "", "Daily / monthly caps for paid or limited APIs.", False),
    ("WEIGHTS", "", "Scoring weights (points).", False),
    ("LAST_RUN", "", "When the worker last finished a run.", False),
]
