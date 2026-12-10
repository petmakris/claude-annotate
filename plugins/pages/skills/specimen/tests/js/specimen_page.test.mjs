#!/usr/bin/env node
/* specimen.js on the shared DOM shim: a comment being written survives a redraw of the page, and a
 * push made while the connection was down is drawn. */
import { readFileSync } from "node:fs";
import { pathToFileURL, fileURLToPath } from "node:url";
import path from "node:path";
import vm from "node:vm";
const { install, document, ShimEvent } = await import(pathToFileURL(process.env.WC_DOM_SHIM).href);
install();
globalThis.Event = globalThis.CustomEvent = ShimEvent;
const here = path.dirname(fileURLToPath(import.meta.url));
const micro = async () => { for (let i = 0; i < 30; i++) await null; };
const assert = (ok, what) => { if (!ok) { console.error("FAIL " + what); process.exit(1); } };

const root = document.createElement("main");
root.setAttribute("data-wc-root", "");
document.body.append(root);
const field = (name) => ({ name, declared: "String", base: "String", nullability: "unmarked", line: 1 });
const page = (value) => ({ __specimen__: { body: {
  root: "app.A", types: { "app.A": { kind: "data", source: "/w/A.java", line: 1, fields: [field("one"), field("two")] } },
  instance: { kind: "object", type: "app.A", fields: { one: { kind: "scalar", value } } } } } });
let items = page("first"), onDelta = null;
window.WebCompanion = globalThis.WebCompanion = {
  api: { fetchJSON: async () => items }, init: (o) => { onDelta = o.onDelta; } };
vm.runInThisContext(readFileSync(path.join(here, "..", "..", "static", "specimen.js"), "utf8"));
await micro();
onDelta({ kind: "item", anchor: "__specimen__", version: 1, initial: true });

// The comment box the runtime (core.js) opens after the row.
const row = root.querySelectorAll("[data-wc-anchor]").find((r) => r.getAttribute("data-wc-anchor") === "app.A#one");
const box = document.createElement("div");
box.setAttribute("data-wc-composer", "app.A#one");
const area = document.createElement("textarea");
box.append(area); area.value = "half a comment";
row.parentNode.insertBefore(box, row.nextSibling);

items = page("second");
onDelta({ kind: "item", anchor: "__specimen__", version: 2, initial: false });
await micro();
assert(root.textContent.includes("second"), "a push is drawn");
assert(root.contains(box) && area.value === "half a comment", "the comment being written is still there");
assert(box.previousElementSibling.getAttribute("data-wc-anchor") === "app.A#one", "under its own row");

items = page("third");
onDelta({ kind: "item", anchor: "__specimen__", version: 3, initial: true });
await micro();
assert(root.textContent.includes("third"), "a push made while the connection was down is drawn");
