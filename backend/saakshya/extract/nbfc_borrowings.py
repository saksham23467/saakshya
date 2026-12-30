"""Total borrowings of an NBFC (Ind AS Division III) summed from its printed components.

An NBFC balance sheet lists "Debt securities", "Borrowings (other than debt securities)" and
"Subordinated liabilities" (and sometimes "Deposits") without a "Total borrowings" line. When
the issuer is classified as an NBFC and a page prints those component rows under period
columns, this extractor emits ``financial.total_borrowings`` for each period as the Decimal
sum of the components, quoting the component rows. Pages that print their own "Total
borrowings" line are left to the ordinary readers.

The candidate's value is canonical INR crore; ``scale`` is the table's stated unit. Gates 2
and 3 re-check the sum from the page (see ``verify``), so a wrong sum cannot become usable.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from saakshya.catalog import FieldCatalog
from saakshya.domain import DocType, Unit
from saakshya.extract.accounting_schedule import (
    classify_schedule,
    nbfc_component_kind,
    parse_amount,
)
from saakshya.extract.tables import (
    detect_unit_header,
    find_period_columns,
    group_lines,
    unit_scale,
)
from saakshya.models import Document, FieldCandidate, Page
from saakshya.parse.types import WordBox
from saakshya.verify.gates import quote_on_page, to_canonical

FIELD = "financial.total_borrowings"
EXTRACTOR = "rule:nbfc_borrowings"
_PRINTED_TOTAL = re.compile(r"^\s*(?:\(?[a-z0-9]{1,4}\)?[.)]?\s+)*total borrowings?\b", re.I)


def _words(page: Page) -> list[WordBox]:
    return [WordBox(**w) for w in json.loads(page.words_json or "[]")]


def _is_amount(text: str) -> bool:
    t = text.strip()
    return t in {"-", "\u2013", "\u2014"} or bool(re.fullmatch(r"\(?-?\d[\d,]*(?:\.\d+)?\)?", t))


def component_rows_from_words(words: list[WordBox]) -> list[tuple[str, str, list[WordBox], list[WordBox]]]:
    """(kind, label, label words, amount words) for each NBFC component row on the page."""
    out = []
    seen: set[str] = set()
    for ln in group_lines(words):
        ws = sorted(ln.words, key=lambda w: w.x0)
        label_words = [w for w in ws if not _is_amount(w.text)]
        label = " ".join(w.text for w in label_words)
        if _PRINTED_TOTAL.match(label):
            continue
        kind = nbfc_component_kind(label)
        if kind is None or kind in seen:
            continue
        amounts = [w for w in ws if _is_amount(w.text)]
        # drop a note-number word (small integer, no comma) placed before the amounts
        if len(amounts) >= 2 and re.fullmatch(r"\d{1,2}[A-Za-z]?", amounts[0].text) and \
                label_words and amounts[0].x0 < min(a.x0 for a in amounts[1:]) - 20:
            amounts = amounts[1:]
        if amounts:
            seen.add(kind)
            out.append((kind, re.sub(r"\s+", " ", label).strip(), label_words, amounts))
    return out


def page_has_printed_total(text: str) -> bool:
    return any(_PRINTED_TOTAL.match(ln) for ln in (text or "").splitlines())


def sum_page(page: Page) -> dict[str, tuple[Decimal, list[str], str]]:
    """period -> (sum in the table's unit, printed component amounts, quote) for one page."""
    text = page.text or ""
    if page_has_printed_total(text):
        return {}
    words = _words(page)
    rows = component_rows_from_words(words)
    if len([r for r in rows if r[0] != "deposits"]) < 2:
        return {}
    cols = [c for c in find_period_columns(words, text) if c.period]
    if not cols:
        return {}
    per_period: dict[str, dict[str, str]] = {}
    for kind, _label, _lw, amounts in rows:
        for w in amounts:
            mid = (w.x0 + w.x1) / 2
            hits = [c.period for c in cols if c.x0 - 4 <= mid <= c.x1 + 4]
            if len(set(hits)) != 1:
                # nearest column centre within a tolerance
                near = min(cols, key=lambda c: abs(c.center - mid))
                if abs(near.center - mid) > 40:
                    continue
                hits = [near.period]
            per_period.setdefault(hits[0], {}).setdefault(kind, w.text)  # type: ignore[arg-type]
    kinds = {r[0] for r in rows}
    quote = _component_quote(text, rows)
    out: dict[str, tuple[Decimal, list[str], str]] = {}
    if quote is None:
        return {}
    for period, found in per_period.items():
        if set(found) != kinds:
            continue
        vals = [parse_amount(v) for v in found.values()]
        if any(v is None for v in vals):
            continue
        out[period] = (sum(vals, Decimal(0)), list(found.values()), quote)  # type: ignore[arg-type]
    return out


def _component_quote(text: str, rows) -> str | None:
    """A contiguous span of the page text from the first component label to the last
    component's last amount, holding every component number."""
    flat = re.sub(r"\s+", " ", text)
    low = flat.lower()
    spans = []
    for _kind, label, _lw, amounts in rows:
        key = re.sub(r"^\s*(?:\(?[a-z0-9]{1,4}\)?[.)]?\s+)+", "", label, flags=re.I).lower()
        key = re.sub(r"\s*\([a-d]\)\s*$", "", key)
        at = low.find(key)
        if at < 0:
            return None
        end = at + len(key)
        for a in amounts:
            pos = flat.find(a.text, end)
            if pos < 0 or pos - end > 400:
                return None
            end = pos + len(a.text)
        spans.append((at, end))
    lo = min(s for s, _ in spans)
    hi = max(e for _, e in spans)
    if hi - lo > 1500:
        return None
    quote = flat[lo:hi].strip()
    return quote if quote_on_page(quote, text) else None


def document_schedule(session: Session, document: Document) -> str:
    pages = session.scalars(
        select(Page).where(Page.document_id == document.id).order_by(Page.page_no)
    )
    texts = []
    for p in pages:
        t = p.text or ""
        if p.page_no <= 6 or "balance sheet" in t.lower() or "assets and liabilities" in t.lower() \
                or "subordinated liabilit" in t.lower() or "non-banking" in t.lower():
            texts.append(t)
    return classify_schedule(texts).schedule


def nbfc_borrowings(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    if document.doc_type != DocType.rhp:
        return []
    if document_schedule(session, document) != "nbfc_div3":
        return []
    from saakshya.extract.rules import _default_catalog

    spec = (catalog or _default_catalog()).get(FIELD)
    pages = list(session.scalars(
        select(Page).where(Page.document_id == document.id).order_by(Page.page_no)
    ))
    found: dict[str, list[FieldCandidate]] = {}
    for page in pages:
        low = (page.text or "").lower()
        if "debt securities" not in low or "subordinated liabilit" not in low:
            continue
        unit = unit_scale(page.text or "")
        if unit is None:
            hdr = detect_unit_header(page.text or "")
            unit = hdr[0] if hdr else None
        if unit is None:
            continue
        for period, (total, _raw, quote) in sum_page(page).items():
            value = to_canonical(total, unit, Unit.INR_crore)  # type: ignore[arg-type]
            found.setdefault(period, []).append(FieldCandidate(
                case_id=case_id, field_id=spec.id, period=period,
                value=format(value.normalize(), "f"), unit=spec.unit, scale=unit,
                document_id=document.id, page_no=page.page_no, quote=quote,
                row_label="Total borrowings (Debt securities + Borrowings (other than debt securities)"
                          " + Subordinated liabilities)",
                basis="consolidated" if "consolidated" in low else None,
                extractor=EXTRACTOR, status="found", run_id=run_id,
            ))
    out: list[FieldCandidate] = []
    for period, cands in found.items():
        # Prefer the consolidated statements; a standalone statement of the same NBFC
        # legitimately differs, so it only counts when no consolidated page was read.
        consol = [c for c in cands if c.basis == "consolidated"]
        pool = consol or cands
        if len({c.value for c in pool}) == 1:
            out.append(pool[0])
    return out
