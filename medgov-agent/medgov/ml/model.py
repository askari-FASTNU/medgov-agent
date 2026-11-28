"""Multi-hot symptom features + Random Forest / SVM / Gradient Boosting soft-voting ensemble.

Task: from an ED chief complaint (and triage vitals when known), predict which medicine classes
the ED gave for that stay. A stay can get several classes, so this is multi-label: one ensemble
per class, each giving P(class given). Targets come from MIMIC-IV-ED pyxis (see labels.py).
"""
from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier, VotingClassifier
from sklearn.impute import SimpleImputer
from sklearn.metrics import average_precision_score, f1_score, roc_auc_score
from joblib import Parallel, delayed
from sklearn.base import clone
from sklearn.calibration import CalibratedClassifierCV
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

from ..config import MODEL_PATH, REPORTS_DIR
from ..data import VITALS, load_stays
from ..nlp import symptoms as S
from .labels import readable

MIN_POSITIVE_STAYS = 12     # classes given in fewer stays than this are too rare to learn from 222 stays
SEED = 42


# ---------------------------------------------------------------- features
def feature_names(vocab: list[str], extra: list[str], use_vitals: bool = True) -> list[str]:
    names = [f"sym:{v}" for v in vocab] + [f"ner:{e}" for e in extra]
    return names + ([f"vital:{c}" for c in VITALS] if use_vitals else [])


def build_X(results: list[S.SymptomResult], vitals: list[dict | None], vocab, extra, use_vitals=True):
    """Multi-hot symptom vector, optionally followed by raw vitals (NaN = unknown, imputed later)."""
    idx = {v: i for i, v in enumerate(vocab)}
    eidx = {e: len(vocab) + i for i, e in enumerate(extra)}
    width = len(vocab) + len(extra)
    X = np.zeros((len(results), width + (len(VITALS) if use_vitals else 0)), dtype=float)
    for r, (res, vit) in enumerate(zip(results, vitals)):
        for s in res.symptoms:
            if s in idx:
                X[r, idx[s]] = 1.0
        for u in res.ner_unmapped:
            if u in eidx:
                X[r, eidx[u]] = 1.0
        if use_vitals:
            for j, c in enumerate(VITALS):
                v = (vit or {}).get(c)
                X[r, width + j] = np.nan if v is None or (isinstance(v, float) and np.isnan(v)) else float(v)
    return X


# ---------------------------------------------------------------- models
def _rf():
    return make_pipeline(SimpleImputer(strategy="median", add_indicator=True),
                         RandomForestClassifier(n_estimators=250, class_weight="balanced_subsample",
                                                min_samples_leaf=2, n_jobs=1, random_state=SEED))


def _svm():
    # Platt scaling turns SVM scores into probabilities (SVC(probability=True) is deprecated).
    svc = SVC(kernel="rbf", C=1.0, gamma="scale", class_weight="balanced", random_state=SEED)
    return make_pipeline(SimpleImputer(strategy="median", add_indicator=True), StandardScaler(),
                         CalibratedClassifierCV(svc, method="sigmoid", cv=3, ensemble=False))


def _gb():
    return make_pipeline(SimpleImputer(strategy="median", add_indicator=True),
                         GradientBoostingClassifier(n_estimators=150, max_depth=2, learning_rate=0.05,
                                                    subsample=0.8, random_state=SEED))


class PerClassModel:
    """One binary classifier per medicine class (multi-label). A class that never occurs in a
    training fold gets a constant probability instead of crashing the fit."""

    def __init__(self, base):
        self.base = base

    def fit(self, X, Y):
        self.estimators_ = []
        for j in range(Y.shape[1]):
            y = Y[:, j]
            if y.min() == y.max():
                self.estimators_.append(float(y[0]))
            else:
                self.estimators_.append(clone(self.base).fit(X, y))
        return self

    def positive_proba(self, X):
        cols = []
        for est in self.estimators_:
            if isinstance(est, float):
                cols.append(np.full(len(X), est))
            else:
                cols.append(est.predict_proba(X)[:, list(est.classes_).index(1)])
        return np.column_stack(cols)


def make_model(kind: str = "ensemble") -> PerClassModel:
    if kind == "rf":
        base = _rf()
    elif kind == "svm":
        base = _svm()
    elif kind == "gb":
        base = _gb()
    else:
        base = VotingClassifier([("rf", _rf()), ("svm", _svm()), ("gb", _gb())], voting="soft")
    return PerClassModel(base)


def positive_proba(model: PerClassModel, X) -> np.ndarray:
    return model.positive_proba(X)


# ---------------------------------------------------------------- dataset
def prepare(backend: str | None = None):
    df = load_stays()
    results = S.extract_many(df["chiefcomplaint"].tolist(), backend)
    counts = Counter(c for cl in df["med_classes"] for c in cl)
    classes = sorted(c for c, n in counts.items() if n >= MIN_POSITIVE_STAYS)
    Y = np.array([[1 if c in cl else 0 for c in classes] for cl in df["med_classes"]])
    unmapped = Counter(u for r in results for u in set(r.ner_unmapped))
    extra = sorted(u for u, n in unmapped.items() if n >= 2)
    vitals = df[VITALS].to_dict("records")
    return df, results, vitals, classes, Y, extra, counts


def _metrics(Y, P) -> dict:
    aucs = [roc_auc_score(Y[:, j], P[:, j]) for j in range(Y.shape[1]) if 0 < Y[:, j].sum() < len(Y)]
    has = Y.sum(1) > 0
    top = np.argsort(-P, axis=1)
    top1 = float(np.mean([Y[i, top[i, 0]] for i in np.where(has)[0]]))
    top3 = float(np.mean([Y[i, top[i, :3]].max() for i in np.where(has)[0]]))
    return {"macro_auc": float(np.mean(aucs)), "micro_ap": float(average_precision_score(Y, P, average="micro")),
            "micro_f1@0.5": float(f1_score(Y, (P >= 0.5).astype(int), average="micro", zero_division=0)),
            "top1_hit": top1, "top3_hit": top3}


def _group_splits(X, groups, n_splits, seed):
    try:
        return list(GroupKFold(n_splits=n_splits, shuffle=True, random_state=seed).split(X, groups=groups))
    except TypeError:                         # scikit-learn < 1.6 has no shuffle option
        rng = np.random.RandomState(seed)
        uniq = np.unique(groups)
        perm = dict(zip(uniq, rng.permutation(len(uniq))))
        return list(GroupKFold(n_splits=n_splits).split(X, groups=np.array([perm[g] for g in groups])))


def _fit_fold(kind, X, Y, tr, te):
    m = make_model(kind).fit(X[tr], Y[tr])
    return te, m.positive_proba(X[te])


def cross_validate(X, Y, groups, kinds=("rf", "svm", "gb", "ensemble"), n_splits=5, n_repeats=3,
                   n_jobs=-1) -> dict:
    """Patient-grouped k-fold (no patient in both train and test), repeated with new shuffles.
    Metrics are computed per repeat on out-of-fold probabilities, then averaged."""
    splits = {r: _group_splits(X, groups, n_splits, SEED + r) for r in range(n_repeats)}
    tasks = [(k, r, tr, te) for k in kinds for r in range(n_repeats) for tr, te in splits[r]]
    done = Parallel(n_jobs=n_jobs)(delayed(_fit_fold)(k, X, Y, tr, te) for k, r, tr, te in tasks)
    out = {}
    for kind in kinds:
        per_repeat, oof_all = [], np.zeros(Y.shape, dtype=float)
        for r in range(n_repeats):
            oof = np.zeros(Y.shape, dtype=float)
            for (k, rr, _, _), (te, p) in zip(tasks, done):
                if k == kind and rr == r:
                    oof[te] = p
            per_repeat.append(_metrics(Y, oof))
            oof_all += oof / n_repeats
        keys = per_repeat[0].keys()
        out[kind] = {k: {"mean": float(np.mean([p[k] for p in per_repeat])),
                         "std": float(np.std([p[k] for p in per_repeat]))} for k in keys}
        out[kind]["_oof"] = oof_all
    # Baseline: rank classes by how often they were given (ignores the patient entirely).
    P0 = np.tile(Y.mean(0), (len(Y), 1))
    out["prevalence_baseline"] = {k: {"mean": v, "std": 0.0} for k, v in _metrics(Y, P0).items()}
    return out


# ---------------------------------------------------------------- train + save
def file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def train(backend: str | None = None, evaluate: bool = True, out_path: Path = MODEL_PATH,
          n_repeats: int = 3, use_vitals: bool = False) -> dict:
    """Default features = the symptom multi-hot vector only, as in the project diagram. Triage
    vitals are evaluated as an alternative and can be switched on with use_vitals=True."""
    t0 = time.time()
    df, results, vitals, classes, Y, extra, counts = prepare(backend)
    backend_used = results[0].backend if results else "lexicon"
    vocab = list(S.VOCABULARY)
    X = build_X(results, vitals, vocab, extra, use_vitals=use_vitals)
    print(f"stays={len(df)} classes={len(classes)} features={X.shape[1]} (symptoms {len(vocab)} + NER extras "
          f"{len(extra)}{f' + vitals {len(VITALS)}' if use_vitals else ''}) ner={backend_used}")

    report = {"n_stays": int(len(df)), "n_patients": int(df["subject_id"].nunique()),
              "ner_backend": backend_used, "classes": classes,
              "class_counts": {c: int(counts[c]) for c in classes},
              "dropped_rare_classes": {c: int(n) for c, n in counts.items() if c not in classes},
              "stays_without_target_meds": int((Y.sum(1) == 0).sum()),
              "n_features": int(X.shape[1]), "symptom_vocab": len(vocab), "ner_extra_features": extra,
              "use_vitals": use_vitals,
              "stays_with_no_symptom_found": int(sum(1 for r in results if not r.symptoms))}

    if evaluate:
        groups = df["subject_id"].to_numpy()
        cv = cross_validate(X, Y, groups, n_repeats=n_repeats)
        X_alt = build_X(results, vitals, vocab, extra, use_vitals=not use_vitals)
        ablation = cross_validate(X_alt, Y, groups, kinds=("ensemble",), n_repeats=n_repeats)
        report["cv_scheme"] = f"5-fold GroupKFold by patient, {n_repeats} repeat(s)"
        oof = cv["ensemble"].pop("_oof")
        for k in ("rf", "svm", "gb"):
            cv[k].pop("_oof")
        ablation["ensemble"].pop("_oof")
        report["cv"] = cv
        report["cv_alternative"] = {"label": "symptoms only" if use_vitals else "symptoms + triage vitals",
                                    "ensemble": ablation["ensemble"]}
        report["per_class_auc"] = {c: float(roc_auc_score(Y[:, j], oof[:, j])) for j, c in enumerate(classes)
                                   if 0 < Y[:, j].sum() < len(Y)}
        _plots(report)

    model = make_model("ensemble").fit(X, Y)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    artifact = {"model": model, "classes": classes, "vocab": vocab, "extra": extra, "vitals": VITALS,
                "use_vitals": use_vitals, "class_auc": report.get("per_class_auc"),
                "ner_backend": backend_used, "trained_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "report": {k: v for k, v in report.items() if k not in ("cv",)}}
    joblib.dump(artifact, out_path)
    report["model_sha256"] = file_sha256(out_path)
    report["train_seconds"] = round(time.time() - t0, 1)
    REPORTS_DIR.mkdir(exist_ok=True)
    (REPORTS_DIR / "metrics.json").write_text(json.dumps(report, indent=2))
    (REPORTS_DIR / "metrics.md").write_text(metrics_markdown(report))
    return report


def metrics_markdown(rep: dict) -> str:
    lines = [f"# Model evaluation", "",
             f"- Data: MIMIC-IV-ED Demo v2.2, {rep['n_stays']} ED stays from {rep['n_patients']} patients",
             f"- NER backend: `{rep['ner_backend']}`",
             f"- Features: {rep['n_features']} ({rep['symptom_vocab']} symptom flags, "
             f"{len(rep['ner_extra_features'])} extra NER terms"
             f"{', 8 triage vitals' if rep.get('use_vitals') else ''})",
             f"- Targets: {len(rep['classes'])} medicine classes given in at least {MIN_POSITIVE_STAYS} stays; "
             f"{rep['stays_without_target_meds']} stays got none of them",
             f"- Stays where no symptom was found in the chief complaint: {rep['stays_with_no_symptom_found']}", ""]
    if "cv" in rep:
        lines += [f"## Cross-validation: {rep.get('cv_scheme', '')} (mean ± std)", "",
                  "Folds are split by patient, so no patient appears in both training and test data.", "",
                  "| Model | Macro ROC-AUC | Micro AP | Micro F1 @0.5 | Top-1 hit | Top-3 hit |",
                  "|---|---|---|---|---|---|"]
        names = {"rf": "Random Forest", "svm": "SVM (RBF)", "gb": "Gradient Boosting",
                 "ensemble": "**Soft-voting ensemble**", "prevalence_baseline": "Baseline: most common class"}
        for k in ("prevalence_baseline", "rf", "svm", "gb", "ensemble"):
            m = rep["cv"][k]
            lines.append(f"| {names[k]} | " + " | ".join(
                f"{m[x]['mean']:.3f} ± {m[x]['std']:.3f}" for x in
                ("macro_auc", "micro_ap", "micro_f1@0.5", "top1_hit", "top3_hit")) + " |")
        m = rep["cv_alternative"]["ensemble"]
        lines.append(f"| Ensemble, {rep['cv_alternative']['label']} | " + " | ".join(
            f"{m[x]['mean']:.3f} ± {m[x]['std']:.3f}" for x in
            ("macro_auc", "micro_ap", "micro_f1@0.5", "top1_hit", "top3_hit")) + " |")
        lines += ["", "Top-1 hit = the class ranked first was actually given (stays that got at least one class).",
                  "Top-3 hit = at least one of the three highest-ranked classes was given.", "",
                  "Classes whose out-of-fold AUC is below the policy's `min_class_auc` are never shown to users "
                  "(guardrail G2b).",
                  "", "## Per-class ROC-AUC (ensemble, out-of-fold)", "", "| Class | Stays | AUC |", "|---|---|---|"]
        for c, a in sorted(rep["per_class_auc"].items(), key=lambda kv: -kv[1]):
            lines.append(f"| {readable(c)} (`{c}`) | {rep['class_counts'][c]} | {a:.3f} |")
    return "\n".join(lines) + "\n"


def _plots(rep: dict) -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return
    REPORTS_DIR.mkdir(exist_ok=True)
    kinds = ["prevalence_baseline", "rf", "svm", "gb", "ensemble"]
    labels = ["Baseline", "RF", "SVM", "GB", "Ensemble"]
    fig, ax = plt.subplots(figsize=(7, 3.6))
    x = np.arange(len(kinds))
    for i, (metric, name) in enumerate([("macro_auc", "Macro ROC-AUC"), ("top1_hit", "Top-1 hit"),
                                        ("top3_hit", "Top-3 hit")]):
        vals = [rep["cv"][k][metric]["mean"] for k in kinds]
        errs = [rep["cv"][k][metric]["std"] for k in kinds]
        ax.bar(x + (i - 1) * 0.26, vals, 0.26, yerr=errs, label=name, capsize=2)
    ax.set_xticks(x, labels)
    ax.set_ylim(0, 1)
    ax.set_title(f"Cross-validated performance (MIMIC-IV-ED Demo, {rep['n_stays']} stays)")
    ax.legend(fontsize=8, loc="upper left")
    fig.tight_layout()
    fig.savefig(REPORTS_DIR / "model_comparison.png", dpi=150)
    plt.close(fig)

    items = sorted(rep["per_class_auc"].items(), key=lambda kv: kv[1])
    fig, ax = plt.subplots(figsize=(7, 0.32 * len(items) + 1))
    ax.barh([readable(c) for c, _ in items], [a for _, a in items])
    ax.axvline(0.5, color="grey", ls="--", lw=1)
    ax.set_xlim(0, 1)
    ax.set_title("Ensemble ROC-AUC per medicine class")
    fig.tight_layout()
    fig.savefig(REPORTS_DIR / "per_class_auc.png", dpi=150)
    plt.close(fig)


# ---------------------------------------------------------------- inference
class MedicinePredictor:
    def __init__(self, path: Path = MODEL_PATH):
        if not Path(path).exists():
            raise FileNotFoundError(f"{path} not found. Train first: python -m medgov train")
        self.path = Path(path)
        self.art = joblib.load(path)
        self.sha256 = file_sha256(path)
        self.classes = self.art["classes"]

    @property
    def ner_backend(self) -> str:
        return self.art["ner_backend"]

    def predict(self, text: str, vitals: dict | None = None) -> dict:
        res = S.extract(text, backend=self.art["ner_backend"])
        use_vitals = self.art.get("use_vitals", True)
        X = build_X([res], [vitals], self.art["vocab"], self.art["extra"], use_vitals=use_vitals)
        p = positive_proba(self.art["model"], X)[0]
        ranked = sorted(zip(self.classes, p.tolist()), key=lambda kv: -kv[1])
        auc = self.art.get("class_auc") or {}
        return {"symptoms": res.symptoms, "red_flags": res.red_flags, "nlp": res.as_dict(),
                "ranked": [{"class": c, "label": readable(c), "p": round(float(v), 3),
                            "validation_auc": round(auc[c], 3) if c in auc else None} for c, v in ranked],
                "vitals_used": ({k: v for k, v in (vitals or {}).items() if v is not None} if use_vitals else {}),
                "model_sha256": self.sha256, "ner_backend": res.backend}
