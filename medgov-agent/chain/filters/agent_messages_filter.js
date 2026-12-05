// Stream filter on agent_messages. Agents publish an ENVELOPE here from their own address, which proves
// who sent it. The envelope may only name fields and carry hashes: any message content (a diagnosis,
// a medication list, free text) is rejected on every node, so clinical data can never reach the chain.
function filterstreamitem()
{
    var item = getfilterstreamitem();
    if (!item.data || !item.data.json) return "envelope must be JSON";
    var e = item.data.json;
    var allowed = ["type", "msg_id", "sender_id", "recipient_id", "task", "referral_ref", "field_names",
                   "payload_sha256", "ts"];
    for (var k in e) if (allowed.indexOf(k) < 0) return "message content is not allowed on chain: " + k;
    for (var i = 0; i < allowed.length; i++) if (!(allowed[i] in e)) return "missing field: " + allowed[i];
    if (e.type !== "envelope") return "type must be envelope";
    if (!/^[0-9a-f]{32}$/.test(e.msg_id)) return "msg_id must be 32 hex characters";
    if (item.keys.indexOf(e.msg_id) < 0) return "item key must be the msg_id";
    if (!/^[0-9a-f]{64}$/.test(e.payload_sha256)) return "payload_sha256 must be a hex digest";
    if (!/^[0-9a-f]{64}$/.test(e.referral_ref)) return "referral_ref must be a keyed hash";
    if (!Array.isArray(e.field_names) || e.field_names.length > 20) return "field_names must be a list";
    for (var j = 0; j < e.field_names.length; j++)
        if (!/^[a-z_]{1,40}$/.test(e.field_names[j])) return "field_names may only hold names";
}
