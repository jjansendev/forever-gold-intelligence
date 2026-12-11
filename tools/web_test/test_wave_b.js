// 0.25.0 wave B pages (web/app.js): weekly patterns (house page and the item's weekly profile), missed deals, alts &
// idle stock, session plan, data health, the undercut model check on the Scorecard, the post-price card's ranking line,
// and where each page sits in the navigation. Synthetic payloads in the shapes the backend returns (SYNTHETIC: no
// real prices or characters). Usage: node tools/web_test/test_wave_b.js
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const app = () => { const c = loadApp(); c.run("state.market = 'forever.us.pvp.horde'"); return c; };
const mount = (c, el) => { c.document.body.append(el); return el; };
// [attr="a value with spaces"] (the test DOM's selector splits on spaces)
const byAttr = (el, attr, val) => el.querySelectorAll(`[${attr}]`).find((x) => x.getAttribute(attr) === val) || null;
const page = async (c, name, arg) => mount(c, await c.run("routes")[name].fn(arg || ""));
const NOW = Date.now();
const days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

// ── weekly patterns ────────────────────────────────────────────────────────────────────────────────────────────
const HIST = (d, hh) => ({ daily_days: d, daily_weeks: d / 7, hourly_days: hh, hourly_weeks: hh / 7 });
const PAT = { buy_bucket: 1, buy_window: "Tue", buy_rel: -0.061, sell_bucket: 5, sell_window: "Sat", sell_rel: 0.072, spread: 0.1416, spread_ci90: [0.071, 0.208],
  net_after_cut: 0.0845, net_ci90: [0.017, 0.148], cut: 0.05, weeks: 6, hold_days: 4, p: 0.005, deposit: null, deposit_note: "not included: Forever's deposit formula is not confirmed",
  evidence: "observed pattern", profitable_after_cut: true, confidence: 0.667 };
const dow = (rels, weeks, pattern = null, extra = {}) => ({ buckets: rels.map((r, i) => ({ bucket: i, label: days[i], rel: r, weeks: weeks[i] })), weeks: Math.max(...weeks),
  max_bucket_weeks: Math.max(...weeks), pattern, p: pattern ? pattern.p : null, status: "tested", verdict: pattern ? "pattern" : "no weekly pattern worth timing (best to worst 0.5%, under 2%)", ...extra });
const how = (weeks) => ({ buckets: Array.from({ length: 28 }, (_, b) => ({ bucket: b, label: `${days[Math.floor(b / 4)]} ${String((b % 4) * 6).padStart(2, "0")}:00-${String((b % 4) * 6 + 6).padStart(2, "0")}:00`, rel: weeks ? (b % 3 - 1) / 100 : null, weeks: weeks ? (b % 2 ? 2 : 4) : 0 })),
  status: weeks ? "tested" : "not_enough_weeks", verdict: weeks ? "no reliable weekly pattern (p = 0.040: within what shuffled weekdays give)" : "not enough weeks: a bucket needs 3+ weeks of data; the best-covered one has 0", p: weeks ? 0.04 : null, pattern: null });
const ITEM_WEEKLY = (over = {}) => ({ market_id: "forever.us.pvp.horde", item_key: "2589", name: "Linen Cloth", cut: 0.05, status: "ok", history: HIST(46, 32), min_weeks: 3, tz: "UTC", block_hours: 6,
  day_of_week: dow([0.012, -0.061, -0.02, 0.004, 0.03, 0.072, 0.041], [6, 6, 6, 2, 5, 6, 6], PAT), hour_of_week: how(true),
  patterns: [{ ...PAT, view: "day_of_week", conf: 0.667, age: 5400, basis: "weekly_pattern", flags: ["estimate"], typical: { buy_unit: 580, sell_unit: 660, net_unit: 47, basis: "median of the last 7 daily market values x the bucket's level" } }],
  best: null, data_as_of: NOW - 5400000, age: 5400, note: null, caveat: "A weekly rhythm seen in the past is not a promise.", method: "m", ...over });

test("item weekly profile: 7-bar chart and hour-of-week heatmap as accessible SVG, greyed thin buckets, table alternatives, deposit not included", async () => {
  const c = app();
  const p = ITEM_WEEKLY(); p.best = p.patterns[0];
  c.on("GET", "/api/items/2589/weekly", () => ({ json: p }));
  const el = mount(c, c.weeklyProfileCard("2589"));
  await c.flush();
  const bars = el.querySelector("svg[data-week-chart=day]"), heat = el.querySelector("svg[data-week-chart=hour]");
  assert.ok(bars && heat, "both charts drawn");
  assert.strictEqual(bars.getAttribute("role"), "img");
  assert.ok(/cheapest Tue −6\.1%|cheapest Tue -6\.1%/.test(bars.getAttribute("aria-label")), bars.getAttribute("aria-label"));
  assert.ok(/6 of 7 buckets have 3\+ weeks/.test(bars.getAttribute("aria-label")));
  assert.strictEqual(bars.querySelectorAll("g[data-thin]").length, 1, "Thu (2 weeks) is greyed");
  assert.ok(bars.querySelectorAll("text").some((t) => t.textContent === "buy") && bars.querySelectorAll("text").some((t) => t.textContent === "sell"), "buy and sell days are marked in words");
  assert.strictEqual(heat.querySelectorAll("rect").length, 28);
  assert.strictEqual(heat.querySelectorAll("g[data-thin]").length, 14, "every 2-week block is greyed");
  assert.ok(el.querySelector("details[data-chart-table=wk-dow] table") && el.querySelector("details[data-chart-table=wk-how] table"), "table alternatives");
  assert.ok(/fewer than 3 weeks/.test(el.querySelector("details[data-chart-table=wk-dow]").textContent));
  assert.ok(el.querySelector("[data-week-best]") && /\+8\.5%/.test(el.querySelector("[data-week-best]").textContent), "the pattern's net after the cut");
  assert.ok(byAttr(el, "data-evidence", "observed pattern"));
  assert.ok(/Deposit not included/.test(el.querySelector("[data-week-deposit]").textContent));
  assert.ok(/1 test in 100 passes by chance/.test(el.querySelector("[data-week-fp]").textContent), "expected false positives said");
});

test("item weekly profile: not enough weeks shows the note and the history counters; no pattern says tested", async () => {
  const c = app();
  c.on("GET", "/api/items/2589/weekly", () => ({ json: ITEM_WEEKLY({ status: "not_enough_weeks", history: HIST(14, 2), patterns: [], best: null,
    day_of_week: dow([0.008, -0.012, 0, 0.004, 0.015, 0.022, -0.004], [2, 1, 1, 2, 2, 2, 2], null, { status: "not_enough_weeks", verdict: "not enough weeks" }), hour_of_week: how(false),
    note: "not enough weeks: a weekly pattern needs 3+ weeks of data per weekday; this has 14 days of daily and 2 days of hourly history" }) }));
  let el = mount(c, c.weeklyProfileCard("2589"));
  await c.flush();
  const t = el.textContent;
  assert.ok(el.querySelector("[data-week-status=not_enough_weeks]"));
  assert.ok(/14 of 21 days/.test(t) && /2 of 21 days/.test(t), "history counters");
  assert.ok(/Not enough weeks: a weekly pattern needs 3\+ weeks/.test(t) && !el.querySelector("[data-week-best]"));
  assert.strictEqual(el.querySelector("svg[data-week-chart=day]").querySelectorAll("g[data-thin]").length, 7, "every day greyed");
  assert.ok(/Deposit not included/.test(t));
  c.on("GET", "/api/items/2590/weekly", () => ({ json: ITEM_WEEKLY({ status: "no_pattern", patterns: [], day_of_week: dow([0, 0, 0, 0, 0, -0.005, 0], [6, 6, 6, 6, 6, 7, 7]) }) }));
  el = mount(c, c.weeklyProfileCard("2590"));
  await c.flush();
  assert.ok(el.querySelector("[data-week-status=no_pattern]") && /No weekly pattern/.test(el.textContent));
});

test("house weekly patterns: table with net after the cut, evidence and trust; counts, expected false positives, deposit not included", async () => {
  const c = app();
  const row = { ...ITEM_WEEKLY().patterns[0], item_key: "2589", name: "Linen Cloth" };
  c.on("GET", "/api/patterns", () => ({ json: { market_id: "forever.us.pvp.horde", cut: 0.05, status: "ok", history: HIST(46, 32), min_weeks: 3, tz: "UTC", block_hours: 6,
    patterns: [row], items: 180, tested: 212, permutation_tested: 96, significant: 4, unprofitable_after_cut: 1, expected_false_positives: 1.0, data_as_of: NOW - 5400000, caveat: "Not a promise." } }));
  const el = await page(c, "patterns");
  const tr = el.querySelectorAll("tbody tr")[0];
  assert.ok(/Linen Cloth/.test(tr.textContent) && /\+8\.5%/.test(tr.textContent) && /Tue/.test(tr.textContent) && /Sat/.test(tr.textContent));
  assert.ok(tr.querySelector(".trust") && byAttr(tr, "data-evidence", "observed pattern"), "trust badge and evidence class on the row");
  assert.ok(/Expected false positives: about 1\./.test(el.querySelector("[data-week-fp]").textContent));
  assert.ok(/Deposit not included/.test(el.querySelector("[data-week-deposit]").textContent));
  assert.ok(/1 did not survive the 5% AH cut/.test(el.textContent));
});

test("house weekly patterns: not enough weeks says how much history there is and lists nothing", async () => {
  const c = app();
  c.on("GET", "/api/patterns", () => ({ json: { cut: 0.15, status: "not_enough_weeks", history: HIST(14, 2), min_weeks: 3, patterns: [], tested: 0, permutation_tested: 0, significant: 0,
    unprofitable_after_cut: 0, expected_false_positives: 0, note: "not enough weeks: a weekly pattern needs 3+ weeks of data per weekday; this has 14 days of daily and 2 days of hourly history" } }));
  const el = await page(c, "patterns");
  assert.ok(el.querySelector("[data-week-status=not_enough_weeks]") && /14 of 21 days/.test(el.textContent) && !el.querySelector("tbody"));
  assert.ok(/Deposit not included/.test(el.textContent));
});

// ── missed deals ──────────────────────────────────────────────────────────────────────────────────────────────
const DEAL = (over) => ({ item_key: "2589", family: "flip", name: "Mageweave", strategy: "balanced", sources: ["alert", "board"], first_seen: NOW - 6 * 3600000, last_alive: NOW - 4 * 3600000,
  sightings: 3, buy_max: 100, profit: 5000, profit_basis: "board: expected net profit at the prices then", gone_at: NOW - 3 * 3600000, gone_reason: "listings gone (bought, cancelled or expired)",
  lifetime_h: 2.98, lifetime_min_h: 2, status: "vanished", strategy_label: "Flip (balanced)", ...over });
const STRAT = (over) => ({ strategy: "Flip (balanced)", deals: 1, live: 0, unknown: 0, seen: 0, unclear: 0, vanished: 1, vanished_profit: { sum: 5000, known: 1, unknown: 0 }, missed: null, missed_profit: null,
  median_lifetime_h: null, fastest_lifetime_h: 2.98, lifetimes_measured: 1, evidence: "estimate", conf: 0.333, ...over });
const MISSED = (known, over = {}) => ({ market_id: "forever.us.pvp.horde", days: 7, status: "ok", caveat: "Estimated profit at the prices when each deal was seen, not today's.", sources: { alerts: 2, board: 1, replay: 0, replayed: false },
  snapshots: 6, latest_snapshot: NOW - 3600000, looks: { known, count: known ? 4 : 0, sources: {}, note: known ? null : "no record of when you looked (dashboard visits, opened alerts, addon scans, AH openings): deals that vanished are listed as vanished, not as missed" },
  totals: known ? { deals: 2, vanished: 2, missed: 2, missed_profit: 9000 } : { deals: 2, vanished: 2, missed: null, missed_profit: null },
  strategies: [STRAT(known ? { missed: 1, missed_profit: { sum: 5000, known: 1, unknown: 0 } } : {})], fastest: [], deals: [DEAL(known ? { status: "missed" } : {}), DEAL({ item_key: "774", name: null, family: "ah_vendor", strategy_label: "AH → vendor", profit: null, profit_basis: "the alert stored the price, not the profit" })],
  conf: null, age: 3600, basis: "missed_deals", flags: ["estimate"], ...over });

test("missed deals without a record of your looks: a banner, 'vanished' never 'missed', missed counts not known (never 0)", async () => {
  const c = app();
  c.on("GET", "/api/missed-deals", () => ({ json: MISSED(false) }));
  const el = await page(c, "missed");
  assert.ok(el.querySelector("[data-looks=unknown]") && /No record of when you looked/.test(el.textContent));
  assert.ok(el.querySelector("[data-missed=unknown]"));
  const status = el.querySelectorAll("[data-deal-status]").map((x) => x.textContent);
  assert.ok(status.length && status.every((s) => s === "vanished"), status.join());
  assert.ok(!el.querySelectorAll("th").some((th) => /^Missed$/.test(th.textContent)), "no Missed column");
  assert.ok(!el.querySelectorAll(".metric-label").some((x) => /missed/i.test(x.textContent)), "no 'missed' figure (never 0)");
  assert.ok(!/\bmissed\b/.test(el.querySelector("[data-missed=unknown]").textContent.replace(/vanished, not as missed|not missed|Missed deals/gi, "")), "the word missed is only used to say these are not missed");
  assert.ok(/Deals that vanished/.test(el.textContent));
  assert.ok(/unknown/.test(el.querySelectorAll("tbody tr").map((r) => r.textContent).join()), "a deal without a profit estimate says unknown, not 0");
  assert.ok(/Estimates at the prices then/.test(el.querySelector("[data-missed-caveat]").textContent));
});

test("missed deals with looks: missed statuses and profits as estimates, the vanish-fastest list suggests alerts, window control refetches", async () => {
  const c = app();
  const seen = [];
  c.on("GET", "/api/missed-deals", (r) => { seen.push(r.url); return { json: MISSED(true, { fastest: [{ strategy: "Flip (aggressive)", median_lifetime_h: 1, check_every_h: 1, lifetimes_measured: 38 }] }) }; });
  const el = await page(c, "missed");
  assert.ok(!el.querySelector("[data-looks=unknown]"));
  assert.ok(el.querySelectorAll("[data-deal-status]").some((x) => x.textContent === "missed"));
  const f = byAttr(el, "data-fast", "Flip (aggressive)");
  assert.ok(f && /half are gone within 1 h/.test(f.textContent) && f.querySelector("a[href='#/settingskeys']"), "suggests setting an alert");
  assert.ok(el.querySelectorAll("tbody tr")[0].querySelector(".trust"), "strategy rows carry their confidence");
  el.querySelectorAll(".seg button").find((b) => b.textContent === "30 days").click();
  await c.flush();
  assert.ok(seen.some((u) => /days=30/.test(u)));
});

// ── alts & idle stock ─────────────────────────────────────────────────────────────────────────────────────────
const ALT_ROWS = [
  { id: "wrong_house:1:9400004>a", kind: "wrong_house", label: "Stock on the wrong house", item_id: 9400004, name: "Synthetic Vest", characters: [{ id: 1, name: "Holder", role: "holds the stock" }],
    steps: [{ phase: "ah", where: "forever.us.pvp.neutral", character: "Holder", presses: 2, one_press_each: true, text: "Holder: list them at the Neutral house" }],
    transfer: { method: "neutral_ah", cost: 300, cost_note: "Neutral cut on relisting to yourself" }, net_profit: 3500, p10: 3495, capital: 0, days: 1.6, conf: 0.389, data_age_s: 3600,
    calculation: { home_unit: 1000, formula: "(sell there - its cut) - (sell at home - its cut) - Neutral transfer cut" }, evidence_class: "speculative", flags: [], time: { minutes: null, reason: "post: not timed" },
    assumptions: ["prices can move while you travel"] },
  { id: "mats_to_alt:1>2:9400100", kind: "mats_to_alt", label: "Materials to an alt's profession", name: "Synthetic Draught", characters: [{ id: 1, name: "Holder" }, { id: 2, name: "Crafter" }],
    steps: [{ phase: "mailbox", where: "mailbox", character: "Holder", presses: 1, text: "Holder: mail the materials to Crafter" }],
    transfer: { method: "mail", cost: null, cost_note: "postage: not verified for Forever, not taken off" }, net_profit: 2280, p10: 2271, capital: 0, days: 2.4, conf: 0.386, data_age_s: 3600,
    calculation: { revenue_net: 2850, formula: "crafts x the recipe's net revenue - held materials at their value" }, evidence_class: "calculated", flags: [], time: { minutes: null, reason: "mail_send: not measured" }, assumptions: [] },
  { id: "idle_stock:1:9400005", kind: "idle_stock", label: "Idle stock", item_id: 9400005, name: "Synthetic Cloth", characters: [{ id: 1, name: "Holder" }],
    steps: [{ phase: "post", where: "forever.us.pvp.horde", character: "Holder", presses: 1, one_press_each: true, text: "Holder: post 40" }],
    transfer: { method: "none", cost: 0, cost_note: "sold by the character that holds it" }, net_profit: null, net_profit_reason: "already yours: not a profit figure", net_proceeds: 19000, expected_gold_per_day: 594,
    p10: null, capital: 0, days: 32, conf: 0.389, data_age_s: 3600, calculation: { unit: 500, formula: "gold a day = net unit x ..." }, evidence_class: "estimate", flags: ["estimate"], time: { minutes: null, reason: "post: not timed" }, assumptions: [] }];
const ALTS = (over = {}) => ({ available: true, unavailable_reason: null, inventory: { available: true, characters: 2, rows: 9, newest_at: NOW - 7200000 }, kinds: ["mats_to_alt", "wrong_house", "idle_stock"],
  rows: ALT_ROWS, total: 3, counts: { mats_to_alt: 1, wrong_house: 1, idle_stock: 1 }, skipped: { mats_to_alt: { "holder knows the recipe": 1 } },
  characters: [{ id: 1, name: "Holder", home: "forever.us.pvp.horde" }, { id: 2, name: "Crafter", home: "forever.us.pvp.horde" }], notes: ["Estimates, never guarantees."], ...over });

test("alts: no inventory is an unavailable state with addon setup help, never 0", async () => {
  const c = app();
  c.on("GET", "/api/alts", () => ({ json: ALTS({ available: false, unavailable_reason: "no inventory from the addon yet", rows: [], counts: null, total: null, characters: [] }) }));
  const el = await page(c, "alts");
  assert.ok(el.querySelector("[data-alts=unavailable]") && el.querySelector("[data-addon-help]"));
  assert.ok(/\/gi save/.test(el.textContent));
  assert.ok(!/\(0\)|\b0 opportunit/.test(el.textContent) && !el.querySelector("table"));
});

test("alts: kind tabs, character filter, idle stock as proceeds and gold a day, rows expand to steps, formula, transfer and assumptions", async () => {
  const c = app();
  const urls = [];
  c.on("GET", "/api/alts", (r) => { urls.push(r.url); return { json: ALTS() }; });
  const el = await page(c, "alts");
  const tabs = el.querySelectorAll("[role=tab]").map((t) => t.textContent);
  assert.deepStrictEqual(tabs, ["All", "Materials to an alt (1)", "Wrong house (1)", "Idle stock (1)"]);
  const rows = el.querySelectorAll("tbody tr");
  assert.strictEqual(rows.length, 3);
  const idle = rows.find((r) => /Synthetic Cloth/.test(r.textContent));
  assert.ok(idle.querySelector("[data-idle]") && /proceeds/i.test(idle.textContent) && /a day/.test(idle.textContent) && /not a profit/.test(idle.textContent));
  const vest = rows.find((r) => /Synthetic Vest/.test(r.textContent));
  assert.ok(vest.querySelector("[data-evidence=speculative]") && vest.querySelector(".trust"));
  vest.click();
  const det = el.querySelector("[data-alt-detail]");
  assert.ok(det && det.querySelector("[data-one-press]"), "the AH step carries the one-press marker");
  assert.ok(/Formula:/.test(det.textContent) && /Neutral cut on relisting/.test(det.textContent) && /prices can move/.test(det.textContent));
  const draught = el.querySelectorAll("tbody tr").find((r) => /Synthetic Draught/.test(r.textContent));
  draught.click();
  assert.ok(el.querySelectorAll("[data-alt-detail]").some((d) => /cost not known, not taken off/.test(d.textContent)), "unknown postage is said, never 0");
  el.querySelectorAll("[role=tab]").find((t) => /Idle stock/.test(t.textContent)).click();
  assert.strictEqual(el.querySelectorAll("tbody tr").length, 1);
  const sel = el.querySelector("select");
  sel.value = "2"; sel.dispatchEvent(new c.Event("change"));
  await c.flush();
  assert.ok(urls.some((u) => /characters=2/.test(u)));
  assert.ok(/holder knows the recipe/.test(el.querySelector("[data-skipped]").textContent));
});

// ── session plan ──────────────────────────────────────────────────────────────────────────────────────────────
const PLAN = (over = {}) => ({ market_id: "forever.us.pvp.horde", build_id: "90f81e4bb0121005", built_at: NOW - 1500000,
  inputs: { minutes: 30, gold: 100000, gold_basis: "sum of the latest gold snapshot of 2 character(s)" },
  actions: [{ id: "cross:1", kind: "cross", conf: 0.6, data_age_s: 3600, evidence_class: "estimate" }, { id: "wrong_house:1", kind: "wrong_house", conf: 0.39, data_age_s: 3600, evidence_class: "speculative" }],
  steps: [{ phase: "travel", where: "forever.us.pvp.horde", action_id: null, text: "Go to the auction house: forever.us.pvp.horde", minutes: null, minutes_note: "travel time is counted in the actions", n: 1 },
    { phase: "ah", phase_label: "Auction house: buy", where: "forever.us.pvp.horde", character: null, action_id: "cross:1", text: "Buy Synthetic Ore at forever.us.pvp.horde", one_press_each: true, minutes: null, minutes_basis: "not measured", n: 2 },
    { phase: "mailbox", phase_label: "Mailbox", where: "mailbox", character: "Holder", action_id: "wrong_house:1", text: "Holder: take the mail", minutes: 2, minutes_basis: "your pace", n: 3 }],
  totals: { minutes: 2, minutes_available: 30, untimed_actions: 1, time_complete: false, capital: 3400, gold_left: 96600, bag_slots_left: null, bag_space_unchecked: [],
    expected_profit: { p50: 11282, p10: 11230, p10_note: "the sum of each action's worst likely profit: more pessimistic than the plan's own 10th percentile" }, proceeds_from_held_stock: 19000, basis: { p50: "each action's expected profit" } },
  left_out: [{ id: "mats:1", kind: "mats_to_alt", name: "Synthetic Draught", p50: 2280, minutes: null, capital: 0, code: "untimed", reason: "time not measured: mail_send" },
    { id: "flip:2", kind: "flip", name: "Linen", p50: 900, minutes: 5, capital: 200000, code: "gold", reason: "needs more gold than is left" }],
  empty_reason: null, sources: { best_actions: { eligible: 3 }, alts: { available: true, rows: 4 } }, errors: {}, notes: ["No automation: you do every step."], ...over });

test("session plan: minutes are required (no request without them); the no-automation note always shows", async () => {
  const c = app();
  c.on("GET", "/api/characters", () => ({ json: [] }));
  const el = await page(c, "sessionplan");
  assert.ok(/No automation; one press per AH action\./.test(el.querySelector("[data-no-auto]").textContent));
  el.querySelector("form").dispatchEvent(new c.Event("submit"));
  await c.flush();
  assert.ok(!c.requests.some((r) => r.url.startsWith("/api/session-plan")), "nothing asked without minutes");
  assert.strictEqual(el.querySelector("input[type=number]").getAttribute("aria-invalid"), "true");
  assert.ok(/Enter the minutes/.test(el.querySelector("#plan-min-err").textContent));
});

test("session plan: checklist by phase with travel separators, totals with p10 note, left-out code chips, build id; ticks stay local", async () => {
  const c = app();
  c.on("GET", "/api/characters", () => ({ json: [{ character_id: 1, name: "Holder", home_market_id: "forever.us.pvp.horde" }] }));
  c.on("GET", "/api/session-plan", () => ({ json: PLAN() }));
  const el = await page(c, "sessionplan");
  el.querySelector("input[type=number]").value = "30";
  el.querySelector("input[type=text]").value = "25g";
  el.querySelector("form").dispatchEvent(new c.Event("submit"));
  await c.flush(40);
  const req = c.requests.find((r) => r.url.startsWith("/api/session-plan"));
  assert.ok(/minutes=30/.test(req.url) && /gold=250000/.test(req.url), req.url);
  assert.strictEqual(el.querySelectorAll("[data-plan-travel]").length, 1);
  assert.ok(!/forever\.us/.test(el.querySelector("[data-plan-travel]").textContent), "houses by name, not id");
  assert.deepStrictEqual(el.querySelectorAll("h4.plan-group").map((x) => x.textContent.split(" · ")[0]), ["Auction house: buy", "Mailbox"]);
  const steps = el.querySelectorAll(".plan-step");
  assert.strictEqual(steps.length, 2);
  assert.ok(steps[0].querySelector("[data-one-press]") && steps[0].querySelector("[data-evidence=estimate]") && /untimed/.test(steps[0].textContent));
  assert.ok(/~2 min/.test(steps[1].textContent));
  assert.ok(/p10:/.test(el.querySelector("[data-p10-note]").textContent) && /more pessimistic/.test(el.querySelector("[data-p10-note]").textContent));
  assert.ok(/1 action\(s\) untimed/.test(el.textContent));
  const codes = el.querySelectorAll("[data-code]").map((x) => x.getAttribute("data-code"));
  assert.deepStrictEqual(codes, ["untimed", "gold"]);
  assert.ok(/90f81e4bb0121005/.test(el.querySelector("[data-plan-build]").textContent) && /built 25 min ago/.test(el.querySelector("[data-plan-build]").textContent));
  const n = c.requests.length;
  const box = steps[0].querySelector("input");
  box.checked = true; box.dispatchEvent(new c.Event("change"));
  assert.strictEqual(c.requests.length, n, "a tick sends nothing");
  assert.ok(steps[0].classList.contains("ticked") && /1 of 2 steps ticked/.test(el.querySelector("[data-plan-done]").textContent));
  // a tick is kept under the step's own identity (not its number), scoped to these inputs (UI review M5)
  const kept = JSON.parse(c.localStorage.getItem("gi.plan.ticks"));
  assert.deepStrictEqual(kept.ids, [steps[0].getAttribute("data-step-id")]);
  assert.ok(/^[0-9a-f]{8}$/.test(kept.ids[0]) && /"30"/.test(kept.sig) && /250000/.test(kept.sig), kept.sig);
});

// ── review fixes (UI review M3-M6, L5-L8) ────────────────────────────────────────────────────────────────────
const LONG = "Synthetic Greatsword of the Exceptionally Long Item Name That Never Seems to End";
const planPage = async (c, plans) => {
  let i = 0;
  c.on("GET", "/api/characters", () => ({ json: [{ character_id: 1, name: "Holder", home_market_id: "forever.us.pvp.horde" }, { character_id: 2, name: "Crafter", home_market_id: "forever.us.pvp.horde" }] }));
  c.on("GET", "/api/session-plan", () => ({ json: plans[Math.min(i++, plans.length - 1)] }));
  const el = await page(c, "sessionplan");
  await c.flush();
  const submit = async (minutes, gold = "") => {
    el.querySelector("input[type=number]").value = minutes; el.querySelector("input[type=text]").value = gold;
    el.querySelector("form").dispatchEvent(new c.Event("submit")); await c.flush(40);
  };
  return { el, submit };
};
const tickedTexts = (el) => el.querySelectorAll(".plan-step").filter((li) => li.querySelector("input").checked).map((li) => li.querySelector("label").textContent);

test("session plan ticks follow the step, not its number: a re-plan that renumbers keeps the tick on the same step; new inputs clear the ticks (M5)", async () => {
  const c = app();
  const p1 = PLAN();
  // the same plan with one more step in front of the mailbox: "take the mail" moves from n 3 to n 4
  const extra = { phase: "ah", phase_label: "Auction house: buy", where: "forever.us.pvp.horde", character: null, action_id: "flip:9", text: "Buy Synthetic Thread at forever.us.pvp.horde", one_press_each: true, minutes: 1, minutes_basis: "your pace" };
  const p2 = PLAN({ build_id: "a1b2c3d4e5f60718", steps: [p1.steps[0], p1.steps[1], { ...extra, n: 3 }, { ...p1.steps[2], n: 4 }] });
  const { el, submit } = await planPage(c, [p1, p2, p2]);
  await submit("30");
  const mail = el.querySelectorAll(".plan-step").find((li) => /take the mail/.test(li.textContent));
  assert.strictEqual(mail.getAttribute("data-step"), "3");
  const box = mail.querySelector("input"); box.checked = true; box.dispatchEvent(new c.Event("change"));
  await submit("30");                                     // same inputs, renumbered steps (and a newer board build)
  const mail2 = el.querySelectorAll(".plan-step").find((li) => /take the mail/.test(li.textContent));
  assert.strictEqual(mail2.getAttribute("data-step"), "4");
  assert.deepStrictEqual(tickedTexts(el).map((t) => /take the mail/.test(t)), [true], "only the mail step is ticked: " + tickedTexts(el).join(" | "));
  assert.ok(!el.querySelectorAll(".plan-step").find((li) => li.getAttribute("data-step") === "3").querySelector("input").checked, "the step now numbered 3 did not inherit the tick");
  assert.ok(/1 of 3 steps ticked/.test(el.querySelector("[data-plan-done]").textContent));
  await submit("45");                                     // other minutes: a fresh checklist
  assert.deepStrictEqual(tickedTexts(el), []);
  assert.ok(/0 of 3 steps ticked/.test(el.querySelector("[data-plan-done]").textContent));
  assert.deepStrictEqual(JSON.parse(c.localStorage.getItem("gi.plan.ticks")).ids, []);
  // the step identity is its action, phase, place, character and words: the same for the same step, different otherwise
  const sid = c.run("planStepId");
  assert.strictEqual(sid(p1.steps[2]), sid({ ...p1.steps[2], n: 9, minutes: 7 }));
  assert.notStrictEqual(sid(p1.steps[2]), sid({ ...p1.steps[2], text: "Holder: take the mail (2)" }));
  assert.notStrictEqual(sid(p1.steps[1]), sid({ ...p1.steps[1], where: "forever.us.pvp.neutral" }));
});

test("session plan: one estimate tag on Totals, a neutral travel line, bag slots 'not given', the gold hint says all characters (L8, L5)", async () => {
  const c = app();
  c.localStorage.setItem("gi.plan.inputs", JSON.stringify({ minutes: "30", gold: "", bag_slots: "", untimed: false, characters: ["1"] }));
  const { el } = await planPage(c, [PLAN({ inputs: { minutes: 30, gold: 1000000, gold_basis: "sum of the latest gold snapshot of 2 character(s)", bag_slots: null, characters: [1] } })]);
  await c.flush(40);
  const tot = el.querySelector(".plan-totals");
  assert.strictEqual(tot.querySelectorAll(".tag-est").filter((t) => t.textContent === "estimate").length, 1, "the panel's tag only");
  assert.ok(tot.querySelector(".panel-head .tag-est") || tot.querySelectorAll(".tag-est")[0].textContent === "estimate");
  const bags = tot.querySelectorAll(".metric").find((m) => /Bag slots left/.test(m.textContent));
  assert.ok(/not given/.test(bags.textContent) && !/no data/.test(bags.textContent), bags.textContent);
  assert.ok(!el.querySelector("[data-plan-travel] a"), "the travel line is not a link");
  const hint = el.querySelector("#plan-gold-hint").textContent;
  assert.ok(/^All your characters' gold, not only the ones chosen: sum of the latest gold snapshot of 2 character\(s\)\.$/.test(hint), hint);
  // free slots given but not worked out: no "not given"
  const c2 = app();
  c2.localStorage.setItem("gi.plan.inputs", JSON.stringify({ minutes: "30", gold: "", bag_slots: "12", untimed: false, characters: [] }));
  const r2 = await planPage(c2, [PLAN({ inputs: { minutes: 30, gold: 1000000, gold_basis: "sum of the latest gold snapshot of 2 character(s)", bag_slots: 12 } })]);
  await c2.flush(40);
  const bags2 = r2.el.querySelectorAll(".plan-totals .metric").find((m) => /Bag slots left/.test(m.textContent));
  assert.ok(!/not given/.test(bags2.textContent), bags2.textContent);
  assert.ok(/^Sum of the latest gold snapshot/.test(r2.el.querySelector("#plan-gold-hint").textContent), "no characters chosen: the basis as given");
});

test("missed deals: Item then Status, Lasted, Est. profit; First seen, Buy at most, Why gone fold first; the long name is clipped with its full text (M6)", async () => {
  const c = app();
  c.on("GET", "/api/missed-deals", () => ({ json: MISSED(true, { deals: [DEAL({ status: "missed", name: LONG })] }) }));
  const el = await page(c, "missed");
  const deals = el.querySelectorAll("table").find((t) => t.getAttribute("aria-label") === "Deals");
  const heads = deals.querySelectorAll("th").map((th) => th.textContent);
  assert.deepStrictEqual(heads.slice(0, 5), ["Item", "Status", "Lasted", "Est. profit then", "Strategy"]);
  for (const k of ["first_seen", "buy_max", "gone_reason"]) assert.ok(deals.querySelector(`th[data-key=${k}]`).classList.contains("col-lt1024"), k + " folds first");
  for (const k of ["name", "status", "lifetime_h", "profit"]) assert.ok(!/col-lt/.test(deals.querySelector(`th[data-key=${k}]`).className), k + " always shows");
  assert.strictEqual(deals.querySelector("th[data-key=first_seen]").getAttribute("aria-sort"), "descending", "still newest first");
  const cell = deals.querySelector("tbody td.clip-col");
  assert.ok(cell && cell.querySelector(".clip2").getAttribute("title") === LONG && cell.querySelector("a[href='#/item/2589']"));
  const strat = el.querySelectorAll("table").find((t) => t.getAttribute("aria-label") === "Deals by strategy");
  assert.ok(!/col-lt/.test(strat.querySelectorAll("th").find((th) => th.textContent === "Missed").className), "By strategy keeps Missed at every width");
});

test("missed deals: the headline profit says when it is partial, and is not known (never 0) when no missed deal is priced; the check-often text is honest (L6, M3)", async () => {
  const c = app();
  const strat = (mp) => [STRAT({ missed: mp.known + mp.unknown, missed_profit: mp })];
  c.on("GET", "/api/missed-deals", () => ({ json: MISSED(true, { totals: { deals: 3, vanished: 3, missed: 3, missed_profit: 9000 }, strategies: strat({ sum: 9000, known: 2, unknown: 1 }),
    fastest: [{ strategy: "Flip (aggressive)", median_lifetime_h: 1, check_every_h: 1, lifetimes_measured: 38 }] }) }));
  let el = await page(c, "missed");
  const m = el.querySelectorAll(".metric").find((x) => /Est\. profit missed/.test(x.textContent));
  assert.ok(m.querySelector("[data-missed-priced='2/3']") && /partial: 2 of 3 priced/.test(m.textContent), m.textContent);
  const tip = el.querySelector(".missed-fast .info").getAttribute("data-tip");
  assert.ok(/catches every deal that lasts that long or longer/.test(tip) && /about half, by this upper-bound measure/.test(tip) && !/about half of them/.test(tip), tip);
  // every missed deal priced: no "partial"
  c.on("GET", "/api/missed-deals", () => ({ json: MISSED(true, { totals: { deals: 2, vanished: 2, missed: 2, missed_profit: 9000 }, strategies: strat({ sum: 9000, known: 2, unknown: 0 }) }) }));
  el = await page(c, "missed");
  assert.ok(!/partial/.test(el.querySelectorAll(".metric").find((x) => /Est\. profit missed/.test(x.textContent)).textContent));
  // none priced: the backend's 0 is not shown as 0 gold
  c.on("GET", "/api/missed-deals", () => ({ json: MISSED(true, { totals: { deals: 2, vanished: 2, missed: 2, missed_profit: 0 }, strategies: strat({ sum: null, known: 0, unknown: 2 }) }) }));
  el = await page(c, "missed");
  const m3 = el.querySelectorAll(".metric").find((x) => /Est\. profit missed/.test(x.textContent));
  assert.ok(/not known/.test(m3.textContent) && !/\b0c\b|\b0g\b/.test(m3.querySelector(".metric-value").textContent), m3.textContent);
});

test("weekly patterns: the long item name is clipped (full name kept), the in-sample note shows on the house page and the item card, the payload's evidence word is rendered (M6, M4)", async () => {
  const c = app();
  const day = { ...ITEM_WEEKLY().patterns[0], item_key: "2589", name: LONG };
  const hour = { ...day, item_key: "2590", name: "Linen Cloth", view: "hour_of_week", evidence: "estimate", buy_window: "Tue 06:00-12:00", sell_window: "Sat 18:00-24:00" };
  c.on("GET", "/api/patterns", () => ({ json: { market_id: "forever.us.pvp.horde", cut: 0.05, status: "ok", history: HIST(46, 32), min_weeks: 3, tz: "UTC", block_hours: 6,
    patterns: [day, hour], items: 180, tested: 212, permutation_tested: 96, significant: 4, unprofitable_after_cut: 1, expected_false_positives: 1.0, data_as_of: NOW - 5400000, caveat: "Not a promise." } }));
  const el = await page(c, "patterns");
  const rows = el.querySelectorAll("tbody tr");
  const long = rows.find((r) => r.textContent.includes(LONG));
  assert.ok(long.querySelector("td.clip-col .clip2").getAttribute("title") === LONG);
  assert.ok(byAttr(rows.find((r) => /Linen Cloth/.test(r.textContent)), "data-evidence", "estimate"), "the hour-of-week row shows the payload's 'estimate'");
  assert.ok(byAttr(long, "data-evidence", "observed pattern"));
  assert.ok(/The spread is measured on the same weeks it was chosen from, so it can overstate the effect\./.test(el.querySelector("[data-week-insample]").textContent));
  const p = ITEM_WEEKLY(); p.best = p.patterns[0];
  c.on("GET", "/api/items/2589/weekly", () => ({ json: p }));
  const card = mount(c, c.weeklyProfileCard("2589"));
  await c.flush();
  assert.ok(card.querySelector("[data-week-best] [data-week-insample]"), "on the item card, with the pattern");
  const none = ITEM_WEEKLY({ status: "no_pattern", patterns: [], best: null });
  c.on("GET", "/api/items/2591/weekly", () => ({ json: none }));
  const card2 = mount(c, c.weeklyProfileCard("2591"));
  await c.flush();
  assert.ok(!card2.querySelector("[data-week-insample]"), "no pattern, no in-sample note");
});

test("alts All tab: profit rows sort by net gain and idle stock always follows by proceeds, in both directions (L7)", async () => {
  const c = app();
  const idle2 = { ...ALT_ROWS[2], id: "idle_stock:1:9400006", item_id: 9400006, name: "Synthetic Wool", net_proceeds: 50000 };
  c.on("GET", "/api/alts", () => ({ json: ALTS({ rows: [ALT_ROWS[2], ALT_ROWS[1], idle2, ALT_ROWS[0]], counts: { mats_to_alt: 1, wrong_house: 1, idle_stock: 2 } }) }));
  const el = await page(c, "alts");
  const names = () => el.querySelectorAll("tbody tr").filter((r) => !r.classList.contains("detail")).map((r) => (r.textContent.match(/Synthetic (Vest|Draught|Wool|Cloth)/) || [""])[0]);
  assert.deepStrictEqual(names(), ["Synthetic Vest", "Synthetic Draught", "Synthetic Wool", "Synthetic Cloth"], "profit 3500, 2280, then idle 50000, 19000");
  const th = el.querySelector("th[data-key=net_profit]");
  th.click();                                             // ascending
  assert.deepStrictEqual(names(), ["Synthetic Draught", "Synthetic Vest", "Synthetic Wool", "Synthetic Cloth"], "idle stock stays after the profits");
  el.querySelectorAll("[role=tab]").find((t) => /Idle stock/.test(t.textContent)).click();
  assert.deepStrictEqual(names(), ["Synthetic Cloth", "Synthetic Wool"], "the Idle tab sorts on proceeds (ascending: the sort chosen above is kept)");
});

test("session plan: nothing fits is an empty state with the sources' reasons, never a 0 profit", async () => {
  const c = app();
  c.on("GET", "/api/characters", () => ({ json: [] }));
  c.on("GET", "/api/session-plan", () => ({ json: PLAN({ actions: [], steps: [], left_out: [], empty_reason: "no eligible action right now",
    sources: { best_actions: { eligible: 0, empty_reason: "every profitable row fails a gate" }, alts: { available: true, rows: 0 } },
    totals: { ...PLAN().totals, expected_profit: { p50: 0, p10: 0, p10_note: "x" } } }) }));
  const el = await page(c, "sessionplan");
  el.querySelector("input[type=number]").value = "60";
  el.querySelector("form").dispatchEvent(new c.Event("submit"));
  await c.flush(40);
  assert.ok(el.querySelector("[data-plan=empty]") && /No eligible action right now/.test(el.textContent) && /fails a gate/.test(el.textContent));
  assert.ok(!el.querySelector(".plan-totals"), "no totals of zero");
});

// ── data health ───────────────────────────────────────────────────────────────────────────────────────────────
const HOUSE = (over = {}) => ({ market_id: "forever.us.pvp.horde", status: "degraded", newest_scan: { at: NOW - 1800000, age_ms: 1800000, source: "blizzard_api" }, freshness: { state: "live" },
  cadence_7d: { hours_in_window: 169, hours_with_scan: 151, hours_missing: 18, missing_ranges: [{ from: NOW - 50 * 3600000, to: NOW - 36 * 3600000, hours: 14 }], missing_ranges_total: 1,
    largest_gap_ms: 15 * 3600000, median_interval_ms: 3600000, gaps_over_demand_limit: 1, demand_gap_limit_ms: 43200000 },
  source_disagreement: { count: 1, recent: [{ item_key: "9000001", day: 20794, detail: "addon=100; blizzard_api=617" }] },
  price_jumps: { count: 1, items: [{ item_key: "13464", kind: "price_spike", value: 15500, median_30d: 8400, change: 0.845 }] }, structural_breaks: { count: 0, items: [] },
  effects: [{ code: "demand_gaps", severity: "degraded", affects_recommendations: true, how: "house forever.us.pvp.horde: 1 gap(s) over 12 h in 7 days" }], ...over });
const HEALTH = (over = {}) => ({ status: "degraded", checked_at: NOW, window_days: 7, unknown: [], houses: [HOUSE()], stale_houses: [],
  affecting_recommendations: [{ code: "demand_gaps", severity: "degraded", affects_recommendations: true, how: "house forever.us.pvp.horde: 1 gap(s) over 12 h in 7 days" }],
  import_failures: { state: "ok", last_import_at: NOW - 600000, integrity: [], transport: [], recovery: "none_needed", recovered: 0, lost: 0, how: "no open import failures" },
  addon: { watch_state: null, last_import_at: null, characters: 2, newest_scan_by_house: {}, how: "no addon file imported yet" }, pipeline: {}, ...over });

test("data health: status banner with the lines that affect recommendations, per-house freshness, hour strip, expandable counts", async () => {
  const c = app();
  c.on("GET", "/api/data/health", () => ({ json: HEALTH() }));
  const el = await page(c, "datahealth");
  assert.strictEqual(el.querySelector("[data-health-banner]").getAttribute("data-health-banner"), "degraded");
  assert.ok(/US PvP · Horde: 1 gap/.test(el.querySelector("[data-health-banner]").textContent), "market ids read as labels");
  const house = el.querySelector(".dh-house");
  assert.strictEqual(house.querySelector("[data-fresh]").textContent, "live");
  assert.ok(/30 min ago/.test(house.textContent));
  const strip = house.querySelector("svg[data-scan-strip]");
  assert.strictEqual(strip.querySelectorAll("rect").length, 169);
  assert.strictEqual(strip.querySelectorAll("rect[data-h=gap]").length, 14);
  assert.ok(/151 with a scan/.test(strip.getAttribute("aria-label")));
  const jumps = byAttr(house, "data-count", "Price jumps");
  assert.ok(jumps && /spike/.test(jumps.textContent) && /\+85%/.test(jumps.textContent));
  assert.ok(byAttr(house, "data-count", "Structural breaks") && /none/.test(byAttr(house, "data-count", "Structural breaks").textContent));
  assert.ok(el.querySelector("[data-addon-state=none]") && el.querySelector("[data-import-state=ok]"));
});

test("data health: unknown is never shown as healthy; a check that failed reads unknown, not none", async () => {
  const c = app();
  c.on("GET", "/api/data/health", () => ({ json: HEALTH({ status: "unknown", unknown: ["import_failures"], affecting_recommendations: [],
    houses: [HOUSE({ status: "unknown", effects: [], price_jumps: { count: null, items: [] } })] }) }));
  const el = await page(c, "datahealth");
  assert.ok(!el.querySelector(".health-ok") && el.querySelector("[data-health-banner=unknown]"));
  assert.ok(/not called healthy/.test(el.textContent) && /Not known: import failures/.test(el.querySelector("[data-unknown]").textContent));
  assert.ok(/unknown/.test(byAttr(el, "data-count", "Price jumps").textContent));
});

test("links to Data health from the freshness pill and the pipeline card", async () => {
  const c = app();
  for (const id of ["freshness"]) c.document.body.append(c.h("div", { id }));
  c.run("state.status = { sources: [{ market_id: 'forever.us.pvp.horde', full_at: Date.now() - 600000 }] }");
  c.paintFreshness();
  assert.ok(c.document.querySelector("#freshness a[href='#/datahealth']"));
  c.on("GET", "/api/pipeline/health", () => ({ json: { status: "healthy", reasons: [], integrity: { open: [] }, manifest: {} } }));
  const card = mount(c, c.pipelineHealthCard());
  await c.flush();
  assert.ok(card.querySelector("a[data-health-link]"));
});

// ── undercut model check ──────────────────────────────────────────────────────────────────────────────────────
test("undercut validation: always says the model is off; no postings says what it needs; a result shows fixed vs undercut and weeks", async () => {
  const c = app();
  c.on("GET", "/api/undercut/validation", () => ({ json: { model_switched_on: false, decision_rule: "switch on only if: >= 4 weeks and >= 30 sold comparable postings; more than half of the weeks improve",
    counts: { realised: 0, cancelled: 0, not_comparable: 0, comparable: 0, why_not: {} }, estimate: true, status: "no_realised_postings", supported: null,
    verdict: "no realised postings: nothing to validate", needs: "your auctions tracked by the addon (0.10.7+)" } }));
  let el = mount(c, c.undercutValidationCard());
  await c.flush();
  assert.ok(/Model is off\./.test(el.querySelector("[data-uv-off]").textContent));
  assert.ok(el.querySelector("[data-uv-status=no_realised_postings]") && /Needs: your auctions tracked/.test(el.textContent));
  assert.ok(!byAttr(el, "aria-label", "Fixed queue against the undercut model"));
  assert.strictEqual(el.querySelectorAll("[data-uv-rule] li").length, 2);
  c.on("GET", "/api/undercut/validation", () => ({ json: { model_switched_on: false, decision_rule: "switch on only if: a; b", counts: { realised: 120, comparable: 110, cancelled: 4, not_comparable: 6, why_not: { no_snapshot_before_posting: 6 } },
    estimate: true, status: "supported", supported: true, verdict: "the evidence supports switching the undercut model on; the lead decides", weeks: 6, weeks_improved: 6,
    days_to_sell: { n_sold: 71, actual_mean: 2.3867, predicted_mean_fixed: 1.6747, predicted_mean_undercut: 2.4497, mae_fixed: 0.7384, mae_undercut: 0.376, improvement_mean: 0.3624, improvement_interval: [0.2511, 0.4708] },
    expiry: { n: 120, expired: 49, actual_rate: 0.4083, actual_interval: [0.3373, 0.4834], predicted_rate_fixed: 0.225, predicted_rate_undercut: 0.4592, brier_improvement_mean: 0.0842, brier_improvement_interval: [0.0291, 0.1342] },
    per_week: [{ week_start_day: 21000, sold: 7, done: 20, days_improvement: 0.1188, brier_improvement: 0.1562 }, { week_start_day: 21007, sold: 15, done: 20, days_improvement: -0.2, brier_improvement: -0.0584 }] } }));
  el = mount(c, c.undercutValidationCard());
  await c.flush();
  assert.ok(/Model is off\./.test(el.textContent), "off even when the evidence supports it");
  assert.strictEqual(el.querySelector("[data-uv-verdict]").getAttribute("data-why"), "ok");
  const cmp = byAttr(el, "aria-label", "Fixed queue against the undercut model");
  assert.ok(cmp && /0\.74/.test(cmp.textContent) && /0\.38/.test(cmp.textContent) && /\+0\.25 to \+0\.47/.test(cmp.textContent));
  assert.strictEqual(el.querySelector("[data-uv-weeks]").querySelectorAll("tbody tr").length, 2);
  assert.ok(/no snapshot before posting \(6\)/.test(el.querySelector("[data-uv-why-not]").textContent));
});

// ── post-price card: what the best price was ranked on ─────────────────────────────────────────────────────────
const PP = (over = {}) => ({ best: { price: 899, units_ahead: 4, days: 0.9, profit: 2270, per_day: 2522, revenue: 4270, revenue_per_day: 4744, ok: true, profit_after_deposit: 1960, per_day_after_deposit: 2178 },
  candidates: [{ price: 899, units_ahead: 4, days: 0.9, profit: 2270, per_day: 2522, ok: true, per_day_after_deposit: 2178 }, { price: 1299, units_ahead: 44, days: 3.4, profit: 4170, per_day: 1226, ok: true, per_day_after_deposit: 785 }],
  days_basis: "fixed_queue", caveats: [], cost_known: true, units: 5, ranked_on: "per_day_after_deposit",
  deposit_ranking: { used: true, reason: "each price ranked after its own expected deposit cost", best_before_deposit: 1299, changed_price: true },
  deposit: { amount: 100, basis: "learned", expected_cost: 310, expected_cost_basis: "deposit x expiries" }, ...over });
test("post-price card: ranked_on, the fallback reason once (not again as a caveat), and the kept before-deposit price", () => {
  const c = app();
  let el = mount(c, c.postPriceCard(PP(), null));
  assert.strictEqual(el.querySelector("[data-ranked-on]").getAttribute("data-ranked-on"), "per_day_after_deposit");
  assert.ok(/after each price's own expected deposit cost/.test(el.querySelector("[data-ranked-on]").textContent));
  assert.ok(el.querySelector("[data-deposit-ranking=changed]"), "the deposit risk lowered the pick");
  assert.ok(el.querySelectorAll("th").some((th) => /after deposit/.test(th.textContent)), "the table shows what the ranking used");
  el = mount(c, c.postPriceCard(PP({ ranked_on: "per_day", deposit_ranking: { used: false, reason: "fallback to before-deposit ranking: no chance-to-sell estimate" },
    caveats: [{ code: "deposit_not_ranked", text: "the price is ranked before the deposit: fallback to before-deposit ranking: no chance-to-sell estimate" }] }), null));
  assert.ok(/Fallback to before-deposit ranking: no chance-to-sell estimate/.test(el.querySelector("[data-deposit-ranking=fallback]").textContent));
  assert.strictEqual((el.textContent.match(/no chance-to-sell estimate/g) || []).length, 1, "said once");
  assert.ok(!el.querySelectorAll("th").some((th) => /after deposit/.test(th.textContent)));
  el = mount(c, c.postPriceCard(PP({ deposit_ranking: { used: true, reason: "r", kept_before_deposit: "a dearer price only looked better; the deposit risk never raises the price", best_before_deposit: 899, changed_price: false } }), null));
  assert.ok(/Kept the before-deposit price/.test(el.querySelector("[data-deposit-ranking=kept]").textContent) && /never raises the price/.test(el.textContent));
  el = mount(c, c.postPriceCard(PP({ ranked_on: undefined, deposit_ranking: undefined }), null));
  assert.ok(!el.querySelector("[data-ranked-on]"), "an older payload shows no ranking line");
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
