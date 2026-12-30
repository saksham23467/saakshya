"""Ask the IC note: context building, citation mapping, number post-check, refusal, caps."""

import json
from decimal import Decimal

import pytest
from sqlalchemy import select

from saakshya.chat.note_chat import (
    NOT_IN_NOTE,
    CostCapExceeded,
    ask,
    build_context,
    prune_citations,
    shortened_list,
    unsupported_numbers,
)
from saakshya.llm.fake import FakeProvider
from saakshya.domain import IssueProfile, LifecycleStage
from saakshya.models import AuditEvent

NOTE = {
    "case_name": "Tonbo Imaging India Limited",
    "header": "Tonbo Imaging India Limited · Draft v10",
    "conclusion_line": "Policy screen: BLOCKED",
    "as_of_display": "17 Oct 2026 10:00 IST",
    "analysis_id": "a1",
    "version": 10,
    "sections": [
        {
            "name": "Executive Summary",
            "lines": [
                {"tag": "AI_NARRATIVE", "label": None,
                 "text": "Commentary to be written by the reviewer.", "citations": [], "refs": []},
                {"tag": "EXTRACTED", "label": "Promoters",
                 "text": "Ankit Kumar, Arvind Kondangi Lakshmikumar and Cecilia D’Souza",
                 "citations": ["RHP p.1"], "refs": [[1, 1]], "fact_ref": "field:issuer.promoters"},
                {"tag": "CALCULATED", "label": "Total issue size",
                 "text": "₹852.09 Cr at the upper band",
                 "citations": ["Saakshya calculation (x)"], "refs": [None]},
            ],
        },
        {
            "name": "Issue Details",
            "lines": [
                {"tag": "EXTRACTED", "label": "Price band lower", "text": "₹665.00",
                 "citations": ["NSE filing (13 Oct 2026) p.1"], "refs": [[3, 1]]},
                {"tag": "EXTRACTED", "label": "Price band upper", "text": "₹700.00",
                 "citations": ["NSE filing (13 Oct 2026) p.1"], "refs": [[3, 1]]},
            ],
        },
        {
            "name": "Valuation",
            "lines": [
                {"tag": "EXTRACTED", "label": "Peer comparison", "text": "...",
                 "citations": ["RHP p.146"], "refs": [[1, 146]],
                 "grid": [["Company", "P/E (x)"], ["Paras Defence", "117.74"]]},
            ],
        },
        {
            "name": "Proposal",
            "lines": [
                {"tag": "CALCULATED", "label": "Application amount", "text": "Masked – DCM-only",
                 "citations": [], "refs": []},
            ],
        },
    ],
}


def ctx():
    return build_context(NOTE)


def row_id(c, label):
    return next(r.id for r in c.rows if r.label == label)


def test_context_rows_sections_and_pages():
    c = ctx()
    labels = [r.label for r in c.rows]
    assert "Commentary to be written by the reviewer." not in [r.text for r in c.rows]
    assert "Promoters" in labels and "Peer comparison" in labels
    peer = next(r for r in c.rows if r.label == "Peer comparison")
    assert peer.section == "Valuation" and peer.pages == [146]
    assert "Paras Defence | 117.74" in peer.text  # grid rows are flattened into the text
    rendered = c.render()
    assert "## Executive Summary" in rendered and "[R1]" in rendered
    assert "Masked – DCM-only" in rendered


def test_context_attaches_quote_only_for_cited_page(session):
    import datetime

    from saakshya.models import AnalysisRun, Case, FactRow

    case = Case(slug="t", issuer_name="T", issue_profile=IssueProfile.mainboard, lifecycle_stage=LifecycleStage.bidding, as_of=datetime.datetime(2026, 10, 17))
    session.add(case)
    session.flush()
    session.add(AnalysisRun(id="a1", case_id=case.id, extraction_run_id="e1",
                            lifecycle_stage="bidding", as_of=datetime.datetime(2026, 10, 17)))
    session.flush()
    session.add(FactRow(analysis_id="a1", field_id="issuer.promoters", status="OK", value="x",
                        page_no=1, quote="OUR PROMOTERS: ANKIT KUMAR", stale=False,
                        gates_passed=5, alternatives_json="[]", reasons_json="[]", gates_json="[]"))
    session.commit()
    c = build_context(NOTE, session, "a1")
    p = next(r for r in c.rows if r.label == "Promoters")
    assert p.quote == "OUR PROMOTERS: ANKIT KUMAR"
    assert 'quote: "OUR PROMOTERS: ANKIT KUMAR"' in c.render()


def test_number_post_check():
    text = ctx().searchable_text()
    assert unsupported_numbers("The issue size is ₹852.09 Cr.", text) == []
    assert unsupported_numbers("₹665 to ₹700", text) == []  # 665.00 == 665
    assert unsupported_numbers("Paras Defence trades at 117.74x", text) == []
    assert unsupported_numbers("The issue size is ₹999.50 Cr.", text) == ["999.5"]
    assert unsupported_numbers("1,217 shares", "Total 1,217") == []


def test_answer_with_citation_maps_to_section_row_page():
    c = ctx()
    rid = row_id(c, "Promoters")
    llm = FakeProvider([{"answer": "The promoters are Ankit Kumar, Arvind Kondangi Lakshmikumar "
                                   "and Cecilia D’Souza.", "citations": [rid], "refused": False}])
    res = ask(llm, c, "Who are the promoters?")
    assert not res.refused
    cite = res.citations[0]
    assert cite["section"] == "Executive Summary" and cite["row"] == "Promoters"
    assert cite["page"] == 1 and cite["source"] == "RHP p.1" and cite["row_id"] == rid
    assert "QUESTION: Who are the promoters?" in llm.calls[0][1]
    assert "## Valuation" in llm.calls[0][1]


def test_model_refusal_is_passed_through():
    llm = FakeProvider([{"answer": "I think 5", "citations": [], "refused": True}])
    res = ask(llm, ctx(), "What is the GMP?")
    assert res.refused and res.answer == NOT_IN_NOTE and res.citations == []


def test_unsupported_number_retries_then_refuses():
    c = ctx()
    rid = row_id(c, "Total issue size")
    bad = {"answer": "₹910.00 Cr", "citations": [rid], "refused": False}
    llm = FakeProvider([bad, bad])
    res = ask(llm, c, "What is the issue size?")
    assert res.refused and res.answer == NOT_IN_NOTE
    assert len(llm.calls) == 2
    assert any("numbers not in the note" in ch for ch in res.checks)


def test_unsupported_number_retry_can_recover():
    c = ctx()
    rid = row_id(c, "Total issue size")
    llm = FakeProvider([
        {"answer": "₹910.00 Cr", "citations": [rid], "refused": False},
        {"answer": "₹852.09 Cr at the upper band", "citations": [rid], "refused": False},
    ])
    res = ask(llm, c, "What is the issue size?")
    assert not res.refused and "852.09" in res.answer
    assert res.citations[0]["section"] == "Executive Summary"


def test_unknown_or_missing_citation_is_rejected():
    llm = FakeProvider([
        {"answer": "Offer for sale", "citations": ["R999"], "refused": False},
        {"answer": "Offer for sale", "citations": [], "refused": False},
    ])
    res = ask(llm, ctx(), "Issue type?")
    assert res.refused


def test_per_question_cap_blocks_call():
    llm = FakeProvider([])
    with pytest.raises(CostCapExceeded):
        ask(llm, ctx(), "What is the issue size?", max_cost_usd=Decimal("0.0000001"))
    assert llm.calls == []


def test_history_is_included():
    c = ctx()
    rid = row_id(c, "Price band upper")
    llm = FakeProvider([{"answer": "₹700.00", "citations": [rid], "refused": False}])
    res = ask(llm, c, "And the upper end?", [{"role": "user", "content": "price band?"}])
    assert not res.refused
    assert "EARLIER CHAT" in llm.calls[0][1]


# --- API -------------------------------------------------------------------------------------


def _seed_version(settings, session, slug="tonbo"):
    import datetime

    from saakshya.models import AnalysisRun, Case, OutputVersion

    case = Case(slug=slug, issuer_name="Tonbo", issue_profile=IssueProfile.mainboard, lifecycle_stage=LifecycleStage.bidding, as_of=datetime.datetime(2026, 10, 17))
    session.add(case)
    session.flush()
    session.add(AnalysisRun(id="a1", case_id=case.id, extraction_run_id="e1",
                            lifecycle_stage="bidding", as_of=datetime.datetime(2026, 10, 17)))
    session.flush()
    folder = settings.storage_dir / "outputs" / slug / "v10"
    (folder / "internal").mkdir(parents=True)
    (folder / "IC_Note_v10.json").write_text(json.dumps(NOTE), encoding="utf-8")
    masked = json.loads(json.dumps(NOTE))
    masked["sections"][0]["lines"][2]["text"] = "Masked – DCM-only"
    (folder / "internal" / "IC_Note_v10.json").write_text(json.dumps(masked), encoding="utf-8")
    (folder / "manifest.json").write_text(json.dumps({"tiers": {
        "dcm_only": ["IC_Note_v10.json"], "internal": ["internal/IC_Note_v10.json"]}}))
    session.add(OutputVersion(case_id=case.id, version=10, analysis_id="a1", provider="none",
                              files_json=json.dumps([{"name": "IC_Note_v10.json"},
                                                     {"name": "internal/IC_Note_v10.json"}])))
    session.commit()
    return case


def test_api_requires_login_and_audits(api_client, settings, session):
    from tests.conftest import login

    case = _seed_version(settings, session)
    url = "/cases/tonbo/outputs/10/ask"
    assert api_client.post(url, json={"question": "Who are the promoters?"}).status_code == 401

    rid = row_id(build_context(NOTE), "Promoters")
    api_client.app.state.chat_provider = FakeProvider(
        [{"answer": "Ankit Kumar, Arvind Kondangi Lakshmikumar and Cecilia D’Souza",
          "citations": [rid], "refused": False}]
    )
    login(api_client, "nina.viewer")  # viewers have read permission
    r = api_client.post(url, json={"question": "Who are the promoters?"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["refused"] is False and body["citations"][0]["page"] == 1
    assert body["citations"][0]["section"] == "Executive Summary"
    assert "cost_usd" in body["usage"]
    session.expire_all()
    ev = session.scalars(select(AuditEvent).where(AuditEvent.action == "note.asked")).one()
    assert ev.actor == "nina.viewer" and ev.case_id == case.id
    after = json.loads(ev.after_json)
    assert after["outcome"] == "answered" and "answer" not in after


def test_api_viewer_gets_masked_note_context(api_client, settings, session):
    from tests.conftest import login

    _seed_version(settings, session)
    fake = FakeProvider([{"answer": "", "citations": [], "refused": True}])
    api_client.app.state.chat_provider = fake
    login(api_client, "nina.viewer")
    r = api_client.post("/cases/tonbo/outputs/10/ask", json={"question": "Issue size?"})
    assert r.status_code == 200 and r.json()["refused"] is True
    assert "852.09" not in fake.calls[0][1]

    fake2 = FakeProvider([{"answer": "", "citations": [], "refused": True}])
    api_client.app.state.chat_provider = fake2
    login(api_client, "asha.analyst")
    api_client.post("/cases/tonbo/outputs/10/ask", json={"question": "Issue size?"})
    assert "852.09" in fake2.calls[0][1]


def test_api_unknown_version_and_bad_body(api_client, settings, session):
    from tests.conftest import login

    _seed_version(settings, session)
    login(api_client, "asha.analyst")
    assert api_client.post("/cases/tonbo/outputs/99/ask", json={"question": "x"}).status_code == 404
    assert api_client.post("/cases/tonbo/outputs/10/ask", json={"question": ""}).status_code == 422
    assert api_client.post("/cases/tonbo/outputs/10/ask",
                           json={"question": "x", "model": "openai"}).status_code == 422


def test_chat_provider_is_bedrock_only(settings):
    from fastapi import HTTPException

    from saakshya.api.routes_chat import chat_provider

    settings.chat_provider = "openai"
    with pytest.raises(HTTPException) as e:
        chat_provider(settings)
    assert e.value.status_code == 503


def test_unrelated_citation_is_dropped():
    c = ctx()
    ids = c.by_id()
    reg = row_id(c, "Registrar to the offer") if any(r.label == "Registrar to the offer" for r in c.rows) else None
    rows = {r.id: r for r in c.rows}
    from saakshya.chat.note_chat import NoteRow
    rows = dict(ids)
    rows["X1"] = NoteRow("X1", "Issue Details", "Registrar to the offer", "KFin Technologies Limited", "")
    rows["X2"] = NoteRow("X2", "Issue Details", "Selling shareholders", "CEAQ TECHNOLOGIES PRIVATE LIMITED", "")
    kept = prune_citations(
        "Who is the registrar to the offer?", "The registrar to the offer is KFin Technologies Limited.",
        ["X1", "X2"], rows,
    )
    assert kept == ["X1"]
    assert reg is None or reg in ids


def test_shortened_list_is_detected_and_retried():
    assert shortened_list("SBI Infrastructure Fund, ICICI Pru and others")
    assert not shortened_list("SBI Infrastructure Fund and ICICI Prudential Smallcap Fund")
    c = ctx()
    rid = row_id(c, "Promoters")
    llm = FakeProvider([
        {"answer": "The promoters are Ankit Kumar and others.", "citations": [rid], "refused": False},
        {"answer": "The promoters are Ankit Kumar, Arvind Kondangi Lakshmikumar and Cecilia D\u2019Souza.",
         "citations": [rid], "refused": False},
    ])
    res = ask(llm, c, "Who are the promoters?")
    assert not res.refused and "others" not in res.answer and len(llm.calls) == 2
