from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from saakshya.analyse.cme import cme_values, read_cme

CME = Path(__file__).resolve().parents[2] / "data/cases/tonbo/synthetic/cme_summary_2026-09-30.xlsx"
DEFENCE = "Defence & Aerospace Electronics"


def test_real_workbook():
    c = read_cme(CME, issuer_label="Tonbo", bank_industry=DEFENCE)
    assert c.as_on == date(2026, 9, 30)
    assert c.bank_net_worth == Decimal(12400)
    assert c.capital_and_reserves == Decimal(12650)
    assert c.capital_funds == Decimal(13900)
    assert c.mainboard_ipo_exposure == Decimal(1236)
    assert c.sme_ipo_exposure == Decimal(0)
    assert c.direct_cme_exposure == Decimal("1246.75")
    assert c.overall_cme_exposure == Decimal(960)
    assert c.industry_exposure_existing == Decimal(14)
    assert c.issuer_existing_shares == Decimal(0)
    assert c.confirmed["issuer_existing_shares"] is True
    assert c.sources["issuer_existing_shares"] == "CME summary, Exposure row 7"
    assert c.sources["bank_net_worth"] == "CME summary, Capital row 3"
    assert c.net_worth_basis == "audited balance sheet as at 31-Mar-2026"
    assert len(c.holdings) == 7


def test_statement_that_disagrees_with_itself_is_a_warning():
    # The twin mirrors the Bank's own statement: its headline CME is below the portfolio total.
    c = read_cme(CME, issuer_label="Tonbo", bank_industry=DEFENCE)
    assert c.warnings == (
        (
            "direct capital market exposure (1246.75 crore) exceeds the overall exposure "
            "(960 crore): check the statement"
        ),
    )


def test_unknown_issuer_is_unconfirmed():
    c = read_cme(CME, issuer_label="Nobody Ltd", bank_industry=DEFENCE)
    assert c.issuer_existing_shares is None
    assert c.confirmed["issuer_existing_shares"] is False
    assert "issuer_existing_shares" not in cme_values(c)


def test_cme_values_keys():
    v = cme_values(read_cme(CME, issuer_label="Tonbo", bank_industry=DEFENCE))
    assert v == {
        "bank_net_worth": Decimal(12400), "capital_and_reserves": Decimal(12650),
        "capital_funds": Decimal(13900), "mainboard_ipo_exposure": Decimal(1236),
        "sme_ipo_exposure": Decimal(0), "direct_cme_exposure": Decimal("1246.75"),
        "overall_cme_exposure": Decimal(960), "issuer_existing_shares": Decimal(0),
        "industry_exposure_existing": Decimal(14),
    }  # fmt: skip


def _edited(tmp_path, edit):
    import openpyxl

    wb = openpyxl.load_workbook(CME)
    edit(wb)
    out = tmp_path / "cme.xlsx"
    wb.save(out)
    return out


def _read(p, label="Tonbo"):
    return read_cme(p, issuer_label=label, bank_industry=DEFENCE)


def _row(ws, label: str) -> int:
    return next(r for r in range(3, ws.max_row + 1) if ws.cell(r, 1).value == label)


def test_blank_or_text_cost_makes_exposure_unknown(tmp_path):
    for bad in (None, "n/a", "=1+1"):  # a formula without a cached value reads as blank too

        def edit(wb, bad=bad):
            ws = wb["Holdings"]
            ws.cell(_row(ws, "Issuer 04"), 7).value = bad  # the defence holding

        c = _read(_edited(tmp_path, edit))
        assert c.industry_exposure_existing is None
        assert "industry_exposure_existing" not in cme_values(c)


def test_blank_net_worth_is_unknown_not_zero(tmp_path):
    def edit(wb):
        wb["Capital"]["B3"] = None

    c = _read(_edited(tmp_path, edit))
    assert c.bank_net_worth is None and "bank_net_worth" not in cme_values(c)


def test_missing_header_named(tmp_path):
    def edit(wb):
        wb["Holdings"]["C2"] = "Sector"

    with pytest.raises(ValueError, match="Industry"):
        _read(_edited(tmp_path, edit))


def test_missing_sheet_named(tmp_path):
    def edit(wb):
        del wb["Capital"]

    with pytest.raises(ValueError, match="no Capital sheet"):
        _read(_edited(tmp_path, edit))


def test_duplicate_item_rejected(tmp_path):
    def edit(wb):
        wb["Capital"].append(["Net worth", 1])

    with pytest.raises(ValueError, match="more than once"):
        _read(_edited(tmp_path, edit))


def test_row_skipped_only_when_every_cell_blank(tmp_path):
    def edit(wb):
        ws = wb["Holdings"]
        ws.append([None, "Group A", DEFENCE, "Mainboard IPO", None, 1, 7])  # no issuer, still counts

    assert _read(_edited(tmp_path, edit)).industry_exposure_existing == Decimal(21)


def test_portfolio_total_that_disagrees_with_the_holdings_is_a_warning(tmp_path):
    def edit(wb):
        ws = wb["Exposure"]
        ws.cell(_row(ws, "Mainboard IPO investments"), 2).value = 1300

    c = _read(_edited(tmp_path, edit))
    assert any("Mainboard IPO holdings add up to 1236" in w for w in c.warnings)


def test_issuer_match_is_whole_label(tmp_path):
    assert _read(CME, "tonbo ").confirmed["issuer_existing_shares"] is True
    assert _read(CME, "Ton").confirmed["issuer_existing_shares"] is False


def test_issuer_row_without_shares_is_unconfirmed(tmp_path):
    def edit(wb):
        ws = wb["Exposure"]
        ws.cell(_row(ws, "Issuer under review (Tonbo)"), 3).value = None

    c = _read(_edited(tmp_path, edit))
    assert c.confirmed["issuer_existing_shares"] is False


def test_lookalike_holding_leaves_the_existing_holding_unconfirmed(tmp_path):
    def edit(wb):
        wb["Holdings"].append(["Tonbo Imaging Holdings", "G", "Consumer", "Mainboard IPO", None, 1, 3])

    c = _read(_edited(tmp_path, edit))
    assert c.confirmed["issuer_existing_shares"] is False
    assert c.sources["issuer_existing_shares"] == "possible issuer holding: Tonbo Imaging Holdings"
    assert "issuer_existing_shares" not in cme_values(c)

    def edit2(wb):
        wb["Holdings"].append(["Acme Corp", "G", "Consumer", "Mainboard IPO", None, 1, 3])

    c = _read(_edited(tmp_path, edit2))
    assert c.confirmed["issuer_existing_shares"] is True and c.issuer_existing_shares == 0
