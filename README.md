# DuCO-Agent — Dual-Coverage Coordination-of-Benefits Agent

An agentic, multi-modal system for **Priya & Aarav Sen** (two employer health plans, each covering the other as a dependent).
It reads four messy inputs (scanned invoice, surgeon's estimate image, MRI PDF, voice transcript), calls mock insurer APIs,
works out **who pays first**, computes the **out-of-pocket cost in INR**, and produces **pre-auth letters, a cost-flow diagram and a patient briefing**.

> **Headline result (mock plans, base case):** bills ₹4,80,000 → insurers pay ₹4,13,500 → **you pay ≈ ₹66,500**
> (Aarav's surgery ₹45,000 · Priya's physiotherapy ₹21,500). Insurer2 is primary for the surgery; Insurer1 is primary for the PT.
> See `docs/sample_output/report.md` for every step of the arithmetic.

```bash
pip install -r requirements.txt        # + apt install tesseract-ocr
streamlit run app.py                   # dashboard  ->  http://localhost:8501
python main.py                         # CLI: generates data/ if missing, writes output/
python -m unittest discover -s tests -t .   # unit + integration tests
python -m eval.run_eval                # evaluation set (17 cases) -> docs/eval/eval_report.md
```

## 1. What the agent produces (`output/`)

| File | What it is |
|---|---|
| `report.md` / `financial_breakdown.json` | Step-by-step math per claim, what-ifs, deadlines, coding, validation log, audit results, assumptions |
| `cost_flow.png` / `.svg` | Sankey: how each bill splits between primary insurer, secondary insurer and you |
| `letter_1_…primary_insurer_surgery.pdf` | Pre-auth request to the **primary** insurer (Insurer2) for CPT 29888 + 29881 |
| `letter_2_…secondary_insurer_surgery.pdf` | Pre-auth / COB intimation to the **secondary** insurer (Insurer1) |
| `letter_3_retro_auth_pt_visits.pdf` | Retro-authorisation request for PT visits 11–12 (Insurer1 needs auth after visit 10) |
| `patient_briefing_script.txt` + `patient_briefing.wav` | ~2-minute plain-language briefing, rupees read as words ("four lakh eighty thousand"); audio is produced offline and validated (see §4c) |
| `agent_trace.md` / `.json` | Every tool call, reflection, retry and re-plan the agent performed |

Letters contain **only facts found in the documents/APIs**. Things the documents do not contain (surgeon's exam findings, conservative
treatment tried, patient DOB…) are left as highlighted `[fields]` — the agent never invents clinical facts.

## 2. Architecture & agentic control flow (v2: planner + human-in-the-loop)

```mermaid
flowchart TD
  Q[read_query] --> I[extract_invoice<br/>OCR strategy n]
  Q --> E[extract_estimate<br/>OCR strategy n]
  Q --> M[extract_mri<br/>PDF text / OCR fallback]
  I & E & M --> V{validate_documents<br/>reflection}
  V -- "retry-able error & strategies left:<br/>bump strategy, drop facts" --> I
  V -- same --> E
  V -- ok / carried as flags --> C[infer_codes<br/>CPT + ICD-10 + necessity check]
  C --> CL[build_claims<br/>expand PT visits] --> P[fetch_plan_data<br/>insurer APIs, retry on 504]
  P --> O[determine_cob_order<br/>rule chain + rationale] --> A[check_preauth<br/>per CPT / visit]
  A --> S[optimize<br/>simulate every claim order<br/>+ what-ifs + COB-clause sensitivity]
  S --> R{audit<br/>independent checks}
  R -- invariant violated --> F[fallback: chronological order<br/>flag human review] --> R
  R -- ok --> G[generate outputs]
```

* **Blackboard + dependency-driven scheduler** (`duco/agent.py`): each *skill* declares the facts it `requires` / `provides`; the scheduler runs the
  highest-priority skill that is ready. Skills are **re-queued** by deleting the facts they produced — that is how loops happen.
* **Reflection / validation loops**: OCR output is checked arithmetically (qty × rate = amount, Σ lines = total, #visits = #dates, CPT ↔ MRI findings,
  laterality, patient names). Retry-able failures send the agent back to OCR with a *different preprocessing strategy* (grayscale → 2× upscale → binarise → deskew search).
* **Tool use with failure handling**: insurer endpoints are only reachable through `MockInsurerAPI`; the first `get_accumulators` call per insurer
  times out (simulated 504) and the agent retries — visible in the trace.
* **Self-audit** (`duco/reflect.py`): money conservation, indemnity principle, accumulator caps, secondary ≤ balance, deterministic re-run, and an
  independent closed-form recomputation of the first claim's primary payment. A failed audit triggers a re-plan.
* **Explicit, versioned plan** (`duco/planner.py`): goals → steps with reasons; refined after the request is understood (e.g. letters skipped if nobody asked) and
  re-planned on failures (OCR retry, API outage, audit failure, human edits). Plan history is part of the trace.
* **Dynamic tool selection**: the next skill is chosen by score (priority + work it unblocks − failure penalty) with the rationale logged; the first OCR strategy comes from measured
  image quality (resolution / sharpness / contrast); after a failed validation the planner picks the most promising *untried* strategy for that failure profile, and if every attempt is imperfect the **best-scoring attempt** is kept.
* **Phase state machine + shared-state diffs**: every phase change (INTAKE → EXTRACTION → VALIDATION → REVIEW → CODING → … → DONE, including back-transitions) and every change to the shared blackboard is logged.
* **Retries & degraded mode**: insurer calls retry with (simulated) exponential backoff; if an insurer stays down the agent falls back to a cached policy snapshot and flags every result as unverified.
* **Human-review checkpoint**: the agent can pause after validation; edited fields are merged, re-validated, downstream facts are invalidated and recomputed (`DuCOAgent.apply_review`).
* **No LLM required**: the planner is deterministic and rule-based so results are reproducible offline. (Honest note: this is "agentic" in control flow —
  state, tools, reflection, replanning — not LLM-driven. A vision-LLM extractor or LLM planner can be dropped in behind the same tool/skill interfaces.)

## 3. COB logic (`duco/cob.py`)

1. **Order of benefits** (NAIC-style chain, with rationale in the report): own-employer (policyholder) plan is primary over dependent coverage →
   birthday rule (children only; n/a for spouses) → longer coverage. Result: **Aarav's surgery → Plan B (Insurer2) first, Plan A (Insurer1) second; Priya's PT → Plan A first, Plan B second.**
2. **Primary adjudication**: allowed amount → visit limits / pre-auth denials → family deductible (remaining after accumulators) → co-insurance →
   **OOP-maximum cap** (plan pays 100% beyond it) → **sum-insured cap**.
3. **Secondary adjudication**: computes its *normal* benefit on its own accumulators, then applies the plan's COB clause against the remaining patient balance:
   `traditional` (pays the whole balance) · `standard` (lesser of normal benefit and balance) · `non_duplication` (normal benefit − primary payment).
4. **Cross-plan deductible interaction**: both claims draw on the same family deductibles/OOP maximums, so **claim processing order changes the result**
   (₹66,500 vs ₹67,500). The agent simulates every order and picks the cheapest (ties → chronological).
5. **Sensitivity**: the secondary insurer's COB clause moves the answer from ₹0 to ₹70,500 — the report shows the whole range and tells the family to get the clause in writing.
6. **Risk scenarios**: surgery without pre-auth, PT retro-auth refused.

All arithmetic uses `Decimal` (paise precision), Indian digit grouping in output.

## 4. Multi-modal extraction (`duco/tools/extraction.py`)

* **Scanned invoice (PNG, rotated/noisy, hand-written margin notes)** → Tesseract with 4 selectable strategies; line items, total, dates of service, margin notes ("chronic low back pain") parsed with regexes.
  The invoice prints **no codes**: the agent infers CPT 97161 (evaluation) and 97110 (therapeutic exercise) and ICD-10 M54.50 (+ G89.29) with confidence + rationale.
* **Surgeon estimate (JPG)** → CPT lines, amounts (Indian grouping), laterality, DOS, surgeon, facility.
* **MRI report (PDF)** → text layer via pdfplumber (OCR fallback for scanned PDFs) → findings (complete ACL tear, medial meniscus posterior-horn tear, effusion, right knee) → ICD-10 S83.511A, S83.241A, M25.461.
* **Voice-to-text query** → intents (who pays first / out-of-pocket / pre-auth letters).
* Cross-document check: MRI findings must corroborate CPT 29888 & 29881, laterality and patient names must match.

## 4b. Dashboard (`app.py`, Streamlit)

`streamlit run app.py` - patient-friendly UI over `duco/service.py` (no business logic in the UI):

1. **Upload** the four inputs (or "Use sample case"). Sidebar: **configurable mock policy assumptions** (deductibles, co-insurance, OOP caps, COB clause, PT limits…) and an insurer-API-outage simulator.
2. **Review checkpoint**: editable extracted fields (invoice lines + CPT confirmation, service dates, estimate lines, MRI findings), OCR attempts and validation results, flagged items. Approve → agent re-plans and computes.
3. **Results** (7 tabs): plain-language summary + to-do list · who pays first (primary/secondary cards + rule trace) · claim-wise breakdown, what-ifs, COB-clause sensitivity ·
   authorization status + downloadable letters (PDF / zip) · **interactive cost-flow** (hover/click) · **agent trace** (plan, tool selection, validation, retries, decisions, state transitions, JSON download) · codes, assumptions, self-audit.
4. A mock-assumptions warning is shown on every stage and in the footer.

Verification status: logic is covered by the test-suite (service layer end-to-end, human edit → re-plan, degraded mode) and `tests/test_app_smoke.py`, which executes `app.py` against a recording fake `streamlit`
(upload → review → results, all tabs). The interactive Sankey was rendered and exercised in headless Chromium. Real Streamlit rendering must be checked by running `streamlit run app.py`.

## 4c. Audio briefing (offline, validated)

`duco/outputs/tts.py` tries engines in order and keeps the first one whose output validates (≥ 5 s, not silent):
`say` (macOS built-in, prefers an Indian-English voice such as *Rishi*) → `espeak-ng` (`en-in`) → `flite` → `ffmpeg` with libflite → `pyttsx3` → `gTTS`.
**gTTS is opt-in only** (`DUCO_ALLOW_NETWORK_TTS=1`) because it would send the health summary to a web service. `DUCO_TTS=off|say|espeak|…` forces a choice.
Every attempt (and why it was skipped) is written to the agent trace. The dashboard plays the file with `st.audio` and *always* offers a **read-aloud player in the browser** (Web Speech API, sentence highlighting,
voice + speed controls, no network) as a fallback. Verified here with the `ffmpeg-flite` engine (115 s WAV, non-silent); the macOS `say` path is implemented but could not be run in the Linux sandbox - please try it on your Mac.

## 4d. Evaluation set (`eval/`)

`python -m eval.run_eval [--only id,id] [--allow-fallback] [--out docs/eval]` generates documents from **specs with known ground truth**, runs the full agent, and scores six categories:
extraction (field-level, incl. inferred CPT/ICD-10), COB roles + processing order, **payments to the paisa**, authorization requirements, deliverables, resilience.

* 12 document cases (baseline, 8 / 22 PT visits, left knee + lateral meniscus, ACL-only, traditional / non-duplication COB, high deductible + low OOP cap, sum-insured exhausted, low co-insurance,
  noisy low-resolution scans, persistent insurer outage) + 5 pure order-of-benefits cases (spouse, both-employed, child birthday rule, same birthday, unknown birthday).
* Expected values come from `eval/oracle.py` - an independent exact-fraction re-implementation fed only with the *specification* - plus **hand-calculated goldens** (₹66,500 baseline; ₹67,500 where surgery-first beats the chronological order; ₹0 for traditional COB).
* Real OCR only by default: simulated sidecar transcripts are *not* shipped, so a misread fails the case (`--allow-fallback` lifts that). A mutation test (`tests/test_eval.py`) proves the evaluation fails when the engine is deliberately broken.
* Latest committed result: `docs/eval/eval_report.md` (17/17 cases, 479/479 checks on this Linux/Tesseract setup). All data are synthetic and plan values are mock assumptions: this measures internal correctness and robustness, not real-world accuracy.
* Writing the cases found and fixed two real gaps: lateral meniscus tears were not coded (S83.25x), and the birthday rule for children was only a placeholder.

## 5. Mock data & assumptions (please read)

* `data/` holds the four mock inputs (regenerate with `python -m duco.mock_data`).
* **All plan parameters are assumptions** in `config/plans.json` (deductibles, co-insurance, OOP caps, sum insured, PT limits, pre-auth thresholds, COB clause per plan), served via a mock API.
* Allowed amount = billed; deductible/OOP are family floaters; a secondary plan credits the deductible/co-insurance it applied in its normal-benefit calculation.
* In India COB is largely **contractual** (no single prescribed order-of-benefits rule); the NAIC-style chain is used because the brief is CPT/COB-based. ICD-10-CM codes are US-style.
* CPT/ICD lookup is a small curated table, **not** a licensed code set. CPT 29881 billed with 29888 may attract bundling/multiple-procedure edits — flagged in the report, mock payers apply no reduction.
* Audio: the script is always generated; audio needs gTTS (internet), pyttsx3 or espeak-ng installed.

## 6. Repository workflow

* Private repo, no direct pushes to `main` — feature branches + PRs, semantic commits (`.githooks/commit-msg` enforces Conventional Commits, `.githooks/pre-push` blocks pushes to `main`).
* `scripts/create_branches.sh` builds the feature-branch history locally with **your** git identity; `scripts/publish.sh` creates the private repo, adds collaborators, enables branch protection when the plan allows it, and opens the PRs.
* CI (`.github/workflows/ci.yml`) installs Tesseract and runs the test-suite on every PR.

## 7. Layout

```
duco/agent.py            scheduler, skills, tool-calling wrapper, re-planning, review checkpoint
duco/planner.py          versioned plan, dynamic skill / OCR-strategy selection, attempt scoring
duco/service.py          UI-facing session API (upload -> review -> results), tables for the dashboard
app.py                   Streamlit dashboard
duco/cob.py              COB order rules, adjudication, simulation, optimiser
duco/reflect.py          independent audit
duco/validate.py         document & cross-document validation
duco/tools/              extraction (OCR/PDF/text), coding (CPT/ICD), mock insurer API
duco/outputs/            sankey (PNG/SVG + interactive HTML), letters (PDF), briefing (script + TTS), report
config/plans.json        mock plan parameters
eval/                    evaluation set: oracle, cases, harness
tests/                   COB maths, extraction, validation, TTS, eval, end-to-end + replanning tests
```
