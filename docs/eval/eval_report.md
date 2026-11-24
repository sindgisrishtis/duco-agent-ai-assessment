# DuCO-Agent evaluation report

Mode: **real OCR / PDF text only (no fallback transcripts)**  
Cases passed: **17/17** · checks passed: **479/479**

| Category | Passed | Total | Rate |
|---|---|---|---|
| extraction | 192 | 192 | 100.0% |
| cob | 41 | 41 | 100.0% |
| math | 112 | 112 | 100.0% |
| auth | 12 | 12 | 100.0% |
| outputs | 120 | 120 | 100.0% |
| resilience | 2 | 2 | 100.0% |

| Case | Result | OOP (agent / expected) | Extraction | COB | Math | Auth | Outputs | s |
|---|---|---|---|---|---|---|---|---|
| baseline | ✅ | 66500.00 / 66500.00 | 16/16 | 3/3 | 10/10 | 1/1 | 10/10 | 11.4 |
| pt_8_visits | ✅ | 67500.00 / 67500.00 | 16/16 | 3/3 | 10/10 | 1/1 | 10/10 | 9.8 |
| pt_22_visits | ✅ | 67400.00 / 67400.00 | 16/16 | 3/3 | 9/9 | 1/1 | 10/10 | 11.5 |
| left_knee_lateral | ✅ | 56500.00 / 56500.00 | 16/16 | 3/3 | 9/9 | 1/1 | 10/10 | 10.7 |
| acl_only | ✅ | 56500.00 / 56500.00 | 16/16 | 3/3 | 9/9 | 1/1 | 10/10 | 10.4 |
| cob_traditional | ✅ | 0.00 / 0.00 | 16/16 | 3/3 | 10/10 | 1/1 | 10/10 | 10.5 |
| cob_non_duplication | ✅ | 67500.00 / 67500.00 | 16/16 | 3/3 | 9/9 | 1/1 | 10/10 | 11.3 |
| high_deductible_low_cap | ✅ | 40000.00 / 40000.00 | 16/16 | 3/3 | 9/9 | 1/1 | 10/10 | 10.8 |
| sum_insured_exhausted | ✅ | 3000.00 / 3000.00 | 16/16 | 3/3 | 9/9 | 1/1 | 10/10 | 11.3 |
| low_coinsurance | ✅ | 96500.00 / 96500.00 | 16/16 | 3/3 | 9/9 | 1/1 | 10/10 | 11.4 |
| noisy_scans | ✅ | 66500.00 / 66500.00 | 16/16 | 3/3 | 9/9 | 1/1 | 10/10 | 11.6 |
| insurer_api_outage | ✅ | 66500.00 / 66500.00 | 16/16 | 3/3 | 10/10 | 1/1 | 10/10 | 10.5 |
| spouse_own_plan_first | ✅ | - / - | - | 1/1 | - | - | - | 0.0 |
| both_policyholder_longer_coverage | ✅ | - / - | - | 1/1 | - | - | - | 0.0 |
| child_birthday_rule | ✅ | - / - | - | 1/1 | - | - | - | 0.0 |
| child_same_birthday_falls_to_coverage | ✅ | - / - | - | 1/1 | - | - | - | 0.0 |
| child_missing_dob_falls_to_coverage | ✅ | - / - | - | 1/1 | - | - | - | 0.0 |

## How to read this

- Expected values come from `eval/oracle.py` (an independent re-implementation fed only with the case *specification*) plus hand-calculated goldens for cases that carry `hand_oop`.
- Extraction is measured against the ground truth used to draw the documents; OCR-only mode means no simulated transcript may rescue a misread.
- All documents are synthetic and the plan parameters are mock assumptions: this measures internal correctness and robustness, not real-world accuracy.
- Order-of-benefits unit cases need no documents.
