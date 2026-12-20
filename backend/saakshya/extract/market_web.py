"""Rule extractor for market snapshots saved from the web (Chittorgarh, InvestorGain, NSE).

Reads the .html / .json snapshots (the PDF snapshots go through the LLM extractor as before).
Each value is a fixed label followed by its value on the page, quoted exactly as the page prints
it; two different readings of one field emit nothing. These pages are rank 5 in the source
hierarchy, so an RHP or exchange-filing value always outranks them.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy.orm import Session

from saakshya.catalog import FieldCatalog
from saakshya.domain import DocType
from saakshya.extract.rules import _consistent, _default_catalog, _fmt, _make, _numeric_field, _pages
from saakshya.models import Document, FieldCandidate, Page
from saakshya.verify.gates import Scale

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
    if Path(document.storage_path).suffix.lower() not in (".html", ".htm", ".json"):
        return []
    cat = catalog or _default_catalog()
    out: list[FieldCandidate] = []
    for page in _pages(session, document, None):
        flat = " ".join((page.text or "").split())
        for rx, read in _RULES:
            for m in rx.finditer(flat):
                for fid, value, scale in read(m):
                    if value is None or fid not in {s.id for s in cat.fields}:
                        continue
                    c = _make(case_id=case_id, document=document, spec=cat.get(fid), page=page,
                              value=value, quote=m[0], name="market_web", run_id=run_id, scale=scale)  # fmt: skip
                    if c is not None:
                        out.append(c)
    return _consistent(out, _numeric_field(cat))
