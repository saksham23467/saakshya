"""Market snapshots fetched from the web: one URL, or every link in a Word link file.

Each fetched page becomes a market_snapshot document with its source_url, retrieval time and
SHA-256, and the fetch (or its failure) is written to the audit chain. One bad link never stops
the others.
"""

from __future__ import annotations

import logging
import re
import tempfile
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from sqlalchemy.orm import Session

from saakshya.audit import append_event
from saakshya.domain import Confidentiality, DocType
from saakshya.ingest.fetch import FetchError, fetch_snapshot, host_allowed, load_allowlist, nse_data_url
from saakshya.ingest.registry import DocumentMeta, register_document
from saakshya.models import Case, Document
from saakshya.parse.web import docx_content, find_urls
from saakshya.settings import Settings

logger = logging.getLogger(__name__)

# Hosts whose pages a link file may pull in automatically (a subset of the fetch allowlist).
MARKET_HOSTS = ["chittorgarh.com", "investorgain.com", "nseindia.com", "nseindia.in", "bseindia.com"]
MAX_LINKS = 10


def snapshot_file_name(url: str, suffix: str) -> str:
    parts = urlsplit(url)
    stem = re.sub(r"[^\w.\-]+", "_", f"{parts.hostname}{parts.path}_{parts.query}".strip("_/ "))[:110].strip("._")
    return f"{stem or 'snapshot'}{suffix}"


def ingest_url(
    session: Session,
    settings: Settings,
    case: Case,
    url: str,
    *,
    actor: str,
    source_owner: str = "Public web",
    parent_id: int | None = None,
    resolver: Callable[[str], list[str]] | None = None,
    transport: httpx.BaseTransport | None = None,
) -> Document:
    """Fetch one public market page and register it as a market_snapshot. Raises FetchError.
    The caller parses the returned document (unless it is a duplicate) and commits."""
    kwargs: dict = {}
    if resolver is not None:
        kwargs["resolver"] = resolver
    if transport is not None:
        kwargs["transport"] = transport
    with tempfile.TemporaryDirectory() as tmp:
        got = fetch_snapshot(url, Path(tmp), allowlist=load_allowlist(settings.config_dir), **kwargs)
        meta = DocumentMeta(
            doc_type=DocType.market_snapshot, source_owner=source_owner,
            confidentiality=Confidentiality.public, source_url=got.requested_url,
            retrieved_at=got.fetched_at,
        )  # fmt: skip
        doc = register_document(session, settings, case, got.path, meta,
                                snapshot_file_name(got.requested_url, got.path.suffix), actor=actor)  # fmt: skip
        append_event(session, case_id=case.id, actor=actor, action="document.fetched",
                     entity_type="document", entity_id=doc.id,
                     after={"requested_url": got.requested_url, "final_url": got.final_url,
                            "bytes": got.size, "sha256": doc.sha256,
                            "fetched_at": got.fetched_at.isoformat(),
                            "from_link_file": parent_id,
                            # True when the page itself is drawn from a JSON feed (NSE): the feed
                            # URL is derived from the link given, never found by reading a page
                            "data_feed_of_given_url": nse_data_url(got.requested_url) != got.requested_url})  # fmt: skip
    return doc


def link_targets(path: Path, allowlist: list[str]) -> tuple[list[str], list[tuple[str, str]]]:
    """(URLs to fetch, [(url, why skipped)]) for a Word link file: duplicates removed, http
    upgraded to https, only market hosts that are also on the fetch allowlist."""
    lines, hyperlinks = docx_content(path)
    take: list[str] = []
    skip: list[tuple[str, str]] = []
    seen: set[str] = set()
    for u in find_urls(lines, hyperlinks):
        if u.lower().startswith("http://"):
            u = "https://" + u[7:]
        key = u.split("#", 1)[0].rstrip("/").lower()
        if key in seen:
            continue
        seen.add(key)
        host = (urlsplit(u).hostname or "").lower()
        if not (host_allowed(host, MARKET_HOSTS) and host_allowed(host, allowlist)):
            skip.append((u, "host is not a market-snapshot site on the allowlist"))
        elif len(take) >= MAX_LINKS:
            skip.append((u, f"more than {MAX_LINKS} links in one file"))
        else:
            take.append(u)
    return take, skip


def ingest_link_file(
    session: Session,
    settings: Settings,
    link_doc: Document,
    *,
    resolver: Callable[[str], list[str]] | None = None,
    transport: httpx.BaseTransport | None = None,
) -> list[Document]:
    """Fetch every market link inside a parsed Word file as a market_snapshot child document.
    Returns the new documents; each fetch or failure is audited. Never raises for one bad link."""
    case = session.get(Case, link_doc.case_id)
    path = settings.storage_abs(link_doc.storage_path)
    take, skip = link_targets(path, load_allowlist(settings.config_dir))
    for u, why in skip:
        append_event(session, case_id=link_doc.case_id, actor="system", action="document.link_skipped",
                     entity_type="document", entity_id=link_doc.id, after={"url": u, "reason": why})  # fmt: skip
    session.commit()
    made: list[Document] = []
    for u in take:
        try:
            doc = ingest_url(session, settings, case, u, actor="system", parent_id=link_doc.id,
                             resolver=resolver, transport=transport)  # fmt: skip
            session.commit()
            made.append(doc)
        except Exception as exc:  # noqa: BLE001 - one bad link must not stop the rest
            session.rollback()
            msg = str(exc) if isinstance(exc, FetchError) else type(exc).__name__
            logger.warning("link file %s: %s not fetched: %s", link_doc.id, u, msg)
            append_event(session, case_id=link_doc.case_id, actor="system", action="document.fetch_failed",
                         entity_type="document", entity_id=link_doc.id,
                         after={"url": u, "error": msg[:300]})  # fmt: skip
            session.commit()
    return made
