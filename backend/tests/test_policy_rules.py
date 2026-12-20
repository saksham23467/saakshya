from pathlib import Path

import pytest
import yaml

from saakshya.policy.rules import load_policy_rules

ROOT = Path(__file__).resolve().parents[2]
CASE = ROOT / "data" / "cases" / "tonbo"
RULES = ROOT / "config" / "policy_rules.yaml"
CONFIG = ROOT / "config"
CLAUSES = ["IP/EQ/4.2.1", "IP/EQ/4.2.2", "IP/EQ/4.2.3", "IP/EQ/4.2.4", "IP/EQ/4.2.5"]


def _load(path=RULES):
    return load_policy_rules(path, CASE, CONFIG)


def _variant(tmp_path, mutate):
    data = yaml.safe_load(RULES.read_text(encoding="utf-8"))
    mutate(data)
    p = tmp_path / "rules.yaml"
    p.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return p


def test_repo_rules_load_with_all_clauses_and_limits():
    rs = _load()
    ids = [r.id for r in rs.rules]
    for want in [*CLAUSES, "IP/EQ/4.3.1", "IP/EQ/5.1.1"]:
        assert want in ids
    assert {r.id for r in rs.rules if r.kind == "limit"} == {
        "IP/EQ/4.4.1", "IP/EQ/4.4.2", "IP/EQ/4.4.3", "IP/EQ/4.4.4", "IP/EQ/4.4.5",
        "IP/EQ/4.4.6", "IP/EQ/4.4.7", "IP/EQ/6.1.1",
    }  # fmt: skip
    assert rs.version == "4.0" and str(rs.effective_date) == "2026-04-01"
    # rewritten to the Bank's real rules: a person must sign the new version off again
    assert rs.signed_off_by is None and rs.signed_off_at is None
    assert (CASE / rs.source_path).is_file()
    assert all(r.policy_ref for r in rs.rules)
    sme = {r.id for r in rs.rules if r.applies_to == ["sme"]}
    assert sme == {"IP/EQ/6.1.1", "IP/EQ/6.1.2", "IP/EQ/6.1.3", "IP/EQ/6.1.4"}


def test_thresholds_match_policy_text():
    by = {r.id: r for r in _load().rules}
    assert by["IP/EQ/4.2.1"].threshold == "BBB-"
    assert by["IP/EQ/4.2.2"].threshold == "2000"
    assert by["IP/EQ/4.2.4"].threshold == "10"
    assert by["IP/EQ/4.2.5"].threshold == "1" and by["IP/EQ/4.2.5"].comparator == "<"
    assert by["IP/EQ/4.3.1"].threshold == "50" and by["IP/EQ/4.3.1"].comparator == "<="
    # internal limits are percentages of net worth, regulatory ones of capital (the real policy)
    for rid, pct, limit in (("IP/EQ/4.4.1", "10", "single_ipo_limit"),
                            ("IP/EQ/4.4.2", "15", "aggregate_ipo_limit"),
                            ("IP/EQ/4.4.3", "20", "direct_cme_limit"),
                            ("IP/EQ/4.4.4", "40", "overall_cme_limit"),
                            ("IP/EQ/6.1.1", "1.5", "sme_ipo_limit")):  # fmt: skip
        assert by[rid].threshold == pct and by[rid].limit == f"metric.{limit}"
        assert by[rid].threshold_unit == "percent"
    assert by["IP/EQ/4.2.3"].years == 3 and by["IP/EQ/4.2.3"].years_tech_led == 2
    assert by["IP/EQ/6.1.2"].years == 2
    assert by["IP/EQ/6.1.3"].threshold == "20" and by["IP/EQ/6.1.4"].threshold == "5"
    for r in by.values():
        if r.threshold:
            assert r.threshold.replace(",", "") in r.clause_text.replace(",", "")
        if r.kind == "limit":
            assert r.comparator == "<=" and "proposal.bid_amount" in r.inputs


def test_judgement_calls_and_stop_loss():
    by = {r.id: r for r in _load().rules}
    assert {"no rating", "rating licence not cleared"} <= set(by["IP/EQ/4.2.1"].manual_review_when)
    assert by["IP/EQ/4.2.1"].judgement_call
    assert "stub period" in (by["IP/EQ/4.2.3"].judgement_call or "").lower()
    assert "technology-led" in (by["IP/EQ/4.2.3"].judgement_call or "")
    assert by["IP/EQ/4.5.1"].comparator == "attested" and by["IP/EQ/4.5.1"].judgement_call
    assert by["IP/EQ/5.1.1"].comparator == "monitor"
    assert by["IP/EQ/5.1.1"].status == "CONDITIONAL"
    assert by["IP/EQ/5.1.1"].conditional_when


def test_altered_clause_text_rejected(tmp_path):
    def mutate(d):
        d["rules"][0]["clause_text"] = d["rules"][0]["clause_text"].replace("BBB-", "BB")

    with pytest.raises(ValueError, match="whole clause"):
        _load(_variant(tmp_path, mutate))


def test_unknown_field_input_rejected(tmp_path):
    def mutate(d):
        d["rules"][0]["inputs"].append("rating.no_such_field")

    with pytest.raises(ValueError, match="unknown input"):
        _load(_variant(tmp_path, mutate))


def test_half_signoff_rejected(tmp_path):
    with pytest.raises(ValueError, match="together"):
        _load(_variant(tmp_path, lambda d: d.update(signed_off_by="A. Checker", signed_off_at=None)))


def test_truncated_clause_rejected(tmp_path):
    def mutate(d):
        r = d["rules"][0]
        r["clause_text"] = r["clause_text"].split(". A rating")[0] + "."

    with pytest.raises(ValueError, match="whole clause"):
        _load(_variant(tmp_path, mutate))


def test_threshold_must_appear_in_clause(tmp_path):
    def mutate(d):
        next(r for r in d["rules"] if r["id"] == "IP/EQ/4.3.1")["threshold"] = "60"

    with pytest.raises(ValueError, match="threshold"):
        _load(_variant(tmp_path, mutate))


def test_threshold_must_be_decimal(tmp_path):
    def mutate(d):
        next(r for r in d["rules"] if r["id"] == "IP/EQ/4.3.1")["threshold"] = "fifty"

    with pytest.raises(ValueError, match="decimal"):
        _load(_variant(tmp_path, mutate))


def test_manual_review_triggers_and_notes():
    by = {r.id: r for r in _load().rules}
    assert any("existing holding" in m for m in by["IP/EQ/4.2.5"].manual_review_when)
    assert any("older than 12 months" in m for m in by["IP/EQ/4.2.1"].manual_review_when)
    assert any("fewer complete" in m for m in by["IP/EQ/4.2.3"].manual_review_when)
    assert any("industry mapping" in m for m in by["IP/EQ/4.3.1"].manual_review_when)
    assert "expected allotment" in (by["IP/EQ/4.3.1"].notes or "")


def test_measures_load_and_unknown_measure_rejected(tmp_path):
    by = {r.id: r for r in _load().rules}
    assert by["IP/EQ/4.3.1"].measure == "metric.industry_exposure_after_allotment"
    assert by["IP/EQ/4.2.1"].measure == "rating.rating"
    assert all(r.measure for r in by.values() if r.comparator != "attested")

    for bad in ("metric.no_such_metric", "financial.no_such_field"):

        def mutate(d, bad=bad):
            d["rules"][0]["measure"] = bad

        with pytest.raises(ValueError, match="unknown measure"):
            _load(_variant(tmp_path, mutate))
