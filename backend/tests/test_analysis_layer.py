"""Analysis layer of the IC note (verdict, key figures, issue split, ownership, peer-implied
price, allotment scenarios, anchor breakdown) and the full selling-shareholder list."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from saakshya.extract.profile_tables import (
    full_selling_shareholders,
    parse_consent_sellers,
    parse_cover_sellers,
    parse_order_book,
    parse_promoters_holding,
    parse_shareholding,
    selling_shareholder_pages,
)
from saakshya.render import analysis_layer as al


def fact(fid, value, period=None, status="OK", unit="INR_crore", basis=None, quote=""):
    return SimpleNamespace(field_id=fid, period=period, status=status, value=value, unit=unit,
                           basis=basis, quote=quote, page_no=1)


def metric(mid, result, period=None, status="OK"):
    return SimpleNamespace(metric_id=mid, period=period, status=status,
                           result=None if result is None else Decimal(str(result)), display="", unit="")


def analysis(facts, metrics=(), oversubscription="25"):
    return SimpleNamespace(facts=list(facts), metrics=list(metrics),
                           run=SimpleNamespace(oversubscription=oversubscription))


def base_facts(pat=(60, 70, 50), rev=(400, 470, 360), stub_pat=-10, cfo=-20, fresh_na=True):
    fs = []
    for p, v in zip(("FY2024", "FY2025", "FY2026"), pat):
        fs.append(fact("financial.pat", str(v), p))
    for p, v in zip(("FY2024", "FY2025", "FY2026"), rev):
        fs.append(fact("financial.revenue_from_operations", str(v), p))
    fs += [
        fact("financial.pat", str(stub_pat), "Q1FY2027"),
        fact("financial.cash_from_operations", str(cfo), "FY2026"),
        fact("issue.ofs_shares", "1000", unit="shares"),
        fact("issue.issue_type", "Offer for Sale", unit="text"),
        fact("issue.fresh_issue_shares", None, status="NOT_APPLICABLE" if fresh_na else "MISSING", unit="shares"),
        fact("issue.price_band_upper", "100", unit="INR_per_share"),
    ]
    return fs


def rows_of(grid, col=0):
    return [r[col] for r in grid.rows]


def test_verdict_needs_caution_when_red_flags_outweigh_strengths():
    d = al.Data(analysis(base_facts(), [metric("debt_equity", "0.2", "FY2026")]))
    head, sf = al.verdict(d, SimpleNamespace())
    assert head.rows[0] == ("Overall view", "Needs caution")
    flags = " ".join(rows_of(sf, 1))
    strengths = " ".join(rows_of(sf, 0))
    assert "Revenue fell" in flags and "Profit after tax fell" in flags
    assert "Loss in Q1 FY27" in flags
    assert "used cash" in flags
    assert "offer for sale" in flags
    assert "Profitable in each of the last three" in strengths
    assert "Low debt" in strengths
    assert "decision stays with the Investment Committee" in head.rows[2][1]


def test_verdict_favourable_for_growing_profitable_company():
    fs = base_facts(pat=(40, 50, 60), rev=(300, 350, 420), stub_pat=12, cfo=70)
    fs = [f for f in fs if f.field_id not in ("issue.ofs_shares",)]
    fs.append(fact("issue.fresh_issue_shares", "500", unit="shares"))
    fs = [f for f in fs if f.field_id != "issue.issue_type"] + [fact("issue.issue_type", "Fresh Issue", unit="text")]
    d = al.Data(analysis(fs, [metric("debt_equity", "0.1", "FY2026")]))
    head, sf = al.verdict(d, SimpleNamespace())
    assert head.rows[0][1] == "Favourable"
    assert all(r[1] in ("", "None identified by the rules") for r in sf.rows)


def test_verdict_flags_growth_only_on_comparable_basis():
    fs = base_facts()
    for f in fs:
        if f.field_id == "financial.revenue_from_operations":
            f.basis = "standalone" if f.period == "FY2025" else "consolidated"
    d = al.Data(analysis(fs))
    _head, sf = al.verdict(d, SimpleNamespace())
    assert "Revenue fell" not in " ".join(rows_of(sf, 1))


def test_missing_inputs_show_not_disclosed_never_blank():
    d = al.Data(analysis([]))
    ctx = SimpleNamespace()
    grids = [al.key_figures(d, ctx), *al.issue_split(d, ctx), al.ownership(d, ctx), al.peer_implied(d, ctx)]
    for g in grids:
        for r in g.rows:
            assert any(c.strip() for c in r), g.label
    assert any(al.ND in c for g in grids for r in g.rows for c in r)
    head, _sf = al.verdict(d, ctx)
    assert head.rows[0][1] in ("Favourable", "Needs caution", "Unfavourable", "Balanced")


def test_key_figures_prefers_reported_ronw_and_labels_it():
    fs = base_facts() + [fact("financial.ronw", "9.75", "FY2026", unit="percent")]
    d = al.Data(analysis(fs, [metric("ronw_closing", "9.20", "FY2026")]))
    g = al.key_figures(d, SimpleNamespace())
    row = next(r for r in g.rows if r[0].startswith("Return on net worth"))
    assert "as reported" in row[0] and row[1] == "9.75%"


def test_issue_split_adds_up_to_the_issue():
    fs = [
        fact("issue.total_issue_shares", "12174046", unit="shares"),
        fact("issue.employee_reservation", "14000", unit="shares"),
        fact("issue.price_band_upper", "700", unit="INR_per_share"),
        fact("anchor.anchor_portion_shares", "3648013", unit="shares"),
        fact("issue.qib_reservation_pct", "50", unit="percent"),
        fact("issue.nii_reservation_pct", "15", unit="percent"),
        fact("issue.retail_reservation_pct", "35", unit="percent"),
    ]
    g = al.issue_split(al.Data(analysis(fs)), SimpleNamespace())[0]
    shares = [int(r[1].replace(",", "")) for r in g.rows]
    assert shares[:-1] == [3648013, 2432010, 1824007, 4256016, 14000]
    assert sum(shares[:-1]) == shares[-1] == 12174046
    assert g.rows[-1][2] == "852.18"


def test_peer_implied_price_uses_median_and_reported_average():
    peers = ("Our Company | P/E=NA; A Ltd | P/E=117.74; B Ltd | P/E=87.29; C Ltd | P/E=83.92; "
             "D Ltd | P/E=73.44; E Ltd | P/E=45.70")
    fs = [
        fact("valuation.peer_pe_table_text", peers, unit="text"),
        fact("valuation.industry_pe_average", "81.62", unit="ratio"),
        fact("financial.eps_diluted", "8.88", "FY2026", unit="INR_per_share"),
        fact("financial.pat", "50", "FY2026"),
        fact("issue.price_band_upper", "700", unit="INR_per_share"),
    ]
    g = al.peer_implied(al.Data(analysis(fs)), SimpleNamespace())
    by = {r[0]: r for r in g.rows}
    assert by["Median peer P/E"][1:3] == ("83.92", "745")
    assert by["Lowest peer P/E"][2] == "406"
    assert by["Highest peer P/E"][2] == "1,046"
    assert "not a target price" in g.label


def test_allotment_scenarios_follow_proposal_and_mask_internal():
    fs = [fact("issue.price_band_upper", "700", unit="INR_per_share"), fact("issue.bid_lot", "21", unit="shares")]
    ms = [metric("application_amount", "594.99867"), metric("application_shares", "8499981"),
          metric("stop_loss_per_share", "35")]
    g = al.allotment_scenarios(al.Data(analysis(fs, ms)), SimpleNamespace())
    assert [r[0] for r in g.rows] == ["25 times", "50 times"]
    assert g.rows[0][2:] == ("339,990", "23.80", "1.19")
    assert g.rows[1][2:] == ("169,995", "11.90", "0.59")
    masked = [metric("application_amount", None, status="MASKED")]
    gm = al.allotment_scenarios(al.Data(analysis(fs, masked)), SimpleNamespace())
    assert all(c == al.MASKED for c in gm.rows[0])


def _arow(serial, name, shares):
    return SimpleNamespace(serial=serial, name=name, shares=shares, amount_cr=None, pct=None)


def test_anchor_types_reconcile_to_stated_domestic_mf_share():
    rows = [
        _arow(1, "SBI Infrastructure Fund", 500),
        _arow(2, "HDFC Mutual Fund - HDFC Defence Fund", 300),
        _arow(3, "Altiva Hybrid Long-Short Fund", 200),  # MF scheme whose name lacks a known brand
        _arow(4, "HDFC Life Insurance Company Limited", 100),
        _arow(5, "Aranda Investments Pte. Ltd", 400),
        _arow(6, "Titanium Hybrid Long-Short Fund", 500),
    ]
    fs = [fact("anchor.anchor_mf_share", "50", unit="percent"), fact("anchor.anchor_mf_scheme_count", "3", unit="count")]
    types, note = al.anchor_types(al.Data(analysis(fs)), SimpleNamespace(anchor_rows=tuple(rows)))
    assert [(t[0], t[1], t[2]) for t in types[:3]] == [
        ("Domestic mutual fund schemes", 3, 1000), ("Life insurers", 1, 100), ("Other investors", 2, 900)]
    assert "reconciled" in note


COVER = """OFFER FOR SALE (THE "OFFER") OF UP TO 1,150,000 EQUITY SHARES OF FACE VALUE OF Rs 2 EACH BY ARVIND RAO, UP TO
580,000 EQUITY SHARES OF FACE VALUE OF Rs 2 EACH BY ANKIT KUMAR (COLLECTIVELY REFERRED TO AS THE "PROMOTER SELLING
SHAREHOLDERS"), UP TO 4,155,096 EQUITY SHARES OF FACE VALUE OF Rs 2 EACH BY CEAQ TECHNOLOGIES PTE. LTD., UP TO 69,400
EQUITY SHARES OF FACE VALUE OF Rs 2 EACH BY ARTIMAN VENTURES SELECT 2014 L.P., (COLLECTIVELY, "INVESTOR SELLING
SHAREHOLDERS"), AND UP TO 80,000 EQUITY SHARES OF FACE VALUE OF Rs 2 EACH BY T S SIVASHANKAR AND MEERA SIVASHANKAR
("OTHER SELLING SHAREHOLDERS" AND TOGETHER WITH THE PROMOTER SELLING SHAREHOLDERS, REFERRED TO AS THE "SELLING
SHAREHOLDERS" AND SUCH EQUITY SHARES OFFERED BY THE SELLING SHAREHOLDERS, THE "OFFERED SHARES")."""

CONSENT = """Approvals from the Selling Shareholders
Selling
Shareholders
Number of Offered Shares
Date of consent
letter
Date of corporate
authorisation / board
resolution
Arvind
Rao
 Up to 1,150,000 Equity Shares bearing face
value of Rs 2 each
December 19,
2025
Not applicable
Ankit Kumar
Up to 580,000 Equity Shares bearing face
value of Rs 2 each
December 19,
2025
Not applicable
CEAQ Singapore
Up to 4,155,096 Equity Shares bearing face
value of Rs 2 each
October 1, 2026
November 4, 2025
Artiman
Ventures
Select 2014 L.P.
Up to 69,400 Equity Shares bearing face value
of Rs 2 each
December 19,
2025
December 19, 2025
T S
Sivashankar
and
Meera Sivashankar
Up to 80,000 Equity Shares bearing face value
of Rs 2 each
December 19,
2025
Not applicable
*A footnote.
"""


def test_full_selling_shareholder_list_from_cover_and_consent_table():
    pages = {3: COVER, 463: CONSENT}
    cover = parse_cover_sellers(pages)
    assert [r.name for r in cover] == [
        "Arvind Rao", "Ankit Kumar", "Ceaq Technologies Pte. Ltd.", "Artiman Ventures Select 2014 L.P.",
        "T S Sivashankar and Meera Sivashankar"]
    assert cover[-1].category == "Other Selling Shareholder"
    consent = parse_consent_sellers(pages)
    assert [c[1] for c in consent] == ["1,150,000", "580,000", "4,155,096", "69,400", "80,000"]
    assert consent[3][0] == "Artiman Ventures Select 2014 L.P."
    full = full_selling_shareholders(pages)
    assert len(full) == 5
    assert full[2].name == "Ceaq Technologies Pte. Ltd."  # full legal name from the cover, not 'CEAQ Singapore'
    assert full[0].category == "Promoter Selling Shareholder"
    assert selling_shareholder_pages(pages) == (3, 463)


def test_consent_table_completes_a_truncated_cover():
    cut = COVER[: COVER.index("ARTIMAN")]
    full = full_selling_shareholders({3: cut, 463: CONSENT})
    assert len(full) == 5
    assert sum(int(r.shares.replace(",", "")) for r in full) == 6034496


def test_ownership_promoters_and_order_book_parsers():
    shp = """Our shareholding pattern
(A)
Promoters and
Promoter Group
4
1,06,42,300
-
- 1,06,42,300
18.57
(B)
Public
167
4,47,35,100
-
78.10
(C2)
Shares held
by Employee
Trusts
1
19,04,700
3.33
Total
172
5,72,82,100
100.00
"""
    rows = parse_shareholding({129: shp})
    assert [(r.label, r.shares, r.pct) for r in rows] == [
        ("Promoters and promoter group", "1,06,42,300", "18.57"),
        ("Public shareholders", "4,47,35,100", "78.10"),
        ("Employee trust", "19,04,700", "3.33"),
        ("Total", "5,72,82,100", "100.00"),
    ]
    ph = parse_promoters_holding({119: "our Promoters hold 9,982,600 Equity Shares, which constitutes 17.43% of the paid-up capital."})
    assert (ph.shares, ph.pct) == ("9,982,600", "17.43")
    ob = parse_order_book({28: "our international \norder book of \u20b959.03 million outstanding",
                           50: "we had an order book of \u20b9 3,142.40 million."})
    assert ob[0] == "3,142.40" and ob[2] == 50
