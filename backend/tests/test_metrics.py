from decimal import Decimal
from pathlib import Path

import pytest

from saakshya.analyse.facts import Fact
from saakshya.analyse.metrics import (
    DOC_LABELS,
    compute_metrics,
    load_metrics,
    ronw_method,
)
from saakshya.catalog import load_field_catalog
from saakshya.domain import Unit

CONFIG = Path(__file__).resolve().parents[2] / "config"
CATALOG = load_field_catalog(CONFIG / "field_catalog.yaml", CONFIG / "rhp_sections.yaml")
SPECS = load_metrics(CONFIG / "metrics.yaml", CATALOG)
PERIODS = ["Q1FY2027", "FY2026", "FY2025", "FY2024"]


def fact(fid, period, value, status="OK", basis="consolidated", page=100):
    unit = CATALOG.get(fid).unit
    if status in ("MISSING", "CONFLICT", "INADMISSIBLE"):
        value, page = None, None
    return Fact(
        fid, period, status, None if value is None else str(value), unit,
        basis=basis if period else None, document_id=1 if page else None, page_no=page,
    )  # fmt: skip


TU = {
    "IP/EQ/4.3.1": Unit.INR_crore,
    "IP/EQ/5.1.1": Unit.percent,
}


def run(facts, *, cme=None, bid=None, thresholds=None, ids=None, labels=None, tu=None, over=None,
        gmp=None):
    specs = [s for s in SPECS if ids is None or s.id in ids]
    assumptions = {k: v for k, v in (("oversubscription", over), ("gmp", gmp)) if v is not None}
    out = compute_metrics(
        specs, facts, PERIODS, cme=cme, bid=bid, thresholds=thresholds or {}, doc_labels=labels,
        threshold_units=tu, assumptions=assumptions,
    )
    return {(r.metric_id, r.period): r for r in out}


FY24 = [
    fact("financial.ebitda", "FY2024", "112.324", page=332),
    fact("financial.revenue_from_operations", "FY2024", "428.189", page=333),
    fact("financial.pat", "FY2024", "68.543"),
    fact("financial.total_income", "FY2024", "431.896"),
    fact("financial.ebitda_margin", "FY2024", "26.23"),
    fact("financial.pat_margin", "FY2024", "15.87"),
]


def test_all_metrics_load():
    assert len(SPECS) == 66
    assert "policy_conclusion" not in {s.id for s in SPECS}


def test_margin_matches_prospectus():
    r = run(FY24)
    e, p = r[("ebitda_margin", "FY2024")], r[("pat_margin", "FY2024")]
    assert (e.display, p.display) == ("26.23", "15.87")
    assert e.status == "OK" and e.cross_check.matches and p.cross_check.matches


def test_cross_check_mismatch_recorded():
    facts = [f for f in FY24 if f.field_id != "financial.ebitda_margin"]
    facts.append(fact("financial.ebitda_margin", "FY2024", "26.24"))
    r = run(facts)[("ebitda_margin", "FY2024")]
    assert r.display == "26.23"
    assert r.cross_check.matches is False and r.cross_check.extracted == "26.24"


RONW = [
    fact("financial.pat", "FY2026", "50.88"),
    fact("financial.net_worth", "FY2026", "553.159"),
    fact("financial.net_worth", "FY2025", "490.138"),
    fact("financial.pat", "Q1FY2027", "-17.737"),
    fact("financial.net_worth", "Q1FY2027", "538.537"),
    fact("financial.ronw", "FY2026", "9.75"),
]


def test_ronw_both_methods_and_method_match():
    r = run(RONW)
    assert r[("ronw_average", "FY2026")].display == "9.75"
    assert r[("ronw_closing", "FY2026")].display == "9.20"
    assert r[("ronw_average", "FY2026")].cross_check.matches
    assert r[("ronw_closing", "FY2026")].cross_check.matches is False
    assert r[("ronw_average", "Q1FY2027")].display == "-3.25"
    out = compute_metrics(SPECS, RONW, PERIODS, cme=None, bid=None, thresholds={})
    assert ronw_method(out, RONW) == "average"


def test_ronw_method_closing_neither_undetermined():
    closing = [*RONW[:-1], fact("financial.ronw", "FY2026", "9.2")]
    out = compute_metrics(SPECS, closing, PERIODS, cme=None, bid=None, thresholds={})
    assert ronw_method(out, closing) == "closing"
    odd = [*RONW[:-1], fact("financial.ronw", "FY2026", "12.0")]
    out = compute_metrics(SPECS, odd, PERIODS, cme=None, bid=None, thresholds={})
    assert ronw_method(out, odd) == "neither"
    none = RONW[:-1]
    out = compute_metrics(SPECS, none, PERIODS, cme=None, bid=None, thresholds={})
    assert ronw_method(out, none) == "undetermined"


GROWTH = [
    fact("financial.revenue_from_operations", "FY2026", "110"),
    fact("financial.revenue_from_operations", "FY2025", "100"),
    fact("financial.revenue_from_operations", "Q1FY2027", "30"),
    fact("financial.revenue_from_operations", "FY2024", "80"),
]


def test_growth_computes_and_refuses_stub():
    r = run(GROWTH)
    assert r[("revenue_growth", "FY2026")].display == "10.00"
    assert r[("revenue_growth", "FY2025")].display == "25.00"
    s = r[("revenue_growth", "Q1FY2027")]
    assert s.status == "REFUSED" and s.refusal_code == "NON_COMPARABLE_PERIOD"
    assert s.reason == "stub period vs annual"
    assert s.display == "N/M (NON_COMPARABLE_PERIOD)"


def test_growth_refuses_mixed_basis():
    facts = [
        fact("financial.revenue_from_operations", "FY2025", "100", basis="consolidated"),
        fact("financial.revenue_from_operations", "FY2024", "80", basis="standalone"),
    ]
    r = run(facts)[("revenue_growth", "FY2025")]
    assert r.status == "REFUSED" and r.refusal_code == "NON_COMPARABLE_PERIOD"


def test_growth_missing_prior_period():
    r = run(GROWTH)[("revenue_growth", "FY2024")]
    assert r.status == "MISSING_INPUT" and r.result is None
    assert r.display.startswith("Not available")


def test_basis_unknown_is_review():
    facts = [
        fact("financial.revenue_from_operations", "FY2026", "110", basis=None),
        fact("financial.revenue_from_operations", "FY2025", "100", basis="consolidated"),
    ]
    r = run(facts)[("revenue_growth", "FY2026")]
    assert r.status == "REVIEW" and r.display == "10.00"
    assert "basis unknown for field:financial.revenue_from_operations@FY2026" in r.reason


def test_pe_negative_eps_refused():
    facts = [
        fact("issue.price_band_upper", None, "100"),
        fact("financial.eps_diluted", "FY2026", "-3.2"),
    ]
    r = run(facts)[("pe_at_upper", None)]
    assert r.status == "REFUSED" and r.refusal_code == "NEGATIVE_DENOMINATOR"
    assert r.display == "N/M (NEGATIVE_DENOMINATOR)"


def test_pe_uses_latest_fy_and_shows_prospectus_check():
    facts = [
        fact("issue.price_band_upper", None, "436"),
        fact("financial.eps_diluted", "FY2026", "8"),
        fact("valuation.issuer_pe_diluted_at_upper_band", None, "54.5"),
    ]
    r = run(facts)[("pe_at_upper", None)]
    assert r.display == "54.50" and r.cross_check.matches


VALUATION = [
    fact("issue.price_band_upper", None, "100"),
    fact("issue.post_issue_share_capital", None, "20000000"),
    fact("financial.total_borrowings", "FY2026", "50"),
    fact("financial.cash_and_equivalents", "FY2026", "10"),
    fact("financial.ebitda", "FY2026", "20"),
    fact("financial.revenue_from_operations", "FY2026", "100"),
]


def test_valuation_chain():
    r = run(VALUATION)
    assert r[("market_cap_at_upper", None)].display == "200.00"
    assert r[("ev_at_upper", None)].display == "240.00"
    assert r[("ev_ebitda_at_upper", None)].display == "12.00"
    assert r[("mcap_to_sales_at_upper", None)].display == "2.00"


def test_conflict_input_blocks_and_propagates():
    facts = [
        *[f for f in VALUATION if f.field_id != "issue.price_band_upper"],
        fact("issue.price_band_upper", None, None, status="CONFLICT"),
    ]
    r = run(facts, cme={"issuer_existing_holding": Decimal(1)}, bid=Decimal(10))
    for mid in ("market_cap_at_upper", "bank_holding_pct", "ev_ebitda_at_upper"):
        assert r[(mid, None)].status == "BLOCKED", mid
        assert r[(mid, None)].result is None
    assert r[("bank_holding_pct", None)].display == "Blocked – conflict in field:issue.price_band_upper"
    # unrelated metrics are not blocked
    assert r[("anchor_pct_of_issue", None)].status == "MISSING_INPUT"


def test_refused_input_gives_missing_input_downstream():
    facts = [
        fact("issue.price_band_upper", None, "100"),
        fact("issue.post_issue_share_capital", None, "0"),
        fact("financial.eps_diluted", "FY2026", "-3.2"),
        fact("financial.total_borrowings", "FY2026", "50"),
        fact("financial.cash_and_equivalents", "FY2026", "10"),
    ]
    r = run(facts)
    assert r[("market_cap_at_upper", None)].status == "OK"  # 0 is a legal numerator
    facts2 = [*facts[:2], fact("financial.revenue_from_operations", "FY2026", "0"),
              *facts[2:]]  # fmt: skip
    r2 = run(facts2)
    assert r2[("mcap_to_sales_at_upper", None)].refusal_code == "DIV_BY_ZERO"
    assert r2[("mcap_to_sales_at_upper", None)].status == "REFUSED"


TONBO_ISSUE = [
    fact("issue.price_band_upper", None, "700"),
    fact("issue.price_band_lower", None, "665"),
    fact("issue.total_issue_shares", None, "12174046"),
    fact("issue.employee_reservation", None, "14000"),
    fact("issue.employee_discount", None, "65"),
    fact("issue.bid_lot", None, "21"),
    fact("issue.face_value", None, "2"),
    fact("issue.post_issue_share_capital", None, "57282100"),
    fact("anchor.anchor_portion_shares", None, "3648013"),
    fact("financial.pat", "FY2026", "50.88"),
]


def test_tonbo_sizing_reproduces_the_banks_working():
    """Every figure the use-case owner's working and note print for Tonbo at Rs 595 Cr, 25x."""
    th = {"IP/EQ/4.2.5": Decimal(1), "IP/EQ/4.3.1": Decimal(50), "IP/EQ/5.1.1": Decimal(5)}
    tu = {"IP/EQ/4.2.5": Unit.percent, "IP/EQ/4.3.1": Unit.INR_crore, "IP/EQ/5.1.1": Unit.INR_per_share}
    r = run(TONBO_ISSUE, bid=Decimal(595), over=Decimal(25), gmp=Decimal(495), thresholds=th, tu=tu,
            cme={"issuer_existing_shares": Decimal(0), "industry_exposure_existing": Decimal(0)})
    d = {k[0]: v.display for k, v in r.items() if k[1] is None}
    assert d["issue_size_gross_at_upper"] == "852.18"  # 12,174,046 x 700
    assert d["issue_size_at_upper"] == "852.09"  # the note's issue size (less 14,000 x 65)
    assert d["issue_size_at_lower"] == "809.57"
    assert d["full_book_shares"] == "8512014"  # NSE's post-anchor max QIB bid quantity
    assert d["full_book_at_upper"] == "595.84"
    assert d["application_shares"] == "8499981"  # "not exceeding 84,99,981 Equity shares"
    assert d["expected_allotment_amount"] == "23.80"
    assert d["expected_allotment_amount_low"] == "11.90"  # at 50x
    assert d["expected_allotment_shares"] == "339990"  # 16,190 lots of 21
    assert d["allotment_face_value"] == "0.07"  # FV Rs 6.80 lakh
    assert d["bank_holding_pct"] == "0.59"
    assert d["market_cap_at_upper"] == "4009.75"
    assert d["eps_annualised"] == "8.88"
    assert (d["pe_post_issue_at_upper"], d["pe_post_issue_at_lower"]) == ("78.81", "74.87")
    assert d["free_float_pct"] == "21.25"
    assert d["stop_loss_per_share"] == "35.00" and d["stop_loss_level"] == "665.00"
    assert d["listing_premium_pct"] == "70.71"


def test_industry_exposure_is_on_the_allotment():
    th = {"IP/EQ/4.3.1": Decimal(50)}
    cme = {"industry_exposure_existing": Decimal(38)}
    r = run([], cme=cme, bid=Decimal(595), over=Decimal(25), thresholds=th, tu=TU)
    assert r[("industry_exposure_after_allotment", None)].display == "61.80"
    assert r[("industry_headroom", None)].display == "-11.80"
    r = run([], cme=cme, bid=Decimal(240), over=Decimal(25), thresholds=th, tu=TU)
    assert r[("industry_exposure_after_allotment", None)].display == "47.60"
    assert r[("industry_headroom", None)].status == "OK"


def test_no_bid_gives_missing_input():
    r = run([], cme={"industry_exposure_existing": Decimal(38)}, bid=None, over=Decimal(25))
    m = r[("industry_exposure_after_allotment", None)]
    assert m.status == "MISSING_INPUT" and m.reason == "no proposed bid"
    r = run([], cme={"industry_exposure_existing": Decimal(38)}, bid=Decimal(10))
    m = r[("industry_exposure_after_allotment", None)]
    assert m.status == "MISSING_INPUT" and m.reason == "no oversubscription assumption"


def test_stop_loss_from_threshold():
    facts = [fact("issue.price_band_upper", None, "436")]
    r = run(facts, thresholds={"IP/EQ/5.1.1": Decimal(10)}, tu=TU)[
        ("stop_loss_level", None)
    ]
    assert r.display == "392.40"


def test_lineage_lists_inputs_with_sources():
    r = run(FY24, labels={1: "RHP"})[("ebitda_margin", "FY2024")]
    by = {i.ref: i for i in r.inputs}
    ebitda = by["field:financial.ebitda@FY2024"]
    assert (ebitda.value, ebitda.status, ebitda.source) == ("112.324", "OK", "RHP p.332")
    assert r.excel_hint == (
        "field:financial.ebitda@FY2024 / field:financial.revenue_from_operations@FY2024 * 100"
    )
    r2 = run(FY24)[("ebitda_margin", "FY2024")]
    assert {i.source for i in r2.inputs} == {"doc 1 p.332", "doc 1 p.333"}


def test_doc_labels():
    assert DOC_LABELS["rhp"] == "RHP" and DOC_LABELS["cme_summary"] == "CME summary"


def test_review_input_propagates():
    facts = [
        *[f for f in FY24 if f.field_id != "financial.pat"],
        fact("financial.pat", "FY2024", "68.543", status="REVIEW"),
    ]
    r = run(facts)[("pat_margin", "FY2024")]
    assert r.status == "REVIEW" and r.display == "15.87"


def test_loader_rejects_bad_specs(tmp_path):
    def write(body: str) -> Path:
        p = tmp_path / "m.yaml"
        p.write_text("metrics:\n" + body, encoding="utf-8")
        return p

    head = "  - id: {i}\n    label: x\n    formula: \"{f}\"\n    unit: percent\n    periods: none\n"
    with pytest.raises(ValueError, match="unknown field"):
        load_metrics(write(head.format(i="a", f="field:nope.x")), CATALOG)
    with pytest.raises(ValueError, match="cycle"):
        load_metrics(
            write(head.format(i="a", f="metric:b") + head.format(i="b", f="metric:a")), CATALOG
        )
    with pytest.raises(ValueError, match="unknown metric"):
        load_metrics(write(head.format(i="a", f="metric:zzz")), CATALOG)
    with pytest.raises(ValueError):
        load_metrics(write(head.format(i="a", f="field:financial.pat ** 2")), CATALOG)
    with pytest.raises(ValueError, match="period"):
        load_metrics(write(head.format(i="a", f="field:financial.pat")), CATALOG)


@pytest.mark.parametrize(
    ("computed", "extracted", "unit", "matches"),
    [
        ("20.24", "20.2", Unit.percent, False),
        ("13.6", "14", Unit.percent, False),
        ("52.725", "52.72", Unit.percent, False),
        ("26.232412", "26.23", Unit.percent, True),
        ("26.234", "26.233", Unit.percent, False),
        ("212.6", "213", Unit.count, True),
    ],
)
def test_cross_check_compares_at_display_precision(computed, extracted, unit, matches):
    from saakshya.analyse.metrics import values_match_at_display

    assert values_match_at_display(Decimal(computed), extracted, unit) is matches


def test_cross_check_mismatch_makes_metric_review():
    facts = [f for f in FY24 if f.field_id != "financial.ebitda_margin"]
    facts.append(fact("financial.ebitda_margin", "FY2024", "26.24"))
    r = run(facts)[("ebitda_margin", "FY2024")]
    assert r.status == "REVIEW" and r.display == "26.23"
    assert "differs from prospectus financial.ebitda_margin 26.24" in r.reason
    ok = run(FY24)[("ebitda_margin", "FY2024")]
    assert ok.status == "OK" and ok.reason is None


def test_thresholds_need_units():
    with pytest.raises(ValueError, match="IP/EQ/4.3.1"):
        run([], thresholds={"IP/EQ/4.3.1": Decimal(50)})
    with pytest.raises(ValueError, match="IP/EQ/4.3.1"):
        run([], thresholds={"IP/EQ/4.3.1": Decimal(50)}, tu={"IP/EQ/5.1.1": Unit.percent})


def test_threshold_unit_mismatch_refused():
    r = run([], cme={"industry_exposure_existing": Decimal(38)}, bid=Decimal(10), over=Decimal(2),
            thresholds={"IP/EQ/4.3.1": Decimal(50)}, tu={"IP/EQ/4.3.1": Unit.percent})  # fmt: skip
    assert r[("industry_headroom", None)].refusal_code == "UNIT_MISMATCH"


def test_stub_refusal_keeps_lineage():
    r = run(GROWTH)[("revenue_growth", "Q1FY2027")]
    assert r.status == "REFUSED"
    refs_ = {i.ref for i in r.inputs}
    assert "field:financial.revenue_from_operations@Q1FY2027" in refs_


def test_metric_input_lineage_source():
    r = run(VALUATION)[("ev_at_upper", None)]
    m = next(i for i in r.inputs if i.ref == "metric:market_cap_at_upper")
    assert m.source == "Saakshya calculation (market_cap_at_upper)"


def test_latest_fy_without_annual_period():
    specs = [s for s in SPECS if s.id == "pe_at_upper"]
    facts = [fact("issue.price_band_upper", None, "100")]
    out = compute_metrics(specs, facts, ["Q1FY2027"], cme=None, bid=None, thresholds={})
    assert out[0].status == "MISSING_INPUT"
    assert "no full financial year available" in out[0].reason


def test_ronw_method_pair_mismatch_does_not_demote():
    r = run(RONW)
    avg, clo = r[("ronw_average", "FY2026")], r[("ronw_closing", "FY2026")]
    assert avg.status == "OK" and clo.status == "OK" and clo.reason is None
    assert clo.cross_check.matches is False
    assert clo.cross_check.note == "prospectus uses the average method"
    assert avg.cross_check.note == "prospectus uses the average method"


def test_ronw_neither_method_marks_both_review():
    odd = [*RONW[:-1], fact("financial.ronw", "FY2026", "12.0")]
    r = run(odd)
    for mid in ("ronw_average", "ronw_closing"):
        m = r[(mid, "FY2026")]
        assert m.status == "REVIEW"
        assert "neither RoNW method reproduces the prospectus" in m.reason


def test_chosen_method_mismatch_in_a_period_is_review():
    facts = [
        *RONW,
        fact("financial.pat", "FY2025", "60"),
        fact("financial.net_worth", "FY2024", "400"),
        fact("financial.ronw", "FY2025", "20.2"),
        fact("financial.ronw", "Q1FY2027", "-3.25"),
    ]
    r = run(facts)
    bad = r[("ronw_average", "FY2025")]
    assert bad.status == "REVIEW" and bad.display == "13.48"
    assert "differs from prospectus financial.ronw 20.2" in bad.reason
    assert r[("ronw_average", "FY2026")].status == "OK"
    assert r[("ronw_closing", "FY2025")].status == "OK"
    assert r[("ronw_closing", "FY2025")].reason is None


def test_metric_with_not_applicable_input_is_missing_input():
    facts = [
        fact("financial.revenue_from_operations", "FY2026", "110"),
        fact("financial.revenue_from_operations", "FY2025", "100", status="NOT_APPLICABLE"),
    ]
    r = run(facts)[("revenue_growth", "FY2026")]
    assert r.status == "MISSING_INPUT" and r.result is None
    assert "field:financial.revenue_from_operations@FY2025 not applicable" in r.reason
    line = next(i for i in r.inputs if i.ref.endswith("@FY2025"))
    assert line.status == "NOT_APPLICABLE"
