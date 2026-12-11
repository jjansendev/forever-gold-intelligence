// Responsive check for the dashboard (UI roadmap Stage 0/2): loads every route at 1440, 1024, 768 and 390 px wide and
// fails on a horizontal page overflow, a top-bar control pushed off-screen, overlapping account-strip cells and, at
// 1440 x 900, a sidebar list that needs its own scroll, a table that scrolls sideways at 1440 (listed by name) and a
// priority-1 table column that is not drawn (Overhaul slice 3). Inner scrollers at narrower widths, small targets and
// page heights are reported but are not failures (decisions D11, D12 in docs/audits/UI_REDESIGN_ROADMAP.md).
// Usage: BASE=http://127.0.0.1:8765 AUTH_FILE=<folder of the database>/local-auth.key PLAYWRIGHT_PATH=$(npm root -g)/playwright \
//        [CHROME=/usr/bin/google-chrome] [ITEM=9000001] [WIDTHS=1440,1024,768,390] [ROUTES=desk,auction] [SHOTS=/tmp/shots] \
//        node tools/ui_responsive.js [--record]
// Exit 1 when a failure is new or larger than tools/ui_baseline.json (section "responsive"); --record writes the baseline.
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
const WIDTHS = (process.env.WIDTHS || "1440,1024,768,390").split(",").map(Number);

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

const MEASURE = () => {
  const se = document.scrollingElement, vw = document.documentElement.clientWidth;
  const vis = (e) => { const b = e.getBoundingClientRect(); return b.width > 0 && b.height > 0; };
  const offTop = [...document.querySelectorAll(".topbar button, .topbar input, .topbar select, .topbar a, .topbar .pill")]
    .filter((e) => vis(e) && getComputedStyle(e).visibility !== "hidden")
    .filter((e) => { const b = e.getBoundingClientRect(); return b.right > vw + 1 || b.left < -1; })
    .map((e) => (e.getAttribute("aria-label") || e.id || e.className || e.tagName).toString().slice(0, 30));
  const cells = [...document.querySelectorAll("#desk-strip .strip-cell")].filter(vis).map((e) => e.getBoundingClientRect());
  let overlap = 0;
  for (let i = 1; i < cells.length; i++) {
    const a = cells[i - 1], b = cells[i];
    if (Math.abs(a.top - b.top) < 4 && b.left < a.right - 1) overlap++;
  }
  // labels inside a cell wider than the cell (text drawn over the neighbour)
  for (const c of document.querySelectorAll("#desk-strip .strip-cell")) if (vis(c) && c.scrollWidth > c.clientWidth + 1) overlap++;
  const nl = document.querySelector("#nav-list");
  const navScroll = nl && vis(nl) ? nl.scrollHeight > nl.clientHeight + 1 : false;
  const hs = [...document.querySelectorAll("#view .table-wrap, .desk-strip, .page-tabs")].filter((e) => e.scrollWidth > e.clientWidth + 1)
    .map((e) => String(e.className).split(" ")[0] + ":" + e.scrollWidth + ">" + e.clientWidth);
  // Overhaul slice 3: a table inside #view that scrolls sideways (its scroller wider than its box), named by its label
  const tableName = (w) => { const t = w.querySelector("table"); const c = w.closest(".card, .panel, details");
    const h = c && c.querySelector(".panel-head h3, h3, summary"); return ((t && t.getAttribute("aria-label")) || (h && h.textContent) || "table").replace(/\s+/g, " ").trim().slice(0, 40); };
  const wideTables = [...document.querySelectorAll("#view .table-wrap")].filter((e) => vis(e) && e.scrollWidth > e.clientWidth + 1)
    .map((e) => `${tableName(e)} ${e.scrollWidth}>${e.clientWidth}`);
  // priority-1 columns (no .col-lt1024 / .col-lt760) must stay visible: a header cell of one that is not drawn
  const p1Hidden = [...document.querySelectorAll("#view .table-wrap th")].filter((th) => vis(th.closest(".table-wrap")) && !th.matches(".col-lt1024, .col-lt760, .narrow-hide") && getComputedStyle(th).display === "none").length;
  const small = [...document.querySelectorAll("a, button, input, select, [role=button]")]
    .filter((e) => { const b = e.getBoundingClientRect(); return b.width > 0 && b.height > 0 && (b.height < 24 || b.width < 24); }).length;
  const tabs = document.querySelector("#page-tabs");
  const tabsReach = tabs && vis(tabs) ? { scrollable: /(auto|scroll)/.test(getComputedStyle(tabs).overflowX), sw: tabs.scrollWidth, cw: tabs.clientWidth } : null;
  return { pageOverflow: se.scrollWidth > se.clientWidth, sw: se.scrollWidth, cw: se.clientWidth, offTop, overlap, navScroll, hs, small, tabsReach, docH: se.scrollHeight, wideTables, p1Hidden };
};

(async () => {
  const record = process.argv.includes("--record");
  const browser = await chromium.launch(process.env.CHROME ? { executablePath: process.env.CHROME } : {});
  const fails = {};
  const add = (k) => { fails[k] = (fails[k] || 0) + 1; };
  for (const w of WIDTHS) {
    const ctx = await browser.newContext({ viewport: { width: w, height: w <= 420 ? 844 : 900 } });
    const page = await ctx.newPage();
    const login = loginUrl(); if (login) await page.goto(login);
    for (const r of ROUTES) {
      await page.goto(BASE + "/#/" + r); await settle(page);
      const x = await page.evaluate(MEASURE);
      if (x.pageOverflow) add(`overflow ${r} @${w}`);
      if (x.offTop.length) add(`topbar-offscreen ${r} @${w}`);
      if (x.overlap) add(`strip-overlap ${r} @${w}`);
      if (x.navScroll && w >= 1101) add(`nav-scroll ${r} @${w}`);
      if (x.tabsReach && x.tabsReach.sw > x.tabsReach.cw + 1 && !x.tabsReach.scrollable) add(`tabs-clipped ${r} @${w}`);
      // no table scrolls sideways at 1440 (Overhaul slice 3); every priority-1 column is drawn at every width
      if (w >= 1440) for (const t of x.wideTables) { add(`table-hscroll ${r} @${w}`); console.log("   table scrolls sideways:", t); }
      if (x.p1Hidden) add(`p1-column-hidden ${r} @${w}`);
      console.log(r.padEnd(14), String(w).padStart(4), x.pageOverflow ? `PAGE-OVERFLOW ${x.sw}>${x.cw}` : "ok",
        x.offTop.length ? "TOPBAR-OFF[" + x.offTop.join(",") + "]" : "", x.overlap ? "STRIP-OVERLAP " + x.overlap : "",
        x.navScroll ? "nav-scroll" : "", "hscroll=" + (x.hs.join(",") || "-"), "small<24=" + x.small, "h=" + x.docH);
      if (process.env.SHOTS) {
        fs.mkdirSync(process.env.SHOTS, { recursive: true });
        await page.screenshot({ path: path.join(process.env.SHOTS, `w${w}_${r.replace("/", "_")}.png`) });
      }
    }
    await ctx.close();
  }
  await browser.close();
  const all = readBaseline();
  if (record) {
    all.responsive = fails;
    const sortDeep = (o) => (o && typeof o === "object" && !Array.isArray(o)) ? Object.fromEntries(Object.keys(o).sort().map((k) => [k, sortDeep(o[k])])) : o;
    fs.writeFileSync(BASELINE, JSON.stringify(sortDeep(all), null, 2) + "\n");
    console.log(`recorded ${Object.keys(fails).length} responsive failure key(s) as the baseline`);
    return;
  }
  const base = all.responsive || {};
  const keys = Object.keys(fails).sort();
  const worse = keys.filter((k) => !(k in base) || fails[k] > base[k]);
  const overflowByWidth = {};
  for (const k of keys) if (k.startsWith("overflow ")) { const w = k.split("@")[1]; overflowByWidth[w] = (overflowByWidth[w] || 0) + 1; }
  console.log(`\npage overflows per width: ${WIDTHS.map((w) => `${w}: ${overflowByWidth[w] || 0}`).join(", ")} (of ${ROUTES.length} routes)`);
  console.log(`responsive failures: ${keys.length} (baseline ${Object.keys(base).length}; new or worse ${worse.length})`);
  for (const k of keys) console.log((worse.includes(k) ? "NEW   " : "known ") + k);
  const fixed = Object.keys(base).filter((k) => !(k in fails));
  if (fixed.length) console.log("fixed since the baseline (run with --record to lower it): " + fixed.length);
  process.exit(worse.length ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
