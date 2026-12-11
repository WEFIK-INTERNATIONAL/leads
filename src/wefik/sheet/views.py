"""Formula-driven view tabs. Views are read-only formulas over Leads; the team edits only input columns."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..vocab import Auto, CATEGORIES, Contact, Review
from .schema import COL, FIRST_ROW, LAST_COL, LEAD_COLUMNS, LEADS, L

ALL = f"{LEADS}!$A${FIRST_ROW}:${LAST_COL}"


def rng(key: str) -> str:
    c = L(key)
    return f"{LEADS}!${c}${FIRST_ROW}:${c}"


def q(s: str) -> str:
    return '"' + str(s).replace('"', '""') + '"'


@dataclass
class ViewCol:
    key: str = ""
    label: str = ""        # header text (default: the Leads header)
    link: str = ""         # make a short hyperlink label from this column
    calc: str = ""         # special: overdue


@dataclass
class View:
    name: str
    title: str
    help: str
    cond: str
    sort: list[tuple[str, bool]]
    cols: list[ViewCol]
    empty: str
    input_header: str = ""     # first column is a team input (dropdown) column
    input_list: str = ""
    name_cell: bool = False    # B2 = "Your name"
    widths: dict = field(default_factory=dict)


def header_of(c: ViewCol) -> str:
    if c.label:
        return c.label
    return LEAD_COLUMNS[COL[c.key]].h


def view_formula(v: View) -> str:
    parts = []
    for c in v.cols:
        if c.calc == "overdue":
            parts.append(f'MAP(CHOOSECOLS(s,{COL["next_followup"] + 1}),LAMBDA(d,IF(d="","",MAX(0,TODAY()-INT(d)))))')
        elif c.link:
            parts.append(f'MAP(CHOOSECOLS(s,{COL[c.link] + 1}),LAMBDA(u,IF(u="","",'
                         f'HYPERLINK(INDEX(SPLIT(u,CHAR(10)),1,1),{q(c.label)}))))')
        else:
            parts.append(f"CHOOSECOLS(s,{COL[c.key] + 1})")
    sort_args = ",".join(f"{COL[k] + 1},{'TRUE' if asc else 'FALSE'}" for k, asc in v.sort)
    sorted_ = f"SORT(d,{sort_args})" if sort_args else "d"
    return (f"=IFERROR(LET(d,FILTER({ALL},{v.cond}),s,{sorted_},HSTACK({','.join(parts)})),{q(v.empty)})")


def _real() -> str:
    return f'({rng("lead_id")}<>"")'


LINKS = [ViewCol(link="website", label="Site"), ViewCol(link="gbp_link", label="Maps"),
         ViewCol(link="sources", label="Source")]
SOCIAL = [ViewCol(link="facebook", label="Facebook"), ViewCol(link="instagram", label="Instagram")]

PROSPECT_COLS = [ViewCol("lead_id"), ViewCol("name"), ViewCol("category"), ViewCol("city"), ViewCol("lead_type"),
                 ViewCol("score"), ViewCol("score_bar"), ViewCol("confidence"), ViewCol("issues"), ViewCol("service"),
                 ViewCol("phone"), ViewCol("phone_type"), ViewCol("email"), ViewCol("website_status"),
                 ViewCol("lead_status"), ViewCol("assigned_to"), ViewCol("ready_to_call"), ViewCol("next_followup"),
                 *LINKS]
VERIFIED_APPROVED = f'({rng("auto_status")}="{Auto.VERIFIED}")*({rng("human_review")}="{Review.APPROVED}")'


def view_defs() -> list[View]:
    views = [
        View("Needs Review", "Needs Review — check each lead, then choose Approve / Reject / Need more info in column A",
             "Open the Maps, Site and Source links. Approve only what you could confirm yourself.",
             f'{_real()}*((({rng("auto_status")}="{Auto.NEEDS_REVIEW}")+({rng("auto_status")}="{Auto.VERIFIED}"))>0)*'
             f'(({rng("human_review")}="")+({rng("human_review")}="{Review.PENDING}")+({rng("human_review")}="{Review.MORE}"))',
             [("confidence", True), ("score", False)],
             [ViewCol("lead_id"), ViewCol("name"), ViewCol("category"), ViewCol("city"), ViewCol("auto_status"),
              ViewCol("confidence"), ViewCol("lead_type"), ViewCol("website_status"), ViewCol("phone"),
              ViewCol("phone_status"), ViewCol("email"), ViewCol("email_status"), ViewCol("issues"),
              ViewCol("evidence_note"), ViewCol("score"), ViewCol("human_review"), *LINKS, *SOCIAL],
             "Nothing waiting for review.", input_header="Decision", input_list="REVIEW_CHOICES", name_cell=True),
        View("Verified Prospects", "Verified Prospects — Auto-Verified AND approved by a person, best first",
             "Grey [SAMPLE] rows are demo data. Hover a score in Leads to see why it scored that way.",
             f"{_real()}*{VERIFIED_APPROVED}", [("score", False)], PROSPECT_COLS,
             "No verified and approved prospects yet."),
        View("Email Contacts", "Email Contacts — verified emails of approved leads",
             "Emails come only from the business's own website or listing, with the exact snippet as proof.",
             f'{_real()}*{VERIFIED_APPROVED}*({rng("email_status")}="{Contact.VERIFIED}")',
             [("score", False)],
             [ViewCol("lead_id"), ViewCol("name"), ViewCol("category"), ViewCol("city"), ViewCol("email"),
              ViewCol("email_type"), ViewCol(link="email_source_url", label="Found on page"), ViewCol("score"),
              ViewCol("lead_status"), ViewCol("approved_to_email"), ViewCol("email_sent_date"), ViewCol("email_result")],
             "No verified emails yet."),
        View("Phone Contacts", "Phone Contacts — check DND in column A before the first call",
             "Only call rows that say 'Ready to call'. Never call a number marked On DND.",
             f'{_real()}*({rng("phone_status")}="{Contact.VERIFIED}")', [("score", False)],
             [ViewCol("lead_id"), ViewCol("name"), ViewCol("category"), ViewCol("city"), ViewCol("phone"),
              ViewCol("phone_type"), ViewCol("ready_to_call"), ViewCol("auto_status"), ViewCol("human_review"),
              ViewCol("score"), ViewCol("lead_status"), ViewCol("assigned_to"), ViewCol("last_contact"),
              ViewCol("attempts"), ViewCol(link="gbp_link", label="Maps")],
             "No verified phones yet.", input_header="Set DND", input_list="DND"),
    ]
    for cat in CATEGORIES:
        views.append(View(cat, f"{cat} — verified and approved prospects",
                          "Same as Verified Prospects, for this category only.",
                          f'{_real()}*{VERIFIED_APPROVED}*({rng("category")}={q(cat)})', [("score", False)],
                          PROSPECT_COLS, "No verified prospects in this category yet."))
    views.append(View(
        "Follow-ups Due", "Follow-ups Due — promised call-backs, most overdue first",
        "Log every attempt in Outreach Log; set the next date there or in Leads.",
        f'{_real()}*({rng("next_followup")}<>"")*({rng("next_followup")}<=TODAY())*'
        f'({rng("lead_status")}<>"Won")*({rng("lead_status")}<>"Lost")*({rng("lead_status")}<>"Do Not Contact")',
        [("next_followup", True), ("score", False)],
        [ViewCol("next_followup"), ViewCol(calc="overdue", label="Days Overdue"), ViewCol("assigned_to"),
         ViewCol("lead_id"), ViewCol("name"), ViewCol("city"), ViewCol("score"), ViewCol("lead_status"),
         ViewCol("phone"), ViewCol("ready_to_call"), ViewCol("email"), ViewCol("last_contact"), ViewCol("attempts"),
         ViewCol("notes"), ViewCol(link="gbp_link", label="Maps")],
        "No follow-ups due. Nice."))
    return views


CITY_COLS = ["lead_id", "name", "category", "address", "score", "lead_type", "confidence", "auto_status",
             "human_review", "phone", "email", "website_status", "lead_status", "assigned_to"]


def city_explorer_formula() -> str:
    """QUERY driven by the City (B2) and Category (D2) dropdowns, as the spec asks."""
    sel = ",".join(f"Col{COL[k] + 1}" for k in CITY_COLS)
    city, cat, ident = f"Col{COL['city'] + 1}", f"Col{COL['category'] + 1}", f"Col{COL['lead_id'] + 1}"
    score = f"Col{COL['score'] + 1}"
    return (f'=IFERROR(QUERY({{{ALL}}},"select {sel} where {ident} is not null and {city} = \'"&$B$2&"\'"&'
            f'IF($D$2="All",""," and {cat} = \'"&$D$2&"\'")&" order by {score} desc",0),'
            f'"No leads for this city / category.")')
