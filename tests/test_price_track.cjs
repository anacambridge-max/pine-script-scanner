const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const Module = require('node:module');
const ts = require('typescript');
const file = 'app/lib/price-track.ts';
const m = new Module(file, module);
m._compile(ts.transpileModule(fs.readFileSync(file, 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, file);
const { priceTrack } = m.exports;

test('stop is left and T1 is right for both sides', () => {
  assert.deepEqual(priceTrack(100, 90, 110, 105), { entry: 50, now: 75, up: true });
  assert.deepEqual(priceTrack(100, 110, 90, 105), { entry: 50, now: 25, up: false });   // SELL: a rising price moves to the stop
  assert.deepEqual(priceTrack(100, 110, 90, 92), { entry: 50, now: 90, up: true });
});
test('prices beyond the levels stay on the bar, missing data gives none', () => {
  assert.equal(priceTrack(100, 90, 110, 200).now, 98);
  assert.equal(priceTrack(100, 90, 110, 50).now, 2);
  assert.equal(priceTrack(100, 90, 110, null), null);
  assert.equal(priceTrack(100, null, 110, 100), null);
  assert.equal(priceTrack(100, 100, 100, 100), null);
});
