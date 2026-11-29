// APP-003: if GET /api/cart fails when the page loads (server restarting/busy), Cart.items stays []
// and the next "+ Cart" click POSTs a one-line cart, replacing (and tombstoning) every saved line.
const { chromium } = require('/opt/node22/lib/node_modules/playwright');
const B = 'http://127.0.0.1:8874';
(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  // 1) seed a 2-line cart through the normal page
  await page.goto(B + '/#/settings'); await page.waitForTimeout(1500);
  await page.evaluate(async () => {
    Cart.items = [];
    Cart.put({ group: 'item', id: 2589, name: 'Linen Cloth', q: 20, max: 500, from: 'alliance', to: '', sell: 0 });
    Cart.put({ group: 'item', id: 2592, name: 'Wool Cloth', q: 20, max: 900, from: 'alliance', to: '', sell: 0 });
    await Cart.save(false);
  });
  const before = await (await fetch(B + '/api/cart')).json();
  console.log('server cart before:', before.items.map((i) => i.name));
  // 2) reload the page while GET /api/cart fails once (as during a restart / busy start-up)
  let failed = 0;
  await page.route('**/api/cart', (route) => { if (route.request().method() === 'GET' && !failed++) return route.fulfill({ status: 503, body: '{"error":"busy"}' }); return route.continue(); });
  await page.goto(B + '/#/overview'); await page.reload(); await page.waitForTimeout(2500);
  console.log('page Cart.items after failed load:', await page.evaluate(() => Cart.items.length), 'loaded flag:', await page.evaluate(() => Cart.loaded));
  // 3) the user adds one thing (same call the item page's "+ Cart" makes)
  await page.evaluate(async () => { Cart.add({ group: 'item', id: 2770, name: 'Copper Ore', q: 5, max: 300, from: 'alliance', to: '', sell: 0 }); await new Promise((r) => setTimeout(r, 1500)); });
  const after = await (await fetch(B + '/api/cart')).json();
  console.log('server cart after one + Cart:', after.items.map((i) => i.name));
  await browser.close();
})();
