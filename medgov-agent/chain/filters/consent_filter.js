// Stream filter on consent. A consent record names a hashed patient reference, one purpose,
// and whether consent is granted or withdrawn. The key must be the patient reference.
function filterstreamitem()
{
    var item = getfilterstreamitem();
    if (!item.data || !item.data.json) return "consent must be a JSON item";
    var c = item.data.json;
    if (c.type !== "consent") return "type must be consent";
    if (!/^[0-9a-f]{64}$/.test(c.subject_ref || "")) return "subject_ref must be a keyed hash";
    if (typeof c.purpose !== "string" || c.purpose.length === 0) return "purpose is required";
    if (typeof c.granted !== "boolean") return "granted must be true or false";
    if (item.keys.indexOf(c.subject_ref) < 0) return "item key must be the subject_ref";
    if ("subject_id" in c || "stay_id" in c || "name" in c) return "raw patient data is not allowed on chain";
}
