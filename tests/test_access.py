"""Write routes record the signed-in viewer, and spreadsheet text cannot become a formula."""

import asyncio
import inspect

from fastapi.testclient import TestClient

from saakshya.draft import csv_cell, write_audit_files, write_workbook
from saakshya.review import ReviewError, http_may_decide
from saakshya.uploads import read_capped, safe_pdf_label
from web.server import app, rebuild
from web.who import lookup_viewer


class _Upload:
    def __init__(self, data: bytes):
        self._data = data
        self._at = 0

    async def read(self, count: int) -> bytes:
        block = self._data[self._at : self._at + count]
        self._at += count
        return block


def test_local_viewer_is_simulated_and_carries_no_token():
    viewer = lookup_viewer({})
    assert viewer is not None
    assert viewer["name"] == "Dev Viewer"
    assert viewer["simulated"] is True
    assert "token" not in viewer
    assert lookup_viewer({"x-cursor-identity": "not-a-token"}) is None


def test_reviewed_route_rejects_a_typed_approval():
    client = TestClient(app)
    me = client.get("/api/me")
    assert me.status_code == 200
    assert me.json()["name"] == "Dev Viewer"
    assert "sub" not in me.json()
    denied = client.post(
        "/api/runs/tonbo/decide?variant=reviewed",
        json={"decision": "approve", "reason": "typed name", "actor": "R. Iyer"},
    )
    assert denied.status_code == 403
    assert "scripted" not in inspect.signature(rebuild).parameters


def test_same_person_cannot_decide_their_own_draft():
    run = {"review": {"maker": {"name": "Dev Viewer", "sub": "user:dev", "actor_type": "person"}}}
    try:
        http_may_decide(run, "user:dev")
    except ReviewError as exc:
        assert "cannot" in str(exc)
    else:
        raise AssertionError("self approval was allowed")
    http_may_decide(run, "user:other")


def test_audit_csv_quotes_formula_text(tmp_path):
    assert csv_cell("=1+1") == "'=1+1"
    assert csv_cell("@sum") == "'@sum"
    path = tmp_path / "audit.csv"
    write_audit_files(
        {
            "audit": [
                {
                    "seq": 1,
                    "at": "t",
                    "actor": "Dev Viewer",
                    "actor_type": "person",
                    "action": "note",
                    "field": "",
                    "before": "",
                    "after": "",
                    "reason": "=cmd()",
                    "detail": "plain",
                    "prev_hash": "0",
                    "hash": "1",
                }
            ]
        },
        tmp_path / "audit.json",
        path,
    )
    assert "'=cmd()" in path.read_text(encoding="utf-8")


def test_upload_label_and_size_cap():
    assert safe_pdf_label("../../secret.txt") == "secret.txt.pdf"
    assert safe_pdf_label("offer.pdf") == "offer.pdf"

    async def _too_big():
        await read_capped(_Upload(b"x" * 50), limit=10)

    try:
        asyncio.run(_too_big())
    except ValueError as exc:
        assert str(exc) == "too_large"
    else:
        raise AssertionError("oversized upload was kept")


def test_sheet_text_is_not_a_formula(tmp_path):
    from tests.test_pack import _run

    run = _run()
    run["documents"] = [{"id": "upload-1", "label": "=HYPERLINK(\"http://example.test\")"}]
    path = tmp_path / "working.xlsx"
    write_workbook(run, path, "dcm")
    from openpyxl import load_workbook

    cover = load_workbook(path)["Cover"]
    labels = [cell.value for row in cover.iter_rows() for cell in row]
    assert "=HYPERLINK(\"http://example.test\")" not in labels
    assert any(isinstance(value, str) and value.startswith("'=HYPERLINK") for value in labels)
