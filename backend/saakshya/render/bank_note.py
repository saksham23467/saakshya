"""The deterministic blocks of the Bank's own IC-note layout (`special:<block>` refs).

Each block turns facts, metrics, rule results and the CME statement into note lines; nothing
here computes a figure the metrics did not (a block only arranges and labels them), and a
value that is missing or under review keeps its exception marking. The blocks follow the
layout of the use-case owner's sample note: memo header, the executive-summary table, the
limits and exposure tables, the proposal, the deviation statement and the anchor quality lines.
"""

from __future__ import annotations

import re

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
    anchor_rows: tuple = ()
    anchor_cite: str | None = None
    # RHP-only profile tables (Board of Directors, Products / segments, Business highlights),
    # built by saakshya.extract.profile_tables from the RHP pages; None when no RHP is stored.
    profile_tables: object = None
    # name key -> (name, shares, page, category) from the RHP selling-shareholder offer tables
    selling_offer: dict = None  # type: ignore[assignment]
    # RHP-only inputs of the analysis layer (saakshya.render.analysis_layer): ownership before
    # the issue, the promoters' holding, the order book, governance/litigation flags, and the
    # full selling-shareholder list. Empty when no RHP is stored.
    ownership: tuple = ()
    promoters_holding: object = None
    order_book: tuple | None = None
    governance_flags: tuple = ()
    sellers: tuple = ()
    seller_pages: tuple = ()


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
    """The anchor book summary plus the totals when the allocation letter names the investors."""
    from decimal import Decimal
    from saakshya.render.note import NoteLine

    lines: list[NoteLine] = [
        _compose(fl, "Anchor book",
                 "{{field:anchor.anchor_portion_shares}} shares at {{field:anchor.anchor_price}} = "
                 "{{metric:anchor_value}}, {{metric:anchor_pct_of_issue}} of the issue", tag="CALCULATED"),
        _compose(fl, "Domestic mutual funds",
                 "{{field:anchor.anchor_mf_count}} domestic mutual funds through "
                 "{{field:anchor.anchor_mf_scheme_count}} schemes took {{field:anchor.anchor_mf_share}} "
                 "of the anchor book"),
    ]
    cites = (ctx.anchor_cite,) if ctx.anchor_cite else ("Anchor allocation letter",)
    # The note shows only the totals here; the breakdown by type and the ten largest anchors
    # are separate tables built from ctx.anchor_rows.
    if ctx.anchor_rows:
        has_alloc = any(r.shares is not None for r in ctx.anchor_rows)
        if has_alloc:
            tot_shares = sum(r.shares or 0 for r in ctx.anchor_rows)
            tot_cr = sum(
                Decimal(r.amount_cr.replace(",", ""))
                for r in ctx.anchor_rows
                if r.amount_cr
            )
            tot_pct = sum(
                Decimal(r.pct.rstrip("%"))
                for r in ctx.anchor_rows
                if r.pct
            )
            # Each row's share is rounded to 2 decimals, so the summed shares can drift by up to
            # half a unit in the last place per row. When every row carries a share and the sum
            # is within that rounding band of 100%, show 100.00%; otherwise show the exact sum.
            pct_rows = [r for r in ctx.anchor_rows if r.pct]
            tot_pct_text = f"{tot_pct:.2f}%"
            if pct_rows and len(pct_rows) == len(ctx.anchor_rows):
                band = Decimal("0.005") * len(pct_rows) + Decimal("0.0001")
                if abs(tot_pct - Decimal(100)) <= band:
                    tot_pct_text = "100.00%"
            header = ("Anchor investors", "Shares allocated", "Amount (₹ Cr)", "% of anchor portion")
            summary_row = (
                f"Total ({len(ctx.anchor_rows)} anchor investors)",
                f"{tot_shares:,}",
                f"{tot_cr:,.2f}" if any(r.amount_cr for r in ctx.anchor_rows) else "Not disclosed in RHP",
                tot_pct_text if pct_rows else "Not disclosed in RHP",
            )
        else:
            header = ("Anchor investors", "Number")
            summary_row = (f"Total ({len(ctx.anchor_rows)} anchor investors)", str(len(ctx.anchor_rows)))
        lines.append(NoteLine("EXTRACTED", "Anchor investor totals", " ".join(summary_row), cites, False,
                              grid=(header, summary_row)))
    elif ctx.anchor_names:
        summary_row = (f"Total ({len(ctx.anchor_names)} anchor investors)", str(len(ctx.anchor_names)))
        lines.append(NoteLine("EXTRACTED", "Anchor investor totals", " ".join(summary_row), cites, False,
                              grid=(("Anchor investors", "Number"), summary_row)))
    allocated = sorted(
        (r for r in (ctx.anchor_rows or ()) if getattr(r, "shares", None)),
        key=lambda r: (-r.shares, r.serial),
    )
    sentence = ""
    review = False
    if allocated:
        from types import SimpleNamespace

        from saakshya.render import analysis_layer as al

        top = allocated[:6]
        names = [" ".join(r.name.split()) for r in top]
        joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        total = sum(r.shares for r in allocated)
        share = al.q(Decimal(sum(r.shares for r in top)) / Decimal(total) * 100)
        d = al.Data(analysis if analysis is not None else SimpleNamespace(facts=[], metrics=[]), ctx)
        mf_count = al.anchor_types(d, ctx)[0][0][1]
        reported_mf, review = d.fnum("anchor.anchor_mf_scheme_count")
        if reported_mf is None or int(reported_mf) != mf_count:
            review = False
        count = len(ctx.anchor_rows)
        lead = f"The anchor book has {count} investor{'s' if count != 1 else ''}"
        if mf_count:
            lead += (f", including {mf_count} domestic mutual fund scheme{'s' if mf_count != 1 else ''}"
                     + (" (under review)" if review else ""))
        if len(allocated) > len(top):
            sentence = (f"{lead}, and the {len(top)} largest by allocation are {joined}, "
                        f"which together took {share:.2f}% of the allocated anchor shares.")
        else:
            sentence = f"{lead}: {joined}."
    elif ctx.anchor_names:
        from saakshya.extract.guards import smart_title

        names = [smart_title(n) if n.isupper() else n for n in ctx.anchor_names[:6]]
        joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        n = len(ctx.anchor_names)
        sentence = (f"The anchor allocation letter names {n} investor{'s' if n != 1 else ''}"
                    + (", including " if n > len(names) else ": ") + joined + ".")
    if sentence:
        label = "Largest anchor investors" if allocated else "Anchor investors"
        lines.insert(2, NoteLine("EXTRACTED", label, sentence, cites, review))
    return lines


def peer_comparison(fl: _Filler, analysis, ctx: NoteContext, case_name: str = "") -> list[NoteLine]:
    """The Peer Comparison table of the Valuation section: the issuer and each listed peer with
    face value, EPS, P/E, RoNW and NAV, as the RHP's comparison table (or, only when the RHP
    does not give it, an allow-listed market page) prints them. A cell the source does not print
    is a dash and a printed NA stays NA; nothing is filled in. The table is arranged from the
    stored peer text fields; it computes nothing."""
    from saakshya.extract.peers import RONW_FIELD, TABLE_FIELD, comparison_grid
    from saakshya.render.note import NOT_AVAILABLE, NoteLine

    usable = ("OK", "REVIEW")
    table = fl.facts.get((TABLE_FIELD, None))
    if table is None or table.status not in usable or not table.value:
        why = table.status if table is not None else "MISSING"
        return [NoteLine("EXTRACTED", "Peer comparison", f"{NOT_AVAILABLE} – {why}", (), True,
                         fact_ref=f"field:{TABLE_FIELD}")]  # fmt: skip
    ronw = fl.facts.get((RONW_FIELD, None))
    ronw_text = ronw.value if ronw is not None and ronw.status in usable else None
    name = fl.resolve("field:issuer.legal_name")[0]
    issuer = name if not name.startswith("[not available") else (case_name or "Issuer")
    grid = comparison_grid(table.value, ronw_text, issuer)
    if len(grid) < 2:
        return [NoteLine("EXTRACTED", "Peer comparison", f"{NOT_AVAILABLE} – MISSING", (), True,
                         fact_ref=f"field:{TABLE_FIELD}")]  # fmt: skip
    review = table.status == "REVIEW" or (ronw is not None and ronw.status == "REVIEW" and ronw_text)
    cites = tuple(dict.fromkeys(
        c for c in (fl.fact_cite(f) for f in (table, ronw) if f is not None and f.value) if c
    ))
    text = "; ".join(" | ".join(row) for row in grid[1:])
    label = "Peer comparison (under review)" if review else "Peer comparison"
    return [NoteLine("EXTRACTED", label, text, cites, bool(review), fact_ref=f"field:{TABLE_FIELD}",
                     fact_refs=(f"field:{TABLE_FIELD}", f"field:{RONW_FIELD}"), grid=tuple(grid))]  # fmt: skip


BLOCKS = {
    "exec_table": exec_table, "limits_table": limits_table, "exposure_summary": exposure_summary,
    "proposal_wording": proposal_wording, "deviation": deviation, "anchor_quality": anchor_quality,
}  # fmt: skip


def _pages_label(pages) -> str:
    ps = sorted({p for p in pages if p})
    if not ps:
        return "RHP"
    if len(ps) == 1:
        return f"RHP page {ps[0]}"
    contiguous = ps[-1] - ps[0] == len(ps) - 1
    return f"RHP pages {ps[0]}–{ps[-1]}" if contiguous else "RHP pages " + ", ".join(str(p) for p in ps)


def _profile_grid(label: str, header: tuple[str, ...], body: list[tuple[str, ...]], pages) -> list:
    from saakshya.extract.profile_tables import NOT_DISCLOSED
    from saakshya.render.note import NoteLine

    if not body:
        body = [(NOT_DISCLOSED,) + ("",) * (len(header) - 1)]
    grid = (header, *body)
    # Page citations go in the label ("Board of Directors (RHP pages 307-309)"): the note must not
    # print "RHP p.N" source clutter, and a citation string without "p.N" breaks refs parsing.
    if pages:
        label = f"{label} ({_pages_label(pages)})"
    text = "; ".join(" | ".join(row) for row in grid[1:])
    return [NoteLine("EXTRACTED", label, text, (), False, grid=grid)]


_MONTHS = {m: m[:3] for m in ("January", "February", "March", "April", "May", "June", "July",
                             "August", "September", "October", "November", "December")}


def _short_date(text: str) -> str:
    """'September 29, 2025' -> '29 Sep 2025' so the narrow Since column does not split words."""
    m = re.fullmatch(r"([A-Z][a-z]+)\s+(\d{1,2}),\s*(\d{4})", text or "")
    if m and m.group(1) in _MONTHS:
        return f"{m.group(2)} {_MONTHS[m.group(1)]} {m.group(3)}"
    return text


def board_of_directors(fl, analysis, ctx: NoteContext, case_name: str):
    """Board of Directors table from the RHP 'Our Management' section (profiles + board table)."""
    from saakshya.extract.profile_tables import NOT_DISCLOSED

    header = ("#", "Name", "Designation", "Since", "Education", "Experience",
              "Prior / current roles")
    pt = ctx.profile_tables
    body: list[tuple[str, ...]] = []
    pages: set[int] = set()
    for i, d in enumerate(getattr(pt, "board", ()) or (), 1):
        name = d.name.shown + (" (Promoter)" if d.promoter else "")
        cells = (d.name, d.designation, d.since, d.education, d.experience, d.roles)
        pg = sorted({c.page for c in cells if c.page and c.verified})
        pages.update(pg)
        page_txt = ", ".join(str(p) for p in pg) if pg else NOT_DISCLOSED
        body.append((str(i), name, d.designation.shown, _short_date(d.since.shown), d.education.shown,
                     d.experience.shown, d.roles.shown))
    return _profile_grid("Board of Directors", header, body, pages)


def business_segments(fl, analysis, ctx: NoteContext, case_name: str):
    """Products / business segments table from the RHP 'Our Business' section."""
    from saakshya.extract.profile_tables import NOT_DISCLOSED

    header = ("Segment", "Description", "Key products")
    pt = ctx.profile_tables
    body: list[tuple[str, ...]] = []
    pages: set[int] = set()
    for sgm in getattr(pt, "segments", ()) or ():
        pg = sorted({c.page for c in (sgm.name, sgm.description, sgm.products) if c.page and c.verified})
        pages.update(pg)
        seg_name = sgm.name.shown + (f" (page {', '.join(str(p) for p in pg)})" if pg else "")
        body.append((seg_name, sgm.description.shown, sgm.products.shown))
    return _profile_grid("Products / business segments", header, body, pages)


def business_highlights(fl, analysis, ctx: NoteContext, case_name: str):
    """Business highlights table: only statements the RHP itself makes, each with its page."""
    header = ("Metric", "Value", "As of / period", "Page")
    pt = ctx.profile_tables
    body: list[tuple[str, ...]] = []
    pages: set[int] = set()
    for h in getattr(pt, "highlights", ()) or ():
        if h.value.page:
            pages.add(h.value.page)
        body.append((h.metric, h.value.shown, h.as_of.shown, str(h.value.page) if h.value.page else ""))
    return _profile_grid("Business highlights", header, body, pages)


def _analysis_lines(block: str, fl, analysis, ctx: NoteContext):
    """Grids of the analysis layer as note lines (one line per table)."""
    from saakshya.render import analysis_layer as al
    from saakshya.render.note import NoteLine

    d = al.Data(analysis, ctx)
    grids = []
    if block == "overall_view":
        head, sf = al.verdict(d, ctx)
        grids = [head, sf]
        notes = getattr(sf, "notes", None)
        if notes:
            grids.append(al.Grid("Also worth noting", ("Area", "Observation"), [(a, b) for a, b in notes],
                                 [""] * len(notes), (1.6, 6.2)))
        grids.append(al.key_figures(d, ctx))
    elif block == "issue_split":
        grids = al.issue_split(d, ctx)
    elif block == "ownership":
        grids = [al.ownership(d, ctx)]
    elif block == "peer_implied_price":
        grids = [al.peer_implied(d, ctx)]
    elif block == "allotment_scenarios":
        grids = [al.allotment_scenarios(d, ctx)]
    elif block == "anchor_breakdown":
        grids = al.anchor_breakdown(d, ctx)
    out = []
    for g in grids:
        grid = (tuple(g.header), *[tuple(str(c)
                                   for i, c in enumerate(r)) for r in g.rows])
        text = " ".join(" ".join(c for c in row if c.strip()) for row in grid[1:]) or al.ND
        ln = NoteLine(g.tag, g.label, text, (), False, grid=grid)
        ln.analysis_grid = g  # type: ignore[attr-defined]
        out.append(ln)
    return out


def special_lines(block: str, fl: _Filler, analysis, ctx: NoteContext, case_name: str):
    if block == "memo":
        return memo(fl, analysis, ctx, case_name)
    if block == "proposal_wording":
        return proposal_wording(fl, analysis, ctx, case_name)
    if block == "peer_comparison":
        return peer_comparison(fl, analysis, ctx, case_name)
    if block == "board_of_directors":
        return board_of_directors(fl, analysis, ctx, case_name)
    if block == "business_segments":
        return business_segments(fl, analysis, ctx, case_name)
    if block == "business_highlights":
        return business_highlights(fl, analysis, ctx, case_name)
    if block in ("overall_view", "issue_split", "ownership", "peer_implied_price",
                 "allotment_scenarios", "anchor_breakdown"):
        return _analysis_lines(block, fl, analysis, ctx)
    return BLOCKS[block](fl, analysis, ctx)
