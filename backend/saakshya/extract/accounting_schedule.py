"""Accounting-schedule / sector classifier for Indian offer documents, plus NBFC
(Ind AS Division III) label and component-sum support.

Deterministic and offline: it only reads page text. Schedules:

* ``ind_as_div2`` - companies other than NBFCs (manufacturing, services, consumer ...).
* ``nbfc_div3``   - NBFCs / HFCs presenting Division III financial statements.
* ``banking``     - banks presenting the Third Schedule (Banking Regulation Act) format.
* ``insurance``   - insurers presenting the IRDAI format.

An NBFC balance sheet has no single "Total borrowings" line: borrowings are "Debt securities"
+ "Borrowings (other than debt securities)" + "Subordinated liabilities" (+ "Deposits").
``nbfc_borrowing_components`` / ``sum_components`` read and add those rows. EBITDA and
inventories are not presented by NBFCs, banks or insurers, so ``not_applicable_fields`` names
them instead of leaving them as bogus misses.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Literal

Schedule = Literal["ind_as_div2", "nbfc_div3", "banking", "insurance"]

SCHEDULE_LABELS: dict[str, str] = {
    "ind_as_div2": "Ind AS Schedule III Division II (company)",
    "nbfc_div3": "Ind AS Schedule III Division III (NBFC)",
    "banking": "Banking Regulation Act Third Schedule (bank)",
    "insurance": "IRDAI financial statement format (insurer)",
}

_SIGNALS: dict[str, list[tuple[re.Pattern[str], int]]] = {
    "nbfc_div3": [
        (re.compile(r"non[- ]banking financial compan", re.I), 4),
        (re.compile(r"\bnbfc\b", re.I), 3),
        (re.compile(r"division\s+iii", re.I), 4),
        (re.compile(r"housing finance compan", re.I), 2),
        (re.compile(r"subordinated liabilit", re.I), 2),
        (re.compile(r"borrowings\s*\(other than debt securities\)", re.I), 3),
        (re.compile(r"capital to risk[- ]weighted assets ratio|\bcrar\b", re.I), 2),
    ],
    "banking": [
        (re.compile(r"banking regulation act", re.I), 4),
        (re.compile(r"third schedule to the banking", re.I), 5),
        (re.compile(r"\bscheduled commercial bank\b", re.I), 4),
        (re.compile(r"\b(?:small finance|payments) bank\b", re.I), 3),
        (re.compile(r"basel iii", re.I), 2),
        (re.compile(r"\bcasa\b", re.I), 1),
    ],
    "insurance": [
        (re.compile(r"insurance regulatory and development authority|\birdai?\b", re.I), 4),
        (re.compile(r"policyholders'? (?:account|fund)", re.I), 4),
        (re.compile(r"\b(?:life|general|health) insurance compan", re.I), 3),
        (re.compile(r"solvency (?:ratio|margin)", re.I), 2),
        (re.compile(r"premium earned|gross written premium", re.I), 2),
    ],
}

_NOT_APPLICABLE: dict[str, frozenset[str]] = {
    "ind_as_div2": frozenset(),
    "nbfc_div3": frozenset({"financial.ebitda", "financial.ebitda_margin", "financial.inventories"}),
    "banking": frozenset({
        "financial.ebitda", "financial.ebitda_margin", "financial.inventories",
        "financial.trade_receivables",
    }),
    "insurance": frozenset({
        "financial.ebitda", "financial.ebitda_margin", "financial.inventories",
        "financial.trade_receivables",
    }),
}

MIN_SCORE = 4


@dataclass
class ScheduleResult:
    schedule: Schedule
    scores: dict[str, int] = field(default_factory=dict)
    evidence: dict[str, list[str]] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return SCHEDULE_LABELS[self.schedule]


def classify_schedule(texts: Iterable[str]) -> ScheduleResult:
    """Classify the issuer from page texts (cover + financial statement pages is ideal).
    Falls back to ``ind_as_div2`` when no schedule reaches MIN_SCORE or the top two tie."""
    blob = "\n".join(t or "" for t in texts)
    scores: dict[str, int] = {}
    evidence: dict[str, list[str]] = {}
    for sched, signals in _SIGNALS.items():
        total = 0
        hits: list[str] = []
        for rx, weight in signals:
            found = rx.findall(blob)
            if found:
                total += weight + min(len(found) - 1, 2)
                m = rx.search(blob)
                if m:
                    hits.append(m[0].strip())
        scores[sched] = total
        evidence[sched] = hits
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    best, best_score = ranked[0]
    if best_score < MIN_SCORE or best_score == ranked[1][1]:
        return ScheduleResult("ind_as_div2", scores, evidence)
    return ScheduleResult(best, scores, evidence)  # type: ignore[arg-type]


def not_applicable_fields(schedule: str) -> frozenset[str]:
    """Catalog fields the schedule's statements do not present (a miss there is not an error)."""
    return _NOT_APPLICABLE.get(schedule, frozenset())


def is_not_applicable(field_id: str, schedule: str) -> bool:
    return field_id in not_applicable_fields(schedule)


# --- NBFC Division III labels ---------------------------------------------------------------

_LEAD = r"^\s*(?:\(?[a-z0-9]{1,4}\)?[.)]?\s+)*"
NBFC_BORROWING_COMPONENTS: dict[str, re.Pattern[str]] = {
    "debt_securities": re.compile(_LEAD + r"debt securities\b", re.I),
    "borrowings_other": re.compile(_LEAD + r"borrowings\s*\(other than debt securities\)", re.I),
    "subordinated": re.compile(_LEAD + r"subordinated liabilit(?:y|ies)\b", re.I),
    "deposits": re.compile(_LEAD + r"deposits\b(?!\s+with)", re.I),
}
_PRINTED_TOTAL = re.compile(_LEAD + r"total borrowings?\b", re.I)
NET_WORTH_LABELS = re.compile(
    r"\b(?:total equity|equity attributable to (?:the )?owners|net worth|"
    r"equity share capital|other equity|shareholders'? funds)\b",
    re.I,
)
DEBT_EQUITY_LABELS = re.compile(
    r"(?:debt[\s\-\u2013]*(?:to[\s\-\u2013]*)?equity ratio|"
    r"total borrowings?\s*(?:/|to)\s*total equity|borrowings? to (?:total )?equity)",
    re.I,
)
_NUMTOK = re.compile(r"^\(?-?\d[\d,]*(?:\.\d+)?\)?$")
_DASH = {"-", "\u2013", "\u2014", "\u2212", "nil"}
_NOTEREF = re.compile(r"^(?:\d{1,2}\s*\([a-z0-9]+\)|\([a-z0-9]{1,4}\)|\d{1,2}[a-z])$", re.I)


def nbfc_component_kind(label: str) -> str | None:
    """Which NBFC borrowing component a row label is, or None."""
    text = re.sub(r"\s+", " ", label or "").strip()
    if _PRINTED_TOTAL.match(text):
        return None
    for kind, rx in NBFC_BORROWING_COMPONENTS.items():
        if rx.match(text):
            return kind
    return None


def is_net_worth_label(label: str) -> bool:
    return bool(NET_WORTH_LABELS.search(label or ""))


def is_debt_equity_label(label: str) -> bool:
    return bool(DEBT_EQUITY_LABELS.search(label or ""))


def parse_amount(raw: str) -> Decimal | None:
    text = (raw or "").strip()
    if text.lower() in _DASH:
        return Decimal(0)
    if not _NUMTOK.match(text):
        return None
    neg = text.startswith("(") and text.endswith(")")
    try:
        v = Decimal(text.strip("()").replace(",", ""))
    except InvalidOperation:
        return None
    return -v if neg else v


@dataclass
class ComponentRow:
    kind: str
    label: str
    raw: list[str]  # printed amounts, column order
    values: list[Decimal | None]
    line: str  # source text holding label and amounts (for the quote)


def _tokens_to_amounts(tokens: list[str]) -> tuple[list[str], bool]:
    """(amount tokens, stopped_on_word). Note references are skipped."""
    out: list[str] = []
    for tok in tokens:
        t = tok.strip("*:;,")
        if not t or _NOTEREF.match(t):
            continue
        if t.lower() in _DASH or _NUMTOK.match(t):
            out.append(t)
        elif re.search(r"[A-Za-z]", t):
            return out, True
    return out, False


def nbfc_borrowing_components(
    page_text: str, n_columns: int | None = None
) -> dict[str, ComponentRow]:
    """Component rows of an NBFC balance sheet in the page text.

    Handles "label  n1 n2 n3" on one line and labels whose amounts follow on the next lines
    (one per line), as PDF text extraction often produces. Returns {} when the page prints its
    own "Total borrowings" line, or when fewer than two core components are found."""
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in (page_text or "").splitlines()]
    lines = [ln for ln in lines if ln]
    if any(_PRINTED_TOTAL.match(ln) for ln in lines):
        return {}
    rows: dict[str, ComponentRow] = {}
    for i, ln in enumerate(lines):
        kind = nbfc_component_kind(ln)
        if kind is None or kind in rows:
            continue
        m = NBFC_BORROWING_COMPONENTS[kind].match(ln)
        if m is None:
            continue
        label = m[0].strip()
        rest = ln[m.end():]
        amounts, _ = _tokens_to_amounts(rest.split())
        first_rest = rest
        j = i + 1
        if not amounts:
            while j < len(lines) and j <= i + 12:
                nxt = lines[j]
                if nbfc_component_kind(nxt) or _PRINTED_TOTAL.match(nxt):
                    break
                got, stopped = _tokens_to_amounts(nxt.split())
                if stopped or not got:  # a following line with words ends this row
                    break
                amounts.extend(got)
                first_rest = first_rest or nxt
                j += 1
                if n_columns is not None and len(amounts) >= n_columns + 1:
                    break
        if n_columns is not None and len(amounts) == n_columns + 1:
            first = next((t.strip("*:;,") for t in first_rest.split() if t.strip("*:;,")), "")
            if re.fullmatch(r"\d{1,2}[A-Za-z]?", first):
                amounts = amounts[1:]
        if n_columns is not None and len(amounts) > n_columns:
            amounts = amounts[:n_columns]
        if amounts:
            rows[kind] = ComponentRow(
                kind, label, amounts, [parse_amount(a) for a in amounts],
                " ".join([ln, *lines[i + 1 : j]]) if j > i + 1 else ln,
            )
    core = [k for k in rows if k != "deposits"]
    if len(core) < 2:
        return {}
    widths = {len(r.values) for r in rows.values()}
    if len(widths) != 1:
        common = max(widths, key=lambda w: sum(len(r.values) == w for r in rows.values()))
        rows = {k: r for k, r in rows.items() if len(r.values) == common}
        if len([k for k in rows if k != "deposits"]) < 2:
            return {}
    return rows


def sum_components(rows: dict[str, ComponentRow]) -> list[Decimal | None]:
    """Column-wise sum of component rows; a column is None if any component is unreadable."""
    if not rows:
        return []
    widths = {len(r.values) for r in rows.values()}
    if len(widths) != 1:
        return []
    out: list[Decimal | None] = []
    for c in range(widths.pop()):
        vals = [r.values[c] for r in rows.values()]
        out.append(None if any(v is None for v in vals) else sum(vals, Decimal(0)))  # type: ignore[arg-type]
    return out


def debt_equity(total_borrowings: Decimal | None, equity: Decimal | None) -> Decimal | None:
    """Total borrowings / total equity, None when equity is missing or zero."""
    if total_borrowings is None or equity is None or equity == 0:
        return None
    return (total_borrowings / equity).quantize(Decimal("0.01"))


def net_worth_from_components(
    equity_share_capital: Decimal | None, other_equity: Decimal | None
) -> Decimal | None:
    """NBFC net worth = Equity share capital + Other equity (when Total equity is not printed)."""
    if equity_share_capital is None or other_equity is None:
        return None
    return equity_share_capital + other_equity
