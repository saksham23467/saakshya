"""Tamper test: prove on a scratch copy that an edited audit event is detected.

The live database is only read (SQLite online backup into a temporary file). One event of the
copy is edited, the copy is verified, and the copy is deleted. The live database is never
written.
"""

from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from saakshya import audit
from saakshya.db import make_engine, make_session_factory
from saakshya.models import AuditEvent


def _db_path(session: Session) -> Path:
    url = session.get_bind().url
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        raise ValueError("the tamper test needs a SQLite database file")
    return Path(url.database)


def tamper_test(session: Session, event_id: int | None = None) -> dict:
    src = _db_path(session)
    session.commit()  # end any read transaction so the backup sees committed state
    live_before = audit.verify_chain(session)
    with tempfile.TemporaryDirectory(prefix="saakshya-tamper-") as tmp:
        scratch = Path(tmp) / "scratch.db"
        source = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
        dest = sqlite3.connect(scratch)
        try:
            source.backup(dest)
        finally:
            source.close()
            dest.close()
        eng = make_engine(f"sqlite:///{scratch.as_posix()}")
        try:
            with make_session_factory(eng)() as s:
                ids = list(s.scalars(select(AuditEvent.id).order_by(AuditEvent.id)))
                if not ids:
                    raise ValueError("the audit log is empty; nothing to tamper with")
                target = event_id if event_id is not None else ids[len(ids) // 2]
                if target not in ids:
                    raise LookupError(f"no audit event {target}")
                scratch_before = audit.verify_chain(s)
                row = s.get(AuditEvent, target)
                original = row.reason
                s.commit()
            with eng.begin() as c:
                # An attacker with file access could drop the append-only guards; the hash
                # chain is what still exposes the edit.
                c.exec_driver_sql("DROP TRIGGER IF EXISTS audit_events_no_update")
                c.exec_driver_sql(
                    "UPDATE audit_events SET reason = ? WHERE id = ?",
                    ((original or "") + " [tampered in scratch copy]", target),
                )
            with make_session_factory(eng)() as s:
                after = audit.verify_chain(s)
                changed = s.get(AuditEvent, target)
                edit = {"field": "reason", "before": original, "after": changed.reason}
        finally:
            eng.dispose()
    live_after = audit.verify_chain(session)
    detected_at = after.first_bad_event_id
    before_bad = {b.event_id for b in scratch_before.breaks}
    new_breaks = [b.to_json() for b in after.breaks if b.event_id not in before_bad]
    return {
        "scratch_copy": "temporary file, deleted after the test",
        "target_event_id": target,
        "edit": edit,
        "scratch_before": scratch_before.to_json(),
        "scratch_after": after.to_json(),
        "detected": not after.ok,
        "detected_at_event_id": detected_at,
        "detected_at_target": detected_at == target,
        "new_breaks": new_breaks,
        "tamper_found_at_event_id": next((b["event_id"] for b in new_breaks), None),
        "live_before": live_before.to_json(),
        "live_after": live_after.to_json(),
        "live_unchanged": live_before.head_hash == live_after.head_hash
        and live_before.total == live_after.total,
    }
