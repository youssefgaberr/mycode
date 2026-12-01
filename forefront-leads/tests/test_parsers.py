import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from leadgen.age import apply_age, stated_founding_year
from leadgen.emails import best_email, extract_emails
from leadgen.fetcher import parse_robots, robots_allows
from leadgen.models import Lead
from leadgen.output import dedupe, sort_leads
from leadgen.sources.bellflower import parse_category_page
from leadgen.sources.chambermaster import event_business_name
from leadgen.sources.lamirada import split_business_person

ROBOTS = """User-agent: *
Disallow: /*?rendermode=*
Disallow: /list/search
Disallow: /mobile$
Allow: /integration/customerdefinedcss
Disallow: /integration
"""


def test_robots():
    g = parse_robots(ROBOTS)
    assert robots_allows(g, "/list/member/foo-123")
    # prefix match: "Disallow: /list/search" also covers /list/searchalpha/...
    assert not robots_allows(g, "/list/searchalpha/a")
    assert not robots_allows(g, "/list/search?q=x")
    assert not robots_allows(g, "/events?rendermode=print")
    assert not robots_allows(g, "/mobile")
    assert robots_allows(g, "/mobile-app")
    assert robots_allows(g, "/integration/customerdefinedcss")
    assert not robots_allows(g, "/integration/x")
    assert robots_allows(parse_robots("User-agent: *\nDisallow:\n"), "/anything")


def test_bellflower_blocks():
    html = """<html><body><nav>menu</nav><div>More Promotional Events</div><div>Accounting</div>
    <p>Cloud CPA</p><p>562-242-7429</p><p>16600 Woodruff Ave</p><p>Bellflower, CA 90706</p><p>www.cloud-cpa</p>
    <p>Pride Tax &amp; Bookkeeping</p><p>562-231-6380</p><p>5500 E. Atherton St, suite 300</p>
    <p>Long Beach, CA 90815</p><p>www.pridetaxservices.com</p><div>Powered by</div></body></html>"""
    leads = parse_category_page(html, "https://bellflowerchamber.org/accounting", "Accounting")
    assert [l.business_name for l in leads] == ["Cloud CPA", "Pride Tax & Bookkeeping"]
    assert leads[0].phone == "(562) 242-7429"
    assert leads[1].website == "http://www.pridetaxservices.com"
    assert leads[1].zip == "90815"
    assert "incomplete" in leads[0].notes


def test_emails():
    html = """<a href="mailto:Info@JoesTacos.com?subject=hi">mail</a> write to sales@joestacos.com
    <img src="logo@2x.png"> user@domain.com 4f9a8b7c6d5e4f3a2b1c@sentry.wixpress.com"""
    got = extract_emails(html)
    assert got == ["info@joestacos.com", "sales@joestacos.com"]
    assert best_email(["owner@gmail.com", "hello@joestacos.com"], "www.joestacos.com") == "hello@joestacos.com"


def test_age_and_target():
    assert stated_founding_year("Proudly serving Long Beach since 2023!") == 2023
    assert stated_founding_year("Established in 2022 by two friends") == 2022
    assert stated_founding_year("We have 2023 reasons") is None
    # accuracy cases seen in real data
    from leadgen.age import stated_founding
    assert stated_founding("She founded FGT Solutions in 2022 and has run it full time since 2025.")[0] == 2022
    assert stated_founding("YHER was launched in 2025 to Honor", allow_weak=False) is None
    assert stated_founding("Long Beach, CA \u2014 Est. 2025 Remodeling", allow_weak=False)[0] == 2025
    assert stated_founding("since 1952 ... Encore was founded in 1984")[0] == 1984
    assert stated_founding("Opened in Decemeber 2023")[0] == 2023
    l = Lead("X", "Long Beach", "u", about_text="Founded 2023")
    apply_age(l)
    assert l.target in ("yes", "no") and l.years_in_business is not None
    l2 = Lead("Y", "Long Beach", "u")
    apply_age(l2)
    assert l2.target == "unknown"
    l3 = Lead("Z", "Long Beach", "u", signal_date="2010-01-01", lead_signal="ribbon_cutting")
    apply_age(l3)
    assert l3.target == "no" and "ribbon cutting" in l3.age_source


def test_dedupe_and_sort():
    a = Lead("Joe's Tacos LLC", "Long Beach", "u1", phone="(562) 111-2222")
    b = Lead("Joes Tacos", "Long Beach", "u2", phone="562.111.2222", email="a@b.com")
    c = Lead("Joe's Tacos", "Long Beach", "u3", lead_signal="ribbon_cutting", signal_date="2024-01-01")
    d = Lead("Other", "Long Beach", "u4", target="yes", years_in_business=2.0)
    out = sort_leads(dedupe([a, b, c, d]))
    assert len(out) == 2 and out[0].business_name == "Other"
    joe = out[1]
    assert joe.email == "a@b.com" and joe.signal_date == "2024-01-01" and "u3" in joe.source_url


def test_name_helpers():
    assert event_business_name("Ribbon Cutting Ceremony @ Broadoaks School") == "Broadoaks School"
    assert split_business_person("Notary2u2- Brenda Sanchez") == ("Notary2u2", "Brenda Sanchez")
    assert split_business_person("100% Chiropractic – Dr. Kevin Johnson, D.C.")[0] == "100% Chiropractic"
    assert split_business_person("PIH Health") == ("PIH Health", "")


def test_email_plausibility():
    from leadgen.emails import plausible
    assert plausible("info@joestacos.com", "www.joestacos.com", "Joe's Tacos")
    assert plausible("joe@gmail.com", "joestacos.com", "Joe's Tacos")
    assert plausible("nate.badger@motounited.com", "www.motounitedbellflower.com", "Moto United Bellflower")
    assert plausible("info@coffeeparlorlb.com", "copalb.com", "Coffee Parlor")
    assert not plausible("support@spoton.com", "clearmansrestaurants.com", "Clearman's North Woods Inn")
    assert not plausible("crcomplaints@treasury.gov", "fpcu.org", "Financial Partners Credit Union")
    assert not plausible("webaccessibility@entrata.com", "alturagroves.com", "Altura at the Groves")
    assert not plausible("accessibility@joestacos.com", "joestacos.com", "Joe's Tacos")


def test_email_rejects_placeholders_and_roles():
    from leadgen.emails import plausible, extract_emails
    assert not plausible("jonsmith@hotmail.com", "fmb.com", "Farmers & Merchants Bank")
    assert not plausible("phishing@chase.com", "chase.com", "Chase Bank")
    assert extract_emails('<a href="mailto:kwan@x.com,%20lmora@x.com">m</a>') == ["kwan@x.com", "lmora@x.com"]


def test_org_type():
    from leadgen.output import org_type
    assert org_type(Lead("City of Long Beach - 5th District", "Long Beach", "u", website="http://www.longbeach.gov/district5")) == "Government"
    assert org_type(Lead("Boys & Girls Clubs of Long Beach", "Long Beach", "u")) == "Non-profit"
    assert org_type(Lead("Joe's Tacos", "Long Beach", "u", website="https://joestacos.com")) == "Business"
