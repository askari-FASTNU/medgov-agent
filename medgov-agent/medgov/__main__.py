"""Command line: python -m medgov <command>

  data download | verify | show --stay ID     MIMIC-IV-ED Demo from PhysioNet
  train [--ner biobert-hf|biobert-spacy|lexicon] [--quick]
  status                                      model, NER backends, chain, Ollama
  chain bootstrap                             streams, permissions, filters, contract hash, policy v1
  chain show [stream]                         list items on chain
  chain verify                                auditor node re-runs every decision
  chain attacks                               security demo: forged decision, raw PHI, replay, ...
  policy show | policy set KEY VALUE          new policy version, written by the gov node
  consent grant|revoke --stay ID [--purpose P]
  governor [--watch]                          run the governance node's decision loop separately
  ask "message" --role R [--purpose P] [--no-llm]
  chat --role R [--no-llm]
  demo                                        scripted run of every scenario, saved to evidence/
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time

from .config import CHAIN_MODE, ROOT


def _ledger():
    from .chain.rpc import get_ledger
    led = get_ledger()
    if led.mode == "sim":
        print("!! SIMULATED chain (MEDGOV_CHAIN=sim). This is not MultiChain; use it for tests only.\n")
    return led


def cmd_data(a):
    from . import data
    if a.action == "download":
        data.download()
    elif a.action == "verify":
        for k, v in data.verify().items():
            print(f"  {v:10} {k}")
    elif a.action == "show":
        print(json.dumps(data.stay_record(a.stay), indent=2, default=str))


def cmd_train(a):
    from .ml.model import train
    rep = train(backend=a.ner, evaluate=not a.no_eval, n_repeats=1 if a.quick else 3, use_vitals=a.with_vitals)
    print((ROOT / "reports" / "metrics.md").read_text() if not a.no_eval else "")
    print(f"model saved: models/ensemble.joblib  sha256 {rep['model_sha256']}  ({rep['train_seconds']} s)")


def cmd_status(a):
    from .agent.agent import ollama_available
    from .ml.model import MedicinePredictor
    from .nlp.ner import available_backends
    print("NER backends:", json.dumps(available_backends()))
    try:
        p = MedicinePredictor()
        print(f"model: {p.path.name} sha256 {p.sha256[:16]}... trained with NER={p.ner_backend}, "
              f"classes={len(p.classes)}")
    except FileNotFoundError as e:
        print("model:", e)
    print("ollama:", ollama_available())
    try:
        led = _ledger()
        for n in led.nodes:
            info = led.info(n)
            print(f"chain node {n:9} {info.get('nodeaddress', '')}  blocks={info.get('blocks')}  "
                  f"wallet {led.address(n)}")
        from .governance.service import Governance
        pol, txid = Governance(led).policy()
        print(f"policy v{pol['version']} (txid {txid[:16]}...) min_confidence={pol['min_confidence']}")
    except Exception as e:
        print("chain:", e)


def cmd_chain(a):
    led = _ledger()
    from .governance.service import Governance
    if a.action == "bootstrap":
        from .chain.bootstrap import bootstrap
        bootstrap(led)
    elif a.action == "show":
        streams = [a.stream] if a.stream else led.STREAMS
        for s in streams:
            items = led.items("auditor", s)
            print(f"== {s} ({len(items)} items)")
            for it in items[-a.last:]:
                d = it.data or {}
                summary = {k: d[k] for k in ("type", "version", "decision", "reason", "role", "purpose",
                                             "outcome", "classes", "granted", "flags", "sha256") if k in d}
                print(f"  {it.txid[:16]}... conf={it.confirmations:<3} keys={[k[:12] for k in it.keys]} "
                      f"{json.dumps(summary)[:220]}")
    elif a.action == "verify":
        rep = Governance(led).verify()
        print(f"contract.py sha256 local {rep['contract_sha256_local'][:16]}... "
              f"on chain {str(rep['contract_sha256_chain'])[:16]}...")
        print(f"{'decision txid':18} {'decision':9} {'role':11} {'policy':6} {'audits':6} replay")
        for r in rep["decisions"]:
            print(f"{r['decision_txid'][:16]}... {r['decision']:9} {str(r['role']):11} v{r['policy_version']:<5} "
                  f"{r['audits']:<6} {r['replay']}")
        print(f"audit records: {rep['audit_records']}")
        print("PROBLEMS:\n  " + "\n  ".join(rep["problems"]) if rep["problems"] else "OK: every decision replays "
              "to the same result and every prediction has exactly one approved decision.")
        sys.exit(1 if rep["problems"] else 0)
    elif a.action == "attacks":
        from .demo import attacks
        attacks(led)


def cmd_policy(a):
    from .governance.service import Governance
    g = Governance(_ledger())
    if a.action == "show":
        pol, txid = g.policy()
        print(f"policy v{pol['version']}  txid {txid}")
        print(json.dumps(pol, indent=2))
    else:
        try:
            value = json.loads(a.value)
        except json.JSONDecodeError:
            value = a.value
        pol, txid = g.publish_policy({a.key: value})
        print(f"published policy v{pol['version']} with {a.key}={json.dumps(value)}  txid {txid}")


def cmd_consent(a):
    from . import data
    from .governance.service import Governance
    rec = data.stay_record(a.stay)
    if not rec:
        sys.exit(f"stay {a.stay} not found")
    txid = Governance(_ledger()).set_consent(rec["subject_id"], a.purpose, a.action == "grant")
    print(f"consent {a.action} for the patient of stay {a.stay}, purpose {a.purpose}: txid {txid}")


def cmd_governor(a):
    from .governance.service import Governance
    g = Governance(_ledger())
    print("governance node running contract.py; Ctrl+C to stop")
    while True:
        for it in g.pending_requests():
            txid, d = g.decide(it.txid)
            print(f"{time.strftime('%H:%M:%S')} request {it.data['request_id'][:8]} ({it.data['role']}) -> "
                  f"{d['decision']}: {d['reason']}  decision txid {txid[:16]}...")
        if not a.watch:
            break
        time.sleep(1)


def _print_trail(session):
    for i, e in enumerate(session.trail, 1):
        tx = f"  [txid {e.txid[:16]}...]" if e.txid else ""
        print(f"  {i:>2}. {e.step:32} {e.status.upper():8} {e.detail}{tx}")


def _session(a):
    from .agent.tools import Session
    return Session(role=a.role, purpose=a.purpose, ledger=_ledger(),
                   governor="external" if a.external_governor else "inline")


def cmd_ask(a):
    from .agent.agent import answer
    s = _session(a)
    reply, mode = answer(s, a.message, use_llm=not a.no_llm)
    print(f"[{s.role} / {s.purpose} / {mode}]\nTrail:")
    _print_trail(s)
    print(f"\nMedGov: {reply}")


def cmd_chat(a):
    from .agent.agent import answer
    s = _session(a)
    print(f"MedGov agent. role={s.role} purpose={s.purpose}. Type 'exit' to quit, 'trail' to show the last trail.")
    while True:
        try:
            q = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if q.lower() in ("exit", "quit"):
            break
        if q.lower() == "trail":
            _print_trail(s)
            continue
        reply, mode = answer(s, q, use_llm=not a.no_llm)
        print(f"MedGov ({mode}): {reply}")


def cmd_demo(a):
    from .demo import run_demo
    run_demo(use_llm=not a.no_llm)


def cmd_referral(a):
    from .referral.gateway import Referral
    led = _ledger()
    ref = Referral(led)
    if a.action == "demo":
        from .referral import demo
        print(demo.run(led))
        print("saved to evidence/referral_demo.txt")
        return
    ref.setup(log=lambda m: print("setup:", m))
    if a.action == "registry":
        for k, e in ref.registry().items():
            print(f"{k:17} role={e['role']:10} status={e['status']:7} v{e['version']}  {e['address']}  {e['provider']}")
        pol, tx = ref.policy()
        print(f"access policy v{pol['version']} ({tx[:16]}...): on_violation={pol['on_violation']}")
        for role, tasks in pol["fields"].items():
            for task, fields in tasks.items():
                print(f"  {role} may receive for {task}: {', '.join(fields)}")
    elif a.action in ("revoke", "reinstate"):
        tx = ref.set_status(a.agent, "revoked" if a.action == "revoke" else "active")
        print(f"{a.agent} -> {'revoked' if a.action == 'revoke' else 'active'}, registry txid {tx}")
    elif a.action == "verify":
        rep = ref.verify()
        for r in rep["decisions"]:
            print(r)
        print("OK: all decisions replay identically." if not rep["problems"] else rep["problems"])
    elif a.action == "history":
        print(json.dumps(ref.history(a.agent), indent=2))


def cmd_icd(a):
    from .ml import icd
    rep = icd.run(n_repeats=a.repeats)
    print(icd.summary(rep))
    print("saved reports/icd_metrics.json and reports/icd_chapter_to_medclass.csv")


def cmd_drap(a):
    from .drap.service import Drap
    led = _ledger()
    d = Drap(led)
    if a.action == "demo":
        from .drap import demo
        print(demo.run(led))
        print("saved to evidence/drap_demo.txt")
        return
    d.setup(log=lambda m: print("setup:", m))
    if a.action == "run":
        from .drap.demo import show
        res = d.run(a.text or "I have a cough and fever with a sore throat", a.role)
        show(res)
    elif a.action == "check":
        print(json.dumps(d.check(a.name or "Panadol"), indent=2))
    elif a.action in ("suspend", "recall", "reinstate"):
        st = {"suspend": "suspended", "recall": "recalled", "reinstate": "registered"}[a.action]
        print(f"{a.name} -> {st}, txid {d.set_status(a.name, st, a.reason or '')}")
    elif a.action == "registry":
        auth, _ = d.authority()
        for e in sorted(d.registry().values(), key=lambda e: e["reg_no"]):
            print(f"{e['reg_no']}  {e['brand']:22} {e['generic'][:30]:30} {e['med_class']:22} "
                  f"otc={'Y' if e['otc'] else 'N'} {e['status']:10} v{e['version']} "
                  f"{'DRAP' if e['publisher'] == auth else 'NOT DRAP'}")
    elif a.action == "space":
        pol, _ = d.gov.policy()
        sp = d.search_space(a.role, pol)
        print(f"role {a.role} ({sp['brand_scope']}): classes {sp['classes']}\nreg_nos {sp['reg_nos']}")
    elif a.action == "verify":
        rep = d.verify()
        for r in rep["verifications"]:
            print(r)
        print("OK: all verifications replay identically." if not rep["problems"] else rep["problems"])


def main(argv=None):
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="python -m medgov", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("data")
    d.add_argument("action", choices=["download", "verify", "show"])
    d.add_argument("--stay", type=int)
    d.set_defaults(fn=cmd_data)

    t = sub.add_parser("train")
    t.add_argument("--ner", choices=["auto", "biobert-hf", "biobert-spacy", "lexicon"], default=None)
    t.add_argument("--quick", action="store_true", help="one cross-validation repeat instead of three")
    t.add_argument("--no-eval", action="store_true", help="skip cross-validation, just fit and save")
    t.add_argument("--with-vitals", action="store_true", help="add the 8 triage vitals to the symptom features")
    t.set_defaults(fn=cmd_train)

    sub.add_parser("status").set_defaults(fn=cmd_status)

    c = sub.add_parser("chain")
    c.add_argument("action", choices=["bootstrap", "show", "verify", "attacks"])
    c.add_argument("stream", nargs="?")
    c.add_argument("--last", type=int, default=10)
    c.set_defaults(fn=cmd_chain)

    po = sub.add_parser("policy")
    po.add_argument("action", choices=["show", "set"])
    po.add_argument("key", nargs="?")
    po.add_argument("value", nargs="?")
    po.set_defaults(fn=cmd_policy)

    co = sub.add_parser("consent")
    co.add_argument("action", choices=["grant", "revoke"])
    co.add_argument("--stay", type=int, required=True)
    co.add_argument("--purpose", default="treatment_support")
    co.set_defaults(fn=cmd_consent)

    g = sub.add_parser("governor")
    g.add_argument("--watch", action="store_true")
    g.set_defaults(fn=cmd_governor)

    for name, fn in (("ask", cmd_ask), ("chat", cmd_chat)):
        x = sub.add_parser(name)
        if name == "ask":
            x.add_argument("message")
        x.add_argument("--role", default="patient", choices=["clinician", "nurse", "patient", "researcher"])
        x.add_argument("--purpose", default=None)
        x.add_argument("--no-llm", action="store_true", help="fixed pipeline instead of the Ollama agent")
        x.add_argument("--external-governor", action="store_true",
                       help="wait for `python -m medgov governor --watch` instead of asking the gov node inline")
        x.set_defaults(fn=fn)

    dm = sub.add_parser("demo")
    dm.add_argument("--no-llm", action="store_true")
    dm.set_defaults(fn=cmd_demo)

    rf = sub.add_parser("referral", help="exam use case: governed Triage -> Specialist -> Scheduling messages")
    rf.add_argument("action", choices=["setup", "demo", "registry", "revoke", "reinstate", "verify", "history"])
    rf.add_argument("agent", nargs="?", default="scheduling_agent")
    rf.set_defaults(fn=cmd_referral)

    ic = sub.add_parser("icd", help="ICD-coded labels: diagnosis chapters as the target, same features and CV")
    ic.add_argument("--repeats", type=int, default=3)
    ic.set_defaults(fn=cmd_icd)

    dr = sub.add_parser("drap", help="use case 2: DRAP drug verification on chain, no retraining")
    dr.add_argument("action", choices=["setup", "demo", "run", "check", "suspend", "recall", "reinstate",
                                       "registry", "space", "verify"])
    dr.add_argument("name", nargs="?", default=None, help="brand or DEMO reg number (check/suspend/...)")
    dr.add_argument("--text", default=None, help="symptoms for 'run'")
    dr.add_argument("--role", default="patient", choices=["patient", "nurse", "clinician", "researcher"])
    dr.add_argument("--reason", default="", help="reason for a status change")
    dr.set_defaults(fn=cmd_drap)

    a = p.parse_args(argv)
    if a.cmd == "policy" and a.action == "set" and (a.key is None or a.value is None):
        p.error("policy set needs KEY VALUE, e.g. policy set min_confidence 0.3")
    a.fn(a)


if __name__ == "__main__":
    main()
