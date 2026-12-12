// The call page: the stage beside a panel that holds the conversation, the player, the text field and the mic. A gear holds the
// settings. talk.py serves it with window.CFG filled in for one call.
//
// The page is one program in several classic scripts that share one global scope, loaded in this order by call.html (and by
// skills/talk/tests/call_page.py, which reads the order from the HTML):
//   call.js            the core: CFG, $, store, api, fmt; layers (registerPop), the toast, the shared state, paintAll, the poll
//   call-i18n.js       the page's words in English and Greek: t(), tn(), the language
//   call-calls.js      the floor and the other calls (callState, paintCalls, the Calls popover, the tab's title and icon)
//   call-wait.js       the line above the field, the voice being made, sending text, Undo, the wait card
//   call-player.js     playing an answer: the claim, autoplay, the queue, load, playFrom, wordAt, togglePlay, jump
//   call-stage.js      the stage bridge (messages, chips, following), the reader, stops, the board following the voice
//   call-shell.js      the conversation: the list of answers, the highlighted word, the transport
//   call-announce.js   the polite live region for a screen reader
//   call-input.js      settings, the theme, keys, the end-of-turn switch, recording
//   call-live.js       live mode (the open microphone)
//   call-lip.js        the camera check that tells the speaker's mouth from other sounds
//   call-handsfree.js  the hands-free switch for one call: the wake lock, the dark cover
//   call-meeting.js    what the page shows of a meeting the Mac's ears are in
//   call-dictate.js    a note made from this page: dictating, Refine, Copy and Send, a past note, the attach line
//   call-drawer.js     the message drawer: the slim row, its heights, the tools behind +, the hands-free line
//   call-heard.js      the listening log
//   call-boot.js       starts the page
// A file declares its own state with let/const at its top and adds its markup to the slots call.html names. It reaches another
// file's part only through a small hook function in that file's own code (waitOnView, callsOnView, announceOnView, shellOnView,
// dictateOnView, heardOnView, turnSent), called from the place the event happens. Top-level statements run in file order, so a
// file never calls another file's function or reads its let/const while it loads: only inside functions and handlers.
const CFG = window.CFG;
const $ = id => document.getElementById(id);
const SPEEDS = [0.75, 0.85, 1, 1.25, 1.5];
const store = {get(k, d){ try { const v = localStorage.getItem("talk." + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
               set(k, v){ try { localStorage.setItem("talk." + k, JSON.stringify(v)); } catch {} }};
const api = (path, opts = {}) => fetch(path, {...opts, headers: {"X-Talk-Token": CFG.token, ...(opts.headers || {})}});
const fmt = s => { s = Math.max(0, Math.floor(s || 0)); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); };
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
// A note made from this page: no Claude session starts it, so the microphone fills the field and nothing is sent by itself.
// IDLE is the page before its first press: it has no call yet (call-dictate.js makes it at the first mic press or Send).
const DICTATE = CFG.kind === "dictated" && !CFG.readonly, IDLE = !!CFG.idle;

// The page names its app (Talk, or the persona its address is for) and the machine it runs on, so two machines' pages are told apart.
const APP = CFG.app || "Talk";
function tabName(topic) { return APP + " · " + topic; }
if (CFG.machine) { $("mchip").textContent = CFG.machine; $("mchip").title = "Runs on " + CFG.machine; $("mchip").hidden = false; }
$("topic").textContent = CFG.topic; $("topic").title = CFG.topic; document.title = tabName(CFG.topic);
const audio = $("audio");

// ---- popovers: one open at a time ---------------------------------------------
const POPS = {};
let openPop = null;
function showPop(pop) {
  const was = openPop;
  openPop = pop && openPop !== pop ? pop : null;
  for (const id of new Set(Object.values(POPS))) $(id).hidden = id !== openPop;
  for (const [btn, id] of Object.entries(POPS)) $(btn).setAttribute("aria-expanded", String(id === openPop));
  if (openPop && !was) backOpen("pop", () => showPop(null));
  else if (!openPop && was) backShut("pop");
  popChanged(openPop, was);
}
// The phone's Back button closes what is open over the page (a layer, the camera window, the hands-free cover) instead of leaving
// Talk: opening one adds a step to the history and Back takes it away (popstate), closing the newest. Closing one any other way
// (Escape, a tap outside, its own button) takes its step back too, and that Back is not taken for another layer.
const backStack = [];       // [{name, close}], the newest last
let backByPop = false, backSkip = 0;
function backOpen(name, close) {
  if (backStack.some(b => b.name === name)) return;
  backStack.push({name, close});
  try { history.pushState({talkLayer: name}, ""); } catch { /* no history to write (a test, a frame): Back simply leaves */ }
}
function backShut(name) {
  const at = backStack.findIndex(b => b.name === name);
  if (at < 0) return;
  backStack.splice(at, 1);
  if (backByPop) return;
  try { if (history.state && history.state.talkLayer) { backSkip++; history.back(); } } catch { /* as above */ }
}
window.addEventListener("popstate", () => {
  // a step from before the note was made still holds Talk's plain address: the page is the note's, so is its address
  if (CFG.path && location.pathname !== CFG.path) { try { history.replaceState(history.state, "", CFG.path); } catch { /* as above */ } }
  if (backSkip) { backSkip--; return; }
  const top = backStack.pop();
  if (!top) return;
  backByPop = true;
  try { top.close(); } finally { backByPop = false; }
});
// A button that opens a layer: call-calls.js registers the Notes button, call-input.js the gear and the Keys button.
function registerPop(btn, id) { POPS[btn] = id; $(btn).onclick = ev => { ev.stopPropagation(); showPop(id); }; }
document.addEventListener("keydown", ev => { if (ev.key === "Escape" && openPop) { showPop(null); ev.preventDefault(); } });
// A click anywhere else closes the open layer: the buttons that open layers stop their own click.
document.addEventListener("click", ev => {
  if (openPop && !ev.target.closest(".pop, .toast")) showPop(null);
});

// ---- the toast: an error for a while, or a lost connection until it is back ----
let errText = "", errTimer = null, connText = "", connDown = false;
let spoken = false;         // the text field holds words said with Talk: sent as spoken, not typed
function paintToast() {
  const text = connText || errText;   // a recording kept for Send again is told in the line above the field, not here
  $("toast").hidden = !text; $("toasttext").textContent = text;
  const audioBad = audioFailed !== null;   // an entry id can be 0
  $("retry").hidden = !connDown && !audioBad; $("retry").textContent = t("retry");
}
let audioFailed = null;     // the answer whose audio file would not load: the toast offers Retry
function showError(text) {
  errText = text || ""; clearTimeout(errTimer);
  if (errText) errTimer = setTimeout(() => { errText = ""; audioFailed = null; paintToast(); }, 12000);
  paintToast();
}

// ---- state -------------------------------------------------------------
let view = {v: -1, entries: [], working: false, stalled: false, activity: [], ended: null, calls: [], floor_call: null, floor_n: 0};
let seen = null;            // ids of answers that existed when the page loaded: never auto-played
let current = null;         // the entry in the player
// A language the launch named wins; with none named, the one the user last picked on this origin.
// English until the user picks another: Detect (auto) makes Azure wait about four seconds of speech before the first words show
// (measured 6 December 2026: 4.2 s with detection, 1.1 s with the language set).
let language = CFG.language && CFG.language !== "auto" ? CFG.language : store.get("language", "en");
let speed = store.get("speed", 1);
let autoplay = store.get("autoplay", true);
let recorder = null;
let starting = false;       // the microphone is being asked for: a second press must not open a second one
let busy = false;           // the recording is being turned into text
let closed = false;         // the ended call was closed from here
// How a turn ends (Settings > Listening > "When I stop talking"): "send" keeps the microphone open and sends after the pause, "stop"
// closes the microphone after the pause and leaves the words in the field, "manual" never lets a pause matter. A page that kept the
// old two settings (talkMode live or manual, endPause 0.8 / 1.2 / 2 s) is read once into the new two (endModeFrom, endDelayFrom).
const END_MODES = ["send", "stop", "manual"], TALK_HOWS = ["tap", "space", "mic"], DELAY_DEFAULT = 5;
function endModeFrom(kept, oldTalkMode) { return END_MODES.includes(kept) ? kept : oldTalkMode === "manual" ? "manual" : "send"; }
function endDelayFrom(kept, oldEndPause) {
  if (Number.isInteger(kept) && kept >= 1 && kept <= 10) return kept;
  return [800, 1200, 2000].includes(oldEndPause) ? Math.max(1, Math.round(oldEndPause / 1000)) : DELAY_DEFAULT;   // 0.8 and 1.2 s: 1 s; 2 s: 2 s
}
let endMode = endModeFrom(store.get("endMode", null), store.get("talkMode", null));
let endDelay = endDelayFrom(store.get("endDelay", null), store.get("endPause", null));   // seconds of quiet before a turn is sent or the microphone closes
let talkHow = TALK_HOWS.includes(store.get("talkHow", "tap")) ? store.get("talkHow", "tap") : "tap";   // Manual: how the microphone is held
let sendKey = store.get("sendKey", "enter") === "cmd" ? "cmd" : "enter";   // Return, or Command+Return, sends
store.set("endMode", endMode); store.set("endDelay", endDelay);   // the old settings are read once
if (DICTATE) talkHow = "tap";   // a dictated note is one recording ended by Done, whatever the Settings of a talked call say (never kept)
let talkMode = endMode === "send" && !DICTATE ? "live" : "manual";   // live: the microphone stays open (Send on pause); a dictated note never is
if (DICTATE) endMode = "manual";
let live = null;            // the open microphone of live mode, while it listens
let held = null;            // the answer the user's speech is over: it plays on until the speech comes back as a turn
let deferred = null;        // a new answer that came while the user was talking: it plays once they are done
let liveNote = "";          // why live mode is not listening, when it stopped by itself
let liveFlash = null;       // a short-lived line: {text, until}
let screenMode = store.get("screen", "desk") === "tv" ? "tv" : "desk";  // tv: everything read from across the room
const TV_ZOOM = 1.35;
let clockSkew = 0;          // the server's clock less this page's, in seconds, from the last view that carried `now`
const serverNow = () => Date.now() / 1000 + clockSkew;  // the server's time now, in seconds: compare it with a server timestamp

function appState() {
  if (recorder || (live && live.speech)) return "listening";
  if (busy || (view.working && !view.ended)) return "working";
  if (current && !audio.paused) return "speaking";
  return "idle";
}
// The foot's controls, each part painted by its owner: the mic and the text field (call-input.js), the
// player (call-shell.js), the Notes button (call-calls.js).
function paintPill() {
  paintMic(); paintTransport(); paintCallsButton(); paintJump(); paintHf(); paintDrawer();
}
function paintAll() {
  if (view.ended && live) { stopLive(); return; }  // stopLive paints again
  applyLang();   // the page's words follow the language choice before anything is painted (call-i18n.js)
  paintPill(); paintSettings();
  $("app").dataset.state = appState(); $("app").toggleAttribute("data-ended", !!view.ended);
  $("app").toggleAttribute("data-live", listening());
  $("app").toggleAttribute("data-tv", screenMode === "tv");
  // The conversation, Claude thinking at its end, the line above the field, then what is said for a screen reader.
  paintConvo(); paintMeeting(); paintWait(); paintNote(); paintAnnounce();
}

// ---- the connection ------------------------------------------------------
let fails = 0, failingSince = 0, wake = null, backUntil = 0, backTimer = null;
const BACK_MS = 4000;
const POLL_TIMEOUT_MS = 15000;   // a phone that changed networks can leave a request open for minutes: given up on, and asked again
async function pollOnce() {
  const stop = new AbortController(), timer = setTimeout(() => stop.abort(), POLL_TIMEOUT_MS);
  try {
    const epoch = floorEpoch;
    const r = await api("/api/state?v=" + view.v + "&page=" + PAGE_ID + "&stage=" + (stageRoom() ? 1 : 0), {signal: stop.signal});   // this page's width: whether a stage fits (the call is voice-only when no open page has room)
    if (r.status === 403 || r.status === 410) {
      if (!view.ended) { view = {...view, v: -1, ended: "the talk server no longer holds this call", working: false}; render(); }   // v: a server that takes the page again (a sign-in renewed) sends the whole view
      return r.status === 410 ? "gone" : true;   // 410: the call closed for good, so nothing will ever change; 403 may pass once the sign-in is renewed
    }
    if (!r.ok) return false;
    const body = await r.json();
    if (!body.same) {
      const before = view;
      view = body;
      seeHolder(body.player);
      if (view.now) clockSkew = view.now - Date.now() / 1000;
      // A floor taken here after this poll left is newer than what it brought back.
      if (epoch === floorEpoch && view.floor_n > floorN) {
        floorN = view.floor_n;
        if (view.floor_call && view.floor_call !== CFG.call) yieldFloor(view.floor_call);
      }
      if (seen === null) seen = new Set(view.entries.filter(e => e.who === "claude").map(e => e.id));
      let n = 0; for (const e of view.entries) if (e.who === "claude") e.n = ++n;
      if (current) current = view.entries.find(e => e.id === current.id) || current;
      // A new view arrived (`before` is the one it replaces): each owner reads what changed, before anything is painted.
      waitOnView(before); callsOnView(before); announceOnView(before); shellOnView(before); dictateOnView(before); heardOnView();
      maybeAutoplay();
      showFailedAnswer();
      render();
    }
    return true;
  } catch (err) { return false; }
  finally { clearTimeout(timer); }
}
function paintConn() {
  // An ended call says so under the stage; its server going away is expected then.
  connDown = fails >= 2 && !view.ended;
  connText = connDown ? (Date.now() - failingSince > 30000 ? t("conn.down") : t("conn.trying"))
    : Date.now() < backUntil && !view.ended ? t("conn.back") : "";
  paintToast();
}
// While a question is in flight or an answer's audio is still being made, the page asks four times as often, so a reply
// starts playing within a fraction of a second of reaching the server. A local request that changed nothing is a few bytes.
const HURRY_MS = 200;
const hurry = () => !view.ended && (waitActive() || view.entries.some(e => e.who === "claude" && (e.speech === "making" || e.speech === "streaming" || e.speech === "pending")));
async function poll() {
  for (;;) {
    const ok = await pollOnce();
    if (ok === "gone") { fails = 0; paintConn(); return; }   // a closed call is never asked again (it asked every 0.8 s, forever, through a gateway too)
    if (ok && fails >= 2) {
      backUntil = Date.now() + BACK_MS; clearTimeout(backTimer); backTimer = setTimeout(paintConn, BACK_MS + 50);
    }
    if (ok) { fails = 0; failingSince = 0; } else { fails += 1; failingSince = failingSince || Date.now(); }
    paintConn();
    const delay = ok ? (hurry() ? HURRY_MS : 800) : [1000, 2000, 5000][Math.min(fails, 3) - 1];
    await new Promise(r => { wake = r; setTimeout(r, delay); });
    wake = null;
  }
}
// A tab out of sight keeps polling (the loop never checks): a call that ended meanwhile is found, and the tab
// polls at once when it is seen again, since a browser slows the timers of a hidden tab.
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible" && wake) wake(); });
$("retry").onclick = () => { if (connDown) { if (wake) wake(); } else if (audioFailed !== null) retryAudio(); };

