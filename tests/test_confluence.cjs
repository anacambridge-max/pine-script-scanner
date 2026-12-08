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

test('A-LIST keeps PRIME+Brahmos stocks and exactly-3-script stocks, one row per stock and side', () => {
  const { buildAList } = load('app/lib/confluence.ts');
  const r = (id, script, symbol, kind, time = '2026-12-08T03:45:00Z', extra = {}) =>
    ({ id, script, symbol, kind, bar_time: time, price: 100, entry: 100, stop_loss: 99, target1: 102, target2: null, note: null, ...extra });
  const list = buildAList([
    r(1, 'PXS1', 'AAA', 'PRIME BUY'), r(2, 'BRAHMOS', 'AAA', 'BRAHMOS BUY'),                       // prime + brahmos
    r(3, 'PXS1', 'BBB', 'S1 BUY'), r(4, 'MORNING', 'BBB', 'S1 BUY'), r(5, 'RT', 'BBB', 'RT MOVE BUY'), // 3 scripts
    r(6, 'BRAHMOS', 'CCC', 'BRAHMOS BUY'),                                                            // brahmos only
    r(7, 'PXS1', 'DDD', 'PRIME BUY'), r(8, 'MORNING', 'DDD', 'S1 BUY'),                               // 2 scripts, no brahmos
    r(9, 'PXS1', 'EEE', 'PRIME BUY'), r(10, 'MORNING', 'EEE', 'S1 BUY'), r(11, 'BRAHMOS', 'EEE', 'BRAHMOS BUY'), r(12, 'RT', 'EEE', 'RT MOVE BUY'), // 4 scripts incl prime+brahmos
    r(13, 'PXS1', 'FFF', 'PRIME SELL'), r(14, 'BRAHMOS', 'FFF', 'BRAHMOS BUY'),                       // different sides: not a pair
    r(15, 'BRAHMOS', 'GGG', 'WATCH'),
  ]);
  assert.deepEqual(list.map(x => `${x.symbol}:${x.reasons.join('+')}`), ['AAA:PRIME + BRAHMOS', 'BBB:3 SCRIPTS AGREE', 'EEE:PRIME + BRAHMOS']);
  assert.equal(list[0].entry, 100);
});

test('A-LIST uses the entry row time, flags noise SL, caps sectors and warns when one-sided', () => {
  const { buildAList, aListWarning } = load('app/lib/confluence.ts');
  const r = (id, script, symbol, kind, time, extra = {}) =>
    ({ id, script, symbol, kind, bar_time: time, price: 100, entry: 100, stop_loss: 99, target1: 102, target2: null, note: null, ...extra });
  const sectors = { M1: 'BANK', M2: 'BANK', M3: 'BANK', T1: 'IT' };
  const rows = [];
  let id = 1;
  for (const s of ['M1', 'M2', 'M3', 'T1']) {
    rows.push(r(id++, 'BRAHMOS', s, 'BRAHMOS BUY', '2026-12-08T03:45:00Z'));
    rows.push(r(id++, 'PXS1', s, 'PRIME BUY', '2026-12-08T04:15:00Z', s === 'M1' ? { entry: 945.45, stop_loss: 942.45 } : {}));
  }
  const list = buildAList(rows, sym => sectors[sym] ?? null);
  const m1 = list.find(x => x.symbol === 'M1');
  assert.equal(m1.time, '2026-12-08T04:15:00Z');           // PRIME row time, not the earlier Brahmos time
  assert.equal(m1.noiseSl, true);                           // 0.32% stop
  assert.equal(list.find(x => x.symbol === 'T1').noiseSl, false);
  assert.deepEqual(list.filter(x => x.sectorFull).map(x => x.symbol), ['M3']);
  assert.equal(aListWarning(list), null);                   // only 4 items
  const six = Array.from({ length: 6 }, (_, i) => ({ side: 'BUY', i }));
  assert.match(aListWarning(six), /Sab BUY/);
  assert.equal(aListWarning([...six.slice(0, 3), { side: 'SELL' }, { side: 'SELL' }, { side: 'BUY' }]), null);
});

test('RT dedupe: one line per stock with repeat count, 5+ stocks in a candle = market move', () => {
  const { dedupeRt } = load('app/lib/confluence.ts');
  const r = (id, symbol, time) => ({ id, script: 'RT', symbol, kind: 'RT MOVE BUY', bar_time: time });
  const rows = [r(1, 'ITC', '2026-12-08T05:35:00Z'), r(2, 'ITC', '2026-12-08T05:40:00Z'), r(3, 'DLF', '2026-12-08T05:35:00Z'),
    r(4, 'LUPIN', '2026-12-08T05:35:00Z'), r(5, 'SIEMENS', '2026-12-08T05:35:00Z'), r(6, 'AMBER', '2026-12-08T05:35:00Z'), r(7, 'NHPC', '2026-12-08T07:10:00Z')];
  const out = dedupeRt(rows);
  assert.equal(out.length, 6);
  const itc = out.find(x => x.row.symbol === 'ITC');
  assert.equal(itc.repeats, 1);
  assert.equal(itc.row.id, 1);                              // first signal kept
  assert.equal(itc.cluster, true);
  assert.equal(out.find(x => x.row.symbol === 'NHPC').cluster, false);
  assert.equal(out[0].row.symbol, 'NHPC');                  // newest first
});

test('A-LIST tiers: A = exactly Brahmos + MM + PX, listed first; others B', () => {
  const { buildAList } = load('app/lib/confluence.ts');
  const r = (id, script, symbol, kind, time = '2026-12-08T03:45:00Z') =>
    ({ id, script, symbol, kind, bar_time: time, price: 100, entry: 100, stop_loss: 99, target1: 102, target2: null, note: null });
  const list = buildAList([
    r(1, 'PXS1', 'BBB', 'PRIME BUY'), r(2, 'BRAHMOS', 'BBB', 'BRAHMOS BUY'), r(3, 'RT', 'BBB', 'RT MOVE BUY'),
    r(4, 'PXS1', 'AAA', 'PRIME BUY', '2026-12-08T04:00:00Z'), r(5, 'MORNING', 'AAA', 'PRIME BUY', '2026-12-08T04:00:00Z'), r(6, 'BRAHMOS', 'AAA', 'BRAHMOS BUY', '2026-12-08T04:00:00Z'),
  ]);
  assert.deepEqual(list.map(x => `${x.symbol}:${x.tier}`), ['AAA:A', 'BBB:B']);
});
