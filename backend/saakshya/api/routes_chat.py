"""Ask the IC note: POST /cases/{slug}/outputs/{version}/ask.

Answers come from the rendered IC note of that version only, in the tier the caller may see
(the masked internal pack for a viewer). Bedrock is the only model provider used. Every
question is audit-logged with token counts and cost, never the answer text.
"""

from __future__ import annotations

import json
import logging
from decimal import Decimal, InvalidOperation
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictStr
from sqlalchemy.orm import Session

from saakshya.api.app import get_session
from saakshya.api.routes_outputs import _resolve, _version_or_404
from saakshya.audit import append_event
from saakshya.auth import CurrentUser, require
from saakshya.chat.note_chat import CostCapExceeded, ask, build_context, estimate_tokens
from saakshya.chat.note_meta import from_layout
from saakshya.llm.base import LLMError
from saakshya.settings import Settings

router = APIRouter(tags=["chat"])
log = logging.getLogger("saakshya.chat")


class HistoryTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: StrictStr = Field(max_length=2000)


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: StrictStr = Field(min_length=1, max_length=1000)
    history: list[HistoryTurn] = Field(default_factory=list, max_length=12)


def chat_provider(settings: Settings):
    """Bedrock only (privacy): any other configured provider is refused, except the offline
    "fake" provider used by tests."""
    name = settings.chat_provider
    if name == "fake":
        from saakshya.llm.fake import FakeProvider

        return FakeProvider(lambda s, p, schema: {"answer": "", "citations": [], "refused": True})
    if name != "bedrock":
        raise HTTPException(503, "the IC note chatbot uses Amazon Bedrock only")
    from saakshya.llm.bedrock_provider import BedrockProvider, bedrock_status

    ok, why = bedrock_status(settings)
    if not ok:
        raise HTTPException(503, f"Bedrock is not available: {why}")
    return BedrockProvider(settings)


def _displayed_layout(settings, slug, ov, path, session, case_id):
    from saakshya.pipeline import render_job as RJ
    from saakshya.render.note_layout import layout_for_file

    workbook = path.parent / f"IPO_Working_v{ov.version}.xlsx"
    try:
        rhp_inputs = RJ._rhp_inputs(session, case_id)
    except Exception:  # noqa: BLE001
        rhp_inputs = {}
    try:
        selling_offer = RJ._selling_offer(session, case_id)
    except Exception:  # noqa: BLE001
        selling_offer = None
    return layout_for_file(
        path, workbook if workbook.is_file() else None,
        rhp_inputs=rhp_inputs, selling_offer=selling_offer,
    )


def _lazy_provider(request: Request, settings: Settings):
    existing = getattr(request.app.state, "chat_provider", None)
    if existing is not None:
        return existing
    if settings.chat_provider not in ("bedrock", "fake"):
        return chat_provider(settings)

    class LazyBedrock:
        def __init__(self):
            self._p = None

        def _get(self):
            if self._p is None:
                try:
                    self._p = chat_provider(settings)
                except HTTPException as exc:
                    self.unavailable = exc
                    raise LLMError(str(exc.detail)) from exc
            return self._p

        @property
        def model(self):
            return getattr(self._p, "model", None) if self._p else (
                getattr(settings, "bedrock_model", None) or "bedrock"
            )

        @property
        def name(self):
            return getattr(self._p, "name", None) if self._p else settings.chat_provider

        def generate_json_with_usage(self, system, prompt, schema, max_tokens):
            p = self._get()
            fn = getattr(p, "generate_json_with_usage", None)
            if fn is not None:
                return fn(system, prompt, schema, max_tokens=max_tokens)
            out = p.generate_json(system, prompt, schema)
            return out, estimate_tokens(system + prompt), estimate_tokens(json.dumps(out))

    return LazyBedrock()


def _cap(settings: Settings) -> Decimal:
    try:
        return Decimal(str(settings.chat_max_cost_usd))
    except InvalidOperation:
        return Decimal("0.02")


@router.post("/cases/{slug}/outputs/{version}/ask")
def ask_note(
    slug: str,
    version: int,
    body: AskIn,
    request: Request,
    user: CurrentUser = Depends(require("read")),
    session: Session = Depends(get_session),
) -> dict:
    settings: Settings = request.app.state.settings
    case, ov = _version_or_404(session, slug, version)
    path = _resolve(settings, slug, ov, user, f"IC_Note_v{version}.json", None)
    note = json.loads(path.read_text(encoding="utf-8"))
    question = body.question.strip()
    if not question:
        raise HTTPException(422, "question is empty")
    ctx = build_context(note, session, ov.analysis_id)
    try:
        shown = _displayed_layout(settings, slug, ov, path, session, case.id)
    except Exception as exc:  # noqa: BLE001 - older stored notes fall back to their stored lines
        log.info("ic note chat uses stored lines: %s", type(exc).__name__)
        shown = None
    if shown is not None:
        ctx = from_layout(note, shown, original=ctx)
    provider = _lazy_provider(request, settings)

    outcome = "answered"
    result = None
    error: HTTPException | None = None
    try:
        result = ask(
            provider, ctx, question, [h.model_dump() for h in body.history],
            max_cost_usd=_cap(settings), max_output_tokens=settings.chat_max_output_tokens,
        )
        outcome = "refused" if result.refused else "answered"
    except CostCapExceeded as exc:
        outcome = "cap_exceeded"
        error = HTTPException(429, str(exc))
    except Exception as exc:  # noqa: BLE001
        outcome = "error"
        log.warning("ic note chat failed: %s", type(exc).__name__)
        error = HTTPException(502, "the chatbot could not answer right now")

    unavailable = getattr(provider, "unavailable", None)
    if unavailable is not None:
        outcome = "error"
        result = None
        error = unavailable
    usage = result.usage if result else None
    after = {
        "version": version,
        "question": question[:200],
        "outcome": outcome,
        "model": "deterministic" if result is not None and result.model == "deterministic" else getattr(provider, "model", None),
        "provider": "none" if result is not None and result.model == "deterministic" else getattr(provider, "name", None),
        "input_tokens": usage.input_tokens if usage else 0,
        "output_tokens": usage.output_tokens if usage else 0,
        "model_calls": usage.calls if usage else 0,
        "cost_usd": f"{usage.cost_usd:.6f}" if usage else "0",
        "latency_ms": result.latency_ms if result else None,
        "checks": result.checks if result else [],
        "cited_rows": [c["row_id"] for c in result.citations] if result else [],
    }
    log.info("ic_note_chat %s", json.dumps({k: v for k, v in after.items() if k != "question"}))
    append_event(
        session, case_id=case.id, actor=user.username, action="note.asked", entity_type="output",
        entity_id=str(version), after=after, version=version,
    )
    session.commit()
    if error is not None:
        raise error
    assert result is not None
    return {
        "answer": result.answer,
        "citations": result.citations,
        "refused": result.refused,
        "version": version,
        "usage": {
            "input_tokens": result.usage.input_tokens,
            "output_tokens": result.usage.output_tokens,
            "model_calls": result.usage.calls,
            "cost_usd": f"{result.usage.cost_usd:.6f}",
            "latency_ms": result.latency_ms,
            "model": result.model,
        },
    }
