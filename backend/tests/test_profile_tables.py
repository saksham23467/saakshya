"""Board of Directors, Products / business segments and Business highlights tables (RHP only),
plus the note clean-ups: duplicate commentary rows, curly-apostrophe casing, selling-shareholder
shares shown as 'Per RHP cover'."""

from __future__ import annotations

from saakshya.extract.guards import parse_selling_shareholders, smart_title
from saakshya.extract.profile_tables import (
    NOT_DISCLOSED,
    build_profile_tables,
    complete_selling_shareholders,
    parse_board,
    parse_highlights,
    parse_offer_table_shares,
    parse_segments,
    quote_on_page,
)

MGMT_TABLE = """
300
OUR MANAGEMENT
The following table sets forth details regarding our Board:
1.
Asha Rao

Designation: Chairperson and Independent Director

Address: Somewhere

Period of directorship: Since January 1, 2020

DIN: 00000001
2.
Vikram S Mehta

Designation: Managing Director and Chief Executive Officer

Period of directorship: Since June 2, 2010

DIN: 00000002
"""

MGMT_PROFILES = """
301
Brief profiles of our Directors
Asha Rao is the Chairperson and Independent Director of our Company. She has been associated with
our Company since January 1, 2020. She holds a bachelor’s degree in commerce from Delhi University.
She has over 30 years of experience in banking. She was previously associated with Example Bank
Limited as their chief financial officer.
Vikram S Mehta is the Managing Director and Chief Executive Officer of our Company. He has been
associated with our Company since March 3, 2009. He holds a master’s degree in business
administration. He has over 15 years of experience in operations and was previously associated with
Sample Industries Limited as their chief operating officer.
Relationship between Directors, Key Managerial Personnel and Senior Management
None of our Directors are related.
"""

COVER = """
OUR PROMOTERS: VIKRAM S MEHTA
DETAILS OF THE SELLING SHAREHOLDERS, OFFER FOR SALE AND WEIGHTED AVERAGE COST OF
ACQUISITION
NAME# TYPE NUMBER OF EQUITY SHARES OFFERED
Vikram S Mehta Promoter Selling Shareholder Up to 1,150,000 Equity Shares of face value of Rs 2 each
Asha Rao Investor Selling Shareholder Up to 580,000 Equity Shares of face value of Rs 2 each
"""

BUSINESS = """
245
OUR BUSINESS
Overview
We were incorporated in 2003. With over 5,000 systems deployed across 12 countries, as of June 30,
2026, we serve customers worldwide.
Our products are classified into the following categories:
1)
Alpha systems - These systems are used for imaging. Examples of alpha systems include handheld
imagers (Alpha One, Alpha Two).
2)
Beta systems - These systems are used for targeting. Examples of products that fall under this
category are Beta X and Beta Y.
RESEARCH AND DEVELOPMENT
"""

PAGES = {1: COVER, 250: BUSINESS, 305: MGMT_TABLE, 306: MGMT_PROFILES}
SPANS = {"our_management": (305, 306), "our_business": (250, 250)}


def test_board_profiles_parsed_and_verified():
    board, pages, rejected = parse_board(PAGES, SPANS)
    assert [d.name.shown for d in board] == ["Asha Rao", "Vikram S Mehta"]
    asha, vikram = board
    assert asha.designation.shown == "Chairperson and Independent Director"
    assert asha.since.shown == "January 1, 2020"
    assert "bachelor’s degree in commerce" in asha.education.shown
    assert asha.experience.shown.startswith("Over 30 years")
    assert "Example Bank" in asha.roles.shown
    assert not asha.promoter and vikram.promoter
    assert vikram.since.shown == "March 3, 2009"
    assert rejected == []
    for d in board:
        for c in (d.name, d.designation, d.since, d.education, d.experience, d.roles):
            if c.verified:
                assert quote_on_page(c.quote, PAGES[c.page])


def test_board_single_initial_name_and_missing_profile():
    pages = dict(PAGES)
    pages[306] = MGMT_PROFILES.replace(
        "Relationship between", "Lakshmi R Iyer is an Independent Director of our Company. She has been\n"
        "associated with our Company since May 5, 2021.\nRelationship between")
    board, _p, _r = parse_board(pages, SPANS)
    iyer = [d for d in board if d.name.shown == "Lakshmi R Iyer"]
    assert len(iyer) == 1
    assert iyer[0].since.shown == "May 5, 2021"
    assert iyer[0].education.shown == NOT_DISCLOSED


def test_segments_numbered_categories():
    segs, pages, rejected = parse_segments(PAGES, SPANS)
    assert [s.name.shown for s in segs] == ["Alpha systems", "Beta systems"]
    assert segs[0].products.shown == "Alpha One; Alpha Two"
    assert "Beta X" in segs[1].products.shown and "Beta Y" in segs[1].products.shown
    assert rejected == []


def test_highlights_only_rhp_statements():
    hs, rejected = parse_highlights(PAGES, SPANS)
    got = {h.metric: h.value.shown for h in hs}
    assert got["Systems deployed"] == "Over 5,000 systems deployed"
    assert got["Countries served"] == "12 countries"
    assert got["Incorporation"] == "2003"
    assert "Export control status" not in got
    assert all(h.value.verified for h in hs)


def test_no_rhp_sections_gives_empty_tables():
    pt = build_profile_tables({1: "nothing here"}, {})
    assert pt.board == [] and pt.segments == [] and pt.highlights == []


def test_smart_title_curly_apostrophe():
    assert smart_title("CECILIA D\u2019SOUZA") == "Cecilia D\u2019Souza"
    assert smart_title("JOHN\u2019S") == "John\u2019s"
    assert smart_title("CECILIA D'SOUZA") == "Cecilia D'Souza"


def test_selling_shareholder_lead_shares_filled_from_offer_table():
    text = ("BY VIKRAM S MEHTA, UP TO 580,000 EQUITY SHARES OF FACE VALUE OF RS 2 EACH BY ASHA RAO "
            "(COLLECTIVELY REFERRED TO AS THE \u201cPROMOTER SELLING SHAREHOLDERS\u201d)")
    rows = parse_selling_shareholders(text)
    assert rows[0].shares == "Per RHP cover"
    offer = parse_offer_table_shares({1: COVER})
    fixed = complete_selling_shareholders(rows, offer)
    assert fixed[0].name == "Vikram S Mehta"
    assert fixed[0].shares == "1,150,000"
    assert fixed[1].shares == rows[1].shares


def test_profile_tables_render_as_grids_without_source_clutter():
    from saakshya.render.bank_note import NoteContext, special_lines

    pt = build_profile_tables(PAGES, SPANS)
    ctx = NoteContext(profile_tables=pt)
    for block, label in (("board_of_directors", "Board of Directors"),
                         ("business_segments", "Products / business segments"),
                         ("business_highlights", "Business highlights")):
        lines = special_lines(block, None, None, ctx, "Issuer")
        assert len(lines) == 1
        ln = lines[0]
        assert ln.grid and ln.label.startswith(label)
        assert ln.citations == ()
        assert "RHP p." not in ln.label
        assert all(cell.strip() for row in ln.grid[1:] for cell in row[:1])
    board = special_lines("board_of_directors", None, None, ctx, "Issuer")[0]
    assert board.grid[2][1] == "Vikram S Mehta (Promoter)"
    empty = special_lines("board_of_directors", None, None, NoteContext(), "Issuer")[0]
    assert empty.grid[1][0] == NOT_DISCLOSED
