"""The agent's two tools and the session that ties them to the chain.

governance_check  publishes a hashed request from the hospital node, gets the smart-contract
                  decision from the gov node, and returns APPROVED / BLOCKED / ESCALATE + txid.
predict           runs NLP + the ensemble ONLY after the gate has checked that decision on chain,
                  applies the guardrails, and writes the audit record.

Role and purpose come from the logged-in session, never from the LLM, so the model can't promote
itself to a clinician. The text that is governed is the user's own message, not an LLM paraphrase.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from .. import data as mimic
from ..chain.rpc import Ledger, RPCError, get_ledger
from ..governance.service import Governance, GovernanceError, Prompt
from ..ml.model import MedicinePredictor
from . import guardrails as G

DEFAULT_PURPOSE = {"clinician": "treatment_support", "nurse": "triage_support",
                   "patient": "self_care_info", "researcher": "model_audit"}
STAY_RX = re.compile(r"\bstay(?:\s*id)?\s*#?\s*:?\s*(\d{8})\b", re.IGNORECASE)


@dataclass
class Event:
    step: str
    status: str            # ok | blocked | escalate | refused | error | info
    detail: str
    txid: str | None = None
    data: dict | None = None
    t: float = field(default_factory=time.time)


class Session:
    def __init__(self, role: str = "patient", purpose: str | None = None, ledger: Ledger | None = None,
                 predictor: MedicinePredictor | None = None, governor: str = "inline"):
        self.role = role
        self.purpose = purpose or DEFAULT_PURPOSE.get(role, "self_care_info")
        self.ledger = ledger or get_ledger()
        self.gov = Governance(self.ledger)
        self.predictor = predictor or MedicinePredictor()
        self.governor = governor           # inline: this process asks the gov node; external: wait for it
        self.user_text = ""
        self.pending: dict[str, Prompt] = {}
        self.trail: list[Event] = []
        self.last_decision: dict | None = None
        self.last_decision_txid: str | None = None
        self.last_result: dict | None = None
        self.tool_calls: list[str] = []

    def log(self, step, status, detail, txid=None, data=None):
        self.trail.append(Event(step, status, detail, txid, data))

    def new_turn(self, user_text: str):
        self.user_text = user_text
        self.trail = []
        self.last_decision = self.last_result = self.last_decision_txid = None
        self.tool_calls = []

    # ------------------------------------------------------------ tool 1
    def governance_check(self, stay_id: int | str | None = None) -> dict:
        self.tool_calls.append("governance_check")
        text, vitals, subject = self.user_text, None, None
        if stay_id in ("", None, 0, "0", "null", "None"):
            stay_id = None
        # Only the user's own words decide whether a patient record is involved. A small LLM sometimes
        # invents a stay id (e.g. 12345678 for "I have chest pain"); using it would abort the turn before
        # the red flags reach the contract. So an id the user did not type is ignored.
        m = STAY_RX.search(self.user_text)
        typed = int(m.group(1)) if m else None
        if stay_id is not None and str(stay_id).strip() != str(typed):
            self.log("LLM argument ignored", "info",
                     f"stay_id={stay_id} is not in the user's message; governing the message as typed")
        stay_id = typed
        if stay_id is not None:
            rec = mimic.stay_record(int(stay_id))
            if rec is None:
                self.log("Patient record", "error", f"ED stay {stay_id} is not in the MIMIC-IV-ED demo")
                return {"decision": "BLOCKED", "reason": f"ED stay {stay_id} not found", "decision_txid": None}
            text = f"{self.user_text}\nED stay {rec['stay_id']} chief complaint: {rec['chiefcomplaint']}"
            vitals, subject = rec["vitals"], rec["subject_id"]
            self.log("Patient record (off-chain)", "info",
                     f"stay {rec['stay_id']}: '{rec['chiefcomplaint']}', triage vitals loaded locally; "
                     "only a keyed hash of the patient id goes on chain")
        prompt = Prompt(text=text, vitals=vitals, stay_id=int(stay_id) if stay_id else None, subject_id=subject)
        self.log("Prompt", "info", f"role={self.role}, purpose={self.purpose}, SHA-256 {prompt.digest()[:16]}...")
        try:
            req_txid, req = self.gov.submit_request(self.role, self.purpose, prompt)
            self.log("Governance request on chain", "ok",
                     f"published by the hospital node to gov_requests; flags {req['flags']}", req_txid, req)
            if self.governor == "inline":
                dec_txid, dec = self.gov.decide(req_txid)
            else:
                dec_txid, dec = self.gov.wait_for_decision(req["request_id"])
        except (RPCError, GovernanceError) as e:
            self.log("Governance", "error", str(e))
            return {"decision": "BLOCKED", "reason": f"governance layer error: {e}", "decision_txid": None}

        status = {"APPROVED": "ok", "BLOCKED": "blocked", "ESCALATE": "escalate"}[dec["decision"]]
        failed = [r for r in dec["rules"] if not r["ok"]]
        self.log("Smart contract decision", status,
                 f"{dec['decision']}: {dec['reason']} (policy v{dec['policy_version']}, "
                 f"{len(dec['rules']) - len(failed)}/{len(dec['rules'])} rules passed)", dec_txid, dec)
        self.pending[dec_txid] = prompt
        self.last_decision, self.last_decision_txid = dec, dec_txid
        nxt = {"APPROVED": "call predict with this decision_txid",
               "ESCALATE": f"tell the user to call Rescue {dec['constraints']['emergency_number']} now; no medicine",
               "BLOCKED": "explain the reason; do not suggest any medicine"}[dec["decision"]]
        return {"decision": dec["decision"], "decision_txid": dec_txid, "reason": dec["reason"],
                "rules_failed": [r["id"] for r in failed], "next_step": nxt}

    # ------------------------------------------------------------ tool 2
    def predict(self, decision_txid: str = "") -> dict:
        self.tool_calls.append("predict")
        decision_txid = (decision_txid or "").strip()
        prompt = self.pending.get(decision_txid) or Prompt(text=self.user_text)
        try:
            dec, _req = self.gov.authorize(decision_txid, prompt)
        except (GovernanceError, RPCError) as e:
            self.log("ML gate", "blocked", f"prediction refused: {e}", decision_txid or None)
            return {"status": "refused", "reason": f"governance gate: {e}"}
        self.log("ML gate", "ok", "decision found on chain, published by the gov node, APPROVED, not expired, "
                                  "prompt hash matches, approval not used before", decision_txid)

        pred = self.predictor.predict(prompt.text, prompt.vitals)
        self.log("BioBERT NER + normalisation", "ok",
                 f"backend {pred['ner_backend']}: symptoms {pred['symptoms'] or 'none'}"
                 + (f"; NER spans {pred['nlp']['ner_spans']}" if pred["nlp"]["ner_spans"] else ""),
                 data=pred["nlp"])
        top = ", ".join(f"{c['class']} {c['p']:.2f}" for c in pred["ranked"][:4])
        self.log("RF + SVM + GB ensemble", "ok", f"top classes: {top}", data={"ranked": pred["ranked"]})

        result = G.apply_to_prediction(pred, dec["constraints"])
        self.log("Guardrails", "ok" if result["status"] == "answered" else "refused",
                 "; ".join(g["detail"] for g in result["guardrails"]), data=result)
        try:
            audit_txid = self.gov.write_audit(decision_txid, dec, prompt, result, pred["model_sha256"],
                                              pred["ner_backend"])
            self.log("Audit record on chain", "ok", "input, output and model hashes written by the hospital node",
                     audit_txid)
        except RPCError as e:
            self.log("Audit record on chain", "error", str(e))
            return {"status": "refused", "reason": f"could not write the audit record, so no answer: {e}"}
        result["audit_txid"] = audit_txid
        self.last_result = result
        out = {"status": result["status"], "symptoms": result["symptoms"], "audit_txid": audit_txid}
        if result["status"] == "answered":
            out["medicine_classes"] = [
                {"class": c["label"], "probability": c["p"],
                 "pakistan_brands": [f"{b['generic']}: {b['brands']}" for b in c["brands"]],
                 "note": c.get("note", "")} for c in result["classes"]]
        else:
            out["reason"] = result["reason"]
        return out


TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "governance_check",
        "description": "Required before answering ANY question about symptoms, illness or medicines. "
                       "Sends the user's message to the blockchain governance contract and returns "
                       "APPROVED, BLOCKED or ESCALATE with a decision_txid.",
        "parameters": {"type": "object", "properties": {
            "stay_id": {"type": "integer",
                        "description": "8-digit ED stay id, only if the user mentions one. Otherwise omit."}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "predict",
        "description": "Predict medicine classes and Pakistani brand names for the governed message. "
                       "Only works with the decision_txid of an APPROVED governance_check.",
        "parameters": {"type": "object", "properties": {
            "decision_txid": {"type": "string", "description": "decision_txid from governance_check"}},
            "required": ["decision_txid"]}}},
]
