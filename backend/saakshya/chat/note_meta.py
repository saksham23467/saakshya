"""Deterministic answers about the structure and completeness of an IC note, and follow-ups."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class MetaRow:
    flags: dict[str, list[str]] = field(default_factory=dict)
    committee: bool = False


_ND = re.compile(r"\bnot\s+disclosed\b|\bundisclosed\b|\bno disclosure\b", re.I)
_MASK = re.compile(r"\bmasked\b", re.I)
_MISSING = re.compile(r"\[not available\]|\bMISSING\b|\bnot available\b|^\s*$")
_REVIEW = re.compile(r"\(under review\)|\[cites under-review:[^\]]*\]|\bneeds manual review\b|\bMANUAL[ _]REVIEW\b")
_REVIEW_STRONG = re.compile(r"\(under review\)|\[cites under-review:[^\]]*\]")


def normalize(q: str) -> str:
    q = (q or "").lower().replace("’", "'").replace("‘", "'")
    q = q.replace("what's", "what is").replace("whats", "what is").replace("there's", "there is")
    q = re.sub(r"[?!.,;:]+", " ", q)
    return " ".join(q.split())


_FOLLOW = re.compile(
    r"^(?:"
    r"yes(?: please)?(?: do)?|yeah|yep|yup|sure|ok(?:ay)?|alright|please(?: do)?|go ahead|do it|"
    r"(?:yes )?(?:please )?(?:tell|show|give) me (?:more|them|those|it|that|the list|details|more details)|"
    r"more(?: details| info| information)?(?: please)?|details|elaborate(?: on (?:that|this|it))?|"
    r"explain(?: more| that| this| it| further)?|continue|go on|list (?:them|those|it|all)|"
    r"which(?: ones?| of (?:them|those)| are (?:they|those))?(?: are)?|"
    r"what are (?:they|those)|where|why(?: is that| so)?|how so|and\b.*|also\b.*|what about\b.*|"
    r"how about\b.*|same for\b.*|now (?:for|in)\b.*|"
    r"(?:for |in )?(?:q[1-4] ?)?fy ?(?:20)?\d{2}"
    r")$"
)
_PERIOD = re.compile(r"\b(?:q[1-4]\s*fy\s*(?:20)?\d{2}|fy\s*(?:20)?\d{2}|h[12]\s*fy\s*(?:20)?\d{2})\b", re.I)


def is_followup(q: str) -> bool:
    n = normalize(q)
    if not n:
        return False
    return bool(_FOLLOW.match(n)) and len(n.split()) <= 10


def previous_question(history: list[dict] | None) -> str | None:
    """The latest earlier user question, with any later follow-ups folded into it."""
    users = [str(h.get("content") or "").strip() for h in (history or []) if h.get("role") == "user"]
    users = [u for u in users if u]
    if not users:
        return None
    start = len(users) - 1
    while start > 0 and is_followup(users[start]):
        start -= 1
    base = users[start]
    if is_followup(base):
        return None
    for u in users[start + 1:]:
        base = combine(base, u)
    return base


def _pure_continuation(q: str) -> bool:
    n = normalize(q)
    # Follow-ups that add no new subject or period.
    return is_followup(q) and not _PERIOD.search(n) and not re.match(
        r"^(and|also|what about|how about|same for|now (for|in))\b", n
    ) or n in {"and", "also"}


def combine(previous: str, question: str) -> str:
    if _pure_continuation(question):
        n = normalize(question)
        if n.startswith("why") or n == "how so":
            return f"{previous} Explain why, using only the IC note rows."
        if n.startswith("tell me more") or n in {"more", "elaborate", "more details", "explain", "explain more"}:
            return f"{previous} Give more detail available in the IC note rows."
        return previous
    periods = _PERIOD.findall(question)
    n = normalize(question)
    # "and FY24?" replaces the period in the previous question.
    rest = _PERIOD.sub("", n)
    rest = re.sub(r"\b(and|also|what|how|about|same|for|in|now|the|then)\b", "", rest)
    if len(periods) == 1 and not rest.strip():
        if _PERIOD.search(previous):
            return _PERIOD.sub(periods[0].upper(), previous)
        return f"{previous.rstrip(' ?')} for {periods[0].upper()}?"
    return f"{previous.rstrip(' ?')}. Follow-up: {question}"


_SECTIONS = [
    r"^(?:please )?(?:what|which|list|show|give|name|tell me|enumerate)(?: me)?(?: are| is)?(?: all)?(?: of)?(?: the)?(?: main)? sections?(?: are)?(?: (?:there|in|of|included|contained|available|present|does|this|the|my|current|our|ic|note|document|cover|covered|contains?|have|has|here))*$",
    r"^(?:how many) sections(?: are there)?(?: in (?:this|the) (?:ic )?note)?$",
    r"^(?:table of contents|contents|sections|index|overview of sections)$",
]

_GENERIC = set("""
what whats which all thing things is are was were be am do does did the a an this that these those
it its in on of to for from and or also any anything some something there here currently still
left remain remains remaining i we you me my our us can could would should will please tell show
list give get find see name identify check let know how many much have has had been being
ic note notes document this info information data fields field values value items item rows row
entries entry details detail points point parts part cells cell figures figure numbers number
missing missed miss gap gaps not no disclosed undisclosed disclose disclosure disclosures
blank blanks empty incomplete unavailable available under review reviews reviewing reviewed
pending need needs needed requiring require requires verification verify verified masked hidden
hide redacted restricted unknown unanswered unanswered does contains contain contained marked
flagged flagged flagged among everything overall whole entire currently yet
rhp r h p by as are's s with within across
""".split())

_GAP_TERMS = {
    "review": re.compile(r"\b(?:under review|needs? review|pending(?: review| verification)?|requires? (?:review|verification)|to be reviewed|review\w*|unverified)\b"),
    "masked": re.compile(r"\b(?:masked|hidden|redacted|restricted)\b"),
    "undisclosed": re.compile(r"\b(?:not disclosed|undisclosed|not disclose)\b"),
    "blank": re.compile(r"\b(?:blanks?|empty)\b"),
    "missing": re.compile(r"\b(?:missing|missed|gaps?|incomplete|not available|unavailable)\b"),
}


def classify(question: str, sections: list[str]) -> tuple[str, set[str], str | None] | None:
    n = normalize(question)
    if any(re.match(p, n) for p in _SECTIONS):
        return ("sections", set(), None)
    found = {k for k, p in _GAP_TERMS.items() if p.search(n)}
    if not found:
        return None
    # Only general questions about the note. A sentence that merely uses "review" as a verb
    # ("review the valuation") is not a meta question.
    if found == {"review"} and not re.search(
        r"\b(?:under review|needs? review|pending|requires? (?:review|verification)|to be reviewed|unverified)\b", n
    ):
        return None

    rest = n
    section = None
    for s in sorted(set(sections), key=len, reverse=True):
        if not s or s == "Header":
            continue
        sn = normalize(s)
        m = re.search(r"\b(?:in|under|within|from)\s+(?:the\s+)?" + re.escape(sn) + r"(?:\s+section)?\b", rest)
        if m:
            section = s
            rest = rest[: m.start()] + " " + rest[m.end():]
            break
    period = None
    pm = _PERIOD.search(rest)
    if pm:
        period = pm.group(0)
        rest = rest[: pm.start()] + " " + rest[pm.end():]
    words = re.findall(r"[a-z0-9']+", rest)
    unknown = [w for w in words if w not in _GENERIC and w not in {"section", "sections", "doesn"}]
    # Allow negated contractions are not needed; reject specific factual questions.
    if unknown:
        return None
    if "missing" in found:
        cats = {"undisclosed", "masked", "blank", "review"}
    else:
        cats = set(found)
        if "blank" in cats:
            cats.add("blank")
    return ("gaps", cats, section if period is None else ((section + "\t") if section else "\t") + period)


def period_variants(p: str) -> set[str]:
    s = re.sub(r"\s+", "", p.lower())
    m = re.match(r"(q[1-4]|h[12])?fy(20)?(\d{2})$", s)
    if not m:
        return {s}
    pre = m.group(1) or ""
    return {f"{pre}fy{m.group(3)}", f"{pre}fy20{m.group(3)}"}


def cell_flags(cells: list[tuple[str, bool]], headers: list[str], row_review: bool,
               committee: bool, strong_review_only: bool = False) -> dict[str, list[str]]:
    flags: dict[str, list[str]] = {}

    def add(k: str, v: str) -> None:
        if v not in flags.setdefault(k, []):
            flags[k].append(v)

    if committee:
        return flags
    kv = len(cells) == 3 and headers and headers[0] in ("Particulars", "Memorandum", "Decision item", "Role")
    reviewed_values = []
    for i, (text, rev) in enumerate(cells):
        t = str(text or "").strip()
        h = headers[i] if i < len(headers) else ""
        shown = f"{h}: {t}" if h and i > 0 and len(cells) > 3 else t
        if _ND.search(t):
            add("undisclosed", shown)
        if _MASK.search(t):
            add("masked", shown)
        if _MISSING.search(t):
            add("blank", (f"{h}: " if h else "") + (t or "Blank"))
        if rev:
            # The review marker can sit on the basis column; show the row's actual value.
            if kv and i == 2:
                reviewed_values.append(str(cells[1][0] or "").strip())
            else:
                reviewed_values.append(shown)
    if row_review and not reviewed_values:
        reviewed_values = [
            str(t or "").strip() for i, (t, _) in enumerate(cells[1:], 1)
            if str(t or "").strip() and not (kv and i == 2)
        ] or [str(cells[0][0] or "").strip()]
    for v in reviewed_values:
        if v:
            add("review", v)
    return flags


def from_layout(note: dict, layout: dict, original: Any = None) -> Any:
    """Chat context built from the same tables the web note, DOCX and PDF show."""
    from saakshya.chat.note_chat import NoteContext, NoteRow

    rows = []
    n = 0

    def add(**kw: Any) -> None:
        nonlocal n
        n += 1
        rows.append(NoteRow(id=f"R{n}", **kw))

    if layout.get("conclusion_line"):
        add(section="Header", label="Policy screen conclusion", text=str(layout["conclusion_line"]),
            tag="TEMPLATE", meta=MetaRow())
    if layout.get("as_of_display"):
        add(section="Header", label="As of", text=str(layout["as_of_display"]), tag="TEMPLATE", meta=MetaRow())

    quotes: dict[int, list] = {}
    if original is not None:
        for r in original.rows:
            if r.quote and not r.masked:
                for p in r.pages:
                    quotes.setdefault(p, []).append(r)

    for sec in layout.get("sections") or []:
        name = str(sec.get("name") or "")
        for table in sec.get("tables") or []:
            headers = [str(h or "") for h in (table.get("headers") or [])]
            title = str(table.get("title") or "")
            for row in table.get("rows") or []:
                cells = row.get("cells") or []
                if not cells:
                    continue
                vals = [str(c.get("text") or "").strip() for c in cells]
                srcs = row.get("sources") or []
                committee = name == "Sign-off" or (
                    name == "Recommendation" and (
                        "IC to fill" in vals or any(s.get("tag") == "IC" for s in srcs)
                    )
                )
                first = vals[0]
                start = 1 if len(vals) > 1 else 0
                label = first if len(vals) > 1 else None
                if name == "Sign-off" and len(vals) > 1:
                    label = vals[1]
                if title and (
                    not label
                    or not first
                    or _ND.search(first)
                    or _MASK.search(first)
                    or title.lower().startswith(first.lower()) is False
                    and len(vals) > 3
                ):
                    base = label or ""
                    if base and (_ND.fullmatch(base) or _MASK.search(base) and base.startswith("Masked")):
                        base = ""
                    label = f"{title} — {base}" if base else title
                parts = []
                for i in range(start, len(vals)):
                    v = vals[i]
                    if len(vals) > 3 and i < len(headers) and headers[i]:
                        parts.append(f"{headers[i]}: {v}")
                    elif v:
                        parts.append(v)
                text = " | ".join(parts) if parts else ("" if len(vals) > 1 else first)
                citations: list[str] = []
                refs: list[list[int]] = []
                for s in srcs:
                    for c in s.get("citations") or []:
                        if str(c) not in citations:
                            citations.append(str(c))
                    for ref in s.get("refs") or []:
                        if ref and len(ref) == 2:
                            pair = [int(ref[0]), int(ref[1])]
                            if pair not in refs:
                                refs.append(pair)
                masked = any(_MASK.search(v) for v in vals)
                quote = None
                if not masked:
                    for _, p in refs:
                        for r in quotes.get(p, []):
                            if first and r.label and r.label.lower().startswith(first.lower()):
                                quote = r.quote
                                break
                        if quote:
                            break
                flagged = cell_flags(
                    [(v, bool(cells[i].get("review"))) for i, v in enumerate(vals)],
                    headers, bool(row.get("review")), committee,
                )
                add(
                    section=name, label=label, text=text,
                    tag=str(srcs[0].get("tag") or "TEMPLATE") if srcs else "TEMPLATE",
                    citations=citations, pages=[p for _, p in refs], refs=refs, quote=quote,
                    masked=masked, meta=MetaRow(flags=flagged, committee=committee),
                )
    return NoteContext(
        version=int(note.get("version") or 0),
        analysis_id=note.get("analysis_id"),
        rows=rows,
        header=str(layout.get("header") or note.get("header") or note.get("case_name") or ""),
        sections=[str(s.get("name") or "") for s in layout.get("sections") or []],
    )


def raw_flags(r: Any) -> MetaRow:
    if getattr(r, "meta", None) is not None:
        return r.meta
    committee = r.tag == "IC"
    flags: dict[str, list[str]] = {}
    t = str(r.text or "")
    if committee:
        return MetaRow(committee=True)
    if _ND.search(t):
        flags["undisclosed"] = [t]
    if r.masked or _MASK.search(t):
        flags["masked"] = [t]
    if _MISSING.search(t.strip()):
        flags["blank"] = [t or "Blank"]
    if _REVIEW_STRONG.search(t):
        flags["review"] = [t]
    return MetaRow(flags=flags)


_TITLES = [
    ("undisclosed", "Not disclosed in RHP"),
    ("blank", "Blank or unavailable"),
    ("masked", "Masked for your access level"),
    ("review", "Under review"),
]


def answer_meta(ctx: Any, question: str) -> tuple[str, list] | None:
    sections = list(getattr(ctx, "sections", None) or [])
    if not sections:
        sections = list(dict.fromkeys(r.section for r in ctx.rows if r.section and r.section != "Header"))
    kind = classify(question, sections)
    if kind is None:
        return None
    what, cats, filt = kind
    if what == "sections":
        if not sections:
            return ("This IC note has no sections.", [])
        cited = []
        for s in sections:
            first = next((r for r in ctx.rows if r.section == s), None)
            if first is not None:
                cited.append(first)
        # Section names alone identify the structure; avoid a wall of citation chips.
        return (
            f"This IC note has {len(sections)} sections:\n".replace("\\n", "\n")
            + "\n".join(f"{i}. {s}" for i, s in enumerate(sections, 1)),
            [],
        )

    section = None
    period = None
    if filt:
        if "\t" in filt:
            section, period = filt.split("\t", 1)
        else:
            section = filt
    selected = []
    committee = 0
    for r in ctx.rows:
        m = raw_flags(r)
        if section and r.section != section:
            continue
        if period:
            hay = re.sub(r"\s+", "", f"{r.label or ''} {r.text}".lower())
            if not any(p in hay for p in period_variants(period)):
                continue
        if m.committee:
            committee += 1
        if any(k in m.flags for k in cats):
            selected.append((r, m))

    scope = f" in {section}" if section else ""
    if period:
        scope += f" for {period.upper()}"
    out: list[str] = []
    cited = []
    if not selected:
        only = cats
        if only == {"review"}:
            out.append(f"Nothing{scope} is under review in this IC note.")
        elif only == {"masked"}:
            out.append(f"Nothing{scope} is masked in this IC note.")
        elif only == {"blank"}:
            out.append(f"Nothing{scope} is blank in this IC note.")
        elif only == {"undisclosed"}:
            out.append(f"Nothing{scope} is marked as not disclosed in this IC note.")
        else:
            out.append(f"Nothing is missing{scope} in this IC note: no rows are not disclosed, blank, masked or under review.")
    else:
        for k, title in _TITLES:
            group = [(r, m) for r, m in selected if k in cats and k in m.flags]
            if not group:
                continue
            if out:
                out.append("")
            out.append(f"{title} ({len(group)}):")
            for r, m in group:
                vals = "; ".join(m.flags[k])
                if len(vals) > 240:
                    vals = vals[:237].rstrip() + "…"
                label = r.row_name
                out.append(f"- {r.section} — {label}: {vals}")
                if r not in cited:
                    cited.append(r)
        data_gap = any(k in m.flags for _, m in selected for k in cats if k != "review")
        if "review" in cats and not data_gap and len(cats) > 1:
            out.insert(0, f"No data is missing{scope}; the rows below are marked under review.\n")
    if committee and cats & {"blank", "undisclosed"}:
        out.append("")
        out.append("The committee's decision and signature fields are intentionally left blank for the committee to fill in.")
    return ("\n".join(out).strip(), cited)
