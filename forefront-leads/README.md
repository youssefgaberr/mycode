# Forefront lead list – SE Los Angeles County chambers

Builds `leads.csv` and `leads.xlsx` of small and medium businesses in **Long Beach, Whittier,
La Mirada, Bellflower and Lakewood (CA)**. The target is businesses that are about 1–4 years
old.

> This folder is separate from the Brightpan store code in the rest of the repo.

## Setup (once)

```bash
cd forefront-leads
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

## Run

```bash
python run.py --city long-beach --limit 30    # quick test: newest 30 Long Beach members
python run.py --city long-beach               # full city
python run.py --city all                      # all five cities, one after another
python run.py --rebuild                       # rewrite leads.csv/xlsx from saved data
```

Options: `--no-emails` skips business-website visits, `--delay 2 3` sets the pause between
requests in seconds (minimum 2), and `--out DIR` sets the output folder.

Each city is saved to `output/raw/<city>.json`. `leads.csv`/`leads.xlsx` are rebuilt from every
city collected so far, so you can run cities one at a time.

**Run time:** every request waits 2–3 s. Long Beach (about 1,340 members) takes 2–3 hours
including email lookups, and Whittier (about 480) about 1 hour. The others take a few minutes
each.

## Output

`output/leads.csv` and `output/leads.xlsx` (the target = yes rows are highlighted green and the
sheet has filters on), sorted **target = yes → unknown → no**. Columns:

| column | meaning |
|---|---|
| `target` | `yes` if 1–4 years old, `no` if known and outside that range, `unknown` if no date was found |
| `years_in_business` | years from `age_date` to today |
| `business_name`, `industry`, `contact_name`, `contact_title`, `phone`, `email`, `website`, `address`, `city`, `zip` | from the chamber listing (email can also come from the business's own site) |
| `age_source` / `age_date` | where the age came from (see below) |
| `lead_signal` | `new_member`, `ribbon_cutting`, `grand_opening`, `member_intro`, `city_business_news` or `directory` |
| `email_source` | the page the email was published on |
| `source_url` | chamber or city page(s) the record came from |

Duplicates are merged on **business name + phone**. Name matching ignores LLC/Inc/punctuation.
A record without a phone is merged into a same-name record that has one.

`output/blocked_sites.csv` lists every site that was skipped:
- `blocked`: the site refused (403/429, a CAPTCHA or bot challenge, or robots.txt refused).
- `unreachable`: the site is down, or the chamber listing has a bad URL.

## Sources

| city | source | notes |
|---|---|---|
| Long Beach | business.lbchamber.com (ChamberMaster) | member list from the chamber sitemap, plus the member detail pages, the **New Members** RSS feed, and ribbon-cutting / grand-opening events |
| Whittier | business.whittierchamber.com (ChamberMaster) | same as Long Beach |
| La Mirada | lamiradachamber.com + shoplamirada.com | `/directory/` is an empty template on the chamber's side, so members come from the chamber-run shoplamirada.com, plus the **New Members**, **Member Introductions** and **Ribbon Cutting** pages |
| Bellflower | bellflowerchamber.org | one page per category, in plain text |
| Lakewood | lakewoodca.gov "New and notable Lakewood businesses" | the **Greater Lakewood Chamber closed in 2026** and lakewoodchamber.com is offline. The City's dated ribbon-cutting/opening stories are used instead. Note that lakewood-chamber.org is Lakewood, **WA**. |

## Business age

The tool uses the first of these that is available:

1. **CA Secretary of State formation date**, from the official CBC API, only if
   `CA_SOS_API_KEY` is set. A free key is available at <https://calicodev.sos.ca.gov/>: sign up,
   then subscribe to the "CBC API". bizfileonline.sos.ca.gov is behind a bot challenge
   (Incapsula), so the tool does not scrape it.
   *The API response parsing is written defensively but hasn't yet been tested with a live key.*
2. **A founding year stated by the business**, e.g. "since 2022" or "established in 2023", in
   the chamber listing or on its website. This gives a year only, so mid-year is assumed.
3. **The date of a ribbon cutting, grand opening or city story.** This can be a new *location*
   of an older business, and `age_source` says so.

Otherwise `target = unknown`. A chamber's "new member" status is a join date, not a founding
date, so it is shown in `lead_signal` and not used as the business's age.

## Rules the tool follows

- **robots.txt is obeyed** on every site, with wildcard and prefix rules handled the way
  Google does. For example, ChamberMaster's `Disallow: /list/search` also covers the A–Z pages
  `/list/searchalpha/…`, so members are read from the sitemap instead.
- **2–3 s random delay** before every request, one request at a time. Images and fonts are not
  downloaded.
- **Blocks are logged and skipped, never worked around.** On a 401/403/429/503 response, a
  CAPTCHA, or a bot-challenge page, the host goes into `blocked_sites.csv` and is not contacted
  again in that run.
- **Emails:** only addresses visibly published on the chamber page or the business's own site
  (home page plus up to two contact/about pages). Nothing is guessed or generated, and
  obfuscated addresses are left alone.
- **Your part:** check each site's terms of use before commercial use of the data. Follow
  CAN-SPAM for cold email (real sender identity, physical address, opt-out). Follow the TCPA and
  the FTC Telemarketing Sales Rule for calls, and scrub numbers against the National Do Not
  Call Registry, which also covers business numbers that are cell phones.

## Tests

```bash
pip install pytest && python -m pytest -q tests
```
