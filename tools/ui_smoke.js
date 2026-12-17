// UI smoke test: loads every dashboard section, fails on load errors or console errors, and checks the
// trust badge (P3-03, GI-041), and that the 0.20.0 panels render (cooldown crafts, catalogue, sales jumps, price gaps,
// structural breaks, Best actions, Shared data pipeline): on every recommendation page each row of each recommendation table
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
const ROUTES = ['desk', 'opportunities', 'sharedsales', 'overview', 'auction', 'umbral', ITEM, 'swing', 'tracker', 'crafttracker', 'detracker', 'events', 'posting', 'intel', 'flips',
  'cross', 'cart', 'crafting', 'planner', 'farming', 'routes', 'ledger', 'portfolio', 'characters', 'advisor', 'shuffles',
  'alerts', 'vendorflips', 'myauctions', 'disenchant', 'upgrades', 'shopping', 'myitems', 'stockhealth', 'scorecard', 'patterns', 'missed', 'alts', 'sessionplan', 'guides', 'settings', 'datahealth', 'settingssync', 'settingskeys', 'settingscosts', 'settingsmaint'];
const REC = new Set(['desk', 'overview', 'opportunities', ITEM, 'swing', 'intel', 'flips', 'cross', 'cart', 'crafting', 'planner', 'farming',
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
  // ── the trading-desk shell (R2–R5) ──
  const check = (name, ok, detail) => { console.log(('shell: ' + name).padEnd(44), ok ? 'ok' : 'FAIL  <-- ' + (detail || '')); if (!ok) failed = true; };
  // old addresses: the merged pages open the desk; an old page opens under its entry with its tab active
  for (const old of ['overview', 'opportunities']) {
    await page.goto(BASE + '/#/' + old); await settle(page);
    check(`#/${old} opens the Trading Desk`, await page.evaluate(() => location.hash === '#/desk' && document.querySelector('#page-title').textContent === 'Trading Desk'));
  }
  await page.goto(BASE + '/#/cross'); await settle(page);
  const NAV_ENTRIES = ['Trading Desk', 'Alerts', 'Market Scanner', 'Market list', 'Market Trends', 'Shared Sales', 'Flips', 'Cart', 'Posting & Sniper',
    'Content Events', 'Crafting', 'Farming', 'Gold & P&L', 'Holdings', 'My Auctions', 'Track Record', 'Characters', 'AI Advisor', 'Settings'];   // NAV in web/app.js, in order
  const nav = await page.evaluate(() => ({ links: document.querySelectorAll('#nav-list a').length,
    labels: [...document.querySelectorAll('#nav-list a .nav-label')].map((s) => s.textContent.trim()),
    active: [...document.querySelectorAll('#nav-list a.active')].map((a) => a.textContent.trim()),
    tab: [...document.querySelectorAll('#page-tabs a[aria-current=page]')].map((a) => a.textContent.trim()),
    strip: [...document.querySelectorAll('#desk-strip .strip-cell')].map((c) => c.querySelector('.strip-value').textContent.trim()) }));
  check(`sidebar: ${NAV_ENTRIES.length} entries, Flips active, tab shown`, nav.links === NAV_ENTRIES.length && nav.labels.join('|') === NAV_ENTRIES.join('|') && nav.active.join() === 'Flips' && nav.tab.join() === 'Neutral ⇄ Faction', JSON.stringify(nav));
  // 0.24.0: the strip also carries the realised net over 7 and 30 days (the Desk's old KPI row)
  check('desk strip: 8 figures, none a bare zero', nav.strip.length === 8 && !nav.strip.some((t) => /^0c?$/.test(t)), JSON.stringify(nav.strip));
  // the desk: Best actions first, the board, the side column; no KPI tiles repeating the strip
  await page.goto(BASE + '/#/desk'); await settle(page);
  const panels = await page.evaluate(() => [...document.querySelectorAll('#view .panel-head h3')].map((h) => h.textContent.replace(/i$/, '').trim()));
  check('desk panels', panels[0].startsWith('Best actions now') && ['Opportunity board', 'Market activity', 'Market movers', 'Open positions', 'Next events', 'Alerts', 'Your plan', 'Market overview'].every((t) => panels.some((p) => p.startsWith(t)))
    && await page.locator('#view .metric-row').count() === 0, panels.join(' | '));
  // Market Scanner: a row opens the item side panel (depth ladder, buy plan); Escape closes it and returns the focus
  await page.goto(BASE + '/#/auction'); await settle(page);
  if (await page.locator('#view tr.clickable').count()) {
    await page.locator('#view tr.clickable').first().focus();
    await page.keyboard.press('Enter');
    await page.waitForSelector('#view .side-panel .buy-plan', { timeout: 30000 }).catch(() => {});
    const side = await page.evaluate(() => { const p = document.querySelector('#view .side-panel'); return p ? { ladder: !!p.querySelector('.ladder, .empty'), plan: !!p.querySelector('.buy-plan'), chart: !!p.querySelector('.chart, .empty'), trust: !!p.querySelector('.trust'), focus: p.contains(document.activeElement) } : null; });
    check('scanner: side panel on Enter', !!side && side.ladder && side.plan && side.chart && side.trust && side.focus, JSON.stringify(side));
    await page.screenshot({ path: OUT + '/shot_scanner_side.png' });
    await page.keyboard.press('Escape');
    check('scanner: Escape closes the panel, focus back on the row', await page.evaluate(() => !document.querySelector('#view .side-panel') && document.activeElement.tagName === 'TR'));
    await page.locator('#view .col-btn').click();
    check('scanner: column picker opens', await page.locator('#view .col-pop input').count() >= 5);
    await page.keyboard.press('Escape');
  } else console.log('shell: scanner has no rows in this database (side panel not exercised)');
  // an item's page: range buttons and the depth ladder
  await page.goto(BASE + '/#/' + ITEM); await settle(page);
  check('item page: chart ranges and depth ladder', await page.evaluate(() => document.querySelectorAll('#view .seg button[data-range]').length === 4 && (!document.querySelector('#view svg.candles') || document.querySelectorAll('#view .seg button[data-v]').length === 8) && !!document.querySelector('#view .ladder, #view .card .empty')));
  // Settings: the database health panel and its three actions
  await page.goto(BASE + '/#/settings'); await settle(page);
  check('settings: database health panel', await page.evaluate(() => ['checkpoint', 'analyze', 'integrity'].every((d) => document.querySelector(`#view button[data-do="${d}"]`)) && !!document.querySelector('#view .stat-strip')));
  await page.click('#view button[data-do="analyze"]'); await page.waitForTimeout(1500);
  check('settings: Refresh statistics answers', /Refresh statistics done/.test(await page.locator('#view').innerText()));
  // ── 0.20.0 panels: cooldown crafts and catalogue (Crafting), sales jumps, price gaps and structural breaks
  // (Market signals), Best actions (Trading Desk), Shared data pipeline (Settings). Each must render its
  // table or say why it has none; nothing may be left loading or in an error state.
  const cardOf = (title) => page.locator('#view .card', { has: page.locator('h3', { hasText: title }) }).last();
  const filled = async (loc) => loc.evaluate((el) => ({ table: el.querySelectorAll('table').length, empty: el.querySelectorAll('.empty, .empty-state').length,
    error: el.querySelectorAll('.error').length, loading: el.querySelectorAll('.loading').length, text: el.textContent.length }));
  const okPanel = (f) => f.error === 0 && f.loading === 0 && (f.table > 0 || f.empty > 0);
  const stat = await page.evaluate(async () => (await (await fetch('/api/pipeline/health?market=' + encodeURIComponent(state.market))).json()).status);
  const pipe = await page.evaluate(() => { const p = document.querySelector('#view [data-pipeline]'); return p ? { status: p.dataset.pipeline, text: p.textContent, green: p.classList.contains('ok'), okBanner: !!p.closest('.card').querySelector('.health-ok'), recovery: !!p.closest('.card').querySelector('[data-recovery]'), stats: p.closest('.card').querySelectorAll('.stat').length } : null; });
  check('settings: shared data pipeline panel', !!pipe && pipe.status === stat && pipe.text === (['healthy', 'degraded', 'failing', 'off'].includes(stat) ? stat : 'unknown') && pipe.recovery && pipe.stats >= 8, JSON.stringify({ pipe, stat }));
  check('settings: pipeline is green only when healthy', !!pipe && (pipe.status === 'healthy') === pipe.green && (pipe.status === 'healthy') === pipe.okBanner, JSON.stringify(pipe));
  await cardOf('Shared data pipeline').screenshot({ path: OUT + '/shot_pipeline.png' }).catch(() => {});
  await page.goto(BASE + '/#/crafting'); await settle(page);
  const more = cardOf('More crafting leads');
  check('crafting: cooldown crafts tab', await more.count() === 1 && okPanel(await filled(more)) && /Estimate, never a guarantee/.test(await more.innerText()), JSON.stringify(await more.count() ? await filled(more) : {}));
  if (await more.count()) {
    await more.locator('.panel-head [role=tab]', { hasText: 'Whole catalogue' }).click(); await settle(page);
    const cat = await more.evaluate((el) => ({ tabs: [...el.querySelectorAll('.panel-body [role=tab]')].map((b) => b.textContent.replace(/\s*\(\d+\)$/, '')), prof: !!el.querySelector('.panel-body select') }));
    check('crafting: whole catalogue lists', okPanel(await filled(more)) && cat.tabs.join('|') === 'You can craft|Needs recipe' && cat.prof, JSON.stringify(cat));
    await more.locator('.panel-body [role=tab]', { hasText: 'Needs recipe' }).click(); await settle(page);
    check('crafting: needs-recipe list', okPanel(await filled(more)));
    await more.screenshot({ path: OUT + '/shot_crafting_catalog.png' }).catch(() => {});
    await more.locator('.panel-head [role=tab]', { hasText: 'Cooldown crafts' }).click(); await settle(page);   // the remembered tab goes back to the first
  }
  await page.goto(BASE + '/#/intel'); await settle(page);
  for (const title of ['Sales jumps', 'Price gaps']) {
    const cd = cardOf(title);
    check('signals: ' + title.toLowerCase(), await cd.count() === 1 && okPanel(await filled(cd)), JSON.stringify(await cd.count() ? await filled(cd) : {}));
  }
  // labelled in words (its own tag) and drawn apart from the stale notice (UI review H3)
  const spec = await page.evaluate(() => { const b = document.querySelector('#view [data-speculative]'); if (!b) return null;
    const st = document.querySelector('#view .state.stale'), cs = getComputedStyle(b), ss = st ? getComputedStyle(st) : null;
    return { first: b === b.parentElement.firstElementChild, text: (b.querySelector('.state-tag') || b).textContent.slice(0, 11),
      distinct: !ss || (cs.borderLeftColor !== ss.borderLeftColor && cs.backgroundColor !== ss.backgroundColor) }; });
  check('signals: price gaps are labelled Speculative first, unlike the stale notice', !!spec && spec.first && spec.text === 'Speculative' && spec.distinct, JSON.stringify(spec));
  const brk = await page.evaluate(async () => {
    const d = await (await fetch('/api/signals/dips?market=' + encodeURIComponent(state.market))).json();
    const h4 = document.querySelector('#view h4[data-breaks]');
    return { api: (d.excluded_breaks || 0) + (d.breaks || []).length, shown: !!h4, text: h4 ? h4.textContent : '' };
  });
  check('signals: structural breaks listed apart when there are any', brk.api ? brk.shown && /not dips/.test(brk.text) : !brk.shown, JSON.stringify(brk));
  await cardOf('Price gaps').screenshot({ path: OUT + '/shot_gaps.png' }).catch(() => {});
  await page.goto(BASE + '/#/desk'); await settle(page);
  const best = page.locator('#view .panel.best-actions');
  const ba = await best.count() ? await best.evaluate((el) => ({ selects: [...el.querySelectorAll('select')].map((x) => x.value), rows: el.querySelectorAll('table[data-rec] > tbody > tr:not(.detail)').length,
    reasons: el.querySelectorAll('table[data-rec] [data-reason]').length, stops: el.querySelectorAll('table[data-rec] [data-stops]').length, emptyReason: (el.querySelector('[data-empty-reason]') || {}).textContent || '',
    error: el.querySelectorAll('.error').length, loading: el.querySelectorAll('.loading').length, notes: el.querySelectorAll('.note-list li').length })) : null;
  check('desk: best actions panel', !!ba && !ba.error && !ba.loading && ba.selects.length === 2 && ['bold', 'balanced', 'cautious'].includes(ba.selects[0]) && ['gold_per_day', 'capital', 'time'].includes(ba.selects[1])
    && (ba.rows ? ba.reasons === ba.rows && ba.stops === ba.rows : ba.emptyReason.length > 40), JSON.stringify(ba));
  if (ba && ba.rows) {
    await best.locator('table[data-rec] > tbody > tr.clickable').first().focus(); await page.keyboard.press('Enter');
    const dd = await best.evaluate((el) => ({ parts: el.querySelectorAll('tr.detail .score-parts li').length, stops: el.querySelectorAll('tr.detail .stop-list li').length }));
    check('desk: best action drill-down by keyboard', dd.parts >= 6 && dd.stops === 4, JSON.stringify(dd));
  } else console.log('shell: no eligible best action in this database (drill-down not exercised)');
  await best.screenshot({ path: OUT + '/shot_best_actions.png' }).catch(() => {});
  // narrow widths: the new panels stay inside the page (their tables scroll inside their own box)
  for (const w of [1024, 390]) {
    await page.setViewportSize({ width: w, height: 900 });
    for (const [r, sel] of [['desk', '.panel.best-actions'], ['intel', '[data-speculative]'], ['settings', '[data-pipeline]'], ['crafting', '.panel.wrap-head']]) {
      await page.goto(BASE + '/#/' + r); await settle(page);
      const o = await page.evaluate((s) => { const el = document.querySelector('#view ' + s); const c = el && (el.closest('.card') || el); return c ? { right: Math.round(c.getBoundingClientRect().right), cw: document.documentElement.clientWidth } : null; }, sel);
      check(`width ${w}: ${r} panel inside the page`, !!o && o.right <= o.cw + 1, JSON.stringify(o));
    }
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  // keyboard: Tab from the top reaches the sidebar; the focused element shows a ring (outline)
  await page.goto(BASE + '/#/desk'); await settle(page);
  await page.keyboard.press('Tab');
  const ring = await page.evaluate(() => { const a = document.activeElement; const cs = getComputedStyle(a); return { tag: a.tagName, outline: cs.outlineStyle, width: cs.outlineWidth }; });
  check('keyboard: first Tab stop has a visible focus ring', ring.outline !== 'none' && parseFloat(ring.width) >= 2, JSON.stringify(ring));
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
