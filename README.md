# Saakshya (साक्ष्य)

AI reads, code checks, people decide.

A working prototype for the AU Small Finance Bank hackathon **AUreka**, Use Case 2: an IPO investment note and the Excel working that sits behind it. An analyst today reads a 500-page prospectus, the anchor list and a scanned investment policy, then types an Excel working and an IC note. The mentor brief puts that at **4–5 hours**. The target, including review, is **15–30 minutes**.

This repository runs that path on two public filings with **no API key**. Arithmetic is Decimal, never a model. A reviewer chooses when two sources disagree. The system does not recommend an investment.

## Architecture

```mermaid
flowchart LR
  subgraph in [Inputs]
    RHP[RHP / DRHP / prospectus]
    POL[Synthetic policy, text and scan]
    BOOK[Synthetic holdings]
    SNAP[Static market snapshot]
  end
  subgraph pipe [Pipeline]
    REG[Register and hash]
    PARSE[Parse pages, OCR the scan]
    EXT[Two extractors, each with a page quote]
    GATE[Five gates]
    REC[Reconcile, no auto-pick]
    CALC[Decimal engine and YAML rules]
    DRAFT[Excel, IC note, exceptions, audit]
  end
  RHP --> REG
  POL --> REG
  REG --> PARSE --> EXT --> GATE --> REC --> CALC --> DRAFT
  BOOK --> CALC
  SNAP --> CALC
  DRAFT --> OUT[Working, note, exceptions, audit]
  DRAFT --> UI[Reviewer UI]
```

Source order, when two documents name the same fact: RHP, then exchange or issuer filings, then the anchor filing, then the policy, then an approved snapshot. A previous note is a format, never evidence. Gross at the cap and net of the employee discount are different measures, so the hierarchy does not choose one.

## What is real, and what is synthetic

| Piece | Status |
| --- | --- |
| Tonbo Imaging RHP and prospectus | Public filings stored in the repo |
| Mundada Polychem DRHP | Public NSE Emerge filing stored in the repo. The app never calls nseindia.com |
| Anchor facts | Static transcription of the public basis of allotment. No fund names. Not a live pull |
| Market data | `StaticSnapshotProvider`. A licensed feed would replace this class. No exchange API |
| Investment policy | Synthetic 13-page PDF, plus an image-only scan read by Tesseract. Not AU's policy |
| Holdings and limits | Synthetic. Watermarked |
| Second reader in offline mode | Deterministic patterns, not a model. Quotes still have to sit on the page |
| Azure OpenAI adapter | Copilot-compatible. Reads env vars only. Creates nothing in Azure |
| Local adapter | Any OpenAI-compatible endpoint, including Ollama |
| Maker and checker in the demo pack | `scripted_demo` actors, labelled as such. Not a human committee |

## Offline demo

Requirements: Python 3.11+, `tesseract`, `pdftoppm` (poppler).

```bash
bash scripts/offline_demo.sh
```

That creates a virtualenv, installs `requirements.txt`, writes the four outputs for Tonbo and the same template for Mundada, scores the gold set, and runs the tests.

Outputs for Tonbo, the DCM pack:

- `outputs/tonbo/IPO_Working.xlsx`
- `outputs/tonbo/IC_Note.docx` and `IC_Note.pdf`
- `outputs/tonbo/Exception_Report.pdf` and `Exception_Report.json`
- `outputs/tonbo/Audit_Trail.json` and `Audit_Trail.csv`

`outputs/tonbo/draft/` is the same IPO before anyone resolves the offer-size conflict. `outputs/tonbo/public/` and `outputs/tonbo/checker/` mask the restricted book.

Reviewer UI, after the demo:

```bash
.venv/bin/python -m saakshya serve
```

Open `http://127.0.0.1:8765`. The role switch hides restricted fields. It is a demonstration of masking, not bank authentication. A change to a draft is recorded as the signed-in viewer. The person who submitted a draft cannot approve it. The reviewed pack shown after `saakshya demo` stays as that offline run recorded it. On this computer, with no publish identity configured, the viewer is a simulated local name.

The first run parses the PDFs and OCRs the policy scan, and that time is included in the machine-time figure when the cache is empty. Later runs reuse `data/cache/` (gitignored).

## LLM configuration

Default is offline. Copy `.env.example` only if you point at a model you already have.

| Variable | Purpose |
| --- | --- |
| `SAAKSHYA_LLM` | `mock` (default), `azure`, or `local` |
| `AZURE_OPENAI_ENDPOINT` | Existing Azure OpenAI endpoint. Nothing is created |
| `AZURE_OPENAI_API_KEY` | Key. Never logged |
| `AZURE_OPENAI_DEPLOYMENT` | Deployment name |
| `AZURE_OPENAI_API_VERSION` | Default `2024-10-21` |
| `LOCAL_LLM_BASE_URL` | Default `http://127.0.0.1:11434/v1` |
| `LOCAL_LLM_MODEL` | Model name on that server |
| `LOCAL_LLM_API_KEY` | Optional |

A remote model may only return a field whose quote is found on the public page it names. Internal and restricted text is not sent to Azure. In `mock` and `local` mode a local process may read it. The offline demo does not call a model at all: the second reader is the deterministic extractor, and the five gates still apply.

## Rules and the what-if

Thresholds live in `data/rules/rulebook.yaml`. Missing, stale, or unverified input is manual or a fail, never a pass. The same template covers mainboard and SME. The SME market-cap floor is Rs 100 crore; the mainboard floor is Rs 2,000 crore.

On Tonbo, at a post-issue market cap of Rs 4,009.75 crore:

- Rs 10 crore is a 0.25% holding and passes the 1% test.
- Rs 15 crore is 0.37% and passes holding. On the synthetic book it fails the Rs 50 crore industry limit.
- Rs 42 crore is 1.05% and fails holding. It also fails the sample issuer limit.

The booked run has **no bid**, so those tests stay manual. The scenarios are not the decision. Stop-loss is set at Rs 665, which is 5% below Rs 700, and is conditional rather than a pass. The RBI row is an illustrative percent of net worth, not a substitute for the current Master Direction.

The offer-size conflict is the prospectus net of Rs 852.09 crore against the gross at the cap of Rs 852.18 crore. The gap is 14,000 employee shares times a Rs 65 discount. Nothing is auto-picked.

## Gold set

`data/gold/tonbo_gold.yaml` is a hand check of the Tonbo filing. `python -m saakshya eval` reports:

- extraction accuracy: share of gold fields whose accepted value matches
- numerical accuracy: the same, restricted to numeric fields, compared as `Decimal`
- citation accuracy: share of shipped quotes that are found on the PDF page the run cites

On a cold cache (the first run a fresh clone makes), Tonbo measured **35.07 seconds** of machine time. All **52** catalogue fields passed the five gates. The gold set is **51** fields, **39** of them numeric:

| Metric | Result |
| --- | --- |
| Extraction accuracy | 100% (51/51) |
| Numerical accuracy | 100% (39/39), compared as `Decimal` |
| Citation accuracy | 100% (104/104 quotes found on the cited page) |
| IC note completeness | 10/10 sections |
| Machine time | 35.07 seconds, including PDF parse and policy OCR |
| Assumed review | 30 minutes, not a timed human study |
| Assumed total vs 4.5 hour midpoint | 30.6 minutes, about an 89% reduction |

A later run with `data/cache/` warm is shorter. The 30 minute review is an assumption for someone who already has this pack. Together with the measured machine time it sits at the top of the 15–30 minute target plus those 35 seconds. It is not a stopwatch study of an analyst. Completeness counts a section as filled when every line has text. N/A is written out; a section is not left blank.

## Tests

```bash
.venv/bin/python -m pytest -q
```

The calculation and policy tests do not need the PDFs. The extract test reads the sample filings and the gold file.

## Layout

```text
saakshya/     engine, extractors, pipeline, draft, review
data/filings  public PDFs and the synthetic policy
data/rules    YAML rulebook
data/gold     hand-checked Tonbo fields
web/          FastAPI reviewer UI
eval/         gold-set score
outputs/      generated packs, gitignored
```
