import json
import logging
import os
import threading
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pymupdf
from sqlalchemy import delete
from sqlalchemy.orm import Session

from saakshya.audit import append_event
from saakshya.domain import ParseStatus
from saakshya.models import Document, Page
from saakshya.parse.ocr import OcrResult
from saakshya.parse.types import WordBox
from saakshya.settings import Settings

logger = logging.getLogger(__name__)

RENDER_DPI = 150
SCANNED_TEXT_THRESHOLD = 40
OCR_WORKERS = min(4, os.cpu_count() or 1)


def _native_words(page: "pymupdf.Page") -> list[WordBox]:
    return [
        WordBox(text=w[4], x0=w[0], y0=w[1], x1=w[2], y1=w[3])
        for w in page.get_text("words")
    ]


def _scale_words(words: list[WordBox], factor: float) -> list[WordBox]:
    return [
        WordBox(text=w.text, x0=w.x0 * factor, y0=w.y0 * factor, x1=w.x1 * factor, y1=w.y1 * factor)
        for w in words
    ]


def parse_document(
    session: Session,
    settings: Settings,
    document: Document,
    ocr: Callable[[Path], OcrResult] | None = None,
    ocr_b: Callable[[Path], OcrResult] | None = None,
) -> list[Page]:
    """Parse a PDF into Page rows; never raises for parse failures.

    Must be called with a clean session (no pending uncommitted work). Rendering and OCR
    run with no open transaction (so the SQLite write lock is never held while a slow
    page is OCR'd); the results are then written in one short transaction and committed.
    On failure the session is rolled back and the failure is recorded and committed.
    """
    doc_id, storage_path = document.id, document.storage_path
    session.commit()  # end any read transaction before the slow, DB-free extraction
    try:
        pages, page_count = _extract(settings, doc_id, storage_path, ocr, ocr_b)
        session.execute(delete(Page).where(Page.document_id == doc_id))
        session.add_all(pages)
        document.page_count = page_count
        document.parse_status = ParseStatus.parsed
        document.parse_error = None
        session.flush()
    except Exception as exc:  # noqa: BLE001 - parse failures are recorded, never raised
        session.rollback()
        document.parse_status = ParseStatus.failed
        document.parse_error = str(exc) or type(exc).__name__
        append_event(
            session,
            case_id=document.case_id,
            actor="system",
            action="parse_failed",
            entity_type="document",
            entity_id=str(document.id),
            after={"error": document.parse_error},
        )
        session.commit()
        return []
    append_event(
        session,
        case_id=document.case_id,
        actor="system",
        action="parse_completed",
        entity_type="document",
        entity_id=str(document.id),
        after={"status": "parsed", "page_count": len(pages)},
    )
    session.commit()
    return pages


def looks_scanned(text: str) -> bool:
    """True when a page's text layer cannot be read: too short, or mostly control and
    private-use characters (glyph codes with no character map, as in some newspaper ads)."""
    if len(text.strip()) < SCANNED_TEXT_THRESHOLD:
        return True
    chars = [c for c in text if not c.isspace()]
    junk = sum(1 for c in chars if unicodedata.category(c) in ("Cc", "Co", "Cn"))
    return junk / len(chars) > 0.3


def _extract(
    settings: Settings,
    doc_id: int,
    storage_path: str,
    ocr: Callable[[Path], OcrResult] | None,
    ocr_b: Callable[[Path], OcrResult] | None = None,
) -> tuple[list[Page], int]:
    """Render, read and OCR every page into transient Page rows. No database access."""
    img_dir = settings.storage_dir / "pages" / str(doc_id)
    img_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    with pymupdf.open(settings.storage_abs(storage_path)) as pdf:
        if pdf.needs_pass:
            raise ValueError("PDF is password-protected")
        if pdf.page_count == 0:
            raise ValueError("PDF has no pages")
        for idx in range(pdf.page_count):
            page_no = idx + 1
            src = pdf[idx]
            text = src.get_text("text")
            image_path = img_dir / f"{page_no}.png"
            src.get_pixmap(dpi=RENDER_DPI).save(str(image_path))
            rows.append({
                "page_no": page_no, "width": float(src.rect.width), "height": float(src.rect.height),
                "text": text, "words": _native_words(src), "image": image_path,
                "scanned": looks_scanned(text), "conf": None, "text_b": "", "conf_b": None,
            })  # fmt: skip
        page_count = pdf.page_count

    scanned = [r for r in rows if r["scanned"]] if ocr is not None else []
    if scanned:
        # Both engines still read every scanned page; only the waiting is overlapped.
        # Tesseract runs as a subprocess per page; engine B shares one model, so one at a time.
        lock_b = threading.Lock()

        def read(r: dict) -> None:
            result = ocr(r["image"])
            r["text"], r["conf"] = result.text, result.mean_confidence
            r["words"] = _scale_words(result.words, 72 / RENDER_DPI)
            if ocr_b is None:
                return
            try:
                with lock_b:
                    result_b = ocr_b(r["image"])
                r["text_b"], r["conf_b"] = result_b.text, result_b.mean_confidence
            except Exception:  # engine B is advisory; never fail the document
                logger.warning(
                    "OCR engine B failed on document %s page %s",
                    doc_id, r["page_no"], exc_info=True,
                )

        workers = max(1, min(OCR_WORKERS, len(scanned)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(read, scanned))

    pages = [
        Page(
            document_id=doc_id,
            page_no=r["page_no"],
            width_pt=r["width"],
            height_pt=r["height"],
            text=r["text"],
            words_json=json.dumps([w.model_dump() for w in r["words"]]),
            is_scanned=r["scanned"],
            ocr_confidence=r["conf"],
            ocr_b_text=r["text_b"],
            ocr_b_confidence=r["conf_b"],
            image_path=settings.storage_rel(r["image"]),
        )
        for r in rows
    ]
    return pages, page_count
