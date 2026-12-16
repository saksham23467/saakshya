"""Maker-checker. The person who changes a figure cannot approve it."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from saakshya.verify import hash_chain


class ReviewError(PermissionError):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def hard_blocks(run: dict[str, Any]) -> list[str]:
    blocks: list[str] = []
    conflict = run.get("conflict") or {}
    if conflict.get("applies") and conflict.get("open"):
        blocks.append("Offer-size conflict is unresolved. Offer-size lines stay blocked.")
    for item in run.get("exceptions") or []:
        if item.get("severity") == "hard" and not item.get("resolved") and item.get("id") != "offer_size":
            blocks.append(item["title"])
    return blocks


def _event(actor: str, actor_type: str, action: str, **extra: Any) -> dict[str, Any]:
    return {
        "at": now_iso(),
        "actor": actor,
        "actor_type": actor_type,
        "action": action,
        "detail": extra.get("detail", ""),
        "field": extra.get("field", ""),
        "before": extra.get("before", ""),
        "after": extra.get("after", ""),
        "reason": extra.get("reason", ""),
    }


def rechain(run: dict[str, Any]) -> None:
    run["audit"] = hash_chain(list(run.get("audit_raw") or []))
    run["review"]["hard_blocks"] = hard_blocks(run)


def resolve_conflict(
    run: dict[str, Any],
    *,
    choice: str,
    actor: str,
    role: str,
    reason: str,
    actor_type: str = "person",
) -> None:
    conflict = run.get("conflict") or {}
    if not conflict.get("applies"):
        raise ReviewError("This IPO has no offer-size conflict to resolve.")
    if role != "dcm":
        raise ReviewError("Only the DCM maker can choose the offer-size basis.")
    if choice not in {"gross_at_cap", "net_of_employee_discount"}:
        raise ReviewError("Choose gross at cap, or net of the employee discount.")
    if not reason or not reason.strip():
        raise ReviewError("A reason is required. The choice is not automatic.")
    actor = actor.strip()
    if not actor:
        raise ReviewError("The maker's name is required.")
    before = conflict.get("choice") or ""
    picked = next(item for item in conflict["candidates"] if item["id"] == choice)
    conflict["open"] = False
    conflict["choice"] = choice
    conflict["choice_label"] = picked["label"]
    conflict["choice_cr"] = picked["value_cr"]
    conflict["reason"] = reason.strip()
    conflict["actor"] = actor
    conflict["actor_type"] = actor_type
    for item in run.get("exceptions") or []:
        if item.get("id") == "offer_size":
            item["resolved"] = True
            item["severity"] = "note"
            item["detail"] = conflict["explanation"] + f" Reviewer chose {picked['label']} (Rs {picked['value_cr']} Cr). {reason.strip()}"
    run["workbook_inputs"]["offer_choice_cr"] = picked["value_cr"]
    run["workbook_inputs"]["offer_choice_label"] = picked["label"]
    run["review"]["maker"] = {
        "name": actor,
        "role": "dcm",
        "actor_type": actor_type,
        "at": now_iso(),
        "choice": choice,
        "reason": reason.strip(),
    }
    run["audit_raw"].append(
        _event(
            actor,
            actor_type,
            "resolve_conflict",
            field="offer_size",
            before=before,
            after=choice,
            reason=reason.strip(),
            detail=f"Chose {picked['label']} at Rs {picked['value_cr']} Cr. The other figure stays visible.",
        )
    )
    rechain(run)


def submit_working(run: dict[str, Any], *, actor: str, role: str, actor_type: str = "person") -> None:
    if role != "dcm":
        raise ReviewError("Only the DCM maker submits the working.")
    actor = actor.strip()
    if not actor:
        raise ReviewError("The maker's name is required.")
    maker = run["review"].get("maker") or {}
    if maker.get("name") and maker["name"].strip().lower() != actor.lower():
        raise ReviewError("The named maker does not match the person who resolved the conflict.")
    run["review"]["maker"] = {
        **maker,
        "name": actor,
        "role": "dcm",
        "actor_type": actor_type,
        "submitted_at": now_iso(),
    }
    run["review"]["decision"] = "pending"
    run["audit_raw"].append(
        _event(actor, actor_type, "submit", detail="Working submitted to a non-DCM checker. Manual items are not marked as passes.")
    )
    rechain(run)


def http_may_decide(run: dict[str, Any], viewer_sub: str) -> None:
    """A browser decision has to be a different person from the one who submitted."""
    maker = (run.get("review") or {}).get("maker") or {}
    if not isinstance(maker, dict) or maker.get("actor_type") == "scripted_demo" or not maker.get("sub"):
        raise ReviewError("Submit the draft before a different person decides.")
    if maker.get("sub") == viewer_sub:
        raise ReviewError("The person who submitted the working cannot approve or reject it.")


def decide(
    run: dict[str, Any],
    *,
    decision: str,
    actor: str,
    role: str,
    reason: str,
    actor_type: str = "person",
    actor_sub: str | None = None,
) -> None:
    if role != "checker":
        raise ReviewError("Approval sits with a non-DCM checker. The maker cannot approve.")
    if decision not in {"approve", "reject"}:
        raise ReviewError("Decision is approve or reject.")
    actor = actor.strip()
    if not actor or not reason or not reason.strip():
        raise ReviewError("The checker’s name and a reason are required.")
    maker_row = run["review"].get("maker") or {}
    maker = maker_row.get("name") or ""
    maker_sub = maker_row.get("sub") or ""
    if actor_sub and maker_sub:
        if actor_sub == maker_sub:
            raise ReviewError("The maker cannot approve or reject their own working.")
    elif maker and actor.lower() == maker.strip().lower():
        raise ReviewError("The maker cannot approve or reject their own working.")
    blocks = hard_blocks(run)
    run["review"]["hard_blocks"] = blocks
    if decision == "approve" and blocks:
        raise ReviewError("Hard blocks are still open: " + " ".join(blocks))
    run["review"]["checker"] = {
        "name": actor,
        "role": "checker",
        "actor_type": actor_type,
        "at": now_iso(),
        "decision": decision,
        "reason": reason.strip(),
    }
    run["review"]["decision"] = "approved" if decision == "approve" else "rejected"
    run["audit_raw"].append(
        _event(
            actor,
            actor_type,
            decision,
            reason=reason.strip(),
            detail="Policy fails cannot be flipped to a pass. This action does not change a test result.",
        )
    )
    rechain(run)
