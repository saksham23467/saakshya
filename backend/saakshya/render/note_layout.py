"""The IC note as the structured tables the DOCX and PDF draw, for the web IC note tab.

The DOCX/PDF renderers lay the note out with ``compact_note.compact_tables`` over the note
model. The stored ``IC_Note_v<N>.json`` holds that model as lines, so this module rebuilds the
model from the stored JSON (plus the RHP selling-shareholder inputs the render used) and runs
the same table builder. The web tab therefore shows the same sections, tables and values as the
downloaded note, and cannot drift from it.

Each row also carries quiet provenance: the note lines it was built from (their tag, citations
and page refs), matched by label or by value.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from saakshya.render.note import Note, NoteLine, NoteSectionModel, note_to_dict
from saakshya.render.note_tables import soft_wrap

# Lines of the analysis layer carry ``analysis_grid`` while rendering; the JSON keeps only the
# grid. These labels identify them again (saakshya.render.analysis_layer).
_ANALYSIS_PREFIXES = (
    "Overall view", "Strengths vs red flags", "Also worth noting", "Key figures",
    "How the issue is divided", "Issue size relative to the company", "Ownership before the issue",
    "Peer-implied share price", "Allotment scenarios", "Anchor investors by type",
    "Ten largest anchor investors",
)

_REVIEW_TEXT = re.compile(r"\s*\((under review)\)", re.I)
_REVIEW_SUFFIX = re.compile(r"\s*\[cites under-review: ([^\]]+)\]\s*$")
_CHECK_SUFFIX = re.compile(r"\s*\u00b7\s*check\s*$")


@dataclass
class _AnalysisGrid:
    label: str
    kinds: list = field(default_factory=list)
    widths: tuple = ()
    numeric_cols: tuple = ()


def note_from_dict(d: dict, *, working_sheets=(), selling_offer=None, sellers=(), seller_pages=()) -> Note:
    """Rebuild the note model from a stored ``IC_Note_v<N>.json``."""
    sections = []
    for s in d["sections"]:
        lines = []
        for l in s["lines"]:
            ln = NoteLine(
                tag=l["tag"], label=l["label"], text=l["text"],
                citations=tuple(l.get("citations") or ()),
                exception=bool(l.get("exception")), grey=bool(l.get("grey")),
                refs=tuple(None if r is None else tuple(r) for r in (l.get("refs") or ())),
                fact_ref=l.get("fact_ref"), fact_refs=tuple(l.get("fact_refs") or ()),
                cells=tuple(l.get("cells") or ()),
                grid=tuple(tuple(r) for r in (l.get("grid") or ())),
            )
            if ln.grid and (ln.label or "").startswith(_ANALYSIS_PREFIXES):
                ln.analysis_grid = _AnalysisGrid(ln.label)  # type: ignore[attr-defined]
            lines.append(ln)
        sections.append(NoteSectionModel(s["name"], lines, s.get("narrative_status")))
    note = Note(
        d["case_name"], datetime.fromisoformat(d["as_of"].replace("Z", "+00:00")), d["stage"],
        d["analysis_id"], d["version"], sections, bool(d["synthetic"]), d["conclusion_line"],
    )
    note.compact = True
    note.working_sheets = tuple(working_sheets or ())
    note.selling_offer = selling_offer
    note.sellers = tuple(sellers or ())
    note.seller_pages = tuple(seller_pages or ())
    return note


def _norm(text: str) -> str:
    t = soft_wrap(str(text or "")).lower()
    t = _REVIEW_TEXT.sub("", t)
    t = _REVIEW_SUFFIX.sub("", t)
    t = re.sub(r"\s*\((q[1-4]fy\d{4}|h[12]fy\d{4}|9mfy\d{4}|fy\d{4})\)", "", t)
    return re.sub(r"[^a-z0-9\u20b9%.]+", " ", t).strip()


def _line_source(ln: NoteLine) -> dict:
    text = ln.text or ""
    m = _REVIEW_SUFFIX.search(text)
    reviews = [r.strip() for r in m[1].split(",")] if m else []
    return {
        "tag": ln.tag,
        "label": ln.label,
        "citations": list(ln.citations),
        "refs": [None if r is None else list(r) for r in ln.refs],
        "fact_ref": ln.fact_ref,
        "fact_refs": list(ln.fact_refs),
        "review": bool(ln.exception and not ln.grey) or bool(reviews) or "(under review)" in text,
        "reviews": reviews,
    }


def _section_index(sec) -> dict:
    by_label: dict[str, list] = {}
    for ln in sec.lines:
        for key in {ln.label, *(ln.cells[:1] if ln.cells else ())}:
            k = _norm(key or "")
            if k:
                by_label.setdefault(k, []).append(ln)
        if ln.grid and ln.label:
            by_label.setdefault("grid:" + _norm(ln.label), []).append(ln)
    return by_label


def _row_sources(sec, index, table_title: str | None, row: tuple) -> list[dict]:
    found: list = []
    first = _norm(row[0] if row else "")
    if first and first in index:
        found = index[first]
    if not found and table_title:
        t = _norm(table_title.split(" \u2014 ")[0])
        for key, lns in index.items():
            if key.startswith("grid:") and (key[5:] == t or t.startswith(key[5:]) or key[5:].startswith(t)):
                found = lns
                break
    if not found:
        vals = [_norm(c) for c in row[1:] if len(_norm(c)) >= 4]
        for ln in sec.lines:
            lt = _norm(ln.text)
            if lt and any(v == lt or (len(v) >= 8 and v in lt) for v in vals):
                found.append(ln)
        if not found and first and len(first) >= 6:
            for ln in sec.lines:
                if first in _norm(ln.text) or (ln.label and first in _norm(ln.label)):
                    found.append(ln)
    out, seen = [], set()
    for ln in found[:3]:
        src = _line_source(ln)
        key = json.dumps(src, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(src)
    return out


_NUM = re.compile(r"^[\s\-\u2212+\u20b9]*\d[\d,.]*\s*(%|x|Cr)?\s*(\((under review|estimate)\))?\s*$")
_NUM_HEAD = re.compile(r"share|amount|%|\u20b9|p/e|eps|ronw|nav|value|fy\d|q[1-4]|holding|price|loss|number|allotted|multiple", re.I)


def _infer_numeric(headers, rows) -> list[int]:
    """Right-aligned figure columns, recovered when the grid metadata was not stored: every
    non-empty cell is a number (or a dash / NA), and the header reads like a figure."""
    if not headers or len(headers) < 2:
        return []
    out = []
    for c in range(len(headers)):
        if c == 0 and str(headers[0]).strip() != "#":
            continue
        vals = [str(r[c]).strip() for r in rows if c < len(r) and str(r[c]).strip()]
        if not vals:
            continue
        numeric = [v for v in vals if _NUM.match(v)]
        dashes = [v for v in vals if v in ("\u2013", "-", "NA", "Nil", "n/a")]
        if numeric and len(numeric) + len(dashes) == len(vals):
            out.append(c)
    return out


def _cell(text: str) -> dict:
    raw = soft_wrap(str(text if text is not None else ""))
    review = False
    m = _REVIEW_SUFFIX.search(raw)
    reviews = [r.strip() for r in m[1].split(",")] if m else []
    if m:
        raw = raw[: m.start()]
        review = True
    if _REVIEW_TEXT.search(raw):
        raw = _REVIEW_TEXT.sub("", raw)
        review = True
    if _CHECK_SUFFIX.search(raw):
        raw = _CHECK_SUFFIX.sub("", raw)
        review = True
    return {"text": raw.strip(), "review": review, "reviews": reviews}


def _tiles(sections: list[dict], conclusion: str) -> list[dict]:
    def rows_of(title_prefix: str):
        for s in sections:
            for t in s["tables"]:
                if (t["title"] or "").startswith(title_prefix):
                    return t
        return None

    def find(table, label_prefix: str, col: int = 1):
        if not table:
            return None
        for r in table["rows"]:
            if r["cells"] and r["cells"][0]["text"].startswith(label_prefix):
                return r["cells"][col]["text"] if len(r["cells"]) > col else None
        return None

    tiles: list[dict] = []
    overall = rows_of("Overall view")
    view = find(overall, "Overall view")
    why = find(overall, "Why")
    tiles.append({"id": "verdict", "label": "Overall view", "value": view or "\u2013", "detail": why})
    kf = rows_of("Key figures")
    issue = find(kf, "Issue size at the cap price")
    tiles.append({"id": "issue_size", "label": "Issue size at the cap price", "value": issue or "\u2013",
                  "detail": None})
    pe = find(kf, "P/E at the cap")
    med = find(kf, "Median P/E of listed peers")
    tiles.append({"id": "pe", "label": "P/E at cap vs peer median",
                  "value": f"{pe or chr(0x2013)} vs {med or chr(0x2013)}", "detail": None})
    split = rows_of("How the issue is divided")
    anchor = None
    if split:
        for r in split["rows"]:
            if r["cells"] and r["cells"][0]["text"].lower().startswith("anchor"):
                last = r["cells"][-1]["text"]
                anchor = last if last.endswith("%") else f"{last}%"
                break
    if anchor is None:
        anchor = find(kf, "Anchor investors' allocation")
    tiles.append({"id": "anchor", "label": "Anchor share of the issue", "value": anchor or "\u2013",
                  "detail": None})
    tiles.append({"id": "policy", "label": "Policy status", "value": conclusion or "\u2013", "detail": None})
    return tiles


def layout_from_note(note: Note) -> dict:
    from saakshya.render.compact_note import compact_tables, ordered_sections

    base = note_to_dict(note)
    sections: list[dict] = []
    number = 0
    for sec in ordered_sections(note):
        tables = compact_tables(note, sec)
        if not tables and getattr(note, "compact", False):
            continue
        number += 1
        index = _section_index(sec)
        out_tables = []
        for t in tables:
            headers = [soft_wrap(h) for h in t.headers]
            rows = []
            for i, row in enumerate(t.rows):
                kind = t.kinds[i] if i < len(t.kinds) else ""
                cells = [_cell(c) for c in row]
                srcs = _row_sources(sec, index, t.title, tuple(row))
                review = any(c["review"] for c in cells)
                rows.append({"cells": cells, "kind": kind, "review": review, "sources": srcs})
            numeric = list(t.numeric_cols) or _infer_numeric(headers, t.rows)
            kv = len(headers) >= 2 and headers[0] in ("Particulars", "Memorandum", "Decision item", "Role")
            out_tables.append({
                "title": t.title,
                "headers": headers if any(headers) else [],
                "numeric_cols": numeric,
                "status_col": t.status_col,
                "widths": list(t.widths) if t.widths else None,
                "kv": kv,
                "pointer": len(t.rows) == 1 and any("Full table: IPO Working" in str(c) for c in t.rows[0]),
                "rows": rows,
            })
        sections.append({
            "name": sec.name, "number": number, "narrative_status": sec.narrative_status,
            "tables": out_tables,
        })
    return {
        "case_name": base["case_name"],
        "as_of": base["as_of"],
        "as_of_display": base["as_of_display"],
        "stage": base["stage"],
        "analysis_id": base["analysis_id"],
        "version": base["version"],
        "synthetic": base["synthetic"],
        "banner": base["banner"],
        "header": base["header"],
        "conclusion_line": base["conclusion_line"],
        "tiles": _tiles(sections, base["conclusion_line"]),
        "sections": sections,
    }


def layout_for_file(json_path: Path, workbook: Path | None, *, rhp_inputs: dict | None = None,
                    selling_offer=None) -> dict:
    d = json.loads(Path(json_path).read_text(encoding="utf-8"))
    sheets: tuple = ()
    if workbook is not None and Path(workbook).is_file():
        from openpyxl import load_workbook

        wb = load_workbook(workbook, read_only=True)
        try:
            sheets = tuple(wb.sheetnames)
        finally:
            wb.close()
    ri = rhp_inputs or {}
    note = note_from_dict(
        d, working_sheets=sheets, selling_offer=selling_offer,
        sellers=ri.get("sellers") or (), seller_pages=ri.get("seller_pages") or (),
    )
    return layout_from_note(note)
