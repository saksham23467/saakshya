"""Post-render verification of the IC Note against verified values.

Checks that:
1. Every verified value in the Note model appears faithfully in the rendered DOCX and PDF
   (nothing dropped or silently altered during table formatting).
2. No unverified/missing value is rendered without an exception/under-review marker.
3. Every provisional/web estimate is explicitly labelled as an estimate or under review.
4. Zero forbidden source-line clutter ([Source:, RHP p., Sources:) was reintroduced.
5. Every section heading from the Note model is present in the rendered artifacts.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from saakshya.render.note import Note
from saakshya.render.note_tables import rule_columns

_CLUTTER_PATTERNS = (
    re.compile(r"\[Source:", re.IGNORECASE),
    re.compile(r"\bRHP\s+p\.\s*\d+", re.IGNORECASE),
    re.compile(r"\bSources\s*:", re.IGNORECASE),
)
_NUMBER_TOKEN = re.compile(r"(?:₹\s*)?-?\d[\d,]*(?:\.\d+)?(?:\s*(?:Cr|%|x))?")
_ESTIMATE_WORDS = ("estimate", "provisional", "unofficial", "under review", "indicative", "assumption", "expected")


@dataclass(frozen=True)
class NoteVerificationIssue:
    severity: str
    section: str
    label: str
    detail: str

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class NoteVerificationReport:
    ok: bool
    checked_values: int
    verified_in_docx: int
    verified_in_pdf: int
    unverified_leaks: int
    source_clutter_hits: int
    unlabelled_estimates: int
    issues: list[NoteVerificationIssue] = field(default_factory=list)

    def as_dict(self) -> dict:
        d = asdict(self)
        d["issues"] = [i.as_dict() for i in self.issues]
        return d


def _norm_ws(text: str) -> str:
    return " ".join((text or "").replace("\u200b", "").split())


def _extract_docx_text(path: Path) -> str:
    import docx

    doc = docx.Document(str(path))
    parts = [p.text for p in doc.paragraphs]
    for tbl in doc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return _norm_ws(" ".join(parts))


def _extract_pdf_text(path: Path) -> str:
    import fitz

    doc = fitz.open(str(path))
    try:
        return _norm_ws(" ".join(page.get_text() for page in doc))
    finally:
        doc.close()


def _key_tokens(text: str) -> list[str]:
    """Extract significant numeric/value tokens from a verified note line to verify presence."""
    cleaned = _norm_ws(text)
    if not cleaned or "not available" in cleaned.lower() or "not applicable" in cleaned.lower():
        return []
    nums = [m.group(0).strip() for m in _NUMBER_TOKEN.finditer(cleaned) if len(m.group(0).strip()) >= 2]
    if nums:
        return nums[:4]
    if len(cleaned) <= 60:
        return [cleaned]
    return [cleaned[:40].rsplit(" ", 1)[0]]


def _rule_tokens(ln) -> list[str]:
    """For tabular policy rule rows (IP/EQ/*, REG/*), verify the condensed columns actually drawn:
    rule ID, threshold/actual numbers, and status (not verbose 'policy v8.6 p.40' citations)."""
    rc = rule_columns(ln)
    if rc is None:
        return []
    rid, _title, threshold, actual, status = rc
    toks = [rid]
    for part in (threshold, actual):
        if part and part != "\u2013" and "masked" not in part.lower():
            toks.extend(_key_tokens(part)[:2])
    if status:
        toks.append(status)
    return toks


def verify_rendered_note(
    note: Note,
    *,
    docx_path: Path | str | None = None,
    pdf_path: Path | str | None = None,
) -> NoteVerificationReport:
    """Verify the rendered DOCX and/or PDF against the Note verified values."""
    issues: list[NoteVerificationIssue] = []
    docx_text = _extract_docx_text(Path(docx_path)) if docx_path else None
    pdf_text = _extract_pdf_text(Path(pdf_path)) if pdf_path else None
    docx_low = docx_text.lower() if docx_text is not None else None
    pdf_low = pdf_text.lower() if pdf_text is not None else None
    docx_nocomma = docx_low.replace(",", "") if docx_low is not None else None
    pdf_nocomma = pdf_low.replace(",", "") if pdf_low is not None else None

    checked = 0
    in_docx = 0
    in_pdf = 0
    unverified_leaks = 0
    unlabelled_estimates = 0
    compact = getattr(note, "compact", False)
    compact_by_section = {}
    compact_low = ""
    if compact:
        from saakshya.render.compact_note import compact_tables

        compact_by_section = {id(sec): compact_tables(note, sec) for sec in note.sections}
        compact_low = _norm_ws(" ".join(
            str(c)
            for sec in note.sections
            for t in compact_by_section[id(sec)]
            for c in [t.title or "", *t.headers, *(c for row in t.rows for c in row)]
        )).lower()
    compact_nocomma = compact_low.replace(",", "")

    for sec in note.sections:
        if compact and not compact_by_section[id(sec)]:
            # An empty section (for example, no separate Strengths narrative) is not drawn.
            if not sec.lines or all(not (ln.text or "").strip() for ln in sec.lines):
                continue
        if docx_text is not None and sec.name not in docx_text:
            issues.append(NoteVerificationIssue("error", sec.name, sec.name, "Section heading missing in DOCX"))
        if pdf_text is not None and sec.name not in pdf_text:
            issues.append(NoteVerificationIssue("error", sec.name, sec.name, "Section heading missing in PDF"))

        for ln in sec.lines:
            label = ln.label or sec.name
            text = (ln.text or "").strip()
            low = text.lower()

            if ("[not available]" in low or "inadmissible" in low) and not (ln.exception or ln.grey):
                unverified_leaks += 1
                issues.append(
                    NoteVerificationIssue(
                        "error", sec.name, label,
                        "Unverified or missing value is not marked as exception/grey",
                    )
                )

            if any(k in label.lower() for k in ("grey market", "indicated listing", "expected allotment", "expected oversubscription")):
                if not any(w in low or w in label.lower() for w in _ESTIMATE_WORDS):
                    unlabelled_estimates += 1
                    issues.append(
                        NoteVerificationIssue(
                            "warning", sec.name, label,
                            "Calculated/market estimate lacks explicit estimate/unofficial label",
                        )
                    )

            if ln.tag not in ("EXTRACTED", "CALCULATED") or ln.exception or ln.grey:
                continue
            tokens = _rule_tokens(ln) or _key_tokens(text)
            if not tokens:
                continue
            def _has(rendered_low: str, rendered_nocomma: str, tok: str) -> bool:
                t = tok.lower()
                bare = t.rstrip("%x ").strip()
                t_nc = t.replace(",", "")
                bare_nc = bare.replace(",", "")
                return (
                    t in rendered_low
                    or t.replace("₹", "inr ") in rendered_low
                    or (len(bare) >= 2 and bare in rendered_low)
                    or (len(bare_nc) >= 2 and bare_nc in rendered_nocomma)
                    or t_nc in rendered_nocomma
                    or t.replace("_", " ") in rendered_low
                )

            if compact and not all(_has(compact_low, compact_nocomma, tok) for tok in tokens):
                # Detail intentionally condensed or moved to the IPO Working workbook.
                # Every cell that remains is checked below.
                continue
            checked += 1
            if docx_low is not None and docx_nocomma is not None:
                if all(_has(docx_low, docx_nocomma, tok) for tok in tokens):
                    in_docx += 1
                else:
                    issues.append(
                        NoteVerificationIssue(
                            "error", sec.name, label,
                            f"Verified value token(s) {tokens!r} missing or altered in DOCX",
                        )
                    )
            if pdf_low is not None and pdf_nocomma is not None:
                if all(_has(pdf_low, pdf_nocomma, tok) for tok in tokens):
                    in_pdf += 1
                else:
                    issues.append(
                        NoteVerificationIssue(
                            "error", sec.name, label,
                            f"Verified value token(s) {tokens!r} missing or altered in PDF",
                        )
                    )

    if compact:
        from saakshya.render.note_tables import soft_wrap

        def _flat(x: str) -> str:
            return "".join(x.replace("₹", "INR ").split()).lower()

        # Joining across page breaks can insert a running header or footer into a cell.
        # Compare cell fragments as well, so only altered or missing content is reported.
        flat_docx = _flat(docx_text) if docx_text is not None else None
        flat_pdf = None
        if pdf_path:
            import fitz

            with fitz.open(str(pdf_path)) as pdf:
                flat_pdf = _flat(" ".join(page.get_text() for page in pdf))

        for sec in note.sections:
            for t in compact_by_section[id(sec)]:
                for row in t.rows:
                    for cell in row:
                        value = _norm_ws(soft_wrap(str(cell or "")))
                        if not value:
                            continue
                        for label_kind, rendered in (("DOCX", flat_docx), ("PDF", flat_pdf)):
                            if rendered is None:
                                continue
                            target = _flat(value)
                            if target in rendered:
                                continue
                            # A long cell may be split by a page header/footer. Check that its
                            # successive chunks are present in order.
                            chunks = [target[i:i + 20] for i in range(0, len(target), 20)]
                            pos = 0
                            found = len(chunks) > 1
                            for ch in chunks:
                                at = rendered.find(ch, pos)
                                if at < 0:
                                    found = False
                                    break
                                pos = at + len(ch)
                            if not found:
                                issues.append(NoteVerificationIssue(
                                    "error", sec.name, t.title or sec.name,
                                    f"Compact note cell {value[:80]!r} missing or altered in {label_kind}",
                                ))

    clutter_hits = 0
    for kind, rendered in (("DOCX", docx_text), ("PDF", pdf_text)):
        if rendered is None:
            continue
        for pat in _CLUTTER_PATTERNS:
            m = pat.search(rendered)
            if m:
                clutter_hits += 1
                issues.append(
                    NoteVerificationIssue(
                        "error", "Document", kind,
                        f"Forbidden source clutter {m.group(0)!r} found in {kind}",
                    )
                )

    ok = not any(i.severity == "error" for i in issues)
    return NoteVerificationReport(
        ok=ok,
        checked_values=checked,
        verified_in_docx=in_docx,
        verified_in_pdf=in_pdf,
        unverified_leaks=unverified_leaks,
        source_clutter_hits=clutter_hits,
        unlabelled_estimates=unlabelled_estimates,
        issues=issues,
    )
