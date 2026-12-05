"""Referral access contract: decides whether, and which part of, an inter-agent message is delivered.

Pure and deterministic (no I/O, no imports from the project), like medgov/governance/contract.py, so its
SHA-256 can be anchored on chain and an auditor can re-run every decision from chain data.

Inputs
  envelope   the on-chain message envelope: sender_id, recipient_id, task, field_names, ...
  publisher  the MultiChain address that signed the envelope transaction
  sender     latest registry entry of the claimed sender (or None)
  recipient  latest registry entry of the recipient (or None)
  policy     latest on-chain access policy
  checks     off-chain facts verified by the gateway: signature_ok, payload_hash_ok

Rules
  M1 sender registered and active          M5 payload integrity (hash and field names match)
  M2 sender identity (tx signer + message signature)   M6 required booking fields present
  M3 recipient registered and active       M7 field-level access (each field allowed for the recipient)
  M4 task authorised for sender and recipient roles

Decision: any of M1-M6 failing -> BLOCKED (nothing delivered). Otherwise, if M7 finds restricted fields,
the policy's on_violation decides: "redact" -> DELIVERED_REDACTED (permitted fields only) or "block" ->
BLOCKED. Otherwise DELIVERED.
"""


def evaluate(envelope, publisher, sender, recipient, policy, checks):
    rules = []

    def rule(rid, name, ok, detail):
        rules.append({"id": rid, "name": name, "ok": bool(ok), "detail": detail})
        return bool(ok)

    task = envelope.get("task")
    fields = list(envelope.get("field_names") or [])
    t = (policy.get("tasks") or {}).get(task)

    rule("M1", "sender registered and active", sender is not None and sender.get("status") == "active",
         "sender not in registry" if sender is None else f"sender status {sender.get('status')}")
    rule("M2", "sender identity", sender is not None and publisher == sender.get("address")
         and checks.get("signature_ok"),
         "envelope signed by the registered address and payload signature valid"
         if sender is not None and publisher == sender.get("address") and checks.get("signature_ok")
         else "publisher or message signature does not match the registered sender")
    rule("M3", "recipient registered and active", recipient is not None and recipient.get("status") == "active",
         "recipient not in registry" if recipient is None else f"recipient status {recipient.get('status')}")
    rule("M4", "task authorised", t is not None and sender is not None and recipient is not None
         and sender.get("role") in t.get("from", []) and recipient.get("role") in t.get("to", []),
         f"task {task}: from {t.get('from') if t else '?'} to {t.get('to') if t else '?'}")
    rule("M5", "payload integrity", checks.get("payload_hash_ok"),
         "payload hash and field names match the envelope" if checks.get("payload_hash_ok")
         else "payload does not match the envelope")
    missing = [f for f in (t or {}).get("required", []) if f not in fields]
    rule("M6", "required fields present", t is not None and not missing,
         "all required fields present" if not missing else f"missing: {', '.join(missing)}")

    allowed = set(((policy.get("fields") or {}).get(recipient.get("role") if recipient else "", {}) or {})
                  .get(task, []))
    deliver = [f for f in fields if f in allowed]
    redact = [f for f in fields if f not in allowed]
    rule("M7", "field-level access", not redact,
         "every field is permitted for the recipient" if not redact
         else f"restricted for {recipient.get('role') if recipient else '?'}: {', '.join(redact)}")

    hard_fail = [r for r in rules if not r["ok"] and r["id"] != "M7"]
    if hard_fail:
        decision, reason, deliver_out, redact_out = "BLOCKED", hard_fail[0]["detail"], [], fields
    elif redact and policy.get("on_violation", "redact") == "block":
        decision, reason, deliver_out, redact_out = "BLOCKED", "restricted fields present (policy: block)", [], fields
    elif redact:
        decision, reason, deliver_out, redact_out = "DELIVERED_REDACTED", "restricted fields removed", deliver, redact
    else:
        decision, reason, deliver_out, redact_out = "DELIVERED", "all checks passed", deliver, []
    return {"decision": decision, "reason": reason[:80], "rules": rules,
            "fields_delivered": deliver_out, "fields_redacted": redact_out,
            "policy_version": policy.get("version")}
