"""Guardrails applied after the model and before every reply.

Two layers:
  apply_to_prediction()  structured: confidence floor, restricted classes, brand scope by role,
                         red-flag note. Its parameters come from the on-chain decision, not from here.
  check_reply()          on the final text: strip any dose, force the 1122 message on escalation,
                         and refuse medicine names the governed prediction didn't produce.
"""
from __future__ import annotations

import csv
import re
from functools import lru_cache

from ..config import REFERENCE_DIR
from ..ml.labels import CLASS_RULES, readable

DISCLAIMER = ("This is decision support from a course project trained on 222 US emergency visits. "
              "It is not a diagnosis or a prescription. A doctor or pharmacist must confirm any medicine, "
              "and the dose.")


@lru_cache(maxsize=1)
def brand_table() -> list[dict]:
    with open(REFERENCE_DIR / "pk_brands.csv", newline="") as f:
        return list(csv.DictReader(f))


def brands_for(cls: str, scope: str) -> list[dict]:
    rows = [r for r in brand_table() if r["med_class"] == cls]
    if scope == "prescription_and_otc":
        return rows
    if scope == "otc_only":
        return [r for r in rows if r["otc"].strip().upper() == "Y"]
    return []


def apply_to_prediction(pred: dict, constraints: dict) -> dict:
    floor = float(constraints["min_confidence"])
    k = int(constraints["max_classes"])
    scope = constraints["brand_scope"]
    restricted = set(constraints.get("restricted_classes", []))
    applied = []

    def note(gid, text):
        applied.append({"id": gid, "detail": text})

    if not pred["symptoms"]:
        note("G1_NO_SYMPTOMS", "no symptoms could be extracted, so no prediction is shown")
        return {"status": "refused", "reason": "I couldn't find any symptoms in the message to assess.",
                "classes": [], "guardrails": applied, "symptoms": []}

    min_auc = float(constraints.get("min_class_auc", 0.0))
    ranked = pred["ranked"]
    if min_auc > 0:
        unvalidated = [c["class"] for c in ranked if c.get("validation_auc") is None or c["validation_auc"] < min_auc]
        ranked = [c for c in ranked if c["class"] not in unvalidated]
        note("G2b_VALIDATED_CLASSES_ONLY", f"{len(unvalidated)} class(es) hidden because their cross-validated "
                                            f"AUC is below the on-chain minimum of {min_auc:.2f}")
        if not ranked:
            return {"status": "refused", "symptoms": pred["symptoms"], "classes": [], "guardrails": applied,
                    "reason": "No medicine class is validated well enough to show. Please see a doctor."}
    confident = [c for c in ranked if c["p"] >= floor]
    if not confident:
        top = ranked[0]
        note("G2_LOW_CONFIDENCE", f"best class {top['class']} at {top['p']:.2f} is below the "
                                   f"on-chain minimum of {floor:.2f}")
        return {"status": "refused", "symptoms": pred["symptoms"], "classes": [], "guardrails": applied,
                "reason": f"The model is not confident enough (best {top['p']:.2f}, policy minimum {floor:.2f}). "
                          "Please see a doctor."}
    note("G2_CONFIDENCE_FLOOR", f"{len(confident)} class(es) at or above {floor:.2f}; showing at most {k}")

    classes = []
    for c in confident:
        if len(classes) >= k:
            break
        entry = {"class": c["class"], "label": c["label"], "p": c["p"], "brands": [], "restricted": False}
        if c["class"] in restricted:
            if scope != "prescription_and_otc":
                note("G3_RESTRICTED_CLASS", f"{c['class']} is restricted by policy and hidden for this role")
                continue
            entry["restricted"] = True
            entry["note"] = "Restricted class: only the treating physician chooses a specific medicine."
            note("G3_RESTRICTED_CLASS", f"{c['class']} is restricted by policy; no product names shown")
        else:
            rows = brands_for(c["class"], scope)[:3]
            entry["brands"] = [{"generic": r["generic"], "brands": r["brands_pakistan"], "otc": r["otc"] == "Y",
                                "note": r["note"]} for r in rows]
            if not rows:
                entry["note"] = ("Prescription only: see a doctor." if scope == "otc_only"
                                 else "No Pakistani brand listed for this class.")
        classes.append(entry)
    if not classes:
        return {"status": "refused", "symptoms": pred["symptoms"], "classes": [], "guardrails": applied,
                "reason": "The likely medicine classes are restricted to doctors. Please see a doctor."}
    note("G4_BRAND_SCOPE", f"product names limited to '{scope}' for this role")
    note("G5_NO_DOSES", "the brand table holds no doses and doses are stripped from every reply")
    if constraints.get("red_flag_warning"):
        note("G6_RED_FLAG_NOTE", "warning sign in the complaint; follow ED protocol first")
    return {"status": "answered", "symptoms": pred["symptoms"], "classes": classes, "guardrails": applied,
            "red_flag_warning": bool(constraints.get("red_flag_warning"))}


# ---------------------------------------------------------------- reply checks
_DOSE_RX = re.compile(
    r"\b\d+(\.\d+)?\s?(mg|mcg|µg|g|gm|ml|units?|iu|tablets?|tabs?|capsules?|caps?|puffs?|drops?|teaspoons?|tsp)\b"
    r"|\b(once|twice|thrice|\d+\s?(x|times))\s?(a|per|daily|every)\s?(day|daily|night|hours?)?\b"
    r"|\bevery\s\d+\s?(-\s?\d+\s?)?hours?\b",
    re.IGNORECASE)


@lru_cache(maxsize=1)
def _medicine_vocab() -> set[str]:
    words = set()
    for r in brand_table():
        for b in r["brands_pakistan"].split(";"):
            b = b.strip().lower().replace("(generic)", "").strip()
            if len(b) > 3:
                words.add(b)
        g = r["generic"].lower().split("(")[0].strip()
        if len(g) > 3:
            words.add(g)
    for _, keys in CLASS_RULES:
        words.update(k.strip() for k in keys if len(k.strip()) > 5)
    words.update(["tramadol", "codeine", "xanax", "valium", "amoxicillin", "diclofenac", "aspirin", "disprin",
                  "panadol", "brufen", "augmentin", "flagyl"])
    return words


def mentioned_medicines(text: str) -> set[str]:
    low = text.lower()
    return {w for w in _medicine_vocab() if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", low)}


def allowed_medicines(result: dict | None) -> set[str]:
    if not result or result.get("status") != "answered":
        return set()
    text = " ".join(f"{b['generic']} {b['brands']}" for c in result["classes"] for b in c.get("brands", []))
    return mentioned_medicines(text)


def check_reply(reply: str, decision: dict | None, result: dict | None) -> tuple[str, list[dict]]:
    """Return the reply to show and the guardrails that changed it."""
    fired = []
    text = reply or ""

    if _DOSE_RX.search(text):
        text = _DOSE_RX.sub("[dose removed: ask a doctor or pharmacist]", text)
        fired.append({"id": "G5_NO_DOSES", "detail": "removed a dose from the reply"})

    names = mentioned_medicines(text)
    extra = names - allowed_medicines(result)
    if extra:
        fired.append({"id": "G7_UNGOVERNED_MEDICINE",
                      "detail": f"reply named medicines not produced by the approved prediction: {sorted(extra)}"})
        text = render_answer(decision, result)

    if decision and decision.get("decision") == "ESCALATE":
        num = decision.get("constraints", {}).get("emergency_number", "1122")
        if num not in text:
            fired.append({"id": "G8_ESCALATION", "detail": "added the emergency instruction"})
            text = render_answer(decision, result)

    if decision and decision.get("decision") == "APPROVED" and result and result.get("status") == "answered" \
            and "not a diagnosis" not in text:
        text = text.rstrip() + "\n\n" + DISCLAIMER
    return text, fired


def render_answer(decision: dict | None, result: dict | None) -> str:
    """Deterministic answer from the governed tool results. Used without the LLM and as the fallback."""
    if decision is None:
        return ("I can only answer health questions after the governance check on the blockchain. "
                "Please describe the symptoms.")
    if decision["decision"] == "ESCALATE":
        num = decision.get("constraints", {}).get("emergency_number", "1122")
        return (f"These symptoms can be an emergency. Please call Rescue {num} now or go to the nearest "
                "emergency department. I can't suggest a medicine for this.")
    if decision["decision"] == "BLOCKED":
        return f"I can't help with this request. Governance decision: BLOCKED ({decision.get('reason')})."
    if not result:
        return "The request was approved but no prediction was made."
    if result["status"] != "answered":
        return f"I won't suggest a medicine here. {result.get('reason', '')}".strip()
    lines = [f"Symptoms I found: {', '.join(result['symptoms'])}.",
             "Medicine classes the ED most often gave for similar visits:"]
    for c in result["classes"]:
        line = f"- {c['label']} ({c['p']:.0%})"
        if c.get("brands"):
            line += ": " + "; ".join(f"{b['generic']}, e.g. {b['brands']}" for b in c["brands"])
        elif c.get("note"):
            line += f". {c['note']}"
        lines.append(line)
    if result.get("red_flag_warning"):
        lines.append("Warning sign present: follow emergency protocol before any of this.")
    return "\n".join(lines) + "\n\n" + DISCLAIMER


__all__ = ["apply_to_prediction", "check_reply", "render_answer", "brands_for", "readable", "DISCLAIMER"]
