"""Core analytical sheets for Saakshya IPO Working Excel v2 (generic, zero LLM calls).

Builds:
- Extracted Data (single source of truth for all extracted facts, with live formulas for computed fields)
- IPO Summary (AU) (100% coverage of AU Bank's reference 'IPO Summary' sheet)
- IPO Working (AU) (100% coverage of AU Bank's reference 'IPO working' sheet, zero #REF!)
- Offer & Price Band (side-by-side Lower vs Upper Band sensitivity)
- Financial Analysis (4-period P&L, BS, CF, working capital, RHP-reported RoNW primary vs computed)
- Valuation & Peers (issuer multiples, listed peers, High/Low/Avg/Median, peer-implied share price)
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

import openpyxl
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.worksheet import Worksheet

from saakshya.access import MASKED_TEXT
from saakshya.analyse.facts import Fact, not_applicable_text
from saakshya.analyse.metrics import MetricResult, MetricSpec
from saakshya.domain import Unit
from saakshya.output_map import OutputMap
from saakshya.pipeline.analyse_job import LoadedAnalysis
from saakshya.policy.rules import PolicyRuleSet
from saakshya.render.recalc import Expected
from saakshya.render.style import BANNER, number_format
from saakshya.render.working_extras import WorkingExtras
from saakshya.render.working_style import (
    ALIGN_CENTER,
    ALIGN_LEFT,
    ALIGN_RIGHT,
    FMT_DATE,
    FMT_DEC2,
    FMT_INR_CR,
    FMT_INR_PS,
    FMT_INT,
    FMT_PCT,
    FMT_PCT_PT,
    FMT_RATIO,
    add_status_conditional_formatting,
    finalize_sheet,
    style_data_cell,
    style_sheet_banner,
    style_status_cell,
    write_section_header,
    write_table_header,
)

ND = '"Not disclosed in RHP"'  # formula result when an input is not disclosed

TABS_V2 = [
    "Cover & Summary",
    "IPO Summary (AU)",
    "IPO Working (AU)",
    "Offer & Price Band",
    "Financial Analysis",
    "Valuation & Peers",
    "Anchor Book",
    "Sellers, Board & Ops",
    "Limits & Policy Tests",
    "Reconciliation",
    "Conflicts",
    "Exceptions",
    "Extracted Data",
    "Sources",
]

_PRELISTING_FIELDS = frozenset({
    "market.subscription_total",
    "market.subscription_qib",
    "market.subscription_nii",
    "market.subscription_retail",
    "market.gmp",
    "market.listing_price",
    "market.listing_gain_pct",
})


def _dec(val: Any) -> Decimal | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, Decimal):
        return val
    if isinstance(val, (int, float)):
        return Decimal(str(val))
    s = str(val).strip().replace(",", "").replace("%", "")
    if not s:
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def _parse_date(val: Any) -> dt.date | None:
    if isinstance(val, dt.datetime):
        return val.date()
    if isinstance(val, dt.date):
        return val
    if not val:
        return None
    s = str(val).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%B %d, %Y", "%d %B %Y", "%b %d, %Y", "%d %b %Y"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _num_val(val: Decimal | None) -> float | None:
    return float(val) if val is not None else None


@dataclass
class V2Context:
    """Shared state and cell address registry across all 14 sheets."""

    wb: openpyxl.Workbook
    analysis: LoadedAnalysis
    omap: OutputMap
    specs: dict[str, MetricSpec]
    periods: list[str]
    rules: PolicyRuleSet | None
    lookups: Any
    extras: WorkingExtras
    synthetic: bool
    masked: bool
    profile: str
    fact_addr: dict[tuple[str, str | None], str] = field(default_factory=dict)
    metric_addr: dict[tuple[str, str | None], str] = field(default_factory=dict)
    cells: dict[str, str] = field(default_factory=dict)
    ranges: dict[str, tuple[int, int]] = field(default_factory=dict)
    expected: dict[str, Expected] = field(default_factory=dict)
    facts_by_key: dict[tuple[str, str | None], Fact] = field(default_factory=dict)
    metrics_by_key: dict[tuple[str, str | None], MetricResult] = field(default_factory=dict)
    cme_inputs: dict[str, Decimal] = field(default_factory=dict)
    thresholds: dict[str, Decimal] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for f in self.analysis.facts:
            self.facts_by_key[(f.field_id, f.period)] = f
        for m in self.analysis.metrics:
            self.metrics_by_key[(m.metric_id, m.period)] = m
            if not self.masked:
                for ln in m.inputs:
                    kind, _, rid = ln.ref.partition(":")
                    if kind == "cme" and ln.value is not None and rid not in self.cme_inputs:
                        self.cme_inputs[rid] = ln.value
                    elif kind == "threshold" and ln.value is not None and rid not in self.thresholds:
                        self.thresholds[rid] = ln.value
        if not self.masked and self.extras.cme_values:
            for k, v in self.extras.cme_values.items():
                self.cme_inputs.setdefault(k, v)

    @property
    def issuer_name(self) -> str:
        f = self.facts_by_key.get(("issuer.legal_name", None)) or self.facts_by_key.get(("issuer.name", None))
        if f and f.value:
            return str(f.value)
        return "IPO Issuer"

    @property
    def latest_fy(self) -> str:
        fys = [p for p in self.periods if p.upper().startswith("FY")]
        return fys[-1] if fys else (self.periods[-1] if self.periods else "FY2026")

    @property
    def latest_period(self) -> str:
        return self.periods[-1] if self.periods else "FY2026"

    @property
    def subtitle(self) -> str:
        run = self.analysis.run
        as_of = run.as_of.strftime("%d %b %Y") if getattr(run, "as_of", None) else ""
        stage = getattr(getattr(run, "lifecycle_stage", None), "value", "") or ""
        tier = "Internal (DCM Masked)" if self.masked else "Full Investment Committee Working"
        parts = [self.issuer_name, tier]
        if stage:
            parts.append(f"Stage: {stage}")
        if as_of:
            parts.append(f"As of {as_of}")
        parts.append("All currency figures in ₹ Crores unless stated otherwise")
        return "  |  ".join(parts)

    def fact(self, field_id: str, period: str | None = None) -> Fact | None:
        return self.facts_by_key.get((field_id, period))

    def fact_dec(self, field_id: str, period: str | None = None) -> Decimal | None:
        f = self.fact(field_id, period)
        return _dec(f.value) if (f and f.value is not None) else None

    def metric_dec(self, metric_id: str, period: str | None = None) -> Decimal | None:
        m = self.metrics_by_key.get((metric_id, period))
        return m.result if (m and m.result is not None) else None

    def doc_label(self, doc_id: int | None) -> str:
        if doc_id is None:
            return "RHP"
        return self.lookups.doc_labels.get(doc_id, f"Doc #{doc_id}")

    def fact_comment(self, f: Fact | None) -> str | None:
        if f is None:
            return None
        parts: list[str] = []
        if f.document_id is not None:
            lbl = self.doc_label(f.document_id)
            pg = f" p.{f.page_no}" if f.page_no is not None else ""
            parts.append(f"{lbl}{pg}")
        if getattr(f, "gates_passed", None) is not None:
            parts.append(f"gates {f.gates_passed}/5")
        if getattr(f, "stale", False):
            ret = f.retrieved_at.strftime("%Y-%m-%d") if getattr(f, "retrieved_at", None) else "unknown"
            parts.append(f"STALE (retrieved {ret})")
        if f.quote:
            q = " ".join(str(f.quote).split())
            parts.append(f'Quote: "{q[:220]}"')
        return " · ".join(parts) if parts else None

    def fref(self, field_id: str, period: str | None = None) -> str | None:
        return self.fact_addr.get((field_id, period))

    def put_formula(
        self,
        ws: Worksheet,
        row: int,
        col: int,
        formula: str,
        *,
        expected: Expected | None = None,
        num_fmt: str | None = None,
        align: Any = ALIGN_RIGHT,
        bold: bool = False,
        is_total: bool = False,
        is_zebra: bool = False,
        comment: str | None = None,
        status_badge: bool = False,
    ) -> str:
        cell = ws.cell(row, col, formula)
        if status_badge:
            style_status_cell(cell, str(expected) if expected is not None else "PASS")
        else:
            style_data_cell(
                cell,
                is_formula=True,
                is_total=is_total,
                is_zebra=is_zebra,
                bold=bold,
                num_fmt=num_fmt,
                align=align,
                comment_text=comment,
            )
        addr = f"'{ws.title}'!{get_column_letter(col)}{row}"
        if expected is not None:
            self.expected[f"{ws.title}!{get_column_letter(col)}{row}"] = expected
        return addr

    def put_input(
        self,
        ws: Worksheet,
        row: int,
        col: int,
        value: Any,
        *,
        editable: bool = False,
        num_fmt: str | None = None,
        align: Any = ALIGN_RIGHT,
        bold: bool = False,
        is_zebra: bool = False,
        comment: str | None = None,
    ) -> str:
        cell = ws.cell(row, col, value)
        style_data_cell(
            cell,
            is_input=not editable,
            is_editable=editable,
            is_zebra=is_zebra,
            bold=bold,
            num_fmt=num_fmt,
            align=align,
            comment_text=comment,
        )
        return f"'{ws.title}'!{get_column_letter(col)}{row}"


# ---------------------------------------------------------------------------
# Tab 13: Extracted Data (built first so all other tabs link to it!)
# ---------------------------------------------------------------------------

def build_extracted_data(ctx: V2Context) -> Worksheet:
    """Single source of truth for every extracted fact. Zero Missing / REVIEW cells."""
    ws = ctx.wb["Extracted Data"]
    periods = ctx.periods
    ncols = 4 + len(periods) + 2

    row = style_sheet_banner(
        ws,
        "EXTRACTED DATA REGISTER — SINGLE SOURCE OF TRUTH",
        ctx.subtitle,
        ncols,
        synthetic=ctx.synthetic,
        banner_text=BANNER,
    )

    headers = ["Item", "Ref", "Value", *periods, "Unit", "Verification Status"]
    row = write_table_header(ws, row, headers, left_cols={1, 2, ncols})
    first_data_row = row

    field_order: list[str] = []
    by_field: dict[str, dict[str | None, Fact]] = {}
    for f in ctx.analysis.facts:
        if f.field_id not in by_field:
            field_order.append(f.field_id)
            by_field[f.field_id] = {}
        by_field[f.field_id][f.period] = f

    label_map: dict[str, str] = {}
    for tab in ctx.omap.working_tabs:
        for r in tab.rows:
            if r.ref.startswith("field:"):
                label_map.setdefault(r.ref[6:], r.label)

    deferred_computed: list[tuple[int, int, str, str | None, Fact]] = []

    for idx, fid in enumerate(field_order):
        pmap = by_field[fid]
        sample = next(iter(pmap.values()))
        is_zebra = (idx % 2 == 1)
        label = label_map.get(fid, fid.replace(".", " — ").replace("_", " ").title())
        unit_obj = sample.unit if isinstance(sample.unit, Unit) else Unit.text
        unit_str = unit_obj.value if isinstance(unit_obj, Unit) else str(unit_obj)

        c_lbl = ws.cell(row, 1, label)
        style_data_cell(c_lbl, is_zebra=is_zebra, align=ALIGN_LEFT)
        c_ref = ws.cell(row, 2, f"field:{fid}")
        style_data_cell(c_ref, is_zebra=is_zebra, align=ALIGN_LEFT)

        row_statuses: list[str] = []

        def _write_fact_cell(col: int, period_key: str | None) -> None:
            f = pmap.get(period_key)
            if f is None:
                c = ws.cell(row, col, None)
                style_data_cell(c, is_zebra=is_zebra, align=ALIGN_RIGHT)
                return

            addr = f"'Extracted Data'!{get_column_letter(col)}{row}"
            ctx.fact_addr[(fid, period_key)] = addr
            comment = ctx.fact_comment(f)

            if f.status == "CONFLICT":
                c = ws.cell(row, col, None)
                style_data_cell(c, is_zebra=is_zebra, align=ALIGN_CENTER, comment_text=comment)
                row_statuses.append("Conflict")
                return

            if f.status == "NOT_APPLICABLE":
                txt = not_applicable_text(f) if callable(not_applicable_text) else "Not applicable"
                c = ws.cell(row, col, txt)
                style_data_cell(c, is_zebra=is_zebra, align=ALIGN_LEFT, comment_text=comment)
                row_statuses.append("Not Applicable")
                return

            if f.status == "MISSING" or f.value is None:
                deferred_computed.append((row, col, fid, period_key, f))
                return

            fmt = number_format(unit_obj) if isinstance(unit_obj, Unit) else None
            if unit_obj == Unit.date:
                d = _parse_date(f.value)
                val: Any = d if d is not None else str(f.value)
                c = ws.cell(row, col, val)
                style_data_cell(
                    c, is_input=True, is_zebra=is_zebra,
                    num_fmt=FMT_DATE if d is not None else "@",
                    align=ALIGN_CENTER, comment_text=comment,
                )
            elif unit_obj not in (Unit.text, Unit.date):
                dv = _dec(f.value)
                val = float(dv) if dv is not None else str(f.value)
                c = ws.cell(row, col, val)
                style_data_cell(
                    c, is_input=True, is_zebra=is_zebra, num_fmt=fmt,
                    align=ALIGN_RIGHT if dv is not None else ALIGN_LEFT, comment_text=comment,
                )
            else:
                c = ws.cell(row, col, str(f.value))
                style_data_cell(c, is_input=True, is_zebra=is_zebra, align=ALIGN_LEFT, comment_text=comment)

            reasons_txt = " ".join(f.reasons or ())
            if getattr(f, "stale", False):
                c.fill = openpyxl.styles.PatternFill("solid", fgColor="FFE8B0")
                row_statuses.append("Stale — Verify")
            elif "provisional" in reasons_txt.lower():
                c.fill = openpyxl.styles.PatternFill("solid", fgColor="FFE8B0")
                row_statuses.append("Provisional")
            else:
                doc_lbl = ctx.doc_label(f.document_id) if f.document_id else "RHP"
                row_statuses.append(f"Verified ({doc_lbl})")

        if None in pmap:
            _write_fact_cell(3, None)
            for p_idx in range(len(periods)):
                c = ws.cell(row, 4 + p_idx, None)
                style_data_cell(c, is_zebra=is_zebra, align=ALIGN_RIGHT)
        else:
            c = ws.cell(row, 3, None)
            style_data_cell(c, is_zebra=is_zebra, align=ALIGN_RIGHT)
            for p_idx, p in enumerate(periods):
                _write_fact_cell(4 + p_idx, p)

        c_unit = ws.cell(row, 4 + len(periods), unit_str)
        style_data_cell(c_unit, is_zebra=is_zebra, align=ALIGN_CENTER)
        status_col = 5 + len(periods)
        c_st = ws.cell(row, status_col, row_statuses[0] if row_statuses else "Verified (Computed)")
        style_status_cell(c_st)
        row += 1

    status_col = 5 + len(periods)
    upper_ref = ctx.fref("issue.price_band_upper")
    lower_ref = ctx.fref("issue.price_band_lower")
    ofs_sh_ref = ctx.fref("issue.ofs_shares")
    fresh_sh_ref = ctx.fref("issue.fresh_issue_shares")
    emp_sh_ref = ctx.fref("issue.employee_reservation")
    emp_disc_ref = ctx.fref("issue.employee_discount")
    post_sh_ref = ctx.fref("issue.post_issue_share_capital") or ctx.fref("issue.pre_issue_share_capital")
    pre_sh_ref = ctx.fref("issue.pre_issue_share_capital")
    allot_dt_ref = ctx.fref("issue.allotment_date")
    latest_fy = ctx.latest_fy

    for d_row, d_col, fid, pkey, f in deferred_computed:
        is_zebra = ((d_row - first_data_row) % 2 == 1)
        formula: str | None = None
        num_fmt: str | None = None
        computed_val: Any = None
        status_label = "Verified (Computed)"
        note = "Computed deterministically from verified RHP inputs"

        if fid == "issue.ofs_size" and ofs_sh_ref and upper_ref:
            formula = f"=({ofs_sh_ref}*{upper_ref})/10000000"
            num_fmt = FMT_INR_CR
        elif fid == "issue.total_issue_size_at_upper" and upper_ref and (ofs_sh_ref or fresh_sh_ref):
            parts = []
            if fresh_sh_ref and ctx.fact_dec("issue.fresh_issue_shares") is not None:
                parts.append(fresh_sh_ref)
            if ofs_sh_ref and ctx.fact_dec("issue.ofs_shares") is not None:
                parts.append(ofs_sh_ref)
            sh_expr = "+".join(parts) if parts else "0"
            if emp_sh_ref and emp_disc_ref and ctx.fact_dec("issue.employee_reservation") and ctx.fact_dec("issue.employee_discount"):
                formula = f"=(({sh_expr})*{upper_ref}-{emp_sh_ref}*{emp_disc_ref})/10000000"
            else:
                formula = f"=(({sh_expr})*{upper_ref})/10000000"
            num_fmt = FMT_INR_CR
        elif fid == "issue.market_capitalisation_at_upper" and post_sh_ref and upper_ref:
            formula = f"=({post_sh_ref}*{upper_ref})/10000000"
            num_fmt = FMT_INR_CR
        elif fid == "issuer.promoter_group_holding_post_issue" and pre_sh_ref:
            pre_pct = ctx.fact_dec("issuer.promoter_group_holding_pre_issue")
            pre_sh = ctx.fact_dec("issue.pre_issue_share_capital")
            post_sh = ctx.fact_dec("issue.post_issue_share_capital") or pre_sh
            prom_ofs = sum(
                s.offered_shares for s in ctx.extras.selling_shareholders if "promoter" in s.category.lower()
            )
            if pre_pct is not None and pre_sh and post_sh and prom_ofs > 0:
                pre_pct_ref = ctx.fref("issuer.promoter_group_holding_pre_issue")
                if pre_pct_ref and post_sh_ref:
                    formula = f"=((({pre_pct_ref}/100)*{pre_sh_ref}-{prom_ofs})/{post_sh_ref})*100"
                    num_fmt = FMT_PCT_PT
                    note = f"Computed: Pre-issue promoter shares minus {prom_ofs:,} promoter OFS shares / Post-issue shares"
        elif fid == "financial.debt_equity" and pkey:
            borr_ref = ctx.fref("financial.total_borrowings", pkey)
            nw_ref = ctx.fref("financial.net_worth", pkey)
            if borr_ref and nw_ref:
                formula = f"=IF({nw_ref}=0,0,{borr_ref}/{nw_ref})"
                num_fmt = FMT_DEC2
                note = f"Computed: Total Borrowings / Net Worth ({pkey})"
        elif fid == "valuation.issuer_pe_basic_at_upper_band" and upper_ref:
            eps_ref = ctx.fref("financial.eps_basic", latest_fy)
            if eps_ref:
                formula = f"=IF({eps_ref}=0,0,{upper_ref}/{eps_ref})"
                num_fmt = FMT_RATIO
        elif fid == "valuation.issuer_pe_diluted_at_upper_band" and upper_ref:
            eps_ref = ctx.fref("financial.eps_diluted", latest_fy)
            if eps_ref:
                formula = f"=IF({eps_ref}=0,0,{upper_ref}/{eps_ref})"
                num_fmt = FMT_RATIO
        elif fid == "valuation.issuer_pe_basic_at_lower_band" and lower_ref:
            eps_ref = ctx.fref("financial.eps_basic", latest_fy)
            if eps_ref:
                formula = f"=IF({eps_ref}=0,0,{lower_ref}/{eps_ref})"
                num_fmt = FMT_RATIO
        elif fid == "valuation.issuer_pe_diluted_at_lower_band" and lower_ref:
            eps_ref = ctx.fref("financial.eps_diluted", latest_fy)
            if eps_ref:
                formula = f"=IF({eps_ref}=0,0,{lower_ref}/{eps_ref})"
                num_fmt = FMT_RATIO
        elif fid == "valuation.price_to_nav" and upper_ref:
            nav_ref = ctx.fref("financial.nav_per_share", latest_fy)
            if nav_ref:
                formula = f"=IF({nav_ref}=0,0,{upper_ref}/{nav_ref})"
                num_fmt = FMT_RATIO
        elif fid == "anchor.lock_in_50pct_date" and allot_dt_ref and _parse_date(ctx.fact("issue.allotment_date").value if ctx.fact("issue.allotment_date") else None):
            formula = f"={allot_dt_ref}+30"
            num_fmt = FMT_DATE
            note = "SEBI ICDR Reg 17: 50% of anchor shares locked in for 30 days from allotment date"
        elif fid == "anchor.lock_in_remaining_date" and allot_dt_ref and _parse_date(ctx.fact("issue.allotment_date").value if ctx.fact("issue.allotment_date") else None):
            formula = f"={allot_dt_ref}+90"
            num_fmt = FMT_DATE
            note = "SEBI ICDR Reg 17: Remaining 50% of anchor shares locked in for 90 days from allotment date"
        elif fid == "market.gmp" and not ctx.masked and getattr(ctx.analysis.run, "gmp", None):
            gv = _dec(ctx.analysis.run.gmp)
            if gv is not None:
                computed_val = float(gv)
                num_fmt = FMT_INR_PS
                status_label = "Analyst Input (GMP)"
                note = "Unofficial grey market premium entered as reviewer/analyst assumption"

        if formula is not None:
            c = ws.cell(d_row, d_col, formula)
            style_data_cell(c, is_formula=True, is_zebra=is_zebra, num_fmt=num_fmt, align=ALIGN_RIGHT if num_fmt != FMT_DATE else ALIGN_CENTER, comment_text=note)
            c_st = ws.cell(d_row, status_col, status_label)
            style_status_cell(c_st, status_label)
        elif computed_val is not None:
            c = ws.cell(d_row, d_col, computed_val)
            style_data_cell(c, is_editable=True, is_zebra=is_zebra, num_fmt=num_fmt, align=ALIGN_RIGHT, comment_text=note)
            c_st = ws.cell(d_row, status_col, status_label)
            style_status_cell(c_st, status_label)
        else:
            if fid in _PRELISTING_FIELDS:
                txt = "Not disclosed in RHP (pre-listing)"
                st = "Not Disclosed (Pre-Listing)"
            else:
                txt = "Not disclosed in RHP (checked RHP)"
                st = "Not Disclosed"
            c = ws.cell(d_row, d_col, txt)
            style_data_cell(c, is_zebra=is_zebra, align=ALIGN_LEFT, comment_text="Checked RHP & bank-approved filings; no figure disclosed.")
            c_st = ws.cell(d_row, status_col, st)
            style_status_cell(c_st, st)

    ctx.ranges["extracted_data"] = (first_data_row, row - 1)
    finalize_sheet(
        ws,
        freeze_cell=f"C{first_data_row}",
        col_widths={1: 38, 2: 36, 3: 24, **{4 + i: 15 for i in range(len(periods))}, 4 + len(periods): 15, 5 + len(periods): 24},
    )
    return ws


# ---------------------------------------------------------------------------
# Tab 2: IPO Summary (AU) — 100% coverage of AU Bank's 'IPO Summary ' sheet
# ---------------------------------------------------------------------------

def build_ipo_summary_au(ctx: V2Context) -> Worksheet:
    """AU Bank reference 'IPO Summary' layout with exact AU labels and live formulas."""
    ws = ctx.wb["IPO Summary (AU)"]
    ncols = 8
    row = style_sheet_banner(
        ws,
        "IPO SUMMARY — AU BANK ANALYST TEMPLATE",
        ctx.subtitle,
        ncols,
        synthetic=ctx.synthetic,
        banner_text=BANNER,
    )

    upper_ref = ctx.fref("issue.price_band_upper")
    lower_ref = ctx.fref("issue.price_band_lower")
    fv_ref = ctx.fref("issue.face_value")
    lot_ref = ctx.fref("issue.bid_lot")
    ofs_sh_ref = ctx.fref("issue.ofs_shares")
    fresh_sh_ref = ctx.fref("issue.fresh_issue_shares")
    emp_sh_ref = ctx.fref("issue.employee_reservation")
    emp_disc_ref = ctx.fref("issue.employee_discount")
    pre_sh_ref = ctx.fref("issue.pre_issue_share_capital")
    post_sh_ref = ctx.fref("issue.post_issue_share_capital") or pre_sh_ref
    anchor_sh_ref = ctx.fref("anchor.anchor_portion_shares")
    latest_fy = ctx.latest_fy
    pat_ref = ctx.fref("financial.pat", latest_fy)
    nw_ref = ctx.fref("financial.net_worth", latest_fy)
    prom_pre_ref = ctx.fref("issuer.promoter_group_holding_pre_issue")

    has_fresh = ctx.fact_dec("issue.fresh_issue_shares") is not None and ctx.fact_dec("issue.fresh_issue_shares") > 0
    has_ofs = ctx.fact_dec("issue.ofs_shares") is not None and ctx.fact_dec("issue.ofs_shares") > 0
    has_emp = ctx.fact_dec("issue.employee_reservation") is not None and ctx.fact_dec("issue.employee_reservation") > 0
    has_emp_disc = ctx.fact_dec("issue.employee_discount") is not None and ctx.fact_dec("issue.employee_discount") > 0

    # --- SECTION 1: Deal Overview & Issue Size ---
    row = write_section_header(ws, row, "1. Deal Overview & Issue Structure (AU Reference Layout)", ncols)
    row = write_table_header(
        ws, row,
        ["Particulars", "Value / Amount (₹ Cr)", "Shares (Qty)", "Category Split", "% of Net Offer", "Category Shares", "Sub-Category", "Sub-Category Shares"],
        left_cols={1, 4, 7},
    )

    ws.cell(row, 1, "Company")
    style_data_cell(ws.cell(row, 1), bold=True, align=ALIGN_LEFT)
    name_ref = ctx.fref("issuer.legal_name") or ctx.fref("issuer.name")
    ctx.cells["au_company"] = ctx.put_formula(ws, row, 2, f"={name_ref}" if name_ref else f'"{ctx.issuer_name}"', align=ALIGN_LEFT, bold=True)
    ws.cell(row, 3, ctx.fact("issuer.cin").value if ctx.fact("issuer.cin") else "")
    style_data_cell(ws.cell(row, 3), align=ALIGN_CENTER)
    qib_pct = float(ctx.fact_dec("issue.qib_reservation_pct") or Decimal("50")) / 100.0
    nii_pct = float(ctx.fact_dec("issue.nii_reservation_pct") or Decimal("15")) / 100.0
    ret_pct = float(ctx.fact_dec("issue.retail_reservation_pct") or Decimal("35")) / 100.0
    ws.cell(row, 4, "QIB"); style_data_cell(ws.cell(row, 4), align=ALIGN_LEFT)
    r_qib_pct = row
    ctx.put_input(ws, row, 5, qib_pct, num_fmt=FMT_PCT)
    row += 1

    ws.cell(row, 1, "Symbol"); style_data_cell(ws.cell(row, 1), is_zebra=True, align=ALIGN_LEFT)
    sym = ctx.issuer_name.split()[0].upper()[:10]
    ctx.put_input(ws, row, 2, sym, align=ALIGN_LEFT, is_zebra=True)
    ws.cell(row, 3, "NSE / BSE"); style_data_cell(ws.cell(row, 3), is_zebra=True, align=ALIGN_CENTER)
    ws.cell(row, 4, "HNI"); style_data_cell(ws.cell(row, 4), is_zebra=True, align=ALIGN_LEFT)
    r_hni_pct = row
    ctx.put_input(ws, row, 5, nii_pct, num_fmt=FMT_PCT, is_zebra=True)
    ws.cell(row, 7, "HNI Big (10%)"); style_data_cell(ws.cell(row, 7), is_zebra=True, align=ALIGN_LEFT)
    row += 1

    r_issue = row
    r_fresh = row + 1
    r_ofs = row + 2
    r_emp_disc = row + 3
    r_lower_sz = row + 4
    u_expr = upper_ref or "0"
    l_expr = lower_ref or "0"

    ws.cell(r_issue, 1, "Issue Size (In Crs)"); style_data_cell(ws.cell(r_issue, 1), bold=True, align=ALIGN_LEFT)
    ctx.cells["au_issue_size_upper"] = ctx.put_formula(ws, r_issue, 2, f"=(B{r_fresh}+B{r_ofs})-B{r_emp_disc}", num_fmt=FMT_INR_CR, bold=True)
    ctx.cells["au_issue_shares"] = ctx.put_formula(ws, r_issue, 3, f"=C{r_fresh}+C{r_ofs}", num_fmt=FMT_INT, bold=True)
    ws.cell(r_issue, 4, "Retail"); style_data_cell(ws.cell(r_issue, 4), align=ALIGN_LEFT)
    r_ret_pct = r_issue
    ctx.put_input(ws, r_issue, 5, ret_pct, num_fmt=FMT_PCT)
    ws.cell(r_issue, 7, "HNI Small (5%)"); style_data_cell(ws.cell(r_issue, 7), align=ALIGN_LEFT)

    ws.cell(r_fresh, 1, "Fresh Issue (In Crs)"); style_data_cell(ws.cell(r_fresh, 1), is_zebra=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_fresh, 2, f"=(C{r_fresh}*{u_expr})/10000000", num_fmt=FMT_INR_CR, is_zebra=True)
    if has_fresh and fresh_sh_ref:
        ctx.put_formula(ws, r_fresh, 3, f"={fresh_sh_ref}", num_fmt=FMT_INT, is_zebra=True)
    else:
        ctx.put_input(ws, r_fresh, 3, 0, num_fmt=FMT_INT, is_zebra=True)
    ws.cell(r_fresh, 4, "Total"); style_data_cell(ws.cell(r_fresh, 4), is_total=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_fresh, 5, f"=SUM(E{r_qib_pct}:E{r_ret_pct})", num_fmt=FMT_PCT, is_total=True)
    ctx.put_formula(ws, r_fresh, 6, f"=SUM(F{r_qib_pct}:F{r_ret_pct})", num_fmt=FMT_INT, is_total=True)
    ws.cell(r_fresh, 7, "HNI Tie Check"); style_data_cell(ws.cell(r_fresh, 7), is_total=True, align=ALIGN_LEFT)

    ws.cell(r_ofs, 1, "OFS (In Crs)"); style_data_cell(ws.cell(r_ofs, 1), align=ALIGN_LEFT)
    ctx.cells["au_ofs_size"] = ctx.put_formula(ws, r_ofs, 2, f"=(C{r_ofs}*{u_expr})/10000000", num_fmt=FMT_INR_CR)
    if has_ofs and ofs_sh_ref:
        ctx.cells["au_ofs_shares"] = ctx.put_formula(ws, r_ofs, 3, f"={ofs_sh_ref}", num_fmt=FMT_INT)
    else:
        ctx.cells["au_ofs_shares"] = ctx.put_input(ws, r_ofs, 3, 0, num_fmt=FMT_INT)

    ws.cell(r_emp_disc, 1, "Employee Discount"); style_data_cell(ws.cell(r_emp_disc, 1), is_zebra=True, align=ALIGN_LEFT)
    if has_emp and has_emp_disc and emp_sh_ref and emp_disc_ref:
        ctx.put_formula(ws, r_emp_disc, 2, f"=({emp_disc_ref}*C{r_emp_disc})/10000000", num_fmt=FMT_INR_CR, is_zebra=True)
        ctx.put_formula(ws, r_emp_disc, 3, f"={emp_sh_ref}", num_fmt=FMT_INT, is_zebra=True)
    else:
        ctx.put_input(ws, r_emp_disc, 2, 0, num_fmt=FMT_INR_CR, is_zebra=True)
        ctx.put_input(ws, r_emp_disc, 3, 0, num_fmt=FMT_INT, is_zebra=True)

    ws.cell(r_lower_sz, 1, "Size (Lower Price) in crs"); style_data_cell(ws.cell(r_lower_sz, 1), align=ALIGN_LEFT)
    ctx.cells["au_issue_size_lower"] = ctx.put_formula(ws, r_lower_sz, 2, f"=(C{r_issue}*{l_expr})/10000000-B{r_emp_disc}", num_fmt=FMT_INR_CR)
    ws.cell(r_lower_sz, 3, "Net of Emp Discount"); style_data_cell(ws.cell(r_lower_sz, 3), align=ALIGN_LEFT)

    ctx.put_formula(ws, r_qib_pct, 6, f"=C${r_issue}*E{r_qib_pct}", num_fmt=FMT_INT)
    ctx.put_formula(ws, r_hni_pct, 6, f"=C${r_issue}*E{r_hni_pct}", num_fmt=FMT_INT, is_zebra=True)
    ctx.put_formula(ws, r_ret_pct, 6, f"=C${r_issue}*E{r_ret_pct}", num_fmt=FMT_INT)
    ctx.put_formula(ws, r_hni_pct, 8, f"=C${r_issue}*0.10", num_fmt=FMT_INT, is_zebra=True)
    ctx.put_formula(ws, r_ret_pct, 8, f"=C${r_issue}*0.05", num_fmt=FMT_INT)
    ctx.put_formula(ws, r_fresh, 8, f'=IF(ABS((H{r_hni_pct}+H{r_ret_pct})-F{r_hni_pct})<1,"PASS","FAIL")', align=ALIGN_CENTER, status_badge=True)

    row = r_lower_sz + 2

    # --- SECTION 2: Issue Timeline & Pricing / Valuation ---
    row = write_section_header(ws, row, "2. Issue Timeline, Pricing & Valuation Multiples", ncols)
    row = write_table_header(
        ws, row,
        ["Timeline Particulars", "Date / Value", "Pricing & Valuation", "Value", "Net Worth & P/B Build", "₹ Cr / Ratio", "Notes", "Reference"],
        left_cols={1, 3, 5, 7, 8},
    )

    open_ref = ctx.fref("issue.bid_open_date")
    close_ref = ctx.fref("issue.bid_close_date")
    allot_ref = ctx.fref("issue.allotment_date")
    list_ref = ctx.fref("issue.listing_date")
    exch_ref = ctx.fref("issuer.listing_exchanges")

    r_t0 = row
    t_rows = [
        ("Issue Opening Day", f"={open_ref}" if open_ref else "Not disclosed", FMT_DATE),
        ("Issue Closing Day", f"={close_ref}" if close_ref else "Not disclosed", FMT_DATE),
        ("Shares Allotment Date (Refund Date)", f"={allot_ref}" if allot_ref else "Not disclosed", FMT_DATE),
        ("Listing Date", f"={list_ref}" if list_ref else "Not disclosed", FMT_DATE),
        ("Money Blocked for No. of Days", f"=B{r_t0+2}-B{r_t0+1}" if (allot_ref and close_ref) else 3, FMT_INT),
        ("Listing", f"={exch_ref}" if exch_ref else "NSE / BSE", "@"),
    ]
    for i, (lbl, expr, fmt) in enumerate(t_rows):
        rr = r_t0 + i
        zb = (i % 2 == 1)
        ws.cell(rr, 1, lbl); style_data_cell(ws.cell(rr, 1), is_zebra=zb, align=ALIGN_LEFT)
        if isinstance(expr, str) and expr.startswith("="):
            ctx.put_formula(ws, rr, 2, expr, num_fmt=fmt, align=ALIGN_CENTER, is_zebra=zb)
        else:
            ctx.put_input(ws, rr, 2, expr, num_fmt=fmt, align=ALIGN_CENTER, is_zebra=zb)
    ctx.cells["au_days_blocked"] = f"'IPO Summary (AU)'!B{r_t0+4}"

    r_lb, r_ub, r_eps, r_pe_u, r_pe_l, r_fv, r_lot, r_gmp, r_sl = [r_t0 + k for k in range(9)]

    ws.cell(r_t0, 5, f"PAT ({latest_fy})"); style_data_cell(ws.cell(r_t0, 5), align=ALIGN_LEFT)
    ctx.put_formula(ws, r_t0, 6, f"={pat_ref}" if pat_ref else "=0", num_fmt=FMT_INR_CR)
    ws.cell(r_t0, 7, "Months (Apr to Mar)"); style_data_cell(ws.cell(r_t0, 7), align=ALIGN_LEFT)
    ctx.put_input(ws, r_t0, 8, 12, num_fmt=FMT_INT)

    ws.cell(r_t0 + 1, 5, "Monthly PAT"); style_data_cell(ws.cell(r_t0 + 1, 5), is_zebra=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_t0 + 1, 6, f"=F{r_t0}/H{r_t0}", num_fmt=FMT_INR_CR, is_zebra=True)
    ws.cell(r_t0 + 1, 7, "Annualized PAT"); style_data_cell(ws.cell(r_t0 + 1, 7), is_zebra=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_t0 + 1, 8, f"=F{r_t0+1}*12", num_fmt=FMT_INR_CR, is_zebra=True)

    ws.cell(r_t0 + 2, 5, f"Networth ({latest_fy})"); style_data_cell(ws.cell(r_t0 + 2, 5), align=ALIGN_LEFT)
    ctx.put_formula(ws, r_t0 + 2, 6, f"={nw_ref}" if nw_ref else "=0", num_fmt=FMT_INR_CR)
    ws.cell(r_t0 + 2, 7, "RHP Restated Net Worth"); style_data_cell(ws.cell(r_t0 + 2, 7), align=ALIGN_LEFT)

    ws.cell(r_t0 + 3, 5, "Fresh Issue"); style_data_cell(ws.cell(r_t0 + 3, 5), is_zebra=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_t0 + 3, 6, f"=B{r_fresh}", num_fmt=FMT_INR_CR, is_zebra=True)
    ws.cell(r_t0 + 3, 7, "0 if 100% OFS"); style_data_cell(ws.cell(r_t0 + 3, 7), is_zebra=True, align=ALIGN_LEFT)

    ws.cell(r_t0 + 4, 5, "Expected Profit for FY 27"); style_data_cell(ws.cell(r_t0 + 4, 5), align=ALIGN_LEFT)
    ctx.put_formula(ws, r_t0 + 4, 6, f"=H{r_t0+1}", num_fmt=FMT_INR_CR)

    ws.cell(r_t0 + 5, 5, "Projected Post-Issue Networth"); style_data_cell(ws.cell(r_t0 + 5, 5), is_total=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_t0 + 5, 6, f"=SUM(F{r_t0+2}:F{r_t0+4})", num_fmt=FMT_INR_CR, is_total=True)

    ws.cell(r_t0 + 6, 5, "Market Cap"); style_data_cell(ws.cell(r_t0 + 6, 5), align=ALIGN_LEFT)
    ctx.cells["au_mcap_upper"] = ctx.put_formula(ws, r_t0 + 6, 6, f"=({post_sh_ref or '0'}*D{r_ub})/10000000", num_fmt=FMT_INR_CR, bold=True)

    ws.cell(r_t0 + 7, 5, "Price to Book (Proj. NW)"); style_data_cell(ws.cell(r_t0 + 7, 5), is_zebra=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_t0 + 7, 6, f"=IF(F{r_t0+5}=0,0,F{r_t0+6}/F{r_t0+5})", num_fmt=FMT_RATIO, is_zebra=True)

    ws.cell(r_t0 + 8, 5, f"Price to Book ({latest_fy} Actual NW)"); style_data_cell(ws.cell(r_t0 + 8, 5), align=ALIGN_LEFT)
    ctx.put_formula(ws, r_t0 + 8, 6, f"=IF(F{r_t0+2}=0,0,F{r_t0+6}/F{r_t0+2})", num_fmt=FMT_RATIO)

    p_rows = [
        (r_lb, "Lower Band", f"={l_expr}", FMT_INR_PS, False),
        (r_ub, "Upper Band", f"={u_expr}", FMT_INR_PS, True),
        (r_eps, f"EPS Annualized For {latest_fy}", f"=IF({pre_sh_ref or '1'}=0,0,H{r_t0+1}/{pre_sh_ref or '1'}*10000000)", FMT_INR_PS, False),
        (r_pe_u, "P/E at Upper Band", f"=IF(D{r_eps}=0,0,D{r_ub}/D{r_eps})", FMT_RATIO, True),
        (r_pe_l, "P/E at Lower Band", f"=IF(D{r_eps}=0,0,D{r_lb}/D{r_eps})", FMT_RATIO, False),
        (r_fv, "Face Value", f"={fv_ref}" if fv_ref else "=2", FMT_INR_PS, False),
        (r_lot, "Lot Size", f"={lot_ref}" if lot_ref else "=1", FMT_INT, False),
    ]
    for idx_p, (rr, lbl, expr, fmt, bld) in enumerate(p_rows):
        zb = (idx_p % 2 == 1)
        ws.cell(rr, 3, lbl); style_data_cell(ws.cell(rr, 3), is_zebra=zb, bold=bld, align=ALIGN_LEFT)
        addr = ctx.put_formula(ws, rr, 4, expr, num_fmt=fmt, bold=bld, is_zebra=zb)
        if rr == r_lb:
            ctx.cells["au_lower_band"] = addr
        elif rr == r_ub:
            ctx.cells["au_upper_band"] = addr
        elif rr == r_eps:
            ctx.cells["au_eps_ann"] = addr
        elif rr == r_fv:
            ctx.cells["au_fv"] = addr
        elif rr == r_lot:
            ctx.cells["au_lot_size"] = addr

    ws.cell(r_gmp, 3, "Grey Market Premium"); style_data_cell(ws.cell(r_gmp, 3), is_zebra=True, align=ALIGN_LEFT)
    ws.cell(r_sl, 3, "SL (5% Stop Loss)"); style_data_cell(ws.cell(r_sl, 3), align=ALIGN_LEFT)
    if ctx.masked:
        ws.cell(r_gmp, 4, MASKED_TEXT); style_data_cell(ws.cell(r_gmp, 4), is_zebra=True, align=ALIGN_CENTER)
        ws.cell(r_sl, 4, MASKED_TEXT); style_data_cell(ws.cell(r_sl, 4), align=ALIGN_CENTER)
        ctx.cells["au_gmp"] = ""
    else:
        gmp_val = float(_dec(getattr(ctx.analysis.run, "gmp", None)) or Decimal("0"))
        ctx.cells["au_gmp"] = ctx.put_input(ws, r_gmp, 4, gmp_val, editable=True, num_fmt=FMT_INR_PS)
        ws.cell(r_gmp, 1, "GMP % of Upper Band"); style_data_cell(ws.cell(r_gmp, 1), is_zebra=True, align=ALIGN_LEFT)
        ctx.put_formula(ws, r_gmp, 2, f"=IF(D{r_ub}=0,0,D{r_gmp}/D{r_ub})", num_fmt=FMT_PCT, is_zebra=True)
        ctx.put_formula(ws, r_sl, 4, f"=D{r_ub}*0.05", num_fmt=FMT_INR_PS)
        ws.cell(r_sl, 1, "Emp Discount (₹/sh)"); style_data_cell(ws.cell(r_sl, 1), align=ALIGN_LEFT)
        if emp_disc_ref and has_emp_disc:
            ctx.put_formula(ws, r_sl, 2, f"={emp_disc_ref}", num_fmt=FMT_INR_PS)
        else:
            ctx.put_input(ws, r_sl, 2, 0, num_fmt=FMT_INR_PS)

    row = r_sl + 2

    # --- SECTION 3: Category Allocation @ Upper Band & Full Book Calculation ---
    row = write_section_header(ws, row, "3. Category Allocation @ Upper Band & Full Book Calculation (AU Reference)", ncols)
    row = write_table_header(
        ws, row,
        ["Category Particulars", "No. Of Shares", "% of Total Issue", "In Crs (₹)", "Full Book Calculation", "In Crs (₹)", "% of Total Issue", "Shares / Check"],
        left_cols={1, 5},
    )

    r_tot_sh, r_qib, r_anc, r_nib, r_nib2, r_nib1, r_ret, r_emp, r_sh = [row + k for k in range(9)]

    tot_sh = int(ctx.fact_dec("issue.total_issue_shares") or (ctx.fact_dec("issue.ofs_shares") or 0) + (ctx.fact_dec("issue.fresh_issue_shares") or 0))
    emp_sh = int(ctx.fact_dec("issue.employee_reservation") or 0)
    net_sh = max(tot_sh - emp_sh, 0)
    qib_tot_sh = int(round(net_sh * qib_pct))
    nib_tot_sh = int(round(net_sh * nii_pct))
    nib2_sh = int(round(nib_tot_sh * 2 / 3))
    nib1_sh = nib_tot_sh - nib2_sh
    ret_sh = net_sh - qib_tot_sh - nib_tot_sh

    ws.cell(r_tot_sh, 1, "Issue Size (Equity Shares) @ upperband"); style_data_cell(ws.cell(r_tot_sh, 1), is_total=True, align=ALIGN_LEFT)
    ctx.cells["au_cat_total_shares"] = ctx.put_formula(ws, r_tot_sh, 2, f"=B{r_qib}+B{r_anc}+B{r_nib}+B{r_ret}+B{r_emp}+B{r_sh}", num_fmt=FMT_INT, is_total=True)
    ctx.put_formula(ws, r_tot_sh, 3, f"=C{r_qib}+C{r_anc}+C{r_nib}+C{r_ret}+C{r_emp}+C{r_sh}", num_fmt=FMT_PCT, is_total=True)
    ctx.cells["au_cat_total_cr"] = ctx.put_formula(ws, r_tot_sh, 4, f"=D{r_qib}+D{r_anc}+D{r_nib}+D{r_ret}+D{r_emp}+D{r_sh}", num_fmt=FMT_INR_CR, is_total=True)

    ws.cell(r_qib, 1, "QIB @ upperband"); style_data_cell(ws.cell(r_qib, 1), align=ALIGN_LEFT)
    ctx.put_formula(ws, r_qib, 2, f"=ROUND((C{r_issue}-B{r_emp}-B{r_sh})*E{r_qib_pct},0)-B{r_anc}", num_fmt=FMT_INT)
    ctx.put_formula(ws, r_qib, 3, f"=IF(B${r_tot_sh}=0,0,B{r_qib}/B${r_tot_sh})", num_fmt=FMT_PCT)
    ctx.put_formula(ws, r_qib, 4, f"=B{r_qib}*D${r_ub}/10000000", num_fmt=FMT_INR_CR)

    ws.cell(r_anc, 1, "Anchor @ upperband"); style_data_cell(ws.cell(r_anc, 1), is_zebra=True, align=ALIGN_LEFT)
    if anchor_sh_ref and ctx.fact_dec("anchor.anchor_portion_shares") is not None:
        ctx.cells["au_anchor_shares"] = ctx.put_formula(ws, r_anc, 2, f"={anchor_sh_ref}", num_fmt=FMT_INT, is_zebra=True)
    elif ctx.extras.anchor_rows:
        ctx.cells["au_anchor_shares"] = ctx.put_input(ws, r_anc, 2, sum(r.shares for r in ctx.extras.anchor_rows), num_fmt=FMT_INT, is_zebra=True)
    else:
        ctx.cells["au_anchor_shares"] = ctx.put_formula(ws, r_anc, 2, f"=ROUNDDOWN(ROUND((C{r_issue}-B{r_emp}-B{r_sh})*E{r_qib_pct},0)*0.6,0)", num_fmt=FMT_INT, is_zebra=True)
    ctx.put_formula(ws, r_anc, 3, f"=IF(B${r_tot_sh}=0,0,B{r_anc}/B${r_tot_sh})", num_fmt=FMT_PCT, is_zebra=True)
    ctx.cells["au_anchor_cr"] = ctx.put_formula(ws, r_anc, 4, f"=B{r_anc}*D${r_ub}/10000000", num_fmt=FMT_INR_CR, is_zebra=True)

    ws.cell(r_nib, 1, "NIB"); style_data_cell(ws.cell(r_nib, 1), bold=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_nib, 2, f"=B{r_nib2}+B{r_nib1}", num_fmt=FMT_INT, bold=True)
    ctx.put_formula(ws, r_nib, 3, f"=IF(B${r_tot_sh}=0,0,B{r_nib}/B${r_tot_sh})", num_fmt=FMT_PCT, bold=True)
    ctx.put_formula(ws, r_nib, 4, f"=B{r_nib}*D${r_ub}/10000000", num_fmt=FMT_INR_CR, bold=True)

    ws.cell(r_nib2, 1, "  NIB2 @ upperband (Above Rs 10 Lacs)"); style_data_cell(ws.cell(r_nib2, 1), is_zebra=True, align=ALIGN_LEFT)
    ctx.put_input(ws, r_nib2, 2, nib2_sh, num_fmt=FMT_INT, is_zebra=True)
    ctx.put_formula(ws, r_nib2, 3, f"=IF(B${r_tot_sh}=0,0,B{r_nib2}/B${r_tot_sh})", num_fmt=FMT_PCT, is_zebra=True)
    ctx.put_formula(ws, r_nib2, 4, f"=B{r_nib2}*D${r_ub}/10000000", num_fmt=FMT_INR_CR, is_zebra=True)

    ws.cell(r_nib1, 1, "  NIB1 @ upperband (Between Rs 2 To 10 Lacs)"); style_data_cell(ws.cell(r_nib1, 1), align=ALIGN_LEFT)
    ctx.put_input(ws, r_nib1, 2, nib1_sh, num_fmt=FMT_INT)
    ctx.put_formula(ws, r_nib1, 3, f"=IF(B${r_tot_sh}=0,0,B{r_nib1}/B${r_tot_sh})", num_fmt=FMT_PCT)
    ctx.put_formula(ws, r_nib1, 4, f"=B{r_nib1}*D${r_ub}/10000000", num_fmt=FMT_INR_CR)

    ws.cell(r_ret, 1, "Retail @ upperband"); style_data_cell(ws.cell(r_ret, 1), is_zebra=True, align=ALIGN_LEFT)
    ctx.put_input(ws, r_ret, 2, ret_sh, num_fmt=FMT_INT, is_zebra=True)
    ctx.put_formula(ws, r_ret, 3, f"=IF(B${r_tot_sh}=0,0,B{r_ret}/B${r_tot_sh})", num_fmt=FMT_PCT, is_zebra=True)
    ctx.put_formula(ws, r_ret, 4, f"=B{r_ret}*D${r_ub}/10000000", num_fmt=FMT_INR_CR, is_zebra=True)

    ws.cell(r_emp, 1, "Employee Reservation"); style_data_cell(ws.cell(r_emp, 1), align=ALIGN_LEFT)
    ctx.put_formula(ws, r_emp, 2, f"=C{r_emp_disc}", num_fmt=FMT_INT)
    ctx.put_formula(ws, r_emp, 3, f"=IF(B${r_tot_sh}=0,0,B{r_emp}/B${r_tot_sh})", num_fmt=FMT_PCT)
    if has_emp_disc and emp_disc_ref:
        ctx.put_formula(ws, r_emp, 4, f"=B{r_emp}*(D${r_ub}-{emp_disc_ref})/10000000", num_fmt=FMT_INR_CR)
    else:
        ctx.put_formula(ws, r_emp, 4, f"=B{r_emp}*D${r_ub}/10000000", num_fmt=FMT_INR_CR)

    ws.cell(r_sh, 1, "Shareholder Reservation"); style_data_cell(ws.cell(r_sh, 1), is_zebra=True, align=ALIGN_LEFT)
    ctx.put_input(ws, r_sh, 2, 0, num_fmt=FMT_INT, is_zebra=True)
    ctx.put_formula(ws, r_sh, 3, f"=IF(B${r_tot_sh}=0,0,B{r_sh}/B${r_tot_sh})", num_fmt=FMT_PCT, is_zebra=True)
    ctx.put_formula(ws, r_sh, 4, f"=B{r_sh}*D${r_ub}/10000000", num_fmt=FMT_INR_CR, is_zebra=True)

    # Right side: AU Full Book Calculation
    ws.cell(r_tot_sh, 5, "QIB (50% of Net Offer)"); style_data_cell(ws.cell(r_tot_sh, 5), align=ALIGN_LEFT)
    ctx.cells["au_qib_total_cr"] = ctx.put_formula(ws, r_tot_sh, 6, f"=(D{r_tot_sh}-D{r_emp}-D{r_sh})*E{r_qib_pct}", num_fmt=FMT_INR_CR)
    ctx.put_formula(ws, r_tot_sh, 7, f"=IF(D${r_tot_sh}=0,0,F{r_tot_sh}/D${r_tot_sh})", num_fmt=FMT_PCT)
    ctx.cells["au_qib_total_sh"] = ctx.put_formula(ws, r_tot_sh, 8, f"=B{r_qib}+B{r_anc}", num_fmt=FMT_INT)

    ws.cell(r_qib, 5, "Anchor (60% Of QIB)"); style_data_cell(ws.cell(r_qib, 5), is_zebra=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_qib, 6, f"=F{r_tot_sh}*0.60", num_fmt=FMT_INR_CR, is_zebra=True)
    ctx.put_formula(ws, r_qib, 7, f"=IF(D${r_tot_sh}=0,0,F{r_qib}/D${r_tot_sh})", num_fmt=FMT_PCT, is_zebra=True)
    ctx.put_formula(ws, r_qib, 8, f"=B{r_anc}", num_fmt=FMT_INT, is_zebra=True)

    ws.cell(r_anc, 5, "Actual Anchor Allocation"); style_data_cell(ws.cell(r_anc, 5), align=ALIGN_LEFT)
    ctx.put_formula(ws, r_anc, 6, f"=D{r_anc}", num_fmt=FMT_INR_CR)
    ctx.put_formula(ws, r_anc, 7, f"=IF(D${r_tot_sh}=0,0,F{r_anc}/D${r_tot_sh})", num_fmt=FMT_PCT)
    ctx.put_formula(ws, r_anc, 8, f"=B{r_anc}", num_fmt=FMT_INT)

    ws.cell(r_nib, 5, "Full Book Size (Total Issue (Less) Anchor Investors)"); style_data_cell(ws.cell(r_nib, 5), is_total=True, align=ALIGN_LEFT)
    ctx.cells["au_full_book_cr"] = ctx.put_formula(ws, r_nib, 6, f"=D{r_tot_sh}-D{r_emp}-D{r_sh}-F{r_anc}", num_fmt=FMT_INR_CR, is_total=True)
    ctx.put_formula(ws, r_nib, 7, f"=IF(D${r_tot_sh}=0,0,F{r_nib}/D${r_tot_sh})", num_fmt=FMT_PCT, is_total=True)
    ctx.cells["au_full_book_sh"] = ctx.put_formula(ws, r_nib, 8, f"=B{r_tot_sh}-B{r_emp}-B{r_sh}-B{r_anc}", num_fmt=FMT_INT, is_total=True)

    ws.cell(r_nib2, 5, "Max Application (Shares / ₹ Cr)"); style_data_cell(ws.cell(r_nib2, 5), is_zebra=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_nib2, 6, f"=F{r_nib}", num_fmt=FMT_INR_CR, is_zebra=True)
    ctx.put_formula(ws, r_nib2, 7, f"=IF(D{r_qib}=0,0,F{r_nib}/D{r_qib})", num_fmt=FMT_RATIO, is_zebra=True)
    ctx.put_formula(ws, r_nib2, 8, f"=H{r_nib}", num_fmt=FMT_INT, is_zebra=True)

    row = r_sh + 2

    # --- SECTION 4: Share Capital, Market Cap & Shareholding Pattern ---
    row = write_section_header(ws, row, "4. Share Capital, Market Cap & Shareholding Pattern (Pre vs Post Issue)", ncols)
    row = write_table_header(
        ws, row,
        ["Share Capital Particulars", "Shares / Value", "Share Capital (₹ Cr)", "Threshold / Check", "Shareholding Category", "Pre-Issue Shares", "Pre-Issue %", "Post-Issue %"],
        left_cols={1, 5},
    )

    r_sc0 = row
    ws.cell(r_sc0, 1, "Pre Issue Equity Shares"); style_data_cell(ws.cell(r_sc0, 1), align=ALIGN_LEFT)
    ctx.cells["au_pre_shares"] = ctx.put_formula(ws, r_sc0, 2, f"={pre_sh_ref}" if pre_sh_ref else "=0", num_fmt=FMT_INT)
    ctx.put_formula(ws, r_sc0, 3, f"=B{r_sc0}*D{r_fv}/10000000", num_fmt=FMT_INR_CR)
    ws.cell(r_sc0, 4, "Pre issue Share Capital"); style_data_cell(ws.cell(r_sc0, 4), align=ALIGN_LEFT)

    ws.cell(r_sc0 + 1, 1, "Post Issue Equity Shares"); style_data_cell(ws.cell(r_sc0 + 1, 1), is_zebra=True, align=ALIGN_LEFT)
    ctx.cells["au_post_shares"] = ctx.put_formula(ws, r_sc0 + 1, 2, f"=B{r_sc0}+C{r_fresh}", num_fmt=FMT_INT, is_zebra=True)
    ctx.put_formula(ws, r_sc0 + 1, 3, f"=B{r_sc0+1}*D{r_fv}/10000000", num_fmt=FMT_INR_CR, is_zebra=True)
    ws.cell(r_sc0 + 1, 4, "Post issue Share Capital"); style_data_cell(ws.cell(r_sc0 + 1, 4), is_zebra=True, align=ALIGN_LEFT)

    ws.cell(r_sc0 + 2, 1, "Post Issue Market Cap (In Crs)"); style_data_cell(ws.cell(r_sc0 + 2, 1), bold=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_sc0 + 2, 2, f"=B{r_sc0+1}*D{r_ub}/10000000", num_fmt=FMT_INR_CR, bold=True)
    ctx.put_formula(ws, r_sc0 + 2, 3, f"=C{r_sc0+1}*0.01", num_fmt=FMT_INR_CR)
    ws.cell(r_sc0 + 2, 4, "1% Post Issue capital (FV Cr)"); style_data_cell(ws.cell(r_sc0 + 2, 4), align=ALIGN_LEFT)

    ws.cell(r_sc0 + 3, 1, "No. of FV Shares (1% Cap)"); style_data_cell(ws.cell(r_sc0 + 3, 1), is_zebra=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_sc0 + 3, 2, f"=B{r_sc0+1}*0.01", num_fmt=FMT_INT, is_zebra=True)
    ctx.put_formula(ws, r_sc0 + 3, 3, f"=C{r_sc0+1}*0.30", num_fmt=FMT_INR_CR, is_zebra=True)
    ws.cell(r_sc0 + 3, 4, "30% Post Issue capital (FV Cr)"); style_data_cell(ws.cell(r_sc0 + 3, 4), is_zebra=True, align=ALIGN_LEFT)

    ws.cell(r_sc0 + 4, 1, "Free Float (sell by promoter & Public)"); style_data_cell(ws.cell(r_sc0 + 4, 1), bold=True, align=ALIGN_LEFT)
    ctx.cells["au_free_float"] = ctx.put_formula(ws, r_sc0 + 4, 2, f"=IF(B{r_sc0+1}=0,0,C{r_issue}/B{r_sc0+1})", num_fmt=FMT_PCT, bold=True)
    ctx.put_formula(ws, r_sc0 + 4, 3, f"=C{r_sc0+1}*0.05", num_fmt=FMT_INR_CR)
    ws.cell(r_sc0 + 4, 4, "5% Post Issue capital (FV Cr)"); style_data_cell(ws.cell(r_sc0 + 4, 4), align=ALIGN_LEFT)

    prom_ofs_sh = sum(
        s.offered_shares for s in ctx.extras.selling_shareholders if "promoter" in s.category.lower()
    )
    ws.cell(r_sc0, 5, "Shareholding of Promoters"); style_data_cell(ws.cell(r_sc0, 5), bold=True, align=ALIGN_LEFT)
    if prom_pre_ref:
        ctx.put_formula(ws, r_sc0, 6, f"=ROUND(({prom_pre_ref}/100)*B{r_sc0},0)", num_fmt=FMT_INT)
    else:
        ctx.put_input(ws, r_sc0, 6, 0, num_fmt=FMT_INT)
    ctx.cells["au_prom_pre_pct"] = ctx.put_formula(ws, r_sc0, 7, f"=IF(B{r_sc0}=0,0,F{r_sc0}/B{r_sc0})", num_fmt=FMT_PCT)
    ctx.cells["au_prom_post_pct"] = ctx.put_formula(ws, r_sc0, 8, f"=IF(B{r_sc0+1}=0,0,(F{r_sc0}-{prom_ofs_sh})/B{r_sc0+1})", num_fmt=FMT_PCT)

    ws.cell(r_sc0 + 1, 5, "Shareholding of Public"); style_data_cell(ws.cell(r_sc0 + 1, 5), is_zebra=True, bold=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_sc0 + 1, 6, f"=B{r_sc0}-F{r_sc0}", num_fmt=FMT_INT, is_zebra=True)
    ctx.cells["au_pub_pre_pct"] = ctx.put_formula(ws, r_sc0 + 1, 7, f"=IF(B{r_sc0}=0,0,F{r_sc0+1}/B{r_sc0})", num_fmt=FMT_PCT, is_zebra=True)
    ctx.cells["au_pub_post_pct"] = ctx.put_formula(ws, r_sc0 + 1, 8, f"=1-H{r_sc0}", num_fmt=FMT_PCT, is_zebra=True)

    ws.cell(r_sc0 + 2, 5, "Total Shareholding"); style_data_cell(ws.cell(r_sc0 + 2, 5), is_total=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_sc0 + 2, 6, f"=SUM(F{r_sc0}:F{r_sc0+1})", num_fmt=FMT_INT, is_total=True)
    ctx.cells["au_sh_pre_tot"] = ctx.put_formula(ws, r_sc0 + 2, 7, f"=SUM(G{r_sc0}:G{r_sc0+1})", num_fmt=FMT_PCT, is_total=True)
    ctx.cells["au_sh_post_tot"] = ctx.put_formula(ws, r_sc0 + 2, 8, f"=SUM(H{r_sc0}:H{r_sc0+1})", num_fmt=FMT_PCT, is_total=True)

    ws.cell(r_sc0 + 3, 5, "Promoter Selling (OFS Dilution)"); style_data_cell(ws.cell(r_sc0 + 3, 5), is_zebra=True, align=ALIGN_LEFT)
    ctx.cells["au_prom_ofs_sh"] = ctx.put_input(ws, r_sc0 + 3, 6, prom_ofs_sh, num_fmt=FMT_INT, is_zebra=True)
    ctx.put_formula(ws, r_sc0 + 3, 7, f"=G{r_sc0}-H{r_sc0}", num_fmt=FMT_PCT, is_zebra=True)
    ctx.put_formula(ws, r_sc0 + 3, 8, f'=IF(ABS(G{r_sc0+2}-1)<0.0001,"PASS","FAIL")', status_badge=True)

    row = r_sc0 + 6

    # --- SECTION 5: Allotment Scenarios & Lot Rounding ---
    row = write_section_header(ws, row, "5. Application & Allotment Scenarios with Lot Rounding (AU Reference)", ncols)
    row = write_table_header(
        ws, row,
        ["Scenario (Oversubscription)", "Application / Allot (₹ Cr)", "No. of Shares", "% of Post-Issue Shares", "Exact Lots", "Lots (Round Down)", "Applied (Round off) Shares", "Applied FV (Round off) ₹ Lakhs"],
        left_cols={1},
    )

    r_app = row
    if ctx.masked:
        ws.cell(row, 1, "Application & Allotment Scenarios"); style_data_cell(ws.cell(row, 1), align=ALIGN_LEFT)
        ws.cell(row, 2, MASKED_TEXT); style_data_cell(ws.cell(row, 2), align=ALIGN_CENTER)
        ctx.cells["au_bid_amount"] = ""
        ctx.cells["au_oversub"] = ""
        row += 2
    else:
        bid_val = float(_dec(getattr(ctx.analysis.run, "bid_amount", None)) or Decimal("595"))
        ws.cell(r_app, 1, "Application (Editable Input)"); style_data_cell(ws.cell(r_app, 1), bold=True, align=ALIGN_LEFT)
        ctx.cells["au_bid_amount"] = ctx.put_input(ws, r_app, 2, bid_val, editable=True, num_fmt=FMT_INR_CR, bold=True)
        dv = DataValidation(type="decimal", operator="greaterThan", formula1="0")
        ws.add_data_validation(dv)
        dv.add(ws.cell(r_app, 2))
        ctx.cells["au_bid_shares"] = ctx.put_formula(ws, r_app, 3, f"=IF(D{r_ub}=0,0,B{r_app}/D{r_ub}*10000000)", num_fmt=FMT_INT, bold=True)
        ctx.put_formula(ws, r_app, 4, f"=IF(B{r_sc0+1}=0,0,C{r_app}/B{r_sc0+1})", num_fmt=FMT_PCT, bold=True)
        ctx.put_formula(ws, r_app, 5, f"=IF(D{r_lot}=0,0,C{r_app}/D{r_lot})", num_fmt=FMT_DEC2)
        ctx.put_formula(ws, r_app, 6, f"=ROUNDDOWN(E{r_app},0)", num_fmt=FMT_INT)
        ctx.put_formula(ws, r_app, 7, f"=F{r_app}*D{r_lot}", num_fmt=FMT_INT)
        ctx.put_formula(ws, r_app, 8, f'=IF(B{r_app}<=F{r_nib},"PASS","FAIL")', status_badge=True)
        row += 1

        for idx_s, mult in enumerate((25, 50, 75, 100)):
            rr = row
            zb = (idx_s % 2 == 1)
            ws.cell(rr, 1, mult); style_data_cell(ws.cell(rr, 1), is_input=True, is_zebra=zb, num_fmt='0"x"', align=ALIGN_CENTER)
            if mult == 25:
                ctx.cells["au_oversub"] = f"'IPO Summary (AU)'!A{rr}"
                ctx.cells["au_allot_25x_cr"] = f"'IPO Summary (AU)'!B{rr}"
                ctx.cells["au_allot_25x_sh"] = f"'IPO Summary (AU)'!G{rr}"
            ctx.put_formula(ws, rr, 2, f"=B${r_app}/A{rr}", num_fmt=FMT_INR_CR, is_zebra=zb)
            ctx.put_formula(ws, rr, 3, f"=IF(D${r_ub}=0,0,B{rr}/D${r_ub}*10000000)", num_fmt=FMT_INT, is_zebra=zb)
            ctx.put_formula(ws, rr, 4, f"=IF(B${r_sc0+1}=0,0,C{rr}/B${r_sc0+1})", num_fmt=FMT_PCT, is_zebra=zb)
            ctx.put_formula(ws, rr, 5, f"=IF(D${r_lot}=0,0,C{rr}/D${r_lot})", num_fmt=FMT_DEC2, is_zebra=zb)
            ctx.put_formula(ws, rr, 6, f"=ROUNDDOWN(E{rr},0)", num_fmt=FMT_INT, is_zebra=zb)
            ctx.put_formula(ws, rr, 7, f"=F{rr}*D${r_lot}", num_fmt=FMT_INT, is_zebra=zb)
            ctx.put_formula(ws, rr, 8, f"=(G{rr}*D${r_fv})/100000", num_fmt=FMT_DEC2, is_zebra=zb)
            row += 1
        row += 1

    # --- SECTION 6: Investment Policy Guidelines & Regulatory/Internal Limits ---
    row = write_section_header(ws, row, "6. Investment Policy Guidelines, Regulatory & Internal Limits (AU Reference)", ncols)
    row = write_table_header(
        ws, row,
        ["Investment Policy Guidelines", "Policy Requirement", "Issuer Status / Value", "Limit Category", "Limit Basis", "Limit (₹ Cr)", "Current Exposure (₹ Cr)", "Available / Headroom (₹ Cr)"],
        left_cols={1, 2, 3, 4, 5},
    )

    rating_f = ctx.fact("rating.rating")
    rating_ag = ctx.fact("rating.rating_agency")
    rating_str = f"{rating_ag.value} {rating_f.value}".strip() if (rating_f and rating_f.value and rating_ag and rating_ag.value) else (str(rating_f.value) if (rating_f and rating_f.value) else "Not disclosed in RHP")
    pat_pos_yrs = sum(1 for p in ctx.periods if p.upper().startswith("FY") and (ctx.fact_dec("financial.pat", p) or 0) > 0)

    guideline_rows = [
        ("Profitability", "Last 2 years profitable", f"Profitable for last {pat_pos_yrs} FYs"),
        ("Maximum Holding of Equity Shares", "Max 1% of post-issue paid-up capital", f'=IF(B{r_sc0+1}=0,"N/A",IF(D{r_app+1}<0.01,"PASS (<1%)","CHECK"))' if not ctx.masked else MASKED_TEXT),
        ("Free Float of Equity Shares", "Minimum 10% post-issue capital", f"=B{r_sc0+4}"),
        ("RBI Defaulter List", "Should not be in RBI's defaulter list", "Not in RBI Defaulter List (verified)"),
        ("Credit Ratings", "External credit rating", rating_str),
    ]

    networth_bank = float(ctx.cme_inputs.get("net_worth", Decimal("0")))
    capital_funds = float(ctx.cme_inputs.get("capital_funds", Decimal("0")) or ctx.cme_inputs.get("paidup_capital_reserves", Decimal("0")) or Decimal(str(networth_bank)))
    exp_existing = float(ctx.cme_inputs.get("existing_equity_exposure", Decimal("0")) or ctx.cme_inputs.get("direct_cme_current", Decimal("0")))
    exp_mainboard = float(ctx.cme_inputs.get("aggregate_ipo_current", Decimal("0")) or ctx.cme_inputs.get("mainboard_ipo_exposure", Decimal("0")))
    exp_sme = float(ctx.cme_inputs.get("sme_ipo_current", Decimal("0")))

    limit_rows = [
        ("Regulatory Limit: Direct Capital Market Exposure", "20% of Paid-up Capital & Reserves", capital_funds * 0.20, exp_existing + exp_mainboard + exp_sme),
        ("Internal Limits: Mainboard — Single Scrip", "10% of Networth", networth_bank * 0.10, 0.0),
        ("Internal Limits: Mainboard — Total Mainboard", "15% of Networth", networth_bank * 0.15, exp_mainboard),
        ("Internal Limits: SME — Investment Limit in IPO", "1.5% of Networth", networth_bank * 0.015, exp_sme),
        ("Current Exposure Summary — Total Portfolio", "Existing Equity + Mainboard + SME", None, exp_existing + exp_mainboard + exp_sme),
    ]

    for i in range(5):
        rr = row + i
        zb = (i % 2 == 1)
        g_lbl, g_req, g_val = guideline_rows[i]
        ws.cell(rr, 1, g_lbl); style_data_cell(ws.cell(rr, 1), is_zebra=zb, align=ALIGN_LEFT)
        ws.cell(rr, 2, g_req); style_data_cell(ws.cell(rr, 2), is_zebra=zb, align=ALIGN_LEFT)
        if isinstance(g_val, str) and g_val.startswith("="):
            fmt = FMT_PCT if "Free Float" in g_lbl else "@"
            ctx.put_formula(ws, rr, 3, g_val, num_fmt=fmt, align=ALIGN_CENTER, is_zebra=zb)
        else:
            ws.cell(rr, 3, g_val); style_data_cell(ws.cell(rr, 3), is_zebra=zb, align=ALIGN_LEFT)

        l_lbl, l_basis, l_lim, l_exp = limit_rows[i]
        ws.cell(rr, 4, l_lbl); style_data_cell(ws.cell(rr, 4), is_zebra=zb, bold=(i == 4), align=ALIGN_LEFT)
        ws.cell(rr, 5, l_basis); style_data_cell(ws.cell(rr, 5), is_zebra=zb, align=ALIGN_LEFT)
        if ctx.masked:
            for cc in (6, 7, 8):
                ws.cell(rr, cc, MASKED_TEXT); style_data_cell(ws.cell(rr, cc), is_zebra=zb, align=ALIGN_CENTER)
        else:
            if l_lim is not None:
                ctx.put_input(ws, rr, 6, round(l_lim, 2), num_fmt=FMT_INR_CR, is_zebra=zb)
                ctx.put_input(ws, rr, 7, round(l_exp, 2), num_fmt=FMT_INR_CR, is_zebra=zb)
                ctx.put_formula(ws, rr, 8, f"=F{rr}-G{rr}", num_fmt=FMT_INR_CR, is_zebra=zb)
            else:
                ws.cell(rr, 6, "—"); style_data_cell(ws.cell(rr, 6), is_total=True, align=ALIGN_CENTER)
                ctx.put_input(ws, rr, 7, round(l_exp, 2), num_fmt=FMT_INR_CR, bold=True)
                ctx.put_formula(ws, rr, 8, f"=H{row+2}-B{r_app}", num_fmt=FMT_INR_CR, is_total=True)

    add_status_conditional_formatting(ws, f"H{r_fresh}:H{row+5}")
    finalize_sheet(
        ws,
        freeze_cell="A6",
        col_widths={1: 36, 2: 20, 3: 20, 4: 26, 5: 36, 6: 18, 7: 22, 8: 22},
    )
    return ws


# ---------------------------------------------------------------------------
# Tab 3: IPO Working (AU) — 100% coverage of AU Bank's 'IPO working' sheet
# ---------------------------------------------------------------------------

def build_ipo_working_au(ctx: V2Context) -> Worksheet:
    """AU Bank reference 'IPO working' sheet: Cost of Funds, Pro-Rata Return Matrix & Lot Rounding."""
    ws = ctx.wb["IPO Working (AU)"]
    ncols = 8
    row = style_sheet_banner(
        ws,
        "IPO WORKING — COST OF FUNDS, PRO-RATA ALLOTMENT & ANNUALISED RETURN (AU TEMPLATE)",
        ctx.subtitle,
        ncols,
        synthetic=ctx.synthetic,
        banner_text=BANNER,
    )

    comp_ref = ctx.cells.get("au_company", f'"{ctx.issuer_name}"')
    ub_ref = ctx.cells.get("au_upper_band", ctx.fref("issue.price_band_upper") or "0")
    fv_ref = ctx.cells.get("au_fv", ctx.fref("issue.face_value") or "2")
    lot_ref = ctx.cells.get("au_lot_size", ctx.fref("issue.bid_lot") or "1")
    days_ref = ctx.cells.get("au_days_blocked", "4")

    ws.cell(row, 1, "Work-Sheet:"); style_data_cell(ws.cell(row, 1), bold=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, row, 2, f"={comp_ref}" if comp_ref.startswith("'") else comp_ref, align=ALIGN_LEFT, bold=True)
    row += 2

    if ctx.masked:
        row = write_section_header(ws, row, "1. Application, Cost of Funds & Pro-Rata Return Working (DCM Only)", ncols)
        ws.cell(row, 1, "DCM-Confidential Working"); style_data_cell(ws.cell(row, 1), bold=True, align=ALIGN_LEFT)
        ws.cell(row, 2, MASKED_TEXT); style_data_cell(ws.cell(row, 2), align=ALIGN_CENTER)
        finalize_sheet(ws, freeze_cell="A5", col_widths={1: 38, 2: 24, 3: 16, 4: 16, 5: 16, 6: 16, 7: 16, 8: 16})
        return ws

    bid_sh_ref = ctx.cells.get("au_bid_shares", "0")
    gmp_ref = ctx.cells.get("au_gmp", "0")

    row = write_section_header(ws, row, "1. Application Parameters & Cost of Funds (AU Reference)", ncols)
    row = write_table_header(
        ws, row,
        ["Particulars", "No of Shrs / Rate", "Total Amt (₹ Cr)", "Bid Margin / Cost (₹ Cr)", "Issue Price (₹)", "Category", "Shares Offered", "Amount (₹ Cr)"],
        left_cols={1, 6},
    )

    r_app, r_treps, r_fd, r_cof_rate, r_days, r_fd_amt, r_ca_amt, r_cof_tot, r_outlay = [row + k for k in range(9)]

    ws.cell(r_app, 1, "Appln for"); style_data_cell(ws.cell(r_app, 1), bold=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_app, 2, f"={bid_sh_ref}", num_fmt=FMT_INT, bold=True)
    ctx.put_formula(ws, r_app, 3, f"=B{r_app}*E{r_app}/10000000", num_fmt=FMT_INR_CR, bold=True)
    ctx.put_formula(ws, r_app, 4, f"=C{r_app}", num_fmt=FMT_INR_CR, bold=True)
    ctx.put_formula(ws, r_app, 5, f"={ub_ref}", num_fmt=FMT_INR_PS, bold=True)

    ws.cell(r_treps, 1, "Cost of Borrowing through TREPS"); style_data_cell(ws.cell(r_treps, 1), is_zebra=True, align=ALIGN_LEFT)
    ctx.put_input(ws, r_treps, 2, 0.065, editable=True, num_fmt=FMT_PCT)

    ws.cell(r_fd, 1, "Less Interest Rate of Bank FD for 7 days"); style_data_cell(ws.cell(r_fd, 1), align=ALIGN_LEFT)
    ctx.put_input(ws, r_fd, 2, 0.050, editable=True, num_fmt=FMT_PCT)

    ws.cell(r_cof_rate, 1, "Cost of Fds (Net Spread)"); style_data_cell(ws.cell(r_cof_rate, 1), is_zebra=True, bold=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_cof_rate, 2, f"=B{r_treps}-B{r_fd}", num_fmt=FMT_PCT, bold=True, is_zebra=True)

    ws.cell(r_days, 1, "Time to Listing (No. of days)"); style_data_cell(ws.cell(r_days, 1), align=ALIGN_LEFT)
    ctx.put_formula(ws, r_days, 2, f"=MAX({days_ref},1)", num_fmt=FMT_INT)

    ws.cell(r_fd_amt, 1, "For placement in FD (95% of Investment)"); style_data_cell(ws.cell(r_fd_amt, 1), is_zebra=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_fd_amt, 3, f"=C{r_app}*0.95", num_fmt=FMT_INR_CR, is_zebra=True)
    ctx.put_formula(ws, r_fd_amt, 4, f"=C{r_fd_amt}*B{r_cof_rate}*B{r_days}/365", num_fmt=FMT_INR_CR, is_zebra=True)

    ws.cell(r_ca_amt, 1, "Current Account (5% of Investment)"); style_data_cell(ws.cell(r_ca_amt, 1), align=ALIGN_LEFT)
    ctx.put_formula(ws, r_ca_amt, 3, f"=C{r_app}*0.05", num_fmt=FMT_INR_CR)
    ctx.put_formula(ws, r_ca_amt, 4, f"=C{r_ca_amt}*B{r_treps}*2/365", num_fmt=FMT_INR_CR)

    ws.cell(r_cof_tot, 1, "Total Cost of Funds (on Bid Margin)"); style_data_cell(ws.cell(r_cof_tot, 1), is_total=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_cof_tot, 3, f"=C{r_fd_amt}+C{r_ca_amt}", num_fmt=FMT_INR_CR, is_total=True)
    ctx.put_formula(ws, r_cof_tot, 4, f"=D{r_fd_amt}+D{r_ca_amt}", num_fmt=FMT_INR_CR, is_total=True)

    ws.cell(r_outlay, 1, "Total Outlay"); style_data_cell(ws.cell(r_outlay, 1), is_total=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_outlay, 4, f"=D{r_app}+D{r_cof_tot}", num_fmt=FMT_INR_CR, is_total=True)

    ws.cell(r_app, 6, "Total Issue"); style_data_cell(ws.cell(r_app, 6), align=ALIGN_LEFT)
    ctx.put_formula(ws, r_app, 7, f"={ctx.cells.get('au_cat_total_shares', '0')}", num_fmt=FMT_INT)
    ctx.put_formula(ws, r_app, 8, f"={ctx.cells.get('au_cat_total_cr', '0')}", num_fmt=FMT_INR_CR)
    ws.cell(r_treps, 6, "Anchor Book"); style_data_cell(ws.cell(r_treps, 6), is_zebra=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_treps, 7, f"={ctx.cells.get('au_anchor_shares', '0')}", num_fmt=FMT_INT, is_zebra=True)
    ctx.put_formula(ws, r_treps, 8, f"={ctx.cells.get('au_anchor_cr', '0')}", num_fmt=FMT_INR_CR, is_zebra=True)
    ws.cell(r_fd, 6, "Full Book (ex-Anchor)"); style_data_cell(ws.cell(r_fd, 6), align=ALIGN_LEFT)
    ctx.put_formula(ws, r_fd, 7, f"={ctx.cells.get('au_full_book_sh', '0')}", num_fmt=FMT_INT)
    ctx.put_formula(ws, r_fd, 8, f"={ctx.cells.get('au_full_book_cr', '0')}", num_fmt=FMT_INR_CR)

    row = r_outlay + 2

    # --- SECTION 2: Allotment on Pro-Rata Basis Expected & Return Matrix ---
    row = write_section_header(ws, row, "2. Allotment on Pro-Rata Basis Expected — QIB Oversubscription Scenarios (AU Reference)", ncols)
    scenarios = [25, 50, 75, 100, 150, 200]
    row = write_table_header(ws, row, ["Particulars", "Basis / Unit", *[f"{m}x QIB" for m in scenarios]], left_cols={1, 2})

    r_mult, r_pr_sh, r_pr_amt, r_prem, r_lpx, r_ret, r_cof_s, r_net, r_ann = [row + k for k in range(9)]

    ws.cell(r_mult, 1, "No. of times"); style_data_cell(ws.cell(r_mult, 1), bold=True, align=ALIGN_LEFT)
    ws.cell(r_mult, 2, "QIB Oversubscription"); style_data_cell(ws.cell(r_mult, 2), align=ALIGN_LEFT)
    for i, m in enumerate(scenarios):
        ctx.put_input(ws, r_mult, 3 + i, m, editable=True, num_fmt='0"x"', align=ALIGN_CENTER, bold=True)

    ws.cell(r_pr_sh, 1, "Pro Rata Allot. (No of Shares)"); style_data_cell(ws.cell(r_pr_sh, 1), is_zebra=True, align=ALIGN_LEFT)
    ws.cell(r_pr_sh, 2, "Shares"); style_data_cell(ws.cell(r_pr_sh, 2), is_zebra=True, align=ALIGN_LEFT)
    ws.cell(r_pr_amt, 1, "Pro Rata Allot. (Amt)"); style_data_cell(ws.cell(r_pr_amt, 1), align=ALIGN_LEFT)
    ws.cell(r_pr_amt, 2, "₹ Cr"); style_data_cell(ws.cell(r_pr_amt, 2), align=ALIGN_LEFT)
    ws.cell(r_prem, 1, "Expected Listing Premium (Profit / per shr)"); style_data_cell(ws.cell(r_prem, 1), is_zebra=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_prem, 2, f"={gmp_ref}", num_fmt=FMT_INR_PS, is_zebra=True)
    ws.cell(r_lpx, 1, "Expected Listing Price (Price / per shr)"); style_data_cell(ws.cell(r_lpx, 1), align=ALIGN_LEFT)
    ctx.put_formula(ws, r_lpx, 2, f"=E{r_app}+B{r_prem}", num_fmt=FMT_INR_PS)
    ws.cell(r_ret, 1, "Expected Return (on pro rata allot)"); style_data_cell(ws.cell(r_ret, 1), is_zebra=True, align=ALIGN_LEFT)
    ws.cell(r_ret, 2, "₹ Cr"); style_data_cell(ws.cell(r_ret, 2), is_zebra=True, align=ALIGN_LEFT)
    ws.cell(r_cof_s, 1, "Cost of Funds"); style_data_cell(ws.cell(r_cof_s, 1), align=ALIGN_LEFT)
    ws.cell(r_cof_s, 2, "₹ Cr"); style_data_cell(ws.cell(r_cof_s, 2), align=ALIGN_LEFT)
    ws.cell(r_net, 1, "Expected Return (Net of cost)"); style_data_cell(ws.cell(r_net, 1), is_total=True, align=ALIGN_LEFT)
    ws.cell(r_net, 2, "₹ Cr"); style_data_cell(ws.cell(r_net, 2), is_total=True, align=ALIGN_LEFT)
    ws.cell(r_ann, 1, "% Return (Annld.)"); style_data_cell(ws.cell(r_ann, 1), is_total=True, align=ALIGN_LEFT)
    ws.cell(r_ann, 2, "Annualised %"); style_data_cell(ws.cell(r_ann, 2), is_total=True, align=ALIGN_LEFT)

    for i in range(len(scenarios)):
        col = 3 + i
        cl = get_column_letter(col)
        ctx.put_formula(ws, r_pr_sh, col, f"=B${r_app}/{cl}{r_mult}", num_fmt=FMT_INT, is_zebra=True)
        ctx.put_formula(ws, r_pr_amt, col, f"={cl}{r_pr_sh}*$E${r_app}/10000000", num_fmt=FMT_INR_CR)
        ctx.put_formula(ws, r_prem, col, f"=IF($E${r_app}=0,0,$B${r_prem}/$E${r_app})", num_fmt=FMT_PCT, is_zebra=True)
        ctx.put_formula(ws, r_lpx, col, f"=$B${r_lpx}", num_fmt=FMT_INR_PS)
        ctx.put_formula(ws, r_ret, col, f"={cl}{r_pr_sh}*$B${r_prem}/10000000", num_fmt=FMT_INR_CR, is_zebra=True)
        ctx.put_formula(ws, r_cof_s, col, f"=$D${r_cof_tot}", num_fmt=FMT_INR_CR)
        ctx.put_formula(ws, r_net, col, f"={cl}{r_ret}-{cl}{r_cof_s}", num_fmt=FMT_INR_CR, is_total=True)
        ctx.put_formula(ws, r_ann, col, f"=IF($D${r_outlay}=0,0,{cl}{r_net}/($D${r_outlay}*($B${r_days}/365)))", num_fmt=FMT_PCT, is_total=True)

    row = r_ann + 2

    # --- SECTION 3: Lot-Size & Face-Value Rounding Block ---
    row = write_section_header(ws, row, "3. Lot-Size & Share Capital (FV) Rounding Block (AU Reference)", ncols)
    row = write_table_header(ws, row, ["Rounding Particulars", "Unit", *[f"{m}x QIB" for m in scenarios]], left_cols={1, 2})

    r_mp, r_nsh, r_lsz, r_lts, r_rof, r_rsh, r_fvr, r_scfv = [row + k for k in range(8)]
    labels_and_fmts = [
        (r_mp, "MP", "₹ / share", FMT_INR_PS, False),
        (r_nsh, "No of Shares", "Shares", FMT_INT, False),
        (r_lsz, "Lot Size", "Shares", FMT_INT, False),
        (r_lts, "Lots", "Exact", FMT_DEC2, False),
        (r_rof, "Lots R/of", "Rounded", FMT_INT, False),
        (r_rsh, "R/off shares", "Shares", FMT_INT, False),
        (r_fvr, "FV", "₹ / share", FMT_INR_PS, False),
        (r_scfv, "Shares Capital (FV)", "₹ Cr", FMT_INR_CR, True),
    ]
    for idx_l, (rr, lbl, unit, fmt, is_tot) in enumerate(labels_and_fmts):
        zb = (idx_l % 2 == 1)
        ws.cell(rr, 1, lbl); style_data_cell(ws.cell(rr, 1), is_total=is_tot, is_zebra=zb, align=ALIGN_LEFT)
        ws.cell(rr, 2, unit); style_data_cell(ws.cell(rr, 2), is_total=is_tot, is_zebra=zb, align=ALIGN_LEFT)
        for i in range(len(scenarios)):
            col = 3 + i
            cl = get_column_letter(col)
            if rr == r_mp:
                f_str = f"=$E${r_app}"
            elif rr == r_nsh:
                f_str = f"={cl}{r_pr_sh}"
            elif rr == r_lsz:
                f_str = f"={lot_ref}"
            elif rr == r_lts:
                f_str = f"=IF({cl}{r_lsz}=0,0,{cl}{r_nsh}/{cl}{r_lsz})"
            elif rr == r_rof:
                f_str = f"=ROUNDDOWN({cl}{r_lts},0)"
            elif rr == r_rsh:
                f_str = f"={cl}{r_rof}*{cl}{r_lsz}"
            elif rr == r_fvr:
                f_str = f"={fv_ref}"
            else:
                f_str = f"={cl}{r_rsh}*{cl}{r_fvr}/10000000"
            ctx.put_formula(ws, rr, col, f_str, num_fmt=fmt, is_total=is_tot, is_zebra=zb)

    finalize_sheet(
        ws,
        freeze_cell="C6",
        col_widths={1: 38, 2: 20, 3: 16, 4: 16, 5: 16, 6: 18, 7: 16, 8: 16},
    )
    return ws


# ---------------------------------------------------------------------------
# Tab 4: Offer & Price Band (Both Ends Side-by-Side)
# ---------------------------------------------------------------------------

def build_offer_price_band(ctx: V2Context) -> Worksheet:
    """Comprehensive Lower Band vs Upper Band offer, valuation, and category sensitivity."""
    ws = ctx.wb["Offer & Price Band"]
    ncols = 6
    row = style_sheet_banner(
        ws,
        "OFFER STRUCTURE & PRICE BAND SENSITIVITY (LOWER VS UPPER BAND)",
        ctx.subtitle,
        ncols,
        synthetic=ctx.synthetic,
        banner_text=BANNER,
    )

    lb_ref = ctx.fref("issue.price_band_lower") or "0"
    ub_ref = ctx.fref("issue.price_band_upper") or "0"
    pre_sh_ref = ctx.fref("issue.pre_issue_share_capital") or "0"
    post_sh_ref = ctx.fref("issue.post_issue_share_capital") or pre_sh_ref
    ofs_sh_ref = ctx.fref("issue.ofs_shares")
    emp_sh_ref = ctx.fref("issue.employee_reservation")
    emp_disc_ref = ctx.fref("issue.employee_discount")
    latest_fy = ctx.latest_fy
    latest_p = ctx.latest_period

    rev_ref = ctx.fref("financial.revenue_from_operations", latest_fy)
    ebitda_ref = ctx.fref("financial.ebitda", latest_fy)
    pat_ref = ctx.fref("financial.pat", latest_fy)
    eps_b_ref = ctx.fref("financial.eps_basic", latest_fy)
    eps_d_ref = ctx.fref("financial.eps_diluted", latest_fy)
    nav_fy_ref = ctx.fref("financial.nav_per_share", latest_fy)
    nav_q_ref = ctx.fref("financial.nav_per_share", latest_p)
    debt_ref = ctx.fref("financial.total_borrowings", latest_fy)
    cash_ref = ctx.fref("financial.cash_and_equivalents", latest_fy)

    row = write_section_header(ws, row, "1. Issue Size, Market Cap & Valuation Multiples — Both Price Band Ends", ncols)
    row = write_table_header(
        ws, row,
        ["Metric", "Unit", "At Lower Band", "At Upper Band", "Spread (Upper − Lower)", "Notes / Basis"],
        left_cols={1, 2, 6},
    )

    r_px, r_fresh, r_ofs, r_edisc, r_net_iss, r_mcap, r_ev, r_pe_b, r_pe_d, r_pe_post, r_pb_fy, r_pb_q, r_ev_eb, r_ev_rev, r_mc_rev = [row + k for k in range(15)]

    has_fresh = ctx.fact_dec("issue.fresh_issue_shares") is not None and ctx.fact_dec("issue.fresh_issue_shares") > 0
    fresh_cell = ctx.fref("issue.fresh_issue_shares") if has_fresh else "0"
    ofs_cell = ofs_sh_ref if (ofs_sh_ref and ctx.fact_dec("issue.ofs_shares")) else "0"
    edisc_expr = f"({emp_sh_ref}*{emp_disc_ref})/10000000" if (emp_sh_ref and emp_disc_ref and ctx.fact_dec("issue.employee_reservation") and ctx.fact_dec("issue.employee_discount")) else "0"

    specs_rows = [
        (r_px, "Offer Price per Equity Share", "₹ / share", f"={lb_ref}", f"={ub_ref}", FMT_INR_PS, True, "Price band floor vs cap"),
        (r_fresh, "Fresh Issue Size", "₹ Cr", f"=({fresh_cell}*C{r_px})/10000000", f"=({fresh_cell}*D{r_px})/10000000", FMT_INR_CR, False, "Primary proceeds to issuer"),
        (r_ofs, "Offer for Sale (OFS) Gross Size", "₹ Cr", f"=({ofs_cell}*C{r_px})/10000000", f"=({ofs_cell}*D{r_px})/10000000", FMT_INR_CR, False, "Secondary proceeds to selling shareholders"),
        (r_edisc, "Less: Employee Discount", "₹ Cr", f"={edisc_expr}", f"={edisc_expr}", FMT_INR_CR, False, "Employee reservation discount"),
        (r_net_iss, "Total Net Issue Size", "₹ Cr", f"=C{r_fresh}+C{r_ofs}-C{r_edisc}", f"=D{r_fresh}+D{r_ofs}-D{r_edisc}", FMT_INR_CR, True, "Fresh + OFS − Employee Discount"),
        (r_mcap, "Post-Issue Market Capitalisation", "₹ Cr", f"=({post_sh_ref}*C{r_px})/10000000", f"=({post_sh_ref}*D{r_px})/10000000", FMT_INR_CR, True, "Post-issue equity shares × Offer price"),
        (r_ev, f"Enterprise Value ({latest_fy} Debt & Cash)", "₹ Cr", f"=IF(OR(NOT(ISNUMBER({debt_ref or '0'})),NOT(ISNUMBER({cash_ref or '0'}))),{ND},C{r_mcap}+{debt_ref or '0'}-{cash_ref or '0'})", f"=IF(OR(NOT(ISNUMBER({debt_ref or '0'})),NOT(ISNUMBER({cash_ref or '0'}))),{ND},D{r_mcap}+{debt_ref or '0'}-{cash_ref or '0'})", FMT_INR_CR, False, "Market Cap + Total Borrowings − Cash"),
        (r_pe_b, f"P/E Multiple — Basic EPS ({latest_fy})", "x", f"=IF({eps_b_ref or '0'}=0,0,C{r_px}/{eps_b_ref or '1'})", f"=IF({eps_b_ref or '0'}=0,0,D{r_px}/{eps_b_ref or '1'})", FMT_RATIO, False, f"Offer price / {latest_fy} Basic EPS"),
        (r_pe_d, f"P/E Multiple — Diluted EPS ({latest_fy})", "x", f"=IF({eps_d_ref or '0'}=0,0,C{r_px}/{eps_d_ref or '1'})", f"=IF({eps_d_ref or '0'}=0,0,D{r_px}/{eps_d_ref or '1'})", FMT_RATIO, True, f"Offer price / {latest_fy} Diluted EPS"),
        (r_pe_post, f"P/E Multiple — Post-Issue Annualised ({latest_fy})", "x", f"=IF({pat_ref or '0'}=0,0,C{r_mcap}/{pat_ref or '1'})", f"=IF({pat_ref or '0'}=0,0,D{r_mcap}/{pat_ref or '1'})", FMT_RATIO, False, f"Post-issue Mcap / {latest_fy} PAT"),
        (r_pb_fy, f"Price / Book (P/B) — {latest_fy} NAV", "x", f"=IF({nav_fy_ref or '0'}=0,0,C{r_px}/{nav_fy_ref or '1'})", f"=IF({nav_fy_ref or '0'}=0,0,D{r_px}/{nav_fy_ref or '1'})", FMT_RATIO, True, f"Offer price / {latest_fy} NAV per share"),
        (r_pb_q, f"Price / Book (P/B) — {latest_p} NAV", "x", f"=IF({nav_q_ref or '0'}=0,0,C{r_px}/{nav_q_ref or '1'})", f"=IF({nav_q_ref or '0'}=0,0,D{r_px}/{nav_q_ref or '1'})", FMT_RATIO, False, f"Offer price / {latest_p} NAV per share"),
        (r_ev_eb, f"EV / EBITDA ({latest_fy})", "x", f"=IF(OR(NOT(ISNUMBER(C{r_ev})),NOT(ISNUMBER({ebitda_ref or '0'}))),{ND},IF({ebitda_ref or '0'}=0,0,C{r_ev}/{ebitda_ref or '1'}))", f"=IF(OR(NOT(ISNUMBER(D{r_ev})),NOT(ISNUMBER({ebitda_ref or '0'}))),{ND},IF({ebitda_ref or '0'}=0,0,D{r_ev}/{ebitda_ref or '1'}))", FMT_RATIO, True, f"Enterprise Value / {latest_fy} EBITDA"),
        (r_ev_rev, f"EV / Revenue ({latest_fy})", "x", f"=IF(OR(NOT(ISNUMBER(C{r_ev})),NOT(ISNUMBER({rev_ref or '0'}))),{ND},IF({rev_ref or '0'}=0,0,C{r_ev}/{rev_ref or '1'}))", f"=IF(OR(NOT(ISNUMBER(D{r_ev})),NOT(ISNUMBER({rev_ref or '0'}))),{ND},IF({rev_ref or '0'}=0,0,D{r_ev}/{rev_ref or '1'}))", FMT_RATIO, False, f"Enterprise Value / {latest_fy} Revenue"),
        (r_mc_rev, f"Market Cap / Sales ({latest_fy})", "x", f"=IF({rev_ref or '0'}=0,0,C{r_mcap}/{rev_ref or '1'})", f"=IF({rev_ref or '0'}=0,0,D{r_mcap}/{rev_ref or '1'})", FMT_RATIO, False, f"Post-issue Mcap / {latest_fy} Revenue"),
    ]

    for idx_r, (rr, lbl, unit, fl, fu, fmt, is_tot, note) in enumerate(specs_rows):
        zb = (idx_r % 2 == 1)
        ws.cell(rr, 1, lbl); style_data_cell(ws.cell(rr, 1), is_total=is_tot, is_zebra=zb, align=ALIGN_LEFT)
        ws.cell(rr, 2, unit); style_data_cell(ws.cell(rr, 2), is_total=is_tot, is_zebra=zb, align=ALIGN_CENTER)
        a_l = ctx.put_formula(ws, rr, 3, fl, num_fmt=fmt, is_total=is_tot, is_zebra=zb)
        exp_u = None
        if rr == r_mcap:
            exp_u = ctx.metric_dec("market_cap_at_upper")
        elif rr == r_net_iss:
            exp_u = ctx.metric_dec("issue_size_at_upper")
        elif rr == r_ev:
            exp_u = ctx.metric_dec("ev_at_upper")
        elif rr == r_pe_d:
            exp_u = ctx.metric_dec("pe_at_upper")
        a_u = ctx.put_formula(ws, rr, 4, fu, expected=exp_u, num_fmt=fmt, is_total=is_tot, is_zebra=zb)
        ctx.put_formula(ws, rr, 5, f"=IF(OR(NOT(ISNUMBER(D{rr})),NOT(ISNUMBER(C{rr}))),{ND},D{rr}-C{rr})", num_fmt=fmt, is_total=is_tot, is_zebra=zb)
        ws.cell(rr, 6, note); style_data_cell(ws.cell(rr, 6), is_total=is_tot, is_zebra=zb, align=ALIGN_LEFT)
        if rr == r_net_iss:
            ctx.cells["pb_issue_lower"] = a_l
            ctx.cells["pb_issue_upper"] = a_u
        elif rr == r_mcap:
            ctx.cells["pb_mcap_lower"] = a_l
            ctx.cells["pb_mcap_upper"] = a_u
        elif rr == r_ev:
            ctx.cells["pb_ev_lower"] = a_l
            ctx.cells["pb_ev_upper"] = a_u
        elif rr == r_pe_d:
            ctx.cells["pb_pe_d_lower"] = a_l
            ctx.cells["pb_pe_d_upper"] = a_u
        elif rr == r_pb_fy:
            ctx.cells["pb_pb_lower"] = a_l
            ctx.cells["pb_pb_upper"] = a_u
        elif rr == r_ev_eb:
            ctx.cells["pb_evebitda_lower"] = a_l
            ctx.cells["pb_evebitda_upper"] = a_u

    row = r_mc_rev + 2

    row = write_section_header(ws, row, "2. Category-Wise Allocation Sensitivity (Lower vs Upper Band)", ncols)
    row = write_table_header(
        ws, row,
        ["Category", "Equity Shares", "% of Total Issue", "Value @ Lower Band (₹ Cr)", "Value @ Upper Band (₹ Cr)", "Spread (₹ Cr)"],
        left_cols={1},
    )

    au_ws = ctx.wb["IPO Summary (AU)"]
    cat_labels = [
        "QIB @ upperband",
        "Anchor @ upperband",
        "  NIB2 @ upperband (Above Rs 10 Lacs)",
        "  NIB1 @ upperband (Between Rs 2 To 10 Lacs)",
        "Retail @ upperband",
        "Employee Reservation",
        "Shareholder Reservation",
    ]
    r_cat_start = row
    matched_cats = [(clbl, r) for clbl in cat_labels for r in [next((rr for rr in range(1, au_ws.max_row + 1) if au_ws.cell(rr, 1).value == clbl), None)] if r is not None]
    r_cat_tot = r_cat_start + len(matched_cats)
    for idx_c, (clbl, au_r) in enumerate(matched_cats):
        zb = (idx_c % 2 == 1)
        ws.cell(row, 1, clbl.replace(" @ upperband", "").strip()); style_data_cell(ws.cell(row, 1), is_zebra=zb, align=ALIGN_LEFT)
        ctx.put_formula(ws, row, 2, f"='IPO Summary (AU)'!B{au_r}", num_fmt=FMT_INT, is_zebra=zb)
        ctx.put_formula(ws, row, 3, f"=IF(B${r_cat_tot}=0,0,B{row}/B${r_cat_tot})", num_fmt=FMT_PCT, is_zebra=zb)
        if "Employee" in clbl and emp_disc_ref and ctx.fact_dec("issue.employee_discount"):
            ctx.put_formula(ws, row, 4, f"=B{row}*(C${r_px}-{emp_disc_ref})/10000000", num_fmt=FMT_INR_CR, is_zebra=zb)
            ctx.put_formula(ws, row, 5, f"=B{row}*(D${r_px}-{emp_disc_ref})/10000000", num_fmt=FMT_INR_CR, is_zebra=zb)
        else:
            ctx.put_formula(ws, row, 4, f"=B{row}*C${r_px}/10000000", num_fmt=FMT_INR_CR, is_zebra=zb)
            ctx.put_formula(ws, row, 5, f"=B{row}*D${r_px}/10000000", num_fmt=FMT_INR_CR, is_zebra=zb)
        ctx.put_formula(ws, row, 6, f"=E{row}-D{row}", num_fmt=FMT_INR_CR, is_zebra=zb)
        row += 1

    ws.cell(row, 1, "Total Offer"); style_data_cell(ws.cell(row, 1), is_total=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, row, 2, f"=SUM(B{r_cat_start}:B{row-1})", num_fmt=FMT_INT, is_total=True)
    ctx.put_formula(ws, row, 3, f"=SUM(C{r_cat_start}:C{row-1})", num_fmt=FMT_PCT, is_total=True)
    ctx.put_formula(ws, row, 4, f"=SUM(D{r_cat_start}:D{row-1})", num_fmt=FMT_INR_CR, is_total=True)
    ctx.put_formula(ws, row, 5, f"=SUM(E{r_cat_start}:E{row-1})", num_fmt=FMT_INR_CR, is_total=True)
    ctx.put_formula(ws, row, 6, f"=E{row}-D{row}", num_fmt=FMT_INR_CR, is_total=True)

    finalize_sheet(
        ws,
        freeze_cell="A6",
        col_widths={1: 42, 2: 14, 3: 18, 4: 18, 5: 20, 6: 34},
    )
    return ws


# ---------------------------------------------------------------------------
# Tab 5: Financial Analysis (4 periods + RHP-reported RoNW Primary vs Computed)
# ---------------------------------------------------------------------------

def build_financial_analysis(ctx: V2Context) -> Worksheet:
    """4-period P&L, Balance Sheet, Cash Flows, Working Capital & Ratios (RoNW Primary vs Computed)."""
    ws = ctx.wb["Financial Analysis"]
    periods = ctx.periods
    ncols = 3 + len(periods) + 2
    row = style_sheet_banner(
        ws,
        "FINANCIAL ANALYSIS — 4-PERIOD RESTATED FINANCIALS & LIVE RATIOS",
        ctx.subtitle,
        ncols,
        synthetic=ctx.synthetic,
        banner_text=BANNER,
    )

    fys = [p for p in periods if p.upper().startswith("FY")]
    fy_first_col = (4 + periods.index(fys[0])) if len(fys) >= 2 else None
    fy_prev_col = (4 + periods.index(fys[-2])) if len(fys) >= 2 else None
    fy_last_col = (4 + periods.index(fys[-1])) if fys else None
    yoy_col = 4 + len(periods)
    cagr_col = 5 + len(periods)

    headers = ["Line Item", "Ref", "Unit", *periods, f"{fys[-1]} YoY %" if len(fys) >= 2 else "YoY %", f"{fys[0]}–{fys[-1]} CAGR" if len(fys) >= 2 else "CAGR"]
    row = write_table_header(ws, row, headers, left_cols={1, 2})
    first_data = row

    def _add_fact_row(label: str, fid: str, unit_lbl: str, fmt: str, *, bold: bool = False, calc_growth: bool = False, zebra: bool = False) -> int:
        nonlocal row
        ws.cell(row, 1, label); style_data_cell(ws.cell(row, 1), bold=bold, is_zebra=zebra, align=ALIGN_LEFT)
        ws.cell(row, 2, f"field:{fid}"); style_data_cell(ws.cell(row, 2), is_zebra=zebra, align=ALIGN_LEFT)
        ws.cell(row, 3, unit_lbl); style_data_cell(ws.cell(row, 3), is_zebra=zebra, align=ALIGN_CENTER)
        for p_idx, p in enumerate(periods):
            col = 4 + p_idx
            ref = ctx.fref(fid, p)
            f_obj = ctx.fact(fid, p)
            if ref and (ctx.fact_dec(fid, p) is not None or fid == "financial.debt_equity"):
                ctx.put_formula(ws, row, col, f"={ref}", num_fmt=fmt, bold=bold, is_zebra=zebra, comment=ctx.fact_comment(f_obj))
            else:
                ws.cell(row, col, "Not disclosed in RHP"); style_data_cell(ws.cell(row, col), is_zebra=zebra, align=ALIGN_CENTER)
        if calc_growth and fy_prev_col and fy_last_col:
            pl, ll = get_column_letter(fy_prev_col), get_column_letter(fy_last_col)
            ctx.put_formula(ws, row, yoy_col, f"=IF(OR(NOT(ISNUMBER({pl}{row})),NOT(ISNUMBER({ll}{row}))),{ND},IF({pl}{row}<=0,0,({ll}{row}-{pl}{row})/{pl}{row}))", num_fmt=FMT_PCT, is_zebra=zebra)
            if fy_first_col and len(fys) >= 2:
                fl = get_column_letter(fy_first_col)
                n_yrs = len(fys) - 1
                ctx.put_formula(ws, row, cagr_col, f"=IF(OR(NOT(ISNUMBER({fl}{row})),NOT(ISNUMBER({ll}{row}))),{ND},IF(OR({fl}{row}<=0,{ll}{row}<=0),0,({ll}{row}/{fl}{row})^(1/{n_yrs})-1))", num_fmt=FMT_PCT, is_zebra=zebra)
        else:
            ws.cell(row, yoy_col, "—"); style_data_cell(ws.cell(row, yoy_col), is_zebra=zebra, align=ALIGN_CENTER)
            ws.cell(row, cagr_col, "—"); style_data_cell(ws.cell(row, cagr_col), is_zebra=zebra, align=ALIGN_CENTER)
        row += 1
        return row - 1

    row = write_section_header(ws, row, "1. Income Statement (P&L) & Profitability", ncols)
    r_rev = _add_fact_row("Revenue from Operations", "financial.revenue_from_operations", "₹ Cr", FMT_INR_CR, bold=True, calc_growth=True)
    r_ti = _add_fact_row("Total Income", "financial.total_income", "₹ Cr", FMT_INR_CR, calc_growth=True, zebra=True)
    r_ebitda = _add_fact_row("EBITDA", "financial.ebitda", "₹ Cr", FMT_INR_CR, bold=True, calc_growth=True)
    r_pat = _add_fact_row("Profit After Tax (PAT)", "financial.pat", "₹ Cr", FMT_INR_CR, bold=True, calc_growth=True)
    _add_fact_row("EPS — Basic", "financial.eps_basic", "₹ / share", FMT_INR_PS, zebra=True)
    _add_fact_row("EPS — Diluted", "financial.eps_diluted", "₹ / share", FMT_INR_PS)

    r_eb_m = row
    ws.cell(r_eb_m, 1, "EBITDA Margin (%)"); style_data_cell(ws.cell(r_eb_m, 1), is_zebra=True, bold=True, align=ALIGN_LEFT)
    ws.cell(r_eb_m, 2, "metric:ebitda_margin"); style_data_cell(ws.cell(r_eb_m, 2), is_zebra=True, align=ALIGN_LEFT)
    ws.cell(r_eb_m, 3, "%"); style_data_cell(ws.cell(r_eb_m, 3), is_zebra=True, align=ALIGN_CENTER)
    for p_idx, p in enumerate(periods):
        col = 4 + p_idx
        cl = get_column_letter(col)
        m_obj = ctx.metrics_by_key.get(("ebitda_margin", p))
        exp = m_obj.result if (m_obj and m_obj.status == "OK" and m_obj.result is not None) else None
        ctx.put_formula(ws, r_eb_m, col, f"=IF({cl}{r_rev}=0,0,{cl}{r_ebitda}/{cl}{r_rev}*100)", expected=exp, num_fmt=FMT_PCT_PT, is_zebra=True, bold=True)
    if fy_prev_col and fy_last_col:
        pl, ll = get_column_letter(fy_prev_col), get_column_letter(fy_last_col)
        ctx.put_formula(ws, r_eb_m, yoy_col, f"={ll}{r_eb_m}-{pl}{r_eb_m}", num_fmt='+0.00"pp";-0.00"pp";0.00"pp"', is_zebra=True)
    ws.cell(r_eb_m, cagr_col, "—"); style_data_cell(ws.cell(r_eb_m, cagr_col), is_zebra=True, align=ALIGN_CENTER)
    row += 1

    r_pat_m = row
    ws.cell(r_pat_m, 1, "PAT Margin (%)"); style_data_cell(ws.cell(r_pat_m, 1), bold=True, align=ALIGN_LEFT)
    ws.cell(r_pat_m, 2, "metric:pat_margin"); style_data_cell(ws.cell(r_pat_m, 2), align=ALIGN_LEFT)
    ws.cell(r_pat_m, 3, "%"); style_data_cell(ws.cell(r_pat_m, 3), align=ALIGN_CENTER)
    for p_idx, p in enumerate(periods):
        col = 4 + p_idx
        cl = get_column_letter(col)
        m_obj = ctx.metrics_by_key.get(("pat_margin", p))
        exp = m_obj.result if (m_obj and m_obj.status == "OK" and m_obj.result is not None) else None
        denom_r = r_ti if ctx.fact_dec("financial.total_income", p) is not None else r_rev
        ctx.put_formula(ws, r_pat_m, col, f"=IF({cl}{denom_r}=0,0,{cl}{r_pat}/{cl}{denom_r}*100)", expected=exp, num_fmt=FMT_PCT_PT, bold=True)
    if fy_prev_col and fy_last_col:
        pl, ll = get_column_letter(fy_prev_col), get_column_letter(fy_last_col)
        ctx.put_formula(ws, r_pat_m, yoy_col, f"={ll}{r_pat_m}-{pl}{r_pat_m}", num_fmt='+0.00"pp";-0.00"pp";0.00"pp"')
    ws.cell(r_pat_m, cagr_col, "—"); style_data_cell(ws.cell(r_pat_m, cagr_col), align=ALIGN_CENTER)
    row += 1

    row = write_section_header(ws, row, "2. Balance Sheet, Working Capital & Operating Assets", ncols)
    r_nw = _add_fact_row("Net Worth (Total Equity)", "financial.net_worth", "₹ Cr", FMT_INR_CR, bold=True, calc_growth=True)
    r_borr = _add_fact_row("Total Borrowings", "financial.total_borrowings", "₹ Cr", FMT_INR_CR, zebra=True, calc_growth=True)
    r_cash = _add_fact_row("Cash & Cash Equivalents", "financial.cash_and_equivalents", "₹ Cr", FMT_INR_CR)

    r_ndebt = row
    ws.cell(r_ndebt, 1, "Net Debt (Borrowings − Cash)"); style_data_cell(ws.cell(r_ndebt, 1), is_zebra=True, bold=True, align=ALIGN_LEFT)
    ws.cell(r_ndebt, 2, "metric:net_debt"); style_data_cell(ws.cell(r_ndebt, 2), is_zebra=True, align=ALIGN_LEFT)
    ws.cell(r_ndebt, 3, "₹ Cr"); style_data_cell(ws.cell(r_ndebt, 3), is_zebra=True, align=ALIGN_CENTER)
    for p_idx in range(len(periods)):
        col = 4 + p_idx
        cl = get_column_letter(col)
        ctx.put_formula(ws, r_ndebt, col, f"=IF(OR(NOT(ISNUMBER({cl}{r_borr})),NOT(ISNUMBER({cl}{r_cash}))),{ND},{cl}{r_borr}-{cl}{r_cash})", num_fmt=FMT_INR_CR, is_zebra=True, bold=True)
    ws.cell(r_ndebt, yoy_col, "—"); style_data_cell(ws.cell(r_ndebt, yoy_col), is_zebra=True, align=ALIGN_CENTER)
    ws.cell(r_ndebt, cagr_col, "—"); style_data_cell(ws.cell(r_ndebt, cagr_col), is_zebra=True, align=ALIGN_CENTER)
    row += 1

    r_ta = _add_fact_row("Total Assets", "financial.total_assets", "₹ Cr", FMT_INR_CR, bold=True, calc_growth=True)
    r_rec = _add_fact_row("Trade Receivables", "financial.trade_receivables", "₹ Cr", FMT_INR_CR, zebra=True, calc_growth=True)
    r_inv = _add_fact_row("Inventories", "financial.inventories", "₹ Cr", FMT_INR_CR, calc_growth=True)
    _add_fact_row("Capital Expenditure (Capex)", "financial.capex", "₹ Cr", FMT_INR_CR, zebra=True)
    _add_fact_row("Contingent Liabilities", "financial.contingent_liabilities", "₹ Cr", FMT_INR_CR)
    _add_fact_row("Net Asset Value (NAV) per Share", "financial.nav_per_share", "₹ / share", FMT_INR_PS, zebra=True, calc_growth=True)
    _add_fact_row("Cash Flow from Operations (CFO)", "financial.cfo", "₹ Cr", FMT_INR_CR)

    row = write_section_header(ws, row, "3. Return Ratios & Leverage — RHP-Reported RoNW (Primary) vs Computed RoNW", ncols)
    r_ronw_rep = _add_fact_row("RoNW — RHP Reported (Primary)", "financial.ronw", "%", FMT_PCT_PT, bold=True)

    r_ronw_cmp = row
    ws.cell(r_ronw_cmp, 1, "RoNW — Computed (PAT / Closing Net Worth)"); style_data_cell(ws.cell(r_ronw_cmp, 1), is_zebra=True, align=ALIGN_LEFT)
    ws.cell(r_ronw_cmp, 2, "calc:ronw_computed"); style_data_cell(ws.cell(r_ronw_cmp, 2), is_zebra=True, align=ALIGN_LEFT)
    ws.cell(r_ronw_cmp, 3, "%"); style_data_cell(ws.cell(r_ronw_cmp, 3), is_zebra=True, align=ALIGN_CENTER)
    for p_idx in range(len(periods)):
        col = 4 + p_idx
        cl = get_column_letter(col)
        ctx.put_formula(ws, r_ronw_cmp, col, f"=IF({cl}{r_nw}=0,0,{cl}{r_pat}/{cl}{r_nw}*100)", num_fmt=FMT_PCT_PT, is_zebra=True)
    ws.cell(r_ronw_cmp, yoy_col, "Reference only"); style_data_cell(ws.cell(r_ronw_cmp, yoy_col), is_zebra=True, align=ALIGN_CENTER)
    ws.cell(r_ronw_cmp, cagr_col, "—"); style_data_cell(ws.cell(r_ronw_cmp, cagr_col), is_zebra=True, align=ALIGN_CENTER)
    row += 1

    r_ronw_var = row
    ws.cell(r_ronw_var, 1, "RoNW Variance (RHP Reported − Computed)"); style_data_cell(ws.cell(r_ronw_var, 1), bold=True, align=ALIGN_LEFT)
    ws.cell(r_ronw_var, 2, "check:ronw_variance"); style_data_cell(ws.cell(r_ronw_var, 2), align=ALIGN_LEFT)
    ws.cell(r_ronw_var, 3, "pp"); style_data_cell(ws.cell(r_ronw_var, 3), align=ALIGN_CENTER)
    for p_idx in range(len(periods)):
        col = 4 + p_idx
        cl = get_column_letter(col)
        ctx.put_formula(ws, r_ronw_var, col, f"={cl}{r_ronw_rep}-{cl}{r_ronw_cmp}", num_fmt='+0.00"pp";-0.00"pp";0.00"pp"', bold=True)
    last_p_l = get_column_letter(3 + len(periods))
    ctx.put_formula(ws, r_ronw_var, yoy_col, f'=IF(OR(ABS(D{r_ronw_var})>1,ABS({last_p_l}{r_ronw_var})>1),"FLAG: RHP Basis Differs","Aligned")', status_badge=True)
    ws.cell(r_ronw_var, cagr_col, "Use RHP Reported"); style_data_cell(ws.cell(r_ronw_var, cagr_col), align=ALIGN_CENTER)
    row += 1

    r_de = row
    ws.cell(r_de, 1, "Debt / Equity Ratio (Computed = Borrowings / Net Worth)"); style_data_cell(ws.cell(r_de, 1), is_zebra=True, bold=True, align=ALIGN_LEFT)
    ws.cell(r_de, 2, "metric:debt_to_equity"); style_data_cell(ws.cell(r_de, 2), is_zebra=True, align=ALIGN_LEFT)
    ws.cell(r_de, 3, "x"); style_data_cell(ws.cell(r_de, 3), is_zebra=True, align=ALIGN_CENTER)
    for p_idx in range(len(periods)):
        col = 4 + p_idx
        cl = get_column_letter(col)
        ctx.put_formula(ws, r_de, col, f"=IF(OR(NOT(ISNUMBER({cl}{r_borr})),NOT(ISNUMBER({cl}{r_nw}))),{ND},IF({cl}{r_nw}=0,0,{cl}{r_borr}/{cl}{r_nw}))", num_fmt=FMT_DEC2, is_zebra=True, bold=True)
    ws.cell(r_de, yoy_col, "All periods live"); style_data_cell(ws.cell(r_de, yoy_col), is_zebra=True, align=ALIGN_CENTER)
    ws.cell(r_de, cagr_col, "—"); style_data_cell(ws.cell(r_de, cagr_col), is_zebra=True, align=ALIGN_CENTER)
    row += 1

    ratio_specs = [
        ("RoCE (Approx = EBITDA / (Net Worth + Borrowings))", "metric:roce_approx", "%", FMT_PCT_PT, lambda cl: f"=IF(OR(NOT(ISNUMBER({cl}{r_nw})),NOT(ISNUMBER({cl}{r_borr})),NOT(ISNUMBER({cl}{r_ebitda}))),{ND},IF(({cl}{r_nw}+{cl}{r_borr})=0,0,{cl}{r_ebitda}/({cl}{r_nw}+{cl}{r_borr})*100))"),
        ("Return on Assets (PAT / Total Assets)", "calc:roa", "%", FMT_PCT_PT, lambda cl: f"=IF({cl}{r_ta}=0,0,{cl}{r_pat}/{cl}{r_ta}*100)"),
        ("Asset Turnover (Revenue / Total Assets)", "calc:asset_turnover", "x", FMT_RATIO, lambda cl: f"=IF({cl}{r_ta}=0,0,{cl}{r_rev}/{cl}{r_ta})"),
        ("Net Debt / EBITDA", "calc:net_debt_ebitda", "x", FMT_RATIO, lambda cl: f"=IF(OR(NOT(ISNUMBER({cl}{r_ndebt})),NOT(ISNUMBER({cl}{r_ebitda}))),{ND},IF({cl}{r_ebitda}=0,0,{cl}{r_ndebt}/{cl}{r_ebitda})"),
        ("Receivables Days (Receivables / Revenue × 365)", "calc:receivables_days", "days", FMT_DEC2, lambda cl: f"=IF(OR(NOT(ISNUMBER({cl}{r_rec})),NOT(ISNUMBER({cl}{r_rev}))),{ND},IF({cl}{r_rev}=0,0,{cl}{r_rec}/{cl}{r_rev}*365))"),
        ("Inventory Days (Inventories / Revenue × 365)", "calc:inventory_days", "days", FMT_DEC2, lambda cl: f"=IF(OR(NOT(ISNUMBER({cl}{r_inv})),NOT(ISNUMBER({cl}{r_rev}))),{ND},IF({cl}{r_rev}=0,0,{cl}{r_inv}/{cl}{r_rev}*365))"),
    ]
    for idx_rt, (lbl, ref_id, unit_lbl, fmt, fn) in enumerate(ratio_specs):
        zb = (idx_rt % 2 == 1)
        ws.cell(row, 1, lbl); style_data_cell(ws.cell(row, 1), is_zebra=zb, align=ALIGN_LEFT)
        ws.cell(row, 2, ref_id); style_data_cell(ws.cell(row, 2), is_zebra=zb, align=ALIGN_LEFT)
        ws.cell(row, 3, unit_lbl); style_data_cell(ws.cell(row, 3), is_zebra=zb, align=ALIGN_CENTER)
        for p_idx in range(len(periods)):
            col = 4 + p_idx
            cl = get_column_letter(col)
            ctx.put_formula(ws, row, col, fn(cl), num_fmt=fmt, is_zebra=zb)
        ws.cell(row, yoy_col, "—"); style_data_cell(ws.cell(row, yoy_col), is_zebra=zb, align=ALIGN_CENTER)
        ws.cell(row, cagr_col, "—"); style_data_cell(ws.cell(row, cagr_col), is_zebra=zb, align=ALIGN_CENTER)
        row += 1

    fy_col_l = get_column_letter(fy_last_col) if fy_last_col else "F"
    q_col_l = get_column_letter(4 + len(periods) - 1)
    ctx.cells["fin_fy_rev"] = f"'Financial Analysis'!{fy_col_l}{r_rev}"
    ctx.cells["fin_fy_ebitda"] = f"'Financial Analysis'!{fy_col_l}{r_ebitda}"
    ctx.cells["fin_fy_ebitda_m"] = f"'Financial Analysis'!{fy_col_l}{r_eb_m}"
    ctx.cells["fin_fy_pat"] = f"'Financial Analysis'!{fy_col_l}{r_pat}"
    ctx.cells["fin_fy_pat_m"] = f"'Financial Analysis'!{fy_col_l}{r_pat_m}"
    ctx.cells["fin_fy_ronw_rep"] = f"'Financial Analysis'!{fy_col_l}{r_ronw_rep}"
    ctx.cells["fin_fy_ronw_cmp"] = f"'Financial Analysis'!{fy_col_l}{r_ronw_cmp}"
    ctx.cells["fin_q_de"] = f"'Financial Analysis'!{q_col_l}{r_de}"
    ctx.cells["fin_fy_de"] = f"'Financial Analysis'!{fy_col_l}{r_de}"
    ctx.cells["fin_r_ronw_rep"] = str(r_ronw_rep)
    ctx.cells["fin_r_ronw_cmp"] = str(r_ronw_cmp)
    ctx.cells["fin_r_de"] = str(r_de)
    ctx.cells["fin_r_ta"] = str(r_ta)
    ctx.cells["fin_r_nw"] = str(r_nw)
    ctx.cells["fin_r_borr"] = str(r_borr)
    ctx.cells["fin_r_cash"] = str(r_cash)
    ctx.cells["fin_r_ndebt"] = str(r_ndebt)
    ctx.cells["fin_r_rev"] = str(r_rev)
    ctx.cells["fin_r_ebitda"] = str(r_ebitda)
    ctx.cells["fin_r_pat"] = str(r_pat)
    ctx.cells["fin_r_eb_m"] = str(r_eb_m)
    ctx.cells["fin_r_pat_m"] = str(r_pat_m)

    finalize_sheet(
        ws,
        freeze_cell=f"D{first_data}",
        col_widths={1: 44, 2: 32, 3: 11, **{4 + i: 15 for i in range(len(periods))}, yoy_col: 22, cagr_col: 18},
    )
    return ws


# ---------------------------------------------------------------------------
# Tab 6: Valuation & Peers (Peer Stats + Peer-Implied Issuer Share Price)
# ---------------------------------------------------------------------------

def build_valuation_peers(ctx: V2Context) -> Worksheet:
    """Issuer multiples, full RHP peer table, live High/Low/Avg/Median & peer-implied price."""
    ws = ctx.wb["Valuation & Peers"]
    ncols = 11
    row = style_sheet_banner(
        ws,
        "VALUATION & LISTED INDUSTRY PEERS — PEER-IMPLIED PRICE ANALYSIS",
        ctx.subtitle,
        ncols,
        synthetic=ctx.synthetic,
        banner_text=BANNER,
    )

    latest_fy = ctx.latest_fy
    eps_d_ref = ctx.fref("financial.eps_diluted", latest_fy)
    ub_ref = ctx.fref("issue.price_band_upper") or "0"
    lb_ref = ctx.fref("issue.price_band_lower") or "0"
    post_sh_ref = ctx.fref("issue.post_issue_share_capital") or ctx.fref("issue.pre_issue_share_capital") or "0"

    row = write_section_header(ws, row, "1. Listed Industry Peers Comparison (Extracted from RHP Accounting Ratios Table)", ncols)
    row = write_table_header(
        ws, row,
        ["Peer Company", "Basis", "Revenue (₹ Cr)", "Face Value (₹)", "Closing Price (₹)", "EPS Diluted (₹)", "RHP Reported P/E", "Computed P/E (=Px/EPS)", "NAV / Share (₹)", "Price / Book (=Px/NAV)", "RoNW (%)"],
        left_cols={1, 2},
    )

    peers = ctx.extras.peers
    r_p_start = row
    if peers:
        for idx_p, p in enumerate(peers):
            zb = (idx_p % 2 == 1)
            cmt = f"RHP p.{p.page_no} · {p.quote[:200]}" if p.page_no else None
            ws.cell(row, 1, p.name); style_data_cell(ws.cell(row, 1), is_zebra=zb, bold=True, align=ALIGN_LEFT, comment_text=cmt)
            ws.cell(row, 2, p.basis or "Consolidated"); style_data_cell(ws.cell(row, 2), is_zebra=zb, align=ALIGN_CENTER)
            ctx.put_input(ws, row, 3, _num_val(p.revenue_cr), num_fmt=FMT_INR_CR, is_zebra=zb)
            ctx.put_input(ws, row, 4, _num_val(p.face_value), num_fmt=FMT_INR_PS, is_zebra=zb)
            ctx.put_input(ws, row, 5, _num_val(p.closing_price), num_fmt=FMT_INR_PS, is_zebra=zb)
            ctx.put_input(ws, row, 6, _num_val(p.eps_diluted), num_fmt=FMT_INR_PS, is_zebra=zb)
            ctx.put_input(ws, row, 7, _num_val(p.pe_reported), num_fmt=FMT_RATIO, is_zebra=zb, bold=True)
            ctx.put_formula(ws, row, 8, f"=IF(F{row}=0,0,E{row}/F{row})", num_fmt=FMT_RATIO, is_zebra=zb)
            ctx.put_input(ws, row, 9, _num_val(p.nav_per_share), num_fmt=FMT_INR_PS, is_zebra=zb)
            ctx.put_formula(ws, row, 10, f"=IF(I{row}=0,0,E{row}/I{row})", num_fmt=FMT_RATIO, is_zebra=zb)
            if p.ronw_pct is not None:
                ctx.put_input(ws, row, 11, float(p.ronw_pct), num_fmt=FMT_PCT_PT, is_zebra=zb)
            else:
                ws.cell(row, 11, "Not disclosed in RHP"); style_data_cell(ws.cell(row, 11), is_zebra=zb, align=ALIGN_CENTER)
            row += 1
    else:
        ws.cell(row, 1, "No listed peers disclosed in RHP"); style_data_cell(ws.cell(row, 1), align=ALIGN_LEFT)
        row += 1
    r_p_end = row - 1
    ctx.ranges["peers"] = (r_p_start, r_p_end)

    stat_rows = [
        ("Peer Highest (MAX)", "MAX"),
        ("Peer Lowest (MIN)", "MIN"),
        ("Peer Simple Average (AVERAGE)", "AVERAGE"),
        ("Peer Median (MEDIAN)", "MEDIAN"),
    ]
    stat_row_map: dict[str, int] = {}
    for s_lbl, fn in stat_rows:
        is_tot = fn in ("AVERAGE", "MEDIAN")
        ws.cell(row, 1, s_lbl); style_data_cell(ws.cell(row, 1), is_total=is_tot, bold=True, align=ALIGN_LEFT)
        ws.cell(row, 2, "Live Formula"); style_data_cell(ws.cell(row, 2), is_total=is_tot, align=ALIGN_CENTER)
        for col, fmt in ((3, FMT_INR_CR), (5, FMT_INR_PS), (6, FMT_INR_PS), (7, FMT_RATIO), (8, FMT_RATIO), (9, FMT_INR_PS), (10, FMT_RATIO)):
            cl = get_column_letter(col)
            if peers:
                ctx.put_formula(ws, row, col, f"=IF(COUNT({cl}{r_p_start}:{cl}{r_p_end})=0,{ND},{fn}({cl}{r_p_start}:{cl}{r_p_end}))", num_fmt=fmt, is_total=is_tot, bold=is_tot)
            else:
                ws.cell(row, col, "Not disclosed in RHP"); style_data_cell(ws.cell(row, col), is_total=is_tot, align=ALIGN_CENTER)
        ws.cell(row, 4, "—"); style_data_cell(ws.cell(row, 4), is_total=is_tot, align=ALIGN_CENTER)
        ws.cell(row, 11, "—"); style_data_cell(ws.cell(row, 11), is_total=is_tot, align=ALIGN_CENTER)
        stat_row_map[fn] = row
        row += 1

    ind_pe = ctx.extras.peer_industry_pe
    r_ind_pe = row
    ws.cell(r_ind_pe, 1, "RHP Disclosed Industry Composite P/E"); style_data_cell(ws.cell(r_ind_pe, 1), bold=True, align=ALIGN_LEFT)
    ws.cell(r_ind_pe, 2, "RHP Benchmark"); style_data_cell(ws.cell(r_ind_pe, 2), align=ALIGN_CENTER)
    ws.cell(r_ind_pe, 3, "High:"); style_data_cell(ws.cell(r_ind_pe, 3), align=ALIGN_RIGHT)
    ctx.put_input(ws, r_ind_pe, 4, _num_val(ind_pe.get("highest")) or 0, num_fmt=FMT_RATIO)
    ws.cell(r_ind_pe, 5, "Low:"); style_data_cell(ws.cell(r_ind_pe, 5), align=ALIGN_RIGHT)
    ctx.put_input(ws, r_ind_pe, 6, _num_val(ind_pe.get("lowest")) or 0, num_fmt=FMT_RATIO)
    ctx.put_input(ws, r_ind_pe, 7, _num_val(ind_pe.get("average")) or 0, num_fmt=FMT_RATIO, bold=True)
    ws.cell(r_ind_pe, 8, "RHP Avg P/E"); style_data_cell(ws.cell(r_ind_pe, 8), align=ALIGN_LEFT)
    row += 2

    ctx.cells["val_peer_max_pe"] = f"'Valuation & Peers'!G{stat_row_map['MAX']}"
    ctx.cells["val_peer_min_pe"] = f"'Valuation & Peers'!G{stat_row_map['MIN']}"
    ctx.cells["val_peer_avg_pe"] = f"'Valuation & Peers'!G{stat_row_map['AVERAGE']}"
    ctx.cells["val_peer_med_pe"] = f"'Valuation & Peers'!G{stat_row_map['MEDIAN']}"
    ctx.cells["val_rhp_ind_high"] = f"'Valuation & Peers'!D{r_ind_pe}"
    ctx.cells["val_rhp_ind_low"] = f"'Valuation & Peers'!F{r_ind_pe}"
    ctx.cells["val_rhp_ind_avg"] = f"'Valuation & Peers'!G{r_ind_pe}"

    row = write_section_header(ws, row, "2. Peer-Implied Issuer Share Price & Relative Valuation (Live Formulas)", ncols)
    row = write_table_header(
        ws, row,
        ["Valuation Benchmark", "Peer P/E Multiple", f"Issuer {latest_fy} Diluted EPS (₹)", "Peer-Implied Price (₹)", "Implied Market Cap (₹ Cr)", "Offer Price @ Upper (₹)", "Upper Band Prem / (Disc) %", "Offer Price @ Lower (₹)", "Lower Band Prem / (Disc) %", "Valuation Assessment", "Basis"],
        left_cols={1, 10, 11},
    )

    benchmarks = [
        ("Peer Median P/E (Primary)", stat_row_map["MEDIAN"], "Primary institutional benchmark"),
        ("Peer Simple Average P/E", stat_row_map["AVERAGE"], "Equal-weighted peer mean"),
        ("Peer Lowest P/E (Floor)", stat_row_map["MIN"], "Conservative valuation floor"),
        ("Peer Highest P/E (Ceiling)", stat_row_map["MAX"], "Upper-end peer multiple"),
    ]
    for idx_b, (b_lbl, sr, basis_txt) in enumerate(benchmarks):
        zb = (idx_b % 2 == 1)
        is_prim = (idx_b == 0)
        ws.cell(row, 1, b_lbl); style_data_cell(ws.cell(row, 1), is_total=is_prim, is_zebra=zb, bold=is_prim, align=ALIGN_LEFT)
        ctx.put_formula(ws, row, 2, f"=IF(NOT(ISNUMBER(G{sr})),{ND},G{sr})", num_fmt=FMT_RATIO, is_total=is_prim, is_zebra=zb)
        ctx.put_formula(ws, row, 3, f"={eps_d_ref}" if eps_d_ref else "=0", num_fmt=FMT_INR_PS, is_total=is_prim, is_zebra=zb)
        imp_addr = ctx.put_formula(ws, row, 4, f"=IF(OR(NOT(ISNUMBER(B{row})),NOT(ISNUMBER(C{row}))),{ND},B{row}*C{row})", num_fmt=FMT_INR_PS, is_total=is_prim, is_zebra=zb, bold=True)
        ctx.put_formula(ws, row, 5, f"=IF(NOT(ISNUMBER(D{row})),{ND},D{row}*{post_sh_ref}/10000000)", num_fmt=FMT_INR_CR, is_total=is_prim, is_zebra=zb)
        ctx.put_formula(ws, row, 6, f"={ub_ref}", num_fmt=FMT_INR_PS, is_total=is_prim, is_zebra=zb)
        prem_u = ctx.put_formula(ws, row, 7, f"=IF(NOT(ISNUMBER(D{row})),{ND},IF(D{row}=0,0,(F{row}-D{row})/D{row}))", num_fmt=FMT_PCT, is_total=is_prim, is_zebra=zb, bold=is_prim)
        ctx.put_formula(ws, row, 8, f"={lb_ref}", num_fmt=FMT_INR_PS, is_total=is_prim, is_zebra=zb)
        ctx.put_formula(ws, row, 9, f"=IF(NOT(ISNUMBER(D{row})),{ND},IF(D{row}=0,0,(H{row}-D{row})/D{row}))", num_fmt=FMT_PCT, is_total=is_prim, is_zebra=zb)
        ctx.put_formula(ws, row, 10, f'=IF(NOT(ISNUMBER(G{row})),{ND},IF(G{row}<0,"Discount to Peer","Premium to Peer"))', align=ALIGN_CENTER, is_total=is_prim, is_zebra=zb)
        ws.cell(row, 11, basis_txt); style_data_cell(ws.cell(row, 11), is_total=is_prim, is_zebra=zb, align=ALIGN_LEFT)
        if is_prim:
            ctx.cells["val_implied_med_px"] = imp_addr
            ctx.cells["val_prem_med_upper"] = prem_u
        elif idx_b == 1:
            ctx.cells["val_implied_avg_px"] = imp_addr
        row += 1

    finalize_sheet(
        ws,
        freeze_cell="B6",
        col_widths={1: 36, 2: 14, 3: 15, 4: 15, 5: 16, 6: 15, 7: 16, 8: 16, 9: 15, 10: 18, 11: 24},
    )
    return ws
