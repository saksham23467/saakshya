"""Bounds for a PDF registered onto a draft. The file is hashed, not extracted."""

from __future__ import annotations

MAX_UPLOAD_BYTES = 30_000_000
MAX_UPLOADS = 8
_CHUNK = 1024 * 1024


def safe_pdf_label(name: str) -> str:
    base = (name or "upload.pdf").replace("\\", "/").split("/")[-1]
    cleaned = "".join(ch for ch in base if ch.isprintable() and ch not in "\r\n\t")
    cleaned = cleaned.strip().lstrip(".")[:120]
    if not cleaned:
        cleaned = "upload.pdf"
    if not cleaned.lower().endswith(".pdf"):
        cleaned = f"{cleaned}.pdf"
    return cleaned


def upload_count(documents: list) -> int:
    return sum(1 for item in documents if str(item.get("id") or "").startswith("upload-"))


async def read_capped(upload, limit: int = MAX_UPLOAD_BYTES) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while True:
        block = await upload.read(_CHUNK)
        if not block:
            break
        size += len(block)
        if size > limit:
            raise ValueError("too_large")
        chunks.append(block)
    return b"".join(chunks)
