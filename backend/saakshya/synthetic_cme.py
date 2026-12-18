"""The Capital Market Exposure (CME) summary workbook used as a prototype input.

The default figures are fictional (watermarked SYNTHETIC). They have the shape of the bank's
own exposure statement: the capital bases the limits are set on (net worth, paid-up capital and
reserves, capital funds), the exposure by portfolio, and the holdings behind it.
`build(figures=...)` writes the same layout from other figures, which is how a bank's real
statement is turned into this workbook locally (`scripts/make_bank_cme.py`; never committed).
All numbers are fixed (no randomness). Costs are numeric cells with format 0.00.
"""

import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import openpyxl

WATERMARK = "SYNTHETIC – FOR PROTOTYPE"
FIXED_TS = datetime(2026, 9, 30, 0, 0, 0)
MAINBOARD = "Mainboard IPO"
SME = "SME IPO"
EQUITY = "Existing equity"
DEF = "Defence & Aerospace Electronics"

HOLDINGS_HEADER = [
    "Issuer", "Group", "Industry", "Portfolio", "Acquisition Date", "Shares", "Cost (INR crore)",
]  # fmt: skip
CAPITAL_ROWS = ("Net worth", "Paid-up capital and reserves", "Capital funds (Tier I + Tier II)")
EXPOSURE_ROWS = (
    "Mainboard IPO investments",
    "SME IPO investments",
    "Direct capital market exposure",
    "Overall capital market exposure",
)


@dataclass(frozen=True)
class Holding:
    issuer: str
    group: str
    industry: str
    portfolio: str
    acquired: date | None
    shares: int | None
    cost: str  # INR crore, decimal string


@dataclass(frozen=True)
class Figures:
    as_on: date
    net_worth: str
    capital_and_reserves: str
    capital_funds: str
    overall_cme: str
    holdings: tuple[Holding, ...]
    watermark: str | None = WATERMARK
    net_worth_basis: str = "audited balance sheet as at 31-Mar-2026"
    notes: tuple[str, ...] = field(default_factory=tuple)


def _sum(holdings, portfolio: str | None = None) -> Decimal:
    return sum(
        (Decimal(h.cost) for h in holdings if portfolio is None or h.portfolio == portfolio),
        Decimal(0),
    )


_HOLDINGS = (
    Holding("Issuer 01", "Group A", "Financial Services", EQUITY, date(2019, 7, 1), 980_000, "9.80"),
    Holding("Issuer 02", "Group B", "Financial Services", EQUITY, date(2021, 3, 15), 35_000, "0.35"),
    Holding("Issuer 03", "Group C", "Financial Services", EQUITY, date(2022, 9, 9), 60_000, "0.60"),
    Holding("Issuer 04", "Group D", DEF, MAINBOARD, date(2026, 9, 24), 280_000, "14.00"),
    Holding("Issuer 05", "Group E", "Industrial Machinery", MAINBOARD, date(2026, 9, 26), 6_200_000, "820.00"),
    Holding("Issuer 06", "Group F", "Healthcare", MAINBOARD, date(2026, 9, 25), 4_800_000, "240.00"),
    Holding("Issuer 07", "Group G", "Manufacturing", MAINBOARD, date(2026, 9, 29), 2_700_000, "162.00"),
)  # fmt: skip

SYNTHETIC = Figures(
    as_on=date(2026, 9, 30),
    net_worth="12400.00",
    capital_and_reserves="12650.00",
    capital_funds="13900.00",
    # Below the direct exposure on purpose: the Bank's own package has the same inconsistency
    # (its CME statement shows less overall exposure than its IC note's portfolio total), and
    # the reader must raise it as a conflict for a person to resolve, never pick a figure.
    overall_cme="960.00",
    holdings=_HOLDINGS,
    notes=("Shape follows the Bank's statement: the headline CME is below the portfolio total.",),
)

DEFAULT_ISSUER_LABEL = "Tonbo"


def _money(cell, value: Decimal | str) -> None:
    cell.value = Decimal(value)
    cell.number_format = "0.00"


def _sheet(wb, title: str, header: list[str], watermark: str | None, *, first: bool = False):
    ws = wb.active if first else wb.create_sheet(title)
    ws.title = title
    ws.append([watermark or ""])  # row 1: watermark (blank for a bank's own statement)
    ws.append(header)  # row 2: header
    return ws


def build(issuer_label: str = DEFAULT_ISSUER_LABEL, figures: Figures = SYNTHETIC) -> openpyxl.Workbook:
    wb = openpyxl.Workbook()
    hold = _sheet(wb, "Holdings", HOLDINGS_HEADER, figures.watermark, first=True)
    for h in figures.holdings:
        hold.append([h.issuer, h.group, h.industry, h.portfolio, h.acquired, h.shares, None])
        row = hold.max_row
        hold.cell(row, 5).number_format = "yyyy-mm-dd"
        _money(hold.cell(row, 7), h.cost)

    cap = _sheet(wb, "Capital", ["Item", "INR crore"], figures.watermark)
    for name, value in zip(
        CAPITAL_ROWS, (figures.net_worth, figures.capital_and_reserves, figures.capital_funds),
        strict=True,
    ):
        cap.append([name, None])
        _money(cap.cell(cap.max_row, 2), value)

    exp = _sheet(wb, "Exposure", ["Item", "INR crore", "Shares"], figures.watermark)
    direct = _sum(figures.holdings)
    for name, value in zip(
        EXPOSURE_ROWS,
        (_sum(figures.holdings, MAINBOARD), _sum(figures.holdings, SME), direct, figures.overall_cme),
        strict=True,
    ):
        exp.append([name, None, None])
        _money(exp.cell(exp.max_row, 2), value)
    # The issuer under review: the Bank's existing holding in it (zero here), so the 1% holding
    # test rests on a stated figure, never on an absent row.
    exp.append([f"Issuer under review ({issuer_label})", None, 0])
    _money(exp.cell(exp.max_row, 2), "0.00")

    about = wb.create_sheet("About")
    for line in (
        figures.watermark or "Capital market exposure statement",
        f"As on {figures.as_on:%d-%b-%Y}",
        "Confidentiality: Confidential",
        f"Net worth basis: {figures.net_worth_basis}",
        *figures.notes,
    ):
        about.append([line])

    wb.properties.creator = "Saakshya CME builder"
    wb.properties.created = FIXED_TS
    wb.properties.modified = FIXED_TS
    return wb


def save_deterministic(wb: openpyxl.Workbook, out: Path) -> None:
    """Save, then rewrite the zip so core.xml timestamps and zip entry dates are fixed."""
    buf = io.BytesIO()
    wb.save(buf)
    stamp = FIXED_TS.strftime("%Y-%m-%dT%H:%M:%SZ")
    with zipfile.ZipFile(buf) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "docProps/core.xml":
                text = data.decode("utf-8")
                text = re.sub(r"(<dcterms:(created|modified)[^>]*>)[^<]*", rf"\g<1>{stamp}", text)
                data = text.encode("utf-8")
            info = zipfile.ZipInfo(name, date_time=(2026, 9, 30, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            dst.writestr(info, data)


INDUSTRY_TAXONOMY = (
    "Consumer", DEF, "Energy", "Financial Services", "Healthcare", "Industrial Machinery",
    "Information Technology", "Manufacturing",
)  # fmt: skip


def bank_industries() -> list[str]:
    """The Bank's industry taxonomy (every industry it holds, and the others it maps issuers
    to), sorted: the choices for a new case."""
    return sorted({h.industry for h in SYNTHETIC.holdings} | set(INDUSTRY_TAXONOMY))
