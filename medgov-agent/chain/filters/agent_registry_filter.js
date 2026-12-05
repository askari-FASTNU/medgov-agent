// Stream filter on agent_registry (written by the gov node only). One item per agent version:
// identity (MultiChain address), X25519 public key, role, provider and status (active or revoked).
function filterstreamitem()
{
    var item = getfilterstreamitem();
    if (!item.data || !item.data.json) return "registry entry must be JSON";
    var a = item.data.json;
    var req = ["type", "agent_id", "role", "provider", "address", "pubkey", "status", "version", "ts"];
    for (var i = 0; i < req.length; i++) if (!(req[i] in a)) return "missing field: " + req[i];
    if (a.type !== "agent") return "type must be agent";
    if (!/^[a-z_]{3,30}$/.test(a.agent_id)) return "bad agent_id";
    if (["triage", "specialist", "scheduling", "gateway"].indexOf(a.role) < 0) return "unknown role";
    if (["active", "revoked"].indexOf(a.status) < 0) return "status must be active or revoked";
    if (!/^[A-Za-z0-9+\/=]{44}$/.test(a.pubkey)) return "pubkey must be a base64 X25519 key";
    if (item.keys.indexOf(a.agent_id) < 0) return "item key must be the agent_id";
    for (var k in a) if (typeof a[k] === "string" && a[k].length > 80) return "free text not allowed: " + k;
}
