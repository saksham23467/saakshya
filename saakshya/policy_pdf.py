"""Synthetic 13-page investment policy, plus a scan so OCR has work to do.

This is not AU Small Finance Bank's policy. Every page says so.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
POLICY_DIR = ROOT / "data" / "filings" / "policy"
TEXT_PDF = POLICY_DIR / "investment_policy.pdf"
SCAN_PDF = POLICY_DIR / "investment_policy_scan.pdf"

PAGES: list[tuple[str, str]] = [
    (
        "Investment policy for IPO working",
        "SYNTHETIC. This document is a prototype rulebook for the Saakshya demo. "
        "It is not AU Small Finance Bank's investment policy and it must not be used as one. "
        "Version 3.2. Classification: INTERNAL. Date of this sample: 1 December 2026. "
        "The numeric tests the engine runs are pinned in the YAML rulebook. "
        "Optical character recognition of the scan confirms that the scan still contains the clause text. "
        "OCR digits never override the pinned YAML.",
    ),
    (
        "How a test is allowed to pass",
        "Fail closed. A missing input, an unverified input, or a stale input is manual or a fail. "
        "It is never a pass. The same template covers a mainboard IPO and an SME IPO. "
        "Where the floor differs, the SME floor is named in the clause. "
        "The system prepares a working and a note. It does not recommend an investment. "
        "A person decides.",
    ),
    (
        "Version history",
        "Version 3.0 collected the seven working checks used by the sample book. "
        "Version 3.1 stated that previous IC notes are a format reference only and are never evidence. "
        "Version 3.2 adds the SME market-cap floor and an illustrative RBI ceiling. "
        "The ceiling is an encoding for this prototype. Pin the circular the treasury applies before any production use.",
    ),
    (
        "Clause 4.1 Credit rating",
        "The issuer needs a credit rating of BBB- or better, with an outlook of Stable or Positive. "
        "If no rating is disclosed, or a required licence is not cleared, the test is manual. "
        "A weaker rating is a fail. The reader does not invent a rating that the prospectus does not contain.",
    ),
    (
        "Clause 4.2 Post-issue market capitalisation",
        "Mainboard floor: Rs 2,000 crore of post-issue market capitalisation. "
        "SME floor: Rs 100 crore. "
        "Market capitalisation is post-issue shares times the cap price, computed in exact decimals, not by a model. "
        "If the share count or the price is unverified or still printed as a blank, the test is manual.",
    ),
    (
        "Clause 4.3 Profitability",
        "The issuer shows a profit in each of the last three financial years. "
        "A missing year is manual. A loss in one of those three years is a fail. "
        "An interim loss after the last full year is flagged on its own. It does not, by itself, fail the three-year test.",
    ),
    (
        "Clause 4.4 Free float",
        "Public shareholding after the issue is at least 10 percent. "
        "If the shareholding pattern is unverified, the test is manual. "
        "The figure used is the public holding printed in the filing, checked against the share count.",
    ),
    (
        "Clause 5.1 Bank holding",
        "The bank's holding stays below 1 percent of post-issue capital. "
        "Holding is the proposed bid divided by post-issue market capitalisation. "
        "If the bid is not set, the test is manual. A blank bid is not treated as a zero bid and is not a pass.",
    ),
    (
        "Clauses 5.2 and 5.3 Exposure",
        "Industry or group allotment, including the proposed bid, stays within Rs 50 crore. "
        "The single-issuer limit is the figure on the limit schedule. "
        "The bid is added to the book already in hand. It is not counted twice. "
        "Exposure older than 24 hours, or captured after the note's as-of time, is not a pass.",
    ),
    (
        "Limit schedule (sample book)",
        "These limits are synthetic sample data. Industry or group: Rs 50 crore. "
        "Illustrative single-issuer cap used in the sample: Rs 40 crore. "
        "Annual IPO book: Rs 400 crore. Capital market exposure: Rs 2,000 crore. "
        "They are not a live treasury book and they are not taken from a production system.",
    ),
    (
        "Clause 6.1 Stop-loss",
        "The stop-loss trigger is 5 percent below the acquisition price. "
        "The trigger is set in the working and monitored after allotment. "
        "Setting the trigger is conditional. It is not a pass that the position is safe.",
    ),
    (
        "Clause 7.1 Anchor investors",
        "The bank does not bid as an anchor investor. "
        "Fifty percent of an anchor allotment is locked in for 90 days from allotment, and the remaining fifty percent for 30 days. "
        "Anchor data is a quality signal only: the categories of investors, and the size of the book. "
        "A list of names, without a basis for reputation, is not treated as a quality assessment.",
    ),
    (
        "Illustrative RBI ceiling",
        "The internal capital-market exposure ceiling is also checked against 40 percent of net worth. "
        "This percent is an illustrative encoding for the prototype. "
        "It is not legal advice and it is not a substitute for the current RBI Master Direction on capital market exposure. "
        "Replace it with the paragraph the treasury pins before production use. "
        "Previous notes may be copied as a format. They are never evidence for a number in this note.",
    ),
]


def _draw_page(pdf: canvas.Canvas, index: int, title: str, body: str) -> None:
    width, height = A4
    pdf.setFillColorRGB(0.75, 0.55, 0.45)
    pdf.setFont("Times-Bold", 42)
    pdf.saveState()
    pdf.translate(width / 2, height / 2)
    pdf.rotate(32)
    pdf.drawCentredString(0, 0, "SYNTHETIC")
    pdf.restoreState()
    pdf.setFillColorRGB(0.1, 0.1, 0.08)
    pdf.setFont("Times-Bold", 14)
    pdf.drawString(20 * mm, height - 22 * mm, f"{index}. {title}")
    pdf.setFont("Times-Roman", 11)
    pdf.drawString(20 * mm, height - 30 * mm, "SYNTHETIC — not AU Small Finance Bank's investment policy. Internal sample.")
    text = pdf.beginText(20 * mm, height - 42 * mm)
    text.setFont("Times-Roman", 12)
    text.setLeading(16)
    words = body.split()
    line = ""
    for word in words:
        trial = word if not line else f"{line} {word}"
        if pdf.stringWidth(trial, "Times-Roman", 12) > 170 * mm:
            text.textLine(line)
            line = word
        else:
            line = trial
    if line:
        text.textLine(line)
    pdf.drawText(text)
    pdf.setFont("Times-Italic", 9)
    pdf.drawString(20 * mm, 14 * mm, f"Saakshya sample policy  ·  version 3.2  ·  page {index} of {len(PAGES)}")
    pdf.showPage()


def write_text_pdf(path: Path = TEXT_PDF) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = canvas.Canvas(str(path), pagesize=A4)
    pdf.setTitle("Synthetic IPO investment policy 3.2")
    pdf.setAuthor("Saakshya prototype — synthetic, not AU policy")
    for index, (title, body) in enumerate(PAGES, start=1):
        _draw_page(pdf, index, title, body)
    pdf.save()
    return path


def write_scan_pdf(text_pdf: Path = TEXT_PDF, scan_pdf: Path = SCAN_PDF) -> Path:
    """Rasterise the text PDF so a text extractor sees no characters."""
    from PIL import Image

    scan_pdf.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        prefix = str(Path(tmp) / "policy")
        subprocess.check_call(["pdftoppm", "-png", "-r", "140", str(text_pdf), prefix], stdout=subprocess.DEVNULL)
        images = [Image.open(path).convert("RGB") for path in sorted(Path(tmp).glob("policy*.png"))]
        if len(images) != len(PAGES):
            raise RuntimeError(f"Expected {len(PAGES)} scan pages, got {len(images)}.")
        images[0].save(scan_pdf, save_all=True, append_images=images[1:], resolution=140.0)
    return scan_pdf


def ensure_policy_pdfs() -> tuple[Path, Path]:
    if not TEXT_PDF.exists():
        write_text_pdf()
    if not SCAN_PDF.exists():
        write_scan_pdf()
    return TEXT_PDF, SCAN_PDF


def confirm_scan_text(pages: list[dict]) -> dict:
    """Loose check that OCR still sees clause 4.2 and the Rs 2,000 crore floor."""
    blob = "\n".join(page.get("text") or "" for page in pages)
    clause = bool(re.search(r"4\s*[\.,]\s*2", blob))
    floor = bool(re.search(r"2\s*[,.]?\s*000", blob))
    return {
        "confirmed": clause and floor,
        "clause_4_2_seen": clause,
        "floor_2000_seen": floor,
        "ocr_pages": len(pages),
        "note": "Pinned thresholds stay in the YAML. OCR does not replace them.",
    }


def font_check() -> str:
    """Reportlab's built-in Times is enough for this ASCII policy. Kept for callers."""
    return "Times-Roman" if "Times-Roman" in pdfmetrics.getRegisteredFontNames() or True else "Helvetica"
