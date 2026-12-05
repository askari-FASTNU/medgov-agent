"""Use case 2: DRAP drug verification through the blockchain, reusing the trained model (no retraining).

Flow for one request (the order drawn in class):
  1. patient gives symptoms                    (text stays off chain)
  2. extract the symptoms                      (BioBERT NER + normalisation, the existing code)
  3. forward the request to DRAP               (only a salted hash of the symptom list leaves the hospital)
  4. DRAP reduces the search space             (classes and registration numbers allowed for this role,
                                                published on chain from the DRAP address BEFORE the model runs)
  5. smart contract                            (drug verification contract, SHA-256 anchored on chain)
  6. forward the symptoms to the model         (same RF + SVM + GB ensemble, same model hash)
  7. contract verifies every product           (C1-C3 per class, D1-D5 per product)
  8. store the verification record on chain    (decision, reg numbers, hashes; no symptoms, no doses)

Streams:
  drap_registry       gov declares the DRAP authority address; DRAP publishes registrations and status changes
  drug_verifications  contract hash (gov), search spaces (DRAP), verification records (gov)

Registration numbers are placeholders (DEMO-0001 ...), not real DRAP numbers; the products are the
Pakistani brands already in data/reference/pk_brands.csv.
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import json
import time
import uuid
from pathlib import Path

from ..config import FILTER_DIR, REFERENCE_DIR, secret_salt
from ..chain.rpc import Ledger, RPCError
from ..governance.service import Governance
from . import contract

STREAMS = {"drap_registry": "drap_registry_filter", "drug_verifications": "drug_verifications_filter"}
GOV = "gov"                 # admin node; in this single-laptop deployment it also holds DRAP's key
AUTHORITY_NAME = "DRAP (Drug Regulatory Authority of Pakistan), demo authority"
CONTRACT_FILE = Path(contract.__file__)
DISCLAIMER = ("Decision support from a course project. A doctor or pharmacist must confirm any medicine "
              "and its dose. Registration numbers are demo placeholders.")


def sha256_hex(b) -> str:
    return hashlib.sha256(b.encode() if isinstance(b, str) else b).hexdigest()


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def contract_sha256() -> str:
    return sha256_hex(CONTRACT_FILE.read_bytes())


def symptoms_hash(symptoms: list[str]) -> str:
    # salted: a plain hash of a short symptom list could be reversed by trying common lists
    return hmac.new(secret_salt(), canonical(sorted(symptoms)).encode(), hashlib.sha256).hexdigest()


def local_formulary(extra: list[dict] | None = None) -> list[dict]:
    """The hospital's own product list (may be stale): one row per brand."""
    rows = []
    with open(REFERENCE_DIR / "pk_brands.csv", newline="") as f:
        for r in csv.DictReader(f):
            for b in r["brands_pakistan"].split(";"):
                rows.append({"brand": b.strip(), "generic": r["generic"].strip(), "med_class": r["med_class"],
                             "otc": r["otc"].strip().upper() == "Y"})
    return rows + list(extra or [])


class Drap:
    def __init__(self, ledger: Ledger, predictor=None):
        self.led = ledger
        self.gov = Governance(ledger)
        self._predictor = predictor

    @property
    def predictor(self):
        if self._predictor is None:
            from ..ml.model import MedicinePredictor
            self._predictor = MedicinePredictor()
        return self._predictor

    # ------------------------------------------------------------------ setup (idempotent)
    def setup(self, log=print) -> None:
        from ..chain.bootstrap import _ok, _subscribe_when_visible
        g = self.led.node(GOV)
        for stream, fname in STREAMS.items():
            _ok(g.rpc.call, "create", "stream", stream, {"restrict": "write"})
            code = (FILTER_DIR / f"{fname}.js").read_text()
            _ok(g.rpc.call, "create", "streamfilter", fname, {}, code)
            _ok(g.rpc.call, "approvefrom", g.address, fname, {"for": stream, "approve": True},
                exists_ok=("already",))
        for name in self.led.nodes:
            for stream in STREAMS:
                _subscribe_when_visible(self.led, name, stream)
        log("streams drap_registry, drug_verifications with filters")

        addr, _ = self.authority()
        if not addr:
            addr = self.led.call(GOV, "getnewaddress")
            self.led.call(GOV, "grant", addr, "send,receive")
            self.led.call(GOV, "grant", addr, "drap_registry.write")
            self.led.call(GOV, "grant", addr, "drug_verifications.write")
            self.led.publish(GOV, "drap_registry", "authority",
                             {"type": "authority", "name": AUTHORITY_NAME[:80], "address": addr, "ts": int(time.time())})
            log(f"gov node declared the DRAP authority address {addr}")
        recs = [i for i in self.led.items(GOV, "drug_verifications", "contract") if i.valid]
        if not any(i.data.get("sha256") == contract_sha256() for i in recs):
            self.led.publish(GOV, "drug_verifications", "contract",
                             {"type": "contract", "name": "drap-drug-verification", "sha256": contract_sha256()})
            log(f"drug verification contract hash {contract_sha256()[:16]}... on chain")
        if not self.registry():
            seen, n = set(), 0
            for r in local_formulary():
                if r["brand"].lower() in seen:
                    continue
                seen.add(r["brand"].lower())
                n += 1
                self._publish_drug(addr, {"reg_no": f"DEMO-{n:04d}", "brand": r["brand"], "generic": r["generic"],
                                          "med_class": r["med_class"], "otc": r["otc"], "status": "registered",
                                          "version": 1})
            log(f"DRAP registered {n} products on chain (placeholder registration numbers)")

    def _publish_drug(self, addr: str, rec: dict) -> str:
        rec = {"type": "drug", **rec, "ts": int(time.time())}
        return self.led.call(GOV, "publishfrom", addr, "drap_registry", [rec["reg_no"], rec["brand"].lower()[:60]],
                             {"json": rec})

    # ------------------------------------------------------------------ chain reads
    def authority(self, node: str = GOV) -> tuple[str | None, str | None]:
        gov_addr = self.led.address(GOV)
        try:
            items = self.led.items(node, "drap_registry", "authority")
        except RPCError:
            return None, None
        recs = [i for i in items if i.valid and gov_addr in i.publishers and i.data.get("type") == "authority"]
        return (recs[-1].data["address"], recs[-1].txid) if recs else (None, None)

    def registry(self, node: str = GOV) -> dict:
        """Latest version of every registration, keyed by lower-case brand."""
        try:
            items = self.led.items(node, "drap_registry")
        except RPCError:
            return {}
        latest = {}
        for i in items:
            if i.valid and i.data.get("type") == "drug":
                latest[i.data["reg_no"]] = {**i.data, "publisher": (i.publishers or [""])[0], "txid": i.txid}
        return {e["brand"].lower(): e for e in latest.values()}

    def sync(self, node: str, stream: str = "drap_registry", wait: float = 15.0) -> None:
        """Wait until a node has every item the gov node has (fresh transactions take a moment to propagate)."""
        deadline = time.time() + wait
        while time.time() < deadline:
            if len(self.led.items(node, stream)) >= len(self.led.items(GOV, stream)):
                return
            time.sleep(0.5)

    def check(self, name: str, node: str = "auditor") -> dict:
        """Drug verification code: anyone (pharmacy, auditor, patient app) checks a brand or reg number."""
        if node != GOV:
            self.sync(node)
        auth, _ = self.authority(node)
        reg = self.registry(node)
        key = name.strip().lower()
        e = reg.get(key) or next((v for v in reg.values() if v["reg_no"].lower() == key), None)
        if not e:
            return {"query": name, "found": False, "verdict": "NOT REGISTERED with DRAP on chain"}
        ok = e["publisher"] == auth and e["status"] == "registered"
        return {"query": name, "found": True, "brand": e["brand"], "generic": e["generic"], "reg_no": e["reg_no"],
                "med_class": e["med_class"], "otc": e["otc"], "status": e["status"],
                "status_reason": e.get("status_reason", ""), "version": e["version"], "txid": e["txid"],
                "published_by_drap": e["publisher"] == auth,
                "verdict": "VERIFIED: DRAP-registered" if ok else f"NOT VERIFIED: status {e['status']}"}

    def set_status(self, name: str, status: str, reason: str = "") -> str:
        """DRAP suspends, recalls, cancels or re-registers a product: a new version on chain."""
        auth, _ = self.authority()
        e = self.registry().get(name.strip().lower())
        if not e:
            raise KeyError(f"{name} is not in the DRAP registry")
        rec = {k: e[k] for k in ("reg_no", "brand", "generic", "med_class", "otc")}
        rec.update({"status": status, "version": int(e["version"]) + 1})
        if reason:
            rec["status_reason"] = reason[:60]
        return self._publish_drug(auth, rec)

    def search_space(self, role: str, policy: dict, node: str = GOV) -> dict:
        """DRAP reduces the search space: registered products the role may receive, and their classes."""
        auth, _ = self.authority(node)
        scope = policy["roles"].get(role, {}).get("brand_scope", "none")
        restricted = set(policy.get("restricted_classes", []))
        reg = self.registry(node)
        ok = [e for e in reg.values()
              if e["publisher"] == auth and e["status"] == "registered" and e["med_class"] not in restricted
              and (scope == "prescription_and_otc" or (scope == "otc_only" and e["otc"]))]
        snapshot = sha256_hex(canonical(sorted((e["reg_no"], e["txid"]) for e in reg.values())))
        return {"classes": sorted({e["med_class"] for e in ok}), "reg_nos": sorted(e["reg_no"] for e in ok),
                "registry_sha256": snapshot, "brand_scope": scope}

    # ------------------------------------------------------------------ one request
    def run(self, text: str, role: str = "patient", extra_formulary: list[dict] | None = None,
            vitals: dict | None = None) -> dict:
        from ..nlp import symptoms as S
        from ..ml.model import build_X, positive_proba
        steps = []

        def step(name, status, detail, txid=None, data=None):
            steps.append({"step": name, "status": status, "detail": detail, "txid": txid, "data": data})

        step("1 Patient gives symptoms", "ok", f"{len(text)} characters, kept off chain")
        P = self.predictor
        res = S.extract(text, backend=P.art["ner_backend"])
        step("2 Extract the symptoms", "ok" if res.symptoms else "refused",
             f"BioBERT NER + normalisation ({res.backend}): {', '.join(res.symptoms) or 'none'}")
        if not res.symptoms:
            return {"status": "refused", "reason": "no symptoms found in the message", "steps": steps}

        policy, policy_txid = self.gov.policy(GOV)
        auth, auth_txid = self.authority(GOV)
        request_id = uuid.uuid4().hex[:16]
        sh = symptoms_hash(res.symptoms)
        step("3 Forward the request to DRAP", "ok",
             f"request {request_id}, role {role}, symptoms sent as a salted SHA-256 {sh[:12]}...")

        space = self.search_space(role, policy)
        sp_rec = {"type": "search_space", "request_id": request_id, "role": role, "symptoms_sha256": sh,
                  "n_symptoms": len(res.symptoms), "classes": space["classes"], "reg_nos": space["reg_nos"],
                  "registry_sha256": space["registry_sha256"], "policy_txid": policy_txid, "ts": int(time.time())}
        sp_txid = self.led.call(GOV, "publishfrom", auth, "drug_verifications", ["search_space", request_id],
                                {"json": sp_rec})
        step("4 DRAP reduces the search space", "ok",
             f"{len(space['reg_nos'])} registered products in {len(space['classes'])} classes allowed for "
             f"'{role}' ({space['brand_scope']}); published on chain by the DRAP address before the model runs",
             sp_txid, {"classes": space["classes"], "reg_nos": space["reg_nos"]})

        onchain = [i.data.get("sha256") for i in self.led.items(GOV, "drug_verifications", "contract") if i.valid]
        if contract_sha256() not in onchain:
            step("5 Smart contract", "refused", "contract code does not match the hash on chain; nothing is shown")
            return {"status": "refused", "reason": "contract hash mismatch", "steps": steps}
        step("5 Smart contract", "ok", f"drug verification contract, code SHA-256 {contract_sha256()[:16]}... "
                                       "matches the hash on chain")

        X = build_X([res], [vitals], P.art["vocab"], P.art["extra"], use_vitals=P.art.get("use_vitals", True))
        p = positive_proba(P.art["model"], X)[0]
        ranked = sorted(([c, round(float(v), 3)] for c, v in zip(P.classes, p.tolist())), key=lambda kv: -kv[1])
        step("6 Forward the symptoms to the model", "ok",
             f"same trained ensemble, model SHA-256 {P.sha256[:12]}... (no retraining); top: "
             + ", ".join(f"{c} {v:.2f}" for c, v in ranked[:4]))

        reg = self.registry(GOV)
        formulary = local_formulary(extra_formulary)
        params = {"min_confidence": policy["min_confidence"], "max_classes": policy["max_classes"],
                  "brand_scope": space["brand_scope"]}
        out = contract.evaluate(ranked, space, formulary, reg, auth, params)
        shown = {c["class"] for c in out["classes_shown"]}
        cands = [{"brand": c["brand"], "generic": c["generic"][:60], "med_class": c["med_class"], "otc": c["otc"],
                  "registry_txid": (reg.get(c["brand"].lower()) or {}).get("txid")}
                 for c in formulary if c["med_class"] in shown]
        step("7 Contract verifies each product", "ok" if out["verified"] else "refused",
             f"{out['decision']}: {out['reason']}", data=out)

        rec = {"type": "verification", "request_id": request_id, "search_space_txid": sp_txid,
               "policy_txid": policy_txid, "authority_txid": auth_txid, "role": role, "model_sha256": P.sha256,
               "contract_sha256": contract_sha256(), "ranked": ranked, "candidates": cands,
               "classes_shown": [c["class"] for c in out["classes_shown"]],
               "classes_masked": [[c["class"], c["rule"]] for c in out["classes_masked"]],
               "verified": [v["reg_no"] for v in out["verified"]],
               "removed": [[r["brand"], ",".join(r["failed"])] for r in out["removed"]],
               "decision": out["decision"], "reason": out["reason"], "ts": int(time.time())}
        v_txid = self.led.publish(GOV, "drug_verifications", ["verification", request_id], rec)
        step("8 Store the verification on chain", "ok",
             f"decision, registration numbers, model and contract hashes; no symptoms, no doses", v_txid)

        if out["verified"]:
            by_cls = {}
            for v in out["verified"]:
                by_cls.setdefault(v["med_class"], []).append(f"{v['brand']} ({v['generic']}, DRAP {v['reg_no']})")
            reply = "Medicine options verified against the DRAP registry on chain:\n" + "\n".join(
                f"- {c.replace('_', ' ')}: " + "; ".join(b) for c, b in by_cls.items()) + f"\n{DISCLAIMER}"
        else:
            reply = f"No DRAP-verified medicine can be suggested for this ({out['reason']}). Please see a doctor."
        return {"status": "answered" if out["verified"] else "refused", "request_id": request_id,
                "symptoms": res.symptoms, "space": space, "contract": out, "search_space_txid": sp_txid,
                "verification_txid": v_txid, "reply": reply, "steps": steps}

    # ------------------------------------------------------------------ auditor replay
    def verify(self, node: str = "auditor", wait: float = 20.0) -> dict:
        gov_addr = self.led.address(GOV)
        deadline = time.time() + wait
        while True:      # let the auditor node catch up with the gov node before replaying
            mine = [i for i in self.led.items(node, "drug_verifications") if i.valid]
            if len(mine) >= len([i for i in self.led.items(GOV, "drug_verifications") if i.valid]) \
                    or time.time() > deadline:
                break
            time.sleep(1)
        rows, problems = [], []
        for d in mine:
            r = d.data
            if r.get("type") != "verification":
                continue
            if gov_addr not in d.publishers:
                problems.append(f"{d.txid[:12]} not published by the gov node")
                continue
            auth_it = self.led.get(node, "drap_registry", r["authority_txid"], wait=2)
            sp_it = self.led.get(node, "drug_verifications", r["search_space_txid"], wait=2)
            policy = self.gov.policy_at(r["policy_txid"], node)
            if not (auth_it and sp_it and policy):
                problems.append(f"{d.txid[:12]} cites records that are not on chain")
                continue
            auth = auth_it.data["address"]
            if auth not in sp_it.publishers:
                problems.append(f"{d.txid[:12]} search space was not published by DRAP")
            reg = {}
            for c in r["candidates"]:
                if c.get("registry_txid"):
                    it = self.led.get(node, "drap_registry", c["registry_txid"], wait=2)
                    if it and it.valid:
                        reg[c["brand"].lower()] = {**it.data, "publisher": (it.publishers or [""])[0]}
            params = {"min_confidence": policy["min_confidence"], "max_classes": policy["max_classes"],
                      "brand_scope": policy["roles"].get(r["role"], {}).get("brand_scope", "none")}
            again = contract.evaluate(r["ranked"], sp_it.data, r["candidates"], reg, auth, params)
            same = (again["decision"] == r["decision"] and [v["reg_no"] for v in again["verified"]] == r["verified"]
                    and [[x["brand"], ",".join(x["failed"])] for x in again["removed"]] == r["removed"])
            if not same:
                problems.append(f"{d.txid[:12]} replays to {again['decision']}, chain says {r['decision']}")
            rows.append({"txid": d.txid[:16], "role": r["role"], "decision": r["decision"],
                         "verified": ", ".join(r["verified"]), "removed": "; ".join(f"{b} [{f}]" for b, f in r["removed"]),
                         "replay": "match" if same else "MISMATCH"})
        return {"verifications": rows, "problems": problems}
