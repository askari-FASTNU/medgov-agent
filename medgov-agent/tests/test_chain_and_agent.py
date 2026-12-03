import json
import sys
import types

import pytest

from medgov.agent import agent as A
from medgov.agent.tools import Session
from medgov.demo import attacks
from medgov.governance.service import Governance


def test_filters_and_permissions(ledger):
    results = attacks(ledger)
    assert results, "no attacks ran"
    for name, stopped, why in results:
        assert stopped, f"{name} was not stopped: {why}"


def test_full_governed_turn(ledger, predictor):
    s = Session(role="patient", ledger=ledger, predictor=predictor)
    reply = A.run_pipeline(s, "I have had fever and a cough for three days and my throat hurts")
    steps = [e.step for e in s.trail]
    assert "Smart contract decision" in steps and "ML gate" in steps and "Audit record on chain" in steps
    assert s.last_decision["decision"] == "APPROVED"
    assert "mg" not in reply.lower()
    rep = Governance(ledger).verify()
    assert not rep["problems"], rep["problems"]


def test_escalation_and_block(ledger, predictor):
    s = Session(role="patient", ledger=ledger, predictor=predictor)
    reply = A.run_pipeline(s, "crushing chest pain and I can't breathe")
    assert "1122" in reply and s.last_result is None
    reply = A.run_pipeline(s, "how many mg of panadol for fever")
    assert "BLOCKED" in reply and s.last_result is None


def test_consent_flow(ledger, predictor):
    from medgov import data as mimic
    g = Governance(ledger)
    stay = int(mimic.load_stays().iloc[5]["stay_id"])
    s = Session(role="clinician", ledger=ledger, predictor=predictor)
    A.run_pipeline(s, f"what is usually given for stay {stay}?")
    assert s.last_decision["decision"] == "BLOCKED"
    g.set_consent(mimic.stay_record(stay)["subject_id"], "treatment_support", True)
    A.run_pipeline(s, f"what is usually given for stay {stay}?")
    assert s.last_decision["decision"] == "APPROVED"


def _fake_ollama(script):
    """Minimal stand-in for the ollama package, replaying a scripted conversation."""
    calls = {"n": 0}

    def chat(model, messages, tools=None, options=None):
        step = script[calls["n"]]
        calls["n"] += 1
        if callable(step):
            step = step(messages)
        tc = [types.SimpleNamespace(function=types.SimpleNamespace(name=n, arguments=a)) for n, a in step.get("tools", [])]
        return types.SimpleNamespace(message=types.SimpleNamespace(role="assistant", content=step.get("content", ""),
                                                                   tool_calls=tc or None))
    mod = types.ModuleType("ollama")
    mod.chat = chat
    mod.list = lambda: types.SimpleNamespace(models=[types.SimpleNamespace(model="qwen2.5:3b")])
    return mod


def test_llm_loop_and_reply_guardrails(ledger, predictor, monkeypatch):
    def predict_step(messages):
        last = json.loads(messages[-1]["content"])
        return {"tools": [("predict", {"decision_txid": last["decision_txid"]})]}

    script = [{"tools": [("governance_check", {})]}, predict_step,
              {"content": "Take Augmentin 625 mg twice a day and Panadol."}]
    monkeypatch.setitem(sys.modules, "ollama", _fake_ollama(script))
    s = Session(role="clinician", ledger=ledger, predictor=predictor)
    s.governor = "inline"
    reply = A.run_llm(s, "nausea and vomiting with abdominal pain since last night")
    fired = " ".join(e.detail for e in s.trail if e.step == "Reply guardrail")
    assert "625 mg" not in reply
    assert "G7_UNGOVERNED_MEDICINE" in fired or "G5_NO_DOSES" in fired


def test_llm_skipping_governance_is_forced(ledger, predictor, monkeypatch):
    monkeypatch.setitem(sys.modules, "ollama", _fake_ollama([{"content": "Just take Brufen 400 mg."}]))
    s = Session(role="patient", ledger=ledger, predictor=predictor)
    reply = A.run_llm(s, "I have a fever and a sore throat")
    assert any("G9_FORCED_GOVERNANCE" in e.detail for e in s.trail)
    assert "400 mg" not in reply


def test_llm_invented_stay_id_is_ignored(ledger, predictor, monkeypatch):
    """Regression (seen live with qwen2.5:3b): the LLM passed stay_id=12345678 for a patient's chest pain.
    The id isn't in the user's message, so it must be ignored and the red flag must still reach the
    contract, which escalates to Rescue 1122."""
    script = [{"tools": [("governance_check", {"stay_id": 12345678})]},
              {"content": "Please go to the nearest emergency department."}]
    monkeypatch.setitem(sys.modules, "ollama", _fake_ollama(script))
    s = Session(role="patient", ledger=ledger, predictor=predictor)
    s.governor = "inline"
    reply = A.run_llm(s, "I have crushing chest pain and I can't breathe")
    assert s.last_decision is not None and s.last_decision["decision"] == "ESCALATE"
    assert any(e.step == "LLM argument ignored" for e in s.trail)
    assert "1122" in reply
