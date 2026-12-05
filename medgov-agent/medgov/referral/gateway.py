"""Governance gateway for inter-agent referral messages, on MultiChain.

Streams (all write-restricted, each with a stream filter that every node runs):
  agent_registry    gov      agent identity: MultiChain address, X25519 public key, role, provider, status
  access_policy     gov      referral contract hash, then versioned field-level access policies
  agent_messages    agents   message ENVELOPES published from the sender's own address (hashes + field names)
  access_decisions  gov      the gateway's decision and audit record for every message (no content)

Message path (agents never talk to each other directly):
  1. sender signs (msg_id, SHA-256 of payload) with its MultiChain key, encrypts the payload to the
     gateway's public key (transport), and publishes the envelope on chain from its registered address
  2. gateway (policy decision + enforcement point, on the gov node) decrypts the payload, verifies hash
     and signature, reads the registry and policy from the chain and runs the referral contract
  3. gateway delivers only the permitted fields, encrypted to the recipient's registered public key,
     drops the transit copy, and publishes the decision with field names and hashes to access_decisions
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from pathlib import Path

from ..config import CONFIG_DIR, FILTER_DIR, ROOT, load_json, secret_salt
from ..chain.rpc import Ledger, RPCError
from . import contract, crypto

STREAM_WRITERS = {"agent_registry": "gov", "access_policy": "gov", "agent_messages": None,
                  "access_decisions": "gov"}
FILTERS = {"agent_registry": "agent_registry_filter", "access_policy": "access_policy_filter",
           "agent_messages": "agent_messages_filter", "access_decisions": "access_decisions_filter"}
AGENTS = {
    "triage_agent": {"role": "triage", "provider": "CityCare Triage (provider A)"},
    "specialist_agent": {"role": "specialist", "provider": "MedSpecialists (provider B)"},
    "scheduling_agent": {"role": "scheduling", "provider": "BookWell Scheduling (provider C)"},
}
AGENT_NODE = "hospital"          # wallet that holds the agents' keys in this single-laptop deployment
GATEWAY_NODE = "gov"
POLICY_V1 = CONFIG_DIR / "referral_policy_v1.json"
WORK = ROOT / "data" / "referral"     # agent keys, transit and inbox stores (off chain, git-ignored)
CONTRACT_FILE = Path(contract.__file__)


def sha256_hex(b: bytes | str) -> str:
    return hashlib.sha256(b.encode() if isinstance(b, str) else b).hexdigest()


def canonical(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()


def referral_ref(referral_id: str) -> str:
    return hmac.new(secret_salt(), f"referral:{referral_id}".encode(), hashlib.sha256).hexdigest()


def contract_sha256() -> str:
    return sha256_hex(CONTRACT_FILE.read_bytes())


class GovernanceRefused(Exception):
    pass


class Referral:
    def __init__(self, ledger: Ledger, workdir: Path | None = None):
        self.led = ledger
        self.work = Path(workdir) if workdir else WORK
        self.state_file = self.work / "agents.json"
        self.state = load_json(self.state_file, {}) or {}

    # ------------------------------------------------------------------ keys and state
    def _key_file(self, agent_id: str) -> Path:
        return self.work / "keys" / f"{agent_id}.json"

    def private_key(self, agent_id: str) -> str:
        return json.loads(self._key_file(agent_id).read_text())["private"]

    def address(self, agent_id: str) -> str:
        return self.state["agents"][agent_id]

    # ------------------------------------------------------------------ setup (idempotent)
    def setup(self, log=print) -> None:
        from ..chain.bootstrap import _ok, _subscribe_when_visible
        gov = self.led.node(GATEWAY_NODE)
        for stream, writer in STREAM_WRITERS.items():
            _ok(gov.rpc.call, "create", "stream", stream, {"restrict": "write"})
        for stream, fname in FILTERS.items():
            code = (FILTER_DIR / f"{fname}.js").read_text()
            _ok(gov.rpc.call, "create", "streamfilter", fname, {}, code)
            _ok(gov.rpc.call, "approvefrom", gov.address, fname, {"for": stream, "approve": True},
                exists_ok=("already",))
        for name in self.led.nodes:
            for stream in STREAM_WRITERS:
                _subscribe_when_visible(self.led, name, stream)
        log("streams agent_registry, access_policy, agent_messages, access_decisions with filters")

        if self.state.get("chain") != self._chain_id():
            self.state = {"chain": self._chain_id(), "agents": {}}
        (self.work / "keys").mkdir(parents=True, exist_ok=True)
        reg = self.registry()
        for agent_id, meta in [("gateway", {"role": "gateway", "provider": "Health authority (gov node)"}),
                               *AGENTS.items()]:
            if agent_id in reg:
                continue
            if agent_id == "gateway":
                addr = gov.address
            else:
                addr = self.led.call(AGENT_NODE, "getnewaddress")
                self.led.call(GATEWAY_NODE, "grant", addr, "send,receive")
                self.led.call(GATEWAY_NODE, "grant", addr, "agent_messages.write")
            priv, pub = crypto.generate_keypair()
            self._key_file(agent_id).write_text(json.dumps({"agent_id": agent_id, "private": priv}))
            self.state["agents"][agent_id] = addr
            self._publish_registry(agent_id, meta["role"], meta["provider"], addr, pub, "active", 1)
            log(f"registered {agent_id:17} {meta['role']:10} address {addr}")
        self.state_file.write_text(json.dumps(self.state, indent=2))

        pol_items = [i for i in self.led.items(GATEWAY_NODE, "access_policy") if i.valid]
        if not any(i.data.get("type") == "contract" and i.data.get("sha256") == contract_sha256() for i in pol_items):
            self.led.publish(GATEWAY_NODE, "access_policy", "contract",
                             {"type": "contract", "name": "referral-access-contract", "sha256": contract_sha256()})
            log(f"referral contract hash {contract_sha256()[:16]}... on chain")
        if not any(i.data.get("type") == "access_policy" for i in pol_items):
            pol = json.loads(POLICY_V1.read_text())
            self.led.publish(GATEWAY_NODE, "access_policy", f"v{pol['version']}", pol)
            log("access policy v1 on chain")

    def _chain_id(self) -> str:
        info = self.led.info(GATEWAY_NODE)
        return f"{info.get('chainname')}:{self.led.address(GATEWAY_NODE)}"

    def _publish_registry(self, agent_id, role, provider, addr, pub, status, version) -> str:
        rec = {"type": "agent", "agent_id": agent_id, "role": role, "provider": provider, "address": addr,
               "pubkey": pub, "status": status, "version": version, "ts": int(time.time())}
        return self.led.publish(GATEWAY_NODE, "agent_registry", agent_id, rec)

    # ------------------------------------------------------------------ chain reads
    def registry(self, node: str = GATEWAY_NODE) -> dict:
        """Latest entry per agent, with the txid of that entry."""
        out = {}
        for it in self.led.items(node, "agent_registry"):
            if it.valid and it.data.get("type") == "agent":
                out[it.data["agent_id"]] = dict(it.data, txid=it.txid, publisher=(it.publishers or [""])[0])
        # only entries the gov node published count
        gov = self.led.address(GATEWAY_NODE)
        return {k: v for k, v in out.items() if v["publisher"] == gov}

    def policy(self, node: str = GATEWAY_NODE) -> tuple[dict, str]:
        pol = [i for i in self.led.items(node, "access_policy") if i.valid and i.data.get("type") == "access_policy"]
        if not pol:
            raise GovernanceRefused("no access policy on chain; run: python -m medgov referral setup")
        return pol[-1].data, pol[-1].txid

    def chain_contract_sha(self, node: str = GATEWAY_NODE) -> str | None:
        c = [i for i in self.led.items(node, "access_policy") if i.valid and i.data.get("type") == "contract"]
        return c[-1].data["sha256"] if c else None

    # ------------------------------------------------------------------ admin actions (gov node)
    def set_status(self, agent_id: str, status: str) -> str:
        cur = self.registry()[agent_id]
        txid = self._publish_registry(agent_id, cur["role"], cur["provider"], cur["address"], cur["pubkey"],
                                      status, int(cur["version"]) + 1)
        perm = "agent_messages.write"
        try:
            if status == "revoked":
                self.led.call(GATEWAY_NODE, "revoke", cur["address"], perm)
            else:
                self.led.call(GATEWAY_NODE, "grant", cur["address"], perm)
        except RPCError:
            pass
        return txid

    def publish_policy(self, changes: dict) -> tuple[dict, str]:
        cur, _ = self.policy()
        new = dict(cur, **changes, version=int(cur["version"]) + 1)
        return new, self.led.publish(GATEWAY_NODE, "access_policy", f"v{new['version']}", new)

    # ------------------------------------------------------------------ sender side
    def send(self, sender_id: str, recipient_id: str, task: str, payload: dict,
             publish_as: str | None = None) -> dict:
        """Called by an agent. publish_as lets the demo impersonate another agent's identity."""
        msg_id = uuid.uuid4().hex
        body = canonical(payload)
        digest = sha256_hex(body)
        signer = publish_as or sender_id
        sig = self.led.call(AGENT_NODE, "signmessage", self.address(signer), f"{msg_id}:{digest}")
        gw_pub = self.registry()["gateway"]["pubkey"]
        transit = crypto.encrypt_for(gw_pub, json.dumps({"payload": payload, "signature": sig}).encode(), msg_id)
        (self.work / "transit").mkdir(parents=True, exist_ok=True)
        (self.work / "transit" / f"{msg_id}.json").write_text(json.dumps(transit))
        env = {"type": "envelope", "msg_id": msg_id, "sender_id": sender_id, "recipient_id": recipient_id,
               "task": task, "referral_ref": referral_ref(str(payload.get("referral_id", ""))),
               "field_names": sorted(payload), "payload_sha256": digest, "ts": int(time.time())}
        n = self.led.node(AGENT_NODE)
        txid = n.rpc.call("publishfrom", self.address(signer), "agent_messages", [msg_id, sender_id, recipient_id],
                          {"json": env})
        return {"msg_id": msg_id, "envelope_txid": txid, "envelope": env, "signed_by": self.address(signer)}

    # ------------------------------------------------------------------ gateway (gov node)
    def process(self, envelope_txid: str) -> dict:
        if self.chain_contract_sha() != contract_sha256():
            raise GovernanceRefused("referral contract on disk does not match the hash on chain")
        it = self.led.get(GATEWAY_NODE, "agent_messages", envelope_txid, wait=15)
        if it is None or not it.valid:
            raise GovernanceRefused(f"envelope {envelope_txid[:16]}... not found on chain")
        env, publisher = it.data, (it.publishers or [""])[0]
        reg = self.registry()
        policy, policy_txid = self.policy()
        sender, recipient = reg.get(env["sender_id"]), reg.get(env["recipient_id"])

        transit_file = self.work / "transit" / f"{env['msg_id']}.json"
        payload, signature = {}, ""
        try:
            opened = json.loads(crypto.decrypt(self.private_key("gateway"), json.loads(transit_file.read_text()),
                                               env["msg_id"]))
            payload, signature = opened["payload"], opened["signature"]
        except Exception:
            pass
        hash_ok = bool(payload) and sha256_hex(canonical(payload)) == env["payload_sha256"] \
            and sorted(payload) == list(env["field_names"])
        sig_ok = False
        if sender is not None and signature:
            try:
                sig_ok = bool(self.led.call(GATEWAY_NODE, "verifymessage", sender["address"], signature,
                                            f"{env['msg_id']}:{env['payload_sha256']}"))
            except RPCError:
                sig_ok = False
        checks = {"signature_ok": sig_ok, "payload_hash_ok": hash_ok}
        dec = contract.evaluate(env, publisher, sender, recipient, policy, checks)

        delivered, ct_sha = {}, ""
        if dec["decision"] != "BLOCKED":
            delivered = {k: payload[k] for k in dec["fields_delivered"]}
            blob = crypto.encrypt_for(recipient["pubkey"], canonical(delivered), env["msg_id"])
            inbox = self.work / "inbox" / env["recipient_id"]
            inbox.mkdir(parents=True, exist_ok=True)
            (inbox / f"{env['msg_id']}.json").write_text(json.dumps({"msg_id": env["msg_id"], "from": env["sender_id"],
                                                                     "task": env["task"], "blob": blob}))
            ct_sha = sha256_hex(json.dumps(blob, sort_keys=True))
        if transit_file.exists():
            transit_file.unlink()          # the gateway keeps no copy of the original (restricted) content

        rec = {"type": "access_decision", "msg_id": env["msg_id"], "msg_txid": envelope_txid,
               "sender_id": env["sender_id"], "recipient_id": env["recipient_id"], "task": env["task"],
               "publisher": publisher, "decision": dec["decision"], "reason": dec["reason"],
               "rules": [{"id": r["id"], "ok": r["ok"]} for r in dec["rules"]],
               "fields_requested": list(env["field_names"]), "fields_delivered": dec["fields_delivered"],
               "fields_redacted": dec["fields_redacted"], "checks": checks,
               "policy_version": policy["version"], "policy_txid": policy_txid,
               "sender_reg_txid": sender["txid"] if sender else "", "recipient_reg_txid": recipient["txid"] if recipient else "",
               "contract_sha256": contract_sha256(), "payload_sha256": env["payload_sha256"],
               "delivered_sha256": sha256_hex(canonical(delivered)) if delivered else "",
               "ciphertext_sha256": ct_sha, "ts": int(time.time())}
        txid = self.led.publish(GATEWAY_NODE, "access_decisions", [env["msg_id"], env["recipient_id"]], rec)
        return {"decision": dec, "audit_txid": txid, "audit": rec, "envelope": env, "publisher": publisher,
                "policy_version": policy["version"]}

    # ------------------------------------------------------------------ recipient side
    def read_inbox(self, agent_id: str) -> list[dict]:
        """Decrypt the recipient's delivered messages with its own private key and move them into its
        conversation history. Only what the gateway delivered can ever reach the history."""
        inbox, hist_file = self.work / "inbox" / agent_id, self.work / "history" / f"{agent_id}.json"
        hist = json.loads(hist_file.read_text()) if hist_file.exists() else []
        new = []
        for f in sorted(inbox.glob("*.json")) if inbox.exists() else []:
            m = json.loads(f.read_text())
            body = json.loads(crypto.decrypt(self.private_key(agent_id), m["blob"], m["msg_id"]))
            entry = {"msg_id": m["msg_id"], "from": m["from"], "task": m["task"], "content": body}
            hist.append(entry)
            new.append(entry)
            f.unlink()
        hist_file.parent.mkdir(parents=True, exist_ok=True)
        hist_file.write_text(json.dumps(hist, indent=2))
        return new

    def history(self, agent_id: str) -> list[dict]:
        f = self.work / "history" / f"{agent_id}.json"
        return json.loads(f.read_text()) if f.exists() else []

    # ------------------------------------------------------------------ auditor node
    def verify(self, node: str = "auditor") -> dict:
        """Re-run the referral contract for every decision from chain data alone."""
        problems, rows = [], []
        deadline = time.time() + 20         # let the auditor node catch up with the gov node first
        while len([i for i in self.led.items(node, "access_decisions") if i.valid]) < \
                len([i for i in self.led.items(GATEWAY_NODE, "access_decisions") if i.valid]) and time.time() < deadline:
            time.sleep(1)
        reg_items = {i.txid: i.data for i in self.led.items(node, "agent_registry") if i.valid}
        pol_items = {i.txid: i.data for i in self.led.items(node, "access_policy") if i.valid}
        envs = {i.txid: (i.data, (i.publishers or [""])[0]) for i in self.led.items(node, "agent_messages") if i.valid}
        gov = self.led.address(GATEWAY_NODE)
        for d in self.led.items(node, "access_decisions"):
            if not d.valid:
                continue
            r = d.data
            if (d.publishers or [""])[0] != gov:
                problems.append(f"{d.txid[:12]} not published by the gov node")
            env, pub = envs.get(r["msg_txid"], (None, None))
            if env is None:
                problems.append(f"{d.txid[:12]} cites an envelope that is not on chain")
                continue
            again = contract.evaluate(env, pub, reg_items.get(r.get("sender_reg_txid")),
                                      reg_items.get(r.get("recipient_reg_txid")), pol_items.get(r["policy_txid"], {}),
                                      r.get("checks", {}))
            same = (again["decision"] == r["decision"] and again["fields_delivered"] == r["fields_delivered"]
                    and again["fields_redacted"] == r["fields_redacted"])
            if not same:
                problems.append(f"{d.txid[:12]} replays to {again['decision']}, chain says {r['decision']}")
            rows.append({"audit_txid": d.txid[:16], "sender": r["sender_id"], "recipient": r["recipient_id"],
                         "decision": r["decision"], "redacted": ", ".join(r["fields_redacted"]),
                         "policy": r["policy_version"], "replay": "match" if same else "MISMATCH"})
        return {"decisions": rows, "problems": problems}
