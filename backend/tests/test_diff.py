"""Version diff: what changed between two output versions, and the override behind each change."""

# ruff: noqa: F811
import json
from decimal import Decimal

import pytest

from saakshya.access import MASKED_TEXT
from saakshya.diff import diff_versions
from saakshya.domain import DocType
from saakshya.pipeline.analyse_job import run_analysis
from saakshya.pipeline.render_job import render_outputs
from saakshya.review import create_override
from tests.test_analyse_job import analysed_db, real_cfg  # noqa: F401  (fixtures)
from tests.test_facts import REV

CORRECTION = {"value": "369.939", "scale": "million", "page_no": 1,
              "quote": "Total Income 373.24 3,699.39"}  # fmt: skip


@pytest.fixture
def two_versions(analysed_db):
    """v1 at 595 / 25x; then a correction of revenue FY2026 and v2 at 595 / 10x."""
    session, cfg, case = analysed_db
    run_analysis(session, "tonbo", bid=Decimal(595), settings=cfg)
    render_outputs(session, "tonbo", provider_name="none", settings=cfg)
    rhp = next(d for d in case.documents if d.doc_type == DocType.rhp)
    o = create_override(session, "tonbo", field_id=REV, period="FY2026", action="correct",
                        actor="meera.approver", reason="row misread", document_id=rhp.id,
                        settings=cfg, **CORRECTION)  # fmt: skip
    session.commit()
    run_analysis(session, "tonbo", bid=Decimal(595), oversubscription="10", settings=cfg)
    render_outputs(session, "tonbo", provider_name="none", settings=cfg)
    return session, cfg, o


def test_diff_after_override(two_versions):
    session, cfg, o = two_versions
    d = diff_versions(session, "tonbo", 1, 2, clearance="dcm_only", settings=cfg)
    fact = next(f for f in d["facts"] if f["field_id"] == REV and f["period"] == "FY2026")
    assert fact["before"]["value"] == "362.648" and fact["after"]["value"] == "369.939"
    assert fact["cause"] == o.id
    assert all(f["cause"] is None for f in d["facts"] if f["field_id"] != REV)
    assert d["causes"] == [{"id": o.id, "action": "correct", "field_id": REV, "period": "FY2026",
                            "actor": "meera.approver", "reason": "row misread"}]  # fmt: skip
    changed = {m["metric_id"] for m in d["metrics"]}
    assert "industry_exposure_after_allotment" in changed
    m = next(m for m in d["metrics"] if m["metric_id"] == "industry_exposure_after_allotment")
    assert m["before"] != m["after"] and "73.50" in str(m["after"])
    assert d["bid"] == {"before": "595", "after": "595"}
    assert d["oversubscription"] == {"before": "25", "after": "10"}
    rule = next(r for r in d["rules"] if r["rule_id"] == "IP/EQ/4.3.1")
    assert rule["before"]["status"] == "PASS" and rule["after"]["status"] == "FAIL"
    assert set(d["conclusion"]) == {"before", "after"}
    assert set(d["exceptions"]) == {"added", "removed"}
    assert json.dumps(d)  # plain JSON (strings, no Decimals)


def test_viewer_diff_masks_dcm(two_versions):
    session, cfg, o = two_versions
    d = diff_versions(session, "tonbo", 1, 2, clearance="internal", settings=cfg)
    assert d["bid"] == {"before": MASKED_TEXT, "after": MASKED_TEXT}
    assert d["oversubscription"] == {"before": MASKED_TEXT, "after": MASKED_TEXT}
    assert all(m["metric_id"] != "industry_exposure_after_allotment" for m in d["metrics"])
    rule = next((r for r in d["rules"] if r["rule_id"] == "IP/EQ/4.3.1"), None)
    if rule is not None:
        assert rule["before"]["measure"] == MASKED_TEXT == rule["after"]["measure"]
    text = json.dumps(d, ensure_ascii=False)
    for token in ('"37.80', '"73.50', "37.80", "73.50", "₹595"):
        assert token not in text, token
    fact = next(f for f in d["facts"] if f["field_id"] == REV)
    assert fact["cause"] == o.id  # the RHP is public: a viewer sees the correction


def test_diff_unknown_version(two_versions):
    session, cfg, _ = two_versions
    with pytest.raises(LookupError):
        diff_versions(session, "tonbo", 1, 9, clearance="dcm_only", settings=cfg)
