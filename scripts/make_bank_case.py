"""Build the local-only `tonbo-bank` case from the use-case owner's confidential package.

The case runs Tonbo against the Bank's REAL internal inputs: its scanned Investment Policy
extract and an exposure workbook written from its own figures (net worth, capital, the IC
note's exposure summary, the CME deck's total). Everything is written under
data/cases/tonbo-bank/, which is gitignored: the Read Me forbids publishing these files, so
they must never be committed, pushed or hosted.

    cd backend
    uv run python ../scripts/make_bank_case.py --package "../usecase 2_IPO Working Note"
    uv run saakshya seed tonbo-bank && uv run saakshya extract tonbo-bank --provider replay
    uv run saakshya analyse tonbo-bank && uv run saakshya render tonbo-bank --provider replay

The figures below are the ones printed in the owner's sample IC note (17-Oct-2026) and CME
deck (as on 30-Sep-2026); they are read off those documents, not invented.
"""

import argparse
import re
import shutil
from datetime import date
from pathlib import Path

import yaml

from saakshya.synthetic_cme import EQUITY, MAINBOARD, Figures, Holding, build, save_deterministic

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "data" / "cases" / "tonbo"
OUT = REPO / "data" / "cases" / "tonbo-bank"

BANK = Figures(
    as_on=date(2026, 9, 30),
    net_worth="19626.95",  # IC note, Limits: "10% of Networth (19626.95 crs)"
    capital_and_reserves="19973.00",  # IC note: "20% of Paid-up capital & Reserves (19,973 crs)"
    capital_funds="21708.57",  # IC note, Regulatory limits: "10% of Rs 21,708.57 crs"
    overall_cme="902.71",  # CME deck: "Exposure as on September 30, 2026 902.71 Crore"
    holdings=(  # IC note, Current Exposure Summary (marked "Portfolio Tentative Exposure")
        Holding("M Power Microfinance Pvt Ltd", "-", "Financial Services", EQUITY, None, None, "0.49"),
        Holding("NPCI", "-", "Financial Services", EQUITY, None, None, "15.45"),
        Holding("IDPIC", "-", "Financial Services", EQUITY, None, None, "0.88"),
        Holding("HD Fire Protect Limited", "-", "Fire Safety Equipment", MAINBOARD, None, None, "1.84"),
        Holding("Bonfiglioli Transmissions", "-", "Industrial Machinery", MAINBOARD, None, None, "1771.00"),
        Holding("Sahajanand Medical Technologies", "-", "Healthcare", MAINBOARD, None, None, "356.00"),
        Holding("Zetwerk Manufacturing Business", "-", "Manufacturing", MAINBOARD, None, None, "200.00"),
    ),
    watermark=None,
    net_worth_basis="previous audited balance sheet (as quoted in the Bank's IC note)",
    notes=(
        "Source: use-case owner's sample IC note of 17-Oct-2026 and CME deck as on 30-Sep-2026.",
        "CONFIDENTIAL: local use only; never commit, push or host.",
    ),
)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--package", type=Path, required=True,
                    help='the owner\'s folder, e.g. "usecase 2_IPO Working Note"')  # fmt: skip
    args = ap.parse_args()
    policy = args.package / "03_Redacted_Internal_Data" / "Equity_Investments_IPO_Extract.pdf"
    if not policy.is_file():
        raise SystemExit(f"policy extract not found: {policy}")
    (OUT / "internal").mkdir(parents=True, exist_ok=True)
    if (OUT / "public").exists():
        shutil.rmtree(OUT / "public")
    shutil.copytree(SRC / "public", OUT / "public")
    shutil.copy2(policy, OUT / "internal" / "investment_policy_extract.pdf")
    save_deterministic(build("Tonbo", BANK), OUT / "internal" / "cme_summary_2026-09-30.xlsx")
    for name in ("ground_truth.yaml",):
        shutil.copy2(SRC / name, OUT / name)

    manifest = yaml.safe_load((SRC / "manifest.yaml").read_text(encoding="utf-8"))
    manifest["slug"] = "tonbo-bank"
    docs = [d for d in manifest["documents"] if not d["path"].startswith("synthetic/")]
    docs += [
        {"path": "internal/investment_policy_extract.pdf",
         "meta": {"doc_type": "investment_policy", "source_owner": "Bank (redacted extract)",
                  "confidentiality": "confidential", "is_synthetic": False}},
        {"path": "internal/cme_summary_2026-09-30.xlsx",
         "meta": {"doc_type": "cme_summary", "source_owner": "Bank", "confidentiality": "confidential",
                  "is_synthetic": False}},
    ]  # fmt: skip
    manifest["documents"] = docs
    (OUT / "manifest.yaml").write_text(
        "# LOCAL ONLY (gitignored): Tonbo against the Bank's real internal inputs.\n"
        + yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True), encoding="utf-8",
    )  # fmt: skip
    cfg = (SRC / "analysis.yaml").read_text(encoding="utf-8")
    cfg = cfg.replace('industry_mapping_confirmed_by: "Risk Management (synthetic)"',
                      'industry_mapping_confirmed_by: null')  # fmt: skip
    (OUT / "analysis.yaml").write_text(
        "# LOCAL ONLY: the Bank's real exposure statement. The defence-industry mapping and the\n"
        "# other-conditions attestation need the Bank's own reviewers, so they are left open.\n"
        + re.sub(r"(?ms)^attestations:\n(?:  .*\n)+", "", cfg), encoding="utf-8",
    )  # fmt: skip
    print(f"wrote {OUT} (gitignored; do not commit or host)")


if __name__ == "__main__":
    main()
