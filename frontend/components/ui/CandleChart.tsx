'use client';

import { useState, type PointerEvent } from 'react';
import { mergeSpans, priceTicks, timeTicks, type Candle } from '@/lib/candles';
import { int, num } from '@/lib/format';

interface ChartCandle extends Candle { volume?: number }

const W = 1000;
const H = 400;
const MAX_BODY = 14;

const down = (c: Candle) => c.close < c.open;

/**
 * OHLC candles with optional volume bars, a running VWAP, shaded time windows and
 * a crosshair readout. The plot stretches to its box; every label is HTML so text
 * never distorts. Rising candles are light, falling ones orange.
 */
export default function CandleChart({ candles, height = 340, slots: minSlots = 1, shade = [], showVolume = true, showVwap = false, timeLabel, label }: {
  candles: ChartCandle[];
  /** Minimum plot height in px; the plot grows with its container. */
  height?: number;
  /** Room to keep for candles that have not happened yet. */
  slots?: number;
  /** [start, end] pairs in candle time units (ms). */
  shade?: Array<[number, number]>;
  showVolume?: boolean;
  showVwap?: boolean;
  timeLabel: (time: number) => string;
  label: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  if (!candles.length) return null;

  const count = candles.length;
  const slots = Math.max(count, minSlots);
  const volumeBand = showVolume ? H * 0.16 : 0;
  const priceBottom = H - volumeBand - (showVolume ? 12 : 0);
  const lows = candles.map((c) => c.low);
  const highs = candles.map((c) => c.high);
  const pad = Math.max((Math.max(...highs) - Math.min(...lows)) * 0.08, 0.005);
  const lo = Math.min(...lows) - pad;
  const hi = Math.max(...highs) + pad;
  const y = (price: number) => 8 + (1 - (price - lo) / (hi - lo)) * (priceBottom - 16);
  const step = W / slots;
  const body = Math.min(MAX_BODY, Math.max(1.5, step * 0.64));
  const x = (index: number) => index * step + step / 2;
  const interval = candles[1] ? candles[1].time - candles[0].time : 1000;
  const maxVolume = Math.max(1, ...candles.map((c) => c.volume ?? 0));

  // Warnings shade whole candles, so neighbouring windows meet instead of overlapping.
  const windows = mergeSpans(shade.map(([start, end]) => {
    const from = Math.min(count - 1, Math.max(0, Math.floor((start - candles[0].time) / interval)));
    return [from, Math.min(count, Math.max(from + 1, Math.ceil((end - candles[0].time) / interval)))];
  }));

  let up = '', fall = '', wickUp = '', wickFall = '', volUp = '', volFall = '';
  let pv = 0, vv = 0;
  const vwap: Array<number | null> = [];
  candles.forEach((c, i) => {
    const top = y(Math.max(c.open, c.close));
    const h = Math.max(1.5, y(Math.min(c.open, c.close)) - top);
    const rect = `M${(x(i) - body / 2).toFixed(1)} ${top.toFixed(1)}h${body.toFixed(1)}v${h.toFixed(1)}h${(-body).toFixed(1)}z`;
    const wick = `M${x(i).toFixed(1)} ${y(c.high).toFixed(1)}V${y(c.low).toFixed(1)}`;
    if (down(c)) { fall += rect; wickFall += wick; } else { up += rect; wickUp += wick; }
    if (showVolume && c.volume) {
      const vh = (c.volume / maxVolume) * volumeBand;
      const bar = `M${(x(i) - body / 2).toFixed(1)} ${(H - vh).toFixed(1)}h${body.toFixed(1)}v${vh.toFixed(1)}h${(-body).toFixed(1)}z`;
      if (down(c)) volFall += bar; else volUp += bar;
    }
    if (c.volume) {
      pv += ((c.high + c.low + c.close) / 3) * c.volume;
      vv += c.volume;
    }
    vwap.push(vv ? pv / vv : null);
  });
  const vwapLine = vwap.flatMap((value, i) => (value === null ? [] : [`${x(i).toFixed(1)},${y(value).toFixed(1)}`]));

  const prices = priceTicks(lo, hi);
  const times = timeTicks(candles.map((c) => c.time), interval, slots);
  const last = candles[count - 1];
  const active = hover !== null && hover < count ? hover : count - 1;
  const shown = candles[active];

  const track = (event: PointerEvent<HTMLDivElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const index = Math.floor(((event.clientX - box.left) / box.width) * slots);
    setHover(index >= 0 && index < count ? index : null);
  };

  return (
    <div className="flex min-w-0 flex-1 flex-col gap-2">
      <div className="flex min-h-[18px] flex-wrap gap-x-3.5 gap-y-0.5 text-xs text-fg-muted" aria-hidden="true">
        <span className="font-semibold text-fg-2">{timeLabel(shown.time)}</span>
        {([['O', shown.open], ['H', shown.high], ['L', shown.low], ['C', shown.close]] as const).map(([key, value]) => (
          <span key={key}>{key} <span className={`font-semibold ${down(shown) ? 'text-accent' : 'text-fg'}`}>{num(value, 3)}</span></span>
        ))}
        {showVolume && <span>Vol <span className="font-semibold text-fg">{int(shown.volume ?? 0)}</span></span>}
        {showVwap && vwap[active] !== null && (
          <span className="inline-flex items-center gap-1.5"><span className="w-4 border-t border-dashed border-fg-muted" />VWAP <span className="font-semibold text-fg">{num(vwap[active], 3)}</span></span>
        )}
      </div>

      <div className="flex min-w-0 flex-1 gap-2" style={{ minHeight: height }}>
        <div className="relative min-w-0 flex-1 cursor-crosshair touch-pan-y" onPointerMove={track} onPointerDown={track} onPointerLeave={() => setHover(null)}>
          <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label={label} className="absolute inset-0 size-full">
            {windows.map(([from, to]) => <rect key={from} x={from * step} width={(to - from) * step} y="0" height={H} fill="var(--accent)" fillOpacity="0.09" />)}
            {prices.values.map((price) => <line key={price} x1="0" x2={W} y1={y(price)} y2={y(price)} stroke="var(--line-soft)" vectorEffect="non-scaling-stroke" />)}
            {times.map((i) => <line key={i} x1={x(i)} x2={x(i)} y1="0" y2={H} stroke="var(--line-soft)" vectorEffect="non-scaling-stroke" />)}
            <path d={volUp} fill="var(--line-strong)" />
            <path d={volFall} fill="var(--accent)" fillOpacity="0.4" />
            {showVwap && vwapLine.length > 1 && <polyline points={vwapLine.join(' ')} fill="none" stroke="var(--fg-muted)" strokeWidth="1.2" strokeDasharray="5 4" vectorEffect="non-scaling-stroke" />}
            <path d={wickUp} stroke="var(--fg-muted)" vectorEffect="non-scaling-stroke" />
            <path d={wickFall} stroke="var(--accent)" vectorEffect="non-scaling-stroke" />
            <path d={up} fill="var(--fg)" />
            <path d={fall} fill="var(--accent)" />
            <line x1="0" x2={W} y1={y(last.close)} y2={y(last.close)} stroke={down(last) ? 'var(--accent)' : 'var(--fg-muted)'} strokeOpacity="0.7" strokeDasharray="2 3" vectorEffect="non-scaling-stroke" />
            {hover !== null && <line x1={x(active)} x2={x(active)} y1="0" y2={H} stroke="var(--fg-muted)" strokeOpacity="0.6" vectorEffect="non-scaling-stroke" />}
          </svg>
        </div>
        <div className="relative w-14 flex-none text-[11px] text-fg-muted" aria-hidden="true">
          {prices.values.filter((price) => Math.abs(y(price) - y(last.close)) > (18 * H) / height).map((price) => (
            <span key={price} className="absolute left-0 -translate-y-1/2 pl-1.5" style={{ top: `${(y(price) / H) * 100}%` }}>{num(price, prices.digits)}</span>
          ))}
          <span className={`absolute left-0 -translate-y-1/2 rounded-[4px] px-1.5 py-px font-semibold text-ink ${down(last) ? 'bg-accent' : 'bg-fg'}`} style={{ top: `${(y(last.close) / H) * 100}%` }}>{num(last.close, 3)}</span>
          {showVolume && <span className="absolute bottom-0 left-0 pl-1.5">Vol</span>}
        </div>
      </div>

      <div className="relative mr-16 h-4 text-[11px] text-fg-muted" aria-hidden="true">
        {times.map((i) => <span key={i} className="absolute top-0" style={{ left: `max(0px, calc(${((x(i) / W) * 100).toFixed(2)}% - 24px))` }}>{timeLabel(candles[i].time)}</span>)}
      </div>
    </div>
  );
}
