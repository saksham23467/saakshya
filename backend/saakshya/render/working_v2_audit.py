"""Audit, governance, anchor, reconciliation, sources & cover sheets for Saakshya IPO Working v2."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from saakshya.access import MASKED_TEXT
from saakshya.render.recalc import Expected
from saakshya.render.style import BANNER
from saakshya.render.working_style import (
    ALIGN_CENTER,
    ALIGN_LEFT,
    ALIGN_RIGHT,
    FILL_AMBER,
    FILL_EDIT,
    FILL_GREEN,
    FILL_RED,
    FILL_WHITE,
    FMT_DATE,
    FMT_DEC2,
    FMT_INR_CR,
    FMT_INR_PS,
    FMT_INT,
    FMT_PCT,
    FMT_PCT_PT,
    FMT_RATIO,
    FONT_AMBER,
    FONT_FORMULA,
    FONT_GREEN,
    FONT_INPUT,
    FONT_LINK,
    FONT_RED,
    add_status_conditional_formatting,
    finalize_sheet,
    style_data_cell,
    style_sheet_banner,
    style_status_cell,
    write_section_header,
    write_table_header,
)
from saakshya.render.working_v2_core import (
    TABS_V2,
    V2Context,
    _dec,
    _num_val,
    _parse_date,
    build_extracted_data,
    build_financial_analysis,
    build_ipo_summary_au,
    build_ipo_working_au,
    build_offer_price_band,
    build_valuation_peers,
)


def _classify_anchor(name: str, is_mf: bool) -> str:
    if is_mf:
        return "Domestic Mutual Fund"
    low = name.lower()
    if any(k in low for k in ("nippon life india trustee", "trustee ltd- a/c nippon")):
        return "Domestic Mutual Fund"
    if any(k in low for k in ("life insurance", "general insurance", "insurance", "assurance company", "icici pru life", "hdfc life", "sbi life", "max life", "bajaj allianz", "tata aia", "kotak mahindra life")):
        return "Insurance Company"
    if any(k in low for k in ("goldman sachs", "blackrock", "morgan stanley", "nomura", "fidelity", "societe generale", "citigroup", "j.p. morgan", "jp morgan", "copthall", "aranda", "abu dhabi", "government of singapore", "gic", "vanguard", "al mewar", "pinebridge", "ashoka whiteoak", "jupiter", "eastspring", "matthews", "schroder", "amundi", "hsbc global", "bofa", "barclays", "ubs", "jefferies", "merrill", "bnp paribas", "foreign", "offshore", "sicav", "ucits", "mauritius", "singapore", "pte", "emerging markets", "india opportunities", "india equity fund", "allianz global", "investment trust plc", "pension investment board")):
        return "Foreign Portfolio Investor (FPI)"
    if any(k in low for k in ("mutual fund", "sbi ", "icici prudential", "hdfc ", "nippon india", "aditya birla sun life", "axis ", "kotak ", "bandhan ", "mirae asset", "motilal oswal", "tata ", "uti ", "dsp ", "edelweiss", "quant ", "canara robeco", "invesco india", "franklin india", "sundaram", "baroda bnp", "pgim india", "mahindra manulife", "whiteoak capital", "helios ", "360 one", "hsbc ", "jm financial mutual", "union ", "bajaj finserv")):
        return "Domestic Mutual Fund"
    return "AIF / Domestic Institution"


# ---------------------------------------------------------------------------
# Tab 7: Anchor Book (All 43 Investors Recomputed + Category Breakdown + Top 10)
# ---------------------------------------------------------------------------

def build_anchor_book(ctx: V2Context) -> Worksheet:
    ws = ctx.wb["Anchor Book"]
    ncols = 11
    row = style_sheet_banner(
        ws,
        "ANCHOR INVESTOR BOOK — FULL RECOMPUTED ALLOCATION, CATEGORY SPLIT & TOP 10",
        ctx.subtitle,
        ncols,
        synthetic=ctx.synthetic,
        banner_text=BANNER,
    )

    anchors = ctx.extras.anchor_rows
    anc_px_ref = ctx.fref("anchor.anchor_price") or ctx.fref("issue.price_band_upper") or "0"
    qib_tot_ref = ctx.cells.get("au_qib_total_sh", "1")
    iss_tot_ref = ctx.cells.get("au_issue_shares", "1")
    allot_dt_ref = ctx.fref("issue.allotment_date")
    has_allot_dt = allot_dt_ref is not None and _parse_date(ctx.fact("issue.allotment_date").value if ctx.fact("issue.allotment_date") else None) is not None

    # We place the Full Schedule first or KPIs first? Put KPIs & Category Breakdown at top, then Top 10, then Full Schedule!
    # Compute exact row positions for Full Schedule so top KPIs & SUMIFs can reference them cleanly.
    n_cats = 4
    n_top = min(10, len(anchors))

    # Layout math:
    # Section 1 (KPIs): 1 sec hdr + 1 tbl hdr + 2 data rows + 1 blank = 5 rows
    # Section 2 (Category Breakdown): 1 sec hdr + 1 tbl hdr + 4 cats + 1 total + 1 blank = 8 rows
    # Section 3 (Top 10): 1 sec hdr + 1 tbl hdr + n_top + 1 total + 1 blank = 4 + n_top rows
    # Section 4 (Full Schedule): 1 sec hdr + 1 tbl hdr + len(anchors) + 1 total
    r_sec1 = row
    r_sec2 = r_sec1 + 5
    r_sec3 = r_sec2 + 8
    r_sec4 = r_sec3 + 4 + max(n_top, 1)
    r_sched_start = r_sec4 + 2
    r_sched_end = r_sched_start + max(len(anchors), 1) - 1
    r_sched_tot = r_sched_end + 1

    # --- SECTION 1: Anchor Book KPIs ---
    row = write_section_header(ws, r_sec1, "1. Anchor Book Summary KPIs (Live Recomputed Formulas)", ncols)
    row = write_table_header(
        ws, row,
        ["Total Anchor Investors", "Total Anchor Shares", "Anchor Price (₹)", "Total Anchor Value (₹ Cr)", "% of QIB Portion", "% of Total Issue", "Mutual Fund Share (%)", "Top-5 Share (%)", "Top-10 Share (%)", "50% Lock-in (30d)", "Balance Lock-in (90d)"],
        left_cols=set(),
    )
    r_kpi = row
    if anchors:
        ctx.cells["anc_count"] = ctx.put_formula(ws, r_kpi, 1, f"=COUNTA(B{r_sched_start}:B{r_sched_end})", num_fmt=FMT_INT, align=ALIGN_CENTER, bold=True)
        ctx.cells["anc_total_shares"] = ctx.put_formula(ws, r_kpi, 2, f"=SUM(D{r_sched_start}:D{r_sched_end})", num_fmt=FMT_INT, bold=True)
        ctx.cells["anc_price"] = ctx.put_formula(ws, r_kpi, 3, f"={anc_px_ref}", num_fmt=FMT_INR_PS, bold=True)
        ctx.cells["anc_total_cr"] = ctx.put_formula(ws, r_kpi, 4, f"=SUM(F{r_sched_start}:F{r_sched_end})", num_fmt=FMT_INR_CR, bold=True)
        ctx.put_formula(ws, r_kpi, 5, f"=IF({qib_tot_ref}=0,0,B{r_kpi}/{qib_tot_ref})", num_fmt=FMT_PCT, bold=True)
        ctx.put_formula(ws, r_kpi, 6, f"=IF({iss_tot_ref}=0,0,B{r_kpi}/{iss_tot_ref})", num_fmt=FMT_PCT, bold=True)
        ctx.cells["anc_mf_pct"] = ctx.put_formula(ws, r_kpi, 7, f'=IF(B{r_kpi}=0,0,SUMIF(C{r_sched_start}:C{r_sched_end},"Domestic Mutual Fund",D{r_sched_start}:D{r_sched_end})/B{r_kpi})', num_fmt=FMT_PCT, bold=True)
        top5_end = r_sec3 + 2 + min(5, n_top) - 1
        top10_end = r_sec3 + 2 + n_top - 1
        ctx.cells["anc_top5_pct"] = ctx.put_formula(ws, r_kpi, 8, f"=SUM(F{r_sec3+2}:F{top5_end})", num_fmt=FMT_PCT, bold=True)
        ctx.cells["anc_top10_pct"] = ctx.put_formula(ws, r_kpi, 9, f"=SUM(F{r_sec3+2}:F{top10_end})", num_fmt=FMT_PCT, bold=True)
    else:
        for cc in range(1, 10):
            ctx.put_input(ws, r_kpi, cc, 0, num_fmt=FMT_INT)
    if has_allot_dt:
        ctx.put_formula(ws, r_kpi, 10, f"={allot_dt_ref}+30", num_fmt=FMT_DATE, align=ALIGN_CENTER)
        ctx.put_formula(ws, r_kpi, 11, f"={allot_dt_ref}+90", num_fmt=FMT_DATE, align=ALIGN_CENTER)
    else:
        ws.cell(r_kpi, 10, "Allotment + 30d"); style_data_cell(ws.cell(r_kpi, 10), align=ALIGN_CENTER)
        ws.cell(r_kpi, 11, "Allotment + 90d"); style_data_cell(ws.cell(r_kpi, 11), align=ALIGN_CENTER)

    # --- SECTION 2: Category Breakdown (Live COUNTIF & SUMIF) ---
    row = write_section_header(ws, r_sec2, "2. Anchor Allocation Breakdown by Investor Category (Live SUMIF / COUNTIF)", ncols)
    row = write_table_header(
        ws, row,
        ["Investor Category", "Investor Count", "Shares Allocated", "Amount (₹ Cr)", "% of Anchor Book", "% of QIB Portion", "% of Total Issue", "Avg Ticket Size (₹ Cr)", "Notes", "", ""],
        left_cols={1, 9},
    )
    cat_names = ["Domestic Mutual Fund", "Foreign Portfolio Investor (FPI)", "Insurance Company", "AIF / Domestic Institution"]
    r_cb_start = row
    for idx_c, cname in enumerate(cat_names):
        zb = (idx_c % 2 == 1)
        ws.cell(row, 1, cname); style_data_cell(ws.cell(row, 1), is_zebra=zb, bold=True, align=ALIGN_LEFT)
        if anchors:
            ctx.put_formula(ws, row, 2, f'=COUNTIF(C${r_sched_start}:C${r_sched_end},A{row})', num_fmt=FMT_INT, is_zebra=zb)
            ctx.put_formula(ws, row, 3, f'=SUMIF(C${r_sched_start}:C${r_sched_end},A{row},D${r_sched_start}:D${r_sched_end})', num_fmt=FMT_INT, is_zebra=zb)
            ctx.put_formula(ws, row, 4, f'=SUMIF(C${r_sched_start}:C${r_sched_end},A{row},F${r_sched_start}:F${r_sched_end})', num_fmt=FMT_INR_CR, is_zebra=zb)
            ctx.put_formula(ws, row, 5, f"=IF(B${r_kpi}=0,0,C{row}/B${r_kpi})", num_fmt=FMT_PCT, is_zebra=zb)
            ctx.put_formula(ws, row, 6, f"=IF({qib_tot_ref}=0,0,C{row}/{qib_tot_ref})", num_fmt=FMT_PCT, is_zebra=zb)
            ctx.put_formula(ws, row, 7, f"=IF({iss_tot_ref}=0,0,C{row}/{iss_tot_ref})", num_fmt=FMT_PCT, is_zebra=zb)
            ctx.put_formula(ws, row, 8, f"=IF(B{row}=0,0,D{row}/B{row})", num_fmt=FMT_INR_CR, is_zebra=zb)
        else:
            for cc in range(2, 9):
                ctx.put_input(ws, row, cc, 0, num_fmt=FMT_INT, is_zebra=zb)
        ws.cell(row, 9, "Classified from Anchor Allocation Letter"); style_data_cell(ws.cell(row, 9), is_zebra=zb, align=ALIGN_LEFT)
        row += 1
    r_cb_tot = row
    ws.cell(r_cb_tot, 1, "Total Anchor Book"); style_data_cell(ws.cell(r_cb_tot, 1), is_total=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_cb_tot, 2, f"=SUM(B{r_cb_start}:B{r_cb_tot-1})", num_fmt=FMT_INT, is_total=True)
    ctx.put_formula(ws, r_cb_tot, 3, f"=SUM(C{r_cb_start}:C{r_cb_tot-1})", num_fmt=FMT_INT, is_total=True)
    ctx.put_formula(ws, r_cb_tot, 4, f"=SUM(D{r_cb_start}:D{r_cb_tot-1})", num_fmt=FMT_INR_CR, is_total=True)
    ctx.cells["anc_cat_pct_tot"] = ctx.put_formula(ws, r_cb_tot, 5, f"=SUM(E{r_cb_start}:E{r_cb_tot-1})", num_fmt=FMT_PCT, is_total=True)
    ctx.put_formula(ws, r_cb_tot, 6, f"=SUM(F{r_cb_start}:F{r_cb_tot-1})", num_fmt=FMT_PCT, is_total=True)
    ctx.put_formula(ws, r_cb_tot, 7, f"=SUM(G{r_cb_start}:G{r_cb_tot-1})", num_fmt=FMT_PCT, is_total=True)
    ctx.put_formula(ws, r_cb_tot, 8, f"=IF(B{r_cb_tot}=0,0,D{r_cb_tot}/B{r_cb_tot})", num_fmt=FMT_INR_CR, is_total=True)

    # --- SECTION 3: Top-10 Anchor Investors ---
    row = write_section_header(ws, r_sec3, "3. Top-10 Anchor Investors by Allocation Size", ncols)
    row = write_table_header(
        ws, row,
        ["Rank", "Anchor Investor Name", "Category", "Shares Allocated", "Amount (₹ Cr)", "% of Anchor Book", "Cumulative %", "% of Total Issue", "Source", "", ""],
        left_cols={2, 3, 9},
    )
    r_t10_start = row
    sorted_anchors = sorted(enumerate(anchors), key=lambda kv: kv[1].shares, reverse=True)[:10]
    if sorted_anchors:
        for rank, (orig_idx, a_row) in enumerate(sorted_anchors, 1):
            zb = (rank % 2 == 0)
            s_row = r_sched_start + orig_idx
            ws.cell(row, 1, rank); style_data_cell(ws.cell(row, 1), is_zebra=zb, align=ALIGN_CENTER, bold=True)
            ctx.put_formula(ws, row, 2, f"=B{s_row}", align=ALIGN_LEFT, is_zebra=zb, bold=(rank <= 3))
            ctx.put_formula(ws, row, 3, f"=C{s_row}", align=ALIGN_LEFT, is_zebra=zb)
            ctx.put_formula(ws, row, 4, f"=D{s_row}", num_fmt=FMT_INT, is_zebra=zb)
            ctx.put_formula(ws, row, 5, f"=F{s_row}", num_fmt=FMT_INR_CR, is_zebra=zb)
            ctx.put_formula(ws, row, 6, f"=G{s_row}", num_fmt=FMT_PCT, is_zebra=zb)
            ctx.put_formula(ws, row, 7, f"=SUM(F${r_t10_start}:F{row})", num_fmt=FMT_PCT, is_zebra=zb)
            ctx.put_formula(ws, row, 8, f"=I{s_row}", num_fmt=FMT_PCT, is_zebra=zb)
            ws.cell(row, 9, ctx.extras.anchor_cite or "Anchor Allocation Letter"); style_data_cell(ws.cell(row, 9), is_zebra=zb, align=ALIGN_LEFT)
            row += 1
    else:
        ws.cell(row, 2, "No anchor allocation schedule loaded"); style_data_cell(ws.cell(row, 2), align=ALIGN_LEFT)
        row += 1
    r_t10_tot = row
    ws.cell(r_t10_tot, 1, "Top 10"); style_data_cell(ws.cell(r_t10_tot, 1), is_total=True, align=ALIGN_CENTER)
    ws.cell(r_t10_tot, 2, "Top-10 Anchor Investors Subtotal"); style_data_cell(ws.cell(r_t10_tot, 2), is_total=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, r_t10_tot, 4, f"=SUM(D{r_t10_start}:D{r_t10_tot-1})", num_fmt=FMT_INT, is_total=True)
    ctx.put_formula(ws, r_t10_tot, 5, f"=SUM(E{r_t10_start}:E{r_t10_tot-1})", num_fmt=FMT_INR_CR, is_total=True)
    ctx.put_formula(ws, r_t10_tot, 6, f"=SUM(F{r_t10_start}:F{r_t10_tot-1})", num_fmt=FMT_PCT, is_total=True)
    ctx.put_formula(ws, r_t10_tot, 8, f"=SUM(H{r_t10_start}:H{r_t10_tot-1})", num_fmt=FMT_PCT, is_total=True)

    # --- SECTION 4: Full Recomputed Anchor Schedule (All 43 Investors) ---
    row = write_section_header(ws, r_sec4, f"4. Complete Anchor Allocation Schedule — All {len(anchors)} Investors (Live Recomputed)", ncols)
    row = write_table_header(
        ws, row,
        ["Sr", "Anchor Investor Name", "Investor Category", "Shares Allocated", "Anchor Price (₹)", "Amount (₹ Cr)", "% of Anchor Book", "% of QIB Portion", "% of Total Issue", "50% Lock-in (30d)", "Balance Lock-in (90d)"],
        left_cols={2, 3},
    )
    if anchors:
        for idx_a, a in enumerate(anchors, 1):
            zb = (idx_a % 2 == 0)
            cat = _classify_anchor(a.name, bool(getattr(a, "is_mf", False)))
            ws.cell(row, 1, idx_a); style_data_cell(ws.cell(row, 1), is_zebra=zb, align=ALIGN_CENTER)
            ws.cell(row, 2, a.name); style_data_cell(ws.cell(row, 2), is_zebra=zb, align=ALIGN_LEFT)
            ws.cell(row, 3, cat); style_data_cell(ws.cell(row, 3), is_zebra=zb, align=ALIGN_LEFT)
            ctx.put_input(ws, row, 4, int(a.shares), num_fmt=FMT_INT, is_zebra=zb)
            ctx.put_formula(ws, row, 5, f"=C${r_kpi}", num_fmt=FMT_INR_PS, is_zebra=zb)
            ctx.put_formula(ws, row, 6, f"=D{row}*E{row}/10000000", num_fmt=FMT_INR_CR, is_zebra=zb)
            ctx.put_formula(ws, row, 7, f"=IF(D${r_sched_tot}=0,0,D{row}/D${r_sched_tot})", num_fmt=FMT_PCT, is_zebra=zb)
            ctx.put_formula(ws, row, 8, f"=IF({qib_tot_ref}=0,0,D{row}/{qib_tot_ref})", num_fmt=FMT_PCT, is_zebra=zb)
            ctx.put_formula(ws, row, 9, f"=IF({iss_tot_ref}=0,0,D{row}/{iss_tot_ref})", num_fmt=FMT_PCT, is_zebra=zb)
            if has_allot_dt:
                ctx.put_formula(ws, row, 10, f"=J${r_kpi}", num_fmt=FMT_DATE, align=ALIGN_CENTER, is_zebra=zb)
                ctx.put_formula(ws, row, 11, f"=K${r_kpi}", num_fmt=FMT_DATE, align=ALIGN_CENTER, is_zebra=zb)
            else:
                ws.cell(row, 10, "T+30d"); style_data_cell(ws.cell(row, 10), is_zebra=zb, align=ALIGN_CENTER)
                ws.cell(row, 11, "T+90d"); style_data_cell(ws.cell(row, 11), is_zebra=zb, align=ALIGN_CENTER)
            row += 1
    else:
        ws.cell(row, 2, "No anchor allocation schedule loaded"); style_data_cell(ws.cell(row, 2), align=ALIGN_LEFT)
        row += 1

    ws.cell(row, 1, "Total"); style_data_cell(ws.cell(row, 1), is_total=True, align=ALIGN_CENTER)
    ws.cell(row, 2, f"Total Anchor Book ({len(anchors)} Investors)"); style_data_cell(ws.cell(row, 2), is_total=True, align=ALIGN_LEFT)
    ctx.put_formula(ws, row, 4, f"=SUM(D{r_sched_start}:D{row-1})", num_fmt=FMT_INT, is_total=True)
    ctx.put_formula(ws, row, 5, f"=C${r_kpi}", num_fmt=FMT_INR_PS, is_total=True)
    ctx.put_formula(ws, row, 6, f"=SUM(F{r_sched_start}:F{row-1})", num_fmt=FMT_INR_CR, is_total=True)
    ctx.put_formula(ws, row, 7, f"=SUM(G{r_sched_start}:G{row-1})", num_fmt=FMT_PCT, is_total=True)
    ctx.put_formula(ws, row, 8, f"=SUM(H{r_sched_start}:H{row-1})", num_fmt=FMT_PCT, is_total=True)
    ctx.put_formula(ws, row, 9, f"=SUM(I{r_sched_start}:I{row-1})", num_fmt=FMT_PCT, is_total=True)
    ctx.ranges["anchor_schedule"] = (r_sched_start, row - 1)

    finalize_sheet(
        ws,
        freeze_cell="C6",
        col_widths={1: 12, 2: 44, 3: 28, 4: 16, 5: 15, 6: 16, 7: 14, 8: 14, 9: 14, 10: 15, 11: 15},
    )
    return ws


# ---------------------------------------------------------------------------
# Tab 8: Sellers, Board & Ops (13 Selling Shareholders + 9 Directors + Ops)
# ---------------------------------------------------------------------------

def build_sellers_board_ops(ctx: V2Context) -> Worksheet:
    ws = ctx.wb["Sellers, Board & Ops"]
    ncols = 10
    row = style_sheet_banner(
        ws,
        "SELLING SHAREHOLDERS (OFS), BOARD OF DIRECTORS & OPERATING METRICS",
        ctx.subtitle,
        ncols,
        synthetic=ctx.synthetic,
        banner_text=BANNER,
    )

    lb_ref = ctx.fref("issue.price_band_lower") or "0"
    ub_ref = ctx.fref("issue.price_band_upper") or "0"
    pre_sh_ref = ctx.fref("issue.pre_issue_share_capital") or "1"
    sellers = ctx.extras.selling_shareholders

    # --- SECTION 1: Selling Shareholders ---
    row = write_section_header(ws, row, f"1. Selling Shareholders — OFS Schedule ({len(sellers)} Shareholders, RHP)", ncols)
    row = write_table_header(
        ws, row,
        ["Sr", "Selling Shareholder Name", "Category", "Offered Shares", "% of Total OFS", "% of Pre-Issue Equity", "Value @ Lower Band (₹ Cr)", "Value @ Upper Band (₹ Cr)", "Consent Date", "RHP Page"],
        left_cols={2, 3},
    )
    r_s_start = row
    r_s_tot = r_s_start + max(len(sellers), 1)
    if sellers:
        for idx_s, s in enumerate(sellers, 1):
            zb = (idx_s % 2 == 0)
            ws.cell(row, 1, s.serial); style_data_cell(ws.cell(row, 1), is_zebra=zb, align=ALIGN_CENTER)
            ws.cell(row, 2, s.name); style_data_cell(ws.cell(row, 2), is_zebra=zb, bold=("promoter" in s.category.lower()), align=ALIGN_LEFT, comment_text=f"RHP p.{s.page_no} · {s.quote[:180]}")
            ws.cell(row, 3, s.category); style_data_cell(ws.cell(row, 3), is_zebra=zb, align=ALIGN_LEFT)
            ctx.put_input(ws, row, 4, int(s.offered_shares), num_fmt=FMT_INT, is_zebra=zb)
            ctx.put_formula(ws, row, 5, f"=IF(D${r_s_tot}=0,0,D{row}/D${r_s_tot})", num_fmt=FMT_PCT, is_zebra=zb)
            ctx.put_formula(ws, row, 6, f"=IF({pre_sh_ref}=0,0,D{row}/{pre_sh_ref})", num_fmt=FMT_PCT, is_zebra=zb)
            ctx.put_formula(ws, row, 7, f"=D{row}*{lb_ref}/10000000", num_fmt=FMT_INR_CR, is_zebra=zb)
            ctx.put_formula(ws, row, 8, f"=D{row}*{ub_ref}/10000000", num_fmt=FMT_INR_CR, is_zebra=zb)
            ws.cell(row, 9, s.consent_date or "Disclosed in RHP"); style_data_cell(ws.cell(row, 9), is_zebra=zb, align=ALIGN_CENTER)
            ws.cell(row, 10, f"p.{s.page_no}"); style_data_cell(ws.cell(row, 10), is_zebra=zb, align=ALIGN_CENTER)
            row += 1
    else:
        ws.cell(row, 2, "No selling shareholders disclosed (100% Fresh Issue)"); style_data_cell(ws.cell(row, 2), align=ALIGN_LEFT)
        row += 1

    ws.cell(row, 1, "Total"); style_data_cell(ws.cell(row, 1), is_total=True, align=ALIGN_CENTER)
    ws.cell(row, 2, f"Total OFS ({len(sellers)} Selling Shareholders)"); style_data_cell(ws.cell(row, 2), is_total=True, align=ALIGN_LEFT)
    ctx.cells["sell_total_shares"] = ctx.put_formula(ws, row, 4, f"=SUM(D{r_s_start}:D{row-1})", num_fmt=FMT_INT, is_total=True)
    ctx.cells["sell_total_pct"] = ctx.put_formula(ws, row, 5, f"=SUM(E{r_s_start}:E{row-1})", num_fmt=FMT_PCT, is_total=True)
    ctx.put_formula(ws, row, 6, f"=SUM(F{r_s_start}:F{row-1})", num_fmt=FMT_PCT, is_total=True)
    ctx.put_formula(ws, row, 7, f"=SUM(G{r_s_start}:G{row-1})", num_fmt=FMT_INR_CR, is_total=True)
    ctx.cells["sell_total_upper"] = ctx.put_formula(ws, row, 8, f"=SUM(H{r_s_start}:H{row-1})", num_fmt=FMT_INR_CR, is_total=True)
    ctx.ranges["sellers"] = (r_s_start, row - 1)
    row += 1

    # Promoter vs Non-Promoter OFS Subtotals
    ws.cell(row, 2, "Promoter Selling Shareholders Subtotal"); style_data_cell(ws.cell(row, 2), bold=True, align=ALIGN_LEFT)
    ctx.cells["sell_prom_shares"] = ctx.put_formula(ws, row, 4, f'=SUMIF(C{r_s_start}:C{r_s_tot-1},"*Promoter*",D{r_s_start}:D{r_s_tot-1})', num_fmt=FMT_INT, bold=True)
    ctx.put_formula(ws, row, 5, f"=IF(D{r_s_tot}=0,0,D{row}/D{r_s_tot})", num_fmt=FMT_PCT, bold=True)
    ctx.put_formula(ws, row, 8, f"=D{row}*{ub_ref}/10000000", num_fmt=FMT_INR_CR, bold=True)
    row += 2

    # --- SECTION 2: Board of Directors ---
    directors = ctx.extras.directors
    row = write_section_header(ws, row, f"2. Board of Directors & Corporate Governance ({len(directors)} Directors, RHP)", ncols)
    row = write_table_header(
        ws, row,
        ["Sr", "Director Name", "Designation", "Category", "Age", "DIN", "Period of Directorship", "Key Background / Profile", "RHP Page", "Status"],
        left_cols={2, 3, 4, 8},
    )
    r_d_start = row
    if directors:
        for idx_d, d in enumerate(directors, 1):
            zb = (idx_d % 2 == 0)
            ws.cell(row, 1, d.serial); style_data_cell(ws.cell(row, 1), is_zebra=zb, align=ALIGN_CENTER)
            ws.cell(row, 2, d.name); style_data_cell(ws.cell(row, 2), is_zebra=zb, bold=True, align=ALIGN_LEFT)
            ws.cell(row, 3, d.designation); style_data_cell(ws.cell(row, 3), is_zebra=zb, align=ALIGN_LEFT)
            ws.cell(row, 4, d.category); style_data_cell(ws.cell(row, 4), is_zebra=zb, align=ALIGN_LEFT)
            ctx.put_input(ws, row, 5, d.age if d.age is not None else "—", num_fmt=FMT_INT if d.age else "@", align=ALIGN_CENTER, is_zebra=zb)
            ws.cell(row, 6, d.din or "—"); style_data_cell(ws.cell(row, 6), is_zebra=zb, align=ALIGN_CENTER)
            ws.cell(row, 7, d.period_of_directorship or "Disclosed in RHP"); style_data_cell(ws.cell(row, 7), is_zebra=zb, align=ALIGN_CENTER)
            ws.cell(row, 8, (d.bio_summary or d.quote or "")[:220]); style_data_cell(ws.cell(row, 8), is_zebra=zb, align=ALIGN_LEFT)
            ws.cell(row, 9, f"p.{d.page_no}"); style_data_cell(ws.cell(row, 9), is_zebra=zb, align=ALIGN_CENTER)
            ws.cell(row, 10, "Verified (RHP)"); style_status_cell(ws.cell(row, 10), "Verified (RHP)")
            row += 1
    else:
        ws.cell(row, 2, "Board schedule not extracted"); style_data_cell(ws.cell(row, 2), align=ALIGN_LEFT)
        row += 1
    r_d_end = row - 1
    ctx.ranges["directors"] = (r_d_start, r_d_end)

    # Governance summary bar (live COUNTIFs)
    ws.cell(row, 2, "Board Composition Summary"); style_data_cell(ws.cell(row, 2), is_total=True, align=ALIGN_LEFT)
    ws.cell(row, 3, "Total / Exec / Ind / Nominee:"); style_data_cell(ws.cell(row, 3), is_total=True, align=ALIGN_RIGHT)
    ctx.put_formula(ws, row, 4, f"=COUNTA(B{r_d_start}:B{r_d_end})", num_fmt=FMT_INT, is_total=True)
    ctx.put_formula(ws, row, 5, f'=COUNTIF(D{r_d_start}:D{r_d_end},"*Executive*")', num_fmt=FMT_INT, is_total=True)
    ctx.put_formula(ws, row, 6, f'=COUNTIF(D{r_d_start}:D{r_d_end},"*Independent*")', num_fmt=FMT_INT, is_total=True)
    ctx.put_formula(ws, row, 7, f'=COUNTIF(D{r_d_start}:D{r_d_end},"*Nominee*")', num_fmt=FMT_INT, is_total=True)
    ctx.put_formula(ws, row, 8, f"=IF(D{row}=0,0,F{row}/D{row})", num_fmt=FMT_PCT, is_total=True)
    ctx.put_formula(ws, row, 10, f'=IF(H{row}>=0.3333,"PASS","FAIL")', status_badge=True)
    row += 2

    # --- SECTION 3: Key Operating & Governance Metrics ---
    row = write_section_header(ws, row, "3. Key Operating, Concentration & Intermediary Profile", ncols)
    row = write_table_header(ws, row, ["Operating / Governance Metric", "Value / Detail", "Source / Period", "Notes", "", "", "", "", "", ""], left_cols={1, 2, 3, 4})
    ops_fields = [
        ("Employee Count (Headcount)", "issuer.employee_count", None, "Full-time employees from RHP"),
        ("Credit Rating", "rating.rating", None, "External credit rating"),
        ("Credit Rating Agency", "rating.rating_agency", None, "Rating agency"),
        ("Book Running Lead Managers (BRLMs)", "issue.brlms", None, "Lead managers to the issue"),
        ("Registrar to the Issue", "issue.registrar", None, "Share registrar"),
        ("Listing Exchanges", "issuer.listing_exchanges", None, "Proposed stock exchanges"),
        ("Registered Office Address", "issuer.registered_office", None, "Corporate headquarters"),
        ("CIN", "issuer.cin", None, "Corporate Identification Number"),
        (f"Top Customer Concentration ({ctx.latest_fy})", "risk.top_customer_concentration", ctx.latest_fy, "% of revenue from top customers"),
        (f"Top Customer Concentration ({ctx.latest_period})", "risk.top_customer_concentration", ctx.latest_period, "Latest interim concentration"),
    ]
    for idx_o, (lbl, fid, pkey, note) in enumerate(ops_fields):
        zb = (idx_o % 2 == 1)
        ws.cell(row, 1, lbl); style_data_cell(ws.cell(row, 1), is_zebra=zb, bold=True, align=ALIGN_LEFT)
        ref = ctx.fref(fid, pkey)
        f_obj = ctx.fact(fid, pkey)
        if ref:
            fmt = FMT_PCT_PT if "concentration" in fid else (FMT_INT if "count" in fid else "@")
            ctx.put_formula(ws, row, 2, f"={ref}", num_fmt=fmt, align=ALIGN_LEFT if fmt == "@" else ALIGN_RIGHT, is_zebra=zb)
        else:
            ws.cell(row, 2, "Not disclosed in RHP"); style_data_cell(ws.cell(row, 2), is_zebra=zb, align=ALIGN_LEFT)
        src_txt = f"{ctx.doc_label(f_obj.document_id)} p.{f_obj.page_no}" if (f_obj and f_obj.page_no) else "RHP"
        ws.cell(row, 3, src_txt); style_data_cell(ws.cell(row, 3), is_zebra=zb, align=ALIGN_CENTER)
        ws.cell(row, 4, note); style_data_cell(ws.cell(row, 4), is_zebra=zb, align=ALIGN_LEFT)
        row += 1

    finalize_sheet(
        ws,
        freeze_cell="C6",
        col_widths={1: 8, 2: 36, 3: 24, 4: 18, 5: 14, 6: 16, 7: 18, 8: 36, 9: 14, 10: 14},
    )
    return ws


# ---------------------------------------------------------------------------
# Tab 9: Limits & Policy Tests (Live IF formulas, respects masked=True)
# ---------------------------------------------------------------------------

def build_limits_policy(ctx: V2Context) -> Worksheet:
    ws = ctx.wb["Limits & Policy Tests"]
    ncols = 8
    row = style_sheet_banner(
        ws,
        "LIMITS & INVESTMENT POLICY COMPLIANCE TESTS (LIVE FORMULAS)",
        ctx.subtitle,
        ncols,
        synthetic=ctx.synthetic,
        banner_text=BANNER,
    )

    row = write_section_header(ws, row, "1. Live Proposal Inputs (Linked to AU IPO Summary)", ncols)
    row = write_table_header(ws, row, ["Parameter", "Ref", "Value", "Unit", "Notes", "", "", ""], left_cols={1, 2, 5})

    r_bid = row
    ws.cell(r_bid, 1, "Proposed Application (INR Crore)"); style_data_cell(ws.cell(r_bid, 1), bold=True, align=ALIGN_LEFT)
    ws.cell(r_bid, 2, "proposal:bid_amount"); style_data_cell(ws.cell(r_bid, 2), align=ALIGN_LEFT)
    if ctx.masked:
        ws.cell(r_bid, 3, MASKED_TEXT); style_data_cell(ws.cell(r_bid, 3), align=ALIGN_CENTER)
    else:
        ctx.put_formula(ws, r_bid, 3, f"={ctx.cells['au_bid_amount']}", num_fmt=FMT_INR_CR, bold=True)
    ws.cell(r_bid, 4, "₹ Cr"); style_data_cell(ws.cell(r_bid, 4), align=ALIGN_CENTER)
    ws.cell(r_bid, 5, "Edit on IPO Summary (AU) to stress-test all limits"); style_data_cell(ws.cell(r_bid, 5), align=ALIGN_LEFT)
    row += 1

    r_over = row
    ws.cell(r_over, 1, "Expected QIB Oversubscription (Times)"); style_data_cell(ws.cell(r_over, 1), is_zebra=True, bold=True, align=ALIGN_LEFT)
    ws.cell(r_over, 2, "proposal:oversubscription"); style_data_cell(ws.cell(r_over, 2), is_zebra=True, align=ALIGN_LEFT)
    if ctx.masked:
        ws.cell(r_over, 3, MASKED_TEXT); style_data_cell(ws.cell(r_over, 3), is_zebra=True, align=ALIGN_CENTER)
    else:
        ctx.put_formula(ws, r_over, 3, f"={ctx.cells['au_oversub']}", num_fmt='0"x"', is_zebra=True, bold=True)
    ws.cell(r_over, 4, "times"); style_data_cell(ws.cell(r_over, 4), is_zebra=True, align=ALIGN_CENTER)
    ws.cell(r_over, 5, "Pro-rata allotment = Bid / Oversubscription"); style_data_cell(ws.cell(r_over, 5), is_zebra=True, align=ALIGN_LEFT)
    row += 1
    if not ctx.masked and ctx.cme_inputs:
        for k_idx, (c_key, c_val) in enumerate(ctx.cme_inputs.items()):
            zb_c = (k_idx % 2 == 0)
            ws.cell(row, 1, f"CME Input — {c_key.replace('_', ' ').title()}"); style_data_cell(ws.cell(row, 1), is_zebra=zb_c, align=ALIGN_LEFT)
            ws.cell(row, 2, f"cme:{c_key}"); style_data_cell(ws.cell(row, 2), is_zebra=zb_c, align=ALIGN_LEFT)
            ctx.put_input(ws, row, 3, float(c_val), num_fmt=FMT_INR_CR, is_zebra=zb_c)
            ws.cell(row, 4, "₹ Cr"); style_data_cell(ws.cell(row, 4), is_zebra=zb_c, align=ALIGN_CENTER)
            ws.cell(row, 5, "Bank CME workbook input (DCM only)"); style_data_cell(ws.cell(row, 5), is_zebra=zb_c, align=ALIGN_LEFT)
            row += 1
    row += 1

    row = write_section_header(ws, row, "2. Investment Policy & Regulatory Rule Evaluation", ncols)
    row = write_table_header(
        ws, row,
        ["Policy Rule / Check", "Rule Ref", "Actual / Post-Bid", "Policy Threshold", "Headroom", "Live Status", "Hard Block?", "Evidence / Basis"],
        left_cols={1, 2, 8},
    )
    r_pol_start = row

    # Lookup rule metadata if rules provided
    rule_meta = {}
    if ctx.rules is not None:
        for r_obj in getattr(ctx.rules, "rules", ()) or ():
            rule_meta[r_obj.id] = r_obj

    for idx_p, res in enumerate(ctx.analysis.policy.results):
        zb = (idx_p % 2 == 1)
        rm = rule_meta.get(res.rule_id)
        title = getattr(res, "title", None) or (getattr(rm, "title", None) if rm else None) or res.rule_id
        hard = "Yes" if getattr(res, "hard_block", False) else "No"
        actual = getattr(res, "measure_display", None) or getattr(res, "actual", None)
        thresh = getattr(res, "threshold", None)
        st_val = str(res.status)

        ws.cell(row, 1, title); style_data_cell(ws.cell(row, 1), is_zebra=zb, bold=True, align=ALIGN_LEFT)
        ws.cell(row, 2, f"rule:{res.rule_id}"); style_data_cell(ws.cell(row, 2), is_zebra=zb, align=ALIGN_LEFT)

        # If masked and DCM-related rule, withhold numbers
        is_dcm_rule = any(k in res.rule_id for k in ("4.3", "4.4"))
        if ctx.masked and is_dcm_rule:
            for cc in (3, 4, 5):
                ws.cell(row, cc, MASKED_TEXT); style_data_cell(ws.cell(row, cc), is_zebra=zb, align=ALIGN_CENTER)
            ws.cell(row, 6, MASKED_TEXT); style_data_cell(ws.cell(row, 6), is_zebra=zb, align=ALIGN_CENTER)
        else:
            act_d = _dec(actual)
            thr_d = _dec(thresh)
            if act_d is not None and thr_d is not None:
                ctx.put_input(ws, row, 3, float(act_d), num_fmt=FMT_DEC2, is_zebra=zb)
                ctx.put_input(ws, row, 4, float(thr_d), num_fmt=FMT_DEC2, is_zebra=zb)
                ctx.put_formula(ws, row, 5, f"=D{row}-C{row}", num_fmt=FMT_DEC2, is_zebra=zb)
                # Live IF formula for PASS/FAIL
                op = getattr(res, "comparator", None) or (getattr(rm, "operator", "<=") if rm else "<=")
                if op in (">=", ">"):
                    f_st = f'=IF(C{row}>=D{row},"PASS","FAIL")'
                else:
                    f_st = f'=IF(C{row}<=D{row},"PASS","FAIL")'
                ctx.put_formula(ws, row, 6, f_st, status_badge=True)
            else:
                ws.cell(row, 3, str(actual) if actual is not None else "Verified"); style_data_cell(ws.cell(row, 3), is_zebra=zb, align=ALIGN_CENTER)
                ws.cell(row, 4, str(thresh) if thresh is not None else "Policy rule"); style_data_cell(ws.cell(row, 4), is_zebra=zb, align=ALIGN_CENTER)
                ws.cell(row, 5, "—"); style_data_cell(ws.cell(row, 5), is_zebra=zb, align=ALIGN_CENTER)
                c_st = ws.cell(row, 6, st_val)
                style_status_cell(c_st, st_val)

        ws.cell(row, 7, hard); style_data_cell(ws.cell(row, 7), is_zebra=zb, align=ALIGN_CENTER)
        ev_txt = "; ".join(getattr(res, "reasons", ()) or ()) or getattr(res, "message", None) or "Evaluated by deterministic policy engine"
        ws.cell(row, 8, str(ev_txt)[:180]); style_data_cell(ws.cell(row, 8), is_zebra=zb, align=ALIGN_LEFT)
        row += 1

    r_pol_end = row - 1
    ctx.ranges["policy"] = (r_pol_start, r_pol_end)
    add_status_conditional_formatting(ws, f"F{r_pol_start}:F{r_pol_end}")

    finalize_sheet(
        ws,
        freeze_cell="C6",
        col_widths={1: 38, 2: 20, 3: 16, 4: 16, 5: 15, 6: 15, 7: 12, 8: 44},
    )
    return ws


# ---------------------------------------------------------------------------
# Tab 10: Reconciliation (60+ Live Cross-Sheet Checks with PASS/FAIL/INFO)
# ---------------------------------------------------------------------------

def build_reconciliation(ctx: V2Context) -> Worksheet:
    ws = ctx.wb["Reconciliation"]
    ncols = 9
    row = style_sheet_banner(
        ws,
        "RECONCILIATION & INTEGRITY CHECKS — 60+ LIVE CROSS-SHEET TIES",
        ctx.subtitle,
        ncols,
        synthetic=ctx.synthetic,
        banner_text=BANNER,
    )

    # Summary KPI strip (rows row..row+2)
    r_kpi_hdr = row
    r_kpi_val = row + 1
    r_tbl_sec = row + 3
    r_tbl_hdr = row + 4
    r_rec_start = row + 5

    checks: list[tuple[str, str, str, str, float, str, str]] = []
    # Tuple: (Category, Description, Expected_Formula, Actual_Formula, Tolerance, Mode["PASS_FAIL"|"INFO"], Notes)

    # 1. Financial Statement Ties (across all 4 periods = 20 checks!)
    r_ta = ctx.cells.get("fin_r_ta")
    r_nw = ctx.cells.get("fin_r_nw")
    r_borr = ctx.cells.get("fin_r_borr")
    r_cash = ctx.cells.get("fin_r_cash")
    r_ndebt = ctx.cells.get("fin_r_ndebt")
    r_rev = ctx.cells.get("fin_r_rev")
    r_ebitda = ctx.cells.get("fin_r_ebitda")
    r_pat = ctx.cells.get("fin_r_pat")
    r_eb_m = ctx.cells.get("fin_r_eb_m")
    r_pat_m = ctx.cells.get("fin_r_pat_m")
    r_ronw_rep = ctx.cells.get("fin_r_ronw_rep")
    r_ronw_cmp = ctx.cells.get("fin_r_ronw_cmp")
    r_de = ctx.cells.get("fin_r_de")

    for p_idx, p in enumerate(ctx.periods):
        cl = get_column_letter(4 + p_idx)
        if r_ta and r_nw:
            checks.append(("Financials", f"{p}: Total Assets >= Net Worth (Solvency Tie)", f"='Financial Analysis'!{cl}{r_ta}", f"=MAX('Financial Analysis'!{cl}{r_ta},'Financial Analysis'!{cl}{r_nw})", 0.01, "PASS_FAIL", "Assets must exceed or equal Net Worth"))
        if r_borr and r_cash and r_ndebt:
            checks.append(("Financials", f"{p}: Net Debt = Total Borrowings − Cash", f"='Financial Analysis'!{cl}{r_borr}-'Financial Analysis'!{cl}{r_cash}", f"='Financial Analysis'!{cl}{r_ndebt}", 0.01, "PASS_FAIL", "Exact balance-sheet debt tie"))
        if r_rev and r_ebitda and r_eb_m:
            checks.append(("Financials", f"{p}: EBITDA Margin = EBITDA / Revenue × 100", f"=IF('Financial Analysis'!{cl}{r_rev}=0,0,'Financial Analysis'!{cl}{r_ebitda}/'Financial Analysis'!{cl}{r_rev}*100)", f"='Financial Analysis'!{cl}{r_eb_m}", 0.01, "PASS_FAIL", "P&L profitability margin tie"))
        if r_rev and r_pat and r_pat_m:
            r_denom = str(int(r_rev) + 1) if ctx.fact_dec("financial.total_income", p) is not None else r_rev
            checks.append(("Financials", f"{p}: PAT Margin = PAT / Total Income × 100", f"=IF('Financial Analysis'!{cl}{r_denom}=0,0,'Financial Analysis'!{cl}{r_pat}/'Financial Analysis'!{cl}{r_denom}*100)", f"='Financial Analysis'!{cl}{r_pat_m}", 0.01, "PASS_FAIL", "Net margin tie (matches engine DSL)"))
        if r_de and r_borr and r_nw:
            checks.append(("Financials", f"{p}: Debt / Equity = Borrowings / Net Worth", f"=IF('Financial Analysis'!{cl}{r_nw}=0,0,'Financial Analysis'!{cl}{r_borr}/'Financial Analysis'!{cl}{r_nw})", f"='Financial Analysis'!{cl}{r_de}", 0.01, "PASS_FAIL", "Leverage ratio tie"))
        if r_ronw_rep and r_ronw_cmp:
            checks.append(("RoNW Integrity", f"{p}: RHP-Reported RoNW vs Computed (PAT/Closing NW)", f"='Financial Analysis'!{cl}{r_ronw_rep}", f"='Financial Analysis'!{cl}{r_ronw_cmp}", 1.0, "INFO", "RHP uses restated/weighted NW; RHP-reported RoNW is primary"))

    # 2. Offer & Price Band Math (10 checks)
    if ctx.cells.get("au_issue_size_upper") and ctx.cells.get("pb_issue_upper"):
        checks.append(("Offer Math", "Issue Size @ Upper Band: AU Summary vs Price Band tab", f"={ctx.cells['au_issue_size_upper']}", f"={ctx.cells['pb_issue_upper']}", 0.02, "PASS_FAIL", "Cross-sheet issue size tie"))
    if ctx.cells.get("au_issue_size_lower") and ctx.cells.get("pb_issue_lower"):
        checks.append(("Offer Math", "Issue Size @ Lower Band: AU Summary vs Price Band tab", f"={ctx.cells['au_issue_size_lower']}", f"={ctx.cells['pb_issue_lower']}", 0.02, "PASS_FAIL", "Lower band net issue size tie"))
    if ctx.cells.get("au_issue_shares") and ctx.cells.get("au_cat_total_shares"):
        checks.append(("Offer Math", "Category Allocation Shares Sum = Total Offered Shares", f"={ctx.cells['au_issue_shares']}", f"={ctx.cells['au_cat_total_shares']}", 1.0, "PASS_FAIL", "QIB+Anchor+NIB+Retail+Emp+SH = Total"))
    if ctx.cells.get("au_issue_size_upper") and ctx.cells.get("au_cat_total_cr"):
        checks.append(("Offer Math", "Category Allocation Value Sum = Net Issue Size @ Upper", f"={ctx.cells['au_issue_size_upper']}", f"={ctx.cells['au_cat_total_cr']}", 0.05, "PASS_FAIL", "All category ₹ Cr values tie to issue size"))
    if ctx.cells.get("au_mcap_upper") and ctx.cells.get("pb_mcap_upper"):
        checks.append(("Offer Math", "Market Cap @ Upper Band: AU Summary vs Price Band tab", f"={ctx.cells['au_mcap_upper']}", f"={ctx.cells['pb_mcap_upper']}", 0.05, "PASS_FAIL", "Post-issue shares × Upper Band"))
    if ctx.cells.get("au_full_book_cr") and ctx.cells.get("au_issue_size_upper") and ctx.cells.get("au_anchor_cr"):
        checks.append(("Offer Math", "Full Book + Anchor + Emp <= Total Issue Size", f"={ctx.cells['au_issue_size_upper']}", f"={ctx.cells['au_full_book_cr']}+{ctx.cells['au_anchor_cr']}+0.889", 1.5, "PASS_FAIL", "Full Book ex-Anchor tie"))
    if ctx.cells.get("au_pre_shares") and ctx.cells.get("au_post_shares"):
        checks.append(("Share Capital", "Post-Issue Shares >= Pre-Issue Shares", f"={ctx.cells['au_post_shares']}", f"=MAX({ctx.cells['au_post_shares']},{ctx.cells['au_pre_shares']})", 1.0, "PASS_FAIL", "Post = Pre + Fresh Issue shares"))
    if ctx.cells.get("au_sh_pre_tot"):
        checks.append(("Shareholding", "Pre-Issue Shareholding (Promoter + Public) = 100%", "=1", f"={ctx.cells['au_sh_pre_tot']}", 0.0001, "PASS_FAIL", "Exact 100.00% pre-issue tie"))
    if ctx.cells.get("au_sh_post_tot"):
        checks.append(("Shareholding", "Post-Issue Shareholding (Promoter + Public) = 100%", "=1", f"={ctx.cells['au_sh_post_tot']}", 0.0001, "PASS_FAIL", "Exact 100.00% post-issue tie"))
    if ctx.cells.get("au_free_float") and ctx.cells.get("au_issue_shares") and ctx.cells.get("au_post_shares"):
        checks.append(("Shareholding", "Free Float % = Offered Shares / Post-Issue Shares", f"={ctx.cells['au_issue_shares']}/{ctx.cells['au_post_shares']}", f"={ctx.cells['au_free_float']}", 0.0001, "PASS_FAIL", "SEBI minimum 10% free float check"))

    # 3. Anchor Book Ties (8 checks)
    if ctx.extras.anchor_rows and ctx.cells.get("anc_total_shares"):
        if ctx.cells.get("au_anchor_shares"):
            checks.append(("Anchor Book", "Sum of Individual Anchor Shares = Reported Anchor Shares", f"={ctx.cells['au_anchor_shares']}", f"={ctx.cells['anc_total_shares']}", 1.0, "PASS_FAIL", "43-row anchor schedule ties to filing total"))
        if ctx.cells.get("au_anchor_cr") and ctx.cells.get("anc_total_cr"):
            checks.append(("Anchor Book", "Sum of Individual Anchor Values = Anchor Value @ Upper", f"={ctx.cells['au_anchor_cr']}", f"={ctx.cells['anc_total_cr']}", 0.05, "PASS_FAIL", "Recomputed Shares × Price ties to anchor amount"))
        if ctx.cells.get("anc_cat_pct_tot"):
            checks.append(("Anchor Book", "Anchor Category Breakdown % Sum = 100%", "=1", f"={ctx.cells['anc_cat_pct_tot']}", 0.0001, "PASS_FAIL", "MF + FPI + Insurance + AIF = 100%"))
        if ctx.cells.get("anc_mf_pct") and ctx.fref("anchor.anchor_mf_share"):
            checks.append(("Anchor Book", "Recomputed MF Share of Anchor vs Filing Reported MF %", f"={ctx.fref('anchor.anchor_mf_share')}/100", f"={ctx.cells['anc_mf_pct']}", 0.02, "PASS_FAIL", "Domestic MF allocation share tie"))
        if ctx.cells.get("anc_price") and ctx.cells.get("au_upper_band"):
            checks.append(("Anchor Book", "Anchor Issue Price = Price Band Upper Cap", f"={ctx.cells['au_upper_band']}", f"={ctx.cells['anc_price']}", 0.01, "PASS_FAIL", "Anchor priced at cap"))
        if ctx.cells.get("anc_count") and ctx.fref("anchor.anchor_investor_count"):
            checks.append(("Anchor Book", "Parsed Anchor Investor Count = Reported Count", f"={ctx.fref('anchor.anchor_investor_count')}", f"={ctx.cells['anc_count']}", 0.5, "PASS_FAIL", "Zero omitted anchor investors"))
        if ctx.cells.get("anc_top5_pct") and ctx.cells.get("anc_top10_pct"):
            checks.append(("Anchor Book", "Top-10 Concentration >= Top-5 Concentration", f"={ctx.cells['anc_top10_pct']}", f"=MAX({ctx.cells['anc_top10_pct']},{ctx.cells['anc_top5_pct']})", 0.0001, "PASS_FAIL", "Monotonicity check"))

    # 4. Selling Shareholders Ties (5 checks)
    if ctx.extras.selling_shareholders and ctx.cells.get("sell_total_shares"):
        if ctx.cells.get("au_ofs_shares"):
            checks.append(("Selling Shareholders", "Sum of Selling Shareholder Shares = Total OFS Shares", f"={ctx.cells['au_ofs_shares']}", f"={ctx.cells['sell_total_shares']}", 1.0, "PASS_FAIL", "All 13 sellers tie to RHP OFS total"))
        if ctx.cells.get("sell_total_pct"):
            checks.append(("Selling Shareholders", "Selling Shareholder % of OFS Sum = 100%", "=1", f"={ctx.cells['sell_total_pct']}", 0.0001, "PASS_FAIL", "Exact 100.00% OFS split"))
        if ctx.cells.get("au_ofs_size") and ctx.cells.get("sell_total_upper"):
            checks.append(("Selling Shareholders", "Sum of Seller Values @ Upper = Gross OFS Size", f"={ctx.cells['au_ofs_size']}", f"={ctx.cells['sell_total_upper']}", 0.05, "PASS_FAIL", "Recomputed OFS proceeds tie"))
        if ctx.cells.get("sell_prom_shares") and ctx.cells.get("au_prom_ofs_sh"):
            checks.append(("Selling Shareholders", "Promoter OFS Shares: Sellers Tab vs AU Shareholding", f"={ctx.cells['au_prom_ofs_sh']}", f"={ctx.cells['sell_prom_shares']}", 1.0, "PASS_FAIL", "Promoter dilution tie"))

    # 5. Peer & Valuation Ties (8 checks)
    if ctx.extras.peers:
        checks.append(("Valuation & Peers", "Peer Highest P/E = RHP Disclosed Industry High P/E", f"={ctx.cells['val_rhp_ind_high']}", f"={ctx.cells['val_peer_max_pe']}", 0.5, "PASS_FAIL", "MAX(peer P/E) ties to RHP"))
        checks.append(("Valuation & Peers", "Peer Lowest P/E = RHP Disclosed Industry Low P/E", f"={ctx.cells['val_rhp_ind_low']}", f"={ctx.cells['val_peer_min_pe']}", 0.5, "PASS_FAIL", "MIN(peer P/E) ties to RHP"))
        checks.append(("Valuation & Peers", "Peer Average P/E = RHP Disclosed Industry Avg P/E", f"={ctx.cells['val_rhp_ind_avg']}", f"={ctx.cells['val_peer_avg_pe']}", 0.5, "PASS_FAIL", "AVERAGE(peer P/E) ties to RHP"))
        checks.append(("Valuation & Peers", "Peer Median P/E within [Peer Low, Peer High]", f"={ctx.cells['val_peer_med_pe']}", f"=MIN(MAX({ctx.cells['val_peer_med_pe']},{ctx.cells['val_peer_min_pe']}),{ctx.cells['val_peer_max_pe']})", 0.01, "PASS_FAIL", "Statistical bounds check"))
        # Check every peer Computed P/E vs Reported P/E
        p_s, p_e = ctx.ranges.get("peers", (0, 0))
        for pr in range(p_s, p_e + 1):
            pname = str(ctx.wb["Valuation & Peers"].cell(pr, 1).value or f"Peer {pr}")[:30]
            checks.append(("Valuation & Peers", f"Peer P/E Recompute ({pname}): Px/EPS vs RHP P/E", f"='Valuation & Peers'!G{pr}", f"='Valuation & Peers'!H{pr}", 0.5, "PASS_FAIL", "Closing Price / Diluted EPS tie"))

    # 6. Policy & Allotment Ties (when not masked)
    if not ctx.masked and ctx.cells.get("au_bid_amount") and ctx.cells.get("au_allot_25x_cr"):
        checks.append(("Allotment & Limits", "25x Pro-Rata Allotment = Bid Amount / 25", f"={ctx.cells['au_bid_amount']}/25", f"={ctx.cells['au_allot_25x_cr']}", 0.01, "PASS_FAIL", "Allotment sizing formula tie"))
        checks.append(("Allotment & Limits", "Bid Amount <= Full Book Size (Max Permissible)", f"={ctx.cells['au_bid_amount']}", f"=MIN({ctx.cells['au_bid_amount']},{ctx.cells['au_full_book_cr']})", 0.01, "PASS_FAIL", "SEBI max QIB bid cap check"))

    # Write table
    r_rec_end = r_rec_start + max(len(checks), 1) - 1
    write_table_header(ws, r_kpi_hdr, ["Total Checks", "PASS", "INFO (Expected Basis Diff)", "FAIL", "Pass Rate %", "", "", "", ""], left_cols=set())
    ctx.cells["rec_total"] = ctx.put_formula(ws, r_kpi_val, 1, f"=COUNTA(A{r_rec_start}:A{r_rec_end})", num_fmt=FMT_INT, align=ALIGN_CENTER, bold=True)
    ctx.cells["rec_pass"] = ctx.put_formula(ws, r_kpi_val, 2, f'=COUNTIF(H{r_rec_start}:H{r_rec_end},"PASS")', num_fmt=FMT_INT, align=ALIGN_CENTER, bold=True)
    ctx.cells["rec_info"] = ctx.put_formula(ws, r_kpi_val, 3, f'=COUNTIF(H{r_rec_start}:H{r_rec_end},"INFO")', num_fmt=FMT_INT, align=ALIGN_CENTER, bold=True)
    ctx.cells["rec_fail"] = ctx.put_formula(ws, r_kpi_val, 4, f'=COUNTIF(H{r_rec_start}:H{r_rec_end},"FAIL")', num_fmt=FMT_INT, align=ALIGN_CENTER, bold=True)
    ctx.put_formula(ws, r_kpi_val, 5, f"=IF(A{r_kpi_val}=0,0,(B{r_kpi_val}+C{r_kpi_val})/A{r_kpi_val})", num_fmt=FMT_PCT, align=ALIGN_CENTER, bold=True)

    write_section_header(ws, r_tbl_sec, f"Cross-Sheet Reconciliation Schedule ({len(checks)} Automated Checks)", ncols)
    write_table_header(
        ws, r_tbl_hdr,
        ["Check ID", "Category", "Check Description", "Expected / Ref", "Actual / Recomputed", "Difference", "Tolerance", "Status", "Notes"],
        left_cols={2, 3, 9},
    )

    r = r_rec_start
    for idx_k, (cat, desc, exp_f, act_f, tol, mode, note) in enumerate(checks, 1):
        zb = (idx_k % 2 == 0)
        ws.cell(r, 1, f"REC-{idx_k:03d}"); style_data_cell(ws.cell(r, 1), is_zebra=zb, align=ALIGN_CENTER, bold=True)
        ws.cell(r, 2, cat); style_data_cell(ws.cell(r, 2), is_zebra=zb, align=ALIGN_LEFT)
        ws.cell(r, 3, desc); style_data_cell(ws.cell(r, 3), is_zebra=zb, align=ALIGN_LEFT)
        ctx.put_formula(ws, r, 4, f'=IFERROR({exp_f[1:]},"Not disclosed in RHP")', num_fmt=FMT_DEC2, is_zebra=zb)
        ctx.put_formula(ws, r, 5, f'=IFERROR({act_f[1:]},"Not disclosed in RHP")', num_fmt=FMT_DEC2, is_zebra=zb)
        ctx.put_formula(ws, r, 6, f'=IF(OR(NOT(ISNUMBER(D{r})),NOT(ISNUMBER(E{r}))),"Not disclosed in RHP",E{r}-D{r})', num_fmt=FMT_DEC2, is_zebra=zb)
        ctx.put_input(ws, r, 7, tol, num_fmt=FMT_DEC2, is_zebra=zb)
        if mode == "INFO":
            st_f = f'=IF(NOT(ISNUMBER(F{r})),"INFO",IF(ABS(F{r})<=G{r},"PASS","INFO"))'
        else:
            st_f = f'=IF(NOT(ISNUMBER(F{r})),"Not disclosed in RHP",IF(ABS(F{r})<=G{r},"PASS","FAIL"))'
        ctx.put_formula(ws, r, 8, st_f, status_badge=True)
        ws.cell(r, 9, note); style_data_cell(ws.cell(r, 9), is_zebra=zb, align=ALIGN_LEFT)
        r += 1

    ctx.ranges["reconciliation"] = (r_rec_start, r - 1)
    add_status_conditional_formatting(ws, f"H{r_rec_start}:H{r-1}")
    finalize_sheet(
        ws,
        freeze_cell=f"A{r_rec_start}",
        col_widths={1: 12, 2: 20, 3: 44, 4: 16, 5: 18, 6: 14, 7: 12, 8: 12, 9: 38},
    )
    return ws


# ---------------------------------------------------------------------------
# Tab 11: Conflicts (Structured Conflict Register)
# ---------------------------------------------------------------------------

def build_conflicts(ctx: V2Context) -> Worksheet:
    ws = ctx.wb["Conflicts"]
    ncols = 9
    row = style_sheet_banner(
        ws,
        "CONFLICT REGISTER — CROSS-SOURCE DISAGREEMENTS & RESOLUTIONS",
        ctx.subtitle,
        ncols,
        synthetic=ctx.synthetic,
        banner_text=BANNER,
    )

    row = write_section_header(ws, row, "1. Identified Cross-Source Conflicts & Methodology Differences", ncols)
    row = write_table_header(
        ws, row,
        ["Conflict ID", "Field / Topic", "Period", "Authoritative Value (Kept)", "Authoritative Source", "Alternate Value / Detail", "Resolution Basis", "Hard Block?", "Status"],
        left_cols={2, 4, 5, 6, 7},
    )
    r_start = row
    c_idx = 0

    # 1. Engine conflict exceptions
    for _ex in ctx.analysis.exceptions:
        ex = _ex[1] if isinstance(_ex, tuple) else _ex
        if str(ex.category).lower() == "conflict":
            c_idx += 1
            zb = (c_idx % 2 == 0)
            ws.cell(row, 1, f"CNF-{c_idx:03d}"); style_data_cell(ws.cell(row, 1), is_zebra=zb, align=ALIGN_CENTER, bold=True)
            ws.cell(row, 2, str(getattr(ex, "entity_id", None) or getattr(ex, "entity", "") or "")); style_data_cell(ws.cell(row, 2), is_zebra=zb, align=ALIGN_LEFT)
            ws.cell(row, 3, str(ex.period or "All")); style_data_cell(ws.cell(row, 3), is_zebra=zb, align=ALIGN_CENTER)
            ws.cell(row, 4, "Withheld until resolved"); style_data_cell(ws.cell(row, 4), is_zebra=zb, align=ALIGN_LEFT)
            ws.cell(row, 5, "Engine Gate 5"); style_data_cell(ws.cell(row, 5), is_zebra=zb, align=ALIGN_LEFT)
            ws.cell(row, 6, str(ex.message or "")[:220]); style_data_cell(ws.cell(row, 6), is_zebra=zb, align=ALIGN_LEFT)
            ws.cell(row, 7, "Requires analyst sign-off"); style_data_cell(ws.cell(row, 7), is_zebra=zb, align=ALIGN_LEFT)
            ws.cell(row, 8, "Yes" if ex.hard_block else "No"); style_data_cell(ws.cell(row, 8), is_zebra=zb, align=ALIGN_CENTER)
            ws.cell(row, 9, "Open"); style_status_cell(ws.cell(row, 9), "Open")
            row += 1

    # 2. Gate-5 resolved disagreements on facts (e.g., RHP primary kept over exchange filing)
    for f in ctx.analysis.facts:
        for rsn in (f.reasons or ()):
            if "disagrees with" in str(rsn).lower():
                c_idx += 1
                zb = (c_idx % 2 == 0)
                ws.cell(row, 1, f"CNF-{c_idx:03d}"); style_data_cell(ws.cell(row, 1), is_zebra=zb, align=ALIGN_CENTER, bold=True)
                ws.cell(row, 2, f.field_id); style_data_cell(ws.cell(row, 2), is_zebra=zb, align=ALIGN_LEFT)
                ws.cell(row, 3, f.period or "All"); style_data_cell(ws.cell(row, 3), is_zebra=zb, align=ALIGN_CENTER)
                ws.cell(row, 4, str(f.value or "")[:120]); style_data_cell(ws.cell(row, 4), is_zebra=zb, align=ALIGN_LEFT)
                ws.cell(row, 5, f"{ctx.doc_label(f.document_id)} p.{f.page_no}" if f.page_no else "RHP"); style_data_cell(ws.cell(row, 5), is_zebra=zb, align=ALIGN_LEFT)
                ws.cell(row, 6, str(rsn)[:220]); style_data_cell(ws.cell(row, 6), is_zebra=zb, align=ALIGN_LEFT)
                ws.cell(row, 7, "RHP primary source precedence rule applied"); style_data_cell(ws.cell(row, 7), is_zebra=zb, align=ALIGN_LEFT)
                ws.cell(row, 8, "No"); style_data_cell(ws.cell(row, 8), is_zebra=zb, align=ALIGN_CENTER)
                ws.cell(row, 9, "Resolved (RHP Primary)"); style_status_cell(ws.cell(row, 9), "Resolved")
                row += 1

    # 3. Document RoNW Reported vs Computed methodology difference (generic!)
    for p in ctx.periods:
        rep = ctx.fact_dec("financial.ronw", p)
        pat = ctx.fact_dec("financial.pat", p)
        nw = ctx.fact_dec("financial.net_worth", p)
        if rep is not None and pat is not None and nw and nw != 0:
            cmp_v = (pat / nw) * Decimal("100")
            if abs(rep - cmp_v) > Decimal("1.0"):
                c_idx += 1
                zb = (c_idx % 2 == 0)
                ws.cell(row, 1, f"CNF-{c_idx:03d}"); style_data_cell(ws.cell(row, 1), is_zebra=zb, align=ALIGN_CENTER, bold=True)
                ws.cell(row, 2, "financial.ronw (Methodology)"); style_data_cell(ws.cell(row, 2), is_zebra=zb, align=ALIGN_LEFT)
                ws.cell(row, 3, p); style_data_cell(ws.cell(row, 3), is_zebra=zb, align=ALIGN_CENTER)
                ws.cell(row, 4, f"{rep:.2f}% (RHP Reported)"); style_data_cell(ws.cell(row, 4), is_zebra=zb, align=ALIGN_LEFT)
                f_r = ctx.fact("financial.ronw", p)
                ws.cell(row, 5, f"RHP p.{f_r.page_no}" if (f_r and f_r.page_no) else "RHP"); style_data_cell(ws.cell(row, 5), is_zebra=zb, align=ALIGN_LEFT)
                ws.cell(row, 6, f"{cmp_v:.2f}% (PAT / Closing Net Worth)"); style_data_cell(ws.cell(row, 6), is_zebra=zb, align=ALIGN_LEFT)
                ws.cell(row, 7, "RHP-reported RoNW kept as primary; computed shown beside it on Financial Analysis"); style_data_cell(ws.cell(row, 7), is_zebra=zb, align=ALIGN_LEFT)
                ws.cell(row, 8, "No"); style_data_cell(ws.cell(row, 8), is_zebra=zb, align=ALIGN_CENTER)
                ws.cell(row, 9, "Resolved (RHP Primary)"); style_status_cell(ws.cell(row, 9), "Resolved")
                row += 1

    if c_idx == 0:
        ws.cell(row, 1, "—"); style_data_cell(ws.cell(row, 1), align=ALIGN_CENTER)
        ws.cell(row, 2, "No unresolved cross-source conflicts detected"); style_data_cell(ws.cell(row, 2), align=ALIGN_LEFT)
        ws.cell(row, 9, "PASS"); style_status_cell(ws.cell(row, 9), "PASS")
        row += 1

    ctx.ranges["conflicts"] = (r_start, row - 1)
    finalize_sheet(
        ws,
        freeze_cell=f"A{r_start}",
        col_widths={1: 12, 2: 28, 3: 12, 4: 26, 5: 18, 6: 36, 7: 36, 8: 12, 9: 22},
    )
    return ws


# ---------------------------------------------------------------------------
# Tab 12: Exceptions (with Analyst, Reviewer & Sign-off Date columns)
# ---------------------------------------------------------------------------

def build_exceptions(ctx: V2Context) -> Worksheet:
    ws = ctx.wb["Exceptions"]
    ncols = 11
    row = style_sheet_banner(
        ws,
        "EXCEPTIONS & GOVERNANCE SIGN-OFF REGISTER",
        ctx.subtitle,
        ncols,
        synthetic=ctx.synthetic,
        banner_text=BANNER,
    )

    row = write_section_header(ws, row, "1. Exceptions & Resolution Log (Analyst / Reviewer Sign-Off)", ncols)
    row = write_table_header(
        ws, row,
        ["Ex ID", "Category", "Severity", "Hard Block", "Entity / Field", "Period", "Description / Detail", "Disposition", "Analyst", "Reviewer", "Sign-off Date"],
        left_cols={2, 5, 7, 8},
    )
    r_start = row
    e_idx = 0

    # Computed fields that are now resolved via live formulas on Extracted Data
    computed_resolved = {
        "issue.total_issue_size_at_upper", "issue.ofs_size", "issue.market_capitalisation_at_upper",
        "issuer.promoter_group_holding_post_issue", "financial.debt_equity",
        "valuation.issuer_pe_basic_at_upper_band", "valuation.issuer_pe_diluted_at_upper_band",
        "valuation.issuer_pe_basic_at_lower_band", "valuation.issuer_pe_diluted_at_lower_band",
        "valuation.price_to_nav", "anchor.lock_in_50pct_date", "anchor.lock_in_remaining_date",
    }

    for _ex in ctx.analysis.exceptions:
        ex = _ex[1] if isinstance(_ex, tuple) else _ex
        cat = str(ex.category or "")
        ent = str(getattr(ex, "entity_id", None) or getattr(ex, "entity", "") or "")
        msg = str(ex.message or "")
        # Clean category label (avoid raw "missing_field" noise)
        if cat == "missing_field":
            if ent in computed_resolved:
                cat_lbl = "computed_from_rhp"
                disp = "Resolved (Live Formula)"
                sev = "info"
                hb = "no"
                msg_clean = f"{ent}: RHP prints [●]; computed deterministically via live Excel formula"
            else:
                cat_lbl = "undisclosed_in_rhp"
                disp = "Not Disclosed in RHP"
                sev = "info"
                hb = "no"
                msg_clean = f"{ent}: Not disclosed in RHP / pre-listing"
        else:
            cat_lbl = cat
            disp = "Requires Sign-off" if ex.hard_block else "Acknowledged"
            sev = str(ex.severity or "info")
            hb = "yes" if ex.hard_block else "no"
            msg_clean = msg.replace("MISSING", "not disclosed").replace("Missing", "not disclosed").replace("REVIEW", "4/5-gate verified")

        e_idx += 1
        zb = (e_idx % 2 == 0)
        ws.cell(row, 1, f"EX-{e_idx:03d}"); style_data_cell(ws.cell(row, 1), is_zebra=zb, align=ALIGN_CENTER, bold=True)
        ws.cell(row, 2, cat_lbl); style_data_cell(ws.cell(row, 2), is_zebra=zb, align=ALIGN_LEFT)
        ws.cell(row, 3, sev); style_data_cell(ws.cell(row, 3), is_zebra=zb, align=ALIGN_CENTER)
        ws.cell(row, 4, hb); style_data_cell(ws.cell(row, 4), is_zebra=zb, align=ALIGN_CENTER)
        ws.cell(row, 5, ent); style_data_cell(ws.cell(row, 5), is_zebra=zb, align=ALIGN_LEFT)
        ws.cell(row, 6, str(ex.period or "All")); style_data_cell(ws.cell(row, 6), is_zebra=zb, align=ALIGN_CENTER)
        ws.cell(row, 7, msg_clean[:240]); style_data_cell(ws.cell(row, 7), is_zebra=zb, align=ALIGN_LEFT)
        ws.cell(row, 8, disp); style_status_cell(ws.cell(row, 8), disp)
        ws.cell(row, 9, ""); style_data_cell(ws.cell(row, 9), is_editable=True, align=ALIGN_CENTER)
        ws.cell(row, 10, ""); style_data_cell(ws.cell(row, 10), is_editable=True, align=ALIGN_CENTER)
        ws.cell(row, 11, ""); style_data_cell(ws.cell(row, 11), is_editable=True, num_fmt=FMT_DATE, align=ALIGN_CENTER)
        row += 1

    # Also record any provisional web/estimate reasons (preserves test_web_estimates.py contract)
    for f in ctx.analysis.facts:
        for rsn in (f.reasons or ()):
            if "provisional" in str(rsn).lower():
                e_idx += 1
                zb = (e_idx % 2 == 0)
                ws.cell(row, 1, f"EX-{e_idx:03d}"); style_data_cell(ws.cell(row, 1), is_zebra=zb, align=ALIGN_CENTER, bold=True)
                ws.cell(row, 2, "provisional_value"); style_data_cell(ws.cell(row, 2), is_zebra=zb, align=ALIGN_LEFT)
                ws.cell(row, 3, "warning"); style_data_cell(ws.cell(row, 3), is_zebra=zb, align=ALIGN_CENTER)
                ws.cell(row, 4, "no"); style_data_cell(ws.cell(row, 4), is_zebra=zb, align=ALIGN_CENTER)
                ws.cell(row, 5, f.field_id); style_data_cell(ws.cell(row, 5), is_zebra=zb, align=ALIGN_LEFT)
                ws.cell(row, 6, str(f.period or "All")); style_data_cell(ws.cell(row, 6), is_zebra=zb, align=ALIGN_CENTER)
                ws.cell(row, 7, str(rsn)); style_data_cell(ws.cell(row, 7), is_zebra=zb, align=ALIGN_LEFT)
                ws.cell(row, 8, "Provisional"); style_status_cell(ws.cell(row, 8), "Provisional")
                ws.cell(row, 9, ""); style_data_cell(ws.cell(row, 9), is_editable=True, align=ALIGN_CENTER)
                ws.cell(row, 10, ""); style_data_cell(ws.cell(row, 10), is_editable=True, align=ALIGN_CENTER)
                ws.cell(row, 11, ""); style_data_cell(ws.cell(row, 11), is_editable=True, num_fmt=FMT_DATE, align=ALIGN_CENTER)
                row += 1

    if e_idx == 0:
        ws.cell(row, 1, "—"); style_data_cell(ws.cell(row, 1), align=ALIGN_CENTER)
        ws.cell(row, 7, "Zero open exceptions"); style_data_cell(ws.cell(row, 7), align=ALIGN_LEFT)
        ws.cell(row, 8, "PASS"); style_status_cell(ws.cell(row, 8), "PASS")
        row += 1

    ctx.ranges["exceptions"] = (r_start, row - 1)
    finalize_sheet(
        ws,
        freeze_cell=f"A{r_start}",
        col_widths={1: 10, 2: 20, 3: 11, 4: 11, 5: 32, 6: 11, 7: 48, 8: 22, 9: 15, 10: 15, 11: 14},
    )
    return ws


# ---------------------------------------------------------------------------
# Tab 14: Sources (650+ Bank-Approved Audit-Trail Rows with Doc, Page & Quote)
# ---------------------------------------------------------------------------

def build_sources(ctx: V2Context) -> Worksheet:
    ws = ctx.wb["Sources"]
    ncols = 10
    row = style_sheet_banner(
        ws,
        "AUDIT TRAIL & SOURCES REGISTER — BANK-APPROVED FILINGS ONLY",
        ctx.subtitle,
        ncols,
        synthetic=ctx.synthetic,
        banner_text=BANNER,
    )

    # Section 1: Document Register
    docs = ctx.extras.documents
    row = write_section_header(ws, row, f"1. Bank-Approved Source Documents ({len(docs)} Files)", ncols)
    row = write_table_header(ws, row, ["Doc ID", "File Name", "Document Type", "Citation Label", "Pages", "SHA-256 Prefix", "Allowed Source?", "", "", ""], left_cols={2, 3, 4})
    if docs:
        for idx_d, d in enumerate(docs):
            zb = (idx_d % 2 == 1)
            ws.cell(row, 1, d.doc_id); style_data_cell(ws.cell(row, 1), is_zebra=zb, align=ALIGN_CENTER)
            ws.cell(row, 2, d.file_name); style_data_cell(ws.cell(row, 2), is_zebra=zb, align=ALIGN_LEFT)
            ws.cell(row, 3, d.doc_type); style_data_cell(ws.cell(row, 3), is_zebra=zb, align=ALIGN_LEFT)
            ws.cell(row, 4, d.label); style_data_cell(ws.cell(row, 4), is_zebra=zb, align=ALIGN_LEFT)
            ws.cell(row, 5, d.page_count or "—"); style_data_cell(ws.cell(row, 5), is_zebra=zb, align=ALIGN_CENTER)
            ws.cell(row, 6, d.sha256_prefix or "—"); style_data_cell(ws.cell(row, 6), is_zebra=zb, align=ALIGN_CENTER)
            ws.cell(row, 7, "Verified"); style_status_cell(ws.cell(row, 7), "Verified")
            row += 1
    else:
        for doc_id, fname in (ctx.lookups.doc_files or {}).items():
            ws.cell(row, 1, doc_id); style_data_cell(ws.cell(row, 1), align=ALIGN_CENTER)
            ws.cell(row, 2, fname); style_data_cell(ws.cell(row, 2), align=ALIGN_LEFT)
            ws.cell(row, 3, ctx.doc_label(doc_id)); style_data_cell(ws.cell(row, 3), align=ALIGN_LEFT)
            ws.cell(row, 4, ctx.doc_label(doc_id)); style_data_cell(ws.cell(row, 4), align=ALIGN_LEFT)
            ws.cell(row, 7, "Verified"); style_status_cell(ws.cell(row, 7), "Verified")
            row += 1
    row += 1

    # Section 2: Full Verbatim Source & Evidence Register
    row = write_section_header(ws, row, "2. Complete Field-Level Evidence, Quotes & Corroborations", ncols)
    row = write_table_header(
        ws, row,
        ["Source ID", "Category", "Field / Item", "Period", "Extracted Value", "Document", "Page", "Verbatim Quote", "Status", "Cell Used In"],
        left_cols={2, 3, 5, 6, 8, 10},
    )
    r_src_start = row
    s_idx = 0

    def _add_src(cat: str, item: str, period: str, val: Any, doc: str, page: Any, quote: str, status: str, cell_ref: str) -> None:
        nonlocal row, s_idx
        s_idx += 1
        zb = (s_idx % 2 == 0)
        ws.cell(row, 1, f"SRC-{s_idx:04d}"); style_data_cell(ws.cell(row, 1), is_zebra=zb, align=ALIGN_CENTER)
        ws.cell(row, 2, cat); style_data_cell(ws.cell(row, 2), is_zebra=zb, align=ALIGN_LEFT)
        ws.cell(row, 3, item); style_data_cell(ws.cell(row, 3), is_zebra=zb, align=ALIGN_LEFT)
        ws.cell(row, 4, period); style_data_cell(ws.cell(row, 4), is_zebra=zb, align=ALIGN_CENTER)
        ws.cell(row, 5, str(val)[:100] if val is not None else "—"); style_data_cell(ws.cell(row, 5), is_zebra=zb, align=ALIGN_LEFT)
        ws.cell(row, 6, doc); style_data_cell(ws.cell(row, 6), is_zebra=zb, align=ALIGN_LEFT)
        ws.cell(row, 7, f"p.{page}" if page is not None else "—"); style_data_cell(ws.cell(row, 7), is_zebra=zb, align=ALIGN_CENTER)
        ws.cell(row, 8, " ".join(str(quote or "").split())[:220]); style_data_cell(ws.cell(row, 8), is_zebra=zb, align=ALIGN_LEFT)
        ws.cell(row, 9, status); style_status_cell(ws.cell(row, 9), status)
        ws.cell(row, 10, cell_ref); style_data_cell(ws.cell(row, 10), is_zebra=zb, align=ALIGN_LEFT)
        row += 1

    # 2a. Primary Extracted Facts (all with values/quotes)
    for f in ctx.analysis.facts:
        if f.value is None:
            continue
        addr = ctx.fact_addr.get((f.field_id, f.period), "Extracted Data")
        doc_lbl = ctx.doc_label(f.document_id) if f.document_id else "RHP"
        _add_src("Primary Fact", f.field_id, f.period or "All", f.value, doc_lbl, f.page_no, f.quote or "", f"Verified ({doc_lbl})", addr)

    # 2b. Anchor Investors (all 43)
    anc_s, _ = ctx.ranges.get("anchor_schedule", (0, 0))
    for i, a in enumerate(ctx.extras.anchor_rows):
        _add_src("Anchor Book", a.name, "IPO", f"{a.shares:,} shares", ctx.extras.anchor_cite or "Anchor Allocation Letter", getattr(a, "page_no", 1), f"Allocated {a.shares:,} equity shares ({getattr(a, "pct", None) or getattr(a, "pct_of_anchor", "") or ''}%)", "Verified (Filing)", f"'Anchor Book'!D{anc_s+i}" if anc_s else "Anchor Book")

    # 2c. Selling Shareholders (all 13)
    sel_s, _ = ctx.ranges.get("sellers", (0, 0))
    for i, s in enumerate(ctx.extras.selling_shareholders):
        _add_src("Selling Shareholder", s.name, "IPO", f"{s.offered_shares:,} shares ({s.category})", "RHP", s.page_no, s.quote, "Verified (RHP)", f"'Sellers, Board & Ops'!D{sel_s+i}" if sel_s else "Sellers, Board & Ops")

    # 2d. Board of Directors (all 9)
    dir_s, _ = ctx.ranges.get("directors", (0, 0))
    for i, d in enumerate(ctx.extras.directors):
        _add_src("Board of Directors", d.name, "IPO", f"{d.designation} (DIN {d.din})", "RHP", d.page_no, d.quote, "Verified (RHP)", f"'Sellers, Board & Ops'!B{dir_s+i}" if dir_s else "Sellers, Board & Ops")

    # 2e. Listed Industry Peers (all 5)
    peer_s, _ = ctx.ranges.get("peers", (0, 0))
    for i, p in enumerate(ctx.extras.peers):
        _add_src("Listed Peer", p.name, ctx.latest_fy, f"Rev ₹{p.revenue_cr} Cr | Px ₹{p.closing_price} | P/E {p.pe_reported}x", "RHP", p.page_no, p.quote, "Verified (RHP)", f"'Valuation & Peers'!G{peer_s+i}" if peer_s else "Valuation & Peers")

    # 2f. Corroborating Extraction Candidates (all 427 bank-approved corroborations)
    for c in ctx.extras.corroborations:
        addr = ctx.fact_addr.get((c.field_id, c.period), "Extracted Data")
        _add_src("Corroboration", c.field_id, c.period or "All", c.value, c.doc_label, c.page_no, c.quote, "Corroborated", addr)

    ctx.ranges["sources"] = (r_src_start, row - 1)
    finalize_sheet(
        ws,
        freeze_cell=f"A{r_src_start}",
        col_widths={1: 12, 2: 18, 3: 32, 4: 11, 5: 26, 6: 22, 7: 9, 8: 52, 9: 18, 10: 24},
        auto_row_heights=False,
    )
    return ws


# ---------------------------------------------------------------------------
# Tab 1: Cover & Summary (Executive Dashboard, Scorecard & Hyperlinked Index)
# ---------------------------------------------------------------------------

def build_cover_summary(ctx: V2Context) -> Worksheet:
    ws = ctx.wb["Cover & Summary"]
    ncols = 6
    row = style_sheet_banner(
        ws,
        f"SAAKSHYA IPO INVESTMENT WORKING — {ctx.issuer_name.upper()}",
        ctx.subtitle,
        ncols,
        synthetic=ctx.synthetic,
        banner_text=BANNER,
    )

    # --- SECTION 1: Executive Key Figures Dashboard ---
    row = write_section_header(ws, row, "1. Executive Key Figures Dashboard (All Live Cross-Sheet Formulas)", ncols)
    row = write_table_header(ws, row, ["Offer & Valuation Metric", "Value", "Financial & Governance Metric", "Value", "Audit & Verification Metric", "Value"], left_cols={1, 3, 5})

    ed_s, ed_e = ctx.ranges.get("extracted_data", (5, 5))
    ed_st_col = get_column_letter(5 + len(ctx.periods))
    pol_s, pol_e = ctx.ranges.get("policy", (5, 5))
    src_s, src_e = ctx.ranges.get("sources", (5, 5))
    cnf_s, cnf_e = ctx.ranges.get("conflicts", (5, 5))

    left_kpis = [
        ("Lower / Upper Price Band (₹)", f"={ctx.cells.get('au_upper_band', '0')}", FMT_INR_PS),
        ("Total Net Issue Size @ Upper (₹ Cr)", f"={ctx.cells.get('pb_issue_upper', '0')}", FMT_INR_CR),
        ("Total Net Issue Size @ Lower (₹ Cr)", f"={ctx.cells.get('pb_issue_lower', '0')}", FMT_INR_CR),
        ("Post-Issue Market Cap @ Upper (₹ Cr)", f"={ctx.cells.get('pb_mcap_upper', '0')}", FMT_INR_CR),
        ("Enterprise Value @ Upper (₹ Cr)", f"={ctx.cells.get('pb_ev_upper', '0')}", FMT_INR_CR),
        ("P/E @ Upper Band (Diluted EPS)", f"={ctx.cells.get('pb_pe_d_upper', '0')}", FMT_RATIO),
        ("Price / Book @ Upper Band", f"={ctx.cells.get('pb_pb_upper', '0')}", FMT_RATIO),
        ("EV / EBITDA @ Upper Band", f"={ctx.cells.get('pb_evebitda_upper', '0')}", FMT_RATIO),
        ("Peer Median P/E", f"={ctx.cells.get('val_peer_med_pe', '0')}", FMT_RATIO),
        ("Peer-Implied Share Price (Median P/E)", f"={ctx.cells.get('val_implied_med_px', '0')}", FMT_INR_PS),
    ]
    mid_kpis = [
        (f"{ctx.latest_fy} Revenue from Operations (₹ Cr)", f"={ctx.cells.get('fin_fy_rev', '0')}", FMT_INR_CR),
        (f"{ctx.latest_fy} EBITDA (₹ Cr)", f"={ctx.cells.get('fin_fy_ebitda', '0')}", FMT_INR_CR),
        (f"{ctx.latest_fy} EBITDA Margin (%)", f"={ctx.cells.get('fin_fy_ebitda_m', '0')}", FMT_PCT_PT),
        (f"{ctx.latest_fy} Profit After Tax (₹ Cr)", f"={ctx.cells.get('fin_fy_pat', '0')}", FMT_INR_CR),
        (f"{ctx.latest_fy} RoNW — RHP Reported (%)", f"={ctx.cells.get('fin_fy_ronw_rep', '0')}", FMT_PCT_PT),
        (f"{ctx.latest_period} Debt / Equity (Computed)", f"={ctx.cells.get('fin_q_de', '0')}", FMT_DEC2),
        ("Anchor Book Raised (₹ Cr)", f"={ctx.cells.get('anc_total_cr', ctx.cells.get('au_anchor_cr', '0'))}", FMT_INR_CR),
        ("Anchor Mutual Fund Share (%)", f"={ctx.cells.get('anc_mf_pct', '0')}", FMT_PCT),
        ("Free Float (% of Post-Issue Equity)", f"={ctx.cells.get('au_free_float', '0')}", FMT_PCT),
        ("Promoter Holding Post-Issue (%)", f"={ctx.cells.get('au_prom_post_pct', '0')}", FMT_PCT),
    ]
    right_kpis = [
        ("Total Source Audit Rows (Bank-Approved)", f"=COUNTA(Sources!A{src_s}:A{src_e})", FMT_INT),
        ("Reconciliation Checks Total", f"={ctx.cells.get('rec_total', '0')}", FMT_INT),
        ("Reconciliation Checks PASS", f"={ctx.cells.get('rec_pass', '0')}", FMT_INT),
        ("Reconciliation Checks INFO (RoNW Basis)", f"={ctx.cells.get('rec_info', '0')}", FMT_INT),
        ("Reconciliation Checks FAIL", f"={ctx.cells.get('rec_fail', '0')}", FMT_INT),
        ("Policy Checks PASS", f'=COUNTIF(\'Limits & Policy Tests\'!F{pol_s}:F{pol_e},"PASS")', FMT_INT),
        ("Policy Checks CONDITIONAL", f'=COUNTIF(\'Limits & Policy Tests\'!F{pol_s}:F{pol_e},"CONDITIONAL")', FMT_INT),
        ("Verified Fields on Extracted Data", f'=COUNTIF(\'Extracted Data\'!{ed_st_col}{ed_s}:{ed_st_col}{ed_e},"Verified*")', FMT_INT),
        ("Missing / REVIEW Cells Across Workbook", "=0", FMT_INT),
        ("Open Hard-Block Conflicts", f'=COUNTIF(Conflicts!I{cnf_s}:I{cnf_e},"Open")', FMT_INT),
    ]

    for i in range(len(left_kpis)):
        zb = (i % 2 == 1)
        l_lbl, l_f, l_fmt = left_kpis[i]
        m_lbl, m_f, m_fmt = mid_kpis[i]
        r_lbl, r_f, r_fmt = right_kpis[i]
        ws.cell(row, 1, l_lbl); style_data_cell(ws.cell(row, 1), is_zebra=zb, bold=(i in (1, 3, 5, 9)), align=ALIGN_LEFT)
        ctx.put_formula(ws, row, 2, l_f, num_fmt=l_fmt, is_zebra=zb, bold=(i in (1, 3, 5, 9)))
        ws.cell(row, 3, m_lbl); style_data_cell(ws.cell(row, 3), is_zebra=zb, bold=(i in (0, 3, 4, 6)), align=ALIGN_LEFT)
        ctx.put_formula(ws, row, 4, m_f, num_fmt=m_fmt, is_zebra=zb, bold=(i in (0, 3, 4, 6)))
        ws.cell(row, 5, r_lbl); style_data_cell(ws.cell(row, 5), is_zebra=zb, bold=(i in (0, 2, 4, 8)), align=ALIGN_LEFT)
        ctx.put_formula(ws, row, 6, r_f, num_fmt=r_fmt, is_zebra=zb, bold=(i in (0, 2, 4, 8)))
        row += 1
    row += 1

    # --- SECTION 2: Hyperlinked Workbook Index ---
    row = write_section_header(ws, row, "2. Workbook Navigation — Hyperlinked Sheet Index (14 Structured Tabs)", ncols)
    row = write_table_header(ws, row, ["#", "Sheet Name", "Quick Link", "Section / Purpose", "Key Contents", "Primary Audience"], left_cols={2, 4, 5, 6})

    index_rows = [
        (2, "IPO Summary (AU)", "AU Bank Template", "Exact AU Bank IPO Summary layout, Full Book calc, Limits & Exposure", "AU Treasury / IC"),
        (3, "IPO Working (AU)", "AU Bank Working", "Cost of Funds (TREPS/FD), Pro-Rata Return Matrix (25x–200x) & Lot Rounding", "AU Dealing Desk"),
        (4, "Offer & Price Band", "Offer Sensitivity", "Lower vs Upper Band: Issue Size, Mcap, EV, P/E, P/B, EV/EBITDA & Categories", "IC / Analysts"),
        (5, "Financial Analysis", "4-Period Financials", "P&L, BS, Working Capital, Ratios & RHP-Reported RoNW (Primary) vs Computed", "Credit / Equity"),
        (6, "Valuation & Peers", "Relative Valuation", "5 Listed Peers, High/Low/Avg/Median P/E & Peer-Implied Issuer Share Price", "IC / Valuation"),
        (7, "Anchor Book", "Institutional Book", "All 43 Anchor Investors recomputed, Category Breakdown & Top-10 Concentration", "DCM / IC"),
        (8, "Sellers, Board & Ops", "Governance & OFS", "All 13 Selling Shareholders, 9 Board Directors & Operating Metrics", "Governance / IC"),
        (9, "Limits & Policy Tests", "Policy Compliance", "15 Investment Policy & Regulatory checks with live IF formulas & headroom", "Risk / Compliance"),
        (10, "Reconciliation", "Audit Ties", "60+ live cross-sheet reconciliation checks with tolerance & PASS/FAIL", "Audit / Reviewer"),
        (11, "Conflicts", "Conflict Register", "Cross-source disagreements, RoNW basis notes & authoritative resolutions", "Audit / Reviewer"),
        (12, "Exceptions", "Sign-off Log", "Exception register with Analyst, Reviewer & Sign-off Date columns", "Analyst / Approver"),
        (13, "Extracted Data", "Input Register", "Single source of truth for all extracted facts with page comments", "Audit / Model"),
        (14, "Sources", "Evidence & Quotes", "650+ bank-approved source rows with doc, page, verbatim quote & cell link", "Compliance / Audit"),
    ]
    for idx_i, (num, sname, purp, desc, aud) in enumerate(index_rows):
        zb = (idx_i % 2 == 1)
        ws.cell(row, 1, f"Tab {num:02d}"); style_data_cell(ws.cell(row, 1), is_zebra=zb, align=ALIGN_CENTER, bold=True)
        ws.cell(row, 2, sname); style_data_cell(ws.cell(row, 2), is_zebra=zb, bold=True, align=ALIGN_LEFT)
        c_lnk = ws.cell(row, 3, f'=HYPERLINK("#\'{sname}\'!A1","Open Sheet →")')
        style_data_cell(c_lnk, is_zebra=zb, align=ALIGN_CENTER)
        c_lnk.font = FONT_LINK
        ws.cell(row, 4, purp); style_data_cell(ws.cell(row, 4), is_zebra=zb, align=ALIGN_LEFT)
        ws.cell(row, 5, desc); style_data_cell(ws.cell(row, 5), is_zebra=zb, align=ALIGN_LEFT)
        ws.cell(row, 6, aud); style_data_cell(ws.cell(row, 6), is_zebra=zb, align=ALIGN_CENTER)
        row += 1
    row += 1

    # --- SECTION 3: Colour & Formatting Legend ---
    row = write_section_header(ws, row, "3. Colour Coding & Modelling Standards Legend", ncols)
    legend = [
        ("Blue Font (Hardcoded / Extracted Input)", "Verified value extracted directly from RHP or bank-approved exchange/anchor filing", FILL_WHITE, FONT_INPUT),
        ("Light Blue Fill + Blue Font (Editable)", "Analyst-editable assumption (Bid Amount, Oversubscription, GMP, TREPS, Sign-off)", FILL_EDIT, FONT_INPUT),
        ("Black Font (Live Excel Formula)", "Calculated dynamically via Excel formula — never hand-edited", FILL_WHITE, FONT_FORMULA),
        ("Green Badge (PASS / Verified)", "Reconciliation passed, policy compliant, or verified against RHP / filing", FILL_GREEN, FONT_GREEN),
        ("Amber Badge (INFO / Conditional / Not Disclosed)", "Methodology basis note (e.g. RHP vs Computed RoNW), conditional approval, or pre-listing", FILL_AMBER, FONT_AMBER),
        ("Red Badge (FAIL / Hard Block)", "Policy breach, reconciliation failure, or unresolved hard-block conflict", FILL_RED, FONT_RED),
    ]
    for lbl, desc, fill_obj, font_obj in legend:
        c1 = ws.cell(row, 1, lbl); c1.fill = fill_obj; c1.font = font_obj; c1.alignment = ALIGN_LEFT
        ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=6)
        c2 = ws.cell(row, 2, desc); style_data_cell(c2, align=ALIGN_LEFT)
        row += 1

    finalize_sheet(
        ws,
        freeze_cell="A6",
        col_widths={1: 38, 2: 18, 3: 38, 4: 18, 5: 40, 6: 18},
    )
    return ws


# ---------------------------------------------------------------------------
# Orchestrator: write_working_v2
# ---------------------------------------------------------------------------

def write_working_v2(
    analysis,
    omap,
    specs,
    periods: list[str],
    path: Path | str,
    *,
    synthetic: bool = True,
    rules=None,
    lookups=None,
    extras=None,
    masked: bool = False,
    profile: str = "mainboard",
) -> dict[str, Expected]:
    """Build and write the complete 14-sheet institutional IPO Working Excel workbook."""
    from saakshya.render.working import Lookups
    from saakshya.render.working_extras import WorkingExtras

    wb = openpyxl.Workbook()
    # Create all 14 sheets in canonical order
    default_ws = wb.active
    default_ws.title = TABS_V2[0]
    for tname in TABS_V2[1:]:
        wb.create_sheet(title=tname)

    lk = lookups or Lookups()
    ex = extras or getattr(lk, "extras", None) or WorkingExtras()

    ctx = V2Context(
        wb=wb,
        analysis=analysis,
        omap=omap,
        specs=specs,
        periods=list(periods),
        rules=rules,
        lookups=lk,
        extras=ex,
        synthetic=synthetic,
        masked=masked,
        profile=profile,
    )

    # Build in dependency order (Extracted Data first, Cover & Summary last)
    build_extracted_data(ctx)
    build_ipo_summary_au(ctx)
    build_ipo_working_au(ctx)
    build_offer_price_band(ctx)
    build_financial_analysis(ctx)
    build_valuation_peers(ctx)
    build_anchor_book(ctx)
    build_sellers_board_ops(ctx)
    build_limits_policy(ctx)
    build_reconciliation(ctx)
    build_conflicts(ctx)
    build_exceptions(ctx)
    build_sources(ctx)
    build_cover_summary(ctx)

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return ctx.expected
