// Stream filter on access_decisions (written by the gov node, the gateway's policy decision point).
// Each item is the audit record of one message: who, task, decision, rules, field names and hashes.
function filterstreamitem()
{
    var item = getfilterstreamitem();
    if (!item.data || !item.data.json) return "decision must be JSON";
    var d = item.data.json;
    var req = ["type", "msg_id", "msg_txid", "sender_id", "recipient_id", "task", "decision", "rules",
               "fields_requested", "fields_delivered", "fields_redacted", "policy_version",
               "contract_sha256", "payload_sha256", "ts"];
    for (var i = 0; i < req.length; i++) if (!(req[i] in d)) return "missing field: " + req[i];
    if (d.type !== "access_decision") return "type must be access_decision";
    if (["DELIVERED", "DELIVERED_REDACTED", "BLOCKED"].indexOf(d.decision) < 0) return "bad decision";
    if (!/^[0-9a-f]{64}$/.test(d.msg_txid)) return "msg_txid must reference the envelope transaction";
    if (!/^[0-9a-f]{64}$/.test(d.contract_sha256)) return "contract_sha256 required";
    var lists = ["fields_requested", "fields_delivered", "fields_redacted"];
    for (var j = 0; j < lists.length; j++) {
        var l = d[lists[j]];
        if (!Array.isArray(l)) return lists[j] + " must be a list";
        for (var n = 0; n < l.length; n++) if (!/^[a-z_]{1,40}$/.test(l[n])) return "only field names allowed";
    }
    for (var k in d) if (typeof d[k] === "string" && d[k].length > 80) return "free text not allowed: " + k;
}
