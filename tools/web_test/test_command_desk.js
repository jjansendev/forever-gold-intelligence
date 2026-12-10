// Trading Desk as command centre (0.24.0, overhaul slice 1): Best actions first with one line a row, arrow keys,
// Start session (the addon's Guided session rules: into the cart, never a buy), the board's one-chip limit reasons,
// one confidence per row (conf_effective; stale never "High"), days spelled out, the side column (market movers with
// their evidence class, open positions, next events, alerts) and no KPI row repeating the account strip.
// Synthetic payloads (invented numbers). Usage: node tools/web_test/test_command_desk.js
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const mount = (c, el) => { c.document.body.append(el); return el; };
const box = (c, kids) => mount(c, c.h("div", {}, ...[].concat(kids)));
const app = () => { const c = loadApp(); c.run("state.market = 'forever.us.pvp.horde'"); return c; };
const NOW = Date.now();
const H = "forever.us.pvp.horde";
const keydown = (c, el, k) => { const e = new c.Event("keydown", { key: k, bubbles: true }); el.dispatchEvent(e); return e; };

const ACT = (n, over = {}) => ({ id: `flip:${n}:${H}>${H}`, kind: "flip", label: "Flip", page: "flipping", item_key: String(n), name: "Sample " + n,
  score: 1000 * n, score_rank: n, profit: 9000, p10: 3000, days: 1.5, cost: 20000, qty: 5, conf: 0.8, conf_effective: 0.8, stale: false,
  opp: { action: `Buy 5 of ${n}`, rank_reason: `#${n}: reason`, age_s: 600, basis: "live", flags: [] },
  stops: { expires: { value: NOW + 3600000, expired: false } },
  cart: { group: "flip", item_key: String(n), q: 5, max: 4000, from: H, to: H, sell: 6000 },
  funding: { fits: true, left_after: 100000, note: "fits after the actions above" },
  score_parts: { ev: 9000, p10: 3000, risk_haircut: 3000, ce: 6000, t: 1.5, q: 0.8, conf: 0.8, score: 1000 * n, lambda: 0.5, risk: "balanced" }, ...over });
const BEST = (over = {}) => ({ market_id: H, actions: [], eligible: 0, unranked: [], unranked_reasons: [], ineligible: [], needs_recipe: [], score_unit: "copper a day",
  capital: { copper: 500000, basis: "gold snapshot", per_trade_cap: 125000 }, prefs: { risk: "balanced", objective: "gold_per_day", min_conf: 0.4, max_days: 7, max_trade_share: 0.25, basis: {} },
  notes: ["Estimates, never guarantees."], errors: {}, empty_reason: null, ...over });

test("Start session plans like the addon's Guided session: cart lines best first; crafts, expired, unfunded and in-cart rows skipped with reasons", () => {
  const c = app();
  const craft = ACT(2, { kind: "craft", label: "Craft", cart: null });
  const old = ACT(3, { stops: { expires: { value: NOW - 1, expired: true } } });
  const poor = ACT(4, { funding: { fits: false } });
  const stale = ACT(6, { stale: true });
  const acts = [ACT(1), craft, old, poor, ACT(5), stale];
  const plan = c.sessionPlan(acts, (line) => line.id === 5);
  assert.deepStrictEqual(JSON.parse(JSON.stringify(plan.add.map((x) => x.row.score_rank))), [1], "only row 1 goes in");
  const why = Object.fromEntries(plan.skip.map((x) => [x.row.score_rank, x.why]));
  assert.ok(/recipe's reagents/.test(why[2]) && /rescan/.test(why[3]) && /not enough gold/.test(why[4]) && /already in your cart/.test(why[5]) && /rescan/.test(why[6]), JSON.stringify(why));
  assert.strictEqual(plan.add[0].line.max, 4000, "the row's own buy limit"); assert.strictEqual(plan.add[0].line.q, 5);
  const many = c.sessionPlan(Array.from({ length: 10 }, (_, i) => ACT(i + 1)), () => false);
  assert.strictEqual(many.add.length, 8, "at most the addon's 8 steps"); assert.strictEqual(many.skip.length, 2);
});

test("Start session puts the lines in the cart, reports added and skipped, and never asks the server to buy", async () => {
  const c = app();
  c.on("GET", /^\/api\/opportunities\/best/, () => ({ json: BEST({ actions: [ACT(1), ACT(2, { kind: "craft", label: "Craft", cart: null })], eligible: 2 }) }));
  c.on("GET", "/api/cart", () => ({ json: { items: [], rev: 1 } }));
  c.on("POST", "/api/cart", (req) => ({ json: { items: req.body.items, rev: 2 } }));
  mount(c, c.h("div", { id: "toast" }));
  const el = mount(c, c.bestActionsPanel()); await c.flush(40);
  const btn = el.querySelector("[data-start-session]");
  assert.ok(btn && !btn.disabled, "enabled once actions arrived");
  btn.click(); await c.flush(40);
  const rep = el.querySelector("[data-session-report]");
  assert.ok(/Added 1 trade to the cart: Sample 1/.test(c.text(rep)) && /Nothing is bought here/.test(c.text(rep)), c.text(rep));
  assert.ok(/Skipped Sample 2: craft: its cart is the recipe's reagents/.test(c.text(rep)), c.text(rep));
  assert.strictEqual(c.run("Cart.items.length"), 1);
  const posts = c.requests.filter((r) => r.method === "POST").map((r) => r.url);
  assert.ok(posts.length && posts.every((u) => u === "/api/cart"), "only the cart is saved: " + posts.join(","));
  assert.ok(!c.requests.some((r) => /buy|purchase|bid/i.test(r.url)), "no buy request of any kind");
  // nothing to start: the button is off
  const c2 = app();
  c2.on("GET", /^\/api\/opportunities\/best/, () => ({ json: BEST({ empty_reason: "every profitable row fails a gate (see ineligible)" }) }));
  const el2 = mount(c2, c2.bestActionsPanel()); await c2.flush(40);
  assert.ok(el2.querySelector("[data-start-session]").disabled);
});

test("Best actions: one line a row (rank, strategy, item, confidence, expected, worst likely, days, score, action); the limits fold into one line", () => {
  const c = app();
  const v = box(c, c.bestActionsView(BEST({ actions: [ACT(1), ACT(2), ACT(3)], eligible: 3 })));
  const t = v.querySelector("table[data-rec]");
  const heads = t.querySelectorAll("thead th").map((th) => c.text(th));
  assert.strictEqual(heads.slice(0, 6).join("|"), "Action|Conf.|Expectedest.|Worst likely*|Days|Score (risk-adj.)*");
  const row = t.querySelector("tbody tr");
  assert.ok(row.querySelector(".act-line") && /#1/.test(c.text(row)) && row.querySelector(".trust"), "rank, badge");
  assert.strictEqual(row.querySelectorAll("td").length, 7, "action, confidence, expected, worst likely, days, score, button");
  assert.ok(row.querySelector("th, td").querySelector("[data-reason]"), "why and stops behind the row's dot");
  assert.ok(row.querySelector(".tag-est") === null && t.querySelector("thead .tag-est"), "the estimate tag on the Expected header");
});

test("Best actions: Up / Down move between rows, Enter opens the drill-down, Escape closes it and keeps the row focused", () => {
  const c = app();
  const v = box(c, c.bestActionsView(BEST({ actions: [ACT(1), ACT(2), ACT(3)], eligible: 3 })));
  const tbody = v.querySelector("table[data-rec] tbody");
  const rows = () => tbody.children.filter((r) => r.classList.contains("clickable"));
  rows()[0].focus();
  keydown(c, rows()[0], "ArrowDown");
  assert.strictEqual(c.document.activeElement, rows()[1], "down");
  keydown(c, rows()[1], "ArrowUp");
  assert.strictEqual(c.document.activeElement, rows()[0], "up");
  keydown(c, rows()[0], "End");
  assert.strictEqual(c.document.activeElement, rows()[2], "end");
  keydown(c, rows()[2], "Enter");
  assert.ok(tbody.children.some((r) => r.classList.contains("detail")) && rows()[2].getAttribute("aria-expanded") === "true", "opened");
  assert.ok(tbody.querySelector("tr.detail .score-parts") && tbody.querySelector("tr.detail [data-detail-why]"), "score parts and the plan/why in the drill-down");
  keydown(c, rows()[2], "Escape");
  assert.ok(!tbody.children.some((r) => r.classList.contains("detail")) && rows()[2].getAttribute("aria-expanded") === "false", "closed");
  assert.strictEqual(c.document.activeElement, rows()[2], "focus stays on the row");
  keydown(c, rows()[2], "ArrowDown");
  assert.strictEqual(c.document.activeElement, rows()[2], "no row below the last");
});

test("Nothing eligible: the empty state names what blocks most rows (counted) and links to the full board", () => {
  const c = app();
  const inel = [1, 2, 3].map((n) => ({ id: "craft:" + n, kind: "craft", name: "R" + n, profit: 100, cost: 50, failed: ["confidence", "fresh"],
    reasons: ["confidence: confidence 0.03 (minimum 0.40)", "fresh: the prices are 67.9 h old: past the 12 h a scan stays current; rescan first"] }));
  inel.push({ id: "flip:9", kind: "flip", name: "F", profit: 100, cost: 50, failed: ["days"], reasons: ["days: 9 days until the gold is back (limit 7)"] });
  const v = box(c, c.bestActionsView(BEST({ ineligible: inel, empty_reason: "every profitable row fails a gate (see ineligible)" })));
  const st = v.querySelector("[data-empty-reason]");
  const lines = st.querySelectorAll("[data-blocker]").map((li) => c.text(li));
  assert.strictEqual(lines.length, 3);
  assert.ok(/^3 rows: prices are stale/.test(lines[0]) && /^3 rows: confidence below your minimum$/.test(lines[1]), "counted; on a tie the root cause (stale data) first: " + lines.join("|"));
  assert.ok(lines.some((l) => /^1 row: take longer to sell than your limit$/.test(l)), lines.join("|"));
  assert.ok(st.querySelector("[data-full-list]"), "a link to the full board");
  assert.ok(!v.querySelector("table[data-rec]"));
});

test("Board limits chip: one short reason ('fails: stale 68 h +1'), every reason on hover and focus", () => {
  const c = app();
  const short = c.run("gateShort");
  assert.strictEqual(short(["confidence: confidence 0.03 (minimum 0.40)", "fresh: the prices are 67.9 h old: past the 12 h a scan stays current; rescan first"]), "stale 68 h +1");
  assert.strictEqual(short(["confidence: confidence 0.03 (minimum 0.40)"]), "confidence 0.03 < 0.40");
  assert.strictEqual(short(["days: 9 days until the gold is back (limit 7)"]), "9 d > 7 d");
  assert.strictEqual(short(["trade_share: 40% of your gold (limit 25%)"]), "40% of your gold > 25%");
  assert.strictEqual(short(["capital: needs 5.00g but you have 1.00g (x)"]), "not enough gold");
  const chip = mount(c, c.gateLine({ why: "fails your limits", reasons: ["fresh: the prices are 67.9 h old: past the 12 h a scan stays current; rescan first"] }));
  assert.strictEqual(c.text(chip), "fails: stale 68 h");
  assert.ok(chip.getAttribute("tabindex") === "0" && /67\.9 h old/.test(chip.getAttribute("data-tip")) && chip.hasAttribute("data-gate-fail"));
});

test("One confidence per row: the board shows conf_effective with its age; a stale row never reads High", async () => {
  const c = app();
  const row = { id: "craft:9100002:h>h", kind: "craft", label: "Craft", page: "crafting", item_key: "9100002", name: "Sample Healing Potion", plan: "make it",
    gpd: 2522, profit: 2416, p10: 2167, days: 1, days_note: "assumed 1 day", cost: 3300, gpd_k: 760, conf: 0.733, conf_effective: 0.03, stale: true,
    conf_basis: { built: 0.733, decay: 0.041, age_s: 244000, stale: true }, cart: null };
  c.on("GET", "/api/opportunities", () => ({ json: { rows: [row], labels: { craft: "Craft" }, counts: { craft: 1 }, total: 1, measure: "gold per day", notes: [], built_at: NOW } }));
  c.on("GET", "/api/track-record", () => ({ json: { strategies: [], notes: [], min_resolved: 10 } }));
  const parts = await c.opportunitiesParts();
  const board = mount(c, parts.board);
  const badge = board.querySelector("tbody .trust");
  assert.ok(badge && +badge.getAttribute("data-conf") === 0.03 && /Low/.test(c.text(badge)) && !/High/.test(c.text(badge)), c.text(badge));
  assert.ok(/days old/.test(c.text(badge)) && badge.classList.contains("t-stale"), "its age, and stale");
  assert.ok(/Built at 0\.73, aged ×0\.041/.test(badge.querySelector(".t-conf").getAttribute("title")), "the parts in the tip");
  // the client-side confidence filter uses the same figure
  assert.ok(!/High/.test(c.text(board.querySelector("tbody"))));
  // the trust badge itself (shared rule with the addon, UI review H1): stale data keeps its level word, carries a
  // "stale" marker with its age, and its colour is capped at amber; the word is never "Stale" in a level colour
  const b = mount(c, c.trustBadge({ conf: 0.9, age: 90000, flags: ["stale"] }, { compact: true }));
  assert.strictEqual(c.text(b.querySelector(".t-conf")), "High");
  assert.ok(b.querySelector(".t-flag-stale") && /1 day|25 h|h ago|d ago/.test(c.text(b.querySelector(".t-age"))), c.text(b));
  assert.ok(b.classList.contains("t-capped") && b.classList.contains("t-stale"), "a stale High badge is capped at amber");
  const med = mount(c, c.trustBadge({ conf: 0.5, age: 90000, flags: ["stale"] }, { compact: true }));
  assert.ok(c.text(med.querySelector(".t-conf")) === "Medium" && med.classList.contains("t-capped"));
  const low = mount(c, c.trustBadge({ conf: 0.2, age: 90000, flags: ["stale"] }, { compact: true }));
  assert.ok(c.text(low.querySelector(".t-conf")) === "Low" && !low.classList.contains("t-capped"), "Low stays red");
  const css = require("fs").readFileSync(require("path").join(__dirname, "../../web/app.css"), "utf8");
  // the addon's order: level word, "stale", the age ("High · stale · 25 h ago")
  assert.deepStrictEqual(JSON.parse(JSON.stringify(b.querySelectorAll("span").map((x) => x.className))).slice(0, 3), ["t-conf", "t-flag t-flag-stale", "t-age"]);
  assert.ok(/^High confidence, stale, /.test(b.getAttribute("aria-label")) && /^High; stale; /.test(b.getAttribute("data-csv")), b.getAttribute("aria-label"));
  const un = mount(c, c.trustBadge({ age: 90000, flags: ["stale"] }, { compact: true }));
  assert.ok(c.text(un.querySelector(".t-conf")) === "Unrated" && un.classList.contains("t-capped"), "stale Unrated is amber");
  assert.ok(!mount(c, c.trustBadge({ age: 60, flags: [] }, { compact: true })).classList.contains("t-capped"), "fresh Unrated stays muted");
  assert.ok(/\.trust\.t-capped \.t-flag-stale \{[^}]*color: var\(--warn\)/.test(css), "the stale marker is amber when capped");
  const fresh = mount(c, c.trustBadge({ conf: 0.9, age: 60, flags: [] }, { compact: true }));
  assert.ok(!fresh.classList.contains("t-capped") && !c.text(fresh).includes("stale"));
  // the colour: .t-capped paints the word --warn, and comes after the level colours (same specificity, so it wins)
  const css2 = require("fs").readFileSync(require("path").join(__dirname, "../../web/app.css"), "utf8");
  const cap = css2.search(/\.trust\.t-capped \.t-conf \{[^}]*color: var\(--warn\)/), hi = css2.indexOf(".trust.t-high .t-conf {"), lo = css2.indexOf(".trust.t-low .t-conf {");
  assert.ok(cap > hi && hi >= 0 && cap > lo, "the cap rule paints --warn and follows the level rules");
});

test("Days: an assumed figure is spelled out ('1 d assumed', the note on focus), never '1*'", () => {
  const c = app();
  const d = mount(c, c.daysCell({ days: 1, days_note: "assumed 1 day" }));
  assert.ok(/^1 d assumed$/.test(c.text(d)) && !/\*/.test(c.text(d)), c.text(d));
  assert.ok(d.getAttribute("tabindex") === "0" && /assumed 1 day/.test(d.getAttribute("data-tip")));
  assert.strictEqual(c.text(mount(c, c.daysCell({ days: 0.6 }))), "0.6 d");
  assert.strictEqual(c.text(mount(c, c.daysCell({ days: null }))), "n/a");
});

test("Market movers: each signal says what it rests on (estimate, speculative, observed) and the age of stale data", async () => {
  const c = app();
  const old = NOW - 70 * 3600000;
  c.on("GET", /^\/api\/signals\/dips/, () => ({ json: { items: [{ item_key: "1", name: "Dip Item", below_average: 0.3, observed_at: old }], breaks: [{ item_key: "4", name: "Broken", observed_at: NOW }], snapshot_at: old } }));
  c.on("GET", /^\/api\/signals\/shortage/, () => ({ json: { items: [{ item_key: "2", name: "Short Item", ratio: 0.3 }], snapshot_at: NOW } }));
  c.on("GET", /^\/api\/signals\/demand-jumps/, () => ({ json: { items: [{ item_key: "3", name: "Jump Item", ratio: 2.4, observed_at: NOW }] } }));
  const out = box(c, await c.marketMovers([{ item_key: "5", name: "Riser", trend_7d: 0.1 }]));
  const li = (k) => out.querySelector(`[data-mover=${k.toLowerCase().replace(/\W+/g, "-")}]`);
  assert.ok(li("Dip").querySelector(".tag-est") && li("Dip").querySelector("[data-mover-stale]") && /stale · data 3 days? ago|stale · data \d+ (h|d)/.test(c.text(li("Dip"))), c.text(li("Dip")));
  assert.ok(li("Sales jump").querySelector(".tag-spec") && /speculative/.test(c.text(li("Sales jump"))), "sales jumps may be relists: speculative");
  assert.ok(li("Shortage").querySelector(".tag-est") && li("Break").querySelector(".tag-act") && li("Riser 7d").querySelector(".tag-act"));
  // nothing at all: an empty state, not an empty list
  const c2 = app();
  for (const p of ["dips", "shortage", "demand-jumps"]) c2.on("GET", new RegExp("^/api/signals/" + p), () => ({ json: { items: [] } }));
  assert.ok(/No strong signal/.test(c2.text(box(c2, await c2.marketMovers([])))));
});

test("Open positions: count, cost, value at live prices (unpriced left out and said), never 0 for unknown", () => {
  const c = app();
  const v = box(c, c.positionsSummary({ positions: [{ status: "open", item_key: "1", name: "A", quantity: 2, cost: 10000, current_value: 15000, unrealized: 5000 },
    { status: "open", item_key: "2", name: "B", quantity: 1, cost: 3000, current_value: null, unrealized: null }, { status: "closed", cost: 1 }] }));
  assert.ok(/Open2/.test(c.text(v).replace(/\s+/g, "")) && /1 of 2 without a live price are left out/.test(c.text(v)), c.text(v));
  const none = box(c, c.positionsSummary({ positions: [{ status: "open", item_key: "2", name: "B", quantity: 1, cost: 3000, current_value: null, unrealized: null }] }));
  assert.ok(/no live price/.test(c.text(none)) && /unknown/.test(c.text(none)) && !/\b0c\b/.test(c.text(none)), c.text(none));
  assert.ok(/No open positions/.test(c.text(box(c, c.positionsSummary({ positions: [] })))));
});

test("The Desk: Best actions is the first panel, no KPI row repeats the strip, the side column holds movers, positions, events and alerts", async () => {
  const c = app();
  c.on("GET", /^\/api\/overview/, () => ({ json: { alerts: [], movers: [], next_events: [{ event_id: 1, name: "Faire (x)", days_until: 2 }], profession_performance: [], total_gold: 1, daily_net: 0 } }));
  c.on("GET", /^\/api\/ledger/, () => ({ json: { day: { net: 0, transactions: 0 }, week: { net: 100, transactions: 1 }, month: { net: 100, transactions: 1 } } }));
  c.on("GET", /^\/api\/opportunities\/best/, () => ({ json: BEST({ actions: [ACT(1)], eligible: 1 }) }));
  c.on("GET", /^\/api\/opportunities\?/, () => ({ json: { rows: [], labels: {}, counts: {}, total: 0, notes: [], built_at: NOW } }));
  c.on("GET", "/api/track-record", () => ({ json: { strategies: [], notes: [], min_resolved: 10 } }));
  c.on("GET", /^\/api\/briefing/, () => ({ json: { lines: [] } }));
  c.on("GET", "/api/deals", () => ({ json: { deals: [] } }));
  c.on("GET", "/api/portfolio", () => ({ json: { positions: [] } }));
  for (const p of ["dips", "shortage", "demand-jumps"]) c.on("GET", new RegExp("^/api/signals/" + p), () => ({ json: { items: [] } }));
  c.on("GET", "/api/cart", () => ({ json: { items: [] } }));
  const page = mount(c, await c.run("routes.desk.fn")());
  await c.flush(60);
  assert.ok(!page.querySelector(".metric-row"), "no Total gold / Daily / Weekly / Monthly tiles: they are in the account strip");
  const main = page.querySelector(".desk-col");
  assert.ok(main.children[0].classList.contains("best-actions"), "Best actions first");
  assert.ok(/Opportunity board/.test(c.text(main.children[1].querySelector(".panel-head"))));
  const side = page.querySelector(".desk-side");
  const heads = side.querySelectorAll(".panel-head h3").map((x) => c.text(x).replace(/i$/, ""));
  assert.strictEqual(heads.slice(0, 4).join("|"), "Market movers|Open positions|Next events|Alerts");
  assert.ok(/Faire/.test(c.text(side)) && /in 2 d/.test(c.text(side)));
});

(async () => {
  let fail = 0;
  for (const [name, fn] of tests) {
    try { await fn(); console.log("ok   " + name); } catch (e) { fail++; console.log("FAIL " + name + "\n     " + (e && e.stack || e)); }
  }
  console.log(`${tests.length - fail}/${tests.length} passed`);
  process.exit(fail ? 1 : 0);
})();
