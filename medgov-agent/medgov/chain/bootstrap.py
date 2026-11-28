"""Create the governance streams, permissions and stream filters, then publish contract + policy v1.

Who may write where (enforced by MultiChain, not by this app):

  stream          gov node   hospital node (AI agent)   auditor node
  policy          write      read                       read
  consent         write      read                       read
  gov_requests    read       write                      read
  gov_decisions   write      read                       read
  audit_log       read       write                      read
"""
from __future__ import annotations

import hashlib
import json
import time

from ..config import CONTRACT_FILE, FILTER_DIR, POLICY_V1
from .rpc import Ledger, RPCError

STREAM_WRITERS = {"policy": "gov", "consent": "gov", "gov_requests": "hospital",
                  "gov_decisions": "gov", "audit_log": "hospital"}
FILTERS = {"policy": "policy_filter", "consent": "consent_filter", "gov_requests": "requests_filter",
           "gov_decisions": "decisions_filter", "audit_log": "audit_filter"}


def contract_sha256() -> str:
    return hashlib.sha256(CONTRACT_FILE.read_bytes()).hexdigest()


def _ok(fn, *a, exists_ok=("already exists",)):
    try:
        return fn(*a)
    except RPCError as e:
        if any(s in e.message.lower() for s in exists_ok):
            return None
        raise


def _subscribe_when_visible(ledger: Ledger, node: str, stream: str, wait: float = 90.0) -> None:
    """A stream created on the gov node reaches the other nodes a few seconds later (next block or
    mempool relay), so retry "Entity with this name not found" (-708) until it arrives."""
    deadline = time.time() + wait
    while True:
        try:
            ledger.call(node, "subscribe", stream, True)
            return
        except RPCError as e:
            if e.code != -708 or time.time() >= deadline:
                raise
            time.sleep(2)


def bootstrap(ledger: Ledger, log=print) -> dict:
    gov = ledger.node("gov")
    for stream, writer in STREAM_WRITERS.items():
        _ok(gov.rpc.call, "create", "stream", stream, {"restrict": "write"})
        log(f"stream {stream:14} created (write restricted)")
        if writer != "gov":
            gov.rpc.call("grant", ledger.address(writer), f"{stream}.write")
            log(f"  grant {writer} ({ledger.address(writer)[:10]}...) {stream}.write")

    for stream, fname in FILTERS.items():
        code = (FILTER_DIR / f"{fname}.js").read_text()
        _ok(gov.rpc.call, "create", "streamfilter", fname, {}, code)
        _ok(gov.rpc.call, "approvefrom", gov.address, fname, {"for": stream, "approve": True},
            exists_ok=("already",))
        log(f"filter {fname:17} approved for {stream}")

    for name in ledger.nodes:
        for stream in STREAM_WRITERS:
            _subscribe_when_visible(ledger, name, stream)
    log("all nodes subscribed to all streams")

    existing = [i for i in ledger.items("gov", "policy") if i.valid]
    out = {}
    if not any(i.data.get("type") == "contract" for i in existing):
        rec = {"type": "contract", "name": "medgov-governance", "version": "1.0",
               "file": "medgov/governance/contract.py", "sha256": contract_sha256()}
        out["contract_txid"] = ledger.publish("gov", "policy", "contract", rec)
        log(f"contract hash {rec['sha256'][:16]}... published, txid {out['contract_txid'][:16]}...")
    if not any(i.data.get("type") == "policy" for i in existing):
        policy = json.loads(POLICY_V1.read_text())
        out["policy_txid"] = ledger.publish("gov", "policy", f"v{policy['version']}", policy)
        log(f"policy v{policy['version']} published, txid {out['policy_txid'][:16]}...")
    return out
