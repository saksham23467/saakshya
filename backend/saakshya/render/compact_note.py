"""Compact presentation of the IC note. The full data stays in the note JSON; detail tables
are condensed here and point to the IPO Working workbook."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import replace

ND = "Not disclosed in RHP"

_PERIOD = re.compile(r"^(.*)\s+\((Q[1-4]FY\d{4}|H[12]FY\d{4}|9MFY\d{4}|FY\d{4})\)$")


def enabled(note) -> bool:
    return bool(getattr(note, "compact", False))


# Sheet named by the note -> sheets that hold the same detail, best first. The 14-sheet v2
# workbook keeps sellers and the board on "Sellers, Board & Ops" and allotment on
# "Offer & Price Band"; the older 8-tab workbook uses the names after those.
SHEET_ALIASES = {
    "Anchor Book": ("Anchor Analysis",),
    "Selling Shareholders": ("Sellers, Board & Ops", "Extracted Data"),
    "Board": ("Sellers, Board & Ops", "Extracted Data"),
    "Valuation & Peers": ("Valuation",),
    "Financials": ("Financial Analysis",),
    "Sources": ("Exceptions & Sources",),
    "Allotment & Sizing": ("Offer & Price Band", "IPO Working (AU)"),
}


def sheet(note, name: str) -> str:
    actual = set(getattr(note, "working_sheets", ()) or ())
    if not actual or name in actual:
        return name
    for alt in SHEET_ALIASES.get(name, ()):
        if alt in actual:
            return alt
    return name


def ref(note, name: str) -> str:
    return f"Full table: IPO Working, sheet {sheet(note, name)}."


def _kv(t) -> bool:
    return tuple(t.headers) == ("Particulars", "Details", "Basis")


def _kind(t, i) -> str:
    return t.kinds[i] if i < len(t.kinds) else ""


def select(t, keep):
    idx = [i for i, r in enumerate(t.rows) if keep(r)]
    return replace(t, rows=[t.rows[i] for i in idx], kinds=[_kind(t, i) for i in idx])


def summary(note, label: str, text: str, sheet_name: str):
    from saakshya.render.note_tables import Table

    text = " ".join(text.split())
    if text and text[-1] not in ".!?":
        text += "."
    return Table(("", ""), [(label, f"{text} {ref(note, sheet_name)}")], [""], widths=(1.8, 6.0))


def _add(t, rows):
    """Append rows to a table, returning the same table."""
    kinds = [_kind(t, i) for i in range(len(t.rows))]
    t.rows = list(t.rows) + [tuple(r) for r in rows]
    t.kinds = kinds + [""] * len(rows)
    return t


def _drop_kv(note, t, drop, label: str, text: str, sheet_name: str, preserve=None):
    def keep(r):
        if preserve and preserve(r):
            return True
        return r[0] not in drop

    out = select(t, keep)
    n = len(t.rows) - len(out.rows)
    if not n:
        return [t]
    if out.rows:
        return [out, summary(note, label, text.format(n=n), sheet_name)]
    return [summary(note, label, text.format(n=n), sheet_name)]


def _category(name: str, role: str) -> str:
    low = role.lower()
    if "promoter" in name.lower():
        if "independent" in low:
            return "Promoter; independent director"
        if "executive" in low or "managing" in low or "whole" in low or "chief executive" in low:
            return "Promoter; executive director"
        return "Promoter; director"
    if "independent" in low:
        return "Independent director"
    if "nominee" in low:
        return "Nominee director"
    if "executive" in low or "managing" in low or "whole" in low or "chief executive" in low:
        return "Executive director"
    if "non" in low and "director" in low:
        return "Non-executive director"
    if "director" in low:
        return "Director"
    return ND


def _short(text: str, limit: int = 180) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text or ND
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("; "))
    if end >= 40:
        return cut[:end].rstrip(" .;") + "."
    return cut.rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"


def _period_key(p: str):
    m = re.match(r"(?:Q([1-4])|H([12])|(9M))?FY(\d{4})", p)
    if not m:
        return (0, 0)
    sub = int(m[1]) if m[1] else int(m[2]) * 2 if m[2] else 3 if m[3] else 4
    return int(m[4]), sub


def _period_label(p: str) -> str:
    m = re.match(r"(Q[1-4]|H[12]|9M)?FY(\d{4})", p)
    if not m:
        return p
    return f"{m[1]} FY{m[2][2:]}" if m[1] else f"FY{m[2][2:]}"


_FIN_HEADLINES = (
    "Revenue from operations",
    "EBITDA",
    "EBITDA margin",
    "Profit after tax",
    "Net worth",
    "Total borrowings",
    "Net cash from operating activities",
    "Cash and cash equivalents",
    "Return on net worth",
    "Return on capital employed",
    "Debt / equity",
    "Interest coverage",
)


def _financial(note, t):
    from saakshya.render.note_tables import Table

    data: dict[str, dict[str, tuple[str, str, str]]] = {}
    periods: list[str] = []
    other_rows = []
    for i, r in enumerate(t.rows):
        m = _PERIOD.match(r[0] or "")
        if not m:
            other_rows.append((r, _kind(t, i)))
            continue
        label, p = m[1], m[2]
        data.setdefault(label, {})[p] = (r[1], r[2], _kind(t, i))
        if p not in periods:
            periods.append(p)
    if not data:
        return [t]
    ordered = sorted(periods, key=_period_key, reverse=True)
    interim = [p for p in ordered if not p.startswith("FY")][:1]
    annual = [p for p in ordered if p.startswith("FY")][:3]
    cols = [p for p in ordered if p in interim or p in annual]

    rows, kinds = [], []
    for label in _FIN_HEADLINES:
        if label not in data:
            continue
        entries = data[label]
        shown = label
        bases = {entries[p][1].split(" · ")[0] for p in cols if p in entries}
        if bases == {"Computed"}:
            shown += " (computed)"
        elif bases == {"RHP / filing"} and label == "Return on net worth":
            shown += " (as reported)"
        elif len(bases) > 1:
            shown += " (reported and computed)"
        vals = [entries[p][0] if p in entries else ND for p in cols]
        vals = [v if (v or "").strip() else ND for v in vals]
        kind = "exception" if any(p in entries and entries[p][2] == "exception" for p in cols) else ""
        rows.append((shown, *vals))
        kinds.append(kind)
    out = []
    if rows:
        title = "Key financials and ratios"
        out.append(Table(("Particulars", *[_period_label(p) for p in cols]), rows, kinds,
                         title=title, widths=(2.7, *[1.35] * len(cols)),
                         numeric_cols=tuple(range(1, len(cols) + 1))))
    moved = [label for label in data if label not in _FIN_HEADLINES]
    text = f"{len(data)} financial lines across {len(periods)} periods were reviewed"
    if moved:
        text += "; other items include " + ", ".join(
            x[0].lower() + x[1:] if x.split(" ")[0][1:].islower() else x for x in moved[:4])
    out.append(summary(note, "Other financials and ratios", text, "Financials"))
    if other_rows:
        out.append(replace(t, rows=[r for r, _ in other_rows], kinds=[k for _, k in other_rows],
                           title="Other financial notes"))
    return out


def _issue(note, tables):
    out = []
    present = {(t.title or "") for t in tables}
    has_split = "How the issue is divided" in present
    relative = next((t for t in tables if t.title == "Issue size relative to the company"), None)
    ownership = next((t for t in tables if (t.title or "").startswith("Ownership before the issue")), None)

    for t in tables:
        title = t.title or ""
        if _kv(t):
            vals = {r[0]: r for r in t.rows}
            rows, kinds, dropped = [], [], 0

            drop = {
                "Price band upper (cap)", "Total issue size at upper band",
            }
            if has_split:
                drop |= {"Issue type", "Total issue size (shares)", "QIB portion", "NII portion", "Retail portion"}

            # combine related dates and terms into single rows
            groups = [
                ("Price band and lot", ["Price band lower", "Price band upper (cap)", "Face value per share",
                                        "Bid lot (minimum shares per bid)"],
                 ["floor {}", "cap {}", "face value {}", "lot {} shares"]),
                ("Issue timetable", ["Bid/offer opening date", "Bid/offer closing date", "Anchor bidding date",
                                     "Allotment date", "Listing date"],
                 ["opens {}", "closes {}", "anchor bidding {}", "allotment {}", "listing {}"]),
            ]
            grouped = {p for _, parts, _ in groups for p in parts}
            done = set()
            na_objects = ["Net proceeds to be used", "Amount for debt repayment", "Amount for capital expenditure",
                          "Amount for working capital", "Amount for general corporate purposes"]
            na = [p for p in na_objects if p in vals and str(vals[p][1]).lower().startswith("not applicable")]
            for i, r in enumerate(t.rows):
                lab = r[0]
                if lab in grouped:
                    g = next(g for g in groups if lab in g[1])
                    if g[0] not in done:
                        done.add(g[0])
                        parts = [fmt.format(vals[p][1]) for p, fmt in zip(g[1], g[2]) if p in vals]
                        ks = [_kind(t, j) for j, x in enumerate(t.rows) if x[0] in g[1]]
                        basis = "RHP / filing · check" if "exception" in ks else "RHP / filing"
                        rows.append((g[0], "; ".join(parts), basis))
                        kinds.append("exception" if "exception" in ks else "")
                    continue
                if lab in na:
                    if lab == na[0] and len(na) > 1:
                        rows.append(("Use of proceeds", r[1], r[2]))
                        kinds.append(_kind(t, i))
                    elif len(na) == 1:
                        rows.append(r); kinds.append(_kind(t, i))
                    continue
                if lab in drop or lab in ("Pre-issue paid-up share capital", "Post-issue paid-up share capital") and ownership:
                    # pre-issue count is the ownership total; post-issue count is in the issue-size summary
                    if lab == "Pre-issue paid-up share capital" or lab == "Post-issue paid-up share capital":
                        ownership_total = ownership.rows[-1][1] if ownership and ownership.rows else None
                        if lab == "Post-issue paid-up share capital" and not relative:
                            rows.append(r); kinds.append(_kind(t, i))
                            continue
                        if lab == "Pre-issue paid-up share capital" and r[1] != ownership_total:
                            rows.append(r); kinds.append(_kind(t, i))
                            continue
                    dropped += 1
                    continue
                if lab in ("Offer for sale size", "Estimated issue expenses") and str(r[1]).startswith("Not disclosed"):
                    dropped += 1
                    continue
                if lab == "Fresh issue size" and str(r[1]).lower().startswith("not applicable"):
                    dropped += 1
                    continue
                rows.append(r)
                kinds.append(_kind(t, i))
            nt = replace(t, rows=rows, kinds=kinds)
            if nt.rows:
                out.append(nt)
            out.append(summary(note, "Other issue details",
                               "The allocation breakdown is below; other pricing and issue records are in the workbook",
                               "Extracted Data"))
        elif title.startswith("Selling Shareholders (Offer for Sale)"):
            body = list(t.rows)
            total = None
            total_kind = ""
            if body and (str(body[-1][0]).startswith("Total") or not str(body[-1][0]).strip() and len(body) > 1):
                total = tuple(body.pop())
                total_kind = _kind(t, len(t.rows) - 1)
            if len(body) <= 3:
                out.append(t)
                continue

            def shares(i):
                m = re.sub(r"[^\d.]", "", str(body[i][2] or ""))
                try:
                    return float(m)
                except ValueError:
                    return -1.0

            top = sorted(range(len(body)), key=lambda i: (-shares(i), i))[:3]
            rows = [tuple(body[i]) for i in top]
            kinds = [_kind(t, i) for i in top]
            if total is not None:
                total = tuple(c if str(c).strip() else ("All selling shareholders" if j == 1 else ND)
                              for j, c in enumerate(total))
                rows.append(total)
                kinds.append(total_kind)
            else:
                total_text = ND
                if all(shares(i) >= 0 for i in range(len(body))):
                    total_text = f"{int(sum(shares(i) for i in range(len(body)))):,}"
                rows.append((f"Total ({len(body)} selling shareholders)", "All selling shareholders", total_text))
                kinds.append("issuer")
            out.append(replace(t, rows=rows, kinds=kinds,
                               title=f"Selling Shareholders (Offer for Sale) — top 3 of {len(body)} by shares offered"))
            out.append(summary(note, "Other selling shareholders",
                               f"{len(body) - 3} other selling shareholders are included in the total",
                               "Selling Shareholders"))
        else:
            out.append(t)
    return out


# AU Bank's note goes from the company overview to limits, exposure, proposal and policy,
# then to the financial and valuation detail. Only the rendered order changes.
AU_ORDER = (
    "Memorandum",
    "Executive Summary",
    "Company & Industry Profile",
    "Strengths",
    "Limits",
    "Current Exposure Summary",
    "Proposal",
    "Compliance Status",
    "Deviation",
    "Regulatory Limits",
    "Risks",
    "Issue Details",
    "Financial Analysis",
    "Valuation",
    "Anchor Assessment",
    "Recommendation",
    "Sign-off",
)


def ordered_sections(note):
    if not enabled(note):
        return note.sections
    rank = {name: i for i, name in enumerate(AU_ORDER)}
    if any(sec.name not in rank for sec in note.sections):
        return note.sections
    return sorted(note.sections, key=lambda sec: rank[sec.name])


def _compact_tables(note, sec, tables=None):
    from saakshya.render import note_tables as NT

    if tables is None:
        tables = NT.section_tables(note, sec)
    if not enabled(note):
        return tables
    name = sec.name
    if name == "Strengths" and not tables:
        from saakshya.render.note_tables import Table

        return [Table(("Competitive strengths", "Details"), [
            ("Strengths", "The main strengths are listed with the red flags in the Executive Summary; "
                          "the company's products and business highlights are in Company & Industry Profile."),
        ], [""], widths=(1.8, 6.0))]
    if name == "Issue Details":
        return _issue(note, tables)

    out = []
    titles = [t.title or "" for t in tables]
    for t in tables:
        title = t.title or ""
        if name == "Executive Summary":
            if title == "Key figures":
                out.append(t)
            elif title == "Points for the Investment Committee":
                # The verdict already covers valuation and offer structure; retain policy and limits.
                nt = select(t, lambda r: r[0] not in ("Valuation vs peers", "Offer structure"))
                if nt.rows:
                    out.append(nt)
            elif _kv(t):
                drop = {
                    "Legal name of issuer", "Issue type", "Price band upper (cap)",
                    "Market cap at upper band (computed)", "P/E at upper band (diluted EPS)",
                    "Total issue size at upper band", "Industry / sector", "Date of incorporation",
                    "Promoters", "Registered office address", "Present issue", "EPS and P/E",
                    "Book running lead managers", "Registrar to the offer", "Allocation",
                }
                out.extend(_drop_kv(note, t, drop, "Other issuer and issue details",
                                    "Issuer identifiers, intermediaries and repeated issue terms are omitted here; "
                                    "the main figures are above", "Extracted Data"))
            else:
                out.append(t)

        elif name == "Company & Industry Profile":
            if title == "Business, Products & Industry Summary":
                continue
            if _kv(t):
                vals = {r[0]: (i, r) for i, r in enumerate(t.rows)}
                rows, kinds = [], []

                def put(label, text, kind="", basis="RHP / filing"):
                    rows.append((label, text or ND, basis))
                    kinds.append(kind)

                biz = vals.get("Business description")
                ind = vals.get("Industry / sector")
                inc = vals.get("Date of incorporation")
                emp = vals.get("Number of employees")
                pro = vals.get("Promoters")
                if pro:
                    put("Promoters", pro[1][1], _kind(t, pro[0]), pro[1][2])
                if biz:
                    put("Business", _short(biz[1][1], 300), _kind(t, biz[0]), biz[1][2])
                facts = []
                fk = ""
                for lab, fmt in (("Industry / sector", "Industry: {}"), ("Date of incorporation", "incorporated {}"),
                                 ("Number of employees", "employees: {}")):
                    if lab in vals:
                        i, r = vals[lab]
                        facts.append(fmt.format(r[1]))
                        if _kind(t, i) == "exception":
                            fk = "exception"
                if facts:
                    put("Industry and background", "; ".join(facts), fk,
                        "RHP / filing · check" if fk else "RHP / filing")
                known = {"Legal name of issuer", "Corporate Identity Number", "Date of incorporation",
                         "Registered office address", "Promoters", "Industry / sector", "Business description",
                         "Number of employees", "Promoter and promoter group holding, pre-issue",
                         "Promoter and promoter group holding, post-issue"}
                for i, r in enumerate(t.rows):
                    if r[0] not in known:
                        rows.append(r); kinds.append(_kind(t, i))
                if rows:
                    out.append(replace(t, rows=rows, kinds=kinds, title="Promoters and business"))
                out.append(summary(note, "Other company details",
                                   "Registration details, registered office and promoter holdings are recorded with the extracted data",
                                   "Extracted Data"))
            elif title.startswith("Board of Directors"):
                rows = []
                body = list(t.rows)
                # promoters first, as in the Bank's promoter background
                order = sorted(range(len(body)), key=lambda i: 0 if "(Promoter)" in str(body[i][1]) else 1)
                counts = Counter()
                for i in order:
                    r = body[i]
                    nm = re.sub(r"\s*\(Promoter\)\s*", "", str(r[1])).strip() or ND
                    role = str(r[2]).strip() or ND
                    cat = _category(str(r[1]), role)
                    counts["promoters" if cat.startswith("Promoter") else cat.lower() + "s"] += 1
                    rows.append((nm, role, cat))
                out.append(replace(t, headers=("Name", "Role", "Category"), rows=rows,
                                   kinds=[_kind(t, i) for i in order], widths=(2.5, 3.5, 2.3), numeric_cols=()))
                parts = []
                if counts.get("promoters"):
                    parts.append(f"{counts['promoters']} promoter{'s' if counts['promoters'] != 1 else ''}")
                for k, v in counts.items():
                    if k != "promoters":
                        parts.append(f"{v} {k if v != 1 else k[:-1]}")
                text = f"The board has {len(body)} directors"
                if parts:
                    text += ": " + ", ".join(parts)
                text += ". Education, experience and prior roles are in the workbook"
                out.append(summary(note, "Board biographies", text, "Board"))
            elif title.startswith("Products / business segments"):
                segs = [re.sub(r"\s*\(page \d+\)\s*", "", str(r[0])).strip() for r in t.rows]
                rows = []
                for i, r in enumerate(t.rows[:5]):
                    desc = re.split(r"(?<=[.!?])\s+", str(r[1]).strip(), maxsplit=1)[0]
                    products = [x.strip() for x in str(r[2]).split(";") if x.strip()] if len(r) > 2 else []
                    example = "; ".join(products[:2]) or ND
                    rows.append((segs[i] or ND, _short(desc, 240), example))
                out.append(replace(t, headers=("Segment", "Description", "Example products"), rows=rows,
                                   kinds=[_kind(t, i) for i in range(len(rows))],
                                   widths=(1.7, 4.0, 2.3), numeric_cols=()))
                out.append(summary(note, "Product list",
                                   f"{len(segs)} segment{'s' if len(segs) != 1 else ''}: " + "; ".join(segs),
                                   "Extracted Data"))
            elif title.startswith("Business highlights"):
                items = []
                remaining = 0
                for i, r in enumerate(t.rows):
                    if i and len("; ".join(items + [str(r[1])])) > 650:
                        remaining += 1
                        continue
                    if str(r[0]).lower() == "incorporation":
                        remaining += 1
                        continue
                    v = str(r[1]).strip().rstrip(".")
                    period = str(r[2]).strip()
                    if period and not period.startswith("Not disclosed") and period not in v:
                        v += f" ({period})"
                    items.append(v)
                text = "; ".join(items)
                if remaining:
                    text += f". {remaining} further highlight{'s are' if remaining != 1 else ' is'} in the workbook"
                out.append(summary(note, "Business highlights", text, "Extracted Data"))
            else:
                out.append(t)

        elif name == "Financial Analysis":
            if _kv(t):
                out.extend(_financial(note, t))
            else:
                out.append(t)

        elif name == "Valuation":
            if title == "Valuation summary":
                out.append(select(t, lambda r: r[0] not in (
                    "Industry P/E highest", "Industry P/E lowest", "Issuer P/E at upper band (basic EPS)")))
            elif _kv(t):
                review = [i for i in range(len(t.rows)) if _kind(t, i) == "exception"
                          and t.rows[i][0] != "Listed peer companies"]
                known = {"Industry P/E highest", "Industry P/E lowest", "Industry P/E average",
                         "Listed peer companies", "Market cap at upper band (computed)",
                         "P/E at upper band (diluted EPS)", "P/B at upper band", "EV / EBITDA",
                         "Market cap / sales", "Issuer P/E at upper band (basic EPS)",
                         "Issuer P/E at upper band (diluted EPS)", "Price to NAV at upper band",
                         "Pre-IPO placements"}
                idx = [i for i, r in enumerate(t.rows) if r[0] not in known or i in review]
                if idx:
                    out.append(replace(t, rows=[t.rows[i] for i in idx], kinds=[_kind(t, i) for i in idx]))
            elif title.startswith("Peer comparison"):
                rows = list(t.rows)
                # Keep issuer, up to three peers and the average when the list is long.
                issuer = [i for i, r in enumerate(rows) if "(issuer)" in str(r[0]).lower()]
                avg = [i for i, r in enumerate(rows) if str(r[0]).lower().startswith("peer ")]
                peers = [i for i in range(len(rows)) if i not in issuer and i not in avg]
                keep = set(issuer + peers[:5] + avg)
                cols = [i for i, h in enumerate(t.headers)
                        if i == 0 or any(k in str(h).lower() for k in ("eps", "p/e", "ronw", "nav"))]
                nr = []
                nk = []
                for i in sorted(keep):
                    nr.append(tuple((str(rows[i][c]).strip() or ND) for c in cols))
                    nk.append(_kind(t, i))
                out.append(replace(t, headers=tuple(t.headers[c] for c in cols), rows=nr, kinds=nk,
                                   widths=(4.0, *[1.5] * (len(cols) - 1)),
                                   numeric_cols=tuple(range(1, len(cols)))))
                if len(peers) > 5:
                    text = f"{len(peers)} listed peers are disclosed; the table shows the first 5"
                else:
                    text = f"{len(peers)} listed peer{'s are' if len(peers) != 1 else ' is'} disclosed"
                text += "; the workbook also gives face value and the individual reported figures"
                out.append(summary(note, "Other valuation and peer details", text, "Valuation & Peers"))
            else:
                out.append(t)

        elif name == "Anchor Assessment":
            if _kv(t):
                keep = {"Largest anchor investors", "Anchor investors", "Lock-in & post-listing overhang"}
                known = {
                    "Anchor book quality", "Anchor portion (shares)", "Anchor allocation price",
                    "Anchor amount raised", "Number of anchor investors", "Mutual fund share of anchor",
                    "Domestic mutual funds in the anchor book", "Mutual fund schemes in the anchor book",
                    "Anchor portion as % of issue", "Anchor book value (shares x price)",
                    "Top-5 anchor investors' share", "Anchor book", "Domestic mutual funds",
                    "Anchor 50% lock-in end date", "Anchor remaining lock-in end date",
                }
                has_lock = any(r[0] == "Lock-in & post-listing overhang" for r in t.rows)
                if not has_lock:
                    keep |= {"Anchor 50% lock-in end date", "Anchor remaining lock-in end date"}
                vals = {r[0]: r for r in t.rows}
                nt = select(t, lambda r: r[0] in keep or r[0] not in known)
                if nt.rows:
                    out.append(nt)
                main = vals.get("Anchor book")
                if main:
                    text = "Anchor allocation: " + str(main[1]).rstrip(".")
                else:
                    text = "Detailed anchor allocation, prices and lock-in dates"
                mf = vals.get("Domestic mutual funds")
                if mf and not str(mf[1]).startswith("Not disclosed"):
                    text += "; " + str(mf[1]).rstrip(".")
                out.append(summary(note, "Anchor allocation details", text, "Anchor Book"))
            else:
                out.append(t)

        elif name == "Current Exposure Summary":
            rows = []
            changed = False
            for r in t.rows:
                v = str(r[1])
                new = v
                m = re.match(r"^(₹[^()]+?)\s*\((Issuer.*)\)\s*$", v)
                if m:
                    n = len([x for x in m[2].split(";") if x.strip()])
                    new = f"{m[1]} ({n} issuer{'s' if n != 1 else ''})"
                    changed = True
                rows.append((r[0], new, *r[2:]))
            out.append(replace(t, rows=rows, kinds=list(t.kinds)))
            if changed:
                out.append(summary(note, "Exposure by issuer", "The issuer-wise breakdown of existing exposure is in the workbook",
                                   "Limits & Policy Tests"))

        elif name == "Proposal":
            if _kv(t):
                drop = {
                    "Allotment date", "Listing date", "QIB portion (incl. anchor) at upper band",
                    "Anchor book value (shares x price)", "Offer size at upper band, net of employee discount",
                    "Full book at upper band", "Expected allotment (amount)",
                    "Expected allotment (shares, whole lots)", "Indicated listing price (grey market, unofficial)",
                    "Expected oversubscription under QIB", "Expected allotment",
                }
                out.extend(_drop_kv(note, t, drop, "Other proposal calculations",
                                    "Offer components, allotment dates and further bid calculations are in the workbook",
                                    "Allotment & Sizing"))
            else:
                out.append(t)

        elif name in ("Compliance Status", "Regulatory Limits"):
            if t.headers and t.headers[0] == "Rule":
                na = [i for i, r in enumerate(t.rows) if str(r[-1]).strip() == "N/A"]
                if len(na) >= 2:
                    nt = select(t, lambda r: str(r[-1]).strip() != "N/A")
                    ids = ", ".join(str(t.rows[i][0]) for i in na)
                    row = [""] * len(t.headers)
                    row[1] = f"{len(na)} rules not applicable to this issue ({ids})"
                    for j in range(len(row)):
                        if not row[j]:
                            row[j] = "–" if j == 0 else "Not applicable"
                    row[-1] = "N/A"
                    _add(nt, [row])
                    out.append(nt)
                else:
                    out.append(t)
            elif _kv(t):
                drop = {
                    "Credit rating & agency", "Rating outlook & date", "Market cap & free float",
                    "Policy compliance summary", "Exposure & limit headroom", "Additional compliance note",
                    "Proposed bid (as analysed)", "Expected QIB oversubscription (as analysed)",
                    "Credit rating", "Rating agency", "Rating outlook", "Rating rationale date",
                    "Market cap at upper band (computed)", "Free float after issue (%)",
                    "Expected allotment (amount)", "Expected allotment (shares, whole lots)",
                    "Stop-loss per share",
                }
                out.extend(_drop_kv(note, t, drop, "Other compliance details",
                                    "Ratings, market capitalisation and allotment checks are shown in the policy table above "
                                    "or in earlier sections", "Limits & Policy Tests"))
            else:
                out.append(t)

        elif name == "Risks":
            if title == "Key Risks & Investment Impact":
                rows = []
                for r in t.rows:
                    rows.append((r[0], _short(r[1], 240), _short(r[2], 140)) if len(r) == 3 else r)
                out.append(replace(t, rows=rows, kinds=list(t.kinds)))
            elif _kv(t):
                drop = {"Contingent liabilities", "Key RHP risk disclosure", "Top risk factors"}
                latest: dict[str, str] = {}
                for r in t.rows:
                    m = _PERIOD.match(r[0] or "")
                    if m:
                        lab, p = m[1], m[2]
                        if lab not in latest or _period_key(p) > _period_key(latest[lab]):
                            latest[lab] = p
                for r in t.rows:
                    m = _PERIOD.match(r[0] or "")
                    if m and latest[m[1]] != m[2]:
                        drop.add(r[0])
                out.extend(_drop_kv(note, t, drop, "Earlier periods and risk details",
                                    "Repeated risk descriptions, earlier-period customer concentration and contingent liabilities "
                                    "are in the workbook", "Extracted Data"))
            else:
                out.append(t)
        else:
            out.append(t)

    if name == "Company & Industry Profile":
        board = [t for t in out if (t.title or "").startswith("Board of Directors")
                 or (t.rows and t.rows[0][0] == "Board biographies")]
        if board:
            first = next((i for i, t in enumerate(out) if t.rows and t.rows[0][0] != "Other company details"), 0)
            rest = [t for t in out if t not in board]
            out = rest[:first] + board + rest[first:]
    if name == "Executive Summary":
        filled = []
        for t in out:
            if t.title == "Strengths vs red flags":
                rows = [
                    tuple(c if (c or "").strip() else
                          ("No further strength identified" if j == 0 else "No further red flag identified")
                          for j, c in enumerate(r))
                    for r in t.rows
                ]
                t = replace(t, rows=rows)
            filled.append(t)
        out = filled
    if name == "Anchor Assessment":
        fixed = []
        for t in out:
            rows = [tuple((c if str(c or "").strip() else "–") for c in r) for r in t.rows]
            fixed.append(replace(t, rows=rows))
        out = fixed
    if name == "Limits":
        out = [
            replace(t, widths=(1.0, 2.6, 1.3, 1.0, 2.8))
            if t.headers and t.headers[0] == "Rule" and len(t.headers) == 5
            and all(str(r[2]).strip() in ("–", "") and str(r[3]).strip() in ("–", "") for r in t.rows)
            else t
            for t in out
        ]
    return [t for t in out if t.rows]


def compact_tables(note, sec, tables=None):
    from saakshya.render import note_tables as NT

    if tables is None:
        tables = NT.section_tables(note, sec)
    out = _compact_tables(note, sec, tables)
    if not enabled(note):
        return out

    # Do not hide a value whose source is tentative, estimated or unverified web data,
    # unless the same qualified value is still shown in this section.
    qualifiers = ("(tentative", "(est.,", "(web, unverified)", "unverified)")
    retained, kinds, seen = [], [], set()
    shown = " | ".join(str(c) for t in out for r in t.rows for c in r)
    for t in tables:
        if not _kv(t):
            continue
        for i, r in enumerate(t.rows):
            value = str(r[1] or "")
            if any(q in value.lower() for q in qualifiers) and value not in shown and value not in seen:
                seen.add(value)
                retained.append(tuple(c if str(c or "").strip() else ND for c in r))
                kinds.append(_kind(t, i))
    if retained:
        out.append(NT.Table(("Particulars", "Details", "Basis"), retained, kinds,
                            title="Provisional values retained for review", widths=(2.0, 4.0, 1.2)))
    return out
