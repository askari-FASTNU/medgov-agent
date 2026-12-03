# Model evaluation

- Data: MIMIC-IV-ED Demo v2.2, 222 ED stays from 64 patients
- NER backend: `biobert-hf`
- Features: 66 (63 symptom flags, 3 extra NER terms)
- Targets: 13 medicine classes given in at least 12 stays; 56 stays got none of them
- Stays where no symptom was found in the chief complaint: 3

## Cross-validation: 5-fold GroupKFold by patient, 3 repeat(s) (mean ± std)

Folds are split by patient, so no patient appears in both training and test data.

| Model | Macro ROC-AUC | Micro AP | Micro F1 @0.5 | Top-1 hit | Top-3 hit |
|---|---|---|---|---|---|
| Baseline: most common class | 0.500 ± 0.000 | 0.226 ± 0.000 | 0.000 ± 0.000 | 0.398 ± 0.000 | 0.759 ± 0.000 |
| Random Forest | 0.591 ± 0.011 | 0.232 ± 0.010 | 0.296 ± 0.013 | 0.446 ± 0.020 | 0.765 ± 0.021 |
| SVM (RBF) | 0.488 ± 0.023 | 0.240 ± 0.014 | 0.056 ± 0.013 | 0.432 ± 0.010 | 0.721 ± 0.008 |
| Gradient Boosting | 0.528 ± 0.009 | 0.236 ± 0.013 | 0.200 ± 0.015 | 0.464 ± 0.021 | 0.749 ± 0.016 |
| **Soft-voting ensemble** | 0.574 ± 0.010 | 0.253 ± 0.009 | 0.185 ± 0.022 | 0.476 ± 0.015 | 0.741 ± 0.020 |
| Ensemble, symptoms + triage vitals | 0.552 ± 0.011 | 0.284 ± 0.010 | 0.178 ± 0.017 | 0.472 ± 0.012 | 0.775 ± 0.003 |

Top-1 hit = the class ranked first was actually given (stays that got at least one class).
Top-3 hit = at least one of the three highest-ranked classes was given.

Classes whose out-of-fold AUC is below the policy's `min_class_auc` are never shown to users (guardrail G2b).

## Per-class ROC-AUC (ensemble, out-of-fold)

| Class | Stays | AUC |
|---|---|---|
| Anti-seizure medicine (`anticonvulsant`) | 15 | 0.693 |
| Electrolyte replacement (`electrolyte`) | 12 | 0.661 |
| Blood thinner / antiplatelet (`antithrombotic`) | 24 | 0.612 |
| Insulin or glucose (`insulin_glucose`) | 17 | 0.609 |
| Antibiotic or antiviral (`anti_infective`) | 65 | 0.607 |
| Opioid pain relief (`opioid_analgesic`) | 66 | 0.607 |
| Sedative (benzodiazepine or anaesthetic) (`sedative`) | 28 | 0.593 |
| Anti-nausea / anti-vomiting (`antiemetic`) | 28 | 0.568 |
| Heart rate or blood pressure medicine (`cardiovascular`) | 29 | 0.538 |
| Diuretic (water tablet) (`diuretic`) | 17 | 0.535 |
| Stomach acid suppressant / antacid (`gi_acid_suppressant`) | 20 | 0.509 |
| Antipsychotic (`antipsychotic`) | 12 | 0.455 |
| Pain and fever relief (non-opioid) (`analgesic_antipyretic`) | 39 | 0.444 |
