"""Regression tests for general (non-case-specific) extraction and rendering fixes."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from saakshya.catalog import load_field_catalog
from saakshya.db import Base
from saakshya.domain import DocType, ParseStatus, Unit
from saakshya.extract.guards import (
    AnchorAllocationRow,
    is_disqualified_candidate,
    normalise_extracted_value,
    parse_anchor_allocation_table,
    smart_title,
)
from saakshya.extract.llm_extract import case_periods
from saakshya.extract.rules import CASH_FLOW_PAGE, _ANCHOR_MF, _cover_name_case, anchor_letter
from saakshya.extract.tables import unit_scale
from saakshya.models import Case, Document, FieldCandidate, Page
from saakshya.render.bank_note import NoteContext, anchor_quality
from saakshya.render.note_tables import Table, section_tables
from saakshya.render.note import Note, NoteLine, NoteSectionModel
from saakshya.verify.score import drop_disqualified_claims


@pytest.fixture
def mem_session():
    eng = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        yield s


# --- Bug 1: unit_scale prose + per-share parentheticals -------------------------------------

def test_unit_scale_ignores_per_share_inr_and_reads_prose_millions():
    page_text = (
        "Annexure II - Restated Statement of Profit and Loss\n"
        "Revenue from operations 243,666.38\n"
        "Basic earnings per share (INR) 32.45\n"
        "Diluted earnings per share (INR) 32.45\n"
        "All amounts are in INR Millions, unless otherwise stated\n"
    )
    assert unit_scale(page_text) == "million"


def test_unit_scale_reads_prose_lakhs_and_crores():
    assert unit_scale("All figures are in Rs. Lakhs except per share data") == "lakh"
    assert unit_scale("Amounts stated in ₹ Crores") == "crore"


# --- Bug 2: case_periods capped by parsed RHP doc_date --------------------------------------

def test_case_periods_caps_by_rhp_doc_date(mem_session: Session):
    c = Case(
        slug="older-ipo",
        issuer_name="Older Issuer Ltd",
        issue_profile="mainboard",
        lifecycle_stage="bidding",
        as_of=datetime(2026, 12, 21, 10, 0),
    )
    mem_session.add(c)
    mem_session.flush()
    mem_session.add(
        Document(
            case_id=c.id,
            doc_type=DocType.rhp,
            doc_date=date(2025, 9, 30),
            parse_status=ParseStatus.parsed,
            file_name="rhp.pdf",
            source_owner="sebi",
            confidentiality="public",
            storage_path="rhp.pdf",
            sha256="abc123",
            hierarchy_rank=1,
        )
    )
    mem_session.flush()
    assert case_periods(mem_session, c.id) == ["Q1FY2026", "FY2025", "FY2024", "FY2023"]


# --- Bug 3 & 4: Ind-AS / NBFC catalog labels & cash-flow page regex -------------------------

def test_cash_flow_page_regex_matches_statement_for_cash_flow():
    assert CASH_FLOW_PAGE.search("restated consolidated statement for cash flow")
    assert CASH_FLOW_PAGE.search("statement of cash flows")


def test_field_catalog_has_indas_nbfc_total_aliases():
    cfg = Path(__file__).resolve().parents[2] / "config"
    cat = load_field_catalog(cfg / "field_catalog.yaml", cfg / "rhp_sections.yaml")
    assert "Total revenue from operations" in cat.get("financial.revenue_from_operations").aliases
    assert "Depreciation, amortisation and impairment" in cat.get("financial.depreciation").row_labels
    assert "Net cash used in operating activities" in cat.get("financial.cash_from_operations").aliases
    assert "Other equity" in cat.get("financial.reserves_and_surplus").aliases
    assert any("capital advances" in a for a in cat.get("financial.capex").aliases)


def test_nbfc_revenue_subline_disqualified():
    reason = is_disqualified_candidate(
        "financial.revenue_from_operations",
        "- Fee and commission income 3,476.3 17,797.5",
        row_label="Fee and commission income",
        extractor="llm:bedrock:qwen",
    )
    assert reason is not None


# --- Bug 5: Pure-OFS fresh-issue guard ------------------------------------------------------

def test_pure_ofs_disqualifies_fresh_issue_fields():
    assert is_disqualified_candidate(
        "issue.fresh_issue_shares",
        "Offer for Sale of up to 101,815,859 equity shares",
        extractor="llm:bedrock:qwen:rhp_chunk",
        pure_ofs=True,
        value="101815859",
    ) is not None
    assert is_disqualified_candidate(
        "issue.fresh_issue_size",
        "Offer for Sale aggregating up to ₹ 11,607 crore",
        extractor="llm:bedrock:qwen:rhp_chunk",
        pure_ofs=True,
        value="11607",
    ) is not None


def test_drop_disqualified_claims_does_not_treat_mixed_ipo_as_pure_ofs():
    cands = [
        FieldCandidate(case_id=1, field_id="issue.issue_type", value="Fresh Issue and Offer for Sale", extractor="llm:x", status="found", run_id="r"),
        FieldCandidate(case_id=1, field_id="issue.fresh_issue_shares", value="210000000", quote="Fresh Issue of 210,000,000 Equity Shares", extractor="llm:x", status="found", run_id="r"),
    ]
    kept = drop_disqualified_claims(cands)
    assert any(c.field_id == "issue.fresh_issue_shares" for c in kept)


# --- Bug 6: Unconstrained chunk prose & numeric range guards --------------------------------

def test_chunk_prose_and_range_guards():
    assert is_disqualified_candidate(
        "issue.issue_type", "100% Book Built Offer", extractor="llm:x:rhp_chunk", value="100% Book Built Offer"
    ) is not None
    assert is_disqualified_candidate(
        "issue.issue_type", "Fresh Issue and Offer for Sale", extractor="llm:x:rhp_chunk", value="Fresh Issue and Offer for Sale"
    ) is None
    assert is_disqualified_candidate(
        "issue.selling_shareholders", "by the Selling Shareholder", extractor="llm:x:rhp_chunk", value="The Selling Shareholder"
    ) is not None
    assert is_disqualified_candidate(
        "issue.retail_reservation_pct", "Not less than 166,118,498 Equity Shares", extractor="llm:x:rhp_chunk", value="166118498"
    ) is not None
    assert is_disqualified_candidate(
        "issue.retail_reservation_pct", "Not less than 35% of the Net Offer", extractor="llm:x:rhp_chunk", value="35"
    ) is None
    assert is_disqualified_candidate(
        "issue.fresh_issue_size",
        "Fresh Issue Up to 210,000,000 Equity Shares aggregating up to ₹[●] million",
        extractor="llm:x:rhp_chunk",
        value="2.1E+8",
    ) is not None
    assert is_disqualified_candidate(
        "issuer.industry", "renewable energy sector.", extractor="llm:x:rhp_chunk", value="Renewable Energy Sector"
    ) is not None
    assert is_disqualified_candidate(
        "issuer.industry",
        "23. Alternative Asset Management (AIFs) Landscape in India",
        extractor="llm:x:rhp_chunk",
        value="Alternative Asset Management (AIFs) Landscape in India",
    ) is not None
    assert normalise_extracted_value(
        "issue.registrar",
        "MUFG Intime India Private Limited (formerly Link Intime India Private Limited)",
    ) == "MUFG Intime India Private Limited"


# --- Bug 7: Acronym casing ------------------------------------------------------------------

def test_acronym_casing_preserves_corporate_and_financial_acronyms():
    assert _cover_name_case("LG ELECTRONICS INC.") == "LG Electronics Inc."
    assert _cover_name_case("CECILIA D'SOUZA") == "Cecilia D'Souza"
    assert smart_title("HDFC MUTUAL FUND - SBI & ICICI PRUDENTIAL AIA (ULIF 074 FG2)") == (
        "HDFC Mutual Fund - SBI & ICICI Prudential AIA (ULIF 074 FG2)"
    )


# --- Bug 8: anchor_letter dotted/undotted serials and MF sentence ---------------------------

def test_anchor_mf_regex_handles_comma_and_which_have():
    s = (
        "Out of the total allocation of 14,23,87,284 Equity Shares to the Anchor Investors, "
        "5,06,25,668 Equity Shares (i.e., 35.55% of the total allocation to Anchor Investors) "
        "were allocated to 18 domestic mutual funds, which have applied through a total of 59 schemes."
    )
    m = _ANCHOR_MF.search(s)
    assert m is not None
    assert (m[2], m[3], m[4]) == ("35.55", "18", "59")


# --- Tightened Tonbo guards: debt_equity and litigation -------------------------------------

def test_debt_equity_guard_rejects_gearing_and_unlabelled_ratios():
    assert is_disqualified_candidate(
        "financial.debt_equity",
        "Capital gearing ratio 0.06",
        row_label="Capital gearing ratio",
        extractor="llm:bedrock:qwen:rhp_chunk",
        value="0.06",
    ) is not None
    assert is_disqualified_candidate(
        "financial.debt_equity",
        "Gearing 0.03",
        row_label="Gearing",
        extractor="llm:bedrock:qwen:rhp_chunk",
        value="0.03",
    ) is not None
    assert is_disqualified_candidate(
        "financial.debt_equity",
        "Other financial ratio 0.03",
        row_label="Other ratio",
        extractor="llm:bedrock:qwen:rhp_chunk",
        value="0.03",
    ) is not None
    assert is_disqualified_candidate(
        "financial.debt_equity",
        "Debt-to-Equity ratio 0.24",
        row_label="Debt-to-Equity ratio",
        extractor="llm:bedrock:qwen:rhp_chunk",
        value="0.24",
    ) is None


def test_litigation_guard_rejects_single_subbucket_chunk():
    assert is_disqualified_candidate(
        "risk.litigation_amount",
        "Direct tax proceedings against our Company involving ₹ 2.316 crore",
        extractor="llm:bedrock:qwen:rhp_chunk",
        value="2.316",
    ) is not None
    assert is_disqualified_candidate(
        "risk.litigation_amount",
        "Summary of outstanding litigation involving our Company, Promoters and Directors: Total 12.50 crore",
        extractor="llm:bedrock:qwen:rhp_chunk",
        value="12.50",
    ) is None


# --- Added scope: Structured Anchor Investor table ------------------------------------------

def test_parse_anchor_allocation_table_handles_ulif_and_stops_at_total():
    pages = [
        (
            1,
            "S. No. Name of the Anchor Investor No. of Equity Shares allocated % of Anchor Investor Portion "
            "Bid Price (₹ per Equity Share) Total Amount Allocated (₹) "
            "1. SBI INFRASTRUCTURE FUND 2,49,690 6.84% 700.00 17,47,83,000.00 "
            "2. TATA AIA LIFE INSURANCE COMPANY LIMITED A/C FLEXI GROWTH FD II (ULIF 074 02/05/24 FG2 110) "
            "71,442 1.96% 700.00 5,00,09,400.00 "
            "TOTAL 3,21,132 22,47,92,400.00 "
            "Sr No. Name of Mutual Fund Scheme Total Amount Allocated (₹) "
            "1. SBI INFRASTRUCTURE FUND 2,49,690 6.84% 700.00 17,47,83,000.00",
        )
    ]
    rows, cite = parse_anchor_allocation_table(pages)
    assert len(rows) == 2
    assert cite == "Anchor allocation letter p.1"
    assert rows[0].name == "SBI Infrastructure Fund"
    assert rows[0].shares == 249690
    assert rows[0].amount_cr == "17.48"
    assert rows[0].pct == "6.84%"
    assert rows[1].name == "Tata AIA Life Insurance Company Limited A/C Flexi Growth FD II (ULIF 074 02/05/24 FG2 110)"


class _AnchorFiller:
    def resolve(self, r):
        return ("x", None, [])

    def fill(self, t):
        import re

        return re.sub(r"\{\{[^}]*\}\}", "x", t), False, []


def test_anchor_quality_renders_totals_only_and_keeps_compact_breakdown():
    from types import SimpleNamespace

    from saakshya.render import analysis_layer as al
    from saakshya.render.bank_note import _analysis_lines

    rows = tuple(
        AnchorAllocationRow(i, f"Investor {i}", 1000 * i, f"{i * 0.07:.2f}", f"{i:.2f}%")
        for i in range(1, 44)
    )
    ctx = NoteContext(anchor_rows=rows, anchor_cite="Anchor allocation letter p.1–4")
    fl = _AnchorFiller()
    first = SimpleNamespace(facts=[], metrics=[], run=SimpleNamespace(oversubscription="25"))
    lines = anchor_quality(fl, None, ctx)
    breakdown = _analysis_lines("anchor_breakdown", fl, first, ctx)
    sec = NoteSectionModel("Anchor Assessment", tuple(ln for ln in lines if ln.grid) + tuple(breakdown))
    note = Note("Test", "2026-10-17", "bidding", "a1", 1, (sec,), False, "")
    tbls = section_tables(note, sec)

    assert [t.title for t in tbls] == [
        "Anchor investor totals — Anchor allocation letter p.1–4",
        "Anchor investors by type",
        "Ten largest anchor investors — Anchor allocation letter p.1–4",
    ]
    total, types, top = tbls
    shares = sum(r.shares for r in rows)
    amount = sum(float(r.amount_cr) for r in rows)
    pct = sum(float(r.pct.rstrip("%")) for r in rows)
    assert total.headers == ("Anchor investors", "Shares allocated", "Amount (₹ Cr)", "% of anchor portion")
    assert [tuple(r) for r in total.rows] == [
        ("Total (43 anchor investors)", f"{shares:,}", f"{amount:,.2f}", f"{pct:.2f}%")
    ]
    assert total.kinds == ["issuer"]
    assert types.rows[-1][0] == "Total (43 anchor investors)"
    assert len(top.rows) == 11
    assert top.rows[0][1] == "Investor 43"
    assert top.rows[-1][1] == "Top 10 total"
    shown = {c for t in tbls for row in t.rows for c in row}
    assert "Investor 1" not in shown
    assert "Investor 33" not in shown
    assert all(c.strip() for t in (total, types) for row in t.rows for c in row)
    assert al.ND not in shown

    summary = next(ln for ln in lines if ln.label == "Largest anchor investors")
    assert summary.grid is None or not summary.grid
    assert "43 investors" in summary.text
    assert "Investor 43, Investor 42, Investor 41, Investor 40, Investor 39 and Investor 38" in summary.text
    assert "Investor 37" not in summary.text
    assert summary.citations == ("Anchor allocation letter p.1–4",)
    summary_sec = NoteSectionModel("Anchor Assessment", (summary,))
    rendered = section_tables(Note("Test", "2026-10-17", "bidding", "a1", 1, (summary_sec,), False, ""), summary_sec)
    assert rendered[0].rows[0][0] == "Largest anchor investors"
    assert rendered[0].rows[0][1] == summary.text

    mf_rows = tuple(
        AnchorAllocationRow(i, f"SBI Fund {i}" if i <= 2 else f"Other Pension Fund {i}", 100 * (10 - i), "1.00", "10.00%")
        for i in range(1, 8)
    )
    mf = anchor_quality(fl, None, NoteContext(anchor_rows=mf_rows))
    text = next(ln.text for ln in mf if ln.label == "Largest anchor investors")
    assert "including 2 domestic mutual fund schemes" in text
    assert "SBI Fund 1" in text

    single = anchor_quality(fl, None, NoteContext(anchor_rows=mf_rows[:1]))
    assert "1 investor" in next(ln.text for ln in single if ln.label == "Largest anchor investors")
    assert not any(ln.label in ("Largest anchor investors", "Anchor investors")
                   for ln in anchor_quality(fl, None, NoteContext()))


def test_anchor_quality_names_only_shows_count():
    named = tuple(f"Investor {i}" for i in range(1, 44))
    ln = anchor_quality(_AnchorFiller(), None, NoteContext(anchor_names=named))[-1]
    sec = NoteSectionModel("Anchor Assessment", (ln,))
    note = Note("Test", "2026-10-17", "bidding", "a1", 1, (sec,), False, "")
    t = section_tables(note, sec)[0]
    assert t.title == "Anchor investor totals — Anchor allocation letter"
    assert [tuple(r) for r in t.rows] == [("Total (43 anchor investors)", "43")]

    rows = tuple(AnchorAllocationRow(i, f"Investor {i}", None, None, None) for i in range(1, 44))
    ln = anchor_quality(_AnchorFiller(), None, NoteContext(anchor_rows=rows))[-1]
    assert ln.grid[1:] == (("Total (43 anchor investors)", "43"),)


def test_anchor_total_pct_rounding_shows_100_only_when_within_rounding_band():
    import re

    class _Fl:
        def resolve(self, r):
            return ("x", None, [])

        def fill(self, t):
            return re.sub(r"\{\{[^}]*\}\}", "x", t), False, []

    full = tuple(AnchorAllocationRow(i, f"Investor {i}", 100, "1.00", "2.33%") for i in range(1, 44))
    assert anchor_quality(_Fl(), None, NoteContext(anchor_rows=full))[-1].grid[-1][-1] == "100.00%"
    partial = (
        AnchorAllocationRow(1, "A", 249690, "17.48", "6.84%"),
        AnchorAllocationRow(2, "B", 136206, "9.53", "3.73%"),
    )
    assert anchor_quality(_Fl(), None, NoteContext(anchor_rows=partial))[-1].grid[-1][-1] == "10.57%"
    missing = tuple(
        AnchorAllocationRow(i, f"Investor {i}", 100, "1.00", None if i == 3 else "2.33%") for i in range(1, 44)
    )
    assert anchor_quality(_Fl(), None, NoteContext(anchor_rows=missing))[-1].grid[-1][-1] != "100.00%"
