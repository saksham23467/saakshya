"""Score a saved run against the hand-checked Tonbo gold set."""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from saakshya.ingest import load_document_pages, page_text
from saakshya.money import D
from saakshya.pipeline import OUTPUTS, ROOT, load_ipo
from saakshya.verify import gate_quote

GOLD = ROOT / "data" / "gold" / "tonbo_gold.yaml"


def _norm(text: str) -> str:
    text = str(text).replace("\u2019", "'").replace("\u2018", "'").replace("\u2013", "-").replace("\u2014", "-")
    return re.sub(r"\s+", " ", text).strip()


def _same(kind: str, expected: str, actual: str | None) -> bool:
    if actual in (None, ""):
        return False
    if kind in {"int", "decimal"}:
        try:
            return D(expected) == D(actual)
        except Exception:
            return False
    return _norm(expected) == _norm(actual)


def evaluate(ipo_id: str = "tonbo", run_path: Path | None = None) -> dict:
    path = run_path or (OUTPUTS / ipo_id / "run.json")
    run = json.loads(path.read_text(encoding="utf-8"))
    gold = yaml.safe_load(GOLD.read_text(encoding="utf-8"))
    by_id = {field["id"]: field for field in run["fields"]}
    rows = []
    for item in gold["fields"]:
        field = by_id.get(item["id"])
        actual = None if field is None else field.get("value")
        ok = field is not None and field.get("accepted") and _same(item["kind"], item["value"], actual)
        rows.append({"id": item["id"], "kind": item["kind"], "expected": item["value"], "actual": actual, "match": ok})
    numeric = [row for row in rows if row["kind"] in {"int", "decimal"}]
    extraction = sum(1 for row in rows if row["match"]) / len(rows)
    numerical = sum(1 for row in numeric if row["match"]) / len(numeric)

    ipo = load_ipo(ipo_id)
    pages = {}
    for doc in ipo["documents"]:
        if doc.get("confidentiality") != "PUBLIC":
            continue
        if doc["id"] in {field.get("citation", {}).get("doc_id") for field in run["fields"] if field.get("citation")}:
            pages[doc["id"]] = load_document_pages(doc)
    cited = 0
    cited_ok = 0
    misses = []
    for field in run["fields"]:
        for key in ("citation", "second"):
            citation = field.get(key)
            if not citation:
                continue
            cited += 1
            text = page_text(pages, citation["doc_id"], citation["pdf_page"])
            result = gate_quote(field["kind"], field.get("value"), citation["quote"], text)
            if result["pass"]:
                cited_ok += 1
            else:
                misses.append({"id": field["id"], "which": key, "detail": result["detail"]})
    citation = cited_ok / cited if cited else 0
    report = {
        "ipo_id": ipo_id,
        "gold_fields": len(rows),
        "numeric_fields": len(numeric),
        "extraction_accuracy": f"{extraction:.2%}",
        "numerical_accuracy": f"{numerical:.2%}",
        "citation_accuracy": f"{citation:.2%}",
        "citation_checked": cited,
        "mismatches": [row for row in rows if not row["match"]],
        "citation_misses": misses,
        "machine_seconds": run.get("machine_seconds"),
        "productivity": run.get("productivity"),
        "completeness": run.get("completeness"),
    }
    out = OUTPUTS / "eval_tonbo.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> None:
    report = evaluate()
    print(json.dumps({key: report[key] for key in ("gold_fields", "numeric_fields", "extraction_accuracy", "numerical_accuracy", "citation_accuracy", "citation_checked", "machine_seconds", "completeness")}, indent=2))
    if report["mismatches"] or report["citation_misses"]:
        print(json.dumps({"mismatches": report["mismatches"], "citation_misses": report["citation_misses"]}, indent=2))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
