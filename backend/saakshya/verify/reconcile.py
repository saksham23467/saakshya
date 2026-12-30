"""RHP-primary reconciliation and provenance reporting.

Enforces two rules:
1. RHP-primary disagreement protection: when an evidenced RHP candidate and an evidenced
   non-RHP candidate disagree on value, the non-RHP document MUST NOT silently override the
   RHP. The RHP candidate stays primary and the field is sent to review with the conflict
   explicitly recorded.
2. RHP provenance reporting: report separately how much of the extracted information came
   from the RHP vs fallback documents vs provisional web estimates.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from saakshya.domain import DocType
from saakshya.models import Document, FieldCandidate, FieldValue
from saakshya.verify.gates_345 import GateResult


@dataclass(frozen=True)
class SourceConflict:
    field_id: str
    period: str | None
    rhp_value: str | None
    rhp_page: int | None
    other_doc_type: str
    other_value: str | None
    other_page: int | None

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class RhpProvenanceReport:
    total_values: int
    found_values: int
    rhp_count: int
    rhp_share_pct: float
    fallback_counts: dict[str, int] = field(default_factory=dict)
    provisional_estimate_count: int = 0
    missing_count: int = 0
    exception_count: int = 0
    conflicts: list[SourceConflict] = field(default_factory=list)

    def as_dict(self) -> dict:
        d = asdict(self)
        d["conflicts"] = [c.as_dict() for c in self.conflicts]
        return d


_POST_RHP_FILING_TYPES = frozenset({DocType.anchor_filing, DocType.exchange_filing})
_POST_RHP_AUTHORITATIVE_FIELDS = frozenset({
    "issue.price_band_lower",
    "issue.price_band_upper",
    "issue.bid_lot",
    "issue.employee_discount",
    "issue.max_bid_qty_qib",
    "issue.max_bid_qty_nii",
    "issue.max_bid_qty_retail",
})


def is_post_rhp_authoritative(field_id: str) -> bool:
    """Fields whose actual values are finalised after the RHP (anchor allotment & exchange bidding
    parameters); post-RHP filings take precedence over RHP statutory floors/placeholders."""
    return field_id.startswith("anchor.") or field_id in _POST_RHP_AUTHORITATIVE_FIELDS


def enforce_rhp_primary(
    groups: dict[tuple[str, str | None], list],
    doc_types: dict[int, DocType],
) -> tuple[dict[tuple[str, str | None], list], list[SourceConflict]]:
    """Prevent non-RHP documents from silently overriding an evidenced RHP value.

    If a (field_id, period) group has both an evidenced RHP candidate and an evidenced
    non-RHP official candidate whose canonical values disagree:
      - Restrict the winning pool to the RHP candidates so RHP remains primary.
      - Fail gate 5 on the RHP candidates with an explicit conflict note, forcing review.
      - Record a SourceConflict entry.
    """
    out: dict[tuple[str, str | None], list] = {}
    conflicts: list[SourceConflict] = []
    for key, items in groups.items():
        rhp_ev = [
            s for s in items
            if s.evidenced and s.provisional is None
            and doc_types.get(s.candidate.document_id) is DocType.rhp
        ]
        other_ev = [
            s for s in items
            if s.evidenced and s.provisional is None
            and doc_types.get(s.candidate.document_id) is not DocType.rhp
        ]
        if not rhp_ev or not other_ev:
            out[key] = items
            continue

        rhp_vals = {s.candidate.value for s in rhp_ev if s.candidate.value is not None}
        disagreeing = [
            s for s in other_ev
            if s.candidate.value is not None and s.candidate.value not in rhp_vals
        ]
        if not disagreeing:
            out[key] = items
            continue

        first_rhp = rhp_ev[0].candidate
        for other in disagreeing:
            oc = other.candidate
            dt = doc_types.get(oc.document_id)
            conflicts.append(
                SourceConflict(
                    field_id=key[0],
                    period=key[1],
                    rhp_value=first_rhp.value,
                    rhp_page=first_rhp.page_no,
                    other_doc_type=dt.value if dt is not None else "unknown",
                    other_value=oc.value,
                    other_page=oc.page_no,
                )
            )

        # Post-RHP anchor & bidding parameters: anchor_filing / exchange_filing holds the actual
        # post-RHP allotment/bidding figure, whereas RHP only states statutory minimums (e.g. 33.33%
        # MF floor). Prefer the post-RHP filing deterministically and record the RHP figure in audit.
        post_rhp_ev = [
            s for s in other_ev
            if doc_types.get(s.candidate.document_id) in _POST_RHP_FILING_TYPES
        ]
        if is_post_rhp_authoritative(key[0]) and post_rhp_ev:
            rhp_desc = f"rhp={first_rhp.value!r} (p.{first_rhp.page_no})"
            updated_post: list = []
            for s in items:
                if s in post_rhp_ev:
                    new_results = [r for r in s.results if r.gate != 5]
                    new_results.append(
                        GateResult(
                            5,
                            "pass",
                            f"post-RHP filing authoritative; RHP statutory/prior figure noted ({rhp_desc})",
                        )
                    )
                    new_results.sort(key=lambda r: r.gate)
                    updated_post.append(
                        type(s)(s.candidate, new_results, s.rank, True, s.provisional)
                    )
                elif s in rhp_ev:
                    new_results = [r for r in s.results if r.gate not in (3, 5)]
                    new_results.append(GateResult(3, "fail", "deferred to post-RHP authoritative filing"))
                    new_results.append(
                        GateResult(
                            5,
                            "fail",
                            "RHP statutory/prior figure superseded by post-RHP filing",
                        )
                    )
                    new_results.sort(key=lambda r: r.gate)
                    updated_post.append(
                        type(s)(s.candidate, new_results, s.rank, False, s.provisional)
                    )
                else:
                    updated_post.append(s)
            out[key] = updated_post
            continue

        other_desc = ", ".join(
            f"{(doc_types.get(s.candidate.document_id).value if doc_types.get(s.candidate.document_id) else 'other')}="
            f"{s.candidate.value!r} (p.{s.candidate.page_no})"
            for s in disagreeing[:3]
        )
        updated: list = []
        for s in items:
            if s in rhp_ev:
                new_results = [r for r in s.results if r.gate != 5]
                new_results.append(
                    GateResult(
                        5,
                        "fail",
                        f"RHP primary kept; disagrees with non-RHP source(s): {other_desc}",
                    )
                )
                new_results.sort(key=lambda r: r.gate)
                updated.append(
                    type(s)(s.candidate, new_results, s.rank, True, s.provisional)
                )
            elif s in disagreeing:
                # Keep the alternative visible for conflict resolution, but never let it
                # outrank the evidenced RHP candidate in choose().
                new_results = [r for r in s.results if r.gate != 5]
                new_results.append(
                    GateResult(
                        5,
                        "fail",
                        f"Disagrees with RHP primary ({first_rhp.value!r} on p.{first_rhp.page_no})",
                    )
                )
                new_results.sort(key=lambda r: r.gate)
                updated.append(
                    type(s)(s.candidate, new_results, s.rank, False, s.provisional)
                )
            else:
                updated.append(s)
        out[key] = updated
    return out, conflicts


def compute_rhp_provenance(
    session: Session,
    case_id: int,
    run_id: str,
    *,
    conflicts: list[SourceConflict] | None = None,
) -> RhpProvenanceReport:
    """Compute how much of a run extracted information came from the RHP vs fallback docs."""
    rows = session.execute(
        select(FieldValue, FieldCandidate.extractor, Document.doc_type)
        .outerjoin(FieldCandidate, FieldValue.candidate_id == FieldCandidate.id)
        .outerjoin(Document, FieldCandidate.document_id == Document.id)
        .where(FieldValue.case_id == case_id, FieldValue.run_id == run_id)
    ).all()

    total = len(rows)
    found = 0
    rhp_count = 0
    provisional = 0
    missing = 0
    exception = 0
    fallback: Counter[str] = Counter()

    for fv, _extractor, doc_type in rows:
        if fv.status == "missing":
            missing += 1
            continue
        if fv.status == "exception":
            exception += 1
            continue
        found += 1
        if doc_type is DocType.rhp:
            rhp_count += 1
        elif doc_type is DocType.market_snapshot:
            provisional += 1
            fallback[doc_type.value] += 1
        elif doc_type is not None:
            fallback[doc_type.value] += 1
        else:
            fallback["unknown"] += 1

    share = round((rhp_count / found) * 100.0, 1) if found else 0.0
    return RhpProvenanceReport(
        total_values=total,
        found_values=found,
        rhp_count=rhp_count,
        rhp_share_pct=share,
        fallback_counts=dict(sorted(fallback.items())),
        provisional_estimate_count=provisional,
        missing_count=missing,
        exception_count=exception,
        conflicts=list(conflicts or ()),
    )
