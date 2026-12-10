#!/usr/bin/env node
/* dataflow.js on the shared DOM shim: a push redraws the board and keeps the question being written,
 * and a change made while the connection was down reaches the page. */
import { readFileSync } from "node:fs";
import { pathToFileURL, fileURLToPath } from "node:url";
import path from "node:path";
import vm from "node:vm";
const { install, document, ShimEvent } = await import(pathToFileURL(process.env.WC_DOM_SHIM).href);
install();
globalThis.Event = globalThis.CustomEvent = ShimEvent;
globalThis.MutationObserver = class { observe() {} disconnect() {} };
const here = path.dirname(fileURLToPath(import.meta.url));
const micro = async () => { for (let i = 0; i < 30; i++) await null; };
const assert = (ok, what) => { if (!ok) { console.error("FAIL " + what); process.exit(1); } };

document.body.innerHTML = '<div id="app"></div>';
const node = (id, name) => ({ id, layer: "api", role: "R", name, file: "A.java", line: 1 });
let flow = { seed: "s", slices: [{ id: "x", title: "X", nodes: [node("n1", "One"), node("n2", "Two")] }] };
let threads = {}, onDelta = null;
const sent = [];
window.WebCompanion = globalThis.WebCompanion = {
  api: { fetchJSON: async (p) => (p === "threads" ? threads : { body: flow, version: 1 }), submit: async (p) => { sent.push(p); } },
  init: (o) => { onDelta = o.onDelta; },
};
window.WcThreads = globalThis.WcThreads = { derive: (t) => t };
vm.runInThisContext(readFileSync(path.join(here, "..", "static", "dataflow.js"), "utf8"));
await micro();

// The stream's first snapshot.
onDelta({ kind: "item", anchor: "__flow__", version: 1, initial: true });
onDelta({ kind: "thread", anchor: "node:n2", version: 1, initial: true });

document.querySelector("#n-n1 .ic.ask").click();
const area = document.querySelector("#n-n1 .ask-form textarea");
area.value = "half a question";
flow = { ...flow, seed: "s2", slices: [{ id: "x", title: "X", nodes: [node("n1", "One more"), node("n2", "Two")] }] };
onDelta({ kind: "item", anchor: "__flow__", version: 2, initial: false });
await micro();
assert(document.querySelector("#n-n1 .nm").textContent === "One more", "the push redraws the board");
assert(document.querySelector("#n-n1 .ask-form textarea")?.value === "half a question", "a push keeps the question being written");
document.querySelector("#n-n1 .ask-form button").click();
await micro();
assert(sent.length === 1 && sent[0].text === "half a question", "the kept question sends");
assert(document.querySelector("#n-n1 .pending"), "the page as it is now shows the question waiting");

// The connection dropped; the daemon's next stream opens with a snapshot.
flow = { ...flow, slices: [{ id: "x", title: "X", nodes: [node("n1", "Third"), node("n2", "Two")] }] };
threads = { "node:n2": { latest_synthesis: "the answer", title: "", question: "q" } };
onDelta({ kind: "item", anchor: "__flow__", version: 3, initial: true });
await micro();
onDelta({ kind: "thread", anchor: "node:n2", version: 2, initial: true });
await micro();
assert(document.querySelector("#n-n1 .nm").textContent === "Third", "a push made while the connection was down is drawn");
assert(document.querySelector("#n-n2 .msg.claude"), "an answer given while the connection was down is shown");
