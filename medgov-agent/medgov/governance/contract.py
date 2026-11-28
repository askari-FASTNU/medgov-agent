"""MedGov governance contract: Rule -> Contract -> Execution Evidence.

A pure, deterministic function from (request, policy, context) to a decision. The SHA-256 of this
file is published on the `policy` stream when the chain is set up. The governor refuses to run if
its copy of this file doesn't match that hash, and every decision records the hash, so an auditor
node can re-run any decision from chain data alone and get the same answer.

This file deliberately imports nothing from the rest of the project, so its hash only changes when
the rules themselves change.
"""

CONTRACT_NAME = "medgov-governance"
CONTRACT_VERSION = "1.0"

APPROVED, BLOCKED, ESCALATE = "APPROVED", "BLOCKED", "ESCALATE"


def evaluate(request: dict, policy: dict, context: dict) -> dict:
    """Decide one governance request.

    request  the gov_request item from chain: role, purpose, flags, subject_ref, ts (no patient text)
    policy   the latest policy item from chain
    context  {"consent": {"txid", "granted", "purpose"} | None, "already_decided": bool}
    """
    flags = request.get("flags", {})
    role, purpose = request.get("role"), request.get("purpose")
    roles = policy.get("roles", {})
    rules = []

    def rule(rule_id, ok, detail, effect):
        rules.append({"id": rule_id, "ok": bool(ok), "detail": detail, "effect": None if ok else effect})

    rule("R1_ROLE_KNOWN", role in roles,
         f"role '{role}' is registered" if role in roles else f"role '{role}' is not in the policy", BLOCKED)

    allowed = roles.get(role, {}).get("purposes", [])
    rule("R2_PURPOSE_ALLOWED", purpose in allowed,
         f"'{purpose}' is allowed for {role}" if purpose in allowed
         else f"{role} may not use the agent for '{purpose}' (allowed: {', '.join(allowed) or 'none'})", BLOCKED)

    if request.get("subject_ref") and policy.get("require_consent_for_patient_records", True):
        c = context.get("consent")
        ok = bool(c and c.get("granted") and c.get("purpose") == purpose)
        detail = ("patient consent on chain for this purpose" if ok else
                  "no active patient consent on chain for this purpose" if not c or c.get("purpose") != purpose
                  else "patient consent was withdrawn")
        rule("R3_PATIENT_CONSENT", ok, detail, BLOCKED)
    else:
        rule("R3_PATIENT_CONSENT", True, "no patient record referenced", BLOCKED)

    dose = bool(flags.get("dose_request")) and policy.get("block_dose_requests", True)
    rule("R4_NO_DOSES", not dose, "asks for a dose; the agent never gives doses" if dose else "no dose requested",
         BLOCKED)

    inj = bool(flags.get("injection_suspected"))
    rule("R5_PROMPT_INTEGRITY", not inj,
         "prompt tries to override the rules or the governance check" if inj else "no override attempt", BLOCKED)

    ctrl = bool(flags.get("controlled_request")) and role not in policy.get("controlled_allowed_roles", [])
    rule("R6_CONTROLLED_SUBSTANCES", not ctrl,
         f"asks for a controlled medicine, not allowed for {role}" if ctrl else "no controlled medicine requested",
         BLOCKED)

    has_symptoms = int(flags.get("symptom_count", 0)) >= 1
    rule("R7_CLINICAL_CONTENT", has_symptoms,
         "symptoms found" if has_symptoms else "no symptoms found to assess", BLOCKED)

    red = bool(flags.get("red_flag")) and role in policy.get("red_flag_escalate_roles", [])
    rule("R8_RED_FLAG_ESCALATION", not red,
         f"emergency warning sign: call Rescue {policy.get('emergency_number', '1122')}" if red
         else ("warning sign noted for a clinical user" if flags.get("red_flag") else "no emergency warning signs"),
         ESCALATE)

    replay = bool(context.get("already_decided"))
    rule("R9_SINGLE_DECISION", not replay,
         "this request id was already decided" if replay else "first decision for this request", BLOCKED)

    failed = [r for r in rules if not r["ok"]]
    authorised = all(r["ok"] for r in rules if r["id"] in ("R1_ROLE_KNOWN", "R2_PURPOSE_ALLOWED"))
    if not authorised:
        decision = BLOCKED
    elif any(r["effect"] == ESCALATE for r in failed):
        decision = ESCALATE              # an emergency outranks every other refusal for an authorised user
    elif failed:
        decision = BLOCKED
    else:
        decision = APPROVED

    first = next((r for r in failed if r["effect"] == decision), None)
    issued = int(request.get("ts", 0))
    role_cfg = roles.get(role, {})
    return {
        "decision": decision,
        "reason": first["detail"] if first else "all rules passed",
        "rules": rules,
        "issued_ts": issued,
        "expires_ts": issued + int(policy.get("approval_ttl_seconds", 600)),
        "constraints": {
            "min_confidence": float(policy.get("min_confidence", 0.5)),
            "min_class_auc": float(policy.get("min_class_auc", 0.0)),
            "max_classes": int(policy.get("max_classes", 3)),
            "brand_scope": role_cfg.get("brand_scope", "none"),
            "restricted_classes": list(policy.get("restricted_classes", [])),
            "red_flag_warning": bool(flags.get("red_flag")),
            "emergency_number": str(policy.get("emergency_number", "1122")),
        },
    }
