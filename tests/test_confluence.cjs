const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const Module = require('node:module');
const ts = require('typescript');

function load(file) {
  const code = ts.transpileModule(fs.readFileSync(file, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }
  }).outputText;
  const m = new Module(file, module);
  m._compile(code, file);
  return m.exports;
}
const { buildConfluence, rankWithBrahmos, primeTag } = load('app/lib/confluence.ts');

const row = (id, script, symbol, kind, time = '2026-12-07T04:00:00Z', note = null) =>
  ({ id, script, symbol, kind, bar_time: time, price: 1, entry: 100, stop_loss: 99, target1: 102, target2: null, note });

test('Brahmos + Prime family is tier A, Brahmos alone tier B', () => {
  const rows = [
    row(1, 'BRAHMOS', 'INFY', 'BRAHMOS BUY', undefined, 'Local base | ★★ | level 1'),
    row(2, 'PXS1', 'INFY', 'TOP PICK BUY'),
    row(3, 'BRAHMOS', 'TCS', 'BRAHMOS BUY'),
    row(4, 'PXS1', 'LTM', 'PRIME BUY'),
  ];
  const map = buildConfluence(rows, [{ symbol: 'INFY', signal_type: 'BUY', signal_state: 'CONFIRMED' }]);
  assert.equal(map.get('INFY').tier, 'A');
  assert.deepEqual(map.get('INFY').prime, ['TOP PICK', 'PT']);
  assert.equal(map.get('INFY').label, 'BRAHMOS + TOP PICK + PT');
  assert.equal(map.get('INFY').stars, 2);
  assert.equal(map.get('TCS').tier, 'B');
  assert.equal(map.get('LTM').tier, '');
});

test('SELL signals and unconfirmed PT do not count as Prime for Brahmos', () => {
  const rows = [row(1, 'BRAHMOS', 'SBIN', 'BRAHMOS BUY'), row(2, 'PXS1', 'SBIN', 'PRIME SELL')];
  const map = buildConfluence(rows, [{ symbol: 'SBIN', signal_type: 'BUY', signal_state: 'WATCH' }]);
  assert.equal(map.get('SBIN').tier, 'B');
  assert.equal(primeTag(row(3, 'PXS1', 'X', 'S1 SELL')), null);
});

test('ranking: Brahmos+Prime first, then Brahmos alone, then the original order', () => {
  const rows = [
    row(1, 'BRAHMOS', 'TCS', 'BRAHMOS BUY', '2026-12-07T03:50:00Z'),
    row(2, 'BRAHMOS', 'INFY', 'BRAHMOS BUY', '2026-12-07T03:55:00Z'),
    row(3, 'PXS1', 'INFY', 'TOP PICK BUY'),
  ];
  const map = buildConfluence(rows);
  const base = [{ signal: { symbol: 'AAA' } }, { signal: { symbol: 'TCS' } }, { signal: { symbol: 'BBB' } }];
  const ranked = rankWithBrahmos(base, map, r => ({ signal: { symbol: r.symbol } }));
  assert.deepEqual(ranked.map(x => x.signal.symbol), ['INFY', 'TCS', 'AAA', 'BBB']);
});

test('a Brahmos setup (WATCH row) alone does not put a stock on the Brahmos list', () => {
  const { onBrahmosList } = load('app/lib/confluence.ts');
  const map = buildConfluence([
    row(1, 'BRAHMOS', 'INFY', 'WATCH', '2026-12-08T02:30:00Z', 'Brahmos setup | level 1210.00'),
    row(2, 'PXS1', 'INFY', 'TOP PICK BUY'),
  ]);
  const infy = map.get('INFY');
  assert.equal(onBrahmosList(infy), false);
  assert.equal(infy.brahmos, null);
  assert.ok(infy.prime.includes('TOP PICK'));
});

test('merged TradingView labels: one card per candle, same order and wording as the Pine labels', () => {
  const { mergeTvSignals } = load('app/lib/confluence.ts');
  const t1 = '2026-12-07T03:45:00Z', t2 = '2026-12-07T03:50:00Z';
  const rows = [
    row(1, 'PXS1', 'INFY', 'PRIME BUY', t1),
    row(2, 'MORNING', 'INFY', 'PRIME BUY', t1),
    row(3, 'PXS1', 'INFY', 'TOP PICK BUY', t2, '2* W | no PRIME'),
    row(4, 'MORNING', 'INFY', 'BOTH BUY', t2, '2* W'),
    row(5, 'PXS1', 'DABUR', 'S1 BUY', t2, '2* | no PRIME'),
  ];
  const pt = [{ symbol: 'INFY', signal_type: 'BUY', signal_state: 'CONFIRMED', score: 87, grade: 'PRIME A', signal_time: t1,
    entry: 1, stop_loss: 1, target1: 1, target2: 1, metadata: { full_result: { timestamp: t1 } } }];
  const out = mergeTvSignals(rows, pt);
  const infy1 = out.find(x => x.symbol === 'INFY' && x.time === t1);
  const infy2 = out.find(x => x.symbol === 'INFY' && x.time === t2);
  assert.deepEqual(infy1.lines, ['PT BUY 87 PRIME A', 'PX PRIME', 'MM PRIME']);
  assert.equal(infy1.star, false);
  assert.deepEqual(infy2.lines, ['PX TOP PICK 2* W', 'MM BOTH 2* W']);
  assert.equal(infy2.star, true);
  assert.deepEqual(out.find(x => x.symbol === 'DABUR').lines, ['PX S1 2*']);
});
