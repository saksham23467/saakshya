# Saakshya demo script

Start with the live demo below for the hosted app. The earlier local replay demo follows it.

## Live demo

Open [http://saakshya.3.111.245.172.nip.io](http://saakshya.3.111.245.172.nip.io) and select
**Tonbo Imaging**. Use `asha.analyst` or `vikram.reviewer`; overrides need a reviewer.
Sign-in details are provided separately. About 7–8 minutes.

| Step | Do | See |
|---|---|---|
| 1. Web IC note (1:30) | Open **IC note**, use the jump links, and turn on **Show sources** | Key-figure tiles and 17 section cards; opening a source shows the cited page |
| 2. Ask the IC note (1:30) | Ask "what all things are missing", then reply "yes". Ask one factual question, such as "Who are the promoters?" | The first two are answered directly from the note with citations. The factual answer comes from Amazon Bedrock and cites its rows |
| 3. Downloads (1:00) | Download the IC note and open the IPO Working workbook | A compact 9–10 page note in AU Bank's section order; 14 Excel sheets with live formulas, **Sources** (document, page, quote) and **Reconciliation** |
| 4. Policy (0:45) | Open **Policy & sizing** | PASS, FAIL, CONDITIONAL or MANUAL_REVIEW for each rule, and the overall status |
| 5. Correction (1:45) | In **Versions & sign-off → Reviewer override & revert**, override a field with a supporting page and quote. Use **Compare versions**, then **Revert** | A new recalculated version, the differences, and another new version after reverting. Do this on a demo case only: it saves real versions |
| 6. Audit (0:45) | Open **Audit trail**, click **Verify chain**, then **Tamper test** | The documented re-anchor, a verified chain, and detection of a change made only to a temporary copy |
| 7. Accuracy (0:45) | Report the extraction evaluation results | 98.7% (150/152) on the baseline answer key; the expanded key gives 96.9% (157/162). Say that the answer keys are AI-prepared and not human-verified |

Close with: "Every number in the IC note carries its evidence. Decision support, never decision
making." Details: [current features](current-features.md). Deployment and rollback:
[deployment guide](deployment.md).

---

## Earlier local replay demo

The following steps and screenshots describe the earlier local Docker Compose demo and its
recorded replay results. The live steps above take precedence for the hosted app.

### Before you start

1. `docker compose up --build` from the repo root (first start seeds both cases, about 3.5
   minutes with warm image caches). Or run `scripts/demo.ps1`, which waits and prints the logins.
2. Open http://localhost:8080. Use a **fresh** stack for a clean run: the review loop writes an
   override, a new version and approvals. Reset with `docker compose down -v`.
3. Sign in as `meera.approver`, `kabir.approver` or `nina.viewer` using the sign-in details from
   the demo owner (all five roles are in the [README](../README.md#demo-logins)).

Version numbers: a fresh Docker stack starts each case at **v1**, so the regenerate below makes
**v2**. The screenshots were captured on a working copy that already had v1–v3, so they show v4.

| # | Beat | Time |
|---|---|---|
| 1 | Hook | 0:30 |
| 2 | Ingest: the document registry | 0:40 |
| 3 | Fields: a number and its evidence | 0:50 |
| 4 | Conflict, then a correction | 0:50 |
| 5 | Policy: MANUAL_REVIEW → BLOCKED, and the what-if | 1:00 |
| 6 | IC Note and the Excel Working | 0:50 |
| 7 | Review loop: regenerate, diff, maker-checker, approve, audit | 1:20 |
| 8 | Scorecard on both cases, and the viewer's masked view | 0:45 |
| 9 | Close | 0:15 |

---

## 1. Hook (0:30)

- **Say:** "A 554-page prospectus becomes a first-draft IC note and Excel working, and every
  number in it is proven against its page." Live, a full local-model run on Tonbo takes about
  28 minutes; the demo replays the recorded run, so the pipeline finishes in about 11 seconds.
- **Do:** sign in as `meera.approver` → the case list → **Tonbo Imaging India Limited**.
- **See:** two cases (Tonbo, mainboard; Govindah Nutrition, BSE SME). The yellow
  "SYNTHETIC – FOR PROTOTYPE" band: the policy and exposure data are fictional.
- Screens: [01-login](demo-screens/01-login.png), [02-cases](demo-screens/02-cases.png).

## 2. Ingest (0:40)

- **Do:** tab **Documents**.
- **See:** each document with its source rank, confidentiality tier, SHA-256, ingestion and
  retrieval times, page and scanned-page counts, and parse status. The investment policy extract
  is an image-only scan (marked Synthetic), read by two OCR engines. The two Chittorgarh
  snapshots were retrieved after the case's as-of time (14 Oct 2026, 18:00 IST, in the header),
  so the engine treats them as **inadmissible** evidence.
- **Say:** "Public files may go to a cloud model; internal ones never leave the machine. That is
  enforced in code and fails closed."
- No screenshot in the captured set; this tab is static.

## 3. Fields (0:50)

- **Do:** tab **Fields** → type `financial.pat` in "Filter by name" → row **FY2026**.
- **See:** the value, its unit and period, the five gates with ✓ / ✗ / n/a and a reason each,
  and on the right the RHP page with the quoted line highlighted.
- **Say:** "Confidence is the number of checks passed, never the model's opinion. Five of five
  is usable; four goes to a person; three or fewer is an exception."
- Screen: [04-fields-pat-highlight](demo-screens/04-fields-pat-highlight.png). The first open
  of the 554-page PDF takes about 3 seconds.

## 4. Conflict, then a correction (0:50)

- **Do:** tab **Conflicts**.
- **See:** the Conflicts tab. There is still **no fabricated cross-document field conflict**.
  The source conflict to show is the synthetic CME statement: its direct capital-market
  exposure (₹1,246.75 crore) is above its overall exposure (₹960 crore). That mirrors a real
  inconsistency in the bank's data. The field-level resolver (side-by-side candidates, a
  required rationale, audited) stays covered by tests.
- **Do instead, the correction flow:** **Fields** → filter `top_customer` → row **FY2026**.
  It shows **77.83** in **Review**.
- **Say:** "77.83 is the FY2026 percentage on RHP page 29. The June quarter on the same row is
  98.17. The figure stays in review because the row label wraps, so the column check cannot
  confirm it on its own. A reviewer confirms it against the page."
- **Do:** **Correct** → Value `77.83`; Document RHP, Page `29`; Quote from the page
  `Top 10 customers 353.48 98.17 2,822.25 77.83`; Reason (required), e.g. "Confirmed: FY2026
  top-10 customer share is 77.83 on RHP p.29; 98.17 is the June 2026 quarter." → **Save correction**.
- **See:** "Regenerate to apply corrections". The original candidate is untouched; the
  correction is a new append-only row plus an audit event. A quote that is not on the page, a
  value not in the quote, or a blank reason is refused with nothing written.
- Screens: [05-conflicts](demo-screens/05-conflicts.png),
  [06-correction-dialog](demo-screens/06-correction-dialog.png),
  [07-correction-saved](demo-screens/07-correction-saved.png).
- Note: the automated capture (`npm run capture`) re-enters the existing value with its own
  quote, because it only exercises the mechanics.

## 5. Policy (1:00)

- **Do:** tab **Policy**.
- **See:** the saved analysis at the case default: **₹595 crore** application and **25x**
  expected QIB oversubscription. Every policy test passes. The conclusion is **BLOCKED**
  because the synthetic CME statement disagrees with itself (direct exposure ₹1,246.75 crore
  is above overall exposure ₹960 crore). It is also marked **provisional** because the rewritten
  rules are not signed off.
  - Limits are percentages of net worth or capital, not the old fictional crore caps.
  - IP/EQ/4.3.1 industry exposure is tested on the **expected allotment** (₹595 / 25 = ₹23.80
    crore), not on the application. Existing ₹14 + ₹23.80 = ₹37.80 ≤ ₹50: **Pass**.
  - IP/EQ/4.2.5 holding after allotment is under 1%: **Pass**.
  - IP/EQ/4.4.2 Mainboard aggregate is **Pass, near limit**, with **₹29 crore** headroom in
    the synthetic twin.
- **Say:** "The bank bids the full book. The ₹50 crore industry cap and the 1% holding cap
  are tested on what we expect to be allotted, as in the bank's working. The engine never
  says invest or don't invest."
- **Do:** leave the bid at `595`, set expected QIB oversubscription to `10` → **Run what-if**.
- **See:** the sizing panel (allotment ₹59.50 crore). 4.3.1 turns **Fail** (₹14 + ₹59.50 =
  ₹73.50 > ₹50) and 4.2.5 turns **Fail** (holding above 1%). The saved analysis is unchanged;
  only an audit event is written.
- No screenshot of this beat in the captured set.

## 6. IC Note and the Excel Working (0:50)

- **Do:** tab **IC Note** → line "Profit after tax (FY2026)" → click its **RHP p.…** chip.
- **See:** the source pane opens on the RHP page with the line highlighted. Every line is
  tagged EXTRACTED (blue), CALCULATED (green), AI NARRATIVE (violet) or TEMPLATE (memo lines);
  exceptions are amber. The note follows the bank's 17-section layout.
  Most narrative sections read "AI narrative unavailable – reviewer to draft": the local 7B
  model's sentences mostly failed the critic, and we show the fallback rather than unchecked
  prose. Recommendation is blank, for the committee.
- **Do:** tab **Outputs** → `IPO_Working_v1.xlsx` → open in Excel.
- **See:** live formulas, the colour legend, a source-page comment on each input cell. Every
  formula was recomputed independently before release (0 mismatches).
- Screen: [10-note-click-to-source](demo-screens/10-note-click-to-source.png).

## 7. Review loop (1:20)

- **Do:** **Outputs** → **Regenerate** (bid left blank = same as last).
- **See:** "v2 rendered from analysis …", state **Draft**. Earlier versions are kept.
- **Do:** **Submit** in the Review workflow card → **In review**. Then **Approve**, still as
  meera.approver.
- **See:** refused (HTTP 409), shown verbatim, e.g. "meera.approver cannot approve v2: they
  rendered this version; authored an override applied in its analysis; submitted it (maker:
  render, override, submit)". Maker-checker is enforced by the server, not the browser.
- **Do:** **Compare** v1 → v2.
- **See:** the corrected fact with its cause: "Override #… (correct) by meera.approver" and her
  reason, plus the exception it closed.
- **Do:** sign out → sign in as `kabir.approver` → Tonbo → **Outputs** → **Approve**.
- **See:** v2 reads **Approved**.
- **Do:** tab **Audit** → **Verify integrity**.
- **See:** "Chain OK — N events checked". Every action above is in the hash-chained log.
- Screens: [08-outputs-regenerated](demo-screens/08-outputs-regenerated.png),
  [09-approve-refused-maker-checker](demo-screens/09-approve-refused-maker-checker.png),
  [11-outputs-diff](demo-screens/11-outputs-diff.png),
  [12-approved-by-checker](demo-screens/12-approved-by-checker.png),
  [13-audit-chain-ok](demo-screens/13-audit-chain-ok.png).

## 8. Scorecard on both cases, and masking (0:45)

- **Do:** **Dashboard** of Tonbo, then back → Govindah Nutrition → **Dashboard**.
- **See:** the rubric scorecard. Tonbo: 12 pass, 1 fail. Govindah: 10 pass, 1 info, 2 fail.
  The answer keys are AI-prepared and not human-verified. Extraction is scored against the 95% target and, in this earlier replay run, fails
  on both (Tonbo 78.4%, 116/148; Govindah 37.3%, 22/59). Govindah's note also has one section
  (Risks) whose every line rests on a value still under review. In both, no wrong value was
  ever marked usable.
- **Say:** "The scorecard grades us against our own targets and shows where we fall short.
  The second case is an SME issue written differently. Recall drops, but nothing wrong slips
  through as usable, and it says so."
- The Docker stack builds its scorecard with `--no-determinism` to start faster, so it lacks
  the "two replay runs are identical" row; `saakshya eval all` adds it.
- **Do:** sign out → `nina.viewer` → Tonbo → **Policy**.
- **See:** statuses only; every measure, threshold, utilisation and reason reads
  "Masked – DCM-only". No what-if form.
- Screens: [03-dashboard](demo-screens/03-dashboard.png),
  [14-viewer-policy-masked](demo-screens/14-viewer-policy-masked.png).

## 9. Close (0:15)

- **Say:** "Every number in the IC note carries its evidence. Decision support, never decision
  making."

---

## Backup video (user to-do)

A recorded backup video is required by the spec and is **not recorded yet**. Record the screen
while following this script on a fresh stack. Until then, the fallback is the PNG sequence in
[`docs/demo-screens/`](demo-screens/), produced by the Playwright capture:

```
cd frontend
CAPTURE_DIR=../docs/demo-screens E2E_BASE_URL=http://localhost:8080 npm run capture
```

(PowerShell: `$env:CAPTURE_DIR='../docs/demo-screens'; $env:E2E_BASE_URL='http://localhost:8080'; npm run capture`.)
The capture writes to the stack it points at; use a fresh one (`docker compose down -v`).
