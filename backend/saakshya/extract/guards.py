"""General-purpose extraction disqualification guards, value normalizers, and structured parsers.

Applies across any Indian IPO prospectus (mainboard or SME) without issuer-specific hardcoding.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# --- Disqualification guards ----------------------------------------------------------------

_DEBT_EQUITY_REJECT = re.compile(
    r"\b(?:capital\s+gearing|gearing\s+ratio|gearing\b|net\s+debt\s*(?:to|/|-|\s+to\s+)\s*(?:total\s+)?equity|"
    r"net\s+gearing|adjusted\s+net\s+debt|debt\s+service\s+coverage|interest\s+coverage)\b",
    re.IGNORECASE,
)
_DEBT_EQUITY_REQUIRED = re.compile(
    r"\b(?:debt[\s/\-]+(?:to[\s/\-]+)?equity|total\s+borrowings\s*(?:to|/)\s*total\s+equity|"
    r"borrowings\s*(?:to|/)\s*equity)\b",
    re.IGNORECASE,
)
_DEBT_EQUITY_ALLOW = re.compile(
    r"\btotal\s+borrowings\s*/\s*total\s+equity\b",
    re.IGNORECASE,
)

_OBJECTS_PROCEEDS_FIELDS = frozenset({
    "objects.capex_amount",
    "objects.debt_repayment_amount",
    "objects.working_capital_amount",
    "objects.general_corporate_purposes",
    "objects.total_proceeds_utilisation",
})

_HISTORICAL_CAPEX_REJECT = re.compile(
    r"\b(?:additions\s+to\s+property,\s*plant\s+and\s+equipment|"
    r"purchase\s+of\s+property,\s*plant|"
    r"cash\s+flow\s+from\s+investing|"
    r"capital\s+work[\s-]+in[\s-]+progress\s+additions)\b",
    re.IGNORECASE,
)

_LITIGATION_FIELDS = frozenset({
    "risk.outstanding_litigation_count",
    "risk.litigation_amount",
})

_LITIGATION_CONTEXT = re.compile(
    r"\b(?:litigation|legal\s+proceeding|outstanding\s+proceeding|criminal|civil|"
    r"statutory\s+or\s+regulatory|material\s+litigation|summary\s+of\s+outstanding)\b",
    re.IGNORECASE,
)
_TAX_ONLY_SUBTABLE = re.compile(
    r"\b(?:direct\s+tax|indirect\s+tax|tax\s+proceeding|tax\s+matter)\b",
    re.IGNORECASE,
)
_LITIGATION_SUBBUCKET_ONLY = re.compile(
    r"\b(?:direct\s+tax|indirect\s+tax|tax\s+proceeding|tax\s+matter|"
    r"disciplinary\s+action|statutory\s+or\s+regulatory|criminal\s+proceeding|"
    r"material\s+civil|by\s+our\s+company|against\s+our\s+(?:directors|promoters|subsidiaries|group))\b",
    re.IGNORECASE,
)
_LITIGATION_OVERALL_SUMMARY = re.compile(
    r"\b(?:summary\s+of\s+outstanding\s+litigation|total\s+outstanding\s+litigation|"
    r"aggregate\s+amount\s+involved\s+in\s+(?:all|outstanding)\s+litigation|"
    r"grand\s+total)\b",
    re.IGNORECASE,
)
_BARE_TOTAL_ROW = re.compile(
    r"^\s*(?:total\b)?[\s\d,.\-₹n/a()%]*$",
    re.IGNORECASE | re.DOTALL,
)


def is_pure_ofs(issue_type: str | None) -> bool:
    """True when issue.issue_type describes a 100% Offer for Sale (no fresh issue)."""
    low = (issue_type or "").lower()
    return "offer for sale" in low and "fresh" not in low


_FRESH_ISSUE_FIELDS = frozenset({
    "issue.fresh_issue_shares",
    "issue.fresh_issue_size",
})

_BOUNDED_PCT_FIELDS = frozenset({
    "issue.retail_reservation_pct",
    "issue.qib_reservation_pct",
    "issue.nii_reservation_pct",
    "anchor.anchor_mf_share",
    "issuer.promoter_holding_pre_issue",
    "issuer.promoter_group_holding_post_issue",
})

_ISSUE_SIZE_FIELDS = frozenset({
    "issue.fresh_issue_size",
    "issue.ofs_size",
    "issue.total_issue_size_at_upper",
})

_SELLING_SH_PLACEHOLDERS = frozenset({
    "selling shareholder",
    "the selling shareholder",
    "selling shareholders",
    "the selling shareholders",
    "promoter selling shareholder",
    "the promoter selling shareholder",
    "investor selling shareholder",
    "the investor selling shareholder",
})

_NBFC_REVENUE_SUBLINE = re.compile(
    r"^\s*(?:[-•*]\s*)?(?:interest\s+income|dividend\s+income|fee\s+and\s+commission\s+income|"
    r"fees\s+and\s+commission\s+income|net\s+gain\s+on\s+fair\s+value\s+changes|"
    r"rental\s+income|sale\s+of\s+services)\s*$",
    re.IGNORECASE,
)

_REDACTED_RUPEE_SHARES = re.compile(
    r"equity\s+shares.*(?:₹|rs\.?|inr)\s*\[\s*[●•\.]\s*\]",
    re.IGNORECASE | re.DOTALL,
)


def is_disqualified_candidate(
    field_id: str,
    quote: str | None,
    row_label: str | None = None,
    *,
    extractor: str | None = None,
    pure_ofs: bool = False,
    value: str | None = None,
) -> str | None:
    """Return a short reason string if this candidate should be rejected, else None."""
    text = f"{row_label or ''} {quote or ''}".strip()
    ext = extractor or ""
    is_llm = ext.startswith("llm:")
    is_chunk = ext.endswith(":rhp_chunk")

    if field_id == "financial.debt_equity" and is_llm:
        if _DEBT_EQUITY_REJECT.search(text) and not _DEBT_EQUITY_ALLOW.search(text):
            return "disqualified: capital gearing / net-debt ratio is not total debt-to-equity"
        if not _DEBT_EQUITY_REQUIRED.search(text):
            return "disqualified: debt_equity candidate must come from a row labelled debt-to-equity"

    if field_id == "financial.revenue_from_operations" and is_llm and row_label:
        if _NBFC_REVENUE_SUBLINE.match(row_label):
            return "disqualified: revenue sub-line is not total revenue from operations"

    if field_id in _FRESH_ISSUE_FIELDS and pure_ofs:
        return "disqualified: fresh issue fields not applicable to a 100% Offer for Sale"

    if field_id in _OBJECTS_PROCEEDS_FIELDS:
        if pure_ofs:
            return "disqualified: IPO proceeds objects not applicable to a 100% Offer for Sale"
        if is_llm and _HISTORICAL_CAPEX_REJECT.search(text):
            return "disqualified: historical PPE additions / cash-flow capex is not IPO proceeds objects"

    if field_id in _LITIGATION_FIELDS and is_llm:
        q = (quote or "").strip()
        if _BARE_TOTAL_ROW.match(q):
            return "disqualified: bare 'Total' row without overall litigation table context"
        if _TAX_ONLY_SUBTABLE.search(text) and not _LITIGATION_CONTEXT.search(text):
            return "disqualified: tax-only subtotal is not overall outstanding litigation"
        if is_chunk and _LITIGATION_SUBBUCKET_ONLY.search(text) and not _LITIGATION_OVERALL_SUMMARY.search(text):
            return "disqualified: single-category litigation subtable row is not overall litigation total"

    if field_id == "issue.issue_type" and is_llm and value:
        vlow = value.lower()
        if "fresh" not in vlow and "offer for sale" not in vlow and "ofs" not in vlow:
            return "disqualified: issue_type must specify Fresh Issue and/or Offer for Sale"

    if field_id == "issue.selling_shareholders" and is_llm and value:
        if " ".join(value.lower().split()).strip(" .") in _SELLING_SH_PLACEHOLDERS:
            return "disqualified: generic placeholder is not a selling shareholder name"

    if field_id == "issuer.industry" and is_chunk:
        q = (quote or "").strip()
        if len(q.split()) < 4:
            return "disqualified: ultra-short chunk quote without issuer business context"
        if re.match(r"^\d+\.\s+", q) and not re.search(r"\b(?:we\s+are|our\s+company|the\s+company)\b", q, re.IGNORECASE):
            return "disqualified: numbered industry sub-section heading is not issuer industry"

    if field_id in _BOUNDED_PCT_FIELDS and value is not None:
        try:
            num = float(value)
            if num < 0 or num > 100:
                return "disqualified: percentage out of [0, 100] range"
        except (TypeError, ValueError):
            pass

    if field_id in _ISSUE_SIZE_FIELDS and is_llm and value is not None:
        try:
            if float(value) > 1_000_000:
                return "disqualified: implausible issue size in INR crore (likely share count)"
        except (TypeError, ValueError):
            pass
        if _REDACTED_RUPEE_SHARES.search(quote or ""):
            return "disqualified: redacted rupee amount with share count in quote"

    return None


# --- Value normalizers ----------------------------------------------------------------------

_FORMERLY_KNOWN = re.compile(
    r"\s*\(\s*formerly\s+(?:(?:known\s+as|called)\s+)?[^)]+\)",
    re.IGNORECASE,
)

_ACRONYM_MAP = {
    "jm": "JM",
    "iifl": "IIFL",
    "icici": "ICICI",
    "hdfc": "HDFC",
    "sbi": "SBI",
    "idbi": "IDBI",
    "bob": "BOB",
    "yes": "YES",
    "bnp": "BNP",
    "hsbc": "HSBC",
    "clsa": "CLSA",
    "ubs": "UBS",
    "dam": "DAM",
    "bofa": "BofA",
    "jp": "JP",
    "j.p.": "J.P.",
    "mufg": "MUFG",
    "kfin": "KFin",
    "kfintech": "KFintech",
    "lkp": "LKP",
    "pl": "PL",
    "smc": "SMC",
    "nse": "NSE",
    "bse": "BSE",
    "sebi": "SEBI",
    "llp": "LLP",
    "pte.": "Pte.",
    "pte": "Pte",
    "llc": "LLC",
    "l.p.": "L.P.",
    "ii": "II",
    "iii": "III",
    "iv": "IV",
    "lg": "LG",
    "lic": "LIC",
    "gic": "GIC",
    "uti": "UTI",
    "dsp": "DSP",
    "aia": "AIA",
    "amc": "AMC",
    "aif": "AIF",
    "pms": "PMS",
    "ulif": "ULIF",
    "ifsc": "IFSC",
    "gift": "GIFT",
    "nbfc": "NBFC",
    "hfc": "HFC",
    "psu": "PSU",
    "rbi": "RBI",
    "irdai": "IRDAI",
    "fpi": "FPI",
    "fii": "FII",
    "dii": "DII",
    "qib": "QIB",
    "hni": "HNI",
    "etf": "ETF",
    "esg": "ESG",
    "reit": "REIT",
    "invit": "InvIT",
    "msci": "MSCI",
    "nri": "NRI",
    "huf": "HUF",
    "bfsi": "BFSI",
    "usa": "USA",
    "uk": "UK",
    "uae": "UAE",
    "us": "US",
    "eu": "EU",
    "it": "IT",
    "ai": "AI",
    "ev": "EV",
    "hp": "HP",
    "ge": "GE",
    "ibm": "IBM",
    "tcs": "TCS",
    "a/c": "A/C",
    "n.a.": "N.A.",
    "l&t": "L&T",
    "m&m": "M&M",
    "s&p": "S&P",
    "inc.": "Inc.",
    "ltd.": "Ltd.",
    "pvt.": "Pvt.",
    "odi": "ODI",
    "se": "SE",
    "lp": "LP",
    "gp": "GP",
}

_NON_ACRONYM_2C = frozenset({"mr", "ms", "dr", "st", "rd", "nr", "jr", "sr", "vs"})

_LOWER_JOINERS = {"and", "of", "to", "for", "in", "the", "&"}


def _smart_title_word(word: str, is_first: bool = False) -> str:
    if not word:
        return word
    m = re.match(r"^([^A-Za-z0-9.]*)([A-Za-z0-9.&'\u2019\u2018/-]+)([^A-Za-z0-9.]*)$", word)
    if not m:
        return word
    pre, core, post = m.groups()
    low = core.lower()
    if low in _ACRONYM_MAP:
        return f"{pre}{_ACRONYM_MAP[low]}{post}"
    if not is_first and low in _LOWER_JOINERS:
        return f"{pre}{low}{post}"
    if re.fullmatch(r"\d+(?:st|nd|rd|th)", low):
        return f"{pre}{low}{post}"
    if "-" in core:
        parts = [_smart_title_word(p, is_first=(i == 0 and is_first)) for i, p in enumerate(core.split("-"))]
        return f"{pre}{'-'.join(parts)}{post}"
    if "/" in core:
        parts = [_smart_title_word(p, is_first=(i == 0 and is_first)) for i, p in enumerate(core.split("/"))]
        return f"{pre}{'/'.join(parts)}{post}"
    apos = "'" if "'" in core else ("\u2019" if "\u2019" in core else ("\u2018" if "\u2018" in core else ""))
    if apos and not (low.endswith("'s") or low.endswith("\u2019s") or low.endswith("\u2018s")):
        parts = [_smart_title_word(p, is_first=(i == 0 and is_first)) for i, p in enumerate(core.split(apos))]
        return f"{pre}{apos.join(parts)}{post}"
    if re.fullmatch(r"[bcdfghjklmnpqrstvwxz]{2}", low) and low not in _NON_ACRONYM_2C:
        return f"{pre}{core.upper()}{post}"
    if any(ch.isdigit() for ch in core) and any(ch.isalpha() for ch in core):
        return f"{pre}{core.upper()}{post}"
    return f"{pre}{core[0].upper()}{core[1:].lower()}{post}"


def smart_title(text: str) -> str:
    words = text.split()
    return " ".join(_smart_title_word(w, is_first=(i == 0)) for i, w in enumerate(words))


def normalise_listing_exchanges(value: str) -> str:
    """Normalize verbose RHP listing exchange text to concise form like 'BSE and NSE'."""
    low = value.lower()
    has_bse = bool(re.search(r"\bbse\b|bombay\s+stock\s+exchange", low))
    has_nse = bool(re.search(r"\bnse\b|national\s+stock\s+exchange", low))
    if has_bse and has_nse:
        return "BSE and NSE"
    if has_bse:
        return "BSE"
    if has_nse:
        return "NSE"
    return " ".join(value.split())


def normalise_brlms(value: str) -> str:
    """Strip '(formerly known as ...)' parentheticals and restore clean proper casing."""
    cleaned = _FORMERLY_KNOWN.sub("", value)
    cleaned = " ".join(cleaned.split()).strip(" ,.;")
    if cleaned == cleaned.lower() or cleaned == cleaned.upper():
        cleaned = smart_title(cleaned)
    else:
        cleaned = re.sub(r"\s+,", ",", cleaned)
    return cleaned


def normalise_registrar(value: str) -> str:
    cleaned = " ".join(_FORMERLY_KNOWN.sub("", value).split()).strip(" ,.;")
    if cleaned == cleaned.lower() or cleaned == cleaned.upper():
        return smart_title(cleaned)
    return cleaned


def normalise_extracted_value(field_id: str, value: str | None) -> str | None:
    """Apply field-specific canonical text normalization without altering numeric values."""
    if value is None:
        return None
    s = " ".join(str(value).split()).strip()
    if not s:
        return s
    if field_id == "issuer.listing_exchanges":
        return normalise_listing_exchanges(s)
    if field_id == "issue.brlms":
        return normalise_brlms(s)
    if field_id == "issue.registrar":
        return normalise_registrar(s)
    if field_id == "issuer.cin":
        return s.upper()
    if field_id == "issuer.industry":
        return smart_title(s) if s == s.lower() else s
    if field_id == "issuer.registered_office":
        return smart_title(s) if s == s.lower() else s
    return s


def address_canonical_key(text: str) -> str:
    """Punctuation-, whitespace-, and case-insensitive key for comparing address variants."""
    s = (text or "").lower()
    s = s.replace("bangalore", "bengaluru").replace("sarjapura", "sarjapur")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"\b(\d{3})\s+(\d{3})\b", r"\1\2", s)
    return " ".join(s.split())


def addresses_compatible(a: str, b: str) -> bool:
    """True when two address strings are punctuation/case variants or one is a city-level
    substring of the other (e.g. 'bangalore, india' vs full Bengaluru address)."""
    ka, kb = address_canonical_key(a), address_canonical_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    ta, tb = set(ka.split()), set(kb.split())
    small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if len(small) <= 4 and small <= big:
        return True
    overlap = len(ta & tb) / max(len(ta | tb), 1)
    return overlap >= 0.80


# --- Structured Selling Shareholders parser -------------------------------------------------

@dataclass(frozen=True)
class SellingShareholderRow:
    name: str
    category: str
    shares: str


_SH_ENTRY = re.compile(
    r"(?:UP\s+TO\s+)?(?P<shares>[\d,]+)\s+EQUITY\s+SHARES\s+"
    r"(?:OF\s+FACE\s+VALUE\s+OF\s+[^B]+?)?"
    r"BY\s+(?P<name>[A-Z0-9][A-Z0-9 .,'’&()/*-]+?)"
    r"(?=\s*(?:,\s*(?:UP\s+TO\s+|AND\s+UP\s+TO\s+)|\(\s*(?:COLLECTIVELY|THE\s+[\"“])|$))",
    re.IGNORECASE,
)

_CATEGORY_MARKER = re.compile(
    r"\(\s*(?:COLLECTIVELY,?\s+(?:REFERRED\s+TO\s+AS\s+)?(?:THE\s+)?)?"
    r"(?:THE\s+)?[\"“']?(?P<cat>(?:PROMOTER\s+GROUP|PROMOTER|INVESTOR|OTHER|INDIVIDUAL)\s+"
    r"SELLING\s+SHAREHOLDERS?)[\"”']?\s*\)",
    re.IGNORECASE,
)


def parse_selling_shareholders(text: str) -> list[SellingShareholderRow]:
    """Parse an RHP cover-page OFS selling shareholders block into structured rows.

    Returns an empty list if the text does not match the RHP OFS pattern.
    """
    raw = " ".join((text or "").split())
    if not raw or "equity shares" not in raw.lower():
        return []

    cat_spans: list[tuple[int, str]] = []
    for cm in _CATEGORY_MARKER.finditer(raw):
        cat_label = smart_title(cm.group("cat").rstrip("sS"))
        cat_spans.append((cm.start(), cat_label))

    rows: list[SellingShareholderRow] = []
    lead = re.match(
        r"^BY\s+(?P<name>[A-Z0-9][A-Z0-9 .,'’&()/-]+?)\s*,\s*(?:UP\s+TO\s+)",
        raw,
        re.IGNORECASE,
    )
    if lead:
        nm = smart_title(lead.group("name").strip(" ,*"))
        cat = next((c for pos, c in cat_spans if pos > lead.start()), "Selling Shareholder")
        rows.append(SellingShareholderRow(name=nm, category=cat, shares="Per RHP cover"))

    for m in _SH_ENTRY.finditer(raw):
        shares = m.group("shares").strip()
        name_raw = m.group("name").strip(" ,*\"")
        name_raw = re.sub(r"\s*\([\"“']?$", "", name_raw).strip(" ,*")
        if not name_raw or len(name_raw) < 2:
            continue
        pos = m.end()
        cat = next((c for cpos, c in cat_spans if cpos >= pos), "Other Selling Shareholder")
        rows.append(SellingShareholderRow(name=smart_title(name_raw), category=cat, shares=shares))

    return rows


# --- Structured Anchor Allocation Table parser ----------------------------------------------

@dataclass(frozen=True)
class AnchorAllocationRow:
    serial: int
    name: str
    shares: int | None = None
    amount_cr: str | None = None
    pct: str | None = None


_ANCHOR_ROW_TAIL = re.compile(
    r"(\d[\d,]*)\s+(\d{1,3}(?:\.\d+)?)\s*%\s+(\d[\d,]*(?:\.\d+)?)\s+(\d[\d,]*(?:\.\d+)?)"
)
_ANCHOR_HDR_END = re.compile(
    r"total\s+amount\s+allocated[^₹]*\(\s*₹\s*\)",
    re.IGNORECASE,
)
_ANCHOR_TOTAL_STOP = re.compile(r"\bTOTAL\s+\d[\d,]*")


def parse_anchor_allocation_table(
    pages: list[tuple[int, str]],
) -> tuple[tuple[AnchorAllocationRow, ...], str | None]:
    """Parse the SEBI-standard anchor investor allocation table from anchor_filing pages.

    Handles both dotted ("1. NAME") and undotted ("1 NAME") serial numbers, multi-line names,
    commas inside parentheses, and alphanumeric scheme codes like "(ULIF 074 02/05/24 FG2 110)".
    Returns (rows, citation_str).
    """
    from decimal import Decimal

    started = False
    first_page: int | None = None
    last_page: int | None = None
    rows: list[AnchorAllocationRow] = []
    expect = 1

    for pno, text in pages:
        flat = " ".join((text or "").split())
        low = flat.lower()
        if not started:
            idx = low.find("name of the anchor investor")
            if idx < 0:
                continue
            started = True
            first_page = pno
            flat = flat[idx:]

        # Trim at TOTAL *before* stripping any repeated header so a subsequent sub-table header
        # (such as the Mutual Fund scheme table below TOTAL on the same page) is never matched.
        m_stop = _ANCHOR_TOTAL_STOP.search(flat)
        chunk = flat[: m_stop.start()] if m_stop else flat

        m_hdr = _ANCHOR_HDR_END.search(chunk)
        if m_hdr:
            chunk = chunk[m_hdr.end() :]

        pos = 0
        for m in _ANCHOR_ROW_TAIL.finditer(chunk):
            prefix = chunk[pos : m.start()].strip()
            pos = m.end()
            m_ser = re.search(rf"(?:^|\s){expect}\.?\s+(.+)$", prefix)
            if not m_ser:
                break
            raw_name = " ".join(m_ser.group(1).split()).strip(" -–—.,")
            if not raw_name:
                break
            shares = int(m.group(1).replace(",", ""))
            pct_val = Decimal(m.group(2))
            amt_inr = Decimal(m.group(4).replace(",", ""))
            amt_cr = (amt_inr / Decimal("10000000")).quantize(Decimal("0.01"))
            rows.append(
                AnchorAllocationRow(
                    serial=expect,
                    name=smart_title(raw_name),
                    shares=shares,
                    amount_cr=f"{amt_cr:,.2f}",
                    pct=f"{pct_val:.2f}%",
                )
            )
            last_page = pno
            expect += 1

        if m_stop:
            break

    if not rows:
        return (), None
    cite = (
        f"Anchor allocation letter p.{first_page}–{last_page}"
        if first_page and last_page and first_page != last_page
        else (f"Anchor allocation letter p.{first_page}" if first_page else "Anchor allocation letter")
    )
    return tuple(rows), cite
