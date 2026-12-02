// Events page (web/app.js route "events"): the raid playbook (consumables and materials past releases put in
// demand, this house's prices, holdings, craft cost, suggested actions labelled estimates, evidence with
// source links), measured results after the event, the announced schedule, the resistance-playbook choice
// when adding an event, and the small raid badge on Alerts and Crafting rows.
// Run by core/tests/test_dashboard_events_js.py.
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const M = "forever.us.pvp.horde";

const EV = { event_id: 3, key: "forever-raids-2026-12-09", name: "Raids unlock: Barrow Deeps, Hyjal Summit, Onyxia's Lair", day: 20796,
  categories: "raid_consumables,consumable_mats", note: null, source: "Blizzard", recurs: null };
const PLAN = (o = {}) => ({ event: EV, days_until: 7, started: false, cut_rate: 0.05, rise: 0.2, stock_days: 7, items: [], categories: {},
  skipped: [], totals: { cost: 0, profit: 0, items: 0 }, assumptions: ["your scenario"], ...o });
const SOURCES = { "blz-raids": { title: "Raid Overview", publisher: "Blizzard Entertainment", url: "https://worldofwarcraft.blizzard.com/news/24303009" },
  "almar-p1": { title: "Phase 1", publisher: "Almar's Guides", url: "https://almarsguides.com/x" } };
const HISTORY = { "classic-p1-mc-ony": { release: "Classic Phase 1", summary: "Elemental Fire sold at a premium.", magnitude: null, sources: ["almar-p1"] } };
const GFPP = { item_id: 13457, name: "Greater Fire Protection Potion", role: "consumable", demand: "high", confidence: "high",
  why: "Absorbs fire damage.", evidence: ["classic-p1-mc-ony"], playbooks: ["fire_resistance"], market_value: 13500, median_30d: 8522,
  now_vs_usual: 0.5841, units_listed: 595, held: { bags: 4, bank: 6, auctions: 0, total: 10 },
  craft: { recipe_id: 17574, profession: "Alchemy", known: true, missing: [], cost: 10167, sell: 13500, net: 12825, margin: 2658, sell_basis: "current_market" },
  actions: [{ code: "craft", text: "Craft before launch: materials 1g 1s 67c vs 1g 28s 25c after the 5% cut" }, { code: "wait", text: "Already +58% vs usual" }],
  learned: [{ event: "Spring raids", day: 20700, this_house: true, basis: "kept result", price_x: 1.31, supply_x: 0.8, sales_x: 1.5, before: 100, after: 131 }],
  estimate: true, conf: 0.7, age: 600, trust_basis: "live", trust_flags: ["estimate"] };
const FIRE = { item_id: 7068, name: "Elemental Fire", role: "material", why: "Material for Greater Fire Protection Potion (x1).", evidence: [],
  used_in: [{ item_id: 13457, name: "Greater Fire Protection Potion", qty: 1 }], playbooks: ["fire_resistance"], market_value: 4000,
  median_30d: 5000, now_vs_usual: -0.2, units_listed: 800, held: null, actions: [{ code: "stock_mats", text: "Stock up now: -20% vs its usual price" }],
  estimate: true, conf: 0.7, age: 600, trust_basis: "live", trust_flags: ["estimate"] };
const PB = (o = {}) => ({ event: EV, days_until: 7, started: false, phase: "stock", playbook_version: "2026-12-02.1", label: "estimate, not a guarantee",
  timing: { stock_window_days: 21, sell_window_days: 14, basis: "assumption: buy in the last 3 weeks.", sources: ["almar-p1"] },
  playbooks: [{ key: "raid_general", label: "Any new level-60 raid tier", mechanic: "Every raider uses these.", evidence: [] },
    { key: "fire_resistance", label: "Fire raids", mechanic: "Fire damage.", evidence: [] }],
  event_info: { date: "2026-12-09", status: "confirmed", notes: ["Blizzard says build fire resistance."], sources: ["blz-raids"], note_sources: [] },
  items: [GFPP, FIRE], cut_rate: 0.05, sources: SOURCES, history: HISTORY, not_in_forever: ["Elixir of the Giants"],
  summary: { consumables: 1, materials: 1, held_items: 1, measured_items: 0, median_price_x: null }, rules: ["stock up: at most 5% over"], ...o });
const SCHED = { version: "x", sources: SOURCES, history: HISTORY, events: {}, timing: {}, not_in_forever: [],
  playbooks: { raid_general: { label: "Any new level-60 raid tier: flasks", mechanic: "" } },
  schedule: [{ name: "Raids unlock", when: "2026-12-09", status: "confirmed", sources: ["blz-raids"] },
    { name: "Two new raids", when: "Spring 2027", status: "announced window, no date", playbooks: ["raid_general"], sources: ["blz-raids"] }] };

function stub(c, pb = PB(), plan = PLAN()) {
  c.run(`state.market = '${M}'`);
  c.on("GET", "/api/events", () => ({ json: [EV] }));
  c.on("GET", "/api/events/3/plan", () => ({ json: plan }));
  c.on("GET", "/api/events/3/playbook", () => (pb.status ? pb : { json: pb }));
  c.on("GET", "/api/event-schedule", () => ({ json: SCHED }));
}

async function open(c) {
  const page = await c.run("routes").events.fn("3");
  c.document.body.append(page);
  await c.flush(40);
  return page;
}

test("Events: the playbook shows prices, holdings, craft cost, estimate-labelled actions, evidence and sources", async () => {
  const c = loadApp();
  stub(c);
  const page = await open(c);
  const t = c.text(page);
  assert.match(t, /Playbook: what past raid releases put in demand/);
  assert.match(t, /estimate, not a guarantee/, "labelled an estimate");
  assert.match(t, /In 7 days · phase: stock-up window/);
  assert.match(t, /Greater Fire Protection Potion/);
  assert.match(t, /consumable/);
  assert.match(t, /material/);
  assert.match(t, /Craft before launch/);
  assert.match(t, /Stock up now: -20%/);
  assert.match(t, /Already \+58% vs usual/);
  assert.match(t, /earlier: ×1\.31/, "what was measured at an earlier event");
  assert.match(t, /Elixir of the Giants/, "Classic items missing in Forever are named");
  const links = page.querySelectorAll("a").map((a) => a.getAttribute("href"));
  assert.ok(links.includes("https://worldofwarcraft.blizzard.com/news/24303009"), "source links");
  const tables = page.querySelectorAll("table");
  assert.ok(tables.length >= 2, "playbook table and the scenario table");
  // the row's detail: why, used in, the evidence with "magnitude not quantified"
  const row = page.querySelectorAll("tr.clickable")[0];
  row.dispatchEvent(new c.Event("click"));
  const d = c.text(page.querySelector("tr.detail"));
  assert.match(d, /Absorbs fire damage/);
  assert.match(d, /Spike reported, magnitude not quantified/);
  assert.match(d, /Measured at Spring raids/);
  assert.ok(page.querySelector(".trust"), "trust badges on the rows");
  assert.ok(c.requests.some((r) => r.url.startsWith("/api/events/3/playbook?") && r.url.includes("market=")));
});

test("Events: after the event the measured column shows what happened", async () => {
  const c = loadApp();
  const g = { ...GFPP, learned: undefined, measured: { before: 8000, after: 12000, price_x: 1.5, units_before: 600, units_after: 300, supply_x: 0.5, days_after: 3 },
    actions: [{ code: "sell", text: "Sell into the spike: +58% vs usual (you hold 10)" }] };
  stub(c, PB({ started: true, days_until: -3, phase: "launch", items: [g], summary: { consumables: 1, materials: 0, held_items: 1, measured_items: 1, median_price_x: 1.5 } }),
    PLAN({ started: true, days_until: -3 }));
  const page = await open(c);
  const t = c.text(page);
  assert.match(t, /Under way/);
  assert.match(t, /Measured so far/);
  assert.match(t, /×1\.50/);
  assert.match(t, /Sell into the spike/);
});

test("Events: no playbook (recurring or not a raid) says why; a playbook error doesn't break the page", async () => {
  const c = loadApp();
  stub(c, PB({ playbooks: [], items: [], why_empty: "no playbook for this event" }));
  let page = await open(c);
  assert.match(c.text(page), /No playbook for this event: no playbook for this event\./);
  const c2 = loadApp();
  stub(c2, { status: 500, json: { error: "boom" } });
  page = await open(c2);
  assert.match(c2.text(page), /boom/);
  assert.match(c2.text(page), /Scenario: every item/, "the scenario still shows");
});

test("Events: the announced schedule lists windows without dates, with sources", async () => {
  const c = loadApp();
  stub(c);
  const page = await open(c);
  const t = c.text(page);
  assert.match(t, /Announced Forever schedule/);
  assert.match(t, /Spring 2027/);
  assert.match(t, /announced window, no date/);
});

test("Events: adding a raid sends the general playbook plus the ticked resistance", async () => {
  const c = loadApp();
  stub(c);
  c.on("POST", "/api/events", () => ({ json: { ok: true, event_id: 9 } }));
  const page = await open(c);
  c.run("render = () => {}");          // the page re-renders the whole app after adding: not under test here
  const form = page.querySelector("form");
  const inputs = form.querySelectorAll("input");
  inputs[0].value = "Spring raids";
  inputs[1].value = "2027-04-06";
  const fire = form.querySelectorAll("label").find((l) => /^\s*fire$/.test(c.text(l)));
  assert.ok(fire, "a fire resistance choice");
  fire.querySelector("input").checked = true;
  form.dispatchEvent(new c.Event("submit"));
  await c.flush(30);
  const req = c.requests.find((r) => r.method === "POST" && r.url === "/api/events");
  assert.ok(req, "posted");
  assert.deepStrictEqual(req.body.playbooks, ["raid_general", "fire_resistance"]);
});

test("Alerts and Crafting: a small raid badge on rows whose item is in an upcoming playbook", async () => {
  const c = loadApp();
  const flags = { 13457: { event_id: 3, event: "Raids unlock", days: 7, role: "consumable", confidence: "high" } };
  c.on("GET", "/api/deals", () => ({ json: { deals: [{ alert_key: "a", kind: "buy_signal", item_key: "13457", title: "GFPP cheap", detail: "", created_at: 1, seen_at: 1 }], unseen: 0, event_flags: flags } }));
  const page = await c.run("routes").alerts.fn();
  c.document.body.append(page);
  await c.flush(30);
  const pill = page.querySelectorAll("a.pill").find((a) => a.getAttribute("href") === "#/events/3");
  assert.ok(pill, "badge links to the event");
  assert.strictEqual(c.text(pill), "raid in 7d");
  assert.match(pill.getAttribute("title"), /estimate, not a guarantee/);
  assert.strictEqual(c.run("eventPill")({}, 1), null, "no flag, no badge");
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
