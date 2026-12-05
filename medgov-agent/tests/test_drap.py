"""Use case 2: DRAP drug verification on the simulated chain (same contract and filters as MultiChain)."""
import pytest

from medgov.chain.rpc import RPCError, get_ledger
from medgov.drap.service import Drap

TEXT = "I have a cough and fever with a sore throat since yesterday"


@pytest.fixture(scope="module")
def drap():
    d = Drap(get_ledger("sim"))
    d.setup(log=lambda m: None)
    if d.registry().get("brufen", {}).get("status") != "registered":
        d.set_status("Brufen", "registered")
    return d


def test_patient_gets_only_registered_otc_products(drap):
    res = drap.run(TEXT, "patient")
    c = res["contract"]
    assert c["decision"] == "VERIFIED"
    assert {v["brand"] for v in c["verified"]} >= {"Panadol", "Brufen"}
    assert all(v["otc"] for v in c["verified"])
    assert "anti_infective" in {m["class"] for m in c["classes_masked"]}      # outside a patient's DRAP space


def test_suspension_on_chain_removes_product_without_retraining(drap):
    sha = drap.predictor.sha256
    drap.set_status("Brufen", "suspended", "test")
    try:
        c = drap.run(TEXT, "patient")["contract"]
        assert "Brufen" not in {v["brand"] for v in c["verified"]}
        assert any(r["brand"] == "Brufen" and "D2" in r["failed"] for r in c["removed"])
        assert drap.check("Brufen")["verdict"].startswith("NOT VERIFIED")
    finally:
        drap.set_status("Brufen", "registered")
    assert drap.predictor.sha256 == sha


def test_unregistered_product_removed_and_writes_rejected(drap):
    fake = {"brand": "Feverex", "generic": "paracetamol", "med_class": "analgesic_antipyretic", "otc": True}
    c = drap.run(TEXT, "patient", extra_formulary=[fake])["contract"]
    assert any(r["brand"] == "Feverex" and "D1" in r["failed"] for r in c["removed"])
    with pytest.raises(RPCError):
        drap.led.publish("hospital", "drap_registry", ["DEMO-9999"], {"type": "drug", "reg_no": "DEMO-9999"})
    auth, _ = drap.authority()
    with pytest.raises(RPCError):
        drap.led.call("gov", "publishfrom", auth, "drap_registry", ["DEMO-0001"],
                      {"json": {"type": "drug", "reg_no": "DEMO-0001", "dose": "500 mg"}})
    rep = drap.verify()
    assert rep["verifications"] and not rep["problems"]
