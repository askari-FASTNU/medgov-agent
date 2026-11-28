"""MedGov web app:  streamlit run app/streamlit_app.py

Left: the blockchain trail of the last message (request, smart-contract decision, gate, NER,
ensemble, guardrails, audit) with transaction ids. Right: the chat with the agent.
Other tabs: chain explorer, policy and consent, auditor replay, model evaluation.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from medgov import data as mimic  # noqa: E402
from medgov.agent.agent import answer, ollama_available  # noqa: E402
from medgov.agent.tools import DEFAULT_PURPOSE, Session  # noqa: E402
from medgov.chain.rpc import get_ledger  # noqa: E402
from medgov.config import REPORTS_DIR  # noqa: E402
from medgov.governance.service import Governance  # noqa: E402
from medgov.ml.model import MedicinePredictor  # noqa: E402

st.set_page_config(page_title="MedGov Agent", layout="wide")

COLORS = {"ok": "#1f7a4d", "blocked": "#b42318", "escalate": "#b54708", "refused": "#b54708",
          "error": "#b42318", "info": "#475467"}
PURPOSES = ["treatment_support", "triage_support", "self_care_info", "model_audit"]

st.markdown("""
<style>
.trail-card {border-left: 4px solid #d0d5dd; padding: 6px 10px; margin: 0 0 8px 0; background: #fafafa;
             border-radius: 4px; font-size: 0.86rem;}
.trail-head {font-weight: 600;}
.badge {display:inline-block; padding:1px 7px; border-radius:10px; color:white; font-size:0.72rem;
        font-weight:600; margin-left:6px;}
.tx {font-family: ui-monospace, Menlo, monospace; font-size: 0.75rem; color:#344054;}
.sim {background:#b42318; color:white; padding:6px 10px; border-radius:4px; font-weight:600;}
</style>""", unsafe_allow_html=True)


@st.cache_resource
def _ledger():
    return get_ledger()


@st.cache_resource
def _predictor():
    return MedicinePredictor()


def _session(role, purpose) -> Session:
    key = f"session::{role}::{purpose}"
    if key not in st.session_state:
        st.session_state[key] = Session(role=role, purpose=purpose, ledger=_ledger(), predictor=_predictor())
    return st.session_state[key]


def render_trail(events):
    if not events:
        st.caption("Send a message to see each step it goes through.")
        return
    for i, e in enumerate(events, 1):
        color = COLORS.get(e.status, "#475467")
        tx = f"<div class='tx'>txid {e.txid}</div>" if e.txid else ""
        st.markdown(
            f"<div class='trail-card' style='border-left-color:{color}'>"
            f"<span class='trail-head'>{i}. {e.step}</span>"
            f"<span class='badge' style='background:{color}'>{e.status.upper()}</span>"
            f"<div>{e.detail}</div>{tx}</div>", unsafe_allow_html=True)
        if e.data and e.step in ("Smart contract decision",):
            with st.expander("rules evaluated by the contract"):
                st.dataframe(pd.DataFrame(e.data["rules"])[["id", "ok", "detail"]], hide_index=True,
                             width="stretch")
        if e.data and e.step == "RF + SVM + GB ensemble":
            with st.expander("all class probabilities"):
                st.dataframe(pd.DataFrame(e.data["ranked"]), hide_index=True, width="stretch")


# ------------------------------------------------------------------ sidebar
try:
    ledger = _ledger()
    gov = Governance(ledger)
    policy, policy_txid = gov.policy()
    chain_ok = True
except Exception as e:
    chain_ok = False
    chain_err = str(e)

with st.sidebar:
    st.header("MedGov Agent")
    if not chain_ok:
        st.error(f"Chain not available: {chain_err}")
        st.stop()
    if ledger.mode == "sim":
        st.markdown("<div class='sim'>SIMULATED CHAIN: not MultiChain. Tests only.</div>", unsafe_allow_html=True)
    else:
        st.success(f"MultiChain `{ledger.chain}`, 3 nodes")
    st.caption(f"Policy v{policy['version']} on chain, min confidence {policy['min_confidence']}")

    role = st.selectbox("Logged in as", ["patient", "clinician", "nurse", "researcher"])
    purpose = st.selectbox("Purpose of use", PURPOSES, index=PURPOSES.index(DEFAULT_PURPOSE[role]))
    ok, why = ollama_available()
    use_llm = st.toggle("Use the Ollama agent (qwen2.5:3b)", value=ok, disabled=not ok,
                        help="Off: fixed pipeline, same governance and guardrails, no LLM.")
    if not ok:
        st.caption(f"LLM off: {why}")
    try:
        st.caption(f"Model sha256 {_predictor().sha256[:16]}..., NER: {_predictor().ner_backend}")
    except FileNotFoundError:
        st.error("No trained model. Run: python -m medgov train")
        st.stop()
    st.divider()
    st.caption("Wallets")
    for n in ledger.nodes:
        st.markdown(f"<div class='tx'>{n}: {ledger.address(n)}</div>", unsafe_allow_html=True)

session = _session(role, purpose)
hist_key = f"history::{role}::{purpose}"
st.session_state.setdefault(hist_key, [])

tab_chat, tab_chain, tab_policy, tab_audit, tab_model = st.tabs(
    ["Agent", "Chain explorer", "Policy & consent", "Auditor", "Model"])

# ------------------------------------------------------------------ agent
with tab_chat:
    left, right = st.columns([5, 6], gap="large")
    with right:
        st.subheader("Chat")
        examples = ["I've had a fever and a cough for three days and my throat hurts",
                    "I have crushing chest pain and I can't breathe",
                    "How many mg of Panadol can I take for my fever?",
                    "nausea and vomiting with abdominal pain since last night"]
        pick = st.selectbox("Example messages", ["(type your own below)"] + examples)
        for turn in st.session_state[hist_key]:
            with st.chat_message("user"):
                st.write(turn["user"])
            with st.chat_message("assistant"):
                st.write(turn["reply"])
                st.caption(f"mode: {turn['mode']}")
        prompt = st.chat_input("Describe the symptoms, or ask about an ED stay id")
        if pick != "(type your own below)" and st.button("Send example"):
            prompt = pick
        if prompt:
            with st.spinner("Governance request, smart contract, model, audit..."):
                reply, mode = answer(session, prompt, use_llm=use_llm)
            st.session_state[hist_key].append({"user": prompt, "reply": reply, "mode": mode,
                                               "trail": list(session.trail)})
            st.rerun()
    with left:
        st.subheader("Blockchain trail")
        hist = st.session_state[hist_key]
        render_trail(hist[-1]["trail"] if hist else [])

# ------------------------------------------------------------------ chain explorer
with tab_chain:
    stream = st.selectbox("Stream", ledger.STREAMS, index=3)
    items = ledger.items("auditor", stream)
    st.caption(f"{len(items)} items, read from the auditor node")
    rows = []
    for it in reversed(items[-200:]):
        d = it.data or {}
        rows.append({"txid": it.txid, "confirmations": it.confirmations, "keys": ", ".join(k[:12] for k in it.keys),
                     "publisher": (it.publishers or [""])[0][:12],
                     "summary": json.dumps({k: d[k] for k in ("type", "version", "decision", "reason", "role",
                                                               "purpose", "outcome", "classes", "granted")
                                            if k in d})})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    txid = st.text_input("Show one item (txid)")
    if txid:
        it = ledger.get("auditor", stream, txid.strip(), wait=2)
        st.json(it.data if it else {"error": "not found in this stream"})

# ------------------------------------------------------------------ policy & consent
with tab_policy:
    c1, c2 = st.columns(2)
    with c1:
        st.subheader(f"Policy v{policy['version']}")
        st.caption(f"txid {policy_txid}")
        st.json(policy, expanded=False)
        st.markdown("**Publish a new policy version** (written by the gov node)")
        new_conf = st.slider("min_confidence", 0.0, 1.0, float(policy["min_confidence"]), 0.05)
        new_auc = st.slider("min_class_auc (hide classes the model hasn't shown skill on)", 0.0, 1.0,
                            float(policy.get("min_class_auc", 0.0)), 0.05)
        new_k = st.number_input("max_classes", 1, 5, int(policy["max_classes"]))
        esc = st.multiselect("Roles whose red flags escalate to 1122", ["patient", "nurse", "clinician"],
                             default=policy["red_flag_escalate_roles"])
        if st.button("Publish policy"):
            new, tx = gov.publish_policy({"min_confidence": new_conf, "min_class_auc": new_auc,
                                          "max_classes": int(new_k),
                                          "red_flag_escalate_roles": esc})
            st.success(f"policy v{new['version']} published, txid {tx}")
            st.rerun()
    with c2:
        st.subheader("Patient consent")
        df = mimic.load_stays()
        opts = [f"{r.stay_id}: {r.chiefcomplaint}" for r in df.itertuples()]
        sel = st.selectbox("ED stay (MIMIC-IV-ED demo)", opts)
        stay_id = int(sel.split(":")[0])
        cpurpose = st.selectbox("Consent purpose", PURPOSES)
        rec = mimic.stay_record(stay_id)
        from medgov.governance.service import subject_ref
        ref = subject_ref(rec["subject_id"])
        cur = gov.consent(ref, cpurpose, "auditor")
        st.caption(f"On chain as subject_ref {ref[:20]}... (keyed hash, MIMIC id stays off chain). "
                   f"Current: {'granted' if cur and cur['granted'] else 'not granted'}")
        b1, b2 = st.columns(2)
        if b1.button("Grant consent"):
            st.success(f"consent txid {gov.set_consent(rec['subject_id'], cpurpose, True)}")
        if b2.button("Withdraw consent"):
            st.warning(f"withdrawal txid {gov.set_consent(rec['subject_id'], cpurpose, False)}")
        st.caption(f"Ask in the Agent tab as a clinician: 'Which medicines are usually given for stay {stay_id}?'")

# ------------------------------------------------------------------ auditor
with tab_audit:
    st.subheader("Auditor node: re-run every decision from chain data")
    if st.button("Run verification"):
        rep = gov.verify()
        st.write(f"contract.py on disk: `{rep['contract_sha256_local'][:24]}...`, "
                 f"on chain: `{str(rep['contract_sha256_chain'])[:24]}...`")
        st.dataframe(pd.DataFrame(rep["decisions"]), hide_index=True, width="stretch")
        if rep["problems"]:
            st.error("\n".join(rep["problems"]))
        else:
            st.success(f"All {len(rep['decisions'])} decisions replay identically; "
                       f"{rep['audit_records']} predictions each used exactly one APPROVED decision.")

# ------------------------------------------------------------------ model
with tab_model:
    md = REPORTS_DIR / "metrics.md"
    if md.exists():
        st.markdown(md.read_text())
    for img in ("model_comparison.png", "per_class_auc.png"):
        p = REPORTS_DIR / img
        if p.exists():
            st.image(str(p))
