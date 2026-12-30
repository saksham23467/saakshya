# Current features (29 December 2026)

**Live demo:** [http://saakshya.3.111.245.172.nip.io](http://saakshya.3.111.245.172.nip.io), with
Tonbo Imaging (`tonbo`), Tata Capital (`tatacapital`) and LG Electronics India
(`lgelectronics`). The hosted app runs on Amazon Lightsail; see
[deployment and rollback](deployment.md).

## IC note on the web

**IC note** (`/cases/<id>/note`) shows key-figure tiles, jump links and **17 section cards** in
AU Bank's order. It uses the same table builder as the Word and PDF downloads
(`backend/saakshya/render/note_layout.py`), so all three show the same sections and values.
**Show sources** reveals each row's sources; open a source to see the cited page beside the
note. Jump links place the section below the fixed case header. The note and the chat panel
scroll independently.

## Ask the IC note

The chat panel answers from the displayed IC note version that the signed-in user is allowed to
see. Users without DCM clearance get the masked note, and DCM-only values stay masked. Older
notes that cannot be rebuilt as tables fall back to their stored lines.

- **Model:** Amazon Bedrock only (`SAAKSHYA_CHAT_PROVIDER=bedrock`); the chatbot does not fall
  back to another provider. Each question has a server-side cost cap (default US$0.02), and every
  question is written to the audit log.
- **Factual answers:** the model must cite rows. Code checks that the cited rows exist and that
  every number in the answer appears in the cited rows. A failed check gets one retry; if that
  also fails, or the information is not in the note, the answer is "That is not in the IC note."
- **Questions about the note itself:** asking what is missing, not disclosed, blank, masked or
  under review lists the matching rows and cites them. Asking which sections are in the note
  lists its sections. If no rows match, the chatbot says so. These answers are computed directly,
  make no model call and work when Bedrock is unavailable. Committee decision and signature
  fields are described separately, because they are intentionally left for the committee.
- **Follow-ups:** the panel sends the last six conversation turns. Short follow-ups such as
  "yes", "tell me more", "which ones" and "and FY24?" are resolved against the previous question.
  Factual follow-ups pass the same grounding checks.

## Audit chain

The audit log is one hash chain across all cases, protected by SQLite triggers that reject
updates and deletes.

- **Re-anchor:** if an event's predecessor is missing but every remaining event still matches its
  own hash, an approver can document the break by appending an `audit.chain_reanchored` event
  with a reason (`POST /api/audit/reanchor`, with an optional dry run). Nothing already stored is
  changed, and the break remains listed as covered. A re-anchor is refused if any event was
  altered. The live chain was re-anchored by event #521.
- **Verify chain** (**Audit trail**) walks the whole chain and reports any break.
- **Tamper test** copies the database to a temporary file, removes the update guard in that copy,
  changes one event there and shows that verification detects the change. The copy is then
  deleted; the live audit log is not altered.

## Override, recalculate, compare and revert

A reviewer opens **Versions & sign-off → Reviewer override & revert** and enters the field,
period, new value, source document, page, quote, reviewer name and reason. The evidence must pass
the citation checks. The override is appended to the log; metrics and policy are recalculated and
a new output version is rendered without a model call. **Compare versions** shows the differences
in facts, metrics, rules and exceptions. **Revert**, also with a name and a reason, appends a
reversion and creates another new version. Earlier versions are kept.

## Policy status for each rule

**Policy & sizing** shows every rule as **PASS**, **FAIL**, **CONDITIONAL** or **MANUAL_REVIEW**.
The overall status is **MANUAL_REVIEW** if any rule needs manual review or a hard-block exception
is open; otherwise **FAIL** if any rule fails; otherwise **CONDITIONAL** if any rule is
conditional; otherwise **PASS**. An "if unblocked" status shows what the result would be after the
pending reviews and hard blocks are resolved. Uncertain rules stay in MANUAL_REVIEW until a
reviewer clears them. The app reports compliance and never recommends investing or not.

## IPO Working Excel

New workbooks have 14 sheets:

| # | Sheet | Contents |
|---|---|---|
| 1 | Cover & Summary | Dashboard and linked index |
| 2 | IPO Summary (AU) | AU Bank's IPO Summary layout |
| 3 | IPO Working (AU) | Cost of funds, pro-rata returns and lot rounding |
| 4 | Offer & Price Band | Lower and upper price-band sensitivity |
| 5 | Financial Analysis | Four periods of financial statements, working capital and ratios |
| 6 | Valuation & Peers | Issuer and peer multiples |
| 7 | Anchor Book | Anchor investors and category breakdown |
| 8 | Sellers, Board & Ops | Selling shareholders, directors and operations |
| 9 | Limits & Policy Tests | Policy tests as live formulas |
| 10 | Reconciliation | Live cross-sheet checks with PASS / FAIL / INFO results |
| 11 | Conflicts | Conflicting values |
| 12 | Exceptions | Exceptions and review sign-off columns |
| 13 | Extracted Data | Extracted facts used by the other sheets |
| 14 | Sources | Document, page and verbatim quote for each sourced value |

Calculations are live Excel formulas, checked by an independent recalculation. Formula guards
handle values that are not disclosed in the RHP.

## Compact IC note download

The Word and PDF IC note is a compact **9–10 pages** in AU Bank's 17-section order:
Memorandum, Executive Summary, Company & Industry Profile, Strengths, Limits, Current Exposure
Summary, Proposal, Compliance Status, Deviation, Regulatory Limits, Risks, Issue Details,
Financial Analysis, Valuation, Anchor Assessment, Recommendation, Sign-off.

Detailed tables are condensed and point to the relevant IPO Working sheet. Every field has a
value or an explicit statement, such as "Not disclosed in RHP"; only the committee's decision and
signature fields are left blank.

## Tonbo extraction accuracy

The answer keys are **AI-prepared and not human-verified**. These scores measure agreement with
those keys; they are not a human audit.

| Answer key | Correct |
|---|---|
| Baseline, `data/cases/tonbo/ground_truth.yaml` | **98.7% (150/152)** |
| Expanded, `data/eval_answer_keys/tonbo_expanded.yaml` (includes all expanded entries) | **96.9% (157/162)** |

On the baseline key, one result differs from the key (and is flagged for review) and one is
missed; no usable value differs. On the expanded key, four results differ, including one usable
peer-name list whose difference is the spelling of a company name, and one is missed.

Run from `backend/` against the storage that holds the live analysis:

```bash
saakshya eval extraction tonbo
saakshya eval extraction tonbo --gold ../data/eval_answer_keys/tonbo_expanded.yaml --include-unverified
```

The Evaluation scorecard and its proof tiles are hidden on the web for LG Electronics and Tata
Capital.

## Automated tests (29 December 2026)

| Suite | Result |
|---|---|
| Backend (pytest) | 1,580 passed, 14 failed, 4 skipped in the full run |
| Frontend (Vitest) | 126 passed in 30 files |
| Frontend production build | Type check and build passed |

Thirteen of the backend failures are known environment-specific failures in document ingestion,
the manifest, the new-IPO runner and OCR. The fourteenth, a settings test, failed because the test
environment had `SAAKSHYA_STORAGE_DIR` set; it passed when rerun without that variable. The
35 tests covering the IC note chatbot, including its meta questions and follow-ups, passed.

Run backend tests from `backend/` with `python -m pytest -q`; run frontend tests from
`frontend/` with `npm test`, and the type check and production build with `npm run build`.
