"""IC note sections. Every section is filled. N/A is written out. Nothing says 'invest'."""

from __future__ import annotations

from typing import Any


def _line(tag: str, text: str, cite: str | None = None, level: str = "PUBLIC") -> dict[str, str | None]:
    return {"tag": tag, "text": text, "cite": cite, "level": level}


def _fields(run: dict[str, Any]) -> dict[str, dict]:
    return {item["id"]: item for item in run.get("fields") or []}


def _calc(run: dict[str, Any]) -> dict[str, dict]:
    return {item["id"]: item for item in run.get("calculated") or []}


def _val(fields: dict[str, dict], field_id: str) -> str:
    field = fields.get(field_id)
    if not field or field.get("value") in (None, ""):
        return "N/A"
    return str(field["value"])


def _cite(fields: dict[str, dict], field_id: str) -> str | None:
    field = fields.get(field_id) or {}
    citation = field.get("citation") or {}
    return citation.get("label")


def _policy(run: dict[str, Any]) -> dict[str, dict]:
    return {item["id"]: item for item in run.get("policy") or []}


def build_sections(run: dict[str, Any]) -> list[dict[str, Any]]:
    fields = _fields(run)
    calc = _calc(run)
    policy = _policy(run)
    conflict = run.get("conflict") or {}
    anchor = run.get("anchor") or {}
    review = run.get("review") or {}
    name = _val(fields, "issuer_name")
    if name == "N/A":
        name = run.get("name") or run["ipo_id"]

    decision = [
        _line(
            "Narrative",
            "The committee is asked whether to place a book bid, and at what size. "
            "This draft does not recommend a bid, a size, or an investment. "
            "Anchor participation is out of scope: the bank does not bid as an anchor because of the lock-in. "
            "Anchor information is a signal only.",
        ),
        _line(
            "Narrative",
            "Offline mode fills this prose from extracted facts. No model was asked to write it and no model did the arithmetic.",
        ),
    ]

    issuer = [
        _line("Extracted", f"Issuer: {name}.", _cite(fields, "issuer_name")),
        _line("Extracted", f"CIN: {_val(fields, 'cin')}.", _cite(fields, "cin")),
        _line("Extracted", f"Promoters: {_val(fields, 'promoters')}.", _cite(fields, "promoters")),
        _line("Extracted", f"Registered office: {_val(fields, 'registered_office')}.", _cite(fields, "registered_office")),
        _line("Extracted", f"Lead managers: {_val(fields, 'lead_managers')}.", _cite(fields, "lead_managers")),
        _line("Extracted", f"Registrar: {_val(fields, 'registrar')}.", _cite(fields, "registrar")),
        _line("Extracted", f"Eligibility: Regulation {_val(fields, 'eligibility_regulation')}.", _cite(fields, "eligibility_regulation")),
        _line("Extracted", f"Listing: {_val(fields, 'listing_exchanges')}. Segment: {run.get('segment', 'N/A')}.", _cite(fields, "listing_exchanges")),
        _line("Extracted", f"Platform: {_val(fields, 'segment_platform')}.", _cite(fields, "segment_platform")),
    ]

    offer_lines = [
        _line("Extracted", f"Offer type: {_val(fields, 'offer_type')}. Fresh issue: {_val(fields, 'fresh_issue')}.", _cite(fields, "offer_type")),
        _line("Extracted", f"OFS shares: {_val(fields, 'ofs_shares')}.", _cite(fields, "ofs_shares")),
        _line("Extracted", f"Fresh-issue shares: {_val(fields, 'fresh_issue_shares')}. Amount: {_val(fields, 'fresh_issue_amount')}.", _cite(fields, "fresh_issue_shares")),
        _line("Extracted", f"RHP rupee amount: {_val(fields, 'rhp_ofs_amount')}.", _cite(fields, "rhp_ofs_amount")),
        _line("Extracted", f"Cap price Rs {_val(fields, 'offer_price_inr')} (floor Rs {_val(fields, 'price_band_floor_inr')}, cap Rs {_val(fields, 'price_band_cap_inr')}). Bid lot {_val(fields, 'bid_lot')}.", _cite(fields, "offer_price_inr")),
        _line("Extracted", f"Employee reservation {_val(fields, 'employee_reservation_shares')} shares, discount Rs {_val(fields, 'employee_discount_inr')}.", _cite(fields, "employee_reservation_shares")),
        _line("Extracted", f"Prospectus OFS aggregate Rs {_val(fields, 'prospectus_ofs_amount_million')} million.", _cite(fields, "prospectus_ofs_amount_million")),
        _line("Extracted", f"Proceeds to the issuer: {_val(fields, 'proceeds_to_issuer')}.", _cite(fields, "proceeds_to_issuer")),
        _line("Calculated", f"Gross at cap: Rs {(calc.get('gross_cr') or {}).get('value', 'N/A')} Cr. Formula: {(calc.get('gross_cr') or {}).get('formula', 'shares × cap price')}."),
        _line("Calculated", f"Employee discount: Rs {(calc.get('discount_cr') or {}).get('value', 'N/A')} Cr."),
        _line("Calculated", f"Net of that discount: Rs {(calc.get('net_cr') or {}).get('value', 'N/A')} Cr."),
    ]
    if conflict.get("applies"):
        if conflict.get("open"):
            offer_lines.append(
                _line(
                    "Narrative",
                    "Offer size in rupees is blocked. The gross and the net are both on the page. "
                    "A reviewer has to choose. Nothing was auto-picked. " + conflict.get("explanation", ""),
                )
            )
        else:
            offer_lines.append(
                _line(
                    "Narrative",
                    f"Reviewer {conflict.get('actor')} chose {conflict.get('choice_label')} "
                    f"(Rs {conflict.get('choice_cr')} Cr). The other figure stays in the working. "
                    f"Reason: {conflict.get('reason')}",
                )
            )
    else:
        offer_lines.append(_line("Narrative", "N/A — this filing has no gross-versus-net offer-size conflict."))

    financial = [
        _line("Extracted", f"Revenue Rs million, FY24 / FY25 / FY26 / Q1: {_val(fields, 'revenue_fy24_million')} / {_val(fields, 'revenue_fy25_million')} / {_val(fields, 'revenue_fy26_million')} / {_val(fields, 'revenue_q1_million')}.", _cite(fields, "revenue_fy26_million")),
        _line("Extracted", f"Total income FY26: Rs {_val(fields, 'total_income_fy26_million')} million.", _cite(fields, "total_income_fy26_million")),
        _line("Extracted", f"PAT Rs million, FY24 / FY25 / FY26 / Q1: {_val(fields, 'pat_fy24_million')} / {_val(fields, 'pat_fy25_million')} / {_val(fields, 'pat_fy26_million')} / {_val(fields, 'pat_q1_million')}.", _cite(fields, "pat_fy26_million")),
        _line("Extracted", f"Diluted EPS FY26: Rs {_val(fields, 'eps_diluted_fy26')}.", _cite(fields, "eps_diluted_fy26")),
        _line("Extracted", f"Net worth Rs million, FY24 / FY25 / FY26: {_val(fields, 'net_worth_fy24_million')} / {_val(fields, 'net_worth_fy25_million')} / {_val(fields, 'net_worth_fy26_million')}.", _cite(fields, "net_worth_fy26_million")),
        _line("Extracted", f"RoNW reported, FY24 / FY25 / FY26 / weighted: {_val(fields, 'ronw_fy24_pct')} / {_val(fields, 'ronw_fy25_pct')} / {_val(fields, 'ronw_fy26_pct')} / {_val(fields, 'ronw_weighted_pct')} percent.", _cite(fields, "ronw_fy26_pct")),
        _line("Narrative", "N/A — a full-year P&L is not in the extract for this filing.") if _val(fields, "pat_fy26_million") == "N/A" else _line("Narrative", "Three full years are in the extract. The stub period is shown separately and is not annualised."),
    ]

    valuation = [
        _line("Calculated", f"Post-issue market cap: Rs {(calc.get('market_cap_cr') or {}).get('value', 'N/A')} Cr. {(calc.get('market_cap_cr') or {}).get('detail', '')}"),
        _line("Calculated", f"P/E on diluted EPS: {(calc.get('pe') or {}).get('value', 'N/A')}. {(calc.get('pe') or {}).get('detail', '')}"),
        _line("Calculated", f"NAV recomputed: Rs {(calc.get('nav') or {}).get('value', 'N/A')}. Extracted NAV: Rs {_val(fields, 'nav_fy26')}. {(calc.get('nav') or {}).get('detail', '')}", _cite(fields, "nav_fy26")),
        _line("Calculated", f"RoNW FY26 recomputed on average net worth: {(calc.get('ronw_fy26') or {}).get('value', 'N/A')}. {(calc.get('ronw_fy26') or {}).get('detail', '')}"),
        _line("Calculated", f"RoNW FY24: the filing's average is {_val(fields, 'ronw_fy24_pct')} percent. Closing-method recomputation is {(calc.get('ronw_fy24_closing') or {}).get('value', 'N/A')} percent. {(calc.get('ronw_fy24_closing') or {}).get('detail', 'Opening net worth was not extracted, so the average is not recomputed.')}"),
        _line("Calculated", f"Revenue growth FY26 vs FY25: {(calc.get('revenue_growth') or {}).get('value', 'N/A')} percent."),
        _line("Calculated", f"PAT margin FY26 (PAT / total income): {(calc.get('pat_margin') or {}).get('value', 'N/A')} percent."),
        _line("Calculated", f"Stop-loss trigger: Rs {(calc.get('stop_loss') or {}).get('value', 'N/A')}. Status: conditional, monitored after allotment."),
    ]

    if anchor.get("present"):
        anchor_lines = [
            _line(
                "Narrative",
                f"{anchor['investors']} anchor investors filed {anchor['forms']} application forms. "
                f"{anchor['mf_houses']} domestic mutual-fund houses came through {anchor['mf_schemes']} schemes, "
                f"and {anchor['insurers']} life insurers or pension funds through {anchor['insurer_schemes']} schemes. "
                f"They applied for {anchor['applied_shares']} shares and were allotted {anchor['allotted_shares']} "
                f"at Rs {anchor['price_inr']}, {anchor['qib_percent']} of the QIB portion. "
                f"The offer drew {anchor['applications']} applications and was subscribed {anchor['subscription_times']} times.",
            ),
            _line(
                "Narrative",
                "FPI participation is not disclosed in the snapshot, so reputation is not assessed name by name. "
                "Quality here is category and size: mutual funds and insurers or pension funds, and the rupee size of the book. "
                "The bank does not bid as an anchor. This is a signal only.",
            ),
            _line("Extracted", f"Lock-in: {_val(fields, 'anchor_lock_long_days')} days and {_val(fields, 'anchor_lock_short_days')} days from allotment.", _cite(fields, "anchor_lock_long_days")),
            _line("Narrative", f"Dates in the snapshot: anchor bid {anchor.get('anchor_bid')}, offer {anchor.get('offer_open')} to {anchor.get('offer_close')}, basis on record {anchor.get('basis_on_record')}. Source: {anchor.get('source_label')} (static file, not a live pull)."),
        ]
    else:
        anchor_lines = [
            _line("Narrative", "N/A — no anchor allotment is attached. At DRHP stage there is no anchor book to assess. This is not left blank."),
            _line("Extracted", f"Lock-in language, if the filing has it: {_val(fields, 'anchor_lock_long_days')} / {_val(fields, 'anchor_lock_short_days')} days.", _cite(fields, "anchor_lock_long_days")),
        ]

    share = [
        _line("Extracted", f"Promoter shares {_val(fields, 'promoter_shares_pre')} ({_val(fields, 'promoter_shareholding_pre_pct')}%).", _cite(fields, "promoter_shareholding_pre_pct")),
        _line("Extracted", f"Public shares {_val(fields, 'public_shares_pre')} ({_val(fields, 'public_shareholding_pre_pct')}%).", _cite(fields, "public_shareholding_pre_pct")),
        _line("Extracted", f"Post-issue shares: {_val(fields, 'post_issue_shares')}.", _cite(fields, "post_issue_shares")),
        _line("Narrative", f"Free-float test: {(policy.get('free_float') or {}).get('status', 'N/A')}. {(policy.get('free_float') or {}).get('detail', 'Shareholding was not verified.')}"),
    ]

    policy_lines = []
    for item in run.get("policy") or []:
        extra = f" {item['observation']}" if item.get("observation") else ""
        policy_lines.append(
            _line(
                "Calculated",
                f"Clause {item.get('clause')}: {item['name']} — {item['status']}. {item['detail']}{extra}",
                level=item.get("confidentiality") or "INTERNAL",
            )
        )
    if not policy_lines:
        policy_lines.append(_line("Narrative", "N/A — policy engine returned no rows.", level="INTERNAL"))
    policy_lines.append(
        _line(
            "Narrative",
            "The RBI row is an illustrative percent of net worth. It is not legal advice and it is not the current Master Direction. "
            "Thresholds are the YAML rulebook. A missing or stale input is manual or a fail, never a pass.",
            level="INTERNAL",
        )
    )

    counts: dict[str, int] = {}
    for item in run.get("exceptions") or []:
        counts[item["category"]] = counts.get(item["category"], 0) + 1
    exception_lines = [
        _line("Narrative", "Six categories: source conflict, extractor disagreement, policy breach, missing or unverified, stale or rejected data, gate or arithmetic."),
    ]
    for category in (
        "source_conflict",
        "extractor_disagreement",
        "policy_breach",
        "missing_or_unverified",
        "stale_or_rejected_data",
        "gate_or_arithmetic",
    ):
        rows = [item for item in run.get("exceptions") or [] if item["category"] == category]
        if not rows:
            exception_lines.append(_line("Narrative", f"{category}: none."))
            continue
        for item in rows:
            state = "resolved" if item.get("resolved") else item["severity"]
            exception_lines.append(
                _line("Narrative", f"{category} ({state}): {item['title']}. {item['detail']}", level=item.get("confidentiality") or "PUBLIC")
            )
    blocks = review.get("hard_blocks") or []
    exception_lines.append(
        _line("Narrative", "Hard blocks: " + ("; ".join(blocks) if blocks else "none. Manual items stay listed and are not a pass."))
    )

    maker = review.get("maker") or {}
    checker = review.get("checker") or {}
    signoff = [
        _line("Narrative", f"Decision: {review.get('decision', 'pending')}."),
        _line(
            "Narrative",
            "Maker: "
            + (f"{maker.get('name')} ({maker.get('role')}, {maker.get('actor_type')}). {maker.get('reason', '')}" if maker else "N/A — not yet submitted."),
        ),
        _line(
            "Narrative",
            "Checker: "
            + (
                f"{checker.get('name')} ({checker.get('role')}, {checker.get('actor_type')}). {checker.get('decision')}. {checker.get('reason')}"
                if checker
                else "N/A — not yet decided. The maker cannot be the checker."
            ),
        ),
        _line(
            "Narrative",
            "Where the actors are marked scripted_demo, they are a recorded walkthrough of the control, not a human committee.",
        ),
        _line("Narrative", f"Audit events: {len(run.get('audit') or [])}. Tip hash: {(run.get('audit') or [{}])[-1].get('hash', 'N/A')}."),
    ]

    sections = [
        {"id": "decision", "title": "1. Decision requested", "lines": decision},
        {"id": "issuer", "title": "2. Issuer", "lines": issuer},
        {"id": "offer", "title": "3. Offer structure", "lines": offer_lines},
        {"id": "financials", "title": "4. Financial track record", "lines": financial},
        {"id": "valuation", "title": "5. Valuation working", "lines": valuation},
        {"id": "anchor", "title": "6. Anchor quality", "lines": anchor_lines},
        {"id": "shareholding", "title": "7. Shareholding and free float", "lines": share},
        {"id": "policy", "title": "8. Policy and RBI", "lines": policy_lines},
        {"id": "exceptions", "title": "9. Exceptions", "lines": exception_lines},
        {"id": "signoff", "title": "10. Maker-checker sign-off", "lines": signoff},
    ]
    return sections


def completeness(sections: list[dict[str, Any]]) -> dict[str, Any]:
    filled = 0
    for section in sections:
        texts = [str(line["text"]).strip() for line in section["lines"]]
        if texts and all(texts):
            filled += 1
    total = len(sections)
    ratio = (filled / total) if total else 0
    return {"sections": total, "filled": filled, "ratio": f"{ratio:.2f}"}
