"""Merge, dedupe (business name + phone), sort and write leads.csv / leads.xlsx."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

import pandas as pd

from .models import COLUMNS, Lead, normalize_name, phone_digits

TARGET_ORDER = {"yes": 0, "unknown": 1, "no": 2}
ORG_ORDER = {"Business": 0, "Non-profit": 1, "Government": 2}
GOV_NAME = re.compile(r"^(city|county|state|port) of\b|\b(district|assembly ?member|senator|councilmember|council member|"
                      r"supervisor|congressman|congresswoman|sanitation districts?|water replenishment district|"
                      r"unified school district|police|fire department|public library|airport)\b", re.I)
NONPROFIT = re.compile(r"non-?profit|foundation|association|charit|church|ministr|rotary|kiwanis|lions club|"
                       r"\bclub\b|chamber of commerce|alliance|society|\bymca\b|\bywca\b|museum|symphony|"
                       r"conservancy|habitat for humanity|boys ?& ?girls|scouts|religious|temple|synagogue|mosque|"
                       r"\bschool\b|college|university|academy|social service|community service", re.I)


def org_type(l: Lead) -> str:
    host = (urlsplit(l.website).hostname or "") if l.website else ""
    if host.endswith(".gov") or GOV_NAME.search(l.business_name):
        return "Government"
    if host.endswith(".org") or NONPROFIT.search(l.business_name) or NONPROFIT.search(l.industry):
        return "Non-profit"
    return "Business"
SIGNAL_RANK = {"ribbon_cutting": 0, "grand_opening": 1, "new_member": 2, "member_intro": 3,
               "city_business_news": 4, "directory": 5}


def _merge(a: Lead, b: Lead) -> Lead:
    for k in ("industry", "contact_name", "contact_title", "phone", "email", "email_source", "website",
              "address", "zip", "signal_date", "age_date", "age_source"):
        if not getattr(a, k) and getattr(b, k):
            setattr(a, k, getattr(b, k))
    if a.years_in_business is None and b.years_in_business is not None:
        a.years_in_business, a.target = b.years_in_business, b.target
    if SIGNAL_RANK.get(b.lead_signal, 9) < SIGNAL_RANK.get(a.lead_signal, 9):
        a.lead_signal = b.lead_signal
    for k in ("source_url", "notes"):
        vals = [v for v in (getattr(a, k) + " | " + getattr(b, k)).split(" | ") if v]
        setattr(a, k, " | ".join(dict.fromkeys(vals)))
    if len(b.about_text) > len(a.about_text):
        a.about_text = b.about_text
    return a


def dedupe(leads: list[Lead]) -> list[Lead]:
    """Key = normalized business name + phone. A record without a phone is
    merged into a same-name record that has one (same city)."""
    by_key: dict[tuple, Lead] = {}
    for l in leads:
        if not l.business_name:
            continue
        key = (normalize_name(l.business_name), phone_digits(l.phone))
        if key in by_key:
            _merge(by_key[key], l)
        else:
            by_key[key] = l
    # fold phone-less duplicates into the phone-bearing record of the same name
    named: dict[tuple, Lead] = {}
    for (n, p), l in list(by_key.items()):
        if p:
            named.setdefault((n, l.city), l)
    out = []
    for (n, p), l in by_key.items():
        if not p and (n, l.city) in named:
            _merge(named[(n, l.city)], l)
        else:
            out.append(l)
    return out


def sort_leads(leads: list[Lead]) -> list[Lead]:
    for l in leads:
        l.org_type = org_type(l)
    return sorted(leads, key=lambda l: (
        TARGET_ORDER.get(l.target, 1),
        ORG_ORDER.get(l.org_type, 0),
        l.years_in_business if l.years_in_business is not None else 99,
        SIGNAL_RANK.get(l.lead_signal, 9),
        l.city,
        l.business_name.lower(),
    ))


def write_outputs(leads: list[Lead], out_dir: Path) -> tuple[Path, Path]:
    df = pd.DataFrame([l.to_row() for l in leads], columns=COLUMNS)
    csv_path, xlsx_path = out_dir / "leads.csv", out_dir / "leads.xlsx"
    df.to_csv(csv_path, index=False, encoding="utf-8-sig")
    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as xw:
        df.to_excel(xw, index=False, sheet_name="Leads")
        ws = xw.sheets["Leads"]
        ws.freeze_panes = "C2"
        ws.auto_filter.ref = ws.dimensions
        widths = {"target": 9, "years_in_business": 10, "business_name": 34, "industry": 26, "contact_name": 22,
                  "contact_title": 18, "phone": 15, "email": 30, "website": 32, "address": 40, "city": 12,
                  "zip": 7, "age_source": 40, "age_date": 11, "lead_signal": 15, "email_source": 30,
                  "source_url": 45, "notes": 45}
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter
        for i, c in enumerate(COLUMNS, 1):
            ws.column_dimensions[get_column_letter(i)].width = widths.get(c, 15)
            ws.cell(row=1, column=i).font = Font(bold=True)
        green = PatternFill("solid", fgColor="E2F0D9")
        for r in range(2, ws.max_row + 1):
            if ws.cell(row=r, column=1).value == "yes":
                for cidx in range(1, len(COLUMNS) + 1):
                    ws.cell(row=r, column=cidx).fill = green
    return csv_path, xlsx_path
