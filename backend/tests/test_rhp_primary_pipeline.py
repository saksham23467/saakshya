"""Tests for the 4-step RHP-primary chunked extraction, exhaustive search, reconciliation,
post-render note verification, and expanded evaluation answer keys (100% offline)."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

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
    admissible_documents,
    build_rhp_chunks,
    extract_rhp_chunks,
)
from saakshya.extract.exhaustive_search import exhaustive_second_pass
from saakshya.groundtruth import load_ground_truth
from saakshya.index.page_index import PageIndex
from saakshya.llm.base import Capabilities, ResidencyError
from saakshya.models import Case, Document, FieldCandidate, FieldValue, Page
from saakshya.render.note import Note, NoteLine, NoteSectionModel, write_docx, write_pdf
from saakshya.render.note_verify import verify_rendered_note
from saakshya.verify.reconcile import compute_rhp_provenance, enforce_rhp_primary
from saakshya.verify.score import build_field_values

ROOT = Path(__file__).resolve().parents[2]
CATALOG = load_field_catalog(
    ROOT / "config" / "field_catalog.yaml", ROOT / "config" / "rhp_sections.yaml"
)


class _MockProvider:
    name = "mock"
    model = "qwen.qwen3-32b-v1:0"
    capabilities = Capabilities(local=False, max_input_tokens=24000, json_schema=False)

    def __init__(self, responses):
        self._responses = responses
        self.calls = 0

    def generate_json(self, system, prompt, schema, *, sensitive=False):
        self.calls += 1
        if callable(self._responses):
            return self._responses(prompt)
        return self._responses


@pytest.fixture()
def mem_session():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    init_db(eng)
    Session = sessionmaker(bind=eng, expire_on_commit=False)
    with Session() as s:
        yield s
    eng.dispose()


# --- 1. Overlapping RHP chunks & threaded extraction -----------------------------------------


def test_build_rhp_chunks_covers_cover_pages_and_overlaps():
    chunks = build_rhp_chunks(20, chunk_size=8, overlap=2)
    assert chunks[0] == (1, 8)  # cover pages included
    assert chunks == [(1, 8), (7, 14), (13, 20)]
    # Clamps chunk_size to [5, 10]
    small = build_rhp_chunks(12, chunk_size=2, overlap=1)
    assert small[0] == (1, 4)
    large = build_rhp_chunks(25, chunk_size=30, overlap=2)
    assert large[0] == (1, 10)


def test_extract_rhp_chunks_threaded_with_unit_conversion(mem_session):
    case = Case(slug="demo", issuer_name="Demo Ltd", as_of=datetime(2026, 10, 17, 10, 0), lifecycle_stage=LifecycleStage.bidding,
                issue_profile=IssueProfile.mainboard)
    mem_session.add(case)
    mem_session.flush()
    rhp = Document(case_id=case.id, doc_type=DocType.rhp, file_name="rhp.pdf", source_owner="sebi",
                   confidentiality=Confidentiality.public, sha256="a" * 64, storage_path="rhp.pdf",
                   parse_status=ParseStatus.parsed, hierarchy_rank=1)
    mem_session.add(rhp)
    mem_session.flush()
    for pno in range(1, 13):
        txt = "(₹ in millions)\nRevenue from operations 3,626.48" if pno == 10 else f"Cover page {pno} Demo Ltd"
        mem_session.add(Page(document_id=rhp.id, page_no=pno, width_pt=612, height_pt=792,
                             text=txt, words_json="[]", is_scanned=False))
    mem_session.commit()

    def respond(prompt: str):
        if "PAGE 10" in prompt:
            return {"items": [{
                "field_id": "financial.revenue_from_operations",
                "period": "FY2026",
                "status": "found",
                "value_as_written": "3,626.48",
                "scale": "none",  # tests deterministic detect_unit_header million -> crore
                "page": 10,
                "verbatim_quote": "Revenue from operations 3,626.48",
            }]}
        return {"items": []}

    prov = _MockProvider(respond)
    cands = extract_rhp_chunks(
        mem_session, case.id, prov, CATALOG, run_id="r1", chunk_size=6, overlap=2, max_workers=4,
        periods=["FY2026"], config_dir=ROOT / "config",
    )
    assert prov.calls == 3  # (1,6), (5,10), (9,12)
    rev = [c for c in cands if c.field_id == "financial.revenue_from_operations"]
    assert len(rev) >= 1
    assert rev[0].value == "362.648"
    assert rev[0].scale == "million"
    assert rev[0].page_no == 10


def test_extract_rhp_chunks_refuses_confidential_doc_on_non_local(mem_session):
    case = Case(slug="conf", issuer_name="Conf Ltd", as_of=datetime(2026, 10, 17, 10, 0), lifecycle_stage=LifecycleStage.bidding,
                issue_profile=IssueProfile.mainboard)
    mem_session.add(case)
    mem_session.flush()
    rhp = Document(case_id=case.id, doc_type=DocType.rhp, file_name="rhp.pdf", source_owner="bank",
                   confidentiality=Confidentiality.confidential, sha256="b" * 64, storage_path="rhp.pdf",
                   parse_status=ParseStatus.parsed, hierarchy_rank=1)
    mem_session.add(rhp)
    mem_session.flush()
    mem_session.add(Page(document_id=rhp.id, page_no=1, width_pt=612, height_pt=792,
                         text="Secret", words_json="[]", is_scanned=False))
    mem_session.commit()
    with pytest.raises(ResidencyError):
        extract_rhp_chunks(mem_session, case.id, _MockProvider({"items": []}), CATALOG,
                           run_id="r1", config_dir=ROOT / "config")


def test_admissible_documents_respects_stage_and_as_of(mem_session):
    case = Case(slug="adm", issuer_name="Adm Ltd", as_of=datetime(2026, 10, 17, 10, 0), lifecycle_stage=LifecycleStage.pre_anchor,
                issue_profile=IssueProfile.mainboard)
    mem_session.add(case)
    mem_session.flush()
    d_rhp = Document(case_id=case.id, doc_type=DocType.rhp, file_name="rhp.pdf", source_owner="sebi",
                     confidentiality=Confidentiality.public, sha256="1" * 64, storage_path="a",
                     parse_status=ParseStatus.parsed, hierarchy_rank=1)
    d_anc = Document(case_id=case.id, doc_type=DocType.anchor_filing, file_name="anc.pdf", source_owner="sebi",
                     confidentiality=Confidentiality.public, sha256="2" * 64, storage_path="b",
                     parse_status=ParseStatus.parsed, hierarchy_rank=3)
    mem_session.add_all([d_rhp, d_anc])
    mem_session.commit()
    docs = admissible_documents(mem_session, case.id, config_dir=ROOT / "config")
    assert [d.doc_type for d in docs] == [DocType.rhp]  # anchor_filing excluded at pre_anchor


def test_admissible_documents_handles_plain_date_vs_datetime(mem_session):
    """doc_date is a plain date while case.as_of is a datetime; compare by calendar day."""
    case = Case(
        slug="adm-date",
        issuer_name="Adm Date Ltd",
        as_of=datetime(2025, 10, 7, 4, 30),
        lifecycle_stage=LifecycleStage.bidding,
        issue_profile=IssueProfile.mainboard,
    )
    mem_session.add(case)
    mem_session.flush()
    d_before = Document(
        case_id=case.id, doc_type=DocType.rhp, file_name="rhp.pdf", source_owner="sebi",
        confidentiality=Confidentiality.public, sha256="a" * 64, storage_path="a",
        parse_status=ParseStatus.parsed, hierarchy_rank=1, doc_date=date(2025, 9, 26),
    )
    d_after = Document(
        case_id=case.id, doc_type=DocType.exchange_filing, file_name="post.pdf", source_owner="nse",
        confidentiality=Confidentiality.public, sha256="b" * 64, storage_path="b",
        parse_status=ParseStatus.parsed, hierarchy_rank=2, doc_date=date(2025, 10, 10),
    )
    mem_session.add_all([d_before, d_after])
    mem_session.commit()
    docs = admissible_documents(mem_session, case.id, config_dir=ROOT / "config")
    assert [d.file_name for d in docs] == ["rhp.pdf"]


# --- 2. Exhaustive second pass & explicit undisclosed / N/A reasons --------------------------


def test_exhaustive_second_pass_records_na_and_undisclosed_reasons(mem_session):
    case = Case(slug="nbfc", issuer_name="NBFC Ltd", as_of=datetime(2026, 10, 17, 10, 0), lifecycle_stage=LifecycleStage.pre_anchor,
                issue_profile=IssueProfile.mainboard)
    mem_session.add(case)
    mem_session.flush()
    rhp = Document(case_id=case.id, doc_type=DocType.rhp, file_name="rhp.pdf", source_owner="sebi",
                   confidentiality=Confidentiality.public, sha256="c" * 64, storage_path="rhp.pdf",
                   parse_status=ParseStatus.parsed, hierarchy_rank=1)
    mem_session.add(rhp)
    mem_session.flush()
    mem_session.add(Page(
        document_id=rhp.id, page_no=1, width_pt=612, height_pt=792,
        text="Non-Banking Financial Company NBFC Division III Interest Income Subordinated Liabilities",
        words_json="[]", is_scanned=False,
    ))
    mem_session.commit()
    idx = PageIndex.build(mem_session, case.id)
    _cands, disps = exhaustive_second_pass(
        mem_session, case.id, None, CATALOG, idx, "r1",
        [("financial.ebitda", "FY2025"), ("market.gmp", None), ("issuer.cin", None)],
        schedule="nbfc_div3", config_dir=ROOT / "config",
    )
    by_id = {d.field_id: d for d in disps}
    assert by_id["financial.ebitda"].disposition == "not_applicable"
    assert "nbfc_div3" in by_id["financial.ebitda"].reason
    assert by_id["market.gmp"].disposition == "not_applicable"
    assert "pre_anchor" in by_id["market.gmp"].reason
    assert by_id["issuer.cin"].disposition == "undisclosed"
    assert "exhaustive search" in by_id["issuer.cin"].reason.lower()


# --- 3. RHP-primary disagreement protection & provenance reporting ---------------------------


def test_non_rhp_cannot_silently_override_rhp_and_triggers_review(mem_session):
    case = Case(slug="rhp1", issuer_name="RHP Primary Ltd", as_of=datetime(2026, 10, 17, 10, 0), lifecycle_stage=LifecycleStage.bidding,
                issue_profile=IssueProfile.mainboard)
    mem_session.add(case)
    mem_session.flush()
    rhp = Document(case_id=case.id, doc_type=DocType.rhp, file_name="rhp.pdf", source_owner="sebi",
                   confidentiality=Confidentiality.public, sha256="d" * 64, storage_path="rhp.pdf",
                   parse_status=ParseStatus.parsed, hierarchy_rank=1)
    pba = Document(case_id=case.id, doc_type=DocType.price_band_ad, file_name="pba.pdf", source_owner="sebi",
                   confidentiality=Confidentiality.public, sha256="e" * 64, storage_path="pba.pdf",
                   parse_status=ParseStatus.parsed, hierarchy_rank=2)
    mem_session.add_all([rhp, pba])
    mem_session.flush()
    mem_session.add(Page(document_id=rhp.id, page_no=1, width_pt=612, height_pt=792,
                         text="Corporate Identity Number: U26700KA2003PLC033043", words_json="[]", is_scanned=False))
    mem_session.add(Page(document_id=pba.id, page_no=1, width_pt=612, height_pt=792,
                         text="Corporate Identity Number: U26700KA2003PLC099999", words_json="[]", is_scanned=False))
    mem_session.add(FieldCandidate(
        case_id=case.id, field_id="issuer.cin", period=None, extractor="llm:bedrock:qwen",
        run_id="r1", document_id=rhp.id, page_no=1, quote="Corporate Identity Number: U26700KA2003PLC033043",
        value="U26700KA2003PLC033043", unit=Unit.text, scale="none", status="found",
    ))
    # Even a rule extractor on a non-RHP doc must NOT silently override RHP
    mem_session.add(FieldCandidate(
        case_id=case.id, field_id="issuer.cin", period=None, extractor="rule:cover",
        run_id="r1", document_id=pba.id, page_no=1, quote="Corporate Identity Number: U26700KA2003PLC099999",
        value="U26700KA2003PLC099999", unit=Unit.text, scale="none", status="found",
    ))
    mem_session.commit()

    vals = build_field_values(mem_session, case.id, "r1", CATALOG)
    fv = next(v for v in vals if v.field_id == "issuer.cin")
    assert fv.value == "U26700KA2003PLC033043"  # RHP kept primary
    assert fv.status == "review"   # conflict sent for review
    assert "RHP primary kept" in fv.gates_json

    prov = compute_rhp_provenance(mem_session, case.id, "r1")
    assert prov.rhp_count == 1
    assert prov.found_values == 1
    assert prov.rhp_share_pct == 100.0


# --- 4. Post-render note verification --------------------------------------------------------


def test_verify_rendered_note_passes_clean_note_and_catches_clutter(tmp_path):
    note = Note(
        case_name="Demo IPO Limited",
        as_of=datetime(2026, 10, 17, 10, 0, tzinfo=timezone.utc),
        stage="bidding",
        analysis_id="a1",
        version=1,
        sections=[
            NoteSectionModel("Executive Summary", [
                NoteLine("EXTRACTED", "Legal name of issuer", "Demo IPO Limited", ()),
                NoteLine("CALCULATED", "P/E at upper band", "78.83x", ()),
            ]),
        ],
        synthetic=True,
        conclusion_line="Policy screen: PASS",
    )
    docx_p = tmp_path / "note.docx"
    pdf_p = tmp_path / "note.pdf"
    write_docx(note, docx_p)
    write_pdf(note, pdf_p)
    rep = verify_rendered_note(note, docx_path=docx_p, pdf_path=pdf_p)
    assert rep.ok
    assert rep.checked_values == 2
    assert rep.verified_in_docx == 2
    assert rep.verified_in_pdf == 2
    assert rep.source_clutter_hits == 0


# --- 5. Ground truth expansion integrity & zero leakage into extraction ----------------------


def test_expanded_answer_keys_valid_and_originals_preserved():
    orig_tonbo = load_ground_truth(ROOT / "data/cases/tonbo/ground_truth.yaml", "tonbo")
    orig_tata = load_ground_truth(ROOT / "data/cases/tatacapital/ground_truth.yaml", "tatacapital")
    assert len(orig_tonbo.entries) == 152
    assert len(orig_tata.entries) == 175

    exp_tonbo = load_ground_truth(ROOT / "data/eval_answer_keys/tonbo_expanded.yaml", "tonbo")
    exp_tata = load_ground_truth(ROOT / "data/eval_answer_keys/tatacapital_expanded.yaml", "tatacapital")
    exp_lg = load_ground_truth(ROOT / "data/eval_answer_keys/lgelectronics_expanded.yaml", "lgelectronics")
    assert len(exp_tonbo.entries) > 152
    assert len(exp_tata.entries) > 175
    assert len(exp_lg.entries) >= 80
    # Newly added LG entries are explicitly marked not human-verified
    assert len(exp_lg.scorable()) == 0


def test_ground_truth_never_leaks_into_extraction_or_pipeline():
    for sub in ("extract", "pipeline", "verify", "render"):
        for py in (ROOT / "backend/saakshya" / sub).glob("*.py"):
            txt = py.read_text(encoding="utf-8")
            assert "ground_truth" not in txt, f"ground_truth referenced in {py}"
            assert "groundtruth" not in txt, f"groundtruth referenced in {py}"
            assert "eval_answer_keys" not in txt, f"eval_answer_keys referenced in {py}"
