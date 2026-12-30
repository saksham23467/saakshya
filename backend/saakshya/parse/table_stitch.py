"""Structured Markdown tables and multi-page table stitching.

PDF text extraction flattens tables into lines, which loses the column a number belongs to.
This module turns detected tables (PyMuPDF ``find_tables``) into Markdown tables that keep
their header row, detects tables that continue on the next page (same column count, repeated
or missing header, "(contd)" / "continued" markers, e.g. Tonbo's borrowings note on
p.396-397), and carries the first page's column headers forward onto the continuation.

``locate_quote`` checks a quote against a stitched table, so evidence that starts on page N
and finishes on page N+1 can still be verified, with the pages it was found on reported.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

_CONTD = re.compile(r"\(\s*contd\.?\s*\)|\bcontinued\b|\bcontd\b", re.I)


def _cell(v) -> str:
    text = "" if v is None else str(v)
    return re.sub(r"\s+", " ", text).replace("|", "\\|").strip()


def _is_numberish(text: str) -> bool:
    t = text.strip()
    return bool(t) and bool(re.fullmatch(r"[\d\s.,()\-%\u2013\u2014\u2212/]+", t))


@dataclass
class TableBlock:
    page_no: int
    rows: list[list[str]]
    header: list[str] = field(default_factory=list)
    pages: list[int] = field(default_factory=list)
    continued_from: int | None = None
    unit: str | None = None

    def __post_init__(self) -> None:
        self.rows = [[_cell(c) for c in r] for r in self.rows]
        if not self.pages:
            self.pages = [self.page_no]

    @property
    def n_cols(self) -> int:
        return max((len(r) for r in self.rows), default=0)

    def markdown(self) -> str:
        return to_markdown(self)


def split_header(rows: list[list[str]]) -> tuple[list[str], list[list[str]]]:
    """Header = leading rows before the first row that holds a numeric data cell (at most 3)."""
    head: list[list[str]] = []
    for r in rows[:3]:
        if any(_is_numberish(c) for c in r[1:]) or (r and _is_numberish(r[0]) and len(r) > 1):
            break
        head.append(r)
    if not head and rows:
        return list(rows[0]), rows[1:]
    width = max((len(r) for r in rows), default=0)
    joined = []
    for i in range(width):
        joined.append(" ".join(r[i] for r in head if i < len(r) and r[i]).strip())
    return joined, rows[len(head):]


def to_markdown(block: TableBlock) -> str:
    header = block.header or (block.rows[0] if block.rows else [])
    _, body = split_header(block.rows)
    if not body and block.rows:
        body = block.rows[1:]
    width = max(len(header), block.n_cols)
    header = list(header) + [""] * (width - len(header))
    lines = []
    if block.unit:
        lines.append(f"_Unit: {block.unit}_")
    span = f"p.{block.pages[0]}" if len(block.pages) == 1 else f"p.{block.pages[0]}-{block.pages[-1]}"
    lines.append(f"_Table ({span})_")
    lines.append("| " + " | ".join(header) + " |")
    lines.append("|" + "|".join("---" for _ in header) + "|")
    for r in body:
        r = list(r) + [""] * (width - len(r))
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def _same_header(a: list[str], b: list[str]) -> bool:
    na = [re.sub(r"\W", "", x.lower()) for x in a]
    nb = [re.sub(r"\W", "", x.lower()) for x in b]
    return bool(any(na)) and na == nb


def is_continuation(prev: TableBlock, nxt: TableBlock, next_page_text: str = "") -> bool:
    """True when ``nxt`` (first table on the next page) continues ``prev`` (last table on the
    previous page)."""
    if nxt.page_no != prev.pages[-1] + 1:
        return False
    if prev.n_cols < 2 or nxt.n_cols != prev.n_cols:
        return False
    nxt_header, nxt_body = split_header(nxt.rows)
    if _same_header(prev.header, nxt_header):
        return True
    if _CONTD.search(next_page_text or ""):
        return True
    # no header repeated: the continuation starts straight with data rows
    first = nxt.rows[0] if nxt.rows else []
    return bool(first) and any(_is_numberish(c) for c in first) and bool(nxt_body or first)


def stitch_tables(blocks: list[TableBlock], page_texts: dict[int, str] | None = None) -> list[TableBlock]:
    """Merge continuation tables across adjacent pages, carrying the header forward."""
    page_texts = page_texts or {}
    out: list[TableBlock] = []
    by_page: dict[int, list[TableBlock]] = {}
    for b in sorted(blocks, key=lambda b: b.page_no):
        by_page.setdefault(b.page_no, []).append(b)
    for b in sorted(blocks, key=lambda b: b.page_no):
        if not b.header:
            b.header, _ = split_header(b.rows)
        prev = out[-1] if out else None
        first_on_page = by_page[b.page_no][0] is b
        last_on_prev = prev is not None and by_page.get(prev.pages[-1], [None])[-1] is not None
        if (
            prev is not None and first_on_page and last_on_prev
            and is_continuation(prev, b, page_texts.get(b.page_no, ""))
        ):
            _, body = split_header(b.rows)
            nxt_header, _ = split_header(b.rows)
            if not _same_header(prev.header, nxt_header) and body is not b.rows:
                # header rows detected on the continuation that are not the carried header:
                # keep rows that carry data only
                pass
            data = [r for r in b.rows if r not in b.rows[: len(b.rows) - len(body)]] if body else []
            if not data:
                data = body
            merged = TableBlock(
                page_no=prev.page_no,
                rows=[list(r) for r in prev.rows] + [list(r) for r in data],
                header=list(prev.header),
                pages=[*prev.pages, b.page_no],
                unit=prev.unit or b.unit,
            )
            b.continued_from = prev.page_no
            out[-1] = merged
            by_page[b.page_no] = [merged if x is b else x for x in by_page[b.page_no]]
            continue
        out.append(b)
    return out


def extract_tables(pdf_path: str | Path, page_numbers: list[int] | None = None) -> list[TableBlock]:
    """Detected tables of the given PDF pages (1-based), as TableBlocks with headers."""
    import pymupdf

    from saakshya.extract.tables import unit_scale

    blocks: list[TableBlock] = []
    with pymupdf.open(str(pdf_path)) as doc:
        nos = page_numbers or list(range(1, doc.page_count + 1))
        for n in nos:
            if n < 1 or n > doc.page_count:
                continue
            page = doc[n - 1]
            unit = unit_scale(page.get_text())
            try:
                found = page.find_tables()
            except Exception:  # noqa: BLE001 - table detection is best effort
                continue
            for t in found.tables:
                rows = t.extract() or []
                rows = [r for r in rows if any(_cell(c) for c in r)]
                if len(rows) < 2:
                    continue
                b = TableBlock(page_no=n, rows=rows, unit=unit)
                b.header, _ = split_header(b.rows)
                blocks.append(b)
    return blocks


def stitched_markdown(pdf_path: str | Path, page_numbers: list[int]) -> list[str]:
    """Markdown for the tables on the given pages, continuations stitched."""
    import pymupdf

    texts: dict[int, str] = {}
    with pymupdf.open(str(pdf_path)) as doc:
        for n in page_numbers:
            if 1 <= n <= doc.page_count:
                texts[n] = doc[n - 1].get_text()
    return [b.markdown() for b in stitch_tables(extract_tables(pdf_path, page_numbers), texts)]


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def locate_quote(quote: str, page_texts: dict[int, str]) -> list[int]:
    """Pages holding ``quote``: [n] when it is on one page, [n, n+1] when it starts on page n
    and finishes on page n+1, [] when not found. Whitespace-insensitive."""
    q = _flat(quote)
    if not q:
        return []
    flat = {n: _flat(t) for n, t in page_texts.items()}
    for n in sorted(flat):
        if q in flat[n]:
            return [n]
    words = q.split(" ")
    for n in sorted(flat):
        if n + 1 not in flat:
            continue
        for k in range(1, len(words)):
            head, tail = " ".join(words[:k]), " ".join(words[k:])
            if flat[n].endswith(head) or (head in flat[n] and flat[n].rfind(head) > len(flat[n]) - len(head) - 400):
                if flat[n + 1].startswith(tail) or tail in flat[n + 1][: len(tail) + 400]:
                    return [n, n + 1]
    return []
