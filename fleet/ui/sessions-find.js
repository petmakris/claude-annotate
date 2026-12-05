// The Sessions tab's day list and search, as pure functions with no DOM: the page loads this file as a classic
// script (the global SF) before app.js, and fleet/tests/test_fleet_ui_find.py runs it under node.
// A row's `day` ("2026-12-04") and `time` ("22:19") come from the hub (fleet/docs/session-index.md), so the page
// never works out a date of its own from a timestamp; it only names the day relative to today.
(function (root) {
  "use strict";
  const WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const DAY_MS = 86400000;

  // "2026-12-04" as a date at noon UTC, so a daylight saving change never moves it to another day.
  function parseDay(s) {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s || "");
    return m ? new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], 12)) : null;
  }
  const isoDay = (d) => d.toISOString().slice(0, 10);
  // Today as the hub writes a day, from a local Date.
  const todayOf = (now) => [now.getFullYear(), String(now.getMonth() + 1).padStart(2, "0"), String(now.getDate()).padStart(2, "0")].join("-");
  const daysBetween = (a, b) => Math.round((parseDay(b) - parseDay(a)) / DAY_MS);
  const dateWords = (d, today) => d.getUTCDate() + " " + MONTHS[d.getUTCMonth()] + (d.getUTCFullYear() !== parseDay(today).getUTCFullYear() ? " " + d.getUTCFullYear() : "");
  // The Monday of a day's week, as a day.
  function weekOf(day) {
    const d = parseDay(day);
    return isoDay(new Date(d.getTime() - ((d.getUTCDay() + 6) % 7) * DAY_MS));
  }

  // Which heading a day goes under: the day itself for the last seven days, else the week it falls in.
  function groupKey(day, today) {
    if (!parseDay(day)) return "none";
    const back = daysBetween(day, today);
    return back < 7 ? day : "week:" + weekOf(day);
  }

  // The words of a heading: Today, Yesterday · Thu 4 Dec, Wednesday 3 Dec, then Week of 24 Nov.
  function heading(key, today) {
    if (key === "none") return "No date";
    if (key.startsWith("week:")) return "Week of " + dateWords(parseDay(key.slice(5)), today);
    const d = parseDay(key), back = daysBetween(key, today);
    if (back <= 0) return "Today";
    if (back === 1) return "Yesterday · " + WEEKDAYS[d.getUTCDay()].slice(0, 3) + " " + dateWords(d, today);
    return WEEKDAYS[d.getUTCDay()] + " " + dateWords(d, today);
  }

  // Newest first by the hub's day and time; a row without them goes last, by its last change.
  function byWhen(a, b) {
    const ka = (a.day || "") + " " + (a.time || ""), kb = (b.day || "") + " " + (b.time || "");
    return ka < kb ? 1 : ka > kb ? -1 : (b.updated || 0) - (a.updated || 0);
  }

  // Rows that share a fold value ("<day>|<title>") become one item with all of them, newest first. A row with no
  // title never folds: its fold value ends in "|" and says nothing about what was said.
  function fold(rows) {
    const out = [], at = new Map();
    for (const r of rows) {
      const k = r.fold && r.title ? r.fold : null;
      if (k && at.has(k)) { at.get(k).rows.push(r); continue; }
      const item = { key: k || "row:" + r.key, row: r, rows: [r] };
      if (k) at.set(k, item);
      out.push(item);
    }
    return out;
  }

  // The day list: [{key, heading, count, items}] in order, each group's rows folded. `rows` arrive in any order.
  function dayGroups(rows, today) {
    const groups = [], at = new Map();
    for (const r of rows.slice().sort(byWhen)) {
      const k = groupKey(r.day, today);
      if (!at.has(k)) { const g = { key: k, heading: heading(k, today), count: 0, rows: [] }; at.set(k, g); groups.push(g); }
      at.get(k).rows.push(r);
    }
    return groups.map((g) => ({ key: g.key, heading: g.heading, count: g.rows.length, items: fold(g.rows) }));
  }

  // The time column: the time for today, else the weekday and date ("Thu 4") within a week, else the date.
  function when(r, today) {
    if (!parseDay(r.day)) return "";
    const back = daysBetween(r.day, today), d = parseDay(r.day);
    if (back <= 0) return r.time || "";
    if (back < 7) return WEEKDAYS[d.getUTCDay()].slice(0, 3) + " " + d.getUTCDate();
    return dateWords(d, today);
  }

  // How the hub compares words: lower case, accents off (Greek too).
  const foldWord = (s) => s.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

  // A hit line cut into pieces, each {text, hit}: a word is lit when it starts with one of the searched words, as the
  // hub matched it. Only whole words are lit, so "garmin" lights "Garmin's" and "garmins" but not "agarmin".
  function hitParts(line, words) {
    const want = (words || []).map(foldWord).filter(Boolean), out = [];
    if (!line) return out;
    let last = 0;
    const push = (text, hit) => { if (!text) return; const p = out[out.length - 1]; if (p && p.hit === hit) p.text += text; else out.push({ text, hit }); };
    for (const m of line.matchAll(/[\p{L}\p{N}]+/gu)) {
      if (!want.some((w) => foldWord(m[0]).startsWith(w))) continue;
      push(line.slice(last, m.index), false);
      push(m[0], true);
      last = m.index + m[0].length;
    }
    push(line.slice(last), false);
    return out;
  }

  const SF = { parseDay, todayOf, groupKey, heading, byWhen, fold, dayGroups, when, hitParts, foldWord };
  if (typeof module !== "undefined" && module.exports) module.exports = SF;
  else root.SF = SF;
})(typeof window !== "undefined" ? window : this);
