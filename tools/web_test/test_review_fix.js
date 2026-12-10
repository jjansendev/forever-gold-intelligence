// Independent UI review fixes (0.24.x): the Desk board's column priorities and phone stacking (H2), stale money
// greyed in every unit (M2), the quote header's stale sell quote (M3), the order ticket's default buy limit and when
// Add to cart is the suggested action (M4), short money coloured by unit (M6) and the depth ladder's limit in the
// standard money format (L6). Synthetic payloads (invented numbers). Usage: node tools/web_test/test_review_fix.js
"use strict";
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const mount = (c, el) => { c.document.body.append(el); return el; };
const app = () => { const c = loadApp(); c.run("state.market = 'forever.us.pvp.horde'"); return c; };
const btn = (c, el, re) => el.querySelectorAll("button").find((b) => re.test(c.text(b)));
const CSS = fs.readFileSync(path.join(__dirname, "../../web/app.css"), "utf8");
const NOW = Date.now();

const ITEM = (over = {}) => ({
  analysis: { name: "Test Ore", live: true, market_value: 855, hist_median_30d: 896, hist_avg_30d: 900, current_min: 635, current_median: 664, observed_at: NOW - 600000,
    source: "blizzard_api", days_of_history: 27, listings: 12, units: 140, trends: { "7d": -0.1, "14d": 0.02, "30d": 0.05, "60d": null }, volatility_30d: 0.079, deviation_from_avg: null,
    confidence: 0.81, flags: [], demand: { units_per_day: 13.9, lo80: 10, hi80: 18, label: "rough", method: "lifecycle_v2", caveat: "" }, last_value: null },
  meta: { quality: 2 }, signal: { signal: "WATCH", rule: "r", explanation: "Not enough data.", confidence: 0.4 },
  buy_quote: { value: 855, label: "live", basis: "live", confidence: 0.5 }, sell_quote: { value: 1000, label: "live", basis: "live", confidence: 0.5 },
  history: [], listings: [{ unit: 635, quantity: 10, listings: 1 }, { unit: 700, quantity: 20, listings: 2 }],
  snapshots: [], houses: [{ market_id: "forever.us.pvp.horde", here: true, cut_rate: 0.05 }], weekdays: null, depth: null, forecast: null, post_price: null, your_sales: null, ...over });

// ── H2: the Desk board ────────────────────────────────────────────────────────
test("H2 board: Profit and Worst likely are wide-screen columns, Days hides on phones; Gold/day and Trust stack under the item on a phone", async () => {
  const c = app();
  const row = { id: "flip:1:h>h", kind: "flip", label: "Flip", page: "flipping", item_key: "1", name: "Sample Ore", plan: "buy 5",
    gpd: 2522, profit: 2416, p10: -300, days: 1.5, cost: 3300, gpd_k: 760, conf: 0.8, conf_effective: 0.8, stale: false, cart: null };
  c.on("GET", "/api/opportunities", () => ({ json: { rows: [row], labels: { flip: "Flip" }, counts: { flip: 1 }, total: 1, measure: "gold per day", notes: [], built_at: NOW } }));
  c.on("GET", "/api/track-record", () => ({ json: { strategies: [], notes: [], min_resolved: 10 } }));
  const board = mount(c, (await c.opportunitiesParts()).board);
  const heads = board.querySelectorAll("thead th");
  const th = (re) => heads.find((x) => re.test(c.text(x)));
  for (const re of [/^Profit/, /^Worst likely/]) assert.ok(th(re).classList.contains("col-lt1024"), "wide screens only: " + re);
  assert.ok(th(/^Days/).classList.contains("col-lt760"), "Days hides below 760 px");
  for (const re of [/^Gold\/day/, /^Trust/, /^Strategy/]) {
    const h = th(re);
    assert.ok(!h.classList.contains("col-lt1024") && !h.classList.contains("col-lt760") && h.classList.contains("narrow-hide"), "kept until a phone: " + re);
  }
  // on a phone the figures stack under the item (as Best actions does), never in the CSV
  const nf = board.querySelector("tbody [data-narrow-figures]");
  assert.ok(nf && nf.classList.contains("narrow-only") && nf.getAttribute("data-csv") === "", "stacked figures");
  assert.ok(/Gold\/day/.test(c.text(nf)) && nf.querySelector(".money") && nf.querySelector(".trust"), c.text(nf));
  assert.ok(nf.closest(".plan-cell") && !nf.closest("td").classList.contains("narrow-hide"), "the stack lives in the item cell");
  // the board's Trust chip wraps below 1024 px so the sticky action column never covers it
  assert.ok(/@media \(max-width: 1023px\) \{\s*\.opp-board td \.trust \{[^}]*flex-wrap: wrap/.test(CSS));
});

// ── H3: the account strip wraps below about 1180 px ──────────────────────────
test("H3 strip: from 1180 px down the account strip wraps into rows instead of scrolling sideways", () => {
  // 0.24.1: whole rows of four cells (two on a phone), so the 8th cell is never alone on a row at 1024
  assert.ok(/@media \(max-width: 1180px\) \{[^}]*\.desk-strip \{ display: grid; grid-template-columns: repeat\(4, minmax\(0, 1fr\)\); overflow-x: visible; \}/.test(CSS));
  assert.ok(/@media \(max-width: 600px\) \{\s*\.desk-strip \{ grid-template-columns: repeat\(2, minmax\(0, 1fr\)\); \}/.test(CSS));
});

// ── M2: stale money greys every unit ─────────────────────────────────────────
test("M2: a stale or expired row greys the gold, silver, copper and short-money parts of its figures", () => {
  for (const sel of ["tr.t-deemph > td.num .money .s", "tr.t-deemph > td.num .money .c", "tr.t-deemph > td.num .money.mc",
    "tr.expired > td.num .money .s", "tr.expired > td.num .money .c", "tr.expired > td.num .money.mc"]) assert.ok(CSS.includes(sel), sel);
});

// ── M3: the quote header's sell quote ────────────────────────────────────────
test("M3: a sell quote not based on the live scan is styled stale and says so; a live one is not", () => {
  const c = app();
  const live = mount(c, c.quoteHeader(ITEM(), "9000001", {}));
  const cell = live.querySelector("[data-quote-bid]");
  assert.ok(!cell.classList.contains("stale") && cell.getAttribute("data-quote-basis") === "live");
  const old = mount(c, c.quoteHeader(ITEM({ sell_quote: { value: 1000, label: "30-day median", basis: "median" } }), "9000001", {}));
  const sc = old.querySelector("[data-quote-bid]");
  assert.ok(sc.classList.contains("stale") && /not live/.test(c.text(sc)) && /30-day median/.test(c.text(sc)), c.text(sc));
});

// ── M4: the default buy limit and the Add to cart button ─────────────────────
test("M4: the default limit is the lower of the ask and break-even (the ledger's + Cart rule), with its basis said", () => {
  const c = app();
  // ask 6s 35c, break-even ceil(1000 x 0.95) - 1 = 949: the ask
  let d = c.buyLimitDefault(ITEM());
  assert.ok(d.limit === 635 && d.basis === "ask" && d.be === 949, JSON.stringify(d));
  // the same break-even the ledger's + Cart uses
  assert.strictEqual(c.restockEntry(ITEM(), 1, 1, "forever.us.pvp.horde", "x").entry.max, d.be);
  // ask above break-even: break-even, never the market value (which would pre-fill a loss)
  d = c.buyLimitDefault(ITEM({ listings: [{ unit: 1200, quantity: 3 }] }));
  assert.ok(d.limit === 949 && d.basis === "break_even" && /above it/.test(d.why), JSON.stringify(d));
  // only one known: that one, and why
  d = c.buyLimitDefault(ITEM({ sell_quote: null }));
  assert.ok(d.limit === 635 && d.be === null && /no sell quote/.test(d.why));
  d = c.buyLimitDefault(ITEM({ listings: [] }));
  assert.ok(d.limit === 949 && /nothing is listed/.test(d.why));
  // neither: no number, an explanation
  d = c.buyLimitDefault(ITEM({ listings: [], sell_quote: null }));
  assert.ok(d.limit === null && /Enter your own limit/.test(d.why));
  d = c.buyLimitDefault(ITEM({ listings: [], houses: [{ here: true, cut_rate: null }] }));
  assert.ok(d.limit === null && /cut isn't known/.test(d.why));
});

test("M4 ticket: pre-filled from the default; profit > 0 on a live scan makes Add to cart primary, otherwise plain with the reason beside it", () => {
  const c = app();
  const { plan } = c.buyPlanBlock(ITEM(), "9000001", "Test Ore");
  mount(c, plan);
  const [qty, lim] = plan.querySelectorAll("input");
  assert.strictEqual(lim.value, "6s 35c");
  assert.ok(/Set to the ask/.test(c.text(plan.querySelector("[data-limit-basis]"))));
  const add = btn(c, plan, /Add to cart/), why = plan.querySelector("[data-add-why]");
  assert.ok(add.classList.contains("primary") && c.text(why) === "", "a profitable live plan: primary");
  assert.strictEqual(add.getAttribute("aria-describedby"), why.id);
  assert.ok(qty.value === "10");
  // a limit that loses (every listing above break-even, the limit typed over it): plain, and why
  const { plan: p2 } = c.buyPlanBlock(ITEM({ listings: [{ unit: 990, quantity: 30 }] }), "9000001", "Test Ore");
  mount(c, p2);
  const [q2, l2] = p2.querySelectorAll("input");
  assert.strictEqual(l2.value, "9s 49c", "break-even, not the 9s 90c ask");
  q2.value = "5"; l2.value = "9s 90c"; l2.dispatchEvent(new c.Event("input"));
  const a2 = btn(c, p2, /Add to cart/), w2 = p2.querySelector("[data-add-why]");
  assert.ok(!a2.classList.contains("primary") && w2.getAttribute("data-add-why") === "loss" && /zero or less/.test(c.text(w2)), c.text(w2));
});

test("M4 ticket: stale data is never the primary action; no ask and no break-even leaves the limit empty, said, and not an error", () => {
  const c = app();
  const stale = ITEM({ analysis: { ...ITEM().analysis, live: false, observed_at: NOW - 3 * 86400000 } });
  const { plan } = c.buyPlanBlock(stale, "9000001", "Test Ore");
  mount(c, plan);
  const add = btn(c, plan, /Add to cart/), why = plan.querySelector("[data-add-why]");
  assert.ok(!add.classList.contains("primary") && why.getAttribute("data-add-why") === "stale" && /stale/.test(c.text(why)), c.text(why));
  const { plan: e } = c.buyPlanBlock(ITEM({ listings: [], sell_quote: null }), "9000001", "Test Ore");
  mount(c, e);
  const lim = e.querySelectorAll("input")[1];
  assert.strictEqual(lim.value, "");
  assert.strictEqual(lim.getAttribute("aria-invalid"), "false", "an empty default is not an input error");
  assert.ok(/Enter your own limit/.test(c.text(e.querySelector("[data-limit-basis]"))));
  assert.ok(!btn(c, e, /Add to cart/).classList.contains("primary"));
  assert.ok(!/\b0c\b/.test(c.text(e)), "no number is made up");
});

// ── M8: wide tables fit at 1024 ──────────────────────────────────────────────
test("M8: a prioWide table drops its prio 2 columns below 1180 px (CSS), keeps them in the CSV and the picker", () => {
  const c = app();
  const el = mount(c, c.table([{ key: "name", label: "Recipe" }, { key: "a", label: "Margin", num: true, prio: 2 }, { key: "b", label: "Profit", num: true }],
    [{ name: "x", a: 1, b: 2 }], { id: "m8", prioWide: true, wrapClass: "fit-table" }));
  const wrap = el.querySelector(".table-wrap") || el;
  assert.ok(wrap.classList.contains("prio-1180") && wrap.classList.contains("fit-table"));
  assert.ok(el.querySelector("th.col-lt1024") && btn(c, el, /Columns/), "the prio 2 column is marked; the picker can bring it back");
  assert.ok(/@media \(max-width: 1180px\) \{\s*\.prio-1180 th\.col-lt1024, \.prio-1180 td\.col-lt1024 \{ display: none; \}/.test(CSS));
});

// ── L6 / M6: money formats ───────────────────────────────────────────────────
test("L6: the depth ladder's buy limit line uses the standard money format, not '8.6s'", () => {
  const c = app();
  const el = mount(c, c.ladderView([{ unit: 635, quantity: 10 }, { unit: 900, quantity: 5 }], { limit: 860, qty: 5 }));
  const line = el.querySelector(".ladder-limit");
  assert.ok(line.querySelector(".money") && /8s 60c/.test(c.text(line)) && !/8\.6s/.test(c.text(line)), c.text(line));
});

test("M6: short money colours each unit like the full figure; the exact amount stays the name and CSV", () => {
  const c = app();
  const big = mount(c, c.money(123456, { compact: true }));
  const shown = big.querySelector("[aria-hidden]");
  assert.ok(shown.querySelector(".g") && shown.querySelector(".s") && c.text(shown) === "12g 34s", c.text(shown));
  assert.strictEqual(big.getAttribute("data-csv"), "12g 34s 56c");
  const neg = mount(c, c.money(-40, { compact: true }));
  assert.ok(c.text(neg) === "−40c" && neg.querySelector(".c"), c.text(neg));
  const k = mount(c, c.money(12345678, { compact: true }));
  assert.ok(k.querySelector("[aria-hidden] .g") && /1\.2k g/.test(c.text(k.querySelector("[aria-hidden]"))));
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
