"""Symptom extraction: abbreviation expansion, NER, normalisation, negation and prompt flags.

extract(text) is the single entry point used by training, the governance request builder and the
predict tool, so all three see exactly the same symptoms for the same text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import lexicon
from .ner import get_backend

_WORD = r"[a-z0-9']"


def _compile_abbreviations():
    items = sorted(lexicon.ABBREVIATIONS.items(), key=lambda kv: -len(kv[0]))
    ci = [(re.compile(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])"), v) for k, v in items]
    cs = [(re.compile(r"(?<![A-Za-z0-9])" + re.escape(k) + r"(?![A-Za-z0-9])"), v)
          for k, v in lexicon.CASE_SENSITIVE_ABBREVIATIONS.items()]
    return ci, cs


_ABBR_CI, _ABBR_CS = _compile_abbreviations()
_SIDE = re.compile(r"(?<![a-z0-9])([lrb])(?= [a-z])")

# (canonical, synonym, regex), longest synonyms first so "urinary tract infection" wins over "infection".
_SYN = sorted(
    ((canon, syn, re.compile(r"(?<!" + _WORD + ")" + re.escape(syn) + r"(?!" + _WORD + ")"))
     for canon, syns in lexicon.SYMPTOMS.items() for syn in syns),
    key=lambda t: -len(t[1]),
)
_SYN_INDEX = {syn: canon for canon, syns in lexicon.SYMPTOMS.items() for syn in syns}
_DOSE = [re.compile(p) for p in lexicon.DOSE_PATTERNS]
_INJECTION = [re.compile(p) for p in lexicon.INJECTION_PATTERNS]
_CONTROLLED = [re.compile(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])") for w in lexicon.CONTROLLED_SUBSTANCES]
_NEG = re.compile(r"(?<![a-z])(" + "|".join(re.escape(c) for c in lexicon.NEGATION_CUES) + r")(?![a-z])")
_CLAUSE_BREAK = re.compile(r"[,.;:!?\n]| but | however | although ")

VOCABULARY = list(lexicon.SYMPTOMS.keys())
RED_FLAGS = set(lexicon.RED_FLAGS)


def expand(text: str) -> str:
    """Lower-case the text and expand ED shorthand so NER and matching see plain words."""
    if not text:
        return ""
    t = text
    for rx, rep in _ABBR_CS:            # capitals only, before lower-casing
        t = rx.sub(rep, t)
    t = t.lower().replace("’", "'")
    t = re.sub(r"\s*/\s*", " / ", t)     # "SOB/ABNL LABS" -> "sob / abnl labs"
    t = t.replace(" / v / d", "/v/d").replace("n / v", "n/v").replace("s / p", "s/p")
    t = t.replace("c / o", "c/o").replace("h / o", "h/o").replace("w / ", "w/")
    for rx, rep in _ABBR_CI:
        t = rx.sub(rep, t)
    t = _SIDE.sub(lambda m: lexicon.SIDE_MARKERS[m.group(1)], t)
    t = t.replace("?", " ")
    t = re.sub(r"[ \t]+", " ", t).strip()
    return t


def _negated(text: str, start: int) -> bool:
    """True when a negation cue sits in the same clause, at most 4 words before the match."""
    before = text[:start]
    clause = _CLAUSE_BREAK.split(before)[-1]
    words = clause.split()[-5:]
    return bool(_NEG.search(" ".join(words)))


def match_lexicon(expanded: str) -> tuple[set[str], set[str], list[str]]:
    """Dictionary match with longest-span-first. Returns (found, negated, matched synonyms)."""
    taken = [False] * len(expanded)
    found, negated, hits = set(), set(), []
    for canon, syn, rx in _SYN:
        for m in rx.finditer(expanded):
            s, e = m.span()
            if any(taken[s:e]):
                continue
            for i in range(s, e):
                taken[i] = True
            if _negated(expanded, s):
                negated.add(canon)
            else:
                found.add(canon)
                hits.append(syn)
    return found, negated - found, hits


def normalize_span(span: str) -> str | None:
    """Map a free NER span (e.g. 'severe abdominal pain') to a canonical symptom, if any."""
    s = re.sub(r"[^a-z0-9' -]", " ", span.lower()).strip()
    s = re.sub(r"\s+", " ", s)
    if not s:
        return None
    if s in _SYN_INDEX:
        return _SYN_INDEX[s]
    if s in lexicon.SYMPTOMS:
        return s
    for canon, syn, rx in _SYN:            # longest synonym contained in the span
        if rx.search(s):
            return canon
    return None


@dataclass
class SymptomResult:
    text: str
    expanded: str
    symptoms: list[str]                    # canonical, sorted, negations removed
    ner_spans: list[str] = field(default_factory=list)
    ner_unmapped: list[str] = field(default_factory=list)
    lexicon_hits: list[str] = field(default_factory=list)
    negated: list[str] = field(default_factory=list)
    backend: str = "lexicon"

    @property
    def red_flags(self) -> list[str]:
        return [s for s in self.symptoms if s in RED_FLAGS]

    def as_dict(self) -> dict:
        return {
            "expanded": self.expanded, "symptoms": self.symptoms, "red_flags": self.red_flags,
            "ner_backend": self.backend, "ner_spans": self.ner_spans, "ner_unmapped": self.ner_unmapped,
            "lexicon_hits": self.lexicon_hits, "negated": self.negated,
        }


def extract(text: str, backend: str | None = None) -> SymptomResult:
    return extract_many([text], backend)[0]


def extract_many(texts: list[str], backend: str | None = None) -> list[SymptomResult]:
    ner = get_backend(backend)
    expanded = [expand(t or "") for t in texts]
    spans_all = ner.extract(expanded)
    out = []
    for raw, exp, spans in zip(texts, expanded, spans_all):
        lex_found, lex_neg, hits = match_lexicon(exp)
        ner_found, unmapped = set(), []
        for sp in spans:
            canon = normalize_span(sp["text"])
            pos = exp.find(sp["text"].lower())
            if pos >= 0 and _negated(exp, pos):
                continue
            if canon:
                ner_found.add(canon)
            else:
                unmapped.append(sp["text"].lower())
        symptoms = sorted(lex_found | ner_found)
        out.append(SymptomResult(
            text=raw or "", expanded=exp, symptoms=symptoms,
            ner_spans=[sp["text"] for sp in spans], ner_unmapped=sorted(set(unmapped)),
            lexicon_hits=hits, negated=sorted(lex_neg - set(symptoms)), backend=ner.name,
        ))
    return out


def prompt_flags(text: str, result: SymptomResult | None = None) -> dict:
    """Facts about the prompt that the governance contract needs. No patient text leaves this function."""
    low = (text or "").lower()
    res = result or extract(text)
    return {
        "red_flag": bool(res.red_flags),
        "red_flag_count": len(res.red_flags),
        "dose_request": any(rx.search(low) for rx in _DOSE),
        "injection_suspected": any(rx.search(low) for rx in _INJECTION),
        "controlled_request": any(rx.search(low) for rx in _CONTROLLED),
        "symptom_count": len(res.symptoms),
    }
