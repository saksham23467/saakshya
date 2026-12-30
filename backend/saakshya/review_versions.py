"""Reviewer override or revert, then deterministic recalculation and a new output version.

Built on the existing review machinery: an override is the same append-only `FieldOverride`
row that `review.create_override` writes (same citation gates, same `field.override` audit
event). A revert is an append-only `OverrideReversion` row naming the override it cancels.
After either, the case is re-analysed from the same extraction run, bid and oversubscription
as the latest analysis (metrics and policy are recomputed in code), and a new output version
is rendered with provider "none" (facts only, no model call, so no paid call).
"""

from __future__ import annotations


from sqlalchemy import select
from sqlalchemy.orm import Session

from saakshya.audit import append_event
from saakshya.models import Case, FieldOverride, OutputVersion, OverrideReversion
from saakshya.review import create_override
from saakshya.settings import Settings, get_settings

RENDER_PROVIDER = "none"


class RecalcError(RuntimeError):
    """The override was recorded, but recalculation or rendering failed."""


def _case(session: Session, slug: str) -> Case:
    case = session.scalar(select(Case).where(Case.slug == slug))
    if case is None:
        raise LookupError(f"unknown case {slug!r}")
    return case


def _check_reviewer(reviewer: str | None, actor: str) -> None:
    if reviewer is None or not reviewer.strip():
        raise ValueError("the reviewer's name is required")
    if reviewer.strip() != actor:
        raise ValueError(
            f"reviewer name {reviewer.strip()!r} does not match the signed-in user {actor!r}"
        )


def latest_version(session: Session, case_id: int) -> OutputVersion | None:
    return session.scalars(
        select(OutputVersion)
        .where(OutputVersion.case_id == case_id)
        .order_by(OutputVersion.version.desc())
        .limit(1)
    ).first()


def reverted_ids(session: Session, case_id: int) -> set[int]:
    return set(
        session.scalars(
            select(OverrideReversion.override_id).where(OverrideReversion.case_id == case_id)
        )
    )


def active_override(
    session: Session, case_id: int, field_id: str, period: str | None
) -> FieldOverride | None:
    """The override in force for (field, period): the latest one not reverted."""
    reverted = reverted_ids(session, case_id)
    q = select(FieldOverride).where(
        FieldOverride.case_id == case_id, FieldOverride.field_id == field_id
    )
    q = q.where(FieldOverride.period.is_(None) if period is None else FieldOverride.period == period)
    for o in session.scalars(q.order_by(FieldOverride.id.desc())):
        if o.id not in reverted:
            return o
    return None


def _recalc(
    session: Session, slug: str, actor: str, settings: Settings, cause: dict
) -> dict:
    from saakshya.pipeline.analyse_job import latest_analysis, parse_bid, parse_oversubscription, run_analysis
    from saakshya.pipeline.render_job import render_outputs

    case = _case(session, slug)
    prev = latest_analysis(session, slug)
    before = latest_version(session, case.id)
    bid = parse_bid(prev.bid_amount) if prev is not None and prev.bid_amount else None
    over = (
        parse_oversubscription(prev.oversubscription)
        if prev is not None and prev.oversubscription
        else None
    )
    extraction_run = prev.extraction_run_id if prev is not None else None
    session.commit()  # the review row and its audit event are durable before recalculation
    try:
        run = run_analysis(
            session, slug, extraction_run=extraction_run, bid=bid, oversubscription=over,
            actor=actor, settings=settings,
        )  # fmt: skip
        ov = render_outputs(
            session, slug, analysis_id=run.id, provider_name=RENDER_PROVIDER,
            actor=actor, settings=settings,
        )  # fmt: skip
    except Exception as exc:  # noqa: BLE001  (reported to the caller with the saved override)
        session.rollback()
        raise RecalcError(f"recorded, but recalculation failed: {exc}") from exc
    append_event(
        session, case_id=case.id, actor=actor, action="review.version_created",
        entity_type="output_version", entity_id=f"{slug}/v{ov.version}",
        before={"version": before.version if before else None,
                "analysis_id": prev.id if prev else None},
        after={"version": ov.version, "analysis_id": run.id, "provider": RENDER_PROVIDER,
               **cause},
        reason=cause.get("reason"), version=ov.version,
    )  # fmt: skip
    session.commit()
    return {
        "version": ov.version,
        "analysis_id": run.id,
        "previous_version": before.version if before else None,
        "conclusion": run.conclusion,
    }


def override_and_recalc(
    session: Session,
    slug: str,
    *,
    actor: str,
    reviewer: str | None,
    reason: str | None,
    field_id: str,
    period: str | None,
    value: str | None,
    action: str = "correct",
    scale: str = "none",
    candidate_id: int | None = None,
    document_id: int | None = None,
    page_no: int | None = None,
    quote: str | None = None,
    settings: Settings | None = None,
) -> dict:
    settings = settings or get_settings()
    _check_reviewer(reviewer, actor)
    if reason is None or not reason.strip():
        raise ValueError("a written reason is required")
    o = create_override(
        session, slug, field_id=field_id, period=period, action=action, actor=actor,
        reason=reason, value=value, scale=scale, candidate_id=candidate_id,
        document_id=document_id, page_no=page_no, quote=quote, settings=settings,
    )  # fmt: skip
    session.flush()
    out = _recalc(session, slug, actor, settings, {
        "cause": "override", "override_id": o.id, "field_id": field_id, "period": period,
        "action": action, "reason": reason.strip(),
    })
    return {"override_id": o.id, "field_id": field_id, "period": period, "action": action,
            "value": o.value, "replaced_value": o.replaced_value, **out}


def revert_and_recalc(
    session: Session,
    slug: str,
    *,
    actor: str,
    reviewer: str | None,
    reason: str | None,
    override_id: int | None = None,
    field_id: str | None = None,
    period: str | None = None,
    settings: Settings | None = None,
) -> dict:
    """Cancel the override in force (by id, or the active one of a field) and recalculate."""
    settings = settings or get_settings()
    _check_reviewer(reviewer, actor)
    if reason is None or not reason.strip():
        raise ValueError("a written reason is required")
    case = _case(session, slug)
    if override_id is not None:
        o = session.get(FieldOverride, override_id)
        if o is None or o.case_id != case.id:
            raise LookupError(f"override {override_id} is not an override of case {slug!r}")
        current = active_override(session, case.id, o.field_id, o.period)
        if o.id in reverted_ids(session, case.id):
            raise ValueError(f"override {override_id} was already reverted")
        if current is None or current.id != o.id:
            raise ValueError(
                f"override {override_id} is not the decision in force for its field; "
                "revert the later override first"
            )
    else:
        if not field_id:
            raise ValueError("give override_id, or field_id (and period)")
        o = active_override(session, case.id, field_id, period)
        if o is None:
            raise LookupError(f"no override in force for {field_id}" + (f"@{period}" if period else ""))
    rev = OverrideReversion(
        case_id=case.id, override_id=o.id, field_id=o.field_id, period=o.period,
        reason=reason.strip(), actor=actor,
    )  # fmt: skip
    session.add(rev)
    session.flush()
    restored = active_override(session, case.id, o.field_id, o.period)
    append_event(
        session, case_id=case.id, actor=actor, action="field.override_reverted",
        entity_type="override_reversion", entity_id=rev.id,
        before={"override_id": o.id, "action": o.action, "field_id": o.field_id,
                "period": o.period, "value": o.value},
        after={"reverted_override_id": o.id, "field_id": o.field_id, "period": o.period,
               "in_force_override_id": restored.id if restored else None,
               "restored": "earlier override" if restored else "extracted value"},
        reason=reason.strip(),
    )  # fmt: skip
    out = _recalc(session, slug, actor, settings, {
        "cause": "revert", "reverted_override_id": o.id, "field_id": o.field_id,
        "period": o.period, "reason": reason.strip(),
    })
    return {"reversion_id": rev.id, "reverted_override_id": o.id, "field_id": o.field_id,
            "period": o.period,
            "in_force_override_id": restored.id if restored else None, **out}


def review_log(session: Session, slug: str) -> list[dict]:
    """Every override of the case with its reversion, newest last."""
    from saakshya.db import iso_utc

    case = _case(session, slug)
    revs = {
        r.override_id: r
        for r in session.scalars(
            select(OverrideReversion).where(OverrideReversion.case_id == case.id)
        )
    }
    active: dict[tuple, int] = {}
    rows = list(session.scalars(
        select(FieldOverride).where(FieldOverride.case_id == case.id).order_by(FieldOverride.id)
    ))
    for o in rows:
        if o.id not in revs:
            active[(o.field_id, o.period)] = o.id
    return [
        {
            "id": o.id, "field_id": o.field_id, "period": o.period, "action": o.action,
            "value": o.value, "replaced_value": o.replaced_value, "actor": o.actor,
            "reason": o.reason, "created_at": iso_utc(o.created_at),
            "reverted": o.id in revs,
            "reverted_by": revs[o.id].actor if o.id in revs else None,
            "revert_reason": revs[o.id].reason if o.id in revs else None,
            "in_force": active.get((o.field_id, o.period)) == o.id,
        }
        for o in rows
    ]


