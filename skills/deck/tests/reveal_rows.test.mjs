#!/usr/bin/env node
/* The deck page's scroll-view rows: a slide fills the column's width (as long as
 * it fits the window's height), and a slide with reveal steps gets one frame per
 * step in its row. Runs the real deck.js on the shared DOM shim, which lays
 * nothing out, so it checks the sizes the page computes and the frames it builds.
 * Run: node skills/deck/tests/reveal_rows.test.mjs */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import vm from "node:vm";
import { install, document, settle } from "../../_shared/tests/dom_shim.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
install({ width: 2560, url: "http://deck.test/s/abc/" });
globalThis.innerHeight = 1330;
globalThis.CustomEvent = class { constructor(type, init = {}) { this.type = type; this.detail = init.detail; } };
const model = { deck: "/tmp/d.html", slides: [
  { index: 1, kind: "content", title: "No reveals", elements: [], line_start: 1, line_end: 2 },
  { index: 2, kind: "content", title: "Three reveals", elements: [], line_start: 3, line_end: 4 }] };
globalThis.fetch = async () => ({ ok: true, json: async () => ({ body: model, version: 1 }) });
document.body.innerHTML = '<div id="app"><div id="deckhead"></div><div id="deckbody"></div></div>';
vm.runInThisContext(readFileSync(path.join(here, "..", "static", "deck.js"), "utf8"));
await settle();
const D = globalThis.ClaudeDeck;

let failures = 0, ran = 0;
function test(name, fn) {
  ran++;
  try { fn(); process.stdout.write("  ok   " + name + "\n"); }
  catch (e) { failures++; process.stdout.write("  FAIL " + name + "\n         " + e.message + "\n"); }
}
function eq(a, b, what) {
  const A = JSON.stringify(a), B = JSON.stringify(b);
  if (A !== B) throw new Error((what || "") + " expected " + B + ", got " + A);
}
const wrap = (i) => document.querySelector('.slidewrap[data-slide="' + i + '"]');
// A fake frame document holding the slides, with `.frag` steps on slide 2.
function deckDoc() {
  const box = document.createElement("div");
  box.innerHTML = '<section class="slide"><div class="title">a</div></section>' +
    '<section class="slide"><div class="frag">x</div><div class="frag" data-frag="2">y</div>' +
    '<div class="frag" data-frag="2">z</div><div class="frag" data-frag="5">w</div></section>';
  return { querySelectorAll: (q) => box.querySelectorAll(q) };
}

test("a slide without reveals fills the column's width on a wide window", () => {
  // 2560 wide, column capped at 2200 less 64 padding; 1330 high fits 16:9 at 2169
  eq(D.rowLayout(2136, 1330, 0), { rowW: 2136, mainW: 2136, stepW: 0 });
});

test("a slide without reveals is capped by the window's height, not left at 1280", () => {
  eq(D.rowLayout(2136, 900, 0).mainW, Math.round((900 - 110) * 16 / 9));
  eq(D.rowLayout(1000, 1330, 0).mainW, 1000);
});

test("a slide with reveals shares its row: the full slide first, smaller steps beside it", () => {
  const L = D.rowLayout(2136, 1330, 3);
  eq(L.rowW, 2136);
  eq(L.mainW, Math.round(2136 * 0.58));
  eq(L.stepW > 220 && L.stepW <= L.mainW / 2, true, "step width " + L.stepW);
  eq(L.mainW + 16 + L.stepW <= 2136, true, "a step fits beside the slide");
});

test("the step count is the framework's: shared data-frag numbers are one step", () => {
  eq(D.stepCount(deckDoc(), 1), 0);
  eq(D.stepCount(deckDoc(), 2), 3);
});

test("a slide with N reveal steps gets N step frames in its row, none without", () => {
  D.slideLoaded(wrap(1), deckDoc(), 1);
  D.slideLoaded(wrap(2), deckDoc(), 2);
  eq(wrap(1).querySelectorAll(".stepbox").length, 0);
  eq([...wrap(2).querySelectorAll(".stepbox")].map((b) => b.dataset.step), ["1", "2", "3"]);
  eq([...wrap(2).querySelectorAll(".stepbox .stepcap")].map((c) => c.textContent), ["step 1", "step 2", "step 3"]);
  eq(wrap(2).querySelectorAll(".stepbox iframe").length, 3);
});

test("the rows are sized: full width without steps, the shared row with them", () => {
  eq(wrap(1).style.width, "2136px");
  eq(wrap(2).style.width, "2136px");
  const step = wrap(2).querySelector(".stepbox .slideframe");
  eq(step.style.width, D.rowLayout(2136, 1330, 3).stepW + "px");
});

process.stdout.write(`${ran - failures}/${ran} passed\n`);
process.exit(failures ? 1 : 0);
