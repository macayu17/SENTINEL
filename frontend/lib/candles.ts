export interface PriceSample { receivedAt: number; price: number; fundamental?: number }
export interface Candle { time: number; open: number; high: number; low: number; close: number; fundamental?: number }

export function aggregateCandles(samples: PriceSample[], intervalMs: number): Candle[] {
  if (!Number.isFinite(intervalMs) || intervalMs <= 0) throw new RangeError('Invalid candle interval');
  const buckets = new Map<number, Candle>();
  const valid = samples.filter(p => Number.isFinite(p.receivedAt) && Number.isFinite(p.price))
    .sort((a, b) => a.receivedAt - b.receivedAt);
  for (const point of valid) {
    const time = Math.floor(point.receivedAt / intervalMs) * intervalMs;
    const candle = buckets.get(time);
    if (candle) {
      candle.high = Math.max(candle.high, point.price);
      candle.low = Math.min(candle.low, point.price);
      candle.close = point.price;
      candle.fundamental = point.fundamental;
    } else buckets.set(time, { time, open: point.price, high: point.price, low: point.price, close: point.price, fundamental: point.fundamental });
  }
  return [...buckets.values()];
}

/** Round price levels (1, 2 or 5 × 10ⁿ apart) inside [lo, hi], and the decimals they need. */
export function priceTicks(lo: number, hi: number, target = 5): { values: number[]; digits: number } {
  const rough = (hi - lo) / target;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = power * ([1, 2, 5].find((m) => m * power >= rough) ?? 10);
  const digits = Math.max(2, -Math.floor(Math.log10(step) + 1e-9));
  const values: number[] = [];
  for (let i = Math.ceil(lo / step); i * step <= hi; i++) values.push(Number((i * step).toFixed(digits)));
  return { values, digits };
}

const ROUND_SECONDS = [1, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600];

/** Indexes of the candles that open a round time step, at most `max` of them across `slots` candles. */
export function timeTicks(times: number[], intervalMs: number, slots: number, max = 5): number[] {
  const every = (ROUND_SECONDS.find((s) => (slots * intervalMs) / (s * 1000) <= max) ?? 7200) * 1000;
  return times.flatMap((time, i) => {
    const opens = i === 0 ? time % every === 0 : Math.floor(time / every) !== Math.floor(times[i - 1] / every);
    return opens ? [i] : [];
  });
}

/** Sorts spans and joins the ones that touch or overlap. */
export function mergeSpans(spans: Array<[number, number]>): Array<[number, number]> {
  const merged: Array<[number, number]> = [];
  for (const [start, end] of [...spans].sort((a, b) => a[0] - b[0])) {
    const last = merged.at(-1);
    if (last && start <= last[1]) last[1] = Math.max(last[1], end);
    else merged.push([start, end]);
  }
  return merged;
}
