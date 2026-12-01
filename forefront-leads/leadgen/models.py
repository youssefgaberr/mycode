"""Lead record and small text helpers shared by every source."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict, fields

# Column order for leads.csv / leads.xlsx
COLUMNS = [
    "target",
    "org_type",
    "years_in_business",
    "business_name",
    "industry",
    "contact_name",
    "contact_title",
    "phone",
    "email",
    "website",
    "address",
    "city",
    "zip",
    "age_source",
    "age_date",
    "lead_signal",
    "email_source",
    "source_url",
    "notes",
]


@dataclass
class Lead:
    business_name: str
    city: str  # the chamber/city we collected it for
    source_url: str
    industry: str = ""
    contact_name: str = ""
    contact_title: str = ""
    phone: str = ""
    email: str = ""
    email_source: str = ""
    website: str = ""
    address: str = ""
    zip: str = ""
    # "directory", "new_member", "ribbon_cutting", "grand_opening",
    # "member_intro", "city_business_news"
    lead_signal: str = "directory"
    # Date shown on a ribbon-cutting / news post (ISO yyyy-mm-dd), if any
    signal_date: str = ""
    # Free text gathered for age detection (chamber "About us", post body)
    about_text: str = ""
    # Filled in by the age step
    age_date: str = ""
    age_source: str = ""
    years_in_business: float | None = None
    target: str = "unknown"
    org_type: str = ""
    notes: str = ""
    extra: dict = field(default_factory=dict)

    def to_row(self) -> dict:
        d = asdict(self)
        return {c: d.get(c, "") if d.get(c) is not None else "" for c in COLUMNS}

    @classmethod
    def from_dict(cls, d: dict) -> "Lead":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


def clean(s: str | None) -> str:
    if not s:
        return ""
    s = s.replace("\xa0", " ").replace("​", "")
    return re.sub(r"\s+", " ", s).strip(" ,;|-·")


PHONE_RE = re.compile(r"(?:\+?1[\s.-]?)?\(?\b(\d{3})\)?[\s.-]?(\d{3})[\s.-]?(\d{4})\b")


def normalize_phone(s: str) -> str:
    """Return (xxx) xxx-xxxx or '' if no US phone found."""
    m = PHONE_RE.search(s or "")
    if not m:
        return ""
    return f"({m.group(1)}) {m.group(2)}-{m.group(3)}"


def phone_digits(s: str) -> str:
    d = re.sub(r"\D", "", s or "")
    return d[-10:]


_SUFFIXES = r"\b(llc|l\.l\.c|inc|incorporated|corp|corporation|co|company|ltd|dba|pc|apc|the)\b"


def normalize_name(s: str) -> str:
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"['\u2019`]", "", s)
    s = re.sub(r"[^\w\s]", " ", s)
    s = re.sub(_SUFFIXES, " ", s)
    return re.sub(r"\s+", " ", s).strip()


ZIP_RE = re.compile(r"\b(9\d{4})(?:-\d{4})?\b")
