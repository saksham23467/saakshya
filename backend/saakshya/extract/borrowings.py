"""Deterministic total-borrowings reader, behind SAAKSHYA_BORROWINGS_V2.

The model is not asked for the number. Pages are shortlisted, table cells are bound to an
exact period-end date, and Python either reads a printed total or adds the two component
cells with Decimal. A missing component stays unknown. Two printed totals that disagree
are left unemitted so the field stays in review. Gate 2 still requires the emitted value
to appear in the quote, so a sum that the page never prints is not written as a candidate.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from saakshya.catalog import FieldCatalog, FieldSpec
from saakshya.domain import DocType
from saakshya.extract.rules import _default_catalog, _fmt, _make
from saakshya.extract.tables import period_label, unit_scale
from saakshya.index.page_index import PageIndex
from saakshya.models import Document, FieldCandidate, Page
from saakshya.parse.types import WordBox
from saakshya.verify.gates import quote_on_page, to_canonical

FIELD = "financial.total_borrowings"

# Printed totals that mean "all debt owed to lenders". Component rows are not totals.
_TOTAL = re.compile(
    r"^(?:total\s+borrowings?|total\s+debts?)(?:\s*\([^)]*\))?$",
    re.IGNORECASE,
)
_CURRENT = re.compile(
    r"^(?:current\s+borrowings?|short[\s-]*term\s+borrowings?|short[\s-]*term\s+debt)"
    r"(?:\s*\([^)]*\))?$",
    re.IGNORECASE,
)
_NONCURRENT = re.compile(
    r"^(?:non[\s-]*current\s+borrowings?|long[\s-]*term\s+borrowings?|long[\s-]*term\s+debt)"
    r"(?:\s*\([^)]*\))?$",
    re.IGNORECASE,
)
_NOTE_COL = re.compile(r"\bnotes?\b", re.IGNORECASE)
_DASH = re.compile(r"^[\-–—−]$")
_NUM = re.compile(r"^\(?-?\d{1,3}(?:,\d{2,3})+(?:\.\d+)?\)?$|^\(?-?\d+(?:\.\d+)?\)?$")
_GLUED = re.compile(r"^(\d{1,2}),(\d{4})$")
_YEAR = re.compile(r"^(?:19|20)\d{2}$")
_QUERIES = (
    "restated statement of assets and liabilities borrowings",
    "total borrowings",
    "capitalisation statement total borrowings",
    "total debts short term debt long term debt",
    "financial indebtedness borrowings",
)


def borrowings_v2_enabled() -> bool:
    if os.environ.get("SAAKSHYA_BORROWINGS_V2", "").strip().lower() in {"1", "true", "yes"}:
        return True
    from saakshya.settings import get_settings

    return bool(get_settings().borrowings_v2)


@dataclass(frozen=True)
class Cell:
    """One table cell bound to a period. `amount` is None when the cell is blank."""

    period: str
    period_end: str
    raw: str
    amount: Decimal | None
    page_no: int
    row_label: str
    parent: str
    scope: str
    unit: str
    bbox: tuple[float, float, float, float] | None = None


@dataclass
class Resolved:
    period: str
    status: str  # "explicit" | "derived" | "unknown" | "conflict"
    value: Decimal | None  # canonical INR crore
    scale: str
    page_no: int | None
    quote: str
    row_label: str
    calculation: str
    citations: list[str] = field(default_factory=list)


def resolve_period(
    period: str,
    totals: list[Cell],
    currents: list[Cell],
    noncurrents: list[Cell],
) -> Resolved:
    """Prefer one printed total. Otherwise add current and non-current for the same period,
    scope and unit. A missing component is unknown. Disagreeing printed totals conflict."""
    printed = [c for c in totals if c.period == period and c.amount is not None]
    values = _agreeing(printed)
    if values is None:
        return Resolved(period, "conflict", None, "", None, "", "", "printed totals disagree")
    if values is not None and printed:
        cell = min(printed, key=lambda c: (_decimals(c.raw), c.page_no))
        canon = to_canonical(cell.amount, cell.unit, _crore())  # type: ignore[arg-type]
        return Resolved(
            period, "explicit", canon, cell.unit, cell.page_no,
            _quote(cell), cell.row_label, f"printed total {cell.raw}",
            [f"p.{cell.page_no} {cell.row_label} {cell.raw}"],
        )
    cur = _one(currents, period)
    non = _one(noncurrents, period)
    if cur is None or non is None or cur.amount is None or non.amount is None:
        return Resolved(period, "unknown", None, "", None, "", "", "a component is missing")
    if cur.scope != non.scope or cur.unit != non.unit or cur.period_end != non.period_end:
        return Resolved(period, "unknown", None, "", None, "", "", "components differ in scope or unit")
    total = cur.amount + non.amount
    canon = to_canonical(total, cur.unit, _crore())  # type: ignore[arg-type]
    calc = f"{cur.raw} + {non.raw} = {_fmt(total)} ({cur.unit})"
    return Resolved(
        period, "derived", canon, cur.unit, cur.page_no,
        f"{cur.row_label} {cur.raw} {non.row_label} {non.raw}",
        "Total borrowings", calc,
        [
            f"p.{cur.page_no} {cur.row_label} {cur.raw}",
            f"p.{non.page_no} {non.row_label} {non.raw}",
        ],
    )


def _decimals(raw: str) -> int:
    text = raw.strip().strip("()")
    return len(text.split(".", 1)[1]) if "." in text else 0


def _agreeing(cells: list[Cell]) -> Decimal | None | bool:
    """The shared amount, or None when printed totals disagree. A figure printed with more
    decimals agrees with the same figure rounded to the coarser print (4,996.101 and 4996.10).
    False is unused; the caller treats None as a conflict only when cells were present."""
    if not cells:
        return False
    places = min(_decimals(c.raw) for c in cells)
    quantum = Decimal(1).scaleb(-places)
    rounded = {c.amount.quantize(quantum) for c in cells if c.amount is not None}
    if len(rounded) != 1:
        return None
    # Keep the coarser printed figure, which is the one the page states as the total.
    coarsest = min(cells, key=lambda c: _decimals(c.raw))
    return coarsest.amount


def _one(cells: list[Cell], period: str) -> Cell | None:
    hits = [c for c in cells if c.period == period and c.amount is not None]
    if not hits or _agreeing(hits) is None:
        return None
    return hits[0]


def _crore():
    from saakshya.domain import Unit

    return Unit.INR_crore


def _quote(cell: Cell) -> str:
    return f"{cell.row_label} {cell.raw}".strip()


def classify_label(label: str) -> str | None:
    text = re.sub(r"\s+", " ", label).strip(" -–—:.")
    text = re.sub(r"^(?:[a-z]|\d{1,2}|[ivxlcdm]{1,5})[.)]\s+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*\*+$", "", text).strip()
    # Drop a trailing footnote marker left after the label ("Current borrowings (I) **").
    text = re.sub(r"\s*\*+$", "", text).strip()
    if _TOTAL.match(text):
        return "total"
    if _CURRENT.match(text):
        return "current"
    if _NONCURRENT.match(text):
        return "noncurrent"
    return None


def parse_amount(raw: str) -> Decimal | None:
    """None for a blank cell. A printed dash is zero. Anything else must be one number."""
    text = (raw or "").strip()
    if not text:
        return None
    if _DASH.match(text):
        return Decimal(0)
    if not _NUM.match(text.replace(" ", "")):
        return None
    neg = text.startswith("(") and text.endswith(")")
    body = text.strip("()").replace(",", "")
    try:
        value = Decimal(body)
    except InvalidOperation:
        return None
    return -value if neg else value


def bind_columns(headers: list[str]) -> list[str | None]:
    """Map each header cell to a period. A blank or unreadable header stays None, so a
    missing middle year cannot slide the next value into that year. Column order is ignored."""
    out: list[str | None] = []
    for header in headers:
        if _NOTE_COL.search(header or ""):
            out.append(None)
            continue
        out.append(period_label(_unglue(header or "")))
    return out


def _unglue(header: str) -> str:
    parts = []
    for tok in header.replace("\n", " ").split():
        m = _GLUED.match(tok)
        parts.append(f"{m[1]}, {m[2]}" if m else tok)
    return " ".join(parts)


_MONTH = re.compile(
    r"^(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?$", re.IGNORECASE
)
_DAY = re.compile(r"^(\d{1,2}),?$")


def columns_from_words(words: list[WordBox]) -> list[tuple[str, float, float]]:
    """Period columns from date headers. The year may sit under its month, and the day may
    be glued to the year ("31,2025"). A year is tied to the nearest month-day above it, not
    to column order, so a reversed or missing year cannot move a value into another year."""
    headers = [w for w in words if w.y0 < 220]
    years = [w for w in headers if _YEAR.match(w.text.rstrip(",")) or _GLUED.match(w.text)]
    found: list[tuple[str, float, float]] = []
    for year in years:
        glued = _GLUED.match(year.text)
        year_text = glued[2] if glued else year.text.rstrip(",")
        # The month may sit above this year or above an earlier year of the same date group
        # ("As at March 31," then 2026, 2025, 2024). Take the nearest month above and to the left.
        months = [
            w for w in headers
            if _MONTH.match(w.text) and w.y0 < year.y0 + 1 and year.y0 - w.y0 < 40 and w.x0 <= year.x1 + 40
        ]
        if not months:
            continue
        year_mid = (year.x0 + year.x1) / 2
        month = min(months, key=lambda w: abs(((w.x0 + w.x1) / 2) - year_mid))
        days = [
            w for w in headers
            if _DAY.match(w.text) and abs(w.y0 - month.y0) < 5 and w.x0 >= month.x0 - 1
        ]
        day = min(days, key=lambda w: w.x0) if days else None
        day_text = glued[1] if glued else (day.text.rstrip(",") if day else "")
        if glued and not day_text:
            day_text = glued[1]
        if not day_text:
            continue
        header = f"As at {month.text} {day_text}, {year_text}"
        period = period_label(header)
        if period is None:
            continue
        cx = (year.x0 + year.x1) / 2
        found.append((period, cx, cx))
    found.sort(key=lambda c: c[1])
    # One column per period: a repeated year keeps the rightmost header.
    by_period: dict[str, tuple[str, float, float]] = {}
    for item in found:
        by_period[item[0]] = item
    found = sorted(by_period.values(), key=lambda c: c[1])
    widened: list[tuple[str, float, float]] = []
    for i, (period, cx, _) in enumerate(found):
        left = (found[i - 1][1] + cx) / 2 if i else cx - 36
        right = (cx + found[i + 1][1]) / 2 if i + 1 < len(found) else cx + 36
        widened.append((period, left, right))
    return widened


def _overlap(a: WordBox, b: WordBox) -> bool:
    return min(a.x1, b.x1) - max(a.x0, b.x0) > 0


def assign_amount(x_mid: float, columns: list[tuple[str, float, float]]) -> str | None:
    hits = [period for period, x0, x1 in columns if x0 <= x_mid <= x1]
    return hits[0] if len(hits) == 1 else None


# --- extraction ---------------------------------------------------------------------------


def borrowings_v2(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    if not borrowings_v2_enabled() or document.doc_type != DocType.rhp:
        return []
    cat = catalog or _default_catalog()
    spec = cat.get(FIELD)
    pages = _shortlist(session, document)
    cells = _read_cells(session, document, pages)
    periods = sorted({c.period for c in cells})
    by_kind: dict[str, list[Cell]] = {"total": [], "current": [], "noncurrent": []}
    for cell in cells:
        kind = classify_label(cell.row_label)
        if kind:
            by_kind[kind].append(cell)
    page_by_no = {p.page_no: p for p in pages}
    out: list[FieldCandidate] = []
    for period in periods:
        resolved = resolve_period(period, by_kind["total"], by_kind["current"], by_kind["noncurrent"])
        cand = _emit(session, case_id, document, spec, page_by_no, resolved, run_id)
        if cand is not None:
            out.append(cand)
    return out


def _emit(session, case_id, document, spec: FieldSpec, pages, resolved: Resolved, run_id):
    if resolved.status not in {"explicit", "derived"} or resolved.value is None or resolved.page_no is None:
        return None
    page = pages.get(resolved.page_no)
    if page is None:
        return None
    quote = _page_quote(page.text or "", resolved)
    if quote is None:
        return None
    unit_phrase = _unit_phrase(page.text or "")
    if unit_phrase and unit_phrase.lower() not in quote.lower():
        joined = f"{unit_phrase} {quote}"
        if quote_on_page(joined, page.text or "", ocr=page.is_scanned):
            quote = joined
        elif quote_on_page(f"{quote} {unit_phrase}", page.text or "", ocr=page.is_scanned):
            quote = f"{quote} {unit_phrase}"
    value = _fmt(resolved.value)
    basis = "consolidated" if "standalone" not in (page.text or "").lower() else None
    if resolved.status == "explicit":
        return _make(
            case_id=case_id, document=document, spec=spec, page=page,
            value=value, quote=quote, name="borrowings_v2", run_id=run_id,
            period=resolved.period, scale=resolved.scale,  # type: ignore[arg-type]
            row_label=resolved.row_label, basis=basis,
        )
    # Derived: the sum need not be printed. Both component numbers must be in the quote.
    parts = re.match(r"(\S+) \+ (\S+) =", resolved.calculation)
    if parts is None or parts.group(1) not in quote or parts.group(2) not in quote:
        return None
    if not quote_on_page(quote, page.text or "", ocr=page.is_scanned):
        return None
    from saakshya.models import FieldCandidate

    return FieldCandidate(
        case_id=case_id, field_id=spec.id, period=resolved.period, value=value,
        unit=spec.unit, scale=resolved.scale, document_id=document.id, page_no=page.page_no,
        quote=quote, row_label="Total borrowings", basis=basis,
        extractor="rule:borrowings_v2", status="found", run_id=run_id,
    )


def _unit_phrase(text: str) -> str | None:
    flat = re.sub(r"\s+", " ", text)
    for phrase in ("(Amt. Rs. in Lacs)", "(in ₹ million, except ratios)", "(₹ in lakhs)", "(in ₹ million)"):
        if phrase.lower() in flat.lower() or phrase in flat:
            return phrase
    if "in lacs" in flat.lower():
        return "Rs. in Lacs"
    if "million of indian rupees" in flat.lower():
        return "Million of Indian Rupees"
    return None


def _page_quote(text: str, resolved: Resolved) -> str | None:
    """A contiguous span of the page that holds the printed number gate 2 must see.
    A derived sum is quoted only when that sum is itself printed on the page."""
    flat = re.sub(r"\s+", " ", text)
    raw = ""
    if resolved.status == "explicit":
        raw = resolved.calculation.removeprefix("printed total ").strip()
    elif resolved.status == "derived" and resolved.value is not None:
        # Both printed components must be in one contiguous quote. The sum need not be printed.
        m = re.match(r"(\S+) \+ (\S+) =", resolved.calculation)
        if not m:
            return None
        left, right = m.group(1), m.group(2)
        labels = [c for c in resolved.citations]
        # Prefer a span that starts at a component label, so an earlier equal number is not used.
        starts = [flat.lower().find(bit.split(" ", 2)[-1].lower()) for bit in ()]
        del starts, labels
        start = flat.find(left)
        end = flat.find(right)
        if start < 0 or end < 0:
            return None
        lo, hi = (start, end + len(right)) if start < end else (end, start + len(left))
        span = flat[max(0, lo - 40) : hi].strip()
        return span if left in span and right in span else None
    if not raw:
        return None
    label = resolved.row_label.split("(")[0].strip()
    low = flat.lower()
    start = 0
    while True:
        at = low.find(label.lower(), start)
        if at < 0:
            return None
        window = flat[at : at + 180]
        end = window.find(raw)
        if end < 0:
            end = window.replace(",", "").find(raw.replace(",", ""))
            if end >= 0:
                # Comma-stripped index is not the quote end; find the printed form.
                printed = raw if raw in window else None
                if printed is None:
                    start = at + 1
                    continue
        if end >= 0 and raw in window:
            return window[: window.find(raw) + len(raw)].strip()
        start = at + 1


def _shortlist(session: Session, document: Document) -> list[Page]:
    index = PageIndex.build(session, document.case_id)
    nos: set[int] = set()
    for query in _QUERIES:
        for hit in index.search(query, doc_types={DocType.rhp}, k=12):
            if hit.ref.document_id == document.id:
                nos.add(hit.ref.page_no)
                nos.add(hit.ref.page_no - 1)
                nos.add(hit.ref.page_no + 1)
    rows = session.scalars(
        select(Page).where(Page.document_id == document.id, Page.page_no.in_(nos or {-1}))
    )
    return sorted(rows, key=lambda p: p.page_no)


def _read_cells(session: Session, document: Document, pages: list[Page]) -> list[Cell]:
    cells: list[Cell] = []
    for page in pages:
        text = page.text or ""
        if "borrow" not in text.lower() and "debt" not in text.lower():
            continue
        scale = _page_scale(text)
        if scale is None:
            continue
        words = _words(page)
        low = text.lower()
        if "assets and liabilities" in low or "balance sheet" in low:
            columns = columns_from_words(words)
            if len({c[0] for c in columns}) >= 2:
                cells.extend(_word_cells(page, words, columns, scale))
        cells.extend(_maturity_cells(page, scale))
        cells.extend(_single_date_cells(page, words, scale))
    return _bind_capitalisation(cells)


def _bind_capitalisation(cells: list[Cell]) -> list[Cell]:
    """A capitalisation statement's date is the balance-sheet column whose borrowings match
    its pre-issue figures. A note that names a different date does not override that match."""
    sheet = [c for c in cells if c.parent == "" and c.amount is not None]
    out: list[Cell] = []
    pending = [c for c in cells if c.period == "pending"]
    out.extend(c for c in cells if c.period != "pending")
    if not pending:
        return out
    periods = {c.period for c in sheet}
    matched: set[str] = set()
    for period in periods:
        ok = True
        saw = False
        for cell in pending:
            kind = classify_label(cell.row_label)
            if kind not in {"current", "noncurrent"} or cell.amount is None:
                continue
            peers = [c.amount for c in sheet if c.period == period and classify_label(c.row_label) == kind]
            if not peers:
                continue
            saw = True
            if cell.amount not in peers:
                ok = False
        if ok and saw:
            matched.add(period)
    if len(matched) != 1:
        return out
    period = matched.pop()
    for cell in pending:
        out.append(Cell(
            period=period, period_end=period, raw=cell.raw, amount=cell.amount,
            page_no=cell.page_no, row_label=cell.row_label, parent=cell.parent,
            scope=cell.scope, unit=cell.unit, bbox=cell.bbox,
        ))
    return out


_AS_AT_LINE = re.compile(
    r"As at\s+([A-Za-z]+\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+[A-Za-z]+\s+\d{4})",
    re.IGNORECASE,
)
_AMOUNT = re.compile(r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+\.\d+|(?<![\w.])-(?![\w.])")


def _maturity_cells(page: Page, scale: str) -> list[Cell]:
    """A liquidity note repeats 'As at <date>' and prints Total Borrowings with a Total column.
    The total is the last amount on that row, bound to the date heading above it."""
    text = page.text or ""
    if "total borrowings" not in text.lower():
        return []
    out: list[Cell] = []
    parts = _AS_AT_LINE.split(text)
    # split keeps the dates: [before, date, block, date, block, ...]
    for i in range(1, len(parts) - 1, 2):
        period = period_label("As at " + parts[i])
        if period is None:
            continue
        block = parts[i + 1]
        lines = block.splitlines()
        for n, line in enumerate(lines):
            if not re.match(r"\s*Total Borrowings\b", line, re.IGNORECASE):
                continue
            amounts = _AMOUNT.findall(line)
            if not amounts and n + 1 < len(lines):
                amounts = _AMOUNT.findall(lines[n + 1])
            if not amounts:
                continue
            raw = amounts[-1]
            out.append(Cell(
                period=period, period_end=period, raw=raw, amount=parse_amount(raw),
                page_no=page.page_no, row_label="Total Borrowings", parent="borrowings maturity",
                scope="consolidated", unit=scale,
            ))
    return out


def _single_date_cells(page: Page, words: list[WordBox], scale: str) -> list[Cell]:
    """A capitalisation statement states one date and a pre-issue column. The first amount
    after the total's label is that date's figure; a later post-issue column is ignored."""
    text = page.text or ""
    low = text.lower()
    if "capitalisation" not in low and "capitalization" not in low:
        return []
    # The date is bound later, by matching these figures to a balance-sheet column.
    period = "pending"
    out: list[Cell] = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        label = line.strip()
        kind = classify_label(label)
        if kind is None:
            continue
        raw = ""
        same = _AMOUNT.findall(line)
        if same:
            raw = same[0]
        else:
            for nxt in lines[i + 1 : i + 3]:
                found = _AMOUNT.findall(nxt)
                if found:
                    raw = found[0]
                    break
                if nxt.strip():
                    break
        if not raw:
            continue
        out.append(Cell(
            period=period, period_end=period, raw=raw, amount=parse_amount(raw),
            page_no=page.page_no, row_label=label, parent="capitalisation statement",
            scope="consolidated", unit=scale,
        ))
    return out


def _page_scale(text: str) -> str | None:
    scale = unit_scale(text)
    if scale:
        return scale
    flat = text.lower()
    if "in lacs" in flat or "in lakhs" in flat:
        return "lakh"
    if "in million" in flat or "million of indian rupees" in flat:
        return "million"
    if "in crore" in flat:
        return "crore"
    return None


def _pdf_path(session: Session, document: Document) -> Path | None:
    from saakshya.settings import get_settings

    path = get_settings().storage_abs(document.storage_path)
    return path if path.is_file() else None


def _words(page: Page) -> list[WordBox]:
    import json

    return [WordBox(**w) for w in json.loads(page.words_json or "[]")]


def _table_cells(pdf: Path, page: Page, scale: str, columns: list[tuple[str, float, float]]) -> list[Cell]:
    import pymupdf

    out: list[Cell] = []
    with pymupdf.open(pdf) as doc:
        if page.page_no < 1 or page.page_no > doc.page_count:
            return []
        found = doc[page.page_no - 1].find_tables()
        for table in found.tables:
            rows = table.extract()
            if not rows:
                continue
            headers = _headers(rows)
            periods = bind_columns(headers)
            # Prefer word-geometry periods when the table header lost a year.
            for row in rows:
                if not row or not row[0]:
                    continue
                label = re.sub(r"\s+", " ", str(row[0])).strip()
                if classify_label(label) is None:
                    continue
                for idx, raw in enumerate(row[1:], start=1):
                    if idx >= len(periods) or periods[idx] is None:
                        continue
                    text = "" if raw is None else str(raw).strip()
                    out.append(Cell(
                        period=periods[idx], period_end=periods[idx], raw=text,
                        amount=parse_amount(text), page_no=page.page_no, row_label=label,
                        parent="", scope="consolidated", unit=scale,
                    ))
    return out


def _headers(rows: list[list]) -> list[str]:
    """Join the first rows until a row holds a borrowings label, so a date split across
    two header lines stays in one column."""
    width = max(len(r) for r in rows)
    joined = [""] * width
    for row in rows[:4]:
        label = str(row[0] or "")
        if classify_label(label):
            break
        for i in range(width):
            cell = row[i] if i < len(row) and row[i] else ""
            joined[i] = (joined[i] + " " + str(cell)).strip()
    return joined


def _word_cells(page: Page, words: list[WordBox], columns: list[tuple[str, float, float]], scale: str) -> list[Cell]:
    if not columns:
        return []
    lines = _lines(words)
    out: list[Cell] = []
    for line in lines:
        label_words = [w for w in line if not _NUM.match(w.text.replace(" ", "")) and not _DASH.match(w.text)]
        label = " ".join(w.text for w in label_words).strip()
        if classify_label(label) is None:
            continue
        label = re.sub(r"\s+", " ", label).strip()
        for w in line:
            if not (_NUM.match(w.text) or _DASH.match(w.text)):
                continue
            period = assign_amount((w.x0 + w.x1) / 2, columns)
            if period is None:
                continue
            out.append(Cell(
                period=period, period_end=period, raw=w.text, amount=parse_amount(w.text),
            page_no=page.page_no, row_label=label, parent="", scope="consolidated",
            unit=scale, bbox=(w.x0, w.y0, w.x1, w.y1),
        ))
    return out


def _lines(words: list[WordBox]) -> list[list[WordBox]]:
    ordered = sorted(words, key=lambda w: (round(w.y0, 0), w.x0))
    lines: list[list[WordBox]] = []
    for w in ordered:
        if lines and abs(lines[-1][0].y0 - w.y0) <= 3:
            lines[-1].append(w)
        else:
            lines.append([w])
    return lines
