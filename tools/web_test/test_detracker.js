// Disenchant Tracker page (web/app.js route "detracker"): KPIs with realised (actual) and projected (estimate)
// kept apart, the 30/60/90 table, filters (server-side character / cost basis, client-side search), the
// trust badge on the materials, CSV export, and the empty state. Run by core/tests/test_dashboard_detracker_js.py.
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const flush = (c, ms = 30) => c.flush(ms);

const SUM = (o = {}) => ({ count: 3, cost: 4700, cost_known: 2, cost_estimated: 1, cost_unknown: 1, item_unknown: 1, no_mats: 0,
  realised: 3800, projected: 9550, value: 13350, cost_sold: 280, realised_profit: 3520, realised_roi: 12.5714,
  projected_profit: 8650, projected_roi: 1.8404, unpriced: 0, mats: {}, ...o });
const DATA = (o = {}) => ({
  days: 60, market: "forever.us.pvp.horde", summary: SUM(), characters: ["Me", "Alt"], filters: { character: null, basis: null },
  windows: { 30: SUM({ count: 1 }), 60: SUM(), 90: SUM() },
  items: [
    { item_key: "9001", item_id: 9001, name: "Copper Sword", count: 2, cost: 400, cost_known: 2, cost_estimated: 0, bases: ["craft"],
      mats: [{ item_id: 10940, name: "Strange Dust", qty: 5 }], realised: 3800, projected: 2850, realised_profit: 3520,
      realised_roi: 12.57, projected_profit: 6250, projected_roi: 15.6 },
    { item_key: null, item_id: null, name: null, count: 1, cost: 0, cost_known: 0, cost_estimated: 0, bases: ["unknown"],
      mats: [{ item_id: 10978, name: "Small Glimmering Shard", qty: 1 }], realised: 0, projected: 4750, realised_profit: null,
      realised_roi: null, projected_profit: null, projected_roi: null }],
  materials: [{ item_id: 10940, name: "Strange Dust", kind: "dust", qty: 5, sold: 4, realised: 3800, unsold: 1, unit: 1000,
    net_unit: 950, projected: 950, conf: 0.9, age: 3600, basis: "live", flags: [] }],
  bands: [{ band: "classic-2-2-16", label: "Classic table, uncommon weapon 16-20", n: 2, enough: false, value_per: 3325,
    expected_per: 2850, luck: 1.167, kinds: {}, mats: [{ item_id: 10940, name: "Strange Dust", kind: "dust", yours: 2.5, typical: 0.5, rate: 1, ratio: 5 }] }],
  events: [{ de_id: 1, at: 1795000000000, character: "Me", item_id: 9001, item_key: "9001", name: "Copper Sword", item_level: 20,
    mats: [{ item_id: 10940, name: "Strange Dust", qty: 2 }], cost: 200, basis: "craft", estimated_cost: false, realised: 1900,
    projected: 0, mats_source: "loot", complete: true },
  { de_id: 2, at: 1795000100000, character: "Me", item_id: null, item_key: null, name: null, item_level: null,
    mats: [{ item_id: 10978, name: "Small Glimmering Shard", qty: 1 }], cost: null, basis: "unknown", estimated_cost: false,
    realised: 0, projected: 4750, mats_source: "chat", complete: false }],
  events_total: 2, min_band_n: 20, table: "Classic disenchant table (built in; Forever may differ)",
  notes: ["projected: an estimate, not a guarantee"], ...o });

test("Disenchant Tracker: KPIs keep realised (actual) and projected (estimate) apart; tables, trust, CSV", async () => {
  const c = loadApp();
  c.on("GET", "/api/disenchant-tracker", () => ({ json: DATA() }));
  const page = await c.run("routes").detracker.fn();
  c.document.body.append(page);
  await flush(c);
  const txt = c.text(page);
  assert.match(txt, /Disenchanted/);
  assert.match(txt, /Realisedactual/, "realised is labelled actual");
  assert.match(txt, /Projectedestimate/, "projected is labelled an estimate");
  assert.match(txt, /1\.17×/, "luck vs typical from the bands");
  assert.match(txt, /30 \/ 60 \/ 90 days/);
  assert.match(txt, /item not known/, "the unknown-item row says so");
  assert.match(txt, /typical until 20/, "below the threshold: typical rates");
  assert.match(txt, /loot messages \(incomplete\)/, "where the materials came from, and an incomplete record");
  assert.ok(page.querySelector(".trust"), "the materials carry the quote's trust badge");
  assert.ok(page.querySelectorAll(".csv-btn").length >= 4, "CSV export on the tables");
  const req = c.requests.find((r) => r.url.startsWith("/api/disenchant-tracker"));
  assert.match(req.url, /days=60/);
});

test("Disenchant Tracker: character and cost-basis filters ask the server; search filters on the page", async () => {
  const c = loadApp();
  c.on("GET", "/api/disenchant-tracker", () => ({ json: DATA() }));
  const page = await c.run("routes").detracker.fn();
  c.document.body.append(page);
  await flush(c);
  const [days, who, basis] = page.querySelectorAll(".filter-bar select");
  assert.deepStrictEqual(who.querySelectorAll("option").map((o) => o.value), ["", "Me", "Alt"]);
  who.value = "Alt"; who.dispatchEvent(new c.Event("change"));
  await flush(c);
  basis.value = "market"; basis.dispatchEvent(new c.Event("change"));
  await flush(c);
  const urls = c.requests.filter((r) => r.url.startsWith("/api/disenchant-tracker")).map((r) => r.url);
  assert.match(urls[urls.length - 1], /character=Alt/);
  assert.match(urls[urls.length - 1], /basis=market/);
  assert.ok(days);
  const n = urls.length;
  const search = page.querySelector(".filter-bar input");
  search.value = "sword"; search.dispatchEvent(new c.Event("input"));
  await flush(c);
  assert.strictEqual(c.requests.filter((r) => r.url.startsWith("/api/disenchant-tracker")).length, n, "no new request");
  const t = c.text(page);
  assert.match(t, /Copper Sword/);
  assert.ok(!/item not known/.test(c.text(page.querySelectorAll(".card")[5])), "the unknown item is filtered out of By item");
});

test("Disenchant Tracker: empty state explains how it fills", async () => {
  const c = loadApp();
  c.on("GET", "/api/disenchant-tracker", () => ({ json: DATA({ summary: SUM({ count: 0 }), items: [], events: [], materials: [], bands: [] }) }));
  const page = await c.run("routes").detracker.fn();
  c.document.body.append(page);
  await flush(c);
  const t = c.text(page);
  assert.match(t, /How the Disenchant Tracker fills/);
  assert.match(t, /Disenchant in game/);
  assert.match(t, /\/reload/);
});

test("Disenchant Tracker: a server error shows the error box", async () => {
  const c = loadApp();
  c.on("GET", "/api/disenchant-tracker", () => ({ status: 500, json: { error: "boom" } }));
  const page = await c.run("routes").detracker.fn();
  c.document.body.append(page);
  await flush(c);
  assert.match(c.text(page), /boom/);
});

// ── "Disenchants into" and "My disenchant rates" (disenchanting/outcome.py, rates.py) ──────────────
const MY_RATES = { use_mine: true, min_n: 20, k: 20, lookback_days: 365, typical: "Classic disenchant table (built in; Forever may differ)",
  note: "From 20 disenchants in a band your rates are used alone.",
  bands: [{ band: "classic-4-2-16", label: "Classic table, uncommon armour 16-20", n: 34, min_n: 20, used: "yours", used_label: "your rates (34)",
    weight: 1, confidence: "fair: 34 disenchants; chances can still be off by ~9 points",
    mats: [{ item_id: 10940, name: "Strange Dust", yours_per: 2.5, yours_chance: 0.85, yours_lo: 2, yours_hi: 3, hits: 29,
      typical_per: 1.875, typical_chance: 0.75, typical_lo: 2, typical_hi: 3 },
    { item_id: 10978, name: "Small Glimmering Shard", yours_per: 0, yours_chance: 0, yours_lo: null, yours_hi: null, hits: 0,
      typical_per: 0.05, typical_chance: 0.05, typical_lo: 1, typical_hi: 1 }] },
  { band: "classic-2-2-16", label: "Classic table, uncommon weapon 16-20", n: 7, min_n: 20, used: "blended", used_label: "blended",
    weight: 0.2593, confidence: "low: 7 disenchants; blended with typical until 20", mats: [] }] };

test("Disenchant Tracker: My disenchant rates shows yours vs typical per band, counts, confidence and what is used", async () => {
  const c = loadApp();
  c.on("GET", "/api/disenchant-tracker", () => ({ json: DATA({ my_rates: MY_RATES }) }));
  const page = await c.run("routes").detracker.fn();
  c.document.body.append(page);
  await flush(c);
  const card = page.querySelectorAll(".card").find((x) => /My disenchant rates/.test(c.text(x)));
  assert.ok(card, "the panel is on the page");
  const t = c.text(card);
  assert.match(t, /Use my disenchant rates: on/);
  assert.match(t, /your rates \(34\)/, "which rates are used");
  assert.match(t, /85% · 2-3/, "your chance and range");
  assert.match(t, /75% · 2-3/, "typical next to it");
  assert.match(t, /never came/, "a typical material you never got");
  assert.match(t, /fair: 34 disenchants/, "a confidence note");
  assert.ok(card.querySelector("a[href='#/settings']"), "points to the toggle in Settings");
});

test("Disenchant Tracker: the panel shows with no disenchants in the window, and says when it is off", async () => {
  const c = loadApp();
  c.on("GET", "/api/disenchant-tracker", () => ({ json: DATA({ summary: SUM({ count: 0 }), items: [], events: [], materials: [], bands: [],
    my_rates: { ...MY_RATES, use_mine: false } }) }));
  const page = await c.run("routes").detracker.fn();
  c.document.body.append(page);
  await flush(c);
  const t = c.text(page);
  assert.match(t, /How the Disenchant Tracker fills/);
  assert.match(t, /Use my disenchant rates: off/);
  assert.match(t, /typical rates/);
});

test("Item tooltip card: a Disenchants into block with chance, quantity, value and the rates", async () => {
  const c = loadApp();
  const el = c.run("ItemTip").render({ key: "9001", item_id: 9001, name: "Cloth Cloak", quality: 2, resale: 1000,
    resale_quote: { conf: 0.8, age: 60, basis: "live", flags: [] },
    disenchant: { can: true, value: 3000, net: 2850, rates: { source: "yours", label: "your rates (20)", n: 20, weight: 1 },
      materials: [{ item_id: 10940, name: "Strange Dust", chance: 1, lo: 3, hi: 3, per: 3, unit: 1000, net_value: 2850 },
        { item_id: 20725, name: "Nexus Crystal", chance: 0.005, lo: 1, hi: 1, per: 0.005, unit: null, net_value: null }] } });
  c.document.body.append(el);
  const t = c.text(el);
  assert.match(t, /Disenchants into/);
  assert.match(t, /3 Strange Dust100%/);
  assert.match(t, /28s 50c/, "each material's value after the cut");
  assert.match(t, /1 Nexus Crystal<1%/, "a rare material: under 1%");
  assert.match(t, /Expected, after the cut/);
  assert.match(t, /your rates \(20\)/);
  // an older answer (no materials): the one-line average
  const old = c.run("ItemTip").render({ key: "9", item_id: 9, name: "X", disenchant: { can: true, value: 1200 } });
  assert.match(c.text(old), /Disenchant \(avg\)/);
  const wand = c.run("ItemTip").render({ key: "9", item_id: 9, name: "Wand", disenchant: { can: false, why: "wands can't be disenchanted" } });
  assert.match(c.text(wand), /can't be disenchanted/);
});

test("Settings: Use my disenchant rates saves the toggle and the minimum", async () => {
  const c = loadApp();
  c.on("POST", "/api/settings", (r) => ({ json: { "de.my_rates": r.body["de.my_rates"] ?? null, "de.min_n": r.body["de.min_n"] ?? null } }));
  const el = c.run("deRatesCard")({ "de.my_rates": null, "de.min_n": null });
  c.document.body.append(el);
  const [box, n] = el.querySelectorAll("input");
  assert.strictEqual(box.checked, true, "on by default");
  assert.strictEqual(String(n.value), "20");
  box.checked = false; box.dispatchEvent(new c.Event("change"));
  await flush(c);
  n.value = "30"; n.dispatchEvent(new c.Event("change"));
  await flush(c);
  const posts = c.requests.filter((r) => r.method === "POST" && r.url === "/api/settings").map((r) => r.body);
  assert.deepStrictEqual(posts, [{ "de.my_rates": false }, { "de.min_n": 30 }]);
  assert.match(c.text(el), /Use my disenchant rates/);
});

let unhandled = [];
process.on("unhandledRejection", (e) => unhandled.push(e));
(async () => {
  let failed = 0;
  for (const [name, fn] of tests) {
    unhandled = [];
    try { await fn(); await new Promise((r) => setTimeout(r, 5)); if (unhandled.length) throw new Error("unhandled rejection: " + unhandled[0]); console.log("PASS " + name); } catch (e) { failed++; console.log("FAIL " + name + "\n  " + (e && e.stack || e)); }
  }
  console.log(`${tests.length - failed}/${tests.length} passed`);
  process.exit(failed ? 1 : 0);
})();
