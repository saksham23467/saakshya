"""Offline unit tests for the 4-part general IPO accuracy & zero-blank IC note upgrades."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import docx
import fitz
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from saakshya.analyse.admissibility import load_admissibility
from saakshya.analyse.facts import resolve_facts
from saakshya.catalog import load_field_catalog
from saakshya.db import init_db
from saakshya.domain import (
    Confidentiality,
    DocType,
    IssueProfile,
    LifecycleStage,
    ParseStatus,
    Unit,
)
from saakshya.extract.chunk_extract import (
    DEFAULT_CHUNK_PAGES,
    DEFAULT_OVERLAP_PAGES,
    extract_rhp_chunks,
)
from saakshya.extract.guards import (
    addresses_compatible,
    is_disqualified_candidate,
    is_pure_ofs,
    normalise_extracted_value,
    parse_selling_shareholders,
)
from saakshya.llm.base import Capabilities, LLMError
from saakshya.models import Case, Document, FieldCandidate, Page
from saakshya.render.narrative import FALLBACK_TEXT
from saakshya.render.note import Note, NoteLine, NoteSectionModel, write_docx, write_pdf
from saakshya.render.note_tables import section_tables
from saakshya.render.note_verify import verify_rendered_note
from saakshya.verify.reconcile import enforce_rhp_primary, is_post_rhp_authoritative
from saakshya.verify.score import build_field_values

ROOT = Path(__file__).resolve().parents[2]
CATALOG = load_field_catalog(
    ROOT / "config" / "field_catalog.yaml", ROOT / "config" / "rhp_sections.yaml"
)


@pytest.fixture()
def mem_session():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    init_db(eng)
    Session = sessionmaker(bind=eng, expire_on_commit=False)
    with Session() as s:
        yield s
    eng.dispose()


# --- 1. Disqualification guards & normalizers ------------------------------------------------


def test_debt_equity_rejects_capital_gearing_and_keeps_capitalisation_statement():
    assert is_disqualified_candidate(
        "financial.debt_equity",
        "Capital Gearing Ratio (A/B) 0.06 0.03 (0.21) (0.14)",
        extractor="llm:bedrock:qwen:rhp_chunk",
    )
    assert is_disqualified_candidate(
        "financial.debt_equity",
        "Net debt to equity ratio: 0.12",
        extractor="llm:bedrock:qwen:rhp_chunk",
    )
    assert is_disqualified_candidate(
        "financial.debt_equity",
        "Ratio: Total borrowings / Total equity (VIII = III / VI) 0.24",
        extractor="llm:bedrock:qwen:exhaustive",
    ) is None


def test_objects_capex_rejects_pure_ofs_and_historical_ppe():
    assert is_pure_ofs("Offer for Sale")
    assert not is_pure_ofs("Fresh Issue and Offer for Sale")
    assert is_disqualified_candidate(
        "objects.capex_amount",
        "Aggregate of additions to property, plant and equipment was ₹216.12 million",
        extractor="llm:bedrock:qwen:exhaustive",
        pure_ofs=False,
    )
    assert is_disqualified_candidate(
        "objects.capex_amount",
        "Capital expenditure of ₹50 crore from Net Proceeds",
        extractor="llm:bedrock:qwen:rhp_chunk",
        pure_ofs=True,
    )


def test_litigation_guard_rejects_bare_total_and_tax_subtotal():
    assert is_disqualified_candidate(
        "risk.outstanding_litigation_count", "Total\n6\n35.62", extractor="llm:bedrock:qwen:rhp_chunk"
    )
    assert is_disqualified_candidate(
        "risk.litigation_amount", "5.78", extractor="llm:bedrock:qwen:rhp_chunk"
    )
    assert is_disqualified_candidate(
        "risk.litigation_amount",
        "Direct tax 1 Indirect tax 5 Total 35.62",
        extractor="llm:bedrock:qwen:rhp_chunk",
    )
    assert is_disqualified_candidate(
        "risk.outstanding_litigation_count",
        "Summary of outstanding legal proceedings: Total 12 proceedings aggregating ₹45.00 million",
        extractor="llm:bedrock:qwen:rhp_chunk",
    ) is None


def test_value_normalizers_and_address_compatibility():
    assert normalise_extracted_value(
        "issuer.listing_exchanges",
        'BSE Limited ("BSE") and National Stock Exchange of India Limited ("NSE", the "Stock Exchanges")',
    ) == "BSE and NSE"
    assert normalise_extracted_value(
        "issue.brlms",
        "jm financial limited and iifl capital services limited (formerly known as iifl securities limited)",
    ) == "JM Financial Limited and IIFL Capital Services Limited"
    assert normalise_extracted_value("issue.registrar", "kfin technologies limited") == "KFin Technologies Limited"
    assert normalise_extracted_value("issuer.cin", "u26700ka2003plc033043") == "U26700KA2003PLC033043"
    assert normalise_extracted_value("issuer.industry", "defence electronics") == "Defence Electronics"

    full = "No.3 Chikkayellappa Tower-II, 1st C Main, Sarjapur Main Road, Jakkasandra Extension, Bengaluru 560 034, Karnataka, India"
    nopunct = "no.3 chikkayellappa tower-ii 1st c main, sarjapur main road jakkasandra extension, bengaluru 560 034 karnataka, india"
    short = "bangalore, india"
    assert addresses_compatible(full, nopunct)
    assert addresses_compatible(full, short)
    assert not addresses_compatible(full, "12 Nariman Point, Mumbai 400021, Maharashtra, India")


def test_parse_selling_shareholders_structured_table():
    raw = (
        "BY ARVIND KONDANGI LAKSHMIKUMAR, UP TO 580,000 EQUITY SHARES OF FACE VALUE OF ₹2 EACH "
        "AGGREGATING TO ₹[●] MILLION BY ANKIT KUMAR, UP TO 230,000 EQUITY SHARES OF FACE VALUE OF ₹2 EACH "
        "AGGREGATING TO ₹[●] MILLION BY CECILIA D’SOUZA (COLLECTIVELY REFERRED TO AS THE “PROMOTER SELLING SHAREHOLDERS”), "
        "UP TO 339,700 EQUITY SHARES OF FACE VALUE OF ₹2 EACH AGGREGATING TO ₹[●] MILLION BY VINIMAYA ADVISORY LLP "
        "(THE “PROMOTER GROUP SELLING SHAREHOLDER”), UP TO 4,998,100 EQUITY SHARES OF FACE VALUE OF ₹2 EACH "
        "BY CEAQ TECHNOLOGIES PRIVATE LIMITED (COLLECTIVELY, “INVESTOR SELLING SHAREHOLDERS”)"
    )
    rows = parse_selling_shareholders(raw)
    assert len(rows) == 5
    assert rows[0].name == "Arvind Kondangi Lakshmikumar"
    assert rows[1].name == "Ankit Kumar" and rows[1].shares == "580,000" and "Promoter" in rows[1].category
    assert rows[3].name == "Vinimaya Advisory LLP" and "Promoter Group" in rows[3].category
    assert rows[4].name == "Ceaq Technologies Private Limited" and "Investor" in rows[4].category


# --- 2. Chunk auto-split on truncation + field_ids filtering ---------------------------------


class _SplittingProvider:
    name = "mock"
    model = "qwen.qwen3-32b-v1:0"
    capabilities = Capabilities(local=False, max_input_tokens=24000, json_schema=False)

    def __init__(self):
        self.calls: list[int] = []

    def generate_json(self, system, prompt, schema, *, sensitive=False):
        page_count = prompt.count("[DOCUMENT ")
        self.calls.append(page_count)
        if page_count > 2:
            raise LLMError("bedrock answer was cut off at the output token limit")
        if "PAGE 3" in prompt:
            return {
                "items": [{
                    "field_id": "issue.registrar",
                    "period": "none",
                    "status": "found",
                    "value_as_written": "kfin technologies limited",
                    "scale": "none",
                    "page": 3,
                    "verbatim_quote": "Registrar: KFin Technologies Limited",
                }]
            }
        return {"items": []}


def test_chunk_extract_splits_on_truncation_and_filters_fields(mem_session):
    assert DEFAULT_CHUNK_PAGES == 5 and DEFAULT_OVERLAP_PAGES == 1
    case = Case(
        slug="split-demo", issuer_name="Split Demo Ltd",
        as_of=datetime(2026, 10, 17, 10, 0),
        lifecycle_stage=LifecycleStage.bidding, issue_profile=IssueProfile.mainboard,
    )
    mem_session.add(case)
    mem_session.flush()
    rhp = Document(
        case_id=case.id, doc_type=DocType.rhp, file_name="rhp.pdf", source_owner="sebi",
        confidentiality=Confidentiality.public, sha256="b" * 64, storage_path="rhp.pdf",
        parse_status=ParseStatus.parsed, hierarchy_rank=1,
    )
    mem_session.add(rhp)
    mem_session.flush()
    for pno in range(1, 5):
        txt = "Registrar: KFin Technologies Limited" if pno == 3 else f"RHP page {pno}"
        mem_session.add(Page(width_pt=595, height_pt=842, document_id=rhp.id, page_no=pno, text=txt))
    mem_session.commit()

    prov = _SplittingProvider()
    cands = extract_rhp_chunks(
        mem_session, case.id, prov, CATALOG, run_id="r1",
        chunk_size=4, overlap=1, max_workers=1, field_ids={"issue.registrar"},
    )
    assert prov.calls[0] == 4  # initial 4-page call hit truncation
    assert 2 in prov.calls  # automatically split into 2-page sub-chunks
    assert len(cands) == 1
    assert cands[0].field_id == "issue.registrar"
    assert cands[0].value == "KFin Technologies Limited"  # proper casing preserved


# --- 3. Post-RHP anchor authority & address non-conflict ------------------------------------


def test_post_rhp_anchor_filing_wins_over_rhp_statutory_floor(mem_session):
    assert is_post_rhp_authoritative("anchor.anchor_mf_share")
    assert not is_post_rhp_authoritative("financial.revenue_from_operations")

    case = Case(
        slug="anchor-demo", issuer_name="Anchor Demo Ltd",
        as_of=datetime(2026, 10, 17, 10, 0),
        lifecycle_stage=LifecycleStage.bidding, issue_profile=IssueProfile.mainboard,
    )
    mem_session.add(case)
    mem_session.flush()
    rhp = Document(
        case_id=case.id, doc_type=DocType.rhp, file_name="rhp.pdf", source_owner="sebi",
        confidentiality=Confidentiality.public, sha256="c" * 64, storage_path="rhp.pdf",
        parse_status=ParseStatus.parsed, hierarchy_rank=1,
    )
    anc = Document(
        case_id=case.id, doc_type=DocType.anchor_filing, file_name="anchor.pdf", source_owner="nse",
        confidentiality=Confidentiality.public, sha256="d" * 64, storage_path="anchor.pdf",
        parse_status=ParseStatus.parsed, hierarchy_rank=2,
    )
    mem_session.add_all([rhp, anc])
    mem_session.flush()
    mem_session.add_all([
        Page(width_pt=595, height_pt=842, document_id=rhp.id, page_no=9, text="33.33% shall be available for allocation to domestic Mutual Funds"),
        Page(width_pt=595, height_pt=842, document_id=anc.id, page_no=4, text="Domestic Mutual Funds share of Anchor Investor Portion: 57.72%"),
    ])
    mem_session.flush()
    mem_session.add_all([
        FieldCandidate(
            case_id=case.id, field_id="anchor.anchor_mf_share", period=None,
            extractor="llm:bedrock:qwen:exhaustive", run_id="r1", document_id=rhp.id,
            page_no=9, quote="33.33% shall be available for allocation to domestic Mutual Funds",
            value="33.33", unit=Unit.percent, scale="none", status="found",
        ),
        FieldCandidate(
            case_id=case.id, field_id="anchor.anchor_mf_share", period=None,
            extractor="rule:anchor_letter", run_id="r1", document_id=anc.id,
            page_no=4, quote="Domestic Mutual Funds share of Anchor Investor Portion: 57.72%",
            value="57.72", unit=Unit.percent, scale="none", status="found",
        ),
    ])
    mem_session.commit()

    fvs = {fv.field_id: fv for fv in build_field_values(mem_session, case.id, "r1", CATALOG)}
    assert fvs["anchor.anchor_mf_share"].value == "57.72"
    assert fvs["anchor.anchor_mf_share"].status in ("usable", "review")

    facts = {f.field_id: f for f in resolve_facts(mem_session, case.id, "r1", CATALOG, admissibility=load_admissibility(ROOT / "config" / "admissibility.yaml"))}
    assert facts["anchor.anchor_mf_share"].status != "CONFLICT"
    assert facts["anchor.anchor_mf_share"].value == "57.72"


# --- 4. Zero-blank, analysis-rich tabular IC note + note_verify ------------------------------


def test_zero_blank_tabular_ic_note_and_verification(tmp_path):
    note = Note(
        case_name="Demo Defence Limited",
        as_of=datetime(2026, 10, 17, 4, 30, tzinfo=timezone.utc),
        stage="bidding",
        analysis_id="test-analysis",
        version=1,
        synthetic=True,
        conclusion_line="PROCEED (test)",
        sections=[
            NoteSectionModel("Executive Summary", [
                NoteLine("EXTRACTED", "Issue type", "Offer for Sale"),
                NoteLine("EXTRACTED", "Total issue size at upper band", "[not available] – MISSING", exception=True),
                NoteLine("CALCULATED", "Total issue size at upper band (computed)", "₹852.09 Cr"),
                NoteLine("EXTRACTED", "Present issue", "Fresh issue: [not available] shares; offer for sale: 12,174,046 shares", exception=True),
                NoteLine("EXTRACTED", "CIN", "u26700ka2003plc033043", fact_ref="field:issuer.cin"),
                NoteLine("EXTRACTED", "Registrar to the offer", "kfin technologies limited", fact_ref="field:issue.registrar"),
            ]),
            NoteSectionModel("Issue Details", [
                NoteLine("EXTRACTED", "Allotment date", "21 Oct 2026"),
                NoteLine("EXTRACTED", "Offer for sale size", "[not available] – MISSING", exception=True),
                NoteLine("EXTRACTED", "Estimated issue expenses", "[not available] – MISSING", exception=True),
                NoteLine("EXTRACTED", "Selling shareholders",
                         "UP TO 580,000 EQUITY SHARES OF FACE VALUE OF ₹2 EACH BY ANKIT KUMAR (PROMOTER SELLING SHAREHOLDER)"),
            ]),
            NoteSectionModel("Anchor Assessment", [
                NoteLine("AI_NARRATIVE", None, FALLBACK_TEXT),
                NoteLine("EXTRACTED", "Anchor investor count", "43"),
                NoteLine("EXTRACTED", "Anchor book amount", "₹255.36 Cr"),
                NoteLine("EXTRACTED", "Anchor 50% lock-in end date", "[not available] – MISSING", exception=True),
                NoteLine("EXTRACTED", "Anchor remaining lock-in end date", "[not available] – MISSING", exception=True),
            ]),
            NoteSectionModel("Risks", [
                NoteLine("AI_NARRATIVE", None, FALLBACK_TEXT),
                NoteLine("EXTRACTED", "Top-10 customer concentration", "77.83%"),
                NoteLine("EXTRACTED", "Related party transactions", "[not available] – MISSING", exception=True),
            ]),
        ],
    )

    docx_p = tmp_path / "note.docx"
    pdf_p = tmp_path / "note.pdf"
    write_docx(note, docx_p)
    write_pdf(note, pdf_p)

    d = docx.Document(str(docx_p))
    docx_txt = " ".join([p.text for p in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells])
    pdf = fitz.open(str(pdf_p))
    pdf_txt = " ".join(page.get_text() for page in pdf)

    for txt in (docx_txt, pdf_txt):
        assert "[not available]" not in txt.lower()
        assert "MISSING" not in txt
        assert "CONFLICT" not in txt
        assert FALLBACK_TEXT not in txt
        assert "Commentary 1" not in txt
        assert "U26700KA2003PLC033043" in txt
        assert "KFin Technologies Limited" in txt
        assert "20 Nov 2026" in txt  # allotment + 30 days
        assert "19 Jan 2027" in txt  # allotment + 90 days
        assert "100% Offer for Sale" in txt
        assert "Ankit Kumar" in txt
        assert "43 institutional investors" in txt

    rep = verify_rendered_note(note, docx_path=docx_p, pdf_path=pdf_p)
    assert rep.ok is True
    assert rep.unverified_leaks == 0
    assert rep.source_clutter_hits == 0
    assert rep.unlabelled_estimates == 0
