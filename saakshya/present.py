"""Mask a run for the role looking at it. This is a demo of field masking, not authentication."""

from __future__ import annotations

import copy
from typing import Any

from saakshya.verify import visible

PUBLIC_SCENARIO = {
    "bid_cr",
    "bid_cr_input",
    "holding_pct",
    "holding_status",
    "holding_limit_pct",
    "market_cap_cr",
    "stop_loss_trigger_inr",
    "stop_loss_status",
    "formula_holding",
    "status",
    "detail",
    "note",
    "book_level",
}


def mask_run(run: dict[str, Any], role: str) -> dict[str, Any]:
    data = copy.deepcopy(run)
    data.pop("audit_raw", None)
    see_book = visible("RESTRICTED", role)
    if not see_book:
        data.pop("book", None)
        inputs = data.get("workbook_inputs") or {}
        for key in ("industry_used_cr", "industry_limit_cr"):
            if key in inputs:
                inputs[key] = "••"
    for field in data.get("fields") or []:
        if not visible(field.get("confidentiality") or "PUBLIC", role):
            field["value"] = "••"
            field["citation"] = None
            field["second"] = None
            field["rule_value"] = "••"
            field["second_value"] = "••"
    for item in data.get("calculated") or []:
        if not visible(item.get("confidentiality") or "PUBLIC", role):
            item["value"] = "••"
            item["detail"] = "••"
    for item in data.get("policy") or []:
        if not visible(item.get("confidentiality") or "INTERNAL", role):
            item["detail"] = "••"
            item["status"] = "••"
            item["value"] = "••"
            item["observation"] = None
    for item in data.get("exceptions") or []:
        if not visible(item.get("confidentiality") or "PUBLIC", role):
            item["title"] = "Restricted"
            item["detail"] = "••"
    masked_scenarios = []
    for scenario in data.get("scenarios") or []:
        if see_book:
            masked_scenarios.append(scenario)
            continue
        masked_scenarios.append({key: ("••" if key not in PUBLIC_SCENARIO else value) for key, value in scenario.items()})
    data["scenarios"] = masked_scenarios
    for section in data.get("sections") or []:
        for line in section["lines"]:
            if not visible(str(line.get("level") or "PUBLIC"), role):
                line["text"] = "••"
                line["cite"] = None
    review = data.get("review") or {}
    for seat in ("maker", "checker"):
        person = review.get(seat)
        if isinstance(person, dict):
            person.pop("sub", None)
    data["role"] = role
    data["masking_note"] = (
        "The role switch hides restricted fields. It is not bank authentication. "
        "Holdings and limits in this prototype are synthetic."
    )
    return data


def mask_scenario(scenario: dict[str, Any], role: str) -> dict[str, Any]:
    if visible("RESTRICTED", role):
        return scenario
    return {key: ("••" if key not in PUBLIC_SCENARIO else value) for key, value in scenario.items()}
