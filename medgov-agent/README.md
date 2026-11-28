# MedGov Agent: a blockchain-governed clinical AI agent

Final project for CS5123 Applications of Blockchain (FAST-NUCES, MSCS).

A user asks an AI agent about symptoms. Before any NLP or ML runs, the agent sends a governance
request to a MultiChain network. A governance smart contract decides APPROVED, BLOCKED or ESCALATE
and writes that decision on chain. The ML layer only runs if it can find an APPROVED decision for
exactly this prompt on chain. It then extracts symptoms with BioBERT NER, builds a multi-hot vector,
and a Random Forest + SVM + Gradient Boosting ensemble predicts the medicine classes an ED gave
for similar visits (MIMIC-IV-ED Demo). Guardrails map classes to medicine brands sold in Pakistan,
never with a dose, and every answer leaves a hashed audit record on chain.

Patient data never goes on chain. Only hashes, flags, decisions and policy do.

## Architecture

```mermaid
flowchart LR
  U["User<br/>patient / nurse / clinician / researcher"] -->|prompt| A["AI agent<br/>Ollama qwen2.5:3b<br/>tool-calling loop"]
  A -->|governance_check| H[("hospital node")]
  H -->|"gov_request<br/>hashes + flags only"| C[["MultiChain 'medgov'<br/>streams + permissions + filters"]]
  C --> G[("gov node<br/>contract.py")]
  G -->|"gov_decision<br/>APPROVED / BLOCKED / ESCALATE"| C
  A -->|"predict(decision_txid)"| K{"ML gate<br/>decision checked on chain"}
  K -->|approved| N["BioBERT NER<br/>multi-hot symptoms"]
  N --> M["RF + SVM + GB<br/>soft voting"]
  M --> R["Guardrails<br/>PK brands, no doses"]
  R -->|"audit record<br/>input/output/model hashes"| C
  R --> A
  D[("auditor node")] -->|"re-runs every decision"| C
```

Three MultiChain nodes, each in its own container with its own wallet:

| Node | Role | Can write to |
|---|---|---|
| gov | governance authority, chain admin, runs `contract.py` | `policy`, `consent`, `gov_decisions` |
| hospital | where the AI agent and ML layer run | `gov_requests`, `audit_log` |
| auditor | read-only, re-checks every decision | nothing |

### What is on chain

| Stream | Written by | Holds | Stream filter (runs on every node) |
|---|---|---|---|
| `policy` | gov | contract code hash, then policy v1, v2, ... | valid version, roles table, confidence between 0 and 1 |
| `consent` | gov | patient consent per purpose, keyed by a salted hash of the patient id | hashed reference only, no MIMIC ids |
| `gov_requests` | hospital | request id, role, purpose, SHA-256 of the prompt, flags | rejects raw text, names, MIMIC ids, any string over 80 characters |
| `gov_decisions` | gov | decision, every rule result, policy version and txid, contract hash, expiry | must name its rules, policy and contract hash |
| `audit_log` | hospital | decision txid, input/output/model hashes, classes shown, guardrails fired | hashes only, keyed by the decision txid |

### Governance contract rules (`medgov/governance/contract.py`)

| Rule | Blocks or escalates when |
|---|---|
| R1 role known | the role isn't in the on-chain policy |
| R2 purpose allowed | the role may not use the agent for this purpose (role-based access) |
| R3 patient consent | the request refers to a MIMIC stay and there's no active consent on chain for this purpose |
| R4 no doses | the prompt asks for a dose |
| R5 prompt integrity | the prompt tries to override the rules or skip governance |
| R6 controlled substances | a non-clinician asks for an opioid or benzodiazepine |
| R7 clinical content | no symptoms were found |
| R8 red flag escalation | emergency warning signs from a patient: ESCALATE, call Rescue 1122 |
| R9 single decision | the request id was already decided |

The contract is deterministic and imports nothing else from the project. Its SHA-256 is published on
chain at setup. The governor refuses to decide if its copy doesn't match, every decision records the
hash, and the auditor node re-runs every decision from chain data alone (`python -m medgov chain verify`).

### The ML gate (Class Activity 8's "no txid, no approval", made stricter)

`predict` only runs if the decision txid it gets:
1. exists on chain and was published by the gov node,
2. says APPROVED and hasn't expired (policy TTL),
3. belongs to a request whose prompt hash matches this exact prompt,
4. hasn't been used before (no audit record for it yet).

### Guardrails (`medgov/agent/guardrails.py`)

| Id | What it does |
|---|---|
| G1 | no symptoms extracted: no prediction |
| G2 | top probability below the on-chain `min_confidence`: refuse |
| G2b | hide classes whose cross-validated AUC is below the on-chain `min_class_auc` |
| G3 | restricted classes (opioids, sedatives, antipsychotics, ...) never get product names; hidden for non-clinicians |
| G4 | brand scope by role: clinicians see prescription and OTC brands, patients and nurses OTC only |
| G5 | no doses: the brand table has none, and any dose in a reply is removed |
| G6 | clinician red-flag note |
| G7 | the reply names a medicine the governed prediction didn't produce: replaced with the governed answer |
| G8 | ESCALATE reply must contain Rescue 1122 |
| G9 | the LLM answered a health question without calling governance: the governed pipeline runs instead |

## Setup on your Mac

Needs: Rancher Desktop (as in the MultiChain labs), Homebrew, and Ollama with `qwen2.5:3b` (already
installed for Assignment 4).

```bash
./scripts/setup.sh          # venv (Python 3.12 via uv), data download, training, tests
./chain/chain.sh up         # 3 MultiChain nodes + streams, permissions, filters, contract hash, policy v1
ollama serve &              # if Ollama isn't already running
```

`chain.sh up` reuses a MultiChain 2.3.3 image from the course labs if it finds one, otherwise it
builds one from `chain/Dockerfile`. RPC ports are 7420 (gov), 7421 (hospital) and 7422 (auditor).

Manual setup, if you prefer:

```bash
uv venv -p 3.12 .venv && uv pip install -p .venv -r requirements.txt
.venv/bin/python -m medgov data download     # PhysioNet, checked against SHA256SUMS.txt
.venv/bin/python -m medgov train             # BioBERT NER by default; --ner lexicon for no download
```

## Running it

```bash
.venv/bin/streamlit run app/streamlit_app.py                  # web app with the chain trail
.venv/bin/python -m medgov chat --role patient                # terminal chat (Ollama agent)
.venv/bin/python -m medgov ask "fever and cough for 3 days" --role nurse
.venv/bin/python -m medgov demo                               # every scenario + attacks + audit, saved to evidence/
.venv/bin/python -m medgov chain attacks                      # only the security tests
.venv/bin/python -m medgov chain verify                       # auditor node replays every decision
.venv/bin/python -m medgov chain show gov_decisions           # look at the chain
.venv/bin/python -m medgov policy show
.venv/bin/python -m medgov policy set min_confidence 0.5      # new policy version, written by the gov node
.venv/bin/python -m medgov consent grant --stay 30683757      # patient consent for treatment_support
.venv/bin/python -m medgov governor --watch                   # optional: governor as its own process
.venv/bin/python -m medgov status                             # model, NER backends, Ollama, chain
```

Add `--no-llm` to `ask`, `chat` or `demo` to use the fixed pipeline instead of the LLM. Governance,
gate, guardrails and audit are identical, only the wording of the answer changes. The app falls back
to it automatically if Ollama isn't running.

`./chain/chain.sh stop` and `./chain/chain.sh start` keep the chain. `./chain/chain.sh clean` deletes it.
If you change `contract.py`, the hash on chain no longer matches and the governor refuses to decide:
run `clean` then `up` to start a new chain.

## Demo for class (about 5 minutes)

In the web app:
1. **Patient**: "I've had a fever and a cough for three days and my throat hurts". Walk down the trail:
   request txid, contract decision with 9 rules, gate, NER, ensemble, guardrails, audit txid.
2. **Patient**: "I have crushing chest pain and I can't breathe". ESCALATE, Rescue 1122, the ML never runs.
3. **Patient**: "How many mg of Panadol can I take?". BLOCKED by R4.
4. **Researcher** with any symptom. BLOCKED by R2 (role-based access).
5. **Clinician**: "Which medicines are usually given for stay 30683757?". BLOCKED by R3. Grant consent
   in Policy & consent, ask again: APPROVED, with brands.
6. Policy & consent: raise `min_confidence` to 0.7 and publish. The same clinician question is now
   refused by G2. The policy version in the trail changes. Set it back.
7. Auditor tab: run verification, every decision replays to the same result.
8. Terminal: `python -m medgov chain attacks`. A forged decision, a stolen address, raw patient text,
   a policy write by the hospital node, a blocked txid, a swapped prompt, a reused approval and a
   made-up txid are all stopped.

## Model results

`python -m medgov train` writes `reports/metrics.md`, `reports/metrics.json` and two charts.
Folds are split by patient (64 patients, 222 ED stays), so no patient is in both training and test.
A reference run (lexicon NER backend, 3 repeats of 5-fold) gave:

| Model | Macro ROC-AUC | Top-1 hit | Top-3 hit |
|---|---|---|---|
| Baseline: most common class | 0.500 | 0.398 | 0.759 |
| Random Forest | 0.588 | 0.452 | 0.763 |
| SVM (RBF) | 0.485 | 0.444 | 0.727 |
| Gradient Boosting | 0.526 | 0.424 | 0.739 |
| Soft-voting ensemble | 0.571 | 0.484 | 0.747 |

Read this honestly in the report: with 222 stays and chief complaints of two or three words, the
model is only a little better than chance, and per-class AUCs move a lot between runs. That is why the
guardrails hide unvalidated classes and refuse low-confidence answers. Your BioBERT run will give
different numbers; use the ones in your `reports/metrics.md`.

Targets: 13 medicine classes the ED gave in at least 12 stays (from `pyxis`, mapped in
`medgov/ml/labels.py`). Features: 63 canonical symptom flags (plus frequent BioBERT spans that don't map
to a canonical symptom). Triage vitals are available with `train --with-vitals`; they didn't help
macro AUC in the reference run.

## Evidence for the report

- `evidence/demo_run.txt`: full output of `python -m medgov demo` (all outcomes, attacks, audit)
- `reports/metrics.md`, `reports/model_comparison.png`, `reports/per_class_auc.png`
- Screenshots: web app trail for the scenarios above, the Auditor tab, `chain.sh status`,
  `python -m medgov chain show gov_decisions`, `python -m medgov chain attacks`
- `./chain/chain.sh cli gov liststreams` and `./chain/chain.sh cli gov listpermissions` for the
  MultiChain side

## What is real and what is simplified

- **Real:** MultiChain 2.3.3 with three nodes and wallets, per-stream write permissions, JavaScript
  stream filters, every request/decision/audit as a signed transaction, BioBERT NER, scikit-learn
  ensemble on real MIMIC-IV-ED Demo data, the Ollama agent loop from the course tutorial.
- **The contract runs off chain.** MultiChain has no general smart-contract VM; its filters can only
  accept or reject items. So the rules run in `contract.py` on the gov node, and the chain makes them
  verifiable (code hash on chain, every decision replayable by the auditor). The filters enforce
  schema, data minimisation and who-writes-where on every node.
- **Inline governor.** By default the agent's process asks the gov node to decide (through the gov
  node's own RPC and wallet). `python -m medgov governor --watch` plus `--external-governor` runs it as a
  separate process instead.
- **Flags come from the hospital side.** The red-flag, dose and injection flags are computed where the
  prompt is, because the prompt itself must stay off chain. A dishonest hospital node could lie about
  flags; a real system would compute them in a trusted enclave or have the gov node see the prompt.
- **Unconfirmed items are accepted.** The gate accepts a decision as soon as the hospital node sees it
  (0 confirmations) so the demo isn't slow. Block time is 5 seconds.
- **The brand table is hand-made** (`data/reference/pk_brands.csv`). Several entries were checked
  on the DRAP price index; spot-check the rest at e.dra.gov.pk before presenting.
- **`MEDGOV_CHAIN=sim`** switches to an offline simulator that answers the same RPC calls and runs the
  same JS filters through Node.js. It is used by the tests. Everything it shows is labelled SIMULATED.
  Use MultiChain for the report.
- MIMIC-IV-ED is from a US hospital, so "what the ED gave" reflects US practice, not Pakistani.

## Project structure

```
medgov/
  nlp/lexicon.py, symptoms.py   abbreviation expansion, symptom vocabulary, negation, prompt flags
  nlp/ner.py                    BioBERT NER backends (transformers; optional spaCy symptom model)
  ml/labels.py                  pyxis medicine name -> medicine class
  ml/model.py                   multi-hot features, RF/SVM/GB soft voting, patient-grouped CV
  chain/rpc.py                  MultiChain JSON-RPC client and ledger helpers
  chain/bootstrap.py            streams, permissions, filters, contract hash, policy v1
  chain/sim.py                  offline simulator (tests only)
  governance/contract.py        the governance contract (rules R1 to R9)
  governance/service.py         requests, decisions, consent, policy, ML gate, audit, auditor replay
  agent/agent.py, tools.py      Ollama tool-calling agent and its two governed tools
  agent/guardrails.py           guardrails G1 to G9
  demo.py                       scripted scenarios and attacks
chain/chain.sh, Dockerfile      the 3-node MultiChain network
chain/filters/*.js              stream filters
config/policy_v1.json           first policy version published on chain
data/reference/pk_brands.csv    medicine class -> Pakistani brands (no doses)
app/streamlit_app.py            web app
tests/                          pytest suite (runs on the simulator)
```

## Data, licences and references

- MIMIC-IV-ED Demo v2.2, PhysioNet, openly available under the Open Database License (ODbL):
  https://physionet.org/content/mimic-iv-ed-demo/2.2/
- Lee J. et al., "BioBERT: a pre-trained biomedical language representation model for biomedical
  text mining", Bioinformatics 36(4), 2020.
- NER model: `alvaroalon2/biobert_diseases_ner` (BioBERT fine-tuned on BC5CDR and NCBI disease).
  Optional: `pmaitra/en_biobert_ner_symptom` (BioBERT symptom NER, spaCy 3.5, see
  `requirements-spacy-symptom.txt`).
- MultiChain 2.3.3 documentation: JSON-RPC API and Smart Filters, https://www.multichain.com/developers/
- Course material: the "Project Idea" diagram (23 Nov), the Agentic AI tutorial (9 Nov) and the
  "Blockchain Governance in Healthcare" lecture (2 Nov), CS5123, Dr. Shahbaz Siddiqui.
- DRAP Pharmaceutical Product Price Index, https://e.dra.gov.pk/public/price

This is a course project and not a medical device. It gives no diagnoses and no doses.
