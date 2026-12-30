"""Provisional web values: the fields a saved Chittorgarh / InvestorGain / NSE page may fill when
the offer documents do not give them, and the rules that keep such a value apart from an
audited one.

A market page (a `market_snapshot` document, source rank 5) is a convenience, not a filing. For
the fields below its value is only a fallback and is always a *provisional web value*:

* it never overwrites or contradicts an RHP, exchange, anchor or rating-agency value: when any
  non-web candidate for the field passes gates 1 and 2, the web candidates are set aside (they
  stay in `field_candidates` for the audit trail) and they neither vote against nor vouch for an
  official value in gates 4 and 5;
* it is never `usable` / `OK`: the best it can be is `review` / `REVIEW`, with a reason that
  says so (persisted with the fact), and a person must verify it before it counts as OK;
* the IC note prints it with a plain qualifier, "(tentative, web)", "(est., unverified)" or
  "(web, unverified)", in place of "(under review)", so a reader sees at once that it is not an
  audited RHP figure.

No database column is involved: a candidate is provisional by its field and its document type.
"""

from __future__ import annotations

import re
from typing import Final

# field -> kind of provisional value
PROVISIONAL_FIELDS: Final[dict[str, str]] = {
    "issue.allotment_date": "tentative",
    "issue.listing_date": "tentative",
    "issue.registrar": "web",
    "issue.market_capitalisation_at_upper": "estimate",
    "issue.total_issue_size_at_upper": "estimate",
}
LABELS: Final[dict[str, str]] = {
    "tentative": "tentative, web",
    "estimate": "est., unverified",
    "web": "web, unverified",
}
REASON_PREFIX: Final = "provisional web value"
_MARKET_SNAPSHOT = "market_snapshot"
_ACTUAL = re.compile(r"\bListed on\b", re.IGNORECASE)  # a date the page prints as having happened
_LABEL_IN_REASON = re.compile(r"^" + re.escape(REASON_PREFIX) + r" \(([^)]+)\)")


def provisional_kind(field_id: str, doc_type: object, quote: str | None = None) -> str | None:
    """"tentative" | "estimate" | "web" when a candidate for this field from this kind of
    document is a provisional web value, else None (an RHP or exchange filing is never one)."""
    kind = PROVISIONAL_FIELDS.get(field_id)
    if kind is None or str(getattr(doc_type, "value", doc_type)) != _MARKET_SNAPSHOT:
        return None
    if kind == "tentative" and quote and _ACTUAL.search(quote):
        return "web"  # "Listed on ..." states what happened; still a web value, not a tentative date
    return kind


def provisional_reason(kind: str) -> str:
    """The reason persisted with a fact that rests on a provisional web value."""
    return (
        f"{REASON_PREFIX} ({LABELS[kind]}): taken from a saved Chittorgarh, InvestorGain or NSE "
        "page because the offer documents do not give it; not an audited RHP figure"
    )


def provisional_label(reasons: object) -> str | None:
    """The qualifier ("tentative, web", ...) of a fact's reasons, or None for an ordinary fact."""
    for r in reasons or ():  # type: ignore[attr-defined]
        m = _LABEL_IN_REASON.match(str(r))
        if m:
            return m[1]
    return None


__all__ = [
    "LABELS",
    "PROVISIONAL_FIELDS",
    "REASON_PREFIX",
    "provisional_kind",
    "provisional_label",
    "provisional_reason",
]
