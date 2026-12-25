'use client';

import { useEffect, useState } from 'react';
import StressMeter from '@/components/ui/StressMeter';
import { EmptyState, Facts, Meter, Panel, Term } from '@/components/ui/primitives';
import { humanize, int, num, pct } from '@/lib/format';
import { FEATURE_GLOSSARY, TERM_GLOSSARY } from '@/lib/glossary';
import type { LargeOrderDetection, LiquidityPrediction } from '@/types/market';

/** Is this feature reading in the direction that means trouble? Each feature knows its own direction. */
function alarming(key: string, value: number): boolean {
  return FEATURE_GLOSSARY[key]?.alarm?.(value) ?? false;
}

const fact = (label: string) => TERM_GLOSSARY[label];

/** A flagged level often lasts a single tick; keep the last one readable for this long after it goes. */
const HOLD_MS = 10_000;

/** Shown first; the rest sit behind "show all" so the panel stays readable at a glance. */
/** The four a first-time viewer needs. */
const SIMPLE = ['spread_ratio', 'bid_depth_ratio', 'ask_depth_ratio', 'vol_ratio'];
const HEADLINE = ['spread_ratio', 'depth_ratio', 'bid_depth_ratio', 'ask_depth_ratio', 'depth_change_5s', 'imbalance', 'vol_ratio', 'flow_pressure'];

/** Readings measured against their own normal: 1.00 sits at the middle of the bar. */
const isRatio = (key: string) => /ratio|_change_|baseline_vs/.test(key);

export default function StressPanel({ prediction, detection, replay = false, simple = false }: {
  prediction: LiquidityPrediction | null | undefined;
  detection: LargeOrderDetection | null | undefined;
  /** A replayed step is a minute of the day, but the agents still act once per step. */
  replay?: boolean;
  /** Only the score and the readings that explain it. */
  simple?: boolean;
}) {
  const [held, setHeld] = useState<LargeOrderDetection | null>(null);
  useEffect(() => {
    if (detection) { setHeld(detection); return; }
    const timer = setTimeout(() => setHeld(null), HOLD_MS);
    return () => clearTimeout(timer);
  }, [detection]);
  const shown = detection ?? held;
  const [showAll, setShowAll] = useState(false);
  const features = Object.entries(prediction?.features ?? {});
  const headline = features.filter(([key]) => (simple ? SIMPLE : HEADLINE).includes(key));
  const collapsible = headline.length > 0 && headline.length < features.length;
  const listed = collapsible && (simple || !showAll) ? headline : features;
  const hiddenAlarms = features.filter(([key, value]) => !HEADLINE.includes(key) && alarming(key, value)).length;
  return (
    <Panel title="Liquidity stress" caption={prediction && (prediction.method === 'calibrating' ? 'learning what is normal' : `${prediction.horizon_seconds ? `next ${prediction.horizon_seconds} ${replay ? 'steps' : 's'}` : 'right now'} · ${prediction.method.endsWith('_model') ? 'trained model' : 'rule-based'}`)} className="flex-[1_1_340px] !gap-3.5">
      {!prediction ? <EmptyState>Waiting for the first detector reading.</EmptyState> : (
        <>
          <StressMeter stress={prediction.stress_score} level={prediction.warning_level} health={prediction.health_score} />
          <div className="flex flex-col gap-2 border-t border-line pt-3">
            <Term
              label={simple ? 'Compared with normal (1.00)' : 'What the model reads'}
              title="What the model is reading"
              info="Each line is one number the model reads every second. Most are the current value divided by its own recent normal, so 1.00, the notch in the bar, means normal. Orange means that reading points towards stress."
              className="text-xs text-fg-muted"
            />
            {!features.length && <p className="m-0 text-[13px] text-fg-muted">Starts when trading opens.</p>}
            <div className={`flex flex-col gap-2 ${showAll && !simple ? 'max-h-[218px] overflow-y-auto pr-2' : ''}`}>
              {listed.map(([key, value]) => (
                <div key={key} className="grid grid-cols-[minmax(0,176px)_1fr_48px] items-center gap-2.5 text-[13px]">
                  <Term label={FEATURE_GLOSSARY[key]?.name ?? humanize(key)} title={FEATURE_GLOSSARY[key]?.name} info={FEATURE_GLOSSARY[key]?.info} className="text-fg-2" />
                  <Meter value={isRatio(key) ? value / 2 : Math.abs(value)} mark={isRatio(key) ? 0.5 : undefined} color={alarming(key, value) ? 'var(--accent)' : 'var(--fg-2)'} />
                  <span className={`text-right font-semibold ${alarming(key, value) ? 'text-accent' : ''}`}>{Math.abs(value) >= 100 ? int(value) : num(value)}</span>
                </div>
              ))}
            </div>
            {collapsible && !simple && (
              <button type="button" aria-expanded={showAll} onClick={() => setShowAll(!showAll)} className="btn mt-1 min-h-[34px] text-[13px]">
                {showAll ? 'Show fewer inputs' : `Show all ${features.length} inputs`}
                {!showAll && hiddenAlarms > 0 && <span className="text-accent">{hiddenAlarms} flagged</span>}
              </button>
            )}
          </div>
        </>
      )}
      {simple && prediction && (
        <p className="m-0 border-t border-line pt-3 text-[13px] text-fg-muted">
          <span className="font-semibold text-fg">How to read this: </span>
          0 is calm and 1 is a crisis. SENTINEL checks the market every {replay ? 'step' : 'second'} and raises a warning at 0.40.
        </p>
      )}
      {!simple && <div className="flex flex-col gap-1.5 border-t border-line pt-3">
        <div className="flex items-baseline justify-between gap-2">
          <Term label="Large order detection" title="Large order detection" info="Flags a single price level in the visible book that is far bigger than the others: often a big institution parking an order, or a spoofer showing size it does not mean to trade." className="text-[13px] font-semibold" />
          <span className="text-xs text-fg-muted">{detection ? 'in the book now' : shown ? 'gone, last seen' : 'none'}</span>
        </div>
        <div className="min-h-[88px]">{shown ? (
          <div className={detection ? '' : 'opacity-60'}><Facts items={[
            { label: 'Side · price', value: `${humanize(shown.side)} ${num(shown.price, 2)}`, accent: shown.side === 'sell', info: fact('Side · price') },
            { label: 'Est. size', value: int(shown.estimated_size), info: fact('Est. size') },
            { label: 'Size multiple', value: `${num(shown.size_multiple, 1)}× median`, info: fact('Size multiple') },
            { label: 'Depth share', value: `${pct(shown.depth_share)} of ${shown.side === 'sell' ? 'asks' : 'bids'}`, info: fact('Depth share') },
            { label: 'Confidence', value: num(shown.confidence), info: fact('Confidence') },
            { label: 'Pattern', value: humanize(shown.pattern), info: fact('Pattern') },
          ]} /></div>
        ) : <p className="m-0 text-[13px] text-fg-muted">No outsized visible level on either side.</p>}</div>
      </div>}
    </Panel>
  );
}
