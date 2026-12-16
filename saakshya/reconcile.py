"""Conflicts the machine will not settle by itself."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from saakshya.money import D, money


def offer_size_conflict(bridge: dict[str, Any] | None, prospectus_million: str | None) -> dict[str, Any]:
    """Gross at the cap versus the prospectus net of the employee discount.

    The two figures describe different things. Nothing is auto-picked.
    """
    if not bridge or prospectus_million in (None, "undisclosed"):
        return {"applies": False, "open": False, "auto_picked": False, "candidates": []}
    explanation = (
        f"The RHP states {bridge['shares']} shares and leaves the rupee amount blank. "
        f"At the cap of Rs {bridge['price_inr']} that is Rs {bridge['gross_inr']} "
        f"(Rs {bridge['gross_cr']} Cr). The prospectus prints Rs {prospectus_million} million, "
        f"which is Rs {bridge['net_inr']} (Rs {bridge['net_cr']} Cr). "
        f"The gap is Rs {bridge['discount_inr']}: {bridge['employee_shares']} employee shares "
        f"times a Rs {bridge['discount_per_share_inr']} discount. "
        "A reviewer chooses gross at the cap, or net of that discount. "
        "Dependent offer-size lines stay blocked until then."
    )
    return {
        "id": "offer_size",
        "applies": True,
        "auto_picked": False,
        "open": True,
        "choice": None,
        "reason": None,
        "actor": None,
        "explanation": explanation,
        "candidates": [
            {
                "id": "gross_at_cap",
                "label": "Gross at cap",
                "value_cr": bridge["gross_cr"],
                "value_inr": bridge["gross_inr"],
                "source": "RHP share count × prospectus cap price",
            },
            {
                "id": "net_of_employee_discount",
                "label": "Net of employee discount",
                "value_cr": bridge["net_cr"],
                "value_inr": bridge["net_inr"],
                "source": "Prospectus aggregate, net of 14,000 shares × Rs 65",
            },
        ],
    }


def portion_notes(values: dict[str, str]) -> list[dict[str, str]]:
    """One-share residuals and an odd anchor allotment. Notes, not failed identities."""
    notes: list[dict[str, str]] = []
    try:
        net = D(values["net_offer_shares"])
        qib = D(values["qib_portion_shares"])
    except (KeyError, Exception):
        net = qib = None
    if net is not None and qib is not None:
        exact = net / Decimal(2)
        gap = qib - exact
        if gap != 0 and abs(gap) <= 1:
            notes.append(
                {
                    "id": "qib_rounding",
                    "category": "gate_or_arithmetic",
                    "severity": "note",
                    "title": "QIB portion differs from 50% of the net offer by one share",
                    "detail": (
                        f"50% of {money(net)} net-offer shares is {money(exact)}. "
                        f"The prospectus states {money(qib)}. The residual is allotment rounding, not a second offer size."
                    ),
                }
            )
    try:
        anchor = D(values["anchor_portion_shares"])
    except (KeyError, Exception):
        anchor = None
    if anchor is not None and int(anchor) % 2 == 1:
        notes.append(
            {
                "id": "anchor_odd_lot",
                "category": "gate_or_arithmetic",
                "severity": "note",
                "title": "Anchor allotment does not split into whole locked-in halves",
                "detail": (
                    f"{money(anchor)} anchor shares is an odd count. "
                    "A 50% / 50% lock-in (90 days and 30 days) does not land on a whole share. "
                    "Left for the reviewer; the bank is not bidding as an anchor."
                ),
            }
        )
    return notes
