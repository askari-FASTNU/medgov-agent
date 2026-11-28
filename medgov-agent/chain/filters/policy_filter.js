// Stream filter on policy. Holds the governance contract's code hash and each policy version.
function filterstreamitem()
{
    var item = getfilterstreamitem();
    if (!item.data || !item.data.json) return "policy item must be JSON";
    var p = item.data.json;
    if (p.type === "contract") {
        if (!/^[0-9a-f]{64}$/.test(p.sha256 || "")) return "contract sha256 must be 64 hex characters";
        return;
    }
    if (p.type !== "policy") return "type must be policy or contract";
    if (typeof p.version !== "number" || p.version < 1 || p.version % 1 !== 0)
        return "version must be a positive integer";
    if (typeof p.roles !== "object") return "policy needs a roles table";
    if (typeof p.min_confidence !== "number" || p.min_confidence < 0 || p.min_confidence > 1)
        return "min_confidence must be between 0 and 1";
    if (item.keys.indexOf("v" + p.version) < 0) return "item key must be v<version>";
}
