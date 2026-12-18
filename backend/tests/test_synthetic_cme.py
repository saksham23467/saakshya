import subprocess
import sys
import time
import zipfile
from decimal import Decimal
from pathlib import Path

import openpyxl

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "make_synthetic_cme.py"
HEADER_ROW = 2  # row 1 is the watermark on every sheet
WATERMARK = "SYNTHETIC – FOR PROTOTYPE"
DEFENCE = "Defence & Aerospace Electronics"


def _dec(value) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


def _generate(out: Path, *extra: str) -> openpyxl.Workbook:
    subprocess.run([sys.executable, str(SCRIPT), *extra, "--out", str(out)], check=True, cwd=REPO_ROOT)
    return openpyxl.load_workbook(out)


def _items(wb, sheet: str) -> dict:
    return {r[0]: r[1:] for r in wb[sheet].iter_rows(min_row=HEADER_ROW + 1, values_only=True) if r[0]}


def _holdings(wb) -> list[dict]:
    rows = list(wb["Holdings"].iter_rows(min_row=HEADER_ROW, values_only=True))
    header = list(rows[0])
    assert header == [
        "Issuer", "Group", "Industry", "Portfolio", "Acquisition Date", "Shares", "Cost (INR crore)",
    ]  # fmt: skip
    return [dict(zip(header, r, strict=True)) for r in rows[1:] if r[0] is not None]


def test_cme_totals_reconcile(tmp_path):
    wb = _generate(tmp_path / "cme.xlsx")
    rows = _holdings(wb)
    assert [r["Issuer"] for r in rows] == [f"Issuer {i:02d}" for i in range(1, 8)]
    assert not any("tonbo" in str(r["Issuer"]).lower() for r in rows)

    def total(portfolio=None):
        return sum(_dec(r["Cost (INR crore)"]) for r in rows if portfolio in (None, r["Portfolio"]))

    exposure = _items(wb, "Exposure")
    assert _dec(exposure["Mainboard IPO investments"][0]) == total("Mainboard IPO") == Decimal("1236.00")
    assert _dec(exposure["SME IPO investments"][0]) == Decimal("0.00")
    assert _dec(exposure["Direct capital market exposure"][0]) == total() == Decimal("1246.75")
    assert _dec(exposure["Overall capital market exposure"][0]) == Decimal("960.00")
    assert exposure["Issuer under review (Tonbo)"] == (0, 0)
    assert sum(_dec(r["Cost (INR crore)"]) for r in rows if r["Industry"] == DEFENCE) == Decimal("14.00")

    capital = _items(wb, "Capital")
    assert {k: _dec(v[0]) for k, v in capital.items()} == {
        "Net worth": Decimal("12400.00"),
        "Paid-up capital and reserves": Decimal("12650.00"),
        "Capital funds (Tier I + Tier II)": Decimal("13900.00"),
    }
    for name in ("Holdings", "Capital", "Exposure", "About"):
        assert wb[name]["A1"].value == WATERMARK, name
    about = " ".join(str(c.value) for row in wb["About"].iter_rows() for c in row if c.value)
    assert "As on 30-Sep-2026" in about and "Confidentiality: Confidential" in about
    assert "Net worth basis:" in about


def test_cme_output_is_deterministic(tmp_path):
    a, b = tmp_path / "a.xlsx", tmp_path / "b.xlsx"
    _generate(a)
    start = int(time.time())
    while int(time.time()) == start:  # ensure the wall-clock second changes between runs
        time.sleep(0.05)
    _generate(b)
    assert a.read_bytes() == b.read_bytes()
    with zipfile.ZipFile(a) as z:
        core = z.read("docProps/core.xml").decode()
    assert "2026-09-30T00:00:00Z" in core


def test_cme_issuer_label_changes_only_the_issuer_row(tmp_path):
    a = _generate(tmp_path / "t.xlsx")
    b = _generate(tmp_path / "g.xlsx", "--issuer-label", "Govindah")
    rows_a = list(a["Exposure"].iter_rows(values_only=True))
    rows_b = list(b["Exposure"].iter_rows(values_only=True))
    diff = [(x, y) for x, y in zip(rows_a, rows_b, strict=True) if x != y]
    assert diff == [(("Issuer under review (Tonbo)", 0, 0), ("Issuer under review (Govindah)", 0, 0))]
    assert _holdings(a) == _holdings(b)


def test_cme_issuer_label_rejects_odd_names(tmp_path):
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "--issuer-label", "<script>", "--out", str(tmp_path / "x.xlsx")],
        check=False, cwd=REPO_ROOT, capture_output=True,
    )  # fmt: skip
    assert r.returncode == 2
    assert not (tmp_path / "x.xlsx").exists()
