"""Fetch a public PDF (for market snapshots also a web page) from an allowlisted host ("Add a document by URL").

The server fetching a URL someone typed is a classic SSRF risk, so every hop is checked:
https only, default port, no credentials in the URL, the host on `config/fetch_allowlist.yaml`
(itself or a subdomain), and every address it resolves to public. Redirects are followed by hand
(at most MAX_REDIRECTS) and re-checked. The body is streamed under a size cap and must be a PDF.

Limitation: the address check happens at resolve time; httpx resolves again when it connects,
so a host that changes its DNS answer in between (DNS rebinding) is not fully defended against.
The allowlist of well-known public hosts is the main defence.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
import yaml

MAX_REDIRECTS = 3
MAX_BYTES = 100 * 1024 * 1024
TIMEOUT_S = 30.0
USER_AGENT = "Saakshya/0.1 (public document fetch)"
_REDIRECTS = {301, 302, 303, 307, 308}


class FetchError(Exception):
    """The URL was refused or the fetch failed; the message is safe to show to the user."""


@dataclass(frozen=True)
class FetchedFile:
    path: Path
    requested_url: str
    final_url: str
    size: int
    fetched_at: datetime  # UTC-aware


def load_allowlist(config_dir: Path) -> list[str]:
    """The allowed hosts; a missing file allows nothing (every link is refused)."""
    path = config_dir / "fetch_allowlist.yaml"
    if not path.is_file():
        return []
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return [str(h).strip().lower().rstrip(".") for h in data.get("hosts", []) if str(h).strip()]


def host_allowed(host: str, allowlist: list[str]) -> bool:
    host = host.strip().lower().rstrip(".")
    return bool(host) and any(host == a or host.endswith("." + a) for a in allowlist)


def _resolve(host: str) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)]


def _is_public(addr: str) -> bool:
    ip = ipaddress.ip_address(addr.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def _check_url(url: str, allowlist: list[str], resolver: Callable[[str], list[str]]) -> None:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise FetchError("the link must be an https address") from None
    if parts.scheme != "https" or not parts.hostname:
        raise FetchError("the link must be an https address")
    if parts.username is not None or parts.password is not None:
        raise FetchError("links with credentials in them are not fetched")
    if port not in (None, 443):
        raise FetchError(f"only the standard https port is fetched, not port {port}")
    host = parts.hostname
    if not host_allowed(host, allowlist):
        raise FetchError(f"{host} is not on the allowlist (config/fetch_allowlist.yaml)")
    try:
        addrs = resolver(host)
    except OSError:
        raise FetchError(f"{host} could not be resolved") from None
    if not addrs:
        raise FetchError(f"{host} could not be resolved")
    for a in addrs:
        if not _is_public(a):
            raise FetchError(f"{host} resolves to {a}, which is not a public address")


def fetch_pdf(
    url: str,
    dest_dir: Path,
    *,
    allowlist: list[str],
    resolver: Callable[[str], list[str]] = _resolve,
    transport: httpx.BaseTransport | None = None,
    max_bytes: int = MAX_BYTES,
    timeout: float = TIMEOUT_S,
) -> FetchedFile:
    """Download `url` (a PDF) into a new file in `dest_dir`. Raises FetchError; nothing is left
    behind on failure."""
    url = url.strip()
    current = url
    with httpx.Client(transport=transport, follow_redirects=False, timeout=timeout,
                      headers={"user-agent": USER_AGENT, "accept": "application/pdf"}) as client:  # fmt: skip
        for _hop in range(MAX_REDIRECTS + 1):
            _check_url(current, allowlist, resolver)
            try:
                with client.stream("GET", current) as resp:
                    if resp.status_code in _REDIRECTS:
                        location = resp.headers.get("location")
                        if not location:
                            raise FetchError(f"the server answered {resp.status_code} without a location")
                        current = urljoin(current, location)
                        continue
                    if resp.status_code != 200:
                        raise FetchError(f"the server answered {resp.status_code} for {current}")
                    return _save(resp, url, current, dest_dir, max_bytes)
            except httpx.HTTPError as exc:
                raise FetchError(f"the fetch failed: {type(exc).__name__}") from None
    raise FetchError(f"more than {MAX_REDIRECTS} redirects")


def _save(resp: httpx.Response, requested: str, final: str, dest_dir: Path, max_bytes: int) -> FetchedFile:
    dest_dir.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=dest_dir, prefix="fetched-", suffix=".pdf")
    path = Path(name)
    size, head = 0, b""
    try:
        with open(fd, "wb") as out:
            for chunk in resp.iter_bytes(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise FetchError(f"the file is larger than {max_bytes // (1024 * 1024) or max_bytes} "
                                     f"{'MB' if max_bytes >= 1024 * 1024 else 'bytes'}")  # fmt: skip
                if len(head) < 5:
                    head += chunk[: 5 - len(head)]
                out.write(chunk)
        if not head.startswith(b"%PDF-"):
            raise FetchError("the link returned something that is not a PDF (save the page as PDF and upload it instead)")
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return FetchedFile(path=path, requested_url=requested, final_url=final, size=size,
                       fetched_at=datetime.now(UTC))  # fmt: skip


# --- market snapshots: HTML / JSON pages (Chittorgarh, InvestorGain, NSE) --------------------------

BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)
SNAPSHOT_MAX_BYTES = 20 * 1024 * 1024
_NSE_HOSTS = ("nseindia.com", "nseindia.in")


def nse_data_url(url: str) -> str:
    """NSE's issue-information page is drawn by JavaScript from a public JSON feed. For that page
    return the feed's URL (the data the page itself shows); any other URL comes back unchanged."""
    from urllib.parse import parse_qs

    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    on_nse = any(host == h or host.endswith("." + h) for h in _NSE_HOSTS)
    if on_nse and parts.path.rstrip("/") == "/market-data/issue-information":
        q = parse_qs(parts.query)
        symbol = (q.get("symbol") or [""])[0].strip().upper()
        series = (q.get("series") or ["EQ"])[0].strip().upper()
        if re.fullmatch(r"[A-Z0-9&-]{1,20}", symbol) and re.fullmatch(r"[A-Z0-9]{1,4}", series):
            return f"https://{parts.hostname}/api/ipo-detail?symbol={symbol}&series={series}"
    return url


def _sniff(head: bytes) -> str | None:
    """The kind of a downloaded body: pdf, json, html, or None when it is none of them."""
    stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n")
    if stripped.startswith(b"%PDF-"):
        return "pdf"
    if stripped[:1] in (b"{", b"["):
        return "json"
    low = stripped[:4096].lower()
    if b"<!doctype html" in low or b"<html" in low or b"<head" in low or b"<body" in low:
        return "html"
    return None


_BOT_CHECK = ("just a moment...", "cf-chl", "attention required! | cloudflare")


def fetch_snapshot(
    url: str,
    dest_dir: Path,
    *,
    allowlist: list[str],
    resolver: Callable[[str], list[str]] = _resolve,
    transport: httpx.BaseTransport | None = None,
    max_bytes: int = SNAPSHOT_MAX_BYTES,
    timeout: float = TIMEOUT_S,
) -> FetchedFile:
    """Fetch ONLY the URL given (plus the fixed JSON feed of an NSE issue page, and redirects the
    server answers with, each re-checked against the allowlist). Links inside a fetched page are
    never read or followed. Download a public market page (HTML, the JSON feed behind an NSE page, or a PDF) into
    dest_dir with every SSRF check fetch_pdf makes. The file gets the suffix of what it really is
    (.html, .json, .pdf). requested_url is the URL asked for, final_url the one served."""
    url = url.strip()
    current = nse_data_url(url)
    headers = {
        "user-agent": BROWSER_UA,
        "accept": "text/html,application/xhtml+xml,application/json,application/pdf;q=0.9,*/*;q=0.8",
        "accept-language": "en-US,en;q=0.9",
    }
    with httpx.Client(transport=transport, follow_redirects=False, timeout=timeout, headers=headers) as client:
        for _hop in range(MAX_REDIRECTS + 1):
            _check_url(current, allowlist, resolver)
            try:
                with client.stream("GET", current) as resp:
                    if resp.status_code in _REDIRECTS:
                        location = resp.headers.get("location")
                        if not location:
                            raise FetchError(f"the server answered {resp.status_code} without a location")
                        current = urljoin(current, location)
                        continue
                    if resp.status_code != 200:
                        raise FetchError(f"the server answered {resp.status_code} for {current}")
                    return _save_snapshot(resp, url, current, dest_dir, max_bytes)
            except httpx.HTTPError as exc:
                raise FetchError(f"the fetch failed: {type(exc).__name__}") from None
    raise FetchError(f"more than {MAX_REDIRECTS} redirects")


def _save_snapshot(
    resp: httpx.Response, requested: str, final: str, dest_dir: Path, max_bytes: int
) -> FetchedFile:
    dest_dir.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=dest_dir, prefix="snapshot-", suffix=".part")
    tmp = Path(name)
    size, head = 0, b""
    try:
        with open(fd, "wb") as out:
            for chunk in resp.iter_bytes(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise FetchError(f"the page is larger than {max_bytes // (1024 * 1024)} MB")
                if len(head) < 4096:
                    head += chunk[: 4096 - len(head)]
                out.write(chunk)
        kind = _sniff(head)
        if kind is None:
            raise FetchError("the link returned something that is not a web page, JSON or PDF")
        if kind == "html" and any(m in head.decode("utf-8", "ignore").lower() for m in _BOT_CHECK):
            raise FetchError("the site answered with a bot check instead of the page")
        path = tmp.with_suffix("." + kind)
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return FetchedFile(path=path, requested_url=requested, final_url=final, size=size,
                       fetched_at=datetime.now(UTC))  # fmt: skip
