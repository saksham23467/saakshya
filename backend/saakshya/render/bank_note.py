"""The deterministic blocks of the Bank's own IC-note layout (`special:<block>` refs).

Each block turns facts, metrics, rule results and the CME statement into note lines; nothing
here computes a figure the metrics did not (a block only arranges and labels them), and a
value that is missing or under review keeps its exception marking. The blocks follow the
layout of the use-case owner's sample note: memo header, the executive-summary table, the
limits and exposure tables, the proposal, the deviation statement and the anchor quality lines.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from saakshya.access import MASKED_TEXT
from saakshya.domain import Unit

if TYPE_CHECKING:
    from saakshya.render.note import NoteLine, _Filler

_IST = timedelta(hours=5, minutes=30)
_LIMIT_ROWS = (
    # (rule, label, limit metric, base cme input, current exposure cme input, profile)
    ("IP/EQ/4.4.3", "Regulatory: direct capital market exposure", "direct_cme_limit",
     "capital_and_reserves", "direct_cme_exposure", None),
    ("IP/EQ/4.4.1", "Internal, Mainboard: single scrip exposure", "single_ipo_limit",
     "bank_net_worth", None, "mainboard"),
    ("IP/EQ/4.4.2", "Internal, Mainboard: total Mainboard exposure", "aggregate_ipo_limit",
     "bank_net_worth", "mainboard_ipo_exposure", "mainboard"),
    ("IP/EQ/6.1.1", "Internal, SME: investment limit in SME IPOs", "sme_ipo_limit",
     "bank_net_worth", "sme_ipo_exposure", "sme"),
)  # fmt: skip


@dataclass(frozen=True)
class NoteContext:
    """What the Bank's layout needs besides the analysis: the rule set, the CME statement (None
    in the internal tier, where it is DCM-only), the case's analysis settings and its profile."""

    rules: object = None
    cme: object = None
    case_cfg: object = None
    profile: str = "mainboard"
    anchor_names: tuple[str, ...] = ()
    anchor_cite: str | None = None


def _crore(v: Decimal | str | None) -> str:
    from saakshya.render.note import show_value

    return "n/a" if v is None else show_value(str(v), Unit.INR_crore)


def _compose(fl: _Filler, label: str, template: str, tag: str = "EXTRACTED"):
    """One line from a sentence template with {{ref}} placeholders (filled by the note's
    filler, so a missing or under-review value keeps its marking), citations merged."""
    from saakshya.render.note import _PLACEHOLDER, NOT_AVAILABLE, NoteLine

    refs = _PLACEHOLDER.findall(template)
    fields = tuple(dict.fromkeys(r for r in refs if r.startswith("field:"))) if tag == "EXTRACTED" else ()
    if refs and all(fl.resolve(r)[0] == NOT_AVAILABLE for r in refs):
        # nothing to show: read like any missing field rather than a sentence of blanks
        return NoteLine(tag, label, f"{NOT_AVAILABLE} \u2013 MISSING", (), True, fact_refs=fields)  # type: ignore[arg-type]
    text, exc, cites = fl.fill(template)
    return NoteLine(tag, label, text, tuple(cites), exc, fact_refs=fields)  # type: ignore[arg-type]


def memo(fl: _Filler, analysis, ctx: NoteContext, case_name: str) -> list[NoteLine]:
    from saakshya.render.note import NoteLine

    run = analysis.run
    when = (run.as_of if run.as_of.tzinfo else run.as_of.replace(tzinfo=UTC)) + _IST
    name = fl.resolve("field:issuer.legal_name")[0]
    issuer = case_name if name.startswith("[not available") else name
    return [
        NoteLine("TEMPLATE", "Date", f"{when:%d %B %Y}"),
        NoteLine("TEMPLATE", "To", "Investment Committee"),
        NoteLine("TEMPLATE", "From", "Treasury Front Office"),
        NoteLine("TEMPLATE", "Subject", f"Approval for investment in the IPO of {issuer}"),
    ]


def exec_table(fl: _Filler, analysis, ctx: NoteContext) -> list[NoteLine]:
    lines = [
        fl.field_line("field:issuer.industry"),
        fl.field_line("field:issuer.incorporation_date"),
        fl.field_line("field:issuer.promoters"),
        fl.field_line("field:issuer.registered_office"),
        _compose(fl, "Present issue",
                 "Fresh issue: {{field:issue.fresh_issue_shares}} shares; offer for sale: "
                 "{{field:issue.ofs_shares}} shares; employee reservation: "
                 "{{field:issue.employee_reservation}} shares"),
        _compose(fl, "Total issue size",
                 "{{metric:issue_size_at_upper}} at the upper band (net of the employee discount); "
                 "{{metric:issue_size_at_lower}} at the lower band", tag="CALCULATED"),
        _compose(fl, "Allocation",
                 "QIB {{field:issue.qib_reservation_pct}}; NII {{field:issue.nii_reservation_pct}}; "
                 "Retail {{field:issue.retail_reservation_pct}}"),
        _compose(fl, "Price band",
                 "{{field:issue.price_band_lower}} to {{field:issue.price_band_upper}} per equity share "
                 "of face value {{field:issue.face_value}}; lot for application "
                 "{{field:issue.bid_lot}} shares"),
        _compose(fl, "EPS and P/E",
                 "EPS {{metric:eps_annualised}} (latest full year, post-issue shares); P/E "
                 "{{metric:pe_post_issue_at_upper}} at the upper band and "
                 "{{metric:pe_post_issue_at_lower}} at the lower band", tag="CALCULATED"),
        _compose(fl, "Date of issue opening / closure",
                 "{{field:issue.bid_open_date}} to {{field:issue.bid_close_date}}"),
        fl.field_line("field:issue.brlms"),
        fl.field_line("field:issue.registrar"),
        fl.field_line("field:issuer.listing_exchanges"),
        _compose(fl, "Issuer long-term rating",
                 "{{field:rating.rating_agency}} {{field:rating.rating}}/{{field:rating.rating_outlook}} "
                 "(rationale dated {{field:rating.rating_date}})"),
    ]  # fmt: skip
    return lines


def _metric(fl: _Filler, mid: str):
    return fl.metrics.get((mid, None))


def _input(fl: _Filler, mid: str, ref: str) -> str | None:
    m = _metric(fl, mid)
    if m is None:
        return None
    return next((i.value for i in m.inputs if i.ref == ref and i.value is not None), None)


def limits_table(fl: _Filler, analysis, ctx: NoteContext) -> list[NoteLine]:
    """Limit, narration, amount, current exposure, available limit and application per limit."""
    from saakshya.render.note import NoteLine

    out: list[NoteLine] = []
    rules = {r.rule_id: r for r in analysis.policy.results}
    app = _metric(fl, "application_amount")
    app_text = MASKED_TEXT if app is not None and app.status == "MASKED" else (
        _crore(app.result) if app is not None and app.result is not None else "n/a"
    )
    for rid, label, lim_id, base_key, cur_key, profile in _LIMIT_ROWS:
        rule = next((r for r in (ctx.rules.rules if ctx.rules else []) if r.id == rid), None)
        pct = rule.threshold if rule is not None else "?"
        if profile is not None and profile != ctx.profile:
            out.append(NoteLine("CALCULATED", label, f"{pct}% of net worth: not applicable to a "
                                f"{ctx.profile} issue", (), False, True))  # fmt: skip
            continue
        lim = _metric(fl, lim_id)
        res = rules.get(rid)
        if lim is None or lim.status == "MASKED" or res is None:
            out.append(NoteLine("CALCULATED", label, f"{pct}% \u2013 {MASKED_TEXT}", (), False))
            continue
        base = _input(fl, lim_id, f"cme:{base_key}")
        base_name = "net worth" if base_key == "bank_net_worth" else "paid-up capital and reserves"
        cur = _input(fl, "aggregate_ipo_after_bid" if cur_key == "mainboard_ipo_exposure"
                     else "direct_cme_after_bid" if cur_key == "direct_cme_exposure"
                     else "sme_ipo_after_bid", f"cme:{cur_key}") if cur_key else None  # fmt: skip
        amount = lim.result
        avail = None if amount is None else amount - Decimal(cur or 0)
        parts = [
            f"{pct}% of {base_name} ({_crore(base)}) = {_crore(amount)}",
            f"current exposure {_crore(cur) if cur_key else 'n/a'}",
            f"available {_crore(avail)}",
            f"application {app_text}",
            res.status + ("; close to the limit" if res.near_limit else ""),
        ]
        cites = (f"Saakshya calculation (policy rule {rid})", "CME summary")
        out.append(NoteLine("CALCULATED", f"{rid} {label}", " \u00b7 ".join(parts), cites,
                            res.status not in ("PASS", "CONDITIONAL"),
                            cells=(label, " \u00b7 ".join(parts))))  # fmt: skip
    return out


def exposure_summary(fl: _Filler, analysis, ctx: NoteContext) -> list[NoteLine]:
    """The Bank's current exposure by portfolio, from the CME statement."""
    from saakshya.render.note import NoteLine

    cme = ctx.cme
    if cme is None:
        return [NoteLine("CALCULATED", "Portfolio exposure", MASKED_TEXT, (), False)]
    cite = (f"CME summary (as on {cme.as_on:%d-%b-%Y})",)
    groups: dict[str, list] = defaultdict(list)
    for h in cme.holdings:
        groups[h.portfolio].append(h)
    out: list[NoteLine] = []
    total = Decimal(0)
    for portfolio in ("Existing equity", "Mainboard IPO", "SME IPO", *sorted(
        set(groups) - {"Existing equity", "Mainboard IPO", "SME IPO"})):  # fmt: skip
        rows = groups.get(portfolio, [])
        known = [h.cost for h in rows if h.cost is not None]
        sub = sum(known, Decimal(0))
        total += sub
        detail = "; ".join(f"{h.issuer} {_crore(h.cost)}" for h in rows) or "none"
        out.append(NoteLine("EXTRACTED", portfolio, f"{_crore(sub)} ({detail})", cite,
                            len(known) < len(rows), fact_refs=("cme:holdings",),
                            cells=(portfolio, f"{_crore(sub)} ({detail})")))  # fmt: skip
    out.append(NoteLine("CALCULATED", "Total portfolio exposure", _crore(total), cite,
                        cells=("Total", _crore(total))))
    overall = cme.values.get("overall_cme_exposure")
    if overall is not None:
        out.append(NoteLine("EXTRACTED", "Capital market exposure as per the statement",
                            _crore(overall), cite, fact_refs=("cme:overall_cme_exposure",)))  # fmt: skip
    for w in cme.warnings:
        out.append(NoteLine("EXCEPTION", "Conflict in the exposure statement", w, cite, True))
    return out


def proposal_wording(fl: _Filler, analysis, ctx: NoteContext, case_name: str = "") -> list[NoteLine]:
    """The allotment range, the unofficial grey-market line with its caveat, and the draft
    recommendation wording (the share count and amount are calculated; the IC decides)."""
    from saakshya.render.note import NoteLine

    out: list[NoteLine] = []
    over = analysis.run.oversubscription
    lo = _metric(fl, "expected_allotment_amount_low")
    hi = _metric(fl, "expected_allotment_amount")
    if over and lo is not None and hi is not None and lo.result is not None and hi.result is not None:
        o = Decimal(over)
        out.append(NoteLine(
            "CALCULATED", "Expected oversubscription under QIB",
            f"{o.normalize():f} times to {(o * 2).normalize():f} times (proposal assumption)",
            ("analysis input",),
        ))  # fmt: skip
        out.append(NoteLine(
            "CALCULATED", "Expected allotment", f"{_crore(hi.result)} to {_crore(lo.result)}",
            (fl.metric_cite(hi),),
        ))  # fmt: skip
    gmp = getattr(ctx.case_cfg, "gmp", None) if ctx.case_cfg is not None else None
    if gmp is not None and analysis.run.gmp is not None:
        when = gmp.retrieved_at.astimezone(UTC) + _IST
        out.append(NoteLine(
            "EXTRACTED", "Grey market premium (unofficial)",
            f"\u20b9{Decimal(analysis.run.gmp):,.2f} per share \u00b7 {gmp.source} \u00b7 retrieved "
            f"{when:%d %b %Y %H:%M} IST \u00b7 unofficial and unregulated; the Bank does not rely on it",
            ("Reviewer input",), False, fact_refs=("proposal:gmp",),
        ))  # fmt: skip
    shares = _metric(fl, "application_shares")
    amount = _metric(fl, "application_amount")
    upper = fl.facts.get(("issue.price_band_upper", None))
    name = fl.resolve("field:issuer.legal_name")[0]
    ok = all(x is not None and x.status in ("OK", "REVIEW") and x.result is not None
             for x in (shares, amount)) and upper is not None and upper.value  # fmt: skip
    if ok:
        issuer = name if not name.startswith("[not available") else (case_name or "the issuer")
        text = (
            f"We recommend {issuer}, not exceeding {int(shares.result):,} Equity shares at a price "
            f"not exceeding the maximum bid price of \u20b9{Decimal(upper.value):,.2f} per share and "
            f"not exceeding the aggregate sum of {_crore(amount.result)} (decision: Investment "
            "Committee)"
        )
        out.append(NoteLine("CALCULATED", "Draft recommendation wording", text,
                            (fl.metric_cite(shares), fl.metric_cite(amount)), False))  # fmt: skip
    else:
        out.append(NoteLine("EXCEPTION", "Draft recommendation wording",
                            "not available: the application or the price band is missing", (), True))  # fmt: skip
    return out


def deviation(fl: _Filler, analysis, ctx: NoteContext) -> list[NoteLine]:
    """"No deviation" only when every applicable rule passes (or is conditional)."""
    from saakshya.render.note import NoteLine

    bad = [r for r in analysis.policy.results if r.status in ("FAIL", "MANUAL_REVIEW")]
    cite = ("Saakshya calculation (policy rules)",)
    if not bad:
        tail = " (provisional \u2013 the policy rules are not signed off)" if analysis.policy.provisional else ""
        return [NoteLine("CALCULATED", "Deviation",
                         "No deviation: every applicable policy test passes at the proposed application"
                         + tail, cite, False)]  # fmt: skip
    return [
        NoteLine("CALCULATED", f"{r.rule_id} {r.title}", f"{r.status}: {'; '.join(r.reasons)}", cite, True)
        for r in bad
    ]


def anchor_quality(fl: _Filler, analysis, ctx: NoteContext) -> list[NoteLine]:
    """The anchor book in two lines: size and price, and domestic mutual fund participation."""
    from saakshya.render.note import NoteLine

    return [
        _compose(fl, "Anchor book",
                 "{{field:anchor.anchor_portion_shares}} shares at {{field:anchor.anchor_price}} = "
                 "{{metric:anchor_value}}, {{metric:anchor_pct_of_issue}} of the issue", tag="CALCULATED"),
        _compose(fl, "Domestic mutual funds",
                 "{{field:anchor.anchor_mf_count}} domestic mutual funds through "
                 "{{field:anchor.anchor_mf_scheme_count}} schemes took {{field:anchor.anchor_mf_share}} "
                 "of the anchor book"),
        *(
            [NoteLine("CALCULATED", "Anchor investors named in the allocation letter",
                      ", ".join(ctx.anchor_names),
                      (ctx.anchor_cite,) if ctx.anchor_cite else (), False)]
            if ctx.anchor_names else []
        ),
    ]


BLOCKS = {
    "exec_table": exec_table, "limits_table": limits_table, "exposure_summary": exposure_summary,
    "proposal_wording": proposal_wording, "deviation": deviation, "anchor_quality": anchor_quality,
}  # fmt: skip


def special_lines(block: str, fl: _Filler, analysis, ctx: NoteContext, case_name: str):
    if block == "memo":
        return memo(fl, analysis, ctx, case_name)
    if block == "proposal_wording":
        return proposal_wording(fl, analysis, ctx, case_name)
    return BLOCKS[block](fl, analysis, ctx)
