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
from medgov.chain.rpc import RPCError, get_ledger  # noqa: E402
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

tab_chat, tab_chain, tab_policy, tab_audit, tab_model, tab_ref, tab_drap = st.tabs(
    ["Agent", "Chain explorer", "Policy & consent", "Auditor", "Model", "Referral governance (exam)",
     "DRAP drug verification (use case 2)"])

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
    existing = {x["name"] for x in ledger.call("auditor", "liststreams")}
    stream = st.selectbox("Stream", [x for x in ledger.STREAMS if x in existing], index=3)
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


# ------------------------------------------------------------------ exam use case: referral governance
with tab_ref:
    from medgov.referral.agents import SchedulingAgent, SpecialistAgent, TriageAgent
    from medgov.referral.gateway import Referral

    st.subheader("Triage -> Specialist -> Scheduling, through the blockchain governance gateway")
    st.caption("Agents never message each other directly. The sender publishes a signed envelope (field names "
               "and hashes only); the gateway checks identity, authorisation and each field against the on-chain "
               "registry and access policy, delivers only permitted fields encrypted to the recipient, and writes "
               "the audit record on chain.")
    ref = Referral(ledger)
    if "ref_ready" not in st.session_state:
        with st.spinner("Setting up the referral streams, filters, registry and access policy..."):
            ref.setup(log=lambda m: None)
        st.session_state.ref_ready = True
    reg = ref.registry()
    rpol, rptx = ref.policy()
    c1, c2 = st.columns([3, 2])
    with c1:
        st.markdown("**Agent registry (on chain)**")
        st.dataframe(pd.DataFrame([{"agent": k, "role": e["role"], "status": e["status"], "version": e["version"],
                                    "provider": e["provider"], "address": e["address"]} for k, e in reg.items()]),
                     hide_index=True, width="stretch")
    with c2:
        st.markdown(f"**Access policy v{rpol['version']}** (on_violation = `{rpol['on_violation']}`)")
        for role, tasks in rpol["fields"].items():
            for task, fields in tasks.items():
                st.caption(f"{role} / {task}: {', '.join(fields)}")
        b1, b2, b3 = st.columns(3)
        if b1.button("Policy: redact" if rpol["on_violation"] == "block" else "Policy: block"):
            ref.publish_policy({"on_violation": "redact" if rpol["on_violation"] == "block" else "block"})
            st.rerun()
        sched_status = reg["scheduling_agent"]["status"]
        if b2.button("Reinstate Scheduling" if sched_status == "revoked" else "Revoke Scheduling"):
            ref.set_status("scheduling_agent", "active" if sched_status == "revoked" else "revoked")
            st.rerun()
        if b3.button("Auditor replay"):
            rep = ref.verify()
            st.session_state.ref_verify = rep

    st.divider()
    cc1, cc2, cc3 = st.columns([2, 2, 1])
    stays = mimic.load_stays()
    sel = cc1.selectbox("Patient (MIMIC-IV-ED stay)", [f"{r.stay_id}: {r.chiefcomplaint}" for r in stays.itertuples()],
                        index=int(stays.index[stays.stay_id == 30683757][0]) if (stays.stay_id == 30683757).any() else 0)
    overshare = cc2.checkbox("Specialist attaches its full assessment (diagnosis + medication history)")
    impersonate = cc2.checkbox("Impersonation: Triage agent's key signs the Specialist's message")
    if cc3.button("Run referral", type="primary"):
        tri, spe, sch = TriageAgent(), SpecialistAgent(), SchedulingAgent()
        case = tri.intake(int(sel.split(":")[0]))
        s0 = ref.send(tri.agent_id, spe.agent_id, "specialist_review", case)
        r0 = ref.process(s0["envelope_txid"])
        got0 = ref.read_inbox(spe.agent_id)
        assessment = spe.review(got0[-1]["content"]) if got0 else None
        r1, got1, conf = None, [], None
        if assessment:
            s1 = ref.send(spe.agent_id, sch.agent_id, "book_appointment",
                          spe.booking_message(assessment, include_full_assessment=overshare),
                          publish_as=tri.agent_id if impersonate else None)
            r1 = ref.process(s1["envelope_txid"])
            r1["sent"] = spe.booking_message(assessment, include_full_assessment=overshare)
            got1 = ref.read_inbox(sch.agent_id)
            conf = sch.book(got1[-1])["confirmation"] if got1 else None
        st.session_state.ref_last = {"r0": r0, "case_fields": sorted(case), "r1": r1,
                                     "received": got1[-1]["content"] if got1 else None, "confirmation": conf}

    last = st.session_state.get("ref_last")
    if last:
        r0, r1 = last["r0"], last["r1"]
        st.markdown(f"**1. Triage -> Specialist** ({r0['decision']['decision']}): fields "
                    f"{', '.join(last['case_fields'])}. Audit txid `{r0['audit_txid']}`")
        if r1:
            d = r1["decision"]
            k1, k2, k3 = st.columns(3)
            with k1:
                st.markdown("**2. Specialist sends**")
                st.json(r1["sent"], expanded=True)
                st.caption(f"Envelope on chain: `{r1['audit']['msg_txid']}` signed by `{r1['publisher']}`")
            with k2:
                colour = {"DELIVERED": "green", "DELIVERED_REDACTED": "orange", "BLOCKED": "red"}[d["decision"]]
                st.markdown(f"**Gateway decision:** :{colour}[{d['decision']}]  \n{d['reason']} "
                            f"(access policy v{r1['policy_version']})")
                for rr in d["rules"]:
                    st.markdown(f"{'✅' if rr['ok'] else '❌'} **{rr['id']}** {rr['name']}: {rr['detail']}")
            with k3:
                st.markdown("**3. Scheduling receives**")
                st.json(last["received"] or {"nothing": "message not delivered"}, expanded=True)
                if last["confirmation"]:
                    st.success("Patient sees: " + last["confirmation"])
            with st.expander("On-chain audit record (access_decisions)", expanded=False):
                st.json(r1["audit"])
    st.markdown("**Scheduling agent's conversation history** (everything it has ever been given)")
    hist = ref.history("scheduling_agent")
    st.caption(f"{len(hist)} messages; fields ever received: "
               f"{sorted({k for m in hist for k in m['content']}) or 'none'}")
    if st.session_state.get("ref_verify"):
        rep = st.session_state.ref_verify
        st.dataframe(pd.DataFrame(rep["decisions"]), hide_index=True, width="stretch")
        (st.error if rep["problems"] else st.success)(
            "; ".join(rep["problems"]) or f"All {len(rep['decisions'])} referral decisions replay identically.")


# ------------------------------------------------------------------ use case 2: DRAP drug verification
with tab_drap:
    from medgov.drap.demo import FICTITIOUS, TEXT as DRAP_TEXT
    from medgov.drap.service import Drap

    st.subheader("Use case 2: DRAP drug verification on the blockchain (same code, no retraining)")
    st.caption("1 patient gives symptoms → 2 BioBERT extracts them → 3 request forwarded to DRAP (salted hash only) "
               "→ 4 DRAP reduces the search space to registered products for the role, stored on chain before the "
               "model runs → 5 drug verification contract (hash on chain) → 6 same trained model → 7 contract "
               "verifies every product (C1-C3, D1-D5) → 8 verification record stored on chain.")
    drap = Drap(ledger, predictor=_predictor())
    if "drap_ready" not in st.session_state:
        with st.spinner("Setting up DRAP streams, filters, authority, contract and registry..."):
            drap.setup(log=lambda m: None)
        st.session_state.drap_ready = True
    auth, _ = drap.authority()
    dreg = drap.registry()
    d1, d2 = st.columns([3, 2])
    with d1:
        st.markdown(f"**DRAP registry on chain** ({len(dreg)} products, authority `{auth}`)")
        st.dataframe(pd.DataFrame([{"reg_no": e["reg_no"], "brand": e["brand"], "generic": e["generic"],
                                    "class": e["med_class"], "otc": e["otc"], "status": e["status"],
                                    "version": e["version"], "by DRAP": e["publisher"] == auth}
                                   for e in sorted(dreg.values(), key=lambda e: e["reg_no"])]),
                     hide_index=True, width="stretch", height=260)
    with d2:
        st.markdown("**DRAP actions** (published from the DRAP address)")
        pick = st.selectbox("Product", sorted(e["brand"] for e in dreg.values()),
                            index=sorted(e["brand"] for e in dreg.values()).index("Brufen") if "brufen" in dreg else 0)
        a1, a2, a3 = st.columns(3)
        if a1.button("Suspend"):
            drap.set_status(pick, "suspended", "quality alert (demo)"); st.rerun()
        if a2.button("Recall"):
            drap.set_status(pick, "recalled", "recall (demo)"); st.rerun()
        if a3.button("Re-register"):
            drap.set_status(pick, "registered"); st.rerun()
        st.markdown("**Drug verification lookup** (auditor node)")
        q = st.text_input("Brand or registration number", "Brufen")
        if st.button("Verify drug"):
            st.session_state.drap_check = drap.check(q)
        if st.session_state.get("drap_check"):
            c = st.session_state.drap_check
            (st.success if c["verdict"].startswith("VERIFIED") else st.error)(c["verdict"])
            st.json(c, expanded=False)

    st.divider()
    r1, r2, r3 = st.columns([3, 1, 1])
    dtext = r1.text_input("Patient symptoms", DRAP_TEXT)
    drole = r2.selectbox("Role", ["patient", "nurse", "clinician"])
    fake = r3.checkbox("Hospital list has an unregistered product (Feverex)")
    if st.button("Run drug verification", type="primary"):
        with st.spinner("Running the 8 steps on chain..."):
            try:
                st.session_state.drap_last = drap.run(dtext, drole, extra_formulary=[FICTITIOUS] if fake else None)
            except RPCError as e:
                st.error(f"A MultiChain node did not answer ({e.message[:90]}). Nothing was shown to the patient. "
                         "Restart it with ./chain/chain.sh start (the watchdog does this automatically), then run again.")
    res = st.session_state.get("drap_last")
    if res:
        st.dataframe(pd.DataFrame([{"step": s_["step"], "status": s_["status"], "detail": s_["detail"],
                                    "txid": (s_["txid"] or "")[:20]} for s_ in res["steps"]]),
                     hide_index=True, width="stretch")
        if "contract" in res:
            c = res["contract"]
            colour = {"VERIFIED": "green", "VERIFIED_FILTERED": "orange"}.get(c["decision"], "red")
            st.markdown(f"**Contract decision:** :{colour}[{c['decision']}]: {c['reason']}")
            k1, k2 = st.columns(2)
            with k1:
                st.markdown("**Classes** (model output after the DRAP search space and policy)")
                st.dataframe(pd.DataFrame([{"class": x["class"], "p": x["p"], "result": "shown"} for x in c["classes_shown"]]
                                          + [{"class": x["class"], "p": x["p"], "result": f"masked {x['rule']}: {x['why']}"}
                                             for x in c["classes_masked"][:8]]), hide_index=True, width="stretch")
            with k2:
                st.markdown("**Products**")
                rows = ([{"brand": v["brand"], "generic": v["generic"], "result": f"VERIFIED (DRAP {v['reg_no']})"}
                         for v in c["verified"]]
                        + [{"brand": w["brand"], "generic": w["generic"], "result": "withheld for role (D4)"}
                           for w in c.get("withheld_for_role", [])]
                        + [{"brand": r_["brand"], "generic": r_["generic"], "result": "REMOVED, failed " + ", ".join(r_["failed"])}
                           for r_ in c["removed"]])
                st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
            st.info(res["reply"])
            with st.expander("On-chain records (search space by DRAP, verification by gov)"):
                st.json({"search_space_txid": res["search_space_txid"], "verification_txid": res["verification_txid"],
                         "search_space": {"classes": res["space"]["classes"], "reg_nos": res["space"]["reg_nos"]}})
        else:
            st.warning(res.get("reason", ""))
    if st.button("Auditor replay (drug verifications)"):
        st.session_state.drap_verify = drap.verify()
    if st.session_state.get("drap_verify"):
        rep = st.session_state.drap_verify
        st.dataframe(pd.DataFrame(rep["verifications"]), hide_index=True, width="stretch")
        (st.error if rep["problems"] else st.success)(
            "; ".join(rep["problems"]) or f"All {len(rep['verifications'])} verifications replay identically.")
