# DuCO-Agent report: Priya & Aarav Sen

_Generated for 2026-11-23 · all amounts in INR · based on MOCK plan data and the four input files_

## 1. The answer

| Bill | Billed | Pays first | Pays second | Insurers pay | **You pay** |
|---|---|---|---|---|---|
| Aarav - ACL reconstruction + medial meniscectomy | ₹4,50,000 | Insurer2 (₹3,76,000) | Insurer1 (₹29,000) | ₹4,05,000 | **₹45,000** |
| Priya - physiotherapy | ₹30,000 | Insurer1 (₹4,500) | Insurer2 (₹4,000) | ₹8,500 | **₹21,500** |
| **Total** | **₹4,80,000** | | | **₹4,13,500** | **₹66,500** |

![cost flow](cost_flow.png)

## 2. Which plan is primary? (COB determination)

**Aarav - ACL reconstruction + medial meniscectomy** → Plan B (Insurer2) primary, Plan A (Insurer1) secondary.  
Aarav is the policyholder on Plan B and only a dependent on Plan A, so Plan B pays first.

- 1. Own-employer plan (policyholder) is primary over dependent coverage: applies - Plan A: dependent (spouse), Plan B: policyholder

**Priya - physiotherapy** → Plan A (Insurer1) primary, Plan B (Insurer2) secondary.  
Priya is the policyholder on Plan A and only a dependent on Plan B, so Plan A pays first.

- 1. Own-employer plan (policyholder) is primary over dependent coverage: applies - Plan A: policyholder, Plan B: dependent (spouse)

> Note: in India COB is largely contractual (IRDAI does not prescribe a single order-of-benefits rule like the US NAIC model). This system applies the NAIC-style chain requested in the brief; confirm each insurer's own COB/"other insurance" clause.

## 3. How each number was calculated

Claims are processed in the order **PT → SX** (chosen by simulating every order, see §4). Deductibles and OOP maximums are shared by the whole family within a plan, so order matters.

### Priya - physiotherapy - billed ₹30,000

**Step 1 - Insurer1 (primary)**

| Item | Amount |
|---|---|
| Allowed amount (billed × plan allowed-ratio) | ₹30,000 |
| Deductible applied | ₹25,000 |
| Co-insurance borne by patient (after deductible) | ₹500 |
| **Insurer1's normal benefit** | **₹4,500** |
| Patient balance after primary | ₹25,500 |

**Step 2 - Insurer2 (secondary)**

| Item | Amount |
|---|---|
| Allowed amount (billed × plan allowed-ratio) | ₹30,000 |
| Deductible applied | ₹25,000 |
| Co-insurance borne by patient (after deductible) | ₹1,000 |
| **Insurer2's normal benefit** | **₹4,000** |
| Patient balance left by primary | ₹25,500 |
| COB clause `standard`: pays lesser of its normal benefit (₹4,000) and remaining balance (₹25,500) | |
| **Insurer2 actually pays (secondary)** | **₹4,000** |
| **Patient pays** | **₹21,500** |

### Aarav - ACL reconstruction + medial meniscectomy - billed ₹4,50,000

**Step 1 - Insurer2 (primary)**

| Item | Amount |
|---|---|
| Allowed amount (billed × plan allowed-ratio) | ₹4,50,000 |
| Deductible applied | ₹0 |
| Co-insurance borne by patient (after deductible) | ₹90,000 |
| Out-of-pocket maximum reached → plan covers excess | ₹16,000 |
| **Insurer2's normal benefit** | **₹3,76,000** |
| Patient balance after primary | ₹74,000 |

**Step 2 - Insurer1 (secondary)**

| Item | Amount |
|---|---|
| Allowed amount (billed × plan allowed-ratio) | ₹4,50,000 |
| Deductible applied | ₹0 |
| Co-insurance borne by patient (after deductible) | ₹45,000 |
| **Insurer1's normal benefit** | **₹4,05,000** |
| Patient balance left by primary | ₹74,000 |
| COB clause `non_duplication`: normal benefit ₹4,05,000 minus primary payment ₹3,76,000 = ₹29,000, capped at remaining balance ₹74,000 | |
| **Insurer1 actually pays (secondary)** | **₹29,000** |
| **Patient pays** | **₹45,000** |

## 4. What-ifs and risks

**Processing order** (same plans, same bills):

| Order | Total out-of-pocket |
|---|---|
| PT → SX ← chosen | ₹66,500 |
| SX → PT | ₹67,500 |

**Sensitivity to the secondary insurers' COB clause** (applied to both plans):

| Secondary pays… | Total out-of-pocket |
|---|---|
| the full remaining balance (`traditional`) | ₹0 |
| lesser of its normal benefit and the balance (`standard`) | ₹21,500 |
| its normal benefit minus the primary's payment (`non_duplication`) | ₹70,500 |

_Mock plans: Insurer1 = `non_duplication`, Insurer2 = `standard`. Get the real clause in writing - it moves the answer more than anything else._

**If authorizations are missed** (insurers deny the affected services outright - worst case):

- Surgery done without pre-authorization: out-of-pocket becomes **₹4,71,500** (vs ₹66,500).
- PT retro-authorization refused: out-of-pocket becomes **₹70,550** (vs ₹66,500).

## 5. Authorizations & deadlines

- Plan A: PT visits [11, 12] exceed the no-auth limit; request retro-authorization by 2026-12-10. (17 days left)
- Plan A: submit pre-auth now - needs >= 3 working days; 16 available before 2026-12-15.
- Plan B: submit pre-auth now - needs >= 3 working days; 16 available before 2026-12-15.

## 6. Clinical coding (inferred - confirm with a certified coder)

| Source line | CPT | Description | Confidence |
|---|---|---|---|
| Physical Therapy Evaluation | 97161 | Physical therapy evaluation: low complexity | 0.92 |
| Therapeutic Exercise Session | 97110 | Therapeutic procedure, 1 or more areas, each 15 minutes; therapeutic exercises | 0.92 |
| (surgeon estimate) | 29888 | Arthroscopically aided ACL reconstruction | read directly |
| (surgeon estimate) | 29881 | Arthroscopy, knee, surgical; with meniscectomy | read directly |

| ICD-10-CM | Description | Evidence |
|---|---|---|
| S83.511A | Sprain of anterior cruciate ligament of right knee, initial encounter | MRI: complete tear of ACL |
| S83.241A | Other tear of medial meniscus, current injury, right knee, initial encounter | MRI: medial meniscus tear (posterior horn) |
| M25.461 | Effusion, right knee | MRI: joint effusion |
| M54.50 | Low back pain, unspecified | invoice margin note: 'chronic low back pain' |
| G89.29 | Other chronic pain | invoice margin note: 'chronic' |

- ⚠ 29881 is billed together with 29888 on the same knee: payers commonly apply bundling/multiple-procedure edits to arthroscopic knee codes. Ask the surgeon's billing office whether a distinct-procedure modifier (e.g. -59/XS) is required and whether Insurer1/Insurer2 reduce the second procedure. (Not verified against current edits; mock payers here apply no reduction.)
- ⚠ PT evaluation complexity not stated: 97161 (low complexity) assumed.

## 7. Document extraction & validation

- invoice OCR attempt 1: strategy `grayscale_psm6`, confidence 89.2, validation score 100
- estimate OCR attempt 1: strategy `upscale2x_autocontrast_psm4`, confidence 90.8, validation score 100

- cross_document: **info** - MRI findings (complete ACL tear, medial meniscus tear, right knee) corroborate CPT 29888 + 29881

## 8. Self-audit of the arithmetic

- ✅ [PT] conservation: primary + secondary + patient = billed
- ✅ [PT] no negative payments
- ✅ [PT] indemnity: insurers never pay more than billed
- ✅ [PT] secondary pays no more than the balance it faced
- ✅ [PT] primary plan role matches COB determination
- ✅ [SX] conservation: primary + secondary + patient = billed
- ✅ [SX] no negative payments
- ✅ [SX] indemnity: insurers never pay more than billed
- ✅ [SX] secondary pays no more than the balance it faced
- ✅ [SX] primary plan role matches COB determination
- ✅ [Plan A] deductible applied <= remaining deductible
- ✅ [Plan A] out-of-pocket maximum respected
- ✅ [Plan A] sum insured not exceeded
- ✅ [Plan B] deductible applied <= remaining deductible
- ✅ [Plan B] out-of-pocket maximum respected
- ✅ [Plan B] sum insured not exceeded
- ✅ [PT] independent closed-form primary payment matches
- ✅ simulation is deterministic

## 9. Assumptions & limitations

- Plan parameters (deductibles, co-insurance, OOP caps, COB clauses, pre-auth thresholds) are **mock values** in `config/plans.json`, served through a mock insurer API.
- Allowed amount = billed amount (allowed_ratio 1.0); no network discounts, GST, room-rent proportionate deductions or non-payable items are modelled.
- Deductible/OOP accumulators are family-floater. A secondary plan credits the deductible and co-insurance it applied in its normal-benefit calculation.
- Pre-authorization outcomes are assumed granted in the base case; §4 shows the downside if they are not.
- CPT/ICD codes are inferred from a small curated lookup; ICD-10-CM codes are US-style and Indian insurers may expect WHO ICD-10 / their own procedure lists.
- Document extraction uses local OCR (Tesseract) + pdfplumber; a production system would add a vision-LLM extractor and human review of low-confidence fields.
- The planner is deterministic and rule-based (no LLM calls), so it runs offline and is reproducible; an LLM planner could replace `DuCOAgent.run`'s scheduler without changing the tools.

## 10. Files

- `cost_flow.png` - cost_flow_png
- `cost_flow.svg` - cost_flow_svg
- `cost_flow_interactive.html` - cost_flow_interactive
- `letter_1_preauth_primary_insurer_surgery.pdf` - letter_primary
- `letter_2_preauth_secondary_insurer_surgery.pdf` - letter_secondary
- `letter_3_retro_auth_pt_visits.pdf` - letter_pt_retro
- `patient_briefing_script.txt` - briefing_script
- _No TTS engine was available in this environment, so only the audio **script** was written (`patient_briefing_script.txt`); install gTTS/pyttsx3/espeak-ng and re-run to get audio._
