"""Drug verification contract (pure function, hash-anchored on chain, replayed by the auditor node).

Inputs come only from the chain and the model output:
  ranked      model output, every class with its probability (the trained model, not retrained)
  space       DRAP search space record: classes and registration numbers allowed for this role
  candidates  products from the hospital's local formulary for the classes the model kept
  registry    DRAP registry entries, keyed by brand, each with its publisher and txid
  authority   the DRAP address that the gov node declared on chain
  params      min_confidence, max_classes, brand_scope (from the on-chain governance policy)

Class rules:  C1 class inside the DRAP search space, C2 probability at or above the policy floor,
              C3 within the policy's maximum number of classes
Product rules: D1 registered on chain by the DRAP authority, D2 registration status is 'registered'
              (not suspended, recalled or cancelled), D3 registered class matches the predicted class,
              D4 allowed for the requester's role (OTC only for patients), D5 listed in the search space
A registered product that fails only D4/D5 is withheld for the role (normal), not counted as unverified.
"""
from __future__ import annotations

PRODUCT_RULES = {
    "D1": "registered on chain by DRAP",
    "D2": "registration status is registered",
    "D3": "registered class matches the predicted class",
    "D4": "allowed for this role",
    "D5": "inside the DRAP search space",
}


def evaluate(ranked: list, space: dict, candidates: list, registry: dict, authority: str, params: dict) -> dict:
    floor = float(params["min_confidence"])
    k = int(params["max_classes"])
    scope = params["brand_scope"]
    in_space = set(space.get("classes") or [])
    space_regs = set(space.get("reg_nos") or [])

    shown, masked = [], []
    for cls, p in ranked:
        if cls not in in_space:
            masked.append({"class": cls, "p": p, "rule": "C1", "why": "outside the DRAP search space"})
        elif p < floor:
            masked.append({"class": cls, "p": p, "rule": "C2", "why": f"below the policy floor {floor:.2f}"})
        elif len(shown) >= k:
            masked.append({"class": cls, "p": p, "rule": "C3", "why": f"policy shows at most {k} classes"})
        else:
            shown.append({"class": cls, "p": p})
    shown_set = {c["class"] for c in shown}

    verified, removed, withheld = [], [], []
    for c in candidates:
        if c["med_class"] not in shown_set:
            continue
        reg = registry.get(c["brand"].strip().lower())
        checks = {
            "D1": bool(reg) and reg.get("publisher") == authority,
            "D2": bool(reg) and reg.get("status") == "registered",
            "D3": bool(reg) and reg.get("med_class") == c["med_class"],
            "D4": scope == "prescription_and_otc" or (scope == "otc_only" and bool(reg) and bool(reg.get("otc"))),
            "D5": bool(reg) and reg.get("reg_no") in space_regs,
        }
        failed = [r for r, ok in checks.items() if not ok]
        if failed and "D4" in failed and set(failed) <= {"D4", "D5"}:
            # registered and valid, just not for this role (e.g. prescription-only for a patient)
            withheld.append({"brand": c["brand"], "generic": c["generic"], "med_class": c["med_class"],
                             "failed": failed})
        elif failed:
            removed.append({"brand": c["brand"], "generic": c["generic"], "med_class": c["med_class"],
                            "failed": failed})
        else:
            verified.append({"brand": c["brand"], "generic": c["generic"], "med_class": c["med_class"],
                             "reg_no": reg["reg_no"], "otc": bool(reg.get("otc"))})

    if not shown:
        decision, reason = "NO_CLASS", "no predicted class is inside the DRAP search space above the floor"
    elif not verified:
        decision, reason = "NO_VERIFIED_DRUG", "no candidate product passed DRAP verification"
    elif removed:
        decision, reason = "VERIFIED_FILTERED", "unverified products removed before the reply"
    else:
        decision, reason = "VERIFIED", "every product shown is DRAP-registered and allowed"
    return {"decision": decision, "reason": reason, "classes_shown": shown, "classes_masked": masked,
            "verified": verified, "removed": removed, "withheld_for_role": withheld}
