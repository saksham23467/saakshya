"""Five gates, source reconciliation, hash-chained audit, and masking."""

from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal
from typing import Any

from saakshya.money import D, money

GATE_NAMES = ("schema", "quote", "arithmetic", "agreement", "plausibility")


def _norm_space(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text or "")


def usable(passes: int) -> str:
    if passes >= 5:
        return "usable"
    if passes == 4:
        return "review"
    return "exception"


def gate_schema(kind: str, value: str | None, unit: str | None) -> dict[str, Any]:
    if value is None or value == "":
        return {"gate": "schema", "pass": False, "detail": "No value."}
    if kind == "decimal":
        try:
            D(value)
        except Exception:
            return {"gate": "schema", "pass": False, "detail": "Value is not a decimal."}
    elif kind == "int":
        try:
            if D(value) != D(value).to_integral_value():
                return {"gate": "schema", "pass": False, "detail": "Expected a whole number."}
        except Exception:
            return {"gate": "schema", "pass": False, "detail": "Value is not an integer."}
    elif kind == "text":
        return {"gate": "schema", "pass": True, "detail": "Text value present."}
    else:
        return {"gate": "schema", "pass": False, "detail": f"Unknown kind {kind}."}
    return {"gate": "schema", "pass": True, "detail": f"{kind} value parsed."}


def gate_quote(kind: str, value: str | None, quote: str, page_text: str) -> dict[str, Any]:
    if not quote:
        return {"gate": "quote", "pass": False, "detail": "No quote."}
    if _norm_space(quote) not in _norm_space(page_text):
        return {"gate": "quote", "pass": False, "detail": "Quote was not found on the cited page."}
    if value is None:
        return {"gate": "quote", "pass": False, "detail": "Quote is present but the value is empty."}
    if kind == "text" or value in {"undisclosed", "not_applicable", "none"}:
        return {"gate": "quote", "pass": True, "detail": "Quote is on the cited page."}
    wanted = _digits(value)
    # A signed value must show the digits; the sign is checked separately when the quote uses parentheses.
    if wanted and wanted not in _digits(quote):
        return {"gate": "quote", "pass": False, "detail": "The digits of the value are not in the quote."}
    if str(value).startswith("-") and "(" not in quote and "-" not in quote:
        return {"gate": "quote", "pass": False, "detail": "Negative value but the quote has no sign."}
    return {"gate": "quote", "pass": True, "detail": "Quote is on the cited page and the digits match."}


def gate_arithmetic(detail: str | None, ok: bool | None) -> dict[str, Any]:
    if ok is None:
        return {"gate": "arithmetic", "pass": True, "detail": detail or "No cross-field identity is defined for this field."}
    return {"gate": "arithmetic", "pass": bool(ok), "detail": detail or ("Identity holds." if ok else "Identity failed.")}


def gate_agreement(left: str | None, right: str | None) -> dict[str, Any]:
    if left is None or right is None:
        return {"gate": "agreement", "pass": False, "detail": "One extractor did not return this field."}
    if _norm_space(left) != _norm_space(right):
        return {"gate": "agreement", "pass": False, "detail": f"Rule reader {left} vs second reader {right}."}
    return {"gate": "agreement", "pass": True, "detail": "Both extractors returned the same value."}


def gate_plausibility(kind: str, value: str | None, low: str | None, high: str | None) -> dict[str, Any]:
    if kind == "text" or value in {"undisclosed", "not_applicable", "none"}:
        return {"gate": "plausibility", "pass": True, "detail": "No numeric range applies."}
    try:
        number = D(value)
    except Exception:
        return {"gate": "plausibility", "pass": False, "detail": "Value is outside any range because it does not parse."}
    if low is not None and number < D(low):
        return {"gate": "plausibility", "pass": False, "detail": f"{money(number)} is below {low}."}
    if high is not None and number > D(high):
        return {"gate": "plausibility", "pass": False, "detail": f"{money(number)} is above {high}."}
    return {"gate": "plausibility", "pass": True, "detail": "Inside the configured range."}


def score_gates(results: list[dict[str, Any]]) -> dict[str, Any]:
    passed = sum(1 for item in results if item["pass"])
    return {"passed": passed, "of": len(results), "use": usable(passed), "gates": results}


def canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def hash_chain(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    previous = "0" * 64
    chained: list[dict[str, Any]] = []
    for index, event in enumerate(events, start=1):
        body = {key: value for key, value in event.items() if key not in {"hash", "prev_hash"}}
        body["seq"] = index
        digest = hashlib.sha256((previous + canonical_json(body)).encode("utf-8")).hexdigest()
        chained.append({**body, "prev_hash": previous, "hash": digest})
        previous = digest
    return chained


def verify_chain(events: list[dict[str, Any]]) -> bool:
    previous = "0" * 64
    for event in events:
        body = {key: value for key, value in event.items() if key not in {"hash", "prev_hash"}}
        digest = hashlib.sha256((previous + canonical_json(body)).encode("utf-8")).hexdigest()
        if event.get("prev_hash") != previous or event.get("hash") != digest:
            return False
        previous = digest
    return True


def file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# Roles: public sees filings only. dcm sees internal policy and exposure.
# restricted sees internal files and is the only role allowed to send them to a local model.
MASK = "••"


def visible(confidentiality: str, role: str) -> bool:
    level = (confidentiality or "PUBLIC").upper()
    role = (role or "public").lower()
    if level == "PUBLIC":
        return True
    if level == "INTERNAL":
        # Checker sees policy clauses. The exposure book stays restricted.
        return role in {"dcm", "restricted", "checker"}
    if level == "RESTRICTED":
        return role in {"dcm", "restricted"}
    return False


def mask_value(value: Any, confidentiality: str, role: str) -> Any:
    if visible(confidentiality, role):
        return value
    if value in (None, "", [], {}):
        return value
    return MASK


def llm_may_read(confidentiality: str, llm_mode: str) -> bool:
    """Restricted and internal text stays off a cloud model."""
    level = (confidentiality or "PUBLIC").upper()
    if level == "PUBLIC":
        return True
    return llm_mode in {"mock", "local"}
