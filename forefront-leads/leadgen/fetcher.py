"""Polite fetching: robots.txt, 2-3 s delay, block logging, Playwright rendering.

Every network request in the tool goes through `Fetcher`, so the rules apply
everywhere:

* robots.txt is read once per host and obeyed (supports `*` and `$` patterns,
  longest-match wins, as Google/Bing interpret it).
* A random 2-3 second pause before every request (configurable).
* If a site answers 401/403/429/503, shows a CAPTCHA / bot-challenge page,
  or its robots.txt cannot be read, the host is written to
  blocked_sites.csv and skipped for the rest of the run. Nothing tries to get
  around a block.
"""
from __future__ import annotations

import csv
import hashlib
import logging
import os
import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import requests

log = logging.getLogger("leadgen")

BOT_NAME = "ForefrontLeadBot"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    f"Chrome/124.0 Safari/537.36 {BOT_NAME}/1.0"
)

BLOCK_STATUSES = {401, 403, 429, 503}
CHALLENGE_MARKERS = [
    "_incapsula_resource",
    "cf-challenge",
    "challenge-platform",
    "attention required! | cloudflare",
    "just a moment...",
    "verify you are human",
    "are you a robot",
    "g-recaptcha",
    "h-captcha",
    "px-captcha",
    "access denied",
    "request unsuccessful. incapsula",
]


class Blocked(Exception):
    pass


# --------------------------------------------------------------------------- robots
def parse_robots(text: str) -> dict[str, list[tuple[bool, str]]]:
    """Return {user-agent (lowercase): [(allow, pattern), ...]}."""
    groups: dict[str, list[tuple[bool, str]]] = {}
    agents: list[str] = []
    last_was_agent = False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, val = (p.strip() for p in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if not last_was_agent:
                agents = []
            agents.append(val.lower())
            groups.setdefault(val.lower(), [])
            last_was_agent = True
        elif key in ("allow", "disallow"):
            last_was_agent = False
            if key == "disallow" and val == "":
                continue  # empty Disallow = allow everything
            for a in agents:
                groups[a].append((key == "allow", val))
        else:
            last_was_agent = False
    return groups


def _pattern_to_regex(p: str) -> re.Pattern:
    anchored = p.endswith("$")
    if anchored:
        p = p[:-1]
    rx = "".join(".*" if ch == "*" else re.escape(ch) for ch in p)
    return re.compile("^" + rx + ("$" if anchored else ""))


def robots_allows(groups: dict, path: str, bot: str = BOT_NAME) -> bool:
    rules = None
    for agent in groups:
        if agent != "*" and agent in bot.lower():
            rules = groups[agent]
            break
    if rules is None:
        rules = groups.get("*", [])
    best_len, best_allow = -1, True
    for allow, pat in rules:
        if _pattern_to_regex(pat).match(path):
            ln = len(pat)
            if ln > best_len or (ln == best_len and allow):
                best_len, best_allow = ln, allow
    return best_allow


# --------------------------------------------------------------------------- fetcher
class Fetcher:
    def __init__(self, out_dir: Path, delay: tuple[float, float] = (2.0, 3.0), headless: bool = True,
                 cache_days: float = 7.0, cache_dir: Path | None = None, offline: bool = False):
        self.delay = delay
        self.blocked_hosts: set[str] = set()
        # offline=True: use only pages already in the cache, never touch the network
        self.offline = offline
        # Successful pages are cached on disk so an interrupted run can be
        # restarted without re-requesting (and re-waiting for) every page.
        self.cache_dir = cache_dir or (out_dir / "cache")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_seconds = cache_days * 86400
        self.headless = headless
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self._robots: dict[str, dict | None] = {}
        self.block_log = out_dir / "blocked_sites.csv"
        if self.block_log.exists():  # hosts logged by earlier runs stay skipped
            with self.block_log.open() as fh:
                for row in csv.reader(fh):
                    if len(row) == 5 and row[0] != "time_utc":
                        self.blocked_hosts.add(row[2])
                    elif len(row) == 4 and row[0] != "time_utc":
                        self.blocked_hosts.add(row[1])
        self._last_request = 0.0
        self._pw = None
        self._browser = None
        self._context = None
        self.requests_made = 0

    # ---------------------------------------------------------------- lifecycle
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        try:
            if self._browser:
                self._browser.close()
            if self._pw:
                self._pw.stop()
        except Exception:  # noqa: BLE001
            pass

    def _ensure_browser(self):
        if self._browser:
            return
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        kwargs: dict = {"headless": self.headless}
        if os.environ.get("CHROMIUM_PATH"):
            kwargs["executable_path"] = os.environ["CHROMIUM_PATH"]
        proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
        if proxy:  # Chromium ignores proxy env vars, so pass it explicitly
            kwargs["proxy"] = {"server": proxy}
        self._browser = self._pw.chromium.launch(**kwargs)
        self._context = self._browser.new_context(user_agent=USER_AGENT, locale="en-US")
        # Don't download images/fonts/media: faster and lighter on the sites.
        self._context.route(
            re.compile(r".*\.(png|jpe?g|gif|webp|svg|ico|woff2?|ttf|mp4|webm)(\?.*)?$", re.I),
            lambda route: route.abort(),
        )

    # ---------------------------------------------------------------- helpers
    def _sleep(self):
        wait = random.uniform(*self.delay) - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()
        self.requests_made += 1

    def log_block(self, url: str, reason: str, kind: str = "blocked"):
        host = urlsplit(url).hostname or url
        if host in self.blocked_hosts:
            return
        self.blocked_hosts.add(host)
        new = not self.block_log.exists()
        with self.block_log.open("a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time_utc", "kind", "host", "url", "reason"])
            w.writerow([datetime.now(timezone.utc).isoformat(timespec="seconds"), kind, host, url, reason])
        log.warning("%s %s - %s", "BLOCKED" if kind == "blocked" else "UNREACHABLE", host, reason)

    def _robots_for(self, url: str) -> dict | None:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin in self._robots:
            return self._robots[origin]
        self._sleep()
        groups: dict | None
        try:
            try:
                r = self.session.get(origin + "/robots.txt", timeout=20)
            except requests.ConnectionError:
                # many listings say http://; try the https:// twin before giving up
                other = ("https" if parts.scheme == "http" else "http") + f"://{parts.netloc}"
                r = self.session.get(other + "/robots.txt", timeout=20)
            if r.status_code in (401, 403, 429):
                groups = None  # robots.txt itself refused -> treat as blocked
                self.log_block(url, f"robots.txt returned HTTP {r.status_code}")
            elif r.status_code >= 500:
                groups = None
                self.log_block(url, f"robots.txt returned HTTP {r.status_code} (treated as disallow)", "unreachable")
            elif r.status_code >= 400:
                groups = {}  # no robots.txt -> everything allowed
            else:
                body = r.text
                if "<html" in body[:500].lower():  # HTML instead of robots (e.g. Wix 404)
                    groups = {}
                else:
                    groups = parse_robots(body)
        except requests.RequestException as e:
            groups = None
            self.log_block(url, f"site unreachable (down or bad URL): {type(e).__name__}", "unreachable")
        self._robots[origin] = groups
        return groups

    def allowed(self, url: str) -> bool:
        host = urlsplit(url).hostname or ""
        if host in self.blocked_hosts:
            return False
        groups = self._robots_for(url)
        if groups is None:
            return False
        parts = urlsplit(url)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        if not robots_allows(groups, path):
            log.info("robots.txt disallows %s - skipped", url)
            return False
        return True

    @staticmethod
    def looks_like_challenge(html: str) -> str | None:
        low = html[:20000].lower()
        for m in CHALLENGE_MARKERS:
            if m in low:
                # "access denied" can appear in normal text; require a short page
                if m == "access denied" and len(html) > 15000:
                    continue
                return m
        return None

    # ---------------------------------------------------------------- cache
    def _cache_path(self, kind: str, url: str) -> Path:
        return self.cache_dir / f"{kind}-{hashlib.sha1(url.encode()).hexdigest()}.html"

    def _cache_get(self, kind: str, url: str) -> str | None:
        p = self._cache_path(kind, url)
        if p.exists() and time.time() - p.stat().st_mtime < self.cache_seconds:
            return p.read_text(encoding="utf-8", errors="replace")
        return None

    def _failed_before(self, url: str) -> bool:
        p = self._cache_path("fail", url)
        return p.exists() and time.time() - p.stat().st_mtime < self.cache_seconds

    def _mark_failed(self, url: str) -> None:
        self._cache_path("fail", url).write_text("")

    def _cache_put(self, kind: str, url: str, text: str) -> None:
        self._cache_path(kind, url).write_text(text, encoding="utf-8", errors="replace")

    # ---------------------------------------------------------------- public API
    def get_text(self, url: str, timeout: int = 30) -> str | None:
        """Plain HTTP GET (for robots, RSS, XML sitemaps, JSON)."""
        cached = self._cache_get("get", url)
        if cached is not None:
            return cached
        if self.offline:
            return None
        if not self.allowed(url):
            return None
        self._sleep()
        try:
            r = self.session.get(url, timeout=timeout)
        except requests.RequestException as e:
            log.info("GET failed %s: %s", url, type(e).__name__)
            return None
        if r.status_code in BLOCK_STATUSES:
            self.log_block(url, f"HTTP {r.status_code}")
            return None
        if r.status_code >= 400:
            log.info("HTTP %s for %s", r.status_code, url)
            return None
        self._cache_put("get", url, r.text)
        return r.text

    def render(self, url: str, timeout_ms: int = 45000) -> str | None:
        """Load the page in headless Chromium so JavaScript listings appear."""
        cached = self._cache_get("render", url)
        if cached is not None:
            return cached
        if self.offline or self._failed_before(url):
            return None
        if not self.allowed(url):
            return None
        self._ensure_browser()
        self._sleep()
        page = self._context.new_page()
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:  # noqa: BLE001 - slow analytics etc. are fine
                pass
            status = resp.status if resp else 0
            html = page.content()
        except Exception as e:  # noqa: BLE001
            log.info("Render failed %s: %s", url, str(e).splitlines()[0][:120])
            self._mark_failed(url)
            return None
        finally:
            page.close()
        if status in BLOCK_STATUSES:
            self.log_block(url, f"HTTP {status}")
            return None
        marker = self.looks_like_challenge(html)
        if marker:
            self.log_block(url, f"bot challenge / CAPTCHA page ({marker})")
            return None
        if status >= 400:
            log.info("HTTP %s for %s", status, url)
            self._mark_failed(url)
            return None
        self._cache_put("render", url, html)
        return html
