// Runs a MultiChain stream filter outside MultiChain, for the offline simulator and the tests.
// Mirrors the MultiChain sandbox: filterstreamitem() reads its input from getfilterstreamitem(),
// returning a non-empty string rejects the item, a runtime error also rejects it, and
// Date.now and Math.random are not available.
const vm = require("vm");
let input = "";
process.stdin.on("data", (c) => (input += c));
process.stdin.on("end", () => {
  const req = JSON.parse(input);
  const perms = req.perms || {};
  const math = Object.create(Math);
  math.random = undefined;
  const sandbox = {
    __item_json: JSON.stringify(req.item),
    getfiltertxid: () => req.txid,
    verifypermission: (addr, perm) => (perms[addr] || []).indexOf(perm) >= 0,
    getstreaminfo: () => req.stream || null,
    Math: math,
    Date: { now: undefined },
  };
  let out;
  try {
    vm.createContext(sandbox);
    // Build the item inside the sandbox so arrays and objects belong to the filter's own realm,
    // as they do inside MultiChain.
    vm.runInContext("function getfilterstreamitem() { return JSON.parse(__item_json); }", sandbox);
    vm.runInContext(req.code + "\n;__result = filterstreamitem();", sandbox, { timeout: 1000 });
    const r = sandbox.__result;
    out = { reject: typeof r === "string" && r.length > 0 ? r : null };
  } catch (e) {
    out = { reject: "filter error: " + e.message };
  }
  process.stdout.write(JSON.stringify(out));
});
