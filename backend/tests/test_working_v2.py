"""Tests for the upgraded 14-sheet institutional IPO Working Excel v2."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import openpyxl
import pytest

from saakshya.access import MASKED_TEXT, mask_analysis
from saakshya.extract.guards import AnchorAllocationRow
from saakshya.render.recalc import verify_recalc
from saakshya.render.working import Lookups, build_working, write_working
from saakshya.render.working_extras import (
    DirectorRow,
    PeerDetailRow,
    SellingShareholderRow,
    WorkingExtras,
)
from saakshya.render.working_v2_core import TABS_V2
from tests.test_masked_render import _leaks
from tests.test_working import OMAP, PERIODS, RULES, SPECS, analysis, facts_for


def _sample_extras() -> WorkingExtras:
    return WorkingExtras(
        anchor_rows=(
            AnchorAllocationRow(serial=1, name="SBI Infrastructure Fund", shares=200000, amount_cr="14.00", pct="60.00%"),
            AnchorAllocationRow(serial=2, name="Goldman Sachs India Equity Portfolio", shares=133333, amount_cr="9.33", pct="40.00%"),
        ),
        anchor_cite="Anchor Allocation Letter p.1",
        selling_shareholders=(
            SellingShareholderRow(
                serial=1, name="Founder Promoter", category="Promoter", offered_shares=500000,
                consent_date="Dec 19, 2025", board_resolution_date="", page_no=463, quote="500,000 shares",
            ),
            SellingShareholderRow(
                serial=2, name="PE Investor Fund", category="Investor", offered_shares=1000000,
                consent_date="Dec 19, 2025", board_resolution_date="", page_no=463, quote="1,000,000 shares",
            ),
        ),
        directors=(
            DirectorRow(
                serial=1, name="Jane Chairperson", designation="Chairperson & Independent Director",
                category="Independent Director", age=56, din="00011111",
                period_of_directorship="5 years", bio_summary="Veteran industry executive", page_no=305, quote="Independent",
            ),
            DirectorRow(
                serial=2, name="John Founder", designation="Managing Director & CEO",
                category="Executive Director", age=48, din="00022222",
                period_of_directorship="10 years", bio_summary="Co-founder and CEO", page_no=305, quote="Executive",
            ),
        ),
        peers=(
            PeerDetailRow(
                name="Peer Alpha Ltd", basis="Consolidated", revenue_cr=Decimal("500.00"),
                face_value=Decimal("2"), closing_price=Decimal("1000.00"), pe_reported=Decimal("48.50"),
                eps_basic=Decimal("20.00"), eps_diluted=Decimal("20.00"), ronw_pct=Decimal("18.00"),
                nav_per_share=Decimal("100.00"), page_no=146, quote="Peer Alpha",
            ),
            PeerDetailRow(
                name="Peer Beta Ltd", basis="Consolidated", revenue_cr=Decimal("900.00"),
                face_value=Decimal("2"), closing_price=Decimal("1600.00"), pe_reported=Decimal("80.00"),
                eps_basic=Decimal("20.00"), eps_diluted=Decimal("20.00"), ronw_pct=Decimal("22.00"),
                nav_per_share=Decimal("160.00"), page_no=146, quote="Peer Beta",
            ),
        ),
        peer_industry_pe={"highest": Decimal("80.00"), "lowest": Decimal("48.50"), "average": Decimal("65.00")},
    )


def test_v2_workbook_has_14_sheets_au_labels_and_zero_missing_review(tmp_path):
    a = analysis()
    lk = Lookups({1: "RHP"}, {1: "rhp.pdf"}, {}, extras=_sample_extras())
    path = tmp_path / "working_v2.xlsx"
    model = build_working(a, OMAP, SPECS, PERIODS, synthetic=True, rules=RULES, lookups=lk)
    expected = write_working(model, path)

    rep = verify_recalc(path, expected)
    assert rep.mismatches == [], rep.mismatches

    wb = openpyxl.load_workbook(path, data_only=False)
    assert wb.sheetnames == TABS_V2
    assert len(wb.sheetnames) == 14

    # Verify zero literal Missing / MISSING / REVIEW cells across all 14 sheets
    bad = []
    formula_count = 0
    for ws in wb:
        for row in ws.iter_rows(values_only=True):
            for v in row:
                if isinstance(v, str):
                    if v.startswith("="):
                        formula_count += 1
                    if v.strip() in ("Missing", "MISSING", "REVIEW"):
                        bad.append((ws.title, v))
    assert bad == [], bad
    assert formula_count > 350

    # Verify key AU Bank reference labels exist
    au_sum_vals = {
        str(c.value) for row in wb["IPO Summary (AU)"].iter_rows() for c in row if c.value is not None
    }
    for required_lbl in (
        "Issue Size (In Crs)",
        "Anchor @ upperband",
        "Anchor (60% Of QIB)",
        "Actual Anchor Allocation",
        "Full Book Size (Total Issue (Less) Anchor Investors)",
        "Pre Issue Equity Shares",
        "Post Issue Equity Shares",
        "Shareholding of Promoters",
        "Shareholding of Public",
    ):
        assert required_lbl in au_sum_vals, f"Missing AU label: {required_lbl}"

    au_wrk_vals = {
        str(c.value) for row in wb["IPO Working (AU)"].iter_rows() for c in row if c.value is not None
    }
    for required_lbl in (
        "Appln for",
        "Cost of Borrowing through TREPS",
        "Less Interest Rate of Bank FD for 7 days",
        "Total Outlay",
        "Pro Rata Allot. (No of Shares)",
        "Expected Return (Net of cost)",
        "% Return (Annld.)",
    ):
        assert required_lbl in au_wrk_vals, f"Missing AU working label: {required_lbl}"


def test_v2_masked_workbook_withholds_dcm_numbers(tmp_path):
    full = analysis()
    masked = mask_analysis(full, SPECS, "internal")
    lk = Lookups({1: "RHP"}, {1: "rhp.pdf"}, {}, extras=_sample_extras())
    path = tmp_path / "working_v2_internal.xlsx"
    model = build_working(
        masked, OMAP, SPECS, PERIODS, synthetic=True, rules=RULES, lookups=lk, masked=True
    )
    expected = write_working(model, path)
    rep = verify_recalc(path, expected)
    assert rep.mismatches == [], rep.mismatches
    assert _leaks(path) == [], _leaks(path)[:5]
    wb = openpyxl.load_workbook(path)
    assert any(
        c.value == MASKED_TEXT
        for row in wb["IPO Working (AU)"].iter_rows()
        for c in row
    )
