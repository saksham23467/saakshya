"""Both readers agree with the hand-checked Tonbo gold set, and quotes sit on the cited page."""

from pathlib import Path

import yaml

from eval.evaluate import _same
from saakshya.ingest import extract_reader, load_document_pages, page_text
from saakshya.pipeline import load_ipo
from saakshya.verify import gate_quote

ROOT = Path(__file__).resolve().parents[1]


def test_tonbo_gold_and_citations():
    ipo = load_ipo("tonbo")
    pages = {}
    for doc in ipo["documents"]:
        if doc["id"] in {"rhp", "prospectus"}:
            pages[doc["id"]] = load_document_pages(doc)
    rule = extract_reader(pages, "tonbo", "rule")
    second = extract_reader(pages, "tonbo", "llm")
    gold = yaml.safe_load((ROOT / "data" / "gold" / "tonbo_gold.yaml").read_text(encoding="utf-8"))
    misses = []
    for item in gold["fields"]:
        left = rule.get(item["id"])
        right = second.get(item["id"])
        if not left or not right or left["value"] != right["value"] or not _same(item["kind"], item["value"], left["value"]):
            misses.append(item["id"])
            continue
        for hit in (left, right):
            result = gate_quote(hit["kind"], hit["value"], hit["quote"], page_text(pages, hit["doc_id"], hit["pdf_page"]))
            if not result["pass"]:
                misses.append(item["id"] + ":" + result["detail"])
    assert misses == []
    assert len(gold["fields"]) >= 30


def test_mundada_uses_the_same_template_and_leaves_price_undisclosed():
    ipo = load_ipo("mundada")
    assert ipo["template"] == "ipo_note_v1"
    pages = {"drhp": load_document_pages(next(doc for doc in ipo["documents"] if doc["id"] == "drhp"))}
    rule = extract_reader(pages, "mundada", "rule")
    second = extract_reader(pages, "mundada", "llm")
    assert rule["cin"]["value"] == second["cin"]["value"] == "U25200MH2021PLC368274"
    assert rule["ofs_shares"]["value"] == "not_applicable"
    assert rule["price_band_floor_inr"]["value"] == "undisclosed"
    assert rule["fresh_issue_shares"]["value"] == "1200000"
