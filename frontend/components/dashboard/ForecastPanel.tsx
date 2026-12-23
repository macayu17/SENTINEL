'use client';

import { Panel, Term } from '@/components/ui/primitives';
import { priceTicks } from '@/lib/candles';
import { dayLabel, int, minuteClock, num, pct } from '@/lib/format';
import { TERM_GLOSSARY } from '@/lib/glossary';
import type { NseForecast, Replay } from '@/types/market';

const W = 1000;
const H = 300;
/** Minutes across the chart, the last 15 of them still to come. Matches the backend's window. */
const SPAN = 90;

const dots = (points: Array<[number, number]>) => points.map(([x, y]) => `M${x.toFixed(1)} ${y.toFixed(1)}h.01`).join('');

/** The price line walking into a band that was drawn 15 minutes before it got there. */
function ForecastChart({ forecast }: { forecast: NseForecast }) {
  const { prices, band, minute, horizon_minutes: horizon } = forecast;
  const first = Math.max(0, minute + horizon + 1 - SPAN);
  const values = [...prices.map((p) => p[1]), ...band.flatMap(([, low, high]) => [low, high])];
  const pad = Math.max((Math.max(...values) - Math.min(...values)) * 0.08, 0.02);
  const lo = Math.min(...values) - pad;
  const hi = Math.max(...values) + pad;
  const x = (m: number) => ((m - first + 0.5) / SPAN) * W;
  const y = (price: number) => (1 - (price - lo) / (hi - lo)) * H;
  const at = (m: number, price: number) => `${x(m).toFixed(1)},${y(price).toFixed(1)}`;

  const ranges = new Map(band.map(([m, low, high]) => [m, [low, high]]));
  const missed = prices.filter(([m, price]) => {
    const range = ranges.get(m);
    return range && (price < range[0] || price > range[1]);
  });
  const area = (rows: NseForecast['band']) => [...rows.map(([m, low]) => at(m, low)), ...[...rows].reverse().map(([m, , high]) => at(m, high))].join(' ');
  const past = band.filter(([m]) => m <= minute);
  const ahead = band.filter(([m]) => m >= minute);
  const grid = priceTicks(lo, hi, 4);
  const times = Array.from({ length: SPAN }, (_, i) => first + i).filter((m) => m % 15 === 0);
  const last = prices.at(-1)!;

  return (
    <div className="flex min-w-0 flex-1 flex-col gap-2">
      <div className="flex min-h-[240px] min-w-0 flex-1 gap-2">
        <div className="relative min-w-0 flex-1">
          <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" className="absolute inset-0 size-full"
            aria-label={`Price to ${minuteClock(minute)} with the range the model expected ${horizon} minutes earlier, continued ${horizon} minutes ahead. ${missed.length} of the prices shown fell outside it.`}>
            {grid.values.map((price) => <line key={price} x1="0" x2={W} y1={y(price)} y2={y(price)} stroke="var(--line-soft)" vectorEffect="non-scaling-stroke" />)}
            {past.length > 1 && <polygon points={area(past)} fill="var(--fg-muted)" fillOpacity="0.16" />}
            {ahead.length > 1 && <polygon points={area(ahead)} fill="var(--accent)" fillOpacity="0.2" />}
            <line x1={x(minute)} x2={x(minute)} y1="0" y2={H} stroke="var(--line-dim)" strokeDasharray="2 3" vectorEffect="non-scaling-stroke" />
            <polyline points={prices.map(([m, price]) => at(m, price)).join(' ')} fill="none" stroke="var(--fg)" strokeWidth="1.6" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
            <path d={dots(missed.map(([m, price]) => [x(m), y(price)]))} stroke="var(--accent)" strokeWidth="5" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
          </svg>
        </div>
        <div className="relative w-16 flex-none text-[11px] text-fg-muted" aria-hidden="true">
          {grid.values.filter((price) => Math.abs(y(price) - y(last[1])) > 22).map((price) => (
            <span key={price} className="absolute left-0 -translate-y-1/2 pl-1.5" style={{ top: `${(y(price) / H) * 100}%` }}>{num(price, grid.digits)}</span>
          ))}
          <span className="absolute left-0 -translate-y-1/2 rounded-[4px] bg-fg px-1.5 py-px font-semibold text-ink" style={{ top: `${(y(last[1]) / H) * 100}%` }}>{num(last[1], 2)}</span>
        </div>
      </div>
      <div className="relative mr-[72px] h-4 text-[11px] text-fg-muted" aria-hidden="true">
        {times.map((m) => <span key={m} className="absolute top-0 -translate-x-1/2" style={{ left: `clamp(16px, ${(x(m) / W) * 100}%, calc(100% - 16px))` }}>{minuteClock(m)}</span>)}
      </div>
      <p className="m-0 flex flex-wrap gap-x-4 gap-y-1 text-xs text-fg-muted">
        <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-4 rounded-sm bg-accent opacity-40" />Range expected next</span>
        <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-4 rounded-sm bg-fg-muted opacity-30" />Range given {horizon} minutes before</span>
        <span className="inline-flex items-center gap-1.5"><span className="size-1.5 rounded-full bg-accent" />Price landed outside it</span>
      </p>
    </div>
  );
}

function Row({ label, value }: { label: React.ReactNode; value: string }) {
  return <div className="flex items-baseline justify-between gap-3 text-[13px]"><dt className="text-fg-muted">{label}</dt><dd className="m-0 text-right font-semibold">{value}</dd></div>;
}

export default function ForecastPanel({ forecast, replay }: { forecast: NseForecast; replay: Replay }) {
  const { score, horizon_minutes: horizon } = forecast;
  const live = forecast.status === 'live';
  const others = score.ranges - score.raised;
  return (
    <Panel title="NSE forecast" caption={`${replay.symbol}, ${dayLabel(replay.date)} · trained model · next ${horizon} minutes`}>
      <div className="flex flex-wrap items-stretch gap-x-6 gap-y-4">
        <div className="flex min-w-0 flex-[999_1_560px]"><ForecastChart forecast={forecast} /></div>
        <div className="flex min-w-0 flex-[1_1_300px] flex-col gap-3.5">
          {live ? (
            <div className="flex flex-col gap-1">
              <Term label={`Chance of a sharp move by ${minuteClock(forecast.minute + horizon)}`} title="Chance of a sharp move" info={TERM_GLOSSARY['Sharp move']} className="text-xs text-fg-muted" />
              <div className="flex items-end justify-between gap-3">
                <span className="font-display text-5xl font-semibold leading-none tracking-[-0.02em]">{pct(forecast.move_probability, 1)}</span>
                <span className={`rounded-md px-2.5 py-1 text-[13px] font-semibold ${forecast.raised ? 'bg-accent-chip text-accent' : 'bg-ink-3 text-fg-muted'}`}>{forecast.raised ? 'Raised' : 'Not raised'}</span>
              </div>
              <span className="text-xs text-fg-muted">Usually {pct(forecast.usual_probability, 1)}. Sharp means 0.5% or more, up or down.</span>
            </div>
          ) : (
            <p role="status" className="m-0 text-[13px] text-fg-muted">
              {forecast.status === 'collecting'
                ? `The model needs half an hour of prices first. Its first forecast comes at 09:45, in ${forecast.starts_in} minute${forecast.starts_in === 1 ? '' : 's'}.`
                : 'Forecasting has ended for the day. The last one was made at 14:59.'}
            </p>
          )}
          <dl className="m-0 flex flex-col gap-2 border-t border-line pt-3">
            {live && <Row label={<Term label={`Expected range at ${minuteClock(forecast.minute + horizon)}`} title="Expected range" info={TERM_GLOSSARY['Expected range']} />} value={`${num(forecast.low)} to ${num(forecast.high)}`} />}
            <Row label={<Term label="Range held so far" title="Range held" info={TERM_GLOSSARY['Range held']} />} value={score.ranges ? `${pct(score.inside / score.ranges)} of ${int(score.ranges)}` : 'none due yet'} />
          </dl>
          <dl className="m-0 flex flex-col gap-2 border-t border-line pt-3">
            <Row label="Sharp moves after raised readings" value={score.raised ? `${int(score.raised_sharp)} of ${int(score.raised)}` : 'none raised'} />
            <Row label="Sharp moves after the others" value={others ? `${int(score.sharp_moves - score.raised_sharp)} of ${int(others)}` : '—'} />
          </dl>
          <p className="m-0 text-xs text-fg-muted">The model never sees prices after the dotted line. It does not say which way the price will go: in testing that was close to a coin flip.</p>
        </div>
      </div>
    </Panel>
  );
}
