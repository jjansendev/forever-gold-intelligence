// Renderers of the 0.20.0 routes (web/app.js): cooldown crafts, the whole-catalogue craft scan, sales
// jumps, price gaps (speculative), structural breaks, Best actions (score parts, stop conditions, the
// "not recommended" list) and the shared data pipeline's health. Each test renders a small synthetic
// payload shaped like the route's answer and checks rows, caveats, and the empty, error, stale and
// "unknown" states. web/app.js runs in node on the tiny DOM (dom.js).
// Usage: node tools/web_test/test_newpanels.js
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const mount = (c, el) => { c.document.body.append(el); return el; };
const box = (c, kids) => mount(c, c.h("div", {}, ...[].concat(kids)));
const NOW = Date.now();
const trustFields = (over = {}) => ({ conf: 0.6, age: 1800, basis: "live", flags: ["estimate"], ...over });
const app = () => { const c = loadApp(); c.run("state.market = 'forever.us.pvp.horde'"); return c; };

// ── cooldown crafts ─────────────────────────────────────────────────────────
const COOLDOWNS = {
  rows: [
    { recipe_id: 1, name: "Sample Cloth", profession: "Tailoring", cooldown_ms: 342000000, cooldown_h: 95, crafts_per_24h: 0.253,
      output: { item_id: 9000010, name: "Sample Cloth", quantity: 1, unit_value: 60000, net: 57000, ah_cut: 3000, price_now: 60000, median_30d: 65000, valued_at: "current_market" },
      reagents: [{ item_id: 9000011, name: "Sample Felt", quantity: 2, unit_cost: 800, total: 1600, basis: "live", label: "live scan 0.5 h ago" }],
      material_cost: 1600, net_revenue: 57000, profit: 55400, roi: 34.6, profit_per_24h: 13995, sold_per_day: 27, sold_lo80: 20, sold_hi80: 40, demand_trust: "good",
      known: false, known_by: [], needs_recipe: true, learn: { learn: "item", teach_item: 9000012, teach_item_name: "Pattern: Sample Cloth", text: "taught by Pattern: Sample Cloth (skill 230)", teach_item_price: null, teach_item_price_basis: "no price for the recipe item here" },
      complete: true, missing: [], missing_text: null, caveats: [], assumptions: ["deposit excluded"], data_as_of: NOW - 1800000, estimate: true, ...trustFields() },
    { recipe_id: 2, name: "Sample Transmute", profession: "Alchemy", cooldown_h: 47, crafts_per_24h: 0.51, output: { item_id: 9000013, name: "Sample Bar", quantity: 1, unit_value: 1000 },
      reagents: [], material_cost: 3000, net_revenue: 950, profit: -2050, roi: -0.68, profit_per_24h: -1046, sold_per_day: 3, known: true, known_by: ["Testchar"], needs_recipe: false, learn: null,
      complete: true, missing: [], caveats: ["thin market"], assumptions: [], data_as_of: NOW - 1800000, estimate: true, ...trustFields() },
    { recipe_id: 3, name: "Sample Scale", profession: "Alchemy", cooldown_h: 2, crafts_per_24h: 12, output: { item_id: 9000014, name: "Sample Scale", quantity: 1, unit_value: null },
      reagents: [{ item_id: 9000015, name: "Raw Scale", quantity: 1, unit_cost: null, total: null }], material_cost: null, net_revenue: null, profit: null, roi: null, profit_per_24h: null,
      sold_per_day: null, known: false, known_by: [], needs_recipe: true, learn: { learn: "trainer", text: "taught by a profession trainer" }, complete: false,
      missing: [{ item_id: 9000015, name: "Raw Scale", role: "reagent" }], missing_text: "no price for: Raw Scale (reagent)", caveats: [], assumptions: [], data_as_of: null, estimate: true, conf: 0, age: null, basis: "none", flags: ["no_price", "estimate"] }],
  estimate: true, counts: { recipes: 3, complete: 2, incomplete: 1, known: 1, needs_recipe: 2, profitable: 1 },
  notes: ["ESTIMATE: profit per craft = output value after the AH cut minus the cost of the inputs; never a guarantee", "one craft per cooldown"],
  basis: "recipes of the recipe database with a cooldown of 1 h or more", skipped: [] };

test("cooldown crafts: complete rows ranked with profit per craft and per 24 h, who knows it or how it is learned", () => {
  const c = app();
  const el = box(c, c.cooldownCraftsView(COOLDOWNS));
  const main = el.querySelectorAll("table")[0];
  const rows = main.querySelectorAll("tbody tr");
  assert.strictEqual(rows.length, 2, "the incomplete recipe is not in the ranking");
  assert.ok(/Sample Cloth/.test(rows[0].textContent), "best profit per 24 h first");
  assert.ok(/\+5g 54s/.test(rows[0].textContent) && /\+1g 39s 95c/.test(rows[0].textContent), rows[0].textContent);
  assert.ok(/needs recipe/.test(rows[0].textContent) && /taught by Pattern: Sample Cloth \(skill 230\)/.test(rows[0].textContent));
  assert.ok(/no price for the recipe item here/.test(rows[0].textContent), "the recipe item's missing price is said, not 0");
  assert.ok(!/\[object/.test(el.textContent), el.textContent);
  // a loss: sign and class together, never colour alone
  assert.ok(/−2s 5c|−20s 50c/.test(rows[1].textContent), rows[1].textContent);
  assert.ok(rows[1].querySelector(".down"), "a loss carries the down class");
  assert.ok(/known: Testchar/.test(rows[1].textContent) && /thin market/.test(rows[1].textContent));
  assert.strictEqual(main.getAttribute("data-rec"), "1");
  assert.strictEqual(main.querySelectorAll("tbody tr .trust").length, 2, "a trust badge on every ranked row");
  assert.ok(/never a guarantee/.test(el.textContent) && /one craft per cooldown/.test(el.textContent), "the payload's notes are shown");
});

test("cooldown crafts: an incomplete recipe is listed apart with the missing inputs named and no profit", () => {
  const c = app();
  const el = box(c, c.cooldownCraftsView(COOLDOWNS));
  const h4 = el.querySelectorAll("h4").find((x) => /Missing prices \(1\)/.test(x.textContent));
  assert.ok(h4, "Missing prices heading");
  const miss = el.querySelectorAll("table")[1];
  assert.ok(/Sample Scale/.test(miss.textContent) && /no price for: Raw Scale \(reagent\)/.test(miss.textContent));
  assert.ok(/taught by a profession trainer/.test(miss.textContent));
  assert.ok(!/0c/.test(miss.textContent), "no zero stands in for a missing price");
  // the drill-down of a complete row names inputs, output and assumptions
  const d = mount(c, c.craftRowDetail(COOLDOWNS.rows[0]));
  assert.ok(/2× Sample Felt/.test(d.textContent) && /live scan 0\.5 h ago/.test(d.textContent) && /current market/.test(d.textContent) && /deposit excluded/.test(d.textContent), d.textContent);
  assert.ok(!/\[object/.test(d.textContent));
});

test("cooldown crafts: empty and stale states", () => {
  const c = app();
  const empty = box(c, c.cooldownCraftsView({ rows: [], counts: {}, notes: [], basis: "no recipes" }));
  assert.ok(empty.querySelector(".empty") && /No recipe with a cooldown/.test(empty.textContent));
  assert.ok(!empty.querySelector(".state.stale"));
  const old = JSON.parse(JSON.stringify(COOLDOWNS));
  old.rows.forEach((r) => { if (r.data_as_of) r.data_as_of = NOW - 30 * 3600000; });
  const stale = box(c, c.cooldownCraftsView(old));
  assert.ok(stale.querySelector(".state.stale") && /Stale/.test(stale.querySelector(".state.stale").textContent));
});

// ── whole-catalogue scan ────────────────────────────────────────────────────
const catRow = (over) => ({ recipe_id: 10, name: "Sample Potion", profession: "Alchemy", material_cost: 900, net_revenue: 1300, profit: 350, margin: 0.2, roi: 0.39, profit_before_deposit: 400,
  est_days_to_sell: 0.7, data_as_of: NOW - 600000, output_item: 9000020, output_name: "Sample Potion", output_qty: 1, output_unit_value: 1368,
  reagents: [{ item_id: 9000021, name: "Sample Herb", quantity: 2, unit_cost: 450, total: 900, basis: "live" }], sold_per_day: 30, sold_lo80: 15, sold_hi80: 49, demand_trust: "good",
  listings_now: 6, units_listed_now: 40, gear: false, thin_market: false, suspect_margin: false, caveats: [], known: true, known_by: ["Testchar"], needs_recipe: false, learn: null, estimate: true, ...trustFields(), ...over });
const CATALOG = {
  can_craft: { total: 1, rows: [catRow()], suspect_margin: 0, thin_market: 0, gear: 0 },
  needs_recipe: { total: 120, suspect_margin: 1, thin_market: 1, gear: 1, rows: [
    catRow({ recipe_id: 11, name: "Sample Belt", profession: "Tailoring", output_item: 9000022, gear: true, caveats: ["sales estimate may include relisted auctions"], known: false, known_by: [], needs_recipe: true,
      learn: { learn: "item", teach_item: 9000023, text: "taught by Pattern: Sample Belt (skill 295)", teach_item_price: 2150000, teach_item_price_basis: "live scan 8.8 h ago" } }),
    catRow({ recipe_id: 12, name: "Sample Ring", profession: "Jewelcrafting", output_item: 9000024, thin_market: true, units_listed_now: null, listings_now: null, caveats: ["thin market (not listed now)"], known: false, known_by: [], needs_recipe: true, learn: { learn: "trainer", text: "taught by a profession trainer" } }),
    catRow({ recipe_id: 13, name: "Sample Elixir", output_item: 9000025, suspect_margin: true, roi: 5.2, caveats: ["return above 300%: check the prices"], known: false, known_by: [], needs_recipe: true, learn: null })] },
  limit: 50, offset: 0, recipes_evaluated: 2300, filtered: { missing_prices: 983, unprofitable: 924, no_sales_evidence: 2 }, estimate: true,
  rules: { min_sold_lo: 0.2, thin_listings: 3, suspect_roi: 3.0 }, basis: "every recipe of the recipe database that makes an item", professions: ["Alchemy", "Tailoring"], profession: null };

test("catalogue scan: 'you can craft' and 'needs recipe' lists with caveats, flags and how to learn", () => {
  const c = app();
  const can = box(c, c.craftCatalogView(CATALOG, "can_craft"));
  assert.strictEqual(can.querySelectorAll("tbody tr").length, 1);
  assert.ok(/1 recipe\(s\) your characters can craft/.test(can.textContent) && /2300 recipes evaluated/.test(can.textContent) && /983 missing prices/.test(can.textContent));
  assert.ok(/known: Testchar/.test(can.textContent));
  const need = box(c, c.craftCatalogView(CATALOG, "needs_recipe"));
  const rows = need.querySelectorAll("tbody tr");
  assert.strictEqual(rows.length, 3);
  assert.ok(/120 recipe\(s\) you would have to learn first: 1 gear, 1 thin market, 1 flagged as too good to be true/.test(need.textContent));
  assert.ok(/gear/.test(rows[0].textContent) && /sales estimate may include relisted auctions/.test(rows[0].textContent), "gear caveat in the payload's words");
  assert.ok(/taught by Pattern: Sample Belt \(skill 295\)/.test(rows[0].textContent) && /215g/.test(rows[0].textContent) && /live scan 8\.8 h ago/.test(rows[0].textContent));
  assert.ok(/thin market/.test(rows[1].textContent) && /none seen/.test(rows[1].textContent), "nothing listed is said, not 0");
  assert.ok(/too good to be true\? check/.test(rows[2].textContent) && rows[2].classList.contains("flagged"), "a too-good-to-be-true row is flagged");
  assert.ok(/how it is learned: unknown/.test(rows[2].textContent));
  assert.strictEqual(need.querySelectorAll("tbody tr .trust").length, 3);
  assert.ok(/never a guarantee/.test(need.textContent));
  assert.ok(!/\[object/.test(need.textContent));
});

test("catalogue scan: empty lists say why", () => {
  const c = app();
  const d = { ...CATALOG, can_craft: { total: 0, rows: [] }, needs_recipe: { total: 0, rows: [] } };
  assert.ok(/Open each profession window/.test(box(c, c.craftCatalogView(d, "can_craft")).querySelector(".empty").textContent));
  assert.ok(/No profitable recipe to learn/.test(box(c, c.craftCatalogView(d, "needs_recipe")).querySelector(".empty").textContent));
});

test("catalogue card: pages with limit and offset, filters by profession, and offers a retry on an error", async () => {
  const c = app();
  let fail = false;
  c.on("GET", /^\/api\/crafting\/catalog/, () => (fail ? { status: 500, json: { error: "boom" } } : { json: CATALOG }));
  c.run("store.set('catalog.tab', 'needs_recipe')");
  const el = mount(c, c.craftCatalogCard());
  assert.ok(el.querySelector(".loading"), "a loading state first");
  await c.flush();
  const urls = () => c.requests.filter((r) => /crafting\/catalog/.test(r.url)).map((r) => r.url);
  assert.ok(/limit=50&offset=0/.test(urls()[0]) && /market=forever\.us\.pvp\.horde/.test(urls()[0]), urls()[0]);
  assert.ok(/Rows 1–3 of 120/.test(el.querySelector(".pager").textContent));
  assert.ok(/Needs recipe \(120\)/.test(el.textContent) && /You can craft \(1\)/.test(el.textContent));
  const next = el.querySelectorAll(".pager button").find((b) => /Next/.test(b.textContent));
  next.click(); await c.flush();
  assert.ok(/offset=50/.test(urls()[1]), urls()[1]);
  const sel = el.querySelector("select");
  sel.value = "Tailoring"; sel.dispatchEvent(new c.Event("change")); await c.flush();
  assert.ok(/offset=0/.test(urls()[2]) && /profession=Tailoring/.test(urls()[2]), urls()[2]);
  fail = true;
  sel.value = "Alchemy"; sel.dispatchEvent(new c.Event("change")); await c.flush();
  assert.ok(el.querySelector(".error") && /Could not load/.test(el.querySelector(".error").textContent));
  fail = false;
  el.querySelectorAll("button").find((b) => /Try again/.test(b.textContent)).click(); await c.flush();
  assert.ok(!el.querySelector(".error") && el.querySelectorAll("tbody tr").length === 3);
});

// ── sales jumps, price gaps, structural breaks ─────────────────────────────
const JUMPS = { items: [{ item_key: "9000030", name: "Sample Mantle", sold_per_day_recent: 13.8, sold_per_day_before: 6.7, ratio: 2.05, recent_hours: 57.3, before_hours: 164, recent_buys: 20,
  price_recent: 4284634, price_before: 4242500, price_change: 0.01, price_state: "flat", price_moved: false, units_listed: 5, sold_per_day: 11, extra_per_day_value: 30310964, estimate: true, observed_at: NOW - 900000, ...trustFields() }],
  estimate: true, basis: "estimated sales a day over the last 3 days at 2x or more of the 10 days before",
  caveat: "the sales estimate counts listings that left before they could expire: a jump can be sellers reposting rather than buyers", candidates: 1, flat_price: 1, price_moved: 0, price_unknown: 0, too_few_hours: 814 };

test("sales jumps: rows, the payload's caveat and basis, and an empty state", () => {
  const c = app();
  const el = box(c, c.demandJumpsView(JUMPS));
  const row = el.querySelector("tbody tr");
  assert.ok(/Sample Mantle/.test(row.textContent) && /×2\.05/.test(row.textContent) && /price flat/.test(row.textContent) && /13\.8/.test(row.textContent), row.textContent);
  assert.ok(row.querySelector(".trust"));
  assert.ok(/a jump can be sellers reposting rather than buyers/.test(el.querySelector(".note.warn").textContent));
  assert.ok(/814 more had too few hours/.test(el.textContent) && /Basis: estimated sales a day/.test(el.textContent));
  const none = box(c, c.demandJumpsView({ items: [], basis: "no data: needs 24 h of snapshot pairs", caveat: JUMPS.caveat }));
  assert.ok(/Not enough snapshots yet/.test(none.querySelector(".empty").textContent));
  assert.ok(/No sales-rate jumps right now/.test(box(c, c.demandJumpsView({ items: [], basis: "estimated sales" })).querySelector(".empty").textContent));
});

const gapRow = (over) => ({ item_key: "9000040", name: "Sample Machine", units: 186, total_cost: 3766369, avg_cost: 20249.3, top_price: 26600, next_price: 41000, next_net: 38950, gap: 0.48,
  profit_if_resold_at_next: 3478331, roi: 0.92, median: 44280, next_vs_median: -0.074, sold_per_day: 588.4, sold_lo80: 540, sold_hi80: 713, demand_trust: "good", days_of_sales: 0.34,
  persistent: true, status: "persistent", observed_at: NOW - 900000, estimate: true, speculative: true, ...trustFields(), ...over });
const GAPS = { items: [gapRow()], unconfirmed: [gapRow({ item_key: "9000041", name: "Sample Essence", persistent: false, status: "new, unconfirmed" })], estimate: true, speculative: true,
  label: "SPECULATIVE estimate: the listings are a snapshot and may be gone; other sellers can refill the cheap layer. Never a guaranteed profit",
  basis: "commodities in the newest complete snapshot", snapshot_at: NOW - 900000, previous_at: NOW - 4500000, previous_note: null, scanned: 1369, with_gap: 893, persistent: 1, new_unconfirmed: 1,
  skipped: { no_gap: 637, next_price_above_median: 625 } };

test("price gaps: labelled SPECULATIVE first, persistent and 'new, unconfirmed' listed apart", () => {
  const c = app();
  const el = box(c, c.gapsView(GAPS));
  const banner = el.children[0];
  assert.strictEqual(banner.getAttribute("data-speculative"), "1", "the speculative banner comes first");
  // labelled in words (its own tag), not by colour alone, and not the stale box (UI review H3)
  assert.ok(/^SpeculativeEstimate: the listings are a snapshot/.test(banner.textContent) && /Never a guaranteed profit/.test(banner.textContent), banner.textContent);
  assert.strictEqual(banner.querySelector(".state-tag").textContent, "Speculative");
  assert.ok(banner.classList.contains("speculative") && !banner.classList.contains("stale"));
  const heads = el.querySelectorAll("h4").map((x) => x.textContent);
  assert.ok(/^Persistent.*\(1\)/.test(heads[0]) && /^New, unconfirmed.*\(1\)/.test(heads[1]), heads.join(" | "));
  const tables = el.querySelectorAll("table");
  assert.ok(/Sample Machine/.test(tables[0].textContent) && !/Sample Essence/.test(tables[0].textContent));
  assert.ok(/Sample Essence/.test(tables[1].textContent) && /new, unconfirmed/.test(tables[1].textContent));
  assert.ok(/If resold at next price\*/.test(tables[0].textContent), "the profit column says it is an assumption");
  assert.ok(/637 no gap/.test(el.textContent) && /1369 commodities scanned/.test(el.textContent));
  assert.strictEqual(el.querySelectorAll("tbody tr .trust").length, 2);
});

test("price gaps: a stale snapshot and no data show their states, never an empty profit list presented as fine", () => {
  const c = app();
  const el = box(c, c.gapsView({ items: [], unconfirmed: [], label: GAPS.label, stale: true, snapshot_at: NOW - 48 * 3600000, previous_at: null, scanned: 0, skipped: {},
    basis: "no data: the newest snapshot of commodities is 48 h old (over 12 h)" }));
  assert.ok(el.children[0].getAttribute("data-speculative") === "1");
  const stale = el.querySelector(".state.stale");
  assert.ok(stale && stale !== el.children[0] && /^StaleThe newest snapshot is from/.test(stale.textContent), stale && stale.textContent);
  assert.ok(/no previous snapshot to confirm against/.test(el.textContent));
  assert.strictEqual(el.querySelectorAll(".empty").length, 2);
  // no label in the answer: the banner still says SPECULATIVE
  assert.ok(/^Speculative/.test(box(c, c.gapsView({ items: [], unconfirmed: [] })).children[0].textContent));
});

const BREAK = { item_key: "9000050", name: "Sample Gourd", kind: "structural break", price_now: 42450, prior_median: 280000, fall: 0.848, units_now: 46, usual_units: 3.5, supply_vs_usual: 13.14, days: 8, estimate: true,
  why: "price 85% below the median of the 8 day(s) before while 13.1x the usual units are listed: a supply shock or a repricing, not a dip", observed_at: NOW - 900000, ...trustFields() };

test("structural breaks: listed apart from the dips with the explanation that they are never dips to buy", () => {
  const c = app();
  const el = box(c, c.breaksView({ breaks: [BREAK], excluded_breaks: 126, breaks_basis: "structural break = price 50%+ below the median of the earlier days with 3x the usual units listed or more: listed apart and never offered as a dip to buy" }));
  assert.ok(/Structural breaks \(126\): not dips, never offered as a buy/.test(el.querySelector("h4").textContent));
  const regime = el.querySelector(".state.regime");
  assert.ok(regime && /^Regime change/.test(regime.textContent) && /never offered as a dip to buy/.test(regime.textContent));
  assert.strictEqual(el.querySelector(".state.stale"), null, "a market regime is not a data-age warning");
  assert.ok(/Showing 1 of 126/.test(el.textContent));
  const row = el.querySelector("tbody tr");
  assert.ok(/Sample Gourd/.test(row.textContent) && /structural break/.test(row.textContent) && /-84\.8%/.test(row.textContent) && /×13\.14/.test(row.textContent), row.textContent);
  assert.ok(row.querySelector(".chg.down"), "the fall carries its direction, not only a colour");
  assert.deepStrictEqual(c.breaksView({ items: [] }).length, 0, "nothing when the answer has no breaks");
});

test("item page: a structural break on the price signal shows a warning; without one there is none", async () => {
  const c = app();
  const sig = (b) => ({ price: { value: null, structural_break: b }, demand: { units_per_day: null, basis: "no demand data" }, flow: null, impact: { sizes: [], basis: "no impact data" } });
  let withBreak = true;
  c.on("GET", /^\/api\/items\/[^/]+\/signals/, () => ({ json: sig(withBreak ? BREAK : null) }));
  const a = mount(c, c.itemSignals("9000050")); await c.flush();
  const warn = a.querySelector("[data-break]");
  assert.ok(warn && warn.getAttribute("role") === "alert");
  assert.ok(/^Structural breakNot a dip to buy/.test(warn.textContent) && /13\.1x the usual units/.test(warn.textContent), warn.textContent);
  assert.ok(warn.classList.contains("regime"));
  withBreak = false; c.run("clientCacheClear()");
  const b = mount(c, c.itemSignals("9000051")); await c.flush();
  assert.strictEqual(b.querySelector("[data-break]"), null);
  assert.strictEqual(c.structuralBreakNote(undefined), null);
});

// ── Best actions ────────────────────────────────────────────────────────────
const ACTION = { id: "flip:9000060:a>a", kind: "flip", label: "Flip", page: "flips", item_key: "9000060", name: "Sample Ore", cost: 20000, profit: 8000, roi: 0.4, days: 2, gpd: 4000, conf: 0.7, p10: 1403, qty: 20,
  plan: "Buy 20 at ≤ 10s, relist at 15s", cart: { group: "flip", item_key: "9000060", q: 20, max: 1000, from: "forever.us.pvp.horde", to: "forever.us.pvp.horde", sell: 1500 },
  eligibility: { ok: true, reasons: [], failed: [], not_applied: ["level: the data has no required level for this row"] },
  score_parts: { objective: "gold_per_day", unit: "copper a day", risk: "balanced", lambda: 0.5, ev: 8000, p10: 1403, risk_haircut: 3298, ce: 4702, t: 2, t_unit: "days until the gold is back", t_basis: "2 days",
    conf: 0.7, delivered: null, delivered_basis: "no track record for this strategy yet: not scaled (confidence alone)", q: 0.7, raw: 1645.7, score: 1600, unranked: null },
  score: 1600, score_rank: 1,
  stops: { unknown: { queue: "the page gave no count of units listed cheaper for this row" },
    max_buy: { value: 1400, per: "unit", now: 1000, headroom_pct: 0.4, basis: "(cost 20000 + expected profit 8000) / 20" },
    min_sell: { value: 1053, now: 1500, margin_pct: 0.298, notes: ["deposit not known: not included (the real minimum is higher)"], basis: "cost / units after the cut" },
    expires: { value: NOW + 6 * 3600000, observed_at: NOW - 6 * 3600000, max_age_s: 43200, basis: "a price from the newest scan counts as current for 12 h", source: "blizzard_api", expired: false }, queue: null },
  opportunity_cost: { value: -200, alternative: "craft:1", alternative_score: 1800, reason: "this row's score less the best other score the same gold could fund" },
  opp: { action: "Buy 20 at ≤ 10s, relist at 15s", rank_reason: "#1: 1600 copper a day: mostly a large expected profit and little at risk.", confidence: 0.7, age_s: 21600, observed_at: NOW - 6 * 3600000, basis: "live", flags: [] },
  funding: { fits: true, left_after: 1264567, note: "fits after the actions above" } };
const BEST = { market_id: "forever.us.pvp.horde", actions: [ACTION],
  prefs: { risk: "balanced", lambda: 0.5, objective: "gold_per_day", notes: [] }, capital: { copper: 1284567, basis: "sum of the latest gold snapshot of 2 character(s)", observed_at: NOW - 3600000, per_trade_cap: 321141 },
  score_unit: "copper a day", eligible: 3, unranked: [],
  ineligible: [{ id: "disenchant:1", kind: "disenchant", name: "Sample Belt", cost: 534970, profit: 200092, failed: ["confidence"], reasons: ["confidence: confidence 0.11 (minimum 0.40)", "capital: needs 53g, you have 12g"] }],
  needs_recipe: [{ id: "craft:9", kind: "craft", name: "Sample Flask", cost: 5000, profit: 900, score_if_learned: 700 }], errors: {}, empty_reason: null,
  notes: ["Score = (expected profit - lambda x (expected - worst likely)) / time x data quality, in copper a day; lambda 0.5 (balanced).", "Estimates, never guarantees."] };

test("best actions: each row shows its score with the unit, the reason for its rank and its stop conditions", () => {
  const c = app();
  const el = box(c, c.bestActionsView(BEST));
  const main = el.querySelectorAll("table")[0];
  const row = main.querySelector("tbody tr");
  assert.ok(/#1/.test(row.textContent) && /Sample Ore/.test(row.textContent) && /Buy 20 at ≤ 10s, relist at 15s/.test(row.textContent));
  assert.ok(/16s a day/.test(row.textContent), "1600 copper a day reads as money a day: " + row.textContent);
  // one line a row: why it ranks here and its stops are on the row's dot (hover and keyboard focus) and in the drill-down
  const dot = row.querySelector("[data-reason]");
  assert.ok(dot.getAttribute("tabindex") === "0" && /Why here: #1: 1600 copper a day: mostly a large expected profit/.test(dot.getAttribute("data-tip")));
  const stops = row.querySelector("[data-stops]").getAttribute("data-tip");
  assert.ok(/buy ≤ 14s/.test(stops) && /sell ≥ 10s 53c/.test(stops) && /rescan after/.test(stops), stops);
  assert.ok(row.querySelector(".trust"), "confidence and data age on the row");
  assert.ok(/\+80s/.test(row.textContent), "expected profit with its sign");
  assert.ok(/Gold counted: 128g 45s 67c/.test(el.textContent) && /at most 32g 11s 41c a trade/.test(el.textContent));
  assert.ok(/1 of 3 eligible shown/.test(el.textContent));
  assert.ok(/Estimates, never guarantees\./.test(el.textContent), "the payload's notes are shown");
  assert.ok(!/guaranteed|target price|will make/i.test(el.textContent.replace(/never a target or a guaranteed profit|never guarantees/gi, "")), "no score or stop is worded as a promise");
  assert.ok(!/\[object/.test(el.textContent));
});

test("best actions: the drill-down lists every score term in gold or days, and four stop lines with reasons for unknown ones", () => {
  const c = app();
  const d = mount(c, c.bestActionDetail(ACTION, "copper a day"));
  const lines = d.querySelectorAll(".score-parts li").map((li) => li.textContent);
  assert.strictEqual(lines.length, 7);
  assert.ok(/^Expected profit80s/.test(lines[0]), lines[0]);
  assert.ok(/Risk haircut−32s 98c/.test(lines[1]) && /λ 0\.5 \(balanced\)/.test(lines[1]) && /worst likely 14s\)/.test(lines[1]), lines[1]);
  assert.ok(/After risk47s 2c/.test(lines[2]), lines[2]);
  assert.ok(/÷ Time2/.test(lines[3]) && /days until the gold is back \(2 days\)/.test(lines[3]), lines[3]);
  assert.ok(/× Data quality0\.7/.test(lines[4]) && /no track record for this strategy yet/.test(lines[4]), lines[4]);
  assert.ok(/= Score≈ 16s a day · risk-adjusted score/.test(lines[5]), lines[5]);
  assert.ok(/Opportunity cost≈ −2s a day/.test(lines[6]) && /the best other score the same gold could fund/.test(lines[6]), lines[6]);
  const stops = d.querySelectorAll(".stop-list li");
  assert.deepStrictEqual(stops.map((li) => li.getAttribute("data-stop")), ["max_buy", "min_sell", "expires", "queue"]);
  assert.ok(/Walk away if you would pay more than 14s per unit \(now 10s, 40% headroom\)/.test(stops[0].textContent), stops[0].textContent);
  assert.ok(/Walk away if it would sell under 10s 53c each/.test(stops[1].textContent) && /deposit not known: not included/.test(stops[1].textContent));
  assert.ok(/Rescan after/.test(stops[2].textContent) && /blizzard api/.test(stops[2].textContent));
  assert.ok(/Queue: unknown \(the page gave no count of units listed cheaper for this row\)/.test(stops[3].textContent), "an unknown stop says why, never 0");
  assert.ok(/Not checked: level: the data has no required level/.test(d.textContent) && /fits after the actions above/.test(d.textContent));
  // an expired scan is said in words
  const old = JSON.parse(JSON.stringify(ACTION)); old.stops.expires.expired = true; old.stops.expires.value = NOW - 3600000;
  assert.ok(/Data expired/.test(mount(c, c.stopLines(old.stops)).textContent));
  const view = box(c, c.bestActionsView({ ...BEST, actions: [old] }));
  assert.ok(view.querySelector(".state.stale") && /past its limit/.test(view.querySelector(".state.stale").textContent), "a stale notice above the list");
  // a row whose data is flagged stale is de-emphasised and never labelled live
  const st = JSON.parse(JSON.stringify(ACTION)); st.opp.flags = ["stale"];
  const sv = box(c, c.bestActionsView({ ...BEST, actions: [st] }));
  const tr = sv.querySelector("table[data-rec] tbody tr");
  assert.ok(tr.classList.contains("t-deemph") && tr.querySelector(".trust.t-stale") && !/live scan/.test(tr.querySelector(".trust").textContent), tr.querySelector(".trust").textContent);
});

test("best actions: 'Not recommended' is a separate collapsible list with each row's reasons; recipes to learn apart", () => {
  const c = app();
  const el = box(c, c.bestActionsView(BEST));
  const det = el.querySelector("details[data-list=ineligible]");
  assert.ok(det && !det.hasAttribute("open"), "collapsed until opened");
  assert.ok(/^Not recommended \(1\)/.test(det.querySelector("summary").textContent));
  const reasons = det.querySelectorAll(".reason-list li").map((li) => li.textContent);
  assert.deepStrictEqual(reasons, ["confidence: confidence 0.11 (minimum 0.40)", "capital: needs 53g, you have 12g"]);
  assert.ok(!el.querySelectorAll("table")[0].textContent.includes("Sample Belt"), "an ineligible row is never in the ranked list");
  const need = el.querySelector("details[data-list=needs_recipe]");
  assert.ok(/Needs a recipe \(1\)/.test(need.querySelector("summary").textContent) && /Sample Flask/.test(need.textContent) && /7s a day/.test(need.textContent));
});

test("best actions: nothing to rank shows the payload's reason (and why rows can't be ranked by time), not an empty table", () => {
  const c = app();
  const none = { ...BEST, actions: [], eligible: 0, empty_reason: "every profitable row fails a gate (see ineligible)", capital: { copper: null, basis: "no gold snapshot yet: log in with the addon, or enter a bankroll", per_trade_cap: null } };
  const a = box(c, c.bestActionsView(none));
  assert.ok(/Every profitable row fails a gate \(see Not recommended below\)\./.test(a.querySelector("[data-empty-reason]").textContent), "the list's on-screen name, not the payload's 'ineligible' (L4)");
  assert.ok(!a.querySelector("table[data-rec]"), "no empty ranked table");
  assert.ok(a.querySelector("details[data-list=ineligible]"), "the reasons are still offered");
  const cap = a.querySelector("[data-capital=unknown]");
  assert.ok(/capital gates were not checked/.test(cap.textContent) && /no gold snapshot yet/.test(cap.textContent));
  const time = { ...none, ineligible: [], needs_recipe: [], unranked: ["x", "y"], score_unit: "copper an hour of your time", empty_reason: "no row can be ranked under this objective (see unranked)" };
  const b = box(c, c.bestActionsView(time, [{ reason: "no time model for this strategy: none of its pages measures the minutes it takes", n: 2 }]));
  assert.ok(/No row can be ranked under this objective/.test(b.textContent));
  assert.ok(/2 row\(s\): no time model for this strategy/.test(b.querySelector("[data-unranked-why]").textContent));
  assert.ok(/2 row\(s\) could not be ranked under this objective/.test(box(c, c.bestActionsView(time)).textContent), "without the board's reasons the count is still said");
  // a stored preference that was not valid is said
  assert.ok(/opp\.risk 'wild' is not valid/.test(box(c, c.bestActionsView({ ...BEST, prefs: { ...BEST.prefs, notes: ["opp.risk 'wild' is not valid: balanced used"] } })).querySelector(".note.warn").textContent));
});

test("best actions panel: risk and objective are saved through POST /api/settings (opp.risk, opp.objective) and the list reloads", async () => {
  const c = app();
  const saved = {};
  let objective = "gold_per_day";
  c.on("GET", /^\/api\/opportunities\/best/, () => ({ json: objective === "time"
    ? { ...BEST, actions: [], eligible: 0, unranked: [ACTION.id], prefs: { ...BEST.prefs, objective: "time" }, empty_reason: "no row can be ranked under this objective (see unranked)" }
    : { ...BEST, prefs: { ...BEST.prefs, risk: saved["opp.risk"] || "balanced" } } }));
  c.on("GET", /^\/api\/opportunities\?/, () => ({ json: { rows: [{ id: ACTION.id, score_parts: { unranked: "no time model for this strategy" } }] } }));
  c.on("POST", "/api/settings", (req) => { Object.assign(saved, req.body); if (req.body["opp.objective"]) objective = req.body["opp.objective"]; return { json: saved }; });
  c.on("GET", "/api/settings", () => ({ json: saved }));
  c.on("GET", "/api/cart", () => ({ json: { items: [] } }));
  const el = mount(c, c.bestActionsPanel());
  assert.ok(el.querySelector(".loading"));
  await c.flush(40);
  assert.ok(/Sample Ore/.test(el.textContent));
  const best = () => c.requests.filter((r) => /opportunities\/best/.test(r.url));
  assert.ok(/n=5/.test(best()[0].url) && !/risk=|objective=/.test(best()[0].url), "the saved preferences are used, not query overrides");
  const [risk, obj] = el.querySelectorAll("select");
  assert.strictEqual(risk.value, "balanced");
  risk.value = "cautious"; risk.dispatchEvent(new c.Event("change")); await c.flush(40);
  assert.deepStrictEqual(JSON.parse(JSON.stringify(c.requests.find((r) => r.method === "POST" && r.url === "/api/settings").body)), { "opp.risk": "cautious" });
  assert.strictEqual(best().length, 2, "reloaded after the save");
  assert.strictEqual(risk.value, "cautious");
  obj.value = "time"; obj.dispatchEvent(new c.Event("change")); await c.flush(40);
  assert.strictEqual(saved["opp.objective"], "time");
  assert.ok(/No row can be ranked under this objective/.test(el.textContent) && /1 row\(s\): no time model for this strategy/.test(el.textContent), el.textContent);
  assert.ok(!el.querySelector("table[data-rec]"));
});

test("best actions panel: a failed load shows the error with a retry; a failed save puts the control back", async () => {
  const c = app();
  let down = true;
  c.on("GET", /^\/api\/opportunities\/best/, () => (down ? { status: 500, json: { error: "boom" } } : { json: BEST }));
  c.on("POST", "/api/settings", () => ({ status: 400, json: { error: "opp.risk: not one of bold, balanced, cautious" } }));
  c.on("GET", "/api/settings", () => ({ json: { "opp.risk": "balanced" } }));
  c.on("GET", "/api/cart", () => ({ json: { items: [] } }));
  mount(c, c.h("div", { id: "toast" }));
  const el = mount(c, c.bestActionsPanel()); await c.flush(40);
  assert.ok(el.querySelector(".error"));
  down = false;
  el.querySelectorAll("button").find((b) => /Try again/.test(b.textContent)).click(); await c.flush(40);
  assert.ok(!el.querySelector(".error") && /Sample Ore/.test(el.textContent));
  const risk = el.querySelectorAll("select")[0];
  risk.value = "bold"; risk.dispatchEvent(new c.Event("change")); await c.flush(40);
  assert.strictEqual(risk.value, "balanced", "the control shows what is saved");
});

// ── shared data pipeline ────────────────────────────────────────────────────
const PIPE_BASE = { checked_at: NOW, repo: "example/data-repo", enabled: true, thresholds: { basis: "hourly publishing is the data repo workflow's schedule (assumed)" },
  integrity: { open: [], open_transport: [], recovered: 0, expired: 0, recent: [], kept: 50 }, parity: { demand_classifier: "unknown" },
  import: { state: "unknown", at: null, failed: [] }, recovery: { state: "none_needed", open_failures: 0, recovered: 0, lost: 0, last_recovered_at: null, how: "a failed file is downloaded again on later syncs" } };
const PIPE_UNKNOWN = { ...PIPE_BASE, status: "unknown", reasons: ["the data repo has not been checked yet", "no valid manifest has been read yet: coverage, history and freshness are unknown"],
  unknown: ["sync", "manifest.contents"], sync: { state: "never", at: null, error: null }, manifest: { validation: "unknown" }, freshness: { state: "unknown", newest_snapshot_at: null } };
const PIPE_HEALTHY = { ...PIPE_BASE, status: "healthy", reasons: [], unknown: [], sync: { state: "ok", at: NOW - 600000, error: null }, manifest: { validation: "ok" },
  freshness: { state: "fresh", newest_snapshot_at: NOW - 1800000 }, fetch: { source: "manifest health section", last_success_at: NOW - 1500000 },
  coverage_24h: { houses_imported: 1, houses_listed: 2, scopes_hourly: 2, scopes_with_gaps: 0, scopes_broken: 0, scopes_without: 0, largest_gap_ms: 3600000 }, missing: { houses: [], scopes: [] },
  import: { state: "imported", at: NOW - 500000, failed: [] }, parity: { demand_classifier: "same" }, history: { state: "complete", days_published: 14, gaps: [], not_imported: [] },
  houses: [{ house_id: 113, name: "Horde", imported_by_this_app: true, scopes: { commodities: { coverage: "hourly", hours_with_snapshot: 24, largest_gap_ms: 3600000, last_fetch_ok_at: NOW - 1500000, last_fetch_ok_basis: "data repo health", not_imported: 0, last_error: null } } }] };

test("pipeline health: 'unknown' looks unknown (not green), with its reasons and what is not known", () => {
  const c = app();
  const el = box(c, c.pipelineHealthView(PIPE_UNKNOWN));
  const pill = el.querySelector("[data-pipeline]");
  assert.strictEqual(pill.getAttribute("data-pipeline"), "unknown");
  assert.strictEqual(pill.textContent, "unknown");
  assert.ok(!pill.classList.contains("ok") && !pill.classList.contains("good"), "unknown is never drawn as healthy");
  assert.strictEqual(el.querySelector(".health-ok"), null);
  const reasons = el.querySelector(".health-advice");
  assert.ok(reasons.classList.contains("unknown") && reasons.querySelectorAll("li").length === 2);
  assert.ok(/Not known: sync, manifest contents\. These are not counted as fine\./.test(el.querySelector("[data-unknown]").textContent));
  const stat = (label) => el.querySelectorAll(".stat").find((s) => s.querySelector(".stat-label").textContent === label).querySelector(".stat-value").textContent;
  assert.strictEqual(stat("Last good fetch"), "no data");
  assert.strictEqual(stat("Last check"), "never");
  assert.strictEqual(stat("Coverage 24 h"), "no data", "unknown coverage is not 0");
  assert.strictEqual(stat("Newest snapshot"), "no data");
  assert.ok(/Recovery: none needed/.test(el.querySelector("[data-recovery]").textContent));
});

test("pipeline health: healthy, degraded, failing and off each say so in words; missing scopes and failed files are listed", () => {
  const c = app();
  const ok = box(c, c.pipelineHealthView(PIPE_HEALTHY));
  assert.ok(ok.querySelector("[data-pipeline=healthy]").classList.contains("ok") && ok.querySelector(".health-ok"));
  assert.ok(/2 of 2 hourly/.test(ok.textContent) && /Snapshot coverage, last 24 h: 2 hourly, 0 with gaps, 0 broken, 0 with none/.test(ok.querySelector("[data-coverage]").textContent));
  assert.ok(/Daily history: complete · 14 day\(s\) published/.test(ok.textContent));
  assert.ok(/Coverage by house and scope \(1\)/.test(ok.querySelector("details summary").textContent) && /Horde/.test(ok.querySelector("details").textContent));
  const bad = box(c, c.pipelineHealthView({ ...PIPE_HEALTHY, status: "failing", reasons: ["the data repo's last 4 fetch run(s) got nothing from Blizzard"],
    sync: { state: "error", at: NOW - 60000, error: "couldn't reach the data repo" }, missing: { houses: [116], scopes: [{ house_id: 113, scope: "auctions" }] },
    integrity: { open: [{ path: "snapshots/113/commodities/1.json.gz", cls: "sha256", reason: "checksum mismatch", count: 3, last_at: NOW - 60000 }], open_transport: [], recovered: 2, expired: 1 },
    recovery: { state: "retrying", open_failures: 1, recovered: 2, lost: 1, last_recovered_at: NOW - 7200000, how: "downloaded again on later syncs" } }));
  const pill = bad.querySelector("[data-pipeline=failing]");
  assert.ok(pill.classList.contains("bad") && pill.textContent === "failing");
  assert.ok(bad.querySelector(".health-advice").classList.contains("bad") && /got nothing from Blizzard/.test(bad.querySelector(".health-advice").textContent));
  assert.ok(/Houses with no snapshot: 116/.test(bad.querySelector("[data-missing]").textContent) && /house 113 auctions/.test(bad.querySelector("[data-missing]").textContent));
  assert.ok(/Open failures \(1\)/.test(bad.textContent) && /checksum mismatch/.test(bad.textContent) && /integrity check failed/.test(bad.textContent));
  assert.ok(/Recovery: retrying · 1 open, 2 recovered, 1 lost · last recovered/.test(bad.querySelector("[data-recovery]").textContent));
  assert.ok(/Last check failed: couldn't reach the data repo/.test(bad.textContent));
  const deg = box(c, c.pipelineHealthView({ ...PIPE_HEALTHY, status: "degraded", reasons: ["house 113 commodities: snapshots are not hourly"] }));
  assert.ok(deg.querySelector("[data-pipeline=degraded]").classList.contains("warn") && !deg.querySelector(".health-ok"));
  const off = box(c, c.pipelineHealthView({ ...PIPE_UNKNOWN, status: "off", enabled: false, reasons: ["shared data is switched off"] }));
  assert.ok(!off.querySelector("[data-pipeline=off]").classList.contains("ok") && /shared data is switched off/.test(off.querySelector(".health-unknown").textContent));
  // a status this page doesn't know is drawn as unknown
  assert.strictEqual(box(c, c.pipelineHealthView({ ...PIPE_UNKNOWN, status: "weird" })).querySelector("[data-pipeline]").textContent, "unknown");
});

test("pipeline health card: loading, then the report; an error offers a retry", async () => {
  const c = app();
  let down = true;
  c.on("GET", /^\/api\/pipeline\/health/, () => (down ? { status: 500, json: { error: "boom" } } : { json: PIPE_UNKNOWN }));
  const el = mount(c, c.pipelineHealthCard());
  assert.ok(el.querySelector(".loading"));
  await c.flush();
  assert.ok(el.querySelector(".error") && /Could not load/.test(el.textContent));
  down = false;
  el.querySelectorAll("button").find((b) => /Try again/.test(b.textContent)).click(); await c.flush();
  assert.ok(el.querySelector("[data-pipeline=unknown]") && el.querySelectorAll("button").some((b) => /Check again/.test(b.textContent)));
});

test("share and deposit wording: no tooltip says the share is a flat 25% any more", () => {
  const src = require("fs").readFileSync(require("path").join(__dirname, "..", "..", "web", "app.js"), "utf8");
  assert.ok(!/capture 25% \(or your measured share\)|capture 25% of estimated demand|get 25% of those sales|measured, else 25%\)/.test(src));
  const c = app();
  assert.ok(/assumed from the competing listings/.test(c.run("DEPOSIT_FORMULA")));
  assert.ok(/assumed from 12 competing listings/.test(c.shareText({ source: "listings", label: "assumed from 12 competing listings", auctions: 0, listed_h: 0, sold_units: 0, measured: null }, 0.077)));
  const cell = c.depositCell({ known: true, cost: 120, p: 0.5, deposit_source: "estimated", basis: "b" });
  assert.ok(/estimated/.test(cell.textContent), cell.textContent);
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
