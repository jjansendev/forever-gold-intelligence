// Tab audit, batch D (controls and the rest), dashboard side: web/app.js in node on the tiny DOM.
// Run by core/tests/test_tab_d.py (test_dashboard_tab_d_js). Each test names the finding it covers.
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const M = "forever.us.pvp.horde";
const fresh = () => { const c = loadApp(); c.run(`state.market = '${M}'`); return c; };
const toastText = (c) => c.text(c.document.querySelector("#toast"));
const mount = (c, el) => { c.document.body.append(el); return el; };
const btn = (c, el, re) => el.querySelectorAll("button").find((b) => re.test(c.text(b)));
async function page(c, name, ...args) { const p = await c.run("routes")[name].fn(...args); c.document.body.append(p); await c.flush(40); return p; }
// Export CSV: capture what the Blob gets
function csvOf(c, el) {
  let out = null;
  c.Blob = function (parts) { out = parts.join(""); };
  c.URL = { createObjectURL: () => "blob:x" };
  btn(c, el, /Export CSV/).click();
  return out;
}

// ── TAB-APPA-008 / TAB-APPC-007: CSV export ─────────────────────────────────────
test("CSV: arrays, tags, inputs, buttons and trust badges export as data", async () => {
  const c = fresh();
  const h = c.h;
  assert.strictEqual(c.csvText([h("span", { class: "flag" }, "stale"), h("span", { class: "flag" }, "short_history")]), "stale short_history");
  const badge = c.trustBadge({ conf: 0.9, age: 1260, basis: "live", flags: ["falling"] });
  assert.match(c.csvText(badge), /^High; 21 min ago; .+; .+/, c.csvText(badge));
  const rows = [{ p: 5000, q: 3 }, { p: -7655, q: 1 }];
  const el = mount(c, c.table([
    { key: "p", label: "Profit (actual)", num: true, render: (r) => c.h("span", {}, c.money(r.p), c.run("actTag")()) },
    { key: "q", label: "Qty", render: (r) => c.h("input", { type: "number", value: r.q }) },
    { key: "x", label: "", render: () => c.h("button", {}, "Remove…") }], rows, { id: "t" }));
  const csv = csvOf(c, el).split("\n");
  assert.strictEqual(csv[0], "Profit (actual) (gold),Qty", "the button column isn't data; the money column is gold");
  assert.strictEqual(csv[1], "0.5,3");
  assert.strictEqual(csv[2], "-0.7655,1");
});

// ── TAB-APPB-021 / TAB-APPC-012: silent row caps ────────────────────────────────
test("Tables say how many rows they don't show", async () => {
  const c = fresh();
  const rows = Array.from({ length: 600 }, (_, i) => ({ n: i }));
  const el = mount(c, c.table([{ key: "n", label: "N" }], rows, { id: "cap" }));
  assert.match(c.text(el.querySelector(".table-cap")), /Showing the first 500 of 600 rows/);
  const el2 = mount(c, c.table([{ key: "n", label: "N" }], rows.slice(0, 20), { id: "cap2", total: 900 }));
  assert.match(c.text(el2.querySelector(".table-cap")), /Showing 20 of 900 rows/);
  const el3 = mount(c, c.table([{ key: "n", label: "N" }], rows.slice(0, 20), { id: "cap3" }));
  assert.strictEqual(c.text(el3.querySelector(".table-cap")), "", "nothing to say when everything shows");
});

// ── TAB-APPB-018: unreadable money filters ──────────────────────────────────────
test("An unreadable money filter is refused, not treated as no filter", async () => {
  const c = fresh();
  assert.strictEqual(c.moneyUnreadable("1,5g"), true);
  assert.strictEqual(c.moneyUnreadable("5 gold"), true);
  assert.strictEqual(c.moneyUnreadable("0"), false, "a typed 0 is readable");
  assert.strictEqual(c.moneyUnreadable("1.5g"), false);
  assert.strictEqual(c.moneyUnreadable(""), false);
  c.run(`store.set("flip.filters", { strategy: "balanced", minProfit: "1,5g", minRoi: "", maxRisk: "high", minConf: "", short: false })`);
  c.on("GET", "/api/settings", () => ({ json: {} }));
  c.on("GET", "/api/meta", () => ({ json: { strategies: { balanced: { description: "d" } }, profiles: ["balanced"] } }));
  c.on("GET", "/api/flips", () => ({ json: { opportunities: [], rejection_reasons: [] } }));
  const before = c.requests.length;
  const p = await page(c, "flips").catch((e) => { throw e; });
  assert.match(c.text(p), /Couldn't read the minimum profit/);
  assert.ok(!c.requests.slice(before).some((r) => r.url.startsWith("/api/flips?")), "no unfiltered evaluation asked for");
});

// ── TAB-APPA-017: clearing the bankroll clears it in the app ────────────────────
test("Clearing the capital planner's amounts sends null", async () => {
  const c = fresh();
  c.on("POST", "/api/settings", (r) => ({ json: { capital: r.body.capital ?? null, reserve: r.body.reserve ?? null } }));
  const saved = { capital: 500000, reserve: 100000 };
  await c.saveCapital("", "", saved);
  const req = c.requests.find((r) => r.method === "POST" && r.url === "/api/settings");
  assert.ok(req && req.body.capital === null && req.body.reserve === null, JSON.stringify(req && req.body));
  assert.strictEqual(saved.capital, null, "the page's copy follows");
  const n = c.requests.length;
  await c.saveCapital("", "", saved);
  assert.strictEqual(c.requests.length, n, "nothing kept: nothing to send");
});

// ── TAB-APPA-003: a removed event doesn't leave the page on an error ────────────
test("Events: a stored event that no longer exists falls back to the next one", async () => {
  const c = fresh();
  const EV = { event_id: 3, key: "k", name: "Raids", day: Math.floor(Date.now() / 86400000) + 5, categories: "raid_consumables", recurs: null };
  c.on("GET", "/api/events", () => ({ json: [EV] }));
  c.on("GET", "/api/events/3/plan", () => ({ json: { event: EV, recurring: true, items: [] } }));
  c.on("GET", "/api/events/3/playbook", () => ({ json: {} }));
  c.on("GET", /\/api\/events\/88\//, () => ({ status: 404, json: { error: "no such event" } }));
  c.on("GET", "/api/event-schedule", () => ({ status: 500, json: { error: "x" } }));
  c.run(`store.set("event", 88)`);
  await page(c, "events");
  assert.ok(!c.requests.some((r) => r.url.startsWith("/api/events/88/")), "the gone event isn't asked for");
  assert.ok(c.requests.some((r) => r.url.startsWith("/api/events/3/plan")), "the next upcoming one is shown");
  assert.strictEqual(c.run(`store.get("event", 0)`), 3);
});

// ── TAB-APPA-007: the token card's own message ─────────────────────────────────
test("Settings: Access token Save answers in its own card", async () => {
  const c = fresh();
  for (const p of ["/api/status", "/api/settings"]) c.on("GET", p, () => ({ json: { sources: [], diagnostics: [], quality_issues: [], recent_rejections: [] } }));
  const pg = await page(c, "settings");
  const card = pg.querySelectorAll(".card").find((x) => /ACCESS TOKEN|Access token/.test(c.text(x)) && x.querySelector("input[type=password]"));
  const form = card.querySelector("form");
  form.dispatchEvent(new c.Event("submit"));
  assert.match(c.text(card), /Token saved in this browser/);
  const imp = pg.querySelectorAll(".card").find((x) => /Import data/.test(c.text(x)) && x.querySelector("input[type=file]"));
  assert.ok(!/Token saved/.test(c.text(imp)), "not in the Import card");
});

// ── TAB-APPA-014: Send a test says why ──────────────────────────────────────────
test("Notifications: Send a test shows why an enabled channel sent nothing", async () => {
  const c = fresh();
  c.on("GET", "/api/alert-settings", () => ({ json: { enabled: true, mac: true, discord: false, min_profit: 0 } }));
  c.on("POST", "/api/deals/test", () => ({ json: { sent: [], failed: ["Desktop notifications aren't supported on this system (macOS and Windows only)"] } }));
  const el = mount(c, c.notifyCard());
  await c.flush(30);
  btn(c, el, /Send a test/).click();
  await c.flush(30);
  assert.match(toastText(c), /aren't supported on this system/);
  assert.ok(!/enable a channel first/.test(toastText(c)));
});

// ── TAB-APPA-015: header search ─────────────────────────────────────────────────
test("Header search: Enter on an id opens it; Enter on text searches now; no match says so", async () => {
  const c = fresh();
  const input = c.h("input", { id: "finder" }), list = c.h("div", { id: "finder-list" });
  c.document.body.append(input, list);
  c.on("GET", "/api/item-names", (r) => ({ json: /Linen/.test(r.url) ? [{ item_id: 2589, name: "Linen Cloth", priced: true }] : [] }));
  c.setupFinder();
  const key = (k) => input.dispatchEvent(Object.assign(new c.Event("keydown"), { key: k, preventDefault() {} }));
  input.value = "2592"; key("Enter"); await c.flush(10);
  assert.strictEqual(c.location.hash, "#/item/2592");
  input.value = "Linen"; key("Enter"); await c.flush(30);
  assert.strictEqual(c.location.hash, "#/item/2589", "Enter before the debounce still opens the match");
  input.value = "zzzzqqq"; key("Enter"); await c.flush(30);
  assert.match(c.text(list), /No items match/);
});

// ── TAB-APPA-019: a placeholder timestamp isn't "20790 d ago" ──────────────────
test("Characters: a profession seen at a placeholder time reads unknown", async () => {
  const c = fresh();
  c.on("GET", "/api/characters/worth", () => ({ json: { characters: [{ character_id: 1, name: "A", level: 60, professions: [{ name: "Mining", skill: 133, max_skill: 150, observed_at: 1 }] }], account: null } }));
  const p = await page(c, "characters");
  assert.ok(p, "the Characters page rendered");
  assert.ok(!/20\d\d\d d ago/.test(c.text(p)), c.text(p).slice(0, 300));
});

// ── SPEC-1 W1: inventory read age and the incomplete net worth ────────────────
const WORTH_ACCT = (over = {}) => ({ gold: 5000000, gold_known: 1, characters: 1, net_worth: 6000000, stock_value: 1000000, by_basis: {}, basis_labels: {}, note: "n", market_id: M, unpriced_types: 0, ...over });
const WORTH_CHAR = (w) => ({ character_id: 1, name: "Bagless", level: 60, professions: [], inventory: [], known_recipes: 0, sessions: 0, income_30d: 0, gold: 5000000, gold_observed_at: Date.now(), worth: { stock_value: 0, net_worth: 5000000, gold_known: true, by_basis: {}, unpriced_rows: 0, ...w } });
test("Characters: read age per location, never read, incomplete with its basis (SPEC-1 W1)", async () => {
  const c = fresh();
  const two = Date.now() - 2 * 3600000;
  c.on("GET", "/api/characters/worth", () => ({ json: { characters: [WORTH_CHAR({ locations: { bags: { read_at: two }, bank: { read_at: null } }, net_worth_complete: false, net_worth_basis: "not counted: bank never read" })],
    account: WORTH_ACCT({ net_worth_complete: false, net_worth_basis: "not counted: bank never read on 1 character(s)", bags_unread: 0, bank_unread: 1, oldest_read: { location: "bags", read_at: two, character: "Bagless" } }) } }));
  const t = c.text(await page(c, "characters"));
  assert.match(t, /Bags read 2\.0 h ago/);
  assert.match(t, /Bank never read: open the bank, then save/);
  assert.match(t, /Net worth \(incomplete\)/);
  assert.match(t, /Not counted: bank never read on 1 character\(s\)/);
  assert.match(t, /Not counted: bank never read/, "per character too");
  assert.match(t, /Oldest record: bags, 2\.0 h ago\s*\(\s*Bagless\s*\)/);
  const c2 = fresh();
  c2.on("GET", "/api/characters/worth", () => ({ json: { characters: [WORTH_CHAR({ locations: { bags: { read_at: null }, bank: { read_at: two } } })], account: WORTH_ACCT() } }));
  const bags = c2.text(await page(c2, "characters"));
  assert.match(bags, /Bags never read: update the addon, log in, then save/);
  assert.match(bags, /Bank read 2\.0 h ago/);
  assert.ok(!/incomplete|not counted/i.test(bags), "complete: no incomplete label");
});
test("Characters: an older app's payload (no new fields) says nothing about reads and shows no incomplete", async () => {
  const c = fresh();
  c.on("GET", "/api/characters/worth", () => ({ json: { characters: [WORTH_CHAR({})], account: WORTH_ACCT() } }));
  const t = c.text(await page(c, "characters"));
  assert.ok(!/never read|Bags read|Bank read|incomplete|not counted/i.test(t), t.slice(0, 400));
  assert.match(t, /Net worth/);
});
test("Desk strip: net worth tip and a visible note say incomplete; legacy account does not", () => {
  const c = fresh();
  const f = (acct) => c.deskFigures({ worth: { account: acct }, portfolio: null, auctions: null, cart: null, ledger: null }).find((x) => x.key === "total");
  const lb = f({ gold: 1, gold_known: 1, net_worth: 5, net_worth_complete: false, net_worth_basis: "not counted: bags never read on 2 character(s)" });
  assert.match(lb.tip, /Not counted: bags never read on 2 character\(s\)/);
  assert.strictEqual(lb.note, "incomplete");
  const old = f({ gold: 1, gold_known: 1, net_worth: 5 });
  assert.ok(!/incomplete|not counted/i.test(old.tip) && !old.note);
  assert.ok(!/incomplete|not counted/i.test(f({ gold: 1, gold_known: 1, net_worth: 5, net_worth_complete: true }).tip));
});

// ── The data repo while another price source is in charge ─────────────────────
test("Shared data repo: skipped shows as standing by with the reason, not as a problem", async () => {
  const c = fresh();
  c.on("GET", "/api/hub", () => ({ json: { repo: "o/r", default_repo: "o/r", enabled: true, last: { state: "skipped", skipped: "market prices come from Umbral Market (market.source = umbral)", at: Date.now() } } }));
  const el = mount(c, c.run("hubCard")());
  await c.flush(40);
  const t = c.text(el);
  assert.match(t, /standing by/);
  assert.match(t, /Not in use now: market prices come from Umbral Market/);
  assert.ok(!/problem|undefined/.test(t), t.slice(0, 300));
});

// ── TAB-APPB-013: Swing "Beat naive by" sorts by what it shows ──────────────────
test("Swing: Beat naive by sorts by the shown percent", async () => {
  const c = fresh();
  const bt = (skill) => ({ horizon_days: 3, points: 9, mae_pct: 4, naive_mae_pct: 6, skill, coverage80: 0.8 });
  const opp = (k, skill) => ({ item_key: k, name: "I" + k, buy_below: 100, units: 1, cost: 100, expected_sell: 150, sell_lo: 120, sell_hi: 180,
    expected_profit: 40, prob_profit: 0.7, model: "trend", backtest: bt(skill), data_as_of: Date.now(), avg_cost: 100, conf: 0.6, age: 60, basis: "live", flags: [] });
  c.on("GET", "/api/swing", () => ({ json: { horizon_days: 3, cut_rate: 0.05, evaluated: 3, opportunities: [opp("1", 0.9), opp("2", 0.3), opp("3", 0.6)],
    deposit_note: "", skipped: [], backtest: null, rules: { min_prob: 0.6, min_roi: 0.1, capture: 0.25, min_days: 21 },
    history: { house_days: 30, required_days: 21, short: false }, funnel: [], near_misses: [] } }));
  const p = await page(c, "swing");
  const th = p.querySelectorAll("th").find((x) => c.text(x) === "Beat naive by");
  th.dispatchEvent(new c.Event("click"));
  const shown = p.querySelectorAll("table").pop().querySelectorAll("tbody tr").map((tr) => c.text(tr.querySelectorAll("td")[10]));
  assert.deepStrictEqual(shown, ["70%", "40%", "10%"], "descending by what's shown");
});

// ── TAB-APPB-014: "Added N" counts what the cart took ───────────────────────────
test("Adding several lines: no success toast when the cart refused them all", async () => {
  const c = fresh();
  c.on("POST", "/api/cart", () => ({ json: { items: [] } }));
  const n = c.cartAddMany([{ group: "shuffle", id: 2772, name: "Iron Ore", q: 1, max: 100, from: null, to: "" }]);
  assert.strictEqual(n, 0);
  assert.match(toastText(c), /can't tell which house/, "the cart's own reason stays");
  assert.strictEqual(c.run("addedOf")(2, 3), "Added 2 of 3 items");
  assert.strictEqual(c.run("addedOf")(1, 1), "Added 1 item");
});

// ── TAB-APPC-010: Remove… says what came off ────────────────────────────────────
test("Tracker Remove…: more than is open is refused, not toasted as removed", async () => {
  const c = fresh();
  let done = 0;
  c.on("POST", "/api/tracker/remove", () => ({ json: { ok: true } }));
  const cell = mount(c, c.removalCell("flip", { item_id: 2772, name: "Test Ore", qty: 40 }, { used: "Used" }, () => { done++; }));
  btn(c, cell, /Remove…/).dispatchEvent(Object.assign(new c.Event("click"), { stopPropagation() {} }));
  cell.querySelector("input[type=number]").value = "999";
  btn(c, cell, /^Remove$/).click();
  await c.flush(20);
  assert.match(toastText(c), /from 1 to 40/);
  assert.ok(!c.requests.some((r) => r.url === "/api/tracker/remove"), "nothing sent");
  cell.querySelector("input[type=number]").value = "40";
  btn(c, cell, /^Remove$/).click();
  await c.flush(20);
  assert.match(toastText(c), /^40 × Test Ore taken off/);
  assert.strictEqual(done, 1);
});

// ── TAB-APPC-011: Flip Tracker counts same-house resales too ───────────────────
test("Flip Tracker: the Realised card also gives the total with same-house resales", async () => {
  const c = fresh();
  const S = (n, p) => ({ flips: n, units: n, cost: 100, profit: p, roi: 0.1, avg_days_held: 1, wins: n });
  c.on("GET", "/api/flip-tracker", () => ({ json: { days: 14, cross: S(0, 0), all: S(1, 1088), flips: [{ item_id: 1, name: "X", kind: "resale", qty: 1, cost: 100, profit: 1088, sold: Date.now(), bought: Date.now(), days_held: 1, bought_at: M, sold_at: M }],
    open: [], removed: [], reasons: {}, open_cost: 0, open_expected: 0, notes: [] } }));
  c.on("GET", "/api/flip-tracker?days=90", () => ({ json: { flips: [] } }));
  const p = await page(c, "tracker");
  assert.match(c.text(p.querySelector(".tracker-all")), /All flips incl\. same-house resales: .*in 1 sale/);
});

// ── TAB-APPC-009: Projected says when materials have no price ──────────────────
test("Disenchant Tracker: projected values say partial when materials are unpriced", async () => {
  const c = fresh();
  const sum = { count: 2, cost: 1000, cost_known: 2, cost_estimated: 0, cost_unknown: 0, item_unknown: 0, no_mats: 0, realised: 19000, projected: 0,
    value: 19000, cost_sold: 1000, realised_profit: 18000, realised_roi: 18, projected_profit: 18000, projected_roi: 18, unpriced: 2, mats: {} };
  c.on("GET", "/api/disenchant-tracker", () => ({ json: { days: 60, summary: sum, windows: { 30: sum }, items: [], events: [], materials: [], bands: [], table: "t", min_band_n: 10, characters: [], notes: [], filters: {} } }));
  const p = await page(c, "detracker");
  await c.flush(40);
  assert.ok(p.querySelector(".de-partial"), c.text(p).slice(0, 500));
  assert.match(c.text(p.querySelector(".de-partial")), /partial: 2 disenchant\(s\) have unsold materials with no price/);
  assert.match(c.text(p), /\(partial\)/, "the period table says so too");
});

// ── TAB-APPC-018: Everloot failure in plain words ───────────────────────────────
test("Routes: an old raw Everloot error reads as a plain message", async () => {
  const c = fresh();
  c.on("GET", "/api/world", () => ({ json: { maps: [], zones: [], nodes: [], mobs: [], counts: {} } }));
  c.on("GET", "/api/characters", () => ({ json: [] }));
  c.on("GET", "/api/everloot", () => ({ json: { enabled: true, has_key: true, sync: { state: "waiting", offset: 0, total: 0, message: "Everloot unavailable (<urlopen error Tunnel connection failed: 403>); retrying next hour" } } }));
  const p = await page(c, "routes");
  const t = c.text(p);
  assert.ok(!/Everloot:\./.test(t) && !/urlopen/.test(t), t.slice(0, 400));
});

// ── TAB-APPA-020 (2): no native confirm() ──────────────────────────────────────
test("No blocking native confirm(): the in-page dialog everywhere", () => {
  const src = require("fs").readFileSync(process.env.GI_APP_JS || require("path").join(__dirname, "..", "..", "web", "app.js"), "utf8");
  assert.ok(!/[^.\w]confirm\(/.test(src.replace(/confirmBox\(/g, "")), "a native confirm() is left");
});

// ── TAB-APPA-020 (5): one Advisor question at a time ───────────────────────────
test("Advisor: Ask can't start a second request while one is in flight", async () => {
  const c = fresh();
  c.run("state.chars = []");
  let release;
  c.on("POST", "/api/advisor/chat", () => new Promise((res) => { release = () => res({ json: { conversation_id: 1, answer: "ok", mode: "rule_based", tool_calls: [], grounding: { unverified: [] } } }); }));
  c.on("GET", "/api/characters", () => ({ json: [] }));
  c.on("GET", "/api/meta", () => ({ json: { strategies: {}, profiles: ["balanced"] } }));
  const p = await page(c, "advisor");
  const box = p.querySelector("textarea") || p.querySelector("input");
  const form = p.querySelectorAll("form").pop();
  box.value = "one"; form.dispatchEvent(new c.Event("submit"));
  box.value = "two"; form.dispatchEvent(new c.Event("submit"));
  await c.flush(10);
  assert.strictEqual(c.requests.filter((r) => r.url === "/api/advisor/chat").length, 1);
  release(); await c.flush(10);
});

// ── TAB-APPB-019: AH -> vendor + Cart limit rounds up ──────────────────────────
test("Vendor Flips AH -> vendor: the cart's price limit is rounded up from the exact unit", async () => {
  const c = fresh();
  c.on("GET", "/api/vendor-flips", () => ({ json: { scan_at: Date.now(), cut_rate: 0.05, notes: [], vendor_to_ah: [],
    ah_to_vendor: [{ item_id: 2589, name: "Linen Cloth", units: 10, cheapest: 12.4, max_unit: 12.4, vendor_sell: 20, cost: 124, profit: 76, roi: 0.6, conf: 0.9, age: 60, basis: "live", flags: [] }] } }));
  const p = await page(c, "vendorflips");
  const b = btn(c, p, /\+ Cart/);
  assert.match(b.title, /paying up to 13c each/, b.title);
});

// ── TAB-APPA-012: price alerts name the item and the house ─────────────────────
test("Intel price alerts: item name and the other house shown", async () => {
  const c = fresh();
  c.run("state.status = { markets: [] }");
  const mk = (o) => ({ alert_id: 1, market_id: M, item_key: "9000001", name: "Test Ore", quality: 1, direction: "below", threshold: 800, last_triggered_at: null, ...o });
  c.on("GET", "/api/flips", () => ({ json: { signals: [], opportunities: [] } }));
  for (const p of ["/api/watchlist", "/api/hours"]) c.on("GET", p, () => ({ json: p === "/api/hours" ? { buckets: [] } : [] }));
  c.on("GET", "/api/alerts", () => ({ json: [mk(), mk({ alert_id: 2, market_id: "forever.us.pvp.neutral" })] }));
  c.on("GET", /\/api\/signals\//, () => ({ json: { rows: [] } }));
  const p = await page(c, "intel").catch((e) => ({ err: e }));
  if (p.err) throw p.err;
  const t = c.text(p.querySelectorAll(".card").find((x) => /Price alerts/.test(c.text(x))));
  assert.match(t, /Test Ore/);
  assert.ok(!/9000001 ·|^9000001/.test(t), t);
});

// ── small wording/label fixes, checked in the page source (TAB-APPC-013, -019, -021, -015, TAB-APPB-010,
// TAB-PAR-009, TAB-APPA-020 (4)) ───────────────────────────────────────────────
test("Small labels: crafting empty tab, own-cost reagents, vendor wording, recipe reset, Ended filter, cross ROI note", () => {
  const src = require("fs").readFileSync(process.env.GI_APP_JS || require("path").join(__dirname, "..", "..", "web", "app.js"), "utf8");
  assert.match(src, /No priced recipes in this list/, "APPC-013");
  assert.match(src, /x\.method === "user"/, "APPC-019: your own cost isn't an AH buy");
  assert.match(src, /x\.house === "vendor" \? "Vendors"/, "APPC-021: no 'a vendor 2.0s'");
  assert.match(src, /Reset to database/, "APPC-015");
  assert.match(src, /\["ended", "Ended"\]/, "APPB-010");
  assert.match(src, /before market impact and the deposit/, "PAR-009");
  assert.match(src, /A resistance playbook is for raids/, "APPA-020 (4)");
});

(async () => {
  let failed = 0;
  for (const [name, fn] of tests) {
    try { await fn(); console.log("PASS " + name); } catch (e) { failed++; console.log("FAIL " + name + "\n  " + (e && e.stack || e)); }
  }
  console.log(`${tests.length - failed}/${tests.length} passed`);
  process.exit(failed ? 1 : 0);
})();
