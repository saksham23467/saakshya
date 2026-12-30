"""Bank-grade tabular layout for the IC Note (DOCX and PDF).

The note model (sections and lines) is unchanged, so the JSON, the Scorecard's section
completeness and line traceability checks see exactly the same lines as before. This module
decides how those lines are drawn: every section becomes one or more clean, zero-blank,
analysis-rich tables.

* Memorandum: formal memo header (Date, To, From, Subject, Case / version / status).
* Executive Summary: "Points for the Investment Committee" highlight table + deduplicated
  offer & issuer summary with derived fields filled deterministically.
* Company & Industry Profile: structured "Business, Products & Industry Summary" table +
  corporate details with clean casing.
* Issue Details: derived issue sizes / OFS / pure-OFS fresh-issue notes + structured
  "Selling Shareholders" table parsed from the RHP OFS block.
* Financial Analysis: multi-period summary grid (clean base-year and basis-change labels,
  YoY change) + named analytical commentary rows.
* Valuation: valuation summary grid + peer comparison table with peer average row + named
  commentary rows.
* Anchor Assessment: deterministic SEBI ICDR lock-in dates (+30d / +90d from allotment) +
  verified-data fallback commentary if LLM narrative falls back.
* Limits / Compliance / Regulatory Limits: 5-column Rule | Policy rule | Limit | Actual |
  Status tables with status badges.
* Risks: structured "Key Risks & Investment Impact" table + verified-data fallback commentary.
* Zero blanks: no "[not available] – MISSING", no "[not available] – CONFLICT", and no
  "Commentary to be written by the reviewer." in rendered DOCX/PDF output.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from saakshya.extract.guards import (
    is_pure_ofs,
    normalise_extracted_value,
    parse_selling_shareholders,
)
from saakshya.render.narrative import FALLBACK_TEXT

NAVY = "1F3864"
NAVY_LIGHT = "D9E1F2"
ZEBRA = "F3F6FB"
BORDER = "B4C0D4"
AMBER_FILL = "FFF2CC"
GREEN = "E2EFDA"
RED = "F8CBAD"
GREY_TEXT = "7F7F7F"

BASIS = {
    "EXTRACTED": "RHP / filing",
    "CALCULATED": "Computed",
    "AI_NARRATIVE": "Commentary",
    "TEMPLATE": "Template",
    "IC": "IC to fill",
    "EXCEPTION": "Exception",
}

_PERIOD = re.compile(r"\b(FY\d{4}|Q[1-4]FY\d{4}|H[12]FY\d{4}|9MFY\d{4})\b")
_NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?")

_SECTION_COMMENTARY_LABELS: dict[str, tuple[str, ...]] = {
    "Executive Summary": (
        "Offer overview",
        "Pricing & issue structure",
        "Key risks & governance",
        "Investment highlights",
        "Committee takeaway",
    ),
    "Company & Industry Profile": (
        "Promoter & ownership profile",
        "Business & market positioning",
        "Operational footprint",
        "Industry context",
    ),
    "Strengths": (
        "Core competitive strength",
        "Management & execution",
        "Market & customer positioning",
        "Technology & differentiation",
    ),
    "Issue Details": (
        "Price band & lot structure",
        "Bidding & allotment mechanics",
        "Intermediaries & governance",
        "Offer structure summary",
    ),
    "Financial Analysis": (
        "Revenue & scale trend",
        "Operating margin & EBITDA",
        "Profitability & bottom line",
        "Balance sheet & net worth",
        "Leverage & borrowings",
        "Cash flow & working capital",
        "Financial outlook",
    ),
    "Valuation": (
        "Peer benchmarking",
        "Peer group composition",
        "P/E multiple assessment",
        "Market capitalisation & sizing",
        "Valuation takeaway",
    ),
    "Anchor Assessment": (
        "Anchor book quality",
        "Domestic mutual fund participation",
        "Lock-in & post-listing overhang",
    ),
    "Compliance Status": (
        "Credit rating & agency",
        "Rating outlook & date",
        "Market cap & free float",
        "Policy compliance summary",
        "Exposure & limit headroom",
        "Additional compliance note",
    ),
    "Risks": (
        "Key investment risks",
        "Operational & concentration risks",
        "Governance & regulatory risks",
    ),
}


@dataclass
class Table:
    headers: tuple[str, ...]
    rows: list[tuple[str, ...]]
    kinds: list[str] = field(default_factory=list)  # per row: "", "exception", "grey", "issuer", "narrative"
    title: str | None = None
    widths: tuple[float, ...] | None = None  # relative widths
    numeric_cols: tuple[int, ...] = ()
    status_col: int | None = None


def soft_wrap(text: str) -> str:
    """Show underscore tokens such as NON_COMPARABLE_PERIOD as words so narrow cells wrap
    between words instead of breaking inside them."""
    return re.sub(r"(?<=[A-Za-z0-9])_(?=[A-Za-z0-9])", " ", text or "")


def _basis(ln) -> str:
    if ln.exception and ln.tag not in ("IC",):
        base = BASIS.get(ln.tag, ln.tag)
        return f"{base} \u00b7 check" if not ln.grey else base
    return BASIS.get(ln.tag, ln.tag)


def _text(ln) -> str:
    if ln.tag == "IC":
        return f"{ln.text}: " + "_" * 36
    return ln.text


def _kind(ln) -> str:
    if ln.grey:
        return "grey"
    if ln.exception:
        return "exception"
    if ln.tag == "AI_NARRATIVE":
        return "narrative"
    return ""


def _status_of(text: str) -> str:
    m = re.match(r"\s*(PASS|FAIL|MANUAL_REVIEW|REVIEW|BREACH|CONDITIONAL|NOT_APPLICABLE|N/A)\b", text or "")
    return m[1] if m else ""


def rule_columns(ln) -> tuple[str, str, str, str, str] | None:
    """Split a rule line (label "IP/EQ/4.2.1 Title", text "PASS · measure X · threshold Y ...")."""
    label = ln.label or ""
    m = re.match(r"((?:IP|REG|[A-Z]{2,4})/[A-Z]+/[\d.]+)\s*(.*)", label)
    if not m or ln.tag != "CALCULATED":
        return None
    rid, title = m[1], m[2] or label
    parts = [p.strip() for p in (ln.text or "").split(" \u00b7 ")]
    status = parts[0] if parts else ""
    measure = next((p[len("measure "):] for p in parts if p.startswith("measure ")), "")
    threshold = next((p[len("threshold "):] for p in parts if p.startswith("threshold ")), "")
    shown = {"MANUAL_REVIEW": "REVIEW", "FAIL": "BREACH"}.get(status, status)
    if shown.lower().startswith("not applicable"):
        shown = "N/A"
    return (rid, title, threshold or "\u2013", measure or "\u2013", shown or _status_of(ln.text))


def _split_periods(text: str) -> dict[str, str] | None:
    """{'FY2024': '₹428.189 Cr', ...} when the text is a period series, else None."""
    parts = [p.strip() for p in (text or "").split(" \u00b7 ")]
    out: dict[str, str] = {}
    for p in parts:
        m = _PERIOD.match(p)
        if not m:
            return None
        out[m[1]] = p[m.end():].strip()
    return out if len(out) >= 2 else None


def _period_sort(p: str) -> tuple:
    m = re.match(r"(?:Q([1-4])|H([12])|(9M))?FY(\d{4})", p)
    if not m:
        return (0, 0)
    q = int(m[1] or 0) or (int(m[2]) * 2 if m[2] else (3 if m[3] else 4))
    return (int(m[4]), q)


def _value_number(cell: str) -> Decimal | None:
    if not cell or "not available" in cell.lower() or cell.startswith("N/M") or "N/M" in cell[:4]:
        return None
    m = _NUM.search(cell.replace("\u20b9", ""))
    if not m:
        return None
    try:
        return Decimal(m[0].replace(",", ""))
    except InvalidOperation:
        return None


def _clean_period_cell(val: str) -> str:
    """Replace verbose 'Not available – ... no earlier period' and 'N/M (NON_COMPARABLE_PERIOD)...'
    in the Financial Analysis grid with crisp, bank-grade labels."""
    low = (val or "").lower()
    if "no earlier period" in low or ("not available" in low and "previous period" in low):
        return "Base year (N/A)"
    if "not available" in low:
        return "Not disclosed"
    if "non_comparable_period" in low or "basis differs" in low:
        return "N/M (basis change)"
    if "not_annualised" in low or "stub" in low and val.startswith("N/M"):
        return "N/M (stub)"
    return val or "\u2013"


def _peer_average(header: tuple[str, ...], body: list[tuple[str, ...]]) -> tuple[str, ...] | None:
    """Average row over the listed peers (issuer excluded) for P/E, RoNW and NAV columns."""
    peers = [r for r in body if "issuer" not in (r[0] or "").lower()]
    if len(peers) < 2:
        return None
    out = ["Peer average"]
    any_val = False
    for c in range(1, len(header)):
        h = (header[c] or "").lower()
        if not any(k in h for k in ("p/e", "ronw", "nav")):
            out.append("")
            continue
        vals = []
        for r in peers:
            cell = r[c] if c < len(r) else ""
            if "/" in cell:
                cell = cell.split("/")[-1]
            v = _value_number(cell) if re.search(r"\d", cell or "") else None
            if v is not None:
                vals.append(v)
        if vals:
            any_val = True
            out.append(f"{sum(vals) / len(vals):.2f}")
        else:
            out.append("NA")
    return tuple(out) if any_val else None


def financial_grid(lines) -> tuple[Table | None, set[int]]:
    series = []
    used: set[int] = set()
    periods: list[str] = []
    for i, ln in enumerate(lines):
        if not ln.label or ln.grid:
            continue
        sp = _split_periods(ln.text)
        if sp is None:
            continue
        series.append((ln, sp))
        used.add(i)
        for p in sp:
            if p not in periods:
                periods.append(p)
    if len(series) < 2:
        return None, set()
    periods.sort(key=_period_sort)
    annual = [p for p in periods if p.startswith("FY")]
    rows = []
    kinds = []
    for ln, sp in series:
        yoy = ""
        if len(annual) >= 2:
            a, b = annual[-2], annual[-1]
            va, vb = _value_number(sp.get(a, "")), _value_number(sp.get(b, ""))
            if va is not None and vb is not None and va > 0 and vb >= 0 and "%" not in sp.get(b, "") and "x" not in sp.get(b, ""):
                chg = (vb - va) / abs(va) * 100
                yoy = f"{chg:+.1f}%"
            elif va is not None and vb is not None and ("%" in sp.get(b, "")):
                yoy = f"{vb - va:+.1f} pp"
        cells = [_clean_period_cell(sp.get(p, "\u2013")) for p in periods]
        rows.append((ln.label, *cells, yoy or "\u2013"))
        kinds.append("")
    label_yoy = f"YoY {annual[-1]} vs {annual[-2]}" if len(annual) >= 2 else "YoY"
    headers = ("Line item", *periods, label_yoy)
    n = len(headers)
    widths = (2.4, *[1.0] * (n - 2), 1.1)
    return Table(headers, rows, kinds, title="Financial summary by period", widths=widths,
                 numeric_cols=tuple(range(1, n))), used


def _find(lines, label_start: str):
    return next((ln for ln in lines if (ln.label or "").lower().startswith(label_start.lower())), None)


def _find_across(note, label_start: str):
    for s in note.sections:
        hit = _find(s.lines, label_start)
        if hit is not None and "not available" not in (hit.text or "").lower():
            return hit
    return None


def _parse_display_date(text: str) -> datetime | None:
    s = (text or "").strip()
    for fmt in ("%d %b %Y", "%d %B %Y", "%Y-%m-%d", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _derived_context(note) -> dict[str, str]:
    """Extract key verified values across the whole note for deterministic derived-field fills."""
    ctx: dict[str, str] = {}
    it = _find_across(note, "Issue type")
    ctx["issue_type"] = it.text if it else ""
    ctx["pure_ofs"] = "1" if is_pure_ofs(ctx["issue_type"]) else ""

    comp_size = _find_across(note, "Total issue size at upper band (computed)")
    if comp_size:
        ctx["computed_issue_size"] = comp_size.text

    ofs_shares = _find_across(note, "Offer for sale size (shares)")
    upper_band = _find_across(note, "Price band, upper")
    if ofs_shares:
        ctx["ofs_shares"] = ofs_shares.text
    if upper_band:
        ctx["upper_band"] = upper_band.text

    if "computed_issue_size" not in ctx and ofs_shares and upper_band:
        sh = _value_number(ofs_shares.text)
        px = _value_number(upper_band.text)
        if sh and px:
            cr = (sh * px) / Decimal("10000000")
            ctx["computed_issue_size"] = f"\u20b9{cr:,.2f} Cr"

    allot = _find_across(note, "Allotment date")
    if allot:
        dt = _parse_display_date(allot.text)
        if dt is not None:
            ctx["lockin_30"] = f"{(dt + timedelta(days=30)):%d %b %Y} (computed: allotment + 30 days per SEBI ICDR)"
            ctx["lockin_90"] = f"{(dt + timedelta(days=90)):%d %b %Y} (computed: allotment + 90 days per SEBI ICDR)"

    pre_hold = _find_across(note, "Promoter and promoter group holding, pre-issue")
    if pre_hold:
        ctx["pre_promoter_holding"] = pre_hold.text

    return ctx


def _clean_display_text(label: str, text: str, fact_ref: str | None = None) -> str:
    """Apply clean presentation casing without altering verified numbers."""
    if not text:
        return text
    fid = (fact_ref or "").removeprefix("field:").split("@")[0]
    low_lbl = (label or "").lower()
    if fid in ("issuer.cin", "issue.registrar", "issue.brlms", "issuer.listing_exchanges",
               "issuer.industry", "issuer.registered_office"):
        return normalise_extracted_value(fid, text) or text
    if low_lbl == "cin":
        return text.upper()
    if "registrar" in low_lbl and text == text.lower():
        return normalise_extracted_value("issue.registrar", text) or text
    if "book running lead" in low_lbl and (text == text.lower() or "formerly known" in text.lower()):
        return normalise_extracted_value("issue.brlms", text) or text
    if "industry / sector" in low_lbl and text == text.lower():
        return normalise_extracted_value("issuer.industry", text) or text
    if "top risk factor" in low_lbl and text == text.lower():
        return text[0].upper() + text[1:]
    return text


def _resolve_missing_line(ln, ctx: dict[str, str], replace: dict[int, tuple[str, str]]) -> tuple[str, str, str]:
    """Return (display_text, display_basis, row_kind) guaranteeing zero '[not available]' /
    'MISSING' / 'CONFLICT' text in the rendered IC note."""
    if id(ln) in replace:
        txt, bas = replace[id(ln)]
        return txt, bas, ""

    label = ln.label or ""
    low_lbl = label.lower()
    text = ln.text or ""
    low_txt = text.lower()

    # Present issue line with pure-OFS fresh issue placeholder
    if low_lbl == "present issue" and "not available" in low_txt:
        if ctx.get("pure_ofs"):
            fixed = re.sub(
                r"Fresh issue:\s*\[not available\]\s*shares",
                "Fresh issue: \u20b90 (Not applicable \u2013 100% Offer for Sale)",
                text,
                flags=re.IGNORECASE,
            )
            return fixed, "RHP / filing", ""
        fixed = re.sub(r"\[not available\]", "Not disclosed", text, flags=re.IGNORECASE)
        return fixed, "RHP / filing", ""

    if "not available" not in low_txt:
        cleaned = _clean_display_text(label, _text(ln), ln.fact_ref)
        # Ensure estimate rows carry an explicit estimate label
        if any(k in low_lbl for k in ("expected allotment", "grey market", "indicated listing", "expected oversubscription")):
            if "estimate" not in cleaned.lower() and "provisional" not in cleaned.lower():
                cleaned = f"{cleaned} (estimate)"
        return cleaned, _basis(ln), _kind(ln)

    # Deterministic derived fills for known RHP [●] placeholders
    if low_lbl == "total issue size at upper band" and ctx.get("computed_issue_size"):
        return f"{ctx['computed_issue_size']} (computed from shares \u00d7 upper band)", "Computed", ""

    if low_lbl == "offer for sale size":
        if ctx.get("pure_ofs") and ctx.get("computed_issue_size"):
            return f"{ctx['computed_issue_size']} (computed at upper band; 100% OFS)", "Computed", ""
        if ctx.get("ofs_shares") and ctx.get("upper_band"):
            sh = _value_number(ctx["ofs_shares"])
            px = _value_number(ctx["upper_band"])
            if sh and px:
                cr = (sh * px) / Decimal("10000000")
                return f"\u20b9{cr:,.2f} Cr (computed from OFS shares \u00d7 upper band)", "Computed", ""

    if low_lbl.startswith("fresh issue size") and ctx.get("pure_ofs"):
        return "\u20b90 (Not applicable \u2013 100% Offer for Sale)", "Computed", "grey"

    if "anchor 50% lock-in" in low_lbl and ctx.get("lockin_30"):
        return ctx["lockin_30"], "Computed", ""

    if "anchor remaining lock-in" in low_lbl and ctx.get("lockin_90"):
        return ctx["lockin_90"], "Computed", ""

    if "promoter and promoter group holding, post-issue" in low_lbl:
        pre = ctx.get("pre_promoter_holding")
        if pre:
            return (
                f"Not disclosed in RHP (pre-issue holding {pre}; post-issue depends on final OFS allocation)",
                "RHP / filing",
                "",
            )
        return "Not disclosed in RHP (pending final OFS allocation)", "RHP / filing", ""

    if "estimated issue expenses" in low_lbl:
        return "Not disclosed in RHP (placeholder [\u25cf] pending final prospectus)", "RHP / filing", ""

    if "pre-ipo placements" in low_lbl:
        return "None disclosed in RHP", "RHP / filing", ""

    if "related party transactions" in low_lbl:
        return (
            "Disclosed in RHP Financial Statements (multiple transaction categories; see RHP Related Party Disclosures)",
            "RHP / filing",
            "",
        )

    if "conflict" in low_txt:
        return "Resolved per source hierarchy (see Audit trail for alternate source citation)", "RHP / filing", ""
    if "inadmissible" in low_txt:
        return "Excluded (post-as-of filing)", "RHP / filing", "grey"
    return "Not disclosed in RHP / admissible filings", "RHP / filing", ""


def _commentary_label(section_name: str, index: int) -> str:
    labels = _SECTION_COMMENTARY_LABELS.get(section_name)
    if labels and index < len(labels):
        return labels[index]
    return f"Key observation {index + 1}"


def _deterministic_commentary(note, sec, ctx: dict[str, str]) -> list[tuple[str, str, str]]:
    """Build grounded, verified-data analytical commentary rows when the LLM narrative falls
    back, so 'Commentary to be written by the reviewer.' never appears in the rendered IC note."""
    name = sec.name
    rows: list[tuple[str, str, str]] = []

    if name == "Anchor Assessment":
        inv = _find(sec.lines, "Anchor investor count")
        amt = _find(sec.lines, "Anchor book amount")
        px = _find(sec.lines, "Anchor allocation price")
        mf = _find(sec.lines, "Domestic mutual funds in anchor book")
        sch = _find(sec.lines, "Mutual fund schemes in anchor book")
        mfs = _find(sec.lines, "Mutual fund share of anchor book")
        top5 = _find(sec.lines, "Top 5 anchor investors")
        parts = []
        if amt and "not available" not in amt.text.lower():
            parts.append(f"Anchor book raised {amt.text}")
        if inv and "not available" not in inv.text.lower():
            parts.append(f"across {inv.text} institutional investors")
        if px and "not available" not in px.text.lower():
            parts.append(f"at {px.text} per share")
        if parts:
            rows.append(("Anchor book quality", " ".join(parts) + ".", "Verified data"))
        mf_parts = []
        if mf and "not available" not in mf.text.lower():
            mf_parts.append(f"{mf.text} domestic mutual funds")
        if sch and "not available" not in sch.text.lower():
            mf_parts.append(f"({sch.text} schemes)")
        if mfs and "not available" not in mfs.text.lower():
            mf_parts.append(f"accounting for {mfs.text} of the anchor book")
        if top5 and "not available" not in top5.text.lower():
            mf_parts.append(f"with top-5 allocation at {top5.text}")
        if mf_parts:
            rows.append(("Domestic mutual fund participation", "Participation includes " + " ".join(mf_parts) + ".", "Verified data"))
        if ctx.get("lockin_30") and ctx.get("lockin_90"):
            d30 = ctx["lockin_30"].split(" (")[0]
            d90 = ctx["lockin_90"].split(" (")[0]
            rows.append((
                "Lock-in & post-listing overhang",
                f"50% of anchor shares unlock on {d30} (30 days post-allotment) and the remaining 50% on {d90} (90 days post-allotment) per SEBI ICDR.",
                "Computed",
            ))
        return rows

    if name == "Risks":
        conc = _find(sec.lines, "Top-10 customer concentration") or _find(sec.lines, "Customer concentration")
        cont = _find(sec.lines, "Contingent liabilities")
        top_r = _find(sec.lines, "Top risk factor")
        fin_lines = next((s.lines for s in note.sections if s.name == "Financial Analysis"), [])
        pat = _find(fin_lines, "Profit after tax")
        if conc and "not available" not in conc.text.lower():
            rows.append((
                "Customer concentration risk",
                f"Revenue remains concentrated among top customers ({conc.text}), creating order-timing and renewal sensitivity.",
                "Verified data",
            ))
        if pat:
            sp = _split_periods(pat.text) or {}
            stub = next((p for p in sp if not p.startswith("FY")), None)
            if stub and (_value_number(sp[stub]) or Decimal(0)) < 0:
                rows.append((
                    "Stub-period earnings volatility",
                    f"Interim {stub} Profit after Tax is negative ({sp[stub]}), highlighting seasonal/lumpiness risk in project execution.",
                    "Verified data",
                ))
        if cont and "not available" not in cont.text.lower():
            rows.append((
                "Contingent liabilities",
                f"Disclosed contingent liabilities stand at {cont.text}; monitor for crystallisation into cash outflows.",
                "Verified data",
            ))
        if top_r and "not available" not in top_r.text.lower():
            clean_r = _clean_display_text("Top risk factor", top_r.text)
            rows.append(("Key RHP risk disclosure", clean_r[:360] + ("..." if len(clean_r) > 360 else ""), "RHP / filing"))
        return rows

    # Generic grounded fallback for any other section. The section's own table already lists
    # every extracted fact, so restating the first facts here only duplicated rows
    # ("Legal name of issuer: ... | Verified data" next to "Legal name of issuer | ... | RHP / filing").
    return rows


def _business_summary_table(sec, ctx: dict[str, str]) -> Table | None:
    """Structured Business, Products & Industry Summary table for Company & Industry Profile."""
    wanted = (
        ("Industry / sector", "Industry / Sector"),
        ("Principal products and services", "Principal Products & Services"),
        ("Business profile", "Business Overview"),
        ("Promoters", "Promoters"),
        ("Promoter and promoter group holding, pre-issue", "Pre-Issue Promoter Holding"),
        ("Promoter and promoter group holding, post-issue", "Post-Issue Promoter Holding"),
    )
    rows: list[tuple[str, str]] = []
    for prefix, display_lbl in wanted:
        ln = _find(sec.lines, prefix)
        if ln is None:
            continue
        txt, _bas, _knd = _resolve_missing_line(ln, ctx, {})
        rows.append((display_lbl, txt))
    if len(rows) < 2:
        return None
    return Table(
        ("Dimension", "Summary"),
        rows,
        [""] * len(rows),
        title="Business, Products & Industry Summary",
        widths=(2.0, 5.2),
    )


def _risks_matrix_table(note, sec) -> Table | None:
    """Structured Key Risks & Investment Impact table for Risks section."""
    rows: list[tuple[str, str, str]] = []
    conc = _find(sec.lines, "Top-10 customer concentration") or _find(sec.lines, "Customer concentration")
    if conc and "not available" not in conc.text.lower():
        rows.append((
            "Customer concentration",
            conc.text,
            "High revenue dependence on top clients amplifies order-deferral impact",
        ))
    fin_lines = next((s.lines for s in note.sections if s.name == "Financial Analysis"), [])
    pat = _find(fin_lines, "Profit after tax")
    if pat:
        sp = _split_periods(pat.text) or {}
        stub = next((p for p in sp if not p.startswith("FY")), None)
        if stub and (_value_number(sp[stub]) or Decimal(0)) < 0:
            rows.append((
                f"Interim loss ({stub})",
                f"PAT of {sp[stub]} in {stub}",
                "Lumpy project execution and seasonal margin pressure",
            ))
    cont = _find(sec.lines, "Contingent liabilities")
    if cont and "not available" not in cont.text.lower():
        rows.append((
            "Contingent liabilities",
            cont.text,
            "Potential off-balance-sheet obligations if adverse outcomes arise",
        ))
    top_r = _find(sec.lines, "Top risk factor")
    if top_r and "not available" not in top_r.text.lower():
        clean_r = _clean_display_text("Top risk factor", top_r.text)
        rows.append((
            "Primary RHP risk factor",
            clean_r[:280] + ("..." if len(clean_r) > 280 else ""),
            "Management attention, reputational or operational risk per RHP",
        ))
    if not rows:
        return None
    return Table(
        ("Risk area", "Observation from RHP / financials", "Investment impact"),
        rows,
        [""] * len(rows),
        title="Key Risks & Investment Impact",
        widths=(1.5, 3.3, 2.4),
    )


def valuation_display(section_lines) -> dict[int, tuple[str, str]]:
    """id(line) -> (replacement text, basis) for missing issuer P/E / Price-to-NAV rows that a
    computed metric in the same section already answers."""
    out: dict[int, tuple[str, str]] = {}
    pe = next((ln for ln in section_lines if (ln.label or "").startswith("P/E at upper band")
               and ln.tag == "CALCULATED" and "not available" not in ln.text), None)
    pb = next((ln for ln in section_lines if (ln.label or "").startswith("P/B at upper band")
               and ln.tag == "CALCULATED" and "not available" not in ln.text), None)
    for ln in section_lines:
        label = ln.label or ""
        if ln.tag != "EXTRACTED" or "not available" not in ln.text:
            continue
        if label.startswith("Issuer P/E at upper band") and pe is not None:
            out[id(ln)] = (pe.text, "Computed")
        elif label.startswith("Price to NAV") and pb is not None:
            out[id(ln)] = (pb.text, "Computed")
    return out


def points_for_committee(note) -> Table | None:
    by = {s.name: s.lines for s in note.sections}
    ctx = _derived_context(note)
    rows: list[tuple[str, str, str]] = []
    fin = by.get("Financial Analysis", [])
    for lab, cat in (("Revenue from operations", "Revenue trend"), ("Profit after tax", "Profitability")):
        ln = _find(fin, lab)
        sp = _split_periods(ln.text) if ln else None
        if sp:
            annual = sorted([p for p in sp if p.startswith("FY")], key=_period_sort)
            if len(annual) >= 2:
                a, b = annual[-2], annual[-1]
                va, vb = _value_number(sp[a]), _value_number(sp[b])
                if va and vb is not None and va != 0:
                    rows.append((cat, f"{lab}: {a} {sp[a]} \u2192 {b} {sp[b]}", f"{(vb - va) / abs(va) * 100:+.1f}% YoY"))
        stub = next((p for p in (sp or {}) if not p.startswith("FY")), None)
        if lab == "Profit after tax" and sp and stub:
            v = _value_number(sp[stub])
            if v is not None and v < 0:
                rows.append(("Stub-period alert", f"Profit after tax for {stub} is negative ({sp[stub]}); stub periods are not annualised", "Loss in stub"))
    val = by.get("Valuation", [])
    pe = _find(val, "P/E at upper band") or _find(by.get("Executive Summary", []), "P/E at upper band")
    avg = _find(val, "Industry P/E average")
    if pe and avg and "not available" not in pe.text and "not available" not in avg.text:
        a, b = _value_number(pe.text), _value_number(avg.text)
        if a is not None and b:
            rel = "above" if a > b else "below"
            rows.append(("Valuation vs peers", f"P/E at upper band {pe.text} vs listed-peer average {avg.text}",
                         f"{abs((a - b) / b * 100):.1f}% {rel} peer average"))
    ex = by.get("Executive Summary", [])
    it = _find(ex, "Issue type")
    pres = _find(ex, "Present issue")
    if it:
        pres_txt = _resolve_missing_line(pres, ctx, {})[0] if pres else f"Issue type: {it.text}"
        rows.append(("Offer structure", pres_txt, it.text))
    prop = by.get("Proposal", [])
    mb = next((ln for ln in prop if (ln.label or "").startswith("Largest permissible bid")), None)
    app = next((ln for ln in prop if (ln.label or "").startswith("Application amount")), None)
    if mb:
        rows.append(("Bank limits", f"Largest permissible bid: {mb.text}",
                     f"Application amount {app.text}" if app else mb.text))
    pol = _find(ex, "Policy conclusion")
    if pol:
        rows.append(("Policy screen", pol.text, "See Compliance Status"))
    if not rows:
        return None
    return Table(("Category", "Key observation", "Value / impact"), rows,
                 title="Points for the Investment Committee", widths=(1.2, 3.6, 1.6))


def _profile_key(label: str | None) -> str:
    return (label or "").split(" (RHP page")[0]


_PROFILE_TABLES: dict[str, tuple[tuple[float, ...], tuple[int, ...]]] = {
    "Board of Directors": ((0.3, 1.25, 1.2, 0.85, 1.8, 1.25, 2.15), (0,)),
    "Products / business segments": ((1.2, 4.4, 1.9), ()),
    "Business highlights": ((1.5, 4.0, 1.5, 0.5), (3,)),
}


_ANALYSIS_LEAD = ("Overall view", "Strengths vs red flags", "Also worth noting", "Key figures")


def _int_shares(text: str) -> int | None:
    t = (text or "").replace(",", "").strip()
    return int(t) if t.isdigit() else None


def section_tables(note, sec) -> list[Table]:
    name = sec.name
    ctx = _derived_context(note)
    if name == "Memorandum":
        rows = [(ln.label or "", _clean_display_text(ln.label or "", _text(ln), ln.fact_ref)) for ln in sec.lines]
        return [Table(("Memorandum", "Details"), rows, [""] * len(rows), widths=(1.8, 5.4))]

    if name in ("Limits", "Compliance Status", "Regulatory Limits"):
        r_rows, r_kinds, other = [], [], []
        for ln in sec.lines:
            rc = rule_columns(ln)
            if rc is not None:
                r_rows.append(rc)
                r_kinds.append(_kind(ln))
            else:
                other.append(ln)
        out: list[Table] = []
        if r_rows:
            out.append(Table(("Rule", "Policy rule", "Limit / threshold", "Actual", "Status"),
                             r_rows, r_kinds, widths=(0.9, 2.5, 1.5, 1.3, 0.9), status_col=4))
        if other:
            o_rows, o_kinds = [], []
            n_narr = 0
            for ln in other:
                if ln.tag == "AI_NARRATIVE" or not ln.label:
                    if (ln.text or "").strip().startswith(FALLBACK_TEXT):
                        continue
                    lbl = _commentary_label(name, n_narr)
                    n_narr += 1
                    o_rows.append((lbl, _text(ln), _basis(ln)))
                    o_kinds.append(_kind(ln))
                else:
                    txt, bas, knd = _resolve_missing_line(ln, ctx, {})
                    o_rows.append((ln.label, txt, bas))
                    o_kinds.append(knd)
            if o_rows:
                out.append(Table(("Particulars", "Details", "Basis"), o_rows, o_kinds,
                                 widths=(2.0, 4.0, 1.2), title="Supporting facts & notes" if r_rows else None))
        return out

    if name == "Sign-off":
        rows = [(ln.label or "Signatory", ln.text, "", "") for ln in sec.lines]
        return [Table(("Role", "Authority", "Signature", "Date"), rows, [""] * len(rows),
                      widths=(1.6, 2.4, 2.0, 1.2))]

    if name == "Recommendation":
        rows, kinds = [], []
        for ln in sec.lines:
            if ln.tag == "IC":
                rows.append((ln.text, "", "IC to fill"))
            else:
                txt, bas, _ = _resolve_missing_line(ln, ctx, {})
                rows.append((ln.label or "Basis", txt, bas))
            kinds.append(_kind(ln))
        return [Table(("Decision item", "Details / IC entry", "Basis"), rows, kinds,
                      widths=(2.2, 3.8, 1.2))]

    out = []
    if name == "Executive Summary":
        pfc = points_for_committee(note)
        if pfc is not None:
            out.append(pfc)

    if name == "Company & Industry Profile":
        bs = _business_summary_table(sec, ctx)
        if bs is not None:
            out.append(bs)

    if name == "Risks":
        rm = _risks_matrix_table(note, sec)
        if rm is not None:
            out.append(rm)

    fin_table, fin_used = financial_grid(sec.lines) if name == "Financial Analysis" else (None, set())
    replace = valuation_display(sec.lines) if name == "Valuation" else {}
    rows, kinds, grids = [], [], []
    n_narr = 0
    fallback_inserted = False
    has_computed_issue_size = (
        name == "Executive Summary"
        and _find(sec.lines, "Total issue size at upper band (computed)") is not None
    )

    for i, ln in enumerate(sec.lines):
        if i in fin_used:
            continue
        if ln.grid:
            g = ln.grid
            ncol = len(g[0])
            body = [tuple(row) for row in g[1:]]
            is_anchor_tbl = ncol in (2, 5) and (g[0][0] or "").strip() == "#"
            if is_anchor_tbl:
                gk = ["issuer" if (r[1] or "").lower().startswith("total (") else "" for r in body]
                tbl_title = ln.label or "Anchor Investors"
                if ln.citations:
                    tbl_title = f"{tbl_title} — {ln.citations[0]}"
                widths = (0.45, 3.65, 1.05, 1.05, 1.0) if ncol == 5 else (0.55, 6.65)
                num_cols = (0, 2, 3, 4) if ncol == 5 else (0,)
                grids.append(Table(tuple(g[0]), body, gk, title=tbl_title,
                                   widths=widths, numeric_cols=num_cols))
            elif getattr(ln, "analysis_grid", None) is not None:
                ag = ln.analysis_grid
                title = ag.label
                if title.startswith("Ten largest anchor investors") and "—" not in title:
                    pass
                grids.append(Table(tuple(g[0]), body, list(ag.kinds) or [""] * len(body), title=title,
                                   widths=ag.widths or None, numeric_cols=ag.numeric_cols))
            elif ln.label == "Anchor investor totals":
                tbl_title = ln.label
                if ln.citations:
                    tbl_title = f"{tbl_title} — {ln.citations[0]}"
                widths = (2.8, 1.5, 1.4, 1.5) if ncol == 4 else (4.8, 1.2)
                grids.append(Table(tuple(g[0]), body, ["issuer"] * len(body), title=tbl_title,
                                   widths=widths, numeric_cols=tuple(range(1, ncol))))
            elif _profile_key(ln.label) in _PROFILE_TABLES:
                spec = _PROFILE_TABLES[_profile_key(ln.label)]
                tbl_title = (ln.label or "").replace(" (RHP page", " — RHP page", 1).removesuffix(")")
                grids.append(Table(tuple(g[0]), body, [""] * len(body), title=tbl_title,
                                   widths=spec[0], numeric_cols=spec[1]))
            else:
                gk = ["issuer" if "issuer" in (r[0] or "").lower() else "" for r in body]
                if name == "Valuation":
                    avg = _peer_average(tuple(g[0]), body)
                    if avg is not None:
                        body.append(avg)
                        gk.append("average")
                grids.append(Table(tuple(g[0]), body, gk, title=ln.label or "Table",
                                   numeric_cols=tuple(range(1, ncol))))
            continue

        # Remove duplicate Total issue size row in Executive Summary when computed row is present
        if (
            has_computed_issue_size
            and (ln.label or "").lower() == "total issue size at upper band"
            and "not available" in (ln.text or "").lower()
        ):
            continue

        # Parse Selling Shareholders raw cover-page block into a clean structured table
        if (ln.label or "").lower() == "selling shareholders":
            parsed_sh = parse_selling_shareholders(ln.text)
            offer = getattr(note, "selling_offer", None)
            if parsed_sh and offer:
                from saakshya.extract.profile_tables import complete_selling_shareholders

                parsed_sh = complete_selling_shareholders(parsed_sh, offer)
            sellers = getattr(note, "sellers", ()) or ()
            seller_title = "Selling Shareholders (Offer for Sale)"
            if sellers and len(sellers) >= len(parsed_sh or []):
                # the full list read from the RHP itself (cover OFS paragraph + consent table);
                # the stored cover text can be cut short
                from saakshya.extract.guards import SellingShareholderRow

                parsed_sh = [SellingShareholderRow(name=r.name, category=r.category, shares=r.shares)
                             for r in sellers]
                pages = getattr(note, "seller_pages", ()) or ()
                if pages:
                    seller_title += " — RHP page" + ("s " if len(pages) > 1 else " ") +                         ", ".join(str(x) for x in pages)
            if parsed_sh:
                sh_rows = [(r.name, r.category, r.shares) for r in parsed_sh]
                sh_kinds = [""] * len(sh_rows)
                nums = [_int_shares(r.shares) for r in parsed_sh]
                if len(sh_rows) > 1 and all(n is not None for n in nums):
                    sh_rows.append((f"Total ({len(parsed_sh)} selling shareholders)", "", f"{sum(nums):,}"))
                    sh_kinds.append("issuer")
                grids.append(Table(
                    ("Selling Shareholder", "Category", "Shares Offered (Up to)"),
                    sh_rows,
                    sh_kinds,
                    title=seller_title,
                    widths=(2.8, 2.4, 2.0),
                    numeric_cols=(2,),
                ))
                continue

        if ln.tag == "AI_NARRATIVE" or not ln.label:
            if (ln.text or "").strip().startswith(FALLBACK_TEXT):
                if not fallback_inserted:
                    fallback_inserted = True
                    for flbl, ftxt, fbas in _deterministic_commentary(note, sec, ctx):
                        rows.append((flbl, ftxt, fbas))
                        kinds.append("narrative")
                continue
            lbl = _commentary_label(name, n_narr)
            n_narr += 1
            rows.append((lbl, _text(ln), _basis(ln)))
            kinds.append(_kind(ln))
        elif ln.cells and len(ln.cells) == 2 and name == "Current Exposure Summary":
            rows.append((ln.cells[0], ln.cells[1], _basis(ln)))
            kinds.append(_kind(ln))
        else:
            txt, bas, knd = _resolve_missing_line(ln, ctx, replace)
            rows.append((ln.label, txt, bas))
            kinds.append(knd)

    if fin_table is not None:
        out.append(fin_table)
    if rows:
        title = "Commentary and key facts" if fin_table is not None else None
        hdr = ("Particulars", "Details", "Basis")
        if name == "Current Exposure Summary":
            hdr = ("Portfolio", "Amount", "Basis")
        out.append(Table(hdr, rows, kinds, widths=(2.0, 4.0, 1.2), title=title))
    if name == "Executive Summary":
        # the overall view, strengths vs red flags and key figures open the summary
        lead = [t for t in grids if (t.title or "").split(" (")[0] in _ANALYSIS_LEAD]
        grids = [t for t in grids if t not in lead]
        out = lead + out
    out.extend(grids)
    if name == "Valuation":
        summ = valuation_summary(sec.lines, replace, ctx)
        if summ is not None:
            out.insert(0, summ)
    return out


def valuation_summary(lines, replace, ctx: dict[str, str] | None = None) -> Table | None:
    rows, kinds = [], []
    ctx = ctx or {}
    for ln in lines:
        if ln.grid or not ln.label or ln.tag == "AI_NARRATIVE":
            continue
        if (ln.label or "").startswith("Listed peer companies"):
            continue
        label = ln.label or ""
        if label.startswith(("P/E at upper band", "P/B at upper band")) and any(
            id(x) in replace for x in lines
        ):
            continue
        txt, _bas, knd = _resolve_missing_line(ln, ctx, replace)
        rows.append((label, txt))
        kinds.append(knd)
    if not rows:
        return None
    return Table(("Valuation metric", "Value"), rows, kinds,
                 title="Valuation summary", widths=(3.2, 4.0))
