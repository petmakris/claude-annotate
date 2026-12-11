// ---- the camera check, its window and its gauge --------------------------------------------------
// The camera helps only while it sees a face. Google's MediaPipe face tracker runs in this page, on this machine: for each video
// frame it says whether a face is there, how far the jaw is open (the `jawOpen` blendshape) and how the head is turned (the facial
// transformation matrix). No picture leaves the browser; the library and its model are downloaded once from their public addresses.
//
// The rule. With no face in the picture (none found, or the head turned far away) the camera is not used at all: live speech works
// exactly as it does without the camera. Only while a face is in the picture does the mouth decide: speech with the mouth shut (a
// song, a radio, someone else in the room) is dropped and never interrupts an answer.
//
// The camera button in the strip opens the camera window (over the page, never inside the panel). The window shows the picture
// and the gauge, which is the switch and the display: off, paused (the microphone is muted or Live is off, so the camera
// stream is stopped), starting, no face (dashed ring, grey dots), quiet (green ring, flat green dots), talking (five bars that move
// with the jaw) and dropped (amber, with a badge counting the sounds dropped in this call). The page never starts the camera by
// itself: it starts off, and "on last time" is only remembered to say so in the gauge's tooltip.
const LIP = {
  lib: "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@1.3.0",
  model: "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
  everyMs: 66,       // about 15 frames a second: enough for lips, a quarter of the work of every animation frame
  windowMs: 500,     // how far back "the mouth moves" looks
  range: 0.05,       // the jaw score must vary this much in that window: talking opens and closes the mouth
  keepMs: 2000,      // jaw scores kept
  faceMs: 300,       // a face seen in the last detection, no older than this, is in the picture
  maxYaw: 35,        // degrees: a head turned further than this counts as no face
  faceShare: 0.5,    // an utterance is judged by the mouth only when a face was in the picture for at least half of its voiced time
  shareOfSpeech: 0.25,  // then it is kept when the mouth moved for at least this share of the time the face was there
  minMouthMs: 250,
  droppedMs: 2500,   // how long the gauge shows Dropped after a sound is dropped
};
let lip = null;          // the running check: {stream, video, timer, jaw: [[t, score]], face, seenAt, yaw, starting, token}
let lipMarker = null;    // MediaPipe's face landmarker, kept across pauses so a restart is quick
let lipWant = false;     // the user turned the check on in this page
let lipDropped = 0, lipDroppedAt = -1e9;   // sounds dropped in this call, and when the last one was
let lipTokens = 0;

function lipOn() { return !!(lip && !lip.starting && lip.video); }
// A face is in the picture now: found by the last detection, recent, and not turned far away.
function lipFace(now = performance.now()) { return lipOn() && lip.face && now - lip.seenAt <= LIP.faceMs; }
// The camera decides about speech only while it sees a face.
function lipJudges(now = performance.now()) { return lipFace(now); }
// The mouth opened and closed in the last half second: the user is the one speaking.
function lipMoving(now = performance.now()) {
  if (!lipFace(now)) return false;
  let lo = 1, hi = 0;
  for (const [t, s] of lip.jaw) if (now - t <= LIP.windowMs) { lo = Math.min(lo, s); hi = Math.max(hi, s); }
  return hi - lo >= LIP.range;
}
// The camera sees a face with a shut mouth: speech now is not the user's, so it does not interrupt.
function lipShut(now = performance.now()) { return lipJudges(now) && !lipMoving(now); }
// The utterance that just ended: dropped only when a face was there for most of it and the mouth hardly moved.
function lipKeeps(mouthMs, facedMs, voicedMs) {
  if (!lipOn() || facedMs < voicedMs * LIP.faceShare) return true;
  return mouthMs >= Math.min(facedMs, Math.max(LIP.minMouthMs, facedMs * LIP.shareOfSpeech));
}
function lipIgnored() { lipDropped++; lipDroppedAt = performance.now(); paintLip(); setTimeout(paintLip, LIP.droppedMs + 50); }
// How far the head is turned left or right, in degrees, from the facial transformation matrix (a 4 by 4 pose). The face's forward
// axis is the rotation's third column; its sideways part against its depth part is the turn. The layout of `data` is not documented,
// so both places the sideways part can sit are read: for a turn alone they hold the same value, and a nod or a tilt moves neither.
function lipYaw(m) {
  const d = m && m.data; if (!d || d.length < 16) return 0;
  return Math.atan2(Math.max(Math.abs(d[2]), Math.abs(d[8])), Math.abs(d[10])) * 180 / Math.PI;
}

// The browser draws WebGL in software, or has none.
function lipSoftwareGl() {
  try {
    const gl = document.createElement("canvas").getContext("webgl");
    if (!gl) return true;
    const info = gl.getExtension("WEBGL_debug_renderer_info");
    return /swiftshader|llvmpipe|software/i.test(String(gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER)));
  } catch { return false; }
}
// Whether the camera should run now: the user wants it, the call is live and the microphone listens.
function lipShouldRun() {
  return lipWant && !view.ended && talkMode === "live" && !!live && !live.muted;
}
function lipSync() {
  if (lipShouldRun()) { if (!lip) lipStart(); }
  else if (lip) lipStop();
}
async function lipStart() {
  const token = ++lipTokens;
  lip = {jaw: [], face: false, seenAt: -1e9, yaw: 0, starting: true, token};
  paintLip();
  const mine = () => lip && lip.token === token;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({video: {width: 320, height: 240, facingMode: "user"}, audio: false});
    if (!mine()) { stream.getTracks().forEach(track => track.stop()); return; }
    lip.stream = stream;
    const video = $("lipvideo"); video.srcObject = stream; video.muted = true; await video.play();
    if (!mine()) return;
    if (!lipMarker) {
      const vision = await import(LIP.lib + "/vision_bundle.mjs");
      const files = await vision.FilesetResolver.forVisionTasks(LIP.lib + "/wasm");
      // The GPU is used where the browser has a real one. WebGL drawn in software (SwiftShader, llvmpipe) puts the GPU's work on the
      // CPU: measured in Chrome, about five cores against a third of one for the CPU delegate. Without WebGL the GPU start fails too.
      const make = delegate => vision.FaceLandmarker.createFromOptions(files, {
        baseOptions: {modelAssetPath: LIP.model, delegate},
        outputFaceBlendshapes: true, outputFacialTransformationMatrixes: true, runningMode: "VIDEO", numFaces: 1});
      const marker = lipSoftwareGl() ? await make("CPU") : await make("GPU").catch(() => make("CPU"));
      if (lipMarker) marker.close(); else lipMarker = marker;
    }
    if (!mine()) return;
    lip.video = video; lip.starting = false;
    lipFrame();
  } catch (err) {
    if (!mine()) return;
    lipWant = false; lipStop();
    showError(t("lip.failed", {why: err && err.message ? err.message : String(err)}));
  }
  paintLip();
}
// One detection, then the next in LIP.everyMs: a timer, not every animation frame.
function lipFrame() {
  if (!lipOn()) return;
  const now = performance.now();
  if (lip.video.readyState >= 2) {
    lipSee(lipMarker.detectForVideo(lip.video, now), now);
    paintLip();
  }
  lip.timer = setTimeout(lipFrame, LIP.everyMs);
}
// What one detection found: a face (unless turned too far), and its jaw score.
function lipSee(res, now) {
  const shapes = res && res.faceBlendshapes && res.faceBlendshapes[0];
  const jaw = shapes ? (shapes.categories.find(c => c.categoryName === "jawOpen") || {}).score : null;
  lip.yaw = lipYaw(res && res.facialTransformationMatrixes && res.facialTransformationMatrixes[0]);
  lip.face = jaw != null && lip.yaw <= LIP.maxYaw;
  if (lip.face) { lip.seenAt = now; lip.jaw.push([now, jaw]); }
  else lip.jaw.length = 0;
  while (lip.jaw.length && now - lip.jaw[0][0] > LIP.keepMs) lip.jaw.shift();
}
// Stops the camera stream (its light goes out) and the detections; the landmarker is kept for the next start.
function lipStop() {
  const l = lip; lip = null;
  if (!l) return;
  clearTimeout(l.timer);
  if (l.stream) l.stream.getTracks().forEach(track => track.stop());
  const video = $("lipvideo"); if (video) video.srcObject = null;
  paintLip();
}
// The gauge's press: on or off. Off stops the camera at once; on starts it when the microphone listens.
function lipToggle() {
  lipWant = !lipWant;
  store.set("lipLast", lipWant);
  lipSync(); paintLip();
}

function lipState(now = performance.now()) {
  if (!lipWant) return "off";
  if (!lip) return "paused";
  if (lip.starting || !lip.video) return "starting";
  if (now - lipDroppedAt < LIP.droppedMs) return "dropped";
  if (!lipFace(now)) return "noface";
  return lipMoving(now) ? "talking" : "still";
}
const LIP_TIPS = {off: "lip.tip.off", paused: "lip.tip.paused", starting: "lip.tip.starting", noface: "lip.tip.noface",
                  still: "lip.tip.still", talking: "lip.tip.talking", dropped: "lip.tip.dropped"};
// The five bars: dots while the mouth is still, dancing with the jaw while it moves.
function lipBars(state, now) {
  const jaw = state === "talking" && lip.jaw.length ? lip.jaw[lip.jaw.length - 1][1] : 0;
  const bars = $("camera").querySelectorAll(".gbar");
  bars.forEach((r, i) => {
    const w = jaw * (reduced.matches ? 1 : 0.55 + 0.45 * Math.sin(now / 90 + i * 1.3));
    const h = Math.round((5 + Math.max(0, Math.min(1, w)) * 26) * 10) / 10;
    const was = r.getAttribute("height");
    if (was !== String(h)) { r.setAttribute("height", String(h)); r.setAttribute("y", String(Math.round((33 - h / 2) * 10) / 10)); }
  });
}
let lipPainted = "";
function paintLip() {
  const btn = $("camera"), col = $("gaugecol"); if (!btn || !col) return;
  lipSync();
  const now = performance.now(), state = lipState(now);
  col.hidden = !!view.ended;
  const open = $("camopen"); open.hidden = !!view.ended;
  if (view.ended && !$("camdlg").hidden) camClose();
  const tile = $("lipvideo"), showTile = !!lip && !!lip.stream;
  tile.classList.toggle("shown", showTile); tile.setAttribute("aria-hidden", String(!showTile));
  $("camoff").hidden = showTile;
  lipBars(state, now);
  const badge = lipDropped > 0 && state !== "off" && state !== "paused";
  const last = state === "off" && store.get("lipLast", false);
  const key = [state, badge ? lipDropped : 0, last, uiLang].join("|");
  if (key === lipPainted) return;
  lipPainted = key;
  btn.dataset.state = state; open.dataset.state = state;
  btn.setAttribute("aria-pressed", String(lipWant));
  const cap = t("lip.cap." + state);
  $("gcap").textContent = cap;
  btn.setAttribute("aria-label", t("lip.name") + ": " + cap + (badge ? ". " + tn("lip.count", lipDropped) : ""));
  btn.title = t(last ? "lip.tip.last" : LIP_TIPS[state]) + (badge ? " · " + tn("lip.count", lipDropped) : "");
  $("gbadge").style.display = badge ? "" : "none";
  $("gbadget").textContent = lipDropped > 9 ? "9+" : String(lipDropped);
  $("cbadge").hidden = !badge; $("cbadge").textContent = $("gbadget").textContent;
  open.setAttribute("aria-label", t("cam.open") + ": " + cap); open.title = btn.title;
}
// The camera window: opened by the camera button, closed by ×, Escape or a press outside it. It is modal: the focus goes into it
// and back to the camera button when it closes. Its title moves it; its corner sizes it (CSS resize).
function camOpen() {
  $("camdlg").hidden = false; $("camopen").setAttribute("aria-expanded", "true");
  backOpen("camera", camClose);   // the phone's Back closes the window
  paintLip(); $("camera").focus();
}
function camClose() {
  if ($("camdlg").hidden) return;
  $("camdlg").hidden = true; $("camopen").setAttribute("aria-expanded", "false");
  backShut("camera");
  if (!view.ended) $("camopen").focus();
}
$("camopen").onclick = () => ($("camdlg").hidden ? camOpen() : camClose());
$("camclose").onclick = camClose;
$("camdlg").addEventListener("pointerdown", e => { if (e.target === $("camdlg")) camClose(); });
$("camdlg").addEventListener("keydown", e => {
  if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); camClose(); return; }
  if (e.key !== "Tab") return;   // the focus stays inside the window
  const items = [...$("camwin").querySelectorAll("button:not([hidden])")];
  const first = items[0], last = items[items.length - 1];
  if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
});
(() => {
  const win = $("camwin"), bar = $("camtb");
  let drag = null;
  bar.addEventListener("pointerdown", e => {
    if (e.target.closest("button")) return;
    const r = win.getBoundingClientRect();
    win.classList.add("moved"); win.style.left = r.left + "px"; win.style.top = r.top + "px";
    drag = {dx: e.clientX - r.left, dy: e.clientY - r.top}; bar.setPointerCapture(e.pointerId);
  });
  bar.addEventListener("pointermove", e => {
    if (!drag) return;
    const x = Math.max(0, Math.min(innerWidth - 80, e.clientX - drag.dx)), y = Math.max(0, Math.min(innerHeight - 40, e.clientY - drag.dy));
    win.style.left = x + "px"; win.style.top = y + "px";
  });
  bar.addEventListener("pointerup", () => { drag = null; });
})();
$("camera").onclick = lipToggle;
paintLip();
