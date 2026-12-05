// A small made-up library and the states of design 7, for the page's node test, its fake daemon and its
// screenshots. Nothing here is a real picture: every icon is a drawn shape with an initial, made at request
// time, so no image is ever committed to this public repo (design 4.6).

const FAMILY = {
  glossy: { label: "Gemini glossy", style: "glossy", hue: "#e0457f", licence: "generated", own: true },
  clay: { label: "Gemini clay", style: "clay", hue: "#d9822b", licence: "generated", own: true },
  fluent: { label: "Fluent 3D", style: "3d", hue: "#3a82e6", licence: "mit" },
  noto: { label: "Noto 3D", style: "3d", hue: "#25a574", licence: "ofl" },
  flat: { label: "Noto flat", style: "flat", hue: "#7a5fd8", licence: "apache" },
};

// concept: names per family set (set/id), the English name, the group and keywords by language
const CONCEPTS = [
  { n: "camera", g: "leisure", k: { en: ["camera", "photo", "lens", "photography"], el: ["κάμερα", "φωτογραφία"], es: ["cámara", "foto"], fr: ["appareil photo"], it: ["fotocamera"] },
    refs: ["shared-glossy/camera:glossy", "app-categories/photo:clay", "fluent/camera", "noto/camera", "noto-flat/camera"] },
  { n: "watch", g: "accessories", k: { en: ["watch", "clock", "wrist"], el: ["ρολόι"], es: ["reloj"], fr: ["montre"], it: ["orologio"] },
    refs: ["shared-glossy/watch:glossy", "fluent/watch", "noto/watch", "noto-flat/watch"] },
  { n: "bank", g: "money", k: { en: ["bank", "finance", "savings"], el: ["τράπεζα"], es: ["banco"], fr: ["banque"], it: ["banca"] },
    refs: ["app-categories/bank:clay", "shared-clay/bank:clay", "fluent/bank", "noto-flat/bank"] },
  { n: "wallet", g: "money", k: { en: ["wallet", "money", "purse"], el: ["πορτοφόλι"], es: ["cartera"], fr: ["portefeuille"], it: ["portafoglio"] },
    refs: ["app-categories/wallet:clay", "fluent/wallet", "noto/purse"] },
  { n: "tooth", g: "health", k: { en: ["tooth", "dentist", "teeth"], el: ["δόντι", "οδοντίατρος"], es: ["diente"], fr: ["dent"], it: ["dente"] },
    refs: ["app-categories/dentist:clay", "fluent/tooth", "noto/tooth", "noto-flat/tooth"] },
  { n: "toothbrush", g: "health", k: { en: ["toothbrush", "teeth", "brush"], el: ["οδοντόβουρτσα"], es: ["cepillo"], fr: ["brosse à dents"], it: ["spazzolino"] },
    refs: ["fluent/toothbrush", "noto/toothbrush", "noto-flat/toothbrush"] },
  { n: "key", g: "home", k: { en: ["key", "lock", "house key"], el: ["κλειδί"], es: ["llave"], fr: ["clé"], it: ["chiave"] },
    refs: ["shared-clay/key:clay", "app-categories/key:clay", "fluent/key", "noto-flat/key"] },
  { n: "house", g: "home", k: { en: ["house", "home", "apartment"], el: ["σπίτι"], es: ["casa"], fr: ["maison"], it: ["casa"] },
    refs: ["app-categories/house:clay", "app-categories/apartment:clay", "fluent/house", "noto/house", "noto-flat/house"] },
  { n: "laptop", g: "devices", k: { en: ["laptop", "computer", "notebook"], el: ["φορητός"], es: ["portátil"], fr: ["ordinateur portable"], it: ["portatile"] },
    refs: ["fluent/laptop", "noto-flat/laptop", "noto/laptop", "clay/laptop-graphite-blue:clay"] },
  { n: "desktop computer", g: "devices", k: { en: ["desktop", "computer", "tower"], el: ["υπολογιστής"], es: ["ordenador"], fr: ["ordinateur"], it: ["computer"] },
    refs: ["fluent/desktop-computer", "clay/desktop-tower-white:clay:light", "clay/desktop-tower-black:clay:dark"] },
  { n: "settings", g: "interface", k: { en: ["settings", "gear", "sliders"], el: ["ρυθμίσεις"], es: ["ajustes"], fr: ["réglages"], it: ["impostazioni"] },
    refs: ["shared-glossy/settings:glossy", "noto-flat/gear", "fluent/gear"] },
  { n: "alarm clock", g: "time", k: { en: ["alarm", "clock", "wake"], el: ["ξυπνητήρι"], es: ["despertador"], fr: ["réveil"], it: ["sveglia"] },
    refs: ["shared-clay/alarm-clock:clay", "fluent/alarm-clock", "noto/alarm-clock"] },
  { n: "scale", g: "health", k: { en: ["scale", "weight", "weighing"], el: ["ζυγαριά"], es: ["báscula"], fr: ["balance"], it: ["bilancia"] },
    refs: ["shared-glossy/scale:glossy", "fluent/scale", "noto-flat/scale"] },
  { n: "barcode", g: "shopping", k: { en: ["barcode", "scan", "price"], el: ["γραμμωτός κώδικας"], es: ["código de barras"], fr: ["code-barres"], it: ["codice a barre"] },
    refs: ["shared-glossy/barcode:glossy", "noto-flat/barcode"] },
  { n: "teddy bear", g: "toys", k: { en: ["teddy", "bear", "toy"], el: ["αρκουδάκι"], es: ["osito"], fr: ["ourson"], it: ["orsetto"] },
    refs: ["noto-flat/teddy-bear", "fluent/teddy-bear", "noto/teddy-bear"] },
  { n: "shopping cart", g: "shopping", k: { en: ["cart", "shopping", "trolley"], el: ["καλάθι"], es: ["carrito"], fr: ["panier"], it: ["carrello"] },
    refs: ["shared-glossy/shopping-cart:glossy", "fluent/shopping-cart", "noto/shopping-cart"] },
  { n: "video camera", g: "leisure", k: { en: ["video", "camera", "film"], el: ["βίντεο"], es: ["vídeo"], fr: ["caméra"], it: ["videocamera"] },
    refs: ["noto-flat/video-camera", "fluent/video-camera"] },
  { n: "camera with flash", g: "leisure", k: { en: ["camera", "flash", "photo"], el: ["φλας"], es: ["flash"], fr: ["flash"], it: ["flash"] },
    refs: ["fluent/camera-with-flash"] },
];
const SETS = { "shared-glossy": "glossy", "app-categories": "clay", "shared-clay": "clay", clay: "clay", fluent: "fluent", noto: "noto", "noto-flat": "flat" };

function hash(s) { let h = 2166136261; for (const c of s) { h ^= c.charCodeAt(0); h = Math.imul(h, 16777619); } return h >>> 0; }

export function buildCatalog() {
  const out = [];
  for (const c of CONCEPTS) {
    for (const spec of c.refs) {
      const [ref, , tone] = spec.split(":");
      const [set, id] = ref.split("/");
      const fam = FAMILY[SETS[set]];
      const own = !!fam.own;
      // a clay or glossy picture can carry a name that differs from its id: an id `dentist` is named tooth
      const name = c.n;
      const file = own ? `own/${set}/${id}/128.webp` : `thumbs/${set}/${id}.webp`;
      out.push({
        ref, family: fam.label, name, group: set.startsWith("shared-glossy") ? "Shared glossy" : c.g, keywords: c.k,
        file, file128: own ? file : `free/${set}/${id}.webp`, style: fam.style, sizes: own ? [128] : [72, 128],
        tone: tone || "any", sha256: hash(ref).toString(16).padStart(8, "0").repeat(8), licence: fam.licence, redistribute: "any",
        origin: own ? { how: "imported", from: "shop app 2026-12-05" } : { how: "imported", from: "pinned upstream" }, retired: false, new: ref === "clay/desktop-tower-white",
      });
    }
  }
  return out;
}

export const libraryJson = {
  schema: 1, version: "1.0",
  sets: Object.values(FAMILY).map((f) => ({ family: f.label, style: f.style, licence: f.licence })),
  styles: ["glossy", "clay"],
};

export const consumers = [{ app: "shop", lock: "packages/shared/pictures/used.json" }];
export const uses = {
  "shared-glossy/camera": ["shop app/cartButton"],
  "fluent/watch": ["shop app/trackerCard"],
  "noto-flat/teddy-bear": ["shop app/trackerCard"],
};

// An icon: a soft blob in the family's colour with a highlight and the first letter. Light and dark ones
// differ in tone so the card's two backgrounds show something.
export function svgFor(path) {
  const m = /([a-z-]+)\/([a-z0-9-]+?)(?:\/128)?\.webp$/.exec(path) || [];
  const key = path.includes("drafts") ? path : `${m[1]}/${m[2]}`;
  const setName = m[1] === "128" ? "" : m[1];
  const fam = FAMILY[SETS[setName]] || FAMILY.glossy;
  const h = hash(key);
  const tone = /white/.test(key) ? "#f1f3f6" : /black/.test(key) ? "#1d2027" : fam.hue;
  const dark = /black/.test(key) ? "#000" : /white/.test(key) ? "#aab2c0" : "#00000040";
  const shape = h % 3;
  const letter = path.includes("drafts") ? "W" : (m[2] || key.split("/").pop() || "?").replace(/[^a-z]/g, "").charAt(0).toUpperCase() || "?";
  const body = shape === 0 ? `<circle cx="64" cy="66" r="44" fill="url(#g)"/>` : shape === 1 ? `<rect x="22" y="24" width="84" height="84" rx="26" fill="url(#g)"/>` : `<path d="M64 14 L112 56 L96 112 L32 112 L16 56 Z" fill="url(#g)" stroke-linejoin="round"/>`;
  const fill = (tone === "#f1f3f6" || tone === "#1d2027") ? "" : "";
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="128" height="128"><defs><radialGradient id="g" cx="35%" cy="28%" r="80%"><stop offset="0" stop-color="#fff" stop-opacity=".85"/><stop offset=".18" stop-color="${tone}"/><stop offset="1" stop-color="${tone}"/></radialGradient></defs>${fill}<ellipse cx="64" cy="118" rx="34" ry="5" fill="${dark}"/>${body}<text x="64" y="80" text-anchor="middle" font-family="Helvetica,Arial,sans-serif" font-weight="700" font-size="44" fill="${tone === "#f1f3f6" ? "#5b6577" : "#fff"}" fill-opacity=".92">${letter}</text></svg>`;
}

// ---- states ---------------------------------------------------------------------------------

const min = (n) => new Date(Date.now() - n * 60000).toISOString();
export const status = (over = {}) => ({
  proto: 2, worker: true, key: true, home: "main", version: "1.0+3f9a1c", cap: 40, today: 8, month_images: 38, month_usd: 2.62,
  unpushed: null, dirty: false, by_from: { "nightly-e2e": { today: 12, cap: 12 } }, ...over,
});
const sugg = {
  name: "pocket watch", group: "accessories",
  keywords: { en: ["watch", "clock", "time", "pocket"], el: ["ρολόι", "ώρα"], es: ["reloj", "bolsillo"], fr: ["montre", "poche"], it: ["orologio", "tasca"] },
};
export const R = {
  pick: () => ({ id: "r-81c0", proto: 2, kind: "pick", state: "open", waiting: true, text: "app categories", for: "app categories", asks: ["bank", "wallet", "tooth"], want: 3, from: "session", created: min(3) }),
  ready: () => ({
    id: "r-7f3a", proto: 2, kind: "draw", state: "ready", approved: "page", text: "pocket watch", style: "glossy", n: 4, from: "shop-admin", created: min(12),
    candidates: [{ n: 1, file: "drafts/r-7f3a/1.webp", clear: 0.62 }, { n: 2, file: "drafts/r-7f3a/2.webp", clear: 0.58 }, { n: 3, file: "drafts/r-7f3a/3.webp", clear: 0.61 }, { n: 4, file: "drafts/r-7f3a/4.webp", clear: 0.07, flag: "tile" }],
    suggest: sugg,
  }),
  working: () => ({
    id: "r-7f3a", proto: 2, kind: "draw", state: "working", approved: "page", text: "pocket watch", style: "glossy", n: 4, from: "page", created: min(1), started: min(0.5),
    candidates: [{ n: 1, file: "drafts/r-7f3a/1.webp", clear: 0.62 }, { n: 2, file: "drafts/r-7f3a/2.webp", clear: 0.58 }, { n: 3, file: "drafts/r-7f3a/3.webp", clear: 0.61 }],
  }),
  kept: () => ({ id: "r-6e10", proto: 2, kind: "draw", state: "kept", text: "air fryer", style: "clay", n: 4, from: "session", created: min(120), kept: { ref: "clay/air-fryer", commit: "3f9a1c", file: "own/clay/laptop-graphite-blue/128.webp" } }),
  expired: () => ({ id: "r-5b22", proto: 2, kind: "pick", state: "expired", text: "settings icons", for: "settings icons", from: "docs-admin", created: min(8 * 1440) }),
  approval: () => ({ id: "r-90aa", proto: 2, kind: "draw", state: "awaiting-approval", approved: null, text: "wallet, dark", style: "glossy", n: 4, from: "nightly-e2e", for: "nightly end-to-end", created: min(60) }),
};
const put = (items, body, anchor) => { items["req-" + (anchor || body.id)] = { body, version: 1 }; };
export function scenario(name) {
  const items = { status: { body: status(), version: 1 } };
  const add = (...rs) => rs.forEach((r) => put(items, r));
  const o = { items, hash: "", width: 1440, tab: null, steps: [] };
  switch (name) {
    case "s1": break;
    case "s2": add(R.pick()); o.hash = "#r=r-81c0"; break;
    case "s3": add(R.pick(), R.approval()); o.hash = "#r=r-81c0"; o.width = 390; break;
    case "s5": add(R.ready()); o.hash = "#d=r-7f3a"; break;
    case "s5-working": add(R.working()); o.hash = "#d=r-7f3a"; break;
    case "s5-kept": add(R.kept()); o.hash = ""; break;
    case "s5-narrow": add(R.ready()); o.hash = "#d=r-7f3a"; o.width = 390; break;
    case "s5-fake": case "s5-fake-narrow": {
      // The fake backend: test drawings, no cost (no key on home, and none needed).
      items.status = { body: status({ key: false, draw: "fake" }), version: 1 };
      const r = R.ready();
      r.backend = "fake";
      r.candidates.forEach((c) => { c.fake = true; });
      add(r); o.hash = "#d=r-7f3a"; o.width = name === "s5-fake" ? 1440 : 390; break;
    }
    case "s7": add(R.pick(), R.ready(), R.kept(), R.expired(), R.approval()); o.hash = "#none"; break;
    case "s14": add(R.pick(), R.approval()); o.hash = "#none"; break;
    case "s16": add(R.pick(), R.approval()); break;
    case "s8": items.status = { body: status({ worker: false, key: false, today: 40, unpushed: { count: 1, hours: 26 }, dirty: true, dirty_lines: [" M catalog.json", "?? own/glossy/x/"] }), version: 1 }; add(R.approval(), R.approval().id && { ...R.approval(), id: "r-90ab", state: "queued" }); break;
    default: throw new Error("no scenario " + name);
  }
  return o;
}
