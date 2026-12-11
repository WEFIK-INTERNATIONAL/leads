"""Every status word used in the Sheet lives here, so the worker, the views and Apps Script agree."""

CATEGORIES = [
    "Restaurants & Cafes", "Salons & Beauty", "Spas & Wellness", "Healthcare",
    "Education", "Pet Care", "Shops & Retail", "Other",
]


class Contact:
    VERIFIED = "Verified from official source"
    UNCONFIRMED = "Found, unconfirmed"
    NOT_AVAILABLE = "Not available"
    INVALID = "Invalid"
    BOUNCED = "Bounced"
    ALL = [VERIFIED, UNCONFIRMED, NOT_AVAILABLE, INVALID, BOUNCED]


class Web:
    OFFICIAL = "Official site found"
    SOCIAL_ONLY = "Directory or social only"
    NONE_CONFIRMED = "No official website (confirmed)"
    NONE_UNCONFIRMED = "No website in dataset (not fully confirmed)"
    BROKEN = "Site not working"
    NOT_CHECKED = "Not checked"
    ALL = [OFFICIAL, SOCIAL_ONLY, NONE_CONFIRMED, NONE_UNCONFIRMED, BROKEN, NOT_CHECKED]


class LeadType:
    A = "A: No website"
    A_UNCONFIRMED = "A: No website (needs confirmation)"
    B = "B: Weak website"
    NONE = "No clear opportunity"
    ALL = [A, A_UNCONFIRMED, B, NONE]


class Auto:
    VERIFIED = "Auto-Verified"
    NEEDS_REVIEW = "Needs human review"
    FAILED = "Failed"
    PENDING = "Pending checks"
    ALL = [VERIFIED, NEEDS_REVIEW, FAILED, PENDING]


class Review:
    PENDING = "Pending"
    APPROVED = "Approved"
    REJECTED = "Rejected"
    MORE = "Need more info"
    ALL = [PENDING, APPROVED, REJECTED, MORE]
    CHOICES = ["Approve", "Reject", "Need more info"]


class Confidence:
    HIGH, MEDIUM, LOW = "High", "Medium", "Low"
    ALL = [HIGH, MEDIUM, LOW]


class LeadStatus:
    ALL = ["New", "Contacted", "Replied", "Interested", "Meeting Set", "Proposal Sent", "Won", "Lost", "Do Not Contact"]


class Dnd:
    NOT_CHECKED, CLEAR, ON_DND = "Not checked", "Clear", "On DND"
    ALL = [NOT_CHECKED, CLEAR, ON_DND]


class Reject:
    DUPLICATE = "Duplicate"
    CLOSED = "Closed"
    FAILED = "Failed verification"
    INVALID_CONTACT = "No valid contact"
    NOT_TARGET = "Not a target category"
    DNC = "On Do Not Contact"
    NO_EVIDENCE = "Evidence check failed"
    ALL = [DUPLICATE, CLOSED, FAILED, INVALID_CONTACT, NOT_TARGET, DNC, NO_EVIDENCE]


OUTCOMES = [
    "No answer", "Busy - call back", "Wrong number", "Spoke - interested", "Spoke - not interested",
    "WhatsApp sent", "Email sent", "Replied", "Meeting set", "Proposal sent", "Asked not to contact", "Bounced",
]
CHANNELS = ["Call", "WhatsApp", "Email", "Visit"]
OWNER_STATUS = ["Told by owner/staff", "On official website", "Not available"]
SERVICES = ["New website", "Website redesign", "SEO and Google profile", "Speed and mobile fix", "Custom software"]
