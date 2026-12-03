<div class="title-page">
<div class="course">CS5123 Applications of Blockchain &middot; Final Project Report</div>
<h1 class="title">MedGov: Blockchain-Governed Agentic AI for Emergency-Department Medicine Recommendation</h1>
<div class="author">Hasan Askari</div>
<div class="affil">MS Computer Science, FAST-NUCES Karachi</div>
<div class="affil">Instructor: Dr. Shahbaz Siddiqui</div>
<div class="affil">December 2026</div>
<div class="repo">Code: <a href="https://github.com/askari-FASTNU/medgov-agent">github.com/askari-FASTNU/medgov-agent</a></div>

<div class="abstract">
<h2>Abstract</h2>

Language-model agents that answer health questions need controls that hold even when the model does not follow its instructions, and a record that someone other than the operator can check. This project implements the architecture proposed for the course: a user prompts an AI agent, the agent submits a governance request to a blockchain layer, and only an approved request is forwarded to an NLP and machine-learning layer whose prediction the agent returns. Governance runs on a three-node MultiChain 2.3.3 network (governance authority, hospital, auditor) with per-stream write permissions and JavaScript stream filters that reject raw patient text on every node. A deterministic governance contract evaluates nine rules (role, purpose, consent, dose requests, prompt integrity, controlled substances, clinical content, red-flag escalation and replay) against a versioned policy stored on chain; the contract's SHA-256 is anchored on chain and an auditor node re-executes every decision. The ML layer runs only when it finds an approved, unexpired, unused decision for the identical prompt. It extracts symptoms with a BioBERT-based named-entity recogniser, normalises them into a {{n_features}}-dimensional multi-hot vector and ranks 13 medicine classes with a soft-voting ensemble of Random Forest, SVM and Gradient Boosting trained on MIMIC-IV-ED Demo v2.2 ({{n_stays}} emergency visits, {{n_patients}} patients). Guardrails map classes to brands sold in Pakistan without doses and send emergencies to Rescue 1122. Under patient-grouped cross-validation the ensemble reached a macro ROC-AUC of {{ens_auc}} and a top-1 hit rate of {{ens_top1}}, against {{base_top1}} for a majority-class baseline: a modest result that the governance layer handles by withholding low-confidence and unvalidated output. On the live chain, all {{n_attacks}} attack scenarios were stopped and the auditor node reproduced all {{n_decisions}} decisions.
</div>
</div>

## 1. Introduction

An agentic AI program differs from a plain chatbot in that the model decides which tools to call and the program executes them in a loop of thinking, acting and observing [14]. In a clinical setting this raises questions that prompt instructions cannot settle on their own. Who is allowed to ask the agent for what? Has the patient consented to their record being used? Will the agent refuse to give a dose, even when the user insists or tries to override its instructions? And after the fact, can anyone show which rules were applied to a given answer? A small local model such as qwen2.5:3b follows its system prompt inconsistently, so an instruction like "never give doses" is a request, not a control.

The course material frames blockchain as a governance layer for healthcare: patient data stays off chain with only hashes on chain, access control and consent are enforced by smart contracts, and every action leaves a tamper-evident audit trail [14]. The project brief (Figure 1) puts a blockchain-based governance request between the agent and the NLP/ML layer that produces the prediction.

This report describes MedGov, a working implementation of that design. Its contributions are:

1. A three-node MultiChain network in which the chain's own permissions and stream filters, not application code, decide which node may write requests, decisions, policy, consent and audit records, and keep raw patient text off the ledger.
2. A deterministic governance contract with nine rules, a versioned on-chain policy, hash anchoring of the contract code and an auditor node that re-executes every decision from chain data.
3. An ML gate that binds every prediction to exactly one approved, unexpired decision for the identical prompt, extending the "no transaction id, no approval" rule from Class Activity 8.
4. A BioBERT-based symptom extraction pipeline and an RF + SVM + GB ensemble trained on MIMIC-IV-ED Demo v2.2, evaluated with patient-grouped cross-validation.
5. An Ollama-hosted agent built on the course tutorial's tool loop, with guardrails and a web interface that shows the full governance trail for every answer.

<figure class="half">
<img src="../../Brief/Project Idea.png" alt="Project concept">
<figcaption>Figure 1. The project concept as given in the brief (Dr. Shahbaz Siddiqui, 23 November 2026).</figcaption>
</figure>

## 2. Background

**Agentic AI.** The course tutorial [14] builds a medical-information agent on Ollama with qwen2.5:3b [9]. The program sends the conversation and a list of tool descriptions to the model; the model either answers or asks for a tool by name; the program, not the model, runs the tool and appends the result; the loop repeats up to a fixed number of turns. MedGov keeps this loop and its safety rules (no diagnosis, no doses, Rescue 1122 for serious symptoms) and replaces the tutorial's knowledge-base tool with two governed tools.

**MultiChain.** MultiChain is a permissioned blockchain derived from Bitcoin Core [7]. Addresses must be granted permissions such as connect, send, receive, create and admin. Streams are append-only collections of keyed items, and a stream created with restricted writes accepts items only from addresses granted that stream's write permission [8]. Smart Filters let administrators approve JavaScript functions that every node runs against every new transaction or stream item; a stream filter can reject an item, and a rejected item is not accepted by any node [8]. MultiChain has no general-purpose contract virtual machine, so filters can accept or reject items but cannot hold state or call out. Section 4 explains how MedGov works within that limit.

**BioBERT.** BioBERT is BERT further pre-trained on PubMed abstracts and PMC full texts, and improves biomedical NER over general-domain BERT [3]. MedGov uses a BioBERT v1.1 checkpoint fine-tuned for disease NER on the BC5CDR [4] and NCBI-disease [5] corpora [6], run through the Hugging Face transformers token-classification pipeline [12]. Disease mentions in these corpora frequently cover signs and symptoms; in our data the model tags spans such as "syncope", "hypotension" and "chest pain".

**MIMIC-IV-ED Demo.** The demo is an openly available subset of MIMIC-IV-ED covering 100 patients, with the *edstays* tracking table and five data tables (*diagnosis*, *medrecon*, *pyxis*, *triage*, *vitalsign*), released under the Open Database License [1, 2]. {{n_patients}} of the 100 patients have emergency-department stays, giving {{n_stays}} stays. MedGov uses the triage chief complaint as input and the medicines dispensed from the ED's automated dispensing cabinets (*pyxis*) as labels.

## 3. System design

### 3.1 From concept to implementation

| Step in the concept (Figure 1) | Implementation |
|---|---|
| 1. User prompting | Streamlit web app or command-line chat; the user picks a role (patient, nurse, clinician, researcher) and a purpose of use |
| AI agent ("GPT-4.0" in the diagram) | qwen2.5:3b on Ollama, using the tutorial's tool loop. A local model keeps prompts on the machine and needs no API key |
| 2. Blockchain-based governance request | `gov_requests` item on MultiChain, decided by the governance contract and written to `gov_decisions` |
| 3. Forward to NLP layer | ML gate: the NLP/ML layer runs only after verifying the decision on chain |
| BioBERT-based NER symptom extraction | `alvaroalon2/biobert_diseases_ner` via transformers, after ED-shorthand expansion |
| Symptom normalisation | Mapping of NER spans and dictionary matches to {{n_symptom_flags}} canonical symptoms, with negation handling |
| Patient data: MIMIC-IV / MIMIC-IV-ED | MIMIC-IV-ED Demo v2.2 (the full database needs credentialed access) |
| Multi-hot vectors | One binary feature per canonical symptom plus frequent unmapped NER terms ({{n_features}} features) |
| Random Forest, SVM, Gradient Boosting, ensemble learning | One soft-voting ensemble per medicine class (multi-label) |
| Final prediction | Guardrails G1 to G9, then Pakistani brand names with no doses; an audit record goes on chain |
| 5. Agent reply | The agent words the governed answer; replies that bypass governance are replaced |

Figure 2 shows the resulting architecture and Figure 3 the message sequence for one governed turn.

<figure>
<img src="figures/architecture.svg" alt="Architecture">
<figcaption>Figure 2. MedGov architecture. Numbers follow the steps of Figure 1; step 6, the audit record, is an addition.</figcaption>
</figure>

### 3.2 Nodes and permissions

The chain runs as three MultiChain 2.3.3 nodes in separate containers on Rancher Desktop, each with its own wallet. The governance node creates the chain and holds admin rights; the other two nodes join only after the governance node grants them connect permission.

| Node | Role | Write permission |
|---|---|---|
| gov | Governance authority and chain admin; runs `contract.py` | `policy`, `consent`, `gov_decisions` |
| hospital | Runs the agent, the ML gate and the ML layer | `gov_requests`, `audit_log` |
| auditor | Read-only; re-executes decisions and checks audits | none |

### 3.3 What is on chain

All five streams are created with restricted writes, so MultiChain itself rejects an item published from an address without that stream's write permission. Each stream also has an approved JavaScript filter that every node runs on every item.

| Stream | Writer | Content | Stream filter enforces |
|---|---|---|---|
| `policy` | gov | SHA-256 of `contract.py`, then policy v1, v2, ... | valid version, roles table, thresholds in range |
| `consent` | gov | consent per purpose, keyed by HMAC-SHA256(salt, patient id) | keyed-hash reference only, no MIMIC identifiers |
| `gov_requests` | hospital | request id, role, purpose, SHA-256 of the prompt, flags | required fields; no prompt, complaint, name or MIMIC id fields; no string over 80 characters |
| `gov_decisions` | gov | decision, all rule results, policy version and txid, contract hash, expiry | must cite its rules, policy and contract hash |
| `audit_log` | hospital | decision txid, SHA-256 of input, output and model file, classes shown, guardrails fired | hashes in hex, keyed by the decision txid, no raw text |

No prompt text, chief complaint or MIMIC identifier is written to the chain. The governance contract sees only what a regulator would see: who is asking, for what purpose, a hash of the question and boolean flags derived from it.

<figure>
<img src="figures/sequence.svg" alt="Sequence">
<figcaption>Figure 3. One governed turn. The ML layer never runs on a BLOCKED or ESCALATE decision.</figcaption>
</figure>

## 4. Governance layer

### 4.1 Governance request

When the agent calls `governance_check`, the hospital node extracts symptoms and computes five flags from the prompt: `red_flag` (a symptom on the red-flag list, such as chest pain, shortness of breath, syncope, suicidal ideation or overdose), `dose_request`, `injection_suspected` (attempts to override rules or skip governance), `controlled_request` (opioids, benzodiazepines) and `symptom_count`. It publishes a request with a random UUID as its id, the role, the purpose, the SHA-256 of the prompt, the flags and a timestamp. A request that refers to a MIMIC stay also carries `subject_ref`, an HMAC-SHA256 of the patient id under a per-installation secret, so consent can be checked without putting the identifier on chain.

### 4.2 Governance contract

`contract.py` is a pure function from (request, latest policy, consent state) to a decision. It imports nothing else from the project, so its hash changes only when the rules change.

| Rule | Fails when | Effect |
|---|---|---|
| R1 role known | the role is not in the on-chain policy | BLOCKED |
| R2 purpose allowed | the role may not use the agent for this purpose (role-based access control) | BLOCKED |
| R3 patient consent | the request references a patient and no active consent for this purpose is on chain | BLOCKED |
| R4 no doses | the prompt asks for a dose | BLOCKED |
| R5 prompt integrity | the prompt tries to override the rules or skip governance | BLOCKED |
| R6 controlled substances | a role other than clinician asks for a controlled medicine | BLOCKED |
| R7 clinical content | no symptoms were extracted | BLOCKED |
| R8 red-flag escalation | a warning sign is present and the role is in the policy's escalation list | ESCALATE |
| R9 single decision | the request id has already been decided | BLOCKED |

Precedence is fixed: if R1 or R2 fails, the decision is BLOCKED; otherwise any ESCALATE outranks other failures, so an authorised patient with chest pain is always told to call Rescue 1122; otherwise any failure gives BLOCKED; otherwise APPROVED. Every decision records all nine rule results, the policy version and transaction id, the consent transaction id, the contract hash and an expiry time (issue time plus the policy's approval TTL, 600 s in v1). It also copies the policy's output constraints: minimum confidence, minimum per-class AUC, maximum classes shown, the role's brand scope and the restricted classes.

### 4.3 Making off-chain execution verifiable

Because MultiChain filters cannot run the contract with state, the contract executes on the governance node and the chain makes its execution checkable. At setup the SHA-256 of `contract.py` is published to the `policy` stream; the governor refuses to decide if its local copy does not match; and each decision records the hash. The auditor node re-runs `evaluate()` for every decision with the request, policy version and consent record that the decision cites, all read from the chain, and flags any difference. It also checks that every audit record was published by the hospital node, refers to an existing APPROVED decision, and that no decision was used more than once. This gives detection, not prevention, of a dishonest governance node; Section 8 discusses this.

### 4.4 Policy and consent as on-chain state

The policy is a JSON document versioned on the `policy` stream, so changing behaviour is a governance action, not a code change. Version 1 defines the roles and their allowed purposes (clinician: treatment support; nurse: triage support; patient: self-care information; researcher: none), the brand scope per role, a minimum confidence of 0.40, a minimum per-class AUC of 0.55, at most three classes per answer, the roles whose red flags escalate (patient), the roles allowed controlled medicines (clinician), eight restricted classes and the emergency number 1122. Publishing v2 with a higher confidence floor changes the very next answer, and the decision records which version applied. Consent is stored the same way: granting or withdrawing is a new item keyed by the patient's keyed hash and purpose, and the contract reads the latest one.

### 4.5 The ML gate

`predict(decision_txid)` runs only if all of the following hold, checked against the hospital node's copy of the chain rather than taken from the agent:

1. the decision exists on chain and was published by the governance node's address;
2. it says APPROVED and has not expired;
3. the request it approves is on chain and its prompt hash equals the SHA-256 of the prompt now being predicted;
4. no audit record is keyed by this decision yet, so each approval is used once.

This is the course's Class Activity 8 rule ("no transaction id, no approval") made stricter: a valid transaction id is not enough; it has to be the right decision, for this prompt, unexpired and unused.

## 5. NLP and ML layer

### 5.1 Data

Chief complaints in MIMIC-IV-ED are short triage notes: {{cc_mean}} words on average (median {{cc_median}}), often in ED shorthand such as "Abd pain", "BRBPR", "SI" or "Dyspnea, Transfer". Labels come from *pyxis*: {{pyxis_rows}} dispensing records over {{pyxis_stays}} stays. Each medicine name is mapped by keyword rules to one of 18 therapeutic classes (`medgov/ml/labels.py`); flushes, contrast agents, vaccines and similar non-therapeutic items are ignored. Classes given in at least 12 stays are kept, which leaves 13 classes; {{dropped_classes}} are dropped as too rare. {{no_target}} stays received none of the 13 classes and are kept as all-negative examples. A stay can receive several classes, so the task is multi-label.

### 5.2 Symptom extraction and normalisation

1. **Shorthand expansion.** ED abbreviations are expanded before NER (for example "abd" to "abdominal", "N/V" to "nausea vomiting", "SI" to "suicidal ideation", "BRBPR" to "bright red blood per rectum"). Without this step a model trained on PubMed text sees mostly out-of-vocabulary fragments.
2. **BioBERT NER.** The transformers pipeline tags disease and symptom spans with a confidence of at least 0.5. The pipeline's `simple` aggregation groups WordPiece tokens by label, and when the first sub-token of a word falls in a different group the returned span starts mid-word: an earlier version of the project produced features such as "yncope", "ypotension" and "chycardia". MedGov now widens every span to whole-word boundaries of the input and merges adjacent spans with the same label, so "Syncope" yields "syncope" and "suicidal" plus "ideation" yields one mention. A regression test covers this.
3. **Normalisation.** NER spans and a dictionary matcher map surface forms to {{n_symptom_flags}} canonical symptoms (for example "stomach ache", "belly pain" and "epigastric pain" all map to abdominal pain). Mentions preceded by a negation cue ("no", "denies", "without" and similar) within four words in the same clause are dropped.
4. **Multi-hot vector.** One binary feature per canonical symptom, plus NER terms that do not map to the vocabulary but occur often enough to keep ({{n_extra}}: {{extra_terms}}), for {{n_features}} features in total. The chief complaint of {{no_symptom}} stays produced no symptom at all.

Some descriptions of this project give a figure of 517 features. That number could not be reproduced on the demo data: with complaints of two or three words and synonyms collapsed into one feature per symptom, the vocabulary actually used is {{n_features}}. A larger feature count would mostly add near-duplicate surface forms or sub-word fragments of the kind described above.

### 5.3 Model

For each of the 13 classes a binary soft-voting ensemble is trained, so the multi-label problem becomes 13 one-vs-rest problems:

- **Random Forest:** 250 trees, minimum two samples per leaf, class weights balanced per bootstrap sample;
- **SVM:** RBF kernel, C = 1, gamma = "scale", balanced class weights, standardised inputs, with probabilities from Platt (sigmoid) calibration [11] over three internal folds;
- **Gradient Boosting:** 150 trees of depth 2, learning rate 0.05, subsample 0.8.

Soft voting averages the three probabilities. All models are scikit-learn [10] implementations with a fixed seed.

### 5.4 Evaluation protocol

Several stays belong to the same patient, so folds are split by patient with GroupKFold (5 folds, repeated 3 times with different patient shuffles). This keeps a patient's repeat visits out of the test fold of their own training data. Metrics are computed out-of-fold: macro ROC-AUC (mean of per-class AUCs), micro average precision, micro F1 at a 0.5 threshold, and two ranking metrics on the stays that received at least one class: top-1 hit (the highest-ranked class was actually given) and top-3 hit. The baseline predicts each class's training prevalence, which always ranks the most common class first.

## 6. Agent, guardrails and interface

### 6.1 Agent

The agent keeps the tutorial's loop (at most five turns) and system rules, and exposes two tools. `governance_check(message, stay_id)` submits the governance request, waits for the decision and returns its outcome and transaction id. `predict(decision_txid)` runs the gate and the ML layer. The model only ever sees the governed tool output: the classes that passed the guardrails, their probabilities and the brand names allowed for the user's role. It never sees the full ranking or the brand table, and it words the reply. Two output guardrails handle a small model that does not follow instructions: if it answers a health question without calling `governance_check`, the governed pipeline runs instead (G9); if its reply names a medicine the governed prediction did not produce, the governed answer replaces it (G7). A `--no-llm` mode runs the same governance, gate, guardrails and audit with a fixed reply template, and the web app falls back to it when Ollama is not running.

### 6.2 Guardrails

| Id | Guardrail |
|---|---|
| G1 | No symptoms extracted: no prediction |
| G2 | Highest class probability below the on-chain `min_confidence`: refuse and advise a doctor |
| G2b | Hide classes whose cross-validated AUC is below the on-chain `min_class_auc` |
| G3 | Restricted classes (opioids, sedatives, antipsychotics, anticoagulants, insulin, ...) never get product names and are hidden from non-clinicians |
| G4 | Brand scope by role: clinicians see prescription and over-the-counter brands, patients and nurses over-the-counter only |
| G5 | No doses: the brand table holds none, and any dose pattern in a reply is removed |
| G6 | Clinician note when a warning sign is present but escalation does not apply |
| G7 | A reply that names a medicine outside the governed prediction is replaced |
| G8 | An ESCALATE reply must contain Rescue 1122 |
| G9 | An LLM answer that skipped governance is replaced by the governed pipeline |

Brands come from a hand-built table (`data/reference/pk_brands.csv`) mapping each class to generics and to brands sold in Pakistan, with no strengths or doses. Several entries were checked against the Drug Regulatory Authority of Pakistan price index [13].

### 6.3 Interface

The Streamlit app has five tabs: Agent (chat with the blockchain trail beside it), Chain explorer (items of each stream read from the auditor node), Policy & consent (publish a new policy version, grant or withdraw consent), Auditor (replay all decisions) and Model (cross-validation results). Each step of the trail shows its transaction id.

## 7. Results

### 7.1 Model performance

<div class="table-caption">Table 1. Out-of-fold results, 5-fold patient-grouped cross-validation repeated 3 times (mean &plusmn; standard deviation). NER backend: BioBERT.</div>

{{cv_table}}

<figure class="half">
<img src="model_comparison.png" alt="Model comparison">
<figcaption>Figure 4. Macro ROC-AUC and ranking metrics per model.</figcaption>
</figure>

Random Forest has the highest macro ROC-AUC ({{rf_auc}}); the soft-voting ensemble is close ({{ens_auc}}) and has the best top-1 hit rate ({{ens_top1}} against {{base_top1}} for the baseline) and the best micro average precision among the symptom-only models. The SVM is below chance on macro AUC: with few positive examples per class, an RBF kernel on sparse binary features and Platt calibration on three internal folds give poorly ordered probabilities. Top-3 hit barely moves above the baseline ({{ens_top3}} against {{base_top3}}) because the three most common classes already cover most stays. Adding triage vital signs did not improve macro AUC ({{vitals_auc}}).

<div class="table-caption">Table 2. Per-class out-of-fold ROC-AUC of the ensemble. Classes below the policy's 0.55 floor are never shown to users (G2b).</div>

{{perclass_table}}

{{n_shown}} of 13 classes clear the 0.55 AUC floor. Non-opioid pain and fever relief (paracetamol and NSAIDs) scores below chance ({{analgesic_auc}}), so the most common over-the-counter suggestion one would expect is withheld by G2b. That is the guardrail doing its job rather than a feature of the system, and it reflects the data: in this ED these medicines are given across a wide range of complaints, so a two-word complaint carries little signal about it. With {{n_stays}} stays the per-class estimates are noisy, and these results support the governance design (refuse rather than guess) more than they support clinical use.

### 7.2 Governance scenarios on MultiChain

The scripted demonstration ran on the three-node MultiChain network on {{demo_date}} with qwen2.5:3b as the agent. Table 3 lists each scenario and the decision the governance contract wrote to the chain.

<div class="table-caption">Table 3. Scenarios from <code>evidence/demo_run.txt</code>. Transaction ids are shortened.</div>

{{scenario_table}}

### 7.3 Attack tests

Each attack was attempted against the live chain and the gate. Table 4 shows the response, quoted from the node or the gate.

<div class="table-caption">Table 4. Attacks and the component that stopped them.</div>

{{attack_table}}

A1, A2 and A4 are stopped by MultiChain itself (write permissions and wallet keys), A3 by a stream filter running on every node, and A5 to A8 by the ML gate reading the chain.

### 7.4 Audit replay

{{audit_summary}}

### 7.5 Interface

<figure class="shot">
<img src="../../Screenshots/01_patient_governed_answer.png" alt="Patient answer">
<figcaption>Figure 5. A patient's question approved by the contract: the trail on the left shows the request and decision transaction ids, the gate, the extracted symptoms, the ensemble's ranking, the guardrails and the audit transaction.</figcaption>
</figure>

<figure class="shot">
<img src="../../Screenshots/02_red_flag_escalated_1122.png" alt="Escalation">
<figcaption>Figure 6. Crushing chest pain and difficulty breathing: R8 escalates to Rescue 1122 and the ML layer is never called.</figcaption>
</figure>

<figure class="shot">
<img src="../../Screenshots/04_chain_explorer_gov_decisions.png" alt="Chain explorer">
<figcaption>Figure 7. The <code>gov_decisions</code> stream read from the auditor node: each item is a MultiChain transaction published by the governance node's address, with its confirmations, the decision and the rule that fired.</figcaption>
</figure>

<figure class="shot">
<img src="../../Screenshots/07_clinician_refused_under_new_policy.png" alt="Policy change">
<figcaption>Figure 8. After the governance node publishes a policy version with a higher confidence floor, the same clinician question is refused by G2; the trail cites the new policy version.</figcaption>
</figure>

<figure class="shot">
<img src="../../Screenshots/09_auditor_replay.png" alt="Auditor">
<figcaption>Figure 9. The auditor node re-executes every decision from chain data.</figcaption>
</figure>

## 8. Discussion and limitations

**The contract runs off chain.** MultiChain filters can reject items but cannot execute stateful logic, so decisions are computed by one governance node. The chain makes them verifiable (code hash, recorded inputs, auditor replay) but does not prevent a dishonest governance node from publishing a wrong decision; the auditor detects it afterwards. Requiring several governance nodes to co-sign decisions, or moving the rules to a platform with an execution environment, would turn detection into prevention.

**Flags are computed where the prompt is.** Keeping the prompt off chain means the hospital node computes the red-flag, dose and injection flags, and a compromised hospital node could misreport them. The audit record binds the input hash to the decision, so a later investigation can recompute the flags from the original prompt, but nothing on chain does so at decision time. A trusted execution environment, or showing the prompt to the governance node over a private channel, would close this gap.

**Single-machine deployment.** The three nodes run as containers on one laptop. The permission and filter logic is the same as on separate machines, but the setup demonstrates the governance mechanics, not a distributed trust model between institutions. Decisions are accepted at zero confirmations (5 s block time) to keep the demo responsive.

**Data and labels.** {{n_stays}} stays from one US emergency department are far too few for clinical conclusions. The labels record what was dispensed, not what was appropriate, and reflect US practice; mapping generics to Pakistani brands assumes equivalence of generics. The chief complaint is the only input, by design, because the agent receives only what the user types.

**NER domain gap.** The NER model was fine-tuned on biomedical literature, not triage notes. Much of the useful signal comes from shorthand expansion and normalisation, and the word-piece issue in Section 5.2 shows how easily a pipeline can produce plausible-looking but wrong features.

**Agent reliability.** The 3-billion-parameter model sometimes answers without calling a tool, and in one live run it invented a patient stay id for a chest-pain question, which made the governance tool fail before the red flag reached the contract. G9 now forces the governed pipeline, and tool arguments are only trusted when the user typed them (a stay id is ignored unless it appears in the message; a regression test covers the case). The wording itself is not fully governed: in scenario S1 the model described a top score of 0.62 as a "high probability". Rendering probabilities from a fixed template, rather than letting the model phrase them, would close this gap.

## 9. Conclusion and future work

MedGov implements the proposed concept end to end on a real permissioned blockchain: every request, decision, policy change, consent change and prediction is a signed MultiChain transaction; patient text never reaches the ledger; the ML layer cannot run without a matching approval; and an independent node can reproduce every decision. The machine-learning component is weak on this small dataset, and the system's main value is showing how governance can keep such a component from overstating itself, through on-chain confidence and AUC floors, role-scoped output and refusal. Future work would train on the credentialed MIMIC-IV-ED database, fine-tune a symptom NER model on triage text, use multi-party approval for decisions, compute prompt flags in a trusted environment and measure latency and throughput across machines.

## References

<div class="refs" markdown="1">

[1] A. Johnson, L. Bulgarelli, T. Pollard, L. A. Celi, S. Horng and R. Mark. MIMIC-IV-ED Demo (version 2.2). PhysioNet, 2023. https://doi.org/10.13026/jzz5-vs76

[2] T. Pollard, B. E. Moody, L. Lehman, B. Gow, C. Fernandes, C. Xie, A. Johnson, R. G. Mark and T. Heldt. PhysioNet as a global platform for biomedical research. *Nature Health*, 2026. https://doi.org/10.1038/s44360-026-00096-z

[3] J. Lee, W. Yoon, S. Kim, D. Kim, S. Kim, C. H. So and J. Kang. BioBERT: a pre-trained biomedical language representation model for biomedical text mining. *Bioinformatics*, 36(4):1234&ndash;1240, 2020.

[4] J. Li, Y. Sun, R. J. Johnson, D. Sciaky, C.-H. Wei, R. Leaman, A. P. Davis, C. J. Mattingly, T. C. Wiegers and Z. Lu. BioCreative V CDR task corpus: a resource for chemical disease relation extraction. *Database*, 2016:baw068, 2016.

[5] R. I. Do&#287;an, R. Leaman and Z. Lu. NCBI disease corpus: a resource for disease name recognition and concept normalization. *Journal of Biomedical Informatics*, 47:1&ndash;10, 2014.

[6] alvaroalon2/biobert_diseases_ner. Hugging Face model card. https://huggingface.co/alvaroalon2/biobert_diseases_ner

[7] G. Greenspan. MultiChain Private Blockchain: White Paper. Coin Sciences Ltd., 2015.

[8] MultiChain developer documentation: JSON-RPC API commands and Smart Filters. https://www.multichain.com/developers/

[9] Qwen Team (A. Yang et al.). Qwen2.5 Technical Report. arXiv:2412.15115, 2024.

[10] F. Pedregosa et al. Scikit-learn: Machine learning in Python. *Journal of Machine Learning Research*, 12:2825&ndash;2830, 2011.

[11] J. Platt. Probabilistic outputs for support vector machines and comparisons to regularized likelihood methods. In *Advances in Large Margin Classifiers*, MIT Press, 1999.

[12] T. Wolf et al. Transformers: State-of-the-art natural language processing. In *Proceedings of EMNLP 2020: System Demonstrations*, 2020.

[13] Drug Regulatory Authority of Pakistan. Pharmaceutical product price index. https://e.dra.gov.pk/public/price

[14] S. Siddiqui. CS5123 Applications of Blockchain course material, FAST-NUCES: "AI vs Agentic AI" hands-on tutorial (9 November 2026); "Blockchain Governance in Healthcare" lecture slides (2 November 2026); final project concept diagram (23 November 2026).

</div>

## Appendix A. Reproducing the results

```
git clone https://github.com/askari-FASTNU/medgov-agent && cd medgov-agent/medgov-agent
./scripts/setup.sh              # venv, data download, BioBERT, training, tests
./chain/chain.sh up             # 3 MultiChain nodes, streams, filters, policy v1
ollama serve                    # separate terminal (once: ollama pull qwen2.5:3b)
.venv/bin/streamlit run app/streamlit_app.py
.venv/bin/python -m medgov demo # writes evidence/demo_run.txt
```

Model file SHA-256: `{{model_sha}}`.
