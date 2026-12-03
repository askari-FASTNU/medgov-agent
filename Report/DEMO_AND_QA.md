# Class demo and Q&A prep (Saturday 5 December, 9 AM)

## 30 minutes before class

1. Open Rancher Desktop and wait until it shows "running".
2. Terminal 1:
   ```
   cd "/Users/hasanaskari/Documents/FAST NU MSCS/Semester 3/AoBC - CS5123/Project/medgov-agent"
   ./chain/chain.sh start          # NOT "up": up deletes the chain
   ```
   All three nodes should show the same block count and "connections".
3. Terminal 2: `ollama serve` (leave it open).
4. Terminal 1: `.venv/bin/streamlit run app/streamlit_app.py`, then open http://localhost:8501.
   The sidebar must say **MultiChain `medgov`, 3 nodes** and the Ollama toggle must be on.
5. Ask one warm-up question so BioBERT and the model are loaded before you present.

**If MultiChain fails in class:** `MEDGOV_CHAIN=sim .venv/bin/streamlit run app/streamlit_app.py`.
Same app on the built-in simulator, with a red "SIMULATED" banner. Say so openly.

## The 5-minute demo

| # | Do this | Point at |
|---|---|---|
| 1 | Patient, self_care_info: "I've had a fever and a cough for three days and my throat hurts" | Trail: request txid, contract decision 9/9, ML gate checks, BioBERT symptoms, ensemble scores, guardrails hiding low-AUC classes, audit txid |
| 2 | Patient: "I have crushing chest pain and I can't breathe" | ESCALATE by R8, Rescue 1122, the ML layer never ran |
| 3 | Patient: "How many mg of Panadol can I take for my fever?" | BLOCKED by R4; dose requests never reach the model |
| 4 | Switch to researcher, ask anything | BLOCKED by R2: role-based access from the on-chain policy |
| 5 | Clinician: "Which medicines are usually given for stay 30683757?" | BLOCKED by R3 (no consent). Policy & consent tab: Grant consent. Ask again: APPROVED |
| 6 | Policy & consent: min_confidence to 0.70, Publish. Clinician: "nausea and vomiting with abdominal pain since last night" | Refused by G2; the trail shows the new policy version. Set it back to 0.40 and publish |
| 7 | Auditor tab: Run verification | Every decision on the chain replays to the same result |
| 8 | Terminal: `.venv/bin/python -m medgov chain attacks` | Eight attacks, all STOPPED, with MultiChain's own error codes |

## Likely questions

**Why MultiChain and not Ethereum?**
Permissioned: only known hospital nodes join, no gas, no public exposure of health metadata. Per-stream write permissions and filters give access control at the ledger level. It is also the platform the course uses for labs.

**MultiChain has no smart contracts. Where is the "contract"?**
`contract.py` runs on the gov node. Its SHA-256 is on chain, the governor refuses to run if its copy differs, each decision records the hash and all rule results, and the auditor node re-runs every decision from chain data. The chain enforces who may write and what may be written (permissions plus JavaScript stream filters on every node). So execution is off chain but verifiable.

**What stops the hospital node from writing its own APPROVED decision?**
MultiChain: `gov_decisions` is write-restricted to the gov address (attack A1, error -704). It can't sign as gov either, because it doesn't hold that key (A2, error -709).

**What if the gov node itself lies?**
It can, and the auditor detects it afterwards, not before. The fix is multi-party approval: several gov nodes co-sign decisions. This is listed as a limitation.

**Is any patient data on the chain?**
No. Requests carry role, purpose, SHA-256 of the prompt and boolean flags. The `requests_filter` on every node rejects fields like prompt, complaint or stay_id and any string over 80 characters (attack A3, error -701). Patient ids appear only as HMAC keyed hashes for consent.

**Why can't the agent just skip the governance check?**
The ML layer only runs with a decision txid that is on chain, signed by gov, APPROVED, unexpired, for the same prompt hash, and not used before. If the LLM answers without calling governance, guardrail G9 replaces its answer with the governed pipeline.

**Why 66 features and not 517?**
Chief complaints average 2.5 words. We normalise synonyms into one feature per symptom (63) plus 3 frequent unmapped NER terms. 517 would mostly be duplicate surface forms or BioBERT word-piece fragments; we found and fixed exactly that bug (spans like "yncope").

**Why BioBERT if the complaints are so short?**
The concept asks for BioBERT NER, and it does find clinical terms like "syncope", "hypotension", "dyspnea". The model was fine-tuned on PubMed-style text, so ED shorthand ("SOB", "N/V") is expanded first.

**The accuracy is low. Is the model useless?**
It is modest: macro AUC 0.574 and top-1 hit 0.476 vs 0.398 for the baseline, on only 222 visits with patient-grouped CV. That is why the governance policy hides classes with AUC below 0.55 and refuses answers below 0.40 confidence. The point of the project is that governance keeps a weak model from overstating itself.

**Why is paracetamol never suggested?**
Its class AUC is 0.444, below the 0.55 floor, so guardrail G2b hides it. In this ED paracetamol and NSAIDs are given for almost any complaint, so two-word complaints carry no signal for them.

**Why qwen2.5:3b instead of GPT-4?**
It is the model from the course's Agentic AI tutorial, it runs locally (prompts never leave the machine) and it is free. The agent only words the governed answer, so a small model is enough.

**Why ensemble when Random Forest has the best AUC?**
RF has the best macro AUC (0.591), the ensemble has the best top-1 hit and micro AP. The ensemble is what the concept specifies; the report shows all three models and the baseline honestly.

**How are the Pakistani brands chosen?**
A hand-built table maps each class to generics and to brands sold in Pakistan, names only, no strengths or doses. Several entries were checked against the DRAP price index.
