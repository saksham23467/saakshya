"""Generic deterministic extractors for rich IPO Working Excel tables (zero LLM calls).

Parses structured SEBI ICDR RHP tables (Selling Shareholders, Board of Directors, Listed Industry
Peers, SEBI Reg 6(1) Eligibility) and gathers anchor allocations, document metadata, and
deduplicated corroborating extraction candidates from the database.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from saakshya.extract.guards import AnchorAllocationRow, parse_anchor_allocation_table
from saakshya.extract.peers import decode_rows
from saakshya.models import Document, FieldCandidate, Page

# Allowed source doc types (strictly bank-approved sources; never public articles)
ALLOWED_DOC_TYPES = frozenset({
    "rhp",
    "drhp",
    "prospectus",
    "anchor_filing",
    "exchange_filing",
    "price_band_ad",
    "rating_rationale",
    "market_snapshot",
    "investment_policy",
    "cme_summary",
    "abridged_prospectus",
})


@dataclass(frozen=True)
class SellingShareholderRow:
    serial: int
    name: str
    category: str
    offered_shares: int
    consent_date: str
    board_resolution_date: str
    page_no: int
    quote: str


@dataclass(frozen=True)
class DirectorRow:
    serial: int
    name: str
    designation: str
    category: str
    age: int | None
    din: str
    period_of_directorship: str
    bio_summary: str
    page_no: int
    quote: str


@dataclass(frozen=True)
class PeerDetailRow:
    name: str
    basis: str
    revenue_cr: Decimal | None
    face_value: Decimal | None
    closing_price: Decimal | None
    pe_reported: Decimal | None
    eps_basic: Decimal | None
    eps_diluted: Decimal | None
    ronw_pct: Decimal | None
    nav_per_share: Decimal | None
    page_no: int | None
    quote: str


@dataclass(frozen=True)
class DocumentMeta:
    doc_id: int
    file_name: str
    doc_type: str
    label: str
    page_count: int | None
    sha256_prefix: str


@dataclass(frozen=True)
class CorroborationRow:
    field_id: str
    period: str | None
    value: str
    unit: str
    document_id: int
    doc_label: str
    page_no: int | None
    quote: str
    extractor: str


@dataclass(frozen=True)
class WorkingExtras:
    anchor_rows: tuple[AnchorAllocationRow, ...] = ()
    anchor_cite: str | None = None
    selling_shareholders: tuple[SellingShareholderRow, ...] = ()
    directors: tuple[DirectorRow, ...] = ()
    peers: tuple[PeerDetailRow, ...] = ()
    peer_industry_pe: dict[str, Decimal] = field(default_factory=dict)  # highest, lowest, average
    documents: tuple[DocumentMeta, ...] = ()
    corroborations: tuple[CorroborationRow, ...] = ()
    cme_values: dict[str, Decimal] = field(default_factory=dict)


def _clean_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _parse_dec(s: str | None) -> Decimal | None:
    if not s:
        return None
    t = s.strip().replace(",", "").replace("₹", "").replace("%", "").strip()
    if t.lower() in ("na", "n/a", "nil", "-", "—", "none", ""):
        return None
    if t.startswith("(") and t.endswith(")"):
        t = "-" + t[1:-1].strip()
    try:
        return Decimal(t)
    except InvalidOperation:
        return None


def classify_anchor_investor(name: str) -> str:
    """Deterministically classify an anchor investor into an institutional category."""
    low = (name or "").lower()
    if any(k in low for k in ("mutual fund", "mf ", " fund", "etf", "index fund")) and not any(
        k in low for k in ("pension", "sovereign", "aif", "alternative", "opportunities fund", "india fund", "global fund", "masters fund", "growth fund", "capital fund", "ventures", "partners")
    ):
        # Refine: Indian domestic mutual fund houses
        if any(k in low for k in (
            "sbi ", "hdfc ", "icici prudential", "nippon", "kotak ", "axis ", "aditya birla",
            "uti ", "mirae", "dsp ", "tata ", "bandhan", "invesco", "motilal oswal", "franklin",
            "edelweiss", "canara robeco", "hsbc ", "sundaram", "baroda bnp", "quant ", "pgim",
            "whiteoak", "mahindra manulife", "union ", "lic mf", "360 one", "bajaj finserv",
            "helio", "trust mf", "iti ", "jm ", "navi ", "nj ", "old bridge", "parag parikh",
            "ppfas", "samco", "shriram", "mutual fund",
        )):
            return "Mutual Fund"
    if any(k in low for k in ("life insurance", "general insurance", "insurance", "assurance")):
        return "Insurance"
    if any(k in low for k in (
        "goldman sachs", "morgan stanley", "nomura", "societe generale", "citigroup", "bnp paribas",
        "j.p. morgan", "jp morgan", "ubs ", "blackrock", "fidelity", "vanguard", "ashoka",
        "malabar", "abu dhabi", "gic ", "temasek", "government pension", "norges", "copthall",
        "bofa", "merrill lynch", "barclays", "hsbc global", "jupiter", "schroder", "amundi",
        "eastspring", "aberdeen", "allianz", "pinebridge", "elara", "stichting", "caisses",
        "vanguard", "foreign", "mauritius", "singapore", "luxembourg", "cayman", "icav", "sicav",
        "plc", "lp", "l.p.", "llc", "fund ltd", "master fund", "global",
    )):
        return "FPI / Global Fund"
    if "mutual fund" in low:
        return "Mutual Fund"
    return "Domestic AIF / Institutional"


def classify_seller(name: str, promoters_text: str = "") -> str:
    low = (name or "").lower()
    prom_low = (promoters_text or "").lower()
    # Check if first two words of seller name appear in promoters list
    tokens = [w for w in re.split(r"\W+", low) if len(w) > 2]
    if tokens and prom_low and all(t in prom_low for t in tokens[:2]):
        return "Promoter"
    if any(k in low for k in ("llp", "llc", "l.p.", "lp", "limited", "ltd", "pvt", "private", "india", "singapore", "fund", "ventures", "partners", "capital", "holdings", "advisory", "trust")):
        return "Corporate / PE Investor"
    return "Individual / Other"


def classify_director(designation: str) -> str:
    low = (designation or "").lower()
    if "independent" in low:
        return "Independent Director"
    if "nominee" in low:
        return "Non-Executive Nominee"
    if any(k in low for k in ("managing director", "executive director", "whole-time", "wholetime", "ceo", "chief executive", "chief operating", "chief commercial", "chief business", "chairman and managing")):
        return "Executive Director"
    return "Non-Executive Director"


def parse_selling_shareholders(
    pages: Sequence[tuple[int, str]], promoters_text: str = ""
) -> list[SellingShareholderRow]:
    """Parse the SEBI ICDR Selling Shareholders consent table from RHP pages."""
    date_pat = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4}"
    row_re = re.compile(
        r"([A-Za-z][A-Za-z0-9\s.,'’&()*\-\/]+?)\s+"
        r"Up\s+to\s+([\d,]+)\s+Equity\s+Shares(?:\s+bearing\s+face\s+value\s+of\s+[^\d]*?\d+\s+each)?\s+"
        r"(" + date_pat + r")\s+"
        r"(Not\s+applicable|" + date_pat + r")",
        re.IGNORECASE,
    )
    rows: list[SellingShareholderRow] = []
    for pno, text in pages:
        if "Selling" not in text or "Offered Shares" not in text or "consent" not in text.lower():
            continue
        # Focus on the consent table block
        idx = text.find("Selling")
        block = _clean_ws(text[idx:])
        # Strip header line up to "board resolution"
        hdr = re.search(r"board\s+resolution\s*", block, re.IGNORECASE)
        if hdr:
            block = block[hdr.end():]
        # Stop at footnotes or next section
        end_m = re.search(r"(?:\*[A-Z]|Each of the Selling Shareholders,\s+severally|In-principle\s+listing)", block)
        if end_m:
            block = block[:end_m.start()]
        for m in row_re.finditer(block):
            name = _clean_ws(m.group(1)).strip("* ")
            # Clean any leading header noise
            for noise in ("Date of corporate authorisation / board resolution", "Date of consent letter", "Number of Offered Shares", "Selling Shareholders"):
                if noise.lower() in name.lower():
                    name = name[name.lower().rfind(noise.lower()) + len(noise):].strip()
            shares = int(m.group(2).replace(",", ""))
            consent = _clean_ws(m.group(3))
            board_res = _clean_ws(m.group(4))
            if not name or shares <= 0:
                continue
            rows.append(SellingShareholderRow(
                serial=len(rows) + 1,
                name=name,
                category=classify_seller(name, promoters_text),
                offered_shares=shares,
                consent_date=consent,
                board_resolution_date=board_res,
                page_no=pno,
                quote=_clean_ws(m.group(0))[:220],
            ))
        if rows:
            break
    return rows


def parse_board_of_directors(pages: Sequence[tuple[int, str]]) -> list[DirectorRow]:
    """Parse the SEBI ICDR 'OUR MANAGEMENT' Board of Directors table and brief bios."""
    # Locate start page of Board table
    start_idx = None
    for i, (pno, text) in enumerate(pages):
        if "OUR MANAGEMENT" in text and "Designation:" in text and "DIN:" in text:
            start_idx = i
            break
    if start_idx is None:
        for i, (pno, text) in enumerate(pages):
            if "Period of directorship:" in text and "DIN:" in text and "Directorships in other companies" in text:
                start_idx = i
                break
    if start_idx is None:
        return []

    # Concatenate up to 5 pages of the Board table + biographies
    window = pages[start_idx : min(len(pages), start_idx + 6)]
    # Build page-mapped text for table (stop at "Brief biographies" or "Relationship between")
    table_chunks: list[tuple[int, str]] = []
    bio_text_parts: list[str] = []
    in_bios = False
    for pno, text in window:
        if "Brief biographies of our Directors" in text or "Brief Biographies of our Directors" in text:
            b_idx = text.lower().find("brief biographies of our directors")
            table_chunks.append((pno, text[:b_idx]))
            bio_text_parts.append(text[b_idx:])
            in_bios = True
        elif in_bios:
            bio_text_parts.append(text)
        else:
            table_chunks.append((pno, text))

    # Build character offsets -> page_no
    joined = ""
    page_spans: list[tuple[int, int, int]] = []
    for pno, txt in table_chunks:
        cleaned = _clean_ws(txt)
        s = len(joined)
        joined += (" " if joined else "") + cleaned
        page_spans.append((s, len(joined), pno))

    def _page_at(pos: int) -> int:
        for s, e, pno in page_spans:
            if s <= pos <= e:
                return pno
        return table_chunks[0][0]

    # Match each numbered director block: "<N>. <Name> Designation: <Desig> Address: ... Period of directorship: <Period> DIN: <8 digits> <optional Age>"
    entry_re = re.compile(
        r"(?:^|\s)(\d{1,2})\.\s+"
        r"([A-Z][A-Za-z'’.-]+(?:\s+[A-Za-z'’.-]+){1,5})\s+"
        r"Designation:\s*(.+?)\s+"
        r"Address:",
        re.DOTALL,
    )
    matches = list(entry_re.finditer(joined))
    bio_joined = _clean_ws(" ".join(bio_text_parts))

    directors: list[DirectorRow] = []
    seen_dins: set[str] = set()
    for idx, m in enumerate(matches):
        serial = int(m.group(1))
        name = _clean_ws(m.group(2))
        desig = _clean_ws(m.group(3)).rstrip("*#^ ")
        block_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(joined)
        block = joined[m.start():block_end]

        din_m = re.search(r"DIN:\s*(\d{7,8})", block)
        if not din_m:
            continue
        din = din_m.group(1)
        if din in seen_dins:
            continue
        seen_dins.add(din)

        # Age usually follows DIN or appears right before "Indian companies" / "Nil"
        age: int | None = None
        after_din = block[din_m.end():din_m.end() + 45]
        age_m = re.search(r"\b([2-8]\d)\b", after_din)
        if age_m:
            age = int(age_m.group(1))
        else:
            # Fallback: look for standalone 2-digit age before "Indian companies" or compute from DOB
            dob_m = re.search(r"Date\s+of\s+birth:\s*[A-Za-z]+\s+\d{1,2},\s+(\d{4})", block)
            if dob_m:
                yr = int(dob_m.group(1))
                if 1935 <= yr <= 2005:
                    age = 2026 - yr

        per_m = re.search(r"Period\s+of\s+directorship:\s*(.+?)\s+DIN:", block)
        period = _clean_ws(per_m.group(1)) if per_m else "Disclosed in RHP"

        # Find brief bio sentence if present
        bio = ""
        if bio_joined:
            b_m = re.search(re.escape(name) + r"\s+is\s+([^.]*\.(?:\s+[^.]*\.)?)", bio_joined)
            if b_m:
                bio = _clean_ws(b_m.group(0))[:200]
        if not bio:
            bio = f"{desig}; {period}."

        pno = _page_at(m.start())
        quote = f"{serial}. {name} — Designation: {desig}; {period}; DIN: {din}"
        directors.append(DirectorRow(
            serial=len(directors) + 1,
            name=name,
            designation=desig,
            category=classify_director(desig),
            age=age,
            din=din,
            period_of_directorship=period,
            bio_summary=bio,
            page_no=pno,
            quote=quote[:220],
        ))
    return directors


def parse_peers_detailed(
    analysis, pages: Sequence[tuple[int, str]]
) -> tuple[list[PeerDetailRow], dict[str, Decimal]]:
    """Combine structured peer_pe_table_text with RHP 'Comparison of accounting ratios' page."""
    # Find RHP peer page
    peer_page_no: int | None = None
    peer_page_text = ""
    industry_pe: dict[str, Decimal] = {}

    for pno, text in pages:
        low = text.lower()
        if "comparison of accounting ratios with listed industry peers" in low and ("face value" in low or "name of the" in low):
            peer_page_no = pno
            peer_page_text = text
            break

    # Also check previous page / same page for Industry P/E High / Low / Average
    if peer_page_no is not None:
        pe_window = " ".join(
            _clean_ws(text) for pno, text in pages if pno in (peer_page_no - 2, peer_page_no - 1, peer_page_no)
        )
        pe_blk_m = re.search(r"P/E\s+Ratio.{0,300}", pe_window, re.IGNORECASE)
        search_txt = pe_blk_m.group(0) if pe_blk_m else pe_window
        for key, pat in (
            ("highest", r"Highest\s+([\d,]+\.\d+)"),
            ("lowest", r"Lowest\s+([\d,]+\.\d+)"),
            ("average", r"(?<!Weighted\s)Average\s+([\d,]+\.\d+)"),
        ):
            mm = re.search(pat, search_txt) or re.search(pat, pe_window)
            if mm:
                v = _parse_dec(mm.group(1))
                if v is not None:
                    industry_pe[key] = v

    # Decode peer rows from analysis.facts["valuation.peer_pe_table_text"]
    table_fact = next((f for f in analysis.facts if f.field_id == "valuation.peer_pe_table_text" and f.value), None)
    if table_fact is None:
        return [], industry_pe

    if peer_page_no is None:
        peer_page_no = table_fact.page_no

    decoded = decode_rows(str(table_fact.value))
    clean_peer_txt = _clean_ws(peer_page_text)
    in_millions = "million" in clean_peer_txt.lower()

    out: list[PeerDetailRow] = []
    for row in decoded:
        name = row.name.strip()
        if not name or name.lower() in ("our company", "issuer"):
            continue
        # Footnote / summary text under the peer table ("Particulars P/E Ratio Highest ...
        # Notes: ...") is not a peer company.
        if (
            len(name) > 80
            or name.lower().startswith(("particulars", "notes", "note:", "source"))
            or re.search(r"\bnotes?:", name, re.IGNORECASE)
        ):
            continue
        basis = "Consolidated"
        rev_cr: Decimal | None = None
        close_px: Decimal | None = None
        cells = row.cells
        quote = f"{name}: FV={cells.get('FV')}, P/E={cells.get('P/E')}, EPS(B)={cells.get('EPS_B')}, EPS(D)={cells.get('EPS_D')}, RoNW={cells.get('RoNW')}, NAV={cells.get('NAV')}"

        if clean_peer_txt:
            # Match "<Name> <Standalone|Consolidated> <Revenue> <FV> <ClosingPrice>"
            name_pat = r"\s+".join(re.escape(tok) for tok in name.split())
            m = re.search(
                name_pat + r"\s+(Consolidated|Standalone)\s+([\d,]+(?:\.\d+)?)\s+([\d,]+(?:\.\d+)?)\s+([\d,]+(?:\.\d+)?)",
                clean_peer_txt,
                re.IGNORECASE,
            )
            if m:
                basis = m.group(1).capitalize()
                rev_raw = _parse_dec(m.group(2))
                if rev_raw is not None:
                    rev_cr = (rev_raw / Decimal("10")) if in_millions else rev_raw
                close_px = _parse_dec(m.group(4))
                quote = _clean_ws(clean_peer_txt[m.start():min(len(clean_peer_txt), m.start() + 210)])

        out.append(PeerDetailRow(
            name=name,
            basis=basis,
            revenue_cr=rev_cr,
            face_value=_parse_dec(cells.get('FV')),
            closing_price=close_px,
            pe_reported=_parse_dec(cells.get('P/E')),
            eps_basic=_parse_dec(cells.get('EPS_B') or cells.get('EPS')),
            eps_diluted=_parse_dec(cells.get('EPS_D') or cells.get('EPS')),
            ronw_pct=_parse_dec(cells.get('RoNW')),
            nav_per_share=_parse_dec(cells.get('NAV')),
            page_no=peer_page_no,
            quote=quote[:220],
        ))
    return out, industry_pe


def load_working_extras(
    session: Session | None,
    case_id: int | None,
    analysis,
    lookups=None,
    *,
    cme_values: dict[str, Decimal] | None = None,
) -> WorkingExtras:
    """Load all deterministic extras from the DB for a case (zero LLM calls)."""
    if session is None or case_id is None:
        return WorkingExtras(cme_values=dict(cme_values or {}))

    docs = list(session.scalars(select(Document).where(Document.case_id == case_id).order_by(Document.id)))
    doc_labels = (lookups.doc_labels if lookups else {}) or {}

    doc_metas: list[DocumentMeta] = []
    rhp_doc = None
    anchor_doc = None
    allowed_doc_ids: set[int] = set()
    for d in docs:
        dt = getattr(d.doc_type, "value", str(d.doc_type))
        if dt in ALLOWED_DOC_TYPES:
            allowed_doc_ids.add(d.id)
        if dt == "rhp" and rhp_doc is None:
            rhp_doc = d
        if dt == "anchor_filing" and anchor_doc is None:
            anchor_doc = d
        doc_metas.append(DocumentMeta(
            doc_id=d.id,
            file_name=d.file_name or f"doc_{d.id}",
            doc_type=dt,
            label=doc_labels.get(d.id, dt),
            page_count=d.page_count,
            sha256_prefix=(d.sha256 or "")[:16],
        ))

    # Anchor rows
    anchor_rows: tuple[AnchorAllocationRow, ...] = ()
    anchor_cite: str | None = None
    if anchor_doc is not None:
        apages = list(session.scalars(
            select(Page).where(Page.document_id == anchor_doc.id).order_by(Page.page_no)
        ))
        parsed_rows, parsed_cite = parse_anchor_allocation_table([(p.page_no, p.text or "") for p in apages])
        if parsed_rows:
            anchor_rows = tuple(parsed_rows)
            anchor_cite = parsed_cite or "Anchor allocation letter"

    # RHP pages
    rhp_pages: list[tuple[int, str]] = []
    if rhp_doc is not None:
        rhp_pages = [
            (p.page_no, p.text or "")
            for p in session.scalars(
                select(Page).where(Page.document_id == rhp_doc.id).order_by(Page.page_no)
            )
        ]

    promoters_fact = next((f for f in analysis.facts if f.field_id == "issuer.promoters" and f.value), None)
    promoters_text = str(promoters_fact.value) if promoters_fact else ""

    sellers = tuple(parse_selling_shareholders(rhp_pages, promoters_text=promoters_text))
    directors = tuple(parse_board_of_directors(rhp_pages))
    peers, industry_pe = parse_peers_detailed(analysis, rhp_pages)

    # Deduplicated corroborating candidates from this extraction run (strictly allowed docs)
    run_id = getattr(analysis.run, "extraction_run_id", None)
    corrobs: list[CorroborationRow] = []
    if run_id:
        cands = session.scalars(
            select(FieldCandidate)
            .where(FieldCandidate.case_id == case_id, FieldCandidate.run_id == run_id)
            .order_by(FieldCandidate.field_id, FieldCandidate.period, FieldCandidate.document_id, FieldCandidate.page_no)
        ).all()
        # Exclude exact duplicates of primary facts so every corroboration row adds real evidence
        primary_keys = {
            (f.field_id, f.period, f.document_id, f.page_no, str(f.value or "").strip())
            for f in analysis.facts
            if f.value is not None
        }
        seen: set[tuple] = set()
        for c in cands:
            if c.document_id not in allowed_doc_ids:
                continue
            val = str(c.value or "").strip()
            quote = _clean_ws(c.quote or "")
            if not val or not quote:
                continue
            if c.status and str(c.status).lower() in ("error", "failed", "rejected"):
                continue
            k = (c.field_id, c.period, c.document_id, c.page_no, val)
            if k in primary_keys or k in seen:
                continue
            seen.add(k)
            corrobs.append(CorroborationRow(
                field_id=c.field_id,
                period=c.period,
                value=val,
                unit=str(getattr(c.unit, "value", c.unit) or "text"),
                document_id=c.document_id,
                doc_label=doc_labels.get(c.document_id, f"doc#{c.document_id}"),
                page_no=c.page_no,
                quote=quote[:220],
                extractor=c.extractor or "extractor",
            ))

    return WorkingExtras(
        anchor_rows=anchor_rows,
        anchor_cite=anchor_cite,
        selling_shareholders=sellers,
        directors=directors,
        peers=tuple(peers),
        peer_industry_pe=industry_pe,
        documents=tuple(doc_metas),
        corroborations=tuple(corrobs),
        cme_values=dict(cme_values or {}),
    )
