"""ChamberMaster / GrowthZone directories (Long Beach, Whittier).

Pages used (all allowed by the sites' robots.txt):
  /SiteMap.xml                 member list (the sitemap robots.txt points to)
  /list/member/<slug>-<id>     member detail page, rendered with Playwright
                               (contact, phone, website, category, about)
  /Feed/rss/NewMembers.rss     the chamber's "New Members" feed
  /Feed/rss/UpcomingEvents.rss, /Feed/rss/NewEvents.rss and SiteMap.xml
                               -> ribbon cutting / grand opening events
Not used: the A-Z pages /list/searchalpha/* - robots.txt has
"Disallow: /list/search", which by prefix matching also covers
/list/searchalpha/. Also not used: /events/search, /members/search.
"""
from __future__ import annotations

import html as htmlmod
import logging
import re
from datetime import datetime
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup

from ..fetcher import Fetcher
from ..models import Lead, clean, normalize_phone, ZIP_RE

log = logging.getLogger("leadgen")

MEMBER_RE = re.compile(r"/list/member/([^/?#]+?)-(\d+)(?:\.htm)?/?$", re.I)
EVENT_KEYWORDS = re.compile(r"ribbon[\s-]*cutting|grand[\s-]*(re-?)?opening|new member|member introduction|welcome", re.I)


def member_id(url: str) -> int | None:
    m = MEMBER_RE.search(url)
    return int(m.group(2)) if m else None


def canonical_member_url(base: str, url: str) -> str:
    m = MEMBER_RE.search(url)
    return f"{base}/list/member/{m.group(1).lower()}-{m.group(2)}" if m else url


def parse_member_page(html: str, url: str, city: str) -> Lead:
    s = BeautifulSoup(html, "html.parser")
    name = ""
    # og:title is the member; the first itemprop=name on the page is the chamber itself
    for sel, attr in (("meta[property='og:title']", "content"), ("[itemprop=logo]", "alt")):
        el = s.select_one(sel)
        if el and el.get(attr):
            name = clean(el[attr])
            break
    if not name and s.title:
        name = clean(s.title.get_text().split("|")[0])
    cats = [clean(a.get_text(" ")) for a in s.select(".gz-details-categories a, .gz-details-categories .gz-cat")]
    if not cats and s.select_one(".gz-details-categories"):
        cats = [clean(s.select_one(".gz-details-categories").get_text(" ")).replace("Categories ", "")]
    street = clean(" ".join(e.get_text(" ") for e in s.select("[itemprop=streetAddress]")))
    locality = clean(s.select_one("[itemprop=addressLocality]").get_text(" ")) if s.select_one("[itemprop=addressLocality]") else ""
    region = clean(s.select_one("[itemprop=addressRegion]").get_text(" ")) if s.select_one("[itemprop=addressRegion]") else "CA"
    zipc = clean(s.select_one("[itemprop=postalCode]").get_text(" ")) if s.select_one("[itemprop=postalCode]") else ""
    address = ", ".join(p for p in [street, locality, f"{region} {zipc}".strip()] if p)
    phone_el = s.select_one("[itemprop=telephone]") or s.select_one(".gz-card-phone")
    phone = normalize_phone(phone_el.get_text(" ")) if phone_el else ""
    web = ""
    for a in s.select(".gz-card-website a, a.gz-card-website, li.gz-card-website a, [itemprop=url]"):
        href = a.get("href", "")
        if href.startswith("http") and "chamber" not in href:
            web = href
            break
    # Only a real mailto on the business itself counts; the "Send Email" button
    # is a contact form, and info@<chamber> links are the chamber's own address.
    email = ""
    for a in s.select(".gz-details-contact a[href^=mailto], .gz-card-email a[href^=mailto]"):
        addr = a["href"][7:].split("?")[0]
        if "chamber" not in addr.lower():
            email = addr
            break
    rep = s.select_one(".gz-member-repname")
    title = s.select_one(".gz-member-reptitle")
    about = s.select_one(".gz-details-about, [itemprop=description]")
    lead = Lead(
        business_name=name,
        city=city,
        source_url=url,
        industry="; ".join(c for c in cats if c),
        contact_name=clean(rep.get_text(" ")) if rep else "",
        contact_title=clean(title.get_text(" ")) if title else "",
        phone=phone,
        email=email,
        email_source=url if email else "",
        website=web,
        address=address,
        zip=zipc or (ZIP_RE.search(address).group(1) if ZIP_RE.search(address) else ""),
        about_text=clean(about.get_text(" "))[:2000] if about else "",
    )
    lead.extra["member_city"] = locality
    return lead


def _rss_items(xml_text: str) -> list[dict]:
    items = []
    try:
        root = ET.fromstring(xml_text.encode("utf-8").lstrip(b"\xef\xbb\xbf"))
    except ET.ParseError:
        return items
    for it in root.iter("item"):
        items.append({
            "title": htmlmod.unescape(it.findtext("title") or "").strip(),
            "link": (it.findtext("link") or "").strip(),
            "description": htmlmod.unescape(it.findtext("description") or ""),
        })
    return items


def event_business_name(title: str) -> str:
    """'Ribbon Cutting Ceremony @ The Broadoaks School' -> 'The Broadoaks School'."""
    t = re.sub(r"^\s*\d{1,2}/\d{1,2}/\d{4}\s*-\s*", "", title)
    t = re.sub(r"^(postponed|cancelled|canceled|rescheduled)!?\s*", "", t, flags=re.I)
    t = re.sub(r"\s+\b(featuring|presented by|hosted by)\b.*$", "", t, flags=re.I)
    parts = re.split(r"\s*(?:@|\bat\b|\bfor\b|:|\s[-\u2013\u2014]\s)\s*", t, maxsplit=1, flags=re.I)
    if len(parts) == 2:
        a, b = parts
        cand = b if EVENT_KEYWORDS.search(a) else a
    else:
        cand = t
    cand = re.sub(
        r"\b(blue\s+)?(ribbon[\s-]*cutting|grand[\s-]*(re-?)?opening)\b(\s+(ceremony|celebration))?",
        "", cand, flags=re.I)
    cand = re.sub(r"^\s*(and|&)\s+|\s+(and|&)\s*$", "", cand.strip(), flags=re.I)
    return clean(cand)


class ChamberMasterSource:
    def __init__(self, city: str, base: str):
        self.city = city
        self.base = base.rstrip("/")
        self._sitemap: str | None = None

    def sitemap(self, f: Fetcher) -> str:
        if self._sitemap is None:
            self._sitemap = f.get_text(f"{self.base}/SiteMap.xml") or ""
        return self._sitemap

    # ------------------------------------------------------------ discovery
    def discover_members(self, f: Fetcher) -> dict[str, str]:
        """{canonical member url: ""} from the chamber's XML sitemap."""
        sm = self.sitemap(f)
        found: dict[str, str] = {}
        for loc in re.findall(r"<loc>([^<]+)</loc>", sm):
            if MEMBER_RE.search(loc):
                found[canonical_member_url(self.base, loc)] = ""
        log.info("[%s] sitemap lists %d member pages", self.city, len(found))
        return found

    def new_member_urls(self, f: Fetcher) -> list[str]:
        xml = f.get_text(f"{self.base}/Feed/rss/NewMembers.rss")
        if not xml:
            return []
        return [canonical_member_url(self.base, i["link"]) for i in _rss_items(xml) if MEMBER_RE.search(i["link"])]

    def event_leads(self, f: Fetcher) -> list[Lead]:
        urls: set[str] = set()
        for feed in ("UpcomingEvents", "NewEvents"):
            xml = f.get_text(f"{self.base}/Feed/rss/{feed}.rss")
            for i in _rss_items(xml or ""):
                if EVENT_KEYWORDS.search(i["title"]) and i["link"]:
                    urls.add(i["link"].split("?")[0])
        for loc in re.findall(r"<loc>([^<]+)</loc>", self.sitemap(f)):
            if "/events/details/" in loc and EVENT_KEYWORDS.search(loc.replace("-", " ")):
                urls.add(loc.split("?")[0])
        leads = []
        for u in sorted(urls):
            html = f.render(u)
            if not html:
                continue
            s = BeautifulSoup(html, "html.parser")
            title = clean(s.select_one("h1").get_text(" ")) if s.select_one("h1") else ""
            if not EVENT_KEYWORDS.search(title):
                continue
            date = ""
            sd = s.select_one("[itemprop=startDate]")
            if sd and sd.get("content"):
                date = sd["content"][:10]
            loc = s.select_one(".gz-event-location")
            loc_txt = clean(loc.get_text(" ")).removeprefix("Location ") if loc else ""
            loc_txt = loc_txt.replace("(opens in new tab)", "").strip()
            member_link = next((a["href"] for a in s.select("a[href]") if MEMBER_RE.search(a["href"])), "")
            signal = "ribbon_cutting" if re.search(r"ribbon", title, re.I) else (
                "grand_opening" if re.search(r"grand", title, re.I) else "new_member")
            lead = Lead(
                business_name=event_business_name(title),
                city=self.city,
                source_url=u,
                lead_signal=signal,
                signal_date=date,
                address=loc_txt[:200],
                about_text=title,
                notes=f"Chamber event: {title}",
            )
            if member_link:
                lead.extra["member_url"] = canonical_member_url(self.base, member_link)
            leads.append(lead)
        return leads

    # ------------------------------------------------------------ main
    def collect(self, f: Fetcher, limit: int | None = None) -> list[Lead]:
        log.info("[%s] reading New Members feed + events", self.city)
        new_urls = self.new_member_urls(f)
        events = self.event_leads(f)
        log.info("[%s] %d new members, %d ribbon-cutting/grand-opening events", self.city, len(new_urls), len(events))

        log.info("[%s] reading member list from sitemap", self.city)
        directory = self.discover_members(f)
        # Newest first: the New Members feed, members linked from events, then
        # the rest by member ID (ChamberMaster IDs grow over time, so a higher ID
        # means a more recent join). With --limit this keeps the newest ones.
        event_member_urls = [e.extra["member_url"] for e in events if e.extra.get("member_url")]
        rest = sorted(directory, key=lambda u: member_id(u) or 0, reverse=True)
        order: list[str] = []
        for u in new_urls + event_member_urls + rest:
            if u not in order:
                order.append(u)
        if limit:
            order = order[:limit]

        leads: list[Lead] = []
        new_set = set(new_urls)
        for n, u in enumerate(order, 1):
            html = f.render(u)
            if not html:
                continue
            lead = parse_member_page(html, u, self.city)
            if not lead.business_name:
                lead.business_name = directory.get(u, "")
            lead.extra["member_id"] = member_id(u)
            if u in new_set:
                lead.lead_signal = "new_member"
                lead.notes = "Listed in chamber's New Members feed"
            leads.append(lead)
            if n % 10 == 0:
                log.info("[%s] member pages: %d/%d", self.city, n, len(order))

        # Event leads go in as well; dedupe later merges them with the member
        # record (same name/phone) so the ribbon-cutting date is kept.
        by_url = {l.source_url: l for l in leads}
        for e in events:
            m = by_url.get(e.extra.get("member_url", ""))
            if m:
                m.lead_signal = e.lead_signal
                m.signal_date = e.signal_date
                m.notes = clean(f"{m.notes}; {e.notes}")
                m.extra["event_url"] = e.source_url
            else:
                leads.append(e)
        return leads


def LongBeach():
    return ChamberMasterSource("Long Beach", "https://business.lbchamber.com")


def Whittier():
    return ChamberMasterSource("Whittier", "https://business.whittierchamber.com")
