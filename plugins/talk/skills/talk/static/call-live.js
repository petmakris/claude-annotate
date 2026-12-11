// ---- live mode: the microphone stays open --------------------------------------------
// A loudness detector notices speech, keeping the moment before it so the first syllable is kept, and
// sends it after a pause. Only voiced time counts, against a noise floor that follows the room.
// Speech over an answer holds it (`held`), but sound alone never stops it: with "By talking" the voice plays on until the speech
// engine, hearing the utterance in pieces while it is said, returns words the server takes as real speech (not empty, not the voice's
// own echo, not "mm-hm"; `speech: true` in the reply to a piece), and then it pauses at once, before the utterance ends; with cue
// words it plays on unless the words start with "wait", "listen" and the like, and a cue alone stops it and waits. Whatever was said
// settles the hold: a turn leaves the answer stopped, nothing (a cough, "mm-hm", its own echo) resumes it from the start of its
// sentence. One page listens per call and one call per browser: the others park.
const LIVE = {chunk: 2048, preMs: 400, minRms: 0.012, startMs: 160, startOverMs: 320, overGain: 1.8, minSpeechMs: 350,
              floorMs: 8000, maxMs: 60000, hardMs: 420000, armedMs: 6000, sleepMs: 600000,
              flatRms: 0.0005, flatMs: 10000};   // a stream flat at zero this long is a muted or dead microphone, not a quiet room
const liveQueue = [];
let liveSending = false, wokeAt = 0;
const liveChannel = "BroadcastChannel" in window ? new BroadcastChannel("talk-live") : null;
const listening = () => !!live && !live.suspended && !live.parked && !live.muted && !live.resting;
// The user is talking, or what they said is on its way: new answers wait and the held answer stays held.
const userBusy = () => !!held || !!(live && live.speech) || liveQueue.length > 0 || liveSending;
const later = ms => new Promise(ok => setTimeout(ok, ms));

// Opens the microphone and listens. Resolves true when it listens. A microphone that would not open is a trouble: the line above the
// field says why and its button tries again (never by itself).
async function startLive() {
  if (live || view.ended) return !!live;
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { showError(t("mic.unavailable")); return false; }
  let stream;
  try { stream = await openMic(); }
  catch (err) { setTrouble(t("mic.none", {why: err.message}), t("trouble.again"), startLive); return false; }
  if (live || talkMode !== "live" || view.ended) { stream.getTracks().forEach(track => track.stop()); return !!live; }
  clearTrouble();
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const source = ctx.createMediaStreamSource(stream), node = ctx.createScriptProcessor(LIVE.chunk, 1, 1);
  live = {stream, ctx, source, node, rate: ctx.sampleRate, recent: [], pre: [], loud: 0, quiet: 0, voiced: 0, ms: 0,
          speech: false, chunks: [], floorTaken: false, parked: null, lastVoice: performance.now(),
          suspended: ctx.state === "suspended", muted: false, noSignal: false, flatMs: 0, resting: false, kept: false};
  node.onaudioprocess = ev => liveChunk(new Float32Array(ev.inputBuffer.getChannelData(0)));
  source.connect(node); node.connect(ctx.destination);
  // A phone locked, or another app taking the microphone, stops the audio under a page that still says it listens: said as at the
  // start (suspended), and a press or the page coming back starts it again.
  ctx.onstatechange = () => {
    const off = ctx.state !== "running";
    if (!live || live.ctx !== ctx || live.suspended === off) return;
    live.suspended = off;
    if (off) { dropSpeech(live); settle(); }
    paintAll();
  };
  const track = stream.getAudioTracks()[0];
  if (track) {
    track.onended = () => { if (live && live.stream === stream) stopLive(t("mic.lost")); };
    // The browser or the system muted the input (a hardware switch, a privacy setting): said at once, not after the silence watch.
    track.onmute = () => { if (live && live.stream === stream && !live.muted) { live.noSignal = true; paintAll(); } };
    track.onunmute = () => { if (live && live.stream === stream) { live.noSignal = false; live.flatMs = 0; paintAll(); } };
  }
  liveNote = "";
  claimLive();
  listMics();   // the labels come with the permission: the picker can name each microphone now
  return true;
}
// What is being said is dropped (muted, parked, the microphone closed): its pieces stop, and the words heard so far leave the screen.
function dropSpeech(l) {
  l.speech = false; l.kept = false; l.chunks = []; l.ms = 0; l.voiced = 0; l.quiet = 0;
  const p = l.piece; l.piece = null;
  if (p) { clearInterval(p.timer); dropPieces(p); }
}
// Pressing the mic (or anything that closes the microphone) in the middle of a sentence never loses it: the sentence ends there and
// goes as it would after its pause (a cough is still dropped, as always). Resting and parked speech is not the user's to send.
function endSpeechNow(l) {
  if (live === l && l.speech && !l.resting && !l.parked) speechEnds();
}
// Mute keeps the stream, the floor and this page's claim, and sends nothing more: the sentence being said is sent first, a held answer goes on.
function setMuted(on) {
  tl("mic.muted", {on});
  const l = live; if (!l || l.muted === on) return;
  if (on) endSpeechNow(l);
  l.muted = on;
  const track = l.stream.getAudioTracks()[0]; if (track) track.enabled = !on;
  if (on) { dropSpeech(l); l.loud = 0; levels.fill(0); setLvl(null); settle(); }
  else { l.lastVoice = performance.now(); l.recent.length = 0; l.pre.length = 0; l.flatMs = 0; l.noSignal = false; }
  paintAll();
}
// Resting: the microphone stays open and what is said is still heard (locally), but nothing reaches Claude until the
// user says "start listening". A playing answer stops. The mic button and a click on the resting screen wake it too.
function setResting(on) {
  const l = live; if (!l || l.resting === on) return;
  l.resting = on;
  if (on) { release(); audio.pause(); }
  else l.lastVoice = performance.now();
  paintAll();
}
function stopLive(note = "") {
  tl("live.stop", {note});
  const l = live;
  if (!l) return;
  endSpeechNow(l);                // the sentence being said goes, and what is queued still goes: closing the microphone loses no words
  live = null;
  dropSpeech(l);
  l.node.disconnect(); l.source.disconnect(); l.stream.getTracks().forEach(track => track.stop()); l.ctx.close();
  levels.fill(0); setLvl(null);
  liveNote = note;
  if (held) held.armed = false;
  settle();                       // an answer the speech was holding goes on
  hfLiveStopped(note);            // hands-free ends with its microphone, unless the microphone is only moving to another input
  paintAll();
}
// Chrome starts audio only after a click or key on the page. A click in the stage lands in its frame,
// and shows here only as this window losing focus.
function wakeLive() {
  if (!live || !live.suspended) return;
  wokeAt = performance.now();
  live.ctx.resume().then(() => { if (live && live.ctx.state === "running") { live.suspended = false; paintAll(); } }).catch(() => {});
}
document.addEventListener("pointerdown", wakeLive, true);
document.addEventListener("keydown", wakeLive, true);
window.addEventListener("blur", wakeLive);
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") wakeLive(); });
// This page listens: other pages of this call stop (a TV and a laptop both open), and other calls yield
// the floor (one voice is never sent to two calls).
let claimedAt = 0;
function claimLive() {
  if (!live) return;
  live.parked = null;
  claimedAt = Date.now();
  if (liveChannel) liveChannel.postMessage({call: CFG.call, page: PAGE_ID, at: claimedAt});
  if (view.floor_call && view.floor_call !== CFG.call) takeFloor(null);
  paintAll();
}
function parkLive(why) {
  if (!live) return;
  dropSpeech(live);
  live.parked = why;
  settle(); paintAll();
}
if (liveChannel) liveChannel.onmessage = ev => {
  const m = ev.data || {};
  // Only a newer claim parks this page, the page id breaking a tie: two pages claiming at once never
  // both stand down.
  const newer = m.at > claimedAt || (m.at === claimedAt && String(m.page) > PAGE_ID);
  if (m.call === CFG.call && m.page !== PAGE_ID && live && !live.parked && newer) parkLive("screen");
};
// Coming back to this page (a tab, a window, the TV's input) is the user choosing to talk here.
window.addEventListener("focus", () => { if (live && live.parked) claimLive(); });
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible" && live && live.parked) claimLive(); });

// The character the voice has reached in the answer being played: how far the user heard.
function heardAt() {
  const e = current && (view.entries.find(x => x.id === current.id) || current);
  if (!e || !e.words || !e.words.length) return 0;
  const k = wordAt(e, audio.currentTime);
  return k < 0 ? 0 : e.words[k][1];
}
// Where an interrupted answer picks up again: the start of the sentence it was in.
function sentenceStart() {
  const e = current && (view.entries.find(x => x.id === current.id) || current), t = audio.currentTime || 0;
  const starts = e && sentenceTimes(e);
  if (!starts) return Math.max(0, t - 2);
  const i = starts.findLastIndex(s => s <= t + 0.05);
  return i < 0 ? 0 : starts[i];
}
function liveChunk(d) {
  const l = live;
  if (!l || l.suspended || l.muted) return;
  let sum = 0; for (let i = 0; i < d.length; i++) sum += d[i] * d[i];
  const lvl = Math.sqrt(sum / d.length), ms = d.length / l.rate * 1000, now = performance.now();
  levels.push(Math.min(1, lvl * 8)); levels.shift();
  // Flat at zero for ten seconds: a muted or dead input, never merely a quiet room (a quiet room still carries noise).
  if (lvl < LIVE.flatRms) { l.flatMs += ms; if (l.flatMs >= LIVE.flatMs && !l.noSignal) { l.noSignal = true; paintAll(); } }
  else { l.flatMs = 0; if (l.noSignal) { l.noSignal = false; paintAll(); } }
  if (!meterRaf) meterRaf = requestAnimationFrame(paintMeter);
  if (l.parked) return;
  // The floor is the quietest moment of the last few seconds: a fan or music switched on raises it,
  // so a louder room never reads as speech that does not end.
  l.recent.push(lvl); if (l.recent.length * ms > LIVE.floorMs) l.recent.shift();
  const over = !l.resting && (!!held || (!!current && !audio.paused));
  const thr = Math.max(LIVE.minRms, Math.min(...l.recent) * 3) * (over ? LIVE.overGain : 1);
  if (!l.speech) {
    l.pre.push(d); if (l.pre.length * ms > LIVE.preMs) l.pre.shift();
    if (lvl > thr) { l.loud += ms; if (l.loud >= (over ? LIVE.startOverMs : LIVE.startMs)) speechStarts(); }
    else l.loud = 0;
    if (!l.resting && now - l.lastVoice > LIVE.sleepMs && !userBusy() && !busy) stopLive(t("mic.asleep"));   // resting waits for its words
    return;
  }
  l.chunks.push(d); l.ms += ms;
  if (lvl >= thr * 0.7) {
    l.voiced += ms; l.quiet = 0; l.lastVoice = now; l.kept = false;
    if (lipFaceNow(now)) l.facedMs += ms;
    if (lipSees(now)) l.mouthMs += ms;
  } else l.quiet += ms;
  // Speech the camera held back (a face with a shut mouth) interrupts once the mouth moves or the face goes.
  if (l.gated && !l.resting && !lipShutNow(now)) { l.gated = false; holdFor(l); }
  if (!l.floorTaken && l.voiced >= LIVE.minSpeechMs) {   // a cough never takes the floor from another call
    l.floorTaken = true;
    if (view.floor_call !== CFG.call) takeFloor(null);
  }
  // A long turn is cut only at a pause in it, past the cap; the hard cap keeps the recording under the server's limit.
  // Send on pause: the whole wait is the chosen delay, and a turn kept open (Esc, a tap on the ring) waits for more speech or Return.
  if (!l.kept && (l.quiet >= endDelay * 1000 || (l.ms >= LIVE.maxMs && l.quiet > 0)) || l.ms >= LIVE.hardMs) speechEnds();
  else paintRing();
}
// The countdown ring on the field. It appears once the quiet has lasted a moment (RING_AT_MS, or a quarter of a short delay), drains
// over the delay, and is gone when speech returns, a tap or Esc keeps the turn open, or the turn is sent. ringLeftMs() is the time left, or
// null when no ring is due.
const RING_AT_MS = 600;
function ringLeftMs() {
  const l = live;
  if (!l || !l.speech || l.kept || l.resting || l.parked || endMode !== "send" || l.voiced < LIVE.minSpeechMs) return null;
  const ms = endDelay * 1000;
  return l.quiet >= Math.min(RING_AT_MS, ms / 4) ? Math.max(0, ms - l.quiet) : null;
}
let ringShown = null;   // the whole seconds left that the note and the ring last said
function paintRing() {
  const left = ringLeftMs(), el = $("ring");
  if (el.hidden !== (left === null)) el.hidden = left === null;
  paintHfRing();
  if (left === null) { if (ringShown !== null) { ringShown = null; paintNote(); } return; }
  const n = Math.ceil(left / 1000);
  $("ringp").style.strokeDashoffset = String(Math.round(100 * (1 - left / (endDelay * 1000))));
  if (n !== ringShown) {
    ringShown = n; $("ringn").textContent = n; el.setAttribute("aria-label", t("ring.aria", {n})); el.title = t("ring.aria", {n}); paintNote();
  }
}
// Keep the turn open: Esc, or a tap on the ring. The words so far wait; speech, Return or the cap ends the turn.
function keepOpen() {
  if (ringLeftMs() === null) return false;
  live.kept = true; ringShown = null; paintRing(); paintNote(); announce(t("ring.keep"));
  return true;
}
$("ring").onclick = keepOpen;
// The camera check (call-lip.js, shown while the talker is on). With no face in the picture the camera is not used: none of these
// says no to speech. Only a face with a shut mouth holds speech back.
function lipSees(now) { return typeof lipMoving === "function" && lipMoving(now); }        // the mouth moves now
function lipFaceNow(now) { return typeof lipFace === "function" && lipFace(now); }         // a face is in the picture now
function lipShutNow(now) { return typeof lipShut === "function" && lipShut(now); }         // a face is there and its mouth is shut
function speechStarts() {
  const l = live;
  // The loud run that started the speech is speech already: it counts as voiced time.
  tl("mic.speech", {loud: l.loud, playing: !!current && !audio.paused, at: tlAt()});
  l.speech = true; l.chunks = l.pre.splice(0); l.ms = l.loud;
  // The utterance goes to the server in pieces while it is said (sendPieces, call-input.js), so its words show as they come.
  if (l.piece) clearInterval(l.piece.timer);
  l.piece = {rid: "u" + Math.random().toString(36).slice(2, 12), chunks: l.chunks, sent: 0, seq: 0, chain: Promise.resolve(), streaming: true,
             ctx: {sampleRate: l.rate},
             over: () => (barge === "talk" && held && !held.armed && !l.resting ? {interrupted: held.id, at: held.at} : {}),   // the server judges the words against the answer
             onSpeech: () => wordsInterrupt(l)};
  { const p = l.piece; p.timer = setInterval(() => sendPieces(p), PIECE_MS); } l.voiced = l.loud; l.quiet = 0; l.loud = 0; l.floorTaken = false;
  l.lastVoice = performance.now();
  l.mouthMs = lipSees(l.lastVoice) ? l.voiced : 0;
  l.facedMs = lipFaceNow(l.lastVoice) ? l.voiced : 0;
  l.gated = false;
  if (l.resting) { paintAll(); return; }   // resting: no answer is held, nothing is interrupted
  if (lipShutNow(l.lastVoice)) { l.gated = true; paintAll(); return; }   // the camera sees a shut mouth: no interruption yet
  holdFor(l);
}
// Speech holds the answer that plays, and sound alone does nothing to it: the volume stays and the voice plays on. With "By talking"
// the answer stops only in wordsInterrupt (real words heard meanwhile); with a cue word, after the turn comes back (sendLive).
function holdFor(l) {
  if (held && held.armed) { clearTimeout(held.armTimer); held.armTimer = 0; }   // the question after a cue word
  else if (!held && current && !audio.paused) {
    held = {id: current.id, at: heardAt(), from: sentenceStart(), paused: false, armed: false, armTimer: 0};
  }
  paintAll();
}
// The speech engine returned words, while the user still speaks, that the server takes as real speech: the answer stops now and goes on
// from the start of its sentence if the utterance turns out to be nothing (settle). Only "By talking"; the camera gate (holdFor is not
// reached while a shut mouth holds the speech back) decides before it.
function wordsInterrupt(l) {
  if (live !== l || !l.speech || l.gated || l.resting || barge !== "talk") return;
  if (!held || held.paused || held.armed || audio.paused) return;
  tl("live.pause", {why: "words", at: tlAt()});
  audio.pause(); held.paused = true; paintAll();
}
function speechEnds() {
  const l = live;
  const u = {chunks: l.chunks, rate: l.rate, over: held && !l.resting ? {id: held.id, at: held.at} : null,
             gate: !l.resting && barge === "keyword" && !!held && !held.armed, resting: l.resting};
  const voiced = l.voiced, mouthMs = l.mouthMs || 0, facedMs = l.facedMs || 0;
  const piece = l.piece; l.piece = null;
  if (piece) { clearInterval(piece.timer); sendPieces(piece); u.piece = piece; }
  tl("mic.end", {voiced, ms: l.ms, over: u.over, gate: u.gate, held: held ? {paused: held.paused} : null});
  l.speech = false; l.kept = false; l.chunks = []; l.ms = 0; l.voiced = 0; l.quiet = 0; l.mouthMs = 0; l.facedMs = 0; l.gated = false;
  paintRing();
  if (voiced < LIVE.minSpeechMs) { dropPieces(piece); settle(); return; }   // a click or a breath: nothing to send
  // A face was in the picture and its mouth hardly moved: not the user's voice. With no face the camera has no say.
  if (typeof lipKeeps === "function" && !lipKeeps(mouthMs, facedMs, voiced)) { dropPieces(piece); lipIgnored(); settle(); return; }
  liveQueue.push(u); paintAll(); drainLive();
}
async function drainLive() {
  if (liveSending) return;
  liveSending = true;
  while (liveQueue.length) await sendLive(liveQueue.shift());
  liveSending = false;
  settle();
}
// What happens to a held answer once nothing more is being said or sent: a newer answer plays, else the
// held one picks up from the start of its sentence. An answer that was stopped for a question is not held.
function settle() {
  if ((live && live.speech) || liveQueue.length || liveSending || (held && held.armed)) return;
  const h = held; held = null;
  tl("live.settle", {held: h ? {id: h.id, paused: h.paused, from: h.from} : null, deferred: deferred ? deferred.id : null});
  audio.volume = 1;
  if (deferred) { const e = deferred; deferred = null; load(view.entries.find(x => x.id === e.id) || e, true); return; }
  if (h && h.paused && current && current.id === h.id) { audio.currentTime = h.from; audio.play().catch(() => {}); }
  paintAll();
}
// The user took the player in hand (Space, a button): whatever speech was holding lets go of it.
function release() {
  if (!held) return;
  tl("live.release", {answer: held.id});
  clearTimeout(held.armTimer); held = null; audio.volume = 1;
}
// A soft tone in the headphones: a higher one when a cue word stopped the answer, a lower one when a turn went.
function chime(freq) {
  const ctx = live && live.ctx;
  if (!ctx || ctx.state !== "running") return;
  const o = ctx.createOscillator(), g = ctx.createGain();
  o.frequency.value = freq; g.gain.setValueAtTime(0.0001, ctx.currentTime);
  g.gain.exponentialRampToValueAtTime(0.05, ctx.currentTime + 0.02); g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.18);
  o.connect(g); g.connect(ctx.destination); o.start(); o.stop(ctx.currentTime + 0.2);
}
function flash(text) { liveFlash = {text, until: Date.now() + 2500}; setTimeout(paintAll, 2600); }
async function sendLive(u) {
  const q = new URLSearchParams({lang: language, live: "1", settled: "1"});   // the page waited the whole pause: the server holds nothing more
  if (u.over) { q.set("interrupted", u.over.id); q.set("at", u.over.at); }
  if (u.gate) q.set("keyword", "1");
  if (u.resting) q.set("resting", "1");   // heard and dropped by the server, unless it is the words that wake the page
  const sayingBack = u.resting ? null : answering;  // the [[say back]] question this utterance may answer: it goes with the turn
  if (sayingBack) q.set("answering", sayingBack);
  if (!u.gate && !u.resting) { busy = true; paintAll(); }
  const wav = toWav(u.chunks, u.rate);
  // The words the server heard from the pieces while they were said: every piece must have reached it first.
  if (u.piece) {
    await u.piece.chain;
    u.piece.closed = true;
    if (u.piece.streaming && u.piece.seq) { q.set("rid", u.piece.rid); q.set("pieces", String(u.piece.seq)); }
  }
  let body = null;
  // A restarting server (503) or a dropped connection is tried again for a while; what still does not
  // go is kept for Send again, as a recording is in Press to talk.
  for (let tries = 0; ; tries++) {
    try {
      const resp = await api("/api/listen?" + q, {method: "POST", body: wav, headers: {"Content-Type": "audio/wav"}});
      if (resp.status === 503 && tries < 5) { await later(1000 * 2 ** tries); continue; }
      const got = await resp.json().catch(() => ({}));
      if (resp.ok) body = got;
      else if (![410, 413].includes(resp.status) && !u.gate && !u.resting) keepRecording(wav, got.error || t("send.http", {code: resp.status}));
      else showError(got.error || t("send.http", {code: resp.status}));
    } catch (err) {
      if (tries < 3) { await later(1000 * 2 ** tries); continue; }
      if (!u.gate && !u.resting) keepRecording(wav, t("send.failed", {why: err.message})); else showError(t("send.failed", {why: err.message}));
    }
    break;
  }
  busy = false;
  hideHeard();
  tl("live.reply", body ? {command: body.command || null, held: !!body.held, keyword: !!body.keyword, entry: body.entry ? body.entry.id : null,
     ignored: !!body.ignored, resting: !!body.resting, text: (body.text || (body.entry && body.entry.text) || "").slice(0, 120)} : {none: true});
  if (body && body.command) {
    runCommand(body.command, body);
  } else if (body && body.held) {
    // A thought left hanging ("so what about the… um"): the server waits for its end, so a turn is coming.
    if (held) { audio.pause(); clearTimeout(held.armTimer); held = null; }
    audio.volume = 1; deferred = null;
  } else if (body && body.keyword) {
    // A cue word alone: the answer stops where it was, and what is said next is the question.
    if (held) {
      audio.pause(); held.paused = true; held.armed = true; audio.volume = 1;
      held.armTimer = setTimeout(() => { if (held && held.armed && !(live && live.speech)) { held.armed = false; settle(); } }, LIVE.armedMs);
    }
    chime(880);
  } else if (body && body.entry) {
    if (held) { audio.pause(); clearTimeout(held.armTimer); held = null; }
    audio.volume = 1; deferred = null;
    chime(520);
    turnSent({via: "live", text: "", entry: body.entry.id});
    if (sayingBack && answering === sayingBack) { answering = null; $("text").placeholder = t("ph.talk"); clearStop(); }
    view.v = -1; if (wake) wake();
  } else if (body && !body.ignored && !body.resting && !u.over && !u.resting) flash(t("live.nocatch"));
  paintAll();
}
// "slower", "faster" and "say that again slower" move the voice speed one step (the player's chip does the same by hand); a held
// answer goes on at the new speed, and the last one also starts the sentence again.
const SPEED_STEP = {slower: -1, faster: 1, repeat_slower: -1};
function speedBySpeech(cmd, h) {
  const at = SPEEDS.indexOf(speed), to = Math.min(SPEEDS.length - 1, Math.max(0, (at < 0 ? SPEEDS.indexOf(1) : at) + SPEED_STEP[cmd]));
  if (to === at) flash(t(SPEED_STEP[cmd] < 0 ? "live.slowest" : "live.fastest"));
  else { setSpeed(SPEEDS[to]); flash(t(SPEED_STEP[cmd] < 0 ? "live.slower" : "live.faster", {x: speed})); }
  if (cmd === "repeat_slower" && current) { readerPlays(current); takeVoice(); audio.currentTime = h ? h.from : sentenceStart(); audio.play().catch(() => {}); }
  else if (h && h.paused && current) { audio.currentTime = h.from; audio.play().catch(() => {}); }
}
// A spoken command, acted on here: no turn, no wait for Claude.
function runCommand(cmd, body) {
  tl("live.command", {cmd});
  chime(700);
  if (cmd === "rest") { setResting(true); return; }
  if (cmd === "wake") { setResting(false); flash(t("live.awake")); return; }
  if (cmd === "withdraw") { flash(t("live.taken")); if (held) { held.armed = false; } return; }  // settle resumes a held answer
  const h = held;
  release();
  if (cmd in SPEED_STEP) { speedBySpeech(cmd, h); return; }
  if (cmd === "pause") { audio.pause(); return; }
  // resume, repeat and back all play
  if (!current) { const e = lastAnswer(); if (e && e.speech === "ready") { readerPlays(e); takeVoice(); load(e, true); } return; }
  readerPlays(current); takeVoice();
  if (cmd === "resume") { if (h && h.paused) audio.currentTime = h.from; audio.play().catch(() => {}); return; }
  if (cmd === "repeat") { audio.currentTime = h ? h.from : sentenceStart(); audio.play().catch(() => {}); return; }
  if (cmd === "back") { if (h) audio.currentTime = h.from; jump(-1); audio.play().catch(() => {}); }
}

// ---- the microphone: the one picked in Settings, else a USB or wireless one (a clip-on), else the system's ----------
// Chrome names the inputs only once the page may use the microphone, so the list is read again after each start.
let mics = [];              // the audio inputs: [{id, label}]
const PREFERRED_MIC = /usb|wireless/i;
async function listMics() {
  const md = navigator.mediaDevices;
  if (!md || !md.enumerateDevices) return mics;
  try {
    mics = (await md.enumerateDevices()).filter(d => d.kind === "audioinput" && d.deviceId && !["default", "communications"].includes(d.deviceId))
      .map(d => ({id: d.deviceId, label: d.label || ""}));
  } catch { /* the list stays as it was */ }
  paintMics();
  return mics;
}
// The device to open: the one kept, while it is plugged in; else a USB or wireless one; else "" for the system's choice.
function chosenMic() {
  const kept = store.get("mic", "");
  if (kept) return mics.some(m => m.id === kept) ? kept : "";
  const usb = mics.find(m => PREFERRED_MIC.test(m.label));
  return usb ? usb.id : "";
}
// Both ways of talking open the microphone here. A device that is gone falls back to the system's choice.
async function openMic() {
  await listMics();
  const a = {echoCancellation: true, noiseSuppression: true, autoGainControl: true}, id = chosenMic();
  if (id) a.deviceId = {exact: id};
  try { return await navigator.mediaDevices.getUserMedia({audio: a}); }
  catch (err) { if (!a.deviceId) throw err; delete a.deviceId; return navigator.mediaDevices.getUserMedia({audio: a}); }
}
function pickMic(id) {
  store.set("mic", id); paintMics();
  if (live) { hfMoving = true; stopLive(); hfMoving = false; startLive(); }   // the open microphone moves to the one picked
}
// Settings > Listening: System default, then each input by name; the one that will open is pressed.
function paintMics() {
  const box = $("mics"); if (!box) return;
  const open = chosenMic();
  const rows = [{id: "", label: t("mic.default")}, ...mics.map((m, i) => ({id: m.id, label: m.label || t("mic.n", {n: i + 1})}))];
  box.replaceChildren(...rows.map(r => {
    const b = document.createElement("button"); b.type = "button"; b.className = "mic"; b.dataset.choice = r.id;
    b.setAttribute("aria-pressed", String(r.id === open));
    b.textContent = r.label; b.onclick = () => pickMic(r.id);
    return b;
  }));
  $("microw").hidden = !mics.length;
}
if (navigator.mediaDevices && navigator.mediaDevices.addEventListener) navigator.mediaDevices.addEventListener("devicechange", listMics);
listMics();

// ---- listening only while this tab is in front (Settings > Listening, on by default) ----------------------------------------------
// While the page is hidden or another window has the focus, the open microphone is muted, and it is unmuted when the user comes
// back, unless they had muted it themselves. A press inside the stage (its own frame) still counts as this tab.
let focusOnly = store.get("focusOnly", true) !== false;
let awayMuted = false;
function inThisTab() {
  return document.visibilityState === "visible" && (document.hasFocus() || document.activeElement === $("stage"));
}
function checkFocus() {
  if (!live) { awayMuted = false; return; }
  if (focusOnly && !inThisTab()) {
    if (!live.muted) { awayMuted = true; tl("focus.away"); setMuted(true); }
  } else if (awayMuted) {
    awayMuted = false; tl("focus.back");
    if (live.muted) setMuted(false);
  }
}
for (const ev of ["blur", "focus"]) window.addEventListener(ev, () => setTimeout(checkFocus, 0));
document.addEventListener("visibilitychange", () => setTimeout(checkFocus, 0));
function paintFocusOnly() { $("focusonly").setAttribute("aria-pressed", String(focusOnly)); }
$("focusonly").onclick = () => { focusOnly = !focusOnly; store.set("focusOnly", focusOnly); paintFocusOnly(); checkFocus(); };
paintFocusOnly();
