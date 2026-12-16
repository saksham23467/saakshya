"""Reviewer UI. Sample filings and a synthetic book. The role switch is not authentication."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from saakshya.draft import OUTPUTS as FILES
from saakshya.draft import publish
from saakshya.ingest import load_document_pages
from saakshya.pipeline import OUTPUTS, ROOT, live_what_if, load_ipo, run
from saakshya.present import mask_run, mask_scenario
from saakshya.review import ReviewError, decide, resolve_conflict, submit_working

STATIC = Path(__file__).resolve().parent / "static"
UPLOADS = OUTPUTS / "uploads"
IPO_ID = re.compile(r"^[a-z0-9_-]{1,40}$")

app = FastAPI(title="Saakshya", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class BidBody(BaseModel):
    bid_cr: str = Field(min_length=1, max_length=20)


class ResolveBody(BaseModel):
    choice: str
    actor: str = Field(min_length=1, max_length=80)
    reason: str = Field(min_length=1, max_length=1000)


class ActorBody(BaseModel):
    actor: str = Field(min_length=1, max_length=80)


class DecideBody(BaseModel):
    decision: str
    actor: str = Field(min_length=1, max_length=80)
    reason: str = Field(min_length=1, max_length=1000)


def _check_id(ipo_id: str) -> str:
    if not IPO_ID.fullmatch(ipo_id):
        raise HTTPException(404, "Unknown IPO")
    try:
        load_ipo(ipo_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, "Unknown IPO") from exc
    return ipo_id


def _dir(ipo_id: str, variant: str) -> Path:
    if variant not in {"reviewed", "draft"}:
        raise HTTPException(400, "Variant is reviewed or draft")
    if variant == "draft":
        return OUTPUTS / ipo_id / "draft"
    return OUTPUTS / ipo_id


def _load(ipo_id: str, variant: str) -> dict:
    path = _dir(ipo_id, variant) / "run.json"
    if not path.exists():
        raise HTTPException(404, "No saved run. Use the offline demo or rebuild.")
    import json

    return json.loads(path.read_text(encoding="utf-8"))


def _save(run_doc: dict, ipo_id: str, variant: str) -> None:
    publish(run_doc, _dir(ipo_id, variant))


def _pack(ipo_id: str, variant: str, role: str) -> Path:
    base = _dir(ipo_id, variant)
    if role in {"dcm", "restricted"}:
        return base
    if role not in {"public", "checker"}:
        raise HTTPException(400, "Unknown role")
    return base / role


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/ipos")
def ipos() -> dict:
    found = []
    for path in sorted((ROOT / "data" / "ipos").glob("*.yaml")):
        ipo = load_ipo(path.stem)
        found.append(
            {
                "id": ipo["id"],
                "name": ipo["name"],
                "segment": ipo["segment"],
                "template": ipo["template"],
                "reviewed": (OUTPUTS / ipo["id"] / "run.json").exists(),
                "draft": (OUTPUTS / ipo["id"] / "draft" / "run.json").exists(),
            }
        )
    return {"ipos": found, "llm_default": "mock"}


@app.get("/api/runs/{ipo_id}")
def get_run(ipo_id: str, variant: str = "reviewed", role: str = "dcm") -> dict:
    _check_id(ipo_id)
    return mask_run(_load(ipo_id, variant), role)


@app.post("/api/runs/{ipo_id}/rebuild")
def rebuild(ipo_id: str, scripted: int = 0) -> dict:
    _check_id(ipo_id)
    scripted_flag = bool(scripted)
    variant = "reviewed" if scripted_flag else "draft"
    run_doc = run(ipo_id, scripted=scripted_flag, directory=_dir(ipo_id, variant))
    return {"ok": True, "variant": variant, "machine_seconds": run_doc["machine_seconds"], "decision": run_doc["review"]["decision"]}


@app.post("/api/runs/{ipo_id}/what-if")
def what_if(ipo_id: str, body: BidBody, variant: str = "reviewed", role: str = "dcm") -> dict:
    _check_id(ipo_id)
    try:
        result = live_what_if(_load(ipo_id, variant), body.bid_cr)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    return mask_scenario(result, role)


@app.post("/api/runs/{ipo_id}/resolve")
def resolve(ipo_id: str, body: ResolveBody, variant: str = "draft", role: str = Query("dcm")) -> dict:
    _check_id(ipo_id)
    run_doc = _load(ipo_id, variant)
    try:
        resolve_conflict(run_doc, choice=body.choice, actor=body.actor, role=role, reason=body.reason, actor_type="person")
    except ReviewError as exc:
        raise HTTPException(403, str(exc)) from exc
    _save(run_doc, ipo_id, variant)
    return mask_run(run_doc, role)


@app.post("/api/runs/{ipo_id}/submit")
def submit(ipo_id: str, body: ActorBody, variant: str = "draft", role: str = "dcm") -> dict:
    _check_id(ipo_id)
    run_doc = _load(ipo_id, variant)
    try:
        submit_working(run_doc, actor=body.actor, role=role, actor_type="person")
    except ReviewError as exc:
        raise HTTPException(403, str(exc)) from exc
    _save(run_doc, ipo_id, variant)
    return mask_run(run_doc, role)


@app.post("/api/runs/{ipo_id}/decide")
def decision(ipo_id: str, body: DecideBody, variant: str = "draft", role: str = "checker") -> dict:
    _check_id(ipo_id)
    run_doc = _load(ipo_id, variant)
    try:
        decide(run_doc, decision=body.decision, actor=body.actor, role=role, reason=body.reason, actor_type="person")
    except ReviewError as exc:
        raise HTTPException(403, str(exc)) from exc
    _save(run_doc, ipo_id, variant)
    return mask_run(run_doc, role)


@app.get("/api/runs/{ipo_id}/page")
def page(ipo_id: str, doc: str, pdf_page: int, role: str = "dcm", variant: str = "reviewed") -> dict:
    _check_id(ipo_id)
    run_doc = _load(ipo_id, variant)
    document = next((item for item in run_doc["documents"] if item["id"] == doc), None)
    if document is None or pdf_page < 1:
        raise HTTPException(404, "Page not found")
    from saakshya.verify import visible

    if not visible(document.get("confidentiality") or "PUBLIC", role):
        raise HTTPException(403, "This document is masked for the selected role")
    pages = load_document_pages(document)
    found = next((item for item in pages if item["pdf_page"] == pdf_page), None)
    if found is None:
        raise HTTPException(404, "Page not found")
    return {"doc_id": doc, "pdf_page": pdf_page, "printed_page": found["printed_page"], "text": found["text"]}


@app.get("/api/runs/{ipo_id}/download/{name}")
def download(ipo_id: str, name: str, role: str = "dcm", variant: str = "reviewed") -> FileResponse:
    _check_id(ipo_id)
    if name not in FILES.values():
        raise HTTPException(404, "Unknown file")
    path = _pack(ipo_id, variant, role) / name
    if not path.exists():
        raise HTTPException(404, "File not built yet")
    return FileResponse(path, filename=name)


@app.post("/api/runs/{ipo_id}/upload")
async def upload(ipo_id: str, file: UploadFile = File(...), variant: str = "reviewed", role: str = "dcm") -> dict:
    _check_id(ipo_id)
    filename = file.filename or "upload.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(400, "Upload a PDF")
    data = await file.read()
    if len(data) > 30_000_000:
        raise HTTPException(413, "PDF is larger than 30 MB")
    if not data.startswith(b"%PDF"):
        raise HTTPException(400, "That file is not a PDF")
    digest = hashlib.sha256(data).hexdigest()
    UPLOADS.mkdir(parents=True, exist_ok=True)
    target = UPLOADS / f"{digest}.pdf"
    target.write_bytes(data)
    run_doc = _load(ipo_id, variant)
    from saakshya.review import now_iso, rechain

    run_doc["documents"].append(
        {
            "id": f"upload-{digest[:8]}",
            "label": filename,
            "path": str(target.relative_to(ROOT)) if target.is_relative_to(ROOT) else str(target),
            "role": "upload",
            "confidentiality": "PUBLIC",
            "ocr": False,
            "source": "Uploaded in this session. Hashed and registered. Not extracted.",
            "sha256": digest,
            "bytes": len(data),
            "pages": None,
            "extracted": False,
        }
    )
    run_doc["audit_raw"].append(
        {
            "at": now_iso(),
            "actor": "reviewer",
            "actor_type": "person",
            "action": "register_upload",
            "detail": f"Registered {filename}. Hashed only. Extraction is unchanged and the file is not sent to a model.",
            "field": "",
            "before": "",
            "after": digest[:12],
            "reason": "",
        }
    )
    rechain(run_doc)
    _save(run_doc, ipo_id, variant)
    return mask_run(run_doc, role)
