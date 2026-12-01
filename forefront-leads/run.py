#!/usr/bin/env python3
"""Forefront lead list builder - chamber of commerce directories, SE Los Angeles County.

Examples
  python run.py --city long-beach --limit 40      # quick test on the newest 40 Long Beach members
  python run.py --city long-beach                  # full Long Beach run
  python run.py --city all                         # every city (one after another)
  python run.py --rebuild                          # re-write leads.csv/xlsx from saved city data

Each city's results are saved to output/raw/<city>.json, and leads.csv /
leads.xlsx are always rebuilt from every city collected so far.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from dataclasses import asdict
from pathlib import Path

from leadgen.age import apply_age
from leadgen.emails import find_email
from leadgen.fetcher import Fetcher
from leadgen.models import Lead
from leadgen.output import dedupe, sort_leads, write_outputs
from leadgen.sources.bellflower import BellflowerSource
from leadgen.sources.chambermaster import LongBeach, Whittier
from leadgen.sources.lakewood import LakewoodSource
from leadgen.sources.lamirada import LaMiradaSource

SOURCES = {
    "long-beach": LongBeach,
    "la-mirada": LaMiradaSource,
    "bellflower": BellflowerSource,
    "lakewood": LakewoodSource,
    "whittier": Whittier,
}

log = logging.getLogger("leadgen")


def run_city(slug: str, f: Fetcher, raw_dir: Path, limit: int | None, emails: bool) -> list[Lead]:
    src = SOURCES[slug]()
    t0 = time.time()
    # A restarted run reuses the collected list instead of re-reading every listing.
    collected = raw_dir / f"{slug}.collected.json"
    if collected.exists() and time.time() - collected.stat().st_mtime < 86400 and not limit:
        leads = [Lead.from_dict(d) for d in json.loads(collected.read_text())]
        log.info("[%s] resuming with %d records collected earlier", src.city, len(leads))
    else:
        leads = src.collect(f, limit=limit)
        if not limit:
            collected.write_text(json.dumps([asdict(l) for l in leads], default=str))
    log.info("[%s] collected %d records in %.0fs", src.city, len(leads), time.time() - t0)

    for n, lead in enumerate(leads, 1):
        site_text = ""
        if emails and not lead.email and lead.website:
            email, page, site_text = find_email(f, lead)
            if email:
                lead.email, lead.email_source = email, page
        apply_age(lead, f, site_text)
        if n % 10 == 0:
            log.info("[%s] emails/age: %d/%d", src.city, n, len(leads))

    path = raw_dir / f"{slug}.json"
    path.write_text(json.dumps([asdict(l) for l in leads], indent=1, default=str))
    log.info("[%s] saved %s", src.city, path)
    return leads


def rebuild(out_dir: Path) -> list[Lead]:
    leads: list[Lead] = []
    for p in sorted(q for q in (out_dir / "raw").glob("*.json") if not q.name.endswith(".collected.json")):
        leads += [Lead.from_dict(d) for d in json.loads(p.read_text())]
    final = sort_leads(dedupe(leads))
    csv_path, xlsx_path = write_outputs(final, out_dir)
    yes = sum(1 for l in final if l.target == "yes")
    unk = sum(1 for l in final if l.target == "unknown")
    with_email = sum(1 for l in final if l.email)
    log.info("Wrote %s and %s: %d unique leads (%d target=yes, %d unknown age, %d with email)",
             csv_path, xlsx_path, len(final), yes, unk, with_email)
    return final


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--city", choices=list(SOURCES) + ["all"], help="which city to collect")
    ap.add_argument("--limit", type=int, default=None, help="max businesses per city (for testing)")
    ap.add_argument("--no-emails", action="store_true", help="skip visiting business websites for emails")
    ap.add_argument("--out", default="output", help="output folder (default: output)")
    ap.add_argument("--delay", type=float, nargs=2, default=(2.0, 3.0), metavar=("MIN", "MAX"),
                    help="seconds to wait between requests (default 2 3)")
    ap.add_argument("--rebuild", action="store_true", help="only rebuild leads.csv/xlsx from saved data")
    ap.add_argument("--cache-dir", default=None, help="page cache folder (default: <out>/cache)")
    ap.add_argument("--offline", action="store_true", help="use cached pages only; make no network requests")
    ap.add_argument("--show", type=int, default=20, help="print the first N rows when done")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    out_dir = Path(args.out)
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    if args.delay[0] < 2:
        ap.error("--delay minimum is 2 seconds")

    if not args.rebuild:
        if not args.city:
            ap.error("--city is required (or use --rebuild)")
        cities = list(SOURCES) if args.city == "all" else [args.city]
        with Fetcher(out_dir, delay=tuple(args.delay), offline=args.offline,
                     cache_dir=Path(args.cache_dir) if args.cache_dir else None) as f:
            for slug in cities:
                run_city(slug, f, raw_dir, args.limit, not args.no_emails)
            log.info("Requests made: %d. Blocked/skipped hosts: %s", f.requests_made,
                     ", ".join(sorted(f.blocked_hosts)) or "none")

    final = rebuild(out_dir)
    if args.show:
        import pandas as pd
        pd.set_option("display.width", 250, "display.max_columns", 20, "display.max_colwidth", 38)
        cols = ["target", "years_in_business", "business_name", "industry", "contact_name", "phone",
                "email", "website", "city"]
        print(pd.DataFrame([l.to_row() for l in final[: args.show]])[cols].to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
