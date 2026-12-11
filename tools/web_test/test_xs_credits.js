// The external-demand marker and the provider credit on every list that shows a demand rate (0.26.x).
// A list row whose sold-per-day is TSM's figure ("house"), blended with it ("prior") or flagged against TSM's region
// figure ("flag") carries `demand_external` (market/demand.external_keys); the payload carries `credits` once at its
// top level. Each surface must show a visible "ext" mark (meaning in the tooltip and the accessible name) on such a
// rate, and the credits once as visible links; with no external row, no credit. Payloads are SYNTHETIC, in the
// shapes of the routes' answers. web/app.js runs in node on the tiny DOM (dom.js).
// Usage: node tools/web_test/test_xs_credits.js
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const app = () => { const c = loadApp(); c.run("state.market = 'forever.us.pvp.horde'"); return c; };
const mount = (c, el) => { c.document.body.append(el); return el; };
const box = (c, kids) => mount(c, c.h("div", {}, ...[].concat(kids)));
const NOW = Date.now();
const UMB = { text: "Data by Umbral Market", url: "https://umbralmarket.com/forever" };
const TSM = { text: "Pricing data from TradeSkillMaster", url: "https://tradeskillmaster.com" };
const CREDITS = [UMB, TSM];
const trust = { conf: 0.6, age: 1800, basis: "live", flags: ["estimate"] };
const EXT = { demand_method: "external_house", demand_external: "house" };

function assertCredits(el, which, where) {
  const blocks = el.querySelectorAll("[data-credits]");
  assert.strictEqual(blocks.length, 1, `${where}: the credits once (${blocks.length})`);
  for (const c of which) {
    const a = blocks[0].querySelectorAll("a").find((x) => x.getAttribute("href") === c.url);
    assert.ok(a, `${where}: no visible link to ${c.url}`);
    assert.strictEqual(a.textContent, c.text);
    assert.strictEqual(a.getAttribute("target"), "_blank");
  }
}
const noCredits = (el, where) => assert.strictEqual(el.querySelectorAll("[data-credits]").length, 0, `${where}: no credits without an external row`);
// the "ext" mark of a kind: visible text, the meaning in the tooltip and in the accessible name
function assertMark(el, kind, where, n = 1) {
  const marks = el.querySelectorAll(`[data-xs-mark=${kind}]`);
  assert.strictEqual(marks.length, n, `${where}: ${n} ${kind} mark(s), got ${marks.length}`);
  for (const m of marks) {
    assert.strictEqual(m.textContent, "ext", `${where}: the mark reads ext`);
    assert.ok((m.getAttribute("title") || "").length > 20, `${where}: meaning in the tooltip`);
    assert.ok(/^ext: /.test(m.getAttribute("aria-label") || "") && m.getAttribute("role") === "img", `${where}: accessible name`);
  }
}
const noMarks = (el, where) => assert.strictEqual(el.querySelectorAll("[data-xs-mark]").length, 0, `${where}: no mark`);

// ── the helpers ──
test("rateCell / xsMark: each kind's meaning; an own rate gets no mark; unknown stays n/a, never 0", () => {
  const c = app();
  for (const [k, re] of [["house", /used because your own estimate was missing, no sale was seen, or its range was too wide/], ["prior", /blended into Gold Intel's own estimate/],
    ["flag_house", /recorded sales at this house \(via Umbral Market\) are 5× or more away from its range\. No number was changed/], ["flag", /5× or more away from TradeSkillMaster's region/]]) {
    const el = mount(c, c.rateCell(12.34, { demand_external: k }, "Estimate."));
    assertMark(el, k, k);
    assert.ok(re.test(el.querySelector(".xs-mark").getAttribute("title")) && re.test(el.querySelector(".xs-mark").getAttribute("aria-label")), k);
    assert.ok(/^12\.3/.test(c.text(el)));
  }
  noMarks(mount(c, c.rateCell(4, { demand_external: null })), "own");
  noMarks(mount(c, c.rateCell(4, {})), "own, keys absent");
  assert.strictEqual(c.text(mount(c, c.rateCell(null, { demand_external: "house" }))), "n/a");
  assert.strictEqual(c.xsMark("nonsense"), null);
});

// ── lists ──
const cdRow = (over) => ({ recipe_id: 1, name: "Sample Transmute", profession: "Alchemy", cooldown_h: 20, crafts_per_24h: 1.2,
  output: { item_id: 9000006, name: "Sample Potion", quantity: 1, unit_value: 1400 }, reagents: [], material_cost: 500, net_revenue: 1330, profit: 830, roi: 1.6,
  profit_per_24h: 996, sold_per_day: 6, sold_lo80: 3, sold_hi80: 12, demand_trust: "poor", known: true, known_by: ["Alt"], needs_recipe: false, learn: null,
  complete: true, missing: [], caveats: [], assumptions: [], data_as_of: NOW - 600000, estimate: true, ...trust, ...over });
test("Cooldown crafts: the external rate is marked, the payload's credits once; none without an external row", () => {
  const c = app();
  const el = box(c, c.cooldownCraftsView({ rows: [cdRow(EXT), cdRow({ recipe_id: 2, name: "Own" })], counts: {}, notes: [], basis: "b", credits: CREDITS }));
  assertMark(el, "house", "cooldowns");
  assertCredits(el, CREDITS, "cooldowns");
  const own = box(c, c.cooldownCraftsView({ rows: [cdRow()], counts: {}, notes: [], basis: "b" }));
  noMarks(own, "cooldowns own"); noCredits(own, "cooldowns own");
});

const catRow = (over) => ({ recipe_id: 10, name: "Sample Potion", profession: "Alchemy", material_cost: 900, net_revenue: 1300, profit: 350, margin: 0.2, roi: 0.39,
  est_days_to_sell: 0.7, data_as_of: NOW - 600000, output_item: 9000020, output_name: "Sample Potion", output_qty: 1, output_unit_value: 1368, reagents: [],
  sold_per_day: 30, sold_lo80: 15, sold_hi80: 49, demand_trust: "good", listings_now: 6, units_listed_now: 40, gear: false, thin_market: false, suspect_margin: false,
  caveats: [], known: true, known_by: ["Alt"], needs_recipe: false, learn: null, estimate: true, ...trust, ...over });
test("Catalogue scan: the tab shown credits only when one of ITS rows is external", () => {
  const c = app();
  const d = { can_craft: { total: 1, rows: [catRow({ ...EXT, demand_external: "prior", demand_method: "lifecycle_v2" })] }, needs_recipe: { total: 1, rows: [catRow({ recipe_id: 11, known: false, needs_recipe: true })] },
    limit: 50, offset: 0, filtered: {}, rules: {}, basis: "b", credits: CREDITS };
  const can = box(c, c.craftCatalogView(d, "can_craft"));
  assertMark(can, "prior", "catalog can_craft"); assertCredits(can, CREDITS, "catalog can_craft");
  const need = box(c, c.craftCatalogView(d, "needs_recipe"));
  noMarks(need, "catalog needs_recipe"); noCredits(need, "catalog needs_recipe");
});

const gapRow = (over) => ({ item_key: "9000040", name: "Sample Ore", units: 30, total_cost: 19000, avg_cost: 633.3, top_price: 700, next_price: 1000, next_net: 950, gap: 0.33,
  profit_if_resold_at_next: 9500, median: 1000, next_vs_median: 0, sold_per_day: 50, sold_lo80: 40, sold_hi80: 60, demand_trust: "good", days_of_sales: 0.7,
  persistent: true, status: "persistent", observed_at: NOW - 900000, estimate: true, speculative: true, ...trust, ...over });
test("Price gaps: a flagged own rate gets the flag mark; TSM's credit once for both tables", () => {
  const c = app();
  const el = box(c, c.gapsView({ items: [gapRow({ demand_method: "lifecycle_v2", demand_external: "flag" })], unconfirmed: [gapRow({ item_key: "9000041", ...EXT, persistent: false })],
    label: "SPECULATIVE x", basis: "b", snapshot_at: NOW - 900000, credits: [UMB, TSM] }));
  assertMark(el, "flag", "gaps"); assertMark(el, "house", "gaps unconfirmed");
  assertCredits(el, CREDITS, "gaps");
  const own = box(c, c.gapsView({ items: [gapRow()], unconfirmed: [], label: "SPECULATIVE x", basis: "b", snapshot_at: NOW - 900000 }));
  noMarks(own, "gaps own"); noCredits(own, "gaps own");
});

test("Sales jumps: the payload's credits when an item's estimate is external", () => {
  const c = app();
  const row = { item_key: "9000030", name: "Sample Mantle", sold_per_day_recent: 13.8, sold_per_day_before: 6.7, ratio: 2.05, price_state: "flat", sold_per_day: 11, estimate: true, ...trust, ...EXT };
  assertCredits(box(c, c.demandJumpsView({ items: [row], basis: "b", credits: CREDITS })), CREDITS, "jumps");
  noCredits(box(c, c.demandJumpsView({ items: [{ ...row, demand_external: undefined }], basis: "b" })), "jumps own");
});

test("Neutral ⇄ Faction demand pill: house, prior and flag marks from the marker's demand_external", () => {
  const c = app();
  const m = { level: "medium", units_per_day: 8, lo80: 4, hi80: 16, trust: "rough", method: "Blizzard snapshots", note: "", days_to_sell: 1, share: 0.25 };
  for (const k of ["house", "prior", "flag"]) assertMark(mount(c, c.demandPill({ ...m, demand_external: k }, 3)), k, "pill " + k);
  noMarks(mount(c, c.demandPill(m, 3)), "pill own");
  noMarks(mount(c, c.demandPill({ level: "unknown", units_per_day: null, demand_external: "house" }, 3)), "no rate, no mark");
});

// ── pages ──
const RECIPE = (id, over = {}) => ({ recipe_id: id, name: "Sample Healing Potion", profession: "Alchemy", material_cost: 500, net_revenue: 1300, profit: 800, margin: 0.6, roi: 1.6,
  break_even_unit_price: 600, liquidity_units_per_day: 3, demand_lo80: 1.5, demand_hi80: 6, demand_trust: "poor", complete: true, reagents: [], outputs: [], explain: "x",
  reasons: [], checks: [], conf: 0.5, age: 60, ...over });
function craftStubs(c, crafting) {
  c.run("state.chars = [{ character_id: 1, name: 'Alt', level: 60 }]");
  c.on("GET", "/api/settings", () => ({ json: {} }));
  c.on("GET", "/api/craft-plan", () => ({ json: { plan: null } }));
  c.on("GET", "/api/flip-tracker", () => ({ json: { flips: [] } }));
  c.on("GET", "/api/craft-tracker", () => ({ json: { recipes: [] } }));
  c.on("GET", "/api/crafting/cooldowns", () => ({ json: { rows: [] } }));
  c.on("GET", "/api/crafting", () => ({ json: { item_names: {}, by_profession: [{ profession: "Alchemy", recipes: 3 }], missing_items: [], undervalued_materials: [],
    best_immediate: [], best_bulk: [], best_low_capital: [], best_high_capital: [], unprofitable: [], incomplete: [], ...crafting } }));
}
test("Crafting page: Sells/day marked on the external row, the credits once under the list", async () => {
  const c = app();
  craftStubs(c, { best_immediate: [RECIPE(1, EXT), RECIPE(2, { name: "Own Potion" })], credits: CREDITS });
  const page = mount(c, await c.run("routes.crafting.fn")(""));
  await c.flush(60);
  const list = page.querySelector(".craft-lists") || page;
  assertMark(list, "house", "crafting");
  assertCredits(list, CREDITS, "crafting");
  const c2 = app();
  craftStubs(c2, { best_immediate: [RECIPE(2)] });
  const p2 = mount(c2, await c2.run("routes.crafting.fn")(""));
  await c2.flush(60);
  noMarks(p2, "crafting own"); noCredits(p2, "crafting own");
});

test("Vendor flips: Sells/day marked, the credits once", async () => {
  const c = app();
  const row = { item_id: 9000003, name: "Sample Vial", vendor_price: 2, ah_value: 20, basis: "x", profit_per_unit: 15, roi: 7, sold_per_day: 40, profit_per_day: 150,
    supply_days: 1, units_listed: 40, suggest_units: 10, conf: 0.6, age: 60, flags: [], ...EXT };
  c.on("GET", "/api/vendor-flips", () => ({ json: { scan_at: NOW, cut_rate: 0.05, notes: [], vendor_to_ah: [row], vendor_to_ah_skipped: [], ah_to_vendor: [], credits: CREDITS } }));
  const p = mount(c, await c.run("routes").vendorflips.fn()); await c.flush(40);
  assertMark(p, "house", "vendor"); assertCredits(p, CREDITS, "vendor");
  const c2 = app();
  c2.on("GET", "/api/vendor-flips", () => ({ json: { scan_at: NOW, cut_rate: 0.05, notes: [], vendor_to_ah: [{ ...row, demand_external: undefined }], vendor_to_ah_skipped: [], ah_to_vendor: [] } }));
  const p2 = mount(c2, await c2.run("routes").vendorflips.fn()); await c2.flush(40);
  noMarks(p2, "vendor own"); noCredits(p2, "vendor own");
});

test("Shortage watch (Market Trends): Sold/day marked, the credits once", async () => {
  const c = app();
  const row = { item_key: "9400001", name: "Sample Herb", listed_now: 5, typical_listed: 50, ratio: 0.1, price_now: 100, price_typical: 100, price_change: 0, sold_per_day: 30,
    sold_lo80: 20, sold_hi80: 40, demand_trust: "good", days_of_cover: 0.2, at_stake_per_day: 3000, samples: 3, out_of_stock: false, estimate: true, ...trust, demand_external: "prior", demand_method: "lifecycle_v2" };
  c.on("GET", /^\/api\/signals\/shortage/, () => ({ json: { items: [row], mode: "snapshots", samples: 3, basis: "usual supply", credits: CREDITS } }));
  c.on("GET", /^\/api\/signals\/dips/, () => ({ json: { items: [], declining: [], breaks: [], basis: "b" } }));
  c.on("GET", /^\/api\/signals\/flow/, () => ({ json: { items: [], counts: {} } }));
  c.on("GET", /^\/api\/flips/, () => ({ json: { signals: [], opportunities: [], rejection_reasons: [] } }));
  c.on("GET", "/api/watchlist", () => ({ json: [] }));
  c.on("GET", "/api/alerts", () => ({ json: [] }));
  const p = mount(c, await c.run("routes").intel.fn()); await c.flush(80);
  const card = p.querySelectorAll(".card").find((x) => /Shortage watch/.test(c.text(x))) || p;
  const lazy = card.querySelector("button");
  if (!card.querySelector("table") && lazy) { lazy.click(); await c.flush(60); }
  assertMark(card, "prior", "shortage"); assertCredits(card, CREDITS, "shortage");
});

test("Opportunities board and Best actions: the days of an external row marked, the credits once", async () => {
  const c = app();
  const row = { id: "cross:9000006:a>n", kind: "cross", label: "Neutral ⇄ Faction", page: "cross", item_key: "9000006", name: "Sample Potion", plan: "buy, sell",
    gpd: 2522, profit: 2416, p10: 2167, days: 1.5, cost: 3300, gpd_k: 760, conf: 0.6, cart: null, ...EXT };
  c.on("GET", "/api/opportunities", () => ({ json: { rows: [row, { ...row, id: "flip:1:a>a", kind: "flip", demand_external: undefined, demand_method: undefined }],
    labels: { cross: "Cross", flip: "Flip" }, counts: { cross: 1, flip: 1 }, total: 2, measure: "gold per day", notes: [], built_at: NOW, credits: CREDITS } }));
  c.on("GET", "/api/track-record", () => ({ json: { strategies: [], notes: [], min_resolved: 10 } }));
  const board = mount(c, (await c.opportunitiesParts()).board); await c.flush(20);
  assertMark(board, "house", "board"); assertCredits(board, CREDITS, "board");
  const c2 = app();
  c2.on("GET", "/api/opportunities", () => ({ json: { rows: [{ ...row, demand_external: undefined }], labels: { cross: "Cross" }, counts: { cross: 1 }, total: 1, measure: "m", notes: [], built_at: NOW } }));
  c2.on("GET", "/api/track-record", () => ({ json: { strategies: [], notes: [], min_resolved: 10 } }));
  const b2 = mount(c2, (await c2.opportunitiesParts()).board); await c2.flush(20);
  noMarks(b2, "board own"); noCredits(b2, "board own");
});

test("Alts: the days of a row whose sales rate is TSM's are marked; the credits once", async () => {
  const c = app();
  const rows = [{ id: "idle_stock:1:9400005", kind: "idle_stock", label: "Idle stock", item_id: 9400005, name: "Synthetic Cloth", characters: [{ id: 1, name: "Holder" }],
    steps: [], transfer: { method: "none", cost: 0 }, net_profit: null, net_profit_reason: "already yours", net_proceeds: 19000, expected_gold_per_day: 594, p10: null, capital: 0,
    days: 3.2, conf: 0.5, data_age_s: 3600, evidence_class: "estimate", flags: ["estimate"], time: { minutes: null }, assumptions: [], ...EXT },
  { id: "wrong_house:1:9400004>a", kind: "wrong_house", label: "Stock on the wrong house", item_id: 9400004, name: "Synthetic Vest", characters: [{ id: 1, name: "Holder" }],
    steps: [], transfer: { method: "carry", cost: 0 }, net_profit: 3500, p10: 3495, capital: 0, days: 1.6, conf: 0.4, data_age_s: 3600, evidence_class: "speculative", flags: [],
    time: { minutes: null }, assumptions: [], demand: { level: "low", units_per_day: 2, demand_external: "prior", demand_method: "lifecycle_v2" } }];
  const payload = (over) => ({ available: true, inventory: { available: true, characters: 1, rows: 2, newest_at: NOW }, kinds: ["wrong_house", "idle_stock"], rows, total: 2,
    counts: { wrong_house: 1, idle_stock: 1 }, skipped: {}, characters: [{ id: 1, name: "Holder" }], notes: [], ...over });
  c.on("GET", /^\/api\/alts/, () => ({ json: payload({ credits: CREDITS }) }));
  const p = mount(c, await c.run("routes").alts.fn()); await c.flush(40);
  assertMark(p, "house", "alts idle"); assertMark(p, "prior", "alts wrong house"); assertCredits(p, CREDITS, "alts");
  const c2 = app();
  c2.on("GET", /^\/api\/alts/, () => ({ json: payload({ rows: rows.map((r) => ({ ...r, demand_external: undefined, demand: r.demand && { ...r.demand, demand_external: undefined } })) }) }));
  const p2 = mount(c2, await c2.run("routes").alts.fn()); await c2.flush(40);
  noMarks(p2, "alts own"); noCredits(p2, "alts own");
});

test("Item side panel (signals payload): the demand's external.credits as links; none for an own estimate", () => {
  const c = app();
  const dm = { units_per_day: 3, explain: "about 3 a day from TSM users' recorded sales at this house", ...EXT,
    external_use: { mode: "substitute", rate: 3 }, external: { figures: [], credits: CREDITS }, caveats: [{ code: "external_house", text: "x" }] };
  assertCredits(mount(c, c.demandNote(dm, null, {})), CREDITS, "side panel");
  noCredits(mount(c, c.demandNote({ units_per_day: 3, explain: "about 3 a day", caveats: [{ code: "includes_cancels", text: "x" }] }, null, {})), "side panel own");
});

test("Item tooltip: the sales line marked and the credits shown when the rate is TSM's", () => {
  const c = app();
  const base = { key: "9000006", item_id: 9000006, name: "Sample Potion", quality: 1, sales_per_day: 6, sales_label: "poor", resale: 1400, resale_quote: {} };
  const tip = c.run("ItemTip");
  const el = mount(c, tip.render({ ...base, ...EXT, credits: CREDITS }));
  assertMark(el, "house", "tooltip"); assertCredits(el, CREDITS, "tooltip");
  const own = mount(c, tip.render(base));
  noMarks(own, "tooltip own"); noCredits(own, "tooltip own");
});

test("Bias check: the largest gaps show the item's name", async () => {
  const c = app();
  c.on("GET", "/api/external-sales/check", () => ({ json: { market_id: "m", checked_at: NOW, credits: CREDITS, meaning: "", state: "ok", house_ref: "us:house:113", external_items: 2,
    stats: { all: { n: 2 } }, skipped: {}, verdict: null, min_n_for_verdict: 30,
    largest_gaps: [{ item_key: "9830000", name: "Synthetic Gap Item", own: 4, external: 2, ratio: 2, label: "good" }, { item_key: "9830001", name: null, own: 4, external: 1, ratio: 4, label: "good" }] } }));
  const el = mount(c, c.externalSalesCheckCard()); await c.flush(30);
  const g = el.querySelector("[data-xs-gaps]");
  assert.ok(/Synthetic Gap Item/.test(c.text(g)) && g.querySelector("a[href='#/item/9830000']"));
  assert.ok(g.querySelector("a[href='#/item/9830001']"), "an unknown name still links the item");
});

(async () => {
  let failed = 0;
  for (const [name, fn] of tests) {
    try { await fn(); console.log("PASS " + name); } catch (e) { failed++; console.log("FAIL " + name + "\n  " + (e && e.stack || e)); }
  }
  console.log(`${tests.length - failed}/${tests.length} passed`);
  process.exit(failed ? 1 : 0);
})();
