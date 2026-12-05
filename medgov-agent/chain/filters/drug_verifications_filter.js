// Stream filter on drug_verifications. Record types:
//   contract      gov: SHA-256 of the drug verification contract
//   search_space  DRAP: classes and registration numbers allowed for one request (symptoms as a hash only)
//   verification  gov: the contract's decision for one request
// Exact key whitelist: symptom text, patient data and doses are rejected on every node.
function filterstreamitem()
{
    var item = getfilterstreamitem();
    if (!item.data || !item.data.json) return "record must be JSON";
    var a = item.data.json, k;
    var allowed = {
        contract: ["type", "name", "sha256"],
        search_space: ["type", "request_id", "role", "symptoms_sha256", "n_symptoms", "classes", "reg_nos",
                       "registry_sha256", "policy_txid", "ts"],
        verification: ["type", "request_id", "search_space_txid", "policy_txid", "authority_txid", "role",
                       "model_sha256", "contract_sha256", "ranked", "candidates", "classes_shown", "classes_masked",
                       "verified", "removed", "decision", "reason", "ts"]
    };
    if (!(a.type in allowed)) return "unknown record type";
    for (k in a) if (allowed[a.type].indexOf(k) < 0) return "field not allowed on chain: " + k;
    for (k in a) if (typeof a[k] === "string" && a[k].length > 90) return "text too long: " + k;
    if (a.type === "contract" && !/^[0-9a-f]{64}$/.test(a.sha256)) return "bad contract hash";
    if (a.type === "search_space" && !/^[0-9a-f]{64}$/.test(a.symptoms_sha256)) return "symptoms only as a SHA-256";
    if (a.type === "verification" &&
        ["VERIFIED", "VERIFIED_FILTERED", "NO_VERIFIED_DRUG", "NO_CLASS"].indexOf(a.decision) < 0) return "bad decision";
}
