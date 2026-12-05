// Stream filter on access_policy (written by the gov node only): the referral contract's code hash,
// then versioned access policies (which task each role may do and which fields each recipient may get).
function filterstreamitem()
{
    var item = getfilterstreamitem();
    if (!item.data || !item.data.json) return "policy must be JSON";
    var p = item.data.json;
    if (p.type === "contract") {
        if (!/^[0-9a-f]{64}$/.test(p.sha256)) return "contract sha256 must be a hex digest";
        return;
    }
    if (p.type !== "access_policy") return "type must be access_policy or contract";
    if (typeof p.version !== "number" || p.version < 1) return "version must be a positive number";
    if (["redact", "block"].indexOf(p.on_violation) < 0) return "on_violation must be redact or block";
    if (typeof p.tasks !== "object" || typeof p.fields !== "object") return "tasks and fields are required";
    for (var r in p.fields) for (var t in p.fields[r]) {
        var f = p.fields[r][t];
        for (var i = 0; i < f.length; i++) if (!/^[a-z_]{1,40}$/.test(f[i])) return "bad field name";
    }
}
