"""Offline MultiChain simulator, used by the test suite and as a fallback when Docker isn't available.

It answers the same JSON-RPC calls the app makes (publishfrom, getstreamitem, grant, create
streamfilter, approvefrom, ...) with the same result shapes, enforces per-stream write
permissions and wallet ownership, and runs the real JavaScript stream filters through Node.js.
It is NOT a blockchain: there is no peer-to-peer network or consensus, and each publish is
"mined" into its own block straight away. Everything it shows is labelled SIMULATED.
"""
from __future__ import annotations

import fcntl
import base64
import hashlib
import hmac
import json
import secrets
import shutil
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from ..config import SIM_LEDGER
from .rpc import Ledger, Node, RPCError

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
RUNNER = Path(__file__).with_name("filter_runner.js")
NODE_BIN = shutil.which("node")


def _addr() -> str:
    return "1" + "".join(secrets.choice(_B58) for _ in range(33))


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


class SimStore:
    def __init__(self, path: Path = SIM_LEDGER):
        self.path = Path(path)

    @contextmanager
    def state(self, write: bool = False):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock = open(str(self.path) + ".lock", "w")
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            st = json.loads(self.path.read_text()) if self.path.exists() else None
            if st is None:
                st = self._genesis()
                write = True
            yield st
            if write:
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(st))
                tmp.replace(self.path)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            lock.close()

    @staticmethod
    def _genesis() -> dict:
        gov, hosp, aud = _addr(), _addr(), _addr()
        g = {"height": 0, "hash": _sha("genesis" + gov), "prev": "0" * 64, "time": int(time.time()), "txids": []}
        return {"chain": "medgov-sim",
                "nodes": {"gov": gov, "hospital": hosp, "auditor": aud},
                "perms": {gov: ["connect", "send", "receive", "create", "issue", "mine", "activate", "admin"],
                          hosp: ["connect", "send", "receive"], aud: ["connect"]},
                "streams": {}, "filters": {}, "blocks": [g], "items": []}


class SimRPC:
    def __init__(self, store: SimStore, node: str):
        self.store, self.node = store, node

    def call(self, method: str, *params):
        fn = getattr(self, "_" + method, None)
        if fn is None:
            raise RPCError(-32601, f"Method not found (simulator): {method}")
        return fn(*params)

    # ------------------------------------------------------------ helpers
    def _my(self, st) -> str:
        return st["nodes"][self.node]

    def _owns(self, st, addr) -> bool:
        return addr == st["nodes"][self.node] or addr in st.get("wallets", {}).get(self.node, [])

    def _has(self, st, addr, perm) -> bool:
        return perm in st["perms"].get(addr, [])

    def _mine(self, st, txid) -> dict:
        prev = st["blocks"][-1]
        b = {"height": prev["height"] + 1, "prev": prev["hash"], "time": int(time.time()), "txids": [txid]}
        b["hash"] = _sha(prev["hash"] + txid + str(b["time"]))
        st["blocks"].append(b)
        return b

    def _fmt(self, st, it, verbose=False) -> dict:
        tip = st["blocks"][-1]["height"]
        out = {"publishers": it["publishers"], "keys": it["keys"], "offchain": False, "available": True,
               "data": it["data"], "confirmations": tip - it["height"] + 1, "blocktime": it["time"],
               "txid": it["txid"]}
        if verbose:
            out.update({"blockhash": it["blockhash"], "blockheight": it["height"]})
        return out

    def _stream(self, st, name):
        if name not in st["streams"]:
            raise RPCError(-708, f"Stream with this name not found: {name}")
        return st["streams"][name]

    # ------------------------------------------------------------ RPC methods
    def _getinfo(self):
        with self.store.state() as st:
            return {"chainname": st["chain"], "description": "SIMULATED MultiChain (offline test mode)",
                    "version": "sim", "nodeaddress": f"{self.node}@simulator", "blocks": st["blocks"][-1]["height"]}

    def _getnewaddress(self, *a):
        with self.store.state(write=True) as st:
            addr = _addr()
            st.setdefault("wallets", {}).setdefault(self.node, []).append(addr)
            st.setdefault("signkeys", {})[addr] = secrets.token_hex(32)
            return addr

    # Simulator stand-in for ECDSA message signatures: an HMAC under a per-address secret that only the
    # owning node's wallet can use. Real MultiChain signs with the address's private key.
    def _signmessage(self, addr, message):
        with self.store.state(write=True) as st:
            if not self._owns(st, addr):
                raise RPCError(-4, "Private key not available for this address")
            key = st.setdefault("signkeys", {}).setdefault(addr, secrets.token_hex(32))
            return base64.b64encode(hmac.new(bytes.fromhex(key), message.encode(), hashlib.sha256).digest()).decode()

    def _verifymessage(self, addr, signature, message):
        with self.store.state() as st:
            key = st.get("signkeys", {}).get(addr)
            if not key:
                return False
            good = base64.b64encode(hmac.new(bytes.fromhex(key), message.encode(), hashlib.sha256).digest()).decode()
            return hmac.compare_digest(good, str(signature))

    def _getaddresses(self, verbose=False):
        with self.store.state() as st:
            return [self._my(st)]

    def _getlastblockinfo(self, skip=0):
        with self.store.state() as st:
            b = st["blocks"][-1 - int(skip)]
            return {"height": b["height"], "hash": b["hash"], "time": b["time"], "txcount": len(b["txids"])}

    def _listpermissions(self, perms="*", addresses="*", verbose=False):
        with self.store.state() as st:
            out = []
            for addr, ps in st["perms"].items():
                if addresses not in ("*", None) and addr not in str(addresses).split(","):
                    continue
                for p in ps:
                    entity, _, typ = p.rpartition(".")
                    out.append({"address": addr, "for": {"type": "stream", "name": entity} if entity else None,
                                "type": typ})
            return out

    def _grant(self, addresses, perms, *rest):
        with self.store.state(write=True) as st:
            return self._grant_impl(st, self._my(st), addresses, perms, revoke=False)

    def _grantfrom(self, from_addr, addresses, perms, *rest):
        with self.store.state(write=True) as st:
            if from_addr != self._my(st):
                raise RPCError(-11, "Private key for from-address is not found in this wallet")
            return self._grant_impl(st, from_addr, addresses, perms, revoke=False)

    def _revoke(self, addresses, perms, *rest):
        with self.store.state(write=True) as st:
            return self._grant_impl(st, self._my(st), addresses, perms, revoke=True)

    def _grant_impl(self, st, caller, addresses, perms, revoke):
        entity = perms.split(".")[0] if "." in perms else None
        plist = perms.split(".", 1)[1].split(",") if entity else perms.split(",")
        allowed = self._has(st, caller, "admin") or (entity and self._has(st, caller, f"{entity}.admin"))
        if not allowed:
            raise RPCError(-704, "No permission to grant or revoke: admin permission required")
        for addr in str(addresses).split(","):
            cur = st["perms"].setdefault(addr, [])
            for p in plist:
                full = f"{entity}.{p}" if entity else p
                if revoke and full in cur:
                    cur.remove(full)
                elif not revoke and full not in cur:
                    cur.append(full)
        txid = _sha(f"grant{addresses}{perms}{time.time()}{secrets.token_hex(4)}")
        self._mine(st, txid)
        return txid

    def _create(self, kind, name, opts=None, code=None):
        with self.store.state(write=True) as st:
            me = self._my(st)
            if not self._has(st, me, "create"):
                raise RPCError(-704, "Sender doesn't have create permission")
            txid = _sha(f"create{kind}{name}{time.time()}")
            if kind == "stream":
                if name in st["streams"]:
                    raise RPCError(-705, f"Stream or asset with this name already exists: {name}")
                restrict = opts.get("restrict", "") if isinstance(opts, dict) else ("" if opts else "write")
                st["streams"][name] = {"creator": me, "restrict_write": "write" in restrict,
                                       "filters": [], "createtxid": txid}
                st["perms"].setdefault(me, []).extend([f"{name}.admin", f"{name}.activate", f"{name}.write"])
            elif kind == "streamfilter":
                if name in st["filters"]:
                    raise RPCError(-705, f"Filter with this name already exists: {name}")
                st["filters"][name] = {"code": code, "createtxid": txid}
            else:
                raise RPCError(-8, f"simulator only creates streams and stream filters, not {kind}")
            self._mine(st, txid)
            return txid

    def _approvefrom(self, from_addr, filtername, opts):
        with self.store.state(write=True) as st:
            if from_addr != self._my(st):
                raise RPCError(-11, "Private key for from-address is not found in this wallet")
            stream = opts["for"]
            s = self._stream(st, stream)
            if not (self._has(st, from_addr, f"{stream}.admin") or self._has(st, from_addr, "admin")):
                raise RPCError(-704, "Approving address needs admin permission for this stream")
            if filtername not in st["filters"]:
                raise RPCError(-708, f"Filter not found: {filtername}")
            if opts.get("approve", True) and filtername not in s["filters"]:
                s["filters"].append(filtername)
            elif not opts.get("approve", True) and filtername in s["filters"]:
                s["filters"].remove(filtername)
            txid = _sha(f"approve{filtername}{stream}{time.time()}")
            self._mine(st, txid)
            return txid

    def _liststreams(self, names="*", verbose=False):
        with self.store.state() as st:
            out = []
            for n, s in st["streams"].items():
                if names not in ("*", None) and n != names:
                    continue
                out.append({"name": n, "createtxid": s["createtxid"], "restrict": {"write": s["restrict_write"]},
                            "filters": [{"name": f} for f in s["filters"]],
                            "items": sum(1 for i in st["items"] if i["stream"] == n), "subscribed": True})
            return out

    def _liststreamfilters(self, *a):
        with self.store.state() as st:
            return [{"name": n, "createtxid": f["createtxid"]} for n, f in st["filters"].items()]

    def _subscribe(self, streams, rescan=True, *a):
        return None

    def _publishfrom(self, from_addr, stream, keys, data, *a):
        keys = [keys] if isinstance(keys, str) else list(keys)
        with self.store.state(write=True) as st:
            if not self._owns(st, from_addr):
                raise RPCError(-11, "Private key for from-address is not found in this wallet")
            s = self._stream(st, stream)
            if not self._has(st, from_addr, "send"):
                raise RPCError(-704, "from-address doesn't have send permission")
            if s["restrict_write"] and not self._has(st, from_addr, f"{stream}.write"):
                raise RPCError(-704, f"Publishing in this stream is not allowed from this address: {stream}")
            if not isinstance(data, dict) or "json" not in data:
                raise RPCError(-8, "simulator only accepts {\"json\": ...} data")
            txid = _sha(json.dumps([from_addr, stream, keys, data], sort_keys=True) + secrets.token_hex(8))
            item = {"txid": txid, "stream": stream, "keys": keys, "publishers": [from_addr], "data": data}
            for fname in s["filters"]:
                reject = run_filter(st["filters"][fname]["code"], item, txid, st["perms"])
                if reject:
                    raise RPCError(-26, f"Stream item rejected by filter {fname}: {reject}")
            b = self._mine(st, txid)
            item.update({"height": b["height"], "time": b["time"], "blockhash": b["hash"]})
            st["items"].append(item)
            return txid

    def _liststreamitems(self, stream, verbose=False, count=10, start=None, *a):
        with self.store.state() as st:
            self._stream(st, stream)
            its = [i for i in st["items"] if i["stream"] == stream]
            return [self._fmt(st, i, verbose) for i in its[-int(count):]]

    def _liststreamkeyitems(self, stream, key, verbose=False, count=10, start=None, *a):
        with self.store.state() as st:
            self._stream(st, stream)
            its = [i for i in st["items"] if i["stream"] == stream and key in i["keys"]]
            return [self._fmt(st, i, verbose) for i in its[-int(count):]]

    def _getstreamitem(self, stream, txid, verbose=False):
        with self.store.state() as st:
            self._stream(st, stream)
            for i in st["items"]:
                if i["txid"] == txid and i["stream"] == stream:
                    return self._fmt(st, i, verbose)
            raise RPCError(-713, "Item with this txid not found in this stream")


def run_filter(code: str, item: dict, txid: str, perms: dict) -> str | None:
    """Run a stream filter with Node.js. Returns the rejection message, or None if accepted."""
    if not NODE_BIN:
        return None          # documented: without Node.js the simulator can't run JS filters
    payload = json.dumps({"code": code, "item": item, "txid": txid, "perms": perms})
    p = subprocess.run([NODE_BIN, str(RUNNER)], input=payload, capture_output=True, text=True, timeout=10)
    if p.returncode != 0:
        return f"filter runner failed: {p.stderr.strip()[:200]}"
    return json.loads(p.stdout)["reject"]


def sim_ledger(path: Path = SIM_LEDGER) -> Ledger:
    store = SimStore(path)
    with store.state() as st:
        names = st["nodes"]
    nodes = {n: Node(n, SimRPC(store, n), addr) for n, addr in names.items()}
    return Ledger(nodes, "sim", "medgov-sim")
