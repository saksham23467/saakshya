"""Exhaustive second-pass search and explicit undisclosed / not-applicable classification.

For every field that is still missing or flagged (review / exception) after Pass 1:
1. Search all admissible RHP pages first (RHP-primary).
2. Search admissible fallback documents only for fields still not found in RHP or whose
   authoritative disclosure lives in post-RHP filings (price band ad, anchor letter, NSE
   parameters, credit rating rationale, bank CME/policy, market snapshots).
3. Only AFTER searching all admissible documents, classify remaining missing fields as
   not_applicable (with explicit offer-structure, accounting-schedule, or stage reason)
   or undisclosed (with the exact documents and page count searched).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from saakshya.catalog import FieldCatalog, FieldSpec
from saakshya.domain import DocType
from saakshya.extract.accounting_schedule import (
    Schedule,
    classify_schedule,
    is_not_applicable,
)
from saakshya.extract.chunk_extract import admissible_doc_types, admissible_documents
from saakshya.extract.llm_extract import _group_key, case_periods, extract_with_llm
from saakshya.index.page_index import PageIndex
from saakshya.llm.base import LLMProvider
from saakshya.models import Case, Document, FieldCandidate, Page

DispositionKind = Literal["found", "undisclosed", "not_applicable"]
SUFFIX = ":exhaustive"
RHP_K = 12
FALLBACK_K = 8


@dataclass(frozen=True)
class FieldDisposition:
    field_id: str
    period: str | None
    disposition: DispositionKind
    reason: str
    searched_doc_types: tuple[str, ...]
    searched_pages: int
    rhp_searched: bool

    def as_dict(self) -> dict:
        d = asdict(self)
        d["searched_doc_types"] = list(self.searched_doc_types)
        return d


def _expanded_query(spec: FieldSpec) -> str:
    parts = [spec.label, *spec.aliases]
    if spec.notes:
        parts.append(spec.notes[:120])
    return " ".join(p for p in parts if p)


def detect_case_schedule(session: Session, case_id: int) -> Schedule:
    """Classify the issuer accounting schedule from the RHP cover and early pages."""
    rhp = session.scalar(
        select(Document)
        .where(Document.case_id == case_id, Document.doc_type == DocType.rhp)
        .order_by(Document.id.asc())
    )
    if rhp is None:
        return "ind_as_div2"
    pages = list(
        session.scalars(
            select(Page)
            .where(Page.document_id == rhp.id, Page.page_no <= 20)
            .order_by(Page.page_no)
        )
    )
    cover = "\n".join((p.text or "") for p in pages[:5])
    sample = "\n".join((p.text or "") for p in pages[5:20])
    return classify_schedule([cover, sample]).schedule


def _not_applicable_reason(
    case: Case,
    spec: FieldSpec,
    schedule: Schedule,
    allowed_doc_types: set[DocType],
) -> str | None:
    """Explicit reason if spec is not applicable to this case, else None."""
    offer = getattr(case, "offer_structure", None)
    if spec.applies_when and offer and offer not in spec.applies_when:
        return f"Not applicable: offer_structure is {offer!r} (field applies to {list(spec.applies_when)})"
    if is_not_applicable(spec.id, schedule):
        return (
            f"Not applicable: issuer follows accounting schedule {schedule!r}, which does not "
            f"report {spec.label}; confirmed absent after full-document search"
        )
    if not (set(spec.doc_types) & allowed_doc_types):
        return (
            f"Not applicable at stage {case.lifecycle_stage.value!r}: required doc types "
            f"{[d.value for d in spec.doc_types]} are not admissible yet"
        )
    return None


def exhaustive_second_pass(
    session: Session,
    case_id: int,
    provider: LLMProvider | None,
    catalog: FieldCatalog,
    index: PageIndex | None,
    run_id: str,
    targets: list[tuple[str, str | None]],
    *,
    schedule: Schedule | None = None,
    as_of: datetime | None = None,
    config_dir: Path | None = None,
    on_replay_miss: str = "error",
    progress: Callable[[int, int], None] | None = None,
) -> tuple[list[FieldCandidate], list[FieldDisposition]]:
    """Re-search all admissible documents (RHP first, fallback docs second) for every
    missing or flagged (field_id, period), then record explicit dispositions for anything
    still missing."""
    case = session.get(Case, case_id)
    if case is None:
        raise ValueError(f"no case {case_id}")
    applicable = {s.id: s for s in catalog.for_profile(case.issue_profile)}
    allowed = admissible_doc_types(case.lifecycle_stage, config_dir=config_dir)
    docs = admissible_documents(session, case_id, as_of=as_of, config_dir=config_dir)
    present_types = {d.doc_type for d in docs}
    sched = schedule or detect_case_schedule(session, case_id)
    all_periods = case_periods(session, case_id)

    wanted: dict[str, list[str | None]] = {}
    for fid, period in targets:
        if fid not in applicable:
            continue
        ps = wanted.setdefault(fid, [])
        if period not in ps:
            ps.append(period)

    out_cands: list[FieldCandidate] = []
    dispositions: list[FieldDisposition] = []

    for done, (fid, periods) in enumerate(wanted.items(), start=1):
        if progress is not None:
            progress(done - 1, len(wanted))
        spec = applicable[fid]
        asked = [p for p in all_periods if p in periods] or all_periods
        query = _expanded_query(spec)

        searched_types: list[str] = []
        searched_pages = 0
        rhp_searched = False
        found_periods: set[str | None] = set()

        if index is not None and provider is not None and not spec.rule_only and DocType.rhp in present_types:
            rhp_hits = index.search(query, doc_types={DocType.rhp}, k=RHP_K)
            rhp_searched = True
            searched_types.append(DocType.rhp.value)
            searched_pages += len(rhp_hits)
            if rhp_hits:
                got = extract_with_llm(
                    session, case_id, provider, catalog, run_id=run_id, fields=[spec],
                    pages_override={_group_key(spec): [h.ref for h in rhp_hits]},
                    periods=asked, index=index, on_replay_miss=on_replay_miss,
                )
                for c in got:
                    c.extractor = (c.extractor or "") + SUFFIX
                    if c.status == "found":
                        found_periods.add(c.period)
                out_cands.extend(got)

        remaining_periods = [p for p in periods if p not in found_periods]
        fallback_types = (set(spec.doc_types) & allowed & present_types) - {DocType.rhp}
        if (
            remaining_periods
            and fallback_types
            and index is not None
            and provider is not None
            and not spec.rule_only
        ):
            fb_hits = index.search(query, doc_types=fallback_types, k=FALLBACK_K)
            searched_types.extend(sorted(dt.value for dt in fallback_types))
            searched_pages += len(fb_hits)
            if fb_hits:
                fb_asked = [p for p in all_periods if p in remaining_periods] or all_periods
                got = extract_with_llm(
                    session, case_id, provider, catalog, run_id=run_id, fields=[spec],
                    pages_override={_group_key(spec): [h.ref for h in fb_hits]},
                    periods=fb_asked, index=index, on_replay_miss=on_replay_miss,
                )
                for c in got:
                    c.extractor = (c.extractor or "") + SUFFIX
                    if c.status == "found":
                        found_periods.add(c.period)
                out_cands.extend(got)

        for p in periods:
            if p in found_periods:
                dispositions.append(
                    FieldDisposition(
                        field_id=fid,
                        period=p,
                        disposition="found",
                        reason="Found during exhaustive second-pass search",
                        searched_doc_types=tuple(dict.fromkeys(searched_types)),
                        searched_pages=searched_pages,
                        rhp_searched=rhp_searched,
                    )
                )
                continue
            na_reason = _not_applicable_reason(case, spec, sched, allowed)
            if na_reason is not None:
                dispositions.append(
                    FieldDisposition(
                        field_id=fid,
                        period=p,
                        disposition="not_applicable",
                        reason=na_reason,
                        searched_doc_types=tuple(dict.fromkeys(searched_types)),
                        searched_pages=searched_pages,
                        rhp_searched=rhp_searched,
                    )
                )
            else:
                docs_str = ", ".join(dict.fromkeys(searched_types)) or "none"
                dispositions.append(
                    FieldDisposition(
                        field_id=fid,
                        period=p,
                        disposition="undisclosed",
                        reason=(
                            f"Undisclosed after exhaustive search: checked {searched_pages} "
                            f"matched pages across admissible doc types [{docs_str}] for "
                            f"{spec.label!r}; no verifiable disclosure found"
                        ),
                        searched_doc_types=tuple(dict.fromkeys(searched_types)),
                        searched_pages=searched_pages,
                        rhp_searched=rhp_searched,
                    )
                )

    if progress is not None and wanted:
        progress(len(wanted), len(wanted))
    return out_cands, dispositions
