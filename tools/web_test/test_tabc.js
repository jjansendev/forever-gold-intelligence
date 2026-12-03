// Tab audit batch C, the dashboard side (stale data shown as current, cached answers, status lines):
//   TAB-APPA-001 header "Latest scan" is the selected market's, repainted on a market change
//   TAB-APPA-004 listings from a scan older than the freshness window are marked stale
//   TAB-APPA-009 the item tooltip asks again after new prices or a saved setting
//   TAB-APPA-019 a sentinel time (1) reads "unknown", not "20790 d ago"
//   TAB-APPB-010 My Auctions: an "Ended" filter; an ended row shows no estimated pay
//   TAB-APPB-017 Vendor Flips: a stale full scan says so instead of "Nothing listed below vendor price"
//   TAB-APPC-005 Craft Tracker: crafts before the look-back aren't "No crafts recorded yet"
// Run by core/tests/test_dashboard_tabc_js.py.
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const MIN = 60000, DAY = 86400000;
const HO = "forever.us.pvp.horde", NE = "forever.us.pvp.neutral";

function chrome(c, sources) {
  for (const id of ["sample-banner", "market-select", "freshness", "nav-foot"]) c.document.body.append(c.h(id === "market-select" ? "select" : "div", { id }));
  c.run("render = async () => {}");
  c.run(`state.status = ${JSON.stringify({ markets: [{ market_id: HO }, { market_id: NE }], default_market: HO,
    counts: { observations: 1, recipes: 0, characters: 0 }, sources })}`);
}

test("APPA-001 header shows the selected market's latest full scan and repaints on a market change", async () => {
  const c = loadApp();
  const now = Date.now();
  chrome(c, [{ market_id: HO, source: "addon", at: now - 12 * MIN, full_at: now - 12 * MIN },
    { market_id: NE, source: "addon", at: now - 3 * DAY, full_at: now - 3 * DAY },
    { market_id: NE, source: "csv", at: now - MIN, full_at: null }]);
  c.run(`state.market = "${HO}"`);
  c.paintChrome();
  const fresh = () => c.text(c.document.querySelector("#freshness"));
  assert.match(fresh(), /Latest scan: 12 min ago/);
  const sel = c.document.querySelector("#market-select");
  sel.value = NE;
  sel.onchange();
  assert.match(fresh(), /Latest scan: 3 d ago/, "Neutral's own scan, not Horde's nor the 1-min partial import: " + fresh());
  assert.ok(c.document.querySelector("#freshness .pill.bad"), "a days-old house is red");
});

test("APPA-019 a sentinel time is unknown, not 20790 d ago", () => {
  const c = loadApp();
  assert.strictEqual(c.age(1), "unknown");
  assert.strictEqual(c.age(0), "never");
  assert.match(c.age(Date.now() - 5 * MIN), /5 min ago/);
});

test("APPA-004 stale listings are marked with their age", () => {
  const c = loadApp();
  const old = Date.now() - 6 * DAY;
  assert.match(c.text(c.staleNote({ live: false, observed_at: old })), /stale: from a scan 6 d ago/);
  assert.strictEqual(c.staleNote({ live: true, observed_at: Date.now() }), null);
  const cell = c.staleNum(42425, { live: false, observed_at: old });
  assert.match(c.text(cell), /42425\*/);
  assert.strictEqual(c.staleNum(5, { live: true, observed_at: Date.now() }), 5);
});

test("APPA-009 new prices or a saved setting clear the item tooltip's answers", async () => {
  const c = loadApp();
  let n = 0;
  c.on("GET", /^\/api\/item-tip\//, () => { n++; return { json: { name: "Linen", resale: n } }; });
  c.run(`state.market = "${HO}"`);
  const load = (k) => c.run("ItemTip").load(k);
  await load("2589"); await load("2589");
  assert.strictEqual(n, 1, "kept for its TTL");
  c.clientCacheClear();                       // New prices — refresh (refreshAll) and every saved setting
  const d = await load("2589");
  assert.strictEqual(n, 2, "asked again");
  assert.strictEqual(d.resale, 2);
});

test("APPB-017 a stale scan says it wasn't checked, not 'nothing listed'", async () => {
  const c = loadApp();
  c.run(`state.market = "${HO}"`);
  c.on("GET", "/api/vendor-flips", () => ({ json: { vendor_to_ah: [], vendor_to_ah_skipped: [], ah_to_vendor: [], scan_at: Date.now() - 20 * 3600000,
    scan_age_h: 20, scan_stale: true, ah_to_vendor_note: "your latest full scan is 20 h old (over 12 h): scan again to see listings below vendor price",
    cut_rate: 0.05, notes: [], ah_to_vendor_min: { copper: 50, roi: 0.05 } } }));
  const p = await c.run("routes").vendorflips.fn();
  const t = c.text(p);
  assert.doesNotMatch(t, /Nothing listed below vendor price/);
  assert.match(t, /20 h old \(over 12 h\): scan again/);
});

test("APPB-010 My Auctions has an Ended filter and an ended row shows no estimate", async () => {
  const c = loadApp();
  c.on("GET", "/api/my-auctions", () => ({ json: { auctions: [{ character: "Me", item_id: 1, name: "Test Bar", house: "faction", market_id: HO,
    quantity: 1, unit: 100, status: "ended", net: null, cheapest: null, units_ahead: null, days_to_sell: null, seen_at: Date.now() - DAY }],
  active: 0, ended: 1, undercut: 0, listed_value: 0, sold_waiting: 0, expected_profit: 0, note: "" } }));
  const p = await c.run("routes").myauctions.fn();
  c.document.body.append(p);
  const opts = p.querySelectorAll("option").map((o) => o.value);
  assert.ok(opts.includes("ended"), opts.join());
  assert.doesNotMatch(c.text(p), /EST|est$/);
});

test("APPC-005 Craft Tracker: crafts before the look-back aren't 'No crafts recorded yet'", async () => {
  const c = loadApp();
  c.on("GET", "/api/craft-tracker", () => ({ json: { days: 14, crafts_ever: 3, summary: { crafts: 0, batches: 0, sales: 0, sold_units: 0, profit: 0 },
    open: [], recipes: [], batches: [], sales: [], removed: [], de_removed: [], notes: [], reasons: {} } }));
  const p = await c.run("routes").crafttracker.fn();
  c.document.body.append(p);
  await c.flush(30);
  const t = c.text(p);
  assert.doesNotMatch(t, /No crafts recorded yet/);
  assert.match(t, /Pick a longer look-back/);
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
