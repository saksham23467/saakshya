"""Deterministic meta questions and context-aware follow-ups in Ask the IC note."""

import copy
import json

import pytest

from saakshya.chat.note_chat import NOT_IN_NOTE, ask, build_context
from saakshya.chat.note_meta import from_layout
from saakshya.llm.fake import FakeProvider
from tests.test_note_chat import NOTE, _seed_version


def line(label, text, **kw):
    return {"tag": "EXTRACTED", "label": label, "text": text, "citations": ["RHP p.5"],
            "refs": [[1, 5]], **kw}


def note_with_gaps():
    n = copy.deepcopy(NOTE)
    n["sections"].append({"name": "Risks", "lines": [
        line("Litigation amount", "Not disclosed in RHP"),
        line("Customer concentration", "98.17% (under review)"),
        line("Other exposure", ""),
        {"tag": "IC", "label": None, "text": "IC decision: to be recorded", "citations": [], "refs": []},
    ]})
    n["sections"].append({"name": "Financial Analysis", "lines": [
        line("Revenue", "FY25 ₹469.08 Cr; FY24 ₹428.189 Cr"),
    ]})
    return n


@pytest.mark.parametrize("q", [
    "what all things are missing",
    "What's missing?",
    "Which values are not disclosed?",
    "Are there any blank fields?",
    "What is under review?",
    "Show me the masked values",
    "Which sections are in the note?",
    "List the sections",
])
def test_meta_questions_need_no_model(q):
    llm = FakeProvider([])
    res = ask(llm, build_context(note_with_gaps()), q)
    assert not res.refused
    assert res.usage.calls == 0 and llm.calls == []
    assert res.answer != NOT_IN_NOTE


def test_missing_answer_lists_and_cites_each_gap():
    c = build_context(note_with_gaps())
    res = ask(FakeProvider([]), c, "what all things are missing")
    cited = {x["row"] for x in res.citations}
    assert {"Litigation amount", "Customer concentration", "Other exposure", "Application amount"} <= cited
    assert "Promoters" not in cited
    assert "Not disclosed in RHP" in res.answer
    assert "Masked – DCM-only" in res.answer
    assert "Under review" in res.answer
    assert "IC decision" not in res.answer.split("The committee's")[0]


def test_specific_categories():
    c = build_context(note_with_gaps())
    res = ask(FakeProvider([]), c, "Which rows are under review?")
    assert [x["row"] for x in res.citations] == ["Customer concentration"]
    res = ask(FakeProvider([]), c, "What is not disclosed?")
    assert [x["row"] for x in res.citations] == ["Litigation amount"]


def test_says_plainly_when_nothing_is_missing():
    n = copy.deepcopy(NOTE)
    n["sections"] = [s for s in n["sections"] if s["name"] != "Proposal"]
    res = ask(FakeProvider([]), build_context(n), "what all things are missing")
    assert not res.refused
    assert res.answer.startswith("Nothing is missing")
    assert res.citations == []


def test_sections_answer():
    res = ask(FakeProvider([]), build_context(NOTE), "Which sections are in the note?")
    assert "1. Executive Summary" in res.answer
    assert "4. Proposal" in res.answer


@pytest.mark.parametrize("follow", ["yes", "tell me more", "which ones"])
def test_meta_followups_use_previous_question(follow):
    c = build_context(note_with_gaps())
    llm = FakeProvider([])
    first = ask(llm, c, "what all things are missing")
    h = [{"role": "user", "content": "what all things are missing"},
         {"role": "assistant", "content": first.answer[:2000]},
         {"role": "user", "content": "yes"},
         {"role": "assistant", "content": first.answer[:2000]}]
    res = ask(llm, c, follow, h)
    assert not res.refused and res.answer == first.answer
    assert llm.calls == []


def displayed(n):
    n = copy.deepcopy(n)
    n["as_of"] = "2026-10-17T00:00:00+00:00"
    n["stage"] = "bidding"
    n["synthetic"] = True
    for s in n["sections"]:
        for item in s["lines"]:
            item.setdefault("tag", "TEMPLATE")
    from saakshya.render.note_layout import layout_from_note, note_from_dict
    return from_layout(n, layout_from_note(note_from_dict(n)))


def test_period_followup_folds_previous_question_into_retrieval():
    n = note_with_gaps()
    c = displayed(n)
    rev = next(r for r in c.rows if "428.189" in r.text)
    llm = FakeProvider([{"answer": "FY24 revenue was ₹428.189 Cr.", "citations": [rev.id], "refused": False}])
    h = [{"role": "user", "content": "What was revenue in FY25?"},
         {"role": "assistant", "content": "FY25 revenue was ₹469.08 Cr."}]
    res = ask(llm, c, "and FY24?", h)
    assert not res.refused
    prompt = llm.calls[0][1]
    assert "QUESTION: What was revenue in FY24?" in prompt
    assert "followup_resolved" in res.checks


def test_followup_still_checks_numbers_and_refuses_unknowns():
    c = build_context(NOTE)
    prom = next(r for r in c.rows if r.label == "Promoters")
    other = {"answer": "₹852.09 Cr", "citations": [prom.id], "refused": False}
    h = [{"role": "user", "content": "Who are the promoters?"},
         {"role": "assistant", "content": "Ankit Kumar"}]
    # The figure is in the note, but not in the cited row.
    res = ask(FakeProvider([other, other]), c, "tell me more", h)
    assert res.refused
    assert any("numbers not in the cited rows" in x for x in res.checks)

    refused = {"answer": "", "citations": [], "refused": True}
    res = ask(FakeProvider([refused]), c, "and the grey market premium?", h)
    assert res.refused and res.answer == NOT_IN_NOTE


def test_new_question_does_not_inherit_previous_topic():
    c = build_context(NOTE)
    refused = {"answer": "", "citations": [], "refused": True}
    llm = FakeProvider([refused])
    res = ask(llm, c, "What is the grey market premium?",
              [{"role": "user", "content": "Who are the promoters?"}])
    assert res.refused
    assert "QUESTION: What is the grey market premium?" in llm.calls[0][1]


def test_api_meta_uses_callers_tier_without_bedrock(api_client, settings, session):
    from tests.conftest import login

    _seed_version(settings, session)
    settings.chat_provider = "fake"
    llm = FakeProvider([])
    api_client.app.state.chat_provider = llm
    folder = settings.storage_dir / "outputs" / "tonbo" / "v10"
    for f in (folder / "IC_Note_v10.json", folder / "internal" / "IC_Note_v10.json"):
        d = json.loads(f.read_text())
        d.update({"as_of": "2026-10-17T00:00:00+00:00", "stage": "bidding", "synthetic": True})
        f.write_text(json.dumps(d))

    login(api_client, "nina.viewer")
    r = api_client.post("/cases/tonbo/outputs/10/ask", json={"question": "what all things are missing"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert not body["refused"] and body["usage"]["model_calls"] == 0
    assert "Masked" in body["answer"]
    assert "852.09" not in json.dumps(body)
    assert llm.calls == []

    login(api_client, "asha.analyst")
    r = api_client.post("/cases/tonbo/outputs/10/ask", json={
        "question": "yes",
        "history": [{"role": "user", "content": "which sections are in the note"},
                    {"role": "assistant", "content": "sections"}],
    })
    assert r.status_code == 200, r.text
    assert "Executive Summary" in r.json()["answer"]
