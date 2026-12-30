from datetime import UTC, datetime

from saakshya.render.compact_note import compact_tables, ordered_sections
from saakshya.render.note import Note, NoteLine, NoteSectionModel, write_docx, write_pdf
from saakshya.render.note_tables import Table
from saakshya.render.note_verify import verify_rendered_note


def make_note(*sections, sheets=()):
    note = Note("Test", datetime(2026, 10, 17, tzinfo=UTC), "bidding", "a1", 1, list(sections), False, "")
    note.compact = True
    note.working_sheets = tuple(sheets)
    return note


def text(tables):
    return "\n".join(" | ".join(str(c) for c in row) for t in tables for row in [t.headers, *t.rows])


def run(name, tables, sheets=()):
    sec = NoteSectionModel(name, [])
    note = make_note(sec, sheets=sheets)
    return compact_tables(note, sec, tables)


def test_board_keeps_name_role_and_category_with_promoters_first():
    board = Table(
        ("#", "Name", "Designation", "Since", "Education", "Experience", "Prior / current roles"),
        [
            ("1", "Independent Person", "Independent Director", "2025", "Science degree", "20 years", "Old company"),
            ("2", "Founder Person (Promoter)", "Managing Director", "2005", "Engineering degree", "21 years", "Founder role"),
        ],
        ["", ""], title="Board of Directors — RHP pages 1–2",
    )
    out = run("Company & Industry Profile", [board])
    assert out[0].headers == ("Name", "Role", "Category")
    assert out[0].rows == [
        ("Founder Person", "Managing Director", "Promoter; executive director"),
        ("Independent Person", "Independent Director", "Independent director"),
    ]
    assert "Science degree" not in text(out)
    assert "Full table: IPO Working, sheet Board." in text(out)


def test_sellers_show_top_three_by_shares_and_total_of_all():
    sellers = Table(
        ("Selling Shareholder", "Category", "Shares Offered (Up to)"),
        [
            ("A", "Promoter", "100"),
            ("B", "Investor", "4,000"),
            ("C", "Investor", "300"),
            ("D", "Investor", "2,000"),
            ("E", "Investor", "50"),
            ("Total (5 selling shareholders)", "", "6,450"),
        ],
        ["", "", "", "", "", "issuer"], title="Selling Shareholders (Offer for Sale) — RHP pages 3, 20",
    )
    out = run("Issue Details", [sellers])
    assert [r[0] for r in out[0].rows] == ["B", "D", "C", "Total (5 selling shareholders)"]
    assert out[0].rows[-1] == ("Total (5 selling shareholders)", "All selling shareholders", "6,450")
    assert "2 other selling shareholders" in text(out)
    assert "Full table: IPO Working, sheet Selling Shareholders." in text(out)

    small = Table(sellers.headers, sellers.rows[:3], ["", "", ""], title=sellers.title)
    assert run("Issue Details", [small]) == [small]


def test_financials_pivot_headline_rows_and_preserve_review_marks():
    rows = [
        ("Revenue from operations (FY2026)", "₹100 Cr", "RHP / filing"),
        ("Revenue from operations (FY2025)", "₹80 Cr", "RHP / filing"),
        ("Return on net worth (FY2026)", "9.75%", "RHP / filing"),
        ("Debt / equity (FY2026)", "0.21x (under review)", "Computed · check"),
        ("Working-capital days (FY2026)", "434", "Computed"),
    ]
    t = Table(("Particulars", "Details", "Basis"), rows, ["", "", "", "exception", ""])
    out = run("Financial Analysis", [t])
    fin = out[0]
    assert fin.headers == ("Particulars", "FY26", "FY25")
    assert fin.rows[0] == ("Revenue from operations", "₹100 Cr", "₹80 Cr")
    assert fin.rows[1] == ("Return on net worth (as reported)", "9.75%", "Not disclosed in RHP")
    assert fin.rows[2] == ("Debt / equity (computed)", "0.21x (under review)", "Not disclosed in RHP")
    assert fin.kinds[2] == "exception"
    assert "434" not in text(out)
    assert "Full table: IPO Working, sheet Financials." in text(out)


def test_references_follow_sheets_in_the_generated_workbook():
    t = Table(("Metric", "Value", "As of / period", "Page"),
              [("Countries served", "24 countries", "June 30, 2026", "251")], [""],
              title="Business highlights — RHP page 251")
    assert "sheet Extracted Data." in text(run("Company & Industry Profile", [t]))

    anchor = Table(("Particulars", "Details", "Basis"), [
        ("Largest anchor investors", "The anchor book has three investors.", "RHP / filing"),
        ("Anchor book", "100 shares at ₹10", "Computed"),
        ("Anchor allocation price", "₹10", "RHP / filing"),
    ], ["", "", ""])
    upgraded = text(run("Anchor Assessment", [anchor], sheets=("Anchor Book",)))
    previous = text(run("Anchor Assessment", [anchor], sheets=("Anchor Analysis",)))
    assert "sheet Anchor Book." in upgraded
    assert "sheet Anchor Analysis." in previous
    assert "The anchor book has three investors." in upgraded


def test_policy_checks_keep_failures_and_collapse_inapplicable_rules():
    t = Table(("Rule", "Policy rule", "Limit / threshold", "Actual", "Status"), [
        ("R1", "Rating", "BBB-", "BB", "FAIL"),
        ("R2", "SME one", "–", "–", "N/A"),
        ("R3", "SME two", "–", "–", "N/A"),
    ], ["exception", "", ""])
    out = run("Compliance Status", [t])
    assert out[0].rows[0] == ("R1", "Rating", "BBB-", "BB", "FAIL")
    assert out[0].kinds[0] == "exception"
    assert len(out[0].rows) == 2
    assert "R2, R3" in out[0].rows[1][1]


def test_rendered_compact_note_verifies_and_detects_altered_cell(tmp_path):
    fin = NoteSectionModel("Financial Analysis", [
        NoteLine("EXTRACTED", "Revenue from operations (FY2026)", "₹362.65 Cr"),
        NoteLine("EXTRACTED", "Working-capital days (FY2026)", "434"),
        NoteLine("EXTRACTED", "Profit after tax (FY2026)", "₹50.88 Cr"),
    ])
    board = NoteSectionModel("Company & Industry Profile", [
        NoteLine("EXTRACTED", "Board of Directors (RHP page 10)", "Founder Person",
                 grid=(("#", "Name", "Designation", "Since", "Education", "Experience", "Prior / current roles"),
                       ("1", "Founder Person (Promoter)", "Managing Director", "2005", "Engineering", "21 years", "Founder"))),
    ])
    note = make_note(fin, board)
    assert [s.name for s in ordered_sections(note)] == ["Company & Industry Profile", "Financial Analysis"]
    dx, pdf = tmp_path / "note.docx", tmp_path / "note.pdf"
    write_docx(note, dx)
    write_pdf(note, pdf)
    rep = verify_rendered_note(note, docx_path=dx, pdf_path=pdf)
    assert rep.ok, rep.issues

    import docx

    d = docx.Document(dx)
    for t in d.tables:
        for row in t.rows:
            for c in row.cells:
                if c.text == "₹362.65 Cr":
                    c.text = "₹999.99 Cr"
    d.save(dx)
    rep = verify_rendered_note(note, docx_path=dx, pdf_path=pdf)
    assert not rep.ok


def test_references_point_to_v2_workbook_sheets():
    from saakshya.render.compact_note import sheet

    v2 = (
        "Cover & Summary", "IPO Summary (AU)", "IPO Working (AU)", "Offer & Price Band",
        "Financial Analysis", "Valuation & Peers", "Anchor Book", "Sellers, Board & Ops",
        "Limits & Policy Tests", "Reconciliation", "Conflicts", "Exceptions", "Extracted Data",
        "Sources",
    )
    note = make_note(sheets=v2)
    assert sheet(note, "Selling Shareholders") == "Sellers, Board & Ops"
    assert sheet(note, "Board") == "Sellers, Board & Ops"
    assert sheet(note, "Allotment & Sizing") == "Offer & Price Band"
    assert sheet(note, "Financials") == "Financial Analysis"
    assert sheet(note, "Anchor Book") == "Anchor Book"
    old = make_note(sheets=("IPO Summary", "Allotment & Sizing", "Extracted Data", "Anchor Analysis"))
    assert sheet(old, "Selling Shareholders") == "Extracted Data"
    assert sheet(old, "Allotment & Sizing") == "Allotment & Sizing"
    assert sheet(old, "Anchor Book") == "Anchor Analysis"
