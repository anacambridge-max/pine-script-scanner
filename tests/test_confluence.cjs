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

test('A-LIST rules: 3+ scripts or TOP PICK = A, MM + PX = B, single/Brahmos-only/RT-only never listed', () => {
  const { buildAList } = load('app/lib/confluence.ts');
  const r = (id, script, symbol, kind, time = '2026-12-08T03:50:00Z', extra = {}) =>
    ({ id, script, symbol, kind, bar_time: time, price: 100, entry: 100, stop_loss: 99, target1: 102, target2: null, note: null, ...extra });
  const list = buildAList([
    r(1, 'PXS1', 'AAA', 'PRIME BUY'), r(2, 'BRAHMOS', 'AAA', 'BRAHMOS BUY'),                          // PX + Brahmos: not enough
    r(3, 'PXS1', 'BBB', 'S1 BUY'), r(4, 'MORNING', 'BBB', 'S1 BUY'), r(5, 'RT', 'BBB', 'RT MOVE BUY'), // 3 scripts -> A
    r(6, 'BRAHMOS', 'CCC', 'BRAHMOS BUY'),                                                           // brahmos only
    r(7, 'PXS1', 'DDD', 'PRIME BUY'), r(8, 'MORNING', 'DDD', 'S1 BUY'),                              // MM + PX -> B
    r(9, 'PXS1', 'EEE', 'TOP PICK BUY'),                                                             // top pick alone -> A
    r(10, 'PXS1', 'FFF', 'PRIME SELL'), r(11, 'MORNING', 'FFF', 'PRIME SELL'),                       // SELL pair: not listed
    r(12, 'RT', 'GGG', 'RT MOVE BUY'),
  ]);
  assert.deepEqual(list.map(x => `${x.symbol}:${x.tier}:${x.reasons.join('+')}`), ['EEE:A:TOP PICK / BOTH', 'BBB:A:3 SCRIPTS AGREE', 'DDD:B:MM + PX']);
});

test('A-LIST uses the entry row time, flags noise SL, caps sectors and warns when one-sided', () => {
  const { buildAList, aListWarning } = load('app/lib/confluence.ts');
  const r = (id, script, symbol, kind, time, extra = {}) =>
    ({ id, script, symbol, kind, bar_time: time, price: 100, entry: 100, stop_loss: 99, target1: 102, target2: null, note: null, ...extra });
  const sectors = { M1: 'BANK', M2: 'BANK', M3: 'BANK', T1: 'IT' };
  const rows = [];
  let id = 1;
  for (const s of ['M1', 'M2', 'M3', 'T1']) {
    rows.push(r(id++, 'MORNING', s, 'PRIME BUY', '2026-12-08T03:50:00Z'));
    rows.push(r(id++, 'PXS1', s, 'PRIME BUY', '2026-12-08T03:55:00Z', s === 'M1' ? { entry: 945.45, stop_loss: 942.45 } : {}));
  }
  const list = buildAList(rows, sym => sectors[sym] ?? null);
  const m1 = list.find(x => x.symbol === 'M1');
  assert.equal(m1.time, '2026-12-08T03:50:00Z');            // first PRIME row = entry row
  assert.equal(m1.qualifiedAt, '2026-12-08T03:55:00Z');     // MM + PX complete at the PX bar
  assert.equal(m1.entry, 100);
  assert.equal(list.find(x => x.symbol === 'T1').noiseSl, false);
  assert.deepEqual(list.filter(x => x.sectorFull).map(x => x.symbol), ['M3']);
  assert.equal(aListWarning(list), null);                   // only 4 items
  const six = Array.from({ length: 6 }, (_, i) => ({ side: 'BUY', i }));
  assert.match(aListWarning(six), /Sab BUY/);
  assert.equal(aListWarning([...six.slice(0, 3), { side: 'SELL' }, { side: 'SELL' }, { side: 'BUY' }]), null);
});

test('A-LIST time: qualify after 09:45 IST = late (listed last), from 12:00 IST = hidden', () => {
  const { buildAList } = load('app/lib/confluence.ts');
  const r = (id, script, symbol, kind, time) => ({ id, script, symbol, kind, bar_time: time, price: 100, entry: 100, stop_loss: 99, target1: 102, target2: null, note: null });
  const list = buildAList([
    r(1, 'MORNING', 'EARLY', 'PRIME BUY', '2026-12-08T03:50:00Z'), r(2, 'PXS1', 'EARLY', 'PRIME BUY', '2026-12-08T03:55:00Z'),   // 09:20/09:25 IST
    r(3, 'MORNING', 'LATE', 'PRIME BUY', '2026-12-08T03:50:00Z'), r(4, 'PXS1', 'LATE', 'PRIME BUY', '2026-12-08T04:40:00Z'),     // completes 10:10 IST
    r(5, 'MORNING', 'GONE', 'PRIME BUY', '2026-12-08T03:50:00Z'), r(6, 'PXS1', 'GONE', 'PRIME BUY', '2026-12-08T06:40:00Z'),     // completes 12:10 IST
    r(7, 'PXS1', 'SELLTOP', 'TOP PICK SELL', '2026-12-08T03:50:00Z'),
  ]);
  assert.deepEqual(list.map(x => `${x.symbol}:${x.late}:${x.weakSide}`), ['SELLTOP:false:false', 'EARLY:false:false', 'LATE:true:false']);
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

test('A-LIST tiers: 3+ scripts = A and listed before MM + PX B', () => {
  const { buildAList } = load('app/lib/confluence.ts');
  const r = (id, script, symbol, kind, time = '2026-12-08T03:50:00Z') =>
    ({ id, script, symbol, kind, bar_time: time, price: 100, entry: 100, stop_loss: 99, target1: 102, target2: null, note: null });
  const list = buildAList([
    r(1, 'PXS1', 'BBB', 'PRIME BUY', '2026-12-08T03:50:00Z'), r(2, 'MORNING', 'BBB', 'PRIME BUY', '2026-12-08T03:50:00Z'),
    r(4, 'PXS1', 'AAA', 'PRIME BUY', '2026-12-08T04:00:00Z'), r(5, 'MORNING', 'AAA', 'PRIME BUY', '2026-12-08T04:00:00Z'), r(6, 'BRAHMOS', 'AAA', 'BRAHMOS BUY', '2026-12-08T04:00:00Z'),
  ]);
  assert.deepEqual(list.map(x => `${x.symbol}:${x.tier}`), ['AAA:A', 'BBB:B']);
});

test('COMBO: A+ = PT + PX + MM BUY, A = PT + PX by 09:30, late PT is flagged', () => {
  const { buildCombo, comboRank } = load('app/lib/confluence.ts');
  const r = (id, script, symbol, kind, time) =>
    ({ id, script, symbol, kind, bar_time: time, price: 100, entry: 100, stop_loss: 99, target1: 102, target2: null, note: null });
  const pt = (symbol, time, type = 'BUY', state = 'CONFIRMED') =>
    ({ symbol, signal_type: type, signal_state: state, score: 85, grade: 'PRIME A', signal_time: time, entry: 100, stop_loss: 99, target1: 102, target2: null });
  const rows = [
    r(1, 'PXS1', 'AAA', 'S1 BUY', '2026-12-08T03:50:00Z'), r(2, 'MORNING', 'AAA', 'BOTH BUY', '2026-12-08T03:55:00Z'),   // A+ 09:25
    r(3, 'PXS1', 'BBB', 'PRIME BUY', '2026-12-08T03:50:00Z'),                                                          // A (PT+PX 09:20)
    r(4, 'PXS1', 'CCC', 'PRIME BUY', '2026-12-08T04:20:00Z'),                                                          // PT+PX only at 09:50: no grade
    r(5, 'PXS1', 'DDD', 'PRIME SELL', '2026-12-08T03:50:00Z'),                                                         // SELL never counts
    r(6, 'PXS1', 'EEE', 'PRIME BUY', '2026-12-08T04:20:00Z'), r(7, 'MORNING', 'EEE', 'PRIME BUY', '2026-12-08T04:20:00Z'), // A+ but PT late
  ];
  const map = buildCombo(rows, [
    pt('AAA', '2026-12-08T03:45:00Z'), pt('BBB', '2026-12-08T03:45:00Z'), pt('CCC', '2026-12-08T03:45:00Z'),
    pt('DDD', '2026-12-08T03:45:00Z'), pt('EEE', '2026-12-08T04:15:00Z'), pt('FFF', '2026-12-08T03:45:00Z', 'BUY', 'WATCH'),
  ]);
  assert.equal(map.get('AAA').grade, 'A+');
  assert.equal(map.get('AAA').completedAt, '2026-12-08T03:55:00Z');
  assert.equal(map.get('AAA').late, false);
  assert.equal(map.get('BBB').grade, 'A');
  assert.equal(map.has('CCC'), false);
  assert.equal(map.has('DDD'), false);
  assert.equal(map.has('FFF'), false);
  assert.equal(map.get('EEE').grade, 'A+');
  assert.equal(map.get('EEE').late, true);
  assert.deepEqual([comboRank(map.get('AAA')), comboRank(map.get('BBB')), comboRank(map.get('ZZZ'))], [0, 1, 2]);
});

test('PT -> S1: needs star at/before PT, then S1 / TOP PICK / BOTH on a later candle; both entries kept', () => {
  const { buildPtS1 } = load('app/lib/confluence.ts');
  const r = (id, script, symbol, kind, time, entry = 100, note = null) =>
    ({ id, script, symbol, kind, bar_time: time, price: entry, entry, stop_loss: entry - 1, target1: entry + 1, target2: entry + 2, note });
  const pt = (symbol, time, entry = 50, type = 'BUY', state = 'CONFIRMED') =>
    ({ symbol, signal_type: type, signal_state: state, score: 84, grade: 'PRIME A', signal_time: time, entry, stop_loss: entry - 1, target1: entry + 1, target2: entry + 2 });
  const rows = [
    r(1, 'BRAHMOS', 'AAA', 'BRAHMOS BUY', '2026-12-08T03:45:00Z', 100, '★★ | level'), r(2, 'PXS1', 'AAA', 'S1 BUY', '2026-12-08T03:55:00Z', 110, '3* W | x'),
    r(3, 'BRAHMOS', 'BBB', 'BRAHMOS BUY', '2026-12-08T03:45:00Z'), r(4, 'PXS1', 'BBB', 'PRIME BUY', '2026-12-08T03:55:00Z'),           // PRIME is not S1
    r(5, 'PXS1', 'CCC', 'S1 BUY', '2026-12-08T03:55:00Z'),                                                                        // no star
    r(6, 'BRAHMOS', 'DDD', 'BRAHMOS BUY', '2026-12-08T04:00:00Z'), r(7, 'MORNING', 'DDD', 'BOTH BUY', '2026-12-08T04:05:00Z'),    // star AFTER PT
    r(8, 'BRAHMOS', 'EEE', 'BRAHMOS BUY', '2026-12-08T03:45:00Z'), r(9, 'PXS1', 'EEE', 'TOP PICK BUY', '2026-12-08T03:45:00Z'),    // S1 not after PT
    r(10, 'BRAHMOS', 'FFF', 'BRAHMOS BUY', '2026-12-08T03:45:00Z'), r(11, 'PXS1', 'FFF', 'S1 SELL', '2026-12-08T03:55:00Z'),        // SELL ignored
    r(12, 'BRAHMOS', 'GGG', 'BRAHMOS BUY', '2026-12-08T03:45:00Z'), r(13, 'MORNING', 'GGG', 'S1 BUY', '2026-12-08T04:05:00Z', 120), r(14, 'PXS1', 'GGG', 'TOP PICK BUY', '2026-12-08T04:10:00Z'),
  ];
  const list = buildPtS1(rows, [
    pt('AAA', '2026-12-08T03:45:00Z', 50), pt('BBB', '2026-12-08T03:45:00Z'), pt('CCC', '2026-12-08T03:45:00Z'),
    pt('DDD', '2026-12-08T03:55:00Z'), pt('EEE', '2026-12-08T03:45:00Z'), pt('FFF', '2026-12-08T03:45:00Z'),
    pt('GGG', '2026-12-08T03:45:00Z'), pt('HHH', '2026-12-08T03:45:00Z', 50, 'BUY', 'WATCH'),
  ]);
  assert.deepEqual(list.map(x => x.symbol), ['GGG', 'AAA']);          // newest S1 first
  const a = list.find(x => x.symbol === 'AAA');
  assert.equal(a.stars, 2);
  assert.equal(a.s1Type, 'S1'); assert.equal(a.s1Script, 'PX'); assert.equal(a.s1Head, '3* W');
  assert.equal(a.ptEntry, 50); assert.equal(a.s1Entry, 110);          // two different entries
  assert.equal(a.ptStop, 49); assert.equal(a.s1Stop, 109);
  assert.equal(a.minutesAfter, 10);
  const g = list.find(x => x.symbol === 'GGG');
  assert.equal(g.s1Script, 'MM'); assert.equal(g.s1Entry, 120);        // earliest S1 after PT wins
});
