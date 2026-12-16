"""Policy rules fail closed. Thresholds are read from the YAML rulebook."""

from decimal import Decimal
from pathlib import Path

from saakshya.engine import evaluate_policy, load_rulebook, scenario_context

ROOT = Path(__file__).resolve().parents[1]
BOOK = load_rulebook(str(ROOT / "data/rules/rulebook.yaml"))


def base(**overrides):
    ctx = {
        "segment": "mainboard",
        "as_of": "2026-12-16T12:00:00+05:30",
        "credit_rating": None,
        "rating_outlook": None,
        "market_cap_cr": Decimal("4009.75"),
        "market_cap_verified": True,
        "pat_by_year": {"FY2024": Decimal("685.43"), "FY2025": Decimal("727.57"), "FY2026": Decimal("508.80")},
        "interim_pat": Decimal("-177.37"),
        "free_float_pct": Decimal("78.10"),
        "free_float_verified": True,
        "bid_cr": None,
        "price_inr": Decimal("700"),
        "industry_used_cr": Decimal("38"),
        "industry_limit_cr": Decimal("50"),
        "issuer_used_cr": Decimal("0"),
        "issuer_limit_cr": Decimal("40"),
        "annual_used_cr": Decimal("120"),
        "annual_limit_cr": Decimal("400"),
        "cme_used_cr": Decimal("800"),
        "cme_limit_cr": Decimal("2000"),
        "net_worth_cr": Decimal("5000"),
        "exposure_retrieved_at": "2026-12-16T09:00:00+05:30",
        "order_style": "book",
    }
    ctx.update(overrides)
    return ctx


def by_id(results):
    return {item["id"]: item for item in results}


def test_tonbo_without_a_bid_does_not_pass_the_holding_test():
    results = by_id(evaluate_policy(BOOK, base()))
    assert results["credit_rating"]["status"] == "manual"
    assert results["post_issue_mcap"]["status"] == "pass"
    assert results["profitability"]["status"] == "pass"
    assert "Interim" in results["profitability"]["observation"]
    assert results["free_float"]["status"] == "pass"
    assert results["bank_holding"]["status"] == "manual"
    assert results["industry_group"]["status"] == "manual"  # bid not set, so post-bid exposure is not a pass
    assert results["stop_loss"]["status"] == "conditional"
    assert results["stop_loss"]["value"] in {"665", "665.00"}
    assert results["anchor_participation"]["status"] == "pass"
    assert results["rbi_cme"]["status"] == "pass"


def test_loss_year_fails_and_missing_year_is_not_a_pass():
    loss = by_id(evaluate_policy(BOOK, base(pat_by_year={"FY2024": Decimal("-1"), "FY2025": Decimal("1"), "FY2026": Decimal("1")})))
    assert loss["profitability"]["status"] == "fail"
    missing = by_id(evaluate_policy(BOOK, base(pat_by_year={"FY2024": Decimal("1"), "FY2025": None, "FY2026": Decimal("1")})))
    assert missing["profitability"]["status"] == "manual"


def test_rating_scale_and_market_cap_floor():
    good = by_id(evaluate_policy(BOOK, base(credit_rating="BBB-", rating_outlook="Stable")))
    assert good["credit_rating"]["status"] == "pass"
    weak = by_id(evaluate_policy(BOOK, base(credit_rating="BB+", rating_outlook="Stable")))
    assert weak["credit_rating"]["status"] == "fail"
    small = by_id(evaluate_policy(BOOK, base(market_cap_cr=Decimal("1999.99"))))
    assert small["post_issue_mcap"]["status"] == "fail"
    unverified = by_id(evaluate_policy(BOOK, base(market_cap_verified=False)))
    assert unverified["post_issue_mcap"]["status"] == "manual"


def test_bid_scenarios_and_anchor_prohibition():
    ten = by_id(evaluate_policy(BOOK, scenario_context(base(), Decimal("10"))))
    assert ten["bank_holding"]["status"] == "pass"
    assert ten["industry_group"]["status"] == "pass"
    assert ten["issuer_limit"]["status"] == "pass"
    forty_two = by_id(evaluate_policy(BOOK, scenario_context(base(), Decimal("42"))))
    assert forty_two["bank_holding"]["status"] == "fail"
    assert forty_two["industry_group"]["status"] == "fail"
    assert forty_two["issuer_limit"]["status"] == "fail"
    anchor = by_id(evaluate_policy(BOOK, base(order_style="anchor")))
    assert anchor["anchor_participation"]["status"] == "fail"


def test_stale_exposure_and_sme_floor_and_free_float():
    stale = by_id(evaluate_policy(BOOK, scenario_context(base(exposure_retrieved_at="2026-12-01T09:00:00+05:30"), Decimal("10"))))
    assert stale["industry_group"]["status"] == "manual"
    future = by_id(evaluate_policy(BOOK, scenario_context(base(exposure_retrieved_at="2026-12-17T09:00:00+05:30"), Decimal("10"))))
    assert future["industry_group"]["status"] == "manual"
    thin = by_id(evaluate_policy(BOOK, base(free_float_pct=Decimal("9.99"))))
    assert thin["free_float"]["status"] == "fail"
    sme = by_id(evaluate_policy(BOOK, base(segment="sme", market_cap_cr=Decimal("150"), market_cap_verified=True)))
    assert sme["post_issue_mcap"]["status"] == "pass"
    sme_small = by_id(evaluate_policy(BOOK, base(segment="sme", market_cap_cr=Decimal("50"), market_cap_verified=True)))
    assert sme_small["post_issue_mcap"]["status"] == "fail"
    cme = by_id(evaluate_policy(BOOK, base(cme_limit_cr=Decimal("2500"))))
    assert cme["rbi_cme"]["status"] == "fail"


def test_unknown_rule_type_is_not_a_pass():
    rule = {"id": "x", "name": "X", "type": "shrug", "on_missing": "pass"}
    from saakshya.engine import evaluate_rule

    result = evaluate_rule(rule, base())
    assert result["status"] == "manual"
