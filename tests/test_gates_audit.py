"""Gates, the hash chain, and masking."""

from saakshya.verify import (
    gate_agreement,
    gate_arithmetic,
    gate_plausibility,
    gate_quote,
    gate_schema,
    hash_chain,
    mask_value,
    score_gates,
    verify_chain,
    visible,
)


PAGE = "Offer for Sale (2) Up to 12,174,046 Equity Shares of face value of ₹2 each, aggregating to ₹[●] million"


def test_quote_must_sit_on_the_page_and_digits_must_match():
    ok = gate_quote("int", "12174046", "Up to 12,174,046 Equity Shares of face value of ₹2 each", PAGE)
    assert ok["pass"]
    bad_page = gate_quote("int", "12174046", "Up to 12,174,046 Equity Shares", "this page says something else")
    assert not bad_page["pass"]
    bad_digit = gate_quote("int", "12174049", "Up to 12,174,046 Equity Shares", PAGE)
    assert not bad_digit["pass"]
    page = "Restated Profit for the year, net of Tax (177.37) 508.80"
    negative = gate_quote("decimal", "-177.37", "net of Tax (177.37)", page)
    assert negative["pass"]


def test_agreement_and_ranges_and_score():
    assert gate_agreement("12174046", "12174046")["pass"]
    assert not gate_agreement("852.18", "852.09")["pass"]
    assert not gate_agreement("1", None)["pass"]
    assert gate_schema("int", "12", "shares")["pass"]
    assert not gate_schema("int", "12.5", "shares")["pass"]
    assert not gate_plausibility("decimal", "20", "50", "10000")["pass"]
    scored = score_gates(
        [
            gate_schema("int", "10", "shares"),
            gate_quote("int", "12174046", "Up to 12,174,046 Equity Shares", PAGE),
            gate_arithmetic("shares − employee reservation", True),
            gate_agreement("12174046", "12174046"),
            gate_plausibility("int", "12174046", "1", "100000000000"),
        ]
    )
    assert scored["use"] == "usable"
    weak = score_gates([{"pass": True}, {"pass": False}, {"pass": False}, {"pass": False}, {"pass": False}])
    assert weak["use"] == "exception"


def test_hash_chain_detects_a_tampered_event():
    events = hash_chain(
        [
            {"action": "register", "doc": "rhp"},
            {"action": "extract", "field": "ofs_shares", "value": "12174046"},
        ]
    )
    assert verify_chain(events)
    events[0]["value"] = "1"
    assert not verify_chain(events)
    assert events[1]["prev_hash"] == events[0]["hash"]


def test_masking_by_role():
    assert visible("PUBLIC", "public")
    assert not visible("INTERNAL", "public")
    assert visible("INTERNAL", "dcm")
    assert visible("RESTRICTED", "dcm")
    assert mask_value("38", "RESTRICTED", "public") == "••"
    assert mask_value("38", "RESTRICTED", "dcm") == "38"
