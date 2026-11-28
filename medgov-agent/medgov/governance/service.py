"""Governance layer: requests, decisions, consent, policy, the prediction gate, audit and replay.

Who runs what:
  hospital node (AI agent)  submit_request(), authorize() before the ML layer, write_audit()
  gov node (governor)       decide(): reads the request and the policy from chain, runs contract.py
  auditor node              verify(): re-runs every decision from chain data and checks the audit trail
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass

from ..chain.bootstrap import contract_sha256
from ..chain.rpc import Item, Ledger, RPCError
from ..config import secret_salt
from ..nlp import symptoms as S
from . import contract


class GovernanceError(Exception):
    pass


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def subject_ref(subject_id) -> str:
    """Keyed hash of a patient id. Without the off-chain salt nobody can link it back to MIMIC."""
    return hmac.new(secret_salt(), str(subject_id).encode(), hashlib.sha256).hexdigest()


@dataclass
class Prompt:
    """The off-chain request content. Only its hash goes on chain."""
    text: str
    vitals: dict | None = None
    stay_id: int | None = None
    subject_id: int | None = None

    def digest(self) -> str:
        return sha256(canonical({"text": self.text, "vitals": self.vitals or {}, "stay_id": self.stay_id}))


class Governance:
    def __init__(self, ledger: Ledger):
        self.ledger = ledger

    # ------------------------------------------------------------ policy
    def policy(self, node: str = "gov") -> tuple[dict, str]:
        gov_addr = self.ledger.address("gov")
        best = None
        for it in self.ledger.items(node, "policy"):
            if it.valid and it.data.get("type") == "policy" and gov_addr in it.publishers:
                if best is None or it.data["version"] >= best.data["version"]:
                    best = it
        if best is None:
            raise GovernanceError("no policy on chain; run the bootstrap first")
        return best.data, best.txid

    def policy_at(self, txid: str, node: str = "auditor") -> dict | None:
        it = self.ledger.get(node, "policy", txid, wait=2)
        return it.data if it and it.valid else None

    def onchain_contract(self, node: str = "gov") -> dict | None:
        gov_addr = self.ledger.address("gov")
        recs = [i for i in self.ledger.items(node, "policy", "contract") if i.valid and gov_addr in i.publishers]
        return recs[-1].data if recs else None

    def publish_policy(self, changes: dict) -> tuple[dict, str]:
        """New policy version = current policy with changes applied. Only the gov node can write it."""
        current, _ = self.policy("gov")
        new = json.loads(json.dumps(current))
        for k, v in changes.items():
            new[k] = v
        new["version"] = int(current["version"]) + 1
        txid = self.ledger.publish("gov", "policy", f"v{new['version']}", new)
        return new, txid

    # ------------------------------------------------------------ consent
    def set_consent(self, subject_id, purpose: str, granted: bool) -> str:
        rec = {"type": "consent", "subject_ref": subject_ref(subject_id), "purpose": purpose,
               "granted": bool(granted), "ts": int(time.time())}
        return self.ledger.publish("gov", "consent", rec["subject_ref"], rec)

    def consent(self, ref: str, purpose: str, node: str = "gov", before_txid: str | None = None) -> dict | None:
        gov_addr = self.ledger.address("gov")
        latest = None
        for it in self.ledger.items(node, "consent", ref):
            if it.valid and gov_addr in it.publishers and it.data.get("purpose") == purpose:
                latest = {"txid": it.txid, "granted": it.data["granted"], "purpose": purpose}
        return latest

    # ------------------------------------------------------------ agent side
    def build_request(self, role: str, purpose: str, prompt: Prompt) -> dict:
        res = S.extract(prompt.text)
        req = {"type": "gov_request", "request_id": uuid.uuid4().hex, "role": role, "purpose": purpose,
               "prompt_sha256": prompt.digest(), "flags": S.prompt_flags(prompt.text, res),
               "agent": "medgov-agent/1.0", "ts": int(time.time())}
        if prompt.subject_id is not None:
            req["subject_ref"] = subject_ref(prompt.subject_id)
        return req

    def submit_request(self, role: str, purpose: str, prompt: Prompt) -> tuple[str, dict]:
        req = self.build_request(role, purpose, prompt)
        txid = self.ledger.publish("hospital", "gov_requests", req["request_id"], req)
        return txid, req

    # ------------------------------------------------------------ governor (gov node)
    def decide(self, request_txid: str) -> tuple[str, dict]:
        local = contract_sha256()
        onchain = self.onchain_contract("gov")
        if not onchain or onchain.get("sha256") != local:
            raise GovernanceError("contract.py does not match the contract hash on chain; refusing to decide")
        it = self.ledger.get("gov", "gov_requests", request_txid)
        if it is None or not it.valid:
            raise GovernanceError(f"request {request_txid[:16]}... not found on chain")
        req = it.data
        policy, policy_txid = self.policy("gov")
        consent = self.consent(req["subject_ref"], req["purpose"], "gov") if req.get("subject_ref") else None
        already = any(i.valid for i in self.ledger.items("gov", "gov_decisions", req["request_id"]))
        result = contract.evaluate(req, policy, {"consent": consent, "already_decided": already})
        rec = {"type": "gov_decision", "request_id": req["request_id"], "request_txid": request_txid,
               "role": req["role"], "purpose": req["purpose"], **result,
               "policy_version": policy["version"], "policy_txid": policy_txid,
               "consent_txid": consent["txid"] if consent else None,
               "contract_sha256": local, "contract_version": contract.CONTRACT_VERSION}
        txid = self.ledger.publish("gov", "gov_decisions", [req["request_id"], request_txid], rec)
        return txid, rec

    def pending_requests(self) -> list[Item]:
        decided = {i.data["request_txid"] for i in self.ledger.items("gov", "gov_decisions") if i.valid}
        return [i for i in self.ledger.items("gov", "gov_requests") if i.valid and i.txid not in decided]

    def wait_for_decision(self, request_id: str, timeout: float = 30) -> tuple[str, dict]:
        found = self.ledger.wait_for_key("hospital", "gov_decisions", request_id, timeout)
        gov_addr = self.ledger.address("gov")
        found = [i for i in found if gov_addr in i.publishers]
        if not found:
            raise GovernanceError("no decision from the governance node yet")
        return found[0].txid, found[0].data

    # ------------------------------------------------------------ ML gate (hospital node)
    def authorize(self, decision_txid: str, prompt: Prompt) -> tuple[dict, dict]:
        """The ML layer runs only if all of these hold, checked against the chain, not the agent's word."""
        it = self.ledger.get("hospital", "gov_decisions", decision_txid, wait=5)
        if it is None or not it.valid:
            raise GovernanceError("no valid decision with this txid on chain")
        if self.ledger.address("gov") not in it.publishers:
            raise GovernanceError("decision was not published by the governance node")
        d = it.data
        if d["decision"] != contract.APPROVED:
            raise GovernanceError(f"decision is {d['decision']}: {d.get('reason')}")
        if time.time() > d["expires_ts"]:
            raise GovernanceError("approval has expired")
        req_item = self.ledger.get("hospital", "gov_requests", d["request_txid"], wait=5)
        if req_item is None or not req_item.valid:
            raise GovernanceError("the approved request is missing from chain")
        if req_item.data["prompt_sha256"] != prompt.digest():
            raise GovernanceError("this prompt does not match the one that was approved (hash mismatch)")
        if any(i.valid for i in self.ledger.items("hospital", "audit_log", decision_txid)):
            raise GovernanceError("this approval was already used once")
        return d, req_item.data

    def write_audit(self, decision_txid: str, decision: dict, prompt: Prompt, output: dict,
                    model_sha: str, ner_backend: str) -> str:
        rec = {"type": "audit", "decision_txid": decision_txid, "request_id": decision["request_id"],
               "input_sha256": prompt.digest(), "output_sha256": sha256(canonical(output)),
               "model_sha256": model_sha, "ner_backend": ner_backend,
               "outcome": output.get("status", "answered"),
               "classes": [c["class"] for c in output.get("classes", [])],
               "guardrails": [g["id"] for g in output.get("guardrails", [])], "ts": int(time.time())}
        return self.ledger.publish("hospital", "audit_log", [decision_txid, decision["request_id"]], rec)

    # ------------------------------------------------------------ auditor
    def verify(self, node: str = "auditor") -> dict:
        """Re-run every decision with contract.py and the policy/consent it cites; check the audit trail."""
        gov_addr, hosp_addr = self.ledger.address("gov"), self.ledger.address("hospital")
        local = contract_sha256()
        onchain = self.onchain_contract(node)
        decisions = [i for i in self.ledger.items(node, "gov_decisions") if i.valid]
        audits = [i for i in self.ledger.items(node, "audit_log") if i.valid]
        rows, problems = [], []
        if not onchain or onchain.get("sha256") != local:
            problems.append("local contract.py differs from the contract hash on chain")
        for it in decisions:
            d = it.data
            row = {"decision_txid": it.txid, "request_id": d["request_id"], "decision": d["decision"],
                   "role": d.get("role"), "policy_version": d["policy_version"]}
            if gov_addr not in it.publishers:
                problems.append(f"{it.txid[:12]} not published by the governance node")
            req = self.ledger.get(node, "gov_requests", d["request_txid"], wait=2)
            pol = self.policy_at(d["policy_txid"], node)
            if req is None or pol is None:
                row["replay"] = "missing inputs"
                problems.append(f"{it.txid[:12]} cites a request or policy that isn't on chain")
            else:
                cons = None
                if d.get("consent_txid"):
                    c = self.ledger.get(node, "consent", d["consent_txid"], wait=2)
                    cons = {"txid": c.txid, "granted": c.data["granted"], "purpose": c.data["purpose"]} if c else None
                earlier = [x for x in decisions if x.data["request_id"] == d["request_id"]]
                already = earlier and earlier[0].txid != it.txid
                again = contract.evaluate(req.data, pol, {"consent": cons, "already_decided": bool(already)})
                same = again["decision"] == d["decision"] and again["rules"] == d["rules"]
                row["replay"] = "match" if same else f"MISMATCH (re-run gives {again['decision']})"
                if not same:
                    problems.append(f"{it.txid[:12]} does not replay to the same decision")
                if d["contract_sha256"] != (onchain or {}).get("sha256"):
                    row["replay"] += ", other contract version"
            used = [a for a in audits if it.txid in a.keys]
            row["audits"] = len(used)
            if len(used) > 1:
                problems.append(f"{it.txid[:12]} approval used {len(used)} times")
            if used and d["decision"] != contract.APPROVED:
                problems.append(f"{it.txid[:12]} has a prediction although it was {d['decision']}")
            rows.append(row)
        for a in audits:
            if hosp_addr not in a.publishers:
                problems.append(f"audit {a.txid[:12]} not written by the hospital node")
            if a.data["decision_txid"] not in {d.txid for d in decisions}:
                problems.append(f"audit {a.txid[:12]} has no matching decision")
        return {"contract_sha256_local": local, "contract_sha256_chain": (onchain or {}).get("sha256"),
                "decisions": rows, "audit_records": len(audits), "problems": problems}
