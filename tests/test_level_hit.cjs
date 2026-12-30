const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const Module = require('node:module');
const ts = require('typescript');
const file = 'app/lib/level-hit.ts';
const m = new Module(file, module);
m._compile(ts.transpileModule(fs.readFileSync(file, 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, file);
const { levelState, byScore } = m.exports;

test('a recorded stop or target stays after the price comes back', () => {
  assert.deepEqual(levelState('BUY', 100, 98, 102, null), { brokeSl: false, pastT1: false });
  assert.deepEqual(levelState('BUY', 97, 98, 102, null), { brokeSl: true, pastT1: false });
  assert.deepEqual(levelState('BUY', 100, 98, 102, 'STOP'), { brokeSl: true, pastT1: false });
  assert.deepEqual(levelState('BUY', 100, 98, 102, 'AMBIGUOUS'), { brokeSl: true, pastT1: false });
  assert.deepEqual(levelState('BUY', 100, 98, 102, 'T1'), { brokeSl: false, pastT1: true });
  assert.deepEqual(levelState('BUY', 97, 98, 102, 'TARGET'), { brokeSl: false, pastT1: true });
  assert.deepEqual(levelState('SELL', 100, 102, 98, 'SL'), { brokeSl: true, pastT1: false });
  assert.deepEqual(levelState('SELL', 97, 102, 98, null), { brokeSl: false, pastT1: true });
  assert.deepEqual(levelState('SELL', null, 102, 98, 'NONE'), { brokeSl: false, pastT1: false });
});
test('score decides, equal scores fall through', () => {
  const s = (n, score) => ({ n, signal: { score } });
  assert.deepEqual([s('KAYNES', 84), s('CUPID', 88), s('X', null)].sort(byScore).map(x => x.n), ['CUPID', 'KAYNES', 'X']);
  assert.equal(byScore(s('a', 88), s('b', 88)), 0);
});
