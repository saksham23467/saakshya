"""The 10-section IC Note as .docx and .pdf. Every line carries a provenance tag and citations.

`build_note` turns an analysis plus the output map and the drafted narratives into a `Note`
(pure data). Narrative sentences hold ``{{fact id}}`` placeholders that are filled here from the
analysis, so a number in the note is always a stored fact or a calculated metric. A placeholder
whose fact is REVIEW is filled with its value and "(under review)"; anything not usable fills as
"[not available]". Both mark the line amber (`exception=True`). The system never concludes the
Recommendation: that section holds only blank "IC to fill" lines.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Literal
from xml.sax.saxutils import escape

from saakshya.access import MASKED_TEXT
from saakshya.analyse.facts import Fact, not_applicable_text
from saakshya.analyse.metrics import MetricResult
from saakshya.domain import Unit
from saakshya.output_map import OutputMap
from saakshya.render.bank_note import NoteContext, special_lines
from saakshya.render.narrative import (
    DETERMINISTIC_SECTIONS,
    FALLBACK_TEXT,
    NarrativeResult,
    NarrativeSentence,
)
from saakshya.render import note_tables as NT
from saakshya.render.style import (
    BANNER,
    EXCEPTION_FILL,
    NOT_APPLICABLE_COLOUR,
    TAG_COLOURS,
    Tag,
)
from saakshya.render.working import Lookups, text_for
from saakshya.verify.provisional import provisional_label

LineTag = Tag | Literal["IC", "TEMPLATE"]
_USABLE = ("OK", "REVIEW")
_PLACEHOLDER = re.compile(r"\{\{\s*([^{}]*?)\s*\}\}")
_BULLET = re.compile(r"^-\s*(.*?):\s*(\{\{[^{}]*\}\})\s*$")
_IST = timedelta(hours=5, minutes=30)
MAX_TEXT = 700
TRUNCATED = "\u2026 (truncated; see source)"
MAX_MEASURE = 160
_SHOWN_UNITS = (Unit.INR_crore, Unit.INR_per_share, Unit.percent, Unit.ratio, Unit.shares, Unit.count)
NOT_AVAILABLE = "[not available]"
TAG_NAMES: dict[str, str] = {
    "EXTRACTED": "[EXTRACTED]",
    "CALCULATED": "[CALCULATED]",
    "AI_NARRATIVE": "[AI NARRATIVE]",
    "IC": "[IC TO FILL]",
    "TEMPLATE": "[TEMPLATE]",
    "EXCEPTION": "[EXCEPTION]",
}
IC_COLOUR = "555555"
TEMPLATE_COLOUR = "37474F"


_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def clean(text: str) -> str:
    """Drop control characters that neither Word nor the PDF font can carry."""
    return _CONTROL.sub("", text)


@dataclass
class NoteLine:
    tag: LineTag
    label: str | None
    text: str
    citations: tuple[str, ...] = ()
    exception: bool = False
    grey: bool = False  # not applicable to this offer structure: grey, never an exception
    # parallel to `citations`: (document_id, page_no) of a citation that points at a page, else None
    refs: tuple[tuple[int, int] | None, ...] = ()
    fact_ref: str | None = None  # "field:<id>@<period>" (or "field:<id>") of an EXTRACTED line
    # a line composed from several sources: its field refs, or "cme:<key>" for a CME statement row
    fact_refs: tuple[str, ...] = ()
    # Table cells for the Bank's IC-note layout. Empty means the line is ordinary prose.
    cells: tuple[str, ...] = ()
    # A whole table drawn under the label (header row first), e.g. the Peer Comparison table.
    # Empty means none; "text" then holds the same rows as plain text for a plain-text viewer.
    grid: tuple[tuple[str, ...], ...] = ()

    def __post_init__(self) -> None:
        self.text = clean(self.text)
        self.label = None if self.label is None else clean(self.label)
        self.citations = tuple(clean(c) for c in self.citations)
        self.cells = tuple(clean(c) for c in self.cells)
        self.grid = tuple(tuple(clean(c) for c in row) for row in self.grid)


@dataclass
class NoteSectionModel:
    name: str
    lines: list[NoteLine] = field(default_factory=list)
    narrative_status: str | None = None

    def __post_init__(self) -> None:
        self.name = clean(self.name)


@dataclass
class Note:
    case_name: str
    as_of: datetime  # timezone-aware UTC; shown in IST
    stage: str
    analysis_id: str
    version: int
    sections: list[NoteSectionModel]
    synthetic: bool
    conclusion_line: str
    # name key -> (name, shares, page, category) from the RHP selling-shareholder offer tables
    selling_offer: dict | None = None

    def __post_init__(self) -> None:
        self.case_name = clean(self.case_name)
        self.stage = clean(self.stage)
        self.analysis_id = clean(self.analysis_id)
        self.conclusion_line = clean(self.conclusion_line)


def as_of_ist(as_of: datetime) -> str:
    when = as_of if as_of.tzinfo else as_of.replace(tzinfo=UTC)
    return f"{(when.astimezone(UTC) + _IST):%d %b %Y %H:%M} IST"


def header_text(note: Note) -> str:
    return (
        f"{note.case_name} \u00b7 as of {as_of_ist(note.as_of)} \u00b7 stage {note.stage} "
        f"\u00b7 analysis {note.analysis_id} \u00b7 Draft v{note.version}"
    )


# --- values ---------------------------------------------------------------------------------


def _num(value: str, unit: Unit, *, prospectus: bool = False) -> str | None:
    try:
        d = Decimal(value)
    except InvalidOperation:
        return None
    if not d.is_finite():
        return None
    if unit in (Unit.shares, Unit.count):
        return f"{d.quantize(Decimal(1), ROUND_HALF_UP):,}"
    if prospectus and unit == Unit.INR_crore:
        # A restated figure converted from ₹ million is exact at 3 decimals
        # (3,626.48 million = 362.648 crore). Rounding that to 362.65 would not
        # reconcile to the prospectus. Calculated amounts stay at 2 decimals.
        thousandths = d.quantize(Decimal("0.001"), ROUND_HALF_UP)
        hundredths = d.quantize(Decimal("0.01"), ROUND_HALF_UP)
        if d == thousandths and thousandths != hundredths:
            return f"{thousandths:,.3f}"
    return f"{d.quantize(Decimal('0.01'), ROUND_HALF_UP):,}"


def show_value(value: str, unit: Unit | str, *, prospectus: bool = False) -> str:
    """Display text of a value. Calculated amounts round to 2 places. A prospectus
    amount that is exact at 3 decimals keeps those 3, so it still ties to the RHP."""
    unit = Unit(unit)
    if unit == Unit.date:
        try:
            return f"{date.fromisoformat(value):%d %b %Y}"
        except ValueError:
            return value
    if unit == Unit.text:
        return value if len(value) <= MAX_TEXT else value[:MAX_TEXT] + TRUNCATED
    n = _num(value, unit, prospectus=prospectus)
    if n is None:
        return value
    sign, mag = ("-", n[1:]) if n.startswith("-") else ("", n)
    if unit == Unit.INR_crore:
        return f"{sign}\u20b9{mag} Cr"
    if unit == Unit.INR_per_share:
        return f"{sign}\u20b9{mag}"
    if unit == Unit.percent:
        return f"{n}%"
    if unit == Unit.ratio:
        return f"{n}x"
    return n


def _period_key(p: str | None) -> tuple:
    m = re.match(r"^(?:Q([1-4]))?FY(\d{4})$", p or "")
    return (1, 0, 0) if m is None else (0, int(m.group(2)), int(m.group(1) or 0) + (1 if m.group(1) else 0))


_ID_REF = re.compile(r"\b(field|metric):([a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)?)(?:@(\w+))?")
_SUFFIX = {"latest_fy": "latest FY", "prev": "previous period"}
_OTHER_REF = re.compile(r"\b(cme|proposal):([a-z_][a-z0-9_]*)|\bthreshold:([A-Z]+(?:/[A-Z0-9.]*[A-Z0-9])+)")
CME_LABELS = {
    "issuer_existing_holding": "Existing holding in the issuer (CME)",
    "issuer_existing_shares": "Issuer existing shares (CME)",
    "issuer_utilised": "Issuer exposure utilised (CME)",
    "industry_exposure_existing": "Industry exposure (CME)",
    "annual_ipo_utilised": "Annual IPO limit utilised (CME)",
    "equity_cme_utilised": "Equity CME utilised (CME)",
    "bank_net_worth": "Bank net worth (CME)",
    "capital_and_reserves": "Paid-up capital and reserves (CME)",
    "capital_funds": "Capital funds (CME)",
    "mainboard_ipo_exposure": "Mainboard IPO exposure (CME)",
    "sme_ipo_exposure": "SME IPO exposure (CME)",
    "direct_cme_exposure": "Direct capital market exposure (CME)",
    "overall_cme_exposure": "Overall capital market exposure (CME)",
}
PROPOSAL_LABELS = {
    "bid_amount": "Proposed bid",
    "oversubscription": "Expected QIB oversubscription",
    "gmp": "Grey market premium",
}
COMPLIANCE_SECTION = "Compliance Status"
VALUATION_SECTION = "Valuation"

# How each section is laid out in the Bank's sample IC note.
SECTION_LAYOUT = {
    "Memorandum": "memo",
    "Executive Summary": "kv",
    "Issue Details": "kv",
    "Limits": "table",
    "Current Exposure Summary": "table",
    "Proposal": "kv",
    "Compliance Status": "table",
    "Regulatory Limits": "table",
    "Sign-off": "signoff",
}
TABLE_HEADERS = {
    "Limits": ("Limit", "Amount, exposure and application"),
    "Current Exposure Summary": ("Portfolio", "Amount"),
    "Compliance Status": ("Policy test", "Result"),
    "Regulatory Limits": ("Regulatory limit", "Result"),
}


def _review_word(f: Fact) -> str:
    """"under review", or for a value that rests on a saved web page (not the RHP or a filing)
    its plain qualifier: "tentative, web", "est., unverified" or "web, unverified"."""
    return provisional_label(f.reasons) or "under review"


class _Filler:
    def __init__(self, analysis, lookups: Lookups | None, catalog, specs):
        self.a = analysis
        # citation text -> (document_id, page_no); identical labels and pages share one text
        self.cite_refs: dict[str, tuple[int, int]] = {}
        self.lk = lookups or Lookups()
        self.catalog = catalog
        self.mlabel = {s.id: s.label for s in (specs or [])}
        self.facts: dict[tuple[str, str | None], Fact] = {(f.field_id, f.period): f for f in analysis.facts}
        self.metrics: dict[tuple[str, str | None], MetricResult] = {
            (m.metric_id, m.period): m for m in analysis.metrics
        }
        self.rules = {r.rule_id: r for r in analysis.policy.results}

    def humanise(self, text: str) -> str:
        """Replace raw ``field:``/``metric:`` ids with their labels (period kept in brackets), and
        ``cme:``/``proposal:``/``threshold:`` refs with readable names."""

        def sub(m: re.Match) -> str:
            kind, ident, period = m.groups()
            label = self.field_label(ident) if kind == "field" else self.metric_label(ident)
            return f"{label} ({_SUFFIX.get(period, period)})" if period else label

        def other(m: re.Match) -> str:
            kind, ident, rule = m.groups()
            if rule:
                return f"Policy {rule} threshold"
            if kind == "cme":
                return CME_LABELS.get(ident, ident.replace("_", " ").capitalize() + " (CME)")
            return PROPOSAL_LABELS.get(ident, "Proposed " + ident.replace("_", " "))

        return _OTHER_REF.sub(other, _ID_REF.sub(sub, text))

    def ref_label(self, ref: str) -> str:
        return self.humanise(ref)

    # labels
    def field_label(self, fid: str) -> str:
        if self.catalog is not None and fid in self.catalog.ids():
            return self.catalog.get(fid).label
        return fid.split(".", 1)[-1].replace("_", " ").capitalize()

    def metric_label(self, mid: str) -> str:
        return self.mlabel.get(mid, mid.replace("_", " ").capitalize())

    # citations
    def fact_cite(self, f: Fact) -> str | None:
        if f.document_id is None:
            return None
        label = self.lk.doc_labels.get(f.document_id, f"Doc {f.document_id}")
        if f.page_no is None:
            return label
        text = f"{label} p.{f.page_no}"
        self.cite_refs.setdefault(text, (f.document_id, f.page_no))
        return text

    def page_cite(self, source: str, page: int) -> str:
        """A narrative's "RHP p.N" source citation."""
        text = f"{source} p.{page}"
        if self.lk.rhp_id is not None:
            self.cite_refs.setdefault(text, (self.lk.rhp_id, page))
        return text

    def refs_of(self, citations) -> tuple[tuple[int, int] | None, ...]:
        """One entry per citation: its (document_id, page_no), or None for a citation that names
        no page (a calculation, an analysis input)."""
        return tuple(self.cite_refs.get(c) for c in citations)

    def metric_cite(self, m: MetricResult) -> str:
        return f"Saakshya calculation ({self.humanise(m.formula)})"

    @staticmethod
    def metric_text(m: MetricResult) -> str:
        if m.result is not None and m.unit in _SHOWN_UNITS:
            return show_value(str(m.result), m.unit)
        return m.display

    # placeholder resolution: (text, exception, citation|None)
    def resolve(self, ref: str) -> tuple[str, bool, str | None]:
        kind, _, rest = ref.partition(":")
        ident, _, period = rest.partition("@")
        period = period or None
        if kind == "field":
            f = self.facts.get((ident, period))
            if f is None or f.status not in _USABLE or f.value is None:
                return NOT_AVAILABLE, True, None
            txt = show_value(f.value, f.unit, prospectus=True)
            if f.status == "REVIEW":
                return f"{txt} ({_review_word(f)})", True, self.fact_cite(f)
            return txt, TRUNCATED in txt, self.fact_cite(f)
        if kind == "metric":
            m = self.metrics.get((ident, period))
            if m is not None and m.status == "MASKED":
                return MASKED_TEXT, False, None
            if m is None or m.status not in _USABLE or m.result is None:
                return NOT_AVAILABLE, True, None
            if m.status == "REVIEW":
                return f"{self.metric_text(m)} (under review)", True, self.metric_cite(m)
            return self.metric_text(m), False, self.metric_cite(m)
        return NOT_AVAILABLE, True, None

    def fill(self, text: str, reviews: list[str] | None = None) -> tuple[str, bool, list[str]]:
        exc = False
        cites: list[str] = []

        def sub(m: re.Match) -> str:
            nonlocal exc
            t, e, c = self.resolve(m.group(1))
            if reviews is not None and t.endswith("(under review)"):
                reviews.append(self.humanise(m.group(1)))
            exc = exc or e
            if c and c not in cites:
                cites.append(c)
            return t

        return _PLACEHOLDER.sub(sub, text), exc, cites

    def covered(self, ref: str, ids: set[str]) -> bool:
        """True when every period of a field or metric ref is usable and already shown in ids."""
        kind, _, rest = ref.partition(":")
        ident, _, period = rest.partition("@")
        if kind == "field":
            items = [(f.status in _USABLE and f.value is not None, f.period)
                     for (i, p), f in self.facts.items() if i == ident and (not period or p == period)]  # fmt: skip
        elif kind == "metric":
            items = [(m.status in _USABLE and m.result is not None, m.period)
                     for (i, _), m in self.metrics.items() if i == ident]  # fmt: skip
        else:
            return False
        keys = [(ok, f"{kind}:{ident}" + (f"@{p}" if p else "")) for ok, p in items]
        return any(k in ids for _, k in keys) and all(k in ids or not ok for ok, k in keys)

    # ---- lines from refs ----
    def field_line(self, ref: str) -> NoteLine:
        fid, _, period = ref[len("field:") :].partition("@")
        facts = [f for (i, p), f in self.facts.items() if i == fid and (not period or p == period)]
        facts.sort(key=lambda f: _period_key(f.period))
        label = self.field_label(fid)
        usable = [f for f in facts if f.status in _USABLE and f.value is not None]
        if period or len(facts) != 1:
            fact_ref = ref
        else:
            fact_ref = f"field:{fid}" + (f"@{facts[0].period}" if facts[0].period else "")
        if facts and all(f.status == "NOT_APPLICABLE" for f in facts):
            return NoteLine("EXTRACTED", label, not_applicable_text(facts[0]), (), False, True,
                            fact_ref=fact_ref)  # fmt: skip
        if not usable:
            why = facts[0].status if facts else "MISSING"
            return NoteLine("EXTRACTED", label, f"{NOT_AVAILABLE} \u2013 {why}", (), True,
                            fact_ref=fact_ref)  # fmt: skip
        parts, cites, exc = [], [], len(usable) < len(facts)
        for f in facts:
            if f not in usable:
                txt = NOT_AVAILABLE
            else:
                txt = show_value(f.value, f.unit, prospectus=True)  # type: ignore[arg-type]
                exc = exc or TRUNCATED in txt
                if f.status == "REVIEW":
                    txt += f" ({_review_word(f)})"
                    exc = True
                c = self.fact_cite(f)
                if c and c not in cites:
                    cites.append(c)
            parts.append(f"{f.period} {txt}" if f.period and len(facts) > 1 else txt)
        return NoteLine("EXTRACTED", label, " \u00b7 ".join(parts), tuple(cites), exc,
                        fact_ref=fact_ref)  # fmt: skip

    def metric_line(self, ref: str) -> NoteLine:
        mid = ref[len("metric:") :]
        results = sorted(
            (m for (i, _), m in self.metrics.items() if i == mid), key=lambda m: _period_key(m.period)
        )
        label = self.metric_label(mid)
        if not results:
            return NoteLine("CALCULATED", label, f"{NOT_AVAILABLE} \u2013 not computed", (), True)
        parts, cites, exc = [], [], False
        for m in results:
            ok = m.status in _USABLE and m.result is not None
            txt = self.metric_text(m) if ok else self.humanise(text_for(m))
            if m.status == "REVIEW":
                txt += " (under review)"
            exc = exc or m.status not in ("OK", "MASKED")
            parts.append(f"{m.period} {txt}" if m.period and len(results) > 1 else txt)
            c = self.metric_cite(m)
            if c not in cites:
                cites.append(c)
        return NoteLine("CALCULATED", label, " \u00b7 ".join(parts), tuple(cites), exc)

    def rule_line(self, ref: str, ctx: NoteContext | None = None) -> NoteLine:
        rid = ref[len("rule:") :]
        r = self.rules.get(rid)
        spec = next((x for x in (ctx.rules.rules if ctx and ctx.rules else []) if x.id == rid), None)
        if r is None and spec is not None and ctx is not None and ctx.profile not in spec.applies_to:
            return NoteLine("CALCULATED", f"{rid} {spec.title}",
                            f"not applicable to a {ctx.profile} issue", (), False, True)  # fmt: skip
        if r is None:
            return NoteLine("CALCULATED", rid, f"{NOT_AVAILABLE} \u2013 rule not evaluated", (), True)
        measure = r.measure_display if r.measure_display is not None else "n/a"
        if len(measure) > MAX_MEASURE:
            measure = measure[: MAX_MEASURE - 1] + "\u2026"
        if r.threshold == MASKED_TEXT:
            thr = MASKED_TEXT
        else:
            thr = f"{r.comparator} {r.threshold}" if r.threshold is not None else "n/a"
        text = f"{r.status} \u00b7 measure {measure} \u00b7 threshold {thr}"
        if r.reasons and r.reasons[0] != MASKED_TEXT and r.status in ("PASS", "FAIL", "MANUAL_REVIEW"):
            text += f" \u00b7 {r.reasons[0]}"
        if spec is not None and spec.policy_ref:
            text += f" \u00b7 {spec.policy_ref}"
        cite = (f"Saakshya calculation (policy rule {rid})",)
        return NoteLine("CALCULATED", f"{rid} {r.title}", text, cite, r.status != "PASS")


def conclusion_text(analysis) -> str:
    p = analysis.policy
    conclusion = getattr(getattr(analysis, "run", None), "conclusion", None) or p.conclusion
    tail = " (provisional \u2013 rules not signed off)" if p.provisional else ""
    if conclusion == "BLOCKED" and not any(r.status in ("FAIL", "MANUAL_REVIEW") for r in p.results):
        tail += "; every policy test passes, but a hard-block exception is open (see the exception report)"
    return f"Policy screen: {conclusion}{tail}"


def _narrative_lines(res: NarrativeResult, fl: _Filler, source: str = "RHP") -> list[NoteLine]:
    out: list[NoteLine] = []
    deterministic = res.section.name in DETERMINISTIC_SECTIONS
    for s in res.sentences:
        lines = _sentence_lines(s, fl, source)
        if deterministic:
            # templated text, no model: tag by what the sentence cites, never AI_NARRATIVE
            kinds = {f.partition(":")[0] for f in s.fact_ids}
            tag: LineTag = (
                "EXCEPTION" if s.text.startswith(FALLBACK_TEXT)
                else "CALCULATED" if "metric" in kinds else "EXTRACTED"
            )  # fmt: skip
            fact = next((f for f in s.fact_ids if f.startswith("field:")), None)
            lines = [
                NoteLine(tag, ln.label, ln.text, ln.citations, ln.exception,
                         fact_ref=fact if tag == "EXTRACTED" else None)
                if ln.tag == "AI_NARRATIVE" else ln
                for ln in lines
            ]  # fmt: skip
        out.extend(lines)
    return out


def _bid_line(analysis, masked: bool = False) -> NoteLine:
    """The bid the policy screen was run with (an input of the analysis, not a decision)."""
    if masked:
        return NoteLine("CALCULATED", "Proposed bid (as analysed)", MASKED_TEXT)
    bid = analysis.run.bid_amount
    if not bid:
        return NoteLine("CALCULATED", "Proposed bid", "none analysed")
    return NoteLine(
        "CALCULATED", "Proposed bid (as analysed)", show_value(bid, Unit.INR_crore), ("analysis input",)
    )


def _sentence_lines(s: NarrativeSentence, fl: _Filler, source: str = "RHP") -> list[NoteLine]:
    first, *rest = s.text.split("\n")
    reviews: list[str] = []
    text, exc, cites = fl.fill(first, reviews)
    notice = first == FALLBACK_TEXT
    for fid in [] if notice else s.fact_ids:
        t, e, c = fl.resolve(fid)
        if t.endswith("(under review)") and fl.humanise(fid) not in reviews:
            reviews.append(fl.humanise(fid))
        if c and c not in cites:
            cites.append(c)
        exc = exc or e
    for p in [] if notice else s.source_pages:
        c = fl.page_cite(source, p)
        if c not in cites:
            cites.append(c)
    if reviews:
        text += f" [cites under-review: {', '.join(reviews)}]"
    lines = [NoteLine("AI_NARRATIVE", None, text, tuple(cites), exc)]
    for extra in rest:
        if not extra.strip():
            continue
        b = _BULLET.match(extra.strip())
        if b:
            val, e, cs = fl.fill(b.group(2))
            ref = _PLACEHOLDER.match(b.group(2)).group(1)  # type: ignore[union-attr]
            tag: LineTag = "CALCULATED" if ref.startswith("metric:") else "EXTRACTED"
            lines.append(NoteLine(tag, b.group(1), val, tuple(cs), e,
                                  fact_ref=ref if tag == "EXTRACTED" else None))  # fmt: skip
        else:
            t, e, cs = fl.fill(extra.strip())
            lines.append(NoteLine("AI_NARRATIVE", None, t, tuple(cs), e))
    return lines


def _with_peer_comparison(lines: list[NoteLine], fl: _Filler, analysis, ctx, case_name: str) -> list[NoteLine]:
    """The Valuation section always carries the Peer Comparison table (the output map may also
    name it as special:peer_comparison, in which case it is already there). It goes right after
    the "Listed peer companies" line, else before the pre-IPO placements line, else last."""
    from saakshya.render import bank_note

    build = getattr(bank_note, "peer_comparison", None)
    if build is None:  # an older bank_note module is still loaded
        return lines
    new = build(fl, analysis, ctx, case_name)
    at = next((i + 1 for i, ln in enumerate(lines) if (ln.fact_ref or "").startswith("field:valuation.peer_names")), None)
    if at is None:
        at = next((i for i, ln in enumerate(lines) if (ln.fact_ref or "").startswith("field:valuation.pre_ipo_placements")), len(lines))
    return [*lines[:at], *new, *lines[at:]]


def build_note(
    analysis,
    output_map: OutputMap,
    narratives: dict[str, NarrativeResult],
    *,
    version: int,
    synthetic: bool,
    case_name: str = "",
    lookups: Lookups | None = None,
    catalog=None,
    specs=None,
    narrative_source: str = "RHP",
    masked: bool = False,
    context: NoteContext | None = None,
) -> Note:
    """`masked`: build the internal-tier note from a masked analysis (`access.mask_analysis`);
    the narratives are the ones drafted from the full analysis, and their placeholders fill
    from the masked one, so a DCM-only metric fills as `MASKED_TEXT`."""
    fl = _Filler(analysis, lookups, catalog, specs)
    ctx = context or NoteContext()
    conclusion = conclusion_text(analysis)
    sections: list[NoteSectionModel] = []
    for sec in output_map.note_sections:
        res = narratives.get(sec.name) if sec.narrative_topics else None
        lines = _narrative_lines(res, fl, narrative_source) if res is not None else []
        if sec.name == COMPLIANCE_SECTION:
            lines.append(_bid_line(analysis, masked))
            if analysis.run.oversubscription:
                lines.append(NoteLine(
                    "CALCULATED", "Expected QIB oversubscription (as analysed)",
                    f"{Decimal(analysis.run.oversubscription).normalize():f} times", ("analysis input",),
                ))  # fmt: skip
        shown = (
            {m.group(1) for s in res.sentences for m in _PLACEHOLDER.finditer(s.text)}
            if res is not None and res.status == "fallback" else set()
        )  # fmt: skip
        for ref in [*sec.verified_facts, *sec.calculated_facts]:
            kind, _, rest = ref.partition(":")
            if shown and fl.covered(ref, shown):
                continue  # the fallback bullets already list it
            if kind == "field":
                lines.append(fl.field_line(ref))
            elif ref == "metric:policy_conclusion":
                cite = ("Saakshya calculation (policy rules)",)
                lines.append(
                    NoteLine("CALCULATED", "Policy conclusion", conclusion, cite, analysis.policy.provisional)
                )
            elif kind == "metric":
                lines.append(fl.metric_line(ref))
            elif kind == "rule":
                lines.append(fl.rule_line(ref, ctx))
            elif kind == "text":
                lines.append(NoteLine("IC", None, rest))
            elif kind == "special":
                lines.extend(special_lines(rest, fl, analysis, ctx, case_name))
        if sec.name == VALUATION_SECTION and not any(
            ln.grid for ln in lines if getattr(ln, "analysis_grid", None) is None
        ):
            lines = _with_peer_comparison(lines, fl, analysis, ctx, case_name)
        for ln in lines:
            ln.refs = fl.refs_of(ln.citations)
            layout = SECTION_LAYOUT.get(sec.name)
            if not ln.cells and layout in {"memo", "kv", "table"} and ln.label:
                ln.cells = (ln.label, ln.text)
            elif not ln.cells and layout == "signoff":
                ln.cells = (ln.text, "")
        sections.append(NoteSectionModel(sec.name, lines, res.status if res is not None else None))
    run = analysis.run
    when = run.as_of if run.as_of.tzinfo else run.as_of.replace(tzinfo=UTC)
    stage = getattr(run.lifecycle_stage, "value", run.lifecycle_stage)
    note = Note(case_name, when, str(stage), run.id, version, sections, synthetic, conclusion)
    note.selling_offer = getattr(ctx, "selling_offer", None)
    note.sellers = tuple(getattr(ctx, "sellers", ()) or ())
    note.seller_pages = tuple(getattr(ctx, "seller_pages", ()) or ())
    note.compact = True
    return note


# --- json ------------------------------------------------------------------------------------


def note_to_dict(note: Note) -> dict:
    """The note as plain JSON data (what the workspace renders; no formatting is computed)."""
    return {
        "case_name": note.case_name,
        "as_of": note.as_of.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "as_of_display": as_of_ist(note.as_of),
        "stage": note.stage,
        "analysis_id": note.analysis_id,
        "version": note.version,
        "synthetic": note.synthetic,
        "banner": BANNER if note.synthetic else None,
        "header": header_text(note),
        "conclusion_line": note.conclusion_line,
        "sections": [
            {
                "name": sec.name,
                "layout": SECTION_LAYOUT.get(sec.name, "prose"),
                "narrative_status": sec.narrative_status,
                "sources": section_sources(sec),
                "lines": [
                    {
                        "tag": ln.tag, "label": ln.label, "text": ln.text,
                        "citations": list(ln.citations),
                        "refs": [None if r is None else list(r) for r in ln.refs],
                        "fact_ref": ln.fact_ref,
                        "fact_refs": list(ln.fact_refs),
                        "cells": list(ln.cells),
                        "grid": [list(row) for row in ln.grid],
                        "exception": ln.exception, "grey": ln.grey,
                    }
                    for ln in sec.lines
                ],
            }
            for sec in note.sections
        ],
    }  # fmt: skip


def write_json(note: Note, path: Path | str) -> None:
    Path(path).write_text(
        json.dumps(note_to_dict(note), indent=2, ensure_ascii=False), encoding="utf-8"
    )


# --- shared layout ---------------------------------------------------------------------------


def section_sources(section: NoteSectionModel) -> list[str]:
    """Citations of a section in first-use order, without repeats (the numbered Sources list)."""
    seen: dict[str, None] = {}
    for ln in section.lines:
        for c in ln.citations:
            seen.setdefault(c)
    return list(seen)


def _colour(tag: str) -> str:
    if tag == "IC":
        return IC_COLOUR
    return TEMPLATE_COLOUR if tag == "TEMPLATE" else TAG_COLOURS[tag]  # type: ignore[index]


def _ic_text(ln: NoteLine) -> str:
    return f"{ln.text}: " + "_" * 40


# --- docx ------------------------------------------------------------------------------------


def _docx_shade(cell, fill: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tc_pr.append(shd)


def _docx_table_props(table) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tbl_pr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "4")
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), NT.BORDER)
        borders.append(el)
    tbl_pr.append(borders)
    margins = OxmlElement("w:tblCellMar")
    for edge, val in (("top", "50"), ("bottom", "50"), ("left", "90"), ("right", "90")):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:w"), val)
        el.set(qn("w:type"), "dxa")
        margins.append(el)
    tbl_pr.append(margins)


def _docx_row_flags(row, header: bool) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tr_pr = row._tr.get_or_add_trPr()
    tr_pr.append(OxmlElement("w:cantSplit"))
    if header:
        h = OxmlElement("w:tblHeader")
        h.set(qn("w:val"), "true")
        tr_pr.append(h)


def _status_fill(value: str) -> str | None:
    v = (value or "").strip().upper()
    if v == "PASS":
        return NT.GREEN
    if v in ("BREACH", "FAIL"):
        return NT.RED
    if v in ("REVIEW", "MANUAL_REVIEW"):
        return NT.AMBER_FILL
    return None


def _docx_draw(doc, tbl, rgb) -> None:
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt

    if tbl.title:
        cap = doc.add_paragraph()
        cap.paragraph_format.space_before = Pt(4)
        cap.paragraph_format.space_after = Pt(2)
        run = cap.add_run(tbl.title)
        run.bold = True
        run.font.size = Pt(9.5)
        run.font.color.rgb = rgb(NT.NAVY)
    ncols = len(tbl.headers)
    has_header = any(h for h in tbl.headers)
    table = doc.add_table(rows=1 if has_header else 0, cols=ncols)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    _docx_table_props(table)
    total = 17.4  # cm usable width on A4 with 1.8 cm margins
    weights = tbl.widths or tuple(1.0 for _ in range(ncols))
    widths = [Cm(total * w / sum(weights)) for w in weights]
    if has_header:
        hrow = table.rows[0]
        _docx_row_flags(hrow, True)
        for i, head in enumerate(tbl.headers):
            cell = hrow.cells[i]
            cell.text = head
            _docx_shade(cell, NT.NAVY)
            for par in cell.paragraphs:
                par.paragraph_format.space_after = Pt(0)
                if i in tbl.numeric_cols:
                    par.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                for run in par.runs:
                    run.bold = True
                    run.font.size = Pt(8.5)
                    run.font.color.rgb = rgb("FFFFFF")
    for r_i, values in enumerate(tbl.rows):
        row = table.add_row()
        _docx_row_flags(row, False)
        kind = tbl.kinds[r_i] if r_i < len(tbl.kinds) else ""
        for i in range(ncols):
            cell = row.cells[i]
            value = values[i] if i < len(values) else ""
            cell.text = NT.soft_wrap(value)
            fill = None
            if kind == "exception":
                fill = EXCEPTION_FILL
            elif kind == "issuer":
                fill = NT.NAVY_LIGHT
            elif r_i % 2 == 1:
                fill = NT.ZEBRA
            if tbl.status_col is not None and i == tbl.status_col:
                fill = _status_fill(value) or fill
            if not has_header and i == 0:
                fill = NT.NAVY_LIGHT
            if fill:
                _docx_shade(cell, fill)
            for par in cell.paragraphs:
                par.paragraph_format.space_after = Pt(0)
                if i in tbl.numeric_cols:
                    par.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                for run in par.runs:
                    run.font.size = Pt(8.5)
                    if kind == "exception":
                        run.font.color.rgb = rgb(TAG_COLOURS["EXCEPTION"])
                    elif kind == "grey":
                        run.font.color.rgb = rgb(NOT_APPLICABLE_COLOUR)
                    if (i == 0 and ncols > 1) or kind == "issuer" or (not has_header and i == 0) \
                            or (tbl.status_col is not None and i == tbl.status_col):
                        run.bold = True
    for row in table.rows:
        for i, cell in enumerate(row.cells):
            cell.width = widths[i]
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def write_docx(note: Note, path: Path | str) -> None:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    def rgb(h: str) -> RGBColor:
        return RGBColor.from_string(h)

    def page_field(par) -> None:
        run = par.add_run()
        for kind, text in (("begin", None), (None, " PAGE "), ("end", None)):
            if kind:
                el = OxmlElement("w:fldChar")
                el.set(qn("w:fldCharType"), kind)
            else:
                el = OxmlElement("w:instrText")
                el.set(qn("xml:space"), "preserve")
                el.text = text
            run._r.append(el)

    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(9.5)
    sec0 = doc.sections[0]
    sec0.left_margin = sec0.right_margin = Cm(1.8)
    hp = sec0.header.paragraphs[0]
    hr = hp.add_run(header_text(note))
    hr.font.size = Pt(8)
    fp = sec0.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if note.synthetic:
        br = fp.add_run(BANNER + "   ")
        br.font.size = Pt(8)
        br.bold = True
        br.font.color.rgb = rgb(TAG_COLOURS["EXCEPTION"])
    pr = fp.add_run("Page ")
    pr.font.size = Pt(8)
    page_field(fp)

    title = doc.add_heading("Investment Committee Note", level=0)
    for run in title.runs:
        run.font.color.rgb = rgb(NT.NAVY)
    sub = doc.add_paragraph()
    sr = sub.add_run(f"Initial Public Offer of {note.case_name} – Investment Proposal")
    sr.bold = True
    sr.font.size = Pt(12)
    sr.font.color.rgb = rgb(NT.NAVY)
    from saakshya.render.compact_note import compact_tables, ordered_sections
    for sec in ordered_sections(note):

        tables = compact_tables(note, sec)
        if not tables and getattr(note, "compact", False):
            continue
        h = doc.add_heading(sec.name, level=1)
        h.paragraph_format.keep_with_next = True
        if getattr(note, "compact", False):
            h.paragraph_format.space_before = Pt(7)
            h.paragraph_format.space_after = Pt(3)
            for run in h.runs:
                run.font.size = Pt(12)
        for run in h.runs:
            run.font.color.rgb = rgb(NT.NAVY)
        for t in tables:
            _docx_draw(doc, t, rgb)
            if getattr(note, "compact", False):
                spacer = doc.paragraphs[-1]
                spacer.paragraph_format.space_before = Pt(0)
                spacer.paragraph_format.space_after = Pt(0)
                spacer.paragraph_format.line_spacing = Pt(4)
    doc.save(str(path))


# --- pdf -------------------------------------------------------------------------------------

_FONT_CANDIDATES = (
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/Nirmala.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
)


def register_pdf_font(font_path: str | None = None) -> tuple[str, str, bool]:
    """Register the first usable Unicode TrueType font; return (family, bold face, has rupee).
    Falls back to Helvetica (no rupee glyph)."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    base, bold, rupee = "Helvetica", "Helvetica-Bold", False
    for cand in (font_path, *_FONT_CANDIDATES):
        if cand and Path(cand).exists():
            try:
                font = TTFont("NoteFont", cand, subfontIndex=0) if cand.lower().endswith(".ttc") else TTFont("NoteFont", cand)
            except Exception:  # noqa: BLE001, S112 - try the next candidate
                continue
            pdfmetrics.registerFont(font)
            base = bold = "NoteFont"
            alt = Path(cand).with_name(Path(cand).stem + "bd.ttf")
            if alt.exists():
                try:
                    pdfmetrics.registerFont(TTFont("NoteFont-Bold", str(alt)))
                    bold = "NoteFont-Bold"
                except Exception:  # noqa: BLE001, S110
                    pass
            pdfmetrics.registerFontFamily("NoteFont", normal="NoteFont", bold=bold, italic="NoteFont", boldItalic=bold)
            rupee = 0x20B9 in font.face.charToGlyph
            break
    return ("NoteFont" if base == "NoteFont" else "Helvetica"), bold, rupee


def pdf_symbols(rupee: bool):
    """A text mapper that spells the rupee sign out when the font cannot draw it."""
    return (lambda s: s) if rupee else (lambda s: s.replace("\u20b9", "INR "))


def write_pdf(note: Note, path: Path | str, *, font_path: str | None = None) -> None:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    fam, bold, rupee = register_pdf_font(font_path)
    sym = pdf_symbols(rupee)

    def esc(s: str) -> str:
        return escape(sym(s))

    body = ParagraphStyle("body", fontName=fam, fontSize=8.3, leading=10.6)
    right = ParagraphStyle("right", parent=body, alignment=2)
    head = ParagraphStyle("head", parent=body, fontName=bold, textColor=colors.white)
    headr = ParagraphStyle("headr", parent=head, alignment=2)
    lab = ParagraphStyle("lab", parent=body, fontName=bold)
    amber = ParagraphStyle("amber", parent=body, textColor=f"#{TAG_COLOURS['EXCEPTION']}")
    grey = ParagraphStyle("grey", parent=body, textColor=f"#{NOT_APPLICABLE_COLOUR}")
    h1 = ParagraphStyle("h1", fontName=bold, fontSize=12.5, leading=15, spaceBefore=9, spaceAfter=4,
                        textColor=f"#{NT.NAVY}")
    cap = ParagraphStyle("cap", fontName=bold, fontSize=9.5, leading=12, spaceBefore=3, spaceAfter=2,
                         textColor=f"#{NT.NAVY}")
    title = ParagraphStyle("title", fontName=bold, fontSize=18, leading=22, spaceAfter=2, textColor=f"#{NT.NAVY}")
    subtitle = ParagraphStyle("subtitle", fontName=bold, fontSize=11.5, leading=14, spaceAfter=6,
                              textColor=f"#{NT.NAVY}")
    usable = 174 * mm

    def draw(tbl) -> list:
        flow = []
        if tbl.title:
            flow.append(Paragraph(esc(tbl.title), cap))
        ncols = len(tbl.headers)
        has_header = any(h for h in tbl.headers)
        weights = tbl.widths or tuple(1.0 for _ in range(ncols))
        widths = [usable * w / sum(weights) for w in weights]
        data = []
        style = [
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor(f"#{NT.BORDER}")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 2.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
        ]
        if has_header:
            data.append([Paragraph(esc(h), headr if i in tbl.numeric_cols else head)
                         for i, h in enumerate(tbl.headers)])
            style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(f"#{NT.NAVY}")))
        off = 1 if has_header else 0
        for r_i, values in enumerate(tbl.rows):
            kind = tbl.kinds[r_i] if r_i < len(tbl.kinds) else ""
            row = []
            for i in range(ncols):
                v = values[i] if i < len(values) else ""
                st = amber if kind == "exception" else grey if kind == "grey" else body
                if i in tbl.numeric_cols and st is body:
                    st = right
                if (i == 0 and ncols > 1) or kind == "issuer" or (tbl.status_col is not None and i == tbl.status_col):
                    st = ParagraphStyle("b", parent=st, fontName=bold)
                row.append(Paragraph(esc(NT.soft_wrap(v)).replace("\n", "<br/>"), st))
            data.append(row)
            rr = r_i + off
            if kind == "exception":
                style.append(("BACKGROUND", (0, rr), (-1, rr), colors.HexColor(f"#{EXCEPTION_FILL}")))
            elif kind == "issuer":
                style.append(("BACKGROUND", (0, rr), (-1, rr), colors.HexColor(f"#{NT.NAVY_LIGHT}")))
            elif r_i % 2 == 1:
                style.append(("BACKGROUND", (0, rr), (-1, rr), colors.HexColor(f"#{NT.ZEBRA}")))
            if not has_header:
                style.append(("BACKGROUND", (0, rr), (0, rr), colors.HexColor(f"#{NT.NAVY_LIGHT}")))
            if tbl.status_col is not None:
                fill = _status_fill(values[tbl.status_col] if tbl.status_col < len(values) else "")
                if fill:
                    style.append(("BACKGROUND", (tbl.status_col, rr), (tbl.status_col, rr),
                                  colors.HexColor(f"#{fill}")))
        t = Table(data, colWidths=widths, repeatRows=1 if has_header else 0)
        t.setStyle(TableStyle(style))
        flow.append(t)
        flow.append(Spacer(1, 4))
        return flow

    story = [
        Paragraph("Investment Committee Note", title),
        Paragraph(esc(f"Initial Public Offer of {note.case_name} – Investment Proposal"), subtitle),
    ]
    from saakshya.render.compact_note import compact_tables, ordered_sections
    for sec in ordered_sections(note):

        heading = Paragraph(esc(sec.name), h1)
        tables = compact_tables(note, sec)
        # section_tables already includes the "Points for the Investment Committee" table
        ordered = tables
        pending = [heading]  # a section heading never sits alone at the bottom of a page
        for t in ordered:
            flow = draw(t)
            # keep a table caption with its table, and small tables whole
            if len(t.rows) <= 12:
                story.append(KeepTogether(pending + flow))
            else:
                # large tables may split across pages: keep the heading with the caption and
                # header, and let the table itself flow
                if pending and len(flow) > 2:
                    story.append(KeepTogether(pending + flow[:2]))
                    story.extend(flow[2:])
                else:
                    story.extend(pending)
                    story.extend(flow)
            pending = []
        story.extend(pending)

    head_text = header_text(note)

    def decorate(canvas, doc) -> None:
        w, h = A4
        canvas.saveState()
        canvas.setFont(fam if fam == "Helvetica" else "NoteFont", 7.5)
        canvas.drawString(18 * mm, h - 11 * mm, sym(head_text))
        canvas.setStrokeColor(colors.HexColor(f"#{NT.NAVY}"))
        canvas.setLineWidth(0.6)
        canvas.line(18 * mm, h - 13 * mm, w - 18 * mm, h - 13 * mm)
        if note.synthetic:
            canvas.setFillColorRGB(0.54, 0.35, 0)
            canvas.setFont(bold, 7.5)
            canvas.drawCentredString(w / 2, 10 * mm, BANNER)
            canvas.setFillColorRGB(0, 0, 0)
        canvas.setFont(fam if fam == "Helvetica" else "NoteFont", 7.5)
        canvas.drawRightString(w - 18 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    SimpleDocTemplate(
        str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
        topMargin=18 * mm, bottomMargin=18 * mm, title=f"IC Note - {note.case_name}",
    ).build(story, onFirstPage=decorate, onLaterPages=decorate)  # fmt: skip
