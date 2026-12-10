// Overhaul slices 2 and 3 (docs/USER_GUIDE.md, "Item page" and "Tables"): the item page as one instrument (quote
// header, order ticket with Buy and Post, chart, depth; Tab order quote -> ticket -> chart -> depth), the Scanner side
// panel's compact quote, table column priority (CSS classes, the picker, the CSV), short money (sign kept, never
// zero for a non-zero amount, the exact amount in the tooltip, the accessible name and the CSV), the why chips and the
// flags every row shares said once. Synthetic payloads (invented numbers). Usage: node tools/web_test/test_overhaul2.js
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const mount = (c, el) => { c.document.body.append(el); return el; };
const app = () => { const c = loadApp(); c.run("state.market = 'forever.us.pvp.horde'"); return c; };
const btn = (c, el, re) => el.querySelectorAll("button").find((b) => re.test(c.text(b)));
function csvOf(c, el) {
  let out = null;
  c.Blob = function (parts) { out = parts.join(""); };
  c.URL = { createObjectURL: () => "blob:x" };
  btn(c, el, /Export CSV/).click();
  return out;
}

const ITEM = (over = {}) => ({
  analysis: { name: "Test Ore", live: true, market_value: 855, hist_median_30d: 896, hist_avg_30d: 900, current_min: 635, current_median: 664, observed_at: Date.now() - 600000,
    source: "blizzard_api", days_of_history: 27, listings: 12, units: 140, trends: { "7d": -0.1, "14d": 0.02, "30d": 0.05, "60d": null }, volatility_30d: 0.079, deviation_from_avg: null,
    confidence: 0.81, flags: [], demand: { units_per_day: 13.9, lo80: 10, hi80: 18, label: "rough", method: "lifecycle_v2", caveat: "" }, last_value: null },
  meta: { quality: 2 }, signal: { signal: "WATCH", rule: "r", explanation: "Not enough current or historical data to act on.", confidence: 0.4 },
  buy_quote: { value: 855, label: "live", confidence: 0.5 }, sell_quote: { value: 1000, label: "live", confidence: 0.5 },
  history: [], listings: [{ unit: 635, quantity: 10, listings: 1 }, { unit: 700, quantity: 20, listings: 2 }],
  snapshots: [{ observed_at: Date.now() - 600000, source: "blizzard_api", rows: 12, units: 140, min_unit: 635 }],
  houses: [{ market_id: "forever.us.pvp.horde", here: true, cut_rate: 0.05 }], weekdays: null, depth: null, forecast: null, post_price: null, your_sales: null, ...over });
const PP = (over = {}) => ({ best: { price: 990, units_ahead: 30, days: 2.4, profit: null, per_day: null, revenue: 2822, revenue_per_day: 1176, ok: true },
  candidates: [], days_basis: "fixed_queue", caveats: [{ code: "cost_unknown", text: "your cost is unknown" }], cost_known: false, units: 3, ...over });

async function itemPage(c, payload) {
  c.on("GET", "/api/items/9000001", () => ({ json: payload }));
  c.on("GET", /\/api\/items\/9000001\/(signals|hours|candles)/, () => ({ json: {} }));
  const page = mount(c, await c.run("routes.item.fn")("9000001"));
  await c.flush(40);
  return page;
}

// ── slice 2: the item page as one instrument ─────────────────────────────────
test("item: the quote header has the item, quality, house, last price with its 7d change and age, the ask, the sell quote, the median and the confidence", async () => {
  const c = app();
  const page = await itemPage(c, ITEM());
  const q = page.querySelector("[data-item-quote]");
  assert.ok(q && q === page.firstChild, "the quote comes first");
  const t = c.text(q);
  for (const w of ["Test Ore", "Uncommon", "Market value", "8s 55c", "7d", "-10.0%", "min ago", "Ask", "6s 35c", "10 at it · 30 listed", "Sell quote", "10s", "30-day median", "8s 96c", "27 days of history", "Confidence", "High"])
    assert.ok(t.includes(w), `${w} in ${t}`);
  assert.ok(q.querySelector("[data-quote-conf] .trust"), "the confidence is the trust badge");
  assert.ok(q.querySelector("[data-item-verdict]") && /Watch/.test(c.text(q.querySelector(".q-actions"))), "the verdict and the actions sit in the quote");
});

test("item: a stale scan reads 'Last seen', the badge keeps its word capped at amber with a stale marker, and the ask says how old its scan is", async () => {
  const c = app();
  const page = await itemPage(c, ITEM({ analysis: { ...ITEM().analysis, live: false, market_value: null, last_value: 840, observed_at: Date.now() - 3 * 86400000 } }));
  const q = page.querySelector("[data-item-quote]");
  assert.ok(/Last seen/.test(c.text(q)) && /8s 40c/.test(c.text(q)) && !/Market value/.test(c.text(q.querySelector(".q-last"))));
  const conf = q.querySelector("[data-quote-conf] .trust");
  assert.ok(/^(High|Medium|Low)$/.test(c.text(conf.querySelector(".t-conf"))) && conf.querySelector(".t-flag-stale"), c.text(conf));
  assert.ok(c.text(conf.querySelector(".t-conf")) === "Low" || conf.classList.contains("t-capped"), "never a level colour above amber");
  assert.ok(/scan 3 d ago/.test(c.text(q.querySelector("[data-quote-ask]"))) && q.querySelector("[data-quote-ask]").classList.contains("stale"));
  assert.ok(q.classList.contains("is-stale"));
});

test("item: DOM (Tab) order is quote, ticket, chart, depth; the ticket has Buy and Post tabs", async () => {
  const c = app();
  const page = await itemPage(c, ITEM());
  const main = page.querySelector(".item-main");
  const order = main.childNodes.map((e) => ["item-ticket", "item-chart", "item-depth"].find((k) => e.classList.contains(k)));
  assert.deepStrictEqual(JSON.parse(JSON.stringify(order)), ["item-ticket", "item-chart", "item-depth"]);
  assert.ok(page.childNodes.indexOf(page.querySelector("[data-item-quote]")) < page.childNodes.indexOf(main));
  const tabs = main.querySelector(".item-ticket").querySelectorAll("[role=tab]").map((b) => c.text(b));
  assert.deepStrictEqual(JSON.parse(JSON.stringify(tabs)), ["Buy", "Post"]);
  const ctabs = main.querySelector(".item-chart").querySelectorAll("[role=tab]").map((b) => c.text(b));
  assert.deepStrictEqual(JSON.parse(JSON.stringify(ctabs)), ["Daily", "Hourly candles"]);
});

test("item ticket, Buy: the cost walks the real listings and the profit is the buy plan's (no second calculation)", async () => {
  const c = app();
  const page = await itemPage(c, ITEM());
  const plan = page.querySelector(".item-ticket .buy-plan");
  const [qty, lim] = plan.querySelectorAll("input");
  qty.value = "15"; lim.value = "7s"; qty.dispatchEvent(new c.Event("input"));
  // 10 at 6s 35c + 5 at 7s = 6350 + 3500 = 9850 copper
  assert.ok(/98s 50c/.test(c.text(plan.querySelector("[data-buy-cost]"))) && /15 units/.test(c.text(plan.querySelector("[data-buy-cost]"))), c.text(plan.querySelector("[data-buy-cost]")));
  const lad = c.depthLadder(ITEM().listings, 700, 15);
  const p = c.buyPlanProfit({ qty: 15, limit: 700, sell: 1000, cut: 0.05, ladder: lad });
  assert.strictEqual(p.profit, Math.round(15 * 950 - 9850));
  assert.ok(c.text(plan.querySelector("[data-buy-profit]")).includes(c.text(c.pnl(p.profit))), c.text(plan.querySelector("[data-buy-profit]")));
  assert.ok(btn(c, plan, /Add to cart/), "Add to cart is on the ticket");
});

test("item ticket, Buy: nothing at or under the limit says so; never 0", async () => {
  const c = app();
  const page = await itemPage(c, ITEM());
  const plan = page.querySelector(".item-ticket .buy-plan");
  const [qty, lim] = plan.querySelectorAll("input");
  qty.value = "5"; lim.value = "1s"; qty.dispatchEvent(new c.Event("input"));
  assert.ok(/nothing fills/.test(c.text(plan.querySelector("[data-buy-cost]"))));
  assert.ok(!/\b0c\b/.test(c.text(plan.querySelector("[data-buy-cost]")) + c.text(plan.querySelector("[data-buy-profit]"))));
});

test("item ticket, Post: revenue (not profit) when the cost is unknown, deposit unknown, days with their basis, and 'post in game' (the web cannot post)", () => {
  const c = app();
  const el = mount(c, c.postTicket(ITEM({ post_price: PP() }), { showPlan: () => {} }));
  const t = c.text(el);
  assert.ok(/Revenue \(not profit\)/.test(t) && /28s 22c/.test(t) && !el.querySelector("[data-post-profit]"), t);
  assert.ok(/Post at/.test(t) && /9s 90c/.test(t) && /3$/.test(c.text(el.querySelector("[data-post-qty]"))));
  assert.strictEqual(el.querySelector("[data-post-deposit]").getAttribute("data-post-deposit"), "unknown");
  assert.ok(/2\.4 d/.test(c.text(el.querySelector("[data-post-days]"))) && el.querySelector("[data-days-basis=fixed_queue]"));
  assert.ok(el.querySelector("[data-cost-unknown]"));
  assert.ok(/Post in game: this page cannot post/.test(c.text(el.querySelector("[data-post-in-game]"))) && /Post next/.test(t));
  assert.ok(!el.querySelectorAll("button").some((b) => /^Post$/.test(c.text(b).trim())), "no button pretends to post");
  assert.ok(el.querySelector("[data-show-post-plan]"), "the post plan is offered");
});

test("item ticket, Post: a known cost shows profit; a losing best price is said as a loss", () => {
  const c = app();
  const ok = mount(c, c.postTicket(ITEM({ post_price: PP({ cost_known: true, caveats: [], best: { ...PP().best, profit: 1500, per_day: 600 } }) })));
  assert.ok(/Profit/.test(c.text(ok.querySelector("[data-post-profit]"))) && /\+15s/.test(c.text(ok)) && !ok.querySelector("[data-post-revenue]"));
  const bad = mount(c, c.postTicket(ITEM({ post_price: PP({ cost_known: true, caveats: [{ code: "no_profitable_price" }], best: { ...PP().best, profit: -200, per_day: -80 } }) })));
  assert.ok(bad.querySelector("[data-post-loses]") && /Least loss at/.test(c.text(bad)) && /Loss/.test(c.text(bad.querySelector("[data-post-profit]"))));
  const none = mount(c, c.postTicket(ITEM()));
  assert.ok(/No post suggestion/.test(c.text(none)) && none.querySelector("[data-post-in-game]"));
});

test("item: 'Show the post plan' opens the sales section at the post price card", async () => {
  const c = app();
  const page = await itemPage(c, ITEM({ post_price: PP() }));
  const sec = page.querySelector("details[data-sec=sales]");
  assert.ok(!sec.hasAttribute("open"));
  const tab = page.querySelector(".item-ticket").querySelectorAll("[role=tab]").find((b) => c.text(b) === "Post");
  tab.click(); await c.flush(10);
  page.querySelector("[data-show-post-plan]").click();
  assert.ok(sec.hasAttribute("open") && sec.querySelector("[data-post-card]"));
});

test("side panel: the compact quote (no name row, no actions) before the depth and the buy plan", async () => {
  const c = app();
  c.on("GET", "/api/items/9000001", () => ({ json: ITEM() }));
  const el = mount(c, c.itemSidePanel("9000001", () => {}));
  await c.flush(40);
  const q = el.querySelector("[data-item-quote]");
  assert.ok(q && q.classList.contains("compact") && !q.querySelector(".q-id") && !q.querySelector(".q-actions"));
  assert.ok(/Ask/.test(c.text(q)) && /30-day median/.test(c.text(q)));
});

// ── slice 3: dense tables ────────────────────────────────────────────────────
const COLS = [{ key: "name", label: "Item" }, { key: "a", label: "Always", num: true }, { key: "b", label: "Wide only", num: true, prio: 2 }, { key: "p", label: "Not on phones", num: true, prio: 3 }];
const ROWS = [{ name: "x", a: 1, b: 2, p: 3 }, { name: "y", a: 4, b: 5, p: 6 }];

test("column priority: prio 2 and 3 carry their CSS classes, prio 1 none; the picker comes on; the CSV keeps every column", () => {
  const c = app();
  const el = mount(c, c.table(COLS, ROWS, { id: "prio-test" }));
  const th = (k) => el.querySelector(`th[data-key="${k}"]`);
  assert.ok(!th("a").classList.contains("col-lt1024") && !th("a").classList.contains("col-lt760"));
  assert.ok(th("b").classList.contains("col-lt1024") && th("p").classList.contains("col-lt760"));
  assert.strictEqual(el.querySelectorAll("td.col-lt1024").length, 2);
  assert.ok(el.querySelector(".col-btn"), "a table with priorities gets the Columns picker");
  const csv = csvOf(c, el);
  assert.ok(/^Item,Always,Wide only,Not on phones\n/.test(csv), csv);
});

test("column priority: at a narrow width the picker shows a hidden column unticked; ticking it shows it at every width (kept)", () => {
  const c = app();
  c.matchMedia = (q) => ({ matches: q === "(max-width: 1023px)" });
  const el = mount(c, c.table(COLS, ROWS, { id: "prio-pick" }));
  el.querySelector(".col-btn").click();
  const box = el.querySelectorAll(".col-pop label").find((l) => /Wide only/.test(c.text(l))).querySelector("input");
  assert.strictEqual(box.checked, false, "hidden by the width: unticked");
  box.checked = true; box.dispatchEvent(new c.Event("change"));
  assert.ok(!el.querySelector('th[data-key="b"]').classList.contains("col-lt1024"), "forced on: no priority class");
  assert.deepStrictEqual(JSON.parse(JSON.stringify(c.run("store.get('colsOn.prio-pick', [])"))), ["b"]);
  const again = mount(c, c.table(COLS, ROWS, { id: "prio-pick" }));
  assert.ok(!again.querySelector('th[data-key="b"]').classList.contains("col-lt1024"), "remembered");
});

test("sort memory: a table without an id keeps its sort under a key of its own, not a key shared by every table", () => {
  const c = app();
  const el = mount(c, c.table(COLS, ROWS, {}));
  el.querySelector('th[data-key="a"]').click();
  assert.ok(c.run("store.get('sort.auto.name,a,b,p', null)"), "kept under its column keys");
  assert.strictEqual(c.run("store.get('sort.t', null)"), null);
});

test("short money: sign kept, never zero for a non-zero amount, exact amount in the tooltip, accessible name and CSV", () => {
  const c = app();
  const cases = [[12345678, "1.2k g"], [-12345678, "−1.2k g"], [-40, "−40c"], [40, "40c"], [4550, "45s"], [-450, "−4s 50c"], [123456, "12g 34s"], [5000000, "500g"],
    [123456789, "12k g"], [99999, "9g 99s"], [-1, "−1c"], [0, "0c"], [99990000, "10.0k g"], [99995000, "10k g"]];
  for (const [cu, want] of cases) assert.strictEqual(c.moneyShort(cu), want, `${cu}`);
  const el = c.money(-12345678, { compact: true });
  assert.strictEqual(el.getAttribute("title"), "−1,234g 56s 78c");
  assert.strictEqual(el.getAttribute("data-csv"), "−1,234g 56s 78c");
  assert.strictEqual(el.dataset.copper, "-12345678");
  assert.ok(el.querySelector(".sr-only") && c.text(el.querySelector(".sr-only")) === "−1,234g 56s 78c", "the exact amount is spoken");
  assert.strictEqual(el.firstChild.getAttribute("aria-hidden"), "true");
  // in a table the CSV writes the exact gold value
  const t = mount(c, c.table([{ key: "v", label: "Profit", num: true, render: (r) => c.money(r.v, { compact: true }) }], [{ v: -12345678 }, { v: 40 }], { id: "mc" }));
  assert.ok(/^Profit \(gold\)\n-1234\.5678\n0\.004$/.test(csvOf(c, t)), csvOf(c, t));
  assert.strictEqual(c.text(c.money(null, { compact: true })), "n/a", "no value stays n/a, never 0");
});

test("why chips: one pattern, short text, the full reason on hover and focus, its accessible name", () => {
  const c = app();
  const chip = c.whyChip("provisional", "Under the strategy's usual days of history.", "warn");
  assert.ok(chip.classList.contains("why-chip") && chip.classList.contains("warn") && chip.getAttribute("tabindex") === "0");
  assert.strictEqual(chip.getAttribute("data-tip"), "Under the strategy's usual days of history.");
  assert.ok(/^provisional\. Under/.test(chip.getAttribute("aria-label")));
  const pc = c.priceChecks([{ level: "block", detail: "the price is far above its median" }]);
  assert.ok(pc.classList.contains("why-chip") && pc.classList.contains("bad") && /far above/.test(pc.getAttribute("data-tip")));
  const plain = c.whyChip("medium", "Demand text", "");
  assert.ok(!plain.classList.contains("info"), "never the info dot's class");
});

test("shared flags: a flag every trust row carries is said once above the table; each row keeps it in its name and CSV", () => {
  const c = app();
  const rows = [{ name: "a", conf: 0.8, age: 3 * 86400, flags: ["stale"] }, { name: "b", conf: 0.5, age: 3 * 86400, flags: ["stale", "diverging"] }];
  const el = mount(c, c.table([{ key: "name", label: "Item" }], rows, { id: "shared", trust: true }));
  const note = el.querySelector("[data-shared-flags]");
  assert.ok(note && /Every row: stale/.test(c.text(note)));
  assert.strictEqual(el.querySelectorAll("tbody .t-flag-stale").length, 0, "not repeated on each row");
  assert.strictEqual(el.querySelectorAll("tbody .t-flag-diverging").length, 1, "a flag only one row has stays on it");
  assert.ok(el.querySelectorAll("tbody .trust").every((b) => /stale/.test(b.getAttribute("aria-label")) && /stale/.test(b.getAttribute("data-csv"))));
  const one = mount(c, c.table([{ key: "name", label: "Item" }], [rows[0], { name: "c", conf: 0.8, age: 60, flags: [] }], { id: "notshared", trust: true }));
  assert.ok(!one.querySelector("[data-shared-flags]"));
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
