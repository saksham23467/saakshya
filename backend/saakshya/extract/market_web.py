"""Rule extractor for market snapshots saved from the web (Chittorgarh, InvestorGain, NSE).

Reads the .html / .json snapshots (the PDF snapshots go through the LLM extractor as before).
Each value is a fixed label followed by its value on the page, quoted exactly as the page prints
it; two different readings of one field emit nothing. These pages are rank 5 in the source
hierarchy, so an RHP or exchange-filing value always outranks them.

Provisional web values: the tentative allotment and listing dates, the registrar, the market
capitalisation at the offer price and the issue size (the fields in saakshya.verify.provisional)
are read only from a page whose own host is one of the bank-allow-listed market sites, and only
ever as a fallback: scoring sets them aside when an RHP or exchange value exists, caps them at
REVIEW, and the IC note prints them with an "(est., unverified)" / "(tentative, web)" qualifier.

Peer comparison (names, P/E, EPS, RoNW, NAV): an allow-listed page's peer block fills the peer
fields only when the case's RHP does not give them (see _web_peers); the RHP stays authoritative.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from saakshya.catalog import FieldCatalog
from saakshya.domain import DocType
from saakshya.extract.peers import parse_pipe_peer_table, parse_web_peer_table, peer_values
from saakshya.extract.rules import _consistent, _default_catalog, _fmt, _make, _numeric_field, _pages
from saakshya.models import Document, FieldCandidate, Page
from saakshya.verify.gates import Scale
from saakshya.verify.provisional import PROVISIONAL_FIELDS

_R = r"(?:₹|Rs\.?)\s?"
_N = r"(\d[\d,]*(?:\.\d+)?)"
_MON = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_DMY = r"(\d{1,2})[ -]([A-Za-z]{3})[a-z]*[ -](\d{4})"  # 15 Oct 2026, 15-Oct-2026
_MDY = r"([A-Za-z]{3})[a-z]* (\d{1,2}), (\d{4})"  # Oct 14, 2026
_WD = r"(?:[A-Za-z]{3}, )?"


def _num(s: str) -> str:
    return _fmt(Decimal(s.replace(",", "")))


def _d(day: str, mon: str, year: str) -> str | None:
    try:
        return date(int(year), _MON.index(mon.lower()[:3]) + 1, int(day)).isoformat()
    except ValueError:
        return None


# (field, regex, how to read the match) -- value readers return (value, scale) or None
def _two(fid_lo: str, fid_hi: str):
    return lambda m: [(fid_lo, _num(m[1]), "none"), (fid_hi, _num(m[2]), "none")]


def _one(fid: str, scale: Scale = "none"):
    return lambda m: [(fid, _num(m[1]), scale)]


def _dmy(fid: str):
    return lambda m: [(fid, _d(m[1], m[2], m[3]), "none")]


def _mdy(fid: str):
    return lambda m: [(fid, _d(m[2], m[1], m[3]), "none")]


def _exchanges(m: re.Match[str]):
    found = sorted({x.upper() for x in re.findall(r"BSE|NSE", m[1], re.IGNORECASE)})
    return [("issuer.listing_exchanges", ", ".join(found), "none")] if found else []


_RULES = [
    # --- issue terms (Chittorgarh "IPO Details", NSE issue information) ---
    (re.compile(rf"Price (?:Band|Range):?\s*{_R}{_N}\s*to\s*{_R}{_N}", re.I),
     _two("issue.price_band_lower", "issue.price_band_upper")),
    (re.compile(r"Lot Size " + _N + r" Shares", re.I), _one("issue.bid_lot")),
    (re.compile(r"Bid Lot: " + _N + r" Equity Shares", re.I), _one("issue.bid_lot")),
    (re.compile(rf"Face Value:?\s*{_R}{_N}\s+per\s+(?:Equity\s+)?share", re.I), _one("issue.face_value")),
    (re.compile(r"Listing At ((?:BSE|NSE)(?:, (?:BSE|NSE))?)\b"), _exchanges),
    (re.compile(rf"Employee Discount {_R}{_N}", re.I), _one("issue.employee_discount")),
    (re.compile(rf"Market Cap at Offer Price \| {_R}{_N} Cr", re.I), _one("issue.market_capitalisation_at_upper", "crore")),
    (re.compile(rf"Issue Size {_R}{_N} Cr {_N} shares", re.I),
     lambda m: [("issue.total_issue_size_at_upper", _num(m[1]), "crore"), ("issue.total_issue_shares", _num(m[2]), "none")]),
    (re.compile(rf"Offer for Sale {_N} shares of {_R}\d+ \(agg\. up to {_R}{_N} Cr\)", re.I),
     lambda m: [("issue.ofs_shares", _num(m[1]), "none"), ("issue.ofs_size", _num(m[2]), "crore")]),
    (re.compile(rf"reservation of up to {_N} shares for employees", re.I), _one("issue.employee_reservation")),
    # --- dates ---
    (re.compile(rf"IPO Opens {_DMY}"), _dmy("issue.bid_open_date")),
    (re.compile(rf"IPO Closes {_DMY}"), _dmy("issue.bid_close_date")),
    (re.compile(rf"Allotment {_WD}{_DMY}"), _dmy("issue.allotment_date")),
    (re.compile(rf"Listed on {_WD}{_DMY}"), _dmy("issue.listing_date")),
    (re.compile(rf"Listing date: {_DMY}"), _dmy("issue.listing_date")),
    (re.compile(rf"Bid Date \| {_WD}{_MDY}"), _mdy("issue.anchor_bid_date")),
    (re.compile(rf"Anchor lock-in period end date for 50% shares \(\d+ Days\) \| {_WD}{_MDY}"),
     _mdy("anchor.lock_in_50pct_date")),
    (re.compile(rf"Anchor lock-in period end date for remaining shares \(\d+ Days\) \| {_WD}{_MDY}"),
     _mdy("anchor.lock_in_remaining_date")),
    # --- market (InvestorGain GMP, Chittorgarh listing prices, NSE subscription) ---
    (re.compile(rf"Latest GMP Today is {_R}{_N}", re.I), _one("market.gmp")),
    (re.compile(rf"Open \| {_R} ?{_N} \| {_R} ?{_N}"), lambda m: [("market.listing_price", _num(m[2]), "none")]),
    (re.compile(r"Qualified Institutional Buyers\(QIBs\) \| Shares offered \d+ \| Shares bid \d+ \| Times subscribed " + _N),
     _one("market.subscription_qib")),
    (re.compile(r"Non Institutional Investors \| Shares offered \d+ \| Shares bid \d+ \| Times subscribed " + _N),
     _one("market.subscription_nii")),
    (re.compile(r"Retail Individual Investors\(RIIs\) \| Shares offered \d+ \| Shares bid \d+ \| Times subscribed " + _N),
     _one("market.subscription_retail")),
    (re.compile(r"Total \| Shares offered \d+ \| Shares bid \d+ \| Times subscribed " + _N),
     _one("market.subscription_total")),
]  # fmt: skip



# --- provisional web values (tentative dates, registrar, estimated market cap and issue size) ----
_WDAY = r"(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,?\s*)?"
# 21st Oct 2026 | 21 Oct 2026 | 21-Oct-2026 | Oct 21, 2026 | October 21st, 2026
_D = r"(\d{1,2}(?:st|nd|rd|th)?[ -][A-Za-z]{3,9},?[ -]\d{4}|[A-Za-z]{3,9}\.? \d{1,2}(?:st|nd|rd|th)?, \d{4})"
_DAY_FIRST = re.compile(r"(\d{1,2})(?:st|nd|rd|th)?[ -]([A-Za-z]{3,9}),?[ -](\d{4})")
_MONTH_FIRST = re.compile(r"([A-Za-z]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)?, (\d{4})")
_EXCH = r"(?:BSE|NSE)(?:, (?:BSE|NSE))?"
# one company name: first word capitalised, up to five more, ending in a company suffix
_CO = (r"([A-Z][A-Za-z0-9&.'()\-]*(?: [A-Za-z0-9&.'()\-]+){0,5}? "
       r"(?:Private Limited|Private Ltd\.?|Pvt\.? Ltd\.?|Limited|Ltd\.?)(?![A-Za-z]))")
_NOT_A_NAME = re.compile(r"\b(?:IPO|Details|Comments|Registrar|Issues?|List|Lead|Managers?)\b")


def _parse_date(text: str) -> str | None:
    m = _DAY_FIRST.fullmatch(text)
    if m:
        return _d(m[1], m[2], m[3])
    m = _MONTH_FIRST.fullmatch(text)
    return _d(m[2], m[1], m[3]) if m else None


def _date_of(fid: str):
    return lambda m: [(fid, _parse_date(m[1]), "none")]


def _registrar(m: re.Match[str]):
    name = m[1].strip()
    return [] if _NOT_A_NAME.search(name) else [("issue.registrar", name, "none")]


_ESTIMATE_RULES = [
    # --- tentative allotment (basis of allotment) and listing dates ---
    (re.compile(rf"\b(?:Basis of Allotment|Allotment(?: Date)?)\s*[|:]?\s*{_WDAY}{_D}"), _date_of("issue.allotment_date")),
    (re.compile(rf"allotment for the [^.]{{3,90}}? (?:is expected to be|was|will be) finalized on {_D}", re.I),
     _date_of("issue.allotment_date")),
    (re.compile(rf"Basis of Allotment for [^.]{{3,90}}? will be done on {_WDAY}{_D}", re.I),
     _date_of("issue.allotment_date")),
    (re.compile(rf"\bListing(?: Date)?\s*[|:]?\s*{_WDAY}{_D}"), _date_of("issue.listing_date")),
    (re.compile(rf"\bListing on {_EXCH} {_D}"), _date_of("issue.listing_date")),
    (re.compile(rf"tentative listing date fixed as {_D}", re.I), _date_of("issue.listing_date")),
    (re.compile(rf"tentative date of listing is {_WDAY}{_D}", re.I), _date_of("issue.listing_date")),
    (re.compile(rf"listing date of [^.]{{3,90}}? is {_WDAY}{_D}", re.I), _date_of("issue.listing_date")),
    # --- registrar to the issue ---
    (re.compile(rf"\bIPO Registrar {_CO}"), _registrar),
    (re.compile(rf"\bRegistrar \| {_CO}"), _registrar),
    # --- estimated post-issue market cap and issue size at the offer price ---
    (re.compile(rf"Promoter Holding \| {_N} % \| {_N} % Market Cap \| {_R}{_N} Cr"),
     lambda m: [("issue.market_capitalisation_at_upper", _num(m[3]), "crore")]),
    (re.compile(rf"Market Cap\*? {_R}{_N} Cr\.? ?\*? on Offer Price", re.I),
     _one("issue.market_capitalisation_at_upper", "crore")),
    (re.compile(rf"Issue Size \| {_R}{_N} Cr"), _one("issue.total_issue_size_at_upper", "crore")),
]  # fmt: skip

# Peer comparison and provisional web values: only these sites are read, whatever else a snapshot's URL says.
_PEER_HOSTS = ("investorgain.com", "chittorgarh.com", "nseindia.com", "nseindia.in")
_ARCHIVED = re.compile(r"/web/\d+[a-z_]*/(https?://.+)$", re.IGNORECASE)


def _peer_source_ok(document: Document) -> bool:
    """The snapshot's own host (or, for a web.archive.org copy, the archived page's host) is one
    of the bank-allow-listed market sites."""
    url = urlparse(document.source_url or "")
    host = (url.hostname or "").lower()
    if host == "web.archive.org" or host.endswith(".web.archive.org"):
        m = _ARCHIVED.search(url.path + ("?" + url.query if url.query else ""))
        host = (urlparse(m[1]).hostname or "").lower() if m else ""
    return any(host == h or host.endswith("." + h) for h in _PEER_HOSTS)


def _rhp_peer_fields(session: Session, case_id: int, cat: FieldCatalog) -> set[str]:
    """The peer fields the case's RHP already reads: the RHP is authoritative for those, so a
    market page never adds a competing value for them."""
    from saakshya.extract.rules import peers_rhp  # not at import: rules loads this module lazily

    covered: set[str] = set()
    for d in session.scalars(
        select(Document).where(Document.case_id == case_id, Document.doc_type == DocType.rhp)
    ):
        covered |= {c.field_id for c in peers_rhp(session, case_id, d, catalog=cat)}
    return covered


def _web_peers(
    session: Session, case_id: int, document: Document, page: Page, cat: FieldCatalog, run_id: str
) -> list[FieldCandidate]:
    """Peer names and comparison figures from a market page's peer block (InvestorGain "Peer
    Comparison", or a peer table), for the fields the RHP does not give. The quote is the block
    as the page prints it; this page's source URL and retrieval time are on the document."""
    table = parse_web_peer_table(page.text or "") or parse_pipe_peer_table(page.text or "")
    if table is None:
        return []
    values = peer_values(table)
    if not values:
        return []
    known = {s.id for s in cat.fields}
    skip = _rhp_peer_fields(session, case_id, cat)
    out: list[FieldCandidate] = []
    for fid, value in values.items():
        if fid in skip or fid not in known:
            continue
        c = _make(case_id=case_id, document=document, spec=cat.get(fid), page=page, value=value,
                  quote=table.quote, name="market_web", run_id=run_id, list_value=True)  # fmt: skip
        if c is not None:
            out.append(c)
    return out


def _market_pdf(
    session: Session, case_id: int, document: Document, catalog: FieldCatalog | None, run_id: str
) -> list[FieldCandidate]:
    """The provisional web values (and nothing else) from a PDF print of an allow-listed page,
    on its text pages; a scanned page is left to the LLM extractor."""
    if not _peer_source_ok(document):
        return []
    cat = catalog or _default_catalog()
    known = {s.id for s in cat.fields}
    out: list[FieldCandidate] = []
    for page in _pages(session, document, None):
        if page.is_scanned:
            continue
        flat = " ".join((page.text or "").split())
        for rx, read in [*_RULES, *_ESTIMATE_RULES]:
            for m in rx.finditer(flat):
                for fid, value, scale in read(m):
                    if value is None or fid not in known or fid not in PROVISIONAL_FIELDS:
                        continue
                    c = _make(case_id=case_id, document=document, spec=cat.get(fid), page=page,
                              value=value, quote=m[0], name="market_web", run_id=run_id, scale=scale)  # fmt: skip
                    if c is not None:
                        out.append(c)
    return _consistent(out, _numeric_field(cat))


def market_web(
    session: Session,
    case_id: int,
    document: Document,
    *,
    catalog: FieldCatalog | None = None,
    run_id: str = "",
) -> list[FieldCandidate]:
    """Issue terms, dates, GMP, listing price and subscription from a saved Chittorgarh,
    InvestorGain or NSE page (.html / .json market_snapshot)."""
    if document.doc_type != DocType.market_snapshot:
        return []
    suffix = Path(document.storage_path).suffix.lower()
    if suffix == ".pdf":  # a saved print of the page: only the provisional web values are read
        return _market_pdf(session, case_id, document, catalog, run_id)
    if suffix not in (".html", ".htm", ".json"):
        return []
    cat = catalog or _default_catalog()
    out: list[FieldCandidate] = []
    peer_ok = _peer_source_ok(document)
    rules = [*_RULES, *_ESTIMATE_RULES]
    for page in _pages(session, document, None):
        if peer_ok:
            try:
                out += _web_peers(session, case_id, document, page, cat, run_id)
            except (ImportError, TypeError):  # a process that still holds an older rules module
                peer_ok = False
        flat = " ".join((page.text or "").split())
        for rx, read in rules:
            for m in rx.finditer(flat):
                for fid, value, scale in read(m):
                    if value is None or fid not in {s.id for s in cat.fields}:
                        continue
                    if fid in PROVISIONAL_FIELDS and not peer_ok:
                        continue  # a provisional web value is read only from an allow-listed site
                    c = _make(case_id=case_id, document=document, spec=cat.get(fid), page=page,
                              value=value, quote=m[0], name="market_web", run_id=run_id, scale=scale)  # fmt: skip
                    if c is not None:
                        out.append(c)
    return _consistent(out, _numeric_field(cat))
