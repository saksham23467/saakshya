"""Register, parse, extract twice, verify, reconcile, compute, draft."""

from __future__ import annotations

import json
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

from saakshya.catalog import specs_for
from saakshya.draft import publish
from saakshya.engine import (
    MENTOR_BASELINE_HOURS,
    MENTOR_TARGET_MINUTES,
    evaluate_policy,
    growth,
    load_rulebook,
    market_cap,
    multiple,
    nav_per_share,
    pat_margin,
    ronw,
    weighted_ronw,
    what_if,
)
from saakshya.ingest import (
    arithmetic_check,
    bind_remote_fields,
    extract_reader,
    load_document_pages,
    page_text,
    values_of,
)
from saakshya.llm import get_adapter
from saakshya.market import StaticSnapshotProvider
from saakshya.money import CRORE, D, crore, money, show
from saakshya.policy_pdf import confirm_scan_text, ensure_policy_pdfs
from saakshya.reconcile import offer_size_conflict, portion_notes
from saakshya.review import decide, hard_blocks, now_iso, rechain, resolve_conflict, submit_working
from saakshya.verify import (
    file_sha256,
    gate_agreement,
    gate_arithmetic,
    gate_plausibility,
    gate_quote,
    gate_schema,
    score_gates,
)

ROOT = Path(__file__).resolve().parents[1]
RULEBOOK = ROOT / "data" / "rules" / "rulebook.yaml"
OUTPUTS = ROOT / "outputs"

PUBLIC_POLICY = {
    "credit_rating",
    "post_issue_mcap",
    "profitability",
    "free_float",
    "stop_loss",
    "anchor_participation",
}

REMOTE_SYSTEM = (
    "Extract IPO facts from the pages. Return JSON "
    '{"fields":[{"id":"","value":"","quote":"","doc_id":"","printed_page":""}]}. '
    "The quote must be copied verbatim from the page. Do not calculate. "
    "Omit any field you cannot point at. Do not recommend an investment."
)


def load_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise RuntimeError(f"{path} is not a mapping.")
    return data


def load_ipo(ipo_id: str) -> dict[str, Any]:
    path = ROOT / "data" / "ipos" / f"{ipo_id}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"No sample IPO '{ipo_id}'.")
    return load_yaml(path)


def _event(action: str, detail: str, **extra: Any) -> dict[str, str]:
    return {
        "at": now_iso(),
        "actor": "system",
        "actor_type": "system",
        "action": action,
        "detail": detail,
        "field": extra.get("field", ""),
        "before": extra.get("before", ""),
        "after": extra.get("after", ""),
        "reason": extra.get("reason", ""),
    }


def _cite(labels: dict[str, str], hit: dict | None) -> dict | None:
    if not hit:
        return None
    label = labels.get(hit["doc_id"], hit["doc_id"])
    printed = str(hit["printed_page"])
    if printed.startswith("pdf-"):
        text = f"{label} PDF p.{hit['pdf_page']}"
    else:
        text = f"{label} printed p.{printed}"
    return {
        "doc_id": hit["doc_id"],
        "doc_label": label,
        "printed_page": printed,
        "pdf_page": hit["pdf_page"],
        "quote": hit["quote"],
        "extractor": hit["extractor"],
        "label": text,
    }


def _accepted_number(by_id: dict[str, dict], field_id: str) -> Decimal | None:
    field = by_id.get(field_id)
    if not field or not field.get("accepted"):
        return None
    try:
        return D(field["value"])
    except Exception:
        return None


def _param(rulebook: dict, rule_id: str, key: str, default: str) -> str:
    for rule in rulebook["rules"]:
        if rule["id"] == rule_id:
            return str(rule.get("params", {}).get(key, default))
    return default


def second_reader(ipo_id: str, pages: dict, rule_hits: dict, adapter, public_docs: set[str]) -> tuple[dict, dict]:
    if adapter.kind == "mock":
        meta = adapter.complete_json("offline", "offline")
        meta["values_from"] = "deterministic_second_reader"
        meta["remote_called"] = False
        return extract_reader(pages, ipo_id, "llm"), meta
    cited = []
    seen: set[tuple[str, int]] = set()
    for hit in rule_hits.values():
        key = (hit["doc_id"], hit["pdf_page"])
        if hit["doc_id"] not in public_docs or key in seen:
            continue
        seen.add(key)
        cited.append(
            {
                "doc_id": hit["doc_id"],
                "printed_page": hit["printed_page"],
                "text": page_text(pages, hit["doc_id"], hit["pdf_page"])[:3500],
            }
        )
        if len(cited) >= 12:
            break
    user = json.dumps(
        {"field_ids": [spec["id"] for spec in specs_for(ipo_id)], "pages": cited},
        ensure_ascii=False,
    )
    payload = adapter.complete_json(REMOTE_SYSTEM, user)
    hits = bind_remote_fields(payload, pages, specs_for(ipo_id), public_docs)
    return hits, {
        "mode": adapter.kind,
        "label": adapter.label,
        "values_from": "remote",
        "remote_called": True,
        "pages_sent": len(cited),
        "fields_bound": len(hits),
    }


def _assemble(spec: dict, rule_hit: dict | None, llm_hit: dict | None, pages: dict, rule_values: dict, labels: dict) -> dict:
    left = None if not rule_hit else rule_hit["value"]
    right = None if not llm_hit else llm_hit["value"]
    agreed = left is not None and left == right
    display = left if left is not None else right
    primary = rule_hit or llm_hit
    arith_ok, arith_detail = arithmetic_check(spec.get("check"), spec["id"], display, rule_values)
    quote_results = []
    if rule_hit:
        quote_results.append(
            gate_quote(spec["kind"], rule_hit["value"], rule_hit["quote"], page_text(pages, rule_hit["doc_id"], rule_hit["pdf_page"]))
        )
    if llm_hit:
        quote_results.append(
            gate_quote(spec["kind"], llm_hit["value"], llm_hit["quote"], page_text(pages, llm_hit["doc_id"], llm_hit["pdf_page"]))
        )
    if quote_results and all(item["pass"] for item in quote_results):
        quote_gate = {"gate": "quote", "pass": True, "detail": "Quote sits on the cited page and the digits match."}
    elif not quote_results:
        quote_gate = {"gate": "quote", "pass": False, "detail": "No quote."}
    else:
        quote_gate = {"gate": "quote", "pass": False, "detail": " ".join(item["detail"] for item in quote_results if not item["pass"])}
    gates = score_gates(
        [
            gate_schema(spec["kind"], display, spec["unit"]),
            quote_gate,
            gate_arithmetic(arith_detail, arith_ok),
            gate_agreement(left, right),
            gate_plausibility(spec["kind"], display, spec.get("low"), spec.get("high")),
        ]
    )
    accepted = bool(agreed and all(gate["pass"] for gate in gates["gates"]))
    return {
        "id": spec["id"],
        "label": spec["id"].replace("_", " "),
        "value": display,
        "unit": spec["unit"],
        "period": spec["period"],
        "kind": spec["kind"],
        "origin": "extracted",
        "confidentiality": "PUBLIC",
        "accepted": accepted,
        "use": gates["use"] if accepted or gates["passed"] else "exception",
        "gates": gates["gates"],
        "passed": gates["passed"],
        "citation": _cite(labels, rule_hit or primary),
        "second": _cite(labels, llm_hit if rule_hit else None),
        "agreement": "agree" if agreed else ("disagree" if left is not None and right is not None else "missing"),
        "rule_value": left,
        "second_value": right,
    }


def _calc(item_id: str, label: str, value: str | None, formula: str, detail: str = "") -> dict[str, Any]:
    return {
        "id": item_id,
        "label": label,
        "value": value if value is not None else "N/A",
        "origin": "calculated",
        "confidentiality": "PUBLIC",
        "formula": formula,
        "detail": detail,
    }


def live_what_if(run: dict[str, Any], bid_cr: str) -> dict[str, Any]:
    book = run.get("book") or {}
    bid = D(bid_cr)
    if bid < 0:
        raise ValueError("Bid cannot be negative.")
    if not book.get("market_cap_verified") or not book.get("market_cap_cr") or not book.get("price_inr"):
        return {
            "bid_cr": show(bid),
            "status": "manual",
            "holding_status": "manual",
            "detail": "Market cap is unverified, so the bid is not tested.",
            "book_level": "RESTRICTED",
        }
    result = what_if(
        bid_cr=bid,
        market_cap_cr=D(book["market_cap_cr"]),
        industry_used_cr=D(book["industry_used_cr"]),
        industry_limit_cr=D(book["industry_limit_cr"]),
        holding_limit_pct=D(book["holding_limit_pct"]),
        issuer_used_cr=D(book["issuer_used_cr"]),
        issuer_limit_cr=D(book["issuer_limit_cr"]),
        annual_used_cr=D(book["annual_used_cr"]),
        annual_limit_cr=D(book["annual_limit_cr"]),
        cme_used_cr=D(book["cme_used_cr"]),
        cme_limit_cr=D(book["cme_limit_cr"]),
        price_inr=D(book["price_inr"]),
        stop_loss_pct=D(book["stop_loss_pct"]),
    )
    result["status"] = "scenario"
    result["detail"] = "Scenario only. This is not the booked bid, and it does not change a policy result."
    result["book_level"] = "RESTRICTED"
    return result


def run(ipo_id: str, *, scripted: bool = False, directory: Path | None = None) -> dict[str, Any]:
    wall = time.perf_counter()
    ensure_policy_pdfs()
    ipo = load_ipo(ipo_id)
    holdings = load_yaml(ROOT / ipo["holdings"])
    provider = StaticSnapshotProvider()
    anchor = provider.load(str(ROOT / ipo["anchor_snapshot"]))
    market = provider.load(str(ROOT / ipo["market_snapshot"]))
    if anchor.get("kind") == "none" or anchor.get("present_override") is False:
        anchor["present"] = False
    rulebook = load_rulebook(str(RULEBOOK))
    adapter = get_adapter()
    labels = {doc["id"]: doc.get("label") or doc["id"] for doc in ipo["documents"]}
    audit_raw: list[dict] = []
    stages: list[dict] = []

    def stage(name: str, label: str, started: float, detail: str) -> None:
        stages.append({"id": name, "label": label, "seconds": f"{time.perf_counter() - started:.2f}", "detail": detail})

    started = time.perf_counter()
    documents = []
    for doc in ipo["documents"]:
        path = ROOT / doc["path"]
        if not path.exists():
            raise FileNotFoundError(f"Missing filing {path}.")
        documents.append(
            {
                "id": doc["id"],
                "label": doc.get("label") or doc["id"],
                "path": doc["path"],
                "role": doc["role"],
                "rank": doc.get("rank"),
                "confidentiality": doc.get("confidentiality", "PUBLIC"),
                "ocr": bool(doc.get("ocr")),
                "source": doc.get("source", ""),
                "sha256": file_sha256(str(path)),
                "bytes": path.stat().st_size,
            }
        )
    audit_raw.append(_event("register", "Documents hashed. " + ", ".join(item["id"] for item in documents)))
    stage("register", "Register", started, f"{len(documents)} documents hashed")

    started = time.perf_counter()
    pages: dict[str, list] = {}
    ocr_report = {"confirmed": False, "note": "No scanned policy on this IPO."}
    for doc in documents:
        parsed = load_document_pages({**doc, "path": doc["path"], "ocr": doc["ocr"]})
        doc["pages"] = len(parsed)
        pages[doc["id"]] = parsed
        if doc["ocr"]:
            ocr_report = confirm_scan_text(parsed)
    text_blob = "\n".join(page.get("text") or "" for page in pages.get("policy_text") or [])
    text_floor = "2,000" in text_blob or "2000" in text_blob
    audit_raw.append(
        _event(
            "parse",
            f"Pages read. Policy scan OCR confirmed={ocr_report.get('confirmed')}. Text policy contains the 2,000 floor={text_floor}.",
        )
    )
    stage("parse", "Parse", started, "PDF text with page numbers. Scan sent through Tesseract.")

    started = time.perf_counter()
    public_docs = {doc["id"] for doc in documents if doc["confidentiality"] == "PUBLIC"}
    rule_hits = extract_reader(pages, ipo_id, "rule")
    llm_hits, llm_meta = second_reader(ipo_id, pages, rule_hits, adapter, public_docs)
    audit_raw.append(
        _event("extract", f"Rule reader {len(rule_hits)} fields. Second reader {len(llm_hits)} ({llm_meta.get('values_from')}).")
    )
    stage("extract", "Extract", started, llm_meta.get("label", ""))

    started = time.perf_counter()
    rule_values = values_of(rule_hits)
    fields = [
        _assemble(spec, rule_hits.get(spec["id"]), llm_hits.get(spec["id"]), pages, rule_values, labels)
        for spec in specs_for(ipo_id)
    ]
    by_id = {field["id"]: field for field in fields}
    usable = sum(1 for field in fields if field["accepted"])
    audit_raw.append(_event("verify", f"{usable} of {len(fields)} fields passed all five gates."))
    stage("verify", "Verify", started, f"{usable}/{len(fields)} usable")

    started = time.perf_counter()

    def num(field_id: str) -> Decimal | None:
        return _accepted_number(by_id, field_id)

    price = num("offer_price_inr")
    post = num("post_issue_shares")
    ofs = num("ofs_shares")
    employee = num("employee_reservation_shares")
    discount = num("employee_discount_inr")
    bridge = None
    if None not in (ofs, price, employee, discount):
        from saakshya.engine import offer_bridge

        bridge = offer_bridge(ofs, price, employee, discount)
    prospectus_amount = by_id.get("prospectus_ofs_amount_million")
    conflict = offer_size_conflict(
        bridge,
        None if not prospectus_amount or not prospectus_amount.get("accepted") else prospectus_amount["value"],
    )
    notes = portion_notes({field["id"]: field["value"] for field in fields if field.get("accepted") and field.get("value")})
    audit_raw.append(
        _event(
            "reconcile",
            "No offer-size conflict on this filing."
            if not conflict.get("applies")
            else "Gross at cap and net of the employee discount are both shown. auto_picked=false.",
        )
    )
    stage("reconcile", "Reconcile", started, "Source hierarchy does not auto-pick a different measure.")

    started = time.perf_counter()
    verified_cap = post is not None and price is not None
    mcap_unrounded = (post * price) / CRORE if verified_cap else None
    cap_display = market_cap(post, price)["cr"] if verified_cap else None
    calculated = []
    if bridge:
        calculated.append(_calc("gross_cr", "Gross offer at cap", bridge["gross_cr"], "shares × cap price / 10^7", f"Rs {bridge['gross_inr']}"))
        calculated.append(_calc("discount_cr", "Employee discount", bridge["discount_cr"], "employee shares × discount / 10^7", f"Rs {bridge['discount_inr']}"))
        calculated.append(_calc("net_cr", "Net of employee discount", bridge["net_cr"], "gross − employee discount", f"Rs {bridge['net_inr']}"))
    if verified_cap:
        calculated.append(_calc("market_cap_cr", "Post-issue market cap", cap_display, "post-issue shares × cap price / 10^7", f"Unrounded Rs {money(mcap_unrounded)} Cr"))
    pat26, pat25, pat24 = num("pat_fy26_million"), num("pat_fy25_million"), num("pat_fy24_million")
    nw26, nw25, nw24 = num("net_worth_fy26_million"), num("net_worth_fy25_million"), num("net_worth_fy24_million")
    if pat26 is not None and nw26 is not None and nw25 is not None:
        ratio = ronw(pat26, nw25, nw26)
        calculated.append(_calc("ronw_fy26", "RoNW FY26, average net worth", ratio.get("average_pct"), ratio["formula_average"]))
    if pat25 is not None and nw25 is not None and nw24 is not None:
        ratio = ronw(pat25, nw24, nw25)
        calculated.append(_calc("ronw_fy25", "RoNW FY25, average net worth", ratio.get("average_pct"), ratio["formula_average"]))
    if pat24 is not None and nw24 is not None:
        ratio = ronw(pat24, None, nw24)
        calculated.append(_calc("ronw_fy24_closing", "RoNW FY24, closing net worth", ratio.get("closing_pct"), ratio["formula_closing"], ratio.get("reason") or ""))
    ronw26, ronw25, ronw24 = num("ronw_fy26_pct"), num("ronw_fy25_pct"), num("ronw_fy24_pct")
    if None not in (ronw26, ronw25, ronw24):
        calculated.append(_calc("ronw_weighted", "Weighted RoNW", weighted_ronw([(ronw26, 3), (ronw25, 2), (ronw24, 1)]), "(FY26×3 + FY25×2 + FY24×1) / 6"))
    if nw26 is not None and post is not None:
        nav = nav_per_share(nw26, post)
        filing = by_id.get("nav_fy26", {}).get("value")
        calculated.append(_calc("nav", "NAV per share", nav["value"], nav["formula"], f"Filing prints {filing}." if filing else ""))
    eps = num("eps_diluted_fy26")
    if price is not None and eps is not None:
        pe = multiple(price, eps)
        calculated.append(_calc("pe", "P/E on diluted EPS", pe["value"], pe.get("formula") or "offer price / diluted EPS", pe.get("reason") or ""))
    rev26, rev25 = num("revenue_fy26_million"), num("revenue_fy25_million")
    if rev26 is not None and rev25 is not None:
        change = growth(rev26, rev25)
        calculated.append(_calc("revenue_growth", "Revenue growth FY26 vs FY25", change["pct"], change["formula"]))
    income = num("total_income_fy26_million")
    if pat26 is not None and income is not None:
        margin = pat_margin(pat26, income)
        calculated.append(_calc("pat_margin", "PAT margin FY26", margin["value"], margin.get("formula") or "PAT / total income", margin.get("reason") or ""))
    if price is not None:
        trigger = price * (Decimal(1) - D(_param(rulebook, "stop_loss", "below_pct", "5")) / Decimal(100))
        calculated.append(_calc("stop_loss", "Stop-loss trigger", show(trigger), "cap price × (1 − 5%)", "Conditional. Monitored after allotment."))

    interim = num("pat_q1_million")
    public_pct = num("public_shareholding_pre_pct")
    ctx = {
        "segment": ipo["segment"],
        "as_of": ipo["as_of"],
        "credit_rating": None,
        "rating_outlook": None,
        "market_cap_cr": mcap_unrounded,
        "market_cap_verified": verified_cap,
        "pat_by_year": {"FY2024": pat24, "FY2025": pat25, "FY2026": pat26},
        "interim_pat": interim,
        "free_float_pct": public_pct,
        "free_float_verified": public_pct is not None,
        "bid_cr": None,
        "price_inr": price,
        "industry_used_cr": D(holdings["industry_used_cr"]),
        "industry_limit_cr": D(holdings["industry_limit_cr"]),
        "issuer_used_cr": D(holdings["issuer_used_cr"]),
        "issuer_limit_cr": D(holdings["issuer_limit_cr"]),
        "annual_used_cr": D(holdings["annual_used_cr"]),
        "annual_limit_cr": D(holdings["annual_limit_cr"]),
        "cme_used_cr": D(holdings["cme_used_cr"]),
        "cme_limit_cr": D(holdings["cme_limit_cr"]),
        "net_worth_cr": D(holdings["net_worth_cr"]),
        "exposure_retrieved_at": holdings["retrieved_at"],
        "order_style": holdings.get("order_style"),
    }
    policy = []
    for item in evaluate_policy(rulebook, ctx):
        policy.append(
            {
                **item,
                "confidentiality": "PUBLIC" if item["id"] in PUBLIC_POLICY else "RESTRICTED",
                "observation": item.get("observation"),
            }
        )
    book = {
        "market_cap_cr": None if mcap_unrounded is None else money(mcap_unrounded),
        "market_cap_verified": verified_cap,
        "price_inr": None if price is None else money(price),
        "industry_used_cr": holdings["industry_used_cr"],
        "industry_limit_cr": holdings["industry_limit_cr"],
        "issuer_used_cr": holdings["issuer_used_cr"],
        "issuer_limit_cr": holdings["issuer_limit_cr"],
        "annual_used_cr": holdings["annual_used_cr"],
        "annual_limit_cr": holdings["annual_limit_cr"],
        "cme_used_cr": holdings["cme_used_cr"],
        "cme_limit_cr": holdings["cme_limit_cr"],
        "holding_limit_pct": _param(rulebook, "bank_holding", "max_pct", "1"),
        "stop_loss_pct": _param(rulebook, "stop_loss", "below_pct", "5"),
        "industry": holdings.get("industry"),
        "watermark": holdings.get("watermark"),
    }
    scenarios = []
    draft_run = {"book": book}
    for bid in ("0", "10", "15", "42"):
        row = live_what_if(draft_run, bid)
        row["bid_cr_input"] = bid
        row["note"] = "Illustrative scenario. Not the booked bid."
        scenarios.append(row)
    status_counts: dict[str, int] = {}
    for item in policy:
        status_counts[item["status"]] = status_counts.get(item["status"], 0) + 1
    audit_raw.append(_event("compute", "Policy counted by status: " + ", ".join(f"{key}={value}" for key, value in status_counts.items()) + ". Bid is unset."))
    stage("compute", "Compute", started, "Decimal engine and the YAML rulebook. Fail closed.")

    exceptions: list[dict[str, Any]] = []
    if conflict.get("applies"):
        exceptions.append(
            {
                "id": "offer_size",
                "category": "source_conflict",
                "severity": "hard",
                "title": "Offer size: gross at cap versus net of the employee discount",
                "detail": conflict["explanation"],
                "dismissable": False,
                "resolved": False,
                "confidentiality": "PUBLIC",
            }
        )
    for field in fields:
        if field["agreement"] == "disagree":
            exceptions.append(
                {
                    "id": f"disagree:{field['id']}",
                    "category": "extractor_disagreement",
                    "severity": "review",
                    "title": f"{field['label']} differs between the two readers",
                    "detail": f"Rule reader {field.get('rule_value')} versus second reader {field.get('second_value')}. Not used in a calculation.",
                    "dismissable": False,
                    "resolved": False,
                    "confidentiality": "PUBLIC",
                }
            )
        elif not field["accepted"]:
            failed = [gate["gate"] for gate in field["gates"] if not gate["pass"]]
            exceptions.append(
                {
                    "id": f"gate:{field['id']}",
                    "category": "gate_or_arithmetic" if "arithmetic" in failed or "quote" in failed else "missing_or_unverified",
                    "severity": "review",
                    "title": f"{field['label']} did not clear every gate",
                    "detail": "Failed: " + ", ".join(failed or ["missing"]) + ". Not used in a calculation.",
                    "dismissable": False,
                    "resolved": False,
                    "confidentiality": "PUBLIC",
                }
            )
    for item in policy:
        if item["status"] == "fail":
            exceptions.append(
                {
                    "id": f"policy:{item['id']}",
                    "category": "policy_breach",
                    "severity": "hard",
                    "title": f"{item['name']} failed",
                    "detail": item["detail"],
                    "dismissable": False,
                    "resolved": False,
                    "confidentiality": item["confidentiality"],
                }
            )
        elif item["status"] == "manual":
            exceptions.append(
                {
                    "id": f"manual:{item['id']}",
                    "category": "missing_or_unverified",
                    "severity": "review",
                    "title": f"{item['name']} is manual",
                    "detail": item["detail"],
                    "dismissable": False,
                    "resolved": False,
                    "confidentiality": item["confidentiality"],
                }
            )
    for unused in holdings.get("unused_snapshots") or []:
        exceptions.append(
            {
                "id": unused["id"],
                "category": "stale_or_rejected_data",
                "severity": "review",
                "title": f"Snapshot {unused['id']} was not used",
                "detail": unused["reason"],
                "dismissable": False,
                "resolved": False,
                "confidentiality": "RESTRICTED",
            }
        )
    for note in notes:
        exceptions.append(
            {
                **note,
                "dismissable": False,
                "resolved": False,
                "confidentiality": "PUBLIC",
            }
        )
    if documents and any(doc["ocr"] for doc in documents) and not ocr_report.get("confirmed"):
        exceptions.append(
            {
                "id": "policy_ocr",
                "category": "missing_or_unverified",
                "severity": "review",
                "title": "Scanned policy was not confirmed by OCR",
                "detail": "Clause 4.2 or the Rs 2,000 crore floor was not read from the scan. The pinned YAML was used. OCR does not override it.",
                "dismissable": False,
                "resolved": False,
                "confidentiality": "INTERNAL",
            }
        )
    forty_two = next(row for row in scenarios if row.get("bid_cr_input") == "42")
    if forty_two.get("holding_status") == "fail":
        exceptions.append(
            {
                "id": "scenario_42",
                "category": "policy_breach",
                "severity": "note",
                "title": "Scenario only: a Rs 42 Cr bid fails the holding test",
                "detail": (
                    f"Rs 42 Cr is {forty_two.get('holding_pct')}% of post-issue market cap. "
                    "The booked bid is unset, so the booked holding test stays manual. "
                    "This scenario is not a pass and it is not the decision."
                ),
                "dismissable": False,
                "resolved": False,
                "confidentiality": "PUBLIC",
            }
        )
    fifteen = next(row for row in scenarios if row.get("bid_cr_input") == "15")
    if fifteen.get("industry_status") == "fail":
        exceptions.append(
            {
                "id": "scenario_15",
                "category": "policy_breach",
                "severity": "note",
                "title": "Scenario only: Rs 15 Cr fails the sample industry limit",
                "detail": "Holding stays inside 1%. The sample industry book plus Rs 15 Cr exceeds the sample limit. Not the booked bid.",
                "dismissable": False,
                "resolved": False,
                "confidentiality": "RESTRICTED",
            }
        )

    def workbook_value(field_id: str) -> str | None:
        field = by_id.get(field_id)
        if not field or not field.get("accepted"):
            return None
        return field.get("value")

    citations = {}
    for key, field_id in {
        "ofs_shares": "ofs_shares",
        "offer_price_inr": "offer_price_inr",
        "employee_reservation_shares": "employee_reservation_shares",
        "employee_discount_inr": "employee_discount_inr",
        "post_issue_shares": "post_issue_shares",
        "revenue_fy26": "revenue_fy26_million",
        "revenue_fy25": "revenue_fy25_million",
        "revenue_fy24": "revenue_fy24_million",
        "revenue_q1": "revenue_q1_million",
        "pat_fy26": "pat_fy26_million",
        "pat_fy25": "pat_fy25_million",
        "pat_fy24": "pat_fy24_million",
        "pat_q1": "pat_q1_million",
        "total_income_fy26": "total_income_fy26_million",
    }.items():
        citation = (by_id.get(field_id) or {}).get("citation") or {}
        if citation.get("label"):
            citations[key] = citation["label"]

    variant_dir = directory or (OUTPUTS / ipo_id / ("reviewed" if scripted else "draft"))
    run_doc: dict[str, Any] = {
        "ipo_id": ipo_id,
        "name": (by_id.get("issuer_name") or {}).get("value") or ipo["name"],
        "segment": ipo["segment"],
        "template": ipo["template"],
        "as_of": ipo["as_of"],
        "variant": "reviewed" if scripted else "draft",
        "llm": llm_meta,
        "documents": documents,
        "stages": stages,
        "fields": fields,
        "calculated": calculated,
        "conflict": conflict,
        "policy": policy,
        "exceptions": exceptions,
        "scenarios": scenarios,
        "anchor": anchor,
        "market": {"provider": market.get("provider"), "live_feed": False, "note": market.get("note"), "kind": market.get("kind")},
        "book": book,
        "ocr_policy": {**ocr_report, "text_policy_has_2000_floor": text_floor},
        "review": {"decision": "pending", "maker": None, "checker": None, "hard_blocks": [], "scripted": scripted},
        "audit_raw": audit_raw,
        "workbook_inputs": {
            "ofs_shares": workbook_value("ofs_shares"),
            "price_inr": workbook_value("offer_price_inr"),
            "employee_shares": workbook_value("employee_reservation_shares"),
            "discount_inr": workbook_value("employee_discount_inr"),
            "post_issue_shares": workbook_value("post_issue_shares"),
            "revenue_fy26": workbook_value("revenue_fy26_million"),
            "revenue_fy25": workbook_value("revenue_fy25_million"),
            "revenue_fy24": workbook_value("revenue_fy24_million"),
            "revenue_q1": workbook_value("revenue_q1_million"),
            "pat_fy26": workbook_value("pat_fy26_million"),
            "pat_fy25": workbook_value("pat_fy25_million"),
            "pat_fy24": workbook_value("pat_fy24_million"),
            "pat_q1": workbook_value("pat_q1_million"),
            "total_income_fy26": workbook_value("total_income_fy26_million"),
            "industry_used_cr": holdings["industry_used_cr"],
            "industry_limit_cr": holdings["industry_limit_cr"],
            "citations": citations,
            "market_cap_ready": verified_cap,
            "offer_choice_cr": None,
            "offer_choice_label": None,
        },
    }
    rechain(run_doc)
    if scripted:
        if conflict.get("applies"):
            resolve_conflict(
                run_doc,
                choice="gross_at_cap",
                actor="A. Mehta",
                role="dcm",
                reason=(
                    "Gross at the cap keeps the employee discount visible as its own bridge. "
                    "14,000 shares times Rs 65 is the gap. The net figure stays on the working."
                ),
                actor_type="scripted_demo",
            )
        submit_working(run_doc, actor="A. Mehta", role="dcm", actor_type="scripted_demo")
        try:
            decide(
                run_doc,
                decision="approve",
                actor="R. Iyer",
                role="checker",
                reason=(
                    "The offer-size choice is recorded and no booked policy test is a fail. "
                    "Manual items, including the unset bid and any missing rating, stay open. They are not passes."
                ),
                actor_type="scripted_demo",
            )
        except Exception as exc:
            run_doc["audit_raw"].append(_event("approve_withheld", str(exc)))
            run_doc["review"]["decision"] = "pending"
            rechain(run_doc)
    run_doc["review"]["hard_blocks"] = hard_blocks(run_doc)

    started = time.perf_counter()
    # Publish once so the draft stage includes file writing.
    publish(run_doc, variant_dir)
    stage("draft", "Draft and review", started, "Excel, IC note, exception report, audit trail.")
    machine = sum((Decimal(item["seconds"]) for item in run_doc["stages"]), Decimal(0))
    # The last stage was appended after publish used the previous stage list.
    # Recompute and publish again so the saved run includes the draft timing.
    run_doc["machine_seconds"] = f"{machine:.2f}"
    midpoint = (MENTOR_BASELINE_HOURS[0] + MENTOR_BASELINE_HOURS[1]) / 2 * Decimal(60)
    assumed_review = Decimal(MENTOR_TARGET_MINUTES[1])
    assumed_total = assumed_review + (machine / Decimal(60))
    reduction = (Decimal(1) - assumed_total / midpoint) * Decimal(100)
    run_doc["productivity"] = {
        "mentor_baseline": "4–5 hours",
        "mentor_baseline_minutes_midpoint": "270",
        "target_minutes": "15–30",
        "machine_seconds": f"{machine:.2f}",
        "assumed_review_minutes": "30",
        "assumed_total_minutes": show(assumed_total),
        "assumed_reduction_percent": show(reduction),
        "note": (
            "Machine time is measured on this run. The 30 minute review is an assumption for a reviewer "
            "who already has this pack, not a timed human study. "
            "Compared with the 4.5 hour midpoint of the mentor-call baseline, that assumption is the reduction shown."
        ),
    }
    run_doc["wall_seconds"] = f"{time.perf_counter() - wall:.2f}"
    publish(run_doc, variant_dir)
    return run_doc
