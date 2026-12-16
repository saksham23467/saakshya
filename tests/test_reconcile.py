"""The offer-size gap is explained and not auto-picked."""

from decimal import Decimal

from saakshya.engine import offer_bridge
from saakshya.reconcile import offer_size_conflict, portion_notes


def test_employee_discount_explains_the_offer_gap_and_nothing_is_picked():
    bridge = offer_bridge(Decimal("12174046"), Decimal("700"), Decimal("14000"), Decimal("65"))
    conflict = offer_size_conflict(bridge, "8520.92")
    assert conflict["applies"] is True
    assert conflict["auto_picked"] is False
    assert conflict["open"] is True
    assert conflict["choice"] is None
    assert [item["id"] for item in conflict["candidates"]] == ["gross_at_cap", "net_of_employee_discount"]
    assert conflict["candidates"][0]["value_cr"] == "852.18"
    assert conflict["candidates"][1]["value_cr"] == "852.09"
    text = conflict["explanation"]
    assert "14000" in text
    assert "65" in text
    assert "852.18" in text
    assert "852.09" in text


def test_one_share_and_odd_anchor_are_notes():
    notes = portion_notes({"net_offer_shares": "12160046", "qib_portion_shares": "6080022", "anchor_portion_shares": "3648013"})
    ids = {note["id"] for note in notes}
    assert ids == {"qib_rounding", "anchor_odd_lot"}
    assert all(note["severity"] == "note" for note in notes)
