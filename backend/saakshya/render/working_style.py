"""Institutional styling, formatting, and layout helpers for Saakshya IPO Working Excel v2."""

from __future__ import annotations

import math
from typing import Any

import openpyxl
from openpyxl.comments import Comment
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

# Palette (corporate banking Navy / Slate / Clean Neutral)
NAVY = "1F3864"
SLATE_HDR = "2F5597"
SECTION_BG = "D9E2F3"
SUBHDR_BG = "EDF2F8"
ZEBRA_BG = "F7F9FC"
WHITE = "FFFFFF"
TOTAL_BG = "E8EEF5"
BORDER_HEX = "D0D7E2"
DARK_BORDER_HEX = "1F3864"

# Semantic colours
BLUE_INPUT = "0000FF"      # Hardcoded / extracted inputs
EDIT_INPUT_BG = "DDEBF7"   # Analyst-editable assumptions (bid, oversubscription, GMP, TREPS)
BLACK_FORMULA = "111827"   # Formulas & calculated values
MUTED_TEXT = "5A6577"      # Secondary labels / footnotes / N/A
LINK_BLUE = "1D4ED8"       # Hyperlinks

GREEN_TXT = "166534"
GREEN_BG = "DCFCE7"
AMBER_TXT = "92400E"
AMBER_BG = "FEF3C7"
RED_TXT = "991B1B"
RED_BG = "FEE2E2"
BANNER_BG = "FFF3CD"
BANNER_TXT = "7C5200"

FONT_NAME = "Calibri"

# Reusable Fills
FILL_NAVY = PatternFill("solid", fgColor=NAVY)
FILL_SLATE = PatternFill("solid", fgColor=SLATE_HDR)
FILL_SECTION = PatternFill("solid", fgColor=SECTION_BG)
FILL_SUBHDR = PatternFill("solid", fgColor=SUBHDR_BG)
FILL_ZEBRA = PatternFill("solid", fgColor=ZEBRA_BG)
FILL_WHITE = PatternFill("solid", fgColor=WHITE)
FILL_TOTAL = PatternFill("solid", fgColor=TOTAL_BG)
FILL_EDIT = PatternFill("solid", fgColor=EDIT_INPUT_BG)
FILL_GREEN = PatternFill("solid", fgColor=GREEN_BG)
FILL_AMBER = PatternFill("solid", fgColor=AMBER_BG)
FILL_RED = PatternFill("solid", fgColor=RED_BG)
FILL_BANNER = PatternFill("solid", fgColor=BANNER_BG)

# Reusable Fonts
FONT_TITLE = Font(name=FONT_NAME, size=13, bold=True, color=WHITE)
FONT_SUBTITLE = Font(name=FONT_NAME, size=9, italic=True, color="D9E2F3")
FONT_HDR = Font(name=FONT_NAME, size=10, bold=True, color=WHITE)
FONT_SECTION = Font(name=FONT_NAME, size=10, bold=True, color=NAVY)
FONT_SUBHDR = Font(name=FONT_NAME, size=9, bold=True, color=NAVY)
FONT_LABEL = Font(name=FONT_NAME, size=10, bold=False, color=BLACK_FORMULA)
FONT_LABEL_BOLD = Font(name=FONT_NAME, size=10, bold=True, color=NAVY)
FONT_INPUT = Font(name=FONT_NAME, size=10, bold=False, color=BLUE_INPUT)
FONT_INPUT_BOLD = Font(name=FONT_NAME, size=10, bold=True, color=BLUE_INPUT)
FONT_FORMULA = Font(name=FONT_NAME, size=10, bold=False, color=BLACK_FORMULA)
FONT_FORMULA_BOLD = Font(name=FONT_NAME, size=10, bold=True, color=BLACK_FORMULA)
FONT_MUTED = Font(name=FONT_NAME, size=9, italic=True, color=MUTED_TEXT)
FONT_LINK = Font(name=FONT_NAME, size=10, bold=True, underline="single", color=LINK_BLUE)
FONT_GREEN = Font(name=FONT_NAME, size=10, bold=True, color=GREEN_TXT)
FONT_AMBER = Font(name=FONT_NAME, size=10, bold=True, color=AMBER_TXT)
FONT_RED = Font(name=FONT_NAME, size=10, bold=True, color=RED_TXT)
FONT_BANNER = Font(name=FONT_NAME, size=9, bold=True, italic=True, color=BANNER_TXT)

# Borders
_THIN = Side(style="thin", color=BORDER_HEX)
_MED_NAVY = Side(style="medium", color=DARK_BORDER_HEX)
_DOUBLE_NAVY = Side(style="double", color=DARK_BORDER_HEX)

BORDER_CELL = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
BORDER_HDR = Border(left=_THIN, right=_THIN, top=_MED_NAVY, bottom=_MED_NAVY)
BORDER_TOTAL = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_DOUBLE_NAVY)
BORDER_SECTION = Border(bottom=_MED_NAVY)

# Alignments
ALIGN_LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)
ALIGN_RIGHT = Alignment(horizontal="right", vertical="center", wrap_text=False)
ALIGN_CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
ALIGN_HDR = Alignment(horizontal="center", vertical="center", wrap_text=True)
ALIGN_HDR_LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)

# Number formats
FMT_INR_CR = '₹#,##0.00;(₹#,##0.00);"-"'
FMT_INR_PS = '₹#,##0.00;(₹#,##0.00);"-"'
FMT_NUM = '#,##0.00;(#,##0.00);"-"'
FMT_INT = '#,##0;(#,##0);"-"'
FMT_PCT = "0.00%"
FMT_PCT_PT = '0.00"%"'
FMT_RATIO = '0.00"x"'
FMT_DEC2 = "0.00"
FMT_DATE = "dd-mmm-yyyy"


def style_sheet_banner(
    ws: Worksheet,
    title: str,
    subtitle: str,
    ncols: int,
    *,
    synthetic: bool = False,
    banner_text: str = "SYNTHETIC – FOR PROTOTYPE – contains fictional bank data",
) -> int:
    """Write top synthetic banner (if applicable) + navy title bar. Returns next free row."""
    row = 1
    if synthetic:
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=max(ncols, 2))
        c = ws.cell(row, 1, banner_text)
        c.font = FONT_BANNER
        c.fill = FILL_BANNER
        c.alignment = ALIGN_LEFT
        ws.row_dimensions[row].height = 18
        row += 1

    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=max(ncols, 2))
    c = ws.cell(row, 1, title)
    c.font = FONT_TITLE
    c.fill = FILL_NAVY
    c.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[row].height = 28
    row += 1

    if subtitle:
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=max(ncols, 2))
        sc = ws.cell(row, 1, subtitle)
        sc.font = FONT_SUBTITLE
        sc.fill = FILL_SLATE
        sc.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.row_dimensions[row].height = 19
        row += 1

    return row + 1  # one blank spacer row


def write_section_header(ws: Worksheet, row: int, text: str, ncols: int, start_col: int = 1) -> int:
    """Write a full-width slate section header bar. Returns row + 1."""
    if ncols > 1:
        ws.merge_cells(
            start_row=row, start_column=start_col, end_row=row, end_column=start_col + ncols - 1
        )
    for c_idx in range(start_col, start_col + ncols):
        cell = ws.cell(row, c_idx)
        cell.fill = FILL_SECTION
        cell.border = BORDER_SECTION
    c = ws.cell(row, start_col, text)
    c.font = FONT_SECTION
    c.alignment = ALIGN_LEFT
    ws.row_dimensions[row].height = 22
    return row + 1


def write_table_header(
    ws: Worksheet,
    row: int,
    headers: list[str],
    *,
    start_col: int = 1,
    left_cols: set[int] | None = None,
) -> int:
    """Write a navy table header row. Returns row + 1."""
    left_cols = left_cols or {1}
    for idx, h in enumerate(headers):
        col = start_col + idx
        c = ws.cell(row, col, h)
        c.font = FONT_HDR
        c.fill = FILL_NAVY
        c.border = BORDER_HDR
        c.alignment = ALIGN_HDR_LEFT if (idx + 1) in left_cols else ALIGN_HDR
    ws.row_dimensions[row].height = 26
    return row + 1


def style_data_cell(
    cell,
    *,
    is_formula: bool = False,
    is_input: bool = False,
    is_editable: bool = False,
    is_total: bool = False,
    is_zebra: bool = False,
    bold: bool = False,
    num_fmt: str | None = None,
    align: Alignment | None = None,
    comment_text: str | None = None,
) -> None:
    """Apply consistent corporate styling to a single cell."""
    if is_total:
        cell.fill = FILL_TOTAL
        cell.border = BORDER_TOTAL
        cell.font = FONT_FORMULA_BOLD if is_formula else FONT_LABEL_BOLD
    else:
        cell.border = BORDER_CELL
        if is_editable:
            cell.fill = FILL_EDIT
            cell.font = FONT_INPUT_BOLD if bold else FONT_INPUT
        else:
            cell.fill = FILL_ZEBRA if is_zebra else FILL_WHITE
            if is_input:
                cell.font = FONT_INPUT_BOLD if bold else FONT_INPUT
            elif is_formula:
                cell.font = FONT_FORMULA_BOLD if bold else FONT_FORMULA
            else:
                cell.font = FONT_LABEL_BOLD if bold else FONT_LABEL

    if num_fmt:
        cell.number_format = num_fmt
    if align:
        cell.alignment = align
    if comment_text:
        cell.comment = Comment(comment_text[:600], "Saakshya")


def style_status_cell(cell, status_text: str | None = None) -> None:
    """Apply green/amber/red semantic badge styling to a status cell."""
    val = str(status_text if status_text is not None else (cell.value or "")).strip().upper()
    cell.alignment = ALIGN_CENTER
    cell.border = BORDER_CELL
    if any(k in val for k in ("FAIL", "BLOCK", "BREACH", "ERROR", "RED")):
        cell.fill = FILL_RED
        cell.font = FONT_RED
    elif any(k in val for k in ("PASS", "VERIFIED", "OK", "ALIGNED", "RESOLVED", "TRUE")):
        cell.fill = FILL_GREEN
        cell.font = FONT_GREEN
    elif any(k in val for k in ("INFO", "CONDITIONAL", "NOT DISCLOSED", "PRE-LISTING", "FLAG", "PROVISIONAL", "STALE", "PENDING", "OPEN", "ATTENTION")):
        cell.fill = FILL_AMBER
        cell.font = FONT_AMBER
    else:
        cell.fill = FILL_WHITE
        cell.font = FONT_LABEL


def add_status_conditional_formatting(ws: Worksheet, cell_range: str) -> None:
    """Add Excel conditional formatting for live PASS / FAIL / CONDITIONAL / INFO formula cells."""
    ws.conditional_formatting.add(
        cell_range,
        CellIsRule(operator="equal", formula=['"PASS"'], fill=FILL_GREEN, font=FONT_GREEN),
    )
    ws.conditional_formatting.add(
        cell_range,
        CellIsRule(operator="equal", formula=['"FAIL"'], fill=FILL_RED, font=FONT_RED),
    )
    ws.conditional_formatting.add(
        cell_range,
        CellIsRule(operator="equal", formula=['"CONDITIONAL"'], fill=FILL_AMBER, font=FONT_AMBER),
    )
    ws.conditional_formatting.add(
        cell_range,
        CellIsRule(operator="equal", formula=['"INFO"'], fill=FILL_AMBER, font=FONT_AMBER),
    )


def finalize_sheet(
    ws: Worksheet,
    *,
    freeze_cell: str = "A5",
    col_widths: dict[int, float] | None = None,
    landscape: bool = True,
    max_col_width: float = 48.0,
    min_col_width: float = 10.0,
    auto_row_heights: bool = True,
) -> None:
    """Apply gridlines-off, freeze panes, print fit-to-width, and clean column widths / row heights."""
    ws.views.sheetView[0].showGridLines = False
    ws.freeze_panes = freeze_cell

    # Print setup: fit all columns to 1 page wide
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE if landscape else ws.ORIENTATION_PORTRAIT
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    # Auto-size columns where not explicitly specified
    explicit = col_widths or {}
    merged_starts: set[tuple[int, int]] = set()
    for mr in ws.merged_cells.ranges:
        if mr.max_col > mr.min_col:
            for r in range(mr.min_row, mr.max_row + 1):
                for c in range(mr.min_col, mr.max_col + 1):
                    merged_starts.add((r, c))

    computed_widths: dict[int, float] = {}
    for col_idx in range(1, ws.max_column + 1):
        if col_idx in explicit:
            computed_widths[col_idx] = explicit[col_idx]
            continue
        best = min_col_width
        for row_idx in range(1, min(ws.max_row + 1, 700)):
            if (row_idx, col_idx) in merged_starts:
                continue
            v = ws.cell(row_idx, col_idx).value
            if v is None:
                continue
            s = str(v)
            if s.startswith("="):
                best = max(best, 14.0)
            else:
                first_line = s.split("\n")[0]
                best = max(best, min(len(first_line) + 3.5, max_col_width))
        computed_widths[col_idx] = best

    for col_idx, width in computed_widths.items():
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    if auto_row_heights:
        for row_idx in range(1, ws.max_row + 1):
            if ws.row_dimensions[row_idx].height is not None:
                continue
            max_lines = 1
            for col_idx in range(1, ws.max_column + 1):
                if (row_idx, col_idx) in merged_starts:
                    continue
                v = ws.cell(row_idx, col_idx).value
                if v is None:
                    continue
                s = str(v)
                if s.startswith("="):
                    continue
                w = max(computed_widths.get(col_idx, 14.0) - 2.0, 8.0)
                lines = sum(max(1, math.ceil(len(part) / w)) for part in s.split("\n"))
                if lines > max_lines:
                    max_lines = lines
            ws.row_dimensions[row_idx].height = min(max(19.0, max_lines * 14.5 + 4.0), 90.0)
