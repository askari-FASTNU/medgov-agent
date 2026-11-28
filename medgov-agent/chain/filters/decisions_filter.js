// Stream filter on gov_decisions. Every decision must name the rules it applied and the exact
// policy and contract code that produced it, so any node can re-run and check it later.
function filterstreamitem()
{
    var item = getfilterstreamitem();
    if (!item.data || !item.data.json) return "decision must be a JSON item";
    var d = item.data.json;
    var required = ["type", "request_id", "request_txid", "decision", "rules", "policy_version",
                    "policy_txid", "contract_sha256", "issued_ts", "expires_ts"];
    for (var i = 0; i < required.length; i++)
        if (!(required[i] in d)) return "missing field: " + required[i];
    if (d.type !== "gov_decision") return "type must be gov_decision";
    if (["APPROVED", "BLOCKED", "ESCALATE"].indexOf(d.decision) < 0)
        return "decision must be APPROVED, BLOCKED or ESCALATE";
    if (!/^[0-9a-f]{64}$/.test(d.request_txid)) return "request_txid must be a transaction id";
    if (!/^[0-9a-f]{64}$/.test(d.contract_sha256)) return "contract_sha256 must be a SHA-256 hex digest";
    if (!Array.isArray(d.rules) || d.rules.length === 0) return "a decision must list the rules applied";
    if (item.keys.indexOf(d.request_id) < 0) return "item key must include the request_id";
    if (d.expires_ts <= d.issued_ts) return "expires_ts must be after issued_ts";
}
