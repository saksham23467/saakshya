"""Provisional web values: tentative allotment / listing dates, registrar and estimated market cap /
issue size read from saved Chittorgarh, InvestorGain and NSE pages, only as a fallback, only from
the allow-listed hosts, never above REVIEW, and always printed with a plain qualifier in the IC note.
No LLM, no network (the fixtures are text of the real pages)."""

import json
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pymupdf as fitz
import pytest
from docx import Document as Docx
from sqlalchemy import select

from saakshya.analyse.facts import resolve_facts
from saakshya.db import utc_now
from saakshya.domain import Confidentiality, DocType, IssueProfile, LifecycleStage, ParseStatus
from saakshya.extract.market_web import _PEER_HOSTS, market_web
from saakshya.models import Case, Document, FieldCandidate, Page
from saakshya.verify.provisional import (
    LABELS,
    PROVISIONAL_FIELDS,
    provisional_kind,
    provisional_label,
    provisional_reason,
)
from saakshya.verify.score import build_field_values, choose, classify, score_candidates
from tests.test_facts import RULES
from tests.test_note import lines, make
from tests.test_policy_engine import CATALOG
from tests.test_working import analysis, facts_for

FX = Path(__file__).parent / "fixtures"
CH_PRINT = (FX / "chittorgarh_tonbo_prelisting_print.txt").read_text()  # PDF print, before listing
CH_HTML = (FX / "chittorgarh_tonbo_html_text.txt").read_text()  # saved page, after listing
IG = (FX / "investorgain_tonbo_estimates.txt").read_text()
CH_URL = "https://www.chittorgarh.com/ipo/tonbo-imaging-india-ipo/3215/"
IG_URL = "https://www.investorgain.com/ipo/tonbo-imaging-india-ipo/2369/"
ARCHIVED = "https://web.archive.org/web/20261019084924/" + CH_URL

ALLOT, LISTING, REGISTRAR = "issue.allotment_date", "issue.listing_date", "issue.registrar"
MCAP, SIZE = "issue.market_capitalisation_at_upper", "issue.total_issue_size_at_upper"
RUN = "run1"


@pytest.fixture
def case(session):
    c = Case(slug="t", issuer_name="Tonbo Imaging India Limited", issue_profile=IssueProfile.mainboard,
             lifecycle_stage=LifecycleStage.bidding, as_of=utc_now() + timedelta(hours=1))  # fmt: skip
    session.add(c)
    session.commit()
    return c


def _doc(session, case, pages, *, doc_type=DocType.market_snapshot, path="snapshot.html", url=None, rank=5):
    d = Document(
        case_id=case.id, doc_type=doc_type, file_name=Path(path).name, source_owner="x",
        confidentiality=Confidentiality.public, sha256="0" * 64, storage_path=path,
        parse_status=ParseStatus.parsed, source_url=url, hierarchy_rank=rank,
        retrieved_at=utc_now() if url else None,
    )  # fmt: skip
    session.add(d)
    session.flush()
    for i, text in enumerate(pages, 1):
        session.add(Page(document_id=d.id, page_no=i, width_pt=612, height_pt=792, text=text, words_json="[]"))
    session.commit()
    return d


def _snap(session, case, text, url=CH_URL, path="snapshot.html"):
    return _doc(session, case, [text], path=path, url=url)


def _read(session, case, doc):
    cands = market_web(session, case.id, doc, catalog=CATALOG, run_id=RUN)
    return {c.field_id: c for c in cands if c.field_id in PROVISIONAL_FIELDS}


def _rhp(session, case, text="Offer document"):
    return _doc(session, case, [text], doc_type=DocType.rhp, path="rhp.pdf", rank=1)


def _official(session, case, rhp, fid, value, quote, extractor="rule:offer_dates"):
    spec = CATALOG.get(fid)
    c = FieldCandidate(case_id=case.id, field_id=fid, period=None, value=value, unit=spec.unit, scale="none",
                       document_id=rhp.id, page_no=1, quote=quote, extractor=extractor, status="found",
                       run_id=RUN)  # fmt: skip
    session.add(c)
    session.commit()
    return c


def _store(session, cands):
    session.add_all(cands)
    session.commit()


def _values(session, case):
    return {v.field_id: v for v in build_field_values(session, case.id, RUN, CATALOG)}


def _facts(session, case):
    return {f.field_id: f for f in resolve_facts(session, case.id, RUN, CATALOG, admissibility=RULES)}


# --- parsing the three allow-listed sites ------------------------------------------------------


def test_chittorgarh_pre_listing_print_gives_tentative_dates_registrar_and_market_cap(session, case):
    snap = _snap(session, case, CH_PRINT, url=ARCHIVED, path="chittorgarh_ipo_20261019084924.pdf")
    got = _read(session, case, snap)
    assert {k: v.value for k, v in got.items()} == {
        ALLOT: "2026-10-21", LISTING: "2026-10-23", REGISTRAR: "Kfin Technologies Ltd.", MCAP: "4009.75",
    }
    assert all(c.extractor == "rule:market_web" and c.document_id == snap.id for c in got.values())
    # the other market fields of a PDF print are left to the LLM extractor, as before
    all_cands = market_web(session, case.id, snap, catalog=CATALOG, run_id=RUN)
    assert {c.field_id for c in all_cands} <= set(PROVISIONAL_FIELDS)
    # a tentative date's quote says where the page printed it
    assert "Oct 21, 2026" in got[ALLOT].quote and "Registrar" in got[REGISTRAR].quote


def test_chittorgarh_html_page(session, case):
    got = _read(session, case, _snap(session, case, CH_HTML))
    assert got[ALLOT].value == "2026-10-21" and got[LISTING].value == "2026-10-23"
    assert got[REGISTRAR].value == "KFin Technologies Ltd."
    # "Market Cap at Offer Price", not the listing-day closing market cap printed higher up
    assert got[MCAP].value == "4009.75" and "6,493.79" not in got[MCAP].quote
    assert got[SIZE].value == "852.09" and got[SIZE].scale == "crore"


def test_investorgain_page(session, case):
    got = _read(session, case, _snap(session, case, IG, url=IG_URL))
    assert {k: v.value for k, v in got.items()} == {
        ALLOT: "2026-10-21", LISTING: "2026-10-23", REGISTRAR: "KFin Technologies Ltd.",
        MCAP: "4009.75", SIZE: "852.18",
    }  # fmt: skip
    assert "Basis of Allotment" in got[ALLOT].quote and got[MCAP].scale == "crore"


@pytest.mark.parametrize(
    ("text", "field", "value"),
    [
        ("Basis of Allotment 21st Oct 2026", ALLOT, "2026-10-21"),
        ("Allotment Wed, 21 Oct 2026 Completed", ALLOT, "2026-10-21"),
        ("IPO Timetable (Tentative) AllotmentWed, Oct 21, 2026 RefundThu, Oct 22, 2026", ALLOT, "2026-10-21"),
        ("Basis of Allotment | Mon, October 19th, 2026", ALLOT, "2026-10-19"),
        ("the finalization of Basis of Allotment for X IPO will be done on Wednesday, October 21, 2026", ALLOT, "2026-10-21"),
        ("Listing Date Fri, Oct 23, 2026T Face Value", LISTING, "2026-10-23"),
        ("Listing on BSE, NSE 23rd Oct 2026", LISTING, "2026-10-23"),
        ("Listing on NSE 3rd Nov 2026", LISTING, "2026-11-03"),
        ("tentative date of listing is Fri, Oct 23, 2026", LISTING, "2026-10-23"),
        ("IPO Registrar Link Intime India Private Limited 022-4918 6270", REGISTRAR, "Link Intime India Private Limited"),
        ("IPO Registrar MUFG Intime India Pvt. Ltd. Visit Website", REGISTRAR, "MUFG Intime India Pvt. Ltd."),
        ("Registrar | Bigshare Services Pvt. Ltd. Lead Managers | X", REGISTRAR, "Bigshare Services Pvt. Ltd."),
        ("Market Cap | ₹ 1,234.50 Cr. on Offer Price", None, None),  # needs the full InvestorGain row
        ("Promoter Holding | 70 % | 55 % Market Cap | ₹ 1234.50 Cr.", MCAP, "1234.5"),
        ("Market Cap* ₹1,234.50 Cr * on Offer Price", MCAP, "1234.5"),
        ("Issue Size | ₹852.18 Cr Offer for Sale", SIZE, "852.18"),
    ],
)  # fmt: skip
def test_label_forms(session, case, text, field, value):
    got = _read(session, case, _snap(session, case, text))
    if field is None:
        assert got == {}
    else:
        assert got[field].value == value and got[field].status == "found"


@pytest.mark.parametrize(
    "text",
    [
        "Allotment 31 Feb 2026",  # not a date
        "Listing Day Closing Price 1,160.00",
        "Market Cap ₹6,493.79 Cr on Listing Day Closing Price",  # the listing-day cap is not the offer-price cap
        "Issue Expenses Registrar Comments Tonbo Imaging India IPO Details IPO Listing At | BSE, NSE",
        "IPO Registrar - List of Issues Managed Registrar- No.of IPOs Managed Ltd.",
        "Fees payable to the Registrar to the Offer | 3.65",
    ],
)
def test_noise_is_not_read(session, case, text):
    assert _read(session, case, _snap(session, case, text)) == {}


def test_two_readings_of_one_date_emit_nothing(session, case):
    text = "Basis of Allotment 21st Oct 2026 ... Allotment Wed, 22 Oct 2026"
    assert ALLOT not in _read(session, case, _snap(session, case, text))


def test_refund_and_credit_dates_have_no_field_to_fill():
    # only the basis-of-allotment date (alias of Allotment date) and the listing date are mapped
    assert not [s.id for s in CATALOG.fields if "refund" in s.id or "demat" in s.id]
    assert "Basis of Allotment" in CATALOG.get(ALLOT).aliases


# --- allow-list: no other domain is ever read -----------------------------------------------------


def test_only_the_bank_sites_are_read():
    assert _PEER_HOSTS == ("investorgain.com", "chittorgarh.com", "nseindia.com", "nseindia.in")


@pytest.mark.parametrize(
    "url",
    [
        "https://www.moneycontrol.com/ipo/tonbo",
        "https://evil.example/chittorgarh.com/ipo/x",
        "https://chittorgarh.com.evil.example/ipo/x",
        "https://notinvestorgain.com/ipo/x",
        "https://web.archive.org/web/2026/https://www.ipoplatform.com/x",
        "https://web.archive.org/web/2026/https://evil.example/?u=https://www.chittorgarh.com/x",
        None,
    ],
)
@pytest.mark.parametrize("path", ["snapshot.html", "snapshot.pdf"])
def test_non_allow_listed_pages_give_no_provisional_value(session, case, url, path):
    text = "\n".join([CH_PRINT, CH_HTML, IG])
    doc = _doc(session, case, [text], path=path, url=url)
    assert _read(session, case, doc) == {}


@pytest.mark.parametrize(
    "url",
    ["https://www.nseindia.com/ipo", "https://www.nseindia.in/ipo", "https://chittorgarh.com/x", IG_URL, ARCHIVED],
)
def test_allow_listed_pages_are_read(session, case, url):
    assert set(_read(session, case, _snap(session, case, IG, url=url))) == set(PROVISIONAL_FIELDS)


# --- never overwrite or contradict an official value -----------------------------------------------


def test_rhp_value_is_never_overwritten_or_contradicted(session, case):
    rhp = _rhp(session, case, "Basis of Allotment on October 20, 2026 Registrar to the Offer MUFG Intime India Private Limited")
    session.add(Page(document_id=rhp.id, page_no=2, width_pt=1, height_pt=1, text="Listing: October 22, 2026", words_json="[]"))
    off = {
        ALLOT: _official(session, case, rhp, ALLOT, "2026-10-20", "Basis of Allotment on October 20, 2026"),
        REGISTRAR: _official(session, case, rhp, REGISTRAR, "MUFG Intime India Private Limited",
                             "Registrar to the Offer MUFG Intime India Private Limited"),
    }  # fmt: skip
    before = _values(session, case)
    f_before = _facts(session, case)
    _store(session, list(market_web(session, case.id, _snap(session, case, IG, url=IG_URL), catalog=CATALOG, run_id=RUN)))
    after, f_after = _values(session, case), _facts(session, case)
    for fid, c in off.items():
        assert after[fid].candidate_id == c.id and after[fid].value == c.value  # the RHP's own value
        assert (after[fid].status, after[fid].gates_passed) == (before[fid].status, before[fid].gates_passed)
        assert (f_after[fid].status, f_after[fid].value, f_after[fid].gates_passed) == (
            f_before[fid].status, c.value, f_before[fid].gates_passed)  # fmt: skip
        assert f_after[fid].status != "CONFLICT" and provisional_label(f_after[fid].reasons) is None
        assert not f_after[fid].alternatives  # the web value is not even offered as an alternative
    # the web values nobody else gave are still filled, provisionally
    assert after[MCAP].status == "review" and after[LISTING].status == "review"


def test_web_value_does_not_vote_in_gates_4_and_5_for_an_official_one(session, case):
    rhp = _rhp(session, case, "Basis of Allotment on October 20, 2026")
    off = _official(session, case, rhp, ALLOT, "2026-10-20", "Basis of Allotment on October 20, 2026")
    _store(session, list(market_web(session, case.id, _snap(session, case, IG, url=IG_URL), catalog=CATALOG, run_id=RUN)))
    groups = score_candidates(session, case.id, RUN, CATALOG)
    group = groups[(ALLOT, None)]
    assert [s.candidate.id for s in group] == [off.id]  # the disagreeing web candidate is set aside
    g5 = next(r for r in group[0].results if r.gate == 5)
    assert g5.result == "n/a" and g5.detail == "no other candidate"  # not "disagrees with ..."


def test_web_value_agreeing_with_the_rhp_does_not_vouch_for_it(session, case):
    rhp = _rhp(session, case, "Basis of Allotment on October 21, 2026")
    _official(session, case, rhp, ALLOT, "2026-10-21", "Basis of Allotment on October 21, 2026")
    _store(session, list(market_web(session, case.id, _snap(session, case, IG, url=IG_URL), catalog=CATALOG, run_id=RUN)))
    best = choose(score_candidates(session, case.id, RUN, CATALOG)[(ALLOT, None)])
    assert best.provisional is None and best.candidate.document_id == rhp.id
    assert next(r for r in best.results if r.gate == 5).result == "n/a"


def test_web_value_is_the_fallback_only_when_the_rhp_read_is_not_evidenced(session, case):
    rhp = _rhp(session, case, "Basis of Allotment on October 20, 2026")
    # an RHP read whose quote does not hold its value fails gate 2: nothing evidenced from the RHP
    _official(session, case, rhp, ALLOT, "2026-10-20", "Basis of Allotment as set out in this document")
    _store(session, list(market_web(session, case.id, _snap(session, case, IG, url=IG_URL), catalog=CATALOG, run_id=RUN)))
    v = _values(session, case)[ALLOT]
    assert v.value == "2026-10-21" and v.status == "review"


# --- estimates stay REVIEW, never usable ---------------------------------------------------------


def test_web_only_values_are_review_never_usable(session, case):
    _store(session, list(market_web(session, case.id, _snap(session, case, IG, url=IG_URL), catalog=CATALOG, run_id=RUN)))
    vals = _values(session, case)
    for fid in PROVISIONAL_FIELDS:
        v = vals[fid]
        assert v.value is not None and v.status == "review", fid
        assert v.gates_passed >= 4
    # all five gates passed for a date and a registrar read straight from the page, and it is still
    # only a review value: the cap, not the gate count, keeps a web value out of "usable"
    assert vals[ALLOT].gates_passed == 5 and vals[REGISTRAR].gates_passed == 5
    facts = _facts(session, case)
    want = {ALLOT: "tentative, web", LISTING: "tentative, web", REGISTRAR: "web, unverified",
            MCAP: "est., unverified", SIZE: "est., unverified"}  # fmt: skip
    for fid, label in want.items():
        f = facts[fid]
        assert f.status == "REVIEW" and f.value is not None and f.suggested_candidate_id == f.candidate_id
        assert provisional_label(f.reasons) == label
        assert any("not an audited RHP figure" in r for r in f.reasons)


def test_an_llm_read_of_a_snapshot_is_provisional_too(session, case):
    snap = _snap(session, case, "Kfin Technologies Ltd. is the registrar of the issue", path="snap.pdf", url=ARCHIVED)
    spec = CATALOG.get(REGISTRAR)
    c = FieldCandidate(case_id=case.id, field_id=REGISTRAR, value="Kfin Technologies Ltd.", unit=spec.unit,
                       scale="none", document_id=snap.id, page_no=1,
                       quote="Kfin Technologies Ltd. is the registrar of the issue",
                       extractor="llm:gemini:x", status="found", run_id=RUN)  # fmt: skip
    _store(session, [c])
    assert _values(session, case)[REGISTRAR].status == "review"
    assert _facts(session, case)[REGISTRAR].status == "REVIEW"


def test_provisional_kind_follows_the_document_not_the_extractor():
    assert provisional_kind(ALLOT, DocType.rhp) is None  # an RHP date is an RHP fact
    assert provisional_kind(ALLOT, DocType.exchange_filing) is None
    assert provisional_kind(ALLOT, DocType.market_snapshot) == "tentative"
    assert provisional_kind(LISTING, DocType.market_snapshot, "Listed on Fri, 23 Oct 2026") == "web"
    assert provisional_kind(MCAP, "market_snapshot") == "estimate"
    assert provisional_kind("issue.price_band_upper", DocType.market_snapshot) is None
    assert provisional_label([provisional_reason("estimate"), "x"]) == LABELS["estimate"]
    assert provisional_label(["2 of 5 gates passed"]) is None


# --- the IC note: PDF, DOCX and JSON ---------------------------------------------------------------


def _note(*, official=()):
    over = {(ALLOT, None): "2026-10-21", (LISTING, None): "2026-10-23", (REGISTRAR, None): "KFin Technologies Ltd.",
            (MCAP, None): "4009.75", (SIZE, None): "852.18"}  # fmt: skip
    facts = facts_for(over)
    kinds = {ALLOT: "tentative", LISTING: "tentative", REGISTRAR: "web", MCAP: "estimate", SIZE: "estimate"}
    out = []
    for f in facts:
        if f.field_id in kinds and f.field_id not in official:
            f = replace(f, status="REVIEW", reasons=(provisional_reason(kinds[f.field_id]),))
        out.append(f)
    return make(analysis(out))


def _line(note, label):
    return next(ln for s in note.sections for ln in s.lines if ln.label == label)


def test_ic_note_marks_each_provisional_value():
    n = _note()
    text = {lab: _line(n, lab).text for lab in
            ("Allotment date", "Listing date", "Registrar to the offer", "Total issue size at upper band")}  # fmt: skip
    assert text["Allotment date"] == "21 Oct 2026 (tentative, web)"
    assert text["Listing date"] == "23 Oct 2026 (tentative, web)"
    assert text["Registrar to the offer"] == "KFin Technologies Ltd. (web, unverified)"
    assert text["Total issue size at upper band"].endswith("(est., unverified)")
    # the market cap at the offer price is not a line of the note (it prints the computed metric)
    for lab in text:
        assert "under review" not in text[lab] and _line(n, lab).exception  # still flagged for a person


def test_official_values_and_ordinary_review_values_are_unchanged():
    n = _note(official={REGISTRAR, MCAP})
    assert _line(n, "Registrar to the offer").text == "KFin Technologies Ltd."
    assert not _line(n, "Registrar to the offer").exception
    # a REVIEW fact with no web provenance still says "under review"
    facts = [replace(f, status="REVIEW") if f.field_id == REGISTRAR else f
             for f in facts_for({(REGISTRAR, None): "KFin Technologies Ltd."})]  # fmt: skip
    assert _line(make(analysis(facts)), "Registrar to the offer").text.endswith("(under review)")


def test_provisional_qualifier_in_json_docx_and_pdf_without_footnotes(tmp_path):
    from saakshya.render.note import write_docx, write_json, write_pdf

    n = _note()
    write_json(n, tmp_path / "n.json")
    j = json.loads((tmp_path / "n.json").read_text())
    jtext = [ln["text"] for s in j["sections"] for ln in s["lines"]]
    for q in ("(tentative, web)", "(est., unverified)", "(web, unverified)"):
        assert any(q in t for t in jtext), q

    write_docx(n, tmp_path / "n.docx")
    doc = Docx(str(tmp_path / "n.docx"))
    docx_text = " ".join(p.text for p in doc.paragraphs) + " ".join(c.text for tb in doc.tables for r in tb.rows for c in r.cells)
    write_pdf(n, tmp_path / "n.pdf")
    pdf_text = " ".join(" ".join(p.get_text().split()) for p in fitz.open(tmp_path / "n.pdf"))
    for rendered in (docx_text, pdf_text):
        for q in ("(tentative, web)", "(est., unverified)", "(web, unverified)"):
            assert q in rendered, q
        # the note stays source-free: no bracket tags, no Footnotes or Sources section
        for banned in ("[EXTRACTED]", "[CALCULATED]", "Footnotes", "Sources", "RHP p."):
            assert banned not in rendered, banned


def test_working_workbook_carries_the_provisional_reason(tmp_path):
    import openpyxl

    from tests.test_working import written

    over = {(REGISTRAR, None): "KFin Technologies Ltd.", (MCAP, None): "4009.75"}
    facts = [replace(f, status="REVIEW", reasons=(provisional_reason("web" if f.field_id == REGISTRAR else "estimate"),))
             if (f.field_id, f.period) in over else f for f in facts_for(over)]  # fmt: skip
    path, _, _ = written(tmp_path, analysis(facts))
    cells = [str(c.value) for ws in openpyxl.load_workbook(path) for row in ws.iter_rows() for c in row if c.value]
    assert any("provisional web value (web, unverified)" in c for c in cells)
    assert any("provisional web value (est., unverified)" in c for c in cells)
