// Stream filter on audit_log. One record per answered or refused prediction: hashes of the input,
// the output and the model file, tied to the decision that allowed it.
function filterstreamitem()
{
    var item = getfilterstreamitem();
    if (!item.data || !item.data.json) return "audit record must be a JSON item";
    var a = item.data.json;
    var required = ["type", "decision_txid", "request_id", "input_sha256", "output_sha256",
                    "model_sha256", "outcome", "ts"];
    for (var i = 0; i < required.length; i++)
        if (!(required[i] in a)) return "missing field: " + required[i];
    if (a.type !== "audit") return "type must be audit";
    var hashes = ["decision_txid", "input_sha256", "output_sha256", "model_sha256"];
    for (var j = 0; j < hashes.length; j++)
        if (!/^[0-9a-f]{64}$/.test(a[hashes[j]])) return hashes[j] + " must be 64 hex characters";
    if (["answered", "refused"].indexOf(a.outcome) < 0) return "outcome must be answered or refused";
    if (item.keys.indexOf(a.decision_txid) < 0) return "item key must include the decision_txid";
    var banned = ["prompt", "text", "complaint", "chiefcomplaint", "subject_id", "stay_id"];
    for (var k = 0; k < banned.length; k++)
        if (banned[k] in a) return "raw patient data is not allowed on chain: " + banned[k];
}
