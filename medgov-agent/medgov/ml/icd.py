"""ICD-coded labels: the same features and ensemble, with ICD diagnosis chapters as the target.

MIMIC-IV-ED `diagnosis` holds 1-9 ICD codes per stay, mixed ICD-9-CM and ICD-10-CM. Both are mapped to
one chapter scheme (ICD-10 chapter letters; ICD-9 numeric ranges mapped to the matching chapter), giving a
multi-label target per stay. Rare chapters (fewer than MIN_STAYS stays) are dropped, as for medicine classes.

Outputs (reports/):
  icd_metrics.json             cross-validated results, same protocol as the medicine model
  icd_chapter_to_medclass.csv  ICD chapter -> medicine classes actually given in those stays (the bridge
                               from a diagnosis label to a medicine class)
This is an evaluation experiment; the deployed medicine model is not changed.
"""
from __future__ import annotations

import json
from collections import Counter

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from ..config import REPORTS_DIR
from ..data import read_table
from ..nlp import symptoms as S
from .model import build_X, cross_validate, prepare

MIN_STAYS = 12

# ICD-9-CM chapter ranges (3-digit numeric part) -> ICD-10 chapter label
ICD9 = [(1, 139, "A-B infectious"), (140, 239, "C-D4 neoplasms"), (240, 279, "E endocrine/metabolic"),
        (280, 289, "D5-D8 blood"), (290, 319, "F mental"), (320, 359, "G nervous"), (360, 389, "H eye/ear"),
        (390, 459, "I circulatory"), (460, 519, "J respiratory"), (520, 579, "K digestive"),
        (580, 629, "N genitourinary"), (630, 679, "O pregnancy"), (680, 709, "L skin"),
        (710, 739, "M musculoskeletal"), (740, 759, "Q congenital"), (760, 779, "P perinatal"),
        (780, 799, "R symptoms/signs"), (800, 999, "S-T injury/poisoning")]
ICD10 = {"A": "A-B infectious", "B": "A-B infectious", "C": "C-D4 neoplasms", "E": "E endocrine/metabolic",
         "F": "F mental", "G": "G nervous", "H": "H eye/ear", "I": "I circulatory", "J": "J respiratory",
         "K": "K digestive", "L": "L skin", "M": "M musculoskeletal", "N": "N genitourinary", "O": "O pregnancy",
         "P": "P perinatal", "Q": "Q congenital", "R": "R symptoms/signs", "S": "S-T injury/poisoning",
         "T": "S-T injury/poisoning", "V": "V-Y external causes", "W": "V-Y external causes",
         "X": "V-Y external causes", "Y": "V-Y external causes", "Z": "Z health factors"}


def chapter(code: str, version: int) -> str | None:
    code = str(code).strip().upper()
    if not code:
        return None
    if int(version) == 10:
        if code[0] == "D":
            return "C-D4 neoplasms" if code[1:2].isdigit() and int(code[1]) <= 4 else "D5-D8 blood"
        return ICD10.get(code[0])
    if code[0] == "V":
        return "Z health factors"
    if code[0] == "E":
        return "V-Y external causes"
    try:
        n = int(code[:3])
    except ValueError:
        return None
    return next((c for lo, hi, c in ICD9 if lo <= n <= hi), None)


def stay_chapters() -> dict[int, list[str]]:
    d = read_table("diagnosis")
    d["chapter"] = [chapter(c, v) for c, v in zip(d["icd_code"], d["icd_version"])]
    return d.dropna(subset=["chapter"]).groupby("stay_id")["chapter"].apply(lambda s: sorted(set(s))).to_dict()


def run(backend: str | None = None, n_repeats: int = 3) -> dict:
    df, results, vitals, med_classes, Ymed, extra, _ = prepare(backend)
    chap = stay_chapters()
    labels = [chap.get(int(s), []) for s in df["stay_id"]]
    counts = Counter(c for ls in labels for c in ls)
    classes = sorted(c for c, n in counts.items() if n >= MIN_STAYS)
    Y = np.array([[1 if c in ls else 0 for c in classes] for ls in labels])
    X = build_X(results, vitals, list(S.VOCABULARY), extra, use_vitals=False)
    cv = cross_validate(X, Y, df["subject_id"].to_numpy(), n_repeats=n_repeats)
    oof = cv["ensemble"].pop("_oof")
    for k in ("rf", "svm", "gb"):
        cv[k].pop("_oof")
    per = {c: float(roc_auc_score(Y[:, j], oof[:, j])) for j, c in enumerate(classes) if 0 < Y[:, j].sum() < len(Y)}

    # bridge: for each ICD chapter, which medicine classes were actually given in those stays
    rows = []
    for c in sorted(counts, key=lambda c: -counts[c]):
        idx = [i for i, ls in enumerate(labels) if c in ls]
        given = Counter(m for i in idx for m in df["med_classes"].iloc[i])
        rows.append({"icd_chapter": c, "stays": len(idx),
                     "top_medicine_classes": "; ".join(f"{m} ({n})" for m, n in given.most_common(4))})
    REPORTS_DIR.mkdir(exist_ok=True)
    pd.DataFrame(rows).to_csv(REPORTS_DIR / "icd_chapter_to_medclass.csv", index=False)
    rep = {"target": "ICD diagnosis chapter (ICD-9 and ICD-10 mapped to one scheme), multi-label",
           "n_stays": int(len(df)), "n_patients": int(df["subject_id"].nunique()),
           "stays_with_icd": int(sum(1 for ls in labels if ls)), "chapters": classes,
           "chapter_counts": {c: int(counts[c]) for c in classes},
           "dropped_rare_chapters": {c: int(n) for c, n in counts.items() if c not in classes},
           "n_features": int(X.shape[1]), "ner_backend": results[0].backend if results else "lexicon",
           "cv_scheme": f"5-fold GroupKFold by patient, {n_repeats} repeat(s)",
           "cv": cv, "per_chapter_auc": per, "bridge": rows}
    (REPORTS_DIR / "icd_metrics.json").write_text(json.dumps(rep, indent=2))
    return rep


def summary(rep: dict) -> str:
    e, b = rep["cv"]["ensemble"], rep["cv"]["prevalence_baseline"]
    out = [f"ICD-chapter labels from the diagnosis table: {rep['stays_with_icd']}/{rep['n_stays']} stays coded, "
           f"{len(rep['chapters'])} chapters kept (>= {MIN_STAYS} stays), {rep['n_features']} features, "
           f"NER {rep['ner_backend']}, {rep['cv_scheme']}",
           f"  chapters: " + ", ".join(f"{c} ({n})" for c, n in rep["chapter_counts"].items()),
           f"  dropped rare: {rep['dropped_rare_chapters']}",
           "  model         macro AUC   top-1 hit   top-3 hit"]
    for k in ("rf", "svm", "gb", "ensemble", "prevalence_baseline"):
        m = rep["cv"][k]
        out.append(f"  {k:20} {m['macro_auc']['mean']:.3f}      {m['top1_hit']['mean']:.3f}       "
                   f"{m['top3_hit']['mean']:.3f}")
    out.append("  per-chapter AUC (ensemble): " + ", ".join(f"{c} {v:.2f}" for c, v in
                                                          sorted(rep["per_chapter_auc"].items(), key=lambda kv: -kv[1])))
    out.append("  ICD chapter -> medicine classes given in those stays:")
    for r in rep["bridge"][:10]:
        out.append(f"    {r['icd_chapter']:24} {r['stays']:3} stays: {r['top_medicine_classes']}")
    out.append(f"  ensemble vs prevalence baseline: top-3 {e['top3_hit']['mean']:.2f} vs {b['top3_hit']['mean']:.2f}")
    return "\n".join(out)
