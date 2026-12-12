// The message drawer (M): the bottom of the panel. At rest it is one slim row: Tools (+), the field and the microphone. The first word
// typed opens it into a drawer over the conversation with its toolbar on top (Tools and Clear on the left, Refine and Send on the right) and the
// words under it at the panel's full width. It grows with the words up to half the panel, then scrolls. On a touch screen a swipe on
// the toolbar moves it: up to the whole panel, down to half and then closed. Back closes one height and never drops a word: words
// left in a closed drawer show as a draft in the slim row. A recording by hand opens it too, the words filling it; Back is Stop then.
// An answer being said turns the slim row into one line with its pause. Hands-free turns it into one green line with Stop.
//
//   setDrawer(h)    rest, half or full; the history step that Back takes, the field's focus and the first-times tip
//   drawerCap()     how tall the field may grow now (call-wait.js fitText asks)
//   paintDrawer()   the drawer's state on #pill and #app, the tools' rows, the hands-free line (from paintPill)

let drawerH = "rest";       // "rest", "half" or "full"
let drawerByRec = false;    // a recording opened it: it closes again when the recording leaves nothing in the field
const touchy = matchMedia("(pointer: coarse)");   // a finger: Back steps through the heights, and the swipe and its tip apply
const DRAWER_TIPS = 3;      // the swipe's tip shows the first few times the drawer opens, then never again
const SWIPE_PX = 36;

// `keep`: the field keeps its focus (the words were only deleted), so the keyboard stays up.
function setDrawer(h, keep = false) {
  if (h === drawerH || (h !== "rest" && (CFG.readonly || view.ended))) return;
  const was = drawerH; drawerH = h;
  if (h === "rest") { drawerByRec = false; if (!keep && document.activeElement === $("text")) $("text").blur(); }
  if (touchy.matches) {   // the phone's Back takes one height away: a step in the history for each height above rest
    // Emptied with the keyboard up, the step stays until the field lets go of the focus: a step taken back while Back is pressed
    // could take the page itself with it.
    if (h === "rest") { backShut("drawerfull"); if (!keep) backShut("drawer"); }
    else {
      backOpen("drawer", () => drawerBack("drawer"));
      if (h === "full") backOpen("drawerfull", () => drawerBack("drawerfull")); else backShut("drawerfull");
    }
  }
  if (was === "rest" && h === "half") drawerTip();
  if (h !== "half") $("dtip").hidden = true;
  paintDrawer();
  fitText();
}
// Back on a height: a recording is stopped (its words kept) and the drawer stays; otherwise the drawer goes down one height.
function drawerBack(step) {
  if (recorder) { sendRecording(); backOpen(step, () => drawerBack(step)); return; }
  if (step === "drawer" && drawerH === "rest") { $("text").blur(); return; }
  setDrawer(step === "drawerfull" ? "half" : "rest");
}
// How tall the field may be: one line at rest, half the panel less the toolbar when open, the whole panel when full.
function drawerCap() {
  if (drawerH === "full") return Infinity;
  if (drawerH === "rest") return 46;   // one line: the words wait as a draft
  const panel = $("panel").getBoundingClientRect().height || 0;
  return Math.max(120, Math.round(panel * 0.5) - 64);
}
function drawerTip() {
  if (!touchy.matches) return;
  const n = store.get("drawerTips", 0);
  if (n >= DRAWER_TIPS) return;
  store.set("drawerTips", n + 1);
  $("dtip").hidden = false;
  setTimeout(() => { $("dtip").hidden = true; }, 4000);
}

// ---- words open it ------------------------------------------------------------------------------------------------------
// An empty field is the slim row, focused or not, as a phone's messages are. The first word opens the drawer, and the last one
// deleted closes it again with the keyboard still up. A tap on a draft opens it with its words.
$("text").addEventListener("focus", () => { if (drawerH === "rest" && $("text").value.trim()) setDrawer("half"); });
$("text").addEventListener("blur", () => setTimeout(() => { if (drawerH === "rest" && document.activeElement !== $("text")) backShut("drawer"); }, 300));
// The draft in the slim row, and the line of an answer being said: a tap opens the field.
$("draftb").onclick = () => { setDrawer("half"); $("text").focus(); };
$("ppl").onclick = () => { setDrawer("half"); $("text").focus(); };

// ---- Clear -------------------------------------------------------------------------------------------------------------
// The eraser empties the field; the line above it says so, with Undo, so a stray tap loses nothing.
$("clear").onclick = () => {
  const words = $("text").value; if (!words.trim()) return;
  $("text").value = ""; spoken = false; fitText();
  noteSend(t("act.cleared"), "", false, {label: t("act.undo"), run: () => { if (!$("text").value.trim()) { $("text").value = words; fitText(); setDrawer("half"); $("text").focus(); } }});
  $("text").focus();
};

// ---- the tools behind + -------------------------------------------------------------------------------------------------
popButton("tools", "pTools");
popButton("hfmore", "pTools");   // the green line's words open the same sheet: how hands-free listens is picked there

$("toolplay").onclick = () => { showPop(null); togglePlay(); };
$("hfstop").onclick = () => { if (hf) hfEnd(); else if (meetingRunning()) hfTell(false, "meeting").then(() => { view.v = -1; if (wake) wake(); }); };   // a reloaded page can stop the meeting it finds running
// A row's press is the row's own: hands-free, the camera window, a copy. The sheet goes with it.
$("pTools").addEventListener("click", ev => { const stay = keepSheet && ev.target.closest("#handsfree"); keepSheet = false; if (ev.target.closest("button") && !stay && !ev.target.closest("#hfmodes")) setTimeout(() => { if (openPop === "pTools") showPop(null); }, 0); });

// ---- the swipe on the toolbar, and a long press that says a button's word ------------------------------------------------
// The toolbar is the handle: the drawer has none. A press on it that moves up or down by more than SWIPE_PX changes the height,
// and the click that ends it is not a press of the button under the finger. A press on a toolbar button keeps the field's focus,
// so the keyboard stays up.
let swipe = null, swallowTap = false, tipTimer = 0;
$("pill").addEventListener("pointerdown", ev => {
  if ((ev.button || 0) > 0) return;
  const on = ev.target.closest && ev.target.closest(".ib, .act, .converse");
  if (on && touchy.matches) tipTimer = setTimeout(() => { longTip(on); }, 520);
  if (drawerH === "rest" || ev.target === $("text")) return;
  const field = $("text").getBoundingClientRect();
  if (field.height && ev.clientY >= field.top) return;
  swipe = {y: ev.clientY, id: ev.pointerId};
  if (on && on !== $("converse") && document.activeElement === $("text")) ev.preventDefault();
});
window.addEventListener("pointermove", ev => {
  if (tipTimer && swipe && Math.abs(ev.clientY - swipe.y) > 10) { clearTimeout(tipTimer); tipTimer = 0; }
});
window.addEventListener("pointerup", ev => {
  clearTimeout(tipTimer); tipTimer = 0;
  const s = swipe; swipe = null;
  if (!s || ev.pointerId !== s.id) return;
  const dy = ev.clientY - s.y;
  if (Math.abs(dy) < SWIPE_PX) return;
  swallowTap = true; setTimeout(() => { swallowTap = false; }, 400);
  if (dy < 0 && drawerH === "half") setDrawer("full");
  else if (dy > 0) setDrawer(drawerH === "full" ? "half" : recorder ? "half" : "rest");
});
window.addEventListener("pointercancel", () => { swipe = null; clearTimeout(tipTimer); tipTimer = 0; });
$("pill").addEventListener("click", ev => { if (swallowTap) { swallowTap = false; ev.stopPropagation(); ev.preventDefault(); } }, true);
// A finger has no hover: a long press on an icon says its word above it for a moment, and is not a press.
function longTip(btn) {
  tipTimer = 0;
  const word = btn.dataset.tip || btn.getAttribute("aria-label") || btn.textContent.trim(); if (!word) return;
  const tip = $("ltip"), box = $("pill").getBoundingClientRect(), at = btn.getBoundingClientRect();
  tip.textContent = word; tip.hidden = false;
  tip.style.left = Math.max(4, at.left - box.left + at.width / 2) + "px"; tip.style.top = (at.top - box.top - 6) + "px";
  swallowTap = true;
  setTimeout(() => { tip.hidden = true; }, 1400);
}

// ---- painted with the foot (paintPill) ----------------------------------------------------------------------------------
function paintDrawer() {
  const pill = $("pill"), rec = !!recorder, words = !!$("text").value.trim(), ended = !!view.ended || !!CFG.readonly;
  if (ended && drawerH !== "rest") setDrawer("rest");
  // A recording by hand opens the drawer so its words have room; when it ends with nothing in the field the drawer closes again.
  if (rec && drawerH === "rest") { drawerByRec = true; setDrawer("half"); return; }
  if (!rec && drawerByRec && !words && document.activeElement !== $("text")) { setDrawer("rest"); return; }
  if (!rec && drawerH === "half" && !words) { setDrawer("rest", document.activeElement === $("text")); return; }
  if (!rec && drawerH === "rest" && words && document.activeElement === $("text")) { setDrawer("half"); return; }
  if (pill.dataset.h !== drawerH) pill.dataset.h = drawerH;
  $("app").dataset.drawer = drawerH;
  pill.toggleAttribute("data-draft", drawerH === "rest" && words && !rec);
  // An answer under way: the slim row is its line, with its pause, until it ends.
  const e = shownAnswer(), making = !!e && (e.speech === "pending" || e.speech === "making");
  const speaking = !$("player").hidden && (making || (!!current && !audio.paused));
  pill.toggleAttribute("data-speaking", speaking);
  const who = personaOf() ? personaOf().name : "Claude";
  const line = making && audio.paused ? t("s.st.voice") : t("player.speaking", {who});
  if ($("ppt").textContent !== line) $("ppt").textContent = line;
  $("clear").hidden = !words || rec;
  $("tools").hidden = ended;
  // The tools' rows: the last answer when it is not already the slim row's, the copy of the words while there are some.
  $("toolplay").hidden = $("player").hidden || speaking || making;
  // Hands-free with the cover off: one green line instead of the field.
  const hfOnNow = (!!hf || meetingRunning()) && !ended, meet = hfOnNow && (!hf || hf.mode === "meeting");
  $("hfline").hidden = !hfOnNow;
  if (hfOnNow) { const st = meet ? meetingLine() : t("hf.s." + hfState()); if ($("hflines").textContent !== st) $("hflines").textContent = st; }
  $("hfmore").disabled = !hf;   // only a page that began hands-free changes how it listens
}
