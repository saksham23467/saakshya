"""Table-of-Contents page router for long RHP / DRHP filings.

Reads the printed Table of Contents (first ``TOC_SEARCH_PAGES`` pages), works out the offset
between printed page numbers and PDF page numbers from the page footers, and turns the
entries into PDF page ranges for the sections the IC note depends on:

Summary of the Offer, Objects of the Offer, Capital Structure, Promoters & Promoter Group,
Restated Financial Statements, Basis for Offer Price / Peer Comparison, Credit Ratings (when
listed) and Outstanding Litigation.

``focus_pages`` narrows a routed page list to the section ranges of a field, and returns the
input unchanged whenever the ToC is absent, scanned, or the narrowing would leave nothing,
so retrieval always falls back to the existing section / keyword routing.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

TOC_SEARCH_PAGES = 20
MIN_ENTRIES = 5
FOOTER_FRACTION = 0.92

# Router topic -> rhp_sections.yaml keys (plus extra title aliases handled below).
TOPIC_SECTIONS: dict[str, tuple[str, ...]] = {
    "summary_of_offer": ("summary_of_offer_document", "the_offer"),
    "objects_of_the_offer": ("objects_of_the_offer",),
    "capital_structure": ("capital_structure",),
    "promoters": ("our_promoters",),
    "restated_financials": ("restated_financial_information",),
    "basis_for_offer_price": ("basis_for_offer_price",),
    "outstanding_litigation": ("outstanding_litigation",),
}

# Extra ToC titles that are not canonical section keys but matter for routing.
EXTRA_TITLES: dict[str, str] = {
    "SUMMARY OF THE OFFER": "summary_of_offer_document",
    "SUMMARY OF THE ISSUE": "summary_of_offer_document",
    "THE OFFER SUMMARY": "summary_of_offer_document",
    "CREDIT RATINGS": "credit_ratings",
    "OUR PROMOTERS AND PROMOTER GROUP": "our_promoters",
}

_TOC_LINE = re.compile(
    r"^(?P<title>[A-Z][A-Z0-9 ,'&()\-/.:\u2013\u2014]+?)(?:\s*\.{2,}\s*|\s+)(?P<printed>\d{1,4})\s*$"
)
_GROUP_PREFIX = re.compile(r"^SECTION\s+[IVXLC\d]+\s*[-\u2013\u2014:]\s*", re.IGNORECASE)


def _norm(text: str) -> str:
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\ufffd", "'")
    return re.sub(r"\s+", " ", text).strip().upper()


def printed_page_numbers(pages: list) -> dict[int, int]:
    """PDF page_no -> printed number, from the last purely numeric word in the bottom 8%."""
    import json

    out: dict[int, int] = {}
    for p in pages:
        found = None
        try:
            words = json.loads(p.words_json or "[]")
        except ValueError:
            words = []
        for w in words:
            if w["y0"] >= FOOTER_FRACTION * p.height_pt and w["text"].isascii() and w["text"].isdigit():
                found = int(w["text"])
        if found is None:  # fall back to a trailing number on the last text line
            lines = [ln.strip() for ln in (p.text or "").splitlines() if ln.strip()]
            if lines and lines[-1].isdigit():
                found = int(lines[-1])
            elif lines and lines[0].isdigit() and len(lines[0]) <= 4:
                found = int(lines[0])
        if found is not None:
            out[p.page_no] = found
    return out


def page_offset(pages: list) -> int | None:
    """Most common (PDF page_no - printed page number); None when no printed numbers."""
    printed = printed_page_numbers(pages)
    if not printed:
        return None
    return Counter(pn - num for pn, num in printed.items()).most_common(1)[0][0]


def _alias_map(aliases: dict[str, str] | None) -> dict[str, str]:
    m = {_norm(k): v for k, v in EXTRA_TITLES.items()}
    if aliases:
        m.update({_norm(k): v for k, v in aliases.items()})
    return m


def parse_toc_lines(lines: list[str], aliases: dict[str, str]) -> list[tuple[str, str, int]]:
    """(section_key, title, printed page) for ToC lines whose title is a known alias."""
    out: list[tuple[str, str, int]] = []
    clean = [ln for ln in lines if ln.strip()]
    i = 0
    while i < len(clean):
        hit = None
        step = 1
        for cand, st in ((clean[i], 1), (f"{clean[i]} {clean[i + 1]}" if i + 1 < len(clean) else "", 2)):
            if not cand:
                continue
            norm = _norm(cand)
            if _GROUP_PREFIX.match(norm):
                continue
            m = _TOC_LINE.match(norm)
            if not m:
                continue
            title = m["title"].strip().rstrip(". ").strip()
            key = aliases.get(title)
            if key:
                hit = (key, title, int(m["printed"]))
                step = st
                break
        if hit:
            out.append(hit)
            i += step
        else:
            i += 1
    return out


@dataclass
class TocRoute:
    offset: int | None
    toc_pages: list[int] = field(default_factory=list)
    # section_key -> (start_pdf_page, end_pdf_page)
    ranges: dict[str, tuple[int, int]] = field(default_factory=dict)
    printed: dict[str, int] = field(default_factory=dict)

    @property
    def usable(self) -> bool:
        return len(self.ranges) >= MIN_ENTRIES

    def topic_range(self, topic: str) -> tuple[int, int] | None:
        spans = [self.ranges[k] for k in TOPIC_SECTIONS.get(topic, (topic,)) if k in self.ranges]
        if not spans:
            return None
        return min(s for s, _ in spans), max(e for _, e in spans)


def build_toc_route(pages: list, aliases: dict[str, str] | None = None, page_count: int | None = None) -> TocRoute:
    """Parse the ToC of a document's pages (objects with page_no, text, words_json, height_pt)."""
    amap = _alias_map(aliases)
    pages = sorted(pages, key=lambda p: p.page_no)
    total = page_count or (pages[-1].page_no if pages else 0)
    scored = [(p, parse_toc_lines((p.text or "").splitlines(), amap)) for p in pages[:TOC_SEARCH_PAGES]]
    if not scored:
        return TocRoute(None)
    best = max(range(len(scored)), key=lambda i: (len(scored[i][1]), -i))
    entries: dict[str, int] = {}
    toc_pages: list[int] = []
    if scored[best][1]:
        i = best
        while i < len(scored) and scored[i][1]:
            toc_pages.append(scored[i][0].page_no)
            for key, _title, printed in scored[i][1]:
                entries.setdefault(key, printed)
            i += 1
    offset = page_offset(pages)
    route = TocRoute(offset=offset, toc_pages=toc_pages, printed=dict(entries))
    if offset is None or len(entries) < MIN_ENTRIES:
        return route
    starts = sorted(((printed + offset, key) for key, printed in entries.items()))
    starts = [(s, k) for s, k in starts if 1 <= s <= total]
    for idx, (start, key) in enumerate(starts):
        end = starts[idx + 1][0] - 1 if idx + 1 < len(starts) else total
        route.ranges[key] = (start, max(start, end))
    return route


def load_aliases(config_dir) -> dict[str, str]:
    import yaml

    with open(config_dir / "rhp_sections.yaml", encoding="utf-8") as f:
        entries = yaml.safe_load(f)
    return {a: e["key"] for e in entries for a in e["aliases"]}


def focus_pages(refs: list, routes: dict[int, TocRoute], target_sections: list[str] | tuple[str, ...],
                margin: int = 1) -> list:
    """Keep routed page refs that fall inside the ToC range of one of ``target_sections``
    (+/- ``margin`` pages). Refs of documents without a usable ToC are kept. Returns ``refs``
    unchanged if the result would be empty or nothing was narrowed."""
    if not refs or not target_sections:
        return refs
    kept = []
    narrowed = False
    for ref in refs:
        route = routes.get(ref.document_id)
        if route is None or not route.usable:
            kept.append(ref)
            continue
        spans = [route.ranges[k] for k in target_sections if k in route.ranges]
        if not spans:
            kept.append(ref)
            continue
        if any(s - margin <= ref.page_no <= e + margin for s, e in spans):
            kept.append(ref)
        else:
            narrowed = True
    if not kept or not narrowed:
        return refs
    return kept
