// UI smoke test: loads every dashboard section, fails on load errors or console errors, and checks the
// trust badge (P3-03, GI-041): on every recommendation page each row of each recommendation table
// (table[data-rec]) carries a badge (.trust: confidence, data age, basis, flags), and the page shows at
// least one badge unless it says it has nothing to show (.empty).
// Usage: BASE=http://127.0.0.1:8765 AUTH_FILE=<folder of the database>/local-auth.key PLAYWRIGHT_PATH=playwright
//        [CHROME=/usr/bin/google-chrome] [ITEM=2589] node tools/ui_smoke.js
// The dashboard needs the local sign-in (GB-042): the script signs in with a one-time link made from AUTH_FILE
// (or LOGIN_URL, e.g. from `python -m goldintel.cli --db <db> open-dashboard --print`).
const { chromium } = require(process.env.PLAYWRIGHT_PATH || 'playwright');
const BASE = process.env.BASE || 'http://127.0.0.1:8765';

function loginUrl() {   // same ticket as core/goldintel/api/localauth.py: <exp>.<nonce>.<hmac-sha256 hex>
  if (process.env.LOGIN_URL) return process.env.LOGIN_URL;
  if (!process.env.AUTH_FILE) return null;
  const crypto = require('crypto');
  const secret = require('fs').readFileSync(process.env.AUTH_FILE, 'ascii').trim();
  const exp = Math.floor(Date.now() / 1000) + 120, nonce = crypto.randomBytes(12).toString('hex');
  const sig = crypto.createHmac('sha256', secret).update(`login:${exp}.${nonce}`).digest('hex');
  return `${BASE}/auth/login?t=${exp}.${nonce}.${sig}`;
}
const OUT = process.env.OUT || '/tmp';
const ITEM = 'item/' + (process.env.ITEM || '9000001');     // an item that exists in the database under test

// every route of web/app.js; REC = the ones that recommend something (a badge on every row)
const ROUTES = ['opportunities', 'sharedsales', 'overview', 'auction', ITEM, 'swing', 'tracker', 'crafttracker', 'detracker', 'events', 'posting', 'intel', 'flips',
  'cross', 'cart', 'crafting', 'planner', 'farming', 'routes', 'ledger', 'portfolio', 'characters', 'advisor', 'shuffles',
  'alerts', 'vendorflips', 'myauctions', 'disenchant', 'upgrades', 'shopping', 'myitems', 'stockhealth', 'scorecard', 'guides', 'settings'];
const REC = new Set(['overview', ITEM, 'swing', 'intel', 'flips', 'cross', 'cart', 'crafting', 'planner', 'farming',
  'portfolio', 'characters', 'shuffles', 'vendorflips', 'myauctions', 'disenchant', 'upgrades', 'shopping', 'myitems']);

async function settle(page, ms = 90000) {   // a big database: the first Overview can take a while
  // lazy cards (briefing, hours, signals) fill in after the page: wait until nothing is loading
  const t0 = Date.now();
  await page.waitForTimeout(500);
  while (Date.now() - t0 < ms) {
    const busy = await page.locator('#view .loading').count();
    if (!busy) break;
    await page.waitForTimeout(300);
  }
  await page.waitForTimeout(300);
}

(async () => {
  const browser = await chromium.launch(process.env.CHROME ? { executablePath: process.env.CHROME } : {});
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const errors = [];
  let failed = false;
  // the browser's own favicon.ico request (the app has no icon) is not an app error
  page.on('console', (m) => {
    if (m.type() !== 'error') return;
    if (/Failed to load resource/.test(m.text()) && /\/favicon\.ico$/.test((m.location() || {}).url || '')) return;
    errors.push(m.text());
  });
  page.on('pageerror', (e) => errors.push('PAGEERROR ' + e.message));
  const login = loginUrl();
  if (login) await page.goto(login);           // sets the session cookie, then redirects to the dashboard
  else console.log('warning: no AUTH_FILE or LOGIN_URL: the API will answer 401 (sign-in page)');
  await page.goto(BASE + '/#/overview');
  await settle(page);
  // something to price on the Shopping list and in the Cart (both are empty on a fresh database)
  await page.evaluate(async () => {
    try {
      const r = await (await fetch('/api/recipe-names')).json();
      if (r.length && !(JSON.parse(localStorage.getItem('gi.shopping.list') || '[]')).length)
        localStorage.setItem('gi.shopping.list', JSON.stringify([{ rid: r[0].recipe_id, n: 2 }]));
    } catch (e) { /* no recipes: the page shows its empty state */ }
  });
  for (const r of ROUTES) {
    await page.goto(BASE + '/#/' + r);
    await settle(page);
    if (r === 'cart') {
      const n = await page.evaluate(() => (typeof Cart !== 'undefined' ? Cart.items.length : -1));
      if (n === 0) {
        await page.evaluate(() => Cart.add({ group: 'item', id: 9000001, name: 'Sample Ore', q: 5, max: 2000, from: houseOf(state.market), to: '', sell: 1500 }));
        await settle(page);
      }
    }
    const txt = await page.locator('#view').innerText();
    const bad = /Could not load|Display error/.test(txt);
    let trustNote = '';
    if (REC.has(r)) {
      const t = await page.evaluate(() => {
        const rows = [...document.querySelectorAll('#view table[data-rec] > tbody > tr:not(.detail)')];
        const missing = rows.filter((tr) => !tr.querySelector('.trust'));
        const badges = [...document.querySelectorAll('#view .trust')];
        // every badge says a confidence level, an age and (where known) a basis
        const incomplete = badges.filter((b) => !b.querySelector('.t-conf') || !b.querySelector('.t-age') || !b.getAttribute('title'));
        // a stale or diverging row is de-emphasised and never labelled live
        const staleLive = badges.filter((b) => b.classList.contains('t-stale') && /live scan/.test(b.textContent));
        const staleRowsNotDim = rows.filter((tr) => tr.querySelector('.trust.t-stale') && !tr.classList.contains('t-deemph'));
        return { rows: rows.length, missing: missing.length, badges: badges.length, incomplete: incomplete.length,
          staleLive: staleLive.length, staleRowsNotDim: staleRowsNotDim.length, empty: document.querySelectorAll('#view .empty').length,
          levels: badges.reduce((a, b) => { a[b.dataset.trust] = (a[b.dataset.trust] || 0) + 1; return a; }, {}) };
      });
      const ok = t.missing === 0 && t.incomplete === 0 && t.staleLive === 0 && t.staleRowsNotDim === 0 && (t.badges > 0 || t.empty > 0);
      if (!ok) failed = true;
      trustNote = ` trust: ${t.badges} badges, ${t.rows} rec rows (${t.missing} without a badge), levels ${JSON.stringify(t.levels)}`
        + (t.incomplete ? `, ${t.incomplete} incomplete` : '') + (t.staleLive ? `, ${t.staleLive} stale shown live` : '')
        + (t.staleRowsNotDim ? `, ${t.staleRowsNotDim} stale rows not de-emphasised` : '')
        + (!t.badges && t.empty ? ' (empty state)' : '') + (ok ? '' : '  <-- TRUST FAIL');
    }
    if (bad) failed = true;
    console.log(r.padEnd(14), bad ? 'ERROR: ' + txt.slice(0, 160).replace(/\n/g, ' ') : 'ok (' + txt.length + ' chars)', trustNote);
    await page.screenshot({ path: OUT + '/shot_' + r.replace('/', '_') + '.png', fullPage: false });
  }
  // advisor interaction
  await page.goto(BASE + '/#/advisor'); await page.waitForTimeout(600);
  await page.fill('textarea', 'What should I flip today?');
  await page.click('button.primary'); await page.waitForTimeout(2500);
  const ans = await page.locator('#view').innerText();
  if (/flip/i.test(ans) && /Top flips/.test(ans) && !/confidence \d\.\d\d/.test(ans)) { failed = true; console.log('advisor: a flip answer without a confidence  <-- TRUST FAIL'); }
  await page.screenshot({ path: OUT + '/shot_advisor_chat.png' });
  console.log('console errors:', errors.length ? errors : 'none');
  if (failed || errors.length) process.exitCode = 1;
  await browser.close();
})();
