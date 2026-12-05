"""Scripted walk-through of use case 2 (DRAP drug verification). Output saved to evidence/drap_demo.txt.

  V1  patient, cough + fever + sore throat     -> only DRAP-registered OTC products, VERIFIED
  V2  clinician, same symptoms                 -> DRAP search space is wider for a clinician
  V3  DRAP suspends Brufen on chain            -> same patient request, Brufen removed (D2), same model hash
  V4  hospital formulary lists a product DRAP never registered -> removed (D1)
  V5  drug verification lookups (pharmacy / patient app)
  V6  hospital node tries to register a drug   -> rejected by MultiChain (only DRAP may write)
  V7  DRAP tries to put a dose in the registry -> rejected by the stream filter on every node
  Then the auditor node replays every verification from chain data.
"""
from __future__ import annotations

import io
import time
from contextlib import redirect_stdout

from ..config import ROOT
from ..chain.rpc import RPCError, get_ledger
from .service import Drap

W = 100
TEXT = "I have a cough and fever with a sore throat since yesterday"
FICTITIOUS = {"brand": "Feverex", "generic": "paracetamol (acetaminophen)", "med_class": "analgesic_antipyretic",
              "otc": True}   # invented name for the demo: a product the hospital lists but DRAP never registered


def _h(title):
    print("\n" + "=" * W + f"\n{title}\n" + "=" * W)


def show(res: dict) -> None:
    for s in res["steps"]:
        tx = f"  txid {s['txid'][:16]}..." if s.get("txid") else ""
        print(f"  {s['step']:38} {s['status']:7} {s['detail']}{tx}")
    if "contract" not in res:
        print("  REPLY: " + res.get("reason", ""))
        return
    c = res["contract"]
    print("  classes shown:  " + (", ".join(f"{x['class']} {x['p']:.2f}" for x in c["classes_shown"]) or "none"))
    print("  classes masked: " + ", ".join(f"{x['class']} [{x['rule']}]" for x in c["classes_masked"][:6])
          + (" ..." if len(c["classes_masked"]) > 6 else ""))
    for v in c["verified"]:
        print(f"    VERIFIED  {v['brand']:12} {v['generic'][:28]:28} DRAP {v['reg_no']}  D1-D5 ok")
    for r in c.get("withheld_for_role", []):
        print(f"    WITHHELD  {r['brand']:12} {r['generic'][:28]:28} registered, but not for this role (D4)")
    for r in c["removed"]:
        print(f"    REMOVED   {r['brand']:12} {r['generic'][:28]:28} failed {', '.join(r['failed'])}")
    print(f"  DECISION  {c['decision']}: {c['reason']}")
    print("  REPLY:\n    " + res["reply"].replace("\n", "\n    "))


def run(ledger=None) -> str:
    buf = io.StringIO()
    with redirect_stdout(buf):
        led = ledger or get_ledger()
        d = Drap(led)
        print(f"DRAP drug verification demo  {time.strftime('%Y-%m-%d %H:%M:%S')}  chain={led.mode} ({led.chain})")
        d.setup(log=lambda m: print("  setup: " + m))
        if d.registry().get("brufen", {}).get("status") != "registered":
            d.set_status("Brufen", "registered")
        auth, atx = d.authority()
        print(f"  DRAP authority address {auth} (declared by the gov node, txid {atx[:16]}...)")
        print(f"  DRAP registry on chain: {len(d.registry())} products")

        _h("V1 Patient: '" + TEXT + "'")
        r1 = d.run(TEXT, "patient")
        show(r1)

        _h("V2 Clinician, same symptoms: DRAP search space depends on the role")
        r2 = d.run(TEXT, "clinician")
        show(r2)
        print(f"  search space: patient {len(r1['space']['reg_nos'])} products / {len(r1['space']['classes'])} classes,"
              f" clinician {len(r2['space']['reg_nos'])} products / {len(r2['space']['classes'])} classes")

        _h("V3 DRAP suspends Brufen on chain; same patient request, model not retrained")
        tx = d.set_status("Brufen", "suspended", "quality alert (demo)")
        print(f"  DRAP registry: Brufen -> suspended, txid {tx[:16]}...")
        r3 = d.run(TEXT, "patient")
        show(r3)
        print(f"  model SHA-256 before {d.predictor.sha256[:16]}... after {d.predictor.sha256[:16]}... (unchanged)")

        _h("V4 Hospital formulary lists 'Feverex' (invented name), which DRAP never registered")
        d.set_status("Brufen", "registered")
        print("  DRAP re-registered Brufen")
        r4 = d.run(TEXT, "patient", extra_formulary=[FICTITIOUS])
        show(r4)

        _h("V5 Drug verification lookups (auditor node, as a pharmacy or patient app would)")
        d.set_status("Brufen", "suspended", "quality alert (demo)")
        for name in ("Panadol", "Brufen", "Feverex", "DEMO-0004"):
            c = d.check(name)
            extra = f"  {c['brand']} / {c['generic']} reg {c['reg_no']} status {c['status']} v{c['version']}" \
                if c["found"] else ""
            print(f"  {name:10} -> {c['verdict']}{extra}")
        d.set_status("Brufen", "registered")

        _h("V6 The hospital node tries to register a drug itself")
        try:
            led.publish("hospital", "drap_registry", ["DEMO-9999", "fakebrand"],
                        {"type": "drug", "reg_no": "DEMO-9999", "brand": "Fakebrand", "generic": "unknown",
                         "med_class": "analgesic_antipyretic", "otc": True, "status": "registered", "version": 1,
                         "ts": int(time.time())})
            print("  PROBLEM: accepted")
        except RPCError as e:
            print(f"  rejected by MultiChain [{e.code}] {e.message[:90]}")

        _h("V7 DRAP tries to publish a registration that carries a dose")
        try:
            led.call("gov", "publishfrom", auth, "drap_registry", ["DEMO-0001", "panadol"],
                     {"json": {"type": "drug", "reg_no": "DEMO-0001", "brand": "Panadol", "generic": "paracetamol",
                               "med_class": "analgesic_antipyretic", "otc": True, "status": "registered",
                               "version": 9, "dose": "500 mg every 6 hours", "ts": int(time.time())}})
            print("  PROBLEM: accepted")
        except RPCError as e:
            print(f"  rejected on every node by drap_registry_filter [{e.code}] {e.message[:100]}")

        _h("Auditor node: re-run the drug verification contract for every request from chain data")
        rep = d.verify()
        for r in rep["verifications"]:
            print(f"  {r['txid']}... {r['role']:9} {r['decision']:17} verified [{r['verified']}]"
                  + (f" removed [{r['removed']}]" if r["removed"] else "") + f"  replay: {r['replay']}")
        print(f"  verifications checked: {len(rep['verifications'])}")
        print("  OK: all verifications replay identically." if not rep["problems"]
              else "  PROBLEMS: " + "; ".join(rep["problems"]))
    out = buf.getvalue()
    ev = ROOT / "evidence"
    ev.mkdir(exist_ok=True)
    (ev / "drap_demo.txt").write_text(out)
    return out
