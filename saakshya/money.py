"""Exact decimal helpers. The model never does this arithmetic."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP, getcontext

getcontext().prec = 50

CRORE = Decimal("10000000")
MILLION = Decimal("1000000")
LAKH = Decimal("100000")


class CalcError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def D(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if value is None:
        raise CalcError("MISSING", "A required number is missing.")
    text = str(value).strip().replace("₹", "").replace("Rs.", "").replace("Rs", "").replace(" ", "")
    if not text or text in {"-", "—", "NA", "N/A", "[●]"}:
        raise CalcError("MISSING", f"Cannot parse {value!r} as a number.")
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1]
    text = text.replace(",", "")
    try:
        number = Decimal(text)
    except Exception as exc:  # noqa: BLE001 — surface a typed calc error
        raise CalcError("UNIT_MISMATCH", f"Not a decimal: {value!r}") from exc
    return -number if negative else number


def q(value: Decimal, places: str = "0.01") -> Decimal:
    return D(value).quantize(Decimal(places), rounding=ROUND_HALF_UP)


def money(value: Decimal, places: int | None = None) -> str:
    """Canonical string. `places` keeps trailing zeros for a display scale."""
    number = D(value)
    if places is not None:
        number = number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
        return f"{number:.{places}f}"
    text = format(number, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def show(value: Decimal) -> str:
    """Two-decimal display, the scale used for crore and percent figures."""
    return money(value, places=2)


def crore(rupees: Decimal) -> Decimal:
    return D(rupees) / CRORE


def crore_display(rupees: Decimal) -> Decimal:
    return q(crore(rupees))


def pct(part: Decimal, whole: Decimal) -> Decimal:
    if whole == 0:
        raise CalcError("DIV_BY_ZERO", "Cannot divide by zero.")
    if whole < 0:
        raise CalcError("NEGATIVE_DENOMINATOR", "Denominator is negative.")
    return (D(part) / D(whole)) * Decimal(100)


def pct_display(part: Decimal, whole: Decimal) -> Decimal:
    return q(pct(part, whole))
