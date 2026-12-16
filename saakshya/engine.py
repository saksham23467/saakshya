"""Deterministic offer maths, ratios and the policy rule engine.

Every figure the note shows is produced here. Thresholds come from the
YAML rulebook; this module does not invent them.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import yaml

from saakshya.money import (
    MILLION,
    CalcError,
    D,
    crore,
    money,
    pct,
    pct_display,
    q,
    show,
)

# Mentor call, AU Treasury: 4–5 hours today, target 15–30 minutes.
MENTOR_BASELINE_HOURS = (Decimal("4"), Decimal("5"))
MENTOR_TARGET_MINUTES = (15, 30)

RATING_SCALE = [
    "D",
    "C",
    "CC",
    "CCC-",
    "CCC",
    "CCC+",
    "B-",
    "B",
    "B+",
    "BB-",
    "BB",
    "BB+",
    "BBB-",
    "BBB",
    "BBB+",
    "A-",
    "A",
    "A+",
    "AA-",
    "AA",
    "AA+",
    "AAA",
]


def load_rulebook(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as handle:
        book = yaml.safe_load(handle)
    if not isinstance(book, dict) or "rules" not in book:
        raise CalcError("SCHEMA", "Rulebook has no rules list.")
    return book


def offer_bridge(shares: Decimal, price: Decimal, employee_shares: Decimal, discount: Decimal) -> dict[str, Any]:
    """Gross at the cap price, and net of the employee discount.

    Nothing here chooses which figure is 'the' offer size.
    """
    shares, price = D(shares), D(price)
    employee_shares, discount = D(employee_shares), D(discount)
    if shares <= 0 or price <= 0:
        raise CalcError("NON_COMPARABLE_PERIOD", "Share count and price must be positive.")
    if employee_shares < 0 or employee_shares > shares:
        raise CalcError("UNIT_MISMATCH", "Employee reservation is outside the offer.")
    gross = shares * price
    discount_rupees = employee_shares * discount
    net = gross - discount_rupees
    return {
        "shares": money(shares),
        "price_inr": money(price),
        "gross_inr": money(gross),
        "gross_cr": show(crore(gross)),
        "employee_shares": money(employee_shares),
        "discount_per_share_inr": money(discount),
        "discount_inr": money(discount_rupees),
        "discount_cr": show(crore(discount_rupees)),
        "net_inr": money(net),
        "net_cr": show(crore(net)),
        "formula_gross": "shares × cap price",
        "formula_net": "gross − employee shares × discount",
        "excel_gross": "=shares*price",
        "excel_net": "=gross-employee_shares*discount",
    }


def market_cap(post_shares: Decimal, price: Decimal) -> dict[str, str]:
    rupees = D(post_shares) * D(price)
    return {"inr": money(rupees), "cr": show(crore(rupees)), "formula": "post-issue shares × cap price"}


def multiple(price: Decimal, eps: Decimal, *, interim_loss: bool = False) -> dict[str, str]:
    eps = D(eps)
    if interim_loss and eps < 0:
        return {"value": "N/M", "reason": "A loss-making stub period makes an annualised P/E meaningless."}
    if eps <= 0:
        return {"value": "N/M", "reason": "NON_COMPARABLE_PERIOD: earnings are not positive."}
    return {"value": show(D(price) / eps), "reason": "price / diluted EPS, rounded only for display", "formula": "offer price / diluted EPS"}


def nav_per_share(net_worth_million: Decimal, shares: Decimal) -> dict[str, str]:
    rupees = D(net_worth_million) * MILLION
    return {"value": show(rupees / D(shares)), "formula": "net worth ÷ shares outstanding"}


def ronw(pat_million: Decimal, opening_nw_million: Decimal | None, closing_nw_million: Decimal) -> dict[str, Any]:
    """Both average and closing net worth. The prospectus method is the average."""
    pat = D(pat_million) * MILLION
    closing = D(closing_nw_million) * MILLION
    closing_pct = pct_display(pat, closing)
    out: dict[str, Any] = {
        "closing_pct": show(closing_pct),
        "prospectus_method": "average",
        "formula_average": "PAT ÷ average net worth",
        "formula_closing": "PAT ÷ closing net worth",
    }
    if opening_nw_million is None:
        out["average_pct"] = None
        out["reason"] = "Opening net worth was not extracted, so the average method is not recomputed."
        return out
    opening = D(opening_nw_million) * MILLION
    average = (opening + closing) / 2
    out["average_pct"] = show(pct_display(pat, average))
    out["average_net_worth_million"] = show(average / MILLION)
    return out


def weighted_ronw(parts: list[tuple[Decimal, Decimal]]) -> str:
    """parts are (ronw percent, weight)."""
    total_w = sum((D(w) for _, w in parts), Decimal(0))
    if total_w == 0:
        raise CalcError("DIV_BY_ZERO", "RoNW weights sum to zero.")
    total = sum((D(v) * D(w) for v, w in parts), Decimal(0))
    return show(total / total_w)


def growth(current: Decimal, previous: Decimal) -> dict[str, str]:
    previous = D(previous)
    if previous == 0:
        raise CalcError("DIV_BY_ZERO", "Prior-period base is zero.")
    if previous < 0:
        raise CalcError("NEGATIVE_DENOMINATOR", "Prior-period base is negative.")
    rate = pct(D(current) - previous, previous)
    return {"pct": show(rate), "formula": "(current − previous) / previous"}


def pat_margin(pat: Decimal, total_income: Decimal) -> dict[str, str]:
    income = D(total_income)
    if income <= 0:
        return {"value": "N/M", "reason": "Total income is not positive."}
    return {"value": show(pct_display(D(pat), income)), "formula": "PAT / total income"}


def what_if(
    *,
    bid_cr: Decimal,
    market_cap_cr: Decimal,
    industry_used_cr: Decimal,
    industry_limit_cr: Decimal,
    holding_limit_pct: Decimal,
    issuer_used_cr: Decimal,
    issuer_limit_cr: Decimal,
    annual_used_cr: Decimal,
    annual_limit_cr: Decimal,
    cme_used_cr: Decimal,
    cme_limit_cr: Decimal,
    price_inr: Decimal,
    stop_loss_pct: Decimal,
) -> dict[str, Any]:
    """Live bid calculator. Fail closed: a missing market cap does not pass."""
    bid = D(bid_cr)
    mcap = D(market_cap_cr)
    if bid < 0:
        raise CalcError("UNIT_MISMATCH", "Bid cannot be negative.")
    holding = pct_display(bid, mcap)
    industry = D(industry_used_cr) + bid
    issuer = D(issuer_used_cr) + bid
    annual = D(annual_used_cr) + bid
    # The bid is added to the book already in hand. It is not counted twice.
    cme = D(cme_used_cr) + bid
    trigger = D(price_inr) * (Decimal(1) - D(stop_loss_pct) / Decimal(100))
    industry_limit = D(industry_limit_cr)
    holding_limit = D(holding_limit_pct)
    return {
        "bid_cr": show(bid),
        "market_cap_cr": show(mcap),
        "holding_pct": show(holding),
        "holding_status": "pass" if holding < holding_limit else "fail",
        "holding_limit_pct": money(holding_limit),
        "industry_cr": show(industry),
        "industry_limit_cr": show(industry_limit),
        "industry_headroom_cr": show(industry_limit - industry),
        "industry_status": "pass" if industry <= industry_limit else "fail",
        "issuer_cr": show(issuer),
        "issuer_limit_cr": show(D(issuer_limit_cr)),
        "issuer_status": "pass" if issuer <= D(issuer_limit_cr) else "fail",
        "annual_cr": show(annual),
        "annual_limit_cr": show(D(annual_limit_cr)),
        "annual_status": "pass" if annual <= D(annual_limit_cr) else "fail",
        "cme_cr": show(cme),
        "cme_limit_cr": show(D(cme_limit_cr)),
        "cme_status": "pass" if cme <= D(cme_limit_cr) else "fail",
        "stop_loss_trigger_inr": show(trigger),
        "stop_loss_status": "conditional",
        "formula_holding": "bid ÷ post-issue market cap",
    }


def _status(rule: dict[str, Any], status: str, detail: str, **extra: Any) -> dict[str, Any]:
    if status not in {"pass", "fail", "conditional", "manual"}:
        status = "manual"
        detail = f"Unknown status coerced to manual. {detail}"
    return {
        "id": rule["id"],
        "name": rule["name"],
        "clause": rule.get("clause"),
        "source": rule.get("source"),
        "status": status,
        "detail": detail,
        "fail_closed": True,
        **extra,
    }


def _missing(rule: dict[str, Any], why: str) -> dict[str, Any]:
    # A missing input is never a pass.
    mode = rule.get("on_missing", "manual")
    if mode not in {"manual", "fail"}:
        mode = "manual"
    return _status(rule, mode, why)


def _rating_rank(label: str) -> int | None:
    key = label.strip().upper().replace("−", "-").replace("–", "-")
    try:
        return RATING_SCALE.index(key)
    except ValueError:
        return None


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _stale(ctx: dict[str, Any], retrieved_key: str, max_hours: int) -> str | None:
    as_of = _parse_time(ctx.get("as_of"))
    retrieved = _parse_time(ctx.get(retrieved_key))
    if as_of is None or retrieved is None:
        return "Retrieval time is missing, so freshness cannot be confirmed."
    if retrieved > as_of:
        return "Captured after the note's as-of time. Rejected."
    age = (as_of - retrieved).total_seconds() / 3600
    if age > max_hours:
        return f"Older than {max_hours} hours ({age:.0f}h). Not used as a pass."
    return None


def _applies(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    segments = rule.get("applies_to") or ["mainboard", "sme"]
    return ctx.get("segment", "mainboard") in segments


def evaluate_rule(rule: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    if not _applies(rule, ctx):
        scoped = rule.get("segment_note", "This clause is scoped away from this segment.")
        return _status(rule, "manual" if rule.get("na_as") == "manual" else "pass", f"N/A — {scoped}", na=True)
    kind = rule.get("type")
    handler = _HANDLERS.get(kind or "")
    if handler is None:
        return _missing(rule, f"Rule type {kind!r} is not implemented and is not treated as a pass.")
    try:
        return handler(rule, ctx)
    except CalcError as exc:
        return _missing(rule, f"{exc.code}: {exc}")
    except KeyError as exc:
        return _missing(rule, f"Missing input {exc}.")


def evaluate_policy(book: dict[str, Any], ctx: dict[str, Any]) -> list[dict[str, Any]]:
    return [evaluate_rule(rule, ctx) for rule in book.get("rules", [])]


def _rating(rule: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    rating = ctx.get("credit_rating")
    outlook = ctx.get("rating_outlook")
    if not rating:
        return _missing(rule, "No credit rating is disclosed. Not treated as a pass.")
    rank = _rating_rank(str(rating))
    floor = _rating_rank(str(rule["params"]["minimum"]))
    if rank is None or floor is None:
        return _missing(rule, f"Rating {rating!r} is not on the configured scale.")
    need = str(rule["params"].get("outlook", "Stable"))
    if outlook not in {need, "Positive"}:
        return _missing(rule, f"Outlook is {outlook or 'missing'}; clause wants {need}.")
    if rank < floor:
        return _status(rule, "fail", f"{rating} is below {rule['params']['minimum']}.")
    return _status(rule, "pass", f"{rating} / {outlook} meets {rule['params']['minimum']} {need}.")


def _min_crore(rule: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    if not ctx.get("market_cap_verified"):
        return _missing(rule, "Share count or price band is unverified, so market cap is not usable.")
    params = rule["params"]
    key = "min_cr"
    if ctx.get("segment") == "sme" and "sme_min_cr" in params:
        minimum = D(params["sme_min_cr"])
        label = "SME"
    else:
        minimum = D(params["min_cr"])
        label = "mainboard"
    actual = D(ctx["market_cap_cr"])
    if actual < minimum:
        return _status(rule, "fail", f"Post-issue market cap Rs {money(q(actual))} Cr is below Rs {money(minimum)} Cr ({label}).")
    return _status(rule, "pass", f"Post-issue market cap Rs {money(q(actual))} Cr meets the Rs {money(minimum)} Cr {label} floor.")


def _profitable(rule: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    years: dict[str, Any] = ctx.get("pat_by_year") or {}
    required = list(rule["params"].get("years") or [])
    missing = [year for year in required if years.get(year) is None]
    if missing:
        return _missing(rule, f"Profit not available for {', '.join(missing)}.")
    losses = [year for year in required if D(years[year]) <= 0]
    if losses:
        return _status(rule, "fail", f"Not profitable in {', '.join(losses)}.")
    interim = ctx.get("interim_pat")
    detail = f"Profit in each of {', '.join(required)}."
    observation = None
    if interim is not None and D(interim) < 0:
        observation = f"Interim PAT is Rs {money(D(interim))} million. Flagged separately; the three-year test is unchanged."
    return _status(rule, "pass", detail, observation=observation)


def _min_percent(rule: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    if not ctx.get("free_float_verified"):
        return _missing(rule, "Shareholding pattern is unverified.")
    actual = D(ctx["free_float_pct"])
    minimum = D(rule["params"]["min_pct"])
    if actual < minimum:
        return _status(rule, "fail", f"Public shareholding {money(actual)}% is below {money(minimum)}%.")
    return _status(rule, "pass", f"Public shareholding {money(actual)}% meets the {money(minimum)}% floor.")


def _holding(rule: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    if ctx.get("bid_cr") is None:
        return _missing(rule, "Bid size is not set, so the post-bid holding is not tested.")
    if not ctx.get("market_cap_verified"):
        return _missing(rule, "Market cap is unverified.")
    limit = D(rule["params"]["max_pct"])
    holding = pct_display(D(ctx["bid_cr"]), D(ctx["market_cap_cr"]))
    if holding >= limit:
        return _status(rule, "fail", f"Holding {money(holding)}% is not below {money(limit)}%.", value=money(holding))
    return _status(rule, "pass", f"Holding {money(holding)}% is below {money(limit)}%.", value=money(holding))


def _exposure(rule: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    stale = _stale(ctx, rule["params"].get("retrieved_key", "exposure_retrieved_at"), int(rule["params"].get("max_age_hours", 24)))
    if stale:
        return _missing(rule, stale)
    used = D(ctx[rule["params"]["used_key"]])
    limit = D(ctx[rule["params"]["limit_key"]])
    include_bid = rule["params"].get("include_bid", False)
    bid = D(ctx["bid_cr"]) if include_bid and ctx.get("bid_cr") is not None else Decimal(0)
    if include_bid and ctx.get("bid_cr") is None:
        return _missing(rule, "Bid size is not set, so the post-bid exposure is not tested.")
    total = q(used + bid)
    headroom = q(limit - total)
    if total > limit:
        return _status(rule, "fail", f"Rs {money(total)} Cr exceeds the Rs {money(limit)} Cr limit by Rs {money(-headroom)} Cr.", value=money(total))
    return _status(rule, "pass", f"Rs {money(total)} Cr is within Rs {money(limit)} Cr. Headroom Rs {money(headroom)} Cr.", value=money(total))


def _stop_loss(rule: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    if not ctx.get("price_inr"):
        return _missing(rule, "Acquisition price is not verified, so the trigger is not set.")
    pct_below = D(rule["params"]["below_pct"])
    trigger = q(D(ctx["price_inr"]) * (Decimal(1) - pct_below / Decimal(100)))
    return _status(
        rule,
        "conditional",
        f"Trigger set at Rs {money(trigger)} ({money(pct_below)}% below Rs {money(D(ctx['price_inr']))}). Monitored after allotment; this is not a pass that the position is safe.",
        value=money(trigger),
    )


def _not_anchor(rule: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    style = ctx.get("order_style") or "unset"
    if style == "anchor":
        return _status(rule, "fail", "Anchor bids are prohibited. The 30-day and 90-day lock-in is why the book is a signal only.")
    if style != "book":
        return _missing(rule, "Order style is unset, so the anchor prohibition cannot be confirmed.")
    return _status(rule, "pass", "Order is a book bid, not an anchor bid. Anchor allocation is used only as a quality signal.")


def _rbi_cme(rule: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    """Illustrative consistency check: internal CME ceiling versus a configured percent of net worth."""
    if ctx.get("net_worth_cr") is None or ctx.get("cme_limit_cr") is None:
        return _missing(rule, "Net worth or CME ceiling is missing.")
    pct_of = D(rule["params"]["pct_of_net_worth"])
    implied = q(D(ctx["net_worth_cr"]) * pct_of / Decimal(100))
    actual = D(ctx["cme_limit_cr"])
    if actual > implied:
        return _status(
            rule,
            "fail",
            f"Configured CME ceiling Rs {money(actual)} Cr is above {money(pct_of)}% of net worth (Rs {money(implied)} Cr).",
        )
    return _status(
        rule,
        "pass",
        f"CME ceiling Rs {money(actual)} Cr is within {money(pct_of)}% of net worth (Rs {money(implied)} Cr). Illustrative encoding, not a substitute for the current RBI circular.",
    )


_HANDLERS = {
    "rating_min": _rating,
    "min_market_cap": _min_crore,
    "profitable_years": _profitable,
    "min_free_float": _min_percent,
    "max_holding": _holding,
    "exposure_limit": _exposure,
    "stop_loss": _stop_loss,
    "no_anchor_bid": _not_anchor,
    "rbi_cme": _rbi_cme,
}


def scenario_context(base: dict[str, Any], bid_cr: Decimal | None) -> dict[str, Any]:
    ctx = dict(base)
    ctx["bid_cr"] = None if bid_cr is None else D(bid_cr)
    return ctx
