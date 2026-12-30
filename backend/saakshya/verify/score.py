"""Gate-count confidence: run the five gates on every candidate, choose the best candidate per
(field, period), and write one `FieldValue` per catalog field and period.

Confidence is the number of gates passed (n/a counts as passed): 5 usable, 4 review, 3 or
fewer exception. A field with no candidate passing gates 1 AND 2 is `missing`; nothing is ever
inferred. Gates 4 and 5 only look at *eligible* candidates (gates 1-3 passed), so a wrong read
(say an LLM value from the wrong column) cannot vote against, or vouch for, another value.

Gate 2 on a scanned page is the dual reading of spec §0 A4: the value must be in the quote
(as on any page), engine A's text of the quote's region must hold it (the quote comes from
engine A, so a quote that "corrects" A's reading cannot pass), and engine B's text of the same
region must hold it too, with gate-2 exactness. `ocr_b_confidence is None` means engine B gave
no reading: that part is n/a, not a disagreement.

The region: the page's lines are scored by how many of the quote's words (alphabetic, three
letters or more; numbers are left out so they cannot steer the choice) they contain, and the
shortest run of consecutive lines with the best coverage is used (every tied run, if several).
If no line shares a word with the quote, the region is empty and the engine is taken to
disagree. With several tied runs, every run must hold the value. A quote with no such words
at all falls back to the whole pages: engine B must read the value exactly as many times as
engine A does.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from functools import lru_cache

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from saakshya.catalog import FieldCatalog, FieldSpec
from saakshya.domain import Unit
from saakshya.extract.llm_extract import _expected_periods, case_periods
from saakshya.models import Case, Document, FieldCandidate, FieldValue, Page, SectionSpan
from saakshya.verify.gates import (
    list_value_in_quote,
    normalise_text,
    parse_numbers,
    quote_on_page,
    to_canonical,
    value_in_quote,
)
from saakshya.verify.gates_345 import GateResult, Validator, gate3, gate4, gate5, load_validators
from saakshya.verify.provisional import provisional_kind
from saakshya.extract.guards import (
    is_disqualified_candidate,
    is_pure_ofs,
    normalise_extracted_value,
)
from saakshya.verify.reconcile import enforce_rhp_primary

_NUMERIC = {Unit.INR_crore, Unit.INR_per_share, Unit.shares, Unit.percent, Unit.ratio, Unit.count}
Status = str  # "usable" | "review" | "exception" | "missing"


@lru_cache(maxsize=1)
def _default_validators() -> tuple[Validator, ...]:
    from saakshya.settings import get_settings

    return tuple(load_validators(get_settings().config_dir / "validators.yaml"))


# --- gates 1-2 ---------------------------------------------------------------------------


def gate1(candidate: FieldCandidate, page: Page | None) -> GateResult:
    """The quote is on the cited page (`saakshya.verify.gates.quote_on_page`)."""
    if page is None:
        return GateResult(1, "fail", "cited page not found")
    if not candidate.quote or not candidate.quote.strip():
        return GateResult(1, "fail", "no quote")
    if quote_on_page(candidate.quote, page.text or "", ocr=page.is_scanned):
        return GateResult(1, "pass", f"quote on p.{page.page_no}")
    return GateResult(1, "fail", f"quote not on p.{page.page_no}")


_WORD = re.compile(r"[^\W\d_]{3,}")


def _regions(text: str, quote: str) -> list[str] | None:
    """The runs of lines of `text` that best cover the quote's words (see the module
    docstring): every tied shortest run. [] when no line shares a word with the quote; None
    when the quote has no words to locate it by (the caller then compares whole pages)."""
    qwords = set(_WORD.findall(normalise_text(quote)))
    if not qwords:
        return None
    lines = text.splitlines()
    sets = [set(_WORD.findall(normalise_text(ln))) & qwords for ln in lines]
    cover: list[tuple[int, int, int]] = []  # (coverage, -length, start)
    for i in range(len(lines)):
        seen: set[str] = set()
        for j in range(i, len(lines)):
            seen |= sets[j]
            cover.append((len(seen), i - j, i))
    best = max((c for c, _, _ in cover), default=0)
    if best == 0:
        return []
    shortest = max(neg for c, neg, _ in cover if c == best)
    runs = [(i, i - shortest) for c, neg, i in cover if c == best and neg == shortest]
    return ["\n".join(lines[i : j + 1]) for i, j in runs]


def _count(value: str, unit, scale: str, text: str) -> int:
    """How many times the value is read in `text` (numbers: exact canonical matches)."""
    if unit in _NUMERIC:
        target = Decimal(value)
        return sum(to_canonical(n, scale, unit) == target for n in parse_numbers(text))  # type: ignore[arg-type]
    return int(value_in_quote(value, unit, text, scale))  # type: ignore[arg-type]


def _engine_reads(candidate, spec, text: str, scale: str) -> bool | None:
    """True if every best-matching region of this engine's text holds the value (all tied
    runs must, else the region is ambiguous); None when the quote has no words (whole-page
    comparison is the caller's job)."""
    regs = _regions(text, candidate.quote)
    if regs is None:
        return None
    return bool(regs) and all(
        value_in_quote(candidate.value, spec.unit, r, scale)  # type: ignore[arg-type]
        for r in regs
    )


def _derived_borrowings_quote(candidate, page, spec) -> str | None:
    """A derived borrowings total keeps the literal-quote rule for each printed component.
    The sum itself need not be printed. Both component numbers must be in the quote, and
    their Decimal sum, scaled, must equal the candidate. Direct extracts still need the
    value's own digits in the quote."""
    if (candidate.extractor or "") != "rule:borrowings_v2" or page is None or candidate.value is None:
        return None
    from saakshya.extract.borrowings import classify_label, columns_from_words, parse_amount
    from saakshya.extract.tables import group_lines
    from saakshya.parse.types import WordBox

    words = [WordBox(**w) for w in json.loads(page.words_json or "[]")]
    columns = columns_from_words(words)
    found: dict[str, str] = {}
    for ln in group_lines(words):
        label = " ".join(
            w.text for w in ln.words
            if parse_amount(w.text) is None and w.text.strip() not in {"-", "–", "—"}
        )
        kind = classify_label(label)
        if kind not in {"current", "noncurrent"}:
            continue
        for w in ln.words:
            n = parse_amount(w.text)
            if n is None and w.text.strip() not in {"-", "–", "—"}:
                continue
            mid = (w.x0 + w.x1) / 2
            hits = [p for p, x0, x1 in columns if x0 <= mid <= x1]
            if hits == [candidate.period]:
                found[kind] = w.text
    if "current" not in found or "noncurrent" not in found:
        return None
    quote = candidate.quote or ""
    if found["current"] not in quote or found["noncurrent"] not in quote:
        return None
    scale = candidate.scale or "none"
    total = (parse_amount(found["current"]) or Decimal(0)) + (parse_amount(found["noncurrent"]) or Decimal(0))
    if to_canonical(total, scale, spec.unit) != Decimal(candidate.value):  # type: ignore[arg-type]
        return None
    return (
        f"derived {found['noncurrent']} + {found['current']} = {total}; "
        f"both component numbers are in the quote"
    )


_PEER_LIST_EXTRACTORS = ("rule:peers_rhp", "rule:market_web")


def _nbfc_component_sum_quote(candidate: FieldCandidate, page: Page | None, spec: FieldSpec) -> str | None:
    """An NBFC total borrowings summed from its printed components (Debt securities +
    Borrowings (other than debt securities) + Subordinated liabilities [+ Deposits]). The sum
    need not be printed: every component amount of the candidate period, re-read from the
    page's word boxes, must be in the quote and their scaled Decimal sum must equal the value."""
    if (candidate.extractor or "") != "rule:nbfc_borrowings" or page is None or candidate.value is None:
        return None
    if spec.id != "financial.total_borrowings" or candidate.period is None:
        return None
    from saakshya.extract.nbfc_borrowings import sum_page

    got = sum_page(page).get(candidate.period)
    if got is None:
        return None
    total, raws, _quote = got
    quote = candidate.quote or ""
    if not raws or any(r not in quote for r in raws):
        return None
    scale = candidate.scale or "none"
    if to_canonical(total, scale, spec.unit) != Decimal(candidate.value):  # type: ignore[arg-type]
        return None
    return f"derived NBFC sum {' + '.join(raws)} = {total}; every component number is in the quote"


def _peer_list_quote(candidate: FieldCandidate, spec: FieldSpec) -> str | None:
    """The peer-comparison fields hold a list (names, table rows) that a rule extractor builds
    from one contiguous quote of the peer table; gate 2 then needs every name and cell of the
    list to be in the quote in order. Nothing else is read this way: another extractor, or any
    other field, still needs the whole value inside the quote."""
    from saakshya.extract.peers import PEER_FIELDS

    if spec.id not in PEER_FIELDS or (candidate.extractor or "") not in _PEER_LIST_EXTRACTORS:
        return None
    if candidate.value and candidate.quote and list_value_in_quote(candidate.value, candidate.quote):
        return "every name and cell of the list is in the quote, in order"
    return None


def gate2(candidate: FieldCandidate, page: Page | None, spec: FieldSpec) -> GateResult:
    """Every digit of the value is in the quote, exactly; on scanned pages both OCR engines
    must read it in the quote's region (or, if the quote has no words to locate it, both
    whole pages must hold the value equally often)."""
    if candidate.value is None or not candidate.quote:
        return GateResult(2, "fail", "no value or no quote")
    scale = candidate.scale or "none"
    try:
        if not value_in_quote(candidate.value, spec.unit, candidate.quote, scale):  # type: ignore[arg-type]
            derived = (
                _derived_borrowings_quote(candidate, page, spec)
                or _nbfc_component_sum_quote(candidate, page, spec)
                or _peer_list_quote(candidate, spec)
            )
            if derived is None:
                return GateResult(2, "fail", f"{candidate.value} not in the quote at scale {scale}")
            return GateResult(2, "pass", derived)

        if page is None or not page.is_scanned:
            return GateResult(2, "pass", "value in quote")
        a = _engine_reads(candidate, spec, page.text or "", scale)
        no_b = page.ocr_b_confidence is None
        if a is None:  # whole-page fallback
            n_a = _count(candidate.value, spec.unit, scale, page.text or "")
            if n_a == 0:
                return GateResult(2, "fail", "OCR engine A does not read the value on the page")
            if no_b:
                return GateResult(2, "pass", "value in quote; engine B gave no reading (n/a)")
            n_b = _count(candidate.value, spec.unit, scale, page.ocr_b_text or "")
            if n_b != n_a:
                return GateResult(2, "fail", f"OCR engines disagree: A reads the value {n_a} "
                                             f"time(s) on the page, B {n_b}")  # fmt: skip
            return GateResult(2, "pass", "value in quote; both OCR engines read it equally often")
        if not a:
            return GateResult(
                2, "fail", "OCR engine A does not read the value in the quote's region"
            )
        if no_b:
            return GateResult(2, "pass", "value in quote; engine B gave no reading (n/a)")
        if not _engine_reads(candidate, spec, page.ocr_b_text or "", scale):
            return GateResult(2, "fail", "OCR engines disagree: engine B does not read the value")
    except (InvalidOperation, ValueError) as exc:
        return GateResult(2, "fail", f"value not comparable: {exc}"[:200])
    return GateResult(2, "pass", "value in quote; both OCR engines read it")


# --- scoring -----------------------------------------------------------------------------


def _gates_123(candidate, page, spec) -> list[GateResult]:
    return [gate1(candidate, page), gate2(candidate, page, spec), gate3(candidate, page, spec)]


def evaluate(
    candidate: FieldCandidate,
    page: Page | None,
    spec: FieldSpec,
    peers: list[FieldCandidate],
    others: list[FieldCandidate],
    validators: list[Validator] | tuple[Validator, ...] | None = None,
) -> list[GateResult]:
    """All five gates, in order. `peers` (gate 4) and `others` (gate 5) must already be the
    eligible candidates, i.e. those passing gates 1-3; the candidate itself is skipped."""
    vals = list(validators if validators is not None else _default_validators())
    return [
        *_gates_123(candidate, page, spec),
        gate4(candidate, peers, vals),
        gate5(candidate, others),
    ]


def gates_passed(results: list[GateResult]) -> int:
    return sum(r.passed for r in results)


def classify(results: list[GateResult]) -> Status:
    n = gates_passed(results)
    return "usable" if n >= 5 else "review" if n == 4 else "exception"


@dataclass
class Scored:
    candidate: FieldCandidate
    results: list[GateResult]
    rank: int | None = None  # the document's source rank: lower is more authoritative
    # The cited page lies in one of the field's catalog target sections (the primary statements,
    # not a summary or a narrative chapter that repeats the figure).
    in_target: bool = False
    # "tentative" | "estimate" | "web" for a provisional web value (see verify.provisional)
    provisional: str | None = None

    @property
    def passed(self) -> int:
        return gates_passed(self.results)

    @property
    def evidenced(self) -> bool:
        """Gates 1 and 2 passed: the quote is on the page and holds the value."""
        by = {r.gate: r.result for r in self.results}
        return by.get(1) == "pass" and by.get(2) == "pass"


def _cap(status: Status, best: Scored) -> Status:
    """A provisional web value is at best `review`, never `usable`."""
    return "review" if status == "usable" and best.provisional else status


def choose(items: list[Scored]) -> Scored | None:
    """The best candidate among those passing gates 1 and 2: most gates passed, then one cited
    from the field's own target section (the primary statements) over a summary or narrative
    page, then a rule extractor over the LLM, then the more authoritative source (lower rank;
    unranked last),
    then the lower page number and candidate id (deterministic). None if none qualifies."""
    ok = [s for s in items if s.evidenced]
    if not ok:
        return None
    big = 10**9

    def key(s: Scored):
        c = s.candidate
        return (
            -s.passed,
            0 if s.in_target else 1,
            0 if (c.extractor or "").startswith("rule:") else 1,
            s.rank if s.rank is not None else big,
            c.page_no if c.page_no is not None else big,
            c.id if c.id is not None else big,
        )

    return min(ok, key=key)


# --- field values ------------------------------------------------------------------------


def _period_recency(period: str | None) -> tuple[int, int]:
    """Sort key that orders "Q1FY2027" after "FY2026" (a later fiscal year is newer; within one
    fiscal year a quarter stub is older than the full year)."""
    m = re.fullmatch(r"(?:Q(\d))?FY(\d{4})", period or "")
    if not m:
        return (0, 0)
    return (int(m[2]), int(m[1]) if m[1] else 4)


_MONTHS = ("january february march april may june july august september october november "
           "december").split()  # fmt: skip
_AS_ON = re.compile(
    r"\bas\s+(?:on|at|of)\s+(?:(?P<mon>[a-z]+)\.?\s+(?P<d1>\d{1,2})(?:st|nd|rd|th)?,?\s+(?P<y1>\d{4})"
    r"|(?P<d2>\d{1,2})(?:st|nd|rd|th)?\s+(?P<mon2>[a-z]+)\.?,?\s+(?P<y2>\d{4})"
    r"|(?P<d3>\d{1,2})[./-](?P<m3>\d{1,2})[./-](?P<y3>\d{4}))",
    re.IGNORECASE,
)


def _period_end(period: str | None) -> date | None:
    """Last day of "FY2026" (2026-03-31) or "Q1FY2027" (2026-06-30); None if not a period."""
    m = re.fullmatch(r"(?:Q([1-4]))?FY(\d{4})", period or "")
    if not m:
        return None
    fy, q = int(m[2]), int(m[1] or 4)
    return {1: date(fy - 1, 6, 30), 2: date(fy - 1, 9, 30), 3: date(fy - 1, 12, 31),
            4: date(fy, 3, 31)}[q]  # fmt: skip


def _as_on_dates(quote: str) -> list[date]:
    out: list[date] = []
    for m in _AS_ON.finditer(quote):
        try:
            if m["y1"]:
                mon, d, y = m["mon"], int(m["d1"]), int(m["y1"])
            elif m["y2"]:
                mon, d, y = m["mon2"], int(m["d2"]), int(m["y2"])
            else:
                out.append(date(int(m["y3"]), int(m["m3"]), int(m["d3"])))
                continue
            names = [i for i, n in enumerate(_MONTHS, 1) if n.startswith(mon.lower()) and len(mon) >= 3]
            if len(names) == 1:
                out.append(date(y, names[0], d))
        except ValueError:
            continue
    return out


def drop_misdated_claims(cands: list[FieldCandidate]) -> list[FieldCandidate]:
    """A model answer whose own quote says "as on June 30, 2026" cannot be the figure for the
    year ended March 31, 2026: when an LLM candidate's quote names balance dates and none is the
    end of the period it was given to, the claim is dropped."""
    keep = []
    for c in cands:
        end = _period_end(c.period)
        dates = _as_on_dates(c.quote or "") if (c.extractor or "").startswith("llm:") else []
        keep.append(not (end is not None and dates and end not in dates))
    return [c for c, k in zip(cands, keep) if k]


def drop_disqualified_claims(cands: list[FieldCandidate]) -> list[FieldCandidate]:
    """Drop LLM/chunk candidates that violate strict field definitions (e.g. capital gearing
    ratio misextracted as debt-to-equity, historical PPE capex misextracted as IPO objects,
    bare tax-only litigation subtotals, pure-OFS fresh issue claims, or out-of-range percents)."""
    pure_ofs = (
        any(c.field_id == "issue.issue_type" and is_pure_ofs(c.value) for c in cands)
        and not any(
            c.field_id == "issue.issue_type" and "fresh" in (c.value or "").lower()
            for c in cands
        )
    )
    return [
        c for c in cands
        if is_disqualified_candidate(
            c.field_id,
            c.quote,
            c.row_label,
            extractor=c.extractor,
            pure_ofs=pure_ofs,
            value=c.value,
        ) is None
    ]


def drop_repeated_claims(cands: list[FieldCandidate], specs: dict) -> list[FieldCandidate]:
    """A number printed once in a table row belongs to one period. When model answers give the
    same non-zero amount from the same quote to more periods than the quote prints that number,
    only the newest periods keep it; the older periods' claims are dropped (their value stays
    missing rather than copying another column's figure). Rule extractors read table columns
    geometrically and are never dropped."""
    groups: dict[tuple, list[FieldCandidate]] = {}
    for c in cands:
        spec = specs.get(c.field_id)
        if (
            spec is None or c.period is None or not c.value or not c.quote or not c.scale
            or spec.unit is not Unit.INR_crore or not (c.extractor or "").startswith("llm:")
        ):
            continue
        groups.setdefault((c.field_id, c.document_id, c.page_no, c.quote, c.value), []).append(c)
    drop: set[int] = set()
    for (_, _, _, quote, value), members in groups.items():
        try:
            v = Decimal(value)
            printed = sum(
                1 for n in parse_numbers(quote)
                if to_canonical(n, members[0].scale, members[0].unit) == v
            )
        except Exception:  # noqa: BLE001 - unparseable quote or value: leave the claims alone
            continue
        if v == 0 or len({m.period for m in members}) <= max(printed, 1):
            continue
        keep = sorted({m.period for m in members}, key=_period_recency, reverse=True)[: max(printed, 1)]
        drop.update(id(m) for m in members if m.period not in keep)
    return [c for c in cands if id(c) not in drop]


def score_candidates(
    session: Session,
    case_id: int,
    run_id: str,
    catalog: FieldCatalog,
    *,
    document_ids: set[int] | None = None,
    validators: list[Validator] | tuple[Validator, ...] | None = None,
) -> dict[tuple[str, str | None], list[Scored]]:
    """Run the five gates on the run's found candidates, grouped by (field, period). With
    `document_ids`, candidates from other documents are dropped before gates 4-5, so they
    can neither vote against nor vouch for a value."""
    case = session.get(Case, case_id)
    if case is None:
        raise ValueError(f"no case {case_id}")
    vals = list(validators if validators is not None else _default_validators())
    specs = {s.id: s for s in catalog.for_profile(case.issue_profile)}
    cands = [
        c for c in session.scalars(
            select(FieldCandidate).where(
                FieldCandidate.case_id == case_id,
                FieldCandidate.run_id == run_id,
                FieldCandidate.status == "found",
            ).order_by(FieldCandidate.id)
        )
        if c.field_id in specs and (document_ids is None or c.document_id in document_ids)
    ]  # fmt: skip
    cands = drop_disqualified_claims(drop_repeated_claims(drop_misdated_claims(cands), specs))
    pages = _pages(session, cands)
    spans: dict[int, list[tuple[str, int, int]]] = {}
    for sp in session.scalars(
        select(SectionSpan).where(
            SectionSpan.document_id.in_({c.document_id for c in cands if c.document_id})
        )
    ):
        spans.setdefault(sp.document_id, []).append((sp.section_key, sp.start_page, sp.end_page))

    def in_target(c: FieldCandidate) -> bool:
        keys = set(specs[c.field_id].target_sections)
        return c.page_no is not None and any(
            k in keys and a <= c.page_no <= b for k, a, b in spans.get(c.document_id, [])
        )

    case_docs = list(session.scalars(select(Document).where(Document.case_id == case_id)))
    ranks = {d.id: d.hierarchy_rank for d in case_docs}
    doc_types = {d.id: d.doc_type for d in case_docs}
    prov = {c.id: provisional_kind(c.field_id, doc_types.get(c.document_id), c.quote) for c in cands}
    pre = {
        c.id: _gates_123(c, pages.get((c.document_id, c.page_no)), specs[c.field_id]) for c in cands
    }
    eligible = [c for c in cands if all(r.passed for r in pre[c.id])]
    # A provisional web value neither votes against nor vouches for an official one in gates 4-5.
    official = [c for c in eligible if prov[c.id] is None]
    groups: dict[tuple[str, str | None], list[Scored]] = {}
    for c in cands:
        pool = eligible if prov[c.id] else official
        results = [*pre[c.id], gate4(c, pool, vals), gate5(c, pool)]
        groups.setdefault((c.field_id, c.period), []).append(
            Scored(c, results, ranks.get(c.document_id), in_target(c), prov[c.id])
        )
    # Strict fallback: where an official candidate is evidenced, the web ones are set aside.
    for key, group in groups.items():
        if any(s.provisional is None and s.evidenced for s in group):
            groups[key] = [s for s in group if s.provisional is None]
    # RHP-primary disagreement protection: non-RHP docs must never silently override an evidenced RHP value.
    groups, _conflicts = enforce_rhp_primary(groups, doc_types)
    return groups


def build_field_values(
    session: Session,
    case_id: int,
    run_id: str,
    catalog: FieldCatalog,
    *,
    validators: list[Validator] | tuple[Validator, ...] | None = None,
) -> list[FieldValue]:
    """One FieldValue per catalog field (for the case's issue profile) and expected period,
    from the run's found candidates. Replaces any field values this run already has (a run
    rebuilds them after the gap hunt). Flushes; the caller commits and writes the audit event."""
    case = session.get(Case, case_id)
    if case is None:
        raise ValueError(f"no case {case_id}")
    specs = {s.id: s for s in catalog.for_profile(case.issue_profile)}
    periods = case_periods(session, case_id)
    groups = score_candidates(session, case_id, run_id, catalog, validators=validators)
    session.execute(
        delete(FieldValue).where(FieldValue.case_id == case_id, FieldValue.run_id == run_id)
    )
    out: list[FieldValue] = []
    for spec in specs.values():
        for period in _expected_periods(spec, periods):
            group = groups.get((spec.id, period), [])
            best = choose(group)
            if best is None:
                out.append(
                    FieldValue(
                        case_id=case_id, field_id=spec.id, period=period, run_id=run_id,
                        status="missing", value=None, unit=spec.unit, candidate_id=None,
                        basis=None, gates_json="[]", gates_passed=0,
                    )
                )  # fmt: skip
                continue
            standalone = any(s.evidenced and s.candidate.basis == "standalone" for s in group)
            out.append(
                FieldValue(
                    case_id=case_id, field_id=spec.id, period=period, run_id=run_id,
                    status=_cap(classify(best.results), best),
                    value=(
                        normalise_extracted_value(spec.id, best.candidate.value)
                        if spec.unit is Unit.text else best.candidate.value
                    ),
                    unit=spec.unit,
                    candidate_id=best.candidate.id,
                    basis="standalone" if standalone else best.candidate.basis,
                    gates_json=json.dumps([r.as_dict() for r in best.results], ensure_ascii=False),
                    gates_passed=best.passed,
                )
            )  # fmt: skip
    session.add_all(out)
    session.flush()
    return out


def _pages(session: Session, cands: list[FieldCandidate]) -> dict[tuple[int, int], Page]:
    wanted: dict[int, set[int]] = {}
    for c in cands:
        if c.page_no is not None:
            wanted.setdefault(c.document_id, set()).add(c.page_no)
    out: dict[tuple[int, int], Page] = {}
    for doc_id, nos in wanted.items():
        for p in session.scalars(
            select(Page).where(Page.document_id == doc_id, Page.page_no.in_(sorted(nos)))
        ):
            out[(doc_id, p.page_no)] = p
    return out
