"""Audit-chain re-anchor, append-only guards, tamper test, override/revert with new versions,
and policy status per rule."""

import json
import shutil
import sqlite3

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DatabaseError

from saakshya import audit
from saakshya.audit import append_event, reanchor_chain, verify_chain
from saakshya.audit_tamper import tamper_test
from saakshya.diff import diff_versions
from saakshya.models import AuditEvent, FactRow, OutputVersion
from saakshya.pipeline.analyse_job import run_analysis
from saakshya.pipeline.render_job import render_outputs
from saakshya.policy_status import policy_status, summarise
from saakshya.review_versions import override_and_recalc, revert_and_recalc, review_log
from tests.test_analyse_job import analysed_db, real_cfg  # noqa: F401
from tests.test_facts import REV

REVIEWER = "vikram.reviewer"


def _events(session, n=6):
    for i in range(n):
        append_event(session, case_id=None, actor="system", action=f"a{i}", entity_type="x",
                     entity_id=i)
    session.commit()


def _drop_guards(session):
    session.execute(text("DROP TRIGGER IF EXISTS audit_events_no_delete"))
    session.execute(text("DROP TRIGGER IF EXISTS audit_events_no_update"))


def test_audit_rows_are_append_only(session):
    _events(session, 2)
    for stmt in ("DELETE FROM audit_events WHERE id = 1", "UPDATE audit_events SET actor = 'x'"):
        with pytest.raises(DatabaseError, match="append-only"):
            session.execute(text(stmt))
        session.rollback()
    assert verify_chain(session).ok


def test_removed_events_break_chain_and_reanchor_documents_it(session):
    _events(session, 6)
    _drop_guards(session)
    session.execute(text("DELETE FROM audit_events WHERE id IN (3, 4)"))
    session.commit()
    rep = verify_chain(session)
    assert not rep.ok and rep.first_bad_event_id == 5
    b = rep.breaks[0]
    assert b.kind == "missing_predecessor" and b.missing_ids == (3, 4)

    dry = reanchor_chain(session, actor="admin", reason="rows removed", dry_run=True)
    assert dry["written"] is False and session.scalar(select(AuditEvent.id).order_by(AuditEvent.id.desc())) == 6
    with pytest.raises(ValueError):
        reanchor_chain(session, actor="admin", reason="  ")
    out = reanchor_chain(session, actor="admin", reason="rows removed outside the app")
    session.commit()
    assert out["written"] is True
    rep = verify_chain(session)
    assert rep.ok and rep.status == "reanchored"
    assert rep.breaks[0].covered_by == out["event_id"]
    again = reanchor_chain(session, actor="admin", reason="again")
    assert again["written"] is False  # idempotent
    # history is kept: the surviving events are unchanged
    assert session.get(AuditEvent, 5).prev_hash == b.stored_prev_hash
    # new events chain on from the re-anchor
    append_event(session, case_id=None, actor="s", action="later", entity_type="x", entity_id=9)
    session.commit()
    assert verify_chain(session).status == "reanchored"


def test_altered_event_is_never_reanchored(session):
    _events(session, 4)
    _drop_guards(session)
    session.execute(text("UPDATE audit_events SET actor = 'mallory' WHERE id = 2"))
    session.commit()
    rep = verify_chain(session)
    assert not rep.ok and rep.breaks[0].kind == "altered"
    with pytest.raises(audit.ReanchorRefused):
        reanchor_chain(session, actor="admin", reason="try")


def test_tampering_after_reanchor_is_detected(session):
    _events(session, 6)
    _drop_guards(session)
    session.execute(text("DELETE FROM audit_events WHERE id = 3"))
    session.commit()
    reanchor_chain(session, actor="admin", reason="removed")
    session.commit()
    assert verify_chain(session).ok
    session.execute(text("UPDATE audit_events SET actor = 'mallory' WHERE id = 5"))
    session.commit()
    session.expire_all()
    rep = verify_chain(session)
    assert not rep.ok and rep.first_bad_event_id == 5


def test_tamper_test_uses_scratch_copy(engine, session, settings):
    _events(session, 5)
    before = verify_chain(session).head_hash
    path = settings.storage_dir / "test.db"
    digest = path.read_bytes()
    out = tamper_test(session, 3)
    assert out["detected"] and out["tamper_found_at_event_id"] == 3
    assert out["live_unchanged"] and verify_chain(session).head_hash == before
    assert path.read_bytes() == digest
    with pytest.raises(LookupError):
        tamper_test(session, 999)


def _setup(db):
    session, cfg, case = db
    run_analysis(session, "tonbo", settings=cfg)
    render_outputs(session, "tonbo", provider_name="none", settings=cfg)
    rhp = next(d for d in case.documents if d.file_name == "rhp.pdf")
    return session, cfg, case, rhp


def _value(session, analysis_id):
    return session.scalars(select(FactRow.value).where(
        FactRow.analysis_id == analysis_id, FactRow.field_id == REV, FactRow.period == "FY2026"
    )).one()


def test_override_requires_reviewer_and_reason_then_new_version(analysed_db):
    session, cfg, case, rhp = _setup(analysed_db)
    cite = dict(document_id=rhp.id, page_no=1, quote="Total Income 373.24 3,699.39")
    base = dict(field_id=REV, period="FY2026", value="369.939", scale="million", **cite)
    with pytest.raises(ValueError, match="reviewer"):
        override_and_recalc(session, "tonbo", actor=REVIEWER, reviewer="", reason="r", settings=cfg, **base)
    with pytest.raises(ValueError, match="does not match"):
        override_and_recalc(session, "tonbo", actor=REVIEWER, reviewer="someone", reason="r", settings=cfg, **base)
    with pytest.raises(ValueError, match="reason"):
        override_and_recalc(session, "tonbo", actor=REVIEWER, reviewer=REVIEWER, reason=" ", settings=cfg, **base)
    session.rollback()
    assert session.scalar(select(OutputVersion.version).order_by(OutputVersion.version.desc())) == 1

    res = override_and_recalc(session, "tonbo", actor=REVIEWER, reviewer=REVIEWER,
                              reason="PAT per the restated statement", settings=cfg, **base)
    assert res["version"] == 2 and res["previous_version"] == 1
    assert _value(session, res["analysis_id"]) == "369.939"
    v2 = session.scalars(select(OutputVersion).where(OutputVersion.version == 2)).one()
    assert v2.provider == "none"
    actions = [e.action for e in session.scalars(select(AuditEvent).order_by(AuditEvent.id))]
    assert "field.override" in actions and "review.version_created" in actions
    d = diff_versions(session, "tonbo", 1, 2, clearance="dcm_only", settings=cfg)
    assert any(f["field_id"] == REV for f in d["facts"])
    assert verify_chain(session).ok

    rv = revert_and_recalc(session, "tonbo", actor=REVIEWER, reviewer=REVIEWER,
                           reason="original was right", override_id=res["override_id"], settings=cfg)
    assert rv["version"] == 3
    assert _value(session, rv["analysis_id"]) != "369.939"
    d = diff_versions(session, "tonbo", 1, 3, clearance="dcm_only", settings=cfg)
    assert not any(f["field_id"] == REV for f in d["facts"])
    log = review_log(session, "tonbo")
    assert log[0]["reverted"] is True and log[0]["revert_reason"] == "original was right"
    with pytest.raises(ValueError, match="already reverted"):
        revert_and_recalc(session, "tonbo", actor=REVIEWER, reviewer=REVIEWER, reason="x",
                          override_id=res["override_id"], settings=cfg)
    assert verify_chain(session).ok


def test_policy_status_mapping():
    rows = lambda *s: [{"rule_id": f"r{i}", "status": x} for i, x in enumerate(s)]  # noqa: E731
    s = summarise(rows("PASS", "MANUAL_REVIEW", "FAIL"), "BLOCKED", [])
    assert s["overall"] == "MANUAL_REVIEW" and s["if_unblocked"] == "FAIL"
    s = summarise(rows("PASS", "MANUAL_REVIEW", "CONDITIONAL"), "BLOCKED", [])
    assert s["overall"] == "MANUAL_REVIEW" and s["if_unblocked"] == "CONDITIONAL"
    s = summarise(rows("PASS", "PASS"), "CLEAR", [])
    assert s["overall"] == "PASS" and s["if_unblocked"] == "PASS"
    s = summarise(rows("PASS"), "BLOCKED", ["hard block"])
    assert s["overall"] == "MANUAL_REVIEW" and s["if_unblocked"] == "PASS"
    s = summarise(rows("PASS", "WEIRD"), "CLEAR", [])
    assert s["overall"] == "MANUAL_REVIEW"  # unknown status fails closed


def test_policy_status_endpoint_shape(analysed_db):
    session, cfg, case, _ = _setup(analysed_db)
    out = policy_status(session, "tonbo", clearance="dcm_only", settings=cfg)
    assert out["overall"] in ("PASS", "FAIL", "CONDITIONAL", "MANUAL_REVIEW")
    assert out["rules"] and all("clause" in r and "threshold" in r and "actual" in r for r in out["rules"])
    assert any(r["clause"] for r in out["rules"])
    json.dumps(out)
