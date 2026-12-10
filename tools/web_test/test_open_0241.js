// 0.24.1 open items (docs/ECONOMICS_CHANGES.md "# 0.24.1", docs/USER_GUIDE.md): the item page's Post side shows the
// deposit with its basis and takes off only the expected deposit cost (never 0 for unknown); phone stacks for Flips,
// Shuffles and the Desk's "Not recommended" table; Scanner flag chips in words (the code in the tooltip and CSV);
// the restock basis in full money. Synthetic payloads (invented numbers). Usage: node tools/web_test/test_open_0241.js
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const mount = (c, el) => { c.document.body.append(el); return el; };
const app = () => { const c = loadApp(); c.run("state.market = 'forever.us.pvp.horde'"); return c; };

const ITEM = (over = {}) => ({
  analysis: { name: "Test Ore", live: true, market_value: 855, hist_median_30d: 896, observed_at: Date.now() - 600000, source: "blizzard_api", days_of_history: 27,
    listings: 12, units: 140, trends: { "7d": -0.1 }, confidence: 0.81, flags: [], demand: { units_per_day: 13.9, lo80: 10, hi80: 18, label: "rough" }, last_value: null },
  meta: { quality: 2 }, buy_quote: { value: 855, label: "live" }, sell_quote: { value: 640, label: "live" },
  listings: [{ unit: 635, quantity: 10, listings: 1 }], houses: [{ market_id: "forever.us.pvp.horde", here: true, cut_rate: 0.05 }], post_price: null, ...over });
const BEST = (over = {}) => ({ price: 990, units_ahead: 30, days: 2.4, profit: 1500, per_day: 625, revenue: 2822, revenue_per_day: 1176, ok: true, ...over });
const PP = (over = {}) => ({ best: BEST(), candidates: [], days_basis: "fixed_queue", caveats: [], cost_known: true, cost_source: "user_costs", units: 3, ...over });
const DEP = (over = {}) => ({ amount: 21, basis: "learned", label: "learned: charged in game", duration: { code: 2, hours: 8, source: "assumed" }, refunded_on_sale: true,
  expected_cost: 62, expected_cost_basis: "deposit 21c x 2.95 expected expiries before a sale = 62c", expiries: 2.95, max_expires: 3, estimate: true, ...over });

// ── 1. the Post side's deposit ─────────────────────────────────────────────────────────────────────────────
test("Post: a learned deposit shows its amount and basis; the profit is after the expected deposit cost, said so", () => {
  const c = app();
  const pp = PP({ best: BEST({ profit_after_deposit: 1438, per_day_after_deposit: 599 }), deposit: DEP() });
  const el = mount(c, c.postTicket(ITEM({ post_price: pp })));
  const d = el.querySelector("[data-post-deposit]");
  assert.strictEqual(d.getAttribute("data-post-deposit"), "learned");
  assert.ok(/21c/.test(c.text(d)) && /learned in game/.test(c.text(d)), c.text(d));
  const cost = el.querySelector("[data-post-deposit-cost]");
  assert.strictEqual(cost.getAttribute("data-post-deposit-cost"), "known");
  assert.ok(/Expected deposit cost/.test(c.text(cost)) && /62c/.test(c.text(cost)) && /2\.95 expected expiries/.test(c.text(cost)), c.text(cost));
  const p = el.querySelector("[data-post-profit]");
  assert.strictEqual(p.getAttribute("data-post-profit-deposit"), "after");
  assert.ok(/14s 38c/.test(c.text(p)) && !/15s/.test(c.text(p)), c.text(p));           // 1500 - 62 = 1438: counted once
  assert.ok(/before it 15s/.test(p.getAttribute("title")), p.getAttribute("title"));
});

test("Post: a deposit with no expected cost is shown but not taken off; an unknown one stays 'unknown', never 0", () => {
  const c = app();
  const el = mount(c, c.postTicket(ITEM({ post_price: PP({ deposit: DEP({ expected_cost: null, expiries: null, expected_cost_basis: "expected deposit cost not estimated: demand unknown" }) }) })));
  assert.strictEqual(el.querySelector("[data-post-deposit-cost]").getAttribute("data-post-deposit-cost"), "unknown");
  assert.strictEqual(el.querySelector("[data-post-profit]").getAttribute("data-post-profit-deposit"), "before");
  assert.ok(/15s/.test(c.text(el.querySelector("[data-post-profit]"))));
  for (const dep of [null, undefined, DEP({ amount: null, basis: null, expected_cost: null, label: "deposit not known for this item here" })]) {
    const u = mount(c, c.postTicket(ITEM({ post_price: PP({ deposit: dep }) })));
    const row = u.querySelector("[data-post-deposit]");
    assert.strictEqual(row.getAttribute("data-post-deposit"), "unknown");
    assert.ok(/unknown, not included/.test(c.text(row)) && !/\b0c\b/.test(c.text(row)), c.text(row));
    assert.ok(!u.querySelector("[data-post-deposit-cost]"));
  }
});

test("Post: an estimated deposit is tagged as an estimate; revenue (cost unknown) is after the expected deposit cost", () => {
  const c = app();
  const pp = PP({ cost_known: false, best: BEST({ profit: null, per_day: null, revenue_after_deposit: 2760 }), deposit: DEP({ basis: "estimate", label: "estimated (formula fitted to 12 of your deposits)" }) });
  const el = mount(c, c.postTicket(ITEM({ post_price: pp })));
  const d = el.querySelector("[data-post-deposit]");
  assert.ok(d.getAttribute("data-post-deposit") === "estimate" && /estimate/.test(c.text(d)) && d.querySelector(".tag-est"));
  assert.ok(/27s 60c/.test(c.text(el.querySelector("[data-post-revenue]"))));
});

test("Best price to post card: the same after-deposit figures and a Deposit figure with its basis", () => {
  const c = app();
  const card = mount(c, c.postPriceCard(PP({ best: BEST({ profit_after_deposit: 1438, per_day_after_deposit: 599 }), deposit: DEP() }), null));
  const t = c.text(card);
  assert.ok(/14s 38c/.test(t) && /5s 99c/.test(t) && /21c/.test(t) && /learned in game/.test(t), t);
  const none = mount(c, c.postPriceCard(PP(), null));
  assert.ok(/15s/.test(c.text(none)) && /6s 25c/.test(c.text(none)) && /Deposit/.test(c.text(none)) && /unknown/.test(c.text(none)));
});

// ── 3. phones: the key figures stack under the item ─────────────────────────────────────────────────────────
test("Flips: Net profit, ROI, days and trust stack under the item for phones; those columns carry narrow-hide", async () => {
  const c = app();
  const now = Date.now();
  c.on("GET", "/api/meta", () => ({ json: { strategies: { balanced: { description: "x" } } } }));
  c.on("GET", "/api/settings", () => ({ json: {} }));
  c.on("GET", "/api/flip-tracker", () => ({ json: { flips: [] } }));
  c.on("GET", "/api/craft-tracker", () => ({ json: { recipes: [] } }));
  c.on("GET", "/api/flips", () => ({ json: { evaluated: 1, opportunities: [{ item_key: "9100001", name: "Synthetic Ore", buy_below: 4200, units_available: 20, acquisition_cost: 80000,
    expected_resale_unit: 5600, ah_cut_total: 5600, expected_net_profit: 18500, impact_cost: 0, impact_pct: 0, deposit_risk: null, roi: 0.21, est_days_to_sell: 2.5, risk: "medium",
    liquidity: "good", confidence: 0.86, observed_at: now - 30 * 3600e3, basis: "live", flags: ["stale"], explanation: ["x"], assumptions: ["x"] }],
    fees: { rate: 0.05, cut_rate: { faction: 0.05 } }, skipped: {} } }));
  const page = mount(c, await c.run("routes.flips.fn")());
  await c.flush(80);
  const tbl = page.querySelector("table");
  assert.ok(tbl, c.text(page));
  const nf = tbl.querySelector("tbody [data-narrow-figures]");
  assert.ok(nf && nf.classList.contains("narrow-only") && nf.getAttribute("data-csv") === "", "the stack is phone-only and not in the CSV");
  assert.ok(/Net profit 1g 85s/.test(c.text(nf)) && /ROI 21%/.test(c.text(nf)) && /2\.5 d/.test(c.text(nf)), c.text(nf));
  const badge = nf.querySelector(".trust");
  assert.ok(badge && badge.classList.contains("t-capped") && /High/.test(c.text(badge)) && /stale/.test(c.text(badge)), "the stale High badge is there, capped");
  for (const k of ["_trust", "expected_net_profit", "roi", "est_days_to_sell"]) assert.ok(tbl.querySelector(`th[data-key="${k}"]`).classList.contains("narrow-hide"), k);
  assert.ok(!tbl.querySelector('th[data-key="buy_below"]').classList.contains("narrow-hide"), "Buy ≤ stays");
});

test("Shuffles: the route and professions stack under the main input below 1024 px; figures and trust stack for phones", async () => {
  const c = app();
  c.run("state.chars = []");
  const SH = { start_item: 9000003, buy: { value: 843, kind: "ah" }, route: { kind: "sell", item: 9000004, price: 1000, value: 950, basis: "live" }, professions: ["Alchemy"], steps: 1,
    profit_per_run: 600, profit_per_unit: 600, roi: 0.5, demand: { level: "low", inputs_per_day: 3 }, sells: [], crafts: [], buys: [], conf: 0.5, age: 60 };
  c.on("GET", "/api/shuffles", () => ({ json: { names: { 9000003: "Sample Vial", 9000004: "Sample Potion" }, shuffles: [SH], notes: [], recipes_known: 1, starts_considered: 1, enchanters: [], disenchant_bands: 0, cut_rate: 0.05 } }));
  const page = mount(c, await c.run("routes.shuffles.fn")(""));
  await c.flush(60);
  const wrap = page.querySelector(".table-wrap.shuf-table");
  assert.ok(wrap, "the shuffles table carries its class");
  const stack = wrap.querySelector("tbody [data-shuffle-stack]");
  assert.ok(stack && /Sample Potion/.test(c.text(stack)) && /Needs Alchemy/.test(c.text(stack)) && stack.getAttribute("data-csv") === "");
  for (const k of ["route", "professions"]) assert.ok(wrap.querySelector(`th[data-key="${k}"]`).classList.contains("shuf-wide"), k);
  const nf = wrap.querySelector("tbody [data-narrow-figures]");
  assert.ok(nf && /Profit \/ run 6s/.test(c.text(nf)) && /ROI 50%/.test(c.text(nf)) && /Profit \/ 100 6g/.test(c.text(nf)) && nf.querySelector(".trust"), c.text(nf));
  for (const k of ["_trust", "buy", "profit_per_run", "roi", "batch"]) assert.ok(wrap.querySelector(`th[data-key="${k}"]`).classList.contains("narrow-hide"), k);
});

test("Desk 'Not recommended': expected profit and spend stack under the trade for phones; the table wraps", () => {
  const c = app();
  const view = c.bestActionsView({ actions: [], eligible: 0, unranked: [], needs_recipe: [], score_unit: "copper a day", capital: { copper: null }, prefs: {}, notes: [],
    ineligible: [{ id: "flip:1:a>a", kind: "flip", label: "Flip", page: "flips", item_key: "1", name: "Sample Ore", profit: 9000, cost: 20000, reasons: ["fresh: prices are stale"], failed: ["fresh"] }] });
  const box = mount(c, c.document.createElement("div"));
  box.append(...[].concat(view).filter(Boolean));
  const wrap = box.querySelector(".table-wrap.left-out");
  assert.ok(wrap);
  const nf = wrap.querySelector("tbody [data-narrow-figures]");
  assert.ok(nf && /Expected 90s/.test(c.text(nf)) && /Spend 2g/.test(c.text(nf)), c.text(nf));
  for (const k of ["profit", "cost"]) assert.ok(wrap.querySelector(`th[data-key="${k}"]`).classList.contains("narrow-hide"), k);
});

// ── 4. Scanner flag chips in words ─────────────────────────────────────────────────────────────────────────
test("flags(): the chip says the word; the code stays in the tooltip, data-flag and the CSV; unknown codes unchanged", () => {
  const c = app();
  const box = mount(c, c.document.createElement("div"));
  box.append(...c.flags([{ code: "thin_market", severity: "warn", detail: "only 3 units in 2 listings" }, "price_spike", { code: "new_code_x", severity: "info" }]));
  const [a, b, x] = box.querySelectorAll(".flag");
  assert.strictEqual(c.text(a), "thin market");
  assert.ok(/Only 3 units in 2 listings/.test(a.getAttribute("title")) && /\(thin_market\)/.test(a.getAttribute("title")));
  assert.ok(a.getAttribute("data-flag") === "thin_market" && a.getAttribute("data-csv") === "thin_market" && a.classList.contains("sev-warn"));
  assert.ok(c.text(b) === "price spike" && /price_spike/.test(b.getAttribute("title")));
  assert.strictEqual(c.text(x), "new_code_x");
  assert.strictEqual(c.csvText(a), "thin_market");
});

// ── 5. restock basis in the full money format ─────────────────────────────────────────────────────────────
test("restockEntry: the basis says full money ('6s 7c'), never the short '6.1s'", () => {
  const c = app();
  const r = c.restockEntry(ITEM(), 1, 1, "forever.us.pvp.horde", "x");
  assert.strictEqual(r.entry.max, 607);                       // ceil(640 x 0.95) - 1
  assert.ok(/at most 6s 7c each/.test(r.basis) && /quote 6s 40c/.test(r.basis) && !/\d\.\ds/.test(r.basis), r.basis);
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
