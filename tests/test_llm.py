"""Adapters stay offline unless configured. A remote quote that is not on the page is dropped."""

import pytest

from saakshya.ingest import bind_remote_fields
from saakshya.llm import MissingLLMConfig, get_adapter


def test_mock_adapter_does_not_call_the_network(monkeypatch):
    def explode(*_args, **_kwargs):
        raise AssertionError("httpx was called")

    monkeypatch.setattr("httpx.post", explode)
    adapter = get_adapter("mock")
    payload = adapter.complete_json("system", "user")
    assert payload["mode"] == "mock"
    assert "no text was sent" in payload["note"].lower() or "No model" in payload["note"] or "no model" in payload["note"].lower()


def test_azure_without_env_does_not_create_anything(monkeypatch):
    for name in ("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_API_KEY", "AZURE_OPENAI_DEPLOYMENT"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(MissingLLMConfig) as caught:
        get_adapter("azure")
    assert "does not create" in str(caught.value).lower() or "mock" in str(caught.value).lower()


def test_remote_quote_must_sit_on_the_named_page():
    pages = {
        "prospectus": [
            {"pdf_page": 12, "printed_page": "8", "text": "Offer Price ₹700 per Equity Share"},
        ]
    }
    specs = [
        {"id": "offer_price_inr", "kind": "int", "unit": "INR", "period": "at_offer", "low": "1", "high": "10000", "check": None},
    ]
    kept = bind_remote_fields(
        {
            "fields": [
                {"id": "offer_price_inr", "value": "700", "quote": "Offer Price ₹700 per Equity Share", "doc_id": "prospectus", "printed_page": "8"},
                {"id": "offer_price_inr", "value": "665", "quote": "this sentence is not on the page", "doc_id": "prospectus", "printed_page": "8"},
                {"id": "offer_price_inr", "value": "700", "quote": "Offer Price ₹700 per Equity Share", "doc_id": "policy_text", "printed_page": "8"},
            ]
        },
        pages,
        specs,
        {"prospectus"},
    )
    assert kept["offer_price_inr"]["value"] == "700"
    assert kept["offer_price_inr"]["extractor"] == "remote"
