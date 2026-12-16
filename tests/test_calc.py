"""Numerical accuracy: exact decimals, the Tonbo bridge, and the what-if cases."""

from decimal import Decimal

import pytest

from saakshya.engine import growth, market_cap, multiple, nav_per_share, offer_bridge, pat_margin, ronw, weighted_ronw, what_if
from saakshya.money import CalcError, D, crore_display


SHARES = Decimal("12174046")
PRICE = Decimal("700")
EMPLOYEE = Decimal("14000")
DISCOUNT = Decimal("65")
POST = Decimal("57282100")
MCAP_CR = crore_display(POST * PRICE)  # 4009.75


def test_decimal_not_binary_float():
    assert D("0.1") + D("0.2") == D("0.3")
    assert SHARES * PRICE == Decimal("8521832200")


def test_offer_bridge_matches_the_filing_rounding():
    bridge = offer_bridge(SHARES, PRICE, EMPLOYEE, DISCOUNT)
    assert bridge["gross_inr"] == "8521832200"
    assert bridge["discount_inr"] == "910000"
    assert bridge["net_inr"] == "8520922200"
    # Displayed crore: gross ₹852.18 Cr, net ₹852.09 Cr. Exact gap is ₹0.091 Cr.
    assert bridge["gross_cr"] == "852.18"
    assert bridge["net_cr"] == "852.09"
    assert bridge["discount_cr"] == "0.09"
    assert Decimal("14000") * Decimal("635") == Decimal("8890000")


def test_market_cap_display():
    cap = market_cap(POST, PRICE)
    assert cap["inr"] == "40097470000"
    assert cap["cr"] == "4009.75"


def test_employee_reservation_amount_is_exact():
    assert EMPLOYEE * (PRICE - DISCOUNT) / Decimal("1000000") == Decimal("8.89")


def test_nav_and_ronw_match_prospectus_method():
    nav = nav_per_share(Decimal("5531.59"), POST)
    assert nav["value"] == "96.57"
    fy26 = ronw(Decimal("508.80"), Decimal("4901.38"), Decimal("5531.59"))
    assert fy26["average_pct"] == "9.75"
    fy25 = ronw(Decimal("727.57"), Decimal("2301.30"), Decimal("4901.38"))
    assert fy25["average_pct"] == "20.20"
    # Closing method is a different number. It is shown, not substituted.
    assert fy26["closing_pct"] != fy26["average_pct"]
    fy24 = ronw(Decimal("685.43"), None, Decimal("2301.30"))
    assert fy24["average_pct"] is None
    assert fy24["closing_pct"] == "29.78"


def test_weighted_ronw_and_pe_and_growth():
    assert weighted_ronw([(Decimal("9.75"), Decimal(3)), (Decimal("20.20"), Decimal(2)), (Decimal("52.72"), Decimal(1))]) == "20.40"
    assert multiple(PRICE, Decimal("8.88"))["value"] == "78.83"
    assert multiple(PRICE, Decimal("-3.20"), interim_loss=True)["value"] == "N/M"
    assert growth(Decimal("3626.48"), Decimal("4690.80"))["pct"] == "-22.69"
    assert pat_margin(Decimal("508.80"), Decimal("3699.39"))["value"] == "13.75"


def test_what_if_cases_from_the_mentor_brief():
    common = dict(
        market_cap_cr=MCAP_CR,
        industry_used_cr=Decimal("38"),
        industry_limit_cr=Decimal("50"),
        holding_limit_pct=Decimal("1"),
        issuer_used_cr=Decimal("0"),
        issuer_limit_cr=Decimal("40"),
        annual_used_cr=Decimal("120"),
        annual_limit_cr=Decimal("400"),
        cme_used_cr=Decimal("800"),
        cme_limit_cr=Decimal("2000"),
        price_inr=PRICE,
        stop_loss_pct=Decimal("5"),
    )
    ten = what_if(bid_cr=Decimal("10"), **common)
    assert ten["holding_pct"] == "0.25"
    assert ten["holding_status"] == "pass"
    assert ten["industry_cr"] == "48.00" or ten["industry_cr"] == "48"
    assert ten["industry_status"] == "pass"
    assert ten["stop_loss_trigger_inr"] == "665.00" or ten["stop_loss_trigger_inr"] == "665"

    fifteen = what_if(bid_cr=Decimal("15"), **common)
    assert fifteen["holding_pct"] == "0.37"
    assert fifteen["holding_status"] == "pass"
    assert fifteen["industry_status"] == "fail"
    assert D(fifteen["industry_cr"]) == Decimal("53")

    forty_two = what_if(bid_cr=Decimal("42"), **common)
    assert forty_two["holding_pct"] == "1.05"
    assert forty_two["holding_status"] == "fail"
    assert forty_two["industry_status"] == "fail"
    assert D(forty_two["industry_cr"]) == Decimal("80")
    assert forty_two["issuer_status"] == "fail"


def test_refusals():
    with pytest.raises(CalcError) as exc:
        growth(Decimal("1"), Decimal("0"))
    assert exc.value.code == "DIV_BY_ZERO"
    with pytest.raises(CalcError) as exc:
        growth(Decimal("1"), Decimal("-5"))
    assert exc.value.code == "NEGATIVE_DENOMINATOR"
    with pytest.raises(CalcError):
        offer_bridge(Decimal("10"), Decimal("0"), Decimal("0"), Decimal("0"))
