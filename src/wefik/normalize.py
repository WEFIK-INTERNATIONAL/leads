"""Pure, deterministic normalisers (Tier 0: no AI). Every function here is unit-tested."""
from __future__ import annotations

import html as htmllib
import math
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlparse

import phonenumbers
from phonenumbers import PhoneNumberType, NumberParseException

# ---------------------------------------------------------------- phones


@dataclass
class Phone:
    valid: bool
    type: str = ""          # Mobile / Landline / Toll-free / Invalid
    display: str = ""       # +91 98450 12345
    e164: str = ""
    digits10: str = ""
    reason: str = ""


def normalize_phone(raw: str) -> Phone:
    """Indian numbers only. Mobile: 10 digits starting 6-9. Landline: STD code + number. Never 'fixes' a number."""
    s = str(raw or "").strip()
    if not s:
        return Phone(False, "", reason="No phone")
    digits = re.sub(r"\D", "", s)
    if re.fullmatch(r"(\d)\1{9,}", digits[-10:] if len(digits) >= 10 else digits):
        return Phone(False, "Invalid", reason="Repeated digit pattern")
    tf = re.sub(r"^0|^91(?=18[06]0)", "", digits)
    if re.fullmatch(r"18[06]0\d{6,7}", tf):
        return Phone(True, "Toll-free", display=f"{tf[:4]} {tf[4:7]} {tf[7:]}", e164="", digits10=tf)
    try:
        num = phonenumbers.parse(s, "IN")
    except NumberParseException as e:
        return Phone(False, "Invalid", reason=f"Unparseable: {e}")
    if num.country_code != 91:
        return Phone(False, "Invalid", reason="Not an Indian number")
    if not phonenumbers.is_valid_number(num):
        return Phone(False, "Invalid", reason="Not a valid Indian number")
    nsn = phonenumbers.national_significant_number(num)
    if len(nsn) != 10:
        return Phone(False, "Invalid", reason=f"{len(nsn)} digits after +91")
    t = phonenumbers.number_type(num)
    if t == PhoneNumberType.MOBILE:
        typ = "Mobile"
    elif t == PhoneNumberType.FIXED_LINE:
        typ = "Landline"
    elif t == PhoneNumberType.FIXED_LINE_OR_MOBILE:
        typ = "Mobile" if nsn[0] in "6789" else "Landline"
    elif t == PhoneNumberType.TOLL_FREE:
        typ = "Toll-free"
    else:
        return Phone(False, "Invalid", reason=f"Unsupported number type {t}")
    intl = phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.INTERNATIONAL)
    return Phone(True, typ, display=intl, e164=phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164), digits10=nsn)


TEL_RE = re.compile(r"""href\s*=\s*["']tel:([^"']+)["']""", re.I)
TEXT_PHONE_RE = re.compile(r"(?<![\d])(?:\+91[\s-]?|0)?(?:\(?\d{2,4}\)?[\s-]?)?\d{3,5}[\s-]?\d{4,6}(?![\d])")


def extract_phones(html: str, include_text: bool = True) -> list[tuple[str, str]]:
    """Return [(normalized display, exact snippet as it appears in the page)]. tel: links first, then visible text."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for m in TEL_RE.finditer(html or ""):
        raw = htmllib.unescape(m.group(1)).strip()
        p = normalize_phone(raw)
        if p.valid and p.digits10 not in seen:
            seen.add(p.digits10)
            out.append((p.display, m.group(0)))
    if include_text:
        text = visible_text(html)
        for m in TEXT_PHONE_RE.finditer(text):
            raw = m.group(0)
            if len(re.sub(r"\D", "", raw)) < 10:
                continue
            p = normalize_phone(raw)
            if p.valid and p.digits10 not in seen:
                seen.add(p.digits10)
                out.append((p.display, raw))
    return out


# ---------------------------------------------------------------- emails

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}")
MAILTO_RE = re.compile(r"""mailto:([^"'?\s>]+)""", re.I)
ROLE_LOCALPARTS = {
    "info", "contact", "hello", "enquiry", "enquiries", "inquiry", "admin", "office", "support", "sales",
    "booking", "bookings", "reservations", "appointments", "care", "help", "mail", "team", "reception",
    "admissions", "frontdesk", "customercare", "connect", "service", "services",
}
JUNK_EMAIL_DOMAINS = {"example.com", "domain.com", "email.com", "sentry.io", "wixpress.com", "sentry-next.wixpress.com",
                      "yourdomain.com", "mysite.com", "test.com"}
FREE_MAIL = {"gmail.com", "yahoo.com", "yahoo.co.in", "hotmail.com", "outlook.com", "rediffmail.com", "live.com", "icloud.com"}


def is_valid_email_syntax(e: str) -> bool:
    e = (e or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}", e):
        return False
    local, dom = e.split("@")
    return not (local.startswith(".") or local.endswith(".") or ".." in e)


def extract_emails(html: str) -> list[tuple[str, str]]:
    """[(email lowercase, exact snippet)] from mailto links and visible text; filters image names and junk."""
    found: list[tuple[str, str]] = []
    for m in MAILTO_RE.finditer(html or ""):
        found.append((htmllib.unescape(m.group(1)), m.group(0)))
    text = visible_text(html).replace("[at]", "@").replace("(at)", "@")
    for m in EMAIL_RE.finditer(text):
        found.append((m.group(0), m.group(0)))
    out, seen = [], set()
    for e, snip in found:
        e = e.strip().rstrip(".,;:").lower()
        if e in seen or not is_valid_email_syntax(e):
            continue
        dom = e.split("@")[1]
        if dom in JUNK_EMAIL_DOMAINS or re.search(r"\.(png|jpe?g|gif|svg|webp|css|js)$", e) or re.match(r"^[0-9a-f]{16,}@", e):
            continue
        seen.add(e)
        out.append((e, snip))
    return out


def email_type(e: str) -> str:
    local = (e or "").split("@")[0].lower()
    local = re.sub(r"[._-]?\d+$", "", local)
    return "Role-based" if local in ROLE_LOCALPARTS else "Personal or other"


# ---------------------------------------------------------------- urls

SOCIAL_HOSTS = {
    "facebook.com": "facebook", "fb.com": "facebook", "m.facebook.com": "facebook", "fb.me": "facebook",
    "instagram.com": "instagram", "instagr.am": "instagram", "wa.me": "whatsapp", "whatsapp.com": "whatsapp",
    "linktr.ee": "linktree", "youtube.com": "youtube", "youtu.be": "youtube", "twitter.com": "x", "x.com": "x",
    "linkedin.com": "linkedin", "t.me": "telegram", "pinterest.com": "pinterest",
}
DIRECTORY_HOSTS = {
    "justdial.com", "sulekha.com", "indiamart.com", "zomato.com", "swiggy.com", "practo.com", "magicpin.in",
    "tripadvisor.com", "tripadvisor.in", "yelp.com", "dineout.co.in", "eazydiner.com", "urbancompany.com",
    "lybrate.com", "google.com", "goo.gl", "g.page", "business.site", "booksy.com", "fresha.com", "grotal.com",
    "asklaila.com", "yellowpages.in", "tradeindia.com", "shiksha.com", "wixsite.com", "blogspot.com",
    "sites.google.com", "linktr.ee", "bit.ly",
}
HOSTING_PLATFORMS = {"wixsite.com", "blogspot.com", "wordpress.com", "weebly.com", "business.site", "godaddysites.com",
                     "webflow.io", "netlify.app", "github.io", "square.site"}


def host_of(url: str) -> str:
    u = (url or "").strip()
    if not u:
        return ""
    if "://" not in u:
        u = "http://" + u
    try:
        h = (urlparse(u).hostname or "").lower()
    except ValueError:
        return ""
    return re.sub(r"^www\d?\.", "", h)


def root_domain(url_or_host: str) -> str:
    h = host_of(url_or_host) if "/" in (url_or_host or "") or "." in (url_or_host or "") else ""
    if not h:
        return ""
    for p in HOSTING_PLATFORMS:
        if h == p or h.endswith("." + p):
            return h       # each site on a hosting platform is its own "domain"
    parts = h.split(".")
    if len(parts) >= 3 and parts[-2] in {"co", "org", "net", "gov", "ac", "edu", "res", "nic"} and parts[-1] == "in":
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else h


def classify_url(url: str) -> str:
    """official / social / directory / invalid"""
    h = host_of(url)
    if not h or "." not in h:
        return "invalid"
    for s in SOCIAL_HOSTS:
        if h == s or h.endswith("." + s):
            return "social"
    for d in DIRECTORY_HOSTS:
        if h == d or h.endswith("." + d):
            return "directory"
    return "official"


def social_kind(url: str) -> str:
    h = host_of(url)
    for s, k in SOCIAL_HOSTS.items():
        if h == s or h.endswith("." + s):
            return k
    return ""


def normalize_url(url: str) -> str:
    u = (url or "").strip()
    if not u:
        return ""
    if not re.match(r"^https?://", u, re.I):
        u = "http://" + u
    return u


# ---------------------------------------------------------------- names, places

NAME_STOPWORDS = {"the", "and", "pvt", "ltd", "private", "limited", "llp", "co", "company", "india", "branch"}


def normalize_name(name: str) -> str:
    s = unicodedata.normalize("NFKC", str(name or "")).lower().replace("&amp;", "&").replace("&", " and ")
    s = re.sub(r"[‘’'`]", "", s)
    s = re.sub(r"[^\w\s]+", " ", s)
    return " ".join(t for t in s.split() if t not in NAME_STOPWORDS)


def pin_from_text(s: str) -> str:
    m = re.search(r"(?<!\d)([1-9]\d{2})\s?(\d{3})(?!\d)", str(s or ""))
    return m.group(1) + m.group(2) if m else ""


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def city_for_point(lon: float | None, lat: float | None, cities: dict) -> str:
    if lon is None or lat is None:
        return ""
    for name, c in (cities or {}).items():
        x0, y0, x1, y1 = c["bbox"]
        if x0 <= lon <= x1 and y0 <= lat <= y1:
            return name
    return ""


# ---------------------------------------------------------------- text

_TAG_RE = re.compile(r"<[^>]+>")


def visible_text(html: str) -> str:
    s = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", html or "")
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h\d>|</tr>", "\n", s)
    s = _TAG_RE.sub(" ", s)
    s = htmllib.unescape(s)
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    return re.sub(r"\n\s*\n+", "\n", s).strip()


def squash(s: str) -> str:
    """For evidence matching: unescape entities, collapse whitespace, lowercase."""
    return re.sub(r"\s+", " ", htmllib.unescape(str(s or ""))).strip().lower()


def safe_cell(v):
    """Sheets treats text starting with = + - @ as a formula ("+91 ..." becomes #ERROR!). Prefix an apostrophe."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@"):
        return "'" + v
    return v
