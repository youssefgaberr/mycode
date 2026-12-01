"""Lakewood, CA.

The Greater Lakewood Chamber of Commerce announced it was closing in early
2026 and lakewoodchamber.com no longer serves a site (Wix "domain not
connected" page). The closest official replacement is the City of Lakewood's
"New and notable Lakewood businesses" page, which lists ribbon cuttings,
grand openings and anniversaries, each with a dated story page.

(Note: lakewood-chamber.org is the Lakewood, *Washington* chamber - not used.)
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..fetcher import Fetcher
from ..models import Lead, clean, normalize_phone, ZIP_RE

log = logging.getLogger("leadgen")

CITY = "Lakewood"
LIST_URL = "https://www.lakewoodca.gov/About/Dine-shop-and-discover-Lakewood/New-and-notable-Lakewood-businesses"
OLD_CHAMBER = "https://www.lakewoodchamber.com/"

TITLE_VERBS = re.compile(
    r"\s+(celebrates|celebrate|opens|opened|now open|makes|marks|unveils|welcomes|hosts|holds|"
    r"is now|has opened|joins|expands|debuts|arrives|cuts)\b.*$", re.I)
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"


def business_from_title(title: str) -> str:
    return clean(TITLE_VERBS.sub("", title))


def parse_story(html: str, url: str) -> Lead | None:
    s = BeautifulSoup(html, "html.parser")
    for t in s(["script", "style", "noscript", "nav", "header", "footer"]):
        t.decompose()
    h1 = s.select_one("main h1, h1")
    if not h1:
        return None
    title = clean(h1.get_text(" "))
    text = clean((s.select_one("main") or s).get_text(" "))
    date = ""
    m = re.search(rf"Published on ({MONTHS}|[A-Z][a-z]{{2}}\.?) (\d{{1,2}}), (\d{{4}})", text)
    if m:
        mon = m.group(1).rstrip(".")
        for fmt in ("%B %d %Y", "%b %d %Y"):
            try:
                date = datetime.strptime(f"{mon} {m.group(2)} {m.group(3)}", fmt).date().isoformat()
                break
            except ValueError:
                continue
    addr = re.search(r"\b\d{3,6} [A-Z][\w.]*(?: [A-Z][\w.]*){0,4} (?:Blvd|Boulevard|Ave|Avenue|St|Street|Rd|Road|Dr|Drive|Way|Center|Mall)\b\.?", text)
    signal = "ribbon_cutting" if re.search(r"ribbon cutting", text, re.I) else (
        "grand_opening" if re.search(r"grand (re)?opening|now open|opens", title + " " + text[:600], re.I)
        else "city_business_news")
    site = ""
    main = s.select_one("main") or s
    for a in main.select("a[href^=http]"):
        h = a["href"]
        if not re.search(r"lakewoodca\.gov|lakewoodcity\.org|facebook|instagram|twitter|youtube|constantcontact|google", h):
            site = h
            break
    zm = ZIP_RE.search(text)
    return Lead(
        business_name=business_from_title(title),
        city=CITY,
        source_url=url,
        phone=normalize_phone(text),
        website=site,
        address=(addr.group(0) + ", Lakewood, CA") if addr else "",
        zip=zm.group(1) if zm else "",
        lead_signal=signal,
        signal_date=date,
        about_text=text[:2000],
        notes=f"City of Lakewood business story: {title}",
    )


class LakewoodSource:
    city = CITY

    def collect(self, f: Fetcher, limit: int | None = None) -> list[Lead]:
        if not f.render(OLD_CHAMBER):
            log.warning("[Lakewood] Greater Lakewood Chamber site is offline (chamber closed 2026); using City of Lakewood business news")
        html = f.render(LIST_URL)
        if not html:
            return []
        s = BeautifulSoup(html, "html.parser")
        links = []
        for a in s.select("a[href]"):
            u = urljoin(LIST_URL, a["href"]).split("#")[0]
            if "/News/Business-stories/" in u and u not in links:
                links.append(u)
        if limit:
            links = links[:limit]
        log.info("[Lakewood] %d business stories", len(links))
        leads = []
        for u in links:
            page = f.render(u)
            lead = parse_story(page, u) if page else None
            if lead:
                leads.append(lead)
        return leads
