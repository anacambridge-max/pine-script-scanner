const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const Module = require('node:module');
const ts = require('typescript');
function load(file) {
  const code = ts.transpileModule(fs.readFileSync(file, 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  const m = new Module(file, module); m._compile(code, file); return m.exports;
}
const { enrich, tierOf } = load('app/lib/export-stats.ts');
const row = (script, symbol, kind, ret, day = '2026-12-08') => ({ trade_date: day, script, symbol, kind, bar_time: day + 'T03:45:00Z', entry: 100, stop_loss: 99, target1: 102, target2: null, note: null, ret_eod: ret });

test('tier, sector support and day top-10 columns', () => {
  const sectors = new Map([['2026-12-08|AAA', { sector: 'IT', sector_change: 1.2, sector_gainer_rank: 2, sector_loser_rank: 9 }],
                           ['2026-12-08|BBB', { sector: 'BANK', sector_change: -0.5, sector_gainer_rank: 12, sector_loser_rank: 1 }]]);
  const rows = enrich([
    row('BRAHMOS', 'AAA', 'BRAHMOS BUY', 3), row('PXS1', 'AAA', 'PRIME BUY', 3), row('MORNING', 'AAA', 'PRIME BUY', 3),
    row('BRAHMOS', 'BBB', 'BRAHMOS BUY', -1), row('RT', 'CCC', 'RT MOVE BUY', null),
  ], sectors);
  const a = rows.find(r => r.symbol === 'AAA'), b = rows.find(r => r.symbol === 'BBB'), c = rows.find(r => r.symbol === 'CCC');
  assert.equal(a.tier, 'A'); assert.equal(b.tier, ''); assert.equal(c.sector_support, 'No data');
  assert.match(a.sector_support, /With sector/); assert.equal(b.sector_support, 'Not a top sector'); // BUY in a falling sector
  assert.equal(a.day_top10, true); assert.equal(c.day_top10, false);
  assert.equal(tierOf(new Set(['BRAHMOS', 'PXS1'])), 'B');
});
