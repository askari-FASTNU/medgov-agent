"""Exam use case: governed messages between the Triage, Specialist and Scheduling agents (simulator)."""
import pytest

from medgov.referral.agents import SchedulingAgent, SpecialistAgent
from medgov.referral.gateway import Referral
from medgov.chain.rpc import RPCError

CASE = {"referral_id": "REF-TEST0001", "specialty": "Cardiology", "availability": "weekday mornings",
        "urgency": "routine", "diagnosis": "chest pain, unspecified", "medication_history": ["aspirin"],
        "assessment": "cardiology follow-up"}


@pytest.fixture(scope="module")
def ref(ledger, tmp_path_factory):
    r = Referral(ledger, workdir=tmp_path_factory.mktemp("referral"))
    r.setup(log=lambda m: None)
    return r


def _send(ref, payload, **kw):
    s = ref.send("specialist_agent", "scheduling_agent", "book_appointment", payload, **kw)
    return ref.process(s["envelope_txid"]), ref.read_inbox("scheduling_agent")


def test_booking_only_is_delivered(ref):
    booking = SpecialistAgent().booking_message(CASE)
    res, got = _send(ref, booking)
    assert res["decision"]["decision"] == "DELIVERED"
    assert got[-1]["content"] == booking
    assert SchedulingAgent().book(got[-1])["referral_id"] == "REF-TEST0001"


def test_clinical_fields_are_redacted_and_audited(ref):
    res, got = _send(ref, SpecialistAgent().booking_message(CASE, include_full_assessment=True))
    assert res["decision"]["decision"] == "DELIVERED_REDACTED"
    assert set(res["audit"]["fields_redacted"]) == {"diagnosis", "medication_history", "assessment"}
    assert "diagnosis" not in got[-1]["content"] and "medication_history" not in got[-1]["content"]
    hist_fields = {k for m in ref.history("scheduling_agent") for k in m["content"]}
    assert not hist_fields & {"diagnosis", "medication_history", "assessment"}
    assert "chest pain" not in str(res["audit"])          # no clinical values in the on-chain record


def test_block_policy_revocation_impersonation_and_filter(ref, ledger):
    ref.publish_policy({"on_violation": "block"})
    res, got = _send(ref, SpecialistAgent().booking_message(CASE, include_full_assessment=True))
    assert res["decision"]["decision"] == "BLOCKED" and not got
    ref.publish_policy({"on_violation": "redact"})

    ref.set_status("scheduling_agent", "revoked")
    res, got = _send(ref, SpecialistAgent().booking_message(CASE))
    assert res["decision"]["decision"] == "BLOCKED" and not got
    with pytest.raises(RPCError):
        ref.send("scheduling_agent", "specialist_agent", "book_appointment", {"referral_id": "x"})
    ref.set_status("scheduling_agent", "active")

    res, got = _send(ref, SpecialistAgent().booking_message(CASE), publish_as="triage_agent")
    assert res["decision"]["decision"] == "BLOCKED"
    assert not [r for r in res["decision"]["rules"] if r["id"] == "M2"][0]["ok"]

    bad = {"type": "envelope", "msg_id": "a" * 32, "sender_id": "specialist_agent", "recipient_id": "scheduling_agent",
           "task": "book_appointment", "referral_ref": "b" * 64, "field_names": ["diagnosis"],
           "payload_sha256": "c" * 64, "ts": 1, "diagnosis": "dka"}
    with pytest.raises(RPCError):
        ledger.node("hospital").rpc.call("publishfrom", ref.address("specialist_agent"), "agent_messages",
                                         ["a" * 32], {"json": bad})
    rep = ref.verify()
    assert not rep["problems"] and len(rep["decisions"]) >= 4
