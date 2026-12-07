const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const Module = require('node:module');
const ts = require('typescript');

function load(file) {
  const code = ts.transpileModule(fs.readFileSync(file, 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  const m = new Module(file, module);
  m._compile(code, file);
  return m.exports;
}
const { enrich, summarize, parseHead } = load('app/lib/export-stats.ts');

const row = (script, symbol, kind, time, extra = {}) =>
  ({ trade_date: '2026-12-07', script, symbol, kind, bar_time: time, entry: 100, stop_loss: 99, target1: 102, target2: null, note: null, ...extra });

test('stars and W are read from the note head', () => {
  assert.deepEqual(parseHead('3* W | Local base'), { stars: 3, w: true });
  assert.deepEqual(parseHead('W'), { stars: null, w: true });
  assert.deepEqual(parseHead('Local base | x'), { stars: null, w: false });
});

test('enrich flags Brahmos stocks, counts agreeing scripts and buckets IST time', () => {
  const rows = enrich([
    row('PXS1', 'INFY', 'TOP PICK BUY', '2026-12-07T03:55:00Z', { note: '2* | x' }),   // 09:25 IST
    row('BRAHMOS', 'INFY', 'BRAHMOS BUY', '2026-12-07T04:10:00Z'),
    row('RT', 'TCS', 'RT MOVE SELL', '2026-12-07T09:30:00Z'),                          // 15:00 IST
  ]);
  assert.equal(rows[0].time, '09:25');
  assert.equal(rows[0].bucket, '09:15-09:30');
  assert.equal(rows[0].stars, 2);
  assert.equal(rows[0].brahmos_same_day, true);
  assert.equal(rows[0].confluence, 2);
  assert.equal(rows[2].brahmos_same_day, false);
  assert.equal(rows[2].bucket, '13:30-15:10');
  assert.equal(rows[2].risk_pct, 1);
});

test('summary win rate counts T1 vs SL and leaves ambiguous candles out', () => {
  const rows = enrich([
    row('PXS1', 'A', 'PRIME BUY', '2026-12-07T03:55:00Z', { first_hit: 'T1', ret_eod: 1 }),
    row('PXS1', 'B', 'PRIME BUY', '2026-12-07T03:55:00Z', { first_hit: 'T1', ret_eod: 2 }),
    row('PXS1', 'C', 'PRIME BUY', '2026-12-07T03:55:00Z', { first_hit: 'SL', ret_eod: -1 }),
    row('PXS1', 'D', 'PRIME BUY', '2026-12-07T03:55:00Z', { first_hit: 'AMBIGUOUS', ret_eod: 0 }),
  ]);
  const [line] = summarize(rows, r => r.kind);
  assert.equal(line.signals, 4);
  assert.equal(line.t1, 2); assert.equal(line.sl, 1); assert.equal(line.ambiguous, 1);
  assert.equal(line.winRate, 66.7);
  assert.equal(line.avgEod, 0.5);
  assert.equal(line.posEod, 50);
});
