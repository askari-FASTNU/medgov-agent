"""Map MIMIC-IV-ED pyxis medicine names to medicine classes (the prediction targets).

pyxis records every medicine dispensed from the ED cabinet. Names are free text such as
"Ondansetron 4mg/2mL 2mL VIAL" or "HYDROmorphone (Dilaudid)", so we match lower-case keywords.
The first matching rule wins, which is why opioid combinations come before plain analgesics.
"""
from __future__ import annotations

# Not a treatment decision: flushes, carrier fluids, contrast, local lubricants, vaccines.
EXCLUDE = ["flush", "sodium chloride", "readi-cat", "barium", "lidocaine jelly", "urojet", "tetanus",
           "artificial tears", "sterile water"]

CLASS_RULES: list[tuple[str, list[str]]] = [
    ("opioid_analgesic", ["morphine", "hydromorphone", "dilaudid", "fentanyl", "oxycodone", "hydrocodone",
                          "tramadol", "methadone", "meperidine"]),
    ("analgesic_antipyretic", ["acetaminophen", "paracetamol", "ibuprofen", "ketorolac", "naproxen"]),
    ("antiemetic", ["ondansetron", "metoclopramide", "prochlorperazine", "promethazine"]),
    ("gi_acid_suppressant", ["pantoprazole", "omeprazole", "famotidine", "ranitidine", "aluminum", "simethicone",
                             "sucralfate", "donnatol", "lidocaine viscous"]),
    ("anti_infective", ["vancomycin", "vancomyci", "ceftriaxone", "cefepime", "piperacillin", "piperacilli",
                        "metronidazole", "metronidaz", "ciprofloxacin", "ciprofloxa", "levofloxacin",
                        "azithromycin", "nitrofurantoin", "cephalexin", "sulfameth", "ampicillin", "ceftazidime",
                        "doxycycline", "clindamycin", "amoxicillin", "cefazolin", "meropenem", "gentamicin",
                        "acyclovir", "oseltamivir"]),
    ("sedative", ["lorazepam", "diazepam", "midazolam", "propofol", "ketamine", "etomidate", "alprazolam",
                  "clonazepam"]),
    ("antipsychotic", ["haloperidol", "ziprasidone", "olanzapine", "quetiapine", "risperidone"]),
    ("antithrombotic", ["aspirin", "heparin", "hepari ", "enoxaparin", "rivaroxaban", "apixaban", "warfarin",
                        "clopidogrel", "alteplase"]),
    ("cardiovascular", ["metoprolol", "labetalol", "diltiazem", "nicardipine", "amlodipine", "carvedilol",
                        "lisinopril", "losartan", "propranolol", "enalaprilat", "digoxin", "nitroglycerin",
                        "nitroglyce", "hydralazine", "atorvastatin"]),
    ("diuretic", ["furosemide", "torsemide", "spironolactone", "bumetanide"]),
    ("respiratory_steroid", ["albuterol", "ipratropium", "prednisone", "methylprednisolone", "hydrocortisone",
                             "dexamethasone"]),
    ("vitamin_supplement", ["thiamine", "folic acid", "multivitamin", "cyanocobalamin"]),
    ("insulin_glucose", ["insulin", "dextrose 50"]),
    ("vasopressor", ["norepinephrine", "norepinephri", "phenylephrine", "vasopressin", "epinephrine",
                     "dopamine"]),
    ("anticonvulsant", ["levetiracetam", "levetirace", "phenytoin", "divalproex", "valproate", "gabapentin",
                        "lacosamide"]),
    ("laxative", ["lactulose", "polyethylene glycol", "docusate", "senna", "bisacodyl"]),
    ("electrolyte", ["potassium chloride", "calcium gluconate", "calcium gluco", "magnesium",
                     "sodium bicarbonate"]),
    ("antihistamine", ["diphenhydramine", "hydroxyzine", "cetirizine", "loratadine"]),
]

READABLE = {
    "opioid_analgesic": "Opioid pain relief",
    "analgesic_antipyretic": "Pain and fever relief (non-opioid)",
    "antiemetic": "Anti-nausea / anti-vomiting",
    "gi_acid_suppressant": "Stomach acid suppressant / antacid",
    "anti_infective": "Antibiotic or antiviral",
    "sedative": "Sedative (benzodiazepine or anaesthetic)",
    "antipsychotic": "Antipsychotic",
    "antithrombotic": "Blood thinner / antiplatelet",
    "cardiovascular": "Heart rate or blood pressure medicine",
    "diuretic": "Diuretic (water tablet)",
    "respiratory_steroid": "Inhaler or corticosteroid",
    "vitamin_supplement": "Vitamin supplement",
    "insulin_glucose": "Insulin or glucose",
    "vasopressor": "Vasopressor (blood pressure support)",
    "anticonvulsant": "Anti-seizure medicine",
    "laxative": "Laxative",
    "electrolyte": "Electrolyte replacement",
    "antihistamine": "Antihistamine",
}


def med_class(name: str) -> str | None:
    n = (name or "").lower()
    if not n or any(x in n for x in EXCLUDE):
        return None
    for cls, keys in CLASS_RULES:
        if any(k in n for k in keys):
            return cls
    return None


def readable(cls: str) -> str:
    return READABLE.get(cls, cls.replace("_", " "))
