"""Business age: years_in_business + target flag.

Sources, best first:
 1. California Secretary of State - official CBC API (calico.sos.ca.gov),
    only if CA_SOS_API_KEY is set. (bizfileonline.sos.ca.gov sits behind an
    Incapsula bot challenge, so the tool does not scrape it.) Free key:
    https://calicodev.sos.ca.gov/  -> sign up -> subscribe to "CBC API".
 2. A founding year stated by the business itself ("established 2022",
    "since 2021", "founded in 2023") in the chamber listing or its website.
 3. The date on a ribbon cutting / grand opening / city business story.
    (Can be a new *location* of an older business - see age_source.)
Otherwise years_in_business stays blank and target = "unknown".
"""
from __future__ import annotations

import logging
import os
import re
from datetime import date, datetime

from .fetcher import Fetcher
from .models import Lead, normalize_name

log = logging.getLogger("leadgen")

TARGET_MIN, TARGET_MAX = 1.0, 4.0
TODAY = date.today()

_YEAR = r"((?:19|20)\d{2})\b"
_MONTH = r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+)?"
# Tier 1: explicit founding statements. "Founded <Name> in 2022" is allowed
# (up to 6 words between the verb and "in YYYY").
STRONG_RE = re.compile(
    r"\b(?:(?:was\s+)?(?:founded|established|incorporated|est\.?)|founding|opened our doors|"
    r"in business since|family[- ]owned since|serving [\w\s,&'-]{0,50}? since)"
    r"(?:\s+[\w&'.,-]+){0,6}?\s+(?:in\s+|since\s+)?" + _MONTH + _YEAR, re.I)
STRONG_DIRECT_RE = re.compile(
    r"\b(?:founded|established|est\.?|opened|in business since)\s*[:\-\u2013\u2014]?\s*(?:in\s+)?" + _MONTH + _YEAR, re.I)
# Tier 2: weaker phrases - trusted only in the chamber listing written for the business.
WEAK_RE = re.compile(r"\b(?:since|opened|started|began)\s+(?:in\s+)?" + _MONTH + _YEAR, re.I)


def _matches(rx, text):
    out = []
    for m in rx.finditer(text or ""):
        y = int(m.group(1))
        if 1850 <= y <= TODAY.year:
            out.append((y, re.sub(r"\s+", " ", m.group(0)).strip()))
    return out


def stated_founding(text: str, allow_weak: bool = True) -> tuple[int, str] | None:
    """Earliest explicit founding statement; weaker 'since 20xx' phrases only if
    no explicit one exists and allow_weak is set. Returns (year, quoted phrase)."""
    hits = _matches(STRONG_DIRECT_RE, text) + _matches(STRONG_RE, text)
    if not hits and allow_weak:
        hits = _matches(WEAK_RE, text)
    if not hits:
        return None
    return min(hits, key=lambda h: h[0])


def stated_founding_year(text: str) -> int | None:
    r = stated_founding(text)
    return r[0] if r else None


# kept for older imports
FOUNDED_RE = STRONG_DIRECT_RE


def years_since(d: date) -> float:
    return round((TODAY - d).days / 365.25, 1)


SOS_URL = "https://calico.sos.ca.gov/cbc/v1/api/BusinessEntityKeywordSearch"


def sos_formation_date(f: Fetcher, name: str) -> tuple[str, str] | None:
    """Look the name up in the CA SOS CBC API. Returns (iso_date, entity_url)."""
    key = os.environ.get("CA_SOS_API_KEY")
    if not key or not name:
        return None
    f._sleep()
    try:
        r = f.session.get(SOS_URL, params={"search-term": name},
                          headers={"Ocp-Apim-Subscription-Key": key}, timeout=30)
    except Exception as e:  # noqa: BLE001
        log.info("SOS lookup failed for %s: %s", name, e)
        return None
    if r.status_code in (401, 403, 429):
        f.log_block(SOS_URL, f"CA SOS API HTTP {r.status_code} (check CA_SOS_API_KEY / quota)")
        os.environ.pop("CA_SOS_API_KEY", None)
        return None
    if r.status_code != 200:
        return None
    data = r.json()
    entities = data.get("EntityList") or data.get("entityList") or data.get("Entities") or []
    target = normalize_name(name)
    for e in entities:
        ename = e.get("EntityName") or e.get("entityName") or ""
        if normalize_name(ename) != target:
            continue
        status = (e.get("EntityStatus") or e.get("Status") or "").lower()
        if status and "active" not in status:
            continue
        raw = (e.get("FormationDate") or e.get("RegistrationDate") or e.get("InitialFilingDate")
               or e.get("formationDate") or "")
        for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%m/%d/%Y"):
            try:
                d = datetime.strptime(raw[:19] if "T" in raw else raw[:10], fmt).date()
                eid = e.get("EntityID") or e.get("EntityNumber") or ""
                return d.isoformat(), f"CA SOS entity {eid}".strip()
            except ValueError:
                continue
    return None


def apply_age(lead: Lead, f: Fetcher | None = None, website_text: str = "") -> None:
    d_iso, src = "", ""
    if f is not None:
        sos = sos_formation_date(f, lead.business_name)
        if sos:
            d_iso, src = sos[0], f"CA Secretary of State formation date ({sos[1]})"
    if not d_iso:
        hit = stated_founding(lead.about_text, allow_weak=True)
        where = "chamber listing"
        if not hit:
            hit = stated_founding(website_text, allow_weak=False)  # websites carry news; strong phrases only
            where = "business website"
        if hit:
            d_iso = f"{hit[0]}-07-01"
            src = f'founding year {hit[0]} stated on {where}: "{hit[1][:80]}" (year only)'
    if not d_iso and lead.signal_date:
        kind = lead.lead_signal.replace("_", " ")
        d_iso = lead.signal_date
        src = f"date of {kind} post (may be a new location, not a new business)"
    if not d_iso:
        lead.years_in_business, lead.target, lead.age_source, lead.age_date = None, "unknown", "", ""
        return
    d = date.fromisoformat(d_iso)
    lead.age_date, lead.age_source = d_iso, src
    lead.years_in_business = max(0.0, years_since(d))
    if d > TODAY:
        lead.age_source += " [event is upcoming]"
    lead.target = "yes" if TARGET_MIN <= lead.years_in_business <= TARGET_MAX else "no"
