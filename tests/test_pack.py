"""Workbook formulas, masking, and the synthetic policy text."""

from pathlib import Path

from openpyxl import load_workbook
from pypdf import PdfReader

from saakshya.draft import write_workbook
from saakshya.policy_pdf import TEXT_PDF, ensure_policy_pdfs
from saakshya.present import mask_run


def _run():
    return {
        "name": "Tonbo Imaging India Limited",
        "ipo_id": "tonbo",
        "segment": "mainboard",
        "template": "ipo_note_v1",
        "as_of": "2026-12-16T12:00:00+05:30",
        "llm": {"label": "Offline / mock"},
        "machine_seconds": "1.00",
        "review": {"decision": "pending"},
        "documents": [],
        "policy": [],
        "exceptions": [],
        "calculated": [],
        "anchor": {"present": False},
        "audit": [],
        "workbook_inputs": {
            "ofs_shares": "12174046",
            "price_inr": "700",
            "employee_shares": "14000",
            "discount_inr": "65",
            "post_issue_shares": "57282100",
            "market_cap_ready": True,
            "industry_used_cr": "38",
            "industry_limit_cr": "50",
            "citations": {"ofs_shares": "RHP printed p.84"},
            "offer_choice_cr": None,
        },
    }


def test_offer_sheet_uses_a_live_crore_formula(tmp_path: Path):
    path = tmp_path / "working.xlsx"
    write_workbook(_run(), path, "dcm")
    sheet = load_workbook(path)["Offer"]
    assert sheet["C4"].value == 12174046
    assert sheet["C5"].value == 700
    assert sheet["C6"].value == "=C4*C5/10^7"
    assert sheet["C10"].value == "=C6-C9"
    assert sheet["C13"].value == "=C12*C5/10^7"
    public = tmp_path / "public.xlsx"
    write_workbook(_run(), public, "public")
    hidden = load_workbook(public)["Policy_WhatIf"]
    assert any(cell.value == "••" for row in hidden.iter_rows() for cell in row)


def test_public_role_masks_the_book():
    masked = mask_run(
        {
            "book": {"industry_used_cr": "38"},
            "workbook_inputs": {"industry_used_cr": "38"},
            "fields": [{"id": "ofs_shares", "value": "1", "confidentiality": "PUBLIC"}],
            "policy": [{"id": "industry_group", "status": "manual", "detail": "Bid size is not set.", "confidentiality": "RESTRICTED"}],
            "exceptions": [],
            "scenarios": [{"bid_cr": "10.00", "holding_pct": "0.25", "industry_cr": "48.00", "industry_status": "pass"}],
            "sections": [{"lines": [{"text": "Industry Rs 38 Cr", "level": "RESTRICTED", "cite": "book"}]}],
            "calculated": [],
        },
        "public",
    )
    assert "book" not in masked
    assert masked["workbook_inputs"]["industry_used_cr"] == "••"
    assert masked["policy"][0]["detail"] == "••"
    assert masked["scenarios"][0]["holding_pct"] == "0.25"
    assert masked["scenarios"][0]["industry_cr"] == "••"
    assert masked["sections"][0]["lines"][0]["text"] == "••"


def test_synthetic_policy_states_the_market_cap_floor():
    ensure_policy_pdfs()
    text = "\n".join((page.extract_text() or "") for page in PdfReader(str(TEXT_PDF)).pages)
    assert "4.2" in text
    assert "2,000" in text
    assert "SYNTHETIC" in text
    assert len(PdfReader(str(TEXT_PDF)).pages) == 13
