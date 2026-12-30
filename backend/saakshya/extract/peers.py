"""Peer comparison tables: the RHP's "Comparison of accounting ratios with listed industry peers"
and the peer block of an allow-listed market page (InvestorGain / Chittorgarh).

Pure text functions, no I/O. Nothing is guessed: a table whose columns cannot be identified, whose
rows do not all have the same number of cells, or that is cut off by the end of the page parses to
None. A cell is kept exactly as printed ("NA" stays "NA"); a column the source does not print is
left out of the row, never filled in.

A parsed table is stored in three text fields:

* `valuation.peer_names`: the listed peers (the issuer's own row excluded), ", " separated.
* `valuation.peer_pe_table_text`: every row, issuer included, "; " separated; a row is its company
  name and the cells the source prints, " | " separated, as `KEY=value` (FV, EPS_B, EPS_D, P/E,
  RoNW, NAV).
* `valuation.peer_ronw_table_text`: "<peer> | RoNW=<as printed>" for each peer that has the cell.

Every name and cell value is a piece of the quote (gate 2 reads the list form, see
`saakshya.verify.gates.list_value_in_quote`), and the note decodes the same text back into the table.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

NAMES_FIELD = "valuation.peer_names"
TABLE_FIELD = "valuation.peer_pe_table_text"
RONW_FIELD = "valuation.peer_ronw_table_text"
PEER_FIELDS = (NAMES_FIELD, TABLE_FIELD, RONW_FIELD)

# Cell keys of the stored text, in display order.
KEYS = ("FV", "EPS", "EPS_B", "EPS_D", "P/E", "RoNW", "NAV")
_KEY_OF = {"fv": "FV", "eps": "EPS", "eps_b": "EPS_B", "eps_d": "EPS_D", "pe": "P/E", "ronw": "RoNW", "nav": "NAV"}

_NA = r"(?:NA|N\.A\.?|N/A|NM|N\.M\.?|-|\u2013|\u2014)"
_NUM = r"\(?-?\d[\d,]*(?:\.\d+)?\)?%?"
_VAL = rf"(?:{_NUM}|{_NA})[*#^]*"
_NA_RE = re.compile(rf"^{_NA}$", re.IGNORECASE)

_TITLE = re.compile(
    r"comparison\s+(?:of\s+(?:accounting\s+)?(?:ratios|financial\s+ratios)\s+)?with\s+(?:the\s+)?"
    r"(?:listed\s+)?(?:industry\s+)?(?:listed\s+)?peers?",
    re.IGNORECASE,
)
_HEADER = re.compile(
    r"Name\s+of\s+(?:the\s+)?(?:Peer\s+)?Compan(?:y|ies)|Company\s+Name|Name\s+of\s+(?:the\s+)?Peers?"
    r"|Peer\s+Compan(?:y|ies)\b",
    re.IGNORECASE,
)
# column label -> key; the first label of each key wins; a longer label hides a shorter one
_COLUMNS = (
    ("rev", r"revenue(?:\s+from\s+operations)?|total\s+(?:income|revenue)"),
    ("fv", r"face\s+value"),
    ("cmp", r"(?:closing|market|current)\s+(?:market\s+)?price|\bCMP\b"),
    ("mcap", r"market\s+cap(?:italisation|italization)?"),
    ("pe", r"P\s*/\s*E\b|price\s*/\s*earnings?"),
    ("eps_b", r"EPS\s*\(?\s*basic|basic\s+(?:EPS|earnings)"),
    ("eps_d", r"EPS\s*\(?\s*diluted|diluted\s+(?:EPS|earnings)"),
    ("eps", r"\bEPS\b"),
    ("ronw", r"RoNW|return\s+on\s+net\s*worth"),
    ("nav", r"\bNAV\b|net\s+asset\s+value"),
)
_ISSUER_NAME = re.compile(
    r"^(?:our\s+company|the\s+company|company|issuer|the\s+issuer)\b|\bsubject\s+ipo$", re.IGNORECASE
)
_FOOTNOTE = re.compile(r"(?:\s*(?:[*#^@]+|\(\d{1,2}\)))+$")
_MAX_NAME = 100


@dataclass
class PeerRow:
    name: str
    cells: dict[str, str] = field(default_factory=dict)  # KEYS -> value as printed
    basis: str | None = None  # "Standalone" / "Consolidated" when printed

    @property
    def is_issuer(self) -> bool:
        return bool(_ISSUER_NAME.search(self.name.strip()))


@dataclass
class PeerTable:
    rows: list[PeerRow]
    quote: str  # contiguous text of the page that holds every name and cell

    @property
    def peers(self) -> list[PeerRow]:
        return [r for r in self.rows if not r.is_issuer]


def is_na(cell: str | None) -> bool:
    return cell is not None and bool(_NA_RE.match(cell.strip()))


def _clean_name(name: str) -> str:
    name = " ".join(name.split())
    return _FOOTNOTE.sub("", name).strip(" ,;:")


def _clean_val(tok: str) -> str:
    tok = tok.rstrip("*#^")
    return tok.removesuffix("%")


# --- stored text -----------------------------------------------------------------------------


def _row_text(row: PeerRow) -> str:
    cells = [f"{k}={v}" for k, v in row.cells.items()]  # in the order the source prints them
    return " | ".join([row.name, *cells])


def peer_values(table: PeerTable) -> dict[str, str]:
    """The field texts for a parsed table; a field with nothing to say is left out."""
    peers = table.peers
    if not peers or not any("P/E" in r.cells for r in table.rows):
        return {}
    out = {
        NAMES_FIELD: ", ".join(r.name for r in peers),
        TABLE_FIELD: "; ".join(_row_text(r) for r in table.rows),
    }
    ronw = [f"{r.name} | RoNW={r.cells['RoNW']}" for r in peers if "RoNW" in r.cells]
    if ronw:
        out[RONW_FIELD] = "; ".join(ronw)
    return out


_CELL = re.compile(r"^(FV|EPS|EPS_B|EPS_D|P/E|RoNW|NAV)=(.*)$")


def decode_rows(text: str | None) -> list[PeerRow]:
    """The rows of a stored table text (the inverse of `peer_values`)."""
    rows: list[PeerRow] = []
    for part in (text or "").split("; "):
        pieces = [p.strip() for p in part.split(" | ")]
        if not pieces or not pieces[0]:
            continue
        cells: dict[str, str] = {}
        for p in pieces[1:]:
            m = _CELL.match(p)
            if m:
                cells[m[1]] = m[2]
        rows.append(PeerRow(pieces[0], cells))
    return rows


def comparison_grid(
    table_text: str | None, ronw_text: str | None = None, issuer_label: str | None = None
) -> list[tuple[str, ...]]:
    """Header and rows of the Peer Comparison table: Company, FV, EPS, P/E, RoNW, NAV. The
    issuer row comes first. A cell the source did not print is "\u2014"; a printed "NA" stays "NA".
    RoNW the table text lacks is taken from the RoNW text, matched by company name."""
    rows = decode_rows(table_text)
    by_name = {r.name.casefold(): r for r in decode_rows(ronw_text)}
    issuer = [r for r in rows if r.is_issuer]
    peers = [r for r in rows if not r.is_issuer]
    grid: list[tuple[str, ...]] = [
        ("Company", "FV (\u20b9)", "EPS (\u20b9) basic / diluted", "P/E (x)", "RoNW (%)", "NAV (\u20b9)")
    ]
    for r in [*issuer, *peers]:
        c = dict(r.cells)
        if "RoNW" not in c and r.name.casefold() in by_name:
            c.update({k: v for k, v in by_name[r.name.casefold()].cells.items() if k == "RoNW"})
        basic, diluted = c.get("EPS_B"), c.get("EPS_D")
        if basic and diluted:
            eps = basic if basic == diluted else f"{basic} / {diluted}"
        else:
            eps = basic or diluted or c.get("EPS", "\u2014")
        name = (issuer_label or r.name) + " (issuer)" if r.is_issuer and issuer_label else r.name
        grid.append((name, c.get("FV", "\u2014"), eps, c.get("P/E", "\u2014"),
                     c.get("RoNW", "\u2014"), c.get("NAV", "\u2014")))  # fmt: skip
    return grid


# --- RHP: Comparison with listed industry peers ----------------------------------------------


def _columns(window: str) -> tuple[list[str], int]:
    """(column keys in the order printed, offset just past the last column label)."""
    spans: list[tuple[int, int, str]] = []
    for key, rx in _COLUMNS:
        for m in re.finditer(rx, window, re.IGNORECASE):
            spans.append((m.start(), m.end(), key))
    spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))
    taken: list[tuple[int, int, str]] = []
    for s in spans:
        if any(s[0] < t[1] and t[0] < s[1] for t in taken):
            continue
        taken.append(s)
    seen: set[str] = set()
    cols: list[tuple[int, int, str]] = []
    for s in taken:
        if s[2] not in seen:
            seen.add(s[2])
            cols.append(s)
    keys = [c[2] for c in cols]
    if "eps" in keys and ("eps_b" in keys or "eps_d" in keys):
        keys.remove("eps")
        cols = [c for c in cols if c[2] != "eps"]
    end = cols[-1][1] if cols else 0
    tail = re.match(r"(?:\s*\([^)]*\))*", window[end:])
    end += tail.end() if tail else 0
    _columns.last_taken = taken  # type: ignore[attr-defined]
    return keys, end


# Words a column heading may carry besides the labels in _COLUMNS. A heading with any other word
# names a column this reader does not know (it could be a number that shifts the others), so the
# table is not read.
_HEADING_WORDS = frozenset(["name", "of", "the", "peer", "company", "companies", "standalone", "consolidated", "and", "or", "in", "million", "crore", "cr", "crores", "lakh", "rs", "inr", "per", "equity", "share", "shares", "as", "on", "at", "for", "fy", "fiscal", "year", "ended", "no", "times", "basic", "diluted", "january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec"])


def _heading_is_known(window: str, end: int, taken: list[tuple[int, int, str]]) -> bool:
    text = list(window[:end])
    for a, b, _ in taken:
        if a < end:
            text[a : min(b, end)] = " " * (min(b, end) - a)
    left = re.sub(r"\([^)]*\)", " ", "".join(text))
    return all(w in _HEADING_WORDS for w in re.findall(r"[^\W\d_]+", left.lower()))


def parse_rhp_peer_table(flat: str) -> PeerTable | None:
    """The comparison table in a page's whitespace-collapsed text, or None (see module doc)."""
    for title in _TITLE.finditer(flat):
        seg = flat[title.end() : title.end() + 6000]
        head = _HEADER.search(seg[:500])
        if head is None:
            continue
        window = seg[head.start() : head.start() + 700]
        keys, head_end = _columns(window)
        if "pe" not in keys or len(keys) < 4 or not {"eps", "eps_b", "eps_d", "nav", "ronw"} & set(keys):
            continue
        if not _heading_is_known(window, head_end, _columns.last_taken):  # type: ignore[attr-defined]
            continue
        pos = head.start() + head_end
        n = len(keys)
        row_rx = re.compile(
            rf"(?P<name>\S.*?)\s+(?:(?P<basis>Standalone|Consolidated)\s+)?"
            rf"(?P<vals>(?<!\S){_VAL}(?:\s+{_VAL}){{{n - 1}}})(?!\S)"
        )
        rows: list[PeerRow] = []
        end = pos
        while True:
            m = row_rx.search(seg, pos)
            if m is None:
                break
            name = _clean_name(m["name"])
            if (
                len(name) > _MAX_NAME
                or not name
                or re.search(r"\b(?:source|notes?)\b\s*:|^\W*$", name, re.IGNORECASE)
                or not re.search(r"[^\W\d_]", name)
            ):
                break
            vals = [_clean_val(v) for v in m["vals"].split()]
            cells = {_KEY_OF[k]: v for k, v in zip(keys, vals, strict=True) if k in _KEY_OF}
            rows.append(PeerRow(name, cells, m["basis"]))
            pos = end = m.end()
        if not rows or not seg[end:].strip():  # no rows, or the table runs to the page end
            continue
        table = PeerTable(rows, seg[head.start() : end].strip())
        if table.peers:
            return table
    return None


# --- allow-listed market page ----------------------------------------------------------------

_WEB_BASIS = re.compile(r"^Financial\s+Statements\s*-\s*(Consolidated|Standalone)$", re.IGNORECASE)
_WEB_HEADING = re.compile(r"peer\s+comparison$", re.IGNORECASE)
_WEB_METRIC = re.compile(
    rf"(EPS\s+Basic|EPS\s+Diluted|NAV|P/E\s*\(x\)|RoNW|Face\s+Value|FV)\s+({_VAL})(?=\s|$)", re.IGNORECASE
)
_WEB_KEY = {"epsbasic": "EPS_B", "epsdiluted": "EPS_D", "nav": "NAV", "p/e(x)": "P/E", "ronw": "RoNW",
            "facevalue": "FV", "fv": "FV"}  # fmt: skip


def parse_web_peer_table(text: str) -> PeerTable | None:
    """The "<issuer> Peer Comparison" block of a saved InvestorGain page (one block per company:
    its name, "Financial Statements - Consolidated", then labelled figures), from the page text
    with its line breaks. The block must be complete on the page."""
    lines = [" ".join(ln.split()) for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    start = next((i for i, ln in enumerate(lines) if _WEB_HEADING.search(ln)), None)
    if start is None:
        return None
    i = start + 1
    # "From DRHP / RHP" and similar lead-in lines sit between the heading and the first company
    while i + 1 < len(lines) and not _WEB_BASIS.match(lines[i + 1]):
        i += 1
        if i - start > 4:
            return None
    rows: list[PeerRow] = []
    first = i
    last_end = i
    while i + 1 < len(lines) and _WEB_BASIS.match(lines[i + 1]):
        name = _clean_name(lines[i])
        basis = _WEB_BASIS.match(lines[i + 1])[1].capitalize()  # type: ignore[index]
        j = i + 2
        cells: dict[str, str] = {}
        while j < len(lines):
            found = list(_WEB_METRIC.finditer(lines[j]))
            if not found or "".join(lines[j].split()) != "".join(
                " ".join(f"{m[1]} {m[2]}" for m in found).split()
            ):
                break
            for m in found:
                cells.setdefault(_WEB_KEY["".join(m[1].lower().split())], _clean_val(m[2]))
            j += 1
        if not cells or not name or len(name) > _MAX_NAME:
            return None
        rows.append(PeerRow(name, cells, basis))
        i = last_end = j
    if not rows or last_end >= len(lines):  # empty, or the page ends inside the block
        return None
    table = PeerTable(rows, " ".join(lines[first:last_end]))
    return table if table.peers else None


def parse_pipe_peer_table(text: str) -> PeerTable | None:
    """A peer table printed as " | " rows under a header row that names the company and P/E
    columns (a market page's HTML table)."""
    lines = [" ".join(ln.split()) for ln in text.splitlines()]
    for h, line in enumerate(lines):
        cells = [c.strip() for c in line.split(" | ")]
        if len(cells) < 4 or not re.search(r"compan|name|peer", cells[0], re.IGNORECASE):
            continue
        keys: list[str | None] = []
        for c in cells[1:]:
            k, _ = _columns(c)
            keys.append(k[0] if len(k) == 1 and k[0] in _KEY_OF else None)
        if "pe" not in keys:
            continue
        rows: list[PeerRow] = []
        end = h
        for r in range(h + 1, len(lines)):
            vals = [c.strip() for c in lines[r].split(" | ")]
            if len(vals) != len(cells) or not re.fullmatch(_VAL, vals[1]) and not is_na(vals[1]):
                break
            cs: dict[str, str] = {}
            for k, v in zip(keys, vals[1:], strict=True):
                if k and re.fullmatch(_VAL, v):
                    cs[_KEY_OF[k]] = _clean_val(v)
            name = _clean_name(vals[0])
            if not name or len(name) > _MAX_NAME:
                return None
            rows.append(PeerRow(name, cs))
            end = r
        if rows and end + 1 < len(lines):
            table = PeerTable(rows, " ".join(lines[h : end + 1]))
            if table.peers:
                return table
    return None
