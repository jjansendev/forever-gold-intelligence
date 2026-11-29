// Browser check of the cart and shopping-list sync (decision 2). Usage: BASE=http://127.0.0.1:8884 PLAYWRIGHT_PATH=playwright node tools/cart_ui_check.js
// It changes the cart and shopping list of the server it talks to: run it against a sample database only.
// APP-003 (app003_cart_wipe.js), APP-001 (variant + Cart), APP-014 (re-check vs unsaved), INT-001 (line added
// elsewhere after the page loaded), GB-069 (unknown house), GB-018 (shopping list from the app).
const { chromium } = require(process.env.PLAYWRIGHT_PATH || 'playwright');
const B = process.env.BASE || 'http://127.0.0.1:8884';   // a server on a THROWAWAY sample database
const j = async (p, o) => (await fetch(B + p, o)).json();
let fail = 0; const ok = (c, m) => { console.log((c ? 'PASS ' : 'FAIL ') + m); if (!c) fail++; };
(async () => {
  const browser = await chromium.launch();
  const page = await (await browser.newContext()).newPage();
  const errs = []; page.on('pageerror', (e) => errs.push(String(e)));
  await page.goto(B + '/#/settings'); await page.waitForTimeout(1500);
  await page.evaluate(async () => { Cart.items = []; Cart.put({ group: 'item', id: 2589, name: 'Linen Cloth', q: 20, max: 500, from: 'alliance', to: '', sell: 0 });
    Cart.put({ group: 'item', id: 2592, name: 'Wool Cloth', q: 20, max: 900, from: 'alliance', to: '', sell: 0 }); await Cart.save(false); });
  ok((await j('/api/cart')).items.length === 2, 'seeded 2 lines');
  // 1) failed load, then + Cart: nothing wiped
  let failed = 0;
  await page.route('**/api/cart', (r) => (r.request().method() === 'GET' && !failed++) ? r.fulfill({ status: 503, body: '{"error":"busy"}' }) : r.continue());
  await page.reload(); await page.waitForTimeout(1500);
  await page.evaluate(async () => { await Cart.add({ group: 'item', id: 2770, name: 'Copper Ore', q: 5, max: 300, from: 'alliance', to: '', sell: 0 }); });
  let names = (await j('/api/cart')).items.map((i) => i.name).sort();
  ok(JSON.stringify(names) === JSON.stringify(['Copper Ore', 'Linen Cloth', 'Wool Cloth']), 'failed load + add keeps the cart: ' + names);
  ok(await page.evaluate(() => Cart.items.length) === 3, 'page now shows all 3');
  await page.unroute('**/api/cart');
  // 2) a line added elsewhere after the page loaded survives the page's edit
  const other = await (await browser.newContext()).newPage();
  await other.goto(B + '/#/settings'); await other.waitForTimeout(1200);
  await other.evaluate(async () => { await post('/api/cart', { items: [{ k: 'gext', id: 2772, q: 3, max: 50, from: 'horde', to: '', group: 'item' }], seen: [] }); });
  await page.evaluate(async () => { Cart.items[0].q = 7; await Cart.save(false); });
  const c2 = (await j('/api/cart')).items;
  ok(c2.some((i) => i.k === 'gext'), 'line added elsewhere survives a stale page save');
  // 3) variant key: refused with a message, never 'Added'
  const r3 = await page.evaluate(async () => { const before = Cart.items.length; const res = await Cart.add({ group: 'flip', id: baseId('9974|bz:12760;'), name: 'Variant', q: 1, max: 10, from: 'horde', to: 'horde', sell: 20 });
    return { res, id: baseId('9974|bz:12760;'), n: Cart.items.length - before, bad: await Cart.add({ group: 'item', id: baseId('x|y'), name: 'NoId', q: 1, max: 1, from: 'horde', to: '' }) }; });
  ok(r3.id === 9974 && r3.res === true && r3.n === 1 && r3.bad === false, 'variant key saves the base id; no id is refused ' + JSON.stringify(r3));
  ok((await j('/api/cart')).items.some((i) => i.id === 9974), 'variant line stored');
  // 4) unknown house refused
  ok(await page.evaluate(async () => (await Cart.add({ group: 'item', id: 2589, name: 'X', q: 1, max: 1, from: houseOf('forever.us.house-999'), to: '' })) === false), 'unknown house refused');
  // 5) re-check keeps an unsaved edit
  await page.route('**/api/cart', (r) => r.request().method() === 'POST' ? r.fulfill({ status: 503, body: '{"error":"busy"}' }) : r.continue());
  await page.evaluate(async () => { Cart.items[0].q = 42; await Cart.save(false); });
  await page.goto(B + '/#/cart'); await page.waitForTimeout(1200);
  await page.click('text=Re-check prices'); await page.waitForTimeout(1500);
  ok(await page.evaluate(() => Cart.items[0].q) === 42 && await page.evaluate(() => !!Cart.unsaved), 're-check did not discard the unsaved edit');
  await page.unroute('**/api/cart');
  // 6) shopping list: opening the page doesn't overwrite the app's list
  await other.evaluate(async () => { await post('/api/shopping-list/save', { items: [{ rid: 9100002, n: 4 }], craft: true }); });
  await page.evaluate(() => localStorage.setItem('gi.shopping.list', '[]'));
  const p2 = await (await browser.newContext()).newPage();
  await p2.goto(B + '/#/shopping'); await p2.waitForTimeout(2500);
  ok(JSON.stringify((await j('/api/shopping-saved')).items) === JSON.stringify([{ rid: 9100002, n: 4 }]), 'opening Shopping List in a fresh browser keeps the app list');
  ok(errs.length === 0, 'no page errors ' + errs.join('; '));
  await browser.close();
  process.exit(fail ? 1 : 0);
})();
