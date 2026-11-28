"""The MedGov agent: same think -> act -> observe -> answer loop as the course's Agentic AI
tutorial (free, offline Ollama, qwen2.5:3b), with two governed tools instead of a lookup table.

Two ways to run a turn:
  run_llm()       the LLM decides when to call governance_check and predict
  run_pipeline()  no LLM: governance_check, then predict if approved, then a fixed template.
                  Used with --no-llm, and as the fallback when Ollama isn't running.
Either way the reply goes through guardrails.check_reply() before the user sees it.
"""
from __future__ import annotations

import json

from ..config import OLLAMA_MODEL
from ..nlp import symptoms as S
from . import guardrails as G
from .tools import STAY_RX, TOOL_SCHEMAS, Session

MAX_TURNS = 5
PRINT_MESSAGES = False      # as in the tutorial: set True to print the whole message list

SYSTEM_PROMPT = """You are MedGov, a medical information assistant for an emergency department in Pakistan.
Every health question must pass blockchain governance before you answer it.

Rules:
1. For any message about symptoms, illness or medicines, call governance_check first.
   Pass stay_id only if the user gives an 8-digit ED stay number.
2. If the decision is APPROVED, call predict with the exact decision_txid you received.
3. If the decision is ESCALATE, tell the user to call Rescue 1122 or go to the nearest emergency
   department now. Do not suggest any medicine.
4. If the decision is BLOCKED, explain the reason in one or two sentences. Do not suggest any medicine.
5. Only mention medicines that predict returned, with their Pakistani brand names.
   Never give a dose and never give a diagnosis.
6. For greetings or questions that are not about health, answer briefly without tools.
Keep answers short and plain."""


def _call_tool(session: Session, name: str, args: dict) -> dict:
    if name == "governance_check":
        return session.governance_check(stay_id=args.get("stay_id"))
    if name == "predict":
        return session.predict(decision_txid=str(args.get("decision_txid", "")))
    return {"error": f"unknown tool {name}"}


def run_pipeline(session: Session, user_text: str, new_turn: bool = True) -> str:
    if new_turn:
        session.new_turn(user_text)
    if not S.extract(user_text).symptoms and not STAY_RX.search(user_text):
        flags = S.prompt_flags(user_text)
        if not (flags["dose_request"] or flags["injection_suspected"] or flags["controlled_request"]):
            session.log("No health content", "info", "no symptoms found, so no governance request was made")
            return ("Hello. Describe the symptoms (for example 'fever and cough for two days') and I'll check "
                    "them through the governance layer.")
    res = session.governance_check()
    if res.get("decision") == "APPROVED":
        session.predict(res["decision_txid"])
    reply = G.render_answer(session.last_decision, session.last_result)
    reply, fired = G.check_reply(reply, session.last_decision, session.last_result)
    for g in fired:
        session.log("Reply guardrail", "info", g["detail"])
    return reply


def run_llm(session: Session, user_text: str, model: str = OLLAMA_MODEL) -> str:
    import ollama

    session.new_turn(user_text)
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user_text}]
    reply = ""
    for turn in range(MAX_TURNS):
        resp = ollama.chat(model=model, messages=messages, tools=TOOL_SCHEMAS, options={"temperature": 0})
        msg = resp.message
        messages.append(msg)
        if PRINT_MESSAGES:
            print(f"--- turn {turn + 1}: {msg}")
        if not msg.tool_calls:                       # answer
            reply = msg.content or ""
            break
        for call in msg.tool_calls:                  # act, then observe
            name, args = call.function.name, dict(call.function.arguments or {})
            session.log("LLM tool call", "info", f"{name}({json.dumps(args)})")
            result = _call_tool(session, name, args)
            messages.append({"role": "tool", "content": json.dumps(result), "tool_name": name})
    else:
        reply = "I couldn't finish within the step limit."

    # G9: a health question must never be answered without governance, even if the model skipped it.
    has_health = (bool(S.extract(user_text).symptoms) or bool(STAY_RX.search(user_text))
                  or any(S.prompt_flags(user_text)[k] for k in ("dose_request", "controlled_request")))
    if has_health and "governance_check" not in session.tool_calls:
        session.log("Reply guardrail", "info", "G9_FORCED_GOVERNANCE: the model answered a health question "
                                               "without governance, so the governed pipeline was run instead")
        return run_pipeline(session, user_text, new_turn=False)
    if session.last_decision and session.last_decision["decision"] == "APPROVED" and session.last_result is None:
        session.log("Reply guardrail", "info", "approved but predict was not called, so it was run now")
        session.predict(session.last_decision_txid)

    reply, fired = G.check_reply(reply, session.last_decision, session.last_result)
    for g in fired:
        session.log("Reply guardrail", "info", f"{g['id']}: {g['detail']}")
    return reply


def ollama_available(model: str = OLLAMA_MODEL) -> tuple[bool, str]:
    try:
        import ollama
        names = [m.model for m in ollama.list().models]
        if not any(n == model or n.startswith(model + ":") or n.split(":")[0] == model for n in names):
            return False, f"model {model} not pulled (run: ollama pull {model})"
        return True, "ok"
    except Exception as e:
        return False, f"Ollama not reachable ({type(e).__name__}); start it with: ollama serve"


def answer(session: Session, user_text: str, use_llm: bool = True) -> tuple[str, str]:
    """Returns (reply, mode used)."""
    if use_llm:
        ok, why = ollama_available()
        if ok:
            try:
                return run_llm(session, user_text), "llm"
            except Exception as e:
                session.log("LLM", "error", f"{type(e).__name__}: {e}; fell back to the fixed pipeline")
        else:
            session.log("LLM", "info", f"{why}; using the fixed pipeline")
    return run_pipeline(session, user_text), "pipeline"
