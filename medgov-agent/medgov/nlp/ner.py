"""Named entity recognition backends for symptom spans.

  biobert-hf     BioBERT fine-tuned for disease/symptom NER (Hugging Face transformers). Default.
  biobert-spacy  en_biobert_ner_symptom, a BioBERT symptom model packaged for spaCy 3.5 (optional,
                 needs Python 3.11). Trained on MACCROBAT + i2b2 for symptoms in clinical notes.
  lexicon        no neural model; only the dictionary matcher in symptoms.py is used.

Pick one with MEDGOV_NER=biobert-hf|biobert-spacy|lexicon|auto (default auto: spaCy model if
installed, else the transformers model, else lexicon). The backend used for training is saved in
the model file, and prediction uses the same one so the features line up.
"""
from __future__ import annotations

import logging
import os

log = logging.getLogger("medgov.ner")

HF_MODEL = os.environ.get("MEDGOV_NER_MODEL", "alvaroalon2/biobert_diseases_ner")
SPACY_MODEL = "en_biobert_ner_symptom"
MIN_SCORE = float(os.environ.get("MEDGOV_NER_MIN_SCORE", "0.5"))
_IGNORED_LABELS = {"O", "0", ""}      # this model's config names its outside label "0"


class LexiconBackend:
    name = "lexicon"

    def extract(self, texts):
        return [[] for _ in texts]


class HFBioBERTBackend:
    name = "biobert-hf"

    def __init__(self, model_id: str = HF_MODEL):
        from transformers import pipeline  # imported lazily, it is slow
        self.model_id = model_id
        self.pipe = pipeline("token-classification", model=model_id, aggregation_strategy="simple", device=-1)

    def extract(self, texts):
        out = []
        for t in texts:
            if not t.strip():
                out.append([])
                continue
            spans, seen = [], set()
            for r in self.pipe(t):
                label = str(r.get("entity_group", "")).upper()
                if label in _IGNORED_LABELS or float(r["score"]) < MIN_SCORE:
                    continue
                if r.get("start") is None:
                    continue
                # WordPiece can split a word across entity groups ("S" + "##yncope"), so a group may
                # start or end mid-word. Widen every span to whole words of the input text.
                s, e = int(r["start"]), int(r["end"])
                while s > 0 and t[s - 1].isalnum():
                    s -= 1
                while e < len(t) and t[e].isalnum():
                    e += 1
                if spans and spans[-1]["label"] == label and t[spans[-1]["end"]:s].strip() == "":
                    # "suicidal" + "ideation" tagged as two groups: one mention, so merge them
                    prev = spans[-1]
                    prev["end"], prev["text"] = e, t[prev["start"]:e].strip()
                    prev["score"] = round(min(prev["score"], float(r["score"])), 3)
                    continue
                text = t[s:e].strip()
                if len(text) > 1 and (s, e) not in seen:
                    seen.add((s, e))
                    spans.append({"text": text, "label": label, "score": round(float(r["score"]), 3),
                                  "start": s, "end": e})
            for sp in spans:
                sp.pop("start", None), sp.pop("end", None)
            out.append(spans)
        return out


class SpacySymptomBackend:
    name = "biobert-spacy"

    def __init__(self):
        import spacy
        self.nlp = spacy.load(SPACY_MODEL)

    def extract(self, texts):
        return [[{"text": e.text, "label": e.label_, "score": 1.0} for e in doc.ents if len(e.text) > 1]
                for doc in self.nlp.pipe([t or " " for t in texts])]


_CACHE: dict[str, object] = {}


def _make(name: str):
    if name == "lexicon":
        return LexiconBackend()
    if name == "biobert-hf":
        return HFBioBERTBackend()
    if name == "biobert-spacy":
        return SpacySymptomBackend()
    raise ValueError(f"unknown NER backend {name!r}")


def get_backend(name: str | None = None):
    name = name or os.environ.get("MEDGOV_NER", "auto")
    if name in _CACHE:
        return _CACHE[name]
    order = ["biobert-spacy", "biobert-hf", "lexicon"] if name == "auto" else [name, "lexicon"]
    last_err = None
    for cand in order:
        try:
            backend = _make(cand)
            _CACHE[name] = backend
            if cand != order[0] and name != "auto":
                log.warning("NER backend %s unavailable (%s); using %s", name, last_err, cand)
            return backend
        except Exception as e:  # missing package, no network for the first download, etc.
            last_err = e
            log.info("NER backend %s not available: %s", cand, e)
    raise RuntimeError(f"no NER backend available: {last_err}")


def available_backends() -> dict[str, str]:
    """For the status screen: which backends load on this machine."""
    out = {}
    for cand in ("biobert-hf", "biobert-spacy", "lexicon"):
        try:
            _CACHE.setdefault(cand, _make(cand))
            out[cand] = "ok"
        except Exception as e:
            out[cand] = f"unavailable: {type(e).__name__}"
    return out
