#!/usr/bin/env python3
"""Build the organised deliverables from collected data:

  output/Forefront_Leads.xlsx  - Summary, All Leads, Target (1-4 yrs), one sheet per city,
                                 Blocked Sites, About This Data
  output/Forefront_Leads.pdf   - summary page + a table per city

Usage:  python report.py [--out output] [--interim]
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from leadgen.models import Lead
from leadgen.output import dedupe, sort_leads

CITIES = ["Long Beach", "Whittier", "La Mirada", "Bellflower", "Lakewood"]
SIGNAL_LABEL = {
    "new_member": "New chamber member", "ribbon_cutting": "Ribbon cutting", "grand_opening": "Grand opening",
    "member_intro": "Member introduction", "city_business_news": "City business news", "directory": "Directory listing",
}
TARGET_LABEL = {"yes": "Yes", "no": "No", "unknown": "Unknown"}

# (header, width, getter)
COLS = [
    ("Target (1-4 yrs)", 11, lambda l: TARGET_LABEL.get(l.target, l.target)),
    ("Organization Type", 12, lambda l: l.org_type),
    ("Years in Business", 10, lambda l: l.years_in_business if l.years_in_business is not None else None),
    ("Business Name", 34, lambda l: l.business_name),
    ("Industry", 26, lambda l: l.industry),
    ("Contact Name", 20, lambda l: l.contact_name),
    ("Contact Title", 18, lambda l: l.contact_title),
    ("Phone", 15, lambda l: l.phone),
    ("Email", 32, lambda l: l.email),
    ("Website", 34, lambda l: l.website),
    ("Address", 38, lambda l: l.address),
    ("City (Chamber)", 13, lambda l: l.city),
    ("ZIP", 7, lambda l: l.zip),
    ("Lead Signal", 18, lambda l: SIGNAL_LABEL.get(l.lead_signal, l.lead_signal)),
    ("Age Source", 40, lambda l: l.age_source),
    ("Age Date", 11, lambda l: l.age_date),
    ("Email Found On", 34, lambda l: l.email_source),
    ("Source URL", 44, lambda l: l.source_url),
    ("Notes", 44, lambda l: l.notes),
]

NAVY = "1F3864"
FONT = "Arial"
thin = Side(style="thin", color="D9D9D9")
BORDER = Border(left=thin, right=thin, top=thin, bottom=thin)


def load(out: Path) -> list[Lead]:
    leads: list[Lead] = []
    for p in sorted(q for q in (out / "raw").glob("*.json") if not q.name.endswith(".collected.json")):
        leads += [Lead.from_dict(d) for d in json.loads(p.read_text())]
    return sort_leads(dedupe(leads))


def read_blocked(out: Path) -> list[list[str]]:
    p = out / "blocked_sites.csv"
    if not p.exists():
        return []
    rows, seen = [], set()
    with p.open() as f:
        r = csv.reader(f)
        header = next(r, None)
        for row in r:
            if len(row) == 4:  # older log format without "kind"
                row = [row[0], "blocked" if "unreachable" not in row[3] else "unreachable", row[1], row[2], row[3]]
            if row[2] in seen:
                continue
            seen.add(row[2])
            rows.append(row)
    return rows


# ------------------------------------------------------------------ Excel
def _header(ws, row, headers, widths=None):
    for i, h in enumerate(headers, 1):
        c = ws.cell(row=row, column=i, value=h)
        c.font = Font(name=FONT, bold=True, color="FFFFFF", size=10)
        c.fill = PatternFill("solid", fgColor=NAVY)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = BORDER
        if widths:
            ws.column_dimensions[get_column_letter(i)].width = widths[i - 1]
    ws.row_dimensions[row].height = 30


def _lead_sheet(wb, title, leads, table_name):
    ws = wb.create_sheet(title)
    _header(ws, 1, [c[0] for c in COLS], [c[1] for c in COLS])
    green = PatternFill("solid", fgColor="E2EFDA")
    for r, l in enumerate(leads, 2):
        for ci, (h, _, get) in enumerate(COLS, 1):
            v = get(l)
            c = ws.cell(row=r, column=ci, value=v if v != "" else None)
            c.font = Font(name=FONT, size=9)
            c.alignment = Alignment(vertical="top", wrap_text=h in ("Business Name", "Industry", "Address", "Notes", "Age Source"))
            if h == "Years in Business" and v is not None:
                c.number_format = "0.0"
            if h == "Website" and v and str(v).startswith("http"):
                c.hyperlink = v
                c.font = Font(name=FONT, size=9, color="0563C1", underline="single")
            if h == "Email" and v:
                c.hyperlink = f"mailto:{v}"
                c.font = Font(name=FONT, size=9, color="0563C1", underline="single")
        if l.target == "yes":
            for ci in range(1, len(COLS) + 1):
                ws.cell(row=r, column=ci).fill = green
    last = max(len(leads) + 1, 2)
    if leads:
        t = Table(displayName=table_name, ref=f"A1:{get_column_letter(len(COLS))}{last}")
        t.tableStyleInfo = TableStyleInfo(name="TableStyleLight9", showRowStripes=True)
        ws.add_table(t)
    ws.freeze_panes = "E2"
    return ws


def build_excel(leads, blocked, out: Path, interim: bool) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.sheet_view.showGridLines = False
    ws["A1"] = "Forefront - Small & Medium Business Lead List"
    ws["A1"].font = Font(name=FONT, size=18, bold=True, color=NAVY)
    ws["A2"] = ("Bellflower, Lakewood, Whittier, La Mirada and Long Beach, California  |  Generated "
                + date.today().strftime("%d %b %Y") + ("  |  INTERIM - collection still running" if interim else ""))
    ws["A2"].font = Font(name=FONT, size=10, italic=True, color="595959")

    hdr = ["City", "Total Leads", "Businesses", "Target = Yes", "Target = No", "Age Unknown", "With Email",
           "With Phone", "With Contact Name"]
    _header(ws, 4, hdr, [22, 13, 13, 13, 13, 13, 13, 13, 18])
    rng = "'All Leads'!$L:$L"
    for r, city in enumerate(CITIES, 5):
        ws.cell(row=r, column=1, value=city)
        ws.cell(row=r, column=2, value=f'=COUNTIFS({rng},A{r})')
        ws.cell(row=r, column=3, value=f'=COUNTIFS({rng},A{r},\'All Leads\'!$B:$B,"Business")')
        ws.cell(row=r, column=4, value=f'=COUNTIFS({rng},A{r},\'All Leads\'!$A:$A,"Yes")')
        ws.cell(row=r, column=5, value=f'=COUNTIFS({rng},A{r},\'All Leads\'!$A:$A,"No")')
        ws.cell(row=r, column=6, value=f'=COUNTIFS({rng},A{r},\'All Leads\'!$A:$A,"Unknown")')
        ws.cell(row=r, column=7, value=f'=COUNTIFS({rng},A{r},\'All Leads\'!$I:$I,"<>")')
        ws.cell(row=r, column=8, value=f'=COUNTIFS({rng},A{r},\'All Leads\'!$H:$H,"<>")')
        ws.cell(row=r, column=9, value=f'=COUNTIFS({rng},A{r},\'All Leads\'!$F:$F,"<>")')
    tr = 5 + len(CITIES)
    ws.cell(row=tr, column=1, value="Total")
    for col in range(2, 10):
        L = get_column_letter(col)
        ws.cell(row=tr, column=col, value=f"=SUM({L}5:{L}{tr - 1})")
    for r in range(5, tr + 1):
        for col in range(1, 10):
            c = ws.cell(row=r, column=col)
            c.font = Font(name=FONT, size=10, bold=(r == tr))
            c.border = BORDER
            c.alignment = Alignment(horizontal="left" if col == 1 else "center")
            if r == tr:
                c.fill = PatternFill("solid", fgColor="D9E1F2")

    notes = [
        ("How to read this workbook", True),
        ("Target = Yes: business is 1-4 years old based on the date in 'Age Source'. Rows are highlighted green.", False),
        ("Target = Unknown: no formation/opening date could be found. Adding a CA Secretary of State API key fills most of these in.", False),
        ("Organization Type: Business, Non-profit or Government (government offices and non-profits are listed last).", False),
        ("Lead Signal shows why a business is likely newer: New chamber member, Ribbon cutting, Grand opening, Member introduction.", False),
        ("Emails are only ones publicly listed on the chamber page or the business's own website - none are guessed.", False),
        ("Sheets: All Leads | Target (1-4 yrs) | one sheet per city | Blocked Sites | About This Data", False),
        ("Before outreach: follow CAN-SPAM for email and scrub phone numbers against the National Do Not Call Registry.", False),
    ]
    r = tr + 2
    for text, bold in notes:
        ws.cell(row=r, column=1, value=text).font = Font(name=FONT, size=10 if not bold else 12, bold=bold,
                                                          color=NAVY if bold else "000000")
        r += 1
    ws.column_dimensions["A"].width = 22

    _lead_sheet(wb, "All Leads", leads, "AllLeads")
    _lead_sheet(wb, "Target (1-4 yrs)", [l for l in leads if l.target == "yes"], "TargetLeads")
    for i, city in enumerate(CITIES):
        _lead_sheet(wb, city, [l for l in leads if l.city == city], f"City{i}")

    bs = wb.create_sheet("Blocked Sites")
    _header(bs, 1, ["Time (UTC)", "Kind", "Host", "URL", "Reason"], [22, 13, 34, 50, 60])
    for rr, row in enumerate(blocked, 2):
        for ci, v in enumerate(row, 1):
            c = bs.cell(row=rr, column=ci, value=v)
            c.font = Font(name=FONT, size=9)
    bs.freeze_panes = "A2"

    ab = wb.create_sheet("About This Data")
    ab.column_dimensions["A"].width = 24
    ab.column_dimensions["B"].width = 110
    rows = [
        ("Source", "What was used"),
        ("Long Beach", "business.lbchamber.com - member pages from the chamber sitemap, New Members RSS feed, ribbon cutting / grand opening events"),
        ("Whittier", "business.whittierchamber.com - same method as Long Beach"),
        ("La Mirada", "shoplamirada.com (chamber-run directory) + lamiradachamber.com New Members, Member Introductions and Ribbon Cutting pages. The chamber's /directory/ page shows no listings."),
        ("Bellflower", "bellflowerchamber.org member directory (one page per category)"),
        ("Lakewood", "The Greater Lakewood Chamber closed in 2026; used the City of Lakewood 'New and notable Lakewood businesses' stories"),
        ("Business age", "1) CA Secretary of State formation date (when API key set)  2) 'since/established YYYY' stated by the business  3) date of ribbon cutting / opening post"),
        ("Duplicates", "Merged on business name + phone number"),
        ("Collection rules", "robots.txt obeyed on every site; 2-3 second pause between requests; sites that blocked access were logged (Blocked Sites sheet) and skipped"),
    ]
    _header(ab, 1, list(rows[0]))
    for rr, (a, b) in enumerate(rows[1:], 2):
        ab.cell(row=rr, column=1, value=a).font = Font(name=FONT, size=10, bold=True)
        c = ab.cell(row=rr, column=2, value=b)
        c.font = Font(name=FONT, size=10)
        c.alignment = Alignment(wrap_text=True, vertical="top")

    path = out / "Forefront_Leads.xlsx"
    wb.save(path)
    return path


# ------------------------------------------------------------------ PDF
def build_pdf(leads, blocked, out: Path, interim: bool) -> Path:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table as T,
                                    TableStyle)

    navy = colors.HexColor("#" + NAVY)
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=navy, fontSize=22, alignment=0, spaceAfter=4)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=navy, fontSize=15, spaceBefore=4, spaceAfter=6)
    body = ParagraphStyle("body", parent=ss["Normal"], fontSize=9.5, leading=13)
    small = ParagraphStyle("small", parent=ss["Normal"], fontSize=7, leading=8.5)
    smallb = ParagraphStyle("smallb", parent=small, fontName="Helvetica-Bold", textColor=colors.white)
    muted = ParagraphStyle("muted", parent=body, textColor=colors.HexColor("#595959"), fontSize=9)

    def P(t, st=small):
        return Paragraph(escape(str(t or "")), st)

    path = out / "Forefront_Leads.pdf"
    doc = SimpleDocTemplate(str(path), pagesize=landscape(letter), leftMargin=0.4 * inch, rightMargin=0.4 * inch,
                            topMargin=0.45 * inch, bottomMargin=0.5 * inch,
                            title="Forefront - SMB Lead List", author="Forefront")

    def footer(c, d):
        c.saveState()
        c.setFont("Helvetica", 7.5)
        c.setFillColor(colors.HexColor("#7F7F7F"))
        c.drawString(0.4 * inch, 0.3 * inch, "Forefront - SMB Lead List  |  " + date.today().strftime("%d %b %Y")
                     + ("  |  INTERIM" if interim else ""))
        c.drawRightString(landscape(letter)[0] - 0.4 * inch, 0.3 * inch, f"Page {d.page}")
        c.restoreState()

    story = [Paragraph("Forefront - Small &amp; Medium Business Lead List", h1),
             Paragraph("Bellflower, Lakewood, Whittier, La Mirada and Long Beach, California  |  "
                       + date.today().strftime("%d %B %Y")
                       + ("  |  <b>INTERIM - collection still running</b>" if interim else ""), muted),
             Spacer(1, 14)]

    # summary table
    hdr = ["City", "Total Leads", "Businesses", "Target = Yes", "Target = No", "Age Unknown", "With Email",
           "With Phone", "With Contact"]
    data = [hdr]
    tot = [0] * 8
    for city in CITIES:
        g = [l for l in leads if l.city == city]
        vals = [len(g), sum(l.org_type == "Business" for l in g), sum(l.target == "yes" for l in g), sum(l.target == "no" for l in g),
                sum(l.target == "unknown" for l in g), sum(bool(l.email) for l in g),
                sum(bool(l.phone) for l in g), sum(bool(l.contact_name) for l in g)]
        tot = [a + b for a, b in zip(tot, vals)]
        data.append([city] + vals)
    data.append(["Total"] + tot)
    st = T(data, colWidths=[1.6 * inch] + [0.95 * inch] * 8)
    st.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), navy), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 9.5),
        ("ALIGN", (1, 0), (-1, -1), "CENTER"), ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#BFBFBF")),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#D9E1F2")), ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, colors.HexColor("#F2F2F2")]),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story += [Paragraph("Summary", h2), st, Spacer(1, 14), Paragraph("How to read this report", h2)]
    for t in [
        "<b>Target</b> = Yes when the business is 1-4 years old, based on its formation or opening date. "
        "<b>Unknown</b> means no date could be found (a free CA Secretary of State API key fills most of these in).",
        "Government offices and non-profits are labelled [Government] / [Non-profit] and listed after businesses.",
        "<b>Signal</b> shows why a business is likely newer: new chamber member, ribbon cutting, grand opening or member introduction.",
        "Emails are only those publicly listed on the chamber page or the business's own website - none are guessed.",
        "Lakewood: the Greater Lakewood Chamber closed in 2026, so City of Lakewood business news is used. "
        "La Mirada: the chamber directory page is empty, so its chamber-run shoplamirada.com directory is used.",
        "Full details (address, age source, source links) are in the Excel workbook. "
        "Before outreach, follow CAN-SPAM and scrub numbers against the National Do Not Call Registry.",
    ]:
        story.append(Paragraph("&bull; " + t, body))

    widths = [1.85, 1.3, 1.2, 0.9, 1.75, 1.55, 0.85, 0.8]  # inches, total 10.2
    head = ["Business", "Industry", "Contact", "Phone", "Email", "Website", "Signal", "Target (yrs)"]

    def city_table(rows):
        data = [[Paragraph(h, smallb) for h in head]]
        yes_rows = []
        for i, l in enumerate(rows, 1):
            tgt = TARGET_LABEL.get(l.target, l.target)
            if l.years_in_business is not None:
                tgt += f" ({l.years_in_business:.1f})"
            contact = l.contact_name + (f", {l.contact_title}" if l.contact_title else "")
            web = (l.website or "").replace("https://", "").replace("http://", "").rstrip("/")
            name = l.business_name + (f" [{l.org_type}]" if l.org_type and l.org_type != "Business" else "")
            data.append([P(name), P(l.industry), P(contact), P(l.phone), P(l.email), P(web),
                         P(SIGNAL_LABEL.get(l.lead_signal, "")), P(tgt)])
            if l.target == "yes":
                yes_rows.append(i)
        t = T(data, colWidths=[w * inch for w in widths], repeatRows=1)
        style = [
            ("BACKGROUND", (0, 0), (-1, 0), navy), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#D0D0D0")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F5F7FA")]),
            ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
            ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ]
        for i in yes_rows:
            style.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#E2EFDA")))
        t.setStyle(TableStyle(style))
        return t

    targets = [l for l in leads if l.target == "yes"]
    if targets:
        story += [PageBreak(), Paragraph(f"Priority: Target Businesses (1-4 years) - {len(targets)}", h2),
                  city_table(targets)]
    for city in CITIES:
        rows = [l for l in leads if l.city == city]
        if not rows:
            continue
        story += [PageBreak(), Paragraph(f"{city} - {len(rows)} businesses", h2), city_table(rows)]

    if blocked:
        story += [PageBreak(), Paragraph("Sites skipped (blocked or unreachable)", h2)]
        data = [[Paragraph(h, smallb) for h in ["Kind", "Host", "Reason"]]]
        data += [[P(r[1]), P(r[2]), P(r[4])] for r in blocked]
        t = T(data, colWidths=[1.0 * inch, 3.2 * inch, 5.9 * inch], repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), navy),
                               ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#D0D0D0")),
                               ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F5F7FA")])]))
        story.append(t)

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="output")
    ap.add_argument("--interim", action="store_true", help="mark the files as interim (collection still running)")
    a = ap.parse_args()
    out = Path(a.out)
    leads = load(out)
    blocked = read_blocked(out)
    x = build_excel(leads, blocked, out, a.interim)
    p = build_pdf(leads, blocked, out, a.interim)
    print(f"{len(leads)} leads -> {x} and {p}")


if __name__ == "__main__":
    main()
