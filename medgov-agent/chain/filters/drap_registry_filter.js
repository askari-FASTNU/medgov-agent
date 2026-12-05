// Stream filter on drap_registry. Two record types:
//   authority  published by the gov node: declares which address speaks for DRAP
//   drug       published by the DRAP address: one item per registration version
// Exact key whitelist, so no dose, strength or patient data can ever be written here.
function filterstreamitem()
{
    var item = getfilterstreamitem();
    if (!item.data || !item.data.json) return "registry entry must be JSON";
    var a = item.data.json, k;
    var allowed = {
        authority: ["type", "name", "address", "ts"],
        drug: ["type", "reg_no", "brand", "generic", "med_class", "otc", "status", "status_reason", "version", "ts"]
    };
    if (!(a.type in allowed)) return "type must be authority or drug";
    for (k in a) if (allowed[a.type].indexOf(k) < 0) return "field not allowed in DRAP registry: " + k;
    for (k in a) if (typeof a[k] === "string" && a[k].length > 80) return "text too long: " + k;
    if (a.type === "authority") {
        if (!a.address || !a.name) return "authority needs name and address";
        return;
    }
    var req = ["reg_no", "brand", "generic", "med_class", "otc", "status", "version", "ts"];
    for (var i = 0; i < req.length; i++) if (!(req[i] in a)) return "missing field: " + req[i];
    if (!/^[A-Z0-9-]{4,20}$/.test(a.reg_no)) return "bad registration number";
    if (!/^[a-z_]{3,40}$/.test(a.med_class)) return "bad medicine class";
    if (typeof a.otc !== "boolean") return "otc must be true or false";
    if (["registered", "suspended", "recalled", "cancelled"].indexOf(a.status) < 0) return "bad status";
    if (item.keys.indexOf(a.reg_no) < 0) return "item key must include the registration number";
}
