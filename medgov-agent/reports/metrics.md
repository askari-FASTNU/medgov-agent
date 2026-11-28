# Model evaluation

- Data: MIMIC-IV-ED Demo v2.2, 222 ED stays from 64 patients
- NER backend: `biobert-hf`
- Features: 76 (63 symptom flags, 13 extra NER terms)
- Targets: 13 medicine classes given in at least 12 stays; 56 stays got none of them
- Stays where no symptom was found in the chief complaint: 3

## Cross-validation: 5-fold GroupKFold by patient, 3 repeat(s) (mean ± std)

Folds are split by patient, so no patient appears in both training and test data.

| Model | Macro ROC-AUC | Micro AP | Micro F1 @0.5 | Top-1 hit | Top-3 hit |
|---|---|---|---|---|---|
| Baseline: most common class | 0.500 ± 0.000 | 0.226 ± 0.000 | 0.000 ± 0.000 | 0.398 ± 0.000 | 0.759 ± 0.000 |
| Random Forest | 0.585 ± 0.009 | 0.230 ± 0.008 | 0.297 ± 0.010 | 0.450 ± 0.035 | 0.761 ± 0.012 |
| SVM (RBF) | 0.468 ± 0.019 | 0.241 ± 0.014 | 0.056 ± 0.013 | 0.448 ± 0.011 | 0.721 ± 0.008 |
| Gradient Boosting | 0.520 ± 0.008 | 0.230 ± 0.011 | 0.191 ± 0.007 | 0.450 ± 0.029 | 0.741 ± 0.021 |
| **Soft-voting ensemble** | 0.568 ± 0.008 | 0.250 ± 0.006 | 0.184 ± 0.026 | 0.472 ± 0.023 | 0.737 ± 0.017 |
| Ensemble, symptoms + triage vitals | 0.550 ± 0.007 | 0.282 ± 0.007 | 0.179 ± 0.009 | 0.474 ± 0.020 | 0.769 ± 0.014 |

Top-1 hit = the class ranked first was actually given (stays that got at least one class).
Top-3 hit = at least one of the three highest-ranked classes was given.

Classes whose out-of-fold AUC is below the policy's `min_class_auc` are never shown to users (guardrail G2b).

## Per-class ROC-AUC (ensemble, out-of-fold)

| Class | Stays | AUC |
|---|---|---|
| Anti-seizure medicine (`anticonvulsant`) | 15 | 0.714 |
| Electrolyte replacement (`electrolyte`) | 12 | 0.656 |
| Opioid pain relief (`opioid_analgesic`) | 66 | 0.607 |
| Antibiotic or antiviral (`anti_infective`) | 65 | 0.601 |
| Sedative (benzodiazepine or anaesthetic) (`sedative`) | 28 | 0.590 |
| Insulin or glucose (`insulin_glucose`) | 17 | 0.568 |
| Blood thinner / antiplatelet (`antithrombotic`) | 24 | 0.568 |
| Anti-nausea / anti-vomiting (`antiemetic`) | 28 | 0.565 |
| Diuretic (water tablet) (`diuretic`) | 17 | 0.541 |
| Heart rate or blood pressure medicine (`cardiovascular`) | 29 | 0.537 |
| Stomach acid suppressant / antacid (`gi_acid_suppressant`) | 20 | 0.482 |
| Antipsychotic (`antipsychotic`) | 12 | 0.472 |
| Pain and fever relief (non-opioid) (`analgesic_antipyretic`) | 39 | 0.449 |
