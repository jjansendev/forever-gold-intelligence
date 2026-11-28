// UI smoke test: loads every dashboard section, fails on load errors or console errors.
// Usage: BASE=http://127.0.0.1:8765 PLAYWRIGHT_PATH=playwright node tools/ui_smoke.js
const { chromium } = require(process.env.PLAYWRIGHT_PATH || 'playwright');
(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const errors = [];
  let failed = false;
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
  page.on('pageerror', e => errors.push('PAGEERROR ' + e.message));
  const routes = ['overview','auction','item/9000001','intel','flips','cross','crafting','planner','shuffles','shopping','vendorflips','alerts','myitems','scorecard','farming','routes','ledger','portfolio','characters','upgrades','guides','advisor','settings'];
  for (const r of routes) {
    await page.goto((process.env.BASE || 'http://127.0.0.1:8765') + '/#/' + r);
    await page.waitForTimeout(900);
    const txt = await page.locator('#view').innerText();
    const bad = /Could not load|Display error/.test(txt);
    if (bad) failed = true;
    console.log(r.padEnd(14), bad ? 'ERROR: ' + txt.slice(0,160).replace(/\n/g,' ') : 'ok (' + txt.length + ' chars)');
    await page.screenshot({ path: (process.env.OUT || '/tmp') + '/shot_' + r.replace('/','_') + '.png', fullPage: false });
  }
  // advisor interaction
  await page.goto((process.env.BASE || 'http://127.0.0.1:8765') + '/#/advisor'); await page.waitForTimeout(600);
  await page.fill('textarea', 'What should I flip today?');
  await page.click('button.primary'); await page.waitForTimeout(1500);
  await page.screenshot({ path: (process.env.OUT || '/tmp') + '/shot_advisor_chat.png' });
  console.log('console errors:', errors.length ? errors : 'none');
  if (failed || errors.length) process.exitCode = 1;
  await browser.close();
})();
