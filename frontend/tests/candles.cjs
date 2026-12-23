const assert = require('node:assert/strict');
const fs = require('node:fs');
const ts = require('typescript');
const Module = require('node:module');
const path = require('node:path');
function load(relative) {
  const file = path.resolve(__dirname, relative);
  const compiled = ts.transpileModule(fs.readFileSync(file, 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2017 } });
  const loaded = new Module(file);
  loaded.require = (id) => (id.startsWith('@/') ? load(`../${id.slice(2)}.ts`) : require(id));
  loaded._compile(compiled.outputText, file);
  return loaded.exports;
}
const { aggregateCandles, mergeSpans, priceTicks, timeTicks } = load('../lib/candles.ts');
const { bps, dayLabel, humanize, minuteClock, num, sessionClock, signed } = load('../lib/format.ts');
const points = [
  { receivedAt: 2900, price: 101 },
  { receivedAt: 1000, price: 100 },
  { receivedAt: 2100, price: 98 },
  { receivedAt: 3000, price: 104, fundamental: 103 },
  { receivedAt: 2500, price: NaN },
];
const snapshot = JSON.stringify(points);
assert.deepEqual(aggregateCandles(points, 1000), [
  { time: 1000, open: 100, high: 100, low: 100, close: 100, fundamental: undefined },
  { time: 2000, open: 98, high: 101, low: 98, close: 101, fundamental: undefined },
  { time: 3000, open: 104, high: 104, low: 104, close: 104, fundamental: 103 },
]);
assert.equal(JSON.stringify(points), snapshot);
assert.deepEqual(aggregateCandles([], 1000), []);
assert.throws(() => aggregateCandles(points, 0), RangeError);
assert.equal(aggregateCandles(points, 5000)[0].close, 104);
console.log('Candle aggregation: passed (boundaries, order, OHLC, missing values, immutability)');

assert.deepEqual(priceTicks(99.966, 100.049), { values: [99.98, 100, 100.02, 100.04], digits: 2 });
assert.deepEqual(priceTicks(99.995, 100.005), { values: [99.996, 99.998, 100, 100.002, 100.004], digits: 3 });
assert.deepEqual(priceTicks(81, 119), { values: [90, 100, 110], digits: 2 });

const everyFive = (count, from = 0) => Array.from({ length: count }, (_, i) => (from + i * 5) * 1000);
assert.deepEqual(timeTicks(everyFive(22), 5000, 40), [0, 12]);
assert.deepEqual(timeTicks(everyFive(13, 50), 5000, 40), [2]);
assert.deepEqual(timeTicks([], 5000, 40), []);

assert.deepEqual(mergeSpans([[7, 9], [0, 2], [2, 3], [8, 12]]), [[0, 3], [7, 12]]);
assert.deepEqual(mergeSpans([]), []);
console.log('Chart axes: passed (round prices, round times, merged spans)');

assert.equal(signed(1.2), '+1.20');
assert.equal(signed(-0.4), '−0.40');
assert.equal(signed(0, 0), '0');
assert.equal(signed(-0.001), '0.00');
assert.equal(signed(0.001, 2, '%'), '0.00%');
assert.equal(num(-0.001), '0.00');
assert.equal(num(-1.5), '−1.50');
assert.equal(num(1234.5, 1), '1,234.5');
assert.equal(humanize('liquidity_shock'), 'Liquidity shock');
assert.equal(humanize('MarketMaker'), 'Market maker');
assert.equal(humanize('HFT'), 'HFT');
console.log('Formatting: passed (zero has no sign, readable names)');

assert.equal(sessionClock(60), '09:31:00');
assert.equal(sessionClock(60, false, true), '10:15:00');
assert.equal(sessionClock(90.5, true, true), '10:45:30.000');
assert.equal(minuteClock(0), '09:15');
assert.equal(minuteClock(374), '15:29');
assert.equal(dayLabel('2026-12-22'), '22 Dec 2026');
console.log('Clocks: passed (simulated session, replayed NSE day)');

assert.equal(bps(0.01, 100), 1);
assert.equal(bps(0, 100), null); // nobody is quoting one side, or trading has not opened: there is no spread
const { tapeMedians } = load('../lib/dashboard-data.ts');
const sample = (spreadBps, depth) => ({ spreadBps, bidDepth: depth, askDepth: depth });
assert.deepEqual(tapeMedians([sample(null, 17000), sample(null, 18000), sample(null, 18000), sample(1, 2500), sample(3, 2100)]), { spreadBps: 2, bidDepth: 2300, askDepth: 2300 });
console.log('Spread and medians: passed (no quote, orders piled up before the open)');
