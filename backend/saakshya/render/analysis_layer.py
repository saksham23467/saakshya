"""Analysis layer of the IC note: verdict, key figures, issue split, ownership, peer-implied
price, allotment scenarios and the anchor breakdown by investor type.

Everything is computed in code from the analysis' fact and metric rows (plus RHP-only tables
parsed by ``saakshya.extract.profile_tables`` and the anchor allocation letter). No model is
called. Every derived number keeps the formula and inputs it came from, and a missing input
gives ``Not disclosed in RHP`` rather than a blank. Nothing here uses data from outside the RHP
and the bank-allowed sources already stored for the case.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

ND = "Not disclosed in RHP"
MASKED = "Masked \u2013 DCM-only"
_USABLE = ("OK", "REVIEW")


@dataclass
class Cell:
    text: str
    value: Decimal | None = None
    formula: str = ""
    inputs: tuple[str, ...] = ()
    review: bool = False


def _dec(v) -> Decimal | None:
    if v is None:
        return None
    try:
        d = Decimal(str(v).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def q(d: Decimal, places: str = "0.01") -> Decimal:
    return d.quantize(Decimal(places), ROUND_HALF_UP)


def fmt_cr(d: Decimal | None, places: str = "0.01") -> str:
    if d is None:
        return ND
    v = q(d, places)
    s = f"{abs(v):,.2f}" if places == "0.01" else f"{abs(v):,.3f}"
    return ("\u2212" if v < 0 else "") + "\u20b9" + s + " Cr"


def fmt_rs(d: Decimal | None, places: str = "0.01") -> str:
    if d is None:
        return ND
    v = q(d, places)
    return ("\u2212" if v < 0 else "") + "\u20b9" + f"{abs(v):,.2f}"


def fmt_pct(d: Decimal | None, signed: bool = False) -> str:
    if d is None:
        return ND
    v = q(d)
    sign = "\u2212" if v < 0 else ("+" if signed and v > 0 else "")
    return f"{sign}{abs(v):,.2f}%"


def fmt_x(d: Decimal | None) -> str:
    if d is None:
        return ND
    v = q(d)
    return ("\u2212" if v < 0 else "") + f"{abs(v):,.2f}x"


def fmt_shares(d: Decimal | int | None) -> str:
    if d is None:
        return ND
    return f"{int(Decimal(d).quantize(Decimal(1), ROUND_HALF_UP)):,}"


def plabel(p: str | None) -> str:
    """FY2026 -> FY26; Q1FY2027 -> Q1 FY27."""
    m = re.fullmatch(r"(?:Q([1-4]))?FY(\d{4})", p or "")
    if not m:
        return p or ""
    fy = f"FY{m.group(2)[2:]}"
    return f"Q{m.group(1)} {fy}" if m.group(1) else fy


def _pkey(p: str | None) -> tuple:
    m = re.fullmatch(r"(?:Q([1-4]))?FY(\d{4})", p or "")
    if not m:
        return (0, 0)
    return (int(m.group(2)), int(m.group(1) or 4))


class Data:
    """Read-only view of one analysis' facts and metrics."""

    def __init__(self, analysis, ctx=None):
        self.a = analysis
        self.ctx = ctx
        self.facts = {(f.field_id, f.period): f for f in analysis.facts}
        self.metrics = {(m.metric_id, m.period): m for m in analysis.metrics}

    # facts -------------------------------------------------------------------------------
    def fact(self, fid: str, period: str | None = None):
        f = self.facts.get((fid, period))
        if f is None or f.status not in _USABLE or f.value is None:
            return None
        return f

    def fnum(self, fid: str, period: str | None = None) -> tuple[Decimal | None, bool]:
        f = self.fact(fid, period)
        if f is None:
            return None, False
        return _dec(f.value), f.status == "REVIEW"

    def ftext(self, fid: str) -> str | None:
        f = self.fact(fid)
        return None if f is None else str(f.value)

    def periods(self, fid: str) -> list[str]:
        ps = [p for (f, p) in self.facts if f == fid and p and self.fact(fid, p) is not None]
        return sorted(ps, key=_pkey)

    def fys(self, fid: str = "financial.pat") -> list[str]:
        return [p for p in self.periods(fid) if not p.startswith("Q")]

    def stubs(self) -> list[str]:
        ps = {p for (f, p) in self.facts if f.startswith("financial.") and p and p.startswith("Q")}
        fys = self.fys()
        last_fy = _pkey(fys[-1]) if fys else (0, 0)
        return sorted((p for p in ps if _pkey(p) > last_fy), key=_pkey)

    # metrics -----------------------------------------------------------------------------
    def metric(self, mid: str, period: str | None = None):
        m = self.metrics.get((mid, period))
        return m

    def mnum(self, mid: str, period: str | None = None) -> tuple[Decimal | None, bool, bool]:
        """(value, review, masked)"""
        m = self.metric(mid, period)
        if m is None:
            return None, False, False
        if m.status == "MASKED":
            return None, False, True
        if m.status not in _USABLE or m.result is None:
            return None, False, False
        return Decimal(m.result), m.status == "REVIEW", False

    def basis_differs(self, fid: str, p1: str, p2: str) -> bool:
        a, b = self.facts.get((fid, p1)), self.facts.get((fid, p2))
        if a is None or b is None:
            return False
        return bool(a.basis and b.basis and a.basis != b.basis)


@dataclass
class Grid:
    label: str
    header: tuple[str, ...]
    rows: list[tuple[str, ...]]
    kinds: list[str] = field(default_factory=list)
    widths: tuple[float, ...] = ()
    numeric_cols: tuple[int, ...] = ()
    tag: str = "CALCULATED"
    trace: list[dict] = field(default_factory=list)


def _basis_col(basis: str, review: bool) -> str:
    return f"{basis} \u00b7 check" if review else basis


def _growth(d: Data, fid: str, p_now: str, p_prev: str) -> tuple[Decimal | None, bool]:
    a, ra = d.fnum(fid, p_now)
    b, rb = d.fnum(fid, p_prev)
    if a is None or b is None or b == 0 or d.basis_differs(fid, p_now, p_prev):
        return None, False
    return (a - b) / abs(b) * 100, ra or rb


def _peer_pes(d: Data) -> list[tuple[str, Decimal]]:
    txt = d.ftext("valuation.peer_pe_table_text") or ""
    out = []
    for part in txt.split(";"):
        cols = [c.strip() for c in part.split("|")]
        if len(cols) < 2:
            continue
        name = cols[0]
        if name.lower().startswith("our company"):
            continue
        pe = None
        for c in cols[1:]:
            if c.startswith("P/E="):
                pe = _dec(c[4:])
        if pe is not None and pe > 0:
            out.append((name, pe))
    return out


def _median(vals: list[Decimal]) -> Decimal | None:
    if not vals:
        return None
    s = sorted(vals)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def _debt_equity(d: Data) -> tuple[Decimal | None, str, bool]:
    """Latest debt/equity: the RHP-reported ratio when extracted, else borrowings / net worth."""
    periods = sorted({p for (f, p) in d.facts if f == "financial.debt_equity" and p}, key=_pkey)
    for p in reversed(periods):
        v, rv = d.fnum("financial.debt_equity", p)
        if v is not None:
            f = d.fact("financial.debt_equity", p)
            quote = (getattr(f, "quote", "") or "")
            when = "as at 30 Jun 2026" if re.search(r"June\s+30,\s*2026", quote) else plabel(p)
            return v, f"as reported{', 30 Jun 2026' if 'Jun' in when else ''}", rv
    mps = sorted({p for (m, p) in d.metrics if m == "debt_equity" and p}, key=_pkey)
    for p in reversed(mps):
        v, rv, _ = d.mnum("debt_equity", p)
        if v is not None:
            return v, f"computed: borrowings / net worth, {plabel(p)}", rv
    return None, "", False


def _order_book(ctx) -> tuple[Decimal | None, int | None]:
    ob = getattr(ctx, "order_book", None)
    if not ob:
        return None, None
    val, scale, page = _dec(ob[0]), ob[1], ob[2]
    if val is None:
        return None, None
    factor = {"million": Decimal("0.1"), "crore": Decimal(1), "lakh": Decimal("0.01"),
              "lakhs": Decimal("0.01"), "billion": Decimal(100)}.get(scale)
    return (val * factor if factor else None), page


def _promoter_holding(d: Data, ctx) -> tuple[Decimal | None, str, bool]:
    ph = getattr(ctx, "promoters_holding", None)
    if ph is not None and ph.pct:
        return _dec(ph.pct), "promoters", False
    v, rv = d.fnum("issuer.promoter_group_holding_pre_issue")
    if v is not None:
        return v, "promoters and promoter group", rv
    return None, "", False


# --- anchor breakdown by investor type ------------------------------------------------------

_LIFE = re.compile(r"\blife\s+insurance\b|\blife\s+insurer", re.I)
_FOREIGN = re.compile(
    r"\bpte\b|\bplc\b|global\s+funds|\bSICAV\b|\blux\b|assurance\s+company|pension\s+investment\s+board|"
    r"\bllc\b|\bl\.?p\.?$|\binc\b|\bltd\.?\s*\(.*foreign", re.I,
)
_MF_BRANDS = re.compile(
    r"mutual\s+fund|\bSBI\b|ICICI\s+Prudential|\bHDFC\b(?!\s+Life)|\bKotak\b(?!\s+Mahindra\s+Life)|Nippon|"
    r"Aditya\s+Birla|\bAxis\b(?!\s+Max)|Mirae|Canara\s+Robeco|UTI\b|DSP\b|Tata\s+(?!AIA)|Sundaram|Franklin|"
    r"Motilal|Invesco|Edelweiss|Bandhan|Quant\b|PPFAS|Parag\s+Parikh|HSBC|Baroda|LIC\s+Mutual|Mahindra\s+Manulife|"
    r"JM\s+Financial\s+Mutual|Union\s+Mutual|ITI\s+Mutual|PGIM|WhiteOak\s+Capital\s+Mutual|Helios|360\s+ONE|Navi",
    re.I,
)


def anchor_types(d: Data, ctx) -> tuple[list[tuple[str, int, int, Decimal]], str]:
    """[(type, count, shares, pct)] and a note on how domestic MF schemes were identified."""
    rows = [r for r in (getattr(ctx, "anchor_rows", ()) or ()) if getattr(r, "shares", None)]
    if not rows:
        return [], ""
    total = sum(r.shares for r in rows)
    life = [r for r in rows if _LIFE.search(r.name)]
    rest = [r for r in rows if r not in life]
    mf_share, _ = d.fnum("anchor.anchor_mf_share")
    schemes, _ = d.fnum("anchor.anchor_mf_scheme_count")
    target = int(q(mf_share / 100 * total, "1")) if mf_share is not None else None
    want_n = int(schemes) if schemes is not None else None

    def classify(excluded: set[int]) -> list:
        return [r for r in rest if r.serial not in excluded and not _FOREIGN.search(r.name)
                and _MF_BRANDS.search(r.name)]

    mf = classify(set())
    note = "domestic MF schemes identified by the scheme name on the allocation letter"
    if target is not None and (sum(r.shares for r in mf) != target or (want_n and len(mf) != want_n)):
        # reconcile with the letter's stated domestic-MF total: drop the smallest set of
        # name-matched candidates whose shares make up the difference
        diff = sum(r.shares for r in mf) - target
        tol = max(2, int(total * 0.0001))  # the stated share is rounded to 0.01%
        drop: tuple = ()
        from itertools import combinations

        if diff < 0:
            # name matching missed some schemes: add the smallest set of unclassified,
            # non-foreign, non-life rows whose shares make up the shortfall
            pool = [r for r in rest if r not in mf and not _FOREIGN.search(r.name)]
            for k in range(1, min(3, len(pool)) + 1):
                hits = [c for c in combinations(pool, k) if abs(sum(r.shares for r in c) + diff) <= tol
                        and (not want_n or len(mf) + k == want_n)]
                if len(hits) == 1:
                    add = set(r.serial for r in hits[0])
                    mf = [r for r in rest if r in mf or r.serial in add]
                    note = ("domestic MF schemes identified by name and reconciled to the allocation letter's "
                            "stated domestic-MF total")
                    diff = None
                    break
                if len(hits) > 1:
                    break
        if diff is not None and diff > 0:
            for k in range(1, min(3, len(mf)) + 1):
                hits = [c for c in combinations(mf, k) if abs(sum(r.shares for r in c) - diff) <= tol
                        and (not want_n or len(mf) - k == want_n)]
                if len(hits) == 1:
                    drop = hits[0]
                    break
                if len(hits) > 1:
                    break
        if drop:
            ids = {r.serial for r in drop}
            mf = [r for r in mf if r.serial not in ids]
            note = ("domestic MF schemes identified by name and reconciled to the allocation letter's "
                    "stated domestic-MF total")
        elif "reconciled" not in note:
            note = "domestic MF schemes identified by name (could not be reconciled to the stated total)"
    others = [r for r in rest if r not in mf]
    out = []
    for label, grp in (("Domestic mutual fund schemes", mf), ("Life insurers", life), ("Other investors", others)):
        sh = sum(r.shares for r in grp)
        out.append((label, len(grp), sh, Decimal(sh) / Decimal(total) * 100 if total else Decimal(0)))
    out.append((f"Total ({len(rows)} anchor investors)", len(rows), total, Decimal(100)))
    return out, note


# --- key figures ----------------------------------------------------------------------------


def key_figures(d: Data, ctx) -> Grid:
    fys = d.fys()
    fy = fys[-1] if fys else None
    stubs = d.stubs()
    stub = stubs[-1] if stubs else None
    rows: list[tuple[str, ...]] = []
    kinds: list[str] = []

    def add(label, value, basis, review=False):
        rows.append((label, value, _basis_col(basis, review)))
        kinds.append("exception" if review else "")

    size, _, _ = d.mnum("issue_size_at_upper")
    add("Issue size at the cap price", fmt_cr(size), "Computed from issue shares and cap price")
    cap, rc = d.fnum("issue.price_band_upper")
    add("Cap price a share", fmt_rs(cap), "RHP / filing", rc)
    mc, _, _ = d.mnum("market_cap_at_upper")
    add("Market capitalisation at the cap", fmt_cr(mc), "Computed: cap price x post-issue shares")
    pe, _, _ = d.mnum("pe_at_upper")
    add(f"P/E at the cap ({plabel(fy)} diluted EPS)" if fy else "P/E at the cap", fmt_x(pe),
        "Computed: cap price / diluted EPS")
    peers = _peer_pes(d)
    med = _median([p for _, p in peers])
    add("Median P/E of listed peers", fmt_x(med), f"Computed from {len(peers)} peer P/Es in the RHP peer table"
        if peers else "RHP peer table")
    avg, ra = d.fnum("valuation.industry_pe_average")
    add("Average P/E of listed peers (as reported)", fmt_x(avg), "RHP / filing", ra)
    ev, _, _ = d.mnum("ev_ebitda_at_upper")
    add("EV / EBITDA at the cap", fmt_x(ev), "Computed")
    pb, _, _ = d.mnum("pb_at_upper")
    add("Price to book at the cap", fmt_x(pb), "Computed: cap price / NAV per share")
    ph, pwhat, rp = _promoter_holding(d, ctx)
    add("Promoters' holding before the issue" if pwhat == "promoters" else "Promoter and promoter group holding before the issue",
        fmt_pct(ph), "RHP / filing", rp)
    av, _, _ = d.mnum("anchor_value")
    add("Anchor investors' allocation", fmt_cr(av), "Computed: anchor shares x anchor price")
    if fy:
        rev, rr = d.fnum("financial.revenue_from_operations", fy)
        add(f"Revenue from operations, {plabel(fy)}", fmt_cr(rev), "RHP / filing", rr)
        em, re_ = d.fnum("financial.ebitda_margin", fy)
        if em is not None:
            add(f"EBITDA margin, {plabel(fy)} (as reported)", fmt_pct(em), "RHP / filing", re_)
        else:
            em2, r2, _ = d.mnum("ebitda_margin", fy)
            add(f"EBITDA margin, {plabel(fy)} (computed)", fmt_pct(em2), "Computed")
        pat, rpat = d.fnum("financial.pat", fy)
        add(f"Profit after tax, {plabel(fy)}", fmt_cr(pat), "RHP / filing", rpat)
    if stub:
        sp, rs = d.fnum("financial.pat", stub)
        add(f"Profit after tax, {plabel(stub)} (latest period)", fmt_cr(sp), "RHP / filing", rs)
    if fy:
        cfo, rcf = d.fnum("financial.cash_from_operations", fy)
        add(f"Cash from operations, {plabel(fy)}", fmt_cr(cfo), "RHP / filing", rcf)
        nw, rn = d.fnum("financial.net_worth", fy)
        add(f"Net worth, {plabel(fy)}", fmt_cr(nw), "RHP / filing", rn)
        ronw, rro = d.fnum("financial.ronw", fy)
        if ronw is not None:
            add(f"Return on net worth, {plabel(fy)} (as reported)", fmt_pct(ronw), "RHP / filing", rro)
        else:
            rc_, rr2, _ = d.mnum("ronw_closing", fy)
            add(f"Return on net worth, {plabel(fy)} (computed: PAT / closing net worth)", fmt_pct(rc_), "Computed")
    de, de_basis, rde = _debt_equity(d)
    add(f"Debt / equity ({de_basis})" if de_basis else "Debt / equity", fmt_x(de),
        "RHP / filing" if de_basis.startswith("as reported") else "Computed", rde)
    ob, _ob_page = _order_book(ctx)
    if ob is not None:
        add("Order book, latest", fmt_cr(ob), "RHP / filing")
    return Grid("Key figures", ("Key figure", "Value", "Basis"), rows, kinds, (3.6, 1.8, 2.4), (1,))


# --- verdict --------------------------------------------------------------------------------


def verdict(d: Data, ctx) -> tuple[Grid, Grid]:
    fys = d.fys("financial.pat")
    rfys = d.fys("financial.revenue_from_operations")
    fy = fys[-1] if fys else None
    prev = fys[-2] if len(fys) >= 2 else None
    stubs = d.stubs()
    stub = stubs[-1] if stubs else None
    strengths: list[tuple[str, str]] = []
    flags: list[tuple[str, str]] = []
    notes: list[tuple[str, str]] = []

    # growth
    if fy and prev and prev in rfys:
        g, rv = _growth(d, "financial.revenue_from_operations", fy, prev)
        a, _ = d.fnum("financial.revenue_from_operations", fy)
        b, _ = d.fnum("financial.revenue_from_operations", prev)
        if g is not None:
            txt = (f"Revenue {'fell' if g < 0 else 'grew'} {fmt_pct(abs(g))} in {plabel(fy)}, from "
                   f"{fmt_cr(b)} in {plabel(prev)} to {fmt_cr(a)}." + (" (under review)" if rv else ""))
            (flags if g < 0 else strengths).append(("Growth", txt))
    if fy and prev:
        g, rv = _growth(d, "financial.pat", fy, prev)
        a, _ = d.fnum("financial.pat", fy)
        b, _ = d.fnum("financial.pat", prev)
        if g is not None and b > 0:
            txt = (f"Profit after tax {'fell' if g < 0 else 'grew'} {fmt_pct(abs(g))} in {plabel(fy)}, from "
                   f"{fmt_cr(b)} in {plabel(prev)} to {fmt_cr(a)}." + (" (under review)" if rv else ""))
            (flags if g < 0 else strengths).append(("Growth", txt))

    # profitability over the last three FYs
    last3 = fys[-3:]
    pats = [(p, *d.fnum("financial.pat", p)) for p in last3]
    if len(last3) == 3 and all(v is not None for _, v, _ in pats):
        losses = [p for p, v, _ in pats if v <= 0]
        vals = ", ".join(f"{plabel(p)} {fmt_cr(v)}" for p, v, _ in pats)
        if losses:
            flags.append(("Profitability", f"Loss in {', '.join(plabel(p) for p in losses)} of the last three financial years ({vals})."))
        else:
            strengths.append(("Profitability", f"Profitable in each of the last three financial years ({vals})."))

    # latest stub period
    if stub:
        sp, rs = d.fnum("financial.pat", stub)
        if sp is not None:
            if sp < 0:
                flags.append(("Profitability", f"Loss in {plabel(stub)}, the latest period reported: {fmt_cr(abs(sp))}."))
            else:
                notes.append(("Profitability", f"Profit in {plabel(stub)}, the latest period reported: {fmt_cr(sp)}."))

    # cash flow vs profit
    if fy:
        cfo, _ = d.fnum("financial.cash_from_operations", fy)
        pat, _ = d.fnum("financial.pat", fy)
        if cfo is not None and pat is not None:
            if cfo < 0 and pat > 0:
                flags.append(("Cash flow", f"Operations used cash in {plabel(fy)}: {fmt_cr(abs(cfo))} outflow against a profit of {fmt_cr(pat)}."))
            elif cfo < 0:
                flags.append(("Cash flow", f"Operations used cash in {plabel(fy)}: {fmt_cr(abs(cfo))} outflow."))
            elif pat > 0 and cfo >= pat / 2:
                strengths.append(("Cash flow", f"Operations generated {fmt_cr(cfo)} of cash in {plabel(fy)} against a profit of {fmt_cr(pat)}."))

    # leverage
    de, de_basis, _ = _debt_equity(d)
    if de is not None:
        if de <= Decimal("0.5"):
            strengths.append(("Debt", f"Low debt: debt / equity is {fmt_x(de)} ({de_basis})."))
        elif de >= Decimal("1.5"):
            flags.append(("Debt", f"High debt: debt / equity is {fmt_x(de)} ({de_basis})."))
        else:
            notes.append(("Debt", f"Moderate debt: debt / equity is {fmt_x(de)} ({de_basis})."))

    # issue structure
    fresh, _ = d.fnum("issue.fresh_issue_shares")
    ofs, _ = d.fnum("issue.ofs_shares")
    itype = (d.ftext("issue.issue_type") or "").lower()
    ff = d.facts.get(("issue.fresh_issue_shares", None))
    pure_ofs = (ofs is not None and ofs > 0 and (fresh is None or fresh == 0)
                and ((ff is not None and ff.status == "NOT_APPLICABLE") or "offer for sale" in itype
                     or "ofs" in itype) and "fresh" not in itype.replace("offer for sale", ""))
    if pure_ofs:
        flags.append(("Issue structure", f"Entirely an offer for sale ({fmt_shares(ofs)} shares): the proceeds go to the selling shareholders, none to the company."))
    elif fresh is not None and fresh > 0 and (ofs is None or ofs == 0):
        notes.append(("Issue structure", f"Entirely a fresh issue ({fmt_shares(fresh)} shares): the proceeds go to the company."))

    # anchor book quality
    types, _note = anchor_types(d, ctx)
    if types:
        inst = types[0][3] + types[1][3]
        txt = (f"Domestic mutual fund schemes ({fmt_pct(types[0][3])}) and life insurers ({fmt_pct(types[1][3])}) "
               f"took {fmt_pct(inst)} of the anchor book.")
        (strengths if inst >= 50 else notes).append(("Anchor book", txt))
    else:
        mf, rmf = d.fnum("anchor.anchor_mf_share")
        if mf is not None:
            (strengths if mf >= 50 else notes).append(("Anchor book", f"Domestic mutual funds took {fmt_pct(mf)} of the anchor book."))

    # valuation vs peer median
    pe, _, _ = d.mnum("pe_at_upper")
    peers = _peer_pes(d)
    med = _median([p for _, p in peers])
    if pe is not None and med:
        diff = (pe / med - 1) * 100
        txt = (f"P/E of {fmt_x(pe)} at the cap price is {fmt_pct(abs(diff))} {'below' if diff < 0 else 'above'} "
               f"the median P/E of {len(peers)} listed peers ({fmt_x(med)}).")
        if diff <= -10:
            strengths.append(("Valuation", txt))
        elif diff >= 10:
            flags.append(("Valuation", txt))
        else:
            notes.append(("Valuation", "Priced in line with peers: " + txt))
    elif pe is None:
        notes.append(("Valuation", "P/E at the cap price is not meaningful or not available (latest full-year earnings not positive)."))

    # governance and litigation from the RHP risk factors
    gov = list(getattr(ctx, "governance_flags", ()) or ())
    delays = [g for g in gov if g[0] != "outstanding litigation"]
    if delays:

        flags.append(("Governance", "The RHP reports past " + " and ".join(g[0] for g in delays)
                      + "."))
    lit = [g for g in gov if g[0] == "outstanding litigation"]
    lc, _ = d.fnum("risk.outstanding_litigation_count")
    if lc is not None and lc > 0:
        notes.append(("Litigation", f"Outstanding litigation disclosed: {fmt_shares(lc)} matters."))
    elif lit:
        notes.append(("Litigation", f"The RHP discloses outstanding legal proceedings involving the company or its directors."))

    # customer concentration
    cc_periods = d.periods("risk.top_customer_concentration")
    if cc_periods:
        cc, rcc = d.fnum("risk.top_customer_concentration", cc_periods[-1])
        if cc is not None and cc >= 50:
            notes.append(("Concentration", f"Top customers contributed {fmt_pct(cc)} of revenue in {plabel(cc_periods[-1])}."
                          + (" (under review)" if rcc else "")))

    ns, nf = len(strengths), len(flags)
    severe = sum(1 for k, t in flags if k in ("Profitability", "Cash flow") or t.startswith("Revenue fell"))
    if nf == 0 and ns > 0:
        view = "Favourable"
    elif nf >= 7 and nf >= 3 * max(ns, 1) and severe >= 3:
        view = "Unfavourable"
    elif nf > ns:
        view = "Needs caution"
    elif nf == 0:
        view = "Needs caution"
    else:
        view = "Balanced"
    summary = {
        "Favourable": "The strengths outweigh the red flags.",
        "Needs caution": "The red flags outweigh the strengths.",
        "Unfavourable": "Several serious red flags and few strengths.",
        "Balanced": "Strengths and red flags are broadly balanced.",
    }[view]
    v_rows = [
        ("Overall view", view),
        ("Why", f"{summary} {ns} strength{'s' if ns != 1 else ''} and {nf} red flag{'s' if nf != 1 else ''} from the rules below."),
        ("How this is set", "Rule-based indicator computed from the verified figures in this note (growth, profitability, cash flow, debt, issue structure, anchor book, valuation against peers, governance). It is not a recommendation; the investment decision stays with the Investment Committee."),
    ]
    head = Grid("Overall view", ("Overall view", "Details"), v_rows, ["issuer", "", ""], (1.6, 6.2))

    n = max(len(strengths), len(flags), 1)
    body = []
    for i in range(n):
        s = f"{strengths[i][0]}: {strengths[i][1]}" if i < len(strengths) else ("None identified by the rules" if i == 0 else "")
        f_ = f"{flags[i][0]}: {flags[i][1]}" if i < len(flags) else ("None identified by the rules" if i == 0 else "")
        body.append((s, f_))
    sf = Grid("Strengths vs red flags", ("Strengths", "Red flags"), body, [""] * len(body), (3.9, 3.9))
    if notes:
        sf.notes = notes  # type: ignore[attr-defined]
    return head, sf


# --- issue split ----------------------------------------------------------------------------


def _round_shares(x: Decimal) -> int:
    return int(x.quantize(Decimal(1), ROUND_HALF_UP))


def issue_split(d: Data, ctx) -> list[Grid]:
    total, rt = d.fnum("issue.total_issue_shares")
    emp, _ = d.fnum("issue.employee_reservation")
    cap, _ = d.fnum("issue.price_band_upper")
    anchor, _ = d.fnum("anchor.anchor_portion_shares")
    qib, _ = d.fnum("issue.qib_reservation_pct")
    nii, _ = d.fnum("issue.nii_reservation_pct")
    ret, _ = d.fnum("issue.retail_reservation_pct")
    post, _ = d.fnum("issue.post_issue_share_capital")
    disc, _ = d.fnum("issue.employee_discount")
    emp = emp or Decimal(0)
    rows: list[tuple[str, ...]] = []
    kinds: list[str] = []

    def amt(sh: Decimal | int | None, price: Decimal | None = None) -> str:
        p = cap if price is None else price
        if sh is None or p is None:
            return ND
        return f"{q(Decimal(sh) * p / Decimal(10_000_000)):,.2f}"

    def pct(sh: Decimal | int | None) -> str:
        if sh is None or not total:
            return ND
        return f"{q(Decimal(sh) / total * 100):,.2f}"

    if total is None:
        rows.append((ND, ND, ND, ND))
    else:
        net = total - emp
        parts: list[tuple[str, int | None]] = []
        qib_sh = _round_shares(net * qib / 100) if qib is not None else None
        nii_sh = _round_shares(net * nii / 100) if nii is not None else None
        parts.append(("Anchor investors", int(anchor) if anchor is not None else None))
        parts.append(("Other qualified institutional buyers",
                      (qib_sh - int(anchor)) if qib_sh is not None and anchor is not None else None))
        parts.append(("Non-institutional investors", nii_sh))
        known = [x for _, x in parts if x is not None]
        ret_sh = None
        if ret is not None and len(known) == 3:
            ret_sh = int(net) - sum(known)  # remainder keeps the split adding up to the issue
        elif ret is not None:
            ret_sh = _round_shares(net * ret / 100)
        parts.append(("Retail investors", ret_sh))
        if emp:
            parts.append(("Employees (reservation)", int(emp)))
        for label, sh in parts:
            price = cap  # at the cap price for every category; the total is net of the employee discount
            rows.append((label, fmt_shares(sh) if sh is not None else ND, amt(sh, price), pct(sh) if sh is not None else ND))
        rows.append(("Total", fmt_shares(total), "", "100.00"))
        tot_amt = None
        if cap is not None:
            tot_amt = total * cap / Decimal(10_000_000)
            if emp and disc:
                tot_amt -= emp * disc / Decimal(10_000_000)
        gross = total * cap / Decimal(10_000_000) if cap is not None else None
        rows[-1] = ("Total", fmt_shares(total), f"{q(gross):,.2f}" if gross is not None else ND, "100.00")
        kinds = [""] * (len(rows) - 1) + ["issuer"]
    grid = Grid("How the issue is divided", ("Category", "Shares", "At the cap price (\u20b9 Cr)", "Share of the issue (%)"),
                rows, kinds or [""] * len(rows), (3.2, 1.6, 1.8, 1.6), (1, 2, 3))

    ff, _, _ = d.mnum("free_float_pct")
    fresh, _ = d.fnum("issue.fresh_issue_shares")
    srows = [
        ("Issue as a share of the company after the issue", fmt_pct(ff) if ff is not None else ND),
        ("Shares outstanding after the issue", fmt_shares(post) if post is not None else ND),
        ("Fresh issue shares", fmt_shares(fresh) if fresh is not None else (
            "Nil (offer for sale only)" if (d.facts.get(("issue.fresh_issue_shares", None)) is not None
                                          and d.facts[("issue.fresh_issue_shares", None)].status == "NOT_APPLICABLE") else ND)),
    ]
    summ = Grid("Issue size relative to the company", ("Particulars", "Value"), srows, [""] * len(srows), (4.6, 2.6), (1,))
    return [grid, summ]


# --- ownership ------------------------------------------------------------------------------


def ownership(d: Data, ctx) -> Grid:
    owners = list(getattr(ctx, "ownership", ()) or ())
    ph = getattr(ctx, "promoters_holding", None)
    rows: list[tuple[str, ...]] = []
    if not owners:
        v, rv = d.fnum("issuer.promoter_group_holding_pre_issue")
        rows.append(("Promoters and promoter group", ND, fmt_pct(v) if v is not None else ND))
    for o in owners:
        label = o.label
        shares = o.shares
        if shares and "," not in shares and shares.isdigit():
            shares = f"{int(shares):,}"
        elif shares:
            n = _shares_int_safe(shares)
            shares = f"{n:,}" if n is not None else shares
        rows.append((label, shares or ND, f"{o.pct}%" if o.pct else ND))
        if label == "Promoters and promoter group" and ph is not None:
            n = _shares_int_safe(ph.shares)
            rows.append(("of which promoters", f"{n:,}" if n is not None else (ph.shares or ND),
                         f"{ph.pct}%" if ph.pct else ND))
    if not rows:
        rows = [(ND, ND, ND)]
    pages = sorted({o.page for o in owners} | ({ph.page} if ph is not None else set()))
    label = "Ownership before the issue" + (f" (RHP page{'s' if len(pages) > 1 else ''} {', '.join(map(str, pages))})" if pages else "")
    kinds = ["issuer" if r[0] == "Total" else "" for r in rows]
    return Grid(label, ("Owners before the issue", "Shares", "Holding (%)"), rows, kinds, (4.0, 1.8, 1.4), (1, 2), "EXTRACTED")


def _shares_int_safe(s) -> int | None:
    try:
        return int(str(s).replace(",", ""))
    except (TypeError, ValueError):
        return None


# --- peer-implied price ---------------------------------------------------------------------


def peer_implied(d: Data, ctx) -> Grid:
    cap, _ = d.fnum("issue.price_band_upper")
    fys = d.fys()
    fy = fys[-1] if fys else None
    eps, _ = d.fnum("financial.eps_diluted", fy) if fy else (None, False)
    peers = _peer_pes(d)
    vals = [p for _, p in peers]
    header = (f"If the company traded at (on {plabel(fy)} diluted EPS)" if fy else "If the company traded at",
              "P/E (x)", "Implied share price (\u20b9)", "Cap price vs implied (%)")
    rows: list[tuple[str, ...]] = []
    kinds: list[str] = []
    if not vals or eps is None or eps <= 0 or cap is None:
        rows.append((ND, ND, ND, ND))
        kinds.append("")
    else:
        avg, _ = d.fnum("valuation.industry_pe_average")
        items = [("Lowest peer P/E", min(vals)), ("Median peer P/E", _median(vals))]
        if avg is not None:
            items.append(("Average peer P/E (as reported in RHP)", avg))
        items.append(("Highest peer P/E", max(vals)))
        for label, pe in items:
            implied = pe * eps
            vs = (cap / implied - 1) * 100 if implied else None
            rows.append((label, f"{q(pe):,.2f}", f"{q(implied):,.0f}", fmt_pct(vs, signed=True) if vs is not None else ND))
            kinds.append("")
        rows.append(("Company at the cap price", f"{q(cap / eps):,.2f}", f"{q(cap):,.2f}", "\u2013"))
        kinds.append("issuer")
    label = "Peer-implied share price (arithmetic on reported earnings, not a target price)"
    return Grid(label, header, rows, kinds, (3.4, 1.0, 1.6, 1.8), (1, 2, 3))


# --- allotment scenarios --------------------------------------------------------------------


def allotment_scenarios(d: Data, ctx) -> Grid:
    app, _, masked = d.mnum("application_amount")
    app_sh, _, m2 = d.mnum("application_shares")
    lot, _ = d.fnum("issue.bid_lot")
    cap, _ = d.fnum("issue.price_band_upper")
    sl, _, m3 = d.mnum("stop_loss_per_share")
    base = _dec(getattr(d.a.run, "oversubscription", None))
    header_amt = "Application amount (\u20b9 Cr)"
    masked_any = masked or m2 or m3
    if masked_any:
        rows = [(MASKED, MASKED, MASKED, MASKED, MASKED)]
        return Grid("Allotment scenarios (estimate)", ("If subscribed", header_amt, "Shares allotted (whole lots)",
                    "Expected allotment (\u20b9 Cr)", "Loss at the stop-loss (\u20b9 Cr)"), rows, [""], (1.3, 1.6, 1.7, 1.6, 1.6))
    rows = []
    if app is None or base is None or base <= 0:
        rows.append((ND, ND, ND, ND, ND))
    else:
        for mult in (base, base * 2):
            allot = app / mult
            shares = None
            if app_sh is not None and lot:
                shares = int(app_sh / mult / lot) * int(lot)
            loss = None
            if sl is not None and cap and shares is not None:
                loss = Decimal(shares) * sl / Decimal(10_000_000)
            elif sl is not None and cap:
                loss = allot * sl / cap
            rows.append((f"{mult.normalize():f} times", f"{q(app):,.2f}", fmt_shares(shares) if shares is not None else ND,
                         f"{q(allot):,.2f}", f"{q(loss):,.2f}" if loss is not None else ND))
    sl_pct = (sl / cap * 100) if sl is not None and cap else None
    label = ("Allotment scenarios (estimate): proposed application at assumed subscription levels"
             + (f"; stop-loss {fmt_pct(sl_pct)} below the cap price" if sl_pct is not None else ""))
    return Grid(label, ("If subscribed", header_amt, "Shares allotted (whole lots)", "Expected allotment (\u20b9 Cr)",
                        "Loss at the stop-loss (\u20b9 Cr)"), rows, [""] * len(rows), (1.3, 1.6, 1.7, 1.6, 1.6), (1, 2, 3, 4))


# --- anchor tables --------------------------------------------------------------------------


def anchor_breakdown(d: Data, ctx) -> list[Grid]:
    types, note = anchor_types(d, ctx)
    out = []
    if types:
        rows = [(t, str(n), fmt_shares(sh), f"{q(p):,.2f}") for t, n, sh, p in types]
        kinds = [""] * (len(rows) - 1) + ["issuer"]
        out.append(Grid("Anchor investors by type", ("Type of investor", "Number", "Shares allocated", "% of anchor book"),
                        rows, kinds, (3.4, 1.0, 1.6, 1.4), (1, 2, 3), "EXTRACTED"))
    arows = [r for r in (getattr(ctx, "anchor_rows", ()) or ()) if getattr(r, "shares", None)]
    if arows:
        total = sum(r.shares for r in arows)
        top = sorted(arows, key=lambda r: (-r.shares, r.serial))[:10]
        rows = [(str(i), r.name, fmt_shares(r.shares), r.amount_cr or ND,
                 f"{q(Decimal(r.shares) / Decimal(total) * 100):,.2f}") for i, r in enumerate(top, 1)]
        tsh = sum(r.shares for r in top)
        tamt = sum((_dec(r.amount_cr) or Decimal(0)) for r in top)
        rows.append(("", f"Top {len(top)} total", fmt_shares(tsh), f"{tamt:,.2f}",
                     f"{q(Decimal(tsh) / Decimal(total) * 100):,.2f}"))
        kinds = [""] * (len(rows) - 1) + ["issuer"]
        cite = getattr(ctx, "anchor_cite", None)
        label = f"Ten largest anchor investors" + (f" \u2014 {cite}" if cite else "")
        out.append(Grid(label, ("#", "Anchor investor", "Shares allocated", "Amount (\u20b9 Cr)", "% of anchor book"),
                        rows, kinds, (0.4, 3.8, 1.1, 1.1, 1.0), (0, 2, 3, 4), "EXTRACTED"))
    return out
