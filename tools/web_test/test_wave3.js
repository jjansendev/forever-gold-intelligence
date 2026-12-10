// UI review wave 3 fixes (docs/audits/UI_REVIEW_WAVE3.md): H1 house confirm (busy, one dialog, Cancel first, no
// Enter default, warnings acknowledged), M1 dialog name / focus trap / focus return, H2 one realised-GPH rule and
// cell on the farming page, H4 info popovers follow a focus scroll, H6 board rows and Your plan marked when Best
// actions rejects them, M4 expired Best actions, M5 the score is not styled as income, plus M2, M3 and M9.
// Synthetic payloads (invented numbers). Usage: node tools/web_test/test_wave3.js
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const mount = (c, el) => { c.document.body.append(el); return el; };
const box = (c, kids) => mount(c, c.h("div", {}, ...[].concat(kids)));
const app = () => { const c = loadApp(); c.run("state.market = 'forever.us.pvp.horde'"); return c; };
const NOW = Date.now();
const key = (c, k, shift = false) => { const e = new c.Event("keydown", { key: k }); e.shiftKey = shift; c.document.dispatchEvent(e); return e; };

// ── H1 / M1: the house confirm ─────────────────────────────────────────────
const HOUSE = { houses: [{ house: "house-113", status: "eligible", candidate: "forever.us.pvp.horde", runner_up: "forever.us.pvp.neutral", text: "12 scans" }], audit: [] };
const plan = (warnings) => ({ ok: true, applied: false, plan: { state: "provisional", text: "12 snapshot batch(es) move" }, errors: [], warnings });

test("H1: Confirm shows a busy state, a double click opens one dialog, Cancel has the focus and Enter applies nothing", async () => {
  const c = app();
  let release;
  c.on("POST", "/api/houses/confirm", (req) => req.body.yes ? { json: { ok: true, applied: true } } : new Promise((res) => { release = () => res({ json: plan([]) }); }));
  const el = box(c, c.housesView(HOUSE, () => {}));
  const btn = el.querySelectorAll("button[data-do=house-confirm]").pop();
  btn.click(); btn.click();                              // a double click while the plan loads
  await c.flush(10);
  assert.ok(btn.disabled && /Loading plan/.test(c.text(btn)), "busy while the plan loads: " + c.text(btn));
  release(); await c.flush(30);
  assert.strictEqual(c.document.querySelectorAll(".modal").length, 1, "one dialog");
  assert.strictEqual(c.requests.filter((r) => r.url === "/api/houses/confirm").length, 1, "one plan request");
  assert.strictEqual(c.text(c.document.activeElement), "Cancel", "the safe choice has the focus");
  const go = [...c.document.querySelectorAll(".modal button")].find((b) => c.text(b) === "Confirm and move the data");
  assert.ok(go && !go.classList.contains("primary") && go.getAttribute("type") === "button", "the step is not the Enter default");
  c.document.querySelector(".modal").dispatchEvent(new c.Event("submit"));
  await c.flush(30);
  assert.ok(!c.requests.some((r) => r.body && r.body.yes), "Enter/submit sends no yes:true");
  assert.strictEqual(c.document.querySelectorAll(".modal").length, 1, "and the dialog stays");
  go.click(); await c.flush(30);
  assert.strictEqual(c.requests.filter((r) => r.body && r.body.yes).length, 1, "an explicit click applies it");
});

test("H1: warnings in the plan must be acknowledged before Confirm is enabled", async () => {
  const c = app();
  c.on("POST", "/api/houses/confirm", (req) => ({ json: req.body.yes ? { ok: true, applied: true } : plan(["Only 2 supporting scans"]) }));
  const el = box(c, c.housesView(HOUSE, () => {}));
  el.querySelectorAll("button[data-do=house-confirm]").pop().click();
  await c.flush(30);
  const dlg = c.document.querySelector(".modal");
  assert.ok(/Check first/.test(c.text(dlg)) && /Only 2 supporting scans/.test(c.text(dlg)));
  const go = [...dlg.querySelectorAll("button")].find((b) => c.text(b) === "Confirm and move the data");
  const ack = dlg.querySelector("input[data-ack]");
  assert.ok(go.disabled && ack, "disabled until the warnings are acknowledged");
  go.click(); await c.flush(20);
  assert.ok(!c.requests.some((r) => r.body && r.body.yes), "a click on the disabled button does nothing");
  ack.checked = true; ack.dispatchEvent(new c.Event("change"));
  assert.ok(!go.disabled, "enabled once ticked");
  go.click(); await c.flush(30);
  assert.strictEqual(c.requests.filter((r) => r.body && r.body.yes).length, 1);
});

test("M1: a dialog is named by its title, keeps Tab inside and gives the focus back when it closes", async () => {
  const c = app();
  const opener = mount(c, c.h("button", {}, "Open"));
  opener.focus();
  const p = c.modal("Please confirm", c.h("p", {}, "Sure?"), [{ label: "Cancel", value: false }, { label: "OK", value: true, primary: true }]);
  const dlg = c.document.querySelector(".modal");
  const title = c.document.querySelector("#" + dlg.getAttribute("aria-labelledby"));
  assert.ok(title && c.text(title) === "Please confirm", "aria-labelledby points at the title");
  const [cancel, ok] = dlg.querySelectorAll("button");
  assert.strictEqual(c.document.activeElement, ok, "an ordinary dialog still focuses its primary button");
  const e1 = key(c, "Tab");
  assert.ok(e1.defaultPrevented && c.document.activeElement === cancel, "Tab from the last control wraps to the first");
  const e2 = key(c, "Tab", true);
  assert.ok(e2.defaultPrevented && c.document.activeElement === ok, "Shift+Tab from the first wraps to the last");
  key(c, "Escape");
  assert.strictEqual(await p, null);
  assert.strictEqual(c.document.activeElement, opener, "focus returns to the opener");
});

// ── H2: one realised-GPH rule and one cell ─────────────────────────────────
test("H2: a zone and a session with no realised figure both say 'none yet' with the same note; coin only is said", () => {
  const c = app();
  const note = "no sales data: no auction sale mail has been recorded, so only the estimate is shown";
  const zone = mount(c, c.realisedGphCell(null, null, note));
  const sess = mount(c, c.farmRealisedCell({ gph: { gph_realised_so_far: null, realised_note: note } }));
  for (const el of [zone, sess]) {
    assert.ok(/^none yet/.test(c.text(el)) && !el.querySelector(".money"), "no number: " + c.text(el));
    assert.strictEqual(el.querySelector(".info").getAttribute("data-tip"), note);
  }
  const coin = mount(c, c.realisedGphCell(2500, 0, null));
  assert.ok(/coin only \(no sales yet\)/.test(c.text(coin)) && !/0% sold/.test(c.text(coin)) && coin.querySelector(".tag-act"));
  const part = mount(c, c.realisedGphCell(2500, 0.5, "from 1 of 2 sessions"));
  assert.ok(/50% sold/.test(c.text(part)) && part.querySelector(".info"));
});

// ── H4: info popovers ──────────────────────────────────────────────────────
test("H4: the scroll that focusing a dot causes keeps its popover; a scroll after the focus left hides it", () => {
  const c = app();
  const dot = mount(c, c.run("info")("What the number means"));
  c.innerWidth = 1440; c.innerHeight = 900;              // the stub has no layout: place the dot inside the viewport
  dot.getBoundingClientRect = () => ({ top: 400, left: 100, right: 115, bottom: 415, width: 15, height: 15 });
  dot.focus(); c.run("InfoTip").show(dot);
  c.run("InfoTip").onScroll();                          // Tab scrolled the dot into view
  const pop = c.run("InfoTip").el;
  assert.ok(!pop.hidden && c.text(pop) === "What the number means", "still shown");
  dot.getBoundingClientRect = () => ({ top: -400, left: 100, right: 115, bottom: -385, width: 15, height: 15 });
  c.run("InfoTip").onScroll();
  assert.ok(pop.hidden, "hidden once the focused dot has left the viewport");
  dot.getBoundingClientRect = () => ({ top: 400, left: 100, right: 115, bottom: 415, width: 15, height: 15 });
  c.run("InfoTip").show(dot); dot.blur(); c.run("InfoTip").onScroll();
  assert.ok(pop.hidden, "hidden once the dot has no focus");
  // M9: a chip explained only by a title is now a focus tip
  const chip = mount(c, c.tipped(c.h("span", { class: "pill", title: "old" }, "price flat"), "The price has not reacted yet"));
  assert.ok(chip.getAttribute("tabindex") === "0" && chip.getAttribute("data-tip") === "The price has not reacted yet" && chip.getAttribute("title") === null);
});

// ── Best actions: H6, M4, M5 ───────────────────────────────────────────────
const ACT = (over = {}) => ({ id: "flip:1:a>a", kind: "flip", label: "Flip", page: "flips", item_key: "1", name: "Sample Ore", score: 41230, score_rank: 1,
  profit: 90000, p10: 30000, days: 1.5, cost: 200000, conf: 0.8, opp: { action: "Buy 20", rank_reason: "#1", age_s: 1200, basis: "live" },
  stops: { expires: { value: NOW + 3600000, expired: false } }, cart: null, ...over });
const BEST = (over = {}) => ({ actions: [], eligible: 0, unranked: [], ineligible: [], needs_recipe: [], score_unit: "copper a day",
  capital: { copper: null }, prefs: {}, notes: [], ...over });

test("M5: the score reads as a risk-adjusted ranking figure with its unit, never as money that will arrive", () => {
  const c = app();
  const s = mount(c, c.scoreFigure(41230, "copper a day"));
  assert.ok(s.classList.contains("score-val") && /^≈ 4g 12s 30c a day · risk-adjusted score$/.test(c.text(s)), c.text(s));
  assert.ok(/risk-adjusted score/.test(s.getAttribute("data-csv")));
  assert.ok(/^≈ 0\.5 gold a day per 1,000 gold tied up$/.test(c.text(mount(c, c.scoreFigure(0.5, "gold a day per 1,000 gold tied up", { bare: true })))));
  const view = box(c, c.bestActionsView(BEST({ actions: [ACT()], eligible: 1 })));
  const th = view.querySelectorAll("th").find((t) => /Score/.test(c.text(t)));
  assert.ok(/Score \(risk-adj\.\)/.test(c.text(th)) && /not income/.test(th.getAttribute("title")));
  assert.ok(!view.querySelector("tbody td b .score-val"), "not bold like a key figure");
});

test("M4: an expired row is marked stale, stepped down and offers 'Rescan first' instead of the cart", () => {
  const c = app();
  const old = ACT({ id: "flip:2:a>a", score_rank: 2, cart: { group: "flip", item_key: "2", q: 1, max: 1, from: "forever.us.pvp.horde", to: "forever.us.pvp.horde", sell: 2 },
    stops: { expires: { value: NOW - 3600000, expired: true, observed_at: NOW - 90000000 } } });
  const view = box(c, c.bestActionsView(BEST({ actions: [ACT(), old], eligible: 2 })));
  const rows = view.querySelectorAll("table")[0].querySelectorAll("tbody tr");
  assert.ok(!rows[0].classList.contains("expired") && rows[1].classList.contains("expired"));
  assert.ok(rows[1].querySelector("[data-expired]") && rows[1].querySelector("[data-rescan]") && !/\+ Cart/.test(c.text(rows[1])), c.text(rows[1]));
  assert.ok(rows[1].querySelector(".trust.t-stale") && /stale/.test(c.text(rows[1].querySelector(".trust"))), "the badge says stale");
  assert.ok(view.querySelector(".state.stale"), "the stale notice above the list");
  // H5: the decision figures are in the first cell for narrow screens, and Why not comes second
  assert.ok(rows[0].querySelector("[data-narrow-figures]") && /Worst likely/.test(c.text(rows[0].querySelector("[data-narrow-figures]"))));
});

test("H6: a board row and a plan entry that Best actions rejects are marked with its reasons; the board says it has no limits", async () => {
  const c = app();
  const row = (id, kind, key, name) => ({ id, kind, label: kind, page: "crafting", item_key: key, name, plan: "make it", gpd: 2522, profit: 2416, p10: 2167, days: 0.96, cost: 3300, gpd_k: 760, conf: 0.03, cart: null });
  c.on("GET", "/api/opportunities", () => ({ json: { rows: [row("craft:9100002:h>h", "craft", "9100002", "Sample Healing Potion"), row("flip:9000001:h>h", "flip", "9000001", "Sample Ore")],
    labels: { craft: "Craft", flip: "Flip" }, counts: { craft: 1, flip: 1 }, total: 2, measure: "gold per day", notes: [], built_at: NOW } }));
  c.on("GET", "/api/track-record", () => ({ json: { strategies: [], notes: [], min_resolved: 10 } }));
  const parts = await c.opportunitiesParts();
  const board = mount(c, parts.board);
  assert.ok(/without your limits/.test(c.text(board.querySelector("[data-board-basis]"))));
  assert.strictEqual(board.querySelectorAll("[data-gate-fail]").length, 0, "nothing marked before Best actions answers");
  const best = BEST({ ineligible: [{ id: "craft:9100002:h>h", kind: "craft", name: "Sample Healing Potion", profit: 2416, cost: 3300, reasons: ["confidence: confidence 0.03 (minimum 0.40)"] }],
    actions: [{ ...ACT(), id: "flip:9000001:h>h" }], eligible: 1 });
  parts.setGates(best);
  const marks = board.querySelectorAll("[data-gate-fail]");
  assert.strictEqual(marks.length, 1, "only the rejected row");
  // one short chip on the row; the full reason on hover and keyboard focus (tipped)
  assert.ok(/Sample Healing Potion/.test(c.text(marks[0].closest("tr"))) && c.text(marks[0]) === "fails: confidence 0.03 < 0.40", c.text(marks[0]));
  assert.ok(marks[0].getAttribute("tabindex") === "0" && /^Fails your limits: confidence 0\.03 \(minimum 0\.40\)\.$/.test(marks[0].getAttribute("data-tip")), marks[0].getAttribute("data-tip"));
  assert.ok(marks[0].closest("tr").classList.contains("gate-failed"));
  assert.ok(/1 row shown here is not recommended there/.test(c.text(board.querySelector("[data-board-basis]"))));
  // the board's order is unchanged
  assert.ok(/Sample Healing Potion/.test(c.text(board.querySelectorAll("tbody tr")[0])));
  // a row Best actions did not evaluate at all (an older board build) is said, never read as a pass
  parts.setGates(BEST({ ineligible: best.ineligible, actions: [], eligible: 0 }));
  assert.ok(/not checked/.test(c.text(board.querySelectorAll("tbody tr")[1])));
  // Your plan's entry is matched by strategy and key
  const idx = c.gateIndex(best), gateFor = c.run("gateFor");
  assert.ok(gateFor(idx, "craft", 9100002) && !gateFor(idx, "flip", "9000001") && !gateFor(null, "craft", 9100002));
  // a failed Best actions answer is said on the board
  parts.setGates(null, "boom");
  assert.ok(/Could not check these rows against your limits \(boom\)/.test(c.text(board.querySelector("[data-board-basis]"))));
});

// ── M2, M3 ─────────────────────────────────────────────────────────────────
test("M2: a post price that loses money at every price is never titled a recommendation", () => {
  const c = app();
  const pp = { cost_known: true, units: 20, best: { price: 9000, days: 1.2, units_ahead: 4, profit: -12000, per_day: -10000 },
    candidates: [{ price: 9000, units_ahead: 4, days: 1.2, ok: true, per_day: -10000 }], caveats: [{ code: "no_profitable_price", text: "smallest loss" }] };
  const el = mount(c, c.postPriceCard(pp));
  assert.ok(!/Best price to post/.test(c.text(el)) && /Posting loses money/.test(c.text(el)));
  assert.ok(el.querySelector("[data-post-loses]") && /Least loss at/.test(c.text(el)), c.text(el));
  const fine = mount(c, c.postPriceCard({ ...pp, best: { ...pp.best, profit: 5000, per_day: 4000 }, caveats: [] }));
  assert.ok(/Best price to post/.test(c.text(fine)) && !fine.querySelector("[data-post-loses]"));
});

test("M3: speculative resale and flagged catalogue profits are muted, not in the profit colour", () => {
  const c = app();
  const v = mount(c, c.softPnl(18000, "speculative"));
  assert.ok(v.classList.contains("soft-val") && !v.classList.contains("up") && /^\+1g 80s \(speculative\)$/.test(c.text(v)), c.text(v));
  const el = box(c, c.craftCatalogView({ can_craft: { total: 2, rows: [{ name: "A", profit: 900000, roi: 9.5, suspect_margin: true }, { name: "B", profit: 5000, roi: 0.3 }] }, rules: {}, filtered: {} }, "can_craft"));
  const rows = el.querySelectorAll("tbody tr");
  assert.ok(rows[0].querySelector(".soft-val") && !rows[0].querySelector("td .up"), "the flagged row is muted");
  assert.ok(rows[1].querySelector(".up"), "an ordinary profit keeps its colour");
});

(async () => {
  let fail = 0;
  for (const [name, fn] of tests) {
    try { await fn(); console.log("ok   " + name); } catch (e) { fail++; console.log("FAIL " + name + "\n     " + (e && e.stack || e)); }
  }
  console.log(`${tests.length - fail}/${tests.length} passed`);
  process.exit(fail ? 1 : 0);
})();
