'use client';

import { Panel, Term } from '@/components/ui/primitives';
import { int, num, signed } from '@/lib/format';
import { TERM_GLOSSARY } from '@/lib/glossary';
import type { MarketUpdate } from '@/types/market';

const compact = (locale: string, currency: string) => new Intl.NumberFormat(locale, { style: 'currency', currency, notation: 'compact', maximumFractionDigits: 2 });
const compactUsd = compact('en-US', 'USD');
const compactInr = compact('en-IN', 'INR');

/** Run counters, the 10 s aggressor split, signed flow buckets and the oracle reading. */
export default function FlowPanel({ data, buckets }: {
  data: MarketUpdate | null;
  buckets: Array<{ t: number; buy: number; sell: number }>;
}) {
  const flow = data?.order_flow;
  const replay = Boolean(data?.replay); // each step is a minute, so ten seconds of flow is ten minutes of the day
  const buy = flow?.buy_volume ?? 0;
  const sell = flow?.sell_volume ?? 0;
  const total = buy + sell;
  const peak = Math.max(1, ...buckets.flatMap((b) => [b.buy, b.sell]));
  const oracle = data?.oracle;
  const counters = [
    { label: 'Orders submitted', value: int(flow?.submitted) },
    { label: 'Fills', value: int(flow?.fills) },
    { label: 'Cancellations', value: int(flow?.cancelled) },
    { label: 'Match rate', value: flow ? `${num(flow.match_rate, 0)}%` : '—' },
    { label: 'Submitted notional', value: flow?.submitted_notional != null ? (replay ? compactInr : compactUsd).format(flow.submitted_notional) : '—' },
    { label: 'Activity', value: data ? `${num(data.activity_multiplier, 2)}×` : '—' },
  ];

  return (
    <Panel title="Order flow" caption="whole run" className="flex-[1_1_380px]">
      <dl className="m-0 grid grid-cols-2 gap-3 sm:grid-cols-3">
        {counters.map((item) => (
          <div key={item.label}>
            <dt className="text-[11px] text-fg-muted"><Term label={item.label} info={TERM_GLOSSARY[item.label]} /></dt>
            <dd className="m-0 mt-0.5 font-display text-xl font-semibold">{item.value}</dd>
          </div>
        ))}
      </dl>

      <div className="flex flex-col gap-1.5">
        <div className="flex justify-between text-xs text-fg-muted"><Term label={`Aggressive buying, last 10 ${replay ? 'min' : 's'}`} title="Aggressor volume" info={TERM_GLOSSARY['Aggressor volume']} /><span>Aggressive selling</span></div>
        <div className="flex h-2.5 gap-[3px] overflow-hidden rounded-[5px]" aria-hidden="true">
          {total ? <>
            <span className="rounded-[5px] bg-fg" style={{ width: `${(buy / total) * 100}%` }} />
            <span className="rounded-[5px] bg-accent" style={{ width: `${(sell / total) * 100}%` }} />
          </> : <span className="w-full rounded-[5px] bg-line" />}
        </div>
        <div className="flex justify-between text-[13px] font-semibold">
          <span>{int(buy)} · {total ? Math.round((buy / total) * 100) : 0}%</span>
          <span className="text-accent">{int(sell)} · {total ? Math.round((sell / total) * 100) : 0}%</span>
        </div>
      </div>

      <div className="flex flex-1 flex-col gap-1.5">
        <span className="text-xs text-fg-muted">{replay ? 'Last two hours' : 'Last two minutes'}, buying above the line and selling below</span>
        <div role="img" aria-label={`Aggressor buy and sell volume over the last ${buckets.length} five-second buckets`} className="relative grid min-h-[110px] flex-1 gap-0.5" style={{ gridTemplateColumns: `repeat(24, minmax(0, 1fr))` }}>
          <span className="absolute inset-x-0 top-1/2 h-px bg-line-strong" />
          {buckets.map((bucket) => (
            <div key={bucket.t} className="relative flex flex-col">
              <div className="flex flex-1 items-end"><div className="w-full rounded-t-sm bg-fg-2" style={{ height: `${(bucket.buy / peak) * 100}%` }} /></div>
              <div className="flex flex-1 items-start"><div className="w-full rounded-b-sm bg-accent" style={{ height: `${(bucket.sell / peak) * 100}%` }} /></div>
            </div>
          ))}
        </div>
      </div>

      <div className="grid grid-cols-3 gap-3 border-t border-line pt-2.5 text-[13px]">
        {oracle?.fundamental_value != null ? <>
          <div><Term label="Fundamental value" info={TERM_GLOSSARY['Fundamental value']} className="!flex text-[11px] text-fg-muted" /><span className="font-semibold">{num(oracle.fundamental_value, 3)}</span></div>
          <div><Term label="Mispricing" info={TERM_GLOSSARY.Mispricing} className="!flex text-[11px] text-fg-muted" /><span className="font-semibold">{signed((oracle.mispricing_pct ?? 0) * 100, 1, ' bps')}</span></div>
          <div><Term label="Oracle noise σ" info={TERM_GLOSSARY['Oracle noise σ']} className="!flex text-[11px] text-fg-muted" /><span className="font-semibold">{num(oracle.observation_noise, 3)}</span></div>
        </> : <p className="col-span-3 m-0 text-fg-muted">The fair-value oracle is off for this run.</p>}
      </div>
    </Panel>
  );
}
