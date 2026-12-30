import hashlib
import json
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from saakshya.db import iso_utc, utc_now
from saakshya.models import AuditEvent

GENESIS_HASH = "0" * 64
_MAX_ATTEMPTS = 5
_SQLITE_BUSY_SNAPSHOT = 517

#: Action of a documented chain re-anchor (see `reanchor_chain`).
REANCHOR_ACTION = "audit.chain_reanchored"


def _is_stale_snapshot(exc: OperationalError) -> bool:
    return getattr(exc.orig, "sqlite_errorcode", None) == _SQLITE_BUSY_SNAPSHOT


def _tail_hash(session: Session) -> str:
    last = session.scalar(select(AuditEvent.hash).order_by(AuditEvent.id.desc()).limit(1))
    return last or GENESIS_HASH


@dataclass(frozen=True)
class ChainBreak:
    """One place where the chain does not hold.

    kind is `missing_predecessor` (the event's own hash is valid, but its prev_hash is not the
    hash of the event stored before it: events between them were removed), `altered` (the
    event's stored hash does not match its content) or `unlinked` (prev_hash differs and the
    content hash is wrong too).
    """

    event_id: int
    action: str
    ts: str | None
    kind: str
    after_event_id: int | None
    missing_ids: tuple[int, ...]
    expected_prev_hash: str
    stored_prev_hash: str
    stored_hash: str
    covered_by: int | None = None

    def to_json(self) -> dict:
        return {
            "event_id": self.event_id,
            "action": self.action,
            "ts": self.ts,
            "kind": self.kind,
            "after_event_id": self.after_event_id,
            "missing_ids": list(self.missing_ids),
            "expected_prev_hash": self.expected_prev_hash,
            "stored_prev_hash": self.stored_prev_hash,
            "stored_hash": self.stored_hash,
            "covered_by": self.covered_by,
        }


@dataclass(frozen=True)
class Reanchor:
    event_id: int
    ts: str | None
    actor: str
    reason: str | None
    covers: tuple[int, ...]
    valid: bool
    problem: str | None = None

    def to_json(self) -> dict:
        return {
            "event_id": self.event_id,
            "ts": self.ts,
            "actor": self.actor,
            "reason": self.reason,
            "covers": list(self.covers),
            "valid": self.valid,
            "problem": self.problem,
        }


@dataclass(frozen=True)
class ChainReport:
    ok: bool
    checked: int
    first_bad_event_id: int | None
    total: int = 0
    head_hash: str | None = None
    breaks: tuple[ChainBreak, ...] = field(default_factory=tuple)
    reanchors: tuple[Reanchor, ...] = field(default_factory=tuple)

    @property
    def status(self) -> str:
        """`ok`, `reanchored` (every break is covered by a valid documented re-anchor) or
        `broken`."""
        if not self.ok:
            return "broken"
        return "reanchored" if any(b.covered_by is not None for b in self.breaks) else "ok"

    def to_json(self) -> dict:
        return {
            "ok": self.ok,
            "status": self.status,
            "checked": self.checked,
            "total": self.total,
            "head_hash": self.head_hash,
            "first_bad_event_id": self.first_bad_event_id,
            "breaks": [b.to_json() for b in self.breaks],
            "reanchors": [r.to_json() for r in self.reanchors],
        }


def _canonical_json(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def _compute_hash(e: AuditEvent) -> str:
    payload = {
        "case_id": e.case_id,
        "actor": e.actor,
        "action": e.action,
        "entity_type": e.entity_type,
        "entity_id": e.entity_id,
        "before_json": e.before_json,
        "after_json": e.after_json,
        "reason": e.reason,
        "version": e.version,
        "ts": e.ts.isoformat(),  # naive UTC, round-trips through the DB
    }
    return hashlib.sha256((e.prev_hash + _canonical_json(payload)).encode("utf-8")).hexdigest()


def append_event(
    session: Session,
    *,
    case_id: int | None,
    actor: str,
    action: str,
    entity_type: str,
    entity_id: str | int,
    before: dict | None = None,
    after: dict | None = None,
    reason: str | None = None,
    version: int | None = None,
) -> AuditEvent:
    """Append to the global hash chain and flush; the caller commits.

    The unique constraint on prev_hash rejects a forked append (two writers that read the
    same tail); the insert runs in a savepoint and is retried against the fresh tail.
    On SQLite (WAL, real BEGIN) a writer whose read snapshot went stale gets
    SQLITE_BUSY_SNAPSHOT instead; if this call opened the transaction itself (nothing
    else read or pending in it), rolling back loses nothing, so it is retried too.
    """
    owns_txn = not session.in_transaction() and not (
        session.new or session.dirty or session.deleted
    )
    for attempt in range(_MAX_ATTEMPTS):
        event = AuditEvent(
            case_id=case_id,
            actor=actor,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            before_json=None if before is None else _canonical_json(before),
            after_json=None if after is None else _canonical_json(after),
            reason=reason,
            version=version,
            ts=utc_now(),
            prev_hash=_tail_hash(session),
        )
        event.hash = _compute_hash(event)
        try:
            with session.begin_nested():
                session.add(event)
                session.flush()
        except IntegrityError:
            if attempt == _MAX_ATTEMPTS - 1:
                raise
            continue
        except OperationalError as exc:
            if not (owns_txn and _is_stale_snapshot(exc)) or attempt == _MAX_ATTEMPTS - 1:
                raise
            session.rollback()
            continue
        return event
    raise AssertionError("unreachable")


def _scan(session: Session) -> tuple[list[AuditEvent], list[ChainBreak]]:
    events = list(session.scalars(select(AuditEvent).order_by(AuditEvent.id)))
    breaks: list[ChainBreak] = []
    prev_hash, prev_id = GENESIS_HASH, None
    for e in events:
        content_ok = e.hash == _compute_hash(e)
        link_ok = e.prev_hash == prev_hash
        if not content_ok or not link_ok:
            if content_ok:
                kind = "missing_predecessor"
            elif link_ok:
                kind = "altered"
            else:
                kind = "unlinked"
            missing = tuple(range((prev_id or 0) + 1, e.id)) if not link_ok else ()
            breaks.append(ChainBreak(
                event_id=e.id, action=e.action, ts=iso_utc(e.ts), kind=kind,
                after_event_id=prev_id, missing_ids=missing, expected_prev_hash=prev_hash,
                stored_prev_hash=e.prev_hash, stored_hash=e.hash,
            ))  # fmt: skip
        prev_hash, prev_id = e.hash, e.id
    return events, breaks


def _break_key(b: dict) -> tuple:
    return (b.get("event_id"), b.get("stored_prev_hash"), b.get("stored_hash"), b.get("kind"))


def verify_chain(session: Session, case_id: int | None = None) -> ChainReport:
    """Walk the whole (global) chain; `case_id` only filters which events are counted.

    A break is excused only when it is a `missing_predecessor` break (the surviving event's
    own content still hashes correctly) that a later, valid `audit.chain_reanchored` event
    documents with the same event id, stored prev_hash and stored hash. An altered event is
    never excused.
    """
    events, breaks = _scan(session)
    documented: dict[tuple, int] = {}
    reanchors: list[Reanchor] = []
    by_id = {e.id: e for e in events}
    for e in events:
        if e.action != REANCHOR_ACTION:
            continue
        try:
            body = json.loads(e.after_json or "{}")
            listed = list(body.get("breaks", []))
        except (ValueError, AttributeError):
            listed, body = [], {}
        valid, problem = True, None
        if e.hash != _compute_hash(e):
            valid, problem = False, "the re-anchor event itself was altered"
        covers: list[int] = []
        for item in listed:
            bid = item.get("event_id")
            target = by_id.get(bid)
            if target is None or target.id >= e.id:
                valid, problem = False, f"documented event {bid} is missing or not earlier"
                continue
            if (target.prev_hash, target.hash) != (
                item.get("stored_prev_hash"), item.get("stored_hash")
            ):
                valid, problem = False, f"documented event {bid} changed after the re-anchor"
                continue
            covers.append(bid)
            if valid and item.get("kind") == "missing_predecessor":
                documented.setdefault(_break_key(item), e.id)
        reanchors.append(Reanchor(
            event_id=e.id, ts=iso_utc(e.ts), actor=e.actor, reason=e.reason,
            covers=tuple(covers), valid=valid, problem=problem,
        ))  # fmt: skip

    resolved: list[ChainBreak] = []
    for b in breaks:
        cover = None
        if b.kind == "missing_predecessor":
            cover = documented.get(_break_key(b.to_json()))
            if cover is not None and cover <= b.event_id:
                cover = None
        resolved.append(b if cover is None else ChainBreak(**{**b.__dict__, "covered_by": cover}))
    bad_reanchor = next((r.event_id for r in reanchors if not r.valid), None)
    uncovered = [b.event_id for b in resolved if b.covered_by is None]
    first_bad = min([*uncovered, *([bad_reanchor] if bad_reanchor else [])], default=None)
    checked = sum(1 for e in events if case_id is None or e.case_id == case_id)
    return ChainReport(
        ok=first_bad is None,
        checked=checked,
        first_bad_event_id=first_bad,
        total=len(events),
        head_hash=events[-1].hash if events else GENESIS_HASH,
        breaks=tuple(resolved),
        reanchors=tuple(reanchors),
    )


class ReanchorRefused(ValueError):
    """The chain has an altered event, which a re-anchor must not paper over."""


def diagnose_chain(session: Session) -> dict:
    """Read-only diagnosis: every break, its kind and the ids missing before it."""
    report = verify_chain(session)
    return report.to_json()


def reanchor_chain(
    session: Session, *, actor: str, reason: str, dry_run: bool = False
) -> dict:
    """Document every open `missing_predecessor` break with one appended re-anchor event.

    Nothing already stored is changed: the break stays visible in the log and in every
    verification report, which lists it as covered by the re-anchor. Idempotent: when every
    break is already covered, nothing is written. Refused when any event's content was
    altered, or when no reason is given. The caller commits.
    """
    if not reason or not reason.strip():
        raise ValueError("a written reason is required")
    report = verify_chain(session)
    altered = [b for b in report.breaks if b.kind != "missing_predecessor"]
    if altered:
        raise ReanchorRefused(
            "event(s) "
            + ", ".join(str(b.event_id) for b in altered)
            + " were altered; a re-anchor only documents removed events"
        )
    open_breaks = [b for b in report.breaks if b.covered_by is None]
    if not open_breaks:
        return {"written": False, "event_id": None, "breaks": [], "report": report.to_json()}
    payload = {
        "breaks": [
            {k: v for k, v in b.to_json().items() if k != "covered_by"} for b in open_breaks
        ],
        "head_before": report.head_hash,
        "events_before": report.total,
    }
    summary = [
        f"#{b.event_id} ({b.action}) follows missing event(s) "
        + (f"{b.missing_ids[0]}-{b.missing_ids[-1]}" if b.missing_ids else "?")
        for b in open_breaks
    ]
    result = {
        "written": not dry_run,
        "event_id": None,
        "breaks": [b.to_json() for b in open_breaks],
        "summary": summary,
    }
    if dry_run:
        result["report"] = report.to_json()
        return result
    ev = append_event(
        session, case_id=None, actor=actor, action=REANCHOR_ACTION,
        entity_type="audit_chain", entity_id="global",
        before={"head_hash": report.head_hash, "events": report.total},
        after=payload, reason=reason.strip(),
    )  # fmt: skip
    result["event_id"] = ev.id
    session.flush()
    result["report"] = verify_chain(session).to_json()
    return result
