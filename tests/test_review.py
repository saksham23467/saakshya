"""Maker-checker rejects a self-approval and an open hard block."""

import pytest

from saakshya.review import ReviewError, decide, resolve_conflict, submit_working


def _run():
    return {
        "conflict": {
            "applies": True,
            "open": True,
            "auto_picked": False,
            "choice": None,
            "explanation": "gap",
            "candidates": [
                {"id": "gross_at_cap", "label": "Gross at cap", "value_cr": "852.18"},
                {"id": "net_of_employee_discount", "label": "Net of employee discount", "value_cr": "852.09"},
            ],
        },
        "exceptions": [
            {"id": "offer_size", "severity": "hard", "resolved": False, "title": "Offer size", "category": "source_conflict"}
        ],
        "audit_raw": [],
        "review": {"maker": None, "checker": None, "decision": "pending", "hard_blocks": []},
        "workbook_inputs": {},
    }


def test_checker_cannot_approve_an_open_conflict_or_their_own_work():
    run = _run()
    with pytest.raises(ReviewError):
        decide(run, decision="approve", actor="R. Iyer", role="checker", reason="Looks fine")
    with pytest.raises(ReviewError):
        resolve_conflict(run, choice="gross_at_cap", actor="A. Mehta", role="checker", reason="because")
    resolve_conflict(
        run,
        choice="gross_at_cap",
        actor="A. Mehta",
        role="dcm",
        reason="Keep the employee discount visible as its own bridge.",
    )
    assert run["conflict"]["open"] is False
    assert run["conflict"]["auto_picked"] is False
    assert run["exceptions"][0]["resolved"] is True
    submit_working(run, actor="A. Mehta", role="dcm")
    with pytest.raises(ReviewError):
        decide(run, decision="approve", actor="A. Mehta", role="checker", reason="I also check")
    with pytest.raises(ReviewError):
        decide(run, decision="approve", actor="R. Iyer", role="dcm", reason="wrong seat")
    decide(run, decision="approve", actor="R. Iyer", role="checker", reason="Conflict is recorded. Manual items stay manual.")
    assert run["review"]["decision"] == "approved"
    assert run["audit"][-1]["actor"] == "R. Iyer"
    assert run["audit"][0]["prev_hash"] == "0" * 64
