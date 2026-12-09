#!/usr/bin/env python3
"""Prospect list for Forefront's own outsourcing services (call answering, customer support,
appointment setting, lead generation, back office), built from the collected chamber leads -
no new scraping.

  python outsourcing_list.py [--data output_final] [--company Forefront]

Writes <data>/Forefront_Outsourcing_Prospects.xlsx and .pdf.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.table import Table, TableStyleInfo

from call_list import BORDER, CHAIN_RE, FONT, NAVY, _hdr, why_now
from leadgen.models import Lead
from leadgen.output import dedupe, sort_leads

# --------------------------------------------------------------------------- segments
# (segment, fit tier, regex on industry + name, services to offer, pain point / opener)
# Order matters: the first match wins, so specific segments come before broad ones.
SEGMENTS = [
    ("Insurance Agencies", "A",
     r"insur|farmers agent|allstate|state farm",
     "Inbound answering, quote follow-up calls, renewal reminders, policy-change admin, lead qualification",
     "How many quote requests go cold because nobody calls back within the hour?"),
    ("Legal & Accounting", "A",
     r"attorney|law\b|law firm|legal|account|\bcpa\b|tax|bookkeep|notary|escrow",
     "24/7 intake line, appointment setting, client reminders, document chasing, tax-season overflow",
     "When a new client calls after hours or while you're in court, who picks up?"),
    ("Medical, Dental & Clinics", "A",
     r"dental|dentist|orthodont|medical|chiropract|clinic|health care|therap|counsel|optometr|physician|"
     r"acupunct|veterinar|mental health|physical therapy",
     "Appointment booking & reminders, no-show recall, insurance verification, billing follow-up (HIPAA-trained agents)",
     "How many hours a week does the front desk spend on reminder calls and insurance checks?"),
    ("Real Estate & Property Management", "A",
     r"real estate|realty|realtor|property manage|property mg|apartment|leasing|mortgage broker|escrow",
     "Tenant & maintenance hotline, showing scheduling, lead follow-up, rent reminders, listing admin",
     "Who answers tenant maintenance calls at night and on weekends?"),
    ("Home Services & Trades", "A",
     r"contract|construct|roof|plumb|electric|electr|hvac|heating|\bair\b|paint|concrete|remodel|builder|landscap|"
     r"handyman|window|solar|floor|insulation|pest|clean|janitor|restoration|locksmith|alarm|security|pool|"
     r"moving|junk|water damage|carpet",
     "Missed-call answering & job booking, dispatch, estimate follow-up, review requests",
     "When you're on a job and the phone rings, how many of those calls become jobs?"),
    ("Auto Services", "B",
     r"auto|towing|tow\b|smog|collision|body shop|car wash|detail|tire|mechanic|dealer",
     "Service booking, maintenance reminders, estimate follow-up, review requests",
     "Do you call customers back when their next service is due?"),
    ("Home Care & Senior Services", "B",
     r"home care|caregiv|senior|assisted living|hospice|home health|in-home",
     "24/7 family line, caregiver scheduling, intake calls, recruitment screening calls",
     "Who takes calls from families at 9 pm when a shift falls through?"),
    ("Staffing, Marketing & B2B Services", "B",
     r"staffing|recruit|human resources|marketing|advertis|consult|it services|technology|software|"
     r"telecom|printing|design|web|media|business services|event",
     "Outbound lead generation & appointment setting, candidate screening, customer support, data entry",
     "How many sales meetings a month would you like your team to have booked for them?"),
    ("Beauty, Wellness & Fitness", "B",
     r"salon|beauty|spa\b|barber|nail|massage|fitness|gym|yoga|pilates|stretch|wellness|lash|brow|esthetic|"
     r"martial arts|dance",
     "Booking line, membership renewals, win-back calls to lapsed clients, review requests",
     "How many clients haven't been back in 90 days - and has anyone called them?"),
    ("Transport & Logistics", "B",
     r"truck|freight|logistic|transport|shipping|courier|delivery|stevedor|limo|charter",
     "Dispatch support, shipment tracking line, customer service, back-office billing & data entry",
     "How much of your dispatchers' day goes on 'where is my delivery?' calls?"),
    ("Retail & E-commerce", "C",
     r"retail|shop|store|boutique|clothing|florist|gift|jewel|furniture|appliance|hardware|bicycle|bike|"
     r"music|vintage|e-?commerce|online",
     "Customer support by phone, chat & email, order status & returns, product listings",
     "Who answers customer emails and DMs about orders on weekends?"),
    ("Hospitality, Food & Entertainment", "C",
     r"hotel|motel|\binn\b|restaurant|food|cafe|café|coffee|bakery|catering|brew|\bbar\b|grill|"
     r"entertainment|venue|event|bowling|recreation",
     "Reservations & catering enquiries line, event booking, online order support, review management",
     "How many catering or event enquiries come in while the team is busy serving?"),
    ("Non-profits & Associations", "C",
     r"non-?profit|foundation|association|charit|club|church|ministr|organization|community",
     "Donor & member calls, renewal campaigns, event registration, volunteer coordination",
     "Who calls lapsed donors or members to renew?"),
]
SEGMENT_RES = [(n, t, re.compile(rx, re.I), s, q) for n, t, rx, s, q in SEGMENTS]
OTHER = ("Other Small Business", "C",
         "Call answering & overflow, customer support, appointment setting, admin / data entry",
         "Which calls or admin tasks take up time your team would rather spend on the business?")

# --------------------------------------------------------------------------- exclusions
COMPETITOR = re.compile(r"call cent|answering service|\bbpo\b|outsourc|virtual assistant|contact cent|telemarket|"
                        r"virtual receptionist", re.I)
FINANCIAL = re.compile(r"\bbank\b|banking|bancorp|credit union|savings and loan|private bank", re.I)
SCHOOL = re.compile(r"school|universit|college|academy|district", re.I)

OUTCOMES = ["No answer", "Left voicemail", "Gatekeeper - call back", "Not interested", "Send info by email",
            "Call back later", "Meeting booked", "Proposal sent", "Trial agreed", "Wrong number", "Do not call"]


def segment(l: Lead):
    text = f"{l.industry} {l.business_name}"
    for name, tier, rx, svc, q in SEGMENT_RES:
        if rx.search(text):
            return name, tier, svc, q
    return OTHER


def score(l: Lead, tier: str) -> int:
    s = {"A": 30, "B": 18, "C": 6}[tier]
    if l.target == "yes":
        s += 25  # young, growing business - short on staff
    elif l.years_in_business is not None and l.years_in_business <= 6:
        s += 10
    if l.lead_signal in ("new_member", "ribbon_cutting", "grand_opening", "member_intro"):
        s += 20
    if l.contact_name:
        s += 10
    if l.email:
        s += 8  # can follow up the call with an email
    if l.website:
        s += 4
    return s


def priority(sc: int) -> str:
    return "1 - Call first" if sc >= 55 else ("2 - Call next" if sc >= 38 else "3 - Later")


def build(data_dir: Path):
    leads: list[Lead] = []
    for p in sorted(q for q in (data_dir / "raw").glob("*.json") if not q.name.endswith(".collected.json")):
        leads += [Lead.from_dict(d) for d in json.loads(p.read_text())]
    leads = sort_leads(dedupe(leads))
    dom = Counter(urlsplit(l.website).hostname.removeprefix("www.") for l in leads
                  if l.website and urlsplit(l.website).hostname)
    keep, excluded = [], []
    for l in leads:
        host = (urlsplit(l.website).hostname or "").removeprefix("www.") if l.website else ""
        text = f"{l.business_name} {l.industry}"
        reason = ""
        if l.org_type == "Government":
            reason = "Government (public procurement, not a cold-call sale)"
        elif COMPETITOR.search(text):
            reason = "Call center / outsourcing company (competitor)"
        elif FINANCIAL.search(text):
            reason = "Bank / credit union branch (decided at head office)"
        elif SCHOOL.search(text):
            reason = "School / college (district or board procurement)"
        elif CHAIN_RE.search(l.business_name):
            reason = "National chain or large company (decided at head office)"
        elif host and dom[host] >= 3:
            reason = "Multi-branch company (same website on 3+ listings)"
        elif not l.phone:
            reason = "No phone number listed"
        if reason:
            excluded.append((l, reason))
            continue
        seg, tier, svc, q = segment(l)
        if l.org_type == "Non-profit" and seg not in ("Medical, Dental & Clinics", "Home Care & Senior Services"):
            seg, tier, _, svc, q = next(s for s in SEGMENTS if s[0] == "Non-profits & Associations")
        sc = score(l, tier)
        keep.append({"lead": l, "segment": seg, "tier": tier, "services": svc, "opener": q, "score": sc,
                     "priority": priority(sc), "why": why_now(l)})
    keep.sort(key=lambda r: (-r["score"], r["lead"].city, r["lead"].business_name.lower()))
    return keep, excluded


# --------------------------------------------------------------------------- Excel
def write_excel(rows, excluded, out: Path, company: str) -> Path:
    wb = Workbook()
    cl = wb.active
    cl.title = "Prospects"
    cols = [("#", 5), ("Priority", 13), ("Business Name", 32), ("Contact Name", 20), ("Contact Title", 18),
            ("Phone", 15), ("Email", 30), ("Segment", 24), ("Services to Offer", 48), ("Opening Question", 46),
            ("Why Now", 24), ("Industry (chamber)", 24), ("Address", 36), ("City", 12), ("Website", 30),
            ("Call Date", 11), ("Outcome", 20), ("Follow-up Date", 12), ("Call Notes", 36), ("Source", 40)]
    _hdr(cl, 1, [c[0] for c in cols], [c[1] for c in cols])
    fills = {"1": PatternFill("solid", fgColor="E2EFDA"), "2": PatternFill("solid", fgColor="FFF2CC")}
    for r, row in enumerate(rows, 2):
        l = row["lead"]
        vals = [r - 1, row["priority"], l.business_name, l.contact_name, l.contact_title, l.phone, l.email,
                row["segment"], row["services"], row["opener"], row["why"], l.industry, l.address, l.city,
                l.website, None, None, None, None, l.source_url.split(" | ")[0]]
        for ci, v in enumerate(vals, 1):
            c = cl.cell(row=r, column=ci, value=v if v != "" else None)
            c.font = Font(name=FONT, size=9)
            c.alignment = Alignment(vertical="top", wrap_text=ci in (3, 9, 10, 11, 12, 13, 19))
            if ci in (16, 18):
                c.number_format = "dd-mmm-yy"
        if l.email:
            cl.cell(row=r, column=7).hyperlink = f"mailto:{l.email}"
            cl.cell(row=r, column=7).font = Font(name=FONT, size=9, color="0563C1", underline="single")
        if l.website and l.website.startswith("http"):
            cl.cell(row=r, column=15).hyperlink = l.website
            cl.cell(row=r, column=15).font = Font(name=FONT, size=9, color="0563C1", underline="single")
        f = fills.get(row["priority"][0])
        if f:
            for ci in range(1, 5):
                cl.cell(row=r, column=ci).fill = f
        for ci in range(16, 20):
            cl.cell(row=r, column=ci).fill = PatternFill("solid", fgColor="FFFFE0")
    last = len(rows) + 1
    t = Table(displayName="Prospects", ref=f"A1:{get_column_letter(len(cols))}{last}")
    t.tableStyleInfo = TableStyleInfo(name="TableStyleLight1", showRowStripes=False)
    cl.add_table(t)
    dv = DataValidation(type="list", formula1='"' + ",".join(OUTCOMES) + '"', allow_blank=True)
    cl.add_data_validation(dv)
    dv.add(f"Q2:Q{last}")
    cl.freeze_panes = "D2"

    ws = wb.create_sheet("Summary", 0)
    ws.sheet_view.showGridLines = False
    ws["A1"] = f"{company} - Outsourcing Sales Prospects"
    ws["A1"].font = Font(name=FONT, size=18, bold=True, color=NAVY)
    ws["A2"] = ("Small businesses in Long Beach, Whittier, La Mirada, Bellflower and Lakewood, CA  |  "
                + date.today().strftime("%d %b %Y"))
    ws["A2"].font = Font(name=FONT, size=10, italic=True, color="595959")
    hdr = ["Segment", "Prospects", "Priority 1", "Priority 2", "Priority 3", "With Contact Name", "With Email",
           "Called", "Meetings Booked", "Proposals Sent"]
    _hdr(ws, 4, hdr, [36, 11, 11, 11, 11, 14, 11, 10, 13, 13])
    segs = [s[0] for s in SEGMENTS] + [OTHER[0]]
    R = "'Prospects'!"
    for i, sname in enumerate(segs):
        r = 5 + i
        ws.cell(row=r, column=1, value=sname)
        ws.cell(row=r, column=2, value=f'=COUNTIFS({R}$H:$H,$A{r})')
        for col, p in ((3, "1 - Call first"), (4, "2 - Call next"), (5, "3 - Later")):
            ws.cell(row=r, column=col, value=f'=COUNTIFS({R}$H:$H,$A{r},{R}$B:$B,"{p}")')
        ws.cell(row=r, column=6, value=f'=COUNTIFS({R}$H:$H,$A{r},{R}$D:$D,"<>")')
        ws.cell(row=r, column=7, value=f'=COUNTIFS({R}$H:$H,$A{r},{R}$G:$G,"<>")')
        ws.cell(row=r, column=8, value=f'=COUNTIFS({R}$H:$H,$A{r},{R}$Q:$Q,"<>")')
        ws.cell(row=r, column=9, value=f'=COUNTIFS({R}$H:$H,$A{r},{R}$Q:$Q,"Meeting booked")')
        ws.cell(row=r, column=10, value=f'=COUNTIFS({R}$H:$H,$A{r},{R}$Q:$Q,"Proposal sent")')
    tr = 5 + len(segs)
    ws.cell(row=tr, column=1, value="Total")
    for col in range(2, 11):
        L = get_column_letter(col)
        ws.cell(row=tr, column=col, value=f"=SUM({L}5:{L}{tr - 1})")
    for r in range(5, tr + 1):
        for col in range(1, 11):
            c = ws.cell(row=r, column=col)
            c.font = Font(name=FONT, size=10, bold=(r == tr))
            c.border = BORDER
            c.alignment = Alignment(horizontal="left" if col == 1 else "center")
            if r == tr:
                c.fill = PatternFill("solid", fgColor="D9E1F2")
    notes = [
        ("How to use", True),
        ("1. Work the 'Prospects' tab top to bottom - sorted best-first (green = Priority 1, yellow = Priority 2).", False),
        ("2. Each row shows the services that fit that business and an opening question about a real pain point.", False),
        ("3. Aim for a short discovery meeting, not a sale on the first call. Offer a free trial week or a missed-call audit.", False),
        ("4. Log every call in the yellow columns (Outcome is a drop-down). This summary updates itself.", False),
        ("Before calling", True),
        ("- Call in US Pacific business hours (Egypt is 10 hours ahead: 9 am PT = 7 pm Cairo).", False),
        ("- Dial manually and show a real, callable US caller ID. Honor every 'do not call' request at once and keep an internal DNC list.", False),
        ("- Some listed numbers are owners' mobiles - scrub against the National Do Not Call Registry before calling.", False),
        ("- California requires everyone's consent before a call is recorded - ask first if you record.", False),
        ("- Medical/dental clients will need a HIPAA Business Associate Agreement before agents handle patient data.", False),
        ("- Removed: government, schools, banks, national chains, other call centers and listings without a phone - see 'Excluded'.", False),
    ]
    r = tr + 2
    for text, bold in notes:
        c = ws.cell(row=r, column=1, value=text)
        c.font = Font(name=FONT, size=12 if bold else 10, bold=bold, color=NAVY if bold else "000000")
        r += 1

    pg = wb.create_sheet("Pitch Guide")
    _hdr(pg, 1, ["Segment", "Fit", "Services to Offer", "Opening Question"], [34, 7, 64, 66])
    for i, (n, t, _, s, q) in enumerate(SEGMENTS + [(OTHER[0], OTHER[1], None, OTHER[2], OTHER[3])], 2):
        for ci, v in enumerate([n, t, s, q], 1):
            c = pg.cell(row=i, column=ci, value=v)
            c.font = Font(name=FONT, size=10, bold=(ci == 1))
            c.alignment = Alignment(wrap_text=True, vertical="top")
    r = len(SEGMENTS) + 4
    pg.cell(row=r, column=1, value="Value points for every call").font = Font(name=FONT, size=12, bold=True, color=NAVY)
    for j, txt in enumerate([
        "Never miss a call: every missed call is a customer who rings the next business on Google.",
        "Cover evenings, weekends and overflow without hiring, training or paying benefits.",
        "Trained, fluent English-speaking agents working US hours, at a fraction of a local hire's cost.",
        "Start small: one service (e.g. missed-call answering) for a trial week, then grow.",
        "Clear weekly reports: calls answered, bookings made, leads passed on.",
    ], r + 1):
        pg.cell(row=j, column=1, value="- " + txt).font = Font(name=FONT, size=10)

    ex = wb.create_sheet("Excluded")
    _hdr(ex, 1, ["Business Name", "Reason Excluded", "Phone", "City", "Industry"], [40, 52, 15, 12, 30])
    for i, (l, why) in enumerate(excluded, 2):
        for ci, v in enumerate([l.business_name, why, l.phone, l.city, l.industry], 1):
            ex.cell(row=i, column=ci, value=v or None).font = Font(name=FONT, size=9)
    ex.freeze_panes = "A2"

    path = out / f"{company}_Outsourcing_Prospects.xlsx"
    wb.save(path)
    return path


# --------------------------------------------------------------------------- PDF
def write_pdf(rows, excluded, out: Path, company: str) -> Path:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table as T, TableStyle

    navy = colors.HexColor("#" + NAVY)
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=navy, fontSize=22, alignment=0, spaceAfter=4)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=navy, fontSize=15, spaceBefore=4, spaceAfter=6)
    body = ParagraphStyle("b", parent=ss["Normal"], fontSize=9.5, leading=13)
    muted = ParagraphStyle("m", parent=body, textColor=colors.HexColor("#595959"))
    small = ParagraphStyle("s", parent=ss["Normal"], fontSize=7, leading=8.5)
    smallb = ParagraphStyle("sb", parent=small, fontName="Helvetica-Bold", textColor=colors.white)

    def P(t, st=small):
        return Paragraph(escape(str(t or "")), st)

    path = out / f"{company}_Outsourcing_Prospects.pdf"
    doc = SimpleDocTemplate(str(path), pagesize=landscape(letter), leftMargin=0.4 * inch, rightMargin=0.4 * inch,
                            topMargin=0.45 * inch, bottomMargin=0.5 * inch, title=f"{company} Outsourcing Prospects")

    def footer(c, d):
        c.saveState()
        c.setFont("Helvetica", 7.5)
        c.setFillColor(colors.HexColor("#7F7F7F"))
        c.drawString(0.4 * inch, 0.3 * inch, f"{company} outsourcing prospects  |  " + date.today().strftime("%d %b %Y"))
        c.drawRightString(landscape(letter)[0] - 0.4 * inch, 0.3 * inch, f"Page {d.page}")
        c.restoreState()

    segs = [s[0] for s in SEGMENTS] + [OTHER[0]]
    story = [Paragraph(f"{escape(company)} - Outsourcing Sales Prospects", h1),
             Paragraph("Small businesses in Long Beach, Whittier, La Mirada, Bellflower and Lakewood, California  |  "
                       + date.today().strftime("%d %B %Y"), muted), Spacer(1, 10)]
    data = [["Segment", "Prospects", "Priority 1", "Priority 2", "Priority 3", "With Contact", "With Email"]]
    tot = [0] * 6
    for sname in segs:
        g = [r for r in rows if r["segment"] == sname]
        v = [len(g)] + [sum(r["priority"][0] == k for r in g) for k in "123"] + \
            [sum(bool(r["lead"].contact_name) for r in g), sum(bool(r["lead"].email) for r in g)]
        tot = [a + b for a, b in zip(tot, v)]
        data.append([sname] + v)
    data.append(["Total"] + tot)
    st = T(data, colWidths=[2.8 * inch] + [1.0 * inch] * 6)
    st.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), navy), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ALIGN", (1, 0), (-1, -1), "CENTER"), ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#BFBFBF")),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#D9E1F2")), ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, colors.HexColor("#F2F2F2")]),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    story += [Paragraph("Summary", h2), st, PageBreak(), Paragraph("Pitch guide", h2)]
    pdata = [[Paragraph(h, smallb) for h in ("Segment", "Services to Offer", "Opening Question")]]
    for n, _, _, s, q in SEGMENTS + [(OTHER[0], None, None, OTHER[2], OTHER[3])]:
        pdata.append([Paragraph(f"<b>{escape(n)}</b>", small), P(s), P(q)])
    pt = T(pdata, colWidths=[2.2 * inch, 4.2 * inch, 3.8 * inch], repeatRows=1)
    pt.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), navy), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#D0D0D0")),
                            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F5F7FA")])]))
    story += [pt, Spacer(1, 10), Paragraph("Before calling", h2)]
    for t in [
        "Work the list in priority order. <b>Priority 1</b> = phone-heavy businesses (insurance, legal, medical, "
        "property, trades) that are new or growing; <b>Priority 2</b> = good fit or a named contact; <b>Priority 3</b> = the rest.",
        "Goal of the first call: a 15-minute discovery meeting or a free trial week, not a full sale.",
        "Call in US Pacific business hours: 9 am-5 pm PT is 7 pm-3 am Cairo time.",
        "Dial manually, show a real callable US caller ID, honor every request not to be called, and scrub mobiles "
        "against the National Do Not Call Registry. California requires consent before recording a call.",
        "Medical and dental clients will need a HIPAA Business Associate Agreement before agents handle patient data.",
        f"Removed: government, schools, banks, national chains, other call centers and listings without a phone "
        f"({len(excluded)} in total - see the Excel 'Excluded' tab). Log calls in the Excel file.",
    ]:
        story.append(Paragraph("&bull; " + t, body))

    head = ["#", "Business / Contact", "Phone", "Email", "Segment", "Services to Offer", "Why Now", "City",
            "Outcome / Notes"]
    widths = [0.3, 2.0, 0.9, 1.6, 1.15, 2.1, 0.95, 0.7, 0.9]

    def table(chunk, start):
        d = [[Paragraph(h, smallb) for h in head]]
        for i, r in enumerate(chunk, start):
            l = r["lead"]
            who = f"<b>{escape(l.business_name)}</b>"
            if l.contact_name:
                who += "<br/>" + escape(l.contact_name + (f", {l.contact_title}" if l.contact_title else ""))
            d.append([P(i), Paragraph(who, small), P(l.phone), P(l.email), P(r["segment"]), P(r["services"]),
                      P(r["why"]), P(l.city), P("")])
        t = T(d, colWidths=[w * inch for w in widths], repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), navy), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#D0D0D0")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F5F7FA")]),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]))
        return t

    n = 1
    for label in ("1 - Call first", "2 - Call next", "3 - Later"):
        group = [r for r in rows if r["priority"] == label]
        if group:
            story += [PageBreak(), Paragraph(f"Priority {label} - {len(group)} businesses", h2), table(group, n)]
            n += len(group)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="output_final")
    ap.add_argument("--company", default="Forefront")
    a = ap.parse_args()
    out = Path(a.data)
    rows, excluded = build(out)
    x = write_excel(rows, excluded, out, a.company)
    p = write_pdf(rows, excluded, out, a.company)
    print(f"{len(rows)} prospects ({dict(Counter(r['priority'] for r in rows))}), {len(excluded)} excluded -> {x}, {p}")
    print(dict(Counter(r["segment"] for r in rows)))
    print(dict(Counter(why for _, why in excluded)))


if __name__ == "__main__":
    main()
