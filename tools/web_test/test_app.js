// Dashboard regression tests without a browser: web/app.js runs in node on the tiny DOM (dom.js), with
// fetch answered by per-test stubs. Usage: node tools/web_test/test_app.js  (exit code 1 on a failure).
// core/tests/test_dashboard_js.py runs it as part of the pytest suite.
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const fresh = () => {
  const c = loadApp();
  c.run("if (typeof POLL_SCALE !== \"undefined\") POLL_SCALE = 0.001");
  return c;
};
const toastText = (c) => c.text(c.document.querySelector("#toast"));
const mount = (c, el) => { c.document.body.append(el); return el; };
const change = (c, el) => el.dispatchEvent(new c.Event("change"));
const flush = (c, ms = 30) => c.flush(ms);

// ── GB-037 / APP-010: controls show the error and go back to the server's state ──────────────────
test("GB-037 privacy cloud-AI switch: failed save -> toast, switch back to the server's state", async () => {
  const c = fresh();
  c.on("GET", "/api/privacy", () => ({ json: { cloud_llm_allowed: false, cloud_llm_forced_off: false, disclosure: "d", stored_player_names: 0 } }));
  c.on("GET", "/api/advisor/status", () => ({ json: { ready: false, provider: "none" } }));
  c.on("POST", "/api/settings", () => ({ status: 503, json: { error: "database busy: NOT saved" } }));
  const el = mount(c, c.aiCard({ llm: null }));
  await flush(c);
  let box = el.querySelector("input[type=checkbox]");
  assert.strictEqual(box.checked, false);
  box.checked = true; change(c, box);
  await flush(c);
  assert.match(toastText(c), /Not saved.*NOT saved/);
  box = el.querySelector("input[type=checkbox]");
  assert.strictEqual(box.checked, false, "the switch shows what the server has (off)");
  assert.ok(c.requests.some((r) => r.method === "POST" && r.url === "/api/settings" && r.body["privacy.cloud_llm"] === true));
});

test("GB-037 notification checkbox and min profit: failed save reverts to the server's values", async () => {
  const c = fresh();
  const server = { enabled: true, mac: false, discord: false, buy_signals: true, price_alerts: true, vendor_flips: true, undercuts: true, min_profit: 20000 };
  c.on("GET", "/api/alert-settings", () => ({ json: { ...server } }));
  c.on("POST", "/api/alert-settings", (r) => (r.body.min_profit === "zz" ? { status: 400, json: { error: "min_profit: enter an amount like 5g or 50s", field: "min_profit" } }
    : { status: 503, json: { error: "busy" } }));
  const el = mount(c, c.notifyCard());
  await flush(c);
  const box = el.querySelector("input[data-setting=enabled]");
  box.checked = false; change(c, box);
  await flush(c);
  assert.strictEqual(box.checked, true, "back to the server's 'on'");
  assert.match(toastText(c), /Not saved/);
  const minp = el.querySelector("input[data-setting=min_profit]");
  minp.value = "zz"; change(c, minp);
  await flush(c);
  assert.match(toastText(c), /min_profit: enter an amount/);
  assert.strictEqual(minp.value, c.fmtGold(20000), "the field shows the saved amount again");
});

test("GB-037 notification checkbox: success shows the server's answer", async () => {
  const c = fresh();
  c.on("GET", "/api/alert-settings", () => ({ json: { enabled: false, min_profit: 0 } }));
  c.on("POST", "/api/alert-settings", () => ({ json: { enabled: true, min_profit: 0 } }));
  const el = mount(c, c.notifyCard());
  await flush(c);
  const box = el.querySelector("input[data-setting=enabled]");
  box.checked = true; change(c, box);
  await flush(c);
  assert.strictEqual(box.checked, true);
  assert.strictEqual(toastText(c), "Saved.");
});

test("GB-037 remote view toggle: failed turn-on says so and repaints the server's state", async () => {
  const c = fresh();
  c.on("GET", "/api/remote", () => ({ json: { enabled: false } }));
  c.on("POST", "/api/remote", () => ({ status: 503, json: { error: "busy" } }));
  const el = mount(c, c.remoteCard());
  await flush(c);
  const btn = el.querySelectorAll("button").find((b) => c.text(b) === "Turn on");
  btn.click();
  await flush(c);
  assert.match(toastText(c), /Not saved \(turn on\): busy/);
  assert.ok(el.querySelectorAll("button").some((b) => c.text(b) === "Turn on"), "still shows Off / Turn on");
});

test("GB-037 Compact: a refused start says so and re-reads the card", async () => {
  const c = fresh();
  let gets = 0;
  c.on("GET", "/api/db-compact", () => { gets++; return { json: { requested: false, size_mb: 10, free_mb: 1 } }; });
  c.on("POST", "/api/db-compact", () => ({ status: 409, json: { error: "a backup is running" } }));
  const el = mount(c, c.dbCompactCard());
  await flush(c);
  el.querySelectorAll("button").find((b) => /Compact/.test(c.text(b))).click();
  await flush(c);
  assert.match(toastText(c), /Not saved \(Compact\): a backup is running/);
  assert.strictEqual(gets, 2, "the card was loaded again from the server");
});

test("GB-037 saveControl: server unreachable for the re-read -> previous value", async () => {
  const c = fresh();
  let v = "new";
  const r = await c.saveControl(async () => { throw new Error("can't reach Gold Intel"); },
    { set: (x) => { v = x; }, prev: "old", reload: async () => { throw new Error("down"); } });
  assert.strictEqual(r, undefined);
  assert.strictEqual(v, "old");
  assert.match(toastText(c), /Not saved: can't reach/);
});

// ── GB-115 / APP-015: polls stop ──────────────────────────────────────────────────────────────────
test("GB-115 poll gives up after POLL_MAX_FAILS failures in a row and says so", async () => {
  const c = fresh();
  const el = mount(c, c.h("div"));
  let n = 0;
  c.pollWhile(el, async () => { n++; throw new Error("down"); }, () => {}, () => true, 10);
  await flush(c, 1500);
  assert.strictEqual(n, c.run("POLL_MAX_FAILS"));
  assert.ok(el.querySelector(".poll-stopped"));
  const before = n; await flush(c, 300);
  assert.strictEqual(n, before, "no further requests");
});

test("GB-115 poll stops when the card has left the page", async () => {
  const c = fresh();
  const el = mount(c, c.h("div"));
  let n = 0;
  c.pollWhile(el, async () => { n++; return { busy: true }; }, () => {}, (d) => d.busy, 10);
  await flush(c, 100);
  assert.ok(n >= 1);
  el.remove();
  const before = n; await flush(c, 300);
  assert.ok(n <= before + 1, "at most the request in flight");
});

test("GB-115 backups card polls while busy and stops when done", async () => {
  const c = fresh();
  let n = 0, started = false;
  c.on("GET", "/api/backups", () => { if (started) n++; return { json: { enabled: true, keep: 5, dir: "/x", busy: started && n < 3, backups: [] } }; });
  c.on("POST", "/api/backups/create", () => (started = true) && ({ json: { enabled: true, keep: 5, dir: "/x", busy: true, backups: [] } }));
  const el = mount(c, c.backupsCard());
  await flush(c);
  el.querySelectorAll("button").find((b) => c.text(b) === "Back up now").click();
  await flush(c, 500);
  const at = n; await flush(c, 300);
  assert.strictEqual(n, at, "stopped once the backup was no longer busy");
  assert.ok(n >= 3);
});

// ── GB-116 / APP-016: only the deals shown are marked seen ───────────────────────────────────────
test("GB-116 the Alerts page marks seen only the unseen deals it shows", async () => {
  const c = fresh();
  const deals = [{ alert_key: "a", kind: "flip", title: "A", created_at: 3, seen_at: null },
    { alert_key: "b", kind: "flip", title: "B", created_at: 2, seen_at: 5 }, { alert_key: "c", kind: "flip", title: "C", created_at: 1, seen_at: null }];
  assert.deepStrictEqual(c.run("dealsToMarkSeen")(deals), ["a", "c"]);
  c.on("GET", "/api/deals", () => ({ json: { deals, unseen: 7 } }));
  c.on("POST", "/api/deals/seen", () => ({ json: { ok: true } }));
  const page = await c.run("routes").alerts.fn();
  await flush(c);
  const seen = c.requests.find((r) => r.method === "POST" && r.url === "/api/deals/seen");
  assert.deepStrictEqual(seen.body, { keys: ["a", "c"] });
  assert.match(c.text(page), /5 older unseen deal\(s\) aren't shown/);
});

// ── GB-117 / APP-017: cart card ───────────────────────────────────────────────────────────────────
test("GB-117 cart Max cost sorts on what it shows (units still to buy) and onlyGroup filters", async () => {
  const c = fresh();
  c.run(`Cart.items = [
    { k: "x", group: "item", id: 1, name: "Bought most", q: 100, bought: 99, max: 100, from: "horde", to: "" },
    { k: "y", group: "item", id: 2, name: "None bought", q: 10, bought: 0, max: 100, from: "horde", to: "" },
    { k: "z", group: "flip", id: 3, name: "A flip", q: 1, max: 5, from: "horde", to: "horde" }];
    Cart.changed = Cart.changed || (() => {});`);
  c.localStorage.setItem("gi.sort.cart.item", JSON.stringify({ key: "cost", asc: false }));
  const el = mount(c, c.cartCard());
  c.run("Cart.changed && Cart.changed()");
  await flush(c);
  const names = el.querySelectorAll("tbody tr").map((tr) => c.text(tr)).filter((t) => /Bought most|None bought/.test(t));
  assert.ok(names.length === 2, "two item rows: " + names.length);
  assert.match(names[0], /None bought/, "10 left x 100 > 1 left x 100 (sorting on q put 'Bought most' first)");
  const only = mount(c, c.cartCard("flip"));
  c.run("Cart.changed && Cart.changed()");
  await flush(c);
  const txt = c.text(only);
  assert.ok(/A flip/.test(txt) && !/None bought/.test(txt), "cartCard('flip') shows only the flip group");
});

// ── Fit to my capital (cart): a view of the saved cart divided by the capital, never a change to it ─────
test("cart Fit to my capital: asks the app, shows buy N of M and the total vs capital; off hides it", async () => {
  const c = fresh();
  c.run(`Cart.items = [
    { k: "a", group: "flip", id: 1, name: "Linen", q: 10, bought: 2, max: 100, from: "horde", to: "horde", profit_unit: 50 },
    { k: "b", group: "flip", id: 2, name: "Ore", q: 5, bought: 0, max: 1000, from: "horde", to: "horde" }];
    Cart.dirty = () => false;`);
  const answer = (mode) => ({ json: { mode, house: "all", capital: 2000, spent: 1800, total: 5800, left: 200, source: "saved", saved_capital: 3000, reserve: 1000,
    houses: [{ house: "horde", lines: 2, spent: 1800, total: 5800 }],
    lines: [{ k: "a", q: 8, max: 100, p: 50, n: 8, cost: 800, state: "all" }, { k: "b", q: 5, max: 1000, p: null, n: 1, cost: 1000, state: "part" }] } });
  c.on("GET", "/api/cart/allocation", (r) => answer(new URL("http://x" + r.url).searchParams.get("mode")));
  const el = mount(c, c.cartCard());
  await flush(c);
  assert.ok(!c.requests.some((r) => r.url.startsWith("/api/cart/allocation")), "off by default: no request");
  const box = el.querySelectorAll("input").find((i) => i.getAttribute("type") === "checkbox");
  box.checked = true; change(c, box);
  await flush(c, 60);
  const q = c.requests.filter((r) => r.url.startsWith("/api/cart/allocation"));
  assert.strictEqual(q.length, 1, "one request");
  assert.match(q[0].url, /mode=best/); assert.match(q[0].url, /house=all/); assert.doesNotMatch(q[0].url, /capital=/);
  const txt = c.text(el);
  assert.match(txt, /buy 8 of 8/); assert.match(txt, /buy 1 of 5/); assert.match(txt, /doesn't fit|part/);
  assert.match(txt, /Spend .* of .*saved capital .* reserve/, txt.slice(0, 400));
  // the mode and an amount: a new request with them
  const sel = el.querySelectorAll("select")[0];
  sel.value = "prop"; change(c, sel);
  await flush(c, 60);
  const amount = el.querySelectorAll("input").find((i) => i.getAttribute("placeholder") === "saved capital");
  amount.value = "500g"; change(c, amount);
  await flush(c, 60);
  const last = c.requests.filter((r) => r.url.startsWith("/api/cart/allocation")).pop();
  assert.match(last.url, /mode=prop/); assert.match(last.url, /capital=500g/);
  assert.strictEqual(c.run("Cart.items[0].q"), 10, "the cart itself is unchanged");
  const box2 = el.querySelectorAll("input").find((i) => i.getAttribute("type") === "checkbox");
  box2.checked = false; change(c, box2);
  await flush(c);
  assert.doesNotMatch(c.text(el), /buy 8 of 8/, "off: the Fit column is gone");
});

// ── Fit to my capital -> the quantities the game gets (cartgame, 2026-11-29) ─────────────────────────
const fitAnswer = { json: { mode: "best", house: "all", capital: 2000, spent: 1800, total: 5800, left: 200, source: "override", saved_capital: null, reserve: 0,
  houses: [{ house: "alliance", lines: 2, spent: 1800, total: 5800 }],
  lines: [{ k: "a", q: 8, max: 100, p: 50, n: 8, cost: 800, state: "all" }, { k: "b", q: 5, max: 1000, p: null, n: 1, cost: 1000, state: "part" }] } };
const fitCart = (c) => c.run(`Cart.items = [
    { k: "a", group: "cross", id: 1, name: "Linen", q: 10, bought: 2, max: 100, from: "alliance", to: "neutral", profit_unit: 50 },
    { k: "b", group: "cross", id: 2, name: "Ore", q: 5, bought: 0, max: 1000, from: "alliance", to: "neutral" }];
    Cart.dirty = () => false;`);
async function fitOn(c, el) {
  const box = el.querySelectorAll("input").find((i) => i.getAttribute("type") === "checkbox");
  box.checked = true; change(c, box);
  await flush(c, 60);
}
test("cart Fit on: Qty shows the split (bold) of the line's quantity; Send to game posts fit", async () => {
  const c = fresh();
  fitCart(c);
  c.on("GET", "/api/cart/allocation", () => fitAnswer);
  let posted = null;
  c.on("POST", "/api/cart", (r) => { posted = r.body; return { json: { items: r.body.items, rev: 2, dropped: [], sending: false, addon_data: { state: "ok", written_at: Date.now() }, fit_sent: { lines: 2, capital: 2000, mode: "best" } } }; });
  const el = mount(c, c.cartCard());
  await fitOn(c, el);
  const cells = el.querySelectorAll(".fit-qty").map((x) => c.text(x));
  assert.ok(cells.some((t) => /^1 of/.test(t)), "Ore: bold 1 of the input (5): " + JSON.stringify(cells));
  assert.ok(!cells.some((t) => /^10 of/.test(t)), "Linen: 2 bought + 8 = 10 = the whole line: plain input");
  assert.match(c.text(el), /Where to buy: Alliance AH: 2/);
  const sendBtn = el.querySelectorAll("button").find((b) => /Send to game/.test(c.text(b)));
  assert.match(c.text(sendBtn), /capital split/);
  sendBtn.dispatchEvent(new c.Event("click"));
  await flush(c, 60);
  assert.ok(posted && posted.send === true, "sent");
  assert.deepStrictEqual(JSON.parse(JSON.stringify(posted.fit)), { on: true, mode: "best", house: "all" }, "fit in the payload");
  assert.strictEqual(posted.items[1].q, 5, "the cart's own quantity is posted; the app applies the split to the file");
  assert.match(c.text(el), /\/reload/, "says /reload");
  assert.match(c.text(el), /capital split/);
});
test("cart Fit off: Send to game posts no fit (the full quantities)", async () => {
  const c = fresh();
  fitCart(c);
  let posted = null;
  c.on("POST", "/api/cart", (r) => { posted = r.body; return { json: { items: r.body.items, rev: 2, dropped: [], sending: false, addon_data: { state: "ok", written_at: Date.now() } } }; });
  const el = mount(c, c.cartCard());
  await flush(c);
  el.querySelectorAll("button").find((b) => c.text(b) === "Send to game").dispatchEvent(new c.Event("click"));
  await flush(c, 60);
  assert.ok(posted && posted.send === true && posted.fit === undefined, "no fit: " + JSON.stringify(posted && posted.fit));
});
test("cart Apply to cart writes the split with q0; Restore full quantities puts it back", async () => {
  const c = fresh();
  fitCart(c);
  c.on("GET", "/api/cart/allocation", () => fitAnswer);
  const posts = [];
  c.on("POST", "/api/cart", (r) => { posts.push(JSON.parse(JSON.stringify(r.body))); return { json: { items: r.body.items, rev: 3, dropped: [] } }; });
  const el = mount(c, c.cartCard());
  await fitOn(c, el);
  el.querySelectorAll("button").find((b) => c.text(b) === "Apply to cart").dispatchEvent(new c.Event("click"));
  await flush(c, 60);
  const ap = posts.pop();
  const ore = ap.items.find((x) => x.k === "b"), linen = ap.items.find((x) => x.k === "a");
  assert.ok(ore.q === 1 && ore.q0 === 5, "Ore: 1 of 5 " + JSON.stringify(ore));
  assert.ok(linen.q === 10 && linen.q0 === undefined, "Linen fits: unchanged");
  assert.ok(ap.edited.includes("b"), "sent as an edit of that line");
  const restore = el.querySelectorAll("button").find((b) => c.text(b) === "Restore full quantities");
  assert.ok(restore, "Restore offered");
  restore.dispatchEvent(new c.Event("click"));
  await flush(c, 60);
  const rs = posts.pop().items.find((x) => x.k === "b");
  assert.ok(rs.q === 5 && rs.q0 === undefined, "Ore back to 5 " + JSON.stringify(rs));
});

// ── GB-122: the Flipping page's strategy is saved in the app ───────────────────────────────────────
test("GB-122 choosing a strategy saves flip_strategy; a failed save puts the saved one back", async () => {
  const c = fresh();
  let fail = false;
  c.on("POST", "/api/settings", (r) => (fail ? { status: 503, json: { error: "busy" } } : { json: { flip_strategy: r.body.flip_strategy } }));
  c.on("GET", "/api/settings", () => ({ json: { flip_strategy: "aggressive" } }));
  const sel = c.h("select", {}, ["conservative", "balanced", "aggressive"].map((v) => c.h("option", { value: v, selected: v === "balanced" }, v)));
  sel.dataset.saved = "balanced";
  sel.value = "aggressive";
  await c.saveFlipStrategy(sel);
  assert.deepStrictEqual(c.requests.filter((r) => r.method === "POST").map((r) => r.body), [{ flip_strategy: "aggressive" }]);
  assert.strictEqual(sel.dataset.saved, "aggressive");
  fail = true; sel.value = "conservative";
  await c.saveFlipStrategy(sel);
  assert.strictEqual(sel.value, "aggressive", "back to what the app has");
});

// ── GB-123: user costs editor (decision 14) ────────────────────────────────────────────────────────
test("GB-123 the costs editor saves user_costs, edits and removes; a failed save shows the server's list", async () => {
  const c = fresh();
  let server = { 2589: 1500 }, fail = false;
  c.on("GET", "/api/settings", () => ({ json: { user_costs: { ...server } } }));
  c.on("POST", "/api/settings", (r) => {
    if (fail) return { status: 503, json: { error: "busy" } };
    server = Object.fromEntries(Object.entries(r.body.user_costs).map(([k, v]) => [k, typeof v === "number" ? v : c.parseMoney(v)]));
    return { json: { user_costs: { ...server } } };
  });
  const el = mount(c, c.userCostsCard({ user_costs: { ...server } }));
  const inp = el.querySelector("input[data-cost]");
  assert.strictEqual(inp.value, c.fmtGold(1500));
  inp.value = "2s"; change(c, inp);
  await flush(c);
  assert.deepStrictEqual(server, { 2589: 200 });
  fail = true;
  el.querySelector("input[data-cost]").value = "9g"; change(c, el.querySelector("input[data-cost]"));
  await flush(c);
  assert.strictEqual(el.querySelector("input[data-cost]").value, c.fmtGold(200), "back to the saved cost");
  fail = false;
  el.querySelectorAll("button").find((b) => b.getAttribute("title") === "Remove").click();
  await flush(c);
  assert.deepStrictEqual(server, {});
  assert.match(c.text(el), /No costs yet/);
});

test("GB-123 'My acquisition costs' is offered only when costs exist", async () => {
  const c = fresh();
  let costs = {};
  c.on("GET", "/api/settings", () => ({ json: { user_costs: costs } }));
  assert.strictEqual(await c.userCostCount(), 0);
  costs = { 1: 5, 2: 6 };
  c.clientCacheClear();
  assert.strictEqual(await c.userCostCount(), 2);
});

// ── GB-124: the scheduled sync's result on Settings ───────────────────────────────────────────────
test("GB-124 Data sources shows the scheduled Blizzard sync's error or result", () => {
  const c = fresh();
  const bad = c.dataSourcesCard({ sources: [], last_scheduled_sync: { error: "401 invalid client", at: Date.now() - 120000 } });
  assert.match(c.text(bad), /Scheduled Blizzard sync failed 2 min ago: 401 invalid client/);
  assert.ok(bad.querySelector("[role=alert]"));
  const ok = c.dataSourcesCard({ sources: [], last_scheduled_sync: { batches: 3, accepted: 1200, alerts_fired: 1, at: Date.now() } });
  assert.match(c.text(ok), /Scheduled Blizzard sync just now: 3 snapshot\(s\), 1,200 listings, 1 alert/);
  assert.ok(!/Scheduled/.test(c.text(c.dataSourcesCard({ sources: [] }))));
});

test("GB-160 the capital planner's bankroll and reserve are saved in the app", async () => {
  const c = fresh();
  c.on("POST", "/api/settings", (r) => ({ json: r.body }));
  await c.saveCapital("50g", "10g");
  assert.deepStrictEqual(c.requests.find((r) => r.method === "POST").body, { capital: "50g", reserve: "10g" });
  assert.strictEqual(await c.saveCapital(" ", ""), undefined);
  assert.strictEqual(c.requests.filter((r) => r.method === "POST").length, 1, "nothing to save: no request");
});

// ── GB-121: the shell says what it waits for while /api/status is slow ─────────────────────────────
test("GB-121 boot paints 'Loading', then 'database is busy', then the page once status answers", async () => {
  const c = fresh();
  const view = mount(c, c.h("div", { id: "view" }));
  c.run("setupFinder = () => {}; setupNavToggle = () => {}; applyStreamer = () => {}; paintChrome = () => {};"
    + " startLiveUpdates = () => {}; render = () => { document.querySelector('#view').replaceChildren('PAGE'); };");
  let answer;
  c.on("GET", "/api/status", () => new Promise((res) => { answer = res; }));
  const done = c.boot();
  await flush(c, 50);
  assert.match(c.text(view), /Loading Gold Intel/);
  await flush(c, 4100);
  assert.match(c.text(view), /database is busy/);
  answer({ json: { markets: [], counts: {} } });
  await done;
  assert.strictEqual(c.text(view), "PAGE");
});

test("GB-121 boot shows the error when status fails (not a blank page)", async () => {
  const c = fresh();
  const view = mount(c, c.h("div", { id: "view" }));
  c.run("setupFinder = () => {}; setupNavToggle = () => {}; applyStreamer = () => {};");
  c.on("GET", "/api/status", () => ({ status: 503, json: { error: "database busy: try again" } }));
  await c.boot();
  assert.match(c.text(view), /Could not load: database busy/);
});

// ── GB-039 / APP-004: ages on kept copies ─────────────────────────────────────────────────────────
test("GB-039 shiftAges moves every age on, nested, without touching other numbers", () => {
  const c = fresh();
  const d = { rows: [{ age: 60, conf: 0.8, quote: { age_s: 60, value: 5 } }, { age: null }], n: 3 };
  c.shiftAges(d, 120.7);
  assert.deepStrictEqual(d, { rows: [{ age: 180, conf: 0.8, quote: { age_s: 180, value: 5 } }, { age: null }], n: 3 });
});

test("GB-039 a page from the browser's cache shows its age plus the time it was kept", async () => {
  const c = fresh();
  c.on("GET", "/api/vendor-flips", () => ({ json: { rows: [{ item_id: 1, age: 1105 }] }, headers: { "X-GI-Built-At": "1700000000000" } }));
  const a = await c.api("/api/vendor-flips?market=m");
  assert.strictEqual(a.rows[0].age, 1105);
  const hit = c.run("clientCache").get("/api/vendor-flips?market=m");
  assert.strictEqual(hit.built, 1700000000000, "the server's build time is kept with the copy");
  hit.at -= 75_000;                                  // the repro: the same page 75 s later
  const b = await c.api("/api/vendor-flips?market=m");
  assert.strictEqual(b.rows[0].age, 1180);
  assert.strictEqual(c.requests.filter((r) => r.url.startsWith("/api/vendor-flips")).length, 1, "served from the kept copy");
  assert.strictEqual(c.trustOf(b.rows[0]).age, 1180);
});

// ── App update progress: the header's wheel, its polling, the restart and the Settings steps ─────
const UPD_NOW = 1_000_000_000_000;
const upd = (phase, more = {}) => ({ phase, kind: "install", trigger: "manual", mode: "git", started_at: UPD_NOW - 30_000,
  updated_at: UPD_NOW - 1000, server_now: UPD_NOW, active: ["checking", "backing_up", "downloading", "installing", "restarting"].includes(phase), ...more });
const header = (c) => c.document.querySelector("#upd-status");
const stopPolls = (c) => c.run("clearTimeout(versionTimer)");

test("update header: a spinning wheel and the step while active, polite live region", () => {
  const c = fresh();
  c.paintUpdateState(upd("checking", { kind: "check" }));
  const el = header(c);
  assert.strictEqual(c.text(el), "Checking for updates…");
  assert.strictEqual(el.getAttribute("role"), "status");
  assert.strictEqual(el.getAttribute("aria-live"), "polite");
  assert.ok(el.querySelector(".upd-wheel") && !el.querySelector(".upd-wheel").classList.contains("static"));
  assert.strictEqual(el.querySelector(".upd-wheel").getAttribute("aria-hidden"), "true");
  c.paintUpdateState(upd("downloading", { percent: 45 }));
  assert.strictEqual(c.text(header(c)), "Downloading update 45%…");
  c.paintUpdateState(upd("downloading"));
  assert.strictEqual(c.text(header(c)), "Downloading update…");
  c.paintUpdateState(upd("backing_up"));
  assert.strictEqual(c.text(header(c)), "Backing up before updating…");
  c.paintUpdateState(upd("installing", { step: "testing the new version" }));
  assert.strictEqual(c.text(header(c)), "Installing…");
  c.paintUpdateState(upd("restarting"));
  assert.strictEqual(c.text(header(c)), "Restarting…");
  assert.ok(header(c).classList.contains("busy"));
  c.paintUpdateState(upd("idle", { kind: undefined }));
  assert.strictEqual(header(c).hidden, true);
  assert.strictEqual(c.text(header(c)), "");
  assert.strictEqual(c.document.querySelectorAll("#upd-status").length, 1, "one live region, kept in place");
});

test("update header: green 'Updated to X' for a minute, then nothing", () => {
  const c = fresh();
  c.paintUpdateState(upd("done", { version: "v1.1.0", updated_at: UPD_NOW - 20_000 }));
  assert.strictEqual(c.text(header(c)), "✓Updated to v1.1.0");
  assert.ok(header(c).classList.contains("ok"));
  c.paintUpdateState(upd("done", { version: "v1.1.0", updated_at: UPD_NOW - 61_000 }));
  assert.strictEqual(header(c).hidden, true);
  c.paintUpdateState(upd("up_to_date", { kind: "check" }));
  assert.strictEqual(header(c).hidden, true, "a check that found nothing shows nothing");
});

test("update header: red 'Update failed' opens details; Dismiss and Retry", async () => {
  const c = fresh();
  let seenBody = null, checks = 0;
  c.on("POST", "/api/app-update/seen", (r) => { seenBody = r.body; return { json: { ok: true } }; });
  c.on("GET", "/api/app-update", () => ({ json: { enabled: true, mode: "git", newer: false } }));
  c.on("POST", "/api/app-update/check", () => { checks++; return { json: { enabled: true } }; });
  c.on("GET", "/api/version", () => ({ json: { boot: "A", game: "g", market: "m", app_update_state: upd("idle") } }));
  const st = upd("failed", { error: "the new version failed its self-test", failed_phase: "installing", seen: false });
  c.paintUpdateState(st);
  const el = header(c);
  assert.ok(el.classList.contains("bad"));
  assert.match(c.text(el), /^!Update failed: the new version failed its self-test$/);
  el.querySelector("button").click();
  await flush(c);
  let dlg = c.document.querySelector(".modal");
  assert.match(c.text(dlg), /stopped while installing: the new version failed its self-test/);
  assert.match(c.text(dlg), /still on the version you had/);
  dlg.querySelectorAll("button").find((b) => c.text(b) === "Dismiss").click();
  await flush(c);
  assert.deepStrictEqual(seenBody, { state: true });
  assert.strictEqual(header(c).hidden, true, "dismissed");
  c.paintUpdateState(st);
  header(c).querySelector("button").click();
  await flush(c);
  dlg = c.document.querySelector(".modal");
  dlg.dispatchEvent(new c.Event("submit"));                    // Retry (the primary button)
  await flush(c, 60);
  assert.strictEqual(checks, 1, "no update offered any more: Retry checks again");
  stopPolls(c);
  // a background check that couldn't reach GitHub: Settings only, not red in every page's header
  c.paintUpdateState(upd("failed", { kind: "check", trigger: "automatic", error: "offline" }));
  assert.strictEqual(header(c).hidden, true);
  c.paintUpdateState(upd("failed", { kind: "check", trigger: "manual", error: "offline" }));
  assert.match(c.text(header(c)), /Update failed: offline/);
});

test("update header: stalled says so instead of spinning forever", () => {
  const c = fresh();
  c.paintUpdateState(upd("stalled", { stalled_phase: "downloading", stalled_for_s: 720 }));
  assert.match(c.text(header(c)), /Update stalled: no progress for 12 min/);
  assert.ok(!header(c).querySelector(".upd-wheel"));
});

test("update header: prefers-reduced-motion shows a still indicator", () => {
  const c = fresh();
  c.matchMedia = (q) => ({ matches: q === "(prefers-reduced-motion: reduce)" });
  c.paintUpdateState(upd("installing"));
  assert.ok(header(c).querySelector(".upd-wheel").classList.contains("static"));
  c.matchMedia = () => ({ matches: false });
  c.paintUpdateState(upd("restarting"));
  assert.ok(!header(c).querySelector(".upd-wheel").classList.contains("static"));
});

test("update polling: fast only while an update runs, slow otherwise, backs off on failures", async () => {
  const c = fresh();
  assert.strictEqual(c.nextVersionDelay(), c.run("POLL_SLOW_MS"));
  c.paintUpdateState(upd("downloading"));
  assert.strictEqual(c.nextVersionDelay(), c.run("UPD_FAST_MS"));
  assert.ok(c.run("UPD_FAST_MS") <= 2000 && c.run("POLL_SLOW_MS") >= 5000);
  c.paintUpdateState(upd("up_to_date", { kind: "check" }));
  assert.strictEqual(c.nextVersionDelay(), c.run("POLL_SLOW_MS"));
  c.run("versionFails = 3");
  assert.strictEqual(c.nextVersionDelay(), 40000);
  c.run("versionFails = 9");
  assert.strictEqual(c.nextVersionDelay(), 60000, "capped at 60 s (GB-115)");
  c.run("versionFails = 0");
  // the real poll: the delay it schedules after each answer (recorded, not timed: timer resolution on
  // Windows is ~15 ms, so counting requests in a wall-clock window made this test flaky there)
  let active = true;
  const delays = [];
  const realSet = c.setTimeout;
  c.setTimeout = (fn, ms, ...a) => { delays.push(ms); return realSet(fn, ms, ...a); };
  c.on("GET", "/api/version", () => ({ json: { boot: "A", game: "g", market: "m", app_update_state: active ? upd("installing") : upd("idle") } }));
  const scale = c.run("typeof POLL_SCALE !== 'undefined' ? POLL_SCALE : 1");
  c.scheduleVersionPoll(0);
  await flush(c, 60);
  const fastDelays = delays.slice(1);                 // [0] is the immediate first poll
  active = false;
  await flush(c, 60);
  const slowDelays = delays.slice(1 + fastDelays.length + 1);
  stopPolls(c);
  c.setTimeout = realSet;
  assert.ok(fastDelays.length >= 1, "polled at least once while an update ran");
  assert.ok(fastDelays.some((d) => Math.abs(d - c.run("UPD_FAST_MS") * scale) < 1e-6), `fast delays ${fastDelays}`);
  assert.ok(slowDelays.length === 0 || slowDelays.every((d) => d >= c.run("POLL_SLOW_MS") * scale - 1e-6), `slow delays ${slowDelays}`);
});

test("update restart: 'Restarting…' while the app doesn't answer, then the page reloads (never 'failed')", async () => {
  const c = fresh();
  let phase = "up", boot = "A";
  c.on("GET", "/api/version", () => {
    if (phase === "down") return { throws: "Failed to fetch" };
    return { json: { boot, game: "g", market: "m", app_update_state: upd(boot === "A" ? "restarting" : "done", { version: "v1.1.0" }) } };
  });
  await c.pollVersion();
  assert.strictEqual(c.text(header(c)), "Restarting…");
  phase = "down";
  for (let i = 0; i < 6; i++) await c.pollVersion();
  assert.strictEqual(c.text(header(c)), "Restarting…");
  assert.ok(!/failed/i.test(c.text(header(c))));
  assert.ok(c.nextVersionDelay() <= 8000, "keeps looking for the app every few seconds");
  assert.strictEqual(c.reloaded, undefined);
  phase = "up"; boot = "B";
  await c.pollVersion();
  assert.strictEqual(c.reloaded, 1, "the new version answers: the page reloads");
  // a fresh page after the reload: green for a minute
  const d = fresh();
  d.on("GET", "/api/version", () => ({ json: { boot: "B", game: "g", market: "m", app_update_state: upd("done", { version: "v1.1.0" }) } }));
  await d.pollVersion();
  assert.strictEqual(d.text(header(d)), "✓Updated to v1.1.0");
});

test("update restart: an unreachable app with no update running is not shown as restarting", async () => {
  const c = fresh();
  c.on("GET", "/api/version", () => ({ throws: "Failed to fetch" }));
  await c.pollVersion();
  assert.ok(!header(c) || header(c).hidden !== false);
});

test("Settings app-update card lists every step with the current one", async () => {
  const c = fresh();
  c.on("GET", "/api/app-update", () => ({ json: { enabled: true, mode: "git", current: "abc1234", channel: "release",
    state: upd("downloading", { percent: 45, version: "v1.1.0" }) } }));
  const el = mount(c, c.appUpdateCard());
  await flush(c);
  const steps = el.querySelectorAll(".upd-step");
  assert.deepStrictEqual(steps.map((li) => li.className.replace("upd-step ", "")), ["done", "done", "current", "todo", "todo", "todo"]);
  assert.match(c.text(steps[2]), /Downloading 45%/);
  assert.strictEqual(steps[2].getAttribute("aria-current"), "step");
  // the header's poll repaints it
  c.paintUpdateState(upd("failed", { failed_phase: "installing", error: "self-test failed" }));
  const after = el.querySelectorAll(".upd-step");
  assert.strictEqual(after[3].className, "upd-step failed");
  assert.match(c.text(after[3]), /Installing: self-test failed/);
  c.paintUpdateState(upd("done", { version: "v1.1.0" }));
  assert.ok(el.querySelectorAll(".upd-step").every((li) => li.className === "upd-step done"));
  assert.match(c.text(el.querySelector(".upd-steps")), /updated to v1.1.0/);
});

// ── item tooltips (user request 2026-12-02): hover / focus an item -> a WoW-style card from /api/item-tip ──
const TIP = { key: "9000009", item_id: 9000009, name: "Sample Sword", quality: 3, item_level: 40, required_level: 35, type: "Weapon",
  subtype: "One-handed sword", slot: "One-Hand", dps: 21.5, stats: [["Strength", 7], ["Stamina", 5]], stack: 1, vendor_sell: 56250,
  resale: 451320, resale_quote: { conf: 0.37, age: 60, basis: "live", flags: ["thin"], value: 451320 }, median: 472649,
  trend_7d: 0.0912, trend_30d: -0.2564, sales_per_day: 0.8, sales_label: "poor", disenchant: { can: true, value: 12000 },
  craft: { cost: 300000, recipe: "Forge Sword" }, held: { units: 3, here: 2 } };
const tipFresh = () => {
  const c = fresh();
  c.run("ItemTip.DELAY_MS = 5; ItemTip.HIDE_MS = 1; ItemTip.init(); state.market = 'forever.us.pvp.horde'");
  return c;
};
const tipReqs = (c) => c.requests.filter((r) => r.url.startsWith("/api/item-tip/"));
const tipEl = (c) => c.document.querySelector("#item-tip");
const ev = (c, el, type, extra = {}) => { const e = new c.Event(type, { bubbles: true, ...extra }); Object.assign(e, extra); el.dispatchEvent(e); };

test("item tooltip: hover shows the card after a short delay, from one request; leaving hides it", async () => {
  const c = tipFresh();
  c.on("GET", /^\/api\/item-tip\/9000009\?/, () => ({ json: TIP }));
  const name = mount(c, c.run("qname")("Sample Sword", 3, "9000009"));
  assert.strictEqual(name.getAttribute("data-item"), "9000009");
  assert.strictEqual(name.getAttribute("tabindex"), "0", "the keyboard can reach a name that isn't in a link");
  ev(c, name, "mouseover");
  assert.ok(!tipEl(c) || tipEl(c).hidden !== false, "not at once (a short delay)");
  await flush(c, 40);
  const el = tipEl(c);
  assert.ok(el && el.hidden === false, "shown");
  assert.strictEqual(el.getAttribute("role"), "tooltip");
  assert.strictEqual(name.getAttribute("aria-describedby"), "item-tip");
  assert.strictEqual(tipReqs(c).length, 1);
  assert.match(tipReqs(c)[0].url, /market=forever\.us\.pvp\.horde/);
  const t = c.text(el);
  for (const want of ["Sample Sword", "Item Level 40", "One-Hand", "One-handed sword", "(21.5 damage per second)", "+7 Strength",
    "+5 Stamina", "Requires Level 35", "Sell price", "Gold Intel", "Resale value", "Median (30 days)", "Trend 7d / 30d", "+9.1%",
    "-25.6%", "Sales / day", "0.8", "Disenchant (avg)", "Crafted from", "Forge Sword", "You hold", "3 (2 here)"]) {
    assert.ok(t.includes(want), "card shows " + want + ": " + t);
  }
  assert.ok(el.querySelector(".tip-name.q3"), "quality-coloured name");
  assert.ok(el.querySelector(".pill") || /thin|few/i.test(t), "the resale value's trust badge");
  ev(c, name, "mouseout");
  await flush(c, 20);
  assert.strictEqual(el.hidden, true, "hidden on leave");
  assert.strictEqual(name.getAttribute("aria-describedby"), null);
});

test("item tooltip: answers are kept per market and item (no second request)", async () => {
  const c = tipFresh();
  c.on("GET", /^\/api\/item-tip\//, () => ({ json: TIP }));
  const name = mount(c, c.run("qname")("Sample Sword", 3, "9000009"));
  ev(c, name, "mouseover"); await flush(c, 30);
  ev(c, name, "mouseout"); await flush(c, 10);
  ev(c, name, "mouseover"); await flush(c, 30);
  assert.strictEqual(tipReqs(c).length, 1, "kept");
  assert.match(c.text(tipEl(c)), /Sample Sword/);
  c.run("state.market = 'forever.us.pvp.neutral'");
  ev(c, name, "mouseout"); await flush(c, 10);
  ev(c, name, "mouseover"); await flush(c, 30);
  assert.strictEqual(tipReqs(c).length, 2, "another market asks again");
});

test("item tooltip: item links work too; focus shows at once and Esc hides", async () => {
  const c = tipFresh();
  c.on("GET", /^\/api\/item-tip\/2589\?/, () => ({ json: { key: "2589", item_id: 2589, name: "Linen Cloth", quality: 1, type: "Trade Goods",
    stack: 20, resale: 120, resale_quote: { conf: 0.8, age: 30, basis: "live", flags: [] }, disenchant: { can: false }, craft: null, held: { units: 0, here: 0 } } }));
  const link = mount(c, c.h("a", { href: "#/item/2589" }, "Linen Cloth"));
  ev(c, link, "focusin");
  await flush(c, 15);
  const el = tipEl(c);
  assert.strictEqual(el.hidden, false, "focus shows it");
  const t = c.text(el);
  assert.ok(t.includes("Linen Cloth") && t.includes("Trade Goods") && t.includes("Stacks to 20"), t);
  assert.ok(t.includes("can't be disenchanted"), t);
  assert.ok(!t.includes("Crafted from") && !t.includes("You hold"), "no empty lines: " + t);
  ev(c, c.document, "keydown", { key: "Escape" });
  assert.strictEqual(el.hidden, true, "Esc hides it");
  // a link that isn't an item: nothing
  const other = mount(c, c.h("a", { href: "#/settings" }, "Settings"));
  ev(c, other, "focusin"); await flush(c, 15);
  assert.strictEqual(tipReqs(c).length, 1);
});

test("item tooltip: a name inside an item link is one tab stop (the link's)", () => {
  const c = tipFresh();
  const a = c.h("a", { href: "#/item/7" }, c.run("qname")("Thing", 2, "7"));
  assert.strictEqual(a.firstChild.getAttribute("tabindex"), null);
  assert.strictEqual(a.firstChild.getAttribute("data-item"), "7", "still an anchor for the mouse");
});

test("item tooltip: a failed load says so; a late answer for an item you left isn't shown", async () => {
  const c = tipFresh();
  let release;
  c.on("GET", /^\/api\/item-tip\/1\?/, () => ({ status: 500, json: { error: "boom" } }));
  c.on("GET", /^\/api\/item-tip\/2\?/, () => new Promise((r) => { release = () => r({ json: { item_id: 2, name: "Slow Item" } }); }));
  const one = mount(c, c.run("qname")("One", 1, "1")), two = mount(c, c.run("qname")("Two", 1, "2"));
  ev(c, one, "mouseover"); await flush(c, 30);
  assert.match(c.text(tipEl(c)), /Couldn't load this item: boom/);
  ev(c, one, "mouseout"); await flush(c, 10);
  ev(c, two, "mouseover"); await flush(c, 30);
  assert.match(c.text(tipEl(c)), /Loading/);
  ev(c, two, "mouseout"); await flush(c, 10);
  release(); await flush(c, 10);
  assert.strictEqual(tipEl(c).hidden, true, "stays hidden");
  assert.ok(!/Slow Item/.test(c.text(tipEl(c))));
});

test("item tooltip: the briefing's item names become anchors, the text stays the same", () => {
  const c = tipFresh();
  const parts = c.run("ItemTip").named("2 BUY signal(s): Linen Cloth, Iron Ore (confidence 0.80).",
    [{ name: "Linen Cloth", key: "2589" }, { name: "Iron Ore", key: "2772" }, { name: "Missing", key: "1" }]);
  const li = c.h("li", {}, parts);
  assert.strictEqual(c.text(li), "2 BUY signal(s): Linen Cloth, Iron Ore (confidence 0.80).");
  assert.deepStrictEqual(li.querySelectorAll("[data-item]").map((x) => x.getAttribute("data-item")), ["2589", "2772"]);
  assert.strictEqual(c.text(c.h("li", {}, c.run("ItemTip").named("plain", undefined))), "plain");
});

test("item tooltip: built without innerHTML, placed inside the window", async () => {
  const fs = require("fs"), path = require("path");
  const src = fs.readFileSync(path.join(__dirname, "..", "..", "web", "app.js"), "utf8");
  const mod = src.slice(src.indexOf("const ItemTip = {"), src.indexOf("const state = { market"));
  assert.ok(mod.length > 1000 && !/innerHTML|insertAdjacentHTML|outerHTML/.test(mod), "DOM building only");
  const c = tipFresh();
  c.run("window.innerWidth = 800; window.innerHeight = 600");
  c.on("GET", /^\/api\/item-tip\//, () => ({ json: TIP }));
  const name = mount(c, c.run("qname")("Sample Sword", 3, "9000009"));
  name.getBoundingClientRect = () => ({ left: 780, right: 800, top: 590, bottom: 600, width: 20, height: 10 });
  ev(c, name, "mouseover"); await flush(c, 30);
  const el = tipEl(c);
  el.getBoundingClientRect = () => ({ width: 280, height: 200 });
  c.run("ItemTip.place()");
  assert.strictEqual(el.style.left, (800 - 280 - 8) + "px", "kept off the right edge");
  assert.strictEqual(el.style.top, (590 - 200 - 8) + "px", "above the item when there's no room below");
});

// an unhandled rejection is itself a defect (GB-037: a control's failed save vanished into one)
// ── Restock from the ledger (user request 2026-12-10): the cart button on rows that name an item ──
test("Ledger restock: a sold item gets + Cart at most the sell quote after the cut; no quote or no cut = disabled with the reason", async () => {
  const c = fresh();
  c.run("state.market = 'forever.us.pvp.horde'");
  const item = (sell, cut) => ({ analysis: { name: "Sample Herb", live: true, market_value: 430, hist_median_30d: 459, observed_at: Date.now() - 60000 }, meta: {},
    sell_quote: sell == null ? null : { value: sell, label: "live" }, houses: [{ market_id: "forever.us.pvp.horde", here: true, cut_rate: cut }] });
  c.on("GET", "/api/cart", () => ({ json: { items: [], rev: 0 } }));
  c.on("POST", "/api/cart", (req) => ({ json: { items: req.body.items, rev: 1, dropped: [] } }));
  c.on("GET", "/api/items/9000005", () => ({ json: item(415, 0.05) }));
  c.on("GET", "/api/items/9000007", () => ({ json: item(null, 0.05) }));
  c.on("GET", "/api/items/9000008", () => ({ json: item(500, null) }));
  const sl = { totals: { sold: 3, sales: 2, net: 1000, cut: 50, sell_through: 1, expired: 0, paid: 0, bought: 0 }, note: "n",
    items: [{ item_id: 9000005, name: "Sample Herb", sold: 20, net: 8000, avg_unit: 420 }, { item_id: 9000007, name: "Sample Cloth", sold: 5, net: 900, avg_unit: 190 },
      { item_id: 9000008, name: "X", sold: 1, net: 400, avg_unit: 420 }, { item_id: null, name: "Unknown", sold: 1, net: 1, avg_unit: 1 }] };
  const el = mount(c, c.salesCard(sl));
  await flush(c, 60);
  const rows = el.querySelectorAll("tbody tr");
  const btn = rows.find((tr) => /Sample Herb/.test(c.text(tr))).querySelector("[data-restock] button");
  assert.ok(btn && !btn.disabled && /\+ Cart/.test(c.text(btn)), "a button for the priced item");
  btn.onclick({ stopPropagation() {} }); await flush(c, 40);      // (the tiny DOM does not route .click() to onclick)
  const line = c.run("Cart.items").find((x) => +x.id === 9000005);
  assert.ok(line, "added");
  assert.strictEqual(line.max, Math.ceil(415 * 0.95) - 1, "the after-cut sell quote, one copper under");
  assert.strictEqual(line.q, 20, "the row's units");
  assert.strictEqual(line.group, "item"); assert.strictEqual(line.from, "horde");
  const noQuote = rows.find((tr) => /Sample Cloth/.test(c.text(tr))).querySelector("[data-restock] button");
  assert.ok(noQuote.disabled && /No sell quote/.test(noQuote.getAttribute("title")));
  const noCut = rows.find((tr) => /^X/.test(c.text(tr).trim())).querySelector("[data-restock] button");
  assert.ok(noCut.disabled && /AH cut isn't known/.test(noCut.getAttribute("title")));
  assert.ok(!rows.find((tr) => /Unknown/.test(c.text(tr))).querySelector("[data-restock]"), "no item id: no button");
  assert.strictEqual(c.requests.filter((r) => r.url.startsWith("/api/items/9000005")).length, 1, "one price read per item");
});

// ── Stage 7 (UI roadmap; audit L7): one-point charts say so; a period with no transaction is "no data", not a gold 0c ──
test("Stage 7: a chart whose series have one point each draws no dots on empty axes; it says it needs two points", () => {
  const c = fresh();
  const one = mount(c, c.lineChart([{ name: "Income", color: "var(--up)", points: [[Date.now(), 2500]] }, { name: "Expenses", color: "var(--down)", points: [[Date.now(), 500]] }], { days: true }));
  assert.ok(one.getAttribute("data-chart-few") && /two or more points/.test(c.text(one)), c.text(one));
  const two = mount(c, c.lineChart([{ name: "Balance", color: "var(--c1)", points: [[Date.now() - 86400000, 2500], [Date.now(), 2600]] }], {}));
  assert.ok(!two.getAttribute("data-chart-few"), "two points draw");
});

test("Stage 7: the ledger's period tiles are signed metrics; an empty period is 'no data'; sales tiles are metrics", async () => {
  const c = fresh();
  c.run("state.chars = []");
  const P = (net, n) => ({ income: Math.max(net, 0), expense: Math.max(-net, 0), net, transactions: n });
  c.on("GET", /^\/api\/ledger/, () => ({ json: { day: P(0, 0), week: P(2000, 3), month: P(-500, 4), lifetime: { ...P(2000, 9), by_group: {}, daily: [], low_confidence_transactions: 0, duplicates_excluded: 0 },
    range: { daily: [] }, balances: [], balance_history: [], recent: [] } }));
  c.on("GET", /^\/api\/sales/, () => ({ json: { totals: { sold: 0, sales: 0, net: 0, cut: 0, sell_through: null, expired: 0, paid: 0, bought: 0 }, items: [], note: "n" } }));
  c.on("GET", "/api/track-record", () => ({ json: { strategies: [] } }));
  const page = mount(c, await c.run("routes.ledger.fn")());
  await flush(c, 60);
  const tiles = page.querySelectorAll(".metric-row .metric");
  assert.strictEqual(tiles.length, 4);
  assert.ok(tiles[0].querySelector(".nodata") && !/0c/.test(c.text(tiles[0])), "no transaction: no data, not 0c");
  assert.ok(tiles[1].querySelector(".up") && /\+20s/.test(c.text(tiles[1])) && tiles[2].querySelector(".down"), "signed");
  assert.strictEqual(page.querySelectorAll(".kpi").length, 0);
});

// ── Stage 8 (UI roadmap; audit M5, M6; review M8, L6): Settings in tabs, Posting's overrides as a table ──
const POSTING = () => ({ rules: { default: { min: 80, normal: 120, max: 300, mode: "undercut", below: "hold", usual: "median", keep: 0, cap: 0, dur: 2, max_expires: 3, ignore_short: true, cost_floor: true, craft_floor: true },
  classes: { "0": { min: 90, hold: true }, "7": { dur: 3, cost_floor: false, min_c: 500 } }, items: { "2589": { max: 250, keep: 5 } } },
  classes: { "0": "Consumable", "7": "Trade goods", "2": "Weapon" }, item_names: { "2589": "Linen Cloth" }, durations: { hours: { 1: 2, 2: 8, 3: 24 }, source: "assumed" } });
async function postingPage(c) {
  c.on("GET", "/api/posting-rules", () => ({ json: POSTING() }));
  c.on("GET", /^\/api\/sniper/, () => ({ json: { rules: [], items: [] } }));
  c.on("POST", "/api/posting-rules", (req) => { c.posted = req.body; return { json: { ok: true } }; });
  const page = mount(c, await c.run("routes.posting.fn")());
  await flush(c, 40);
  return page;
}
test("Stage 8: Posting shows the overrides as a table (blank = same); saving unedited sends the rules exactly as loaded", async () => {
  const c = fresh();
  const page = await postingPage(c);
  const tables = page.querySelectorAll("table.ov-table");
  assert.strictEqual(tables.length, 2, "types and single items");
  const rows = tables[0].querySelectorAll("tbody tr.clickable");
  assert.strictEqual(rows.length, 3);
  assert.ok(/Consumable/.test(c.text(rows[0])) && /90%/.test(c.text(rows[0])) && /on/.test(c.text(rows[0])));
  const byName = (n) => rows.find((r) => new RegExp(n).test(c.text(r)));
  assert.ok(byName("Weapon").querySelectorAll("td.ov-set").length === 0, "a type with no rule: every cell blank (same)");
  assert.ok(/fixed amounts kept/.test(c.text(byName("Trade goods"))));
  const kids0 = [...tables[0].querySelector("tbody").children];
  const det = kids0[kids0.indexOf(rows[0]) + 1];
  assert.ok(det.hasAttribute("hidden") && det.querySelector(".filter-bar"), "the editor is folded under its row");
  rows[0].dispatchEvent(new c.Event("keydown", { key: "Enter" }));
  assert.ok(!det.hasAttribute("hidden") && rows[0].getAttribute("aria-expanded") === "true", "Enter opens it");
  page.querySelectorAll("button").find((b) => c.text(b) === "Save rules").dispatchEvent(new c.Event("click"));
  await flush(c, 30);
  const want = POSTING().rules;
  assert.deepStrictEqual(JSON.parse(JSON.stringify(c.posted)), JSON.parse(JSON.stringify(want)), "the same body as the rules the page loaded");
});
test("Stage 8: an edit made in a folded-out editor reaches its table row and the saved body", async () => {
  const c = fresh();
  const page = await postingPage(c);
  const body = page.querySelectorAll("table.ov-table")[0].querySelector("tbody");
  const kids = [...body.children];
  const i = kids.findIndex((r) => /Weapon/.test(c.text(r)));
  const minInput = kids[i + 1].querySelector("input[type=number]");
  minInput.value = "70"; minInput.dispatchEvent(new c.Event("change", { bubbles: true }));
  assert.ok(/70%/.test(c.text(kids[i])), "the summary follows");
  page.querySelectorAll("button").find((b) => c.text(b) === "Save rules").dispatchEvent(new c.Event("click"));
  await flush(c, 30);
  assert.deepStrictEqual(JSON.parse(JSON.stringify(c.posted.classes["2"])), { min: 70 });
});
test("Stage 8: Settings is six tabs of one entry (Data health since 0.25.0); #/settings stays the first; each tab builds only its own cards", async () => {
  const c = fresh();
  const tabs = c.run("navEntries()").find((e) => e.label === "Settings").tabs;
  assert.deepStrictEqual(JSON.parse(JSON.stringify(tabs.map((t) => t[0]))), ["settings", "datahealth", "settingssync", "settingskeys", "settingscosts", "settingsmaint"]);
  for (const p of ["/api/status", "/api/settings"]) c.on("GET", p, () => ({ json: { sources: [], diagnostics: [], quality_issues: [], recent_rejections: [] } }));
  const pg = mount(c, await c.run("routes")["settingscosts"].fn());
  await flush(c, 30);
  assert.ok(/My acquisition costs/.test(c.text(pg)) && !/Import data/.test(c.text(pg)));
  assert.ok(!c.requests.some((r) => r.url.startsWith("/api/pipeline/health")), "the Data tab's pipeline check is not run here");
});
test("Stage 8 (review M8): the pipeline card says the error once, and an unchecked manifest is no integrity count", () => {
  const c = fresh();
  const d = { status: "failing", repo: "r", checked_at: Date.now(), reasons: ["the last check of the data repo failed: couldn't reach host"], sync: { at: Date.now() - 600000, state: "error", error: "couldn't reach host" },
    integrity: { open: [] }, manifest: { validation: "unknown" } };
  const el = mount(c, c.h("div", {}, ...c.pipelineHealthView(d)));
  const t = c.text(el);
  assert.strictEqual(t.split("couldn't reach host").length - 1, 1, "once");
  assert.ok(/The last check/.test(t), "reasons start with a capital");
  assert.ok(!/0 open/.test(t) && /status worked out/.test(t));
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
