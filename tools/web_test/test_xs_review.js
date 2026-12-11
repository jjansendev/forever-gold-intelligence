// External sales review fixes (0.26.x): H5 (every demand rate marked, bare-array payloads credited from the rows'
// kinds), H6 (advisor answers show the answer's credits), M2 (CSV: a marked rate stays numeric, an External demand
// column, the credits as footer rows), L3 (one external_house chip on the item page). Payloads are SYNTHETIC, in the
// shapes of the routes' answers; web/app.js runs in node on the tiny DOM (dom.js).
// Usage: node tools/web_test/test_xs_review.js
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const M = "forever.us.pvp.horde";
const app = () => { const c = loadApp(); c.run(`state.market = '${M}'`); return c; };
const mount = (c, el) => { c.document.body.append(el); return el; };
const NOW = Date.now();
const UMB = { text: "Data by Umbral Market", url: "https://umbralmarket.com/forever" };
const TSM = { text: "Pricing data from TradeSkillMaster", url: "https://tradeskillmaster.com" };
const btn = (c, el, re) => el.querySelectorAll("button").find((b) => re.test(c.text(b)));
// Export CSV of the table inside `el` (the first one): what the Blob gets
function csvOf(c, el) {
  let out = null;
  c.Blob = function (parts) { out = parts.join(""); };
  c.URL = { createObjectURL: () => "blob:x" };
  btn(c, el, /Export CSV/).click();
  return out;
}
const creditLinks = (el) => el.querySelectorAll("[data-credits] a").map((a) => [a.textContent, a.getAttribute("href")]);

// /api/items rows: a bare list, no top-level credits
const itemRow = (over) => ({ item_key: "2589", name: "Linen Cloth", quality: 1, current: 120, avg_30d: 110, buy20_avg: 125, trend_7d: 0.02, units: 400,
  demand_per_day: 2.5, profit_potential: "low", confidence: 0.8, observed_at: NOW - 600000, live: true, flags: [], ...over });
function scannerStubs(c, rows, status) {
  c.on("GET", /^\/api\/items\?/, () => ({ json: rows }));
  c.on("GET", "/api/deals", () => ({ json: { deals: [] } }));
  c.on("GET", /^\/api\/overview/, () => ({ json: { movers: [] } }));
  if (status) c.on("GET", "/api/external-sales/status", () => status);
}
async function scanner(c) { const p = mount(c, await c.run("routes").auction.fn()); await c.flush(60); return p; }

test("xsCreditsForRows: house / prior -> both credits, flag -> TSM's only, none -> nothing; nested markers count", () => {
  const c = app();
  const f = (rows) => JSON.parse(JSON.stringify(c.xsCreditsForRows(rows)));
  assert.deepStrictEqual(f([{ demand_external: "house" }]), [UMB, TSM]);
  assert.deepStrictEqual(f([{ demand_external: "prior" }, {}]), [UMB, TSM]);
  assert.deepStrictEqual(f([{ demand_external: "flag" }]), [TSM]);
  assert.deepStrictEqual(f([{ demand_external: "flag" }, { demand_external: "house" }]), [UMB, TSM]);
  assert.deepStrictEqual(f([{}, { demand_external: null }, { demand_external: "nonsense" }]), []);
  assert.deepStrictEqual(f([{ sell_demand: { demand_external: "flag" } }]), [TSM], "a Neutral ⇄ Faction marker");
  assert.deepStrictEqual(f([{ sells: [{ demand_external: "prior" }] }]), [UMB, TSM], "a shuffle's sell line");
  assert.deepStrictEqual(f(null), []);
});

test("xsCreditsForRows reads the texts and links from the status payload's credits table once loaded", async () => {
  const c = app();
  const U2 = { text: "Data by Umbral Market (status)", url: "https://umbralmarket.com/forever?x=1" };
  c.on("GET", "/api/external-sales/status", () => ({ json: { credits: { umbral: U2, tsm: TSM }, sources: {} } }));
  await c.xsLoadCreditTable();
  assert.deepStrictEqual(JSON.parse(JSON.stringify(c.xsCreditsForRows([{ demand_external: "house" }]))), [U2, TSM]);
  // a non-https link in the table is ignored for that source (the constant stays); the old per-source `credit` is not read
  const c2 = app();
  c2.on("GET", "/api/external-sales/status", () => ({ json: { credits: { umbral: { text: "x", url: "http://bad" }, tsm: TSM }, sources: { umbral: { credit: { text: "old", url: "https://old.example" } } } } }));
  await c2.xsLoadCreditTable();
  assert.deepStrictEqual(JSON.parse(JSON.stringify(c2.xsCreditsForRows([{ demand_external: "house" }]))), [UMB, TSM]);
});

test("H5 Market Scanner: a demand_external row's Sells/day carries the ext mark; the credits once under the table", async () => {
  const c = app();
  scannerStubs(c, [itemRow({ demand_external: "house", demand_method: "external_house" }), itemRow({ item_key: "2592", name: "Wool Cloth", demand_per_day: 7 })],
    { status: 500, json: { error: "x" } });
  const p = await scanner(c);
  const marks = p.querySelectorAll("[data-xs-mark=house]");
  assert.strictEqual(marks.length, 1, "one mark, on the external row");
  assert.strictEqual(marks[0].textContent, "ext");
  assert.ok(/^ext: /.test(marks[0].getAttribute("aria-label")) && marks[0].getAttribute("title").length > 20);
  const rate = marks[0].parentNode;
  assert.ok(/^2\.5/.test(c.text(rate)), c.text(rate));
  assert.strictEqual(p.querySelectorAll("[data-credits]").length, 1, "credits once");
  assert.deepStrictEqual(creditLinks(p), [[UMB.text, UMB.url], [TSM.text, TSM.url]]);
  assert.ok(p.querySelectorAll("[data-credits] a").every((a) => a.getAttribute("target") === "_blank" && /noopener/.test(a.getAttribute("rel"))));
});

test("H5 Market Scanner: a flag row credits TSM only; no external row, no credit and no mark; unknown stays n/a", async () => {
  const c = app();
  scannerStubs(c, [itemRow({ demand_external: "flag", demand_method: "lifecycle_v2" })], { status: 404, json: {} });
  const p = await scanner(c);
  assert.strictEqual(p.querySelectorAll("[data-xs-mark=flag]").length, 1);
  assert.deepStrictEqual(creditLinks(p), [[TSM.text, TSM.url]]);
  const c2 = app();
  scannerStubs(c2, [itemRow(), itemRow({ item_key: "2", demand_per_day: null })]);
  const p2 = await scanner(c2);
  assert.strictEqual(p2.querySelectorAll("[data-xs-mark]").length, 0);
  assert.strictEqual(p2.querySelectorAll("[data-credits]").length, 0);
  const none = p2.querySelectorAll("span").filter((x) => x.getAttribute("title") === "No sales estimate");
  assert.ok(none.length === 1 && c2.text(none[0]) === "n/a", "no estimate reads n/a, never 0");
  assert.ok(!c2.requests.some((r) => /external-sales\/status/.test(r.url)), "no status request without an external row");
});

test("H5 Market Scanner: the credits use the status payload's texts once they arrive", async () => {
  const c = app();
  const U2 = { text: "Data by Umbral Market", url: "https://umbralmarket.com/forever/" };
  // exactly the status payload's keys: `credits` {umbral, tsm} and `credits_table` {sources, by_kind}
  scannerStubs(c, [itemRow({ demand_external: "prior" })], { json: { credits: { umbral: U2, tsm: TSM },
    credits_table: { sources: { umbral: U2, tsm: TSM }, by_kind: { house: [U2, TSM], prior: [U2, TSM], flag_house: [U2, TSM], flag: [TSM] } } } });
  const p = await scanner(c);
  assert.deepStrictEqual(creditLinks(p), [[U2.text, U2.url], [TSM.text, TSM.url]]);
});

test("M2 CSV (scanner): a marked rate exports as a number, an External demand column, the credits as footer rows", async () => {
  const c = app();
  scannerStubs(c, [itemRow({ demand_external: "house" }), itemRow({ item_key: "2592", name: "Wool Cloth", demand_per_day: 7 })], { status: 404, json: {} });
  const p = await scanner(c);
  const lines = csvOf(c, p).split("\n");
  const head = lines[0].split(",");
  const iRate = head.indexOf("Sells/day"), iExt = head.indexOf("External demand");
  assert.ok(iRate >= 0 && iExt === head.length - 1, lines[0]);
  const linen = lines.find((l) => /^Linen Cloth,/.test(l)).split(","), wool = lines.find((l) => /^Wool Cloth,/.test(l)).split(",");
  assert.strictEqual(linen[iRate], "2.5", "not 2.5ext");
  assert.strictEqual(linen[iExt], "house: TSM's figure used");
  assert.strictEqual(wool[iRate], "7"); assert.strictEqual(wool[iExt], "");
  const foot = lines.slice(lines.indexOf("") + 1);
  assert.deepStrictEqual(foot, [`Credit,${UMB.text},${UMB.url}`, `Credit,${TSM.text},${TSM.url}`]);
});

test("M2 CSV: a table without an external row has no External column and no credit rows", () => {
  const c = app();
  const el = mount(c, c.table([{ key: "name", label: "Item" }, { key: "sold_per_day", label: "Sold/day", num: true, render: (r) => c.rateCell(r.sold_per_day, r) }],
    [{ name: "A", sold_per_day: 3 }], { id: "t" }));
  assert.deepStrictEqual(csvOf(c, el).split("\n"), ["Item,Sold/day", "A,3"]);
});

// External sales card (item page)
const H = 3600000, TODAY = Math.floor(NOW / 86400000);
const fig = (source, over = {}) => ({ source, scope: source === "umbral" ? "house" : "region", sold_per_day: 3.0, sale_rate: 0.42, avg_sale: 12500, market_value: 14000,
  day: TODAY, updated_at: NOW - 5 * H, age_h: 5.0, field_scope: {}, credits: source === "umbral" ? [UMB, TSM] : [TSM], ...over });
const hist = (n, v) => Array.from({ length: n }, (_, i) => ({ day: TODAY - (n - 1 - i), sold_per_day: v + i, sale_rate: 0.4, avg_sale: 12000, market_value: 13000 }));
const BEFORE = { units_per_day: 4.0, lo80: 0.6, hi80: 21.1, label: "poor", method: "lifecycle_v2" };
const ITEM = { market_id: M, item_key: "2589", enabled: { umbral: true, tsm: true }, house: fig("umbral"), region: fig("tsm", { sold_per_day: 40 }),
  history: { "umbral:house": hist(4, 2), "tsm:region": hist(4, 38) }, house_ref: "us:house:113", variant: false,
  own_estimate: { units_per_day: 4.0, lo80: 0.6, hi80: 21.1, label: "poor", method: "lifecycle_v2" },
  estimate_in_use: { units_per_day: 3.0, lo80: 1.5, hi80: 6.0, label: "poor", method: "external_house", external_use: { mode: "substitute", rate: 3 }, before_external: BEFORE },
  external_in_use: true, umbral_item_url: "https://umbralmarket.com/forever/item/2589", credits: [UMB, TSM], note: "A sample." };

test("M2 CSV (External sales card): the figures table and each 35-day history carry the credit rows", () => {
  const c = app();
  const el = mount(c, c.externalSalesItemView(ITEM, "Linen Cloth"));
  const figs = el.querySelectorAll(".table-box").find((b) => b.querySelector("table") && b.querySelector("table").getAttribute("aria-label") === "External sales figures");
  const fl = csvOf(c, figs).split("\n");
  assert.deepStrictEqual(fl.slice(fl.indexOf("") + 1), [`Credit,${UMB.text},${UMB.url}`, `Credit,${TSM.text},${TSM.url}`]);
  const house = el.querySelector("[data-chart-table='xs-hist-umbral-house']");
  const hl = csvOf(c, house).split("\n");
  assert.ok(/^Day \(UTC\),Sold\/day,/.test(hl[0]) && hl.length >= 6, hl.join(" | "));
  assert.deepStrictEqual(hl.slice(hl.indexOf("") + 1), [`Credit,${UMB.text},${UMB.url}`, `Credit,${TSM.text},${TSM.url}`]);
  const region = el.querySelector("[data-chart-table='xs-hist-tsm-region']");
  const rl = csvOf(c, region).split("\n");
  assert.deepStrictEqual(rl.slice(rl.indexOf("") + 1), [`Credit,${TSM.text},${TSM.url}`], "TSM's own region file: its credit only");
});

test("L3 External sales card: the method in words, no second external_house chip; the Demand card keeps its chip", () => {
  const c = app();
  const el = mount(c, c.externalSalesItemView(ITEM, "Linen Cloth"));
  assert.strictEqual(el.querySelectorAll("[data-xs-chip]").length, 0);
  assert.ok(/Method in use: external: TSM via Umbral \(house\), assumed range/.test(c.text(el.querySelector("[data-xs-method-words]"))));
  assert.ok(el.querySelector("[data-xs-item-link]"), "the Umbral item link stays");
  const demand = mount(c, c.xsDemandBits(ITEM.estimate_in_use, { before: true }));
  assert.strictEqual(demand.querySelectorAll("[data-xs-chip=external_house]").length, 1);
});

// Advisor
function advisorStubs(c, result) {
  c.run("state.chars = []");
  c.on("GET", "/api/meta", () => ({ json: { strategies: {}, profiles: ["balanced"] } }));
  c.on("GET", /^\/api\/advisor\/metrics/, () => ({ json: { answers: 0 } }));
  c.on("GET", "/api/advisor/preferences", () => ({ status: 404, json: {} }));
  c.on("POST", "/api/advisor/chat", () => ({ json: { conversation_id: 1, mode: "rule_based", tool_calls: [{ name: "crafting" }], grounding: { unverified: [], removed_suggestions: 0 }, ...result } }));
}
async function ask(c, q) {
  const p = mount(c, await c.run("routes").advisor.fn()); await c.flush(20);
  p.querySelector("textarea").value = q;
  p.querySelectorAll("form").pop().dispatchEvent(new c.Event("submit"));
  await c.flush(40);
  return p.querySelectorAll(".msg.assistant").pop();
}

test("H6 Advisor: an answer's credits show as visible links under it", async () => {
  const c = app();
  advisorStubs(c, { answer: "Craft **Sample Potion**: about 3 sell a day.", credits: [UMB, TSM] });
  const msg = await ask(c, "What should I craft?");
  assert.ok(/Sample Potion/.test(c.text(msg)));
  const blocks = msg.querySelectorAll("[data-credits]");
  assert.strictEqual(blocks.length, 1);
  assert.deepStrictEqual(creditLinks(msg), [[UMB.text, UMB.url], [TSM.text, TSM.url]]);
  assert.ok(msg.querySelectorAll("[data-credits] a").every((a) => a.getAttribute("target") === "_blank" && /noopener/.test(a.getAttribute("rel"))));
  // under the answer, before the meta line
  const kids = Array.from(msg.childNodes);
  assert.ok(kids.indexOf(blocks[0]) < kids.indexOf(msg.querySelector(".meta")), "credits under the answer, above the meta line");
});

test("H6 Advisor: no credits key, nothing rendered; a non-https credit is never a link", async () => {
  const c = app();
  advisorStubs(c, { answer: "Flip Linen Cloth." });
  const msg = await ask(c, "What should I flip?");
  assert.strictEqual(msg.querySelectorAll("[data-credits]").length, 0);
  const c2 = app();
  advisorStubs(c2, { answer: "x", credits: [{ text: "bad", url: "javascript:alert(1)" }] });
  const m2 = await ask(c2, "x");
  assert.strictEqual(m2.querySelectorAll("a").length, 0);
});

(async () => {
  let failed = 0;
  for (const [name, fn] of tests) {
    try { await fn(); console.log("PASS " + name); } catch (e) { failed++; console.log("FAIL " + name + "\n  " + (e && e.stack || e)); }
  }
  console.log(`${tests.length - failed}/${tests.length} passed`);
  process.exit(failed ? 1 : 0);
})();
