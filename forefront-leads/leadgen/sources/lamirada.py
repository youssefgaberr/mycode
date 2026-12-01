"""La Mirada Chamber of Commerce.

lamiradachamber.com/directory/ is an empty ChamberMaster template on the
chamber's side (the page shows the raw placeholder "#CHAMBER_MASTER_CONTENT#"
and no listings), so the member data comes from:

  * shoplamirada.com  - the chamber-run business directory linked from its
                        "Members" menu (name, address, phone, email, website)
  * /new-members/            - "New Chamber Members" posts (contact + email)
  * /member-introductions/   - member intro video titles ("Business - Person")
  * /ribbon-cutting-ceremony-videos/ - ribbon cutting video titles
"""
from __future__ import annotations

import logging
import re

from bs4 import BeautifulSoup

from ..fetcher import Fetcher
from ..models import Lead, clean, normalize_phone, ZIP_RE

log = logging.getLogger("leadgen")

BASE = "https://lamiradachamber.com"
SHOP = "https://shoplamirada.com"
CITY = "La Mirada"

DASH_SPLIT = re.compile(r"\s+[-–—]\s*|\s*[-–—]\s+")


def split_business_person(text: str) -> tuple[str, str]:
    text = re.sub(r"\bChamber Champion Membership\b", "", text, flags=re.I)
    parts = DASH_SPLIT.split(clean(text), maxsplit=1)
    if len(parts) == 2:
        return clean(parts[0]), clean(parts[1])
    return clean(text), ""


def parse_new_members(html: str, url: str) -> list[Lead]:
    s = BeautifulSoup(html, "html.parser")
    for t in s(["script", "style", "nav", "header", "footer"]):
        t.decompose()
    leads = []
    for h in s.find_all("h4"):
        biz, person = split_business_person(h.get_text(" "))
        if not biz:
            continue
        texts, email, site = [], "", ""
        for sib in h.find_all_next():
            if sib.name == "h4" or sib.name in ("h1", "h2", "h3"):
                break
            if sib.name == "a":
                href = sib.get("href", "")
                if href.startswith("mailto:") and not email:
                    email = href[7:].split("?")[0]
                elif href.startswith("http") and "lamiradachamber" not in href and not site:
                    site = href
            if sib.name in ("p", "li", "span", "div") and not sib.find(["p", "div"]):
                texts.append(sib.get_text(" "))
        body = clean(" ".join(texts))
        if not email:  # some posts show the address as plain text
            m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", body)
            email = m.group(0) if m else ""
        zm = ZIP_RE.search(body)
        leads.append(Lead(
            business_name=biz,
            city=CITY,
            source_url=url,
            contact_name=person,
            phone=normalize_phone(body),
            email=email,
            email_source=url if email else "",
            website="" if "yelp.com" in site or "facebook.com" in site else site,
            zip=zm.group(1) if zm else "",
            lead_signal="new_member",
            about_text=body[:2000],
            notes="La Mirada Chamber 'New Members' page",
        ))
    return leads


def parse_video_titles(html: str, url: str, signal: str) -> list[Lead]:
    s = BeautifulSoup(html, "html.parser")
    leads = []
    for h in s.select("h3.yotu-video-title, .yotu-video-title"):
        t = clean(h.get_text(" "))
        t = re.sub(r"^La Mirada Chamber\s*\|\s*", "", t, flags=re.I)
        if signal == "ribbon_cutting":
            name = re.sub(r"\s*(ribbon cutting.*|grand re-?opening.*)$", "", t, flags=re.I)
            person = ""
        else:
            name, person = split_business_person(t)
        if name:
            leads.append(Lead(business_name=clean(name), city=CITY, source_url=url, contact_name=person,
                              lead_signal=signal, notes=f"La Mirada Chamber video: {t}"))
    return leads


def parse_shop_item(html: str, url: str) -> Lead | None:
    s = BeautifulSoup(html, "html.parser")
    h1 = s.select_one("h1")
    if not h1:
        return None
    addr_el = s.select_one("[itemprop=streetAddress]")
    address = clean(addr_el.get_text(" ")) if addr_el else ""
    tel = s.select_one("[itemprop=telephone]")
    mail = s.select_one("[itemprop=email]")
    web = s.select_one("a[itemprop=url]")
    cats = sorted({clean(a.get_text(" ")) for a in s.select("a[href*='/cat/']")
                   if clean(a.get_text(" ")) and "/cat/" in a.get("href", "")} - {"Chamber Members"})
    is_member = any("/cat/chamber-members" in a.get("href", "") for a in s.select("a[href]"))
    email = ""
    if mail:
        email = (mail.get("href", "")[7:] if mail.get("href", "").startswith("mailto:") else clean(mail.get_text(" ")))
    desc = s.select_one(".entry-content, .item-content")
    zm = ZIP_RE.search(address)
    lead = Lead(
        business_name=clean(h1.get_text(" ")),
        city=CITY,
        source_url=url,
        industry="; ".join(cats[:4]),
        phone=normalize_phone(tel.get_text(" ")) if tel else "",
        email=email,
        email_source=url if email else "",
        website=web.get("href", "") if web else "",
        address=address,
        zip=zm.group(1) if zm else "",
        about_text=clean(desc.get_text(" "))[:2000] if desc else "",
        notes="Shop La Mirada (chamber-run directory)" + ("; tagged Chamber Member" if is_member else ""),
    )
    return lead


class LaMiradaSource:
    city = CITY

    def collect(self, f: Fetcher, limit: int | None = None) -> list[Lead]:
        leads: list[Lead] = []
        directory_html = f.render(f"{BASE}/directory/")
        if directory_html and "#CHAMBER_MASTER_CONTENT#" in directory_html:
            log.warning("[La Mirada] %s/directory/ shows an empty template (no listings) - using shoplamirada.com", BASE)

        html = f.render(f"{BASE}/new-members/")
        if html:
            leads += parse_new_members(html, f"{BASE}/new-members/")
        html = f.render(f"{BASE}/member-introductions/")
        if html:
            leads += parse_video_titles(html, f"{BASE}/member-introductions/", "member_intro")
        html = f.render(f"{BASE}/ribbon-cutting-ceremony-videos/")
        if html:
            leads += parse_video_titles(html, f"{BASE}/ribbon-cutting-ceremony-videos/", "ribbon_cutting")
        log.info("[La Mirada] %d leads from new members / intros / ribbon cuttings", len(leads))

        sm = f.get_text(f"{SHOP}/wp-sitemap-posts-ait-item-1.xml") or ""
        items = re.findall(r"<loc>([^<]+/item/[^<]+)</loc>", sm)
        if limit:
            items = items[:limit]
        log.info("[La Mirada] %d businesses listed on shoplamirada.com", len(items))
        for n, u in enumerate(items, 1):
            html = f.render(u)
            if html:
                lead = parse_shop_item(html, u)
                if lead:
                    leads.append(lead)
            if n % 10 == 0:
                log.info("[La Mirada] shoplamirada items: %d/%d", n, len(items))
        return leads
