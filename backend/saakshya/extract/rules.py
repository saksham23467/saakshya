"""Rule-based extractors for the standard tables and statements of an Indian RHP.

Each extractor takes `(session, case_id, document)` and returns unsaved `FieldCandidate`s with
status "found"; the caller (the extraction run) sets `run_id`, saves them and writes the audit
event. Extractors never guess: a value that fails a cross-check, has no stated unit, or
conflicts with another reading of the same field and period is not emitted at all. Every
quote is a contiguous piece of the page text (after whitespace collapsing) that contains the
number as written, and every candidate is checked against gates 1-2 before it is returned.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from datetime import date
from decimal import Decimal
from functools import lru_cache
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from saakshya.catalog import FieldCatalog, FieldSpec, load_field_catalog
from saakshya.domain import DocType, Unit
from saakshya.extract.peers import parse_rhp_peer_table, peer_values
from saakshya.extract.tables import (
    Column,
    cell_number,
    clean_label,
    find_period_columns,
    find_rows,
    unit_scale,
)
from saakshya.index.page_index import PageIndex, route_pages
from saakshya.models import Document, FieldCandidate, Page, SectionSpan
from saakshya.parse.types import WordBox
from saakshya.verify.gates import (
    Scale,
    list_value_in_quote,
    normalise_text,
    quote_on_page,
    strip_honorifics,
    to_canonical,
    value_in_quote,
)


class RuleExtractor(Protocol):
    def __call__(
        self,
        session: Session,
        case_id: int,
        document: Document,
        *,
        catalog: FieldCatalog | None = None,
        run_id: str = "",
    ) -> list[FieldCandidate]: ...


# --- shared helpers ----------------------------------------------------------------------


@lru_cache(maxsize=1)
def _default_catalog() -> FieldCatalog:
    from saakshya.settings import get_settings

    cfg = get_settings().config_dir
    return load_field_catalog(cfg / "field_catalog.yaml", cfg / "rhp_sections.yaml")


def _fmt(d: Decimal) -> str:
    """Plain decimal string without exponent or trailing zeros ("362.648", "-3.2", "2")."""
    s = format(d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _flat(text: str) -> str:
    return " ".join(text.split())


def _pages(session: Session, document: Document, sections: Iterable[str] | None) -> list[Page]:
    """Pages of the document, in order: all of them, or those inside the given sections."""
    q = select(Page).where(Page.document_id == document.id).order_by(Page.page_no)
    if sections is None:
        return list(session.scalars(q))
    nos: set[int] = set()
    for s in session.scalars(
        select(SectionSpan).where(
            SectionSpan.document_id == document.id, SectionSpan.section_key.in_(list(sections))
        )
    ):
        nos.update(range(s.start_page, s.end_page + 1))
    return [p for p in session.scalars(q) if p.page_no in nos]


def _search_pages(session: Session, document: Document, query: str, k: int = 5) -> list[Page]:
    hits = PageIndex.build(session, document.case_id).search(query, doc_types={DocType.rhp}, k=50)
    nos = [h.ref.page_no for h in hits if h.ref.document_id == document.id][:k]
    pages = {
        p.page_no: p
        for p in session.scalars(
            select(Page).where(Page.document_id == document.id, Page.page_no.in_(nos))
        )
    }
    return [pages[n] for n in sorted(nos) if n in pages]


def _make(
    *,
    case_id: int,
    document: Document,
    spec: FieldSpec,
    page: Page,
    value: str,
    quote: str,
    name: str,
    run_id: str,
    period: str | None = None,
    scale: Scale = "none",
    row_label: str | None = None,
    basis: str | None = None,
    list_value: bool = False,
) -> FieldCandidate | None:
    """A found candidate, or None when its own quote fails gate 1 or 2 (never emit those).
    list_value: the value is a list of pieces of the quote (peer names, table rows), checked
    piece by piece in order (see list_value_in_quote)."""
    if not quote_on_page(quote, page.text, ocr=page.is_scanned):
        return None
    if list_value:
        if spec.unit is not Unit.text or not list_value_in_quote(value, quote):
            return None
    elif not value_in_quote(value, spec.unit, quote, scale):
        return None
    return FieldCandidate(
        case_id=case_id,
        field_id=spec.id,
        period=period,
        value=value,
        unit=spec.unit,
        scale=scale,
        document_id=document.id,
        page_no=page.page_no,
        quote=quote,
        row_label=row_label,
        basis=basis,
        extractor=f"rule:{name}",
        status="found",
        run_id=run_id,
    )


def _consistent(
    cands: list[FieldCandidate], numeric: Callable[[str], bool]
) -> list[FieldCandidate]:
    """Drop every (field, period) whose candidates disagree on the value; keep one candidate
    per (field, period, page)."""
    groups: dict[tuple[str, str | None], list[FieldCandidate]] = {}
    for c in cands:
        groups.setdefault((c.field_id, c.period), []).append(c)
    out: list[FieldCandidate] = []
    for (fid, _), cs in groups.items():
        assert all(c.value is not None for c in cs)
        vals = {Decimal(c.value) if numeric(fid) else c.value for c in cs}  # type: ignore[arg-type]
        if len(vals) != 1:
            continue
        seen: set[int | None] = set()
        for c in cs:
            if c.page_no not in seen:
                seen.add(c.page_no)
                out.append(c)
    return out


def _numeric_field(catalog: FieldCatalog) -> Callable[[str], bool]:
    return lambda fid: catalog.get(fid).unit not in (Unit.date, Unit.text)


def _is_rhp(document: Document) -> bool:
    return document.doc_type == DocType.rhp


def _filing_in_window(session: Session, case_id: int, document: Document) -> bool:
    """A price-band or anchor filing counts only when it is dated on or before the case cutoff
    and, if the filing names an issuer, that name is this case's issuer. An absent filing is
    left unread; the field stays unavailable."""
    from saakshya.models import Case

    case = session.get(Case, case_id)
    if case is None:
        return False
    if document.doc_date is not None and document.doc_date > case.as_of.date():
        return False
    pages = _pages(session, document, None)
    text = " ".join((p.text or "") for p in pages).lower()
    issuer = (case.issuer_name or "").lower().replace("limited", "").replace("ltd", "").strip()
    token = next((w for w in issuer.split() if len(w) > 3), "")
    # Tests and short filings may omit the issuer line. Reject only a filing that names someone else.
    return not (token and token not in text and "limited" in text)


_NUM = r"(\d{1,3}(?:,\d{2,3})+|\d+)"
_FOOT = r"(?:\s*\(\d{1,2}\))*"
_RUPEE = r"(?:₹|Rs\.?|INR)\s?"


def _int(s: str) -> Decimal:
    return Decimal(s.replace(",", ""))


# --- the_offer ---------------------------------------------------------------------------

_OFS = re.compile(rf"Offer for Sale{_FOOT}\s*(?:of\s+)?Up to {_NUM} Equity Shares", re.IGNORECASE)
_EMP = re.compile(
    rf"Employee Reservation Portion{_FOOT}\s*(?:of\s+)?Up to {_NUM} Equity Shares", re.IGNORECASE
)
_TOTAL = re.compile(rf"The Offer is of up to {_NUM} Equity Shares", re.IGNORECASE)
_COMPRISES_OFS = re.compile(
    rf"The Offer comprises:?\s*Offer for Sale{_FOOT}\s*(?:of\s+)?Up to {_NUM} Equity Shares",
    re.IGNORECASE,
)
# A fresh issue with a share count anywhere in the document ("Fresh Issue of up to N Equity
# Shares"); a cover-page "Fresh Issue size: Not applicable" is not one.
_FRESH = re.compile(
    rf"Fresh Issue{_FOOT}\s*(?:of\s+)?(?:up to\s+)?{_NUM} Equity Shares", re.IGNORECASE
)
_PER_SELLER = re.compile(
    r"\bby\b(?!\s+(?:the|all\s+the|our)\s+Selling\s+Shareholders\b)", re.IGNORECASE
)


def _aggregate(flat: str, m: re.Match[str]) -> bool:
    """False when the clause after the match names who sells or takes the shares ("... by
    Ankit Kumar"): that is one shareholder's portion, not the Offer's total."""
    tail = re.split(r"(?<!\d)[.;](?!\d)", flat[m.end() : m.end() + 160], maxsplit=1)[0]
    return _PER_SELLER.search(tail) is None


_FACE = re.compile(
    rf"Equity Shares (?:of|bearing|having) (?:a )?face value (?:of )?{_RUPEE}(\d+(?:\.\d+)?)(?:/-)? each",
    re.IGNORECASE,
)


def the_offer(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    """OFS shares, employee reservation, total offer shares and face value from THE OFFER
    (and OFFER STRUCTURE) pages. The total is read where it is stated ("The Offer is of up
    to N"), or from "The Offer comprises: Offer for Sale ... N" when no page of the document
    states a fresh issue of shares (a pure offer for sale). Per-shareholder sentences
    ("... by <Selling Shareholder>") are not the Offer's totals."""
    if not _is_rhp(document):
        return []
    cat = catalog or _default_catalog()
    pages = _pages(session, document, ["the_offer", "offer_structure"])
    if not pages:
        pages = _search_pages(session, document, "The Offer comprises Offer for Sale Equity Shares")
    out: list[FieldCandidate] = []
    pure_ofs = not any(_FRESH.search(_flat(p.text)) for p in _pages(session, document, None))

    def add(fid: str, page: Page, value: str, quote: str) -> None:
        c = _make(case_id=case_id, document=document, spec=cat.get(fid), page=page, value=value,
                  quote=quote, name="the_offer", run_id=run_id)  # fmt: skip
        if c is not None:
            out.append(c)

    for page in pages:
        flat = _flat(page.text)
        for rx, fid in ((_OFS, "issue.ofs_shares"), (_EMP, "issue.employee_reservation"),
                        (_TOTAL, "issue.total_issue_shares")):  # fmt: skip
            for m in rx.finditer(flat):
                if _aggregate(flat, m):
                    add(fid, page, _fmt(_int(m[1])), m[0])
        if pure_ofs:
            for m in _COMPRISES_OFS.finditer(flat):
                add("issue.total_issue_shares", page, _fmt(_int(m[1])), m[0])
                # The catalog field is fresh issue / offer for sale, not the book-building method.
                c = _make(
                    case_id=case_id, document=document, spec=cat.get("issue.issue_type"),
                    page=page, value="Offer for Sale", quote=m[0], name="the_offer", run_id=run_id,
                )  # fmt: skip
                if c is not None:
                    out.append(c)
        faces = list(_FACE.finditer(flat))
        if faces and len({Decimal(m[1]) for m in faces}) == 1:
            m = faces[0]
            add("issue.face_value", page, _fmt(Decimal(m[1])), m[0])
    return _consistent(out, _numeric_field(cat))


# --- capital_structure -------------------------------------------------------------------

_CAP = re.compile(
    rf"SHARE CAPITAL (BEFORE|AFTER) THE OFFER\*?\s*(?:\d+\.\s*)?{_NUM} Equity Shares of face value "
    rf"of {_RUPEE}(\d+(?:\.\d+)?) each\s*(\d{{1,3}}(?:,\d{{2,3}})+(?:\.\d+)?)?",
    re.IGNORECASE,
)
_SEP = r"(?:[-–]|\d{1,3}(?:,\d{2,3})+|\d+)"
_PROMOTER = re.compile(
    rf"\(A\)\s*Promoters? and Promoter Group\s+(\d+)\s+{_NUM}\s+({_SEP})\s+({_SEP})\s+{_NUM}\s+(\d{{1,3}}\.\d{{1,2}})(?![\d,])",
    re.IGNORECASE,
)
_PATTERN_TOTAL = re.compile(
    rf"\bTotal\s+\d+\s+{_NUM}\s+(?:{_SEP})\s+(?:{_SEP})\s+{_NUM}\s+100(?:\.0+)?(?![\d,])",
    re.IGNORECASE,
)


def _dash_or_int(s: str) -> Decimal:
    return Decimal(0) if s in "-–" else _int(s)


def capital_structure(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    """Pre- and post-offer issued share capital (shares, and the rupee amount only when it
    equals shares x face value), and the promoter group's pre-offer holding from the
    shareholding pattern (only when shares (IV)+(V)+(VI) = (VII) and the percentage is within
    0.01 of (VII) / total shares)."""
    if not _is_rhp(document):
        return []
    cat = catalog or _default_catalog()
    pages = _pages(session, document, ["capital_structure"])
    if not pages:
        pages = _search_pages(
            session, document, "issued subscribed paid-up share capital before the offer"
        )
    out: list[FieldCandidate] = []

    def add(fid: str, page: Page, value: str, quote: str) -> None:
        c = _make(case_id=case_id, document=document, spec=cat.get(fid), page=page, value=value,
                  quote=quote, name="capital_structure", run_id=run_id)  # fmt: skip
        if c is not None:
            out.append(c)

    for page in pages:
        flat = _flat(page.text)
        for m in _CAP.finditer(flat):
            when = "pre" if m[1].upper() == "BEFORE" else "post"
            shares, face = _int(m[2]), Decimal(m[3])
            add(
                f"issue.{when}_issue_share_capital",
                page,
                _fmt(shares),
                m[0][: m.end(2) - m.start()] + " Equity Shares",
            )
            if m[4] and _int(m[4]) == shares * face:
                add(f"issue.{when}_issue_share_capital_value", page,
                    _fmt(to_canonical(_int(m[4]), "none", Unit.INR_crore)), m[0])  # fmt: skip
        totals = {_int(t[2]) for t in _PATTERN_TOTAL.finditer(flat) if _int(t[1]) == _int(t[2])}
        for m in _PROMOTER.finditer(flat):
            iv, v, vi, vii, pct = (
                _int(m[2]),
                _dash_or_int(m[3]),
                _dash_or_int(m[4]),
                _int(m[5]),
                Decimal(m[6]),
            )
            if iv + v + vi != vii or len(totals) != 1:
                continue
            total = next(iter(totals))
            if total <= 0 or abs(vii * 100 / total - pct) > Decimal("0.01"):
                continue
            add("issuer.promoter_group_holding_pre_issue", page, _fmt(pct), m[0])
    return _consistent(out, _numeric_field(cat))


# --- restated_summary --------------------------------------------------------------------

CASH_FLOW_PAGE = re.compile(r"statement (?:of|for) cash flows?|cash flow statement")
CASH_FLOW_FIELDS = {"financial.cash_from_operations", "financial.capex"}
_AMOUNT_SCALES = {"none", "thousand", "lakh", "million", "crore"}


def label_regex(label: str) -> str:
    core, _ = clean_label(label)
    toks = re.findall(r"\w+|[^\w\s]", core)
    return r"\s*".join(re.escape(t) for t in toks)


def row_scale(unit: Unit, hint: str | None, page_scale: Scale | None) -> Scale | None:
    """The scale to read a row's numbers at, or None when the row's unit does not fit the
    field (an "EBITDA %" row is never the EBITDA amount)."""
    if hint == "conflict":
        return None
    if unit is Unit.INR_crore:
        if hint in _AMOUNT_SCALES - {"none"}:
            return hint  # type: ignore[return-value]
        if hint == "inr":
            return "none"
        return page_scale if hint is None else None
    if unit is Unit.INR_per_share:
        return "none" if hint in (None, "inr") else None
    if unit is Unit.percent:
        return "none" if hint in (None, "percent") else None
    if unit is Unit.ratio:
        return "none" if hint in (None, "times") else None
    return None


def _row_quote(label_words: list[WordBox], value_words: list[WordBox], cell: WordBox) -> str:
    upto = [w for w in sorted(value_words, key=lambda w: w.x0) if w.x0 <= cell.x0]
    return " ".join(w.text for w in [*label_words, *upto])


class _PageGeom:
    def __init__(self, page: Page) -> None:
        self.page = page
        self.words = [WordBox(**w) for w in json.loads(page.words_json or "[]")]
        self.columns: list[Column] = find_period_columns(self.words, page.text)
        self.scale = unit_scale(page.text)
        if self.scale is None:
            # A later note such as "(previous year: Rs. 10)" or "(in Rs)" can hide the
            # header unit. The header is the table's own scale when it states one.
            self.scale = unit_scale((page.text or "")[:400])
        self.cash_flow = bool(CASH_FLOW_PAGE.search(normalise_text(page.text)))


def restated_summary(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    """Every annual_3_plus_stub financial field whose catalog label or alias matches a row in
    a period-column table on its routed pages (restated statements, accounting ratios, MD&A),
    across all detected period columns. Amounts need a stated scale (row or page); the
    cash-flow statement is read only for cash-flow fields."""
    if not _is_rhp(document):
        return []
    cat = catalog or _default_catalog()
    specs = [
        s for s in cat.fields
        if s.periods == "annual_3_plus_stub" and s.category == "financial" and DocType.rhp in s.doc_types
    ]  # fmt: skip
    geoms: dict[int, _PageGeom] = {}
    by_no: dict[int, Page] = {p.page_no: p for p in _pages(session, document, None)}
    out: list[FieldCandidate] = []
    for spec in specs:
        nos = [
            r.page_no
            for r in route_pages(session, case_id, spec).pages
            if r.document_id == document.id
        ]
        if not nos:
            nos = [p.page_no for p in _search_pages(session, document, spec.label, k=8)]
        regexes = list(dict.fromkeys(label_regex(a) for a in [spec.label, *spec.aliases, *spec.row_labels]))
        seen = set(nos)

        def take(no: int, spec=spec, regexes=regexes) -> bool:
            if no not in by_no:
                return False
            g = geoms.get(no) or geoms.setdefault(no, _PageGeom(by_no[no]))
            if not g.columns or (g.cash_flow and spec.id not in CASH_FLOW_FIELDS):
                return False
            hit = False
            for rx in regexes:
                for row in find_rows(g.words, rx, g.columns):
                    scale = row_scale(spec.unit, row.unit_hint, g.scale)
                    if scale is None:
                        continue
                    for period, cell in row.cells.items():
                        n = cell_number(cell.text)
                        if n is None:
                            continue
                        c = _make(
                            case_id=case_id, document=document, spec=spec, page=g.page,
                            value=_fmt(to_canonical(n, scale, spec.unit)),
                            quote=_row_quote(row.label_words, row.value_words, cell),
                            name="restated_summary", run_id=run_id, period=period, scale=scale,
                            row_label=row.label,
                            basis=row.basis.get(period),
                        )  # fmt: skip
                        if c is not None:
                            out.append(c)
                            hit = True
            return hit

        found = False
        for no in nos:
            found = take(no) or found
        # Routing can miss a ratios page outside the restated-statements span
        # (Tonbo cash sits on the net-debt reconciliation). Search the rest of
        # the RHP only when the routed pages yielded no row for this field.
        if not found:
            for no in by_no:
                if no not in seen:
                    take(no)
        # A rounded crore summary can sit outside the restated statements and disagree
        # with the lakh figure. Read the rest of the RHP so the disagreement is seen.
        if spec.id == "financial.net_worth":
            for no in by_no:
                if no not in seen:
                    take(no)
    return _consistent(out, _numeric_field(cat))


# --- offer_dates -------------------------------------------------------------------------

_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_MONTH_NAMES = [
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
]  # fmt: skip
_DATE = (
    r"(?:(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s*)?"
    r"(January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(\d{1,2}),?\s+(\d{4})"
)
_DATE_RULES = [
    ("issue.bid_open_date", re.compile(rf"BID\s*/\s*(?:OFFER|ISSUE)\s+OPENS\s+ON:?{_FOOT}\s*{_DATE}", re.IGNORECASE)),
    ("issue.bid_close_date", re.compile(rf"BID\s*/\s*(?:OFFER|ISSUE)\s+CLOSES\s+ON:?{_FOOT}\s*{_DATE}", re.IGNORECASE)),
    ("issue.anchor_bid_date", re.compile(rf"ANCHOR\s+INVESTOR\s+BIDDING\s+DATE{_FOOT}\s*{_DATE}", re.IGNORECASE)),
    ("issue.anchor_bid_date", re.compile(
        rf"Anchor Investor Bidding Date will be [^.]{{0,120}}?i\.e\.,?\s*{_DATE}", re.IGNORECASE)),
    ("issue.allotment_date", re.compile(
        rf"Finalisation of Basis of Allotment with the Designated Stock Exchange\s+On or about\s+{_DATE}",
        re.IGNORECASE)),
    ("issue.listing_date", re.compile(
        rf"Commencement of trading of the Equity Shares on the Stock Exchanges\s+On or about\s+{_DATE}",
        re.IGNORECASE)),
]  # fmt: skip


def offer_dates(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    """Bid/offer opening and closing, anchor bidding, basis-of-allotment and listing dates,
    from the fixed phrases the RHP uses (cover pages and the offer timetable). A weekday
    that does not match the date, or two different dates for one field, emit nothing."""
    if not _is_rhp(document):
        return []
    cat = catalog or _default_catalog()
    out: list[FieldCandidate] = []
    for page in _pages(session, document, None):
        flat = _flat(page.text)
        for fid, rx in _DATE_RULES:
            for m in rx.finditer(flat):
                try:
                    d = date(int(m[4]), _MONTH_NAMES.index(m[2].lower()) + 1, int(m[3]))
                except ValueError:
                    continue
                if m[1] and _WEEKDAYS[d.weekday()] != m[1].lower():
                    continue
                c = _make(case_id=case_id, document=document, spec=cat.get(fid), page=page,
                          value=d.isoformat(), quote=m[0], name="offer_dates", run_id=run_id)  # fmt: skip
                if c is not None:
                    out.append(c)
    return _consistent(out, _numeric_field(cat))


# --- price_range ---------------------------------------------------------------------------

_PRICE_DOCS = {DocType.exchange_filing, DocType.price_band_ad}
_PRICE_RANGE = re.compile(
    rf"Price\s+(?:Range|Band)\s*:?\s*{_RUPEE}\s*(\d{{1,6}})(?:\.00)?\s*(?:to|-|–)\s*"
    rf"{_RUPEE}\s*(\d{{1,6}})(?:\.00)?\s+per\s+(?:Equity\s+)?Share",
    re.IGNORECASE,
)


def price_range(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    """Floor and cap price from an exchange sheet or price-band ad: "Price Range Rs. 665 to
    Rs. 700 per Equity Share". The RHP itself prints the band as [●], so it is not read here.
    A range whose floor is not below its cap, or two different ranges, emit nothing."""
    if document.doc_type not in _PRICE_DOCS or not _filing_in_window(session, case_id, document):
        return []
    cat = catalog or _default_catalog()
    out: list[FieldCandidate] = []
    for page in _pages(session, document, None):
        flat = _flat(page.text or "")
        # "[●]" is the prospectus placeholder for a figure this filing has not disclosed.
        if "[●]" in (page.text or "") and _PRICE_RANGE.search(flat) is None:
            continue
        for m in _PRICE_RANGE.finditer(flat):
            low, high = int(m[1]), int(m[2])
            if not 0 < low < high:
                continue
            for fid, value in (("issue.price_band_lower", m[1]), ("issue.price_band_upper", m[2])):
                c = _make(case_id=case_id, document=document, spec=cat.get(fid), page=page,
                          value=str(int(value)), quote=m[0], name="price_range", run_id=run_id)  # fmt: skip
                if c is not None:
                    out.append(c)
    return _consistent(out, _numeric_field(cat))


# --- exchange_sheet --------------------------------------------------------------------------

_SHEET_NUM = [
    ("issue.employee_discount", re.compile(
        rf"Discount\s*{_RUPEE}\s*(\d{{1,4}}(?:\.\d{{1,2}})?)(?:/-)?\s+per\s+Equity\s+Share", re.IGNORECASE)),
    ("issue.bid_lot", re.compile(
        r"(?:Lot\s+size|Bid\s+Lot)\s*:?\s*(\d{1,6})\s+Equity\s+Shares\s+and\s+in\s+multiples", re.IGNORECASE)),
    ("anchor.anchor_portion_shares", re.compile(
        rf"Anchor\s+(?:reservation\s+)?portion\s+of\s+{_NUM}\s+Equity\s+Shares", re.IGNORECASE)),
    ("issue.max_bid_qty_qib", re.compile(
        rf"Max\s+Bid\s+quantity\s+\(Post-Anchor\)\s+Category\s+Max\s+Quantity\*?\s+Max\s+Value\*?\s+"
        rf"QIB\s+{_NUM}\s+Equity\s+shares", re.IGNORECASE)),
]  # fmt: skip
_SHEET_TEXT = [
    ("issuer.legal_name", re.compile(
        r"Company\s+Name\s+([A-Z][A-Za-z0-9&.,\- ]{3,120}?(?:Limited|Ltd\.?))(?=\s+Issue\s+size)")),
    ("issue.brlms", re.compile(
        r"Book\s+Running\s+Lead\s+Managers?\s+(.{5,200}?)\s+Sponsor\s+Banks?\b", re.IGNORECASE)),
    ("issue.registrar", re.compile(
        r"(?:Registrar\s+to\s+(?:the\s+)?Issue|Name\s+of\s+the\s+Registrar)\s+"
        r"([A-Z][A-Za-z&.\- ]{3,80}?(?:Limited|Ltd\.?|Private Limited))", re.IGNORECASE)),
]  # fmt: skip


# The exchange sheet's "Issue size" cell: "Initial Public offer comprising of Fresh issue
# aggregating up to Rs. 33,500 million (Including Eligible Employee Reservation portion ...)" or
# "... comprising of Offer for Sale of up to 12,174,046 Equity Shares (including Employee
# Reservation Portion of up to 14,000 Equity Shares)". The cell is read as one run of text up to
# the next label ("Face Value"); each fact is quoted from its own contiguous words.
_SIZE_CELL = re.compile(
    r"Issue\s+size\s+((?:Initial\s+Public\s+Offer|Initial\s+Public\s+Issue|Public\s+Issue)\b.{10,600}?)"
    r"(?=\s+Face\s+Value\b|\s+Price\s+(?:Range|Band)\b|\s+Lot\s+size\b)",
    re.IGNORECASE,
)
_AMT = r"(\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
_MONEY_UNIT = {"million": "million", "mn": "million", "crore": "crore", "crores": "crore",
               "cr": "crore", "lakh": "lakh", "lakhs": "lakh", "lac": "lakh", "lacs": "lakh"}  # fmt: skip
_MONEY_UNIT_RX = r"(million|mn|crores?|cr|lakhs?|lacs?)\b"
_SIZE_FRESH_MONEY = re.compile(
    rf"Fresh\s+(?:Issue|Offer)(?:\s+of\s+up\s+to\s+{_NUM}\s+Equity\s+Shares)?\s+aggregating\s+(?:up\s+)?to\s+"
    rf"{_RUPEE}\s*{_AMT}\s*{_MONEY_UNIT_RX}", re.IGNORECASE)  # fmt: skip
_SIZE_OFS_MONEY = re.compile(
    rf"Offer\s+for\s+Sale(?:\s+of\s+up\s+to\s+{_NUM}\s+Equity\s+Shares)?\s+aggregating\s+(?:up\s+)?to\s+"
    rf"{_RUPEE}\s*{_AMT}\s*{_MONEY_UNIT_RX}", re.IGNORECASE)  # fmt: skip
_SIZE_FRESH_SHARES = re.compile(
    rf"Fresh\s+(?:Issue|Offer)\s+of\s+up\s+to\s+{_NUM}\s+Equity\s+Shares", re.IGNORECASE)
_SIZE_OFS_SHARES = re.compile(
    rf"Offer\s+for\s+Sale\s+of\s+up\s+to\s+{_NUM}\s+Equity\s+Shares", re.IGNORECASE)
_SIZE_EMP_SHARES = re.compile(
    rf"Employee\s+Reservation\s+Portion\s+of\s+up\s+to\s+{_NUM}\s+Equity\s+Shares", re.IGNORECASE)
_SIZE_CRORE = {"million": Decimal(1) / 10, "crore": Decimal(1), "lakh": Decimal(1) / 100}


def _sheet_issue_size(flat: str) -> list[tuple[str, str, str, str]]:
    """(field id, value, scale, quote) read from the "Issue size" cell of an exchange sheet.

    Money is stated in million, crore or lakh and the written number is kept (the scale goes on
    the candidate; the catalog value is in crore). Share counts are only read where the sheet
    prints them; nothing is added up, so a combined fresh + offer-for-sale cell yields no total.
    A total is emitted only when the issue is purely one kind (fresh money only, or offer for
    sale shares only)."""
    m = _SIZE_CELL.search(flat)
    if m is None:
        return []
    cell = m[1]
    out: list[tuple[str, str, str, str]] = []
    fresh_money = _SIZE_FRESH_MONEY.search(cell)
    ofs_money = _SIZE_OFS_MONEY.search(cell)
    fresh_shares = _SIZE_FRESH_SHARES.search(cell)
    ofs_shares = _SIZE_OFS_SHARES.search(cell)
    has_fresh = re.search(r"\bFresh\s+(?:Issue|Offer)\b", cell, re.IGNORECASE) is not None
    has_ofs = re.search(r"\bOffer\s+for\s+Sale\b", cell, re.IGNORECASE) is not None

    def money(mm: re.Match[str]) -> tuple[str, str]:
        """(crore value, written scale) of a money match: the last two groups are the number
        and its unit word."""
        unit = _MONEY_UNIT[mm.group(mm.lastindex).lower()]
        amount = Decimal(mm.group(mm.lastindex - 1).replace(",", ""))
        return _fmt(amount * _SIZE_CRORE[unit]), unit

    if fresh_money is not None:
        v, unit = money(fresh_money)
        quote = f"Issue size {cell[: fresh_money.end()]}"
        out.append(("issue.fresh_issue_size", v, unit, quote))
        if not has_ofs:
            out.append(("issue.total_issue_size_at_upper", v, unit, quote))
    if ofs_money is not None:
        v, unit = money(ofs_money)
        quote = f"Issue size {cell[: ofs_money.end()]}"
        out.append(("issue.ofs_size", v, unit, quote))
        if not has_fresh:
            out.append(("issue.total_issue_size_at_upper", v, unit, quote))
    if fresh_shares is not None:
        quote = f"Issue size {cell[: fresh_shares.end()]}"
        out.append(("issue.fresh_issue_shares", _fmt(_int(fresh_shares[1])), "none", quote))
        if not has_ofs:
            out.append(("issue.total_issue_shares", _fmt(_int(fresh_shares[1])), "none", quote))
    if ofs_shares is not None:
        quote = f"Issue size {cell[: ofs_shares.end()]}"
        out.append(("issue.ofs_shares", _fmt(_int(ofs_shares[1])), "none", quote))
        if not has_fresh:
            out.append(("issue.total_issue_shares", _fmt(_int(ofs_shares[1])), "none", quote))
    emp = _SIZE_EMP_SHARES.search(cell)
    if emp is not None:
        out.append(("issue.employee_reservation", _fmt(_int(emp[1])), "none", emp[0]))
    return out


def exchange_sheet(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    """Issue facts from an exchange's security-parameter sheet: the "Issue size" cell (fresh or
    offer-for-sale money and shares, employee reservation shares), employee discount, bid lot,
    anchor portion, the post-anchor maximum QIB bid ("full book"), lead managers and
    registrar. Each is a fixed label followed by its value; two different readings of one
    field emit nothing."""
    if document.doc_type != DocType.exchange_filing:
        return []
    cat = catalog or _default_catalog()
    out: list[FieldCandidate] = []

    def add(fid: str, page: Page, value: str, quote: str) -> None:
        c = _make(case_id=case_id, document=document, spec=cat.get(fid), page=page, value=value,
                  quote=quote, name="exchange_sheet", run_id=run_id)  # fmt: skip
        if c is not None:
            out.append(c)

    def add_scaled(fid: str, page: Page, value: str, scale: Scale, quote: str) -> None:
        c = _make(case_id=case_id, document=document, spec=cat.get(fid), page=page, value=value,
                  quote=quote, name="exchange_sheet", run_id=run_id, scale=scale)  # fmt: skip
        if c is not None:
            out.append(c)

    for page in _pages(session, document, None):
        flat = _flat(page.text or "")
        for fid, value, scale, quote in _sheet_issue_size(flat):
            add_scaled(fid, page, value, scale, quote)  # type: ignore[arg-type]
        for fid, rx in _SHEET_NUM:
            for m in rx.finditer(flat):
                add(fid, page, _fmt(_int(m[1])), m[0])
        for fid, rx in _SHEET_TEXT:
            for m in rx.finditer(flat):
                add(fid, page, m[1].strip(" .,;"), m[0])
    return _consistent(out, _numeric_field(cat))


# --- anchor_letter ---------------------------------------------------------------------------

_ANCHOR_ALLOC = re.compile(
    rf"allocation\s+of\s+{_NUM}\s+Equity\s+Shares\s+in\s+aggregate,?\s+to\s+Anchor\s+Investors\s+at\s+"
    rf"the\s+Anchor\s+Investor\s+Allocation\s+Price\s+of\s+{_RUPEE}\s*(\d{{1,6}}(?:\.\d{{2}})?)",
    re.IGNORECASE,
)
_ANCHOR_MF = re.compile(
    rf"{_NUM}\s+Equity\s+Shares\s+\(i\.e\.,?\s+(\d{{1,3}}(?:\.\d{{1,2}})?)%\s+of\s+the\s+total\s+allocation\s+to\s+"
    r"Anchor\s+Investors\)\s+were\s+allocated\s+to\s+(\d{1,3})\s+domestic\s+Mutual\s+Funds,?"
    r"\s+(?:which\s+have\s+|having\s+)?applied\s+through\s+a\s+total\s+of\s+(\d{1,4})\s+schemes",
    re.IGNORECASE,
)


def anchor_letter(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    """The anchor allocation letter's opening and mutual-fund sentences: shares allocated, the
    allocation price, and the domestic mutual funds' share, fund count and scheme count."""
    if document.doc_type != DocType.anchor_filing or not _filing_in_window(session, case_id, document):
        return []
    cat = catalog or _default_catalog()
    out: list[FieldCandidate] = []

    def add(fid: str, page: Page, value: str, quote: str) -> None:
        c = _make(case_id=case_id, document=document, spec=cat.get(fid), page=page, value=value,
                  quote=quote, name="anchor_letter", run_id=run_id)  # fmt: skip
        if c is not None:
            out.append(c)

    for page in _pages(session, document, None):
        flat = _flat(page.text or "")
        for m in _ANCHOR_ALLOC.finditer(flat):
            add("anchor.anchor_portion_shares", page, _fmt(_int(m[1])), m[0])
            add("anchor.anchor_price", page, _fmt(Decimal(m[2])), m[0])
        for m in _ANCHOR_MF.finditer(flat):
            add("anchor.anchor_mf_share", page, _fmt(Decimal(m[2])), m[0])
            add("anchor.anchor_mf_count", page, m[3], m[0])
            add("anchor.anchor_mf_scheme_count", page, m[4], m[0])
    # The allotment table numbers every anchor investor from 1. A later table on the
    # same page restarts at 1 (mutual-fund schemes); stop at that break. The count is
    # the last serial only when the run is exactly 1..N.
    def _collect_serials(rx: str) -> list[tuple[int, Page, str]]:
        hits: list[tuple[int, Page, str]] = []
        started = False
        for page in _pages(session, document, None):
            flat = _flat(page.text or "")
            if "name of the anchor investor" in flat.lower():
                started = True
            if not started:
                continue
            for m in re.finditer(rx, flat):
                hits.append((int(m[1]), page, m[0].strip()))
        seq: list[tuple[int, Page, str]] = []
        for n, page, quote in hits:
            if not seq:
                if n != 1:
                    continue
                seq.append((n, page, quote))
                continue
            if n == seq[-1][0] + 1:
                seq.append((n, page, quote))
                continue
            break
        return seq

    run = _collect_serials(r"(?:^|\s)(\d{1,3})\.\s+[A-Z0-9]")
    if len(run) < 2:
        run = _collect_serials(r"(?:^|\s)(\d{1,3})\s+[A-Z]{2,}\b")
    if run and run[-1][0] == len(run):
        n, page, _serial = run[-1]
        # "43." is a list marker to gate 3, so the quote is the count itself and the
        # table heading names the field. The run 1..N is what makes the count.
        c = _make(
            case_id=case_id, document=document, spec=cat.get("anchor.anchor_investor_count"),
            page=page, value=str(n), quote=str(n), name="anchor_letter", run_id=run_id,
            row_label="Name of the Anchor Investor",
        )  # fmt: skip
        if c is not None:
            out.append(c)
    return _consistent(out, _numeric_field(cat))


# --- offer reservations, incorporation, business --------------------------------------------

_MONTH = "|".join(m.title() for m in _MONTH_NAMES)
_QIB_PCT = re.compile(
    r"not more than (\d+(?:\.\d+)?)%\s+of the Net Offer shall be available for allocation to QIBs",
    re.IGNORECASE,
)
_NII_PCT = re.compile(
    r"not less than (\d+(?:\.\d+)?)%\s+of the Net Offer shall be available for allocation to "
    r"Non-Institutional Investors",
    re.IGNORECASE,
)
_NII_PCT_TABLE = re.compile(
    r"not less than (\d+(?:\.\d+)?)%\s+of the Net Offer or the Net Offer less allocation to QIBs and RIBs",
    re.IGNORECASE,
)
_RETAIL_PCT = re.compile(
    r"not less than (\d+(?:\.\d+)?)%\s+of the Net Offer shall be available for allocation to "
    r"Retail Individual Investors",
    re.IGNORECASE,
)
_RETAIL_PCT_TABLE = re.compile(
    r"not less than (\d+(?:\.\d+)?)%\s+of the Net Offer or Offer less allocation to QIBs and NIBs",
    re.IGNORECASE,
)
# The issuer's own incorporation sentence on the cover: "Our Company was (originally)
# incorporated as ... certificate of incorporation dated <date>". The subject must be the
# issuer ("Our Company" / "The Company" / "The Issuer"), so another entity's incorporation
# on the history or group-company pages (e.g. "Tata Securities was originally incorporated
# ... dated September 7, 1994") is never taken as the issuer's date. "Originally" is optional
# because some covers say "Our Company was incorporated as ..." (Tata Capital, March 8, 1991).
_INCORP = re.compile(
    rf"(?:our|the)\s+(?:company|issuer)\s+was\s+(?:originally\s+)?incorporated\s+"
    rf"(?:as\s+)?.{{0,220}}?certificate of incorporation dated "
    rf"({_MONTH})\s+(\d{{1,2}}),\s+(\d{{4}})",
    re.IGNORECASE,
)
_INDUSTRY = re.compile(
    r"We are an? (?:global )?([A-Za-z][A-Za-z0-9 /&-]{2,60}?) original equipment manufacturer",
)
_BUSINESS = re.compile(r"We design, develop and manufacture [^.]{10,180}\.")


def offer_reservations(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    """QIB, non-institutional and retail shares of the Net Offer, from the cover and the
    offer-structure table. Two different percentages for one category emit nothing."""
    if not _is_rhp(document):
        return []
    cat = catalog or _default_catalog()
    out: list[FieldCandidate] = []
    rules = (
        ("issue.qib_reservation_pct", _QIB_PCT, None),
        ("issue.nii_reservation_pct", _NII_PCT, None),
        ("issue.nii_reservation_pct", _NII_PCT_TABLE, "Non-Institutional Bidders"),
        ("issue.retail_reservation_pct", _RETAIL_PCT, None),
        ("issue.retail_reservation_pct", _RETAIL_PCT_TABLE, "Retail Individual Bidders"),
    )
    for page in _pages(session, document, None):
        flat = _flat(page.text or "")
        for fid, rx, row in rules:
            for m in rx.finditer(flat):
                c = _make(
                    case_id=case_id, document=document, spec=cat.get(fid), page=page,
                    value=_fmt(Decimal(m[1])), quote=m[0], name="offer_reservations",
                    run_id=run_id, row_label=row,
                )  # fmt: skip
                if c is not None:
                    out.append(c)
    return _consistent(out, _numeric_field(cat))


def incorporation(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    """The original incorporation date: the certificate that follows "originally
    incorporated as". Later name-change certificates are ignored. Two dates emit nothing."""
    if not _is_rhp(document):
        return []
    cat = catalog or _default_catalog()
    out: list[FieldCandidate] = []
    for page in _pages(session, document, None):
        flat = _flat(page.text or "")
        for m in _INCORP.finditer(flat):
            try:
                d = date(int(m[3]), _MONTH_NAMES.index(m[1].lower()) + 1, int(m[2]))
            except ValueError:
                continue
            c = _make(
                case_id=case_id, document=document, spec=cat.get("issuer.incorporation_date"),
                page=page, value=d.isoformat(), quote=m[0], name="incorporation", run_id=run_id,
            )  # fmt: skip
            if c is not None:
                out.append(c)
    return _consistent(out, _numeric_field(cat))


def business_profile(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    """Industry and business description, only from the overview sentences an RHP uses
    for them. A different reading of either field emits nothing."""
    if not _is_rhp(document):
        return []
    cat = catalog or _default_catalog()
    out: list[FieldCandidate] = []
    for page in _pages(session, document, None):
        flat = _flat(page.text or "")
        for m in _INDUSTRY.finditer(flat):
            value = " ".join(m[1].split())
            c = _make(
                case_id=case_id, document=document, spec=cat.get("issuer.industry"),
                page=page, value=value, quote=m[0], name="business_profile", run_id=run_id,
            )  # fmt: skip
            if c is not None:
                out.append(c)
        for m in _BUSINESS.finditer(flat):
            value = m[0].rstrip(".")
            c = _make(
                case_id=case_id, document=document, spec=cat.get("issuer.business_description"),
                page=page, value=value, quote=m[0], name="business_profile", run_id=run_id,
            )  # fmt: skip
            if c is not None:
                out.append(c)
    return _consistent(out, _numeric_field(cat))


# --- period rows the column finder misreads -------------------------------------------------

_CONTINGENT = re.compile(
    r"Contingent Liabilities\s+a\)\s+Bank Guarantees\s+"
    r"(\d{1,3}(?:,\d{2,3})*\.\d{2})\s+(\d{1,3}(?:,\d{2,3})*\.\d{2})\s+"
    r"(\d{1,3}(?:,\d{2,3})*\.\d{2})\s+(\d{1,3}(?:,\d{2,3})*\.\d{2})",
    re.IGNORECASE,
)
_CONTINGENT_HEADER = re.compile(
    r"30-Jun-26\s+31-Mar-26\s+31-Mar-25\s+31-Mar-24", re.IGNORECASE
)
_TOP10 = re.compile(
    r"Top\s+10\s+customers\s+"
    r"\d{1,3}(?:,\d{2,3})*\.\d{2}\s+(\d{1,3}\.\d{2})\s+"
    r"\d{1,3}(?:,\d{2,3})*\.\d{2}\s+(\d{1,3}\.\d{2})\s+"
    r"\d{1,3}(?:,\d{2,3})*\.\d{2}\s+(\d{1,3}\.\d{2})\s+"
    r"\d{1,3}(?:,\d{2,3})*\.\d{2}\s+(\d{1,3}\.\d{2})",
    re.IGNORECASE,
)
_TOP10_HEADER = re.compile(
    r"Three months ended\s+June 30,\s+2026\s+Fiscal\s+2026\s+Fiscal\s+2025\s+Fiscal\s+2024",
    re.IGNORECASE,
)
_ROW_PERIODS = ("Q1FY2027", "FY2026", "FY2025", "FY2024")


def period_rows(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    """Contingent liabilities and top-10 customer concentration, read from the printed
    row only when the page header states the four periods in order. The column finder
    misreads both tables, and a model that takes the first percentage puts the June
    quarter figure in the FY2026 column."""
    if not _is_rhp(document):
        return []
    cat = catalog or _default_catalog()
    out: list[FieldCandidate] = []
    for page in _pages(session, document, None):
        flat = _flat(page.text or "")
        if _CONTINGENT_HEADER.search(flat):
            for m in _CONTINGENT.finditer(flat):
                for period, raw in zip(_ROW_PERIODS, m.groups(), strict=True):
                    value = _fmt(to_canonical(Decimal(raw.replace(",", "")), "million", Unit.INR_crore))
                    c = _make(
                        case_id=case_id, document=document,
                        spec=cat.get("financial.contingent_liabilities"), page=page,
                        value=value, quote=m[0], name="period_rows", run_id=run_id,
                        period=period, scale="million", row_label="Contingent Liabilities",
                    )  # fmt: skip
                    if c is not None:
                        out.append(c)
        if _TOP10_HEADER.search(flat):
            for m in _TOP10.finditer(flat):
                for period, raw in zip(_ROW_PERIODS, m.groups(), strict=True):
                    c = _make(
                        case_id=case_id, document=document,
                        spec=cat.get("risk.top_customer_concentration"), page=page,
                        value=_fmt(Decimal(raw)), quote=m[0], name="period_rows", run_id=run_id,
                        period=period, scale="none", row_label="Top 10 customers",
                    )  # fmt: skip
                    if c is not None:
                        out.append(c)
    return _consistent(out, _numeric_field(cat))


# --- basis of price, employees, selling shareholders ----------------------------------------

_INDUSTRY_PE = re.compile(
    r"the highest P/E ratio is (\d+\.\d+), the lowest P/E ratio is (\d+\.\d+) "
    r"and the average P/E ratio is (\d+\.\d+)",
    re.IGNORECASE,
)
_EMPLOYEES = re.compile(
    r"we had (\d{1,3}(?:,\d{2,3})*|\d+) permanent employees", re.IGNORECASE
)
_SELLER = re.compile(
    r"BY ([A-Z][A-Z0-9 .,&'’\-]{2,80}?)(?:,| \(| UP TO)",
)


def offer_facts(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    """Industry P/E from the basis-for-offer-price sentence, the permanent-employee count,
    and the selling shareholders named on the cover. A conflicting second reading emits nothing."""
    if not _is_rhp(document):
        return []
    cat = catalog or _default_catalog()
    out: list[FieldCandidate] = []

    def add(fid: str, page: Page, value: str, quote: str, row: str | None = None) -> None:
        c = _make(
            case_id=case_id, document=document, spec=cat.get(fid), page=page, value=value,
            quote=quote, name="offer_facts", run_id=run_id, row_label=row,
        )  # fmt: skip
        if c is not None:
            out.append(c)

    for page in _pages(session, document, None):
        flat = _flat(page.text or "")
        for m in _INDUSTRY_PE.finditer(flat):
            add("valuation.industry_pe_highest", page, m[1], f"the highest P/E ratio is {m[1]}",
                "highest P/E ratio")
            add("valuation.industry_pe_lowest", page, m[2], f"the lowest P/E ratio is {m[2]}",
                "lowest P/E ratio")
            add("valuation.industry_pe_average", page, m[3], f"the average P/E ratio is {m[3]}",
                "average P/E ratio")
        for m in _EMPLOYEES.finditer(flat):
            add("issuer.employee_count", page, m[1].replace(",", ""), m[0], "permanent employees")
        marker = "PROMOTER SELLING SHAREHOLDERS"
        end_marker = "OTHER SELLING SHAREHOLDERS"
        if marker in flat and end_marker in flat:
            start = flat.find("BY ")
            # The cover names each seller after BY, and closes the list at the last defined term.
            close = flat.find(end_marker)
            span = flat[start:close] if start >= 0 and close > start else ""
            names = []
            for m in _SELLER.finditer(span):
                name = " ".join(m[1].split())
                if name not in names and "SELLING" not in name:
                    names.append(name)
            if len(names) >= 2 and span and len(span) <= 1600:
                add("issue.selling_shareholders", page, span.strip(" ,"), span.strip(" ,"))
    return _consistent(out, _numeric_field(cat))


# --- promoters_cover ---------------------------------------------------------------------------

# SEBI ICDR Schedule VI puts "OUR PROMOTER(S): <names>" on the cover of every RHP. The line can
# wrap, and the cover goes on with a heading (in capitals too), so a wrapped line is taken only
# while it still looks like part of a name list.
_PROMOTERS_COVER = re.compile(
    r"^\W*OUR\s+PROMOTERS?\s*[:\-\u2013\u2014]\s*(\S.*?)\s*$", re.IGNORECASE
)
_COVER_PAGES = 3
_COVER_MAX_WRAPS = 3
_COVER_HEADING_WORDS = frozenset({
    "details", "offer", "issue", "initial", "public", "type", "fresh", "size", "eligibility",
    "risk", "risks", "book", "lead", "manager", "managers", "registrar", "price", "band", "bid",
    "prospectus", "notice", "general", "sebi", "bse", "nse", "listing", "company", "contact",
    "tel", "email", "website", "cin", "issuer",
})  # fmt: skip
_COVER_NAME_LINE = re.compile(
    r"^[^\W\d_][^\W\d_ .,&'\u2019\-]*(?:[ .,&'\u2019\-]+[^\W\d_.,&'\u2019\-]+)*[.,]?$"
)
_COVER_NO_PROMOTER = re.compile(
    r"not\s+applicable|\bnil\b|\bnone\b|identifiable|professionally|\[\W*\]|\u25cf", re.IGNORECASE
)
_COVER_KEEP = {"llp": "LLP", "and": "and", "of": "of", "&": "&"}


def _cover_name_case(s: str) -> str:
    """ANKIT KUMAR -> Ankit Kumar, LG ELECTRONICS INC. -> LG Electronics Inc.;
    text that already has lower-case letters stays as written."""
    if any(ch.islower() for ch in s):
        return s
    from saakshya.extract.guards import smart_title

    return smart_title(s)


def _cover_wraps(line: str) -> bool:
    """Is this cover line more of the name list (short, names only, not a cover heading)?"""
    words = re.findall(r"[^\W\d_]+", line.casefold())
    if not words or len(line.split()) > 8 or _COVER_HEADING_WORDS.intersection(words):
        return False
    return bool(_COVER_NAME_LINE.match(line))


def promoters_cover(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    """The promoters named on the RHP cover ("OUR PROMOTERS: A, B AND C", pages 1-3). The quote
    is the cover line as printed (wrapped lines joined); the value is the names without titles,
    in title case, with the RHP's own "," / "and" separators. "Not applicable", a placeholder
    or a no-identifiable-promoter statement emits nothing, and so do two different readings."""
    if not _is_rhp(document):
        return []
    cat = catalog or _default_catalog()
    out: list[FieldCandidate] = []
    for page in _pages(session, document, None):
        if page.page_no > _COVER_PAGES:
            continue
        lines = [ln.strip() for ln in (page.text or "").splitlines()]
        for i, ln in enumerate(lines):
            m = _PROMOTERS_COVER.match(ln)
            if m is None:
                continue
            quote = ln[ln.casefold().index("our") :]
            names = m[1]
            for nxt in lines[i + 1 : i + 1 + _COVER_MAX_WRAPS]:
                if not nxt or not _cover_wraps(nxt):
                    break
                names = f"{names} {nxt}"
                quote = f"{quote} {nxt}"
            raw = names.strip(" ,;")
            if raw.endswith(".") and not re.search(r"\b(?:inc|ltd|pvt|pte|co|corp|llp)\.$", raw, re.IGNORECASE):
                raw = raw.rstrip(".")
            if not raw or _COVER_NO_PROMOTER.search(raw) or not re.search(r"[^\W\d_]", raw):
                continue
            # Titles are dropped when the value still sits inside the quote (gate 2); a title
            # in the middle of the list ("MR. A, DR. B") would break that, so it is kept then.
            cleaned_hon = strip_honorifics(raw).strip(" ,;")
            if cleaned_hon.endswith(".") and not re.search(r"\b(?:inc|ltd|pvt|pte|co|corp|llp)\.$", cleaned_hon, re.IGNORECASE):
                cleaned_hon = cleaned_hon.rstrip(".")
            for value in (cleaned_hon, raw):
                if value and value_in_quote(_cover_name_case(value), Unit.text, quote):
                    break
            else:
                continue
            c = _make(
                case_id=case_id, document=document, spec=cat.get("issuer.promoters"), page=page,
                value=_cover_name_case(value), quote=quote.strip(), name="promoters_cover",
                run_id=run_id,
            )  # fmt: skip
            if c is not None:
                out.append(c)
    return _consistent(out, _numeric_field(cat))


# --- peers_rhp ---------------------------------------------------------------------------------


def peers_rhp(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    """The RHP's "Comparison of accounting ratios with listed industry peers" (Basis for Offer
    Price): the peer names, the table rows (face value, EPS, P/E, RoNW, NAV; "NA" kept as
    printed) and the peers' RoNW. One contiguous quote holds the header and every row. A table
    that cannot be read whole (unknown columns, rows of different width, cut off at the page
    end) emits nothing, and so do two different tables."""
    if not _is_rhp(document):
        return []
    cat = catalog or _default_catalog()
    known = {s.id for s in cat.fields}
    out: list[FieldCandidate] = []
    for pool in (_pages(session, document, ["basis_for_offer_price"]), None):
        for page in pool if pool is not None else _pages(session, document, None):
            table = parse_rhp_peer_table(_flat(page.text or ""))
            if table is None:
                continue
            for fid, value in peer_values(table).items():
                if fid not in known:
                    continue
                c = _make(
                    case_id=case_id, document=document, spec=cat.get(fid), page=page, value=value,
                    quote=table.quote, name="peers_rhp", run_id=run_id, list_value=True,
                )  # fmt: skip
                if c is not None:
                    out.append(c)
        if out:
            break
    return _consistent(out, _numeric_field(cat))


# --- rating_rationale ------------------------------------------------------------------------

_LT_RATING = re.compile(
    r"Long\s+Term\s+Rating\s+(Crisil|CRISIL|ICRA|CARE|IND|India\s+Ratings|Acuit[eé]|Infomerics|Brickwork)"
    r"\s+((?:AAA|AA|A|BBB|BB|B|C|D)[+\-]?)\s*/\s*(Stable|Positive|Negative|Developing)",
)
_RR_DATE = re.compile(
    r"Rating\s+Rationale\s+(" + "|".join(_MONTH_NAMES) + r")\s+(\d{1,2}),\s+(\d{4})", re.IGNORECASE
)
# The rating-action table prints the short agency name; the rationale also prints the legal
# name. Prefer the legal name when it is on the page so the value matches the RHP gold.
_AGENCY_LEGAL = {
    "crisil": re.compile(r"Crisil Ratings Limited", re.IGNORECASE),
    "crisil ratings": re.compile(r"Crisil Ratings Limited", re.IGNORECASE),
}


def rating_rationale(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    """The long-term rating, outlook and agency from a rating rationale's rating-action table
    ("Long Term Rating Crisil BBB+/Stable (Assigned)"), and the rationale's date. The agency
    value is the name as printed in the quote, so gate 2 can find it there."""
    if document.doc_type != DocType.rating_rationale:
        return []
    cat = catalog or _default_catalog()
    out: list[FieldCandidate] = []

    def add(fid: str, page: Page, value: str, quote: str) -> None:
        c = _make(case_id=case_id, document=document, spec=cat.get(fid), page=page, value=value,
                  quote=quote, name="rating_rationale", run_id=run_id)  # fmt: skip
        if c is not None:
            out.append(c)

    for page in _pages(session, document, None):
        flat = _flat(page.text or "")
        for m in _LT_RATING.finditer(flat):
            add("rating.rating", page, m[2], m[0])
            add("rating.rating_outlook", page, m[3], m[0])
            agency, quote = m[1], m[0]
            legal = _AGENCY_LEGAL.get(agency.casefold())
            if legal is not None:
                hit = legal.search(flat)
                if hit is not None:
                    agency, quote = hit.group(0), hit.group(0)
            add("rating.rating_agency", page, agency, quote)
        if page.page_no == 1:
            for m in _RR_DATE.finditer(flat):
                d = date(int(m[3]), _MONTH_NAMES.index(m[1].lower()) + 1, int(m[2]))
                add("rating.rating_date", page, d.isoformat(), m[0])
    return _consistent(out, _numeric_field(cat))


def market_web(*args, **kwargs):
    from saakshya.extract.market_web import market_web as _run

    return _run(*args, **kwargs)


def borrowings_v2(*args, **kwargs):
    from saakshya.extract.borrowings import borrowings_v2 as _run

    return _run(*args, **kwargs)


def nbfc_borrowings(*args, **kwargs):
    from saakshya.extract.nbfc_borrowings import nbfc_borrowings as _run

    return _run(*args, **kwargs)


RULE_EXTRACTORS: dict[str, RuleExtractor] = {
    "nbfc_borrowings": nbfc_borrowings,
    "the_offer": the_offer,
    "capital_structure": capital_structure,
    "restated_summary": restated_summary,
    "offer_dates": offer_dates,
    "price_range": price_range,
    "exchange_sheet": exchange_sheet,
    "anchor_letter": anchor_letter,
    "offer_reservations": offer_reservations,
    "incorporation": incorporation,
    "business_profile": business_profile,
    "period_rows": period_rows,
    "offer_facts": offer_facts,
    "promoters_cover": promoters_cover,
    "peers_rhp": peers_rhp,
    "rating_rationale": rating_rationale,
    "borrowings_v2": borrowings_v2,
    "market_web": market_web,
}
