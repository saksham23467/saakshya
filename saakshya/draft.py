"""Excel working, IC note, exception report, and the audit files."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from saakshya.verify import canonical_json, visible

ROOT = Path(__file__).resolve().parents[1]
FONT_PATH = Path("/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf")
FONT_BOLD = Path("/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf")

OUTPUTS = {
    "workbook": "IPO_Working.xlsx",
    "note_docx": "IC_Note.docx",
    "note_pdf": "IC_Note.pdf",
    "exceptions_pdf": "Exception_Report.pdf",
    "exceptions_json": "Exception_Report.json",
    "audit_json": "Audit_Trail.json",
    "audit_csv": "Audit_Trail.csv",
}

INK = "1C1915"
SAFFRON = "C4541A"
PAPER = "F6F1E7"
HEADER = "F3E1D4"
THIN = Border(
    left=Side(style="thin", color="E4D5C4"),
    right=Side(style="thin", color="E4D5C4"),
    top=Side(style="thin", color="E4D5C4"),
    bottom=Side(style="thin", color="E4D5C4"),
)


def _show(line: dict, role: str) -> tuple[str, str | None]:
    if visible(str(line.get("level") or "PUBLIC"), role):
        return str(line["text"]), line.get("cite")
    return "••", None


def _num(value: str | None) -> int | float | str:
    if value in (None, "", "N/A", "undisclosed", "not_applicable", "none"):
        return "N/A"
    text = str(value)
    if text.startswith("-") or text.replace(".", "", 1).isdigit():
        if "." not in text:
            return int(text)
        return float(text)
    return text


def _inputs(run: dict[str, Any]) -> dict[str, Any]:
    return run.get("workbook_inputs") or {}


def _write_header(ws, title: str, subtitle: str) -> None:
    ws["A1"] = csv_cell(title)
    ws["A1"].font = Font(name="Times New Roman", size=16, bold=True, color=INK)
    ws["A2"] = csv_cell(subtitle)
    ws["A2"].font = Font(name="Times New Roman", size=9, italic=True, color="6B6258")
    ws.merge_cells("A1:E1")
    ws.merge_cells("A2:E2")
    ws.row_dimensions[1].height = 22
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.oddHeader.left.text = "Saakshya"
    ws.oddFooter.left.text = "Synthetic policy where shown. Not an investment recommendation."
    ws.oddFooter.right.text = "Page &P of &N"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 120
    ws.freeze_panes = "A4"
    ws.auto_filter.ref = "A3:E3"
    ws.oddHeader.right.text = "INTERNAL working" 
    ws.print_title_rows = "1:3"
    ws.page_setup.horizontalCentered = True
    ws.sheet_properties.tabColor = SAFFRON


def _widths(ws, widths: list[int]) -> None:
    for index, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(index)].width = width


def csv_cell(value: Any) -> str:
    """Keep a text cell from being read as a formula when the CSV is opened in a spreadsheet."""
    text = "" if value is None else str(value)
    if text[:1] in {"=", "+", "-", "@", "\t", "\r"}:
        return "'" + text
    return text


def _cell(ws, ref: str, value, source: str | None = None, formula: bool = False) -> None:
    cell = ws[ref]
    if not formula:
        value = csv_cell(value) if isinstance(value, str) else value
    cell.value = value
    cell.font = Font(name="Times New Roman", size=11, color=INK)
    cell.alignment = Alignment(wrap_text=True, vertical="center")
    cell.border = THIN
    if isinstance(value, (int, float)):
        cell.number_format = "#,##0.00" if isinstance(value, float) else "#,##0"
    if formula:
        cell.font = Font(name="Times New Roman", size=11, color="1F6B45", bold=True)
    if source:
        cell.comment = Comment(source[:500], "Saakshya")


def write_workbook(run: dict[str, Any], path: Path, role: str) -> None:
    data = _inputs(run)
    ready = bool(data.get("market_cap_ready"))
    reveal = visible("RESTRICTED", role)
    wb = Workbook()
    cover = wb.active
    cover.title = "Cover"
    _write_header(cover, f"Saakshya IPO working — {run.get('name')}", "AI reads, code checks, people decide. One template for mainboard and SME.")
    cover["A3"] = "Item"
    cover["C3"] = "Value"
    cover["E3"] = "Note"
    for cell in ("A3", "C3", "E3"):
        cover[cell].fill = PatternFill("solid", fgColor=HEADER)
        cover[cell].font = Font(name="Times New Roman", bold=True, color=INK)
    rows = [
        (4, "IPO", run.get("ipo_id")),
        (5, "Segment", run.get("segment")),
        (6, "Template", run.get("template")),
        (7, "As of", run.get("as_of")),
        (8, "LLM", (run.get("llm") or {}).get("label")),
        (9, "Machine seconds", run.get("machine_seconds")),
        (10, "Decision", (run.get("review") or {}).get("decision")),
        (11, "Watermark", "Filings are public. Policy, holdings and limits are synthetic."),
    ]
    for row, label, value in rows:
        _cell(cover, f"A{row}", label)
        _cell(cover, f"C{row}", value or "N/A")
    cover["A13"] = "Document register"
    cover["A13"].font = Font(name="Times New Roman", bold=True, size=13, color=SAFFRON)
    cover["A14"] = "Document"
    cover["C14"] = "SHA-256"
    cover["D14"] = "Pages"
    cover["E14"] = "Class"
    for col in ("A", "C", "D", "E"):
        cover[f"{col}14"].fill = PatternFill("solid", fgColor=HEADER)
        cover[f"{col}14"].font = Font(bold=True, name="Times New Roman")
    for offset, doc in enumerate(run.get("documents") or []):
        row = 15 + offset
        _cell(cover, f"A{row}", doc.get("label") or doc.get("id"))
        digest = doc.get("sha256") or ""
        if not visible(doc.get("confidentiality") or "PUBLIC", role):
            digest = "••"
        _cell(cover, f"C{row}", digest)
        _cell(cover, f"D{row}", doc.get("pages") or "")
        _cell(cover, f"E{row}", doc.get("confidentiality") or "")
    _widths(cover, [36, 14, 70, 18, 28])

    offer = wb.create_sheet("Offer")
    _write_header(offer, "Offer", "Inputs are extracted. The crore figures are Excel formulas on unrounded share counts and the cap price.")
    offer["A3"] = "Item"
    offer["C3"] = "Value"
    offer["D3"] = "Unit"
    offer["E3"] = "Source"
    for col in ("A", "C", "D", "E"):
        offer[f"{col}3"].fill = PatternFill("solid", fgColor=HEADER)
        offer[f"{col}3"].font = Font(bold=True, name="Times New Roman")
    cites = data.get("citations") or {}
    shares = _num(data.get("ofs_shares"))
    price = _num(data.get("price_inr"))
    employee = _num(data.get("employee_shares"))
    discount = _num(data.get("discount_inr"))
    post = _num(data.get("post_issue_shares"))
    _cell(offer, "A4", "OFS shares")
    _cell(offer, "C4", shares, cites.get("ofs_shares"))
    _cell(offer, "D4", "shares")
    _cell(offer, "E4", cites.get("ofs_shares") or "")
    _cell(offer, "A5", "Cap price")
    _cell(offer, "C5", price, cites.get("offer_price_inr"))
    _cell(offer, "D5", "INR")
    _cell(offer, "E5", cites.get("offer_price_inr") or "")
    _cell(offer, "A6", "Gross offer")
    if isinstance(shares, int) and isinstance(price, int):
        _cell(offer, "C6", "=C4*C5/10^7", "shares × cap price / 10^7", formula=True)
    else:
        _cell(offer, "C6", "N/A")
    _cell(offer, "D6", "INR crore")
    _cell(offer, "E6", "Calculated")
    _cell(offer, "A7", "Employee shares")
    _cell(offer, "C7", employee, cites.get("employee_reservation_shares"))
    _cell(offer, "D7", "shares")
    _cell(offer, "E7", cites.get("employee_reservation_shares") or "")
    _cell(offer, "A8", "Employee discount")
    _cell(offer, "C8", discount, cites.get("employee_discount_inr"))
    _cell(offer, "D8", "INR per share")
    _cell(offer, "E8", cites.get("employee_discount_inr") or "")
    _cell(offer, "A9", "Employee discount amount")
    if isinstance(employee, int) and isinstance(discount, int):
        _cell(offer, "C9", "=C7*C8/10^7", formula=True)
    else:
        _cell(offer, "C9", "N/A")
    _cell(offer, "D9", "INR crore")
    _cell(offer, "E9", "Calculated")
    _cell(offer, "A10", "Net of employee discount")
    if isinstance(shares, int) and isinstance(price, int) and isinstance(employee, int):
        _cell(offer, "C10", "=C6-C9", formula=True)
    else:
        _cell(offer, "C10", "N/A")
    _cell(offer, "D10", "INR crore")
    _cell(offer, "E10", "Calculated. Not auto-selected over the gross.")
    _cell(offer, "A12", "Post-issue shares")
    _cell(offer, "C12", post, cites.get("post_issue_shares"))
    _cell(offer, "D12", "shares")
    _cell(offer, "E12", cites.get("post_issue_shares") or "")
    _cell(offer, "A13", "Post-issue market cap")
    if ready and isinstance(post, int) and isinstance(price, int):
        _cell(offer, "C13", "=C12*C5/10^7", formula=True)
    else:
        _cell(offer, "C13", "N/A")
    _cell(offer, "D13", "INR crore")
    _cell(offer, "E13", "Blocked when share count or price is unverified." if not ready else "Calculated")
    choice = data.get("offer_choice_cr")
    _cell(offer, "A15", "Reviewer choice")
    _cell(offer, "C15", choice or "Blocked — unresolved")
    _cell(offer, "D15", "INR crore")
    _cell(offer, "E15", data.get("offer_choice_label") or "No auto-pick")
    _widths(offer, [36, 14, 22, 18, 55])

    fin = wb.create_sheet("Financials")
    _write_header(fin, "Financials", "Rs million. The audited growth figure is the Decimal engine. The Excel formula is beside it.")
    fin["A3"] = "Item"
    for col, label in (("B", "FY24"), ("C", "FY25"), ("D", "FY26"), ("E", "Q1")):
        fin[f"{col}3"] = label
        fin[f"{col}3"].fill = PatternFill("solid", fgColor=HEADER)
        fin[f"{col}3"].font = Font(bold=True, name="Times New Roman")
    fin["A3"].fill = PatternFill("solid", fgColor=HEADER)
    fin["A3"].font = Font(bold=True, name="Times New Roman")
    series = [
        (4, "Revenue", "revenue_fy24", "revenue_fy25", "revenue_fy26", "revenue_q1"),
        (5, "PAT", "pat_fy24", "pat_fy25", "pat_fy26", "pat_q1"),
    ]
    for row, label, *keys in series:
        _cell(fin, f"A{row}", label)
        for col, key in zip("BCDE", keys):
            _cell(fin, f"{col}{row}", _num(data.get(key)), (data.get("citations") or {}).get(key))
    _cell(fin, "A7", "Total income FY26")
    _cell(fin, "D7", _num(data.get("total_income_fy26")))
    _cell(fin, "A8", "Revenue growth FY26 vs FY25 (Excel)")
    if isinstance(_num(data.get("revenue_fy26")), float) and isinstance(_num(data.get("revenue_fy25")), float):
        _cell(fin, "D8", "=(D4-C4)/C4", formula=True)
    else:
        _cell(fin, "D8", "N/A")
    growth = next((item for item in run.get("calculated") or [] if item["id"] == "revenue_growth"), None)
    _cell(fin, "A9", "Revenue growth (Decimal engine)")
    _cell(fin, "D9", None if not growth else growth.get("value"))
    _widths(fin, [42, 16, 16, 16, 16])

    val = wb.create_sheet("Valuation")
    _write_header(val, "Valuation", "Ratios are computed in Decimal in the engine. This sheet records the result and the formula in words.")
    val["A3"] = "Item"
    val["C3"] = "Value"
    val["E3"] = "Formula"
    for col in ("A", "C", "E"):
        val[f"{col}3"].fill = PatternFill("solid", fgColor=HEADER)
        val[f"{col}3"].font = Font(bold=True, name="Times New Roman")
    for offset, item in enumerate(run.get("calculated") or []):
        row = 4 + offset
        _cell(val, f"A{row}", item.get("label") or item["id"])
        shown = item.get("value")
        if not visible(item.get("confidentiality") or "PUBLIC", role):
            shown = "••"
        _cell(val, f"C{row}", shown if shown not in (None, "") else "N/A")
        _cell(val, f"E{row}", item.get("formula") or item.get("detail") or "")
    _widths(val, [42, 14, 22, 14, 70])

    anchor = wb.create_sheet("Anchor")
    _write_header(anchor, "Anchor quality", "Signal only. The bank does not bid as an anchor. Names are not invented.")
    info = run.get("anchor") or {}
    anchor["A3"] = "Item"
    anchor["C3"] = "Value"
    for col in ("A", "C"):
        anchor[f"{col}3"].fill = PatternFill("solid", fgColor=HEADER)
        anchor[f"{col}3"].font = Font(bold=True, name="Times New Roman")
    if not info.get("present"):
        _cell(anchor, "A4", "Anchor book")
        _cell(anchor, "C4", "N/A — no anchor allotment on this filing.")
    else:
        pairs = [
            (4, "Investors", info.get("investors")),
            (5, "Application forms", info.get("forms")),
            (6, "Mutual-fund houses", info.get("mf_houses")),
            (7, "Mutual-fund schemes", info.get("mf_schemes")),
            (8, "Insurers and pension funds", info.get("insurers")),
            (9, "Insurer and pension schemes", info.get("insurer_schemes")),
            (10, "Shares applied", info.get("applied_shares")),
            (11, "Shares allotted", info.get("allotted_shares")),
            (12, "Price", info.get("price_inr")),
            (13, "Share of QIB", info.get("qib_percent")),
            (14, "Subscription times", info.get("subscription_times")),
            (15, "Applications", info.get("applications")),
            (16, "FPI", info.get("fpi")),
            (17, "Reputation", "Not assessed. The snapshot has categories and size, not a name-level record."),
            (18, "Bank as anchor", "No. Lock-in makes this a signal only."),
            (19, "Source", info.get("source_label")),
        ]
        for row, label, value in pairs:
            _cell(anchor, f"A{row}", label)
            _cell(anchor, f"C{row}", value)
    _widths(anchor, [36, 16, 78, 18, 24])

    policy = wb.create_sheet("Policy_WhatIf")
    _write_header(policy, "Policy and what-if", "Bid maths is a formula. A missing market cap does not pass.")
    policy["A3"] = "Clause"
    policy["C3"] = "Status"
    policy["E3"] = "Detail"
    for col in ("A", "C", "E"):
        policy[f"{col}3"].fill = PatternFill("solid", fgColor=HEADER)
        policy[f"{col}3"].font = Font(bold=True, name="Times New Roman")
    for offset, item in enumerate(run.get("policy") or []):
        row = 4 + offset
        _cell(policy, f"A{row}", f"{item.get('clause')} {item.get('name')}")
        if visible(item.get("confidentiality") or "INTERNAL", role):
            _cell(policy, f"C{row}", item.get("status"))
            _cell(policy, f"E{row}", item.get("detail"))
        else:
            _cell(policy, f"C{row}", "••")
            _cell(policy, f"E{row}", "Restricted")
    base = 4 + len(run.get("policy") or []) + 2
    _cell(policy, f"A{base}", "What-if bid (edit this cell)")
    _cell(policy, f"C{base}", 10)
    _cell(policy, f"E{base}", "INR crore. Sample default Rs 10 Cr.")
    _cell(policy, f"A{base+1}", "Market cap")
    if ready:
        _cell(policy, f"C{base+1}", "=Offer!C13", formula=True)
    else:
        _cell(policy, f"C{base+1}", "N/A")
    _cell(policy, f"D{base+1}", "INR crore")
    _cell(policy, f"A{base+2}", "Holding")
    if ready:
        _cell(policy, f"C{base+2}", f"=IF(C{base+1}=0,\"\",C{base}/C{base+1}*100)", formula=True)
    else:
        _cell(policy, f"C{base+2}", "N/A — market cap unverified")
    _cell(policy, f"D{base+2}", "percent")
    _cell(policy, f"A{base+3}", "Industry book already used")
    _cell(policy, f"A{base+4}", "Industry limit")
    _cell(policy, f"A{base+5}", "Industry after bid")
    _cell(policy, f"A{base+6}", "Industry status")
    if reveal:
        _cell(policy, f"C{base+3}", _num(data.get("industry_used_cr")), "Synthetic book")
        _cell(policy, f"C{base+4}", _num(data.get("industry_limit_cr")), "Synthetic limit schedule")
        _cell(policy, f"C{base+5}", f"=C{base+3}+C{base}", formula=True)
        _cell(policy, f"C{base+6}", f'=IF(C{base+5}<=C{base+4},"PASS","FAIL")', formula=True)
    else:
        for extra in range(3, 7):
            _cell(policy, f"C{base+extra}", "••")
    _cell(policy, f"A{base+8}", "Scenario bid")
    _cell(policy, f"B{base+8}", "Holding %")
    _cell(policy, f"C{base+8}", "Industry after bid")
    _cell(policy, f"D{base+8}", "Holding status vs 1%")
    for index, bid in enumerate((10, 15, 42)):
        row = base + 9 + index
        _cell(policy, f"A{row}", bid)
        if ready:
            _cell(policy, f"B{row}", f"=A{row}/$C${base+1}*100", formula=True)
            _cell(policy, f"D{row}", f'=IF(B{row}<1,"PASS","FAIL")', formula=True)
        else:
            _cell(policy, f"B{row}", "N/A")
            _cell(policy, f"D{row}", "manual")
        if reveal and ready:
            _cell(policy, f"C{row}", f"=$C${base+3}+A{row}", formula=True)
        else:
            _cell(policy, f"C{row}", "••" if not reveal else "N/A")
    _cell(policy, f"A{base+13}", "Stop-loss trigger")
    if isinstance(price, int):
        _cell(policy, f"C{base+13}", "=Offer!C5*0.95", formula=True)
    else:
        _cell(policy, f"C{base+13}", "N/A")
    _cell(policy, f"E{base+13}", "5 percent below the cap. Conditional, not a pass.")
    _widths(policy, [42, 18, 28, 24, 70])

    exc = wb.create_sheet("Exceptions")
    _write_header(exc, "Exceptions and audit index", "Hard blocks have no dismiss control. A policy fail is not flipped to a pass.")
    exc["A3"] = "Category"
    exc["B3"] = "Severity"
    exc["C3"] = "Title"
    exc["E3"] = "Detail"
    for col in ("A", "B", "C", "E"):
        exc[f"{col}3"].fill = PatternFill("solid", fgColor=HEADER)
        exc[f"{col}3"].font = Font(bold=True, name="Times New Roman")
    for offset, item in enumerate(run.get("exceptions") or []):
        row = 4 + offset
        _cell(exc, f"A{row}", item.get("category"))
        _cell(exc, f"B{row}", "resolved" if item.get("resolved") else item.get("severity"))
        if visible(item.get("confidentiality") or "PUBLIC", role):
            _cell(exc, f"C{row}", item.get("title"))
            _cell(exc, f"E{row}", item.get("detail"))
        else:
            _cell(exc, f"C{row}", "Restricted")
            _cell(exc, f"E{row}", "••")
    tail = 6 + len(run.get("exceptions") or [])
    audit = run.get("audit") or []
    _cell(exc, f"A{tail}", "Audit events")
    _cell(exc, f"C{tail}", len(audit))
    _cell(exc, f"A{tail+1}", "Audit tip")
    _cell(exc, f"C{tail+1}", (audit[-1]["hash"] if audit else "N/A"))
    _widths(exc, [28, 14, 55, 16, 80])

    for sheet in wb.worksheets:
        sheet.page_setup.orientation = "landscape"
        sheet.sheet_view.view = "pageBreakPreview"
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 1
        sheet.sheet_view.zoomScale = 110
        sheet.oddFooter.center.text = "Saakshya  ·  people decide  ·  &P"
    wb.save(path)


def _docx_and_pdf(run: dict[str, Any], docx_path: Path, pdf_path: Path, role: str, title: str) -> None:
    from docx import Document
    from docx.shared import Pt, RGBColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    font = "Times-Roman"
    if FONT_PATH.exists():
        if "SaakshyaSerif" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont("SaakshyaSerif", str(FONT_PATH)))
        font = "SaakshyaSerif"
    if FONT_BOLD.exists() and "SaakshyaSerif-Bold" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("SaakshyaSerif-Bold", str(FONT_BOLD)))

    document = Document()
    style = document.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(11)
    document.add_heading(title, level=0)
    document.add_paragraph(
        f"{run.get('name')}  ·  {run.get('segment')}  ·  template {run.get('template')}  ·  as of {run.get('as_of')}"
    )
    document.add_paragraph("This draft does not recommend an investment. Synthetic policy and holdings are marked in the working.")
    for section in run.get("sections") or []:
        document.add_heading(section["title"], level=1)
        for line in section["lines"]:
            text, cite = _show(line, role)
            suffix = f" ({cite})" if cite else ""
            paragraph = document.add_paragraph()
            label = paragraph.add_run(f"[{line['tag']}] ")
            label.bold = True
            label.font.color.rgb = RGBColor(0xC4, 0x54, 0x1A)
            label.font.size = Pt(10)
            paragraph.add_run(text + suffix)
    maker = (run.get("review") or {}).get("decision", "pending")
    document.add_paragraph(f"Pack decision: {maker}. Machine time {run.get('machine_seconds')} seconds.")
    document.save(docx_path)

    styles = ParagraphStyle("body", fontName=font, fontSize=10, leading=14, textColor="#1C1915")
    heading = ParagraphStyle("h", fontName=font, fontSize=13, leading=16, textColor="#C4541A", spaceBefore=10, spaceAfter=4)
    story = [
        Paragraph(_xml(title), heading),
        Paragraph(_xml(f"{run.get('name')} · {run.get('segment')} · {run.get('as_of')}"), styles),
        Spacer(1, 4 * mm),
    ]
    for section in run.get("sections") or []:
        story.append(Paragraph(_xml(section["title"]), heading))
        for line in section["lines"]:
            text, cite = _show(line, role)
            suffix = f" ({cite})" if cite else ""
            story.append(Paragraph(_xml(f"[{line['tag']}] {text}{suffix}"), styles))
    pdf = SimpleDocTemplate(
        str(pdf_path),
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=title,
    )
    pdf.build(story, onFirstPage=_footer, onLaterPages=_footer)


def _xml(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", " ")
    )


def _footer(canvas, doc) -> None:
    canvas.saveState()
    canvas.setFont("Times-Roman", 8)
    canvas.setFillColorRGB(0.4, 0.35, 0.3)
    canvas.drawString(18 * 2.834, 12 * 2.834, "Saakshya  ·  not an investment recommendation  ·  synthetic policy where shown")
    canvas.drawRightString(A4_width(), 12 * 2.834, f"{doc.page}")
    canvas.restoreState()


def A4_width() -> float:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm

    return A4[0] - 18 * mm


def write_exception_pdf(run: dict[str, Any], path: Path, role: str) -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    font = "Times-Roman"
    if FONT_PATH.exists():
        if "SaakshyaSerif" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont("SaakshyaSerif", str(FONT_PATH)))
        font = "SaakshyaSerif"
    styles = ParagraphStyle("body", fontName=font, fontSize=10, leading=13)
    heading = ParagraphStyle("h", fontName=font, fontSize=14, leading=18, textColor="#9F1239")
    story = [Paragraph("Exception report", heading), Spacer(1, 4 * mm)]
    story.append(Paragraph(_xml(f"{run.get('name')} · {run.get('as_of')}"), styles))
    seen = {item["category"] for item in run.get("exceptions") or []}
    for category in (
        "source_conflict",
        "extractor_disagreement",
        "policy_breach",
        "missing_or_unverified",
        "stale_or_rejected_data",
        "gate_or_arithmetic",
    ):
        rows = [item for item in run.get("exceptions") or [] if item["category"] == category]
        story.append(Spacer(1, 3 * mm))
        story.append(Paragraph(_xml(category.replace("_", " ")), ParagraphStyle("c", fontName=font, fontSize=12, textColor="#C4541A")))
        if not rows:
            story.append(Paragraph("none", styles))
            continue
        for item in rows:
            if not visible(item.get("confidentiality") or "PUBLIC", role):
                story.append(Paragraph("Restricted. ••", styles))
                continue
            state = "resolved" if item.get("resolved") else item.get("severity")
            story.append(Paragraph(_xml(f"{state}: {item['title']}. {item['detail']}"), styles))
    if not seen:
        story.append(Paragraph("No exception rows were raised.", styles))
    blocks = (run.get("review") or {}).get("hard_blocks") or []
    story.append(Spacer(1, 4 * mm))
    story.append(Paragraph(_xml("Hard blocks: " + ("; ".join(blocks) if blocks else "none")), styles))
    story.append(Paragraph("A hard block cannot be dismissed in bulk. A policy fail is not changed into a pass.", styles))
    pdf = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=16 * mm, bottomMargin=16 * mm)
    pdf.build(story, onFirstPage=_footer, onLaterPages=_footer)


def write_audit_files(run: dict[str, Any], json_path: Path, csv_path: Path) -> None:
    events = run.get("audit") or []
    json_path.write_text(json.dumps(events, ensure_ascii=False, indent=2), encoding="utf-8")
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["seq", "at", "actor", "actor_type", "action", "field", "before", "after", "reason", "detail", "prev_hash", "hash"],
        )
        writer.writeheader()
        for event in events:
            writer.writerow({key: csv_cell(event.get(key, "")) for key in writer.fieldnames})


def write_pack(run: dict[str, Any], directory: Path, role: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    write_workbook(run, directory / OUTPUTS["workbook"], role)
    _docx_and_pdf(
        run,
        directory / OUTPUTS["note_docx"],
        directory / OUTPUTS["note_pdf"],
        role,
        "IC note draft — Saakshya",
    )
    write_exception_pdf(run, directory / OUTPUTS["exceptions_pdf"], role)
    visible_exceptions = []
    for item in run.get("exceptions") or []:
        if visible(item.get("confidentiality") or "PUBLIC", role):
            visible_exceptions.append(item)
        else:
            visible_exceptions.append({**item, "title": "Restricted", "detail": "••"})
    (directory / OUTPUTS["exceptions_json"]).write_text(
        json.dumps(
            {
                "ipo_id": run.get("ipo_id"),
                "categories": [
                    "source_conflict",
                    "extractor_disagreement",
                    "policy_breach",
                    "missing_or_unverified",
                    "stale_or_rejected_data",
                    "gate_or_arithmetic",
                ],
                "exceptions": visible_exceptions,
                "hard_blocks": (run.get("review") or {}).get("hard_blocks") or [],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    write_audit_files(run, directory / OUTPUTS["audit_json"], directory / OUTPUTS["audit_csv"])


def write_audit_snapshot(run: dict[str, Any], directory: Path) -> None:
    """Refresh the audit files after a small change, without rebuilding the working or the note."""
    save_run(run, directory)
    write_audit_files(run, directory / OUTPUTS["audit_json"], directory / OUTPUTS["audit_csv"])
    for role_dir in (directory / "public", directory / "checker"):
        if role_dir.is_dir():
            write_audit_files(run, role_dir / OUTPUTS["audit_json"], role_dir / OUTPUTS["audit_csv"])


def save_run(run: dict[str, Any], directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    payload = json.loads(canonical_json(run))
    (directory / "run.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def publish(run: dict[str, Any], directory: Path) -> None:
    """DCM pack at the folder root. Public and checker packs are masked copies."""
    from saakshya.note import build_sections, completeness

    run["sections"] = build_sections(run)
    run["completeness"] = completeness(run["sections"])
    save_run(run, directory)
    write_pack(run, directory, "dcm")
    write_pack(run, directory / "public", "public")
    write_pack(run, directory / "checker", "checker")
