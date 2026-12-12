// A note made from this page: the page before any call, dictating into the message field, the three actions on the words in
// it, and a past note read without a call. Nothing here starts by itself: the first press of the microphone, or Send, makes the call
// (ensureCall), and a note is read once when its page opens.
//
//   ensureCall()      the first press: POST /api/start, then this page is that call's page (address, token, poll)
//   startPage()       what the page does when it opens: poll a call, wait for a press on a page with no call, read a past note
//   heardLive()       the words heard while the user speaks, written into the field (never into a bubble)
//   restoreField()    the field as it stood before a recording that was given up on
//   fieldChanged()    the words in the field are kept with the note (debounced), so words never sent are not lost
//   paintActs()       Copy, Refine and Send under the field while it holds words
//   emit()            the events a button raises for whatever answers it: talk:send, talk:refine (cancelable) and talk:copy

// ---- the events ---------------------------------------------------------------------------------------------------
// A listener that handles the event sets detail.handled = true (and, for talk:send, may cancel it to send the turn itself).
function emit(name, detail, cancelable = false) {
  if (typeof CustomEvent !== "function" || typeof document.dispatchEvent !== "function") return true;
  detail.call = CFG.call;   // the caller's own object goes out, so what a listener sets on it (handled) comes back
  const ev = new CustomEvent(name, {cancelable, detail});
  try { document.dispatchEvent(ev); } catch (err) { console.error(err); return true; }   // a listener that throws never stops a send
  return !ev.defaultPrevented;
}

// ---- the first press makes the call -------------------------------------------------------------------------------
// The call could not be made (the speech engine would not start, the server said no): the line above the field says why, with the
// button that tries the same thing again. Never a toast that only says an HTTP status.
// No account picked (the machine has several and none has room, or the person has not chosen): the line says so, with no button, and
// picking one clears it. Nothing is picked for them.
function callTrouble(err, retry) {
  if (err.needsAccount) { setTrouble(err.message, "", retry); trouble.acct = true; return; }
  setTrouble(t("act.nocall", {why: err.message}), t("trouble.again"), retry); trouble.call = true;
}
// The first press with no account to run on: refused before anything is recorded or sent.
function accountRefusal() {
  return acctCards().length > 0 && !acctChoice() ? Object.assign(new Error(t("start.acct.pick")), {needsAccount: true}) : null;
}

let callMaking = null;
function ensureCall() {
  if (CFG.token) return Promise.resolve();
  if (callMaking) return callMaking;
  callMaking = (async () => {
    const refused = accountRefusal();
    if (refused) throw refused;
    const account = acctChoice();   // the person's pick, or the machine's own default when it has room: only said when there is a choice
    const machine = twoMachines() ? machineChoice() : "";   // where the note runs: only said when there is a choice
    const r = await fetch("/api/start", {method: "POST", headers: {"Content-Type": "application/json", "X-Talk-Page": "1"},
      body: JSON.stringify({language: CFG.language && CFG.language !== "auto" ? CFG.language : language, voice: voice || null,
                            page: PAGE_ID, stage: stageRoom(),   // this page's width: whether a stage fits (the server tells Claude)
                            ...(pickedPersona ? {persona: pickedPersona} : {}), ...(machine ? {machine} : {}), ...(account ? {account} : {})})});
    const b = await r.json().catch(() => ({}));
    if (r.status === 503 && machine) { markAsleep(machine); startSig = ""; paintAll(); throw new Error(t("start.asleep", {name: machine})); }   // it fell asleep since the page last asked
    if (!r.ok || !b.token) throw new Error(b.error || t("http", {code: r.status}));
    floorN = b.floor_n || 0;   // the note holds the floor from the start: its first poll must not read an older call's as a take
    if (b.persona) CFG.personaOf = {...b.persona, placeholder: ((CFG.personas || []).find(p => p.id === b.persona.id) || {}).placeholder || ""};
    clearDraft();   // the words are this call's from here: kept for the page with no call, the next new note would open with them
    if (machine) CFG.machine = machine;
    CFG.accountName = b.account || "";
    CFG.call = b.call; CFG.token = b.token; CFG.topic = b.topic || CFG.topic; if (b.voice) { CFG.voice = b.voice; voice = b.voice; }
    $("topic").textContent = CFG.topic; $("topic").title = CFG.topic; document.title = tabName(CFG.topic);
    try { history.replaceState(history.state, "", b.path); } catch {}   // a reload is now this call's page; a layer's step stays its own
    CFG.path = b.path;   // a Back that closes a layer opened before the note returns to a step without it: popstate puts it back
    $("app").removeAttribute("data-idle");
    startPoll();
    if (trouble && trouble.call) clearTrouble();   // the call that could not be made is made now
    saveDraft();
    fieldSaved = null; fieldChanged();   // the words already in the field are the note's first
    paintAll();
  })();
  callMaking.catch(() => { callMaking = null; });   // a refused start can be pressed again
  return callMaking;
}

let polling = false;
function startPoll() { if (polling) return; polling = true; claimPlayer(false); poll(); }

// ---- the page opens -----------------------------------------------------------------------------------------------
function startPage() {
  $("app").toggleAttribute("data-dictate", DICTATE);
  $("app").toggleAttribute("data-idle", IDLE && !CFG.token);
  $("app").toggleAttribute("data-readonly", !!CFG.readonly);
  startWho(); loadMachines();
  // A past note takes no words, read or not: ended from the start, or its field would show and a Send in it would make a new note.
  if (CFG.readonly) { view = {...view, ended: "closed"}; paintAll(); readNote(); return; }
  if (CFG.token) startPoll();
  // With no call the page is whole and quiet: no poll, no claim, no floor. The field and the microphone are ready.
}

// ---- the words in the field ---------------------------------------------------------------------------------------
// While a recording runs the words heard so far are the field's words after what stood there before. The field is read-only
// then, so a key never fights the engine; when the recording ends the words heard replace them (writeOut with the base).
function heardLive(words, r) {
  if (!DICTATE || r.base === undefined) { showHeard(words); return; }   // an utterance of hands-free is sent, never written into the field
  const base = (r.base || "").trimEnd(), heard = String(words || "").trim();
  const t = $("text"); t.value = base && heard ? base + " " + heard : base || heard;
  fitText(); t.scrollTop = t.scrollHeight;
}
function restoreField(base) { const t = $("text"); t.value = base || ""; fitText(); }

let fieldSaved = null, fieldTimer = 0;
const FIELD_SAVE_MS = 700;
function fieldChanged() {
  if (!CFG.token || CFG.readonly) return;
  clearTimeout(fieldTimer); fieldTimer = setTimeout(saveField, FIELD_SAVE_MS);
}
async function saveField(keep = false) {
  clearTimeout(fieldTimer);
  if (!CFG.token || CFG.readonly) return;
  const text = $("text").value;
  if (text === fieldSaved || (fieldSaved === null && !text)) return;
  fieldSaved = text;
  try {
    await api("/api/field", {method: "POST", keepalive: keep, headers: {"Content-Type": "application/json"}, body: JSON.stringify({text})});
  } catch { fieldSaved = null; }   // not saved: the next change tries again
}
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") saveField(true); });
window.addEventListener("pagehide", () => saveField(true));

// A page opened on a call (a reload, a restart) gets the words it left in the field back, once, when the field is empty.
let fieldRestored = false;
function dictateOnView(before) {
  if (view.stage_url && !CFG.stageUrl) adoptStage(view.stage_url);
  if (fieldRestored) return;
  fieldRestored = true;
  const kept = typeof view.field === "string" ? view.field : "";
  const t = $("text");
  if (kept && !t.value && !view.ended) { t.value = kept; fieldSaved = kept; fitText(); }
  else fieldSaved = kept || null;
}

// ---- who answers a new note, and where it runs -------------------------------------------------------------------------
// The page with no call opens on "Start a note" in the middle of the conversation (#start): an inset list of who answers (Claude, then
// each persona set up, a tick on the picked one) and, with two machines, two picture tiles for where it runs. Five assistants or more
// fold into one row that opens in place. The choices are this page's only (pickedPersona in call-i18n.js, pickedMachine in
// call-machines.js): they go with the first press (ensureCall) and are never stored, so a new page is always Claude's, on this machine,
// unless its address names a persona (/p/<id>). Once the note exists the section is gone and chips beside the title say who answers
// and where. A persona whose service cannot answer now is shown off with its reason, and cannot be picked. With no persona set up and
// one machine there is nothing to choose, and the page is the old empty one.
// The personas of the machine the note will run on: a persona is set up on one machine only. One machine: the page's own list.
function whoCards() {
  if (twoMachines() && !CFG.token) {
    const m = machines.find(x => x.name === machineChoice());
    if (m && Array.isArray(m.personas)) return m.personas;
  }
  return CFG.personas || [];
}
// The Claude accounts of the machine the note will run on, when it has more than one and Claude (not a persona) answers.
let pickedAccount = "";     // the account the person picked; "" until they pick (the machine's default, when it has room, then). Never stored.
function acctCards() {
  if (CFG.token || CFG.readonly || pickedPersona) return [];
  const m = machines.find(x => x.name === machineChoice());
  return m && Array.isArray(m.accounts) && m.accounts.length > 1 ? m.accounts : [];
}
// The account the note runs on: the pick, else the default when it has room, else none (never another one picked for the person).
function acctChoice() {
  const cards = acctCards(), room = n => cards.find(a => a.name === n && !a.full);
  const hit = room(pickedAccount) || (!pickedAccount && room((cards.find(a => a.default) || {}).name));
  return hit ? hit.name : "";
}
const whoChoosing = () => whoCards().length > 0 && !CFG.token && !CFG.readonly;
const startOn = () => !CFG.token && !CFG.readonly && (whoCards().length > 0 || twoMachines() || acctCards().length > 0);
const WHO_FOLD_AT = 5;      // this many assistants (Claude counted) or more fold into one row
let whoOpen = false;        // the folded row is opened in place
let startSig = "";
// Claude's mark: the Simple Icons starburst in Claude's orange on a cream rounded square.
const CLAUDE_MARK = '<svg class="sart" viewBox="0 0 36 36" aria-hidden="true"><rect width="36" height="36" rx="9" fill="#F0EEE6"/><path transform="translate(6 6)" fill="#D97757" d="m4.7144 15.9555 4.7174-2.6471.079-.2307-.079-.1275h-.2307l-.7893-.0486-2.6956-.0729-2.3375-.0971-2.2646-.1214-.5707-.1215-.5343-.7042.0546-.3522.4797-.3218.686.0608 1.5179.1032 2.2767.1578 1.6514.0972 2.4468.255h.3886l.0546-.1579-.1336-.0971-.1032-.0972L6.973 9.8356l-2.55-1.6879-1.3356-.9714-.7225-.4918-.3643-.4614-.1578-1.0078.6557-.7225.8803.0607.2246.0607.8925.686 1.9064 1.4754 2.4893 1.8336.3643.3035.1457-.1032.0182-.0728-.164-.2733-1.3539-2.4467-1.445-2.4893-.6435-1.032-.17-.6194c-.0607-.255-.1032-.4674-.1032-.7285L6.287.1335 6.6997 0l.9957.1336.419.3642.6192 1.4147 1.0018 2.2282 1.5543 3.0296.4553.8985.2429.8318.091.255h.1579v-.1457l.1275-1.706.2368-2.0947.2307-2.6957.0789-.7589.3764-.9107.7468-.4918.5828.2793.4797.686-.0668.4433-.2853 1.8517-.5586 2.9021-.3643 1.9429h.2125l.2429-.2429.9835-1.3053 1.6514-2.0643.7286-.8196.85-.9046.5464-.4311h1.0321l.759 1.1293-.34 1.1657-1.0625 1.3478-.8804 1.1414-1.2628 1.7-.7893 1.36.0729.1093.1882-.0183 2.8535-.607 1.5421-.2794 1.8396-.3157.8318.3886.091.3946-.3278.8075-1.967.4857-2.3072.4614-3.4364.8136-.0425.0304.0486.0607 1.5482.1457.6618.0364h1.621l3.0175.2247.7892.522.4736.6376-.079.4857-1.2142.6193-1.6393-.3886-3.825-.9107-1.3113-.3279h-.1822v.1093l1.0929 1.0686 2.0035 1.8092 2.5075 2.3314.1275.5768-.3218.4554-.34-.0486-2.2039-1.6575-.85-.7468-1.9246-1.621h-.1275v.17l.4432.6496 2.3436 3.5214.1214 1.0807-.17.3521-.6071.2125-.6679-.1214-1.3721-1.9246L14.38 17.959l-1.1414-1.9428-.1397.079-.674 7.2552-.3156.3703-.7286.2793-.6071-.4614-.3218-.7468.3218-1.4753.3886-1.9246.3157-1.53.2853-1.9004.17-.6314-.0121-.0425-.1397.0182-1.4328 1.9672-2.1796 2.9446-1.7243 1.8456-.4128.164-.7164-.3704.0667-.6618.4008-.5889 2.386-3.0357 1.4389-1.882.929-1.0868-.0062-.1579h-.0546l-6.3385 4.1164-1.1293.1457-.4857-.4554.0608-.7467.2307-.2429 1.9064-1.3114Z"/></svg>';
const TICK = '<svg class="stick" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
const CHEVRON = '<svg class="chev" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>';
function startWho() {
  const first = whoCards().find(p => p.id === CFG.persona);
  if (first && first.available && !CFG.token) { pickedPersona = first.id; startSig = ""; paintAll(); }   // the address chose it: shown, nothing started
  // A persona this server does not have may be the other machine's (an address /p/<id> on the gateway): that is decided once the
  // machines are known (whoAfterMachines), and only then is a missing one said.
}
let whoResolved = false;
function whoAfterMachines(list) {
  if (whoResolved || CFG.token) return;
  whoResolved = true;
  const id = CFG.personaMissing;
  if (!id) return;
  const m = list.find(x => x.up !== false && Array.isArray(x.personas) && x.personas.some(p => p.id === id && p.available));
  if (m) { pickedMachine = m.name; pickedPersona = id; CFG.personaMissing = ""; startSig = ""; return; }
  noteSend(t("who.missing", {id}), "warn");
}
function pickPersona(id) {
  if (!whoChoosing()) return;
  const card = whoCards().find(p => p.id === id);
  if (id && !(card && card.available)) return;
  pickedPersona = id || "";
  if (trouble && trouble.acct) clearTrouble();   // a persona has no account to pick
  whoOpen = false; startSig = ""; paintAll();
}
function pickMachine(name) {
  if (!startOn() || !twoMachines()) return;
  const m = machines.find(x => x.name === name);
  if (!m || m.up === false) return;
  pickedMachine = name;
  if (pickedPersona && !whoCards().some(p => p.id === pickedPersona && p.available)) pickedPersona = "";   // that machine has no such persona
  if (pickedAccount && !acctCards().some(a => a.name === pickedAccount && !a.full)) pickedAccount = "";   // nor such an account with room
  startSig = ""; paintAll();
}
function pickAccount(name) {
  const a = acctCards().find(x => x.name === name);
  if (!a || a.full) return;
  pickedAccount = name;
  if (trouble && trouble.acct) clearTrouble();
  startSig = ""; paintAll();
}
const acctWhen = ts => {
  if (!ts) return "?";
  try { return new Date(ts * 1000).toLocaleString(uiLang === "el" ? "el-GR" : "en-GB", {weekday: "short", hour: "2-digit", minute: "2-digit", hour12: false}).replace(",", ""); }
  catch { return "?"; }
};
// The share of the week used, as a ring with the number inside (36 px, like a persona's picture).
// An account's mark: its first letter in a square, tinted like the Who answers pictures (red when full).
function acctMark(a) {
  const m = document.createElement("span"); m.className = "sart amark" + (a.full ? " full" : ""); m.setAttribute("aria-hidden", "true");
  m.textContent = (a.name || "?").slice(0, 1).toUpperCase();
  return m;
}
// The share of the week used, as a straight bar under the line that says it: blue, amber from 80 %, red when full.
function acctMeter(a) {
  const pct = typeof a.percent === "number" ? Math.max(0, Math.min(100, a.percent)) : null;
  const m = document.createElement("span"); m.setAttribute("aria-hidden", "true");
  m.className = "ameter" + (a.full ? " full" : pct !== null && pct >= 80 ? " high" : "");
  m.dataset.pct = pct === null ? "" : String(Math.round(pct));
  const f = document.createElement("i"); f.style.width = (pct === null ? 0 : pct) + "%"; m.append(f);
  return m;
}
function paintStartAcct() {
  const sec = $("startacctsec"), box = $("startacct"), cards = acctCards();
  sec.hidden = cards.length === 0;
  if (!cards.length) { box.replaceChildren(); return; }
  const now = acctChoice();
  box.replaceChildren(...cards.map(a => {
    const b = document.createElement("button"); b.type = "button"; b.className = "srow"; b.dataset.account = a.name;
    b.setAttribute("role", "radio"); b.setAttribute("aria-checked", String(a.name === now));
    if (a.full) { b.setAttribute("aria-disabled", "true"); b.dataset.full = "true"; }
    const about = a.full ? t("start.acct.full", {when: acctWhen(a.resets_at)})
      : typeof a.percent === "number" ? t("start.acct.used", {pct: Math.round(a.percent), when: acctWhen(a.resets_at)}) : t("start.acct.unknown");
    const text = whoText({name: a.name, about}); text.append(acctMeter(a));
    b.append(acctMark(a), text); b.insertAdjacentHTML("beforeend", TICK);
    b.onclick = () => pickAccount(a.name);
    return b;
  }));
}
const cleanLine = x => String(x || "").trim().replace(/[.;]+$/, "");
// The assistants of the list: Claude first, then each persona with its picture and its one line.
function whoRows() {
  return [{id: "", name: t("who.claude"), about: t("start.claude.about"), ok: true, art: CLAUDE_MARK},
    ...whoCards().map(c => ({id: c.id, name: c.name, ok: !!c.available, img: c.image || "/static/persona-192.png",
      about: c.available ? cleanLine(c.about) || t("start.persona.about") : c.why ? t("start.off", {why: cleanLine(c.why)}) : t("start.offnow")}))];
}
function whoArt(r) {
  if (r.art) { const w = document.createElement("span"); w.innerHTML = r.art; return w.firstChild; }
  const img = document.createElement("img"); img.className = "sart"; img.alt = ""; img.src = r.img; img.width = 36; img.height = 36; img.setAttribute("aria-hidden", "true");
  return img;
}
function whoText(r) {
  const box = document.createElement("span"); box.className = "stext";
  const b = document.createElement("b"); b.textContent = r.name;
  const s = document.createElement("span"); s.textContent = r.about;
  box.append(b, s); return box;
}
function paintStartWho(refocus) {
  const list = $("startwho"), rows = whoRows(), picked = rows.find(r => r.id === pickedPersona) || rows[0];
  const fold = rows.length >= WHO_FOLD_AT && !whoOpen;
  list.setAttribute("role", fold ? "group" : "radiogroup");
  list.classList.toggle("folded", fold);
  if (fold) {
    const b = document.createElement("button"); b.type = "button"; b.className = "srow fold"; b.setAttribute("aria-expanded", "false"); b.setAttribute("aria-controls", "startwho");
    b.append(whoArt(picked), whoText(picked));
    const n = document.createElement("span"); n.className = "sright"; n.textContent = t("start.many", {n: rows.length}); n.insertAdjacentHTML("beforeend", CHEVRON);
    b.append(n);
    b.setAttribute("aria-label", picked.name + ", " + t("start.many", {n: rows.length}));
    b.onclick = () => { whoOpen = true; startSig = ""; paintAll(); const first = $("startwho").querySelector('[aria-checked="true"]'); if (first) first.focus(); };
    list.replaceChildren(b);
    if (refocus) b.focus();
    return;
  }
  list.replaceChildren(...rows.map(r => {
    const b = document.createElement("button"); b.type = "button"; b.className = "srow"; b.dataset.who = r.id;
    b.setAttribute("role", "radio"); b.setAttribute("aria-checked", String(picked === r));
    if (!r.ok) b.setAttribute("aria-disabled", "true");
    b.append(whoArt(r), whoText(r)); b.insertAdjacentHTML("beforeend", TICK);
    b.onclick = () => pickPersona(r.id);
    return b;
  }));
  if (refocus) { const on = list.querySelector('[aria-checked="true"]'); if (on) on.focus(); }
}
function paintStartWhere() {
  const sec = $("startwheresec"), box = $("startwhere");
  sec.hidden = !twoMachines();
  if (!twoMachines()) { box.replaceChildren(); return; }
  const now = machineChoice();
  box.replaceChildren(...machines.map(m => {
    const b = document.createElement("button"); b.type = "button"; b.className = "tile"; b.dataset.machine = m.name;
    b.setAttribute("role", "radio"); b.setAttribute("aria-checked", String(m.name === now));
    const asleep = m.up === false;
    if (asleep) { b.setAttribute("aria-disabled", "true"); b.dataset.asleep = "true"; }
    const img = document.createElement("img"); img.className = "tpic"; img.alt = ""; img.width = 64; img.height = 64; img.setAttribute("aria-hidden", "true");
    img.src = "/static/machine-" + machineLook(m) + ".png";
    const name = document.createElement("b"); name.className = "tname"; name.textContent = m.name;
    const line = document.createElement("span"); line.className = "tline"; line.textContent = t(m.here ? "start.m.here" : "start.m.peer");
    b.append(img, name, line);
    if (asleep) { const tag = document.createElement("span"); tag.className = "ttag"; tag.textContent = t("start.m.asleep"); b.append(tag); }
    else b.insertAdjacentHTML("beforeend", TICK.replace('class="stick"', 'class="ttick"'));
    b.onclick = () => pickMachine(m.name);
    return b;
  }));
}
// A chip beside the title shows its whole word or nothing: one squeezed to a pill with a letter in it read as broken
// (12 December 2026). The title shrinks first; then the machine chip goes, then the persona's. Measured only when the
// width or a word changes, and in one go, so nothing flickers.
let chipSig = "";
function fitChips() {
  const chips = [$("mchip"), $("pchip")].filter(Boolean), topic = $("topic");
  const sig = [innerWidth, topic && topic.textContent, ...chips.map(c => c.hidden + c.textContent)].join("§");
  if (sig === chipSig) return;
  chipSig = sig;
  chips.forEach(c => c.classList.remove("squeezed"));
  // The title gives way first, down to 40 % of the row (the CSS); a header that still does not fit hides the machine's
  // chip, then the persona's. A chip that is shown is never cut.
  const head = topic && topic.parentElement, over = () => head && head.scrollWidth > head.clientWidth + 1;
  for (const c of chips) if (!c.hidden && (over() || c.scrollWidth > c.clientWidth + 1)) c.classList.add("squeezed");
}
// Measured again when the header's own width changes (the window, the panel's grip) and once the fonts have loaded.
const refitChips = () => { chipSig = ""; fitChips(); };
if (typeof ResizeObserver === "function" && $("topic")) new ResizeObserver(refitChips).observe($("topic").parentElement);
else if (typeof addEventListener === "function") addEventListener("resize", refitChips);
if (typeof document !== "undefined" && document.fonts && document.fonts.ready) document.fonts.ready.then(refitChips, () => {});
// From the foot's paint: the chip of the persona and of the machine beside the title, and the Start section while it is shown.
function paintWho() {
  const p = personaOf(), chip = $("pchip"), box = $("start");
  if (!chip || !box) return;
  chip.hidden = !p;
  if (p && chip.textContent !== p.name) { chip.textContent = p.name; chip.title = p.name; }
  const on = startOn(), mc = $("mchip"), machine = on && twoMachines() ? machineChoice() : CFG.machine;
  const acct = view.account_name || CFG.accountName;   // the state says it too, so a switch shows at once
  const place = machine && !on && acct ? machine + " \u00b7 " + acct : machine;   // once the note runs: "main · sandy"
  if (mc && place) { if (mc.textContent !== place) { mc.textContent = place; mc.title = t("mchip.title", {name: place}); } mc.hidden = false; }
  fitChips();
  box.hidden = !on; $("app").toggleAttribute("data-start", on);
  const sig = on ? [uiLang, pickedPersona, whoOpen, whoCards().map(c => c.id + c.name + (c.available ? "+" : "-") + c.about + c.why).join(","), JSON.stringify(machines), machineChoice(), pickedAccount, acctChoice()].join("§") : "";
  if (sig === startSig) return;
  const hadFocus = box.contains(document.activeElement);
  startSig = sig;
  if (!on) { $("startwho").replaceChildren(); $("startwhere").replaceChildren(); $("startacct").replaceChildren(); return; }
  paintStartWho(hadFocus); paintStartWhere(); paintStartAcct();
}
// A persona's sources under its answer: links, opened in a tab of their own and never read aloud. Only http and https links are drawn.
function buildSources(list) {
  const row = document.createElement("div"); row.className = "srcs"; row.setAttribute("role", "list"); row.setAttribute("aria-label", t("src.name"));
  for (const s of list) {
    if (s && s.kind === "meeting" && !s.url) {   // from the meeting itself: a chip with no link
      const chip = document.createElement("span"); chip.className = "chip"; chip.setAttribute("role", "listitem"); chip.textContent = s.title || t("mt.title");
      row.append(chip); continue;
    }
    if (!s || !/^https?:\/\//i.test(String(s.url || ""))) continue;
    const a = document.createElement("a"); a.href = s.url; a.target = "_blank"; a.rel = "noopener noreferrer"; a.setAttribute("role", "listitem");
    a.textContent = s.title || s.url;
    const what = [s.kind, s.detail].filter(Boolean).join(", ");
    if (what) { const k = document.createElement("small"); k.textContent = what; a.append(k); }
    row.append(a);
  }
  return row;
}
function buildKept(s) {
  const p = document.createElement("p"); p.className = "kept"; const who = personaOf();
  p.textContent = t("kept", {who: who ? who.name : "", kind: s.kind || t("kept.item"), id: s.id});
  return p;
}

// ---- Copy, Refine, Send -------------------------------------------------------------------------------------------
// A dictated note's recording is being turned into words: the field shows them as heard so far, and the words heard replace it.
const heardComing = () => DICTATE && busy && endMode !== "send";
const actsOn = () => !heardComing() && !CFG.readonly && !view.ended && !recorder && !!$("text").value.trim();
function paintActs() {
  paintAttach(); paintAsk(); paintWho(); paintAcctCard();
  $("actrefine").hidden = !!personaOf();   // Refine is Talk's own Claude run: a persona's note has none
  const on = actsOn(), el = $("acts");
  $("actcopy").hidden = !on;   // Copy is a row of the tools behind + (call-drawer.js)
  if (el.hidden === !on) return;
  el.hidden = !on;
}
async function copyWords(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch {}
  const ta = document.createElement("textarea"); ta.value = text; ta.style.cssText = "position:fixed;opacity:0";
  document.body.append(ta); ta.select();
  let ok = false; try { ok = document.execCommand("copy"); } catch {}
  ta.remove(); return ok;
}
async function actCopy() {
  const text = $("text").value.trim(); if (!text) return;
  try { await ensureCall(); } catch (err) { callTrouble(err, actCopy); return; }   // the words are kept with a note
  await saveField();
  emit("talk:copy", {text});
  if (await copyWords(text)) noteSend(t("act.copied")); else noteSend(t("act.copyfail"), "warn");
}
async function actRefine() {
  const raw = $("text").value, text = raw.trim(); if (!text) return;
  try { await ensureCall(); } catch (err) { callTrouble(err, actRefine); return; }
  await saveField();
  const detail = {text, handled: false};
  emit("talk:refine", detail);   // whatever else answers a Refine takes the words from the event and sets handled
  if (detail.handled) return;
  // Otherwise Talk's own Claude run does: the words go as a turn marked refine, and the recipe is what Claude is given with them.
  if (await sendWords(text, {refine: true})) { clearSent(raw); fitText(); }
}
$("actcopy").onclick = actCopy;
$("actrefine").onclick = actRefine;
$("actsend").onclick = () => sendText();

// ---- a past note --------------------------------------------------------------------------------------------------
// The conversation of a note that ended, drawn by the page's own conversation code from the note's record, with its three
// copies where the field was. There is no call behind it: nothing is polled, claimed or sent.
let pastNote = null;
async function readNote() {
  const id = CFG.note && CFG.note.id;
  try {
    const r = await fetch("/api/notes/" + encodeURIComponent(id), {cache: "no-store"});
    const b = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(b.error || t("http", {code: r.status}));
    pastNote = b;
  } catch (err) { setTrouble(t(CFG.kind === "talked" ? "note.loadfail.session" : "note.loadfail", {why: err.message}), t("trouble.again"), readNote); return; }
  let n = 0; const entries = pastNote.entries.map(e => e.who === "claude" ? {...e, n: ++n, speech: "skipped"} : e);
  view = {v: 1, entries, working: false, stalled: false, listening: false, activity: [], turn: {entries: [], earlier: 0},
          ended: pastNote.note.ended || "closed", heard_upto: 1e9, acks: [], calls: []};
  seen = new Set(entries.filter(e => e.who === "claude").map(e => e.id));
  paintAll(); paintNoteBar();
}
function noteCopy(what) {
  const text = what === "text" ? pastNote.text : what === "prompt" ? pastNote.prompt : pastNote.note.attach;
  if (!text) return;
  copyWords(text).then(ok => noteSend(t(ok ? "act.copied" : "act.copyfail"), ok ? "" : "warn"));
}
function paintNoteBar() {
  if (!pastNote) return;
  const row = {text: ["notecopytext", !!pastNote.text.trim(), "note.notext"], prompt: ["notecopyprompt", !!pastNote.prompt.trim(), "note.noprompt"],
               attach: ["notecopyattach", !!pastNote.note.attach, "note.noattach"]};
  for (const [what, [id, ok, why]] of Object.entries(row)) {
    const b = $(id); b.disabled = !ok; b.title = ok ? "" : t(why);
    b.onclick = () => noteCopy(what);
  }
}

// ---- a turn sent by a press ----------------------------------------------------------------------------------------
// Refine and a press on a question card send words that are not in the field's own Send path: the field is cleared only when the
// turn went (Refine), and a card's press leaves whatever is typed in the field alone.
async function sendWords(text, extra = {}) {
  text = String(text || "").trim(); if (!text) return false;
  try { await ensureCall(); } catch (err) { callTrouble(err, () => sendWords(text, extra)); return false; }
  takeFloor(null);
  try {
    const resp = await api("/api/say", {method: "POST", body: JSON.stringify({text, ...extra}), headers: {"Content-Type": "application/json"}});
    const body = await resp.json().catch(() => ({}));
    if (!resp.ok) { showError(body.error || t("w.fail.http", {code: resp.status})); noteSend(t("w.notsent"), "warn"); return false; }
    clearNoteLine(); release(); if (!audio.paused) audio.pause(); view.v = -1;
    turnSent({via: "typed", text, entry: body.entry ? body.entry.id : null});
    if (wake) wake();
    return true;
  } catch (err) { showError(t("w.fail", {why: err.message})); noteSend(t("w.notsent"), "warn"); return false; }
}

// ---- the attach line -----------------------------------------------------------------------------------------------
// Once a Claude session answers this note, a button in the header copies the exact line that continues it in a terminal. It is
// used now and then, so it takes no room above the message field.
function paintAttach() {
  const line = (!CFG.readonly && view.attach) || "", btn = $("attachbtn");
  btn.hidden = !line;
  btn.dataset.line = line;
}
$("attachbtn").onclick = () => { const line = $("attachbtn").dataset.line; if (line) copyWords(line).then(ok => noteSend(t(ok ? "act.copiedattach" : "act.copyfail"), ok ? "" : "warn")); };

// ---- a question card -----------------------------------------------------------------------------------------------
// [[ask: question | choice | choice]] ends an answer with a card under it. A press is the reader's next turn, so the card is
// there only while that answer is the newest thing in the call. The same card asks which project folder Start work means.
let askSent = null;   // the answer whose card was pressed: its turn is sent, so a second tap before the next poll sends nothing
let startAsk = null, askBusy = false, askSig = "";
function askOf() {
  if (CFG.readonly || view.ended) return null;
  if (startAsk) return {question: startAsk.question, choices: startAsk.choices, start: true};
  const last = view.entries.filter(e => e.who === "you" || e.who === "claude").pop();
  return last && last.who === "claude" && last.ask && last.id !== askSent ? last.ask : null;
}
function paintAsk() {
  const ask = askOf(), card = $("askcard");
  const sig = ask ? [uiLang, ask.question, ask.choices.join("|"), askBusy].join("§") : "";
  if (sig === askSig) return;
  askSig = sig;
  card.hidden = !ask;
  if (!ask) { card.replaceChildren(); return; }
  const q = document.createElement("p"); q.className = "sq"; q.textContent = ask.question;
  const row = document.createElement("div"); row.className = "sbtns";
  for (const label of ask.choices) {
    const b = document.createElement("button"); b.type = "button"; b.className = "btn"; b.textContent = label; b.disabled = askBusy;
    b.onclick = () => pressAsk(ask, label);
    row.append(b);
  }
  card.replaceChildren(q, row);
}
// The note's account is full (board 3 of the account mock-up): a card over the field says so and offers each other account with room,
// each as its own button. The words the person said wait as the turn. Only a press moves the note (POST /api/account); the card
// never switches by itself, and the server refuses a full or unknown name.
let acctCardSig = "", acctMoving = false, acctMoveError = "";
const acctCardOf = () => { const c = view.account_card; return c && c.account && !view.ended && !CFG.readonly ? c : null; };
function paintAcctCard() {
  const c = acctCardOf(), card = $("acctcard");
  const others = c && Array.isArray(c.others) ? c.others.filter(o => o && o.name) : [];
  const sig = c ? [uiLang, c.account, c.until, JSON.stringify(others), acctMoving, acctMoveError].join("§") : "";
  if (sig === acctCardSig) return;
  acctCardSig = sig;
  card.hidden = !c;
  if (!c) { card.replaceChildren(); return; }
  const head = document.createElement("p"); head.className = "ah";
  head.textContent = c.until ? t("acctc.full", {name: c.account, when: acctWhen(c.until)}) : t("acctc.full.now", {name: c.account});
  const one = others.length === 1 ? others[0] : null;
  const pct = o => typeof o.percent === "number" ? Math.round(o.percent) : null;
  const body = document.createElement("p"); body.className = "ab";
  body.textContent = !others.length ? t("acctc.none")
    : one ? (pct(one) === null ? t("acctc.one.nopct", {other: one.name}) : t("acctc.one", {other: one.name, pct: pct(one)}))
    : t("acctc.many");
  const text = document.createElement("div"); text.className = "atx"; text.append(head, body);
  if (acctMoveError) { const e = document.createElement("p"); e.className = "ae"; e.textContent = t("acctc.failed", {why: acctMoveError}); text.append(e); }
  const btns = document.createElement("div"); btns.className = "abtns";
  for (const o of others) {
    const b = document.createElement("button"); b.type = "button"; b.className = "abtn"; b.dataset.account = o.name; b.disabled = acctMoving;
    const label = document.createElement("span"); label.textContent = t("acctc.go", {name: o.name});
    if (one) b.append(label);
    else {   // several: each is a row with its mark, its line and its bar, as the Start page's Account rows are
      b.classList.add("row");
      const rt = document.createElement("span"); rt.className = "rt"; rt.append(label);
      if (pct(o) !== null) { const sm = document.createElement("small"); sm.textContent = t("acctc.used", {pct: pct(o)}); rt.append(sm); }
      rt.append(acctMeter(o)); b.append(acctMark(o), rt);
    }
    b.onclick = () => pressAccount(o.name);
    btns.append(b);
  }
  card.dataset.n = String(others.length);
  card.replaceChildren(text, ...(others.length ? [btns] : []));
}
async function pressAccount(name) {
  if (acctMoving) return;
  acctMoving = true; acctMoveError = ""; paintAcctCard();
  try {
    const r = await api("/api/account", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({account: name})});
    const b = await r.json().catch(() => ({}));
    if (r.ok) { CFG.accountName = b.account || name; view.account_card = null; view.account_name = CFG.accountName; announce(t("acctc.go", {name: CFG.accountName})); }
    else acctMoveError = b.error || String(r.status);
  } catch (err) { acctMoveError = String(err && err.message || err); }
  acctMoving = false; paintAll();
}
async function pressAsk(ask, label) {
  if (askBusy) return;
  askBusy = true; paintAsk();
  try {
    if (ask.start) await startWork(label);
    else {
      const from = view.entries.filter(e => e.who === "you" || e.who === "claude").pop();
      if (await sendWords(label, {answering: ask.question}) && from) askSent = from.id;
    }
  } finally { askBusy = false; paintAsk(); }
}

// ---- a refined prompt ----------------------------------------------------------------------------------------------
// The prompt arrives as an answer that is not spoken: its words bare, with Copy and Start work under them.
function buildPromptActs(entry) {
  const row = document.createElement("div"); row.className = "pacts";
  const copy = document.createElement("button"); copy.type = "button"; copy.className = "act"; copy.textContent = t("act.promptcopy");
  copy.onclick = () => copyWords(entry.text).then(ok => noteSend(t(ok ? "act.copied" : "act.copyfail"), ok ? "" : "warn"));
  const go = document.createElement("button"); go.type = "button"; go.className = "act go"; go.textContent = t("act.startwork");
  go.onclick = () => startWork();
  if (CFG.readonly) { row.append(copy); return row; }   // a past note has no call to start work from; its prompt can still be copied
  row.append(copy, go);
  return row;
}
// Start work opens a new note in a project folder, with the prompt as its first turn. With no folder named the server answers with
// the folders to choose from, and the choice comes back here as the card's press.
let startBusy = false;   // a second tap must not start the work twice
window.addEventListener("pageshow", () => { startBusy = false; });   // back from the new note
async function startWork(folder) {
  if (startBusy) return;
  startBusy = true;
  let gone = false;
  try {
    const r = await api("/api/start-work", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(folder ? {folder} : {})});
    const b = await r.json().catch(() => ({}));
    if (!r.ok) { showError(t("act.startfail", {why: b.error || t("http", {code: r.status})})); startAsk = null; paintAsk(); return; }
    if (b.ask) { startAsk = b.ask; paintAsk(); return; }
    startAsk = null; paintAsk();
    noteSend(t("act.started", {folder: b.folder}));
    gone = true; location.assign(b.path);
  } catch (err) { showError(t("act.startfail", {why: err.message})); startAsk = null; paintAsk(); }
  finally { if (!gone) startBusy = false; }
}
