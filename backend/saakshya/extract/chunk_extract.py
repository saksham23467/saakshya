"""Full-RHP overlapping chunk extraction using bounded-memory worker threads.

Reads the RHP (always starting at page 1 so cover pages are included) in overlapping
windows of 4 to 10 pages (default 5 pages, 1-page overlap) using 3 to 4 threads. Supports
filtering to only missing/needed field_ids (hybrid gap-scan mode) and automatic chunk
splitting on output token truncation (down to 1-page windows) so chunks are never silently
dropped.

SQLite sessions are never shared across threads: worker threads receive plain page text and
return parsed JSON; FieldCandidate rows are built on the main thread.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Callable

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from saakshya.catalog import FieldCatalog, FieldSpec
from saakshya.domain import DocType, LifecycleStage, ParseStatus, Unit
from saakshya.extract.guards import (
    is_disqualified_candidate,
    is_pure_ofs,
    normalise_extracted_value,
)
from saakshya.extract.llm_extract import (
    SCALES,
    _expected_periods,
    _normalise_date,
    case_periods,
)
from saakshya.extract.tables import detect_unit_header
from saakshya.llm.base import LLMError, LLMProvider
from saakshya.llm.base import guard
from saakshya.models import Case, Document, FieldCandidate, Page
from saakshya.verify.gates import to_canonical

log = logging.getLogger(__name__)

MIN_CHUNK_PAGES = 4
MAX_CHUNK_PAGES = 10
DEFAULT_CHUNK_PAGES = 5
DEFAULT_OVERLAP_PAGES = 1
MIN_WORKERS = 1
MAX_WORKERS = 4
DEFAULT_WORKERS = 4

_NUMERIC = {Unit.INR_crore, Unit.INR_per_share, Unit.shares, Unit.percent, Unit.ratio, Unit.count}
_SCALE_FROM_HEADER = {
    "million": "million",
    "crore": "crore",
    "lakh": "lakh",
    "thousand": "thousand",
    "rupees": "rupees",
}


def build_rhp_chunks(
    total_pages: int,
    *,
    chunk_size: int = DEFAULT_CHUNK_PAGES,
    overlap: int = DEFAULT_OVERLAP_PAGES,
) -> list[tuple[int, int]]:
    """Build 1-indexed inclusive overlapping page windows covering pages 1..total_pages.

    Always starts at page 1 so cover pages are included. chunk_size is clamped to [4, 10]
    (unless total_pages < 4, in which case a single (1, total_pages) window is returned).
    """
    if total_pages <= 0:
        return []
    size = max(MIN_CHUNK_PAGES, min(MAX_CHUNK_PAGES, int(chunk_size)))
    ov = max(0, min(size - 1, int(overlap)))
    if total_pages <= size:
        return [(1, total_pages)]
    step = size - ov
    windows: list[tuple[int, int]] = []
    start = 1
    while start <= total_pages:
        end = min(total_pages, start + size - 1)
        windows.append((start, end))
        if end >= total_pages:
            break
        start += step
    return windows


def admissible_doc_types(
    stage: LifecycleStage | str | None,
    config_dir: Path | None = None,
) -> set[DocType]:
    """Allowed document types for stage from config/admissibility.yaml."""
    if config_dir is None:
        from saakshya.settings import get_settings

        config_dir = get_settings().config_dir
    path = config_dir / "admissibility.yaml"
    if not path.is_file():
        return set(DocType)
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    stage_map = raw.get("stage_doc_types") or {}
    key = stage.value if isinstance(stage, LifecycleStage) else str(stage or "bidding")
    names = stage_map.get(key)
    if not names:
        return set(DocType)
    out: set[DocType] = set()
    for n in names:
        try:
            out.add(DocType(n))
        except ValueError:
            continue
    return out


def admissible_documents(
    session: Session,
    case_id: int,
    *,
    as_of: datetime | None = None,
    config_dir: Path | None = None,
) -> list[Document]:
    """Parsed documents for case_id that are admissible for the lifecycle stage and
    respect the analysis as_of timestamp (documents dated after as_of are excluded)."""
    case = session.get(Case, case_id)
    if case is None:
        return []
    allowed = admissible_doc_types(case.lifecycle_stage, config_dir=config_dir)
    cutoff = as_of or case.as_of
    docs = list(
        session.scalars(
            select(Document)
            .where(
                Document.case_id == case_id,
                Document.parse_status == ParseStatus.parsed,
                Document.duplicate_of.is_(None),
            )
            .order_by(Document.hierarchy_rank, Document.id)
        )
    )
    out: list[Document] = []
    for d in docs:
        if d.doc_type not in allowed:
            continue
        doc_ts = d.retrieved_at or d.doc_date
        if cutoff is not None and doc_ts is not None:
            a = cutoff.replace(tzinfo=None) if getattr(cutoff, "tzinfo", None) else cutoff
            b = doc_ts.replace(tzinfo=None) if getattr(doc_ts, "tzinfo", None) else doc_ts
            # doc_date is a date; as_of is a datetime. Compare on calendar day when types differ.
            if type(a) is not type(b):
                a = a.date() if hasattr(a, "date") else a
                b = b.date() if hasattr(b, "date") else b
            if b > a:
                continue
        out.append(d)
    return out


def _chunk_schema(specs: list[FieldSpec], periods: list[str]) -> dict:
    period_enum = ["none"]
    for s in specs:
        for p in _expected_periods(s, periods):
            if p is not None and p not in period_enum:
                period_enum.append(p)
    item = {
        "type": "object",
        "properties": {
            "field_id": {"type": "string", "enum": [s.id for s in specs]},
            "period": {"type": "string", "enum": period_enum},
            "status": {"type": "string", "enum": ["found", "not_found"]},
            "value_as_written": {"type": "string"},
            "scale": {"type": "string", "enum": SCALES},
            "unit": {"type": "string"},
            "page": {"type": "integer"},
            "verbatim_quote": {"type": "string"},
            "row_label": {"type": "string"},
        },
        "required": [
            "field_id", "period", "status", "value_as_written",
            "scale", "page", "verbatim_quote",
        ],
    }
    return {
        "type": "object",
        "properties": {"items": {"type": "array", "items": item}},
        "required": ["items"],
    }


def _chunk_prompt(
    specs: list[FieldSpec],
    periods: list[str],
    doc_id: int,
    pages: list[tuple[int, str]],
) -> tuple[str, str]:
    system = (
        "You are an IPO prospectus extraction engine reading a Red Herring Prospectus (RHP) "
        "chunk. Extract ONLY values explicitly printed in the provided RHP pages. "
        "For every extracted value you MUST provide: field_id, period (or 'none' for "
        "point-in-time fields), value_as_written (preserving exact casing for names/codes), "
        "scale/unit (from the table header or sentence), exact page number, and a short "
        "verbatim_quote copied character-for-character from that page. "
        "Strict rules: (1) For financial.debt_equity, ONLY extract Total Debt / Total Equity "
        "(e.g. from the Capitalisation Statement); NEVER extract Capital Gearing Ratio or Net Debt "
        "ratios. (2) For objects.* proceeds fields, ONLY extract IPO Offer proceeds utilisation; "
        "NEVER extract historical PPE additions or cash-flow capex. (3) For risk.outstanding_litigation_count "
        "and risk.litigation_amount, ONLY extract an explicit grand total of all outstanding legal "
        "proceedings; NEVER extract a tax-only subtotal or single-party row. "
        "Omit fields not present in these pages. Never guess or extrapolate."
    )
    field_lines = [
        f"- {s.id} ({s.label}; unit={s.unit.value}; periods={s.periods})"
        for s in specs
    ]
    page_blocks: list[str] = []
    for pno, text in pages:
        hdr_unit = detect_unit_header(text)
        hint = f" | detected table unit: {hdr_unit[0]}" if hdr_unit else ""
        page_blocks.append(f"[DOCUMENT {doc_id} PAGE {pno}{hint}]\n{text.strip()}\n")
    prompt = (
        f"Expected financial periods: {', '.join(periods)}\n"
        "Catalog fields to extract if disclosed on these pages:\n"
        + "\n".join(field_lines)
        + "\n\nRHP PAGES:\n"
        + "\n".join(page_blocks)
    )
    return system, prompt


def _convert_value(
    spec: FieldSpec,
    raw_value: str,
    scale: str,
    page_text: str,
) -> tuple[str | None, str]:
    """Deterministically convert a raw extracted string to canonical unit while preserving
    proper casing for text fields."""
    written = (raw_value or "").strip()
    if not written:
        return None, scale
    eff_scale = scale if scale in SCALES else "none"
    if spec.unit in _NUMERIC:
        if eff_scale == "none" and spec.unit is Unit.INR_crore:
            hdr = detect_unit_header(page_text)
            if hdr is not None and hdr[0] in _SCALE_FROM_HEADER:
                eff_scale = _SCALE_FROM_HEADER[hdr[0]]
        try:
            cleaned = (
                written.replace(",", "")
                .replace("₹", "")
                .replace("Rs.", "")
                .replace("Rs", "")
                .strip()
            )
            cleaned = cleaned.rstrip("%xX").strip()
            if cleaned.startswith("(") and cleaned.endswith(")"):
                cleaned = "-" + cleaned[1:-1].strip()
            val = to_canonical(Decimal(cleaned), eff_scale, spec.unit)
            return (
                str(val.normalize()) if val == val.to_integral() else format(val, "f"),
                eff_scale,
            )
        except Exception:  # noqa: BLE001
            return None, eff_scale
    if spec.unit is Unit.date:
        return _normalise_date(written), "none"
    return normalise_extracted_value(spec.id, written), "none"


def _is_truncation_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in ("token limit", "max_tokens", "cut off", "truncated"))


def _call_chunk_with_split(
    provider: LLMProvider,
    specs: list[FieldSpec],
    all_periods: list[str],
    schema: dict,
    doc_id: int,
    page_pairs: list[tuple[int, str]],
    *,
    depth: int = 0,
    max_split_depth: int = 2,
) -> list[dict]:
    """Run one chunk; if the model hits the output token limit and more than 1 page is present,
    split the chunk in half and retry each half (down to 1-2 pages) so pages are not dropped."""
    system, prompt = _chunk_prompt(specs, all_periods, doc_id, page_pairs)
    try:
        resp = provider.generate_json(system, prompt, schema, sensitive=False)
        items = resp.get("items") if isinstance(resp, dict) else []
        return items if isinstance(items, list) else []
    except LLMError as exc:
        if _is_truncation_error(exc) and len(page_pairs) >= 2 and depth < max_split_depth:
            mid = len(page_pairs) // 2
            left = page_pairs[:mid]
            right = page_pairs[mid:]
            log.info(
                "rhp chunk p.%d-%d hit output token limit; splitting into p.%d-%d and p.%d-%d",
                page_pairs[0][0], page_pairs[-1][0],
                left[0][0], left[-1][0], right[0][0], right[-1][0],
            )
            out: list[dict] = []
            for sub in (left, right):
                try:
                    out.extend(
                        _call_chunk_with_split(
                            provider, specs, all_periods, schema, doc_id, sub,
                            depth=depth + 1, max_split_depth=max_split_depth,
                        )
                    )
                except LLMError as sub_exc:
                    log.warning(
                        "rhp split sub-chunk p.%d-%d failed (%s)",
                        sub[0][0], sub[-1][0], sub_exc,
                    )
            return out
        raise


def extract_rhp_chunks(
    session: Session,
    case_id: int,
    provider: LLMProvider,
    catalog: FieldCatalog,
    *,
    run_id: str,
    chunk_size: int = DEFAULT_CHUNK_PAGES,
    overlap: int = DEFAULT_OVERLAP_PAGES,
    max_workers: int = DEFAULT_WORKERS,
    field_ids: set[str] | None = None,
    pure_ofs: bool = False,
    periods: list[str] | None = None,
    as_of: datetime | None = None,
    config_dir: Path | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> list[FieldCandidate]:
    """Read the admissible RHP in overlapping chunks of 4-10 pages across 1-4 threads.

    When field_ids is supplied, only those missing/needed fields are requested from the LLM
    (hybrid gap-scan mode). Chunks that hit the output token limit are automatically split in
    half and retried.

    Returns FieldCandidate rows (not yet flushed; caller persists on the main thread).
    """
    case = session.get(Case, case_id)
    if case is None:
        raise ValueError(f"no case {case_id}")
    docs = [
        d for d in admissible_documents(session, case_id, as_of=as_of, config_dir=config_dir)
        if d.doc_type is DocType.rhp
    ]
    if not docs:
        return []
    for d in docs:
        guard(provider, d)

    specs = [
        s for s in catalog.for_profile(case.issue_profile)
        if not s.rule_only
        and DocType.rhp in s.doc_types
        and (field_ids is None or s.id in field_ids)
    ]
    if not specs:
        return []
    spec_map = {s.id: s for s in specs}
    all_periods = list(periods) if periods is not None else case_periods(session, case_id)
    schema = _chunk_schema(specs, all_periods)
    workers = max(MIN_WORKERS, min(MAX_WORKERS, int(max_workers)))
    extractor = f"llm:{provider.name}:{provider.model}:rhp_chunk"

    if not pure_ofs:
        it_val = session.scalar(
            select(FieldCandidate.value).where(
                FieldCandidate.case_id == case_id,
                FieldCandidate.run_id == run_id,
                FieldCandidate.field_id == "issue.issue_type",
                FieldCandidate.status == "found",
            )
        )
        pure_ofs = is_pure_ofs(it_val)

    jobs: list[tuple[int, int, int]] = []
    for d in docs:
        max_page = (
            session.scalar(
                select(Page.page_no).where(Page.document_id == d.id).order_by(Page.page_no.desc())
            )
            or 0
        )
        for start, end in build_rhp_chunks(max_page, chunk_size=chunk_size, overlap=overlap):
            jobs.append((d.id, start, end))

    if not jobs:
        return []

    total = len(jobs)
    done = 0
    candidates: list[FieldCandidate] = []

    def _run_chunk(
        doc_id: int,
        start: int,
        end: int,
        page_pairs: list[tuple[int, str]],
    ) -> tuple[int, int, int, dict[int, str], list[dict]]:
        items = _call_chunk_with_split(
            provider, specs, all_periods, schema, doc_id, page_pairs,
        )
        return doc_id, start, end, dict(page_pairs), items

    batch_size = max(workers * 2, 4)
    for b_start in range(0, total, batch_size):
        batch = jobs[b_start : b_start + batch_size]
        payloads: list[tuple[int, int, int, list[tuple[int, str]]]] = []
        for doc_id, start, end in batch:
            rows = list(
                session.scalars(
                    select(Page)
                    .where(Page.document_id == doc_id, Page.page_no >= start, Page.page_no <= end)
                    .order_by(Page.page_no)
                )
            )
            page_pairs = [(p.page_no, p.text or "") for p in rows if (p.text or "").strip()]
            if page_pairs:
                payloads.append((doc_id, start, end, page_pairs))

        if not payloads:
            done += len(batch)
            if progress is not None:
                progress(done, total)
            continue

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(_run_chunk, doc_id, start, end, page_pairs)
                for doc_id, start, end, page_pairs in payloads
            ]
            for fut in as_completed(futures):
                done += 1
                if progress is not None:
                    progress(done, total)
                try:
                    doc_id, start, end, page_map, items = fut.result()
                except LLMError as exc:
                    log.warning("rhp chunk failed (%s)", exc)
                    continue
                for it in items:
                    if not isinstance(it, dict) or it.get("status") != "found":
                        continue
                    fid = it.get("field_id")
                    spec = spec_map.get(fid)
                    if spec is None:
                        continue
                    pno = it.get("page")
                    quote = (it.get("verbatim_quote") or "").strip()
                    row_label = (it.get("row_label") or "").strip() or None
                    if not isinstance(pno, int) or pno < start or pno > end or not quote:
                        continue
                    if is_disqualified_candidate(
                        spec.id, quote, row_label, extractor=extractor, pure_ofs=pure_ofs,
                    ):
                        continue
                    period = it.get("period")
                    period_val = None if (not period or period == "none") else str(period)
                    if spec.periods == "point_in_time":
                        period_val = None
                    raw_val = str(it.get("value_as_written") or "").strip()
                    scale = str(it.get("scale") or "none").strip().lower()
                    canon, eff_scale = _convert_value(spec, raw_val, scale, page_map.get(pno, ""))
                    if canon is None:
                        continue
                    candidates.append(
                        FieldCandidate(
                            case_id=case_id,
                            field_id=spec.id,
                            period=period_val,
                            extractor=extractor,
                            run_id=run_id,
                            document_id=doc_id,
                            page_no=pno,
                            quote=quote[:1000],
                            row_label=row_label[:200] if row_label else None,
                            value=canon,
                            unit=spec.unit,
                            scale=eff_scale,
                            status="found",
                        )
                    )
    return candidates
