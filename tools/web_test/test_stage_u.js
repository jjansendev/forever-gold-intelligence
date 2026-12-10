// UI for the 0.21.0 fields (UI roadmap stages 0-3 wave): the Best actions limits (opp.min_conf, opp.max_days,
// opp.max_trade_share), the farming sessions' three GPH figures and the session audit, the post-price card when
// your cost is unknown (revenue, never profit), the demand explanation / relisting chip / slow decline, the
// Blizzard houses card (plan first, apply only on an explicit second click), and the small accessibility helpers.
// Synthetic payloads shaped like the routes' answers. Usage: node tools/web_test/test_stage_u.js
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const mount = (c, el) => { c.document.body.append(el); return el; };
const app = () => { const c = loadApp(); c.run("state.market = 'forever.us.pvp.horde'"); return c; };
const NOW = Date.now();
const byLabel = (el, label) => [...el.querySelectorAll("input")].find((i) => i.getAttribute("aria-label") === label);

// ── Best actions: the three limits ─────────────────────────────────────────
const BEST = (basis, over = {}) => ({ actions: [], eligible: 0, unranked: [], ineligible: [], needs_recipe: [], score_unit: "copper a day",
  capital: { copper: 100000, basis: "gold snapshot" }, time_model: null,
  prefs: { risk: "balanced", objective: "gold_per_day", min_conf: 0.4, max_days: 7, max_trade_share: 0.25,
    basis: { risk: "default", objective: "default", min_conf: basis, max_days: basis, max_trade_share: basis }, notes: [] }, ...over });

test("best actions: the limits show the values in force and say when they are the default", async () => {
  const c = app();
  c.on("GET", "/api/opportunities/best", () => ({ json: BEST("default") }));
  const el = mount(c, c.bestActionsPanel());
  await c.flush(40);
  const conf = byLabel(el, "Minimum confidence");
  const days = byLabel(el, "Longest wait (days)");
  const share = byLabel(el, "Most of my gold in one trade (%)");
  assert.ok(conf && days && share, "three inputs");
  assert.strictEqual(conf.value, "0.4"); assert.strictEqual(days.value, "7"); assert.strictEqual(share.value, "25");
  const notes = c.text(el.querySelector(".gate-notes"));
  assert.ok(/default for this risk setting/.test(notes), notes);
  assert.ok(/Now 0\.40/.test(notes) && /Now 7 days/.test(notes) && /Now 25%/.test(notes), notes);
  assert.ok(/listed under Not recommended/.test(notes), "a one-line explanation each");
});

test("best actions: a limit is saved through the settings write (share as a fraction), empty = back to the default", async () => {
  const c = app();
  c.on("GET", "/api/opportunities/best", () => ({ json: BEST("setting opp.min_conf") }));
  c.on("POST", "/api/settings", () => ({ json: { ok: true } }));
  const el = mount(c, c.bestActionsPanel());
  await c.flush(40);
  assert.ok(/your setting/.test(c.text(el.querySelector(".gate-notes"))));
  const share = byLabel(el, "Most of my gold in one trade (%)");
  share.value = "10"; share.dispatchEvent(new c.Event("change"));
  const conf = byLabel(el, "Minimum confidence");
  conf.value = ""; conf.dispatchEvent(new c.Event("change"));
  await c.flush(40);
  const posts = c.requests.filter((r) => r.method === "POST" && r.url === "/api/settings").map((r) => r.body);
  assert.ok(posts.some((b) => b["opp.max_trade_share"] === 0.1), JSON.stringify(posts));
  assert.ok(posts.some((b) => "opp.min_conf" in b && b["opp.min_conf"] === null), JSON.stringify(posts));
});

test("best actions: an out-of-range limit is refused in the page and nothing is sent", async () => {
  const c = app();
  c.on("GET", "/api/opportunities/best", () => ({ json: BEST("default") }));
  const el = mount(c, c.bestActionsPanel());
  await c.flush(40);
  const days = byLabel(el, "Longest wait (days)");
  days.value = "900"; days.dispatchEvent(new c.Event("change"));
  await c.flush(20);
  assert.ok(!c.requests.some((r) => r.method === "POST"), "no settings write");
  assert.strictEqual(days.value, "7", "back to the saved value");
});

test("best actions: the server's unranked reasons are shown; ineligible rows link to their page", () => {
  const c = app();
  const d = BEST("default", { unranked: ["a", "b"], unranked_reasons: [{ reason: "your time per craft is not recorded", n: 2 }],
    ineligible: [{ id: "x", kind: "craft", label: "Craft", page: "crafting", name: "Sample Potion", cost: 900, profit: 200, reasons: ["confidence: 0.03 (minimum 0.40)"] }],
    time_model: { actions: { craft: { seconds: null, n: 0, basis: "none", reason: "no casts recorded", estimate: false } }, notes: ["measured from your own records"] } });
  const el = mount(c, c.h("div", {}, ...c.bestActionsView(d, d.unranked_reasons)));
  const t = c.text(el);
  assert.ok(/2 row\(s\): your time per craft is not recorded/.test(t), t);
  assert.ok(el.querySelector("details[data-list=ineligible] a[href='#/crafting']"), "ineligible row links to its page");
  assert.ok(el.querySelector("details[data-list=time_model]"), "time model listed");
});

// ── farming sessions ───────────────────────────────────────────────────────
const SESSION = (over = {}) => ({ session_id: 7, zone: "Sample Marsh", hours: 1, raw_gold: 2500, item_value: 200, est_ah_fees: 0, gph_raw: 2500,
  item_value_priced_share: 1, assumptions: ["item value = current market value"], unpriced_items: [], unvalued_items: [], value_complete: true,
  gph_label: "theoretical: loot at current market value", conf: 0.33, age: null, basis: "sessions", flags: ["estimate"],
  realized: { units_sold: 5, units_looted: 40 },
  gph: { gph_theoretical: 2700, theoretical_label: "estimate: loot at today's price", gph_realised_so_far: 2600, realised_label: "actual: coin + matched sales",
    realised_note: null, gph_realised_projected: null, projected_reason: "not projected: fewer than 3 of your own sales", sold_share: 0.125,
    unsold_units: 30, unknown_units: 5, confidence: 0.8, confidence_label: "high", share_basis: "loot value" }, ...over });

test("farming sessions: estimated, realised and projected kept apart with their tags; loot and match columns", () => {
  const c = app();
  const el = mount(c, c.farmingSessionsTable([SESSION()]));
  const row = el.querySelector("tbody tr");
  const t = c.text(row);
  assert.ok(/27s/.test(t) && /ESTIMATE|estimate/i.test(t), t);
  assert.ok(row.querySelector(".tag-act"), "realised is tagged actual");
  assert.ok(/13% sold/.test(t), t);
  const proj = row.querySelector("[data-projected=none]");
  assert.ok(proj && /fewer than 3/.test(proj.getAttribute("data-tip")) && proj.getAttribute("tabindex") === "0", "dash with the reason as a focus tip (M9)");
  assert.ok(/5 sold, 30 unsold, 5 unknown/.test(t), t);
  assert.ok(/high/.test(t), "match label");
});

test("farming sessions: no realised figure shows the note muted and no number; unvalued loot is flagged", () => {
  const c = app();
  const s = SESSION({ unvalued_items: [9000001], value_complete: false });
  s.gph = { ...s.gph, gph_realised_so_far: null, realised_note: "no sales data: no auction sale mail has been recorded" };
  const el = mount(c, c.farmingSessionsTable([s]));
  const note = el.querySelector("[data-realised-note]");
  assert.ok(note && /none yet/.test(c.text(note)) && /no sales data/.test(note.querySelector(".info").getAttribute("data-tip")), "a short word, the note in an info dot");
  assert.ok(!note.querySelector(".money"), "no number");
  assert.ok(el.querySelector("[data-value-incomplete]"), "unvalued loot flagged");
});

test("farming sessions: a row opens the audit from /api/farming/realised with the matched sales", async () => {
  const c = app();
  c.on("GET", "/api/farming/realised", () => ({ json: { session: { vendor_sales_unattributed: 120, units_sold_no_amount: 0 }, gph: SESSION().gph,
    sales: [{ item_id: 9000001, name: "Test Ore", units: 5, sale_units: 5, proceeds: 950, source: "auction_mail:42", rule: "only_lot_same_character", rule_weight: 1, sold_at: NOW - 3600e3 }],
    vendor: [{ source: "gold_transaction:9", amount: 300, at: NOW - 7200e3, rule: "vendor_during_session" }],
    items: [{ item_id: 9000001, name: "Test Ore", looted: 40, sold: 5, proceeds: 950, crafted: 0, disenchanted: 0, unsold: 30, unknown: 5 }],
    rules: { only_lot_same_character: { weight: 1, meaning: "the only known units" } }, assumptions: [] } }));
  const el = mount(c, c.farmingSessionsTable([SESSION()]));
  el.querySelector("tbody tr.clickable").click();
  await c.flush(40);
  const req = c.requests.find((r) => r.url.startsWith("/api/farming/realised"));
  assert.ok(req && /session=7/.test(req.url) && /market=/.test(req.url), req && req.url);
  const t = c.text(el.querySelector(".farm-audit"));
  assert.ok(/auction_mail:42/.test(t) && /only lot same character/.test(t) && /9s 50c/.test(t), t);
  assert.ok(/gold_transaction:9/.test(t), "vendor transactions");
  assert.ok(/Not attributed/.test(t) && /1s 20c/.test(t), "unattributed vendor money");
});

// ── post price ─────────────────────────────────────────────────────────────
const PP = (over = {}) => ({ units: 4, cost_known: false, days_basis: "fixed_queue",
  caveats: [{ code: "undercut_unmodelled", text: "undercutting is not modelled" }, { code: "cost_unknown", text: "your cost is unknown: profit not computed" }],
  best: { price: 900, units_ahead: 10, days: 1.5, profit: null, per_day: null, revenue: 3420, revenue_per_day: 2280, ok: true },
  candidates: [{ price: 900, units_ahead: 10, days: 1.5, profit: null, per_day: null, revenue: 3420, revenue_per_day: 2280, ok: true }], ...over });

test("post price: cost unknown shows revenue labelled as revenue, never profit; caveats and days basis from the payload", () => {
  const c = app();
  const el = mount(c, c.postPriceCard(PP(), null));
  const t = c.text(el);
  assert.ok(/Revenue \(not profit\)/.test(t) && /Revenue a day/.test(t), t);
  assert.ok(!/Profit a day|Profit\/day/.test(t), "no profit figure");
  assert.ok(/undercutting is not modelled/.test(t) && /cost is unknown/.test(t), "payload caveats");
  assert.ok(el.querySelector("[data-days-basis=fixed_queue]"));
  assert.ok(!/Assumes nobody posts under you meanwhile/.test(t), "no fixed assumption text");
});

test("post price: a known cost shows profit with its source", () => {
  const c = app();
  const best = { price: 900, units_ahead: 10, days: 1.5, profit: 1200, per_day: 800, revenue: 3420, revenue_per_day: 2280, ok: true };
  const el = mount(c, c.postPriceCard(PP({ cost_known: true, cost_source: "user_costs", caveats: [], best, candidates: [best] }), null));
  const t = c.text(el);
  assert.ok(/Profit a day/.test(t) && /Profit\/day/.test(t), t);
  assert.ok(!el.querySelector("[data-cost-unknown]"));
});

// ── demand caveats ─────────────────────────────────────────────────────────
test("demand: the explain sentence, a relisting chip for churn_suspect and a slow-decline warning", () => {
  const c = app();
  const el = mount(c, c.demandNote({ explain: "about 12 a day (80% range 7-19), rough: relisting suspected", caveats: [{ code: "churn_suspect", text: "relists" }] },
    { slow_decline: { declining: true, why: "slow steady fall: about -0.6% a day over the last 12 days", rule: "Theil-Sen" } }, { slow: true }));
  assert.ok(/About 12 a day/.test(c.text(el.querySelector("[data-demand-explain]"))));
  assert.ok(el.querySelector("[data-chip=churn_suspect]"));
  assert.ok(el.querySelector("[data-slow-decline]"));
  assert.strictEqual(c.demandNote({ caveats: [{ code: "coverage", text: "x" }] }, null), null, "nothing to say: nothing shown");
  assert.strictEqual(c.slowDeclineNote({ declining: false }), null);
});

// ── Blizzard houses ────────────────────────────────────────────────────────
const HOUSES = { houses: [
  { house: "us:house:113", house_market: "forever.us.house-113", status: "eligible", market: null, candidate: "forever.us.pvp.horde", runner_up: "forever.us.pvp.alliance",
    text: "evidence complete for forever.us.pvp.horde (rule overlap)", pairs: [{ market: "forever.us.pvp.horde" }] },
  { house: "us:house:116", house_market: "forever.us.house-116", status: "confirmed", market: "forever.us.pvp.neutral", text: "filed under forever.us.pvp.neutral (confirmed by you)" }],
  audit: [{ at: NOW - 60e3, kind: "confirm", actor: "user", house: "us:house:116", market_id: "forever.us.pvp.neutral", overlap: 0.82 }] };

test("houses: status, evidence text and the audit; Confirm asks for the plan first and sends yes only after the second click", async () => {
  const c = app();
  c.on("GET", "/api/houses", () => ({ json: HOUSES }));
  c.on("POST", "/api/houses/confirm", (req) => ({ json: req.body.yes ? { ok: true, applied: true, market: req.body.market }
    : { ok: true, applied: false, plan: { state: "provisional", text: "12 snapshot batch(es) are filed under forever.us.pvp.horde" }, errors: [], warnings: [] } }));
  const el = mount(c, c.houseCard({}));
  await c.flush(40);
  const t = c.text(el);
  assert.ok(/evidence complete/.test(t) && /confirmed by you/.test(t) && /82%/.test(t), t);
  el.querySelector("button[data-do=house-confirm]").click();
  await c.flush(40);
  let posts = c.requests.filter((r) => r.url === "/api/houses/confirm");
  assert.strictEqual(posts.length, 1); assert.ok(!posts[0].body.yes, "first request is the plan only");
  const dlg = c.document.querySelector(".modal");
  assert.ok(dlg && /12 snapshot batch/.test(c.text(dlg)), "the plan is shown");
  // Enter (a form submit) never applies it: the step has no Enter default (UI review H1)
  dlg.dispatchEvent(new c.Event("submit"));
  await c.flush(60);
  assert.strictEqual(c.requests.filter((r) => r.url === "/api/houses/confirm").length, 1, "submit sends nothing");
  [...dlg.querySelectorAll("button")].find((b) => c.text(b) === "Confirm and move the data").click();
  await c.flush(60);
  posts = c.requests.filter((r) => r.url === "/api/houses/confirm");
  assert.strictEqual(posts.length, 2); assert.strictEqual(posts[1].body.yes, true);
  assert.strictEqual(posts[1].body.market, "forever.us.pvp.horde");
});

test("houses: cancelling the plan sends nothing more; Undo also starts with the plan", async () => {
  const c = app();
  c.on("GET", "/api/houses", () => ({ json: HOUSES }));
  c.on("POST", "/api/houses/undo", () => ({ json: { ok: true, applied: false, plan: { state: "applied", text: "2 batches go back" }, errors: [], warnings: [] } }));
  const el = mount(c, c.houseCard({}));
  await c.flush(40);
  el.querySelector("button[data-do=house-undo]").click();
  await c.flush(40);
  const cancel = [...c.document.querySelectorAll(".modal button")].find((b) => c.text(b) === "Cancel");
  cancel.click();
  await c.flush(40);
  const posts = c.requests.filter((r) => r.url === "/api/houses/undo");
  assert.strictEqual(posts.length, 1); assert.ok(!posts[0].body.yes);
});

test("houses: an empty list and a failed load are explicit states", async () => {
  const c = app();
  c.on("GET", "/api/houses", () => ({ status: 500, json: { error: "boom" } }));
  const el = mount(c, c.houseCard({}));
  await c.flush(40);
  assert.ok(el.querySelector("[role=alert]"), "error state");
  const c2 = app();
  c2.on("GET", "/api/houses", () => ({ json: { houses: [], audit: [] } }));
  const el2 = mount(c2, c2.houseCard({}));
  await c2.flush(40);
  assert.ok(/No Blizzard house known yet/.test(c2.text(el2)));
});

// ── accessibility helpers ──────────────────────────────────────────────────
test("info dot: no title (no duplicate tooltip), its text is the accessible name and data-tip", () => {
  const c = app();
  const i = c.run("info('Some help')");
  assert.strictEqual(i.getAttribute("title"), null);
  assert.strictEqual(i.getAttribute("aria-label"), "Some help");
  assert.strictEqual(i.getAttribute("data-tip"), "Some help");
});

test("tables are named after their panel; a vendor line's trust uses its own age and basis", () => {
  const c = app();
  const t = c.h("table", {});
  const card = mount(c, c.h("div", { class: "card" }, c.h("h3", {}, "Recorded sessions", c.run("info('x')")), t));
  c.nameTable(t);
  assert.strictEqual(t.getAttribute("aria-label"), "Recorded sessions");
  assert.ok(card);
  const tr = c.run("vendorLineTrust({ conf: 0.7, age: 86400, flags: ['unverified'], vendor_basis: 'game files' })");
  assert.strictEqual(tr.conf, 0.7); assert.strictEqual(tr.age, 86400); assert.strictEqual(tr.label, "game files");
});

(async () => {
  let fail = 0;
  for (const [name, fn] of tests) {
    try { await fn(); console.log("ok   " + name); } catch (e) { fail++; console.log("FAIL " + name + "\n     " + (e && e.stack || e)); }
  }
  console.log(`${tests.length - fail}/${tests.length} passed`);
  process.exit(fail ? 1 : 0);
})();
