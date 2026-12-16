"""Offline demo, evaluation, and the local reviewer server."""

from __future__ import annotations

import argparse
import json

from saakshya.pipeline import OUTPUTS, run


def demo() -> None:
    from eval.evaluate import evaluate

    tonbo = run("tonbo", scripted=True, directory=OUTPUTS / "tonbo")
    run("tonbo", scripted=False, directory=OUTPUTS / "tonbo" / "draft")
    mundada = run("mundada", scripted=True, directory=OUTPUTS / "mundada")
    report = evaluate("tonbo", OUTPUTS / "tonbo" / "run.json")
    print(
        json.dumps(
            {
                "tonbo_decision": tonbo["review"]["decision"],
                "tonbo_machine_seconds": tonbo["machine_seconds"],
                "tonbo_accepted_fields": sum(1 for field in tonbo["fields"] if field["accepted"]),
                "mundada_decision": mundada["review"]["decision"],
                "mundada_market_cap_verified": mundada["book"]["market_cap_verified"],
                "extraction_accuracy": report["extraction_accuracy"],
                "numerical_accuracy": report["numerical_accuracy"],
                "citation_accuracy": report["citation_accuracy"],
                "gold_fields": report["gold_fields"],
                "outputs": {
                    "tonbo_workbook": str(OUTPUTS / "tonbo" / "IPO_Working.xlsx"),
                    "tonbo_note": str(OUTPUTS / "tonbo" / "IC_Note.docx"),
                    "tonbo_exceptions": str(OUTPUTS / "tonbo" / "Exception_Report.pdf"),
                    "tonbo_audit": str(OUTPUTS / "tonbo" / "Audit_Trail.json"),
                    "mundada_workbook": str(OUTPUTS / "mundada" / "IPO_Working.xlsx"),
                    "eval": str(OUTPUTS / "eval_tonbo.json"),
                },
            },
            indent=2,
        )
    )
    if report["mismatches"] or report["citation_misses"]:
        raise SystemExit(1)


def serve(host: str, port: int) -> None:
    import uvicorn

    uvicorn.run("web.server:app", host=host, port=port, reload=False)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="saakshya")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("demo", help="Run Tonbo and Mundada offline and write the four outputs")
    sub.add_parser("eval", help="Score the saved Tonbo run against the gold set")
    server = sub.add_parser("serve", help="Reviewer UI")
    server.add_argument("--host", default="0.0.0.0")
    server.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    if args.command == "demo":
        demo()
    elif args.command == "eval":
        from eval.evaluate import main as eval_main

        eval_main()
    elif args.command == "serve":
        serve(args.host, args.port)


if __name__ == "__main__":
    main()
