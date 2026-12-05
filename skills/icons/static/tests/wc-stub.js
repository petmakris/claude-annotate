// The part of webcompanion's /_wc/core.js the picker uses (init, api.BASE, fetchJSON, pasteImage), for the
// fake daemon. The real file is the daemon's; this one only exists so a browser can open the page with no daemon.
(function () {
  const BASE = location.pathname.replace(/[^/]*$/, "");
  const api = {
    BASE,
    writable: true,
    async fetchJSON(path, opts) {
      const r = await fetch(BASE + path, opts || {});
      if (!r.ok) throw new Error(`${path}: ${r.status}`);
      return r.json();
    },
    async pasteImage(blob) {
      const r = await fetch(BASE + "api/upload", { method: "POST", headers: { "Content-Type": blob.type || "image/png" }, body: blob });
      if (!r.ok) throw new Error("upload failed: " + r.status);
      return r.json();
    },
  };
  window.WebCompanion = {
    api,
    init({ onDelta }) {
      const es = new EventSource(BASE + "stream");
      es.addEventListener("item-changed", (ev) => { const d = JSON.parse(ev.data); onDelta({ kind: "item", anchor: d.anchor, version: d.version, initial: !!d.initial }); });
    },
  };
})();
