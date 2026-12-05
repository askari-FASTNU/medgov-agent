"""MultiChain JSON-RPC client and a small ledger facade used by the rest of the app.

Each node (gov, hospital, auditor) is a separate MultiChain node with its own wallet address.
All writes go through publishfrom with the node's own address, so the chain's per-stream write
permissions decide who may write what.
"""
from __future__ import annotations

import itertools
import json
import time
from dataclasses import dataclass
from typing import Any

import requests

from ..config import CHAIN_CONFIG, CHAIN_MODE, load_json


class RPCError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message


class MultiChainRPC:
    def __init__(self, url: str, user: str, password: str, chain: str, timeout: float = 30):
        self.url, self.chain, self.timeout = url, chain, timeout
        self.session = requests.Session()
        self.session.auth = (user, password)
        self.session.trust_env = False          # never send local RPC through an HTTP proxy
        self._ids = itertools.count(1)

    def call(self, method: str, *params: Any) -> Any:
        payload = {"method": method, "params": list(params), "id": next(self._ids), "chain_name": self.chain}
        try:
            r = self.session.post(self.url, data=json.dumps(payload), timeout=self.timeout)
        except requests.RequestException as e:
            raise RPCError(-1, f"cannot reach MultiChain node at {self.url}: {e}") from e
        try:
            body = r.json()
        except ValueError:
            raise RPCError(r.status_code, f"HTTP {r.status_code}: {r.text[:200]}")
        if body.get("error"):
            err = body["error"]
            raise RPCError(err.get("code", -1), err.get("message", str(err)))
        return body.get("result")


@dataclass
class Item:
    txid: str
    keys: list[str]
    publishers: list[str]
    data: dict | None
    confirmations: int
    blocktime: int | None
    valid: bool
    error: str | None = None

    @classmethod
    def from_rpc(cls, it: dict) -> "Item":
        raw = it.get("data")
        data = raw.get("json") if isinstance(raw, dict) and "json" in raw else None
        err = it.get("error")
        valid = bool(it.get("available", True)) and not err and it.get("valid", True) is not False
        return cls(txid=it.get("txid", ""), keys=list(it.get("keys") or []),
                   publishers=list(it.get("publishers") or []), data=data,
                   confirmations=int(it.get("confirmations") or 0), blocktime=it.get("blocktime"),
                   valid=valid and data is not None, error=str(err) if err else None)


@dataclass
class Node:
    name: str
    rpc: Any            # MultiChainRPC or SimRPC
    address: str


class Ledger:
    """What the app needs from the chain, independent of real MultiChain vs the test simulator."""

    STREAMS = ["policy", "consent", "gov_requests", "gov_decisions", "audit_log",
               "agent_registry", "access_policy", "agent_messages", "access_decisions",
               "drap_registry", "drug_verifications"]

    def __init__(self, nodes: dict[str, Node], mode: str, chain: str):
        self.nodes, self.mode, self.chain = nodes, mode, chain

    def node(self, name: str) -> Node:
        return self.nodes[name]

    def address(self, name: str) -> str:
        return self.nodes[name].address

    def call(self, node: str, method: str, *params):
        return self.nodes[node].rpc.call(method, *params)

    def publish(self, node: str, stream: str, keys: list[str] | str, payload: dict) -> str:
        n = self.nodes[node]
        return n.rpc.call("publishfrom", n.address, stream, keys, {"json": payload})

    def get(self, node: str, stream: str, txid: str, wait: float = 10.0) -> Item | None:
        """getstreamitem, retrying briefly because a fresh transaction may still be propagating."""
        deadline = time.time() + wait
        while True:
            try:
                return Item.from_rpc(self.nodes[node].rpc.call("getstreamitem", stream, txid))
            except RPCError as e:
                if time.time() >= deadline:
                    if "not found" in e.message.lower() or e.code in (-713, -708, -5):
                        return None
                    raise
                time.sleep(0.5)

    def items(self, node: str, stream: str, key: str | None = None, count: int = 5000) -> list[Item]:
        rpc = self.nodes[node].rpc
        raw = (rpc.call("liststreamkeyitems", stream, key, False, count) if key is not None
               else rpc.call("liststreamitems", stream, False, count))
        return [Item.from_rpc(it) for it in raw]

    def wait_for_key(self, node: str, stream: str, key: str, timeout: float = 20.0) -> list[Item]:
        deadline = time.time() + timeout
        while True:
            found = [i for i in self.items(node, stream, key) if i.valid]
            if found or time.time() >= deadline:
                return found
            time.sleep(0.5)

    def info(self, node: str = "gov") -> dict:
        return self.nodes[node].rpc.call("getinfo")


def get_ledger(mode: str | None = None) -> Ledger:
    mode = mode or CHAIN_MODE
    if mode == "sim":
        from .sim import sim_ledger
        led = sim_ledger()
        names = {s["name"] for s in led.call("gov", "liststreams")}
        if "policy" not in names:                # fresh simulator: same bootstrap chain.sh runs
            from .bootstrap import bootstrap
            bootstrap(led, log=lambda *a: None)
        return led
    cfg = load_json(CHAIN_CONFIG)
    if not cfg:
        raise RuntimeError("config/chain.json not found. Start the chain with ./chain/chain.sh up "
                           "(it runs the bootstrap), or use MEDGOV_CHAIN=sim for the offline simulator.")
    nodes, changed = {}, False
    for name, n in cfg["nodes"].items():
        rpc = MultiChainRPC(n["rpc_url"], cfg["rpc_user"], cfg["rpc_password"], cfg["chain"])
        if not n.get("address"):                 # first run after chain.sh up: ask each node for its wallet
            n["address"] = rpc.call("getaddresses")[0]
            changed = True
        nodes[name] = Node(name, rpc, n["address"])
    if changed:
        CHAIN_CONFIG.write_text(json.dumps(cfg, indent=2))
    return Ledger(nodes, "multichain", cfg["chain"])
