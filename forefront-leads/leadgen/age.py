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

FOUNDED_RE = re.compile(
    r"\b(?:established|est\.?|founded|founding|since|opened(?: our doors)?|launched|started|"
    r"in business since|serving [\w\s,&'-]{0,40}? since|family[- ]owned since)\s*(?:in\s+)?(?:\w+\s+)?((?:19|20)\d{2})\b",
    re.I,
)


def stated_founding_year(text: str) -> int | None:
    years = []
    for m in FOUNDED_RE.finditer(text or ""):
        y = int(m.group(1))
        if 1900 <= y <= TODAY.year:
            years.append(y)
    return min(years) if years else None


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
        y = stated_founding_year(lead.about_text)
        where = "chamber listing text"
        if not y:
            y = stated_founding_year(website_text)
            where = "business website text"
        if y:
            d_iso, src = f"{y}-07-01", f"'since/established {y}' stated in {where} (year only)"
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
