// Which voice reads the answers aloud, in the settings, in plain words: no machine, no profile, nothing an owner needs.
// Azure is quick to start and billed per character; the local engine is free and about as slow to make an answer as to say it.
function engineText() {
  if (CFG.engine === "Azure") {
    const ava = /^[a-z]{2}-[A-Z]{2}-([A-Z][a-z]+)/.exec(CFG.voice || "");
    const words = t("voice.cloud");
    if ((CFG.voices || []).length) return words.charAt(0).toUpperCase() + words.slice(1);   // under the list: a sentence of its own
    return (ava ? ava[1] : CFG.voice) + ", " + words;
  }
  return t("voice.local");
}
if (CFG.engine) { $("engine").textContent = engineText(); $("engine").hidden = false; }
// The Speech service card in Settings: which key speaks and who pays. Read only; the server sends the vault entry's id
// (CFG.account), never the key, and nothing here changes it. Shared with another tool: amber.
function paintAccount() {
  const a = CFG.account, card = $("acct");
  if (!a || !a.provider) { card.hidden = true; return; }
  const shared = (a.shared_with || []).length > 0;
  card.hidden = false;
  card.classList.toggle("warn", a.described && shared);
  $("acctai").textContent = a.provider.slice(0, 2);
  $("acctname").textContent = a.provider + (a.resource ? " · " + a.resource : "");
  $("acctwhere").textContent = [a.region, a.tier].filter(Boolean).join(" · ");
  $("acctwhere").hidden = !$("acctwhere").textContent;
  $("acctbill").textContent = a.billed_to ? t("acct.billed", {who: a.billed_to}) : (a.described ? t("acct.billed.none") : "");
  $("acctbill").hidden = !$("acctbill").textContent;
  $("acctkey").textContent = a.key ? t("acct.key", {key: a.key}) + (shared ? "" : t("acct.own")) : "";
  $("acctkey").hidden = !a.key;
  const warn = $("acctwarn");
  warn.textContent = !a.described ? t("acct.unknown") : shared ? t("acct.shared", {names: a.shared_with.join(", ")}) : "";
  warn.hidden = !warn.textContent;
}
paintAccount();
// ---- the voice: the engine's voices to pick from, the choice kept on this origin ------------------
// The server makes each answer's audio as the answer arrives, so the choice is sent to it: when the page
// opens and whenever it changes. Answers already made keep the voice they were made in. A voice's sample
// is a few words, made once by the server and kept.
const VOICES = CFG.voices || [];
let voice = CFG.voice;
const sample = new Audio();
function relabelHear(b) { const text = t("voice.hear", {name: b.dataset.name}); b.setAttribute("aria-label", text); b.title = text; }
function paintVoices() {
  for (const b of $("voices").querySelectorAll(".vpick")) b.setAttribute("aria-checked", String(b.dataset.voice === voice));
  const v = VOICES.find(x => x.id === voice);
  $("voicecur").textContent = v ? v.name : "";
}
// The Voice row opens its list in place and a choice closes it, as a picker in the iPhone's Settings does.
function openVoices(open) { $("voices").hidden = !open; $("voicerow").setAttribute("aria-expanded", String(open)); }
$("voicerow").onclick = () => openVoices($("voices").hidden);
function chooseVoice(id, send = true) {
  voice = id; store.set("voice", id); paintVoices();
  if (send && CFG.token) api("/api/voice", {method: "POST", body: JSON.stringify({voice: id}), headers: {"Content-Type": "application/json"}})
    .then(r => { if (!r.ok) showError(t("voice.failed")); }).catch(() => showError(t("voice.failed")));
}
if (VOICES.length) {
  for (const v of VOICES) {
    const row = document.createElement("div"); row.className = "vrow";
    const pick = document.createElement("button"); pick.type = "button"; pick.className = "vpick"; pick.dataset.voice = v.id;
    pick.setAttribute("role", "radio"); pick.append(v.name);
    const note = document.createElement("small"); note.textContent = v.note; pick.append(note);
    pick.onclick = () => { chooseVoice(v.id); setTimeout(() => openVoices(false), 220); };   // the tick is seen, then the list folds
    const hear = document.createElement("button"); hear.type = "button"; hear.className = "ib";
    hear.dataset.name = v.name; relabelHear(hear);
    hear.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M7 5v14l12-7z"/></svg>';
    hear.onclick = () => {
      sample.src = (CFG.call ? "/c/" + encodeURIComponent(CFG.call) : "") + "/voice/" + encodeURIComponent(v.id);   // no call yet: the home route
      sample.play().catch(() => showError(t("voice.sample")));
    };
    row.append(pick, hear); $("voices").append(row);
  }
  $("voicerow").hidden = false;
  const kept = store.get("voice", null);
  if (kept && kept !== voice && VOICES.some(v => v.id === kept)) chooseVoice(kept, !!CFG.token);   // no call yet: ensureCall sends it
  paintVoices();
}

// ---- the theme: light, dark, or the system's ------------------------------
// <html> always carries data-theme; the head script set it before the first paint. Until the user picks one, the page is light.
const darkMq = matchMedia("(prefers-color-scheme: dark)");
let theme = ["light", "dark", "system"].includes(store.get("theme", "light")) ? store.get("theme", "light") : "light";
let bdReady = false;        // the backdrop list below is defined: the status bar colour can be read from it
function applyTheme() {
  const t = theme === "dark" || (theme === "system" && darkMq.matches) ? "dark" : "light";
  document.documentElement.dataset.theme = t;
  if (bdReady) paintBar();
  toStage({type: "stage:theme", theme: t});
  for (const b of $("theme").children) b.setAttribute("aria-pressed", String(b.dataset.choice === theme));
}
for (const b of $("theme").children) b.onclick = () => { theme = b.dataset.choice; store.set("theme", theme); applyTheme(); };
darkMq.addEventListener("change", () => { if (theme === "system") applyTheme(); });

// ---- the backdrop: the page's ground and grain (@petmakris/backdrop, served as backdrop.min.css). One setting, a preset: each is a
// pair, a ground for the light theme and its partner for the dark, and the class bd-preset-<id> follows data-theme by itself. The
// list and its swatch colours are BD_PRESETS below (the library's presets); Mist until the user picks another in Settings > Display.
const BD_PRESETS = [["mist", "rgb(229 232 235)", "#2c2c2a"], ["mist-lit", "rgb(229 232 235)", "#2c2c2a"], ["haze", "rgb(233 236 240)", "#2c2c2a"],
  ["frost", "hsl(215 22% 94%)", "hsl(196 52% 4.8%)"], ["snow", "hsl(216 24% 97.5%)", "hsl(196 52% 4.8%)"], ["slate", "#BCC4CF", "#2F3542"],
  ["slate-lit", "#BCC4CF", "#2F3542"], ["storm", "#BCC4CF", "#4A5262"], ["night", "hsl(215 22% 94%)", "#0D0E13"], ["plain", "rgb(229 232 235)", "#2c2c2a"]];
let bdPreset = BD_PRESETS.some(p => p[0] === store.get("bdPreset", "mist")) ? store.get("bdPreset", "mist") : "mist";
bdReady = true;
// The phone's status bar (meta theme-color) takes the page's ground in the theme shown, so the installed app is one surface, not
// a blue bar over a grey page.
function barColor() {
  const p = BD_PRESETS.find(x => x[0] === bdPreset) || BD_PRESETS[0];
  return document.documentElement.dataset.theme === "dark" ? p[2] : p[1];
}
function paintBar() { const meta = document.querySelector('meta[name="theme-color"]'); if (meta) meta.content = barColor(); }
const bdKey = id => "set.bg." + id.replace("-", "");   // each preset's name in the word table
const bdSwatch = (el, p) => { el.style.background = `linear-gradient(90deg, ${p[1]} 50%, ${p[2]} 50%)`; };
function applyBackdrop() {
  const keep = document.body.className.split(/\s+/).filter(c => c && !/^bd(-|$)/.test(c));
  document.body.className = keep.concat(["bd", "bd-preset-" + bdPreset]).join(" ");
  paintBar();
  const list = $("bdlist");
  if (!list.children.length) for (const p of BD_PRESETS) {
    const b = document.createElement("button"); b.type = "button"; b.className = "bdopt"; b.dataset.choice = p[0]; b.setAttribute("role", "radio");
    const sw = document.createElement("span"); sw.className = "pswatch"; sw.setAttribute("aria-hidden", "true"); bdSwatch(sw, p);
    const name = document.createElement("span"); name.className = "bdname";
    b.append(sw, name);
    b.onclick = () => { bdPreset = p[0]; store.set("bdPreset", bdPreset); applyBackdrop(); };
    list.append(b);
  }
  for (const b of list.children) {
    b.setAttribute("aria-checked", String(b.dataset.choice === bdPreset));
    b.querySelector(".bdname").textContent = t(bdKey(b.dataset.choice));
  }
  bdSwatch($("bdcursw"), BD_PRESETS.find(p => p[0] === bdPreset));
  $("bdcurname").textContent = t(bdKey(bdPreset));
}
$("bdrow").onclick = () => { const open = $("bdlist").hidden; $("bdlist").hidden = !open; $("bdrow").setAttribute("aria-expanded", String(open)); };
applyBackdrop();

// ---- the text size: Desk, or TV for reading across a room (the settings, or ?screen=tv in the address) ----
function setScreen(mode, keep = true) {
  screenMode = mode === "tv" ? "tv" : "desk"; if (keep) store.set("screen", screenMode);
  toStage({type: "stage:zoom", zoom: screenMode === "tv" ? TV_ZOOM : 1}); paintAll();
}
const screenParam = new URLSearchParams(location.search).get("screen");
if (screenParam === "tv" || screenParam === "desk") { screenMode = screenParam; store.set("screen", screenMode); }

// ---- the panel: on the left or the right, as wide as dragged ----
const PANEL_W = [300, 640];
let side = store.get("side", "right") === "left" ? "left" : "right";
let panelW = Math.min(PANEL_W[1], Math.max(PANEL_W[0], Number(store.get("panelW", 380)) || 380));
function paintPanel() {
  $("app").dataset.side = side;
  document.documentElement.style.setProperty("--pw", panelW + "px");
  for (const b of $("side").children) b.setAttribute("aria-pressed", String(b.dataset.choice === side));
}
for (const b of $("side").children) b.onclick = () => { side = b.dataset.choice; store.set("side", side); paintPanel(); };
$("grip").onpointerdown = ev => {
  const grip = $("grip"); grip.setPointerCapture(ev.pointerId); grip.classList.add("on");
  grip.onpointermove = m => {
    const w = side === "left" ? m.clientX : innerWidth - m.clientX;
    panelW = Math.round(Math.min(PANEL_W[1], Math.max(PANEL_W[0], w)));
    paintPanel();
  };
  grip.onpointerup = grip.onpointercancel = () => { grip.onpointermove = null; grip.classList.remove("on"); store.set("panelW", panelW); };
};
paintPanel();
// A click on the stage lands in its own page, which takes the focus away from this one.
window.addEventListener("blur", () => {
  setTimeout(() => { if (openPop && document.activeElement === $("stage")) showPop(null); }, 0);
});

const END_HELP = {tap: "end.help.tap", space: "end.help.space", mic: "end.help.mic"};
const START_KEY = {tap: "cv.start.manual", space: "cv.start.space", mic: "cv.start.mic"};
function paintSettings() {
  const on = (box, v) => { for (const b of $(box).children) b.setAttribute("aria-pressed", String(b.dataset.choice === String(v))); };
  for (const b of $("speeds").children) b.setAttribute("aria-pressed", String(Number(b.dataset.speed) === speed));
  for (const b of $("lang").children) b.setAttribute("aria-pressed", String(b.dataset.lang === language));
  $("autoplay").setAttribute("aria-pressed", String(autoplay));
  for (const id of ["autoplay", "focusonly"]) $(id).disabled = !!hf;   // hands-free sets both for its call; they are the user's again when it ends
  $("follow").setAttribute("aria-pressed", String(follow)); $("follow").disabled = !CFG.stageUrl;
  on("endmode", endMode); for (const b of $("endmode").children) b.disabled = !!recorder || !!hf;   // a recording ends first; hands-free holds it for its call
  $("delayrow").hidden = endMode === "manual"; $("howrow").hidden = endMode !== "manual";
  $("delaylabel").dataset.t = endMode === "stop" ? "set.delay.stop" : "set.delay.send"; $("delaylabel").textContent = t($("delaylabel").dataset.t);
  $("delayval").textContent = endDelay; $("delay").value = endDelay; $("delay").style.setProperty("--p", ((endDelay - 1) / 9 * 100) + "%");
  on("talkhow", talkHow);
  $("endhelp").textContent = t(endMode === "send" ? "end.help.send" : endMode === "stop" ? "end.help.stop" : END_HELP[talkHow]);
  $("app").dataset.how = endMode === "manual" ? talkHow : "";
  if ($("sendkey")) on("sendkey", sendKey);
  on("screen", screenMode);
  $("endlbl").textContent = t(view.ended ? "set.close" : "set.end"); $("end").disabled = closed;
}
for (const s of SPEEDS) {
  const b = document.createElement("button"); b.type = "button"; b.dataset.speed = s; b.textContent = s + "×";
  b.onclick = () => setSpeed(s);
  $("speeds").append(b);
}
$("autoplay").onclick = () => { autoplay = !autoplay; store.set("autoplay", autoplay); paintSettings(); };
$("converse").onclick = () => { if (swallowClick) { swallowClick = false; return; } talkPress(); };
for (const b of $("endmode").children) b.onclick = () => setEndMode(b.dataset.choice);
$("delay").oninput = () => { const v = Number($("delay").value); endDelay = Math.min(10, Math.max(1, Number.isFinite(v) ? Math.round(v) : DELAY_DEFAULT)); store.set("endDelay", endDelay); paintSettings(); paintAll(); };
for (const b of $("talkhow").children) b.onclick = () => { talkHow = b.dataset.choice; store.set("talkHow", talkHow); paintAll(); };
$("geardone").onclick = ev => { ev.stopPropagation(); showPop(null); };
// ---- the keys ----------------------------------------------------------------------
// Every shortcut of the page is in this list, once: the Keys sheet (#pKeys) is built from it, and test_call_input.py presses
// each row. Letters belong to the message field (a key typed anywhere lands in it), so the
// shortcuts that are not Space, the arrows or ? are Alt chords, read from the physical key (ev.code: Option types a
// character on a Mac). Every key does what a visible button does.
const KEYS = [
  {group: "g.listen", rows: [
    {id: "play", keys: ["Space"], what: "k.play"},
    {id: "sentence", keys: ["←", "→"], what: "k.sentence"},
    {id: "speed", keys: ["Alt", "S"], what: "k.speed"}]},
  {group: "g.move", rows: [
    {id: "message", keys: ["Alt", "M"], what: "k.message"},
    {id: "player", keys: ["Alt", "P"], what: "k.player"},
    {id: "voice", keys: ["Alt", "V"], what: "k.voice"},
    {id: "keys", keys: ["?"], what: "k.keys"},
    {id: "close", keys: ["Esc"], what: "k.close"}]},
  {group: "g.talk", rows: [
    {id: "send", keys: ["Enter"], what: "k.send"},
    {id: "newline", keys: ["Shift", "Enter"], what: "k.newline"},
    {id: "keep", keys: ["Esc"], what: "k.keep"},
    {id: "hold", keys: ["Space"], what: "k.hold"},
    {id: "talk", keys: ["Alt", "T"], what: "k.talk"}]},
];
const ALT_KEYS = {KeyS: "speed", KeyM: "message", KeyP: "player", KeyV: "voice", KeyT: "talk"};
function buildKeys() {
  // `key` names the words in the table (call-i18n.js): the element keeps it in data-t, so a change of language puts the new words in
  const pop = $("pKeys"), make = (tag, cls, text, key) => { const e = document.createElement(tag); if (cls) e.className = cls; if (key) { e.dataset.t = key; e.textContent = t(key); } else if (text) e.textContent = text; return e; };
  const head = make("div", "sheethead"), close = make("button", "done", "", "set.done"); close.type = "button";
  close.onclick = ev => { ev.stopPropagation(); showPop(null); };
  head.append(make("h2", "", "", "keys.title"), close);
  const body = make("div", "sheetbody");
  for (const g of KEYS) {
    body.append(make("h3", "", "", g.group)); const sec = make("div", "group");
    for (const r of g.rows) {
      const row = make("div", "row"), keys = make("span", "kk");
      r.keys.forEach((k, i) => { if (i) keys.append(" "); keys.append(make("kbd", "", k)); });
      row.dataset.key = r.id; row.append(make("span", "kw", "", r.what), keys); sec.append(row);
    }
    body.append(sec);
  }
  body.append(make("p", "knote", "", "keys.note"));
  // Return, or Command+Return, sends: with the second, Return stays a new line.
  body.append(make("h3", "", "", "keys.sendwith"));
  const grp = make("div", "group"), srow = make("div", "srow"), seg = make("div", "segc");
  seg.classList.add("wide");
  seg.id = "sendkey"; seg.setAttribute("role", "group"); seg.dataset.tAria = "keys.sendwith"; seg.setAttribute("aria-label", t("keys.sendwith"));
  for (const [choice, key] of [["enter", "keys.ret"], ["cmd", "keys.cmdret"]]) {
    const b = make("button", "", "", key); b.type = "button"; b.dataset.choice = choice;
    b.onclick = () => { sendKey = choice; store.set("sendKey", sendKey); paintSettings(); };
    seg.append(b);
  }
  srow.append(seg); grp.append(srow); body.append(grp, make("p", "engine", "", "keys.sendnote"));
  pop.replaceChildren(head, body);
}
buildKeys();
popButton("keysrow", "pKeys");
// Nothing is being typed: the body, an empty message field or a button of the panel has the focus.
const onModeSwitch = () => false;
function keysFree() {
  const at = document.activeElement;
  return !at || at === document.body || (at === $("text") && !$("text").value) || (at.tagName === "BUTTON" && !!at.closest("#panel"))
    || (openPop === "pKeys" && $("pKeys").contains(at));
}
// The keys steer the answer wherever nothing is being typed: on this page, on the stage (which
// passes them on as stage:key), and in the text field while it is empty. False: the key was not used.
function mediaKey(key) {
  if (recorder || openPop || (busy && talkMode !== "live")) return false;
  if (key === " ") {
    const e = shownAnswer();
    if (!current && !(e && e.speech === "ready")) return false;
    togglePlay(); return true;
  }
  if (!current) return false;
  jump(key === "ArrowLeft" ? -1 : 1); return true;
}
const MEDIA_KEYS = new Set([" ", "ArrowLeft", "ArrowRight"]);
document.addEventListener("keydown", ev => {
  if (!MEDIA_KEYS.has(ev.key) || ev.ctrlKey || ev.metaKey || ev.altKey || ev.shiftKey) return;
  if (ev.key === " " && holdsSpace()) return;   // Manual with Hold Space: Space talks, the player keeps its button, Alt+P and the arrows
  if (!keysFree() || (ev.key === " " && onModeSwitch())) return;   // a space on the mode switch is a typed space, not a press
  if (ev.key === " " && ev.repeat) { ev.preventDefault(); return; }
  if (mediaKey(ev.key)) ev.preventDefault();
});
// The Alt chords and ?: before the typing handler below, which skips a key already used.
document.addEventListener("keydown", ev => {
  if (ev.ctrlKey || ev.metaKey) return;
  if (ev.altKey && !ev.shiftKey && ALT_KEYS[ev.code]) { if (runShortcut(ALT_KEYS[ev.code])) ev.preventDefault(); return; }
  if (ev.key === "?" && !ev.altKey && keysFree() && !onModeSwitch()) { ev.preventDefault(); showPop("pKeys"); }
});
// Return sends what is waiting from anywhere on the page, not only inside the field: the speech that is counting down to its send,
// a recording (Done: its words go to the field), else the words in the field. A button or link keeps its own Return. With
// "⌘ Return" chosen (Keys > Send with) only that sends and Return is a new line. Esc keeps a counting-down turn open, else
// discards a recording.
const sendChord = ev => sendKey === "cmd" ? ev.metaKey || ev.ctrlKey : !ev.altKey;
function sendNow(fromField = false) {
  if (fromField && $("text").value.trim()) { sendText(); return true; }
  if (endMode === "send" && live && live.speech && !live.resting && !live.parked) { speechEnds(); return true; }
  if (recorder) { sendRecording(); return true; }
  if ($("text").value.trim()) { sendText(); return true; }
  return false;
}
document.addEventListener("keydown", ev => {
  if (ev.key !== "Enter" || ev.defaultPrevented || ev.shiftKey || ev.isComposing || view.ended || openPop || ev.target === $("text")) return;
  const at = ev.target && ev.target.tagName ? ev.target : document.body;
  if (/^(BUTTON|A|INPUT|SELECT|TEXTAREA|SUMMARY)$/.test(at.tagName) && !(ev.metaKey || ev.ctrlKey)) return;
  if (sendChord(ev) && sendNow()) ev.preventDefault();
});
document.addEventListener("keydown", ev => {
  if (ev.key !== "Escape" || ev.defaultPrevented || openPop) return;
  if (keepOpen()) { ev.preventDefault(); return; }
  if (recorder) { ev.preventDefault(); holdWant = null; dropPieces(stopRecording()); setMode("idle"); }
});
function runShortcut(id) {
  if (id === "speed") { cycleSpeed(); return true; }
  if (id === "message") { $("text").focus(); return true; }
  if (id === "player") { const b = $("playpause"); if (!b || b.closest("[hidden]")) return false; b.focus(); return true; }
  if (id === "voice") { if (!CFG.stageUrl) return false; followAgain(); return true; }
  if (id === "talk") { talkPress(); return true; }
  return false;
}
// The skip links, the first stops of the page: past the stage and every answer, to the message, to the player or to the board in front.
for (const [id, to] of [["skipmsg", "message"], ["skipplay", "player"]]) {
  $(id).onclick = ev => { ev.preventDefault(); runShortcut(to); };
}
// The position slider's arrows are sentence steps, as the left and right keys are; Page Up and Page Down ten seconds.
if ($("seek")) $("seek").addEventListener("keydown", ev => {
  if (ev.key === "ArrowLeft" || ev.key === "ArrowRight") { ev.preventDefault(); if (current) jump(ev.key === "ArrowLeft" ? -1 : 1); }
  else if (ev.key === "PageUp" || ev.key === "PageDown") { ev.preventDefault(); skip(ev.key === "PageUp" ? 10 : -10); }
});
if ("mediaSession" in navigator) {
  const ms = navigator.mediaSession;
  // In live mode a headset's play/pause press mutes and unmutes the open microphone, as the mic button does: on a
  // treadmill the headphones are the only switch in reach. Speaking over an answer still interrupts it.
  const headsetMutes = () => { if (!live || live.suspended || live.parked) return false; setMuted(!live.muted); return true; };
  ms.setActionHandler("play", () => { if (headsetMutes()) return; if (!current) { togglePlay(); return; } readerPlays(current); takeVoice(); wholeSrc(); audio.play().catch(playFailed); });
  ms.setActionHandler("pause", () => { if (!headsetMutes()) audio.pause(); });
  ms.setActionHandler("seekbackward", d => skip(-(d.seekOffset || 10))); ms.setActionHandler("seekforward", d => skip(d.seekOffset || 10));
}

// ---- talking -----------------------------------------------------------
const LANG_NAMES = {auto: null, en: "English", el: "Ελληνικά"};   // Detect is said in the page's language (lang.auto)
for (const code of CFG.languages) {
  const b = document.createElement("button"); b.type = "button"; b.dataset.lang = code;
  if (code === "auto") { b.dataset.t = "lang.auto"; b.textContent = t("lang.auto"); } else b.textContent = LANG_NAMES[code] || code.toUpperCase();
  b.onclick = () => { language = code; store.set("language", code); paintAll(); };
  $("lang").append(b);
}
const BARS = 28, levels = new Array(BARS).fill(0);
$("bars").append(...Array.from({length: BARS}, () => document.createElement("i")));
let meterRaf = 0;
// The voice level drives two glows only, the mic button and the frame's edge, so it is set on those two and never on #app:
// a custom property changed on #app restyles every node of the conversation each frame, which made typing lag in long calls.
function setLvl(v) {
  for (const el of [document.querySelector(".frame"), $("talk"), $("converse")]) {
    if (!el) continue;
    if (v == null) el.style.removeProperty("--lvl"); else el.style.setProperty("--lvl", v);
  }
}
function paintMeter() {
  meterRaf = 0;
  const bars = $("bars").children;
  if (!reduced.matches) for (let i = 0; i < BARS; i++) bars[i].style.height = (4 + levels[i] * 28) + "px";
  setLvl(levels[BARS - 1].toFixed(2));
}
function setMode(mode) {
  busy = mode === "busy";
  if (mode !== "recording") { levels.fill(0); setLvl(null); }
  paintAll();
}

async function startRecording(how = "tap") {
  if (starting) return;
  showPop(null);
  showError(""); showMicNote("");
  const refused = !CFG.token && accountRefusal();   // no account picked: the first press is refused before the microphone is asked
  if (refused) { callTrouble(refused, () => startRecording(how)); return; }
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { showError(t("mic.unavailable")); return; }
  let stream;
  starting = true;
  try { stream = await openMic(); }
  catch (err) { setTrouble(t("mic.none", {why: err.message}), t("trouble.again"), () => startRecording(how)); return; }
  finally { starting = false; }
  clearTrouble();
  if (recorder) { stream.getTracks().forEach(track => track.stop()); return; }
  takeFloor(null);   // the voice plays on while you record: it stops when what you said is sent
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const source = ctx.createMediaStreamSource(stream);
  const node = ctx.createScriptProcessor(4096, 1, 1);
  const chunks = [];
  node.onaudioprocess = ev => {
    const d = ev.inputBuffer.getChannelData(0); chunks.push(new Float32Array(d));
    let peak = 0, sq = 0, n = 0; for (let i = 0; i < d.length; i += 16) { peak = Math.max(peak, Math.abs(d[i])); sq += d[i] * d[i]; n++; }
    if (recorder) recorder.peak = Math.max(recorder.peak, peak);
    // Stop on pause: the microphone closes after the pause, and the words go to the field (never sent).
    if (recorder && endMode === "stop" && !recorder.auto && quietStep(recorder.watch, Math.sqrt(sq / n), d.length / ctx.sampleRate * 1000, endDelay * 1000)) {
      recorder.auto = true; sendRecording();
    }
    // Past the server's limit a recording is refused whole: it ends before that, and its words go to the field.
    if (recorder && (recorder.ms += d.length / ctx.sampleRate * 1000) >= LIVE.hardMs) sendRecording();
    levels.push(Math.min(1, peak * 1.6)); levels.shift();
    if (!meterRaf) meterRaf = requestAnimationFrame(paintMeter);
  };
  source.connect(node); node.connect(ctx.destination);
  const started = Date.now();
  const timer = setInterval(() => $("rectime").textContent = fmt((Date.now() - started) / 1000), 250);
  recorder = {stream, ctx, source, node, chunks, timer, peak: 0, ms: 0, how, locked: false, auto: false, watch: {recent: [], loud: 0, speech: false, voiced: 0, quiet: 0, waited: 0},
              rid: "r" + Math.random().toString(36).slice(2, 12), sent: 0, seq: 0, chain: Promise.resolve(), streaming: true};
  const r = recorder;
  r.base = $("text").value;   // the words in the field before this recording: a dictation adds to them, a Cancel puts them back
  r.pieceTimer = setInterval(() => sendPieces(r), PIECE_MS);
  $("rectime").textContent = "0:00"; setMode("recording");
  if (!CFG.token) ensureCall().catch(err => { if (recorder !== r) return;   // already ended by hand: Done keeps its own recording
    dropPieces(stopRecording()); setMode("idle"); callTrouble(err, () => startRecording(how)); });   // the first press makes the call
  if (how !== "tap" && !holdWant) holdDone(r, holdQuick);   // let go while the microphone was still being asked for
}
// Stop on pause: has the quiet after speech lasted `delayMs`? The room's floor is the quietest moment of the last few seconds, as
// in Live (call-live.js), so a fan never reads as speech. Before any speech the wait is longer (a person takes a breath before
// the first word): no less than LEAD_MS. Speech too short to be a word (a click) does not count, and the wait begins again.
const STOP_WATCH = {startMs: 160, minSpeechMs: 350, leadMs: 8000, maxThr: 0.04};
function quietStep(w, rms, ms, delayMs) {
  w.recent.push(rms); if (w.recent.length * ms > LIVE.floorMs) w.recent.shift();
  // The floor is capped: talking from the first moment would otherwise raise it above the voice itself, and no speech would ever be heard.
  const thr = Math.min(STOP_WATCH.maxThr, Math.max(LIVE.minRms, Math.min(...w.recent) * 3));
  if (!w.speech) {
    w.waited += ms; w.loud = rms > thr ? w.loud + ms : 0;
    if (w.loud >= STOP_WATCH.startMs) { w.speech = true; w.voiced = w.loud; w.quiet = 0; }
    return !w.speech && w.waited >= Math.max(delayMs, STOP_WATCH.leadMs);
  }
  if (rms >= thr * 0.7) { w.voiced += ms; w.quiet = 0; } else w.quiet += ms;
  if (w.quiet < delayMs) return false;
  if (w.voiced >= STOP_WATCH.minSpeechMs) return true;
  w.speech = false; w.loud = 0; w.voiced = 0; w.quiet = 0; w.waited = 0;
  return false;
}

function stopRecording() {
  const r = recorder; recorder = null;
  clearInterval(r.timer); clearInterval(r.pieceTimer); r.node.disconnect(); r.source.disconnect();
  r.stream.getTracks().forEach(track => track.stop()); r.ctx.close();
  return r;
}

// While the user speaks, the recording goes to the server in pieces (16 kHz 16-bit PCM, every PIECE_MS), where the engine
// hears it as it comes (/api/listen/piece): when they press Done, the words are nearly all heard already. The pieces go one
// after another. A piece that fails, or a server whose engine takes only a whole recording ({stream: false}), stops the
// pieces, and Done sends the whole recording to be heard then, as before; Done always sends the whole recording too.
const PIECE_MS = 300;
function sendPieces(r) {
  if (!r.streaming || r.chunks.length <= r.sent) return;
  const pcm = toPcm16(r.chunks.slice(r.sent), r.ctx.sampleRate), seq = r.seq++;
  r.sent = r.chunks.length;
  r.chain = r.chain.then(async () => {
    if (!r.streaming) return;
    try {
      if (!CFG.token) await ensureCall();
      const q = new URLSearchParams({rid: r.rid, seq: String(seq), lang: language, ...(r.over ? r.over() : {})});
      const resp = await api("/api/listen/piece?" + q, {method: "POST", body: pcm.buffer, headers: {"Content-Type": "application/octet-stream"}});
      const b = await resp.json().catch(() => ({}));
      if (!resp.ok || b.stream === false) r.streaming = false;
      else if (typeof b.partial === "string" && r.streaming && !r.closed) {
        if (b.echo === true) { r.heard = ""; hideHeard(); }   // the loudspeaker's own voice heard back: never shown as the user's words
        else { r.heard = b.partial; heardLive(b.partial, r); }
      }
    } catch { r.streaming = false; }
  });
}
// The words heard while the user speaks, in a pale bubble at the foot of the conversation; it goes when the turn is sent,
// set aside, or given up on, and the turn's own bubble takes its place.
function showHeard(text) {
  const el = $("heardnow"); if (!el) return;
  const words = String(text || "").trim();
  el.hidden = !words; el.firstElementChild.textContent = words;
  if (words) el.scrollIntoView({block: "nearest"});
  if (typeof paintHf === "function") paintHf();   // the hands-free cover hides this bubble: it shows the same words as they come
}
function hideHeard() { showHeard(""); }
// A recording given up on (Cancel): the server stops hearing it.
function dropPieces(r) {
  if (r) r.closed = true;
  hideHeard();
  if (r && DICTATE && r.base !== undefined) restoreField(r.base);   // a recording given up on leaves the field as it was
  if (!r || !r.streaming || !r.seq) return;
  r.streaming = false;
  r.chain.then(() => api("/api/listen/piece?" + new URLSearchParams({rid: r.rid, cancel: "1"}), {method: "POST"})).catch(() => {});
}
// Float32 chunks at the microphone's rate as 16 kHz 16-bit PCM: each sample the mean of the ones it stands for.
function toPcm16(chunks, rate) {
  const total = chunks.reduce((n, c) => n + c.length, 0), all = new Float32Array(total);
  let at = 0; for (const c of chunks) { all.set(c, at); at += c.length; }
  const ratio = rate / 16000, n = Math.floor(total / ratio), pcm = new Int16Array(n);
  for (let i = 0; i < n; i++) {
    const a = Math.floor(i * ratio), b = Math.min(total, Math.max(a + 1, Math.floor((i + 1) * ratio)));
    let sum = 0; for (let j = a; j < b; j++) sum += all[j];
    const v = Math.max(-1, Math.min(1, sum / (b - a))); pcm[i] = v < 0 ? v * 0x8000 : v * 0x7FFF;
  }
  return pcm;
}
function toWav(chunks, rate) { return wavOf(toPcm16(chunks, rate)); }
function wavOf(pcm) {
  const buf = new ArrayBuffer(44 + pcm.byteLength), dv = new DataView(buf);
  const str = (o, s) => { for (let i = 0; i < s.length; i++) dv.setUint8(o + i, s.charCodeAt(i)); };
  str(0, "RIFF"); dv.setUint32(4, 36 + pcm.byteLength, true); str(8, "WAVE"); str(12, "fmt ");
  dv.setUint32(16, 16, true); dv.setUint16(20, 1, true); dv.setUint16(22, 1, true); dv.setUint32(24, 16000, true);
  dv.setUint32(28, 32000, true); dv.setUint16(32, 2, true); dv.setUint16(34, 16, true); str(36, "data"); dv.setUint32(40, pcm.byteLength, true);
  new Int16Array(buf, 44).set(pcm);
  return new Blob([buf], {type: "audio/wav"});
}

async function sendRecording() {
  const r = stopRecording();
  setMode("busy");
  sendPieces(r);   // the last piece, then every piece is in before Done asks for the words
  await r.chain;
  const wav = toWav(r.chunks, r.ctx.sampleRate);
  wav.heard = {seconds: r.chunks.reduce((n, c) => n + c.length, 0) / r.ctx.sampleRate, peak: r.peak || 0};  // kept with the recording, for the note when it comes back empty
  wav.live = r.heard || "";   // the words shown while the user spoke: kept if the whole recording comes back with none
  wav.base = r.base;   // the field's words before it: the words heard replace what the recording showed live, never add to it
  r.closed = true;   // the field takes the words now; no later piece paints the bubble again
  await sendWav(wav, r.streaming && r.seq ? {rid: r.rid, pieces: r.seq} : null, r.auto ? "rec.stopped.pause" : "rec.stopped");
}
// "Nothing was heard", said where the mic is: above the field, with how long the recording was and whether the microphone gave
// any signal at all (a peak near zero is a muted or dead microphone, anything else a voice too far away), until the next press.
const NEAR_ZERO_PEAK = 0.01;
function micNoteText(heard) {
  const how = heard && heard.seconds >= 0.5 ? t("heard.how", {s: heard.seconds < 10 ? heard.seconds.toFixed(1) : Math.round(heard.seconds)}) : "";
  return t(heard && heard.peak < NEAR_ZERO_PEAK ? "heard.dead" : "heard.faint", {how});
}

// A recording the server did not turn into words is kept, so it is never said twice: the line above the field says why, with the
// button that sends it again (call-wait.js setTrouble).
function keepRecording(wav, why) {
  setTrouble(t("trouble.hear", {why}), t("trouble.again"), () => sendWav(wav));
}
// A recording comes back as words in the text field, to be checked and changed before Send; nothing
// reaches Claude until then. While the server restarts (503, or no answer at all) the recording is sent
// again until the next server takes it, for up to three minutes. One still not taken is kept for Send again.
// `heard`: {rid, pieces}, the recording's pieces the server heard while the user spoke; its words come from there.
async function sendWav(wav, heard = null, stoppedNote = "") {
  showMicNote(""); clearTrouble();
  setMode("busy");
  const until = Date.now() + 180000;
  const extra = heard ? "&" + new URLSearchParams({rid: heard.rid, pieces: String(heard.pieces)}) : "";
  for (let wait = 1000; ; wait = Math.min(wait * 2, 8000)) {
    let resp = null, failed = "";
    try { if (!CFG.token) await ensureCall(); resp = await api("/api/listen?draft=1&lang=" + language + extra, {method: "POST", body: wav, headers: {"Content-Type": "audio/wav"}}); }
    catch (err) { failed = err.message; }
    if (resp && resp.status !== 503) {
      hideHeard();
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) { if (![410, 413].includes(resp.status)) keepRecording(wav, body.error || t("send.http", {code: resp.status})); else showError(body.error || t("send.http", {code: resp.status})); }
      else if (!body.text && wav.live) { writeOut(wav.live, DICTATE ? wav.base : undefined); if (stoppedNote) noteSend(t(stoppedNote)); }   // what was shown while speaking is never wiped
      else if (!body.text) { if (DICTATE && wav.base !== undefined) restoreField(wav.base); showMicNote(micNoteText(wav.heard)); }
      else { writeOut(body.text, DICTATE ? wav.base : undefined); if (stoppedNote) noteSend(t(stoppedNote)); }
      break;
    }
    if (Date.now() > until) { keepRecording(wav, t("send.failed", {why: failed || t("send.restarting")})); break; }
    errText = t("send.reconnect"); paintToast();
    await new Promise(ok => setTimeout(ok, wait));
  }
  if (errText === t("send.reconnect")) showError("");
  setMode("idle");
}

// Typing is as direct as talking: a key pressed anywhere on the page goes to the text field.
document.addEventListener("keydown", ev => {
  if (ev.defaultPrevented || ev.ctrlKey || ev.metaKey || ev.altKey || ev.key.length !== 1 || openPop || recorder || view.ended) return;
  if (document.activeElement && document.activeElement !== document.body && !onModeSwitch()) return;
  $("text").focus();
});

for (const b of $("screen").children) b.onclick = () => setScreen(b.dataset.choice);
// The line above the field while the microphone is open by hand: how it will stop.
function recNote() {
  const r = recorder;
  if (endMode === "stop") return t("rec.stop", {n: endDelay});
  return t(r.how === "space" ? "rec.space" : r.how === "hold" ? (r.locked ? "rec.locked" : "rec.hold") : "rec.manual");
}
// The three ways a turn ends. Choosing one never opens the microphone: Send on pause listens when the mic is pressed.
function setEndMode(mode) {
  if (!END_MODES.includes(mode) || mode === endMode || recorder) return;
  endMode = mode; store.set("endMode", mode);
  talkMode = mode === "send" ? "live" : "manual";
  if (mode !== "send") stopLive();
  paintAll();
}

// A turn that is only "slower", "faster" or "say that again slower" is a command to the player, not a question for Claude: typed (or
// said with Talk and written out) it is acted on here by the same code as Live's spoken commands and never sent. The words are the
// ones talk.py's COMMANDS holds for these commands (test_call_input.py keeps the two lists together); anything more than the command,
// and "please" or "Claude" aside, is an ordinary turn.
const LOCAL_COMMANDS = {"slower": "slower", "go slower": "slower", "slow down": "slower", "speak slower": "slower", "talk slower": "slower",
  "faster": "faster", "go faster": "faster", "speed up": "faster", "speak faster": "faster", "talk faster": "faster",
  "say that again slower": "repeat_slower", "repeat that slower": "repeat_slower", "repeat slower": "repeat_slower",
  "repeat": "repeat", "repeat that": "repeat", "say that again": "repeat", "come again": "repeat",
  "πιο αργά": "slower", "πιο γρήγορα": "faster", "ξαναπές το πιο αργά": "repeat_slower", "ξαναπές το": "repeat", "πάλι": "repeat"};
const COURTESY_WORDS = new Set(["please", "claude", "ok", "okay", "now", "παρακαλώ"]);
function localCommand(text) {
  const words = String(text || "").toLowerCase().match(/[\p{L}\p{N}_]+/gu) || [];
  while (words.length && COURTESY_WORDS.has(words[0])) words.shift();
  while (words.length && COURTESY_WORDS.has(words[words.length - 1])) words.pop();
  return LOCAL_COMMANDS[words.join(" ")] || null;
}
// The send path asks first: true when the text was a command (applied, the field cleared), so nothing goes to Claude.
function typedCommand(text) {
  const cmd = localCommand(text);
  if (!cmd || view.ended) return false;
  $("text").value = ""; spoken = false; fitText();
  const before = liveFlash;
  runCommand(cmd, {});
  // Every command says it was taken: a repeat with nothing to repeat would otherwise clear the field and show nothing.
  if (liveFlash === before) flash(t(cmd.startsWith("repeat") ? (current || (lastAnswer() || {}).speech === "ready" ? "cmd.repeat" : "cmd.nothing") : "cmd.done"));
  if (liveFlash && Date.now() < liveFlash.until) announce(liveFlash.text);
  paintAll();   // the flash in the foot
  return true;
}
// The voice speed, one press to the next: the player's chip and Alt+S.
function cycleSpeed() { setSpeed(SPEEDS[(SPEEDS.indexOf(speed) + 1) % SPEEDS.length]); announce(t("speed.say", {x: speed})); }

// In live mode the mic button mutes and unmutes the open microphone (the stream, the floor and this page's claim stay); while
// Chrome holds the audio back it starts it, and the same press must not then mute. Leaving Live is the switch.
function liveButton() {
  if (live && (live.suspended || performance.now() - wokeAt < 1000)) { wakeLive(); return; }
  if (live && live.parked) { claimLive(); return; }
  if (live && live.resting) { setResting(false); return; }
  if (live) setMuted(!live.muted); else startLive();
}
// What the mic button does: the page's one Talk press, for the button and Alt+T.
function talkPress() {
  if (endMode === "send") { liveButton(); return; }   // the microphone stays open: it starts, mutes and unmutes
  if (recorder) { sendRecording(); return; }          // tap to stop (or Done): the words go to the field
  if (busy) return;
  startRecording("tap");
}
$("talk").onclick = talkPress;
// ---- Manual: hold to talk ------------------------------------------------------------------------------------------------------
// Hold Space (anywhere nothing is typed: the body, an empty field, a button of the panel), or hold the mic. Letting go stops the
// microphone and the words go to the field, never sent. On the mic, a slide up locks it open (tap to stop), and a tap too short to
// be a hold leaves it open, as a tap does. A key or button let go before the microphone was ready still stops it when it is.
let holdWant = null;        // "space" or "mic": the key or button that is held now
let holdQuick = false;      // it was let go in under HOLD_TAP_MS, so on the mic it was a tap
let holdFrom = null;        // {y, at}: where and when the press on the mic began
let swallowClick = false;   // the click that follows the end of a press on the mic is not another press
const HOLD_TAP_MS = 300, LOCK_PX = 48;
const holdsSpace = () => endMode === "manual" && talkHow === "space" && !view.ended;
function holdDone(r, quick) {
  if (r.locked) return;
  if (r.how === "hold" && quick) { r.locked = true; paintAll(); return; }   // a tap on the held mic: it stays open
  sendRecording();
}
document.addEventListener("keydown", ev => {
  if (ev.key !== " " || ev.ctrlKey || ev.metaKey || ev.altKey || ev.shiftKey || !holdsSpace()) return;
  if (!keysFree() || onModeSwitch()) return;
  ev.preventDefault();
  if (ev.repeat || recorder || starting || busy || openPop) return;
  holdWant = "space"; holdQuick = false; startRecording("space");
});
document.addEventListener("keyup", ev => {
  if (ev.key !== " " || holdWant !== "space") return;
  ev.preventDefault(); holdWant = null; holdQuick = false;
  if (recorder && recorder.how === "space") holdDone(recorder, false);
});
// The window loses the keys while Space is held (another window, the microphone's own question): no keyup will come, so it counts as let go.
window.addEventListener("blur", () => {
  if (holdWant !== "space") return;
  holdWant = null; holdQuick = false;
  if (recorder && recorder.how === "space") holdDone(recorder, false);
});
function lockHold() {
  const r = recorder;
  if (r && r.how === "hold" && !r.locked) { r.locked = true; holdWant = null; paintAll(); }
}
$("converse").addEventListener("pointerdown", ev => {
  if (endMode !== "manual" || talkHow !== "mic" || recorder || starting || busy || view.ended || (ev.button || 0) > 0) return;
  holdWant = "mic"; holdQuick = false; holdFrom = {y: ev.clientY, at: performance.now()};
  if ($("converse").setPointerCapture && ev.pointerId !== undefined) { try { $("converse").setPointerCapture(ev.pointerId); } catch {} }
  startRecording("hold"); paintAll();
});
$("converse").addEventListener("contextmenu", ev => ev.preventDefault());   // a long press is a hold to talk, never the browser's menu
$("converse").addEventListener("pointermove", ev => { if (holdFrom && holdFrom.y - ev.clientY >= LOCK_PX) lockHold(); });
const endMicPress = () => {
  if (!holdFrom) return;
  const quick = performance.now() - holdFrom.at < HOLD_TAP_MS; holdFrom = null; swallowClick = true; setTimeout(() => { swallowClick = false; }, 400);
  if (holdWant !== "mic") { paintAll(); return; }   // it locked
  holdWant = null; holdQuick = quick;
  if (recorder && recorder.how === "hold") holdDone(recorder, quick);
  paintAll();
};
$("converse").addEventListener("pointerup", endMicPress);
$("converse").addEventListener("pointercancel", endMicPress);
$("rest").onclick = () => setResting(false);   // a click on the resting screen listens again
$("send").onclick = sendRecording;
$("cancel").onclick = () => { dropPieces(stopRecording()); setMode("idle"); };
$("end").onclick = () => {
  if (!view.ended) { 
    api("/api/stop", {method: "POST"}).then(r => { if (r.status >= 500) throw new Error("HTTP " + r.status); view.v = -1; if (wake) wake(); })
      .catch(err => showError(t("set.endfail", {why: err.message})));
    return;
  }
  api("/api/close", {method: "POST"}).catch(() => {}).finally(() => { closed = true; paintAll(); });
};

// ---- the hooks this file owns -----------------------------------------------
// The mic and the field, from paintPill(): the mic sits in the field until words are typed, then Send takes its place, as in
// a phone's messages. While recording the field gives way to the level and the time, with Cancel and Done. In Live the mic
// mutes and unmutes the open microphone, and stays beside Send.
function paintMic() {
  const rec = !!recorder, ended = !!view.ended, liveMode = talkMode === "live", typed = !!$("text").value.trim();
  const liveLabel = t(!live ? "mic.listen" : live.suspended ? "mic.start" : live.parked ? "mic.here" : live.resting ? "mic.start" : live.muted ? "mic.unmute" : "mic.mute");
  const label = liveMode ? liveLabel : t("foot.talk");
  const b = $("talk");
  b.hidden = ended || rec || (typed && !liveMode); b.disabled = busy && !liveMode; b.classList.toggle("busy", busy && !liveMode);
  if (b.getAttribute("aria-label") !== label) { b.setAttribute("aria-label", label); b.title = label + (liveMode ? "" : " · Alt+T"); }
  b.classList.toggle("live", liveMode); b.classList.toggle("muted", liveMode && !listening());
  {
    // The microphone in the slim row (call-drawer.js) stands for the mic: the old one in the field stays hidden.
    const cv = $("converse"), on = liveMode && !!live && !live.muted && !live.resting && !live.suspended;
    const state = rec ? "rec" : !liveMode || !live ? "start" : live.muted ? "muted" : live.resting || live.suspended ? "start" : "on";
    cv.hidden = ended; b.hidden = true;
    cv.classList.toggle("on", on); cv.classList.toggle("muted", state === "muted"); cv.classList.toggle("rec", rec);
    cv.classList.toggle("held", rec && recorder.how === "hold" && !recorder.locked);
    $("lockchip").hidden = !(rec && recorder.how === "hold" && !recorder.locked);
    const startKey = endMode === "send" ? "cv.start" : endMode === "stop" ? "cv.start.stop" : START_KEY[talkHow];
    const words = {start: [t(startKey), t(startKey + ".sub")], on: [t("cv.on"), t("cv.on.sub")], muted: [t("cv.muted"), t("cv.muted.sub")], rec: [t("cv.stop"), t("cv.stop.sub")]};
    const [label, sub] = words[state];
    if ($("cvlabel").textContent !== label) { $("cvlabel").textContent = label; $("cvsub").textContent = sub; cv.setAttribute("aria-label", label); cv.title = label + " · " + sub; }
    if (typeof paintLip === "function") paintLip();   // the camera button goes with it when the call ends
  }
  $("cancel").hidden = !rec; $("send").hidden = !rec;
  if (typeof paintRing === "function") paintRing();
  $("text").hidden = (rec && !DICTATE) || ended; $("text").readOnly = rec || heardComing(); $("sendtext").hidden = rec || heardComing() || ended || !typed || actsOn(); $("pill").hidden = ended && !rec;
  $("pill").toggleAttribute("data-rec", rec);
  $("wave").hidden = !rec;
  if (!answering && !rec) { const ph = t(waitActive() ? "ph.wait" : liveMode && listening() ? "ph.on" : liveMode && live && live.muted ? "ph.muted" : "ph.talk"); if ($("text").placeholder !== ph) $("text").placeholder = ph; }
  if (ended) clearDraft();
  paintActs();
  if (typeof paintDrawer === "function") paintDrawer();   // the drawer follows the words (call-drawer.js)
  $("rest").hidden = !(live && live.resting && !live.muted);
}
// The page's own layers, registered with the core: the gear, and the Keys sheet from its row in the gear and the ? key.
// A layer opened or closed (the core's showPop) moves the focus into it and, when it closes, back to the button that opened it,
// unless the user already went elsewhere. The button is remembered here (popButton wraps registerPop), per layer: a layer opened
// from a row inside another (Keyboard shortcuts in the gear) hands back to the first one's button.
const openers = {};         // layer id -> the button that opened it
let lastPress = null;       // the button of ours that was pressed last
function popButton(btn, id) {
  registerPop(btn, id);
  const go = $(btn).onclick;
  $(btn).onclick = ev => { lastPress = $(btn); go(ev); };
}
popButton("gear", "pGear");
const FOCUSABLE = 'button:not([disabled]), a[href], input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';
const focusables = root => [...root.querySelectorAll(FOCUSABLE)].filter(e => !e.closest("[hidden]"));
function popChanged(now, was) {
  if (now) {
    const from = lastPress && lastPress.closest(".pop"), mine = lastPress && POPS[lastPress.id] === now ? lastPress : null;
    // A key (?) opened it: the way back is wherever the focus was, else the layer's own button.
    const kept = document.activeElement && document.activeElement !== document.body && !document.activeElement.closest(".pop") ? document.activeElement : null;
    openers[now] = (from && openers[from.id]) || mine || kept || $(Object.keys(POPS).find(b => POPS[b] === now && !$(b).closest("[hidden]")) || "gear");
    lastPress = null;
    const first = focusables($(now))[0]; if (first) first.focus();
  } else if (was) {
    const at = document.activeElement, opener = openers[was]; delete openers[was];
    if (opener && opener.isConnected && !opener.closest("[hidden]") && (!at || at === document.body || $(was).contains(at))) opener.focus();
  }
  if (typeof heardPopChanged === "function") heardPopChanged(now);
  if (typeof paintHf === "function") paintHf();   // the dark cover waits while the tools sheet is open, so how hands-free listens can be picked
}
// Tab stays inside the layer that is open (Escape leaves it): the layer sits after the panel in the page, so without this Tab
// would walk the whole conversation first.
document.addEventListener("keydown", ev => {
  if (ev.key !== "Tab" || !openPop) return;
  const pop = $(openPop), items = focusables(pop); if (!items.length) return;
  const first = items[0], last = items[items.length - 1], at = document.activeElement;
  if (!pop.contains(at)) { ev.preventDefault(); (ev.shiftKey ? last : first).focus(); }
  else if (ev.shiftKey && at === first) { ev.preventDefault(); last.focus(); }
  else if (!ev.shiftKey && at === last) { ev.preventDefault(); first.focus(); }
});
// A change of language (call-i18n.js applyLang): the words this file made itself are said again.
function relabelPage() {
  paintAccount();
  if (CFG.engine) $("engine").textContent = engineText();
  for (const b of $("voices").querySelectorAll(".ib")) relabelHear(b);
  relabelShell();
}
// The voice speed, from the gear's buttons, the player's chip and the Alt+S key: one setter.
function setSpeed(s) { speed = s; store.set("speed", s); audio.playbackRate = s; paintSettings(); }
