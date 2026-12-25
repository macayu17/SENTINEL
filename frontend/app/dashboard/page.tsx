'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useMemo, useRef, useState } from 'react';
import ActivityPanel, { TradersPanel } from '@/components/dashboard/ActivityPanel';
import ForecastPanel from '@/components/dashboard/ForecastPanel';
import FlowPanel from '@/components/dashboard/FlowPanel';
import OrderBookPanel from '@/components/dashboard/OrderBookPanel';
import StressPanel from '@/components/dashboard/StressPanel';
import AppHeader from '@/components/ui/AppHeader';
import CandleChart from '@/components/ui/CandleChart';
import { EmptyState, Panel, Segmented, Stat, StatGrid, StatusDot } from '@/components/ui/primitives';
import { TERM_GLOSSARY } from '@/lib/glossary';
import { api } from '@/lib/api-client';
import { estimatedVwap, flowBuckets, tapeCandles, tapeMedians, useSessionTape, warningWindows } from '@/lib/dashboard-data';
import { TICK, bookStats, bps, dayLabel, humanize, int, num, pct, sessionClock, signed } from '@/lib/format';
import { loadRunMeta, type RunMeta } from '@/lib/run-meta';
import { SCENARIO_STORY, marketStory, steadyStory, type ShownStory, type StoryTone } from '@/lib/story';
import { useMarketWebSocket } from '@/lib/websocket';
import { useMarketStore } from '@/store/market-store';

type Interval = '1' | '5' | '60';
const INTERVALS: Array<{ value: Interval; label: string }> = [
  { value: '1', label: '1s' },
  { value: '5', label: '5s' },
  { value: '60', label: '1m' },
];
/** On a replayed day every step is one real minute. */
const REPLAY_INTERVALS: typeof INTERVALS = [
  { value: '1', label: '1m' },
  { value: '5', label: '5m' },
  { value: '60', label: '1h' },
];

type View = 'simple' | 'detailed';
const VIEWS: Array<{ value: View; label: string }> = [
  { value: 'simple', label: 'Simple' },
  { value: 'detailed', label: 'Detailed' },
];
const VIEW_KEY = 'sentinel-view';

const TONE: Record<StoryTone, { box: string; dot: string }> = {
  learning: { box: 'border-line bg-ink-2', dot: 'var(--line-dim)' },
  calm: { box: 'border-line bg-ink-2', dot: 'var(--live)' },
  watch: { box: 'border-line bg-ink-2', dot: 'var(--caution)' },
  danger: { box: 'border-alert-line bg-alert-bg', dot: 'var(--accent)' },
};

function downloadJson(payload: unknown, name: string) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' }));
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = name;
  anchor.click();
  URL.revokeObjectURL(url);
}

export default function DashboardPage() {
  const router = useRouter();
  const { connect } = useMarketWebSocket();
  const data = useMarketStore((s) => s.marketData);
  const connected = useMarketStore((s) => s.connected);
  const running = useMarketStore((s) => s.simulationRunning);
  const resetSimulationData = useMarketStore((s) => s.resetSimulationData);
  const setSimulationRunning = useMarketStore((s) => s.setSimulationRunning);
  const tape = useSessionTape();
  const [candleInterval, setCandleInterval] = useState<Interval>('5');
  const [meta, setMeta] = useState<RunMeta | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [view, setView] = useState<View>('simple');
  const shownStory = useRef<ShownStory | null>(null);

  useEffect(() => {
    setMeta(loadRunMeta());
    if (localStorage.getItem(VIEW_KEY) === 'detailed') setView('detailed');
    let cancelled = false;
    api.health()
      .then((health) => {
        if (cancelled) return;
        setSimulationRunning(health.simulation_active);
        if (!health.simulation_active) resetSimulationData();
      })
      .catch(() => undefined); // the socket state still drives the screen
    return () => { cancelled = true; };
  }, [resetSimulationData, setSimulationRunning]);

  // The feed just goes quiet when a run reaches its close, so ask the backend whether it is over.
  useEffect(() => {
    if (!running || !connected) return;
    const timer = setInterval(() => {
      api.health().then((health) => setSimulationRunning(health.simulation_active)).catch(() => undefined);
    }, 3000);
    return () => clearInterval(timer);
  }, [data, running, connected, setSimulationRunning]);

  const book = bookStats(data?.order_book);
  const medians = useMemo(() => tapeMedians(tape), [tape]);
  const vwap = useMemo(() => estimatedVwap(tape), [tape]);
  const candles = useMemo(() => tapeCandles(tape, Number(candleInterval)), [tape, candleInterval]);
  const warnings = useMemo(() => warningWindows(tape), [tape]);
  const shade = useMemo(() => warnings.map(([a, b]) => [a * 1000, b * 1000] as [number, number]), [warnings]);
  const buckets = useMemo(() => flowBuckets(tape), [tape]);
  const spreadBps = bps(data?.spread, data?.price);
  const change = data && tape[0] ? data.price / tape[0].price - 1 : null;
  const spreadRatio = spreadBps != null && medians.spreadBps ? spreadBps / medians.spreadBps : null;
  const bidShare = medians.bidDepth ? book.bidDepth / medians.bidDepth : null;
  const askShare = medians.askDepth ? book.askDepth / medians.askDepth : null;
  const prediction = data?.liquidity_prediction;
  const detection = data?.large_order_detection;
  const live = connected && running;
  const paused = running && Boolean(data?.paused);
  const simple = view === 'simple';
  const replay = data?.replay;
  const clock = (seconds: number) => sessionClock(seconds, false, Boolean(replay));
  const intervals = replay ? REPLAY_INTERVALS : INTERVALS;
  const finished = Boolean(data) && !running;
  const lastWarning = warnings.at(-1);
  // Date.now in render is safe here: every render is driven by a new market update.
  shownStory.current = data
    ? steadyStory(shownStory.current, marketStory(data, { spreadRatio, lastWarning: lastWarning ? clock(lastWarning[0]) : null }), Date.now())
    : null;
  const story = shownStory.current?.story;
  const scenarioStory = SCENARIO_STORY[data?.scenario.name ?? ''];
  const depth = book.bidDepth + book.askDepth;
  const depthShare = medians.bidDepth && medians.askDepth ? depth / (medians.bidDepth + medians.askDepth) : null;

  const pickView = (next: View) => {
    setView(next);
    localStorage.setItem(VIEW_KEY, next);
  };

  const togglePause = async () => {
    try {
      await api.setPaused(!paused);
      setMessage('');
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Pause failed.');
    }
  };

  const stop = async () => {
    setBusy(true);
    try {
      await api.stopSimulation();
      resetSimulationData();
      setSimulationRunning(false);
      router.push('/dashboard/session-report');
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Stop failed.');
      setBusy(false);
    }
  };

  const exportRun = async () => {
    try {
      downloadJson(await api.exportSimulation(), `sentinel-run-${meta?.seed ?? 'unseeded'}.json`);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Export failed.');
    }
  };

  const headerFacts = [
    { k: 'Replaying', v: replay ? `${replay.symbol}, ${dayLabel(replay.date)}` : undefined },
    { k: 'Time', v: data ? clock(data.timestamp) : undefined },
    { k: 'Step', v: data && !simple ? int(data.step) : undefined },
    { k: 'Phase', v: !simple && data?.session_phase && humanize(data.session_phase.toLowerCase()) },
    { k: 'Scenario', v: humanize(data?.scenario.name ?? meta?.scenario ?? '') },
    { k: 'Population', v: meta ? `${humanize(meta.preset)}, ${meta.agents} agents` : undefined },
    { k: 'Latency', v: !simple && humanize(data?.latency_mode?.toLowerCase() ?? meta?.latency ?? '') },
    { k: 'Seed', v: simple ? undefined : meta?.seed },
  ].filter((fact) => fact.v || fact.v === 0);

  return (
    <div className="min-h-screen bg-ink text-fg [font-variant-numeric:tabular-nums]">
      <AppHeader
        wide
        context={<StatusDot live={live && !paused} label={!connected ? 'Offline' : paused ? 'Paused' : running ? 'Live' : finished ? 'Finished' : 'Idle'} />}
        actions={<>
          {(running || finished) && <Segmented label="Level of detail" role="tab" options={VIEWS} value={view} onChange={pickView} />}
          {!connected && <button type="button" className="btn" onClick={connect}>Reconnect</button>}
          {(running || finished) && <Link href="/start" className="btn">New session</Link>}
          {running && !simple && <button type="button" className="btn" onClick={exportRun}>Export JSON</button>}
          {running && <button type="button" className="btn min-w-[92px]" onClick={togglePause} disabled={!connected}>{paused ? 'Resume' : 'Pause'}</button>}
          {finished && <Link href="/dashboard/session-report" className="btn btn-light">View report</Link>}
          {running && <button type="button" className="btn btn-light" onClick={stop} disabled={busy}>{busy ? 'Saving report…' : 'Stop and save report'}</button>}
        </>}
      >
        {(running || finished) && headerFacts.length ? (
          <dl className="m-0 flex gap-x-6 overflow-x-auto [scrollbar-width:none] whitespace-nowrap border-t border-line px-4 py-2 text-[13px] sm:px-6">
            {headerFacts.map((fact) => (
              <div key={fact.k} className="flex gap-1.5"><dt className="text-fg-muted">{fact.k}</dt><dd className="m-0 font-semibold">{fact.v}</dd></div>
            ))}
          </dl>
        ) : null}
      </AppHeader>

      <main className="flex flex-col gap-3 px-4 pb-10 pt-4 sm:px-6">
        {message && <p role="status" className="m-0 rounded-[10px] bg-ink-2 px-4 py-2 text-[13px] text-alert-fg">{message}</p>}

        {!data && !running && (
          <section className="mx-auto flex max-w-xl flex-col items-start gap-4 py-[clamp(48px,14vh,140px)]">
            <h1 className="m-0 font-display text-3xl font-semibold tracking-[-0.02em]">{connected ? 'No session running' : 'Simulator offline'}</h1>
            <p className="m-0 text-[15px] text-fg-muted">
              {connected
                ? 'Configure an agent population and a scenario to start streaming candles, the order book and liquidity signals.'
                : 'The dashboard reconnects to the simulator WebSocket automatically. Start the backend, then reconnect.'}
            </p>
            <Link href="/start" className="btn btn-accent">Set up a market</Link>
          </section>
        )}

        {(data || running) && <>
        {story && (
          <section aria-label="What is happening" className={`flex flex-wrap items-center justify-between gap-x-8 gap-y-2 rounded-panel border border-solid px-[18px] py-4 transition-colors duration-200 ${TONE[story.tone].box}`}>
            <div className="flex min-w-0 flex-[999_1_480px] items-start gap-3.5">
              <span aria-hidden="true" className="mt-[9px] size-3 flex-none rounded-full" style={{ background: TONE[story.tone].dot }} />
              <div className="min-w-0">
                <p role="status" className={`m-0 font-display text-2xl font-semibold leading-tight tracking-[-0.01em] ${story.tone === 'danger' ? 'text-accent' : ''}`}>{story.title}</p>
                <p className="m-0 mt-1 text-[15px] text-fg-2">{story.detail}</p>
              </div>
            </div>
            {scenarioStory && !replay && (
              <p className="m-0 max-w-[46ch] flex-[1_1_300px] text-[13px] text-fg-muted"><span className="font-semibold text-fg">What to watch for: </span>{scenarioStory.watch}</p>
            )}
          </section>
        )}

        {simple ? (
          <StatGrid label="Market summary" columns="grid-cols-2 lg:grid-cols-4">
            <Stat label="Price" info={TERM_GLOSSARY['Mid price']} value={num(data?.price, 2)} note={change == null ? undefined : `${signed(change * 100, 2, '%')} since the start`} />
            <Stat label="Gap between buyers and sellers" info={TERM_GLOSSARY['Spread']} value={data && data.spread > 0 ? `${replay ? '₹' : '$'}${num(data.spread, 2)}` : '—'} note={spreadRatio == null ? undefined : spreadRatio > 1.5 ? `${num(spreadRatio, 1)}× the usual gap` : 'about the usual gap'} alert={(spreadRatio ?? 0) > 1.5} />
            <Stat label="Shares waiting to trade" info="All the shares waiting to be bought or sold at the ten best prices on each side. When this drops, the market is running out of liquidity." value={int(data ? depth : null)} note={depthShare == null ? undefined : `${pct(depthShare)} of the usual amount`} alert={(depthShare ?? 1) < 0.6} />
            <Stat label="Trades so far" info={TERM_GLOSSARY.Fills} value={int(data?.order_flow?.fills)} note={data?.order_flow ? `from ${int(data.order_flow.submitted)} orders` : undefined} />
          </StatGrid>
        ) : (
          <StatGrid label="Market summary" columns="grid-cols-2 sm:grid-cols-4 xl:grid-cols-8">
            <Stat label="Mid price" info={TERM_GLOSSARY['Mid price']} value={num(data?.price, 3)} note={change == null ? 'session' : `${signed(change * 100, 2, '%')} · session`} alert={(change ?? 0) < 0} />
            <Stat label="Spread" info={TERM_GLOSSARY['Spread']} value={spreadBps == null ? '—' : `${num(spreadBps, 1)} bps`} note={data ? spreadBps == null ? (data.session_phase === 'PREOPEN' ? 'before the open' : 'one side is empty') : `${int(data.spread / TICK)} tick${Math.round(data.spread / TICK) === 1 ? '' : 's'}${spreadRatio ? ` · ${num(spreadRatio, 1)}× median` : ''}` : undefined} alert={(spreadRatio ?? 0) > 1.5} />
            <Stat label="Bid depth" info={TERM_GLOSSARY['Bid depth']} value={int(data ? book.bidDepth : null)} note={bidShare != null ? `${pct(bidShare)} of median` : undefined} alert={(bidShare ?? 1) < 0.6} />
            <Stat label="Ask depth" info={TERM_GLOSSARY['Ask depth']} value={int(data ? book.askDepth : null)} note={askShare != null ? `${pct(askShare)} of median` : undefined} alert={(askShare ?? 1) < 0.6} />
            <Stat label="Imbalance" info={TERM_GLOSSARY['Imbalance']} value={data ? signed(book.imbalance) : '—'} note={data ? (book.imbalance < -0.2 ? 'sell-heavy book' : book.imbalance > 0.2 ? 'buy-heavy book' : 'balanced book') : undefined} alert={Math.abs(book.imbalance) > 0.2} />
            <Stat label="Volatility" info={TERM_GLOSSARY['Volatility']} value={data?.volatility ? `${num(data.volatility * 100, 1)}%` : '—'} note={replay ? 'this session, annualized' : 'last 5 min, annualized'} />
            <Stat label="VWAP" info={TERM_GLOSSARY['VWAP']} value={num(vwap, 3)} note="session · estimated" />
            <Stat label="Match rate" info={TERM_GLOSSARY['Match rate']} value={data?.order_flow ? `${num(data.order_flow.match_rate, 0)}%` : '—'} note={data?.order_flow ? `${int(data.order_flow.fills)} fills` : undefined} />
          </StatGrid>
        )}

        {data?.nse_forecast && replay && <ForecastPanel forecast={data.nse_forecast} replay={replay} />}

        <div className="flex flex-wrap items-stretch gap-3">
          <Panel
            title={simple ? 'Price' : 'Mid price'}
            caption={shade.length ? 'shaded where SENTINEL raised a warning' : undefined}
            actions={<Segmented label="Candle interval" role="tab" size="sm" options={intervals} value={candleInterval} onChange={setCandleInterval} />}
            className="flex-[999_1_640px]"
          >
            {candles.length ? (
              <CandleChart
                candles={candles}
                shade={shade}
                slots={40}
                height={360}
                showVwap
                timeLabel={(ms) => clock(ms / 1000)}
                label={`Mid-price candles at ${intervals.find((i) => i.value === candleInterval)?.label} with estimated volume and VWAP; shaded spans mark liquidity warnings`}
              />
            ) : <EmptyState>Candles appear with the first market updates.</EmptyState>}
          </Panel>
          <StressPanel prediction={prediction} detection={detection} replay={Boolean(replay)} simple={simple} />
        </div>

        <div className="flex flex-wrap items-stretch gap-3">
          <OrderBookPanel book={data?.order_book} mid={data?.price} spread={data?.spread} flagged={detection} />
          {simple ? <TradersPanel data={data} /> : <FlowPanel data={data} buckets={buckets} />}
        </div>

        {!simple && <ActivityPanel data={data} />}
        </>}
      </main>
    </div>
  );
}
