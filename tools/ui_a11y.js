// Accessibility check for the dashboard (UI roadmap Stage 0/1/3). At 1440 x 900 on every route it measures:
//   - rendered-text contrast: every visible text node, its colour composited with ancestor opacity and background alpha,
//     against WCAG AA (4.5, or 3 for large text);
//   - controls in #view without a programmatic name (aria-label, label, title; a placeholder is not a name);
//   - tables in #view without an accessible name (caption, aria-label, aria-labelledby);
// and once: a skip link, first Tab + Enter lands in #view, a visible focus ring on the first Tab stop, focus moved
// into the page after an address change, an info dot shows its text when focused, every info dot and focus tip on
// #/settings and #/desk (TIP_ROUTES) shows its text after a real Tab press, also when Tab scrolls it into view (H4),
// the side panel has a role.
// Usage: BASE=http://127.0.0.1:8765 AUTH_FILE=<folder of the database>/local-auth.key PLAYWRIGHT_PATH=$(npm root -g)/playwright \
//        [CHROME=/usr/bin/google-chrome] [ITEM=9000001] [ROUTES=desk,auction] [VERBOSE=1] node tools/ui_a11y.js [--record]
// Exit 1 when a failure is new or larger than tools/ui_baseline.json (section "a11y"); --record writes the baseline.
"use strict";
const fs = require("fs");
const path = require("path");
const { chromium } = require(process.env.PLAYWRIGHT_PATH || "playwright");
const BASE = process.env.BASE || "http://127.0.0.1:8765";
const BASELINE = path.join(__dirname, "ui_baseline.json");
const ITEM = "item/" + (process.env.ITEM || "9000001");
const ALL_ROUTES = ["desk", "sharedsales", "auction", ITEM, "swing", "tracker", "crafttracker", "detracker", "events", "posting",
  "intel", "flips", "cross", "cart", "crafting", "planner", "farming", "routes", "ledger", "portfolio", "characters", "advisor",
  "shuffles", "alerts", "vendorflips", "myauctions", "disenchant", "upgrades", "shopping", "myitems", "stockhealth", "scorecard", "patterns", "missed", "alts", "sessionplan",
  "guides", "settings", "datahealth", "settingssync", "settingskeys", "settingscosts", "settingsmaint"];
const ROUTES = process.env.ROUTES ? process.env.ROUTES.split(",") : ALL_ROUTES;

function loginUrl() {   // same ticket as core/goldintel/api/localauth.py: <exp>.<nonce>.<hmac-sha256 hex>
  if (process.env.LOGIN_URL) return process.env.LOGIN_URL;
  if (!process.env.AUTH_FILE) return null;
  const crypto = require("crypto");
  const secret = fs.readFileSync(process.env.AUTH_FILE, "ascii").trim();
  const exp = Math.floor(Date.now() / 1000) + 120, nonce = crypto.randomBytes(12).toString("hex");
  const sig = crypto.createHmac("sha256", secret).update(`login:${exp}.${nonce}`).digest("hex");
  return `${BASE}/auth/login?t=${exp}.${nonce}.${sig}`;
}
async function settle(page, ms = 60000) {
  const t0 = Date.now(); await page.waitForTimeout(500);
  while (Date.now() - t0 < ms) { if (!(await page.locator("#view .loading").count())) break; await page.waitForTimeout(300); }
  await page.waitForTimeout(300);
}
const readBaseline = () => { try { return JSON.parse(fs.readFileSync(BASELINE, "utf8")); } catch (e) { return {}; } };

const SCAN = () => {
  const parse = (s) => { const m = s.match(/rgba?\(([^)]+)\)/); if (!m) return null; const p = m[1].split(/[, /]+/).map(Number); return { r: p[0], g: p[1], b: p[2], a: p[3] === undefined || isNaN(p[3]) ? 1 : p[3] }; };
  const over = (f, b) => ({ r: f.r * f.a + b.r * (1 - f.a), g: f.g * f.a + b.g * (1 - f.a), b: f.b * f.a + b.b * (1 - f.a), a: 1 });
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const ratio = (a, b) => { const l1 = lum(a), l2 = lum(b); return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05); };
  const bgOf = (el) => { const stack = []; for (let e = el; e; e = e.parentElement) { const c = parse(getComputedStyle(e).backgroundColor); if (c && c.a > 0) stack.push(c); if (c && c.a === 1) break; } let base = { r: 11, g: 14, b: 19, a: 1 }; for (let i = stack.length - 1; i >= 0; i--) base = over(stack[i], base); return base; };
  const opacityOf = (el) => { let o = 1; for (let e = el; e; e = e.parentElement) o *= parseFloat(getComputedStyle(e).opacity); return o; };
  const cls = (e) => e.tagName.toLowerCase() + (typeof e.className === "string" && e.className.trim() ? "." + e.className.trim().split(/\s+/).join(".") : "");
  const contrast = {};
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let n;
  while ((n = walker.nextNode())) {
    if (!n.nodeValue.trim()) continue;
    const el = n.parentElement; const b = el.getBoundingClientRect(); if (!b.width || !b.height) continue;
    const cs = getComputedStyle(el); if (cs.visibility === "hidden") continue;
    if (el.closest("[aria-hidden=true]")) continue;
    let fg = parse(cs.color); if (!fg) continue;
    const bg = bgOf(el); fg = over({ ...fg, a: fg.a * opacityOf(el) }, bg);
    const r = ratio(fg, bg), size = parseFloat(cs.fontSize), bold = +cs.fontWeight >= 700;
    const need = (size >= 24 || (size >= 18.66 && bold)) ? 3 : 4.5;
    if (r < need - 0.005) {
      const k = (el.parentElement ? cls(el.parentElement) + " > " : "") + cls(el);
      const x = (contrast[k] = contrast[k] || { n: 0, r, ex: n.nodeValue.trim().slice(0, 30), color: cs.color });
      x.n++; x.r = Math.min(x.r, r);
    }
  }
  const vis = (e) => { const b = e.getBoundingClientRect(); return b.width > 0 && b.height > 0; };
  const named = (e) => {
    if (e.getAttribute("aria-label") || e.getAttribute("aria-labelledby") || e.getAttribute("title")) return true;
    if (e.matches("input,select,textarea")) return !!(e.labels && e.labels.length);
    return !!(e.textContent || "").trim();
  };
  const ctl = [...document.querySelectorAll("#view button, #view a[href], #view input:not([type=hidden]), #view select, #view textarea")].filter(vis);
  const unnamed = ctl.filter((e) => !named(e));
  const tables = [...document.querySelectorAll("#view table")].filter(vis);
  const tUnnamed = tables.filter((t) => !(t.getAttribute("aria-label") || t.getAttribute("aria-labelledby") || t.querySelector("caption")));
  return { contrast, unnamed: unnamed.length, unnamedEx: unnamed.slice(0, 4).map((e) => e.outerHTML.slice(0, 100)), tables: tables.length, tUnnamed: tUnnamed.length };
};

(async () => {
  const record = process.argv.includes("--record");
  const browser = await chromium.launch(process.env.CHROME ? { executablePath: process.env.CHROME } : {});
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  const login = loginUrl(); if (login) await page.goto(login);
  await page.goto(BASE + "/#/desk"); await settle(page);
  const fails = {};
  const add = (k, n = 1) => { fails[k] = (fails[k] || 0) + n; };
  let unnamedTotal = 0, contrastTotal = 0, tablesTotal = 0;
  for (const r of ROUTES) {
    await page.goto(BASE + "/#/" + r); await settle(page);
    const s = await page.evaluate(SCAN);
    let cn = 0;
    for (const [k, v] of Object.entries(s.contrast)) {
      add(`contrast ${r}: ${k}`, v.n); cn += v.n;
      console.log(`  contrast ${r.padEnd(13)} ${v.r.toFixed(2)} x${v.n} ${k} ${v.color} "${v.ex}"`);
    }
    if (s.unnamed) add(`unnamed ${r}`, s.unnamed);
    if (s.tUnnamed) add(`table-unnamed ${r}`, s.tUnnamed);
    unnamedTotal += s.unnamed; contrastTotal += cn; tablesTotal += s.tUnnamed;
    console.log(r.padEnd(14), `contrast-fail=${cn} unnamed=${s.unnamed} tables=${s.tables} unnamed-tables=${s.tUnnamed}`,
      process.env.VERBOSE && s.unnamedEx.length ? s.unnamedEx.join(" | ") : "");
  }
  // shell checks on the Trading Desk
  const fresh = async (route) => { await page.goto("about:blank"); await page.goto(BASE + "/#/" + route); await settle(page); };
  await fresh("desk");
  const skip = await page.evaluate(() => !!document.querySelector("a.skip-link[href='#view'], a[href='#view']"));
  if (!skip) add("shell: no skip link");
  await page.keyboard.press("Tab");
  const first = await page.evaluate(() => { const a = document.activeElement; const cs = getComputedStyle(a); return { tag: a.tagName, cls: String(a.className), ring: cs.outlineStyle !== "none" && parseFloat(cs.outlineWidth) >= 1 }; });
  if (!first.ring) add("shell: first Tab stop has no visible focus ring");
  await page.keyboard.press("Enter"); await page.waitForTimeout(200);
  const inView = await page.evaluate(() => { const v = document.querySelector("#view"); const a = document.activeElement; return !!v && (v.contains(a) || a === v); });
  if (!inView) add("shell: first Tab + Enter does not land in #view");
  console.log("skip link:", skip, " first Tab stop:", first.tag + "." + first.cls.split(" ")[0], "ring:", first.ring, " Tab+Enter in #view:", inView);
  // focus after an address change (not from the sidebar)
  await page.evaluate(() => { document.activeElement && document.activeElement.blur && document.activeElement.blur(); location.hash = "#/flips"; });
  await settle(page);
  const afterNav = await page.evaluate(() => { const a = document.activeElement; return a ? a.tagName + (a.id ? "#" + a.id : "") : "none"; });
  if (!/#page-title|#view/.test(afterNav)) add("shell: focus not moved into the page after an address change");
  console.log("focus after address change:", afterNav);
  // info dot: its text is visible when focused
  await fresh("desk");
  const dot = page.locator("#view .info").first();
  if (await dot.count()) {
    await dot.focus(); await page.waitForTimeout(250);
    const shown = await page.evaluate(() => {
      const a = document.activeElement; const txt = (a.getAttribute("aria-label") || a.getAttribute("title") || a.dataset.tip || "").trim();
      const pops = [...document.querySelectorAll(".info-pop, [role=tooltip]")].filter((e) => { const b = e.getBoundingClientRect(); return b.width > 0 && b.height > 0 && getComputedStyle(e).visibility !== "hidden" && getComputedStyle(e).opacity !== "0"; });
      return { txt: txt.slice(0, 40), shown: pops.some((p) => p.textContent.trim().length > 0) };
    });
    if (!shown.shown) add("shell: focusing an info dot shows no text");
    console.log("info dot on focus:", JSON.stringify(shown));
  }
  // every info dot (and every chip with a focus tip, [data-tip]) reached with real Tab presses shows its text,
  // including the ones the browser scrolls into view as they take the focus (UI review H4: the scroll hid it)
  for (const r of (process.env.TIP_ROUTES || "settings,desk").split(",")) {
    await fresh(r);
    await page.evaluate(() => { window.scrollTo(0, 0); document.activeElement && document.activeElement.blur && document.activeElement.blur(); });
    let reached = 0, shownN = 0, scrolled = 0, missed = [];
    const seen = new Set();
    for (let i = 0; i < Number(process.env.TIP_TABS || 600); i++) {
      const y0 = await page.evaluate(() => window.scrollY);
      await page.keyboard.press("Tab"); await page.waitForTimeout(60);
      const st = await page.evaluate((y0) => {
        const a = document.activeElement;
        if (!a || a === document.body) return { end: true };
        if (!a.matches("[data-tip]")) return { tip: false };
        const pop = document.querySelector(".info-pop");
        const vis = !!pop && !pop.hidden && pop.getBoundingClientRect().height > 0 && pop.textContent.trim() === (a.getAttribute("data-tip") || "").trim();
        const id = a.getAttribute("data-tip").slice(0, 50) + "@" + Math.round(a.getBoundingClientRect().top + window.scrollY);
        return { tip: true, vis, id, moved: window.scrollY !== y0 };
      }, y0);
      if (st.end) break;
      if (!st.tip || seen.has(st.id)) continue;
      seen.add(st.id); reached++;
      if (st.moved) scrolled++;
      if (st.vis) shownN++; else missed.push(st.id);
    }
    console.log(`focus tips on #/${r}: ${shownN} of ${reached} shown after Tab (${scrolled} needed a scroll)` + (missed.length ? "; missed: " + missed.slice(0, 5).join(" | ") : ""));
    if (missed.length) add(`shell: focus tip hidden after Tab on ${r}`, missed.length);
    if (!reached) add(`shell: no focus tip reached by Tab on ${r}`);
  }
  // side panel role
  await fresh("auction");
  const row = page.locator("#view tr.clickable").first();
  if (await row.count()) {
    await row.focus(); await page.keyboard.press("Enter"); await page.waitForTimeout(1500);
    const sp = await page.evaluate(() => { const p = document.querySelector(".side-panel"); return p ? { role: p.getAttribute("role"), label: p.getAttribute("aria-label") || p.getAttribute("aria-labelledby") } : null; });
    if (sp && !sp.role) add("shell: side panel has no role");
    console.log("side panel:", JSON.stringify(sp));
  }
  await browser.close();

  const all = readBaseline();
  if (record) {
    all.a11y = fails;
    const sortDeep = (o) => (o && typeof o === "object" && !Array.isArray(o)) ? Object.fromEntries(Object.keys(o).sort().map((k) => [k, sortDeep(o[k])])) : o;
    fs.writeFileSync(BASELINE, JSON.stringify(sortDeep(all), null, 2) + "\n");
    console.log(`recorded ${Object.keys(fails).length} a11y failure key(s) as the baseline`);
    return;
  }
  const base = all.a11y || {};
  const keys = Object.keys(fails).sort();
  const worse = keys.filter((k) => !(k in base) || fails[k] > base[k]);
  console.log(`\nrendered-text contrast failures: ${contrastTotal}; unnamed controls: ${unnamedTotal}; unnamed tables: ${tablesTotal}; routes: ${ROUTES.length}`);
  console.log(`a11y failure keys: ${keys.length} (baseline ${Object.keys(base).length}; new or worse ${worse.length})`);
  for (const k of keys) if (worse.includes(k) || process.env.VERBOSE) console.log((worse.includes(k) ? "NEW   " : "known ") + k + " x" + fails[k]);
  const fixed = Object.keys(base).filter((k) => !(k in fails));
  if (fixed.length) console.log("fixed since the baseline (run with --record to lower it): " + fixed.length);
  process.exit(worse.length ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
