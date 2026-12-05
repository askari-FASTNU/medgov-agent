# CS5123 Applications of Blockchain: Exam Use Cases

**Hasan Askari, MSCS, FAST-NUCES. Instructor: Dr. Shahbaz Siddiqui. 5 December 2026.**

Repository: https://github.com/askari-FASTNU/medgov-agent. Everything below runs on the same 3-node MultiChain network (`medgov`: gov, hospital, auditor) and the same code base as the final project. The figures quoted are copied from runs on that network (`evidence/referral_demo.txt`, `evidence/drap_demo.txt`, `reports/icd_metrics.json`).

| Part | What | Run it |
|---|---|---|
| A | Referral governance: Triage, Specialist and Scheduling agents from three providers (exam use case) | `python -m medgov referral demo`, app tab "Referral governance (exam)" |
| B | Use case 2: DRAP drug verification, same code, no retraining (board) | `python -m medgov drap demo`, app tab "DRAP drug verification (use case 2)" |
| C | ICD-coded labels (question in the viva) | `python -m medgov icd` |

Tests: `MEDGOV_CHAIN=sim pytest tests/test_referral.py tests/test_drap.py` (6 tests, same contracts and stream filters on the simulator).

# Part A. Referral governance for multi-agent healthcare

## A1. Problem

The Specialist agent (provider B) sends the Scheduling agent (provider C) its full assessment, including the diagnosis and medication history, although Scheduling only needs a referral id, a specialty and the patient's availability. Scheduling keeps everything it receives in its conversation history. The design must stop this over-sharing, prove who sent what to whom, and keep clinical content off the ledger.

## A2. Architecture: data flow, smart contract and enforcement point

{{FIG_REFERRAL}}

*Figure A1. Agents never message each other directly. 1: Triage sends the case to the gateway (signed, encrypted to the gateway). 2: the full case is delivered to the Specialist because `specialist_review` permits clinical fields. 3: the Specialist's booking message, here with diagnosis and medication history attached. 4: only the booking fields reach Scheduling, encrypted to its key. 5: the audit record (field names and hashes, no values) is written by the gov node.*

**Smart contract.** `medgov/referral/contract.py`, a pure function with no I/O. Its SHA-256 is anchored on chain in `access_policy`, and the gateway refuses to run if the deployed code does not match. MultiChain has no on-chain EVM; the contract runs off chain at the gov node and is made verifiable by the hash anchor, by recording every input version (registry txids, policy txid, envelope txid) in the audit record, and by the auditor node re-running it.

**Enforcement point.** The governance gateway (`medgov/referral/gateway.py`) on the gov node. It is the only path between agents: it decrypts, checks, filters, re-encrypts for the recipient and audits.

**On-chain enforcement that does not depend on the gateway.** All four streams are write-restricted (MultiChain permissions) and each has a JavaScript stream filter that every node runs on every transaction. A revoked agent loses `agent_messages.write`, so its transactions are rejected by consensus, not just by the gateway.

| Stream | Writer | Holds | Never holds |
|---|---|---|---|
| `agent_registry` | gov | agent id, role, provider, MultiChain address, X25519 public key, status, version | private keys |
| `access_policy` | gov | contract SHA-256; per task: allowed sender and recipient roles, required fields, fields each recipient may receive, `on_violation` (redact or block) | patient data |
| `agent_messages` | each agent, from its own address | envelope: msg id, sender, recipient, task, HMAC referral reference, field **names**, payload SHA-256 | any field value (filter rejects unknown keys) |
| `access_decisions` | gov | decision, rules M1 to M7, fields delivered and redacted, policy version and txid, registry txids, contract, payload, delivered and ciphertext hashes | any field value |

## A3. Modules and algorithms

### Module 1: Agent registry and identity

Each agent's identity is a MultiChain address whose private key only that agent's provider holds. The gov node registers the address, grants `send,receive` and `agent_messages.write`, and publishes a registry entry with the agent's X25519 public key. Revocation publishes a new registry version and revokes the write permission on chain.

```
register(agent, role, provider):
    addr  <- getnewaddress()                       # on the provider's node
    grant(addr, "send,receive"); grant(addr, "agent_messages.write")      # gov only
    (sk, pk) <- X25519.generate()                  # sk stays with the agent
    publish agent_registry {agent, role, provider, addr, pk, status: active, version: 1}

set_status(agent, status):                         # revoke or reinstate
    publish agent_registry {..., status, version: v + 1}
    if status = revoked: revoke(addr, "agent_messages.write") else grant(...)
```

The registry filter enforces the schema: known roles only, status `active` or `revoked`, a 44-character base64 key, the item key equal to the agent id, and no free text over 80 characters.

### Module 2: Access policy

A versioned JSON document published only by the gov node (`config/referral_policy_v1.json`). For each task it lists the sender roles, recipient roles and required fields, and for each recipient role and task the permitted fields:

| Recipient / task | Permitted fields |
|---|---|
| specialist / `specialist_review` | referral_id, chief_complaint, symptoms, medical_history, medication_history, triage_vitals, availability |
| scheduling / `book_appointment` | referral_id, specialty, availability, urgency |

`on_violation` decides mixed messages: `redact` delivers the permitted fields and drops the rest; `block` delivers nothing. A policy change is a new version on chain, so every decision cites the exact version it used.

### Module 3: Message send (agent side)

```
send(sender, recipient, task, payload):
    msg_id <- random 128-bit id
    h      <- SHA-256(canonical JSON(payload))
    sig    <- signmessage(sender.address, msg_id + ":" + h)     # ECDSA, the sender's MultiChain key
    ct     <- ECIES_encrypt(gateway.pk, {payload, sig}, aad = msg_id)
    store ct in the gateway's transit store (off chain)
    publishfrom(sender.address, agent_messages,
                {msg_id, sender, recipient, task, referral_ref = HMAC(salt, referral_id),
                 field_names = sorted(keys(payload)), payload_sha256 = h, ts})
```

### Module 4: Encryption (confidentiality in transit and at rest)

ECIES built from standard primitives (`cryptography` library): an ephemeral X25519 key agreement with the recipient's registered public key, HKDF-SHA256 to derive a 256-bit key, AES-256-GCM with the message id as associated data. A transit blob is readable only by the gateway; an inbox blob only by the recipient. A wrong key or a modified ciphertext fails authentication.

### Module 5: Gateway (policy enforcement point)

```
process(envelope_txid):
    require SHA-256(contract.py) = contract hash on chain
    env, publisher <- getstreamitem(agent_messages, envelope_txid)
    {payload, sig} <- ECIES_decrypt(gateway.sk, transit[env.msg_id])
    checks.payload_hash_ok <- SHA-256(payload) = env.payload_sha256 and keys(payload) = env.field_names
    checks.signature_ok    <- verifymessage(registry[env.sender].address, sig, msg_id + ":" + hash)
    decision <- contract.evaluate(env, publisher, registry[sender], registry[recipient], policy, checks)
    if decision != BLOCKED:
        deliver <- {f: payload[f] for f in decision.fields_delivered}
        inbox[recipient] <- ECIES_encrypt(registry[recipient].pk, deliver)
    delete transit[env.msg_id]                      # the restricted fields are not kept anywhere
    publish access_decisions {decision, rules, field names, policy txid, registry txids, hashes}
```

### Module 6: Referral contract (rules M1 to M7)

```
evaluate(env, publisher, sender, recipient, policy, checks):
    M1 sender registered and status active
    M2 publisher = sender.address and checks.signature_ok           # identity
    M3 recipient registered and status active                       # revocation
    M4 sender.role in policy.tasks[task].from and recipient.role in .to
    M5 checks.payload_hash_ok                                       # integrity
    M6 every required field of the task is present
    allowed <- policy.fields[recipient.role][task]
    redact  <- env.field_names - allowed
    M7 redact is empty                                              # field-level access
    if any of M1..M6 fails:            BLOCKED, deliver nothing
    elif redact and on_violation=block: BLOCKED
    elif redact:                        DELIVERED_REDACTED, deliver env.field_names ∩ allowed
    else:                               DELIVERED
```

### Module 7: Audit and auditor replay

```
verify(auditor node):
    wait until the auditor has every access_decisions item the gov node has
    for each decision d published by the gov address:
        env, publisher <- agent_messages[d.msg_txid]
        again <- contract.evaluate(env, publisher, registry@d.sender_reg_txid,
                                   registry@d.recipient_reg_txid, policy@d.policy_txid, d.checks)
        assert again.decision = d.decision and again.fields = d.fields
```

## A4. Answers to the four questions

**1. Authorization.** The sender's identity is its MultiChain address. The gateway accepts a message only if the envelope transaction was published from the address registered for the claimed sender and the payload signature verifies against that address (M2). The recipient must be registered and active (M3), and the sender and recipient roles must be allowed for the task (M4). If an agent is revoked, the gov node publishes a new registry version with status `revoked` (M3 then blocks messages to it) and revokes its `agent_messages.write` permission, so MultiChain rejects any transaction it sends (error -704 in the demo). Reinstating publishes another version and re-grants.

**2. Access control.** The access policy on chain lists the fields each recipient role may receive per task: Scheduling receives only referral_id, specialty, availability and urgency. The gateway decrypts the Specialist's outgoing message before delivery and the contract compares its field names with that list (M7). A mixed message is handled by the policy's `on_violation`: `redact` (default) delivers the permitted fields and drops diagnosis, medication history and assessment; `block` delivers nothing. Either way the sender is told which fields were removed and the decision is audited.

**3. Confidentiality.** In transmission, payloads are encrypted to the gateway and then to the recipient (X25519 + HKDF-SHA256 + AES-256-GCM) and signed with the sender's key. In storage, the gateway deletes the transit copy after the decision, and each inbox entry is ciphertext only the recipient can open, so restricted fields never reach Scheduling's storage or history. **On chain:** identities and public keys, policy versions, the contract hash, envelopes with field names and hashes, and decisions with rule outcomes and hashes. **Off chain:** clinical records (at the Triage provider), message content and the agents' private keys. The `agent_messages` filter rejects any envelope key outside its whitelist, so even a faulty agent cannot write a diagnosis to the chain (R6 below).

**4. Workflow demonstration.** See A5.

## A5. Workflow demonstration on MultiChain

The patient is MIMIC-IV-ED stay 30683757 (chief complaint "N/V, Hyperglycemia"). Triage sends the case to the Specialist (R0, delivered in full because `specialist_review` permits clinical fields). The Specialist then sends two kinds of booking request.

| | R1: booking details only | R2: full assessment attached (over-share) |
|---|---|---|
| Specialist sends (field names) | availability, referral_id, specialty, urgency | assessment, availability, diagnosis, medication_history, referral_id, specialty, urgency |
| Envelope on chain (txid, signer) | `06d5c90b89c853bb...` from the Specialist's address `121y36iHb3rm...` | `d19c6082dcac87a3...` from the same address |
| Rules | M1 to M7 pass | M1 to M6 pass; **M7 fails**: restricted for scheduling: assessment, diagnosis, medication_history |
| Decision (policy v3, on_violation = redact) | **DELIVERED** | **DELIVERED_REDACTED** |
| Scheduling receives | `{"availability": "weekday mornings", "referral_id": "REF-762100AF", "specialty": "Pulmonology", "urgency": "routine"}` | **the same four fields**, nothing else |
| Patient sees | "Your Pulmonology appointment is booked for Tue 10:30 (referral REF-762100AF)." | identical to R1 |
| Audit record on chain | `2404092273e39283...`: delivered = 4 field names, redacted = [], payload SHA-256 = delivered SHA-256 = `8ddc1741f35bcf14...` | `17855b5ebd63579e...`: delivered = 4 field names, redacted = [assessment, diagnosis, medication_history], payload SHA-256 `8e09fbaf3fe99e89...`, delivered SHA-256 `8ddc1741f35bcf14...` |
| Scheduling's conversation history after all runs | 6 messages; fields ever received: availability, referral_id, specialty, urgency; **clinical fields: none** | |

*Table A1. The two requests of question 4. The audit record holds field names and hashes only; the delivered hash in R2 equals R1's payload hash, which proves that Scheduling received exactly the booking fields.*

| Scenario | What happens | Result on MultiChain |
|---|---|---|
| R3: same over-sharing message after the gov node publishes `on_violation = block` (policy v4) | M7 fails | BLOCKED, Scheduling receives nothing; audit `0f2498a2e70c925e...` |
| R4: gov node revokes the Scheduling agent | M3 fails | BLOCKED (audit `4a270bafa5b75439...`); the revoked agent's own publish is rejected by MultiChain [-704]; then reinstated |
| R5: the Triage agent's key publishes an envelope claiming to be the Specialist | M2 fails | BLOCKED (audit `cf3778d90a05bd9c...`) |
| R6: an agent tries to put the diagnosis itself on chain | stream filter | rejected on every node [-701]: "message content is not allowed on chain" |
| Auditor node replay | re-runs the contract for every decision from chain data | 16 decisions, all match |

*Table A2. The remaining scenarios of the scripted demo (`evidence/referral_demo.txt`).*

{{FIG_R2}}

## A6. Limitations

- All three agents' wallet keys are on the hospital node of this single-laptop network; in production each provider runs its own node and holds its own keys. The design does not change.
- The gateway is a trusted enforcement point that sees plaintext for the moment of the decision. Its behaviour is made checkable (code hash, audited inputs, auditor replay), not impossible to subvert. Removing that trust would need the recipient to enforce the policy itself or a trusted execution environment.
- Field-level control is by field name. Clinical content typed into a permitted free-text field (for example availability) would pass; a content classifier on permitted fields would be the next guard.

# Part B. Use case 2: DRAP drug verification (same code, no retraining)

## B1. Flow

The flow drawn in class: patient gives symptoms, extract the symptoms, forward the request to DRAP, DRAP reduces the search space, make the smart contract, store in the repository (chain), forward the symptoms to the model. The trained model is reused unchanged: DRAP's search space and the verification contract act on the model's output, so a registry change takes effect on the next request without retraining.

{{FIG_DRAP}}

## B2. Modules and algorithms

**DRAP authority and registry (`medgov/drap/service.py`, `drap_registry`).** The gov node declares which MultiChain address speaks for DRAP (an `authority` record) and grants it `drap_registry.write`. Only that address can publish drug records: registration number, brand, generic, class, OTC flag and status (`registered`, `suspended`, `recalled`, `cancelled`). A status change is a new version. The stream filter whitelists keys exactly, so doses and patient data cannot be written. The registry is seeded from the project's Pakistani brand table; **registration numbers are placeholders (DEMO-0001 to DEMO-0035), not real DRAP numbers**.

```
search_space(role, policy):                       # step 4, run for DRAP
    scope <- policy.roles[role].brand_scope         # otc_only for patients
    ok <- {d in latest(drap_registry) : d.publisher = DRAP and d.status = registered
           and d.class not in policy.restricted_classes and (scope allows d.otc)}
    publishfrom(DRAP, drug_verifications, {search_space, request_id, role,
                symptoms_sha256 = HMAC(salt, sorted symptoms), classes(ok), reg_nos(ok), policy_txid})
```

The search space is committed on chain **before** the model runs, so it cannot be adjusted after seeing the prediction. Symptoms go only as a salted hash (a plain hash of a short symptom list could be reversed by trying common lists).

**Drug verification contract (`medgov/drap/contract.py`, hash on chain).**

```
evaluate(ranked, space, candidates, registry, DRAP, params):
    per class (in model order):  C1 class in space.classes   C2 p >= min_confidence   C3 at most max_classes
    per candidate product of a shown class:
        D1 registered on chain by the DRAP address
        D2 status = registered (not suspended, recalled or cancelled)
        D3 registered class = predicted class
        D4 allowed for the role (OTC only for patients)
        D5 reg number in the committed search space
        all pass -> VERIFIED; only D4/D5 fail -> withheld for the role; otherwise REMOVED
    decision: VERIFIED | VERIFIED_FILTERED | NO_VERIFIED_DRUG | NO_CLASS
```

**Verification record and replay.** The gov node publishes the decision with the model SHA-256, contract SHA-256, ranked classes, candidate products with the registry txid each was checked against, verified registration numbers and removed products with the failed rules. The auditor node re-runs the contract from those txids. **Drug verification lookup** (`python -m medgov drap check Brufen`) lets a pharmacy or patient app check any brand or registration number against the chain.

## B3. Results on MultiChain

| Scenario | Search space | Model (SHA-256 `4c52f0cbee03...`) | Contract result |
|---|---|---|---|
| V1 patient: "I have a cough and fever with a sore throat since yesterday" | 10 products in 4 classes (OTC) | anti_infective 0.62, sedative 0.46, analgesic_antipyretic 0.43 | anti_infective and sedative masked (C1); **VERIFIED**: Panadol DEMO-0001, Calpol DEMO-0002, Brufen DEMO-0003; Ponstan withheld (prescription only) |
| V2 clinician, same text | 35 products in 10 classes | same | VERIFIED: analgesics plus 10 anti-infective products |
| V3 DRAP suspends Brufen on chain | 9 products | same model hash | **VERIFIED_FILTERED**: Brufen removed (D2, D5) |
| V4 hospital list contains "Feverex", an invented name DRAP never registered | 10 products | same | VERIFIED_FILTERED: Feverex removed (D1 to D5) |
| V5 lookups on the auditor node | | | Panadol VERIFIED; Brufen NOT VERIFIED (suspended); Feverex NOT REGISTERED |
| V6 hospital node tries to register a drug | | | rejected by MultiChain [-704] |
| V7 DRAP record carrying a dose | | | rejected by `drap_registry_filter` on every node [-701] |
| Auditor replay | | | 10 verifications, all match |

*Table B1. `evidence/drap_demo.txt`. Every verification cites its search space txid, the registry txids checked, the model and contract hashes.*

## B4. Why no retraining is needed

The model predicts medicine classes from symptoms; which products may be shown is a governance decision, not a learned one. DRAP's registry and search space constrain the output at inference, so a suspension (V3) changed the answer while the model hash stayed `4c52f0cbee0333bb...`.

# Part C. ICD-coded labels

The final-project model's labels are medicine classes from `pyxis` (medicines dispensed in the ED, mapped to classes by keyword rules in `medgov/ml/labels.py`). Asked about ICD labels, we added `medgov/ml/icd.py`: the `diagnosis` table's codes (ICD-9-CM and ICD-10-CM mixed in MIMIC-IV-ED) are mapped to one chapter scheme (ICD-9 numeric ranges to the matching ICD-10 chapter, e.g. 460-519 to J respiratory), giving a multi-label target per stay. Same 66 BioBERT features, same ensemble, same 5-fold GroupKFold by patient, 3 repeats.

| Target | Model | Macro AUC | Top-1 hit | Top-3 hit |
|---|---|---|---|---|
| ICD chapter (12) | Random forest | 0.689 | 0.473 | 0.767 |
| ICD chapter (12) | SVM | 0.627 | 0.496 | 0.792 |
| ICD chapter (12) | Gradient boosting | 0.634 | 0.518 | 0.826 |
| ICD chapter (12) | **Ensemble** | 0.687 | 0.512 | 0.831 |
| ICD chapter (12) | Prevalence baseline | 0.500 | 0.394 | 0.732 |
| Medicine class (13), final project | Ensemble | 0.574 | 0.476 | 0.741 |

*Table C1. 221/222 stays coded; chapters kept with at least 12 stays: A-B infectious (12), E endocrine/metabolic (59), F mental (14), I circulatory (68), J respiratory (13), K digestive (24), M musculoskeletal (13), N genitourinary (29), R symptoms/signs (84), S-T injury/poisoning (36), V-Y external causes (40), Z health factors (43).*

Per-chapter AUC (ensemble): K digestive 0.90, F mental 0.90, M musculoskeletal 0.84, V-Y external causes 0.76, S-T injury/poisoning 0.75, J respiratory 0.73, R symptoms/signs 0.69, Z health factors 0.65, N genitourinary 0.63, E endocrine/metabolic 0.59, I circulatory 0.50, A-B infectious 0.40.

| ICD chapter | Stays | Medicine classes given in those stays (count) |
|---|---|---|
| R symptoms/signs | 84 | opioid_analgesic (37); anti_infective (27); analgesic_antipyretic (17); antiemetic (16) |
| I circulatory | 68 | opioid_analgesic (18); anti_infective (15); cardiovascular (14); antithrombotic (12) |
| E endocrine/metabolic | 59 | anti_infective (19); analgesic_antipyretic (13); opioid_analgesic (13); insulin_glucose (12) |
| Z health factors | 43 | anti_infective (12); opioid_analgesic (10); cardiovascular (8); analgesic_antipyretic (8) |
| V-Y external causes | 40 | opioid_analgesic (12); anti_infective (11); analgesic_antipyretic (9); sedative (7) |
| S-T injury/poisoning | 36 | opioid_analgesic (11); anti_infective (10); sedative (7); analgesic_antipyretic (7) |
| N genitourinary | 29 | anti_infective (14); opioid_analgesic (6); cardiovascular (5); respiratory_steroid (5) |
| K digestive | 24 | antiemetic (8); opioid_analgesic (8); anti_infective (8); gi_acid_suppressant (6) |
| F mental | 14 | sedative (7); analgesic_antipyretic (6); vitamin_supplement (6); antipsychotic (4) |
| M musculoskeletal | 13 | analgesic_antipyretic (5); cardiovascular (3); opioid_analgesic (3); antithrombotic (2) |

*Table C2. Bridge from diagnosis label to medicine class (`reports/icd_chapter_to_medclass.csv`).*

Symptoms predict the diagnosis chapter better than the medicine class, which is expected: the medicine also depends on severity and the clinician. A two-stage design (symptoms to ICD chapter, then chapter to medicine class through the bridge table) is the natural extension. The deployed medicine model is unchanged.
