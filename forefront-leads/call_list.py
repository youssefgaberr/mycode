#!/usr/bin/env python3
"""Commercial-insurance call list (for a licensed insurance agent) built from the
collected chamber leads - no new scraping.

  python call_list.py [--data output_final] [--agent "Mr. Maher"]

Writes <data>/Maher_Call_List.xlsx and <data>/Maher_Call_List.pdf.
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
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.table import Table, TableStyleInfo

from leadgen.models import Lead
from leadgen.output import dedupe, sort_leads

# --------------------------------------------------------------------------- segments
# (segment, need tier, regex on industry + name, what to pitch)
SEGMENTS = [
    ("Contractors & Trades", "A",
     r"contract|construct|roof|plumb|electric|hvac|heating|\bair\b|paint|concrete|remodel|builder|landscap|"
     r"handyman|window|solar|floor|insulation|marble|tile|fenc|glass|welding|masonry|drywall",
     "General liability, workers' comp, commercial auto, contractor's bond, tools & equipment"),
    ("Auto, Towing & Transport", "A",
     r"auto|towing|tow\b|smog|collision|body shop|car wash|detail|truck|freight|logistic|transport|moving|"
     r"shipping|limo|charter bus|courier|delivery|stevedor|tire|mechanic",
     "Commercial auto, garage/garagekeepers liability, cargo, workers' comp"),
    ("Restaurants & Food", "A",
     r"restaurant|food|cafe|café|coffee|bakery|pizza|taco|grill|\bbar\b|brew|catering|cuisine|deli|burger|"
     r"bistro|kitchen|\bpho\b|sushi|\btea\b|boba|dessert|ice cream|juice|wine|beer|pub\b|eatery|bbq|salsa",
     "Business owner's policy (BOP), liquor liability, workers' comp, food spoilage, commercial auto for delivery"),
    ("Beauty, Wellness & Fitness", "A",
     r"salon|beauty|spa\b|barber|nail|massage|fitness|gym|yoga|pilates|stretch|wellness|tattoo|lash|brow|"
     r"esthetic|skin|martial arts|dance",
     "Professional liability, BOP, workers' comp"),
    ("Cleaning, Pest & Home Services", "A",
     r"clean|janitor|pest|restoration|locksmith|alarm|security|organiz|maid|carpet|pool|junk|water damage|"
     r"home care|caregiv|senior care|home health",
     "General liability, workers' comp, janitorial/fidelity bond, commercial auto"),
    ("Medical & Dental", "B",
     r"dental|dentist|orthodont|medical|chiropract|clinic|health care|therapy|therap|counsel|optometr|"
     r"physician|pharmacy|acupunct|veterinar|pet care|animal",
     "Professional/malpractice liability, BOP, cyber liability, workers' comp"),
    ("Professional Services", "B",
     r"attorney|law\b|legal|account|cpa|tax|bookkeep|consult|marketing|advertis|architect|engineer|design|"
     r"it services|technology|software|staffing|human resources|real estate|property manage|realty|realtor|"
     r"photograph|video|event|printing|notary|escrow|appraisal|travel|media|web",
     "Errors & omissions (professional liability), cyber liability, BOP, workers' comp"),
    ("Retail & Shops", "B",
     r"retail|shop|store|boutique|clothing|florist|gift|jewel|pawn|market|liquor|furniture|appliance|"
     r"hardware|bicycle|bike|music|vintage|thrift|smoke|vape|toy|book",
     "BOP (property + general liability), product liability, workers' comp, crime/theft"),
    ("Hospitality & Entertainment", "B",
     r"hotel|motel|\binn\b|entertainment|venue|attraction|recreation|bowling|arcade|theat|amusement",
     "General liability, liquor liability, property, workers' comp, event liability"),
]
SEGMENT_RES = [(n, t, re.compile(rx, re.I), p) for n, t, rx, p in SEGMENTS]
OTHER = ("Other Small Business", "C", None, "BOP, general liability, workers' comp - ask what coverage they have now")

# --------------------------------------------------------------------------- exclusions
COMPETITOR = re.compile(r"insur|farmers agent|allstate|state farm|\bagency\b.*insur|benefits? (broker|agency)|"
                        r"\bmassmutual\b|new york life|northwestern mutual|modern woodmen|primerica|aflac", re.I)
FINANCIAL = re.compile(r"\bbank\b|banking|credit union|savings and loan|bancorp|financial services|wealth management|"
                       r"investment|mortgage lend|private bank", re.I)
CHAINS = [
    "starbucks", "chick-fil-a", "mcdonald", "burger king", "in-n-out", "popeyes", "little caesars", "carl's jr",
    "carl’s jr", "jack in the box", "taco bell", "subway", "panda express", "raising cane", "chuck e. cheese",
    "cold stone", "buffalo wild wings", "ihop", "denny's", "target", "walmart", "costco", "ross dress", "grocery outlet",
    "stater bros", "albertsons", "vons", "ralphs", "cvs", "walgreens", "rite aid", "24 hour fitness", "ashley furniture",
    "cintas", "bank of america", "wells fargo", "chase", "j.p. morgan", "jpmorgan", "boeing", "ups store", "fedex",
    "at&t", "verizon", "t-mobile", "frontier", "spectrum", "charter communications", "kaiser", "memorialcare",
    "dignity health", "humana", "scan health", "automobile club", "aaa", "home depot", "lowe's", "best buy", "petco",
    "petsmart", "aldi", "trader joe", "smart & final", "sprouts", "99 cents", "dollar tree", "marshalls", "tj maxx",
    "staples", "office depot", "enterprise rent", "hertz", "gelson", "food 4 less", "el super", "superior grocers",
    "northgate", "jersey mike", "chipotle", "wingstop", "el pollo loco", "del taco", "wendy's", "arby's",
    "dunkin", "baskin", "jamba", "yogurtland", "panera", "olive garden", "red robin", "applebee", "bj's restaurant",
    "cheesecake factory", "souplantation", "pieology", "blaze pizza", "mod pizza", "domino", "pizza hut",
    "papa john", "habit burger", "five guys", "shake shack", "the coffee bean", "peet's", "golden corral",
    "planet fitness", "la fitness", "orangetheory", "crunch fitness", "great clips", "supercuts", "sport clips",
    "aecom", "noresco", "willdan", "centrio", "cintas", "adobe", "amazon", "google", "microsoft", "southern california edison",
    "socalgas", "southern california gas", "republic services", "waste management", "edco", "coldwell banker",
    "re/max", "keller williams", "compass", "century 21", "kia", "toyota of", "honda", "ford", "chevrolet", "nissan",
    "hyundai", "dodge", "cadillac", "subaru", "mazda", "lexus", "bmw", "mercedes", "volkswagen", "carmax", "autonation",
    "western governors", "university", "hospital", "medical center", "health plan", "port of long beach",
    "marriott", "hilton", "hyatt", "doubletree", "holiday inn", "best western", "courtyard", "hampton inn",
    "sheraton", "westin", "renaissance", "residence inn", "fairmont", "queen mary", "aquarium of the pacific",
]
CHAIN_RE = re.compile("|".join(re.escape(c) for c in CHAINS), re.I)

OUTCOMES = ["No answer", "Left voicemail", "Not interested", "Call back later", "Quote requested",
            "Appointment set", "Already covered - renewal date noted", "Wrong number", "Do not call"]

NAVY, FONT = "1F3864", "Arial"
thin = Side(style="thin", color="D9D9D9")
BORDER = Border(left=thin, right=thin, top=thin, bottom=thin)


def segment(l: Lead):
    text = f"{l.industry} {l.business_name}"
    for name, tier, rx, pitch in SEGMENT_RES:
        if rx.search(text):
            return name, tier, pitch
    return OTHER[0], OTHER[1], OTHER[3]


def why_now(l: Lead) -> str:
    bits = []
    if l.target == "yes" and l.years_in_business is not None:
        bits.append(f"Young business (~{l.years_in_business:.0f} yr{'s' if round(l.years_in_business) != 1 else ''})")
    elif l.years_in_business is not None and l.years_in_business < 1:
        bits.append("Just opened")
    sig = {"new_member": "New chamber member", "ribbon_cutting": "Recent ribbon cutting",
           "grand_opening": "Recent grand opening", "member_intro": "New member introduction"}.get(l.lead_signal)
    if sig:
        bits.append(sig)
    return "; ".join(bits)


def score(l: Lead, tier: str) -> int:
    s = {"A": 30, "B": 18, "C": 6}[tier]
    if l.target == "yes":
        s += 40
    elif l.years_in_business is not None and l.years_in_business < 1:
        s += 30
    elif l.years_in_business is not None and l.years_in_business <= 6:
        s += 15
    if l.lead_signal in ("new_member", "ribbon_cutting", "grand_opening", "member_intro"):
        s += 20
    if l.contact_name:
        s += 10
    if l.email:
        s += 5
    return s


def priority(sc: int) -> str:
    return "1 - Call first" if sc >= 55 else ("2 - Call next" if sc >= 35 else "3 - Later")


def build(data_dir: Path):
    leads: list[Lead] = []
    for p in sorted(q for q in (data_dir / "raw").glob("*.json") if not q.name.endswith(".collected.json")):
        leads += [Lead.from_dict(d) for d in json.loads(p.read_text())]
    leads = sort_leads(dedupe(leads))

    # domains shared by 3+ listings = a chain / multi-branch company
    dom = Counter(urlsplit(l.website).hostname.removeprefix("www.") for l in leads
                  if l.website and urlsplit(l.website).hostname)
    keep, excluded = [], []
    for l in leads:
        host = (urlsplit(l.website).hostname or "").removeprefix("www.") if l.website else ""
        text = f"{l.business_name} {l.industry}"
        reason = ""
        if l.org_type != "Business":
            reason = l.org_type
        elif COMPETITOR.search(text):
            reason = "Insurance agency/carrier (competitor)"
        elif FINANCIAL.search(text):
            reason = "Bank / financial institution"
        elif CHAIN_RE.search(l.business_name):
            reason = "National chain or large company (insured through head office)"
        elif host and dom[host] >= 3:
            reason = "Multi-branch company (same website on 3+ listings)"
        elif not l.phone:
            reason = "No phone number listed"
        if reason:
            excluded.append((l, reason))
            continue
        seg, tier, pitch = segment(l)
        sc = score(l, tier)
        keep.append({"lead": l, "segment": seg, "tier": tier, "pitch": pitch, "score": sc,
                     "priority": priority(sc), "why": why_now(l)})
    keep.sort(key=lambda r: (-r["score"], r["lead"].city, r["lead"].business_name.lower()))
    return keep, excluded


# --------------------------------------------------------------------------- Excel
def _hdr(ws, row, headers, widths):
    for i, h in enumerate(headers, 1):
        c = ws.cell(row=row, column=i, value=h)
        c.font = Font(name=FONT, bold=True, color="FFFFFF", size=10)
        c.fill = PatternFill("solid", fgColor=NAVY)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = BORDER
        ws.column_dimensions[get_column_letter(i)].width = widths[i - 1]
    ws.row_dimensions[row].height = 30


def write_excel(rows, excluded, out: Path, agent: str) -> Path:
    wb = Workbook()
    # ---- Call List (built first so Summary formulas can reference it)
    cl = wb.active
    cl.title = "Call List"
    cols = [("#", 5), ("Priority", 13), ("Business Name", 32), ("Contact Name", 20), ("Contact Title", 18),
            ("Phone", 15), ("Email", 30), ("Segment", 22), ("What to Pitch", 46), ("Why Now", 26),
            ("Industry (chamber)", 24), ("Address", 36), ("City", 12), ("Website", 30),
            ("Call Date", 11), ("Outcome", 20), ("Follow-up Date", 12), ("Call Notes", 36), ("Source", 40)]
    _hdr(cl, 1, [c[0] for c in cols], [c[1] for c in cols])
    fills = {"1": PatternFill("solid", fgColor="E2EFDA"), "2": PatternFill("solid", fgColor="FFF2CC")}
    for r, row in enumerate(rows, 2):
        l = row["lead"]
        vals = [r - 1, row["priority"], l.business_name, l.contact_name, l.contact_title, l.phone, l.email,
                row["segment"], row["pitch"], row["why"], l.industry, l.address, l.city, l.website,
                None, None, None, None, l.source_url.split(" | ")[0]]
        for ci, v in enumerate(vals, 1):
            c = cl.cell(row=r, column=ci, value=v if v != "" else None)
            c.font = Font(name=FONT, size=9)
            c.alignment = Alignment(vertical="top", wrap_text=ci in (3, 9, 10, 11, 12, 18))
            if ci in (15, 17):
                c.number_format = "dd-mmm-yy"
        if l.email:
            cl.cell(row=r, column=7).hyperlink = f"mailto:{l.email}"
            cl.cell(row=r, column=7).font = Font(name=FONT, size=9, color="0563C1", underline="single")
        if l.website and l.website.startswith("http"):
            cl.cell(row=r, column=14).hyperlink = l.website
            cl.cell(row=r, column=14).font = Font(name=FONT, size=9, color="0563C1", underline="single")
        f = fills.get(row["priority"][0])
        if f:
            for ci in range(1, 5):
                cl.cell(row=r, column=ci).fill = f
        for ci in range(15, 19):  # fill-in columns
            cl.cell(row=r, column=ci).fill = PatternFill("solid", fgColor="FFFFE0")
    last = len(rows) + 1
    t = Table(displayName="CallList", ref=f"A1:{get_column_letter(len(cols))}{last}")
    t.tableStyleInfo = TableStyleInfo(name="TableStyleLight1", showRowStripes=False)
    cl.add_table(t)
    dv = DataValidation(type="list", formula1='"' + ",".join(OUTCOMES) + '"', allow_blank=True)
    cl.add_data_validation(dv)
    dv.add(f"P2:P{last}")
    cl.freeze_panes = "D2"

    # ---- Summary (formulas reference the Call List so it updates as calls are logged)
    ws = wb.create_sheet("Summary", 0)
    ws.sheet_view.showGridLines = False
    ws["A1"] = f"Commercial Insurance Call List - {agent}"
    ws["A1"].font = Font(name=FONT, size=18, bold=True, color=NAVY)
    ws["A2"] = ("Small businesses in Long Beach, Whittier, La Mirada, Bellflower and Lakewood, CA  |  "
                + date.today().strftime("%d %b %Y"))
    ws["A2"].font = Font(name=FONT, size=10, italic=True, color="595959")
    hdr = ["Segment", "Leads", "Priority 1", "Priority 2", "Priority 3", "With Contact Name", "With Email",
           "Called", "Appointments", "Quotes Requested"]
    _hdr(ws, 4, hdr, [34, 10, 11, 11, 11, 14, 11, 10, 13, 13])
    segs = [s[0] for s in SEGMENTS] + [OTHER[0]]
    R = "'Call List'!"
    for i, sname in enumerate(segs):
        r = 5 + i
        ws.cell(row=r, column=1, value=sname)
        ws.cell(row=r, column=2, value=f'=COUNTIFS({R}$H:$H,$A{r})')
        ws.cell(row=r, column=3, value=f'=COUNTIFS({R}$H:$H,$A{r},{R}$B:$B,"1 - Call first")')
        ws.cell(row=r, column=4, value=f'=COUNTIFS({R}$H:$H,$A{r},{R}$B:$B,"2 - Call next")')
        ws.cell(row=r, column=5, value=f'=COUNTIFS({R}$H:$H,$A{r},{R}$B:$B,"3 - Later")')
        ws.cell(row=r, column=6, value=f'=COUNTIFS({R}$H:$H,$A{r},{R}$D:$D,"<>")')
        ws.cell(row=r, column=7, value=f'=COUNTIFS({R}$H:$H,$A{r},{R}$G:$G,"<>")')
        ws.cell(row=r, column=8, value=f'=COUNTIFS({R}$H:$H,$A{r},{R}$P:$P,"<>")')
        ws.cell(row=r, column=9, value=f'=COUNTIFS({R}$H:$H,$A{r},{R}$P:$P,"Appointment set")')
        ws.cell(row=r, column=10, value=f'=COUNTIFS({R}$H:$H,$A{r},{R}$P:$P,"Quote requested")')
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
        ("1. Work the 'Call List' tab top to bottom - it is sorted best-first (green = Priority 1, yellow = Priority 2).", False),
        ("2. Log each call in the yellow columns: Call Date, Outcome (drop-down), Follow-up Date, Call Notes. This summary updates itself.", False),
        ("3. 'What to Pitch' gives the usual coverage needs for that type of business; 'Why Now' shows why the business is likely open to a conversation.", False),
        ("4. Ask for the renewal date if they are already covered - it becomes your follow-up date.", False),
        ("Before calling", True),
        ("- Calls to businesses in California need a California insurance license (CA Department of Insurance). Put the license number on every quote and email.", False),
        ("- Dial manually. Scrub the numbers against the National Do Not Call Registry (some listed numbers are owners' cell phones) and honor every 'do not call' request.", False),
        ("- California requires everyone's consent before a call is recorded - ask first if you record.", False),
        ("- Removed from this list: insurance agencies (competitors), banks, government offices, non-profits, national chains and listings without a phone - see the 'Excluded' tab.", False),
    ]
    r = tr + 2
    for text, bold in notes:
        c = ws.cell(row=r, column=1, value=text)
        c.font = Font(name=FONT, size=12 if bold else 10, bold=bold, color=NAVY if bold else "000000")
        r += 1

    # ---- Pitch Guide
    pg = wb.create_sheet("Pitch Guide")
    _hdr(pg, 1, ["Segment", "Need Level", "Coverage to Pitch", "Opening Question"], [30, 11, 60, 70])
    openers = {
        "Contractors & Trades": "Are your crews covered for workers' comp, and do your contracts require you to add the client as additional insured?",
        "Auto, Towing & Transport": "Are the vehicles on a personal or a commercial auto policy - and does it cover customer cars in your care?",
        "Restaurants & Food": "If the cooler went down overnight, or a guest slipped, would your current policy cover it? Do you serve alcohol?",
        "Beauty, Wellness & Fitness": "Does your policy cover a client claim from a treatment or session, not just slips and falls?",
        "Cleaning, Pest & Home Services": "Do your clients ask for proof of insurance or a bond before you start work in their home or building?",
        "Medical & Dental": "When does your malpractice renew - and do you have cyber cover for patient records?",
        "Professional Services": "If a client said your advice or work cost them money, would your policy defend you? Any cyber cover for client data?",
        "Retail & Shops": "Does your policy cover stock and equipment for theft and water damage, and the income you'd lose if you had to close?",
        "Hospitality & Entertainment": "Do you host events or serve alcohol - and are guests and staff both covered?",
        "Other Small Business": "Who handles your business insurance today, and when does it renew?",
    }
    for i, (n, t, _, p) in enumerate(SEGMENTS + [OTHER], 2):
        for ci, v in enumerate([n, t, p, openers.get(n, "")], 1):
            c = pg.cell(row=i, column=ci, value=v)
            c.font = Font(name=FONT, size=10, bold=(ci == 1))
            c.alignment = Alignment(wrap_text=True, vertical="top")

    # ---- Excluded
    ex = wb.create_sheet("Excluded")
    _hdr(ex, 1, ["Business Name", "Reason Excluded", "Phone", "City", "Industry"], [40, 52, 15, 12, 30])
    for i, (l, why) in enumerate(excluded, 2):
        for ci, v in enumerate([l.business_name, why, l.phone, l.city, l.industry], 1):
            ex.cell(row=i, column=ci, value=v or None).font = Font(name=FONT, size=9)
    ex.freeze_panes = "A2"

    path = out / "Maher_Call_List.xlsx"
    wb.save(path)
    return path


# --------------------------------------------------------------------------- PDF
def write_pdf(rows, excluded, out: Path, agent: str) -> Path:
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

    path = out / "Maher_Call_List.pdf"
    doc = SimpleDocTemplate(str(path), pagesize=landscape(letter), leftMargin=0.4 * inch, rightMargin=0.4 * inch,
                            topMargin=0.45 * inch, bottomMargin=0.5 * inch, title=f"Call List - {agent}")

    def footer(c, d):
        c.saveState()
        c.setFont("Helvetica", 7.5)
        c.setFillColor(colors.HexColor("#7F7F7F"))
        c.drawString(0.4 * inch, 0.3 * inch, f"Commercial insurance call list - {agent}  |  "
                     + date.today().strftime("%d %b %Y"))
        c.drawRightString(landscape(letter)[0] - 0.4 * inch, 0.3 * inch, f"Page {d.page}")
        c.restoreState()

    segs = [s[0] for s in SEGMENTS] + [OTHER[0]]
    story = [Paragraph(f"Commercial Insurance Call List - {escape(agent)}", h1),
             Paragraph("Small businesses in Long Beach, Whittier, La Mirada, Bellflower and Lakewood, California  |  "
                       + date.today().strftime("%d %B %Y"), muted), Spacer(1, 12)]
    data = [["Segment", "Leads", "Priority 1", "Priority 2", "Priority 3", "With Contact", "With Email"]]
    tot = [0] * 6
    for sname in segs:
        g = [r for r in rows if r["segment"] == sname]
        v = [len(g)] + [sum(r["priority"][0] == k for r in g) for k in "123"] + \
            [sum(bool(r["lead"].contact_name) for r in g), sum(bool(r["lead"].email) for r in g)]
        tot = [a + b for a, b in zip(tot, v)]
        data.append([sname] + v)
    data.append(["Total"] + tot)
    st = T(data, colWidths=[2.6 * inch] + [1.0 * inch] * 6)
    st.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), navy), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 9.5),
        ("ALIGN", (1, 0), (-1, -1), "CENTER"), ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#BFBFBF")),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#D9E1F2")), ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, colors.HexColor("#F2F2F2")]),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story += [Paragraph("Summary", h2), st, Spacer(1, 12), Paragraph("Before calling", h2)]
    for t in [
        "Work the list in priority order: <b>Priority 1</b> = young or newly opened businesses in high-need trades; "
        "<b>Priority 2</b> = high-need trades or businesses with a named contact; <b>Priority 3</b> = everyone else.",
        "Each row shows <b>what to pitch</b> for that type of business and <b>why now</b> (new member, ribbon cutting, young business).",
        "Calls to California businesses need a California insurance license; put the license number on every quote and email.",
        "Dial manually, scrub the numbers against the National Do Not Call Registry (some listed numbers are owners' cell phones), "
        "and honor every request not to be called. California requires consent before recording a call.",
        f"Removed: insurance agencies (competitors), banks, government, non-profits, national chains and listings without a phone "
        f"({len(excluded)} in total - see the Excel 'Excluded' tab). Log calls in the Excel file; its summary updates itself.",
    ]:
        story.append(Paragraph("&bull; " + t, body))

    head = ["#", "Business / Contact", "Phone", "Email", "Segment", "What to Pitch", "Why Now", "City", "Outcome / Notes"]
    widths = [0.3, 2.0, 0.9, 1.6, 1.1, 2.05, 1.0, 0.7, 0.95]

    def table(chunk, start):
        d = [[Paragraph(h, smallb) for h in head]]
        for i, r in enumerate(chunk, start):
            l = r["lead"]
            who = f"<b>{escape(l.business_name)}</b>"
            if l.contact_name:
                who += "<br/>" + escape(l.contact_name + (f", {l.contact_title}" if l.contact_title else ""))
            d.append([P(i), Paragraph(who, small), P(l.phone), P(l.email), P(r["segment"]), P(r["pitch"]),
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
        if not group:
            continue
        story += [PageBreak(), Paragraph(f"Priority {label} - {len(group)} businesses", h2), table(group, n)]
        n += len(group)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="output_final")
    ap.add_argument("--agent", default="Mr. Maher")
    a = ap.parse_args()
    out = Path(a.data)
    rows, excluded = build(out)
    x = write_excel(rows, excluded, out, a.agent)
    p = write_pdf(rows, excluded, out, a.agent)
    pc = Counter(r["priority"] for r in rows)
    print(f"{len(rows)} businesses to call ({dict(pc)}), {len(excluded)} excluded -> {x}, {p}")
    print(Counter(why for _, why in excluded))


if __name__ == "__main__":
    main()
