// A fake webcompanion daemon for the picker page: serves the page, a stub of core.js, the items of one
// scenario (tests/fixture.mjs), an SSE stream, and the library as a mount whose pictures are drawn on the
// fly. It keeps every PUT in `puts`, so a browser run can show what the page wrote.
//
//   node tests/fake-daemon.mjs --scenario s2 --port 8911
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { buildCatalog, libraryJson, consumers, uses, svgFor, scenario } from "./fixture.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const staticDir = path.dirname(here);
const TYPES = { ".js": "text/javascript", ".css": "text/css", ".html": "text/html; charset=utf-8", ".json": "application/json" };

export function startFake({ scenario: name = "s1", port = 0, library = true } = {}) {
  const sc = scenario(name);
  const items = sc.items;
  const puts = [];
  const streams = new Set();
  const catalog = buildCatalog();
  let version = 10;
  const send = (res, code, body, type = "application/json") => { res.writeHead(code, { "Content-Type": type, "Cache-Control": "no-store" }); res.end(body); };
  const json = (res, v, code = 200) => send(res, code, JSON.stringify(v));
  const server = http.createServer((req, res) => {
    const url = new URL(req.url, "http://x");
    const p = url.pathname;
    if (p === "/api/whoami") return json(res, { writable: true });
    if (p === "/_wc/core.js") return send(res, 200, fs.readFileSync(path.join(here, "wc-stub.js")), TYPES[".js"]);
    if (p === "/s/icons/" || p === "/s/icons") return send(res, 200, fs.readFileSync(path.join(staticDir, "index.html"), "utf8").replace('href="icons.css"', 'href="/s/icons/assets/icons.css"').replace(/src="(icons[^"]*\.js)"/g, 'src="/s/icons/assets/$1"'), TYPES[".html"]);
    let m = /^\/s\/icons\/assets\/([\w.-]+)$/.exec(p);
    if (m) { const f = path.join(staticDir, m[1]); return fs.existsSync(f) ? send(res, 200, fs.readFileSync(f), TYPES[path.extname(f)] || "text/plain") : send(res, 404, "no"); }
    if (p === "/s/icons/items" && req.method === "GET") return json(res, items);
    if (p === "/s/icons/stream") {
      res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-cache", Connection: "keep-alive" });
      res.write(`event: connected\ndata: {}\n\n`);
      streams.add(res); req.on("close", () => streams.delete(res));
      return;
    }
    m = /^\/s\/icons\/items\/([\w.-]+)$/.exec(p);
    if (m) {
      const a = m[1];
      if (req.method === "GET") return items[a] ? json(res, items[a]) : json(res, { error: "no such item" }, 404);
      if (req.method === "PUT") {
        let b = ""; req.on("data", (c) => (b += c));
        req.on("end", () => {
          const body = JSON.parse(b || "{}");
          items[a] = { body, version: ++version };
          puts.push({ anchor: a, body });
          // The worker's control thread, in a few lines: a budget action is answered with `req-<id>`.
          if (a.startsWith("ans-") && body.action === "budget") {
            const id = a.slice(4);
            items["req-" + id] = { body: { id, kind: "budget", state: "ready", result: {}, code: null, error: null }, version: ++version };
            for (const s of streams) s.write(`event: item-changed\ndata: ${JSON.stringify({ anchor: "req-" + id, version })}\n\n`);
          }
          for (const s of streams) s.write(`event: item-changed\ndata: ${JSON.stringify({ anchor: a, version })}\n\n`);
          json(res, { ok: true, version });
        });
        return;
      }
    }
    m = /^\/s\/icons\/mounts\/lib\/(.+)$/.exec(p);
    if (m && library) {
      const rel = decodeURIComponent(m[1]);
      if (rel === "library.json") return json(res, libraryJson);
      if (rel === "catalog.json") return json(res, catalog);
      if (rel === "consumers.json") return json(res, consumers);
      if (rel === "build/uses.json") return json(res, uses);
      if (rel.endsWith(".webp")) return send(res, 200, svgFor(rel), "image/svg+xml");
      return send(res, 404, "no");
    }
    if (m) return send(res, 404, "no library");
    send(res, 404, "not found");
  });
  return new Promise((resolve) => server.listen(port, "127.0.0.1", () => resolve({
    url: `http://127.0.0.1:${server.address().port}/s/icons/`, scenario: sc, puts, items, close: () => { for (const s of streams) s.end(); server.close(); },
  })));
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const arg = (k, d) => { const i = process.argv.indexOf("--" + k); return i > 0 ? process.argv[i + 1] : d; };
  const d = await startFake({ scenario: arg("scenario", "s1"), port: +arg("port", 0) });
  console.log(JSON.stringify({ url: d.url, hash: d.scenario.hash, width: d.scenario.width }));
}
