// moneyText -> parseMoney round trip used for "Pay at most" defaults (item page + Cart, sniper min profit)
const src = require('fs').readFileSync('/home/claude/bughunt/src/web/app.js', 'utf8');
const grab = (name) => { const i = src.indexOf('function ' + name + '('); let d = 0, j = src.indexOf('{', i); for (let k = j; k < src.length; k++) { if (src[k] === '{') d++; else if (src[k] === '}' && !--d) return src.slice(i, k + 1); } };
eval(grab('moneyText') + ';' + grab('parseMoney') + ';globalThis.moneyText=moneyText;globalThis.parseMoney=parseMoney;');
for (const c of [12345, 98765, 123456, 1234567, 4999, 150]) { const t = moneyText(c); console.log(String(c).padStart(8), '->', t.padEnd(8), '->', parseMoney(t), parseMoney(t) < c ? '(below the price: ' + (c - parseMoney(t)) + 'c)' : ''); }
