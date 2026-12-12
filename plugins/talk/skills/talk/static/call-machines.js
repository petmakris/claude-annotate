// The machines Talk runs on. With two (this server and a peer that may be asleep) a new note says where it runs, the notes list says
// which machine each note is on, and the title carries the machine's name. With one, or with a server that has no /api/machines, this
// file holds an empty list and the page shows nothing about machines: it is the page of one machine, as before.
//
//   machines          [{name, here, up, personas, accounts}]: here is the machine whose server answers this page; up is false while it is
//                     asleep; personas are the ones that machine offers (null from an older server: the page's own list then);
//                     accounts are the Claude subscriptions that machine offers, [{name, percent, resets_at, full, default}], empty
//                     when it has one (call-dictate.js shows the Account choice from them)
//   machineChoice()   where a new note runs: the pick, else this machine, never a machine that is asleep
//   machineLook(m)    "laptop" or "tower", the picture of a machine (CFG.machineLooks maps a name to one; else this server is a tower, a peer a laptop)
//   machineTag(name)  the machine's name for a row, or "" while there is one machine
//   loadMachines()    asks the server (when the page opens and whenever the tab is seen again, never on a timer)
let machines = [];
let pickedMachine = "";     // the machine the user picked on the page with no call; "" until they pick (this machine then)
const twoMachines = () => machines.length >= 2;
function machineDefault() {
  const m = machines.find(x => x.here && x.up !== false) || machines.find(x => x.up !== false);
  return m ? m.name : "";
}
function machineChoice() {
  const m = machines.find(x => x.name === pickedMachine && x.up !== false);
  return m ? m.name : machineDefault();
}
function machineLook(m) {
  const own = (CFG.machineLooks || {})[m.name];
  return own === "laptop" || own === "tower" ? own : m.here ? "tower" : "laptop";
}
const machineTag = name => (twoMachines() && name) ? name : "";
// A start the server refused because the machine is asleep: it is shown asleep now, and the pick goes back to a machine that is up.
function markAsleep(name) {
  const m = machines.find(x => x.name === name);
  if (m) m.up = false;
  if (pickedMachine === name) pickedMachine = "";
}
let machinesSig = "";
async function loadMachines() {
  let list = [];
  try {
    const r = await fetch("/api/machines", {cache: "no-store"});
    if (r.ok) {
      const b = await r.json();
      list = (Array.isArray(b && b.machines) ? b.machines : []).filter(m => m && typeof m.name === "string" && m.name)
        .map(m => ({name: m.name, here: !!m.here, up: m.up !== false, personas: Array.isArray(m.personas) ? m.personas : null,
          accounts: Array.isArray(m.accounts) ? m.accounts.filter(a => a && typeof a.name === "string" && a.name) : []}));
    }
  } catch { /* an older server, or none answering: no machines to show */ }
  if (list.length < 2 && !list.some(m => m.accounts.length > 1)) list = [];   // one machine with one account is the page as it always was
  if (typeof whoAfterMachines === "function") whoAfterMachines(list);
  const sig = JSON.stringify(list);
  if (sig === machinesSig) return;
  machinesSig = sig; machines = list;
  if (typeof startSig === "string") startSig = "";
  paintAll();
}
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") loadMachines(); });
