# 🩺 DuCO-Agent

**An agentic, multi-modal assistant for families with dual health coverage.**
It reads messy real-world documents, works out which insurer pays first, calculates what the family will actually pay (in ₹), and prepares the paperwork that prevents claim rejections.

> **Case study:** Priya and Aarav Sen (Mumbai) each have an employer health plan and have cross-enrolled each other. Aarav needs ACL reconstruction surgery (₹4,50,000); Priya has an unpaid physiotherapy bill (₹30,000).
> **Result with the mock plans:** bills ₹4,80,000 → insurers pay ₹4,13,500 → **the family pays about ₹66,500** (surgery ₹45,000 · physiotherapy ₹21,500).

<p align="center">
  <img src="docs/screenshots/cost_flow_interactive.png" alt="Interactive cost-flow diagram" width="640">
</p>

---

## Contents
1. [Highlights](#1-highlights)
2. [Quick start](#2-quick-start)
3. [The dashboard](#3-the-dashboard)
4. [What the agent produces](#4-what-the-agent-produces)
5. [How the agent works](#5-how-the-agent-works)
6. [Coordination-of-benefits logic](#6-coordination-of-benefits-logic)
7. [Mock data and assumptions](#7-mock-data-and-assumptions)
8. [Project layout](#8-project-layout)
9. [Testing](#9-testing)
10. [Git workflow](#10-git-workflow)
11. [Troubleshooting](#11-troubleshooting)
12. [Limitations](#12-limitations)
13. [Roadmap](#13-roadmap)

---

## 1. Highlights

| | |
|---|---|
| **Agentic control flow** | An explicit, versioned **plan**; dynamic selection of the next skill and of the OCR strategy; reflection and validation loops; retries with backoff; re-planning; a phase state machine; shared-state diffs after every step. Not a fixed pipeline. |
| **Multi-modal intake** | Scanned invoice (image), surgeon's estimate (image), MRI report (PDF), voice-to-text query (text). The invoice prints no medical codes, so the agent **infers CPT and ICD-10 codes** with a confidence and a rationale. |
| **Exact INR maths** | `Decimal` arithmetic with Indian digit grouping. Deductibles, co-insurance, out-of-pocket maximums, sum-insured caps, PT visit limits, pre-authorization denials, and three secondary-payer (COB) clauses. |
| **Optimises the outcome** | Deductibles and caps are shared across both claims, so **processing order changes the answer**. The agent simulates every order and picks the cheapest. |
| **Human in the loop** | After extraction the agent pauses. You correct any field, confirm CPT codes, and approve; the agent re-plans and recomputes everything downstream. |
| **Self-auditing** | An independent audit re-checks money conservation, the indemnity principle, accumulator caps, and re-derives the first payment in closed form. A failed audit triggers a fallback re-plan. |
| **Patient-friendly outputs** | Plain-language summary, interactive cost-flow diagram, three ready-to-send PDF letters, an audio-briefing script, and a full agent trace. |

---

## 2. Quick start

### Requirements
* Python 3.10+ (developed on 3.12)
* **Tesseract OCR** binary
  * macOS: `brew install tesseract`
  * Ubuntu/Debian: `sudo apt install tesseract-ocr`

### Install and run
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

streamlit run app.py          # dashboard  →  http://localhost:8501
python main.py                # command line: writes everything to ./output
python -m unittest discover -s tests -t .      # run the test-suite (50 tests, ~3 min)
```

### First run in the dashboard
1. Click **Use sample case**.
2. In **Check what the agent read**, review the extracted fields (edit anything if you like) and click **Approve and calculate**.
3. Explore the seven result tabs. Start with **Who pays first**, then **Cost flow** and **Agent trace**.

### CLI options
```bash
python main.py --out output --today 2026-11-23 --no-faults --quiet
```
| Flag | Meaning |
|---|---|
| `--data DIR` | Folder with the four input files (generated if missing) |
| `--out DIR` | Output folder (default `output`) |
| `--today DATE` | "Today" for deadline maths (the sample documents are dated around 2026-11-23) |
| `--no-faults` | Disable the simulated insurer-API timeout |
| `--quiet` | Suppress the live trace |

---

## 3. The dashboard

`app.py` is a thin Streamlit UI over `duco/service.py`; all logic lives in the backend.

**Sidebar:** every policy assumption is editable (deductible and amount already met, co-insurance, out-of-pocket maximum, sum insured, PT visit limits, and how each plan pays when it is the *second* insurer), plus a simulator for insurer-API outages.

| Stage | What you do |
|---|---|
| **1 · Upload** | Upload the invoice, surgeon estimate, MRI PDF and your question, or load the sample case. |
| **2 · Review** | Human checkpoint. Editable invoice lines, service dates, estimate lines and MRI findings; confirm CPT codes; see OCR attempts, validation results and flagged items. |
| **3 · Results** | Seven tabs, below. |

| Results tab | Content |
|---|---|
| 📋 **Summary** | Plain-language answer, a to-do checklist, and the audio-briefing script |
| ⚖️ **Who pays first** | Primary / secondary / you cards per bill, the rule that decided it, and every rule checked in order |
| 💰 **Cost breakdown** | Step-by-step arithmetic per bill, what-if tables (claim order, second-insurer clause, missed authorizations) |
| 📨 **Authorizations & letters** | Status and deadlines; download each PDF letter or all as a zip |
| 🌊 **Cost flow** | Interactive diagram: hover a band for details, click a box to follow its money |
| 🧠 **Agent trace** | Plan versions, plan steps, state transitions, and every event (filterable, downloadable) |
| 📚 **Codes & assumptions** | Inferred CPT/ICD-10 codes, the assumptions used, self-audit results, known limits |

A warning that all figures rely on **configurable mock policy assumptions** is shown on every stage and in the footer.

---

## 4. What the agent produces

All files are written to `output/` (a committed example is in `docs/sample_output/`).

| File | Description |
|---|---|
| `report.md`, `financial_breakdown.json` | Full explanation of every number, what-ifs, deadlines, codes, validation log, audit results, assumptions |
| `cost_flow.png` / `.svg` | Static Sankey diagram |
| `cost_flow_interactive.html` | Self-contained interactive diagram (no network, no libraries) |
| `letter_1_preauth_primary_insurer_surgery.pdf` | Pre-authorization request to the **primary** insurer (CPT 29888 + 29881) |
| `letter_2_preauth_secondary_insurer_surgery.pdf` | Pre-authorization and COB notice to the **secondary** insurer |
| `letter_3_retro_auth_pt_visits.pdf` | Retrospective authorization for PT visits beyond the no-authorization limit |
| `patient_briefing_script.txt` | ≈2-minute plain-language briefing with rupees read as words ("four lakh eighty thousand"). An audio file is created only if a text-to-speech engine is installed (see [Roadmap](#13-roadmap)) |
| `agent_trace.md` / `.json` | Plan history, state transitions and every event |

> **Letters never invent clinical facts.** Anything the documents do not contain (surgeon's examination findings, conservative treatment tried, patient date of birth…) is left as a highlighted `[field]` for the surgeon or patient to complete and sign.

---

## 5. How the agent works

```mermaid
flowchart TD
  P[Planner: versioned plan] --> Q[read_query]
  Q --> I[extract_invoice<br/>OCR strategy chosen from image quality]
  Q --> E[extract_estimate]
  Q --> M[extract_mri<br/>PDF text, OCR fallback]
  I & E & M --> V{validate_documents<br/>reflection}
  V -- "retry-able issue:<br/>next untried strategy" --> I
  V -- same --> E
  V -- ok --> H{{Human review checkpoint}}
  H -- "edits: re-validate,<br/>invalidate downstream" --> V
  H -- approved --> C[infer_codes<br/>CPT, ICD-10, necessity]
  C --> CL[build_claims] --> F[fetch_plan_data<br/>insurer APIs, retries,<br/>degraded mode]
  F --> O[determine_cob_order] --> A[check_preauth]
  A --> S[optimize<br/>every claim order + what-ifs]
  S --> R{audit}
  R -- fails --> FB[fallback: chronological order] --> R
  R -- ok --> G[generate outputs]
```

* **Blackboard and scheduler** (`duco/agent.py`): each *skill* declares the facts it `requires` and `provides`. The scheduler picks the next ready skill; skills are re-queued by invalidating the facts they produced, which is how loops happen.
* **Planner** (`duco/planner.py`): builds and versions the plan (e.g. v2 after the request is understood, letters skipped if nobody asked); scores ready skills by priority, how much work they unblock and past failures; picks the first OCR strategy from measured resolution, sharpness and contrast; after a failed validation chooses the most promising *untried* strategy for that failure profile, and keeps the best-scoring attempt if all are imperfect.
* **Reflection** (`duco/validate.py`, `duco/reflect.py`): quantity × rate = amount, line sum = total, visits = dates, CPT ↔ MRI findings, laterality, patient names; then an arithmetic audit of the final result.
* **Tool use and failure handling**: insurer data only through `MockInsurerAPI`. The first `get_accumulators` call times out (simulated); the agent retries with simulated backoff. If an insurer stays down, it falls back to a cached snapshot and flags every result as *unverified*.
* **Observability**: every phase transition, plan change, tool selection, tool call, validation, retry, decision and shared-state change is logged to the trace.
* **No LLM required.** The planner is deterministic and rule-based, so runs are reproducible and work offline. The same skill and tool interfaces can host an LLM planner or a vision extractor later.

---

## 6. Coordination-of-benefits logic

`duco/cob.py` (pure functions, exact decimals).

**1 · Who pays first** (NAIC-style rule chain, with the reasoning recorded)
1. The plan covering the patient as **policyholder** is primary over dependent coverage.
2. Birthday rule for dependent children (not applicable to spouses).
3. Longer-standing coverage.

→ Aarav's surgery: **Insurer2 (Plan B)** pays first, Insurer1 second. Priya's physiotherapy: **Insurer1 (Plan A)** first, Insurer2 second.

**2 · Primary payment:** allowed amount → visit-limit and authorization denials → family deductible → co-insurance → **out-of-pocket maximum** (plan pays 100% beyond it) → **sum-insured cap**.

**3 · Secondary payment:** computes its *normal* benefit on its own accumulators, then applies its COB clause to the patient's remaining balance:

| Clause | Secondary pays… |
|---|---|
| `traditional` | the whole remaining balance |
| `standard` | the lesser of its normal benefit and the remaining balance |
| `non_duplication` | its normal benefit **minus** what the primary paid (never more than the balance) |

**4 · Claim order matters.** Both claims draw on the same family deductibles and caps, so the agent simulates every processing order (here ₹66,500 vs ₹67,500) and chooses the cheapest, preferring chronological order on ties.

**5 · Sensitivity and risk.** The report shows how the result moves with the second insurer's clause (₹0 to ₹70,500 for the sample) and what happens if surgery pre-authorization is missed or PT retro-authorization is refused.

> In India, COB is largely **contractual** rather than governed by one prescribed order-of-benefits rule. The NAIC-style chain follows the brief; always check each policy's "other insurance" clause.

---

## 7. Mock data and assumptions

> ⚠️ **Every insurance figure is an estimate based on mock, configurable assumptions. Nothing here is a coverage decision.**

Plan parameters live in `config/plans.json` and are served only through the mock insurer API (editable in the dashboard sidebar):

| Parameter | Plan A (Insurer1, Priya) | Plan B (Insurer2, Aarav) |
|---|---|---|
| Family deductible (already met) | ₹30,000 (₹5,000) | ₹25,000 (₹0) |
| Insurer pays after deductible | 90% | 80% |
| Out-of-pocket maximum (already used) | ₹1,50,000 (₹5,000) | ₹1,00,000 (₹0) |
| Sum insured | ₹8,00,000 | ₹10,00,000 |
| Pays as 2nd insurer | non-duplication | standard |
| PT visits per year / without authorization | 20 / 10 | 15 / 12 |
| Pre-auth for CPT 29888, 29881 | required (≥ 3 working days) | required (≥ 3 working days) |

Other assumptions: allowed amount = billed amount; deductibles and caps are family floaters; a secondary plan credits the deductible and co-insurance it applied in its normal-benefit calculation; authorizations are assumed granted in the base case.

**Sample documents** (`data/`, regenerate with `python -m duco.mock_data`): a skewed, noisy, hand-annotated PT invoice; a surgeon's billing sheet; an MRI report PDF; the voice-to-text query. Fonts are bundled (`duco/assets/fonts`) so images are identical on every OS.

**Fallback transcripts.** Each mock image ships with a `*.ocr.txt` transcript. The agent uses it **only** after every real OCR strategy has failed, says so loudly in the trace and review screen, and never applies it to files you upload.

**Codes.** CPT/ICD-10 come from a small curated lookup (not a licensed code set). CPT 29881 billed with 29888 may attract bundling or multiple-procedure edits; this is flagged in the report, and the mock payers apply no reduction.

---

## 8. Project layout

```
app.py                    Streamlit dashboard
main.py                   command-line entry point
config/plans.json         mock plan parameters
data/                     sample inputs (+ fallback transcripts)
duco/
  agent.py                scheduler, skills, tool calls, re-planning, review checkpoint
  planner.py              versioned plan, dynamic skill / OCR-strategy selection
  service.py              UI-facing session API (upload → review → results)
  cob.py                  order of benefits, adjudication, simulation, optimiser
  reflect.py              independent arithmetic audit
  validate.py             document and cross-document validation
  mock_data.py, fonts.py  sample-document generator, cross-platform fonts
  tools/                  extraction (OCR / PDF / text), coding (CPT, ICD-10), mock insurer API
  outputs/                sankey (PNG/SVG + interactive HTML), letters (PDF), briefing, report
tests/                    unit, integration, UI-smoke tests
scripts/                  create_branches.sh, publish.sh
docs/                     sample output and screenshots
```

---

## 9. Testing

```bash
python -m unittest discover -s tests -t .
```
50 tests cover: COB mathematics (hand-calculated cases and randomised invariants), extraction and validation, coding, the planner, the full agent run (including OCR retry, audit fallback, dynamic strategy selection, degraded mode), the human-edit → re-plan flow, and a UI smoke test that executes `app.py` against a recording stand-in for `streamlit`.

> The UI smoke test proves the UI code paths and backend integration; it does not replace opening the real dashboard once with `streamlit run app.py`.

---

## 10. Git workflow

* Private repository, **no direct commits to `main`**: feature branches and pull requests, Conventional Commits.
* `.githooks/commit-msg` enforces commit-message format; `.githooks/pre-push` blocks pushes to `main`.
* `scripts/create_branches.sh` builds the stacked feature-branch history locally with **your** git identity.
* `scripts/publish.sh` creates the private repo, invites collaborators, tries to enable branch protection, and opens the stacked PRs (needs the GitHub CLI; set `SHREYAS_GH` and `VINAY_GH` to the reviewers' GitHub usernames).
* CI (`.github/workflows/ci.yml`) installs Tesseract and runs the test-suite on every PR.

> Branch protection on *private* repositories needs a paid GitHub plan; on the free plan the hooks and the PR-only workflow still prevent direct commits.

---

## 11. Troubleshooting

| Symptom | Fix |
|---|---|
| `TesseractNotFoundError` or very low OCR confidence | Install Tesseract (`brew install tesseract`) and check `tesseract --version` |
| Tests fail with "no invoice line items parsed" | Delete old images and regenerate: `rm -rf data && python -m duco.mock_data` |
| Review screen says a **SIMULATED transcript** was used | Real OCR failed on this machine; check Tesseract, then re-run |
| `ModuleNotFoundError: streamlit` | `pip install -r requirements.txt` inside the virtual environment |
| Rupee sign shows as `Rs.` in letters | The bundled DejaVu font was not found; make sure `duco/assets/fonts` is present |
| No audio file produced | Expected unless a TTS engine is installed; the script is always written |

---

## 12. Limitations

* **Mock policy data.** Real policies add room-rent limits, network discounts, sub-limits, waiting periods and GST.
* **OCR is local Tesseract.** It is good on clean scans and weaker on poor ones; always compare the review screen with the originals.
* **Rule-based planner.** Reproducible and offline, but it only knows the rules coded into it.
* **Coding lookup is small** and US-style ICD-10-CM; Indian insurers may expect WHO ICD-10 or their own procedure lists.
* **Audio briefing** currently depends on an installed TTS engine, and the first engine tried may use the network (see Roadmap).
* **Not advice.** DuCO-Agent is a planning aid, not legal, financial or medical advice.

---

## 13. Roadmap

Planned next, in this order:

1. **Real audio briefing**
   * Offline engine selection (macOS `say`, `espeak-ng`, `flite`, `pyttsx3`) with automatic fallback.
   * Validation that the generated audio is long enough and not silent.
   * Network text-to-speech only as an explicit opt-in, since the briefing contains health information.
   * An in-browser read-aloud player in the dashboard as a no-install fallback.
2. **Evaluation set**
   * Synthetic cases with known answers: varied visit counts, left/right knee, different COB clauses, tight caps, noisy scans, API outages, and order-of-benefits edge cases (including the child birthday rule).
   * An independent reference calculator plus hand-worked totals.
   * A report scoring extraction, COB roles, payments to the paisa, authorizations, outputs and resilience, with a test that proves the evaluation fails when the engine is broken.

Later ideas: LLM-based vision extraction and planning behind the existing interfaces, policy-document upload to replace hand-edited assumptions, per-plan retro-authorization letters, persistence of sessions and edits.
