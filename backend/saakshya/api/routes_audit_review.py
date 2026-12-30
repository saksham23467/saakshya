"""Audit verification, tamper test, chain re-anchor, reviewer override/revert with new versions,
and policy status per rule.

Reads need `read`. The tamper test needs `read` (it only reads the live DB). Override and
revert need `review`. Re-anchoring the chain needs `approve`.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from saakshya import audit
from saakshya.api.app import get_session
from saakshya.auth import CurrentUser, require
from saakshya.models import Case

router = APIRouter(tags=["audit-review"])


def _case_or_404(session: Session, slug: str) -> Case:
    case = session.scalar(select(Case).where(Case.slug == slug))
    if case is None:
        raise HTTPException(404, "Case not found")
    return case


# --- audit chain -------------------------------------------------------------------------------


def _verify(session: Session, case: Case) -> dict:
    report = audit.verify_chain(session, case.id)
    out = report.to_json()
    out["case"] = case.slug
    out["scope"] = "global chain (all cases); 'checked' counts this case's events"
    return out


@router.get("/cases/{slug}/audit/chain", dependencies=[Depends(require("read"))])
def chain_status(slug: str, session: Session = Depends(get_session)) -> dict:
    return _verify(session, _case_or_404(session, slug))


@router.post("/cases/{slug}/audit/tamper-test", dependencies=[Depends(require("read"))])
def tamper(slug: str, event_id: int | None = None, session: Session = Depends(get_session)) -> dict:
    from saakshya.audit_tamper import tamper_test

    _case_or_404(session, slug)
    try:
        return tamper_test(session, event_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


class ReanchorIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: StrictStr
    dry_run: bool = False


@router.post("/audit/reanchor")
def reanchor(
    body: ReanchorIn,
    user: CurrentUser = Depends(require("approve")),
    session: Session = Depends(get_session),
) -> dict:
    try:
        out = audit.reanchor_chain(
            session, actor=user.username, reason=body.reason, dry_run=body.dry_run
        )
        session.commit()
    except ValueError as exc:
        session.rollback()
        raise HTTPException(422, str(exc)) from None
    return out


# --- override / revert with recalculation ------------------------------------------------------


class ReviewOverrideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_id: StrictStr
    period: StrictStr | None = None
    action: Literal["correct", "resolve", "verify", "reject"] = "correct"
    value: StrictStr | None = None
    scale: Literal["none", "thousand", "lakh", "million", "crore"] = "none"
    candidate_id: StrictInt | None = None
    document_id: StrictInt | None = None
    page_no: StrictInt | None = None
    quote: StrictStr | None = None
    reviewer: StrictStr
    reason: StrictStr


class RevertIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    override_id: StrictInt | None = None
    field_id: StrictStr | None = None
    period: StrictStr | None = None
    reviewer: StrictStr
    reason: StrictStr


def _review_errors(session: Session, fn):
    from saakshya.review_versions import RecalcError

    try:
        return fn()
    except LookupError as exc:
        session.rollback()
        raise HTTPException(404, str(exc)) from None
    except RecalcError as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        session.rollback()
        raise HTTPException(422, str(exc)) from None


@router.post("/cases/{slug}/review/override", status_code=201)
def review_override(
    slug: str,
    body: ReviewOverrideIn,
    request: Request,
    user: CurrentUser = Depends(require("review")),
    session: Session = Depends(get_session),
) -> dict:
    from saakshya.review_versions import override_and_recalc

    data = body.model_dump()
    return _review_errors(session, lambda: override_and_recalc(
        session, slug, actor=user.username, settings=request.app.state.settings, **data
    ))


@router.post("/cases/{slug}/review/revert", status_code=201)
def review_revert(
    slug: str,
    body: RevertIn,
    request: Request,
    user: CurrentUser = Depends(require("review")),
    session: Session = Depends(get_session),
) -> dict:
    from saakshya.review_versions import revert_and_recalc

    data = body.model_dump()
    return _review_errors(session, lambda: revert_and_recalc(
        session, slug, actor=user.username, settings=request.app.state.settings, **data
    ))


@router.get("/cases/{slug}/review/overrides", dependencies=[Depends(require("read"))])
def review_overrides(slug: str, session: Session = Depends(get_session)) -> list[dict]:
    from saakshya.review_versions import review_log

    _case_or_404(session, slug)
    return review_log(session, slug)


# --- policy status -----------------------------------------------------------------------------


@router.get("/cases/{slug}/policy/status")
def policy_status_route(
    slug: str,
    request: Request,
    user: CurrentUser = Depends(require("read")),
    session: Session = Depends(get_session),
) -> dict:
    from saakshya.policy_status import policy_status

    _case_or_404(session, slug)
    try:
        return policy_status(
            session, slug, clearance=user.clearance, settings=request.app.state.settings
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None
