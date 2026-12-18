"""Reader for the bank's capital-market-exposure (CME) workbook.

Row 1 of every sheet is the watermark and the header is on row 2. Read: the capital bases the
policy's limits are set on (Capital sheet), the exposure by portfolio and the Bank's existing
holding in the issuer under review (Exposure sheet), and the industry exposure and holdings
list (Holdings sheet). Nothing here writes to the workbook. A blank or non-numeric cell is
unknown, never zero.
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import openpyxl

HEADER_ROW = 2
_ASON_RE = re.compile(r"as on\s+(\d{1,2}-[A-Za-z]{3}-\d{4})", re.IGNORECASE)
_ISSUER_RE = re.compile(r"^Issuer under review \(([^)]*)\)$", re.IGNORECASE)

CAPITAL_KEYS = {
    "net worth": "bank_net_worth",
    "paid-up capital and reserves": "capital_and_reserves",
    "capital funds (tier i + tier ii)": "capital_funds",
}
EXPOSURE_KEYS = {
    "mainboard ipo investments": "mainboard_ipo_exposure",
    "sme ipo investments": "sme_ipo_exposure",
    "direct capital market exposure": "direct_cme_exposure",
    "overall capital market exposure": "overall_cme_exposure",
}
REQUIRED = {
    "Holdings": ("Issuer", "Industry", "Portfolio", "Cost (INR crore)"),
    "Capital": ("Item", "INR crore"),
    "Exposure": ("Item", "INR crore", "Shares"),
}


@dataclass(frozen=True)
class HoldingRow:
    issuer: str
    industry: str
    portfolio: str
    cost: Decimal | None


@dataclass(frozen=True)
class CmeInputs:
    as_on: date
    values: dict[str, Decimal] = field(default_factory=dict)
    holdings: tuple[HoldingRow, ...] = ()
    confirmed: dict[str, bool] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    net_worth_basis: str | None = None

    def __getattr__(self, name: str):
        # Attribute access to the figures (cme.bank_net_worth); unknown keys read as None.
        if name.startswith("_") or name in {"values", "holdings", "confirmed", "sources"}:
            raise AttributeError(name)
        return self.__dict__.get("values", {}).get(name)


_SYNONYMS = {"ltd": "limited", "pvt": "private"}


def _tokens(name: str) -> list[str]:
    words = re.sub(r"[^0-9a-z]+", " ", str(name).casefold()).split()
    return [_SYNONYMS.get(w, w) for w in words]


def _contains(tokens: list[str], part: list[str]) -> bool:
    n = len(part)
    return n > 0 and any(tokens[i : i + n] == part for i in range(len(tokens) - n + 1))


def _dec(v) -> Decimal | None:
    """A cell as a Decimal; blank, a formula without a cached value, or text gives None."""
    if v is None or isinstance(v, bool):
        return None
    try:
        d = Decimal(str(v).strip())
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


def _rows(ws):
    """(sheet row number, header-keyed dict) for each non-blank row under the row-2 header."""
    header = next(ws.iter_rows(min_row=HEADER_ROW, max_row=HEADER_ROW, values_only=True), ())
    need = REQUIRED.get(ws.title, ())
    missing = [h for h in need if h not in header]
    if missing:
        raise ValueError(f"CME sheet {ws.title}: missing header(s) {', '.join(missing)} on row 2")
    out = []
    for n, row in enumerate(ws.iter_rows(min_row=HEADER_ROW + 1, values_only=True), HEADER_ROW + 1):
        if all(c is None or str(c).strip() == "" for c in row):
            continue
        out.append((n, dict(zip(header, row, strict=False))))
    return out


def read_cme(path: Path | str, *, issuer_label: str, bank_industry: str) -> CmeInputs:
    wb = openpyxl.load_workbook(path, data_only=True)
    try:
        as_on = None
        basis = None
        for row in wb["About"].iter_rows(values_only=True):
            text = str(row[0] or "")
            m = _ASON_RE.search(text)
            if m:
                as_on = datetime.strptime(m.group(1), "%d-%b-%Y").date()
            if text.casefold().startswith("net worth basis:"):
                basis = text.split(":", 1)[1].strip()
        if as_on is None:
            raise ValueError(f"{path}: no 'As on <date>' line on the About sheet")
        for sheet in REQUIRED:
            if sheet not in wb.sheetnames:
                raise ValueError(f"{path}: no {sheet} sheet")
        holdings = _rows(wb["Holdings"])
        capital = _rows(wb["Capital"])
        exposure = _rows(wb["Exposure"])
    finally:
        wb.close()

    values: dict[str, Decimal] = {}
    sources: dict[str, str] = {}
    warnings: list[str] = []
    for sheet, rows, keys in (("Capital", capital, CAPITAL_KEYS), ("Exposure", exposure, EXPOSURE_KEYS)):
        for n, r in rows:
            key = keys.get(str(r.get("Item") or "").strip().casefold())
            if key is None:
                continue
            if key in sources:
                raise ValueError(f"CME {sheet} sheet: {r.get('Item')} appears more than once")
            sources[key] = f"CME summary, {sheet} row {n}"
            v = _dec(r.get("INR crore"))
            if v is not None:
                values[key] = v

    # The issuer under review: its row must name this issuer and state the shares held.
    label = issuer_label.strip().casefold()
    issuer_rows = [
        (n, r) for n, r in exposure
        if (m := _ISSUER_RE.match(str(r.get("Item") or "").strip())) and m.group(1).strip().casefold() == label
    ]  # fmt: skip
    confirmed = False
    if len(issuer_rows) == 1:
        n, r = issuer_rows[0]
        shares = _dec(r.get("Shares"))
        if shares is not None:
            values["issuer_existing_shares"] = shares
            sources["issuer_existing_shares"] = f"CME summary, Exposure row {n}"
            confirmed = True

    rows = [
        HoldingRow(
            str(r.get("Issuer") or "").strip(), str(r.get("Industry") or "").strip(),
            str(r.get("Portfolio") or "").strip(), _dec(r.get("Cost (INR crore)")),
        )
        for _, r in holdings
    ]  # fmt: skip
    # A Holdings row that resembles the issuer leaves its existing holding for a person to check.
    label_tokens = _tokens(issuer_label)
    possible = [h.issuer for h in rows if _contains(_tokens(h.issuer), label_tokens[:2])]
    if possible:
        confirmed = False
        values.pop("issuer_existing_shares", None)
        sources["issuer_existing_shares"] = f"possible issuer holding: {', '.join(possible)}"

    # A matching row whose cost is blank or not a number makes the total unknown, never zero.
    ind = [(n, _dec(r.get("Cost (INR crore)"))) for n, r in holdings
           if str(r.get("Industry") or "").strip() == bank_industry]  # fmt: skip
    if all(c is not None for _, c in ind):
        values["industry_exposure_existing"] = sum((c for _, c in ind if c is not None), Decimal(0))
        sources["industry_exposure_existing"] = (
            f"CME summary, Holdings rows {ind[0][0]}-{ind[-1][0]} (industry {bank_industry})"
            if ind else f"CME summary, Holdings (no {bank_industry} holding)"
        )

    for key, portfolio in (("mainboard_ipo_exposure", "Mainboard IPO"), ("sme_ipo_exposure", "SME IPO")):
        listed = [h.cost for h in rows if h.portfolio == portfolio]
        if key in values and all(c is not None for c in listed):
            total = sum((c for c in listed if c is not None), Decimal(0))
            if total != values[key]:
                warnings.append(
                    f"{portfolio} holdings add up to {total} crore but the Exposure sheet states {values[key]}"
                )
    if (
        "direct_cme_exposure" in values and "overall_cme_exposure" in values
        and values["direct_cme_exposure"] > values["overall_cme_exposure"]
    ):  # fmt: skip
        warnings.append(
            f"direct capital market exposure ({values['direct_cme_exposure']} crore) exceeds the "
            f"overall exposure ({values['overall_cme_exposure']} crore): check the statement"
        )

    return CmeInputs(
        as_on=as_on, values=values, holdings=tuple(rows),
        confirmed={"issuer_existing_shares": confirmed}, sources=sources,
        warnings=tuple(warnings), net_worth_basis=basis,
    )  # fmt: skip


def cme_values(c: CmeInputs) -> dict[str, Decimal]:
    """The values the metrics may use. Absent means unknown, never zero: an issuer holding the
    statement does not confirm is left out so the dependent metrics report it missing."""
    out = {k: v for k, v in c.values.items() if k != "issuer_existing_shares"}
    if c.confirmed.get("issuer_existing_shares") and "issuer_existing_shares" in c.values:
        out["issuer_existing_shares"] = c.values["issuer_existing_shares"]
    return out
