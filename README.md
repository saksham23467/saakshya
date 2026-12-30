# Saakshya (साक्ष्य, "evidence")

**Every number in the IC note carries its evidence.**

Saakshya is our entry for AU Bank's hackathon, Use Case 2: *AI-Powered IPO Note and
Investment Working Automation*. It reads an IPO prospectus (the Red Herring Prospectus, or
RHP, about 550 pages) and drafts the two documents a bank's debt capital markets (DCM) desk
prepares by hand before investing in an IPO:

- an **IPO Working**: a 14-sheet Excel workbook with live formulas;
- an **Investment Committee (IC) Note**: Word and PDF, in the bank's 17-section layout.

It also writes an **Exception Report** and a hash-chained **Audit Trail**. A reviewer workspace
lets people check each number against its highlighted source line, correct it with a reason,
regenerate, compare versions and approve under maker-checker.

The language model only **reads** (returns a value with a verbatim quote and a page) and
**writes** (drafts prose with placeholders). Every number is computed by deterministic code,
and every fact cites a page that the code has checked. The engine reports policy compliance; it
never recommends investing or not. *Decision support, never decision making.*

The reference case is **Tonbo Imaging India Ltd** (mainboard). A second case, **Govindah
Nutrition Ltd** (BSE SME), shows that it is not hardcoded to Tonbo.

## AUreka Final Presentation: what is live now

**Live demo:** http://saakshya.3.111.245.172.nip.io, three IPO cases and the five maker-checker
roles from [Demo logins](#demo-logins) (analyst, reviewer, two approvers, viewer; users are in
[config/users.yaml](config/users.yaml), stored as scrypt hashes).

| Case | What it shows |
|---|---|
| `tonbo` | Tonbo Imaging (mainboard, 14 documents), the reference case |
| `tatacapital` | Tata Capital, an NBFC with a Division III balance sheet (14 documents) |
| `lgelectronics` | LG Electronics India (mainboard, 11 documents, 502-page RHP) |

The Evaluation scorecard and its proof tiles are hidden for Tata Capital and LG Electronics.

### Current features

See [current features](docs/current-features.md) for the full list,
[the live demo guide](docs/demo-script.md#live-demo) and
[live deployment and rollback](docs/deployment.md).

| Feature | What is live |
|---|---|
| Web IC note | 17 section cards, key-figure tiles, section jump links and **Show sources** |
| Ask the IC note | Amazon Bedrock only; answers cite the note's rows and every number is checked against them. Questions about missing or under-review data and about sections are answered directly without a model call; short follow-ups use the conversation history |
| Audit | Documented, append-only chain re-anchor; **Verify chain**; **Tamper test** on a temporary copy |
| Review | Override → automatic recalculation → version diff → revert; every step creates a new version |
| Policy | PASS / FAIL / CONDITIONAL / MANUAL_REVIEW for each rule, plus an overall status |
| IPO Working Excel | 14 sheets with live formulas, a Sources sheet with document, page and quote, and a Reconciliation sheet |
| IC note download | Compact 9–10 page Word and PDF in AU Bank's section order |
| Accuracy | Tonbo **98.7% (150/152)** on the baseline answer key and **96.9% (157/162)** on the expanded key. The answer keys are AI-prepared, not human-verified |
| Tests | Backend 1,580 passed, 13 known environment failures and 1 environment-setting failure that passed on rerun, 4 skipped; frontend 126 passed; production build passed |

### Model-agnostic extraction, privacy-first rendering

The **New IPO** page has a model dropdown:

| Option | Model | Use it for |
|---|---|---|
| **Amazon Bedrock** (default) | `qwen.qwen3-32b-v1:0`, `ap-south-1` (Mumbai) | Standard filings; about 2–3 minutes per run |
| **OpenAI** | `gpt-5.5`, `reasoning=low` (`SAAKSHYA_OPENAI_MODEL`, `SAAKSHYA_OPENAI_REASONING`) | The high-accuracy option for complex or NBFC filings; about 7 minutes per run |

- **Only public SEBI filings** (RHP, addenda, exchange sheets) ever reach an external model.
  Confidential bank documents are hard-blocked from non-local models (3/3 checks pass on the
  scorecard).
- **IC Note rendering stays on Amazon Bedrock (`ap-south-1`), never OpenAI.** Choosing OpenAI changes
  extraction only (`_stage_render` in `backend/saakshya/pipeline/new_ipo.py` maps `openai` to the
  configured render provider, Bedrock), so the bank's internal sizing and underwriting verdict
  never leave India and never touch OpenAI. `provider_status()` lists `openai` right after
  `bedrock` (`backend/saakshya/api/routes_pipeline.py`); OpenAI needs `OPENAI_API_KEY` in the server
  environment and shows as unavailable without it.

### Deterministic first

Rules and the LLM extract; deterministic gates decide what is trusted.

- **0 LLM errors slipped into `usable` across all four models** benchmarked below. The one wrong
  `usable` value on Tata Capital is a deterministic `rule:incorporation` date, not a model output.
- **100% deterministic Excel formulas, 0 recalculation mismatches** on every case.
- **Quote-on-page traceability:** the backend checks every cited quote against its page, and
  the web IC note
  shows the sources when **Show sources** is on.

### Other extraction capabilities

- **Peer Comparison table** (`Company | FV | EPS | P/E | RoNW | NAV`) taken from the RHP's *Basis for
  Offer Price*, with an allowlisted InvestorGain fallback.
- **Promoters from the cover page**, deterministic (`promoters_cover`).
- **Strict, bank-allowlisted web enrichment** (`chittorgarh.com`, `investorgain.com`,
  `nseindia.com` / `nseindia.in` only). Web values are provisional and tagged
  `(tentative, web)`, `(web, unverified)` or `(est., unverified)`; they never overwrite an official
  RHP fact and stay capped at `REVIEW`.

### Benchmarks

Current Tonbo accuracy: **98.7% (150/152)** and **96.9% (157/162)** on the expanded answer key.
The answer keys are **AI-prepared and not human-verified**. The tables below are earlier benchmark runs, kept for reference. "Mandatory coverage" is usable plus review fields
over the 193 catalog slots. Runtime is wall-clock.

**Tonbo Imaging** (14 documents, 152 gold entries)

| Metric | Earlier hosted `v6` (`qwen3-32b`) | Isolated run (`gpt-5.5`) |
|---|---|---|
| Extraction accuracy | **97.4% (148/152)** | 96.7% (147/152) |
| Gate calibration (usable correct) | 100% (127/127) | 100% (125/125) |
| Mandatory coverage | 85.5% (165/193) | 83.9% (162/193) |
| Excel formulas / mismatches | 223 / 0 | 208 / 0 |
| Cited quotes found on page | 153/153 | 150/150 |
| Metrics agree with prospectus | 12/12 (4 REVIEW flagged) | 12/12 (0 REVIEW flagged) |
| IC note sections populated | 14/15 | 15/15 |
| Policy rules evaluated | 15/15 | 15/15 |
| Extraction runtime | about 2.2 min (106 s extract + 25 s render) | 393 s extract |

The two runs are within one field of each other: the whole gap is `financial.total_borrowings` for three
periods, where GPT-5.5 cited page 397 for a table on page 396 and the page-quote gate correctly
refused it.

**Tata Capital, four-model benchmark** (14 documents, 175 gold entries: 131 present in the
documents, 44 genuinely N/A or blank)

| Model | Runtime | Accuracy | Financial (of 100) | Wrong, caught in REVIEW | LLM errors in `usable` |
|---|---|---|---|---|---|
| `qwen3-32b` | 172.2 s | 72.0% (126/175) | 70 | 25 | 0 |
| `gpt-5.4` | 411.6 s | 84.0% (147/175) | 87 | 12 | 0 |
| `gpt-5.5` | 438.2 s | 86.3% (151/175) | 89 | 10 | 0 |
| `gpt-6.2-astra` | 415.8 s | **88.0% (154/175)** | **93** | 11 | 0 (9 missed) |

On a clean manufacturing RHP like Tonbo the deterministic rules already carry most tables, so
both providers sit near 97%. On an NBFC filing the stronger models are far ahead, which is why
the dropdown offers both: the fast India-hosted default, and the accurate option.

## Why it is built this way

The judging rubric (problem statement, §6) weights:

| Area | Weight | Target | How Saakshya answers it |
|---|---|---|---|
| Extraction accuracy | 20% | ≥ 95% of mandatory fields | Two extractors (rules + LLM), five verification gates ([ADR 0002](docs/adr/0002-five-gates-confidence.md)) |
| Numerical accuracy | 20% | 100% | Decimal engine, live Excel formulas, independent recalculation ([ADR 0001](docs/adr/0001-deterministic-numbers-llm-reads-and-writes.md)) |
| Source traceability | 15% | 100% of material facts | Every fact cites (document, page, quote); click-to-source highlight |
| Policy compliance | 15% | all limits tested, breaches and uncertainty flagged | Policy as YAML with clause refs; each rule has its own status, and any uncertainty gives MANUAL_REVIEW |
| Output completeness | 10% | ≥ 90% of note sections | 17-section note in the bank's layout; unsupported prose falls back visibly ([ADR 0006](docs/adr/0006-placeholders-only-narrative.md)) |
| Productivity | 10% | ≥ 60% less drafting time | Full first draft from the pipeline; timed in the scorecard |
| Usability and auditability | 10% | correct, approve, regenerate, version history | Append-only overrides, versioned outputs, diff, maker-checker, hash-chained audit ([ADR 0005](docs/adr/0005-append-only-audit-hash-chain.md)) |

55% of the weight is accuracy and traceability. So the design bets on proof rather than
fluency: a value that cannot be shown on its page is not used.

## Quickstart (about 5 minutes, Docker)

Needs Docker Desktop (or Docker Engine with Compose). No API key, no GPU, no internet at run
time: the demo replays recorded model answers ([ADR 0004](docs/adr/0004-record-replay-fixtures.md)).

```
docker compose up --build
```

Then open **http://localhost:8080**.

- The first start builds the images and seeds both cases: register, parse, OCR, extract
  (replay), analyse, render, score. With warm image caches the API was healthy after about
  **209 s**; an uncached build adds about 2 minutes. The API image is about 2.7 GB (Tesseract,
  OCR models). Later starts skip seeding.
- On Windows, `scripts/demo.ps1` does the same, waits until the app answers and prints the
  logins. `scripts/demo.ps1 -E2E` also runs the Playwright smoke test against it.
- **JWT secret:** if `SAAKSHYA_JWT_SECRET` is blank (the default), the API container generates a
  random 64-hex-character secret on first start and keeps it in the `saakshya-storage` volume
  (`/app/storage/.jwt-secret`). Nothing is committed and there is no dev default. Set
  `SAAKSHYA_JWT_SECRET` (at least 32 bytes) to choose your own.
- **Reset** to a clean demo: `docker compose down -v` (the review loop writes overrides, versions
  and approvals into the volume).

### A new IPO from the browser

The **New IPO** page (Cases → New IPO; analyst, reviewer or approver) takes any prospectus PDF
and runs the whole pipeline on it with a **live** model: read and OCR, extract and verify,
analyse at your bid, write the outputs, score. Progress shows stage by stage; it takes about
30–60 minutes with the local `qwen2.5:7b`. It needs Ollama running on the host with that model
pulled (Docker reaches it at `host.docker.internal:11434`; set `SAAKSHYA_OLLAMA_HOST` to change
it), or a Gemini key in `SAAKSHYA_GEMINI_API_KEY` (only the public prospectus is ever sent to
Gemini). On the hosted demo the dropdown also offers Amazon Bedrock and OpenAI (extraction only); see
[AUreka Final Presentation](#aureka-final-presentation-what-is-live-now). A new case gets the same synthetic bank policy and exposure data as the demo cases,
and has no answer key, so its accuracy row reads "no answer key". Instead of uploading the
prospectus you can paste a link to it; the server fetches it under the same guardrails as
"Add from a link" below (SEBI works; the exchanges usually refuse automated downloads).

### Add a public document from a link

On a case's Documents page, **Add from a link** (analyst and above) takes the link to a public PDF:
an exchange filing, a price-band ad, a rating rationale, the prospectus, or a web-archive copy of
a page. The server fetches it, registers it like an upload, and records the link, the address
actually served, the size, the SHA-256 and the time in the audit chain. Guardrails: https only, the
host must be on [config/fetch_allowlist.yaml](config/fetch_allowlist.yaml) (SEBI, BSE, NSE, the
rating agencies, web.archive.org; the bank can add more), every address the host resolves to must
be public, at most 3 redirects (each re-checked), 30 s, 100 MB, and the body must be a PDF.
A primary document needs its publication date, which decides admissibility; a market snapshot is
stamped with its fetch time instead.

### Demo logins

Synthetic, fictional users (`config/users.yaml` stores only scrypt hashes). Obtain the sign-in
details from the demo owner.

| Username | Role | Can |
|---|---|---|
| `asha.analyst` | analyst | read, run, comment, submit |
| `vikram.reviewer` | reviewer | + verify, correct, resolve conflicts, dismiss exceptions |
| `meera.approver` | approver | + approve or return a version (not one she helped make) |
| `kabir.approver` | approver | same as meera; the second person for maker-checker |
| `nina.viewer` | viewer | read only; DCM-only values show "Masked – DCM-only" |

## Architecture

```mermaid
flowchart LR
    subgraph Inputs
        RHP["RHP and exchange filings (public)"]
        INT["Policy extract and CME summary (internal, synthetic)"]
    end
    subgraph Pipeline["Pipeline (FastAPI backend, SQLite)"]
        S1["1 Ingest and register: SHA-256, tier"] --> S2["2 Parse and OCR: two engines"]
        S2 --> S3["3 Section map and page index (BM25)"]
        S3 --> S4["4 Extract: rules + LLM, quote and page"]
        S4 --> S5["5 Verify: five gates, usable / review / exception"]
        S5 --> S6["6 Resolve facts: source hierarchy, conflicts, admissibility"]
        S6 --> OV["Apply reviewer overrides (pure step)"]
        OV --> S7["7 Calculate: Decimal DSL metrics"]
        S7 --> S8["8 Policy tests: PASS / FAIL / CONDITIONAL / MANUAL_REVIEW"]
        S8 --> S9["9 Narrate: placeholders + critic"]
        S9 --> S10["10 Render v N: Working, IC Note, exceptions, audit"]
    end
    RHP --> S1
    INT --> S1
    LLM["LLM provider: replay / Ollama / Gemini / Bedrock / OpenAI (extraction only), residency guard"] -.-> S4
    LLM -.-> S9
    subgraph Review["Review loop (React workspace)"]
        R1["Check fact against highlighted page"] --> R2["Correct / verify / dismiss, with reason"]
        R2 --> R3["Regenerate: new analysis and version"]
        R3 --> R4["Diff versions"]
        R4 --> R5["Submit, then approve by a non-maker"]
    end
    S10 --> R1
    R2 -.->|"append-only override"| OV
    R5 --> AUD["Hash-chained audit log"]
    S10 --> SC["Eval: rubric scorecard"]
```

Every arrow that changes state writes an audit event. Longer diagram, data model and data-flow
notes: [docs/architecture.md](docs/architecture.md).

## Demo script

[docs/demo-script.md](docs/demo-script.md): a [live demo](docs/demo-script.md#live-demo) for the
hosted app, followed by the earlier local replay demo with nine beats in about 7 minutes, each with the click
path, what appears on screen and a screenshot from [docs/demo-screens/](docs/demo-screens/).

## Results (honest)

From `saakshya eval all` on both cases (provider `replay`, the recorded `qwen2.5:7b` run), and
from [docs/bakeoff.md](docs/bakeoff.md).

These are earlier results from the local replay demo. The answer keys are AI-prepared and not
human-verified. Extraction accuracy is scored against the 95% target; in these earlier runs
recall was the weak side. The rewritten policy rules (v4.0) are unsigned until a person signs
them again, so conclusions are marked provisional.

| Rubric | Item | Tonbo (mainboard) | Govindah (SME) |
|---|---|---|---|
| Extraction accuracy | Accuracy vs the AI-prepared answer key | scored on 152 Tonbo entries, FAIL if below 95% | 37.3% (22/59), FAIL |
| Extraction accuracy | Usable values that are wrong | **0** (99/99 usable correct) | **0** (4/4) |
| Numerical accuracy | Working formulas recomputed independently | 144, 0 mismatches; masked 122, 0 | 32, 0 mismatches; masked 32, 0 |
| Numerical accuracy | Metrics agree with the prospectus's own figure | 100% (10/10) | nothing to cross-check, INFO |
| Traceability | Cited quotes found on their page | 100% (114/114) | 100% (42/42) |
| Traceability | IC note lines trace to a page holding the quote | 100% (47/47) | 100% (23/23) |
| Policy compliance | Rules evaluated; every flag has an exception | 10/10; 2/2 | 10/10; 9/9 |
| Completeness | IC note sections populated (Recommendation excluded) | 100% (9/9) | 88.9% (8/9), FAIL: every Risks line rests on a value under review |
| Productivity | Time saved vs a 16 h manual first draft (assumed baseline) | 99.98% (replay run) | 99.98% (replay run) |
| Data governance | Confidential data never reaches a non-local model | 3/3 checks | 3/3 checks |
| Auditability | Audit chain verifies; no maker approved their own version | pass; pass | pass; pass |
| Demo reliability | Two replay runs give identical content | identical | identical |
| **Scorecard** | | **12 pass, 0 info, 1 fail** | **10 pass, 1 info, 2 fail** |

How to read it:

- **Recall is the weak side; wrong-but-trusted values are zero.** On Tonbo, rules alone get 111
  of 148 with no wrong value; adding the local model gets 116–118 depending on the run. Every
  wrong value lands in *review*, where a person sees it. On the SME case recall is low (22/59).
  Its restated tables use a bare-date stub column that breaks row parsing; the fix touches the
  column model shared with gate 3 and was parked to protect Tonbo's zero usable-wrong.
- **Productivity is measured on a replay run** (Tonbo pipeline about 11 s), so 99.98% flatters
  it. A live run with the local 7B model takes about 28 minutes to extract Tonbo and about 25
  more to draft the narrative; against the assumed 16-hour manual baseline that is still about
  94% saved. The baseline (two analyst-days) is an assumption in `config/eval.yaml`; substitute
  your own.
- **Tonbo's default proposal is the full book: ₹595 crore at 25x expected QIB oversubscription.**
  Limits are percentages of the bank's net worth or capital. Industry concentration (₹50 crore)
  and the 1% holding cap are tested on the expected allotment (₹23.80 crore), as in the bank's
  working. At 25x those tests pass; the Mainboard aggregate limit is near the limit with ₹29
  crore headroom in the synthetic twin. Changing oversubscription to 10x in the what-if makes
  both the ₹50 crore cap and the 1% holding fail. The twin CME statement disagrees with itself
  (direct exposure above overall) and is reported as a conflict. The rating rationale is in
  the pack. Rules are unsigned, so the conclusion is provisional. Govindah is also BLOCKED.
- **A live New IPO run, measured (2026-12-17).** The Govindah prospectus (432 pages) uploaded
  through the New IPO page as `govindah-live`, with `qwen2.5:7b` on a laptop: register 0 s, read
  and OCR 1 min 51 s, extract and verify 50 min 55 s, analyse 11 s, write the outputs 6 min 36 s,
  score 10 s, about **60 minutes** in all. Extraction left 4 values usable, 30 for review and 147
  missing (of 181 field-periods), close to the recorded Govindah run. The case has no answer
  key, so its accuracy rows read "no answer key"; its audit chain verifies (35 events) and
  output v1 exists. Screens 15–19 in [docs/demo-screens/](docs/demo-screens/).
- The Docker stack builds its scorecard with `--no-determinism` to start faster, so its dashboard
  lacks the last row; the rest matches.

Earlier model comparison (Tonbo, AI-prepared answer key): rules only 111/148; rules + `qwen2.5:7b` 116–118/148
(live run 1,707 s). Gemini: **not run**, no API key configured. Details in
[docs/bakeoff.md](docs/bakeoff.md).

## Running without Docker (Windows, development)

Prerequisites: Python 3.13, `uv` (used as `python -m uv`), Node 22, Tesseract 5 with `eng`, `osd`
and `hin` language data (set `SAAKSHYA_TESSDATA_DIR` to a folder holding them if your Tesseract
install lacks `hin`).

```
cd backend
python -m uv sync
python -m uv run saakshya users sync
python -m uv run saakshya seed tonbo --allow-missing
python -m uv run saakshya extract tonbo --provider replay
python -m uv run saakshya analyse tonbo                 # case default: ₹595 crore, 25x
python -m uv run saakshya whatif tonbo --bid 595 --oversubscription 10   # audited, nothing saved
python -m uv run saakshya render tonbo --provider replay
python -m uv run saakshya eval all                        # writes storage/eval/scorecard.{json,md}
python -m uv run saakshya verify-audit --case tonbo
```

Repeat seed/extract/analyse/render for `govindah` (the case default bid). Tonbo needs
`--allow-missing` only if an optional file is absent.

Serve the API and the web app:

```
cd backend
$env:SAAKSHYA_DEV = "1"            # or set SAAKSHYA_JWT_SECRET to a secret of at least 32 bytes
python -m uv run saakshya serve    # http://localhost:8000, OpenAPI at /docs

cd frontend
npm install
npm run dev                        # http://localhost:5173, proxies /api to :8000
```

`saakshya serve` refuses to start without either `SAAKSHYA_DEV=1` (which allows a built-in
development secret) or a `SAAKSHYA_JWT_SECRET` of at least 32 bytes.

Tests and checks:

```
scripts/ci.ps1                     # what CI runs: ruff + pytest, then npm ci, lint, test, build
cd backend;  python -m uv run pytest -q     # 1358 passed, 1 skipped; SAAKSHYA_STORAGE_DIR unset
cd frontend; npm test -- --run              # 114 tests
cd frontend; $env:E2E_BASE_URL = "http://localhost:8080"; npm run e2e   # Playwright smoke; writes to that stack
```

The Playwright smoke (and `npm run capture`, which also saves screenshots to `CAPTURE_DIR`)
requires `E2E_BASE_URL` and changes the stack it runs against; point it at a fresh, disposable
one. GitHub Actions runs the same steps as `scripts/ci.ps1` (`.github/workflows/ci.yml`).

## Repository map

| Path | What is there |
|---|---|
| `backend/saakshya/ingest`, `parse`, `index` | Registration and checksums, PDF text and two-engine OCR, section map, BM25 page index |
| `backend/saakshya/extract` | Rule extractors, table geometry, LLM extractor, gap hunt |
| `backend/saakshya/verify` | The five gates and scoring |
| `backend/saakshya/llm` | Provider interface, residency guard, Ollama, Gemini, Bedrock, OpenAI, record/replay |
| `backend/saakshya/analyse` | Admissibility, fact resolution, conflicts, overrides, metric DSL, policy, exceptions |
| `backend/saakshya/render` | IPO Working (xlsx + recalc check), IC Note (docx/pdf/json), narrative critic, reports |
| `backend/saakshya/{auth,access,review,workflow,diff,audit}.py` | JWT login, tiers and masking, overrides and comments, maker-checker, version diff, audit chain |
| `backend/saakshya/eval` | Extraction scoring and the rubric scorecard |
| `backend/saakshya/api` | FastAPI routes |
| `backend/tests` | pytest suite |
| `frontend/` | React + TypeScript workspace (Vite, Tailwind, TanStack Query, react-pdf); `e2e/` holds Playwright |
| `config/` | Field catalog, metrics, policy rules, source hierarchy, output map, validators, users, eval targets |
| `data/cases/tonbo`, `data/cases/govindah` | Public RHPs, synthetic policy and CME files, gold sets, acquisition logs |
| `data/replay/` | Recorded model answers (public documents only) |
| `docker/`, `docker-compose.yml`, `scripts/` | Demo stack, local CI and demo scripts |
| `docs/` | Current features, live deployment, spec, plans, ADRs, architecture, demo script, bake-off, phase rulings |

## Limitations (read before judging)

- **Small, AI-prepared answer keys.** The answer keys have not been human-verified and are
  small: the baseline has 152 entries for Tonbo and 59 for Govindah; the expanded Tonbo key has
  162. Current Tonbo results are above 95%, but the earlier local replay results were below it on
  both cases.
- **Tonbo evidence pack.** The anchor allocation letter (BSE), NSE's pre- and post-anchor
  security-parameter sheets, and the Financial Express and Jansatta price-band ads were added
  on 2026-12-18 (sources and hashes in `data/cases/tonbo/ACQUISITION.md`). The Crisil rating
  rationale is now in the pack. The ads are image-only scans read by OCR; the pipeline takes
  the price band from the NSE sheet, not the ads. No cross-document field conflict turned up.
  The synthetic CME statement disagrees with itself (direct exposure above overall); that is
  the conflict the demo shows.
- **Unsigned policy, synthetic content.** The rewritten rules (v4.0) follow the bank's real
  limits but stay unsigned until a person signs them again, so conclusions are provisional.
  The policy text is the synthetic twin (below).
- **Synthetic bank data.** The investment policy extract and the CME (capital market exposure)
  summary are fictional, watermarked "SYNTHETIC – FOR PROTOTYPE", and name no real bank. The
  demo users are fictional too.
- **Thin AI narrative.** The local `qwen2.5:7b` passes the critic on few sections (Tonbo:
  Executive Summary and Strengths; Govindah: Executive Summary and Valuation). The rest read
  "AI narrative unavailable – reviewer to draft". Gemini is not configured yet.
- **The seeded cases use recorded answers.** Docker, CI and the scorecard replay a recorded
  model run; a prompt change needs a re-record with Ollama (tens of minutes). Only the New IPO
  page calls a live model, and it needs Ollama (or a Gemini key) on the host.
- **New IPO runs one at a time, and slowly.** About an hour for a 400–500 page prospectus with
  the local 7B model; a second run waits with a 409 until the first ends. A new case has no
  answer key, and its bank-industry mapping is unconfirmed, so the industry-limit rule goes to
  manual review.
- **Low SME recall** (22/59 on Govindah), for the parsing reason above.
- **Viewer masking covers numbers, not free text.** Comments and override reasons are shown to
  viewers as written; whether they should be masked is a policy decision left to the bank.
- **No backup video yet.** [docs/demo-screens/](docs/demo-screens/) holds the screenshot sequence.
- **Fetch by link takes PDFs only, from allowlisted hosts.** An HTML page must be saved as PDF
  and uploaded. The private-address check runs when the host is resolved; a host that changes
  its DNS answer before the connection (DNS rebinding) is not fully defended against, so keep
  the allowlist to well-known public sites.
- **BSE and NSE turn the fetcher away.** Tried for real on 2026-12-18: SEBI served two December
  2026 abridged prospectuses (Anjali LabTech, Mehta Hitech) in under 2 s, and both parsed. BSE
  answered 403 and NSE's archive stalled until the 30 s timeout: their bot protection serves
  browsers only, and Saakshya does not pose as one. Exchange filings and price-band ads still
  need download-and-upload, and offer documents print the price band as "[●]", so the band
  itself must come from the ad.
- Prototype scope: SQLite, a single node, local JWT users (no SSO), no migrations.

## Design decisions (ADRs)

1. [Every number is deterministic; the LLM only reads and writes](docs/adr/0001-deterministic-numbers-llm-reads-and-writes.md)
2. [Confidence is the number of verification gates passed](docs/adr/0002-five-gates-confidence.md)
3. [Data residency is enforced in code and fails closed](docs/adr/0003-residency-fail-closed.md)
4. [Record once, replay everywhere](docs/adr/0004-record-replay-fixtures.md)
5. [Append-only state and a hash-chained audit log](docs/adr/0005-append-only-audit-hash-chain.md)
6. [Narrative uses placeholders only, checked by a deterministic critic](docs/adr/0006-placeholders-only-narrative.md)

Further reading: the design spec [docs/specs/2026-12-09-saakshya-design.md](docs/specs/2026-12-09-saakshya-design.md),
and the decisions taken during the build, each with its cost if wrong:
[Phase 3](docs/phase3-rulings.md) and [Phase 4](docs/phase4-rulings.md).
