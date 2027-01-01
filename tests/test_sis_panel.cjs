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
  m.paths = Module._nodeModulePaths(process.cwd());
  m._compile(code, file);
  return m.exports;
}
const { buildSisPanel, parseSisNote, sisStatus } = load('app/lib/sis-panel.ts');

const row = (id, symbol, kind, time, note, entry = 100, stop = 99, t1 = 101, t2 = 102) =>
  ({ id, script: 'SIS', symbol, kind, bar_time: time, price: entry, entry, stop_loss: stop, target1: t1, target2: t2, note });
// 09:25 IST start = 03:55Z, 09:30 IST start = 04:00Z, 09:20 IST = 03:50Z
const E1 = '2026-12-30T03:55:00Z', E2 = '2026-12-30T04:00:00Z', S = '2026-12-30T03:50:00Z';

test('note parser reads rank, volume, risk and SIS flag', () => {
  assert.deepEqual(parseSisNote('rank 7 · vol 4.2x · SIS ✓ · risk 1.20%'), { rank: 7, vol: 4.2, risk: 1.2, sisOk: true, hara: null });
  assert.equal(parseSisNote(null).rank, null);
});

test('pick, swing and nazar groups; pick wins the badge', () => {
  const rows = [
    row(1, 'JIOFIN', 'SIS BUY', S, 'rank 3 · vol 5.0x'),
    row(2, 'JIOFIN', 'SWING BUY', E1, 'rank 3 · vol 5.0x · SIS ✓ · risk 1.00%'),
    row(3, 'JIOFIN', 'SIS PICK BUY', E1, 'rank 3 · vol 5.0x · SIS ✓ · risk 1.00%'),
    row(4, 'DMART', 'SWING BUY', E2, 'rank 40 · vol 2.0x · SIS ✗ · risk 1.50%'),
    row(5, 'CUPID', 'SIS SELL', S, 'rank 5 · vol 6.0x'),
    row(6, 'OLDIE', 'SIS BUY', S, 'rank 90 · vol 1.2x'),
    { ...row(7, 'INFY', 'PRIME BUY', E1, null), script: 'PXS1' },
  ];
  const p = buildSisPanel(rows);
  assert.deepEqual(p.picks.map(i => i.symbol), ['JIOFIN']);
  assert.equal(p.picks[0].late, false);
  assert.deepEqual(p.swings.map(i => [i.symbol, i.sisOk, i.late]), [['DMART', false, true]]);
  assert.deepEqual(p.nazar.map(i => i.symbol), ['CUPID']);
  assert.deepEqual(p.others.map(i => i.symbol), ['OLDIE']);
  assert.equal(p.badges.get('JIOFIN').label, 'SIS PEHLI PASAND');
  assert.equal(p.badges.get('DMART').label, 'SWING');
  assert.equal(p.badges.get('CUPID').label, 'SIS');
  assert.equal(p.badges.has('INFY'), false);
});

test('status follows the price for BUY and SELL', () => {
  const buy = { side: 'BUY', entry: 100, stop: 99, t1: 101, t2: 102, late: false };
  assert.equal(sisStatus(buy, 100.2).tone, 'go');
  assert.equal(sisStatus(buy, 100.8).tone, 'warn');
  assert.match(sisStatus(buy, 101.2).text, /1R/);
  assert.match(sisStatus(buy, 102.5).text, /2R/);
  assert.equal(sisStatus(buy, 98.9).tone, 'bad');
  const sell = { side: 'SELL', entry: 100, stop: 101, t1: 99, t2: 98, late: true };
  assert.equal(sisStatus(sell, 99.8).tone, 'warn');   // late entry
  assert.equal(sisStatus(sell, 101.1).tone, 'bad');
  assert.match(sisStatus(sell, 98.9).text, /1R/);
  assert.equal(sisStatus(buy, null).tone, 'warn');
});

const { buildPaper } = load('app/lib/sis-panel.ts');
test('paper record counts only finished 09:30 picks', () => {
  const p = (id, symbol, kind, time, note, status) => ({ ...row(id, symbol, kind, time, note), trade_date: '2026-12-30', outcome_status: status });
  const out = buildPaper([
    p(1, 'A', 'SIS PICK BUY', E1, 'rank 3 · vol 5.0x · SIS ✓ · risk 1.00% · paper +1.50R trail', 'OPEN'),
    p(2, 'B', 'SIS PICK SELL', E1, 'rank 3 · risk 1.00% · paper -1.06R stop', 'OPEN'),
    p(3, 'C', 'SIS PICK BUY', E1, 'rank 3 · paper +0.40R open', 'OPEN'),      // day not finished
    p(4, 'D', 'SIS PICK BUY', E1, 'rank 3 · paper +0.20R open', 'FINAL'),     // closed at 15:15
    p(5, 'E', 'SIS PICK BUY', E2, 'rank 3 · paper +9.00R trail', 'FINAL'),    // late entry
    p(6, 'F', 'SIS PICK BUY', E1, 'rank 3 · risk 1.00%', null),               // worker has not measured it
  ]);
  assert.equal(out.count, 3); assert.equal(out.wins, 2);
  assert.ok(Math.abs(out.total - 0.64) < 1e-9);
  assert.deepEqual(Object.fromEntries(out.trades.map(t => [t.symbol, t.state])), { A: 'closed', B: 'closed', C: 'open', D: 'closed', E: 'closed', F: 'missing' });
  assert.equal(buildPaper([]).avg, null);
});

test('late pick says do not take', () => {
  assert.equal(sisStatus({ grade: 'PICK', side: 'BUY', entry: 100, stop: 99, t1: 101, t2: 102, late: true }, 100.1).text, 'LATE, mat lo');
});

test('a stop that was hit stays hit when the price comes back, and an old entry is over', () => {
  const it = { grade: 'PICK', side: 'BUY', entry: 100, stop: 99, t1: 101, t2: 102, late: false, barTime: E1 };
  const at = m => Date.parse(E1) + m * 60000;
  assert.equal(sisStatus(it, 100.1, at(7)).text, 'Entry zone');
  assert.match(sisStatus(it, 100.1, at(11)).text, /time nikal gaya/);
  assert.match(sisStatus({ ...it, firstHit: 'SL' }, 100.1, at(7)).text, /SL lag chuka/);
  assert.match(sisStatus({ ...it, firstHit: 'T1' }, 101.2, at(60)).text, /1R/);
  const p = buildSisPanel([{ ...row(1, 'A', 'SIS PICK BUY', E1, 'rank 3'), first_hit: 'SL' }]);
  assert.equal(p.picks[0].firstHit, 'SL');
});

test('HARA is read from the note and split in the paper record', () => {
  assert.equal(parseSisNote('rank 7 · SIS ✓ · HARA ✓ · risk 1.20%').hara, true);
  assert.equal(parseSisNote('rank 7 · SIS ✓ · HARA ✗ · risk 1.20%').hara, false);
  const p = (id, symbol, note) => ({ ...row(id, symbol, 'SIS PICK BUY', E1, note), trade_date: '2026-12-31', outcome_status: 'FINAL' });
  const out = buildPaper([p(1, 'A', 'HARA ✓ · paper +1.00R trail'), p(2, 'B', 'HARA ✗ · paper -1.00R stop'), p(3, 'C', 'paper +0.50R trail')]);
  assert.deepEqual([out.count, out.withHara.count, out.noHara.count], [3, 1, 1]);
  assert.equal(out.withHara.avg, 1);
});

test('TOP BUY and TOP SELL have their own totals, first pick of the day only', () => {
  const p = (id, symbol, kind, note, status, day = '2026-12-31') => ({ ...row(id, symbol, kind, E2, note), trade_date: day, outcome_status: status });
  const out = buildPaper([
    p(9, 'OTHER', 'TOP BUY', 'score 80 · signal entry · paper +5.00R t1', 'FINAL'),
    p(1, 'DMART', 'TOP BUY', 'score 89.0 · A+ · signal entry · T1 half · paper +0.60R cost', 'OPEN'),
    p(2, 'CUPID', 'TOP SELL', 'score 88.2 · signal entry · paper -1.01R stop', 'OPEN'),
    p(3, 'GONE', 'TOP SELL', 'score 88.2 · signal entry · paper +0.00R skip', 'FINAL', '2027-01-01'),
    p(4, 'S', 'SIS PICK BUY', 'paper +1.00R trail', 'FINAL'),
  ].map(r => r.symbol === 'S' ? { ...r, bar_time: E1 } : r));
  assert.deepEqual([out.count, out.topBuy.count, out.topSell.count], [1, 1, 1]);
  assert.equal(out.topBuy.total, 0.6);
  assert.equal(out.trades.find(t => t.symbol === 'DMART').half, true);
  assert.equal(out.trades.find(t => t.symbol === 'GONE').state, 'skipped');
  assert.equal(out.trades.some(t => t.symbol === 'OTHER'), false);
});

test('rows of the older 09:35 entry are listed but not counted, and give way to the signal entry', () => {
  const p = (id, symbol, kind, note, day) => ({ ...row(id, symbol, kind, E2, note), trade_date: day, outcome_status: 'FINAL' });
  const out = buildPaper([
    p(1, 'DMART', 'TOP BUY', 'score 89 · paper +0.06R open', '2026-12-30'),
    p(2, 'MCX', 'TOP BUY', 'score 87 · paper +0.00R skip', '2027-01-01'),
    p(3, 'MCX', 'TOP BUY', 'score 87 · signal entry · T1 half · paper +1.60R open', '2027-01-01'),
  ]);
  assert.deepEqual([out.topBuy.count, out.topBuy.total, out.trades.length], [1, 1.6, 2]);
  assert.equal(out.trades.find(t => t.symbol === 'DMART').oldRule, true);
});

test('HARA map: own rows with time, swing entries without, once per side', () => {
  const p = buildSisPanel([
    row(1, 'CUPID', 'HARA SELL', E1, 'HARA'), row(2, 'DMART', 'SWING BUY', E1, 'rank 54 · SIS ✗ · HARA ✓ · risk 1.00%'),
    row(3, 'DMART', 'HARA BUY', S, 'HARA · toota 10:40'), row(4, 'TRENT', 'SWING BUY', E1, 'rank 9 · HARA ✓'), row(5, 'NAM', 'SWING BUY', E1, 'rank 9 · HARA ✗'),
  ]);
  assert.deepEqual(p.hara.get('CUPID'), [{ side: 'SELL', at: E1, ended: null }]);
  assert.deepEqual(p.hara.get('DMART'), [{ side: 'BUY', at: S, ended: '10:40' }]);
  assert.deepEqual(p.hara.get('TRENT'), [{ side: 'BUY', at: null, ended: null }]);
  assert.equal(p.hara.has('NAM'), false);
  assert.equal(p.others.length + p.nazar.length + p.picks.length, 0);
});
