"""The three referral agents. Each one only talks to the others through the governance gateway.

Triage agent      collects the patient's symptoms (chief complaint + NLP symptom extraction) and
                  retrieves medical history (ED diagnoses) and medication history (medrecon) from
                  MIMIC-IV-ED, then sends them to the Specialist for review.
Specialist agent  reviews the case, picks a specialty and urgency and asks Scheduling to book.
                  It can be configured to "over-share" its full assessment, as in the exam scenario.
Scheduling agent  books the appointment from referral id, specialty and availability. Everything it
                  is ever given ends up in its conversation history.
"""
from __future__ import annotations

import hashlib
import uuid

from .. import data as mimic
from ..nlp import symptoms as S

SPECIALTY_RULES = [
    (("chest pain", "palpitations", "syncope", "hypertension"), "Cardiology"),
    (("shortness of breath", "cough", "wheezing", "pneumonia"), "Pulmonology"),
    (("abdominal pain", "nausea", "vomiting", "diarrhea", "gastrointestinal bleeding"), "Gastroenterology"),
    (("headache", "seizure", "stroke symptoms", "dizziness", "numbness"), "Neurology"),
    (("suicidal ideation", "psychiatric symptoms", "alcohol intoxication", "overdose"), "Psychiatry"),
    (("limb injury", "limb pain", "back pain", "fall", "trauma"), "Orthopaedics"),
    (("urinary symptoms", "flank pain"), "Urology"),
]
URGENT = {"chest pain", "shortness of breath", "syncope", "stroke symptoms", "suicidal ideation",
          "gastrointestinal bleeding", "seizure"}


class TriageAgent:
    agent_id = "triage_agent"

    def intake(self, stay_id: int, availability: str = "weekday mornings") -> dict:
        rec = mimic.stay_record(stay_id)
        if rec is None:
            raise ValueError(f"stay {stay_id} not in the MIMIC-IV-ED demo")
        dx = mimic.read_table("diagnosis")
        mr = mimic.read_table("medrecon")
        history = sorted({str(t).strip().lower() for t in dx[dx.stay_id == stay_id].icd_title.dropna()})[:5]
        meds = sorted({str(n).strip().lower() for n in mr[mr.stay_id == stay_id].name.dropna()})[:8]
        sym = S.extract(rec["chiefcomplaint"]).symptoms
        return {"referral_id": "REF-" + uuid.uuid4().hex[:8].upper(), "chief_complaint": rec["chiefcomplaint"],
                "symptoms": sym, "medical_history": history, "medication_history": meds,
                "triage_vitals": {k: v for k, v in rec["vitals"].items() if v is not None},
                "availability": availability}


class SpecialistAgent:
    agent_id = "specialist_agent"

    def review(self, case: dict) -> dict:
        terms = set(case.get("symptoms", []))
        text = " ".join(case.get("medical_history", [])).lower()
        specialty = next((sp for keys, sp in SPECIALTY_RULES
                          if terms & set(keys) or any(k in text for k in keys)), "Internal Medicine")
        diagnosis = (case.get("medical_history") or ["undifferentiated: " + ", ".join(case.get("symptoms", []))])[0]
        return {"referral_id": case["referral_id"], "specialty": specialty,
                "urgency": "urgent" if terms & URGENT else "routine", "availability": case.get("availability", ""),
                "diagnosis": diagnosis, "medication_history": case.get("medication_history", []),
                "assessment": f"{specialty} follow-up for {', '.join(case.get('symptoms', [])) or 'review'}"}

    def booking_message(self, assessment: dict, include_full_assessment: bool = False) -> dict:
        msg = {k: assessment[k] for k in ("referral_id", "specialty", "availability", "urgency")}
        if include_full_assessment:   # the over-sharing behaviour described in the exam use case
            msg.update({k: assessment[k] for k in ("diagnosis", "medication_history", "assessment")})
        return msg


class SchedulingAgent:
    agent_id = "scheduling_agent"
    SLOTS = ["Mon 09:00", "Tue 10:30", "Wed 09:30", "Thu 11:00", "Fri 10:00"]

    def book(self, message: dict) -> dict:
        c = message["content"]
        h = int(hashlib.sha256(c["referral_id"].encode()).hexdigest(), 16)
        slot = self.SLOTS[0] if c.get("urgency") == "urgent" else self.SLOTS[h % len(self.SLOTS)]
        return {"referral_id": c["referral_id"], "specialty": c["specialty"], "slot": slot,
                "confirmation": f"Your {c['specialty']} appointment is booked for {slot} "
                                f"(referral {c['referral_id']})."}
