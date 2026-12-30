"""RHP-only profile tables for the IC note: Board of Directors, Products / business segments
and Business highlights.

Everything here is deterministic and reads only the RHP's own pages. Sections are located through
the table-of-contents routing stored in ``section_spans`` (header-scan fallback), the relevant
pages are parsed with regular patterns that follow standard SEBI ICDR drafting ("Brief profiles of
our Directors", numbered product categories, overview statements), and every value keeps the
verbatim quote and PDF page it came from. A value is kept only when its quote is found on the
cited page; otherwise the cell reads ``Not disclosed in RHP``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

NOT_DISCLOSED = "Not disclosed in RHP"

_APOS = {"\u2019": "'", "\u2018": "'", "\u02bc": "'", "\u00b4": "'"}


def _norm(text: str) -> str:
    s = text or ""
    for a, b in _APOS.items():
        s = s.replace(a, b)
    s = s.replace("\u201c", '"').replace("\u201d", '"').replace("\u2013", "-").replace("\u2014", "-")
    return " ".join(s.split()).lower()


def quote_on_page(quote: str, page_text: str) -> bool:
    q = _norm(quote)
    return bool(q) and q in _norm(page_text)


@dataclass
class Cell:
    value: str
    page: int | None = None
    quote: str = ""
    verified: bool = False

    @property
    def shown(self) -> str:
        return self.value if self.verified and self.value else NOT_DISCLOSED


MISSING = Cell("")


@dataclass
class Director:
    name: Cell
    designation: Cell
    since: Cell
    education: Cell
    experience: Cell
    roles: Cell
    promoter: bool = False


@dataclass
class Segment:
    name: Cell
    description: Cell
    products: Cell


@dataclass
class Highlight:
    metric: str
    value: Cell
    as_of: Cell


@dataclass
class ProfileTables:
    board: list[Director] = field(default_factory=list)
    board_pages: tuple[int, ...] = ()
    segments: list[Segment] = field(default_factory=list)
    segment_pages: tuple[int, ...] = ()
    highlights: list[Highlight] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)


_PAGE_NO_LINE = re.compile(r"^\s*\d{1,3}\s*$", re.M)


def _strip_page_numbers(text: str) -> str:
    """Blank out lines that hold only a printed page number, keeping offsets stable."""
    return _PAGE_NO_LINE.sub(lambda m: " " * len(m.group(0)), text)


class _Doc:
    """RHP pages joined into one string, with an offset -> page map."""

    def __init__(self, pages: dict[int, str]):
        pages = {p: _strip_page_numbers(t or "") for p, t in pages.items()}
        self.pages = pages
        self.starts: list[tuple[int, int]] = []
        parts = []
        pos = 0
        for p in sorted(pages):
            t = pages[p] or ""
            self.starts.append((pos, p))
            parts.append(t)
            pos += len(t) + 1
        self.text = "\n".join(parts)

    def page_at(self, offset: int) -> int:
        page = self.starts[0][1] if self.starts else 0
        for start, p in self.starts:
            if start <= offset:
                page = p
            else:
                break
        return page

    def cell(self, value: str, quote: str, offset: int) -> Cell:
        page = self.page_at(offset)
        ok = quote_on_page(quote, self.pages.get(page, ""))
        if not ok:  # the quote runs over a page break
            joined = (self.pages.get(page, "") or "") + "\n" + (self.pages.get(page + 1, "") or "")
            ok = quote_on_page(quote, joined)
        return Cell(" ".join((value or "").split()), page, " ".join((quote or "").split()), ok)


def _find_header_pages(pages: dict[int, str], header: str) -> list[int]:
    pat = re.compile(r"^\s*" + re.escape(header) + r"\s*$", re.M | re.I)
    return [p for p in sorted(pages) if pat.search(pages[p] or "")]


_SECTION_TITLES = [
    ("industry_overview", "INDUSTRY OVERVIEW"),
    ("our_business", "OUR BUSINESS"),
    ("key_regulations", "KEY REGULATIONS AND POLICIES"),
    ("history_and_corporate_structure", "HISTORY AND CERTAIN CORPORATE MATTERS"),
    ("our_management", "OUR MANAGEMENT"),
    ("our_promoters", "OUR PROMOTERS AND PROMOTER GROUP"),
]


def locate_sections(pages: dict[int, str], spans: dict[str, tuple[int, int]]) -> dict[str, tuple[int, int]]:
    """Section ranges from ToC routing; header-scan fallback when a span is missing."""
    out = dict(spans)
    heads = sorted((p, key) for key, title in _SECTION_TITLES for p in _find_header_pages(pages, title))
    for key, title in _SECTION_TITLES:
        if key in out:
            continue
        hits = _find_header_pages(pages, title)
        if not hits:
            continue
        start = hits[0]
        later = [p for p, _k in heads if p > start]
        out[key] = (start, (later[0] - 1) if later else max(pages))
    return out


def _sub(pages: dict[int, str], rng: tuple[int, int] | None, pad: int = 0) -> dict[int, str]:
    if rng is None:
        return {}
    lo, hi = rng[0] - pad, rng[1] + pad
    return {p: t for p, t in pages.items() if lo <= p <= hi}


# --- Board of Directors ------------------------------------------------------------------------

_NAME = r"[A-Z][A-Za-z.'\u2019\-]*(?:\s+[A-Z][A-Za-z.'\u2019\-]*){0,6}"
_PROFILE_START = re.compile(
    r"(?:^|\n|(?<=\. ))(?P<name>" + _NAME + r")\s+is\s+(?:the|a|an)\s+"
    r"(?P<desig>[^.\n]{3,120}?)\s+of\s+(?:our|the)\s+Company\.",
)
_SINCE = re.compile(
    r"associated\s+with\s+(?:our|the)\s+Company\s+since\s+"
    r"(?P<since>[A-Z][a-z]+\s+\d{1,2},\s*\d{4}|\d{1,2}\s+[A-Z][a-z]+,?\s+\d{4}|[A-Z][a-z]+\s+\d{4})"
)
_EXP = re.compile(
    r"(?:(?P<qual>over|more than|around|about|nearly)\s+)?(?P<years>\d+)\+?\s+years\s+of\s+"
    r"(?:experience|expertise)(?:\s+(?:in|across|of))?\s*(?P<field>[^.]*)",
    re.I,
)
_EDU_WORDS = re.compile(
    r"\b(degree|diploma|bachelor|master|doctor|ph\.?\s?d|qualified|chartered accountant|"
    r"examination|fellow|membership of the institute|graduate|certificate|certified|"
    r"programme in management|program in management)\b",
    re.I,
)
_ROLE_WORDS = re.compile(
    r"\b(associated with|served|serving|member of the faculty|previously|currently|prior to|"
    r"worked|founded|co-founded|director of)\b",
    re.I,
)
_DUTY_WORDS = re.compile(
    r"\b(responsible for|leads|manages|heads|oversees|in charge of)\b", re.I,
)
_BOARD_ROW = re.compile(
    r"(?:^|\n)\s*(?P<no>\d{1,2})\.\s*\n\s*(?P<name>[^\n]+?)\s*\n(?:[^\n]*\n){0,3}?\s*Designation:\s*"
    r"(?P<desig>.+?)(?=\n\s*\n|\n\s*Address)",
    re.S,
)


def _sentences(text: str) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for m in re.finditer(
        r".+?(?:(?<!\bCo)(?<!\bLtd)(?<!\bPvt)(?<!\bMr)(?<!\bMrs)(?<!\bDr)(?<!\bNo)(?<!\bInc)"
        r"(?<!\bSr)(?<!\bJr)(?<!\bSt)\.(?=\s+[A-Z\\u2018\\u201c\"(])|$)",
        text, re.S,
    ):
        if m.group(0).strip():
            out.append((m.start(), m.group(0)))
    return out


def _clean(s: str) -> str:
    return " ".join((s or "").split()).strip()


def _shorten(text: str, limit: int) -> str:
    text = _clean(text)
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(",;:")
    return cut + " \u2026"


def _strip_pronoun(s: str) -> str:
    s = _clean(s)
    s = re.sub(r"^(?:Additionally,\s+)?(?:He|She)\s+(?:has\s+|was\s+|is\s+)?(?:also\s+)?", "", s)
    return s[0].upper() + s[1:] if s else s


def _experience_text(m: re.Match) -> str:
    years = m.group("years")
    fld = _clean(m.group("field") or "").strip(" ,;")
    fld = re.sub(r"^the\s+", "", fld)
    fld = re.split(r"\s+and (?:was|is|has|had)\b", fld)[0].strip(" ,;")
    prefix = "Over " if (m.group("qual") or "").lower() in ("over", "more than") else ""
    if "+" in m.group(0).split("years")[0]:
        years += "+"
    return f"{prefix}{years} years" + (f" \u2013 {fld}" if fld else "")


def _promoter_names(pages: dict[int, str], spans: dict[str, tuple[int, int]]) -> list[str]:
    for p in sorted(pages)[:6]:
        t = " ".join((pages[p] or "").split())
        m = re.search(r"OUR PROMOTERS?:\s*(.+?)(?=\s+(?:DETAILS|INITIAL|TYPE|THE)\b|$)", t)
        if m:
            parts = re.split(r",\s*(?:AND\s+)?|\s+AND\s+", m.group(1), flags=re.I)
            names = [x.strip(" .") for x in parts if len(x.strip(" .")) > 2]
            if names:
                return names
    mgmt = spans.get("our_management")
    if mgmt:
        joined = " ".join(" ".join((pages.get(p) or "").split()) for p in range(mgmt[0], mgmt[1] + 1))
        m = re.search(r"Except\s+(.+?),?\s+who (?:are|is) also (?:the )?Promoters?", joined)
        if m:
            return [x.strip() for x in re.split(r",\s*(?:and\s+)?|\s+and\s+", m.group(1)) if x.strip()]
    return []


def parse_board(
    pages: dict[int, str], spans: dict[str, tuple[int, int]]
) -> tuple[list[Director], tuple[int, ...], list[str]]:
    spans = locate_sections(pages, spans)
    mgmt = spans.get("our_management")
    if mgmt is None:
        return [], (), ["Our Management section not located"]
    doc = _Doc(_sub(pages, mgmt, pad=1))
    text = doc.text
    rejected: list[str] = []

    table_rows: list[tuple[str, str, int]] = []
    for m in _BOARD_ROW.finditer(text):
        nm = _clean(m.group("name"))
        dg = _clean(m.group("desig")).rstrip("*^#\u2020 ")
        if nm and len(nm) < 80 and not nm.lower().startswith("designation"):
            table_rows.append((nm, dg, m.start("name")))

    profiles: dict[str, tuple[int, int, str]] = {}
    prof_at = re.search(r"Brief profiles of (?:our|the) Directors", text, re.I)
    if prof_at:
        end_m = re.search(
            r"Relationship between Directors|Brief profiles of (?:our|the) Key Managerial|"
            r"\n\s*Key Managerial Personnel\s*\n",
            text[prof_at.end():], re.I,
        )
        end = prof_at.end() + end_m.start() if end_m else len(text)
        base = prof_at.end()
        region = text[base:end]
        starts = list(_PROFILE_START.finditer(region))
        for i, m in enumerate(starts):
            s = m.start("name")
            e = starts[i + 1].start("name") if i + 1 < len(starts) else len(region)
            profiles[_norm(m.group("name"))] = (base + s, base + e, m.group("desig"))

    promoters = _promoter_names(pages, spans)

    order: list[tuple[str, str | None, int | None]] = [(n, d, o) for n, d, o in table_rows]
    for key, (s, _e, _d) in profiles.items():
        if not any(_norm(n) == key for n, _d2, _o in order):
            m = _PROFILE_START.search(text, max(0, s - 1))
            order.append((_clean(m.group("name")) if m else key, None, s))

    directors: list[Director] = []
    for nm, table_desig, table_off in order:
        prof = profiles.get(_norm(nm))
        name_cell = desig = since = edu = exp = roles = None
        if prof:
            s, e, pdesig = prof
            body = text[s:e]
            name_cell = doc.cell(nm, nm, s)
            desig = doc.cell(_clean(pdesig).rstrip("*^# "), pdesig, s)
            sm = _SINCE.search(body)
            if sm:
                since = doc.cell(_clean(sm.group("since")), sm.group(0), s + sm.start())
            edu_parts: list[tuple[int, str]] = []
            role_parts: list[tuple[int, str]] = []
            exp_sent: tuple[int, re.Match] | None = None
            for off, sent in _sentences(body):
                cs = _clean(sent)
                if not cs or (off == 0 and cs.startswith(nm)):
                    continue
                if sm and sm.group(0) in sent:
                    continue
                em = _EXP.search(cs)
                if exp_sent is None and em:
                    exp_sent = (off, em)
                    tail = cs[em.start() + len(em.group(0).rstrip(".")):].strip(" .")
                    if not tail:
                        fm = re.search(r"\s+and (?:was|is|has|had)\b.*$", em.group("field") or "")
                        if fm:
                            tail = fm.group(0).strip()[4:].strip(" .")
                    if tail and _ROLE_WORDS.search(tail):
                        role_parts.append((off + cs.find(tail), tail[0].upper() + tail[1:] + "."))
                    continue
                if _EDU_WORDS.search(cs) and not re.search(r"\b(previously|currently) associated\b", cs, re.I):
                    edu_parts.append((off, cs))
                    continue
                if _ROLE_WORDS.search(cs) or _DUTY_WORDS.search(cs):
                    role_parts.append((off, cs))
            if edu_parts:
                off, first = edu_parts[0]
                joined = " ".join(_strip_pronoun(x) for _o, x in edu_parts)
                edu = doc.cell(_shorten(joined, 300), first, s + off)
            if exp_sent:
                off, em = exp_sent
                exp = doc.cell(_shorten(_experience_text(em), 220), em.group(0).strip(), s + off + em.start())
            if role_parts:
                off, first = role_parts[0]
                joined = " ".join(_strip_pronoun(x) for _o, x in role_parts)
                roles = doc.cell(_shorten(joined, 900), first, s + off)
        if name_cell is None and table_off is not None:
            name_cell = doc.cell(nm, nm, table_off)
        if desig is None and table_desig and table_off is not None:
            desig = doc.cell(table_desig, table_desig, table_off)
        if since is None and table_off is not None:
            row_end = text.find("DIN:", table_off)
            row = text[table_off: row_end if row_end > 0 else table_off + 1500]
            pm = re.search(r"Period of directorship:\s*Since\s+([^\n]+)", row)
            if pm:
                since = doc.cell(_clean(pm.group(1)), pm.group(0), table_off + pm.start())
        d = Director(
            name=name_cell or MISSING,
            designation=desig or MISSING,
            since=since or MISSING,
            education=edu or MISSING,
            experience=exp or MISSING,
            roles=roles or MISSING,
            promoter=any(_norm(nm) == _norm(p) for p in promoters),
        )
        for label in ("name", "designation", "since", "education", "experience", "roles"):
            c = getattr(d, label)
            if c.value and not c.verified:
                rejected.append(f"board {nm} {label}: quote not found on p.{c.page}")
        directors.append(d)
    used = tuple(sorted({c.page for d in directors for c in (d.name, d.since) if c.page}))
    return directors, used, rejected


# --- Products / business segments --------------------------------------------------------------

_CATEGORY_LEAD = re.compile(
    r"(?:products|offerings|business(?:es)?|operations)\s+(?:are|can be|may be)\s+"
    r"(?:classified|categorised|categorized|divided|grouped|organised|organized)\s+into\s+"
    r"(?:the\s+)?following\s+(?:categories|segments|verticals|businesses|divisions)\s*:?",
    re.I,
)
_NUM_ITEM = re.compile(
    r"(?:^|\n)\s*(?:\(?\d{1,2}[\).]|\(?[ivx]{1,4}\)|[\u2022\u25cf\-\u2013])\s*\n?\s*"
    r"(?P<name>[A-Z][A-Za-z/&\- ]{2,60}?)\s*[\u2013\u2014\-:]\s+(?=[A-Z\u2018\u201c\"(])",
)
_SUB_ITEM = re.compile(r"(?:^|\n)\s*\(?[a-z][\).]\s*\n?\s*(?P<name>[A-Z][^\n\u2013\-]{2,50}?)\s*[\u2013\u2014\-]\s+")
_EXAMPLES = re.compile(
    r"(?:examples? of [^.]{0,80}? (?:include|are)|such as|for example|brand name\s*[\u2013\u2014\-:]?)\s*(?P<list>[^.]+)",
    re.I,
)
_SEGMENT_END = re.compile(
    r"\n\s*(?:RESEARCH AND DEVELOPMENT|OUR CUSTOMERS|OUR STRATEG|MANUFACTURING|RAW MATERIALS|\d+\s*$)"
)


def _title_segment(name: str) -> str:
    from saakshya.extract.guards import smart_title

    n = _clean(name)
    return smart_title(n) if n == n.lower() or n == n.upper() else n[0].upper() + n[1:]


def _product_names(desc: str) -> list[str]:
    names: list[str] = []
    for m in _EXAMPLES.finditer(desc):
        lst = m.group("list")
        # parenthesised product names: "hand-held imaging systems (Bloodhound, Gazehound)"
        parens = re.findall(r"\(([^()]{2,80})\)", lst)
        if parens:
            for grp in parens:
                for part in re.split(r",|\band\b", grp):
                    part = part.strip(" .")
                    if part and not part.startswith(("\"", "\u201c")) and len(part) < 50:
                        names.append(part)
        else:
            for part in re.split(r",|;|\band\b", lst):
                part = re.sub(r"^(?:the|our)\s+", "", part.strip(" ."), flags=re.I)
                if part and len(part) < 60:
                    names.append(part)
    # brand name - WaveStrike
    for m in re.finditer(r"brand name\s*[\u2013\u2014\-:]\s*([A-Z][\w\-]+)", desc):
        if m.group(1) not in names:
            names.append(m.group(1))
    for m in re.finditer(r"(?:tracking|detection) system\s*[–—\-]\s*([A-Z][\w\-]+)", desc):
        if m.group(1) not in names:
            names.append(m.group(1))
    out: list[str] = []
    for n in names:
        if n not in out:
            out.append(n)
    return out


def parse_segments(
    pages: dict[int, str], spans: dict[str, tuple[int, int]]
) -> tuple[list[Segment], tuple[int, ...], list[str]]:
    spans = locate_sections(pages, spans)
    biz = spans.get("our_business")
    if biz is None:
        return [], (), ["Our Business section not located"]
    doc = _Doc(_sub(pages, biz))
    text = doc.text
    rejected: list[str] = []
    lead = _CATEGORY_LEAD.search(text)
    segments: list[Segment] = []
    if lead:
        region_start = lead.end()
        items = list(_NUM_ITEM.finditer(text, region_start))
        # keep only the consecutive numbered run that starts right after the lead-in
        run: list[re.Match] = []
        for m in items:
            if not run and m.start() - region_start > 200:
                break
            if run and m.start() - run[-1].end() > 3000:
                break
            run.append(m)
        for i, m in enumerate(run):
            s = m.end()
            if i + 1 < len(run):
                e = run[i + 1].start()
            else:
                stop = _SEGMENT_END.search(text, s)
                e = stop.start() if stop else min(len(text), s + 3000)
            body = text[s:e]
            name = _clean(m.group("name"))
            desc = _clean(body)
            head = body.strip()[:70]
            first_sent = head[: len(head) - 12] if len(head) > 30 else head
            prods = _product_names(desc)
            seg = Segment(
                name=doc.cell(_title_segment(name), name, m.start("name")),
                description=doc.cell(_shorten(desc, 760), _clean(first_sent)[:120].rsplit(" ", 1)[0] if len(_clean(first_sent)) > 120 else _clean(first_sent), s),
                products=doc.cell("; ".join(prods), prods[0], s) if prods else MISSING,
            )
            if prods:
                # verify each product name on the segment pages
                seg_pages = "\n".join(doc.pages.get(p, "") or "" for p in range(doc.page_at(s) - 1, doc.page_at(e) + 1))
                bad = [x for x in prods if not quote_on_page(x, seg_pages)]
                if bad:
                    rejected.append(f"segment {name}: product names not found {bad}")
                    seg.products = Cell("; ".join(x for x in prods if x not in bad), seg.products.page,
                                        "", bool([x for x in prods if x not in bad]))
            for label, c in (("name", seg.name), ("description", seg.description)):
                if c.value and not c.verified:
                    rejected.append(f"segment {name} {label}: quote not found on p.{c.page}")
            segments.append(seg)
    if not segments:
        # fallback: bullet list "<Segment> Systems – <description>" under a diversification heading
        for m in re.finditer(
            r"(?:^|\n)\s*[\u2022\u25cf]\s*\n?\s*(?P<name>[A-Z][A-Za-z/&\- ]{2,50}?(?:Systems|Segment|Division|Business|Products|Services))\s*[\u2013\u2014\-]\s*(?P<desc>[^\u2022]+?)(?=\n\s*[\u2022\u25cf]|\n\s*\n\s*[A-Z][^\n]{0,60}\n|$)",
            text,
        ):
            name = _clean(m.group("name"))
            desc = _clean(m.group("desc"))
            prods = _product_names(desc)
            segments.append(Segment(
                name=doc.cell(_title_segment(name), name, m.start("name")),
                description=doc.cell(_shorten(desc, 760), desc[:80].rsplit(" ", 1)[0], m.start("desc")),
                products=doc.cell("; ".join(prods), prods[0], m.start("desc")) if prods else MISSING,
            ))
    used = tuple(sorted({s.name.page for s in segments if s.name.page}))
    return segments, used, rejected
    scan: list[int] = []
    for k in order:
        lo, hi = spans[k]
        scan.extend(p for p in range(lo, hi + 1) if p in pages and p not in scan)
    # incorporation is often stated in the history section or on the cover
    scan_inc = sorted(set(scan) | set(p for p in pages if p <= 5))
    for metric, pat in _HIGHLIGHT_PATTERNS:
        for p in (scan_inc if metric == "Incorporation" else scan):
            text = _strip_page_numbers(pages.get(p) or "")
            flat = text
            for m in pat.finditer(flat):
                quote = m.group("value")
                if metric == "Incorporation" and "certificate" in m.group(0).lower():
                    before = " ".join(flat[max(0, m.start() - 300): m.start()].split()).lower()
                    if "originally incorporated" not in before:
                        continue
                elif metric == "Incorporation":
                    ctx = flat[max(0, m.start() - 80): m.start()].lower()
                    if "subsidiar" in ctx or "company was" not in ctx and "we were" not in ctx and "company" not in ctx:
                        continue
                    if not re.search(r"\d{4}", quote):
                        continue
                sent = _sentence_around(flat, m.start(), m.end())
                asof = MISSING
                am = _ASOF.search(sent) or _PERIOD.search(sent)
                if am:
                    asof = Cell(_clean(am.group("asof")), p, _clean(am.group(0)), quote_on_page(am.group(0), pages.get(p, "")))
                cell = Cell(_highlight_value(metric, m), p, _clean(quote), quote_on_page(quote, pages.get(p, "")))
                if not cell.verified:
                    rejected.append(f"highlight {metric}: quote not found on p.{p}")
                    continue
                prev = found.get(metric)
                # prefer the most specific statement (a full date beats a bare year)
                if prev is None or (metric == "Incorporation" and len(cell.value) > len(prev.value.value)):
                    found[metric] = Highlight(metric, cell, asof)
                if metric != "Market position":
                    break
            if metric in found and metric != "Market position":
                break
    highlights: list[Highlight] = []
    for metric, _pat in _HIGHLIGHT_PATTERNS:
        items = found.get(metric, [])
        if not items:
            continue
        if metric == "Incorporation":
            items = sorted(items, key=lambda h: -len(h.value.value))
            highlights.append(items[0])
            continue
        seen: set[str] = set()
        for h in items:
            key = _norm(h.value.value)
            if key in seen:
                continue
            seen.add(key)
            highlights.append(h)
            if metric != "Market position" or len(seen) >= 2:
                break
    return highlights, rejected


def build_profile_tables(pages: dict[int, str], spans: dict[str, tuple[int, int]]) -> ProfileTables:
    board, bpages, r1 = parse_board(pages, spans)
    segs, spages, r2 = parse_segments(pages, spans)
    highs, r3 = parse_highlights(pages, spans)
    return ProfileTables(
        board=board, board_pages=bpages, segments=segs, segment_pages=spages,
        highlights=highs, rejected=[*r1, *r2, *r3],
    )


# --- Business highlights -----------------------------------------------------------------------

_DATE = r"(?:[A-Z][a-z]+\s+\d{1,2},\s*\d{4}|\d{1,2}\s+[A-Z][a-z]+,?\s+\d{4})"

# (metric label, regex with a "value" group)
_HIGHLIGHT_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("Incorporation", re.compile(
        r"(?:incorporated\s+(?:on\s+|in\s+)?|(?:originally\s+)?certificate of incorporation dated\s+)"
        r"(?P<value>" + _DATE + r"|[A-Z][a-z]+\s+\d{4}|\d{4})")),
    ("Systems deployed", re.compile(
        r"(?P<value>(?:over|more than)\s+[\d,]+\+?\s+(?:[a-z]+\s+)?systems\s+deployed|"
        r"deployed\s+(?:over|more than)\s+[\d,]+\+?\s+(?:[a-z]+\s+)?systems)", re.I)),
    ("Countries served", re.compile(
        r"(?P<value>(?:across|in)\s+\d+\s+countries)", re.I)),
    ("Export market share", re.compile(
        r"(?P<value>market share of [^.%]{3,80}? exports [^.%]{0,40}?\s+was\s+[\d.]+%\s+in terms of \w+)", re.I)),
    ("Market position", re.compile(
        r"(?P<value>(?:(?:is|are)|positioning (?:it|us|the company) as)\s+(?:the\s+)?"
        r"(?:largest|leading|one of the (?:largest|leading))\s+"
        r"(?:manufacturer|supplier|exporter|provider|player)s?[^.]{0,220})", re.I)),
    ("Export control status", re.compile(
        r"(?P<value>free from (?:export restrictions under "
        r")?(?:International Traffic in Arms Regulations\s*\(\s*[\u201c\"]?ITAR[\u201d\"]?\s*\)|ITAR))", re.I)),
    ("Defence procurement eligibility", re.compile(
        r"(?P<value>(?:We|Our Company|The Company)\s+(?:are|is)\s+(?:an?\s+)?(?:approved\s+)?(?:supplier|vendor)s?\s+under\s+"
        r"(?:the\s+)?IDDM(?:\s+category)?)", re.I)),
    ("Intellectual property", re.compile(
        r"(?P<value>(?:own|owns)\s+100%\s+of\s+(?:our|its|their)\s+intellectual property)", re.I)),
]

_ASOF = re.compile(r"as of\s+(?P<asof>" + _DATE + r")", re.I)
_PERIOD = re.compile(
    r"(?P<asof>between\s+FY\s?\d{2,4}\s+and\s+FY\s?\d{2,4}|"
    r"over the period of\s+[A-Z][a-z]+\s+\d{4}\s+to\s+[A-Z][a-z]+\s+\d{4}|"
    r"since\s+Fiscal\s+\d{4}|in\s+Fiscal\s+\d{4})", re.I,
)


def _sentence_around(text: str, start: int, end: int) -> str:
    lo = max(text.rfind(". ", 0, start), text.rfind("\n\n", 0, start))
    ends = [x for x in (text.find(". ", end), text.find(".\n", end)) if x >= 0]
    hi = min(ends) if ends else len(text)
    return text[lo + 1 if lo >= 0 else 0: hi + 1]


def _highlight_value(metric: str, m: re.Match) -> str:
    v = _clean(m.group("value"))
    if metric == "Systems deployed":
        n = re.search(r"[\d,]+\+?", v)
        kind = re.search(r"\d\+?\s+([a-z]+)\s+systems", v)
        qual = "Over " if re.search(r"over|more than", v, re.I) else ""
        num = n.group(0)
        return f"{qual}{num} " + (f"{kind.group(1)} systems deployed" if kind else "systems deployed")
    if metric == "Export market share":
        pct = re.search(r"[\d.]+%", v)
        basis = re.search(r"in terms of (\w+)", v)
        what = re.search(r"market share of (.+?)\s+was\s", v, re.I)
        if pct and what:
            return f"{pct.group(0)} \u2013 {what.group(1)}" + (f" (by {basis.group(1)})" if basis else "")
        return v
    if metric == "Countries served":
        return f"{re.search(r'\d+', v).group(0)} countries"
    if metric == "Market position":
        v = re.sub(r"^(?:(?:is|are)|positioning (?:it|us|the company) as)\s+", "", v, flags=re.I)
        v = re.split(r",\s*(?:positioning|making|which)\b", v)[0]
        v = re.sub(r"\s+(?:in terms of|,)$", "", v).strip(" ,;")
        return v[0].upper() + v[1:]
    if metric == "Export control status":
        return "Free from ITAR (International Traffic in Arms Regulations) export restrictions"
    if metric == "Defence procurement eligibility":
        return "Supplier under IDDM (Indigenously Designed, Developed and Manufactured)"
    if metric == "Intellectual property":
        return "Owns 100% of its intellectual property"
    return v


def parse_highlights(
    pages: dict[int, str], spans: dict[str, tuple[int, int]]
) -> tuple[list[Highlight], list[str]]:
    spans = locate_sections(pages, spans)
    order = [k for k in ("our_business", "history_and_corporate_structure") if k in spans]
    rejected: list[str] = []
    found: dict[str, list[Highlight]] = {}
    scan: list[int] = []
    for k in order:
        lo, hi = spans[k]
        scan.extend(p for p in range(lo, hi + 1) if p in pages and p not in scan)
    scan_inc = sorted(set(scan) | {p for p in pages if p <= 5})
    for metric, pat in _HIGHLIGHT_PATTERNS:
        for p in (scan_inc if metric == "Incorporation" else scan):
            flat = _strip_page_numbers(pages.get(p) or "")
            for m in pat.finditer(flat):
                quote = m.group("value")
                if metric == "Incorporation" and "certificate" in m.group(0).lower():
                    before = " ".join(flat[max(0, m.start() - 300): m.start()].split()).lower()
                    if "originally incorporated" not in before:
                        continue
                elif metric == "Incorporation":
                    ctx = " ".join(flat[max(0, m.start() - 90): m.start()].split()).lower()
                    if "subsidiar" in ctx and "company" not in ctx.split("subsidiar")[0][-40:]:
                        continue
                    if not re.search(r"\b(?:company|we)\b[^.]*$", ctx):
                        continue
                sent = _sentence_around(flat, m.start(), m.end())
                asof = MISSING
                am = _ASOF.search(sent) or _PERIOD.search(sent)
                if am:
                    asof = Cell(_clean(am.group("asof")), p, _clean(am.group(0)),
                                quote_on_page(am.group(0), pages.get(p, "")))
                cell = Cell(_highlight_value(metric, m), p, _clean(quote), quote_on_page(quote, pages.get(p, "")))
                if not cell.verified:
                    rejected.append(f"highlight {metric}: quote not found on p.{p}")
                    continue
                found.setdefault(metric, []).append(Highlight(metric, cell, asof))
    highlights: list[Highlight] = []
    for metric, _pat in _HIGHLIGHT_PATTERNS:
        items = found.get(metric, [])
        if not items:
            continue
        if metric == "Incorporation":
            items = sorted(items, key=lambda h: -len(h.value.value))
            highlights.append(items[0])
            continue
        seen: set[str] = set()
        for h in items:
            key = _norm(h.value.value)
            if key in seen:
                continue
            seen.add(key)
            highlights.append(h)
            if metric != "Market position" or len(seen) >= 2:
                break
    return highlights, rejected


def build_profile_tables(pages: dict[int, str], spans: dict[str, tuple[int, int]]) -> ProfileTables:
    board, bpages, r1 = parse_board(pages, spans)
    segs, spages, r2 = parse_segments(pages, spans)
    highs, r3 = parse_highlights(pages, spans)
    return ProfileTables(
        board=board, board_pages=bpages, segments=segs, segment_pages=spages,
        highlights=highs, rejected=[*r1, *r2, *r3],
    )


# --- Selling shareholders: shares offered, from the RHP's own offer tables ---------------------

_OFFER_TABLE_HEAD = re.compile(
    r"DETAILS OF THE SELLING SHAREHOLDERS|Approvals from the Selling Shareholders|"
    r"Number of Offered Shares",
    re.I,
)
_OFFER_ROW = re.compile(
    r"(?P<name>[A-Z][A-Za-z.'\u2019&\-]*(?:\s+(?:and\s+)?[A-Z][A-Za-z.'\u2019&\-]*){0,8}?)\s*\*?\s+"
    r"(?:(?:Promoter Group|Promoter|Investor|Other|Individual)\s+Selling\s+Shareholders?\s+)?"
    r"Up to\s+(?P<shares>[\d,]+)\s+Equity Shares",
)
_CAT_ROW = re.compile(
    r"(?P<cat>(?:Promoter Group|Promoter|Investor|Other|Individual)\s+Selling\s+Shareholders?)", re.I
)


def _name_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _norm(name).replace("*", "")).strip()


def parse_offer_table_shares(pages: dict[int, str]) -> dict[str, tuple[str, str, int, str]]:
    """name key -> (name, shares, page, category) from the RHP selling-shareholder offer tables."""
    out: dict[str, tuple[str, str, int, str]] = {}
    for p in sorted(pages):
        text = pages[p] or ""
        if not _OFFER_TABLE_HEAD.search(text):
            continue
        flat = " ".join(_strip_page_numbers(text).split())
        head = _OFFER_TABLE_HEAD.search(flat)
        region = flat[head.start():]
        for m in _OFFER_ROW.finditer(region):
            name = _clean(m.group("name")).strip(" *")
            # the name may carry leading column headers; drop known header words
            name = re.sub(
                r"^.*\b(?:ACQUISITION|resolution|letter|Shareholders|SHAREHOLDERS|NAME#?|Amount|OFFERED|Offered)\b\s*", "", name
            ).strip()
            if not name or len(name) < 3:
                continue
            cat_m = _CAT_ROW.search(m.group(0))
            key = _name_key(name)
            if key not in out:
                out[key] = (name, m.group("shares"), p, _clean(cat_m.group("cat")) if cat_m else "")
    return out


def complete_selling_shareholders(rows: list, offer: dict[str, tuple[str, str, int, str]]) -> list:
    """Fill share counts shown as 'Per RHP cover' from the RHP's selling-shareholder offer table."""
    from saakshya.extract.guards import SellingShareholderRow, smart_title

    if not rows or not offer:
        return rows
    fixed = []
    for r in rows:
        shares = r.shares
        if not re.search(r"\d", shares or ""):
            hit = offer.get(_name_key(r.name))
            if hit:
                shares = hit[1]
        fixed.append(SellingShareholderRow(name=r.name, category=r.category, shares=shares))
    return fixed


# --- Full selling-shareholder list from the RHP ---------------------------------------------
# The stored cover field can be cut short (Tonbo: 6 of 13 sellers survive the note's truncation),
# so the list is read from the RHP pages themselves: the cover's offer-for-sale paragraph gives
# full names and categories, and the "Approvals from the Selling Shareholders" consent table
# gives the complete list of sellers. Rows are matched on the shares offered.


@dataclass(frozen=True)
class SellerRow:
    name: str
    category: str
    shares: str  # as written, with thousands separators
    page: int


_COVER_OFS = re.compile(
    r"(?:OFFER\s+FOR\s+SALE|\bOFS\b).{0,200}?\bOF\s+(?:UP\s+TO\s+)?[\d,]+\s+EQUITY\s+SHARES",
    re.I | re.S,
)
_NAME_END = r"(?=\s*(?:,\s*(?:AND\s+)?UP\s+TO|\(|$)|\.\s*$|\.(?=\s+[A-Z]{3,}\s+[A-Z]{3,}))"
_COVER_ENTRY = re.compile(
    r"(?:UP\s+TO\s+)?(?P<shares>\d[\d,]*)\s+EQUITY\s+SHARES\b"
    r"(?:(?!\bBY\b|\bUP\s+TO\b)[\s\S]){0,160}?"
    r"\bBY\s+(?P<name>[A-Z0-9][\s\S]*?)" + _NAME_END,
    re.I,
)
_COVER_CAT = re.compile(
    r"\(\s*(?:COLLECTIVELY,?\s+)?(?:REFERRED\s+TO\s+AS\s+)?(?:THE\s+)?[\"\u201c']?\s*"
    r"(?P<cat>(?:PROMOTER\s+GROUP|PROMOTER|INVESTOR|OTHER|INDIVIDUAL)\s+SELLING\s+SHAREHOLDERS?)",
    re.I,
)
_CONSENT_HEAD = re.compile(r"Approvals\s+from\s+the\s+Selling\s+Shareholders", re.I)
_UPTO_LINE = re.compile(r"\bUp\s+to\s+([\d,]+)\s+Equity\s+Shares\b", re.I)
_MONTHS_RE = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
_ROW_TAIL = re.compile(
    rf"^(?:{_MONTHS_RE}\b.*|\d{{4}}|not\s+applicable\.?|n\.?a\.?|.*\b(?:bearing|face)\b.*|"
    rf"(?:value\s+)?of\s+₹.*|.*\beach\b.*)$",
    re.I,
)


def _shares_int(s: str) -> int | None:
    try:
        return int(str(s).replace(",", ""))
    except (TypeError, ValueError):
        return None


def parse_cover_sellers(pages: dict[int, str]) -> list[SellerRow]:
    """Selling shareholders from the RHP cover's offer-for-sale paragraph (the full page text,
    not the stored field value, which can be cut short). A category marker follows the names
    it covers."""
    from saakshya.extract.guards import smart_title

    doc = _Doc({p: pages[p] for p in sorted(pages) if p <= 4})
    text = doc.text
    m0 = _COVER_OFS.search(text)
    if m0 is None:
        return []
    start = m0.start()
    end_m = re.search(r"OFFERED\s+SHARES\W{0,3}\)", text[start:])
    region = text[start: start + (end_m.end() if end_m else min(len(text) - start, 6000))]
    cats = [(m.start(), m.group("cat")) for m in _COVER_CAT.finditer(region)]
    rows: list[SellerRow] = []
    for m in _COVER_ENTRY.finditer(region):
        name = " ".join(m.group("name").split()).strip(" ,*\"\u201c\u201d")
        if len(name) < 3:
            continue
        after = m.end("name")
        cat = next((c for pos, c in cats if pos >= after - 2), None)
        label = smart_title(re.sub(r"S$", "", cat.strip())) if cat else "Selling Shareholder"
        rows.append(SellerRow(smart_title(name), label, m.group("shares"), doc.page_at(start + m.start())))
    return rows


def parse_consent_sellers(pages: dict[int, str]) -> list[tuple[str, str, int]]:
    """(name, shares, page) from the 'Approvals from the Selling Shareholders' consent table,
    which lists every seller. Names wrap over lines; a row's name is the run of name lines
    before its 'Up to N Equity Shares' line, after the previous row's date columns."""
    for p in sorted(pages):
        lines = [_strip_page_numbers(x).strip() for x in (pages[p] or "").splitlines()]
        hi = next((i for i, x in enumerate(lines) if _CONSENT_HEAD.search(x)), None)
        if hi is None:
            continue
        start = next((i for i in range(hi, len(lines)) if lines[i].lower() == "resolution"), None)
        if start is None:
            continue
        out: list[tuple[str, str, int]] = []
        buf: list[str] = []
        in_tail = False
        for x in lines[start + 1:]:
            if not x:
                continue
            if x.startswith("*") or re.match(r"^Each of the Selling Shareholders", x):
                break
            m = _UPTO_LINE.search(x)
            if m:
                name = " ".join(" ".join(buf).split()).strip(" *")
                if name:
                    out.append((name, m.group(1), p))
                buf, in_tail = [], True
                continue
            if in_tail:
                if _ROW_TAIL.match(x):
                    continue
                in_tail = False
            buf.append(x)
        if out:
            return out
    return []


def full_selling_shareholders(pages: dict[int, str]) -> list[SellerRow]:
    """Every selling shareholder with category and shares offered, from the RHP.

    The consent table fixes the complete set and order; the cover paragraph supplies the full
    legal names and categories, matched on shares offered. Without a consent table the cover
    paragraph alone is used; without a cover paragraph the consent-table names are used."""
    from saakshya.extract.guards import smart_title

    cover = parse_cover_sellers(pages)
    consent = parse_consent_sellers(pages)
    if not consent:
        return cover
    pool: dict[int, list[SellerRow]] = {}
    for r in cover:
        n = _shares_int(r.shares)
        if n is not None:
            pool.setdefault(n, []).append(r)
    rows: list[SellerRow] = []
    for name, shares, page in consent:
        n = _shares_int(shares)
        hits = pool.get(n) if n is not None else None
        if hits:
            rows.append(hits.pop(0))
        else:
            rows.append(SellerRow(smart_title(name), "Selling Shareholder", shares, page))
    for left in pool.values():
        rows.extend(left)
    return rows


def selling_shareholder_pages(pages: dict[int, str]) -> tuple[int, ...]:
    """RHP pages the full selling-shareholder list is read from."""
    out = {r.page for r in parse_cover_sellers(pages)} | {pg for _n, _s, pg in parse_consent_sellers(pages)}
    return tuple(sorted(out))


# --- Ownership before the issue, promoters' holding, order book, governance flags ------------


@dataclass(frozen=True)
class OwnerRow:
    label: str
    shares: str | None  # as written
    pct: str | None
    page: int


_SHP_HEAD = re.compile(r"shareholding\s+pattern\s+of\s+our\s+Company|Our\s+shareholding\s+pattern", re.I)
_SHP_CATS = (
    ("A", re.compile(r"\(\s*A\s*\)\s+Promoters?\s+and\s+Promoter\s+Group", re.I), "Promoters and promoter group"),
    ("B", re.compile(r"\(\s*B\s*\)\s+Public\b", re.I), "Public shareholders"),
    ("C2", re.compile(r"\(\s*C\s*2\s*\)\s+Shares\s+held\s+by\s+(?:Employee\s+Trusts?|Custodians?)", re.I),
     "Employee trust"),
    ("T", re.compile(r"\bTotal\s+(?=\d)", re.I), "Total"),
)
_NUM_TOK = re.compile(r"\d[\d,]*(?:\.\d+)?|(?<!\w)-(?!\w)")


def _joined_numbers(tokens: list[str]) -> list[str]:
    """Re-join numbers split by line wraps ('1,06,42,30' + '0')."""
    out: list[str] = []
    for t in tokens:
        if out and t != "-" and out[-1] != "-" and "," in out[-1] and "." not in out[-1] \
                and len(out[-1].split(",")[-1]) < 3 and t.isdigit():
            out[-1] = out[-1] + t
        else:
            out.append(t)
    return out


def parse_shareholding(pages: dict[int, str]) -> list[OwnerRow]:
    """Owners before the issue from the RHP shareholding pattern table."""
    doc = _Doc(pages)
    text = doc.text
    for h in [m.start() for m in _SHP_HEAD.finditer(text)]:
        flat = " ".join(text[h: h + 9000].split())
        a = _SHP_CATS[0][1].search(flat)
        if not a:
            continue
        marks = []
        for key, rx, label in _SHP_CATS:
            m = rx.search(flat, a.start())
            if m:
                marks.append((m.start(), m.end(), key, label))
        marks.sort()
        rows: list[OwnerRow] = []
        for i, (s, e, key, label) in enumerate(marks):
            nxt = marks[i + 1][0] if i + 1 < len(marks) else min(len(flat), e + 400)
            toks = _joined_numbers(_NUM_TOK.findall(flat[e:nxt]))
            shares = pct = None
            if toks:
                # the first token is the number of shareholders unless it is already a share count
                nums = toks[1:] if len(toks) > 1 and toks[0] != "-" and "," not in toks[0] and "." not in toks[0] else toks
                shares = next((t for t in nums if t != "-" and ("," in t or (t.isdigit() and len(t) >= 4))), None)
                pct = next((t for t in nums if re.fullmatch(r"\d{1,3}\.\d{1,2}", t)), None)
            rows.append(OwnerRow(label, shares, pct, doc.page_at(h)))
            if key == "T":
                break
        if rows:
            return rows
    return []


_PROMOTERS_HOLD = re.compile(
    r"Promoters\s+hold\s+(?:in\s+aggregate\s+)?(?P<shares>\d[\d,]*)\s+Equity\s+Shares[^.]{0,120}?"
    r"(?:constitut\w*|represent\w*|aggregat\w*\s+to)\s+(?P<pct>\d{1,3}\.\d+)\s*%",
    re.I,
)


def parse_promoters_holding(pages: dict[int, str]) -> OwnerRow | None:
    doc = _Doc(pages)
    m = _PROMOTERS_HOLD.search(doc.text)
    if not m:
        return None
    return OwnerRow("of which promoters", m.group("shares"), m.group("pct"), doc.page_at(m.start()))


_ORDER_BOOK = re.compile(
    r"(?<!international\s\s)(?<!domestic\s\s)(?<!overseas\s\s)\border\s+book\s+(?:of|was|stood\s+at|amounted\s+to)\s+"
    r"(?:\u20b9|Rs\.?|INR)\s*(?P<val>\d[\d,]*(?:\.\d+)?)\s*(?P<scale>million|crore|lakhs?|billion)",
    re.I,
)


def parse_order_book(pages: dict[int, str]) -> tuple[str, str, int, str] | None:
    """(value as written, scale, page, quote) of the order book, if the RHP states one."""
    doc = _Doc(pages)
    m = _ORDER_BOOK.search(doc.text)
    if not m:
        return None
    return m.group("val"), m.group("scale").lower(), doc.page_at(m.start()), " ".join(m.group(0).split())


_GOV_PATTERNS = (
    ("delay in regulatory filings", re.compile(r"\b(?:delayed|delays?)\s+in\s+(?:making\s+)?(?:certain\s+)?(?:regulatory|statutory)\s+filings", re.I)),
    ("delay in payment of statutory dues", re.compile(r"\bdelays?\s+in\s+(?:payment\s+of\s+|depositing\s+)?statutory\s+dues", re.I)),
)
_LITIGATION = re.compile(
    r"outstanding\s+(?:legal\s+proceedings|litigation)|involved\s+in\s+certain\s+(?:outstanding\s+)?(?:legal|tax)\s+proceedings",
    re.I,
)


def parse_governance_flags(pages: dict[int, str], risk_span: tuple[int, int] | None = None) -> list[tuple[str, int, str]]:
    """(flag, page, quote) for statutory-delay and outstanding-litigation statements in the
    RHP risk factors (first occurrence of each)."""
    sub = pages if not risk_span else {p: t for p, t in pages.items() if risk_span[0] <= p <= risk_span[1]}
    doc = _Doc(sub or pages)
    out = []
    for label, rx in _GOV_PATTERNS:
        m = rx.search(doc.text)
        if m:
            s = max(0, m.start() - 40)
            out.append((label, doc.page_at(m.start()), " ".join(doc.text[s: m.end() + 120].split())))
    m = _LITIGATION.search(doc.text)
    if m:
        s = max(0, m.start() - 80)
        out.append(("outstanding litigation", doc.page_at(m.start()), " ".join(doc.text[s: m.end() + 120].split())))
    return out
