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
  const [days, who, basis] = page.querySelectorAll(".toolbar select");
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
  const search = page.querySelector(".toolbar input");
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
