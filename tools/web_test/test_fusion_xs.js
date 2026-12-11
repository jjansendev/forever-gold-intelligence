// Web side of commit f9070a7's external-sales contract (Part A) and the sales-rate fusion panel in shadow mode (Part B):
// the status payload's keyed credits and credits_table (by_kind preferred, constants only offline), the flag_house
// kind, the external_none_recorded / own_floor caveats in words, top-level credits on advisor answers (live, streamed,
// history) and on My sales; the Scorecard's "Sales-rate fusion (shadow)" panel in each state and its settings toggle.
// Payloads are SYNTHETIC, in the shapes of the routes' answers; web/app.js runs in node on the tiny DOM (dom.js).
// Usage: node tools/web_test/test_fusion_xs.js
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
const J = (x) => JSON.parse(JSON.stringify(x));
const creditLinks = (el) => el.querySelectorAll("[data-credits] a").map((a) => [a.textContent, a.getAttribute("href")]);
const STATUS = { credits: { umbral: UMB, tsm: TSM }, credits_enabled: [TSM],
  credits_table: { sources: { umbral: UMB, tsm: TSM }, by_kind: { house: [UMB, TSM], prior: [UMB, TSM], flag_house: [UMB, TSM], flag: [TSM] } } };

// ── Part A ──
test("xsReadCreditTable reads exactly credits {umbral, tsm} and credits_table {sources, by_kind}", () => {
  const c = app();
  const t = J(c.xsReadCreditTable(STATUS));
  assert.deepStrictEqual(t.umbral, UMB); assert.deepStrictEqual(t.tsm, TSM);
  assert.deepStrictEqual(t.byKind, { house: [UMB, TSM], prior: [UMB, TSM], flag_house: [UMB, TSM], flag: [TSM] });
  // the old shapes are not read: a credits LIST, sources[x].credit
  assert.strictEqual(c.xsReadCreditTable({ credits: [UMB, TSM], sources: { umbral: { credit: UMB } } }), null);
  assert.strictEqual(c.xsReadCreditTable(null), null);
  // credits_enabled (the sources that are on) is not the mapping
  assert.strictEqual(c.xsReadCreditTable({ credits_enabled: [TSM] }), null);
  // non-https entries are dropped
  const bad = J(c.xsReadCreditTable({ credits_table: { by_kind: { flag: [{ text: "x", url: "http://x" }], house: [UMB] } } }));
  assert.deepStrictEqual(bad.byKind, { house: [UMB] });
});

test("xsCreditsForRows prefers by_kind; constants only offline; flag_house credits both providers", async () => {
  const c = app();
  const f = (rows) => J(c.xsCreditsForRows(rows));
  // offline (no status read): constants
  assert.deepStrictEqual(f([{ demand_external: "flag_house" }]), [UMB, TSM]);
  assert.deepStrictEqual(f([{ demand_external: "flag" }]), [TSM]);
  // the status payload's by_kind wins, also when it differs from the constants
  const U2 = { text: "Data by Umbral Market (status)", url: "https://umbralmarket.com/forever?s=1" };
  c.on("GET", "/api/external-sales/status", () => ({ json: { ...STATUS, credits_table: { sources: {}, by_kind: { flag_house: [U2, TSM], flag: [TSM] } } } }));
  await c.xsLoadCreditTable();
  assert.deepStrictEqual(f([{ demand_external: "flag_house" }]), [U2, TSM]);
  assert.deepStrictEqual(f([{ demand_external: "flag" }, { demand_external: "flag_house" }]), [U2, TSM], "each link once, Umbral first");
  // a kind by_kind does not list: the fallback with the keyed credits' texts
  assert.deepStrictEqual(f([{ demand_external: "house" }]), [UMB, TSM]);
});

test("flag_house: a mark with its meaning, accepted by xsKindsOf, inferred from external_house_check", () => {
  const c = app();
  const el = mount(c, c.rateCell(48.2, { demand_external: "flag_house" }));
  const m = el.querySelector("[data-xs-mark=flag_house]");
  assert.ok(m && /5× or more away/.test(m.getAttribute("title")) && /^ext: disagrees with TSM house/.test(m.getAttribute("aria-label")));
  assert.deepStrictEqual(J(c.xsKindsOf({ demand_external: "flag_house", sell_demand: { demand_external: "flag_house" } })), ["flag_house", "flag_house"]);
  assert.strictEqual(c.xsKindOfEstimate({ method: "lifecycle_v2", external_house_check: { flag: true } }), "flag_house");
  assert.strictEqual(c.xsKindOfEstimate({ method: "lifecycle_v2", external_check: { flag: true } }), "flag");
  assert.strictEqual(c.xsKindOfEstimate({ method: "external_house" }), "house");
  assert.strictEqual(c.xsKindOfEstimate({ method: "lifecycle_v2" }), null);
  // the house tooltip says why the figure was used
  assert.ok(/used because your own estimate was missing, no sale was seen, or its range was too wide/.test(c.XS_MARK ? c.XS_MARK.house[1] : c.run("XS_MARK.house[1]")));
});

test("caveats: external_none_recorded and own_floor in readable words (chips, sentences, the demand pill)", () => {
  const c = app();
  const d = { method: "lifecycle_v2", units_per_day: 4, caveats: [{ code: "includes_cancels", text: "x" },
    { code: "external_none_recorded", text: "TSM users recorded no sales of this item at this house (0 a day)" },
    { code: "own_floor", text: "at least 5/day: you sold 70 at this house in the last 14 days (your sale mails)" }] };
  const el = mount(c, c.xsDemandBits(d));
  const none = el.querySelector("[data-xs-chip=external_none_recorded]"), own = el.querySelector("[data-xs-chip=own_floor]");
  assert.ok(none && /TSM users recorded no sales/.test(c.text(none)));
  assert.ok(own && /raised to your own sales/.test(c.text(own)));
  const words = mount(c, c.xsDemandBits(d, { words: true }));
  const t = c.text(words);
  assert.ok(/TSM users recorded no sales: evidence only, not used as the rate/.test(t), t);
  assert.ok(/Raised to your own recorded sales \(at least 5\/day/i.test(t), t);
  const pill = mount(c, c.demandPill({ level: "low", units_per_day: 4, trust: "rough", days_to_sell: null, caveats: d.caveats }, 1));
  assert.ok(/TSM users recorded no sales: evidence only, not used as the rate/.test(pill.getAttribute("title")));
  // a flag against the per-house figure reads "house", not "region"
  const hf = mount(c, c.xsDemandBits({ method: "lifecycle_v2", external_house_check: { flag: true, ratio: 21, text: "TSM's per-house 2.0 is 21x below" } }));
  assert.ok(/disagrees with TSM house \(21×\)/.test(c.text(hf.querySelector("[data-xs-chip=external_disagrees]"))));
  assert.strictEqual(c.xsDemandBits({ method: "lifecycle_v2", caveats: [{ code: "wide_range", text: "x" }] }), null);
});

function advisorStubs(c, result, history) {
  c.run("state.chars = []");
  c.on("GET", "/api/meta", () => ({ json: { strategies: {}, profiles: ["balanced"] } }));
  c.on("GET", /^\/api\/advisor\/metrics/, () => ({ json: { answers: 0 } }));
  c.on("GET", "/api/advisor/preferences", () => ({ status: 404, json: {} }));
  if (history) c.on("GET", /^\/api\/advisor\/history/, () => ({ json: history }));
  c.on("POST", "/api/advisor/chat", () => ({ json: { conversation_id: 1, job_id: "j1" } }));
  c.on("GET", /^\/api\/advisor\/stream/, () => ({ json: { done: true, stage: "done", result: { conversation_id: 1, mode: "rule_based", tool_calls: [],
    grounding: { unverified: [], removed_suggestions: 0 }, ...result } } }));
}
test("advisor: the streamed answer's and the history messages' top-level credits show as links", async () => {
  const c = app();
  c.run("store.set('adv.conv', 7)");
  advisorStubs(c, { answer: "Craft it.", credits: [UMB, TSM] },
    [{ role: "user", content: "q" }, { role: "assistant", content: "Old answer.", credits: [TSM] }, { role: "tool", content: "{}" }]);
  const p = mount(c, await c.run("routes").advisor.fn()); await c.flush(20);
  const old = p.querySelectorAll(".msg.assistant")[0];
  assert.deepStrictEqual(creditLinks(old), [[TSM.text, TSM.url]]);
  p.querySelector("textarea").value = "What should I craft?";
  p.querySelectorAll("form").pop().dispatchEvent(new c.Event("submit"));
  await c.flush(600);
  const msg = p.querySelectorAll(".msg.assistant").pop();
  assert.ok(/Craft it/.test(c.text(msg)));
  assert.deepStrictEqual(creditLinks(msg), [[UMB.text, UMB.url], [TSM.text, TSM.url]]);
});

test("My sales: estimated sales here shaped by TSM figures carry the payload's credits as links", async () => {
  const c = app();
  c.on("GET", /^\/api\/item-sales/, () => ({ json: { auctions_ended: 3, sales: 2, sold_units: 2, expired: 1, cancelled: 0, sell_through: 0.66, avg_sale_unit: 100, days: 30,
    share: 0.25, estimate_per_day: 3, demand_external: "house", demand_method: "external_house", credits: [UMB, TSM], note: "n" } }));
  const card = mount(c, c.mySalesCard("2589")); await c.flush(30);
  assert.ok(card.querySelector("[data-xs-mark=house]"));
  assert.deepStrictEqual(creditLinks(card), [[UMB.text, UMB.url], [TSM.text, TSM.url]]);
  const c2 = app();
  c2.on("GET", /^\/api\/item-sales/, () => ({ json: { auctions_ended: 3, sales: 2, sold_units: 2, expired: 1, cancelled: 0, sell_through: 0.66, avg_sale_unit: 100, days: 30,
    share: 0.25, estimate_per_day: 3, note: "n" } }));
  const card2 = mount(c2, c2.mySalesCard("2589")); await c2.flush(30);
  assert.strictEqual(card2.querySelectorAll("[data-credits]").length, 0);
});

// ── Part B: the fusion panel ──
const HOUSE_NOT = { n_items: 0, n_anchored: 0, n_with_inference_and_tsm: 0,
  inf: { factor: 1, lo80: 0.41, hi80: 2.45, learned: false, text: "not learned: no own sales with a known share here; the prior stands (the listing inference over-counts about 1.0x (80% range 0.4-2.5x))" },
  tsm: { factor: 1, learned: false, text: "not learned: no own sales with a known share here; the prior stands (TSM sees about 100% of sales at this house)" } };
const HOUSE_LEARNED = { n_items: 40, n_anchored: 12, n_with_inference_and_tsm: 30,
  inf: { factor: 1.6, learned: true, text: "the listing inference over-counts about 1.6x (80% range 1.4-1.7x)" },
  tsm: { factor: 0.26, learned: true, text: "TSM sees about 26% of sales at this house (80% range 23%-29%)" },
  inf_over_tsm: { factor: 6.1, learned: true, text: "the inference reads about 6.1x what TSM users record (learned from items with both; the absolute level needs own sales)" } };
const NOTE = "biases not learned: no own sales here; the range includes the inference's unknown over-count";
const item = (k, name, cur, fu, over = {}) => ({ item_key: k, name, current: cur, fused: { units_per_day: fu, lo80: fu / 3, hi80: fu * 3, label: "poor", label_ranking: "rough",
  weights: { inference: 0.92, prior: 0.08 }, sensors: ["inference"], constraints: [], notes: [NOTE], ...over } });
const ready = (over = {}) => ({ status: "ready", market_id: M, days: 14, limit: 200, shadow: true, evidence_class: "estimate", built_at: NOW - 120000, age_s: 120,
  stale: false, rebuilding: false, error: null, data_as_of: NOW - 3600000, data_stale: false, tsm_used: false, credits: [], house_area: null,
  summary: { median_fused_over_current: 1.15, current_inside_fused80: 1, honesty: "only the listing-inference sensor is present" }, house: HOUSE_NOT,
  switch_rule: { verdict: "stay_shadow", reasons: ["no held-out weeks of own sales"], rule: "fused MAE lower ... on held-out weeks of your own realised sales" },
  items_total: 2, items: [item("9000003", "Sample Vial", { units_per_day: 32.9, lo80: 17.5, hi80: 50.6, label: "poor" }, 37.84),
    item("9000007", "Sample Cloth", null, 62.3)], ...over });
async function panel(c, payloads) {
  let i = 0;
  c.run("POLL_SCALE = 0.001");
  c.on("GET", /^\/api\/demand\/fused/, () => { const p = payloads[Math.min(i, payloads.length - 1)]; i++; return typeof p === "function" ? p() : { json: p }; });
  const el = mount(c, c.fusionShadowCard()); await c.flush(30);
  return el;
}
const st = (el) => (el.querySelector("[data-fz-state]") || { getAttribute: () => null }).getAttribute("data-fz-state");

test("fusion panel, ready + insufficient: house sentences with badges, current vs fused with 80% ranges, verdict, shadow line", async () => {
  const c = app();
  const el = await panel(c, [ready()]);
  assert.ok(c.requests.some((r) => /\/api\/demand\/fused\?market=forever\.us\.pvp\.horde&days=14&limit=200/.test(r.url)));
  assert.strictEqual(st(el), "insufficient");
  assert.ok(el.querySelector("[data-fz-insufficient]") && /no own sales with a known share/.test(c.text(el.querySelector("[data-fz-insufficient]"))));
  const inf = el.querySelector("[data-fz-bias=inf]");
  assert.strictEqual(inf.querySelector("[data-fz-learned]").getAttribute("data-fz-learned"), "0");
  assert.ok(/not learned/.test(c.text(inf)));
  assert.strictEqual(el.querySelector("[data-fz-bias=tsm] [data-fz-learned]").getAttribute("data-fz-learned"), "na", "no TSM figures: said, not a prior sentence");
  assert.ok(el.querySelector("[data-fz-shadow]") && el.querySelector("[data-evidence=estimate]"));
  assert.ok(/stay in shadow/.test(c.text(el.querySelector("[data-fz-verdict]"))));
  assert.ok(/no held-out weeks of own sales/i.test(c.text(el.querySelector("[data-fz-switch]"))));
  assert.ok(/comparison only/.test(c.text(el.querySelector("[data-fz-meaning]"))));
  const t = el.querySelector("table");
  assert.strictEqual(t.getAttribute("aria-label"), "Current against fused sales a day");
  const rows = t.querySelectorAll("tbody tr");
  assert.strictEqual(rows.length, 2);
  const vial = rows.find((r) => /Sample Vial/.test(c.text(r)));
  assert.ok(/32\.9\/day/.test(c.text(vial.querySelector("[data-fz-rate=current]"))) && /80% 17\.5–50\.6/.test(c.text(vial)));
  assert.ok(/37\.8\/day/.test(c.text(vial.querySelector("[data-fz-rate=fused]"))) && /rank rough/.test(c.text(vial)));
  assert.ok(/listing inference 92% · prior 8%/.test(c.text(vial)) && /none binding/.test(c.text(vial)));
  const cloth = rows.find((r) => /Sample Cloth/.test(c.text(r)));
  assert.ok(/n\/a/.test(c.text(cloth)) && !/\b0\/day/.test(c.text(cloth)), "no current estimate: n/a, never 0");
  assert.strictEqual(el.querySelectorAll("[data-fz-shared-note]").length, 0, "the shared biases note is not repeated under the Insufficient line");
  assert.strictEqual(el.querySelectorAll("th").filter((th) => /Notes/.test(th.textContent)).length, 0, "a note every row shares gets no column");
  assert.strictEqual(el.querySelectorAll("[data-credits]").length, 0, "no TSM figure used: no credit");
});

test("fusion panel, learned + TSM: learned badges, binding constraints, credits visible under the table", async () => {
  const c = app();
  const it = item("9000003", "Sample Vial", { units_per_day: 30, lo80: 20, hi80: 40, label: "rough" }, 25, { label: "good",
    weights: { inference: 0.5, tsm_house: 0.3, own_floor: 0.15, prior: 0.05 }, notes: [],
    constraints: [{ code: "own_floor", per_day: 5, applied: 3, binding_days: 2, max_shift_sd: 0.8, clamped: true }] });
  const el = await panel(c, [ready({ house: HOUSE_LEARNED, tsm_used: true, credits: [UMB, TSM], house_area: "us:house:113", items: [it], items_total: 1 })]);
  assert.strictEqual(st(el), "ready");
  assert.deepStrictEqual(el.querySelectorAll("[data-fz-learned]").map((x) => x.getAttribute("data-fz-learned")), ["1", "1", "1"]);
  assert.ok(/TSM sees about 26%/.test(c.text(el.querySelector("[data-fz-bias=tsm]"))));
  const row = el.querySelector("tbody tr");
  assert.ok(/TSM \(house, via Umbral\) 30%/.test(c.text(row)));
  assert.ok(/your sales \(floor\) ≥ 5\/day \(raised to it\) · 2 d binding/.test(c.text(row)));
  assert.deepStrictEqual(creditLinks(el), [[UMB.text, UMB.url], [TSM.text, TSM.url]]);
  assert.ok(/us:house:113/.test(c.text(el)));
});

test("fusion panel, building: says so and polls until the run is kept", async () => {
  const c = app();
  const el = await panel(c, [{ status: "building", market_id: M, days: 14, shadow: true, meaning: "Shadow: comparison only." }, ready()]);
  assert.ok(["building", "insufficient"].includes(st(el)));
  await c.flush(60);
  assert.strictEqual(st(el), "insufficient", "the poll replaced the building state");
  assert.ok(c.requests.filter((r) => /\/api\/demand\/fused/.test(r.url)).length >= 2);
  const c2 = app();
  c2.run("POLL_SCALE = 1");
  c2.on("GET", /^\/api\/demand\/fused/, () => ({ json: { status: "building", market_id: M, days: 14 } }));
  const el2 = mount(c2, c2.fusionShadowCard()); await c2.flush(30);
  assert.strictEqual(st(el2), "building");
  assert.ok(/in the background/.test(c2.text(el2)));
});

test("fusion panel, empty / stale / error states", async () => {
  const c = app();
  const empty = await panel(c, [ready({ items: [], items_total: 0 })]);
  assert.strictEqual(st(empty), "empty");
  assert.ok(/No demand rows/.test(c.text(empty)));
  const c2 = app();
  const stale = await panel(c2, [ready({ house: HOUSE_LEARNED, stale: true, rebuilding: false, data_stale: true, data_as_of: NOW - 30 * 3600000 })]);
  assert.strictEqual(st(stale), "stale");
  assert.ok(stale.querySelectorAll("[data-state-note=stale]").length === 2, "built from older data, and the data's own age");
  const c3 = app();
  const err = await panel(c3, [{ status: "error", market_id: M, days: 14, error: "RuntimeError: boom" }]);
  assert.strictEqual(st(err), "error");
  assert.ok(err.querySelector("[role=alert]") && /boom/.test(c3.text(err)));
  const c4 = app();
  const http = await panel(c4, [{ status: 500, json: { error: "server down" } }].map((x) => () => x));
  assert.ok(/server down/.test(c4.text(http)) && http.querySelector("button"), "a failed request: the error and Try again");
});

test("Settings → Sync & sharing: the demand.fusion_shadow toggle saves and reflects the saved value", async () => {
  const c = app();
  let saved = null;
  c.on("POST", "/api/settings", (req) => { saved = req.body; return { json: { "demand.fusion_shadow": req.body["demand.fusion_shadow"] } }; });
  const card = mount(c, c.fusionShadowSettingsCard({ "demand.fusion_shadow": null }));
  const box = card.querySelector("[data-fz-toggle]");
  assert.strictEqual(box.checked, false, "off by default");
  box.checked = true; box.dispatchEvent(new c.Event("change")); await c.flush(20);
  assert.deepStrictEqual(J(saved), { "demand.fusion_shadow": true });
  assert.strictEqual(c.text(card.querySelector("[data-fz-msg]")), "Saved.");
  assert.ok(/never read it/.test(c.text(card)));
});

(async () => {
  let failed = 0;
  for (const [name, fn] of tests) {
    try { await fn(); console.log("PASS " + name); } catch (e) { failed++; console.log("FAIL " + name + "\n  " + (e && e.stack || e)); }
  }
  console.log(`${tests.length - failed}/${tests.length} passed`);
  process.exit(failed ? 1 : 0);
})();
