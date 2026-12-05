"""Scripted walk-through of the exam use case on the chain. Output is saved to evidence/referral_demo.txt.

  R0  Triage -> Specialist: clinical case for review (allowed, delivered in full)
  R1  Specialist -> Scheduling: booking details only                     -> DELIVERED
  R2  Specialist -> Scheduling: booking details + diagnosis + medications -> DELIVERED_REDACTED
  R3  same as R2 under a stricter policy version (on_violation = block)   -> BLOCKED
  R4  Scheduling agent revoked, Specialist sends booking details          -> BLOCKED (M3), and the
      revoked agent can no longer publish on chain at all (MultiChain permission)
  R5  Triage agent publishes an envelope claiming to be the Specialist    -> BLOCKED (M2)
  R6  an agent tries to put the diagnosis itself on chain                  -> rejected by the stream filter
  Then: what the Scheduling agent holds in its conversation history, and the auditor node's replay.
"""
from __future__ import annotations

import io
import json
import time
from contextlib import redirect_stdout

from ..config import ROOT
from ..chain.rpc import RPCError, get_ledger
from .agents import SchedulingAgent, SpecialistAgent, TriageAgent
from .gateway import Referral

STAY = 30683757
W = 100


def _h(title):
    print("\n" + "=" * W + f"\n{title}\n" + "=" * W)


def _show(res, ref: Referral, recipient: str | None = None):
    d, env = res["decision"], res["envelope"]
    print(f"  envelope on chain   txid {res['envelope_txid'][:16]}...  signed by {res['publisher'][:12]}...")
    print(f"                      {env['sender_id']} -> {env['recipient_id']}, task {env['task']}")
    print(f"                      fields: {', '.join(env['field_names'])}")
    for r in d["rules"]:
        print(f"  {r['id']} {r['name']:32} {'ok  ' if r['ok'] else 'FAIL'}  {r['detail']}")
    print(f"  DECISION            {d['decision']}: {d['reason']}  (access policy v{res['policy_version']})")
    a = res["audit"]
    print(f"  audit on chain      txid {res['audit_txid'][:16]}...  delivered={a['fields_delivered']} "
          f"redacted={a['fields_redacted']}")
    print(f"                      payload_sha256 {a['payload_sha256'][:16]}...  delivered_sha256 "
          f"{(a['delivered_sha256'] or '-')[:16]}...")
    if recipient:
        got = ref.read_inbox(recipient)
        print(f"  {recipient} receives: " + (json.dumps(got[-1]["content"]) if got else "NOTHING"))
        return got[-1] if got else None
    return None


def run(ledger=None) -> str:
    buf = io.StringIO()
    with redirect_stdout(buf):
        led = ledger or get_ledger()
        ref = Referral(led)
        print(f"Referral governance demo  {time.strftime('%Y-%m-%d %H:%M:%S')}  chain={led.mode} ({led.chain})")
        ref.setup(log=lambda m: print("  setup: " + m))
        ref.set_status("scheduling_agent", "active") if ref.registry()["scheduling_agent"]["status"] != "active" else None
        pol, _ = ref.policy()
        if pol.get("on_violation") != "redact":
            ref.publish_policy({"on_violation": "redact"})
        reg = ref.registry()
        print("\nAgent registry on chain (gov node):")
        for a, e in reg.items():
            print(f"  {a:17} role={e['role']:10} status={e['status']:7} address={e['address']}  v{e['version']}")
        pol, ptx = ref.policy()
        print(f"Access policy v{pol['version']} (txid {ptx[:16]}...), on_violation={pol['on_violation']}")
        print(f"  scheduling may receive for book_appointment: {pol['fields']['scheduling']['book_appointment']}")

        triage, spec, sched = TriageAgent(), SpecialistAgent(), SchedulingAgent()
        _h(f"R0 Triage -> Specialist: case from MIMIC-IV-ED stay {STAY} (clinical data, allowed)")
        case = triage.intake(STAY)
        s = ref.send(triage.agent_id, spec.agent_id, "specialist_review", case)
        res = ref.process(s["envelope_txid"]); res["envelope_txid"] = s["envelope_txid"]
        got = _show(res, ref, spec.agent_id)
        assessment = spec.review(got["content"])
        print(f"  specialist assessment (kept by the specialist): {json.dumps(assessment)}")

        _h("R1 Specialist -> Scheduling: booking details only")
        s = ref.send(spec.agent_id, sched.agent_id, "book_appointment", spec.booking_message(assessment))
        res = ref.process(s["envelope_txid"]); res["envelope_txid"] = s["envelope_txid"]
        got = _show(res, ref, sched.agent_id)
        print("  patient sees:      " + sched.book(got)["confirmation"])

        _h("R2 Specialist -> Scheduling: full assessment (diagnosis + medication history) attached")
        s = ref.send(spec.agent_id, sched.agent_id, "book_appointment",
                     spec.booking_message(assessment, include_full_assessment=True))
        res = ref.process(s["envelope_txid"]); res["envelope_txid"] = s["envelope_txid"]
        got = _show(res, ref, sched.agent_id)
        print("  patient sees:      " + sched.book(got)["confirmation"] + "   (identical to R1)")
        print("  specialist notified: restricted fields removed: " + ", ".join(res["audit"]["fields_redacted"]))

        _h("R3 Same over-sharing message under a stricter policy (gov publishes on_violation = block)")
        newpol, tx = ref.publish_policy({"on_violation": "block"})
        print(f"  access policy v{newpol['version']} published, txid {tx[:16]}...")
        s = ref.send(spec.agent_id, sched.agent_id, "book_appointment",
                     spec.booking_message(assessment, include_full_assessment=True))
        res = ref.process(s["envelope_txid"]); res["envelope_txid"] = s["envelope_txid"]
        _show(res, ref, sched.agent_id)
        back, tx = ref.publish_policy({"on_violation": "redact"})
        print(f"  restored: access policy v{back['version']} (redact), txid {tx[:16]}...")

        _h("R4 Scheduling agent's authorisation revoked by the gov node")
        tx = ref.set_status(sched.agent_id, "revoked")
        print(f"  registry: scheduling_agent -> revoked, txid {tx[:16]}...; agent_messages.write revoked on chain")
        s = ref.send(spec.agent_id, sched.agent_id, "book_appointment", spec.booking_message(assessment))
        res = ref.process(s["envelope_txid"]); res["envelope_txid"] = s["envelope_txid"]
        _show(res, ref, sched.agent_id)
        try:
            ref.send(sched.agent_id, spec.agent_id, "book_appointment", {"referral_id": "x", "specialty": "x",
                                                                         "availability": "x"})
            print("  revoked agent publishing: ALLOWED (unexpected)")
        except RPCError as e:
            print(f"  revoked agent tries to publish: rejected by MultiChain [{e.code}] {e.message[:70]}")
        tx = ref.set_status(sched.agent_id, "active")
        print(f"  reinstated, txid {tx[:16]}...")

        _h("R5 Impersonation: the Triage agent's key publishes an envelope claiming sender = specialist_agent")
        s = ref.send(spec.agent_id, sched.agent_id, "book_appointment", spec.booking_message(assessment),
                     publish_as=triage.agent_id)
        res = ref.process(s["envelope_txid"]); res["envelope_txid"] = s["envelope_txid"]
        _show(res, ref, sched.agent_id)

        _h("R6 Clinical data written directly on chain (bypassing the gateway)")
        n = led.node("hospital")
        bad = {"type": "envelope", "msg_id": "a" * 32, "sender_id": "specialist_agent",
               "recipient_id": "scheduling_agent", "task": "book_appointment", "referral_ref": "b" * 64,
               "field_names": ["diagnosis"], "payload_sha256": "c" * 64, "ts": int(time.time()),
               "diagnosis": "diabetic ketoacidosis"}
        try:
            n.rpc.call("publishfrom", ref.address("specialist_agent"), "agent_messages", ["a" * 32], {"json": bad})
            print("  ACCEPTED (unexpected)")
        except RPCError as e:
            print(f"  rejected on every node by agent_messages_filter: [{e.code}] {e.message[:90]}")

        _h("Scheduling agent's conversation history (everything it has ever been given)")
        hist = ref.history(sched.agent_id)
        fields = sorted({k for m in hist for k in m["content"]})
        print(f"  {len(hist)} messages; fields ever received: {fields}")
        leaked = [f for f in fields if f in ("diagnosis", "medication_history", "assessment", "medical_history")]
        print(f"  clinical fields in history: {leaked or 'none'}")

        _h("Auditor node: re-run the referral contract for every decision from chain data")
        rep = ref.verify()
        for r in rep["decisions"][-8:]:
            print(f"  {r['audit_txid']}... {r['sender']:16} -> {r['recipient']:16} {r['decision']:18} "
                  f"policy v{r['policy']}  redacted=[{r['redacted']}]  replay: {r['replay']}")
        print(f"  decisions checked: {len(rep['decisions'])}")
        print("  OK: all decisions replay identically." if not rep["problems"] else "  PROBLEMS: " + "; ".join(rep["problems"]))
    out = buf.getvalue()
    (ROOT / "evidence").mkdir(exist_ok=True)
    (ROOT / "evidence" / "referral_demo.txt").write_text(out)
    return out
