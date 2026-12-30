"""Policy status per rule and overall, mapped from the existing policy engine.

Rule statuses are the engine's own: PASS, FAIL, CONDITIONAL, MANUAL_REVIEW. The overall status
uses the same precedence as the engine's conclusion, with the brief's words:

- any MANUAL_REVIEW rule, or an open hard-block exception  -> MANUAL_REVIEW (engine: BLOCKED)
- else any FAIL                                          -> FAIL (engine: BREACH)
- else any CONDITIONAL                                   -> CONDITIONAL (engine: CLEAR)
- else                                                   -> PASS (engine: CLEAR)

"If unblocked" is the overall status once every MANUAL_REVIEW rule has been cleared by a
reviewer and every open hard block resolved: FAIL if any rule fails, else CONDITIONAL if any
rule is conditional, else PASS. Nothing is upgraded on uncertain input: a rule stays
MANUAL_REVIEW until a person clears it, and the current overall stays MANUAL_REVIEW meanwhile.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from saakshya.settings import Settings, get_settings

STATUSES = ("PASS", "FAIL", "CONDITIONAL", "MANUAL_REVIEW")


def _overall(statuses: list[str], hard_blocks: int = 0) -> str:
    if any(s == "MANUAL_REVIEW" for s in statuses) or hard_blocks:
        return "MANUAL_REVIEW"
    if any(s == "FAIL" for s in statuses):
        return "FAIL"
    if any(s == "CONDITIONAL" for s in statuses):
        return "CONDITIONAL"
    return "PASS"


def _if_unblocked(statuses: list[str]) -> str:
    rest = [s for s in statuses if s != "MANUAL_REVIEW"]
    return _overall(rest)


def summarise(results: list[dict], conclusion: str, hard_blocks: list[str]) -> dict:
    statuses = [r["status"] for r in results]
    unknown = sorted({s for s in statuses if s not in STATUSES})
    if unknown:  # fail closed on a status this mapping does not know
        statuses = ["MANUAL_REVIEW" if s in unknown else s for s in statuses]
    overall = _overall(statuses, len(hard_blocks))
    counts = {s: sum(1 for x in statuses if x == s) for s in STATUSES}
    return {
        "overall": overall,
        "if_unblocked": _if_unblocked(statuses),
        "engine_conclusion": conclusion,
        "counts": counts,
        "manual_review_rules": [r["rule_id"] for r in results if r["status"] == "MANUAL_REVIEW"],
        "failed_rules": [r["rule_id"] for r in results if r["status"] == "FAIL"],
        "conditional_rules": [r["rule_id"] for r in results if r["status"] == "CONDITIONAL"],
        "open_hard_blocks": hard_blocks,
        "unknown_statuses": unknown,
    }


def policy_status(
    session: Session, slug: str, *, clearance: str, settings: Settings | None = None
) -> dict:
    from saakshya.access import can_see, doc_tier, mask_analysis, mask_hidden_documents
    from saakshya.analyse.metrics import load_metrics
    from saakshya.pipeline.analyse_job import report_to_dict
    from saakshya.catalog import load_field_catalog
    from saakshya.models import Case, Document
    from saakshya.pipeline.analyse_job import latest_analysis, load_analysis
    from saakshya.policy.rules import load_policy_rules
    from sqlalchemy import select

    settings = settings or get_settings()
    case = session.scalar(select(Case).where(Case.slug == slug))
    if case is None:
        raise LookupError(f"unknown case {slug!r}")
    run = latest_analysis(session, slug)
    if run is None:
        raise LookupError(f"case {slug!r} has no analysis")
    cfg = settings.config_dir
    catalog = load_field_catalog(cfg / "field_catalog.yaml", cfg / "rhp_sections.yaml")
    specs = load_metrics(cfg / "metrics.yaml", catalog)
    hidden = frozenset(
        d.id
        for d in session.scalars(select(Document).where(Document.case_id == case.id))
        if not can_see(clearance, doc_tier(d))
    )
    analysis = mask_hidden_documents(
        mask_analysis(load_analysis(session, run.id), specs, clearance), hidden
    )
    rules = load_policy_rules(cfg / "policy_rules.yaml", settings.data_dir / "cases" / slug, cfg)
    by_id = {r.id: r for r in rules.rules}
    results = report_to_dict(analysis.policy)["results"]
    rows = []
    for r in results:
        rule = by_id.get(r["rule_id"])
        rows.append({
            "rule_id": r["rule_id"],
            "title": r["title"],
            "status": r["status"],
            "kind": rule.kind if rule else None,
            "clause": rule.policy_ref if rule else None,
            "clause_text": rule.clause_text if rule else None,
            "comparator": r["comparator"],
            "threshold": r["threshold"],
            "actual": r["measure_display"],
            "reasons": r["reasons"],
        })
    # An exception counts as open unless a dismissal is recorded for it.
    from saakshya.models import AnalysisException, ExceptionDismissal
    dismissed = set(session.scalars(
        select(ExceptionDismissal.exception_id)
        .join(AnalysisException, AnalysisException.id == ExceptionDismissal.exception_id)
        .where(AnalysisException.analysis_id == run.id)
    ))
    hard = [
        e.message for row_id, e in analysis.exceptions
        if e.hard_block and e.entity_id != "conclusion" and row_id not in dismissed
    ]
    summary = summarise(rows, run.conclusion, hard)
    versions = None
    from saakshya.review_versions import latest_version
    lv = latest_version(session, case.id)
    if lv is not None:
        versions = {"version": lv.version, "analysis_id": lv.analysis_id}
    return {
        "case": slug,
        "analysis_id": run.id,
        "latest_output": versions,
        "provisional": analysis.policy.provisional,
        **summary,
        "rules": rows,
    }
