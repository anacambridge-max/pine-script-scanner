const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const Module = require('node:module');
const ts = require('typescript');
const load = file => { const m = new Module(file, module); m._compile(ts.transpileModule(fs.readFileSync(file, 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, file); return m.exports; };
const { buildTags, priceDelay } = load('app/lib/signal-tags.ts');
const { buildPaper, buildSisPanel } = load('app/lib/sis-panel.ts');
const row = (id, symbol, kind, hm, note, extra = {}) => ({ id, script: 'SIS', symbol, kind, bar_time: `2027-01-01T${hm}:00+05:30`, entry: 100, stop_loss: 98, target1: 102, target2: null, note, ...extra });

test('tags are read per stock and side, paper text is left out of the note', () => {
  const t = buildTags([row(1, 'A', 'PAKKA SELL', '09:20', 'NIFTY se 5.0% peeche · vol 6.1x · paper +1.20R open'), row(2, 'A', 'PT9 SELL', '09:15', '7/9'), row(3, 'B', 'TOP3 SELL', '09:20', 'x'),
    row(4, 'C', 'CALM BUY', '09:20', 'trend upar', { entry: null }), row(5, 'D', 'HARA BUY', '09:20', 'HARA'), row(6, 'D', 'SIS PICK BUY', '09:25', 'rank 3')]);
  assert.equal(t.of('A', 'SELL').pakka.note, 'NIFTY se 5.0% peeche · vol 6.1x');
  assert.equal(t.of('A', 'SELL').points, 7);
  assert.deepEqual(t.of('A', 'BUY'), {});
  assert.ok(t.of('C', 'BUY').calm);
  assert.deepEqual(t.trades.map(x => [x.symbol, x.kind]), [['A', 'PAKKA'], ['B', 'TOP3']]);
});
test('new rows do not disturb the SIS panel, and have their own paper totals', () => {
  const rows = [row(1, 'A', 'PAKKA SELL', '09:20', 'x · paper -1.10R stop'), row(2, 'B', 'PAKKA BUY', '09:25', 'x · paper +2.00R trail'), row(3, 'B', 'TOP3 SELL', '09:20', 'x · paper +0.50R open')];
  const p = buildSisPanel(rows);
  assert.equal(p.picks.length + p.swings.length + p.nazar.length + p.hara.size, 0);
  const out = buildPaper(rows.map(r => ({ ...r, trade_date: '2027-01-01', outcome_status: 'OPEN' })));
  assert.deepEqual([out.count, out.topSell.count, out.pakka.count, out.top3.count], [0, 0, 2, 0]);
});
test('price delay only speaks up in market hours with a price of today', () => {
  const now = Date.parse('2027-01-01T11:00:30+05:30');
  assert.equal(priceDelay(['2027-01-01T10:58:00+05:30', '2027-01-01T10:40:00+05:30'], now), 90);
  assert.equal(priceDelay(['2027-01-01T10:50:00+05:30'], now), 570);
  assert.equal(priceDelay(['2026-12-31T15:29:00+05:30'], now), null);
  assert.equal(priceDelay([], now), null);
  assert.equal(priceDelay(['2027-01-01T15:20:00+05:30'], Date.parse('2027-01-01T15:45:00+05:30')), null);
  assert.equal(priceDelay(['2027-01-02T11:00:00+05:30'], Date.parse('2027-01-02T12:00:00+05:30')), null);
});
