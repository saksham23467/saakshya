"""Parse a saved web page (.html), an NSE JSON feed (.json) or a Word file (.docx) into Page rows.

A market snapshot taken from the web has no printed pages, so the readable text is cut into
pages of a few thousand characters (on line boundaries). Tables keep their shape as one line per
row with cells separated by " | ", so a rule or a quote can name a row exactly ("Bid Date | Wed,
Oct 14, 2026"). Scripts, styles, navigation and page furniture are dropped; the page title and
meta description are kept (InvestorGain prints its latest GMP only there).
"""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path

from sqlalchemy import delete
from sqlalchemy.orm import Session

from saakshya.audit import append_event
from saakshya.domain import ParseStatus
from saakshya.models import Document, Page
from saakshya.settings import Settings

WEB_SUFFIXES = {".html", ".htm", ".json", ".docx"}
PAGE_CHARS = 6000
_SKIP = {"script", "style", "nav", "noscript", "header", "footer", "svg", "iframe", "template", "form", "button", "select"}
_BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article",
          "tr", "table", "dl", "dt", "dd", "main", "aside", "figure", "figcaption", "caption"}  # fmt: skip


def _clean(s: str) -> str:
    return " ".join(s.replace("\xa0", " ").split())


class _HtmlText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self._buf: list[str] = []
        self._skip = 0
        self._in_head = False
        self._title: list[str] = []
        self._in_title = False
        self._table_depth = 0
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self.description = ""

    def _flush(self) -> None:
        text = _clean(" ".join(self._buf))
        self._buf = []
        if text:
            self.lines.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: (v or "") for k, v in attrs}
        if tag == "title":
            self._in_title = True
            return
        if tag == "meta":
            key = (a.get("name") or a.get("property") or "").lower()
            if key in ("description", "og:description") and not self.description:
                self.description = _clean(a.get("content", ""))
            return
        if tag in _SKIP:
            self._skip += 1
            return
        if self._skip:
            return
        if tag == "table":
            self._flush()
            self._table_depth += 1
        elif tag == "tr" and self._table_depth:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag in _BLOCK and self._cell is None:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
            return
        if tag in _SKIP:
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(_clean(" ".join(self._cell)))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            cells = [c for c in self._row if c]
            if cells:
                self.lines.append(" | ".join(cells))
            self._row = None
        elif tag == "table" and self._table_depth:
            self._table_depth -= 1
        elif tag in _BLOCK and self._cell is None:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title.append(data)
        elif self._skip:
            return
        elif self._cell is not None:
            self._cell.append(data)
        else:
            self._buf.append(data)

    def close(self) -> None:
        super().close()
        self._flush()


def html_to_lines(html: str) -> list[str]:
    p = _HtmlText()
    p.feed(html)
    p.close()
    head = []
    title = _clean(" ".join(p._title))
    if title:
        head.append(f"Title: {title}")
    if p.description:
        head.append(f"Meta description: {p.description}")
    return head + p.lines


def _nse_lines(d: dict) -> list[str]:
    """NSE's ipo-detail feed as readable lines: issue terms and the subscription by category."""
    meta = d.get("metaInfo") or {}
    lines = [f"NSE IPO detail: {d.get('companyName') or meta.get('companyName', '')} ({meta.get('symbol', '')})"]
    if meta.get("isin"):
        lines.append(f"ISIN: {meta['isin']}")
    if meta.get("listingDate"):
        try:
            y, m, day = meta["listingDate"].split("-")
            months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
            lines.append(f"Listing date: {int(day):02d}-{months[int(m) - 1]}-{y}")
        except (ValueError, IndexError):
            lines.append(f"Listing date: {meta['listingDate']}")
    for item in (d.get("issueInfo") or {}).get("dataList") or []:
        title, value = item.get("title"), _clean(str(item.get("value") or "").strip('"'))
        if title and value and len(value) <= 600:
            lines.append(f"{_clean(title)}: {value}")
    cat = d.get("activeCat") or {}
    rows = cat.get("dataList") or []
    if rows:
        lines.append(f"Subscription by category ({(cat.get('updateTime') or '').strip()}):")
        for r in rows[1:]:  # row 0 holds the column titles
            name = _clean(str(r.get("category") or ""))
            offered, bid, times = r.get("noOfShareOffered"), r.get("noOfSharesBid"), r.get("noOfTotalMeant")
            if not name or not times:
                continue

            def whole(x: object) -> str:
                try:
                    return str(int(float(str(x))))
                except ValueError:
                    return str(x)

            try:
                t = f"{float(times):.2f}"
            except ValueError:
                t = str(times)
            lines.append(f"{name} | Shares offered {whole(offered)} | Shares bid {whole(bid)} | Times subscribed {t}")
    return lines


def _json_lines(raw: str) -> list[str]:
    data = json.loads(raw)
    if isinstance(data, dict) and "metaInfo" in data and ("activeCat" in data or "bidDetails" in data):
        return _nse_lines(data)
    out: list[str] = []

    def walk(prefix: str, v: object) -> None:
        if isinstance(v, dict):
            for k, x in v.items():
                walk(f"{prefix}.{k}" if prefix else str(k), x)
        elif isinstance(v, list):
            for i, x in enumerate(v[:200]):
                walk(f"{prefix}[{i}]", x)
        elif v not in (None, ""):
            out.append(f"{prefix}: {_clean(str(v))}")

    walk("", data)
    return out


def docx_content(path: Path) -> tuple[list[str], list[str]]:
    """(text lines, external hyperlink targets in document order) of a Word file."""
    from docx import Document as Docx

    doc = Docx(str(path))
    lines = [_clean(p.text) for p in doc.paragraphs if _clean(p.text)]
    for t in doc.tables:
        for row in t.rows:
            cells = [_clean(c.text) for c in row.cells if _clean(c.text)]
            if cells:
                lines.append(" | ".join(cells))
    links = [
        r.target_ref for r in doc.part.rels.values()
        if r.reltype.endswith("/hyperlink") and r.is_external and r.target_ref
    ]  # fmt: skip
    return lines, links


def to_pages(lines: list[str]) -> list[str]:
    pages: list[list[str]] = [[]]
    size = 0
    for line in lines:
        if size and size + len(line) > PAGE_CHARS:
            pages.append([])
            size = 0
        pages[-1].append(line)
        size += len(line) + 1
    return ["\n".join(p) for p in pages if p]


def read_lines(path: Path) -> list[str]:
    suffix = path.suffix.lower()
    if suffix in (".html", ".htm"):
        return html_to_lines(path.read_text(encoding="utf-8", errors="replace"))
    if suffix == ".json":
        return _json_lines(path.read_text(encoding="utf-8", errors="replace"))
    if suffix == ".docx":
        lines, links = docx_content(path)
        seen = " ".join(lines)
        return lines + [f"Link: {u}" for u in links if u not in seen]
    raise ValueError(f"not a web document: {path.suffix}")


def parse_web_document(session: Session, settings: Settings, document: Document) -> list[Page]:
    """Parse a saved web page, JSON feed or Word file into Page rows; never raises for parse
    failures (they are recorded on the document and audited)."""
    doc_id = document.id
    try:
        texts = to_pages(read_lines(settings.storage_abs(document.storage_path)))
        if not texts:
            raise ValueError("no readable text in the document")
        pages = [
            Page(document_id=doc_id, page_no=i, width_pt=0.0, height_pt=0.0, text=t,
                 words_json="[]", is_scanned=False, image_path="")
            for i, t in enumerate(texts, start=1)
        ]  # fmt: skip
        session.execute(delete(Page).where(Page.document_id == doc_id))
        session.add_all(pages)
        document.page_count = len(pages)
        document.parse_status = ParseStatus.parsed
        document.parse_error = None
        session.flush()
    except Exception as exc:  # noqa: BLE001 - recorded, never raised
        session.rollback()
        document.parse_status = ParseStatus.failed
        document.parse_error = (str(exc) or type(exc).__name__)[:500]
        append_event(session, case_id=document.case_id, actor="system", action="parse_failed",
                     entity_type="document", entity_id=str(document.id),
                     after={"error": document.parse_error})  # fmt: skip
        session.commit()
        return []
    append_event(session, case_id=document.case_id, actor="system", action="parse_completed",
                 entity_type="document", entity_id=str(document.id),
                 after={"status": "parsed", "page_count": len(pages), "format": Path(document.storage_path).suffix})  # fmt: skip
    session.commit()
    return pages


_URL = re.compile(r"https?://[^\s<>\"'\]\)]+", re.IGNORECASE)


def find_urls(lines: list[str], links: list[str]) -> list[str]:
    """Every http(s) URL in a Word file: hyperlink targets first, then those typed as text,
    without trailing punctuation, in order and without duplicates."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in [*links, *(m.group(0) for line in lines for m in _URL.finditer(line))]:
        u = raw.strip().rstrip(".,;:")
        if not u.lower().startswith(("http://", "https://")):
            continue
        key = u.split("#", 1)[0].rstrip("/").lower()
        if key not in seen:
            seen.add(key)
            out.append(u)
    return out
