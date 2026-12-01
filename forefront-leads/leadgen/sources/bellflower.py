"""Bellflower Chamber of Commerce (bellflowerchamber.org).

The member directory is one page per category, each with plain-text blocks:

    Cloud CPA
    562-242-7429
    16600 Woodruff Ave
    Bellflower, CA 90706
    www.cloud-cpa
"""
from __future__ import annotations

import logging
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from ..fetcher import Fetcher
from ..models import Lead, clean, normalize_phone, PHONE_RE, ZIP_RE

log = logging.getLogger("leadgen")

BASE = "https://bellflowerchamber.org"
CITY = "Bellflower"
NOT_CATEGORIES = {
    "", "/", "membership-application", "dignitaries", "rv-parks-near-bellflower", "utilities",
    "monthly-morning-mingles", "networking-made-fun", "fireworks-stand", "more-promotional-events",
}
WEB_RE = re.compile(r"^(https?://|www\.)\S+$|^[\w-]+(\.[\w-]+)+(/\S*)?$", re.I)
CITY_LINE = re.compile(r",\s*(CA|California)\b|\b9\d{4}\b", re.I)


def category_links(html: str) -> dict[str, str]:
    s = BeautifulSoup(html, "html.parser")
    out = {}
    for a in s.select("a[href]"):
        u = urljoin(BASE + "/", a["href"])
        p = urlsplit(u)
        if p.hostname not in ("bellflowerchamber.org", "www.bellflowerchamber.org"):
            continue
        slug = p.path.strip("/")
        if "/" in slug or slug.lower() in NOT_CATEGORIES or p.fragment:
            continue
        out[f"{BASE}/{slug}"] = clean(a.get_text(" "))
    return out


def parse_category_page(html: str, url: str, category: str) -> list[Lead]:
    s = BeautifulSoup(html, "html.parser")
    for t in s(["script", "style", "noscript", "nav", "header"]):
        t.decompose()
    lines = [clean(x) for x in s.get_text("\n").split("\n")]
    lines = [x for x in lines if x]
    # The listing sits after the last menu entry and before the footer.
    start = max((i for i, x in enumerate(lines) if x == "More Promotional Events"), default=-1) + 1
    end = next((i for i, x in enumerate(lines) if x.startswith("Powered by") and i > start), len(lines))
    body = lines[start:end]
    while body and body[0] == category:  # page heading (sometimes repeated)
        body = body[1:]

    def is_phone(x):
        return bool(PHONE_RE.fullmatch(x.strip())) or bool(re.fullmatch(r"[\d\s().+-]{10,20}", x)) and len(re.sub(r"\D", "", x)) >= 10

    phone_idx = [i for i, x in enumerate(body) if is_phone(x)]
    starts = [i - 1 for i in phone_idx if i >= 1]
    leads = []
    for k, st in enumerate(starts):
        en = starts[k + 1] if k + 1 < len(starts) else len(body)
        block = body[st:en]
        name, phone = block[0], normalize_phone(block[1])
        address_parts, site = [], ""
        for x in block[2:]:
            if WEB_RE.match(x) and not CITY_LINE.search(x):
                site = x
            elif re.search(r"\d", x) or CITY_LINE.search(x):
                address_parts.append(x)
        address = ", ".join(address_parts)
        if site and not site.startswith("http"):
            site = "http://" + site
        zm = ZIP_RE.search(address)
        city_m = re.search(r"([A-Za-z .]+),\s*CA", address)
        lead = Lead(
            business_name=name,
            city=CITY,
            source_url=url,
            industry=category,
            phone=phone,
            website=site,
            address=address,
            zip=zm.group(1) if zm else "",
        )
        lead.extra["member_city"] = clean(city_m.group(1)) if city_m else ""
        if site and not re.search(r"\.[a-z]{2,}(/|$)", site.lower()):
            lead.notes = f"Website on chamber page looks incomplete: {site}"
        leads.append(lead)
    return leads


class BellflowerSource:
    city = CITY

    def collect(self, f: Fetcher, limit: int | None = None) -> list[Lead]:
        home = f.render(BASE + "/")
        if not home:
            return []
        cats = category_links(home)
        log.info("[Bellflower] %d category pages", len(cats))
        leads: list[Lead] = []
        for u, cat in cats.items():
            html = f.render(u)
            if html:
                got = parse_category_page(html, u, cat)
                log.info("[Bellflower] %s: %d", cat, len(got))
                leads += got
            if limit and len(leads) >= limit:
                break
        return leads[:limit] if limit else leads
