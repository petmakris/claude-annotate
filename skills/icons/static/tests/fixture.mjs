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

// ---- the budget (design 8 and 12): the decision block, the stats item and eleven scenarios -----------

const at = (ms) => new Date(Date.now() + ms).toISOString();
const ISO_TOMORROW = "2026-12-18T00:00:00+01:00";
const LIMIT = (key, label, unit, o) => ({ key, label, unit, ceiling: null, ...o });
/** The six limits of design 12's sample: Thursday 17 December, made-up numbers. */
export function limits(over = {}) {
  const L = [
    LIMIT("burst.images", "Burst", "images", { used: 2, cap: 16, after: 6, pct: 12, pct_after: 37, level: "ok", left: 14, rolling: "15 min", ceiling: 30, confirm_at: 11 }),
    LIMIT("day.images", "Day images", "images", { used: 14, cap: 40, after: 18, pct: 35, pct_after: 45, level: "ok", left: 26, resets: at(9.9 * 3600000), ceiling: 80, confirm_at: 28 }),
    LIMIT("day.usd", "Day dollars", "usd", { used: 0.97, cap: 3, after: 1.24, pct: 32, pct_after: 41, level: "ok", left: 2.03, resets: at(9.9 * 3600000), ceiling: 6, confirm_at: 2.1 }),
    LIMIT("month.images", "Month images", "images", { used: 208, cap: 400, after: 212, pct: 52, pct_after: 53, level: "warn", left: 192, resets: at(14 * 86400000), ceiling: 600, confirm_at: 280 }),
    LIMIT("month.usd", "Month dollars", "usd", { used: 14.64, cap: 25, after: 14.92, pct: 58, pct_after: 59, level: "warn", left: 10.36, resets: at(14 * 86400000), ceiling: 40, confirm_at: 17.5 }),
    LIMIT("source:session", "Source: session", "images", { used: 0, cap: 12, after: 4, pct: 0, pct_after: 33, level: "ok", left: 12, resets: at(9.9 * 3600000), ceiling: 80 }),
  ];
  return L.map((l) => ({ ...l, ...(over[l.key] || {}) }));
}
const REQ = { n: 4, model: "gemini-3.1-flash-image", size: "1K", est_usd: 0.276, worst_usd: 0.828 };
const SWITCH_ON = { on: true, reason: "", by: null, until: null, requested: false };
const GOOGLE_NONE = { isolated: false, quota_verified_at: null, last_trueup: null };
const GOOGLE_OWN = { isolated: true, project: "icons-gen", quota_verified_at: "2026-12-06", last_trueup: { month: "2026-11", drift_pct: 4 } };

/** A status budget block (design 8 and the page's `limits`); `over` replaces any key. */
export function budgetBlock(kind = "ok", over = {}) {
  const base = {
    state: "ok", code: null, text: "", reasons: [], request: REQ, left: { burst_images: 14, day_images: 26, day_usd: 2.03, month_images: 192, month_usd: 10.36 },
    fits: 4, needs: null, backend: "gemini", switch: SWITCH_ON, confirm_every_draw: false,
    resets: { day: ISO_TOMORROW, month: "2027-01-01T00:00:00+01:00" }, valid_until: at(3600000), updated_at: at(-60000), can_confirm: true,
    price: { image_usd: 0.069, measured_usd: 0.067, measured_over: 201, label: "list price" }, google: GOOGLE_NONE, problems: [], limits: limits(),
  };
  const kinds = {
    ok: { limits: limits({ "month.images": { level: "ok", pct: 30, pct_after: 31 }, "month.usd": { used: 9.1, after: 9.38, pct: 36, pct_after: 37, level: "ok", left: 15.9 }, "day.images": { used: 9, after: 13, pct: 22, pct_after: 32 } }) },
    warn: { state: "warn", text: "Month dollars at 59% after this draw ($14.92 of $25.00). Drawing goes on.", reasons: [{ limit: "month.usd", used: 14640000, cap: 25000000, after: 14916000, pct: 59, level: "warn", used_text: "$14.64", after_text: "$14.92" }] },
    confirm: {
      state: "confirm", code: "budget_confirm_required", text: "Month dollars would reach 70% ($17.62 of $25.00). Say yes to draw.",
      reasons: [{ limit: "month.usd", used: 17344000, cap: 25000000, after: 17620000, pct: 70, level: "confirm", used_text: "$17.34", after_text: "$17.62" }],
      limits: limits({ "day.images": { used: 22, after: 26, pct: 55, pct_after: 65, level: "warn" }, "month.usd": { used: 17.34, after: 17.62, pct: 69, pct_after: 70, level: "confirm", left: 7.66 } }),
    },
    blocked: {
      state: "blocked", code: "budget_blocked", fits: 2, text: "Not drawn. Month dollars: $24.50 of $25.00 used; this draw needs up to $0.83 with retries. Draw at most 2 instead, or raise the month cap on the page. Nothing was spent.",
      reasons: [{ limit: "month.usd", used: 24500000, cap: 25000000, after: 24776000, pct: 99, level: "blocked", used_text: "$24.50", after_text: "$24.78" }],
      limits: limits({ "month.usd": { used: 24.5, after: 24.78, pct: 98, pct_after: 99, level: "blocked", left: 0.5 }, "day.images": { used: 31, after: 35, pct: 77, pct_after: 87, level: "confirm" } }),
    },
    paused: { state: "off", code: "budget_off", text: "Not drawn. Drawing is paused: too many tests (until Fri 18 Dec 00:00). Resume on the page or at a terminal. Nothing was spent.", switch: { on: false, reason: "too many tests", by: "session", until: ISO_TOMORROW, requested: false }, valid_until: at(86400000) },
    "pause-requested": { switch: { on: true, reason: "", by: null, until: null, requested: true } },
    unreadable: { state: "unreadable", code: "budget_unreadable", text: "Not drawn. The budget file cannot be read (spend.jsonl line 41). Run icons budget repair at a terminal. Nothing was spent." },
    stale: { state: "blocked", code: "budget_blocked", text: "Not drawn. Day images: 40 of 40 used. Nothing fits until Fri 18 Dec 00:00 (Zurich). Nothing was spent.", valid_until: at(-5 * 60000), updated_at: "2026-12-17T23:50:00+01:00", limits: limits({ "day.images": { used: 40, after: 44, pct: 100, pct_after: 110, level: "blocked", left: 0 } }) },
    test: { backend: "fake", limits: limits({ "day.images": { used: 0, after: 0, pct: 0, pct_after: 0 }, "day.usd": { used: 0, after: 0, pct: 0, pct_after: 0 }, "month.usd": { used: 0, after: 0, pct: 0, pct_after: 0, level: "ok", left: 25 }, "month.images": { used: 0, after: 0, pct: 0, pct_after: 0, level: "ok", left: 400 } }) },
    "google-none": { google: GOOGLE_NONE },
    "google-isolated": { google: GOOGLE_OWN },
  };
  return { ...base, ...(kinds[kind] || {}), ...over };
}

const DAYS = [9, 12, 0, 18, 22, 6, 14, 11, 0, 13, 19, 10, 8, 15, 25, 12, 14];
const KEPT = [1, 2, 0, 3, 4, 0, 2, 1, 0, 2, 4, 1, 1, 3, 3, 2, 2];
const FAIL = [0, 1, 0, 0, 2, 0, 0, 0, 0, 1, 0, 1, 0, 0, 1, 1, 0];
const PRICE = 0.069;
/** The `stats` item the worker rewrites (design 15): numbers the Budget tab shows and never works out. */
export function statsBody(over = {}) {
  const history = DAYS.map((v, i) => ({ day: `2026-12-${String(i + 1).padStart(2, "0")}`, images: v, kept: KEPT[i], failed: FAIL[i], not_kept: v - KEPT[i] - FAIL[i],
    usd: +(v * PRICE).toFixed(2), usd_kept: +(KEPT[i] * PRICE).toFixed(2), usd_failed: +(FAIL[i] * PRICE).toFixed(2), usd_not_kept: +((v - KEPT[i] - FAIL[i]) * PRICE).toFixed(2) }));
  const last7 = (cap, f = (v) => v) => history.slice(-7).reverse().map((h) => ({ label: h.day.slice(8) + " Dec", used: f(h.images), cap }));
  return {
    month_name: "December", today_date: "2026-12-17", test_today: 0,
    today: { images: 14, usd: 0.97, yesterday_images: 12, yesterday_usd: 0.83 },
    month: { images: 208, usd: 14.64, pace_usd: 26.7, over_cap: true, kept: 31, kept_pct: 15, per_kept_usd: 0.47 },
    history,
    outcomes: { asked: 58, drawn: 201, kept: 31, not_kept: 170, not_kept_usd: 11.73, failed: 7, retries_usd: 0.29, test: 0 },
    sources: [
      { source: "page", app: "Picker", images: 96, usd: 6.62, kept: 18, per_kept_usd: 0.37, refused: 2, today: 8, cap: null },
      { source: "mealy-admin", app: "Mealy", images: 64, usd: 4.42, kept: 8, per_kept_usd: 0.55, refused: 3, today: 4, cap: null },
      { source: "billpod-admin", app: "Billpod", images: 40, usd: 2.76, kept: 5, per_kept_usd: 0.55, refused: 0, today: 2, cap: null },
      { source: "session", app: "Claude", images: 8, usd: 0.55, kept: 0, per_kept_usd: null, refused: 2, today: 0, cap: 12 },
    ],
    retries_usd: 0.29, totals: { images: 208, usd: 14.64, kept: 31, per_kept_usd: 0.47, refused: 7 },
    recent: [
      { id: "r-0417-f2", at: "2026-12-17T13:52:00+01:00", subject: "red apple", source: "page", n: 4, usd: 0.28, outcome: "kept", kept_n: 2, thumb: "own/shared-glossy/camera/128.webp", style: "clay", level: "ok", month_pct: 52, usd_draw: 0.28, usd_retries: 0, usd_naming: 0 },
      { id: "r-0417-e9", at: "2026-12-17T13:31:00+01:00", subject: "avocado", source: "mealy-admin", n: 4, usd: 0.28, outcome: "not-kept", thumb: "own/shared-glossy/watch/128.webp", style: "clay", level: "ok", month_pct: 51, usd_draw: 0.28, usd_retries: 0, usd_naming: 0 },
      { id: "r-0417-d4", at: "2026-12-17T12:48:00+01:00", subject: "ripe red tomato", source: "page", n: 2, usd: 0.14, outcome: "kept", kept_n: 1, thumb: "own/shared-glossy/scale/128.webp", style: "clay", level: "ok", month_pct: 50, usd_draw: 0.14, usd_retries: 0, usd_naming: 0 },
      { id: "r-0416-z3", at: "2026-12-16T22:40:00+01:00", subject: "hot pan cheese", source: "page", n: 2, usd: 0, outcome: "failed", thumb: null, style: "clay", level: "ok", month_pct: 47, usd_draw: 0, usd_retries: 0, usd_naming: 0 },
    ],
    log: [
      { at: "2026-12-17T13:41:00+01:00", kind: "cross", tone: "warn", text: "Month dollars crossed 50% (warn). Push sent.", by: "worker" },
      { at: "2026-12-17T13:40:00+01:00", kind: "change", tone: "", text: "Day images 30 to 40.", by: "page" },
      { at: "2026-12-15T09:12:00+01:00", kind: "other", tone: "", text: "Ask every time turned off.", by: "tty" },
      { at: "2026-12-14T17:10:00+01:00", kind: "pause", tone: "bad", text: "Paused: too many tests. Resumed 17:10 by tty.", by: "session" },
      { at: "2026-12-12T11:00:00+01:00", kind: "refuse", tone: "bad", text: "Refused: session at 12 of 12 images today.", by: "session" },
    ],
    last_draw: { at: "2026-12-17T13:52:00+01:00", by: "page" },
    last_month: { name: "Nov", usd: 13.9 },
    limit_history: {
      "burst.images": { title: "Peak in 15 min", rows: [9, 4, 12, 6, 8, 16, 5].map((v, i) => ({ label: `${17 - i} Dec`, used: v, cap: 16 })) },
      "day.images": { title: "Last 7 days", rows: last7(40) },
      "day.usd": { title: "Last 7 days", rows: last7(3, (v) => +(v * PRICE).toFixed(2)) },
      "month.images": { title: "Months", rows: [{ label: "Dec so far", used: 208, cap: 400 }, { label: "Nov", used: 201, cap: 400 }] },
      "month.usd": { title: "Months", rows: [{ label: "Dec so far", used: 14.64, cap: 25 }, { label: "Nov", used: 13.9, cap: 25 }] },
      "source:session": { title: "Last 7 days", rows: [0, 2, 0, 6, 0, 12, 0].map((v, i) => ({ label: `${17 - i} Dec`, used: v, cap: 12 })) },
    },
    rules: {
      warn_pct: 50, confirm_pct: 70, per_request: 4, notify: true, measured_note: "Measured $0.067 over 201 images, within 15% of the set price.",
      prices: [{ model: "gemini-3.1-flash-image", size: "1K", usd: 0.069, measured: 0.067 }, { model: "gemini-3.1-flash-lite-image", size: "1K", usd: 0.036, measured: null }, { model: "gemini-3-pro-image", size: "1K", usd: 0.136, measured: null }],
    },
    ...over,
  };
}

export const BUDGET_SCENARIOS = ["budget-ok", "budget-warn", "budget-confirm", "budget-blocked", "budget-paused", "budget-pause-requested", "budget-unreadable", "budget-stale", "budget-test", "budget-google-none", "budget-google-isolated"];
export const budgetRequests = {
  approval: () => ({ ...R.approval(), id: "r-91bb", needs: "approval", from: "session", budget: budgetBlock("confirm") }),
  parked: () => ({ ...R.approval(), id: "r-92cc", needs: "confirm", from: "mealy-admin", text: "avocado", budget: budgetBlock("confirm") }),
  billed: () => ({ id: "r-93dd", proto: 2, kind: "draw", state: "failed", text: "lemon", style: "clay", n: 2, from: "page", created: min(30), error: "worker restarted during a paid draw; billed, press Redo", code: "recover_billed" }),
};

const put = (items, body, anchor) => { items["req-" + (anchor || body.id)] = { body, version: 1 }; };
function setBudget(items, kind) {
  const b = budgetBlock(kind);
  items.status = { body: status({ budget: b, key: kind === "test" ? false : true, draw: kind === "test" ? "fake" : undefined, today: 8, cap: undefined }), version: 1 };
  items.stats = { body: statsBody(kind === "test" ? { test_today: 20, month: { images: 0, usd: 0, pace_usd: 0, over_cap: false, kept: 0, kept_pct: 0, per_kept_usd: null }, today: { images: 0, usd: 0, yesterday_images: 0, yesterday_usd: 0 } } : {}), version: 1 };
}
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
    case "budget-req-approval": setBudget(items, "confirm"); add(budgetRequests.approval()); o.hash = "#none"; break;
    case "budget-req-parked": setBudget(items, "confirm"); add(budgetRequests.parked()); o.hash = "#none"; break;
    case "budget-req-billed": setBudget(items, "ok"); add(budgetRequests.billed()); o.hash = "#none"; break;
    default:
      if (name.startsWith("budget-")) {
        const kind = name.slice(7);
        const narrow = kind.endsWith("-narrow");
        setBudget(items, narrow ? kind.slice(0, -7) : kind);
        o.hash = "#b"; o.width = narrow ? 390 : 1440;
        break;
      }
      throw new Error("no scenario " + name);
  }
  return o;
}
