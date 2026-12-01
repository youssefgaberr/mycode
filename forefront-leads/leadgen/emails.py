"""Find publicly listed emails on a business's own website.

Visits the home page, then up to two same-site "contact"/"about" pages, and
collects addresses that are visibly published (mailto: links or plain text).
Nothing is guessed or generated, and obfuscated addresses (e.g. Cloudflare
"email protection") are left alone.
"""
from __future__ import annotations

import logging
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from .fetcher import Fetcher
from .models import Lead

log = logging.getLogger("leadgen")

EMAIL_RE = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}(?![\w-])")
JUNK_DOMAINS = (
    "example.com", "domain.com", "email.com", "yourdomain", "yoursite", "sentry", "wixpress.com",
    "wix.com", "squarespace.com", "godaddy.com", "schema.org", "w3.org", "mysite.com", "company.com",
    "sentry-next.wixpress.com", "latofonts.com", "typekit", "googleapis.com",
)
JUNK_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".css", ".js")
JUNK_LOCAL = {"user", "name", "email", "your", "yourname", "john", "jane", "test", "someone", "username"}
NO_SITE = ("facebook.com", "instagram.com", "yelp.com", "linkedin.com", "twitter.com", "x.com",
           "google.com", "goo.gl", "tiktok.com", "youtube.com", "linktr.ee")
CONTACT_HINT = re.compile(r"contact|about|connect|reach|get-in-touch|team|location", re.I)


def registrable(host: str) -> str:
    parts = (host or "").lower().removeprefix("www.").split(".")
    return ".".join(parts[-2:])


def extract_emails(html: str) -> list[str]:
    s = BeautifulSoup(html, "html.parser")
    found: list[str] = []
    for a in s.select("a[href^='mailto:'], a[href^='MAILTO:']"):
        addr = a["href"][7:].split("?")[0].strip()
        found.append(addr)
    for t in s(["script", "style", "noscript"]):
        t.decompose()
    found += EMAIL_RE.findall(s.get_text(" "))
    out = []
    for e in found:
        e = e.strip().strip(".").lower()
        local, _, dom = e.partition("@")
        if not dom or "." not in dom:
            continue
        if e.endswith(JUNK_EXT) or any(j in dom for j in JUNK_DOMAINS) or local in JUNK_LOCAL:
            continue
        if re.fullmatch(r"[0-9a-f]{16,}", local):  # tracking ids
            continue
        if e not in out:
            out.append(e)
    return out


def usable_website(url: str) -> bool:
    if not url or not url.startswith("http"):
        return False
    host = urlsplit(url).hostname or ""
    if not re.search(r"\.[a-z]{2,}$", host):
        return False
    return not any(host.endswith(d) for d in NO_SITE)


def best_email(emails: list[str], site_host: str) -> str:
    site = registrable(site_host)
    same = [e for e in emails if registrable(e.split("@")[1]) == site]
    pool = same or emails
    for pref in ("info@", "contact@", "hello@", "office@", "admin@", "sales@"):
        for e in pool:
            if e.startswith(pref):
                return e
    return pool[0] if pool else ""


def find_email(f: Fetcher, lead: Lead) -> tuple[str, str, str]:
    """Return (email, page_url, page_text_for_age_detection)."""
    url = lead.website
    if not usable_website(url):
        return "", "", ""
    host = urlsplit(url).hostname or ""
    html = None
    for candidate in ([url.replace("http://", "https://", 1), url] if url.startswith("http://") else [url]):
        html = f.render(candidate)
        if html:
            url = candidate
            break
    if not html:
        return "", "", ""
    texts = [BeautifulSoup(html, "html.parser").get_text(" ")[:20000]]
    emails = extract_emails(html)
    if emails:
        return best_email(emails, host), url, " ".join(texts)
    s = BeautifulSoup(html, "html.parser")
    candidates = []
    for a in s.select("a[href]"):
        href = urljoin(url, a["href"]).split("#")[0]
        h = urlsplit(href)
        if registrable(h.hostname or "") != registrable(host) or href.rstrip("/") == url.rstrip("/"):
            continue
        if CONTACT_HINT.search(h.path) or CONTACT_HINT.search(a.get_text(" ")):
            if href not in candidates:
                candidates.append(href)
    candidates.sort(key=lambda u: 0 if "contact" in u.lower() else 1)
    for page in candidates[:2]:
        html = f.render(page)
        if not html:
            continue
        texts.append(BeautifulSoup(html, "html.parser").get_text(" ")[:20000])
        emails = extract_emails(html)
        if emails:
            return best_email(emails, host), page, " ".join(texts)
    return "", "", " ".join(texts)
