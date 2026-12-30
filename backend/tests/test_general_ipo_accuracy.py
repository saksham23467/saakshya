"""General-IPO accuracy upgrades: accounting schedule classifier, NBFC component sums,
ToC page routing, multi-page table stitching, unit headers and the incorporation rule."""

import json
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from saakshya.catalog import load_field_catalog
from saakshya.db import make_engine, make_session_factory, utc_now  # noqa: F401
from saakshya.domain import Confidentiality, DocType, IssueProfile, LifecycleStage, ParseStatus
from saakshya.extract.accounting_schedule import (
    classify_schedule,
    debt_equity,
    is_debt_equity_label,
    is_net_worth_label,
    is_not_applicable,
    nbfc_borrowing_components,
    net_worth_from_components,
    not_applicable_fields,
    sum_components,
)
from saakshya.extract.rules import incorporation
from saakshya.extract.tables import detect_unit_header
from saakshya.models import Case, Document, Page
from saakshya.parse.table_stitch import TableBlock, locate_quote, stitch_tables
from saakshya.parse.toc import build_toc_route, focus_pages, page_offset
from tests.fixtures.tables import make_page

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATALOG = load_field_catalog(ROOT / "config" / "field_catalog.yaml", ROOT / "config" / "rhp_sections.yaml")


def _lines(lines):
    return make_page([(50, 60 + i * 14, s) for i, s in enumerate(lines)])


@pytest.fixture
def case(session):
    c = Case(slug="g", issuer_name="Tata Capital Limited", issue_profile=IssueProfile.mainboard,
             lifecycle_stage=LifecycleStage.post_anchor, as_of=utc_now())
    session.add(c)
    session.commit()
    return c


def _doc(session, case, pages):
    d = Document(case_id=case.id, doc_type=DocType.rhp, file_name="rhp.pdf", source_owner="x",
                 confidentiality=Confidentiality.public, sha256="1" * 64, storage_path="p",
                 parse_status=ParseStatus.parsed)
    session.add(d)
    session.flush()
    for i, (words, text) in enumerate(pages, 1):
        session.add(Page(document_id=d.id, page_no=i, width_pt=612, height_pt=792, text=text,
                         words_json=json.dumps([w.model_dump() for w in words])))
    session.commit()
    return d


# --- accounting schedule -------------------------------------------------------------------

def test_classifier_detects_nbfc_division_iii():
    r = classify_schedule([
        "TATA CAPITAL LIMITED",
        "Our Company is registered with the RBI as a non-banking financial company.",
        "Restated financial information prepared as per Division III of Schedule III",
        "Debt securities Borrowings (other than debt securities) Subordinated liabilities",
    ])
    assert r.schedule == "nbfc_div3"
    assert "Division III" in r.label


def test_classifier_detects_bank_and_insurer_and_defaults_to_division_ii():
    bank = classify_schedule(["Our Bank is a scheduled commercial bank under the Banking Regulation Act, 1949"])
    assert bank.schedule == "banking"
    ins = classify_schedule(["IRDAI", "Revenue account of the policyholders' account", "solvency margin"])
    assert ins.schedule == "insurance"
    mfg = classify_schedule(["We design, develop and manufacture sensing systems", "Inventories", "EBITDA"])
    assert mfg.schedule == "ind_as_div2"


def test_nbfc_fields_not_presented_are_not_applicable():
    assert is_not_applicable("financial.ebitda", "nbfc_div3")
    assert is_not_applicable("financial.inventories", "nbfc_div3")
    assert not is_not_applicable("financial.pat", "nbfc_div3")
    assert not_applicable_fields("ind_as_div2") == frozenset()


def test_nbfc_borrowing_components_sum_to_total_borrowings():
    text = "\n".join([
        "SUMMARY OF RESTATED CONSOLIDATED BALANCE SHEET",
        "(₹ in million, unless otherwise stated)",
        "Debt securities 897,453.9 651,867.1 8,01,415.7 605,036.8 513,755.8",
        "Borrowings (Other than debt securities) 1,124,893.3 1,082,233.4 1,186,204.0 791,428.8 549,341.3",
        "Subordinated liabilities 96,168.8 97,565.8 96,529.6 85,387.3 70,262.0",
    ])
    rows = nbfc_borrowing_components(text, 5)
    assert set(rows) == {"debt_securities", "borrowings_other", "subordinated"}
    totals = sum_components(rows)
    assert totals[0] == Decimal("2118516.0")  # = printed Total Borrowings 2,118,516.0 million
    assert totals[2] == Decimal("2084149.3")


def test_nbfc_components_on_separate_lines_and_printed_total_short_circuits():
    text = "\n".join([
        "Debt securities", "897,453.9", "651,867.1",
        "Borrowings (other than debt securities)", "1,124,893.3", "1,082,233.4",
        "Subordinated liabilities", "96,168.8", "97,565.8",
    ])
    rows = nbfc_borrowing_components(text, 2)
    assert sum_components(rows) == [Decimal("2118516.0"), Decimal("1831666.3")]
    assert nbfc_borrowing_components(text + "\nTotal borrowings 2,118,516.0 1,831,666.3", 2) == {}


def test_nbfc_equity_labels_and_ratios():
    assert is_net_worth_label("Total equity")
    assert is_net_worth_label("Other equity")
    assert is_debt_equity_label("Debt-Equity Ratio")
    assert is_debt_equity_label("Total Borrowings to Total Equity")
    assert debt_equity(Decimal("2118.5"), Decimal("323.86")) == Decimal("6.54")
    assert net_worth_from_components(Decimal("395.1"), Decimal("2843.4")) == Decimal("3238.5")


# --- incorporation -------------------------------------------------------------------------

def test_incorporation_prefers_issuer_original_1991_over_other_entity_1994(session, case):
    cover = _lines([
        "TATA CAPITAL LIMITED",
        "Our Company was incorporated as 'Primal Investments & Finance Limited' as a public limited company",
        "under the Companies Act, 1956, pursuant to the certificate of incorporation dated March 8, 1991, issued by the",
        "Additional Registrar of Companies, Maharashtra at Bombay.",
    ])
    history = _lines([
        "Tata Securities was originally incorporated as a public limited company under the Companies Act, 1956,",
        "pursuant to a certificate of incorporation dated September 7, 1994, with the Registrar of Companies,",
    ])
    d = _doc(session, case, [cover, history])
    got = incorporation(session, case.id, d, catalog=CATALOG)
    assert [c.value for c in got] == ["1991-03-08"]


def test_incorporation_still_reads_originally_incorporated_cover(session, case):
    cover = _lines([
        "Our Company was originally incorporated as \"Sarnoff Innovative Technologies Private Limited\" as a private",
        "limited company under the Companies Act, 1956, pursuant to a certificate of incorporation dated December 18,",
        "2003, issued by the Registrar of Companies. The name was later changed pursuant to a certificate of",
        "incorporation dated August 14, 2008.",
    ])
    d = _doc(session, case, [cover])
    assert [c.value for c in incorporation(session, case.id, d, catalog=CATALOG)] == ["2003-12-18"]


# --- unit headers --------------------------------------------------------------------------


def test_unit_header_detection():
    assert detect_unit_header("(₹ in million, except per share data)")[0] == "million"
    assert detect_unit_header("(Rs. in crores)")[0] == "crore"
    assert detect_unit_header("(₹ in lakh)")[0] == "lakh"
    assert detect_unit_header("Face value ₹ 2 per share") is None


# --- ToC routing ---------------------------------------------------------------------------

def _page(no, text, printed=None):
    words = []
    if printed is not None:
        words = [{"text": str(printed), "x0": 300, "y0": 760, "x1": 312, "y1": 770}]
    return SimpleNamespace(page_no=no, text=text, words_json=json.dumps(words), height_pt=792)


ALIASES = {
    "SUMMARY OF THE OFFER DOCUMENT": "summary_of_offer_document",
    "OBJECTS OF THE OFFER": "objects_of_the_offer",
    "CAPITAL STRUCTURE": "capital_structure",
    "OUR PROMOTERS AND PROMOTER GROUP": "our_promoters",
    "RESTATED FINANCIAL INFORMATION": "restated_financial_information",
    "BASIS FOR OFFER PRICE": "basis_for_offer_price",
    "OUTSTANDING LITIGATION AND MATERIAL DEVELOPMENTS": "outstanding_litigation",
    "DEFINITIONS AND ABBREVIATIONS": "definitions",
}


def _toc_doc():
    toc = "\n".join([
        "TABLE OF CONTENTS",
        "DEFINITIONS AND ABBREVIATIONS ......... 1",
        "SUMMARY OF THE OFFER DOCUMENT ......... 16",
        "CAPITAL STRUCTURE ......... 90",
        "OBJECTS OF THE OFFER ......... 120",
        "BASIS FOR OFFER PRICE ......... 130",
        "OUR PROMOTERS AND PROMOTER GROUP ......... 300",
        "RESTATED FINANCIAL INFORMATION ......... 320",
        "OUTSTANDING LITIGATION AND MATERIAL DEVELOPMENTS ......... 450",
    ])
    pages = [_page(1, "cover"), _page(2, "risk"), _page(3, toc)]
    for n in range(4, 501):
        pages.append(_page(n, f"body {n}", printed=n - 5))  # printed = pdf - 5
    return pages


def test_toc_route_detects_printed_page_offset_and_ranges():
    pages = _toc_doc()
    assert page_offset(pages) == 5
    route = build_toc_route(pages, ALIASES, 500)
    assert route.usable and route.offset == 5
    assert route.ranges["capital_structure"][0] == 95
    assert route.topic_range("objects_of_the_offer")[0] == 125
    assert route.topic_range("restated_financials") == (325, 454)
    assert route.topic_range("promoters")[0] == 305


def test_toc_focus_narrows_and_falls_back():
    route = build_toc_route(_toc_doc(), ALIASES, 500)
    refs = [SimpleNamespace(document_id=1, page_no=n) for n in (10, 96, 100, 300)]
    kept = focus_pages(refs, {1: route}, ["capital_structure"])
    assert [r.page_no for r in kept] == [96, 100]
    # no usable ToC -> unchanged
    assert focus_pages(refs, {}, ["capital_structure"]) is refs
    # narrowing to nothing -> unchanged
    only_outside = [SimpleNamespace(document_id=1, page_no=10)]
    assert focus_pages(only_outside, {1: route}, ["capital_structure"]) is only_outside


def test_toc_absent_is_not_usable():
    pages = [_page(n, "scanned page", printed=n) for n in range(1, 30)]
    assert not build_toc_route(pages, ALIASES, 29).usable


# --- table stitching -----------------------------------------------------------------------

def test_continuation_table_carries_headers_forward():
    first = TableBlock(page_no=396, rows=[
        ["Particulars", "30-Jun-26", "31-Mar-26", "31-Mar-25"],
        ["Total Borrowings", "1,297.16", "1,160.64", "781.35"],
    ])
    cont = TableBlock(page_no=397, rows=[
        ["Less: Cash and Cash Equivalents", "(71.40)", "(161.79)", "(1,009.72)"],
        ["Total Equity (B)", "5,385.37", "5,531.59", "4,901.38"],
    ])
    out = stitch_tables([first, cont])
    assert len(out) == 1
    assert out[0].pages == [396, 397]
    md = out[0].markdown()
    assert "p.396-397" in md
    assert "| Particulars | 30-Jun-26 | 31-Mar-26 | 31-Mar-25 |" in md
    assert "Total Equity (B)" in md and "Total Borrowings" in md


def test_unrelated_next_table_is_not_stitched():
    a = TableBlock(page_no=10, rows=[["Particulars", "FY26"], ["Revenue", "10"]])
    b = TableBlock(page_no=11, rows=[["Name", "Role", "Date"], ["A", "B", "C"]])
    assert len(stitch_tables([a, b])) == 2


def test_quote_spanning_two_pages_is_located():
    texts = {396: "Borrowings note Total Borrowings 1,297.16", 397: "Less: Cash and Cash Equivalents (71.40)"}
    assert locate_quote("Total Borrowings 1,297.16", texts) == [396]
    assert locate_quote("Total Borrowings 1,297.16 Less: Cash and Cash Equivalents", texts) == [396, 397]
    assert locate_quote("not anywhere", texts) == []


# --- NBFC borrowings extractor on stored Tata Capital pages (offline, from the parsed text) ---

def test_nbfc_borrowings_extractor_sums_components_and_passes_gates(session, case):
    from saakshya.extract.nbfc_borrowings import nbfc_borrowings
    from saakshya.verify.score import gate2

    cover = _lines([
        "TATA CAPITAL LIMITED",
        "Our Company is registered as a non-banking financial company with the Reserve Bank of India.",
        "Our Company was incorporated as 'Primal Investments & Finance Limited' pursuant to the certificate of incorporation dated March 8, 1991,",
    ])
    from tests.fixtures.tables import right

    cols = (380, 470, 560)

    def row(y, label, vals):
        return [(50, y, label), *[(right(x, v), y, v) for x, v in zip(cols, vals, strict=True)]]

    table = make_page([
        (50, 50, "SUMMARY OF RESTATED CONSOLIDATED BALANCE SHEET"),
        (50, 64, "(Rs. in million, unless otherwise stated)"),
        (300, 80, "As at June 30,"), (410, 80, "As at March 31,"), (500, 80, "As at March 31,"),
        (right(380, "2025"), 92, "2025"), (right(470, "2025"), 92, "2025"), (right(560, "2024"), 92, "2024"),
        *row(110, "Debt securities", ["897,453.9", "8,01,415.7", "605,036.8"]),
        *row(124, "Borrowings (Other than debt securities)", ["1,124,893.3", "1,186,204.0", "791,428.8"]),
        *row(138, "Subordinated liabilities", ["96,168.8", "96,529.6", "85,387.3"]),
    ])
    d = _doc(session, case, [cover, table])
    got = nbfc_borrowings(session, case.id, d, catalog=CATALOG)
    vals = {c.period: c.value for c in got}
    assert vals.get("FY2025") == "208414.93"
    assert vals.get("FY2024") == "148185.29"
    spec = CATALOG.get("financial.total_borrowings")
    for c in got:
        page = session.scalar(select(Page).where(Page.document_id == d.id, Page.page_no == c.page_no))
        assert gate2(c, page, spec).result == "pass", gate2(c, page, spec)


def test_nbfc_borrowings_skips_non_nbfc(session, case):
    from saakshya.extract.nbfc_borrowings import nbfc_borrowings

    d = _doc(session, case, [_lines(["We manufacture defence electronics", "Total borrowings 100"])])
    assert nbfc_borrowings(session, case.id, d, catalog=CATALOG) == []
