// Stream filter on gov_requests. Runs on every node for every item.
// Data minimisation: a governance request may carry hashes, flags and role/purpose only.
// Raw prompts, names or MIMIC ids are rejected, so patient data can never be written to the chain.
function filterstreamitem()
{
    var item = getfilterstreamitem();
    if (!item.data || !item.data.json) return "request must be a JSON item";
    var r = item.data.json;
    var required = ["type", "request_id", "role", "purpose", "prompt_sha256", "flags", "ts"];
    for (var i = 0; i < required.length; i++)
        if (!(required[i] in r)) return "missing field: " + required[i];
    if (r.type !== "gov_request") return "type must be gov_request";
    if (!/^[0-9a-f]{64}$/.test(r.prompt_sha256)) return "prompt_sha256 must be a SHA-256 hex digest";
    if (r.subject_ref && !/^[0-9a-f]{64}$/.test(r.subject_ref)) return "subject_ref must be a keyed hash";
    if (!/^[0-9a-f]{32}$/.test(r.request_id)) return "request_id must be 32 hex characters";
    if (item.keys.indexOf(r.request_id) < 0) return "item key must be the request_id";
    var banned = ["prompt", "text", "complaint", "chiefcomplaint", "name", "patient", "subject_id",
                  "stay_id", "hadm_id", "mrn", "cnic", "dob", "phone", "address"];
    for (var j = 0; j < banned.length; j++)
        if (banned[j] in r) return "raw patient data is not allowed on chain: " + banned[j];
    for (var k in r)
        if (typeof r[k] === "string" && r[k].length > 80) return "free text is not allowed on chain: " + k;
    if (typeof r.flags !== "object") return "flags must be an object";
}
