'use client';

import Link from 'next/link';
import { useEffect, useMemo, useState } from 'react';
import AppHeader from '@/components/ui/AppHeader';
import CandleChart from '@/components/ui/CandleChart';
import { LEVEL_COLOR, bps, dayLabel, duration, groupByType, humanize, int, median, num, pct, sessionClock, signed } from '@/lib/format';
import { aggregateCandles } from '@/lib/candles';
import { api } from '@/lib/api-client';
import { loadRunMeta } from '@/lib/run-meta';
import type { SimulationReport } from '@/types/api';

const MAX_CANDLES = 120;
const MAX_LARGE_ROWS = 300;

const TERMS: Array<[string, string]> = [
  ['Spread (bps)', 'Best ask minus best bid, divided by the mid price, in basis points (1 bp = 0.01%).'],
  ['Visible depth', 'Total resting quantity on the book across the displayed levels.'],
  ['Imbalance', '(bid depth − ask depth) / (bid depth + ask depth). Negative means a sell-heavy book.'],
  ['Liquidity stress', 'Score from 0 to 1 from spread, depth, volatility and flow against their trailing baselines. Health is 1 − stress.'],
  ['Large order', 'A visible price level far larger than the median level, with its share of that side of the book.'],
  ['Match rate', 'Orders that traded at least once, as a share of orders submitted.'],
  ['VWAP', 'Volume-weighted average price of the recorded trades.'],
  ['Marked PnL', 'Realized PnL plus open positions valued at the final mid price.'],
];

function download(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = name;
  anchor.click();
  URL.revokeObjectURL(url);
}

const cell = (value: unknown) => (typeof value === 'number' ? value : Number(value));
const peakScore = (row: Record<string, unknown>) => cell(row.peak_score ?? row.stress_score);

function Card({ id, title, aside, children, className = '' }: { id: string; title: string; aside?: string; children: React.ReactNode; className?: string }) {
  return (
    <section aria-labelledby={id} className={`flex min-w-0 flex-col gap-2.5 rounded-panel bg-ink-2 px-[18px] py-4 ${className}`}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id={id} className="m-0 text-[15px] font-semibold">{title}</h2>
        {aside ? <span className="text-xs text-fg-muted">{aside}</span> : null}
      </div>
      {children}
    </section>
  );
}

function Pairs({ rows }: { rows: Array<[string, string]> }) {
  return (
    <dl className="m-0 grid grid-cols-[1fr_auto] gap-x-4 gap-y-2 text-[13px]">
      {rows.map(([label, value]) => (
        <div key={label} className="contents"><dt className="text-fg-muted">{label}</dt><dd className="m-0 text-right font-semibold">{value}</dd></div>
      ))}
    </dl>
  );
}

export default function SessionReportPage() {
  const [report, setReport] = useState<SimulationReport | null>(null);
  const [error, setError] = useState('');
  const [pdfBusy, setPdfBusy] = useState(false);

  useEffect(() => {
    api.getSimulationReport().then(setReport).catch((caught: Error) => setError(caught.message));
  }, []);

  const derived = useMemo(() => {
    if (!report) return null;
    const path = report.price_path;
    const span = Math.max(1, path.at(-1)?.timestamp ?? 1);
    const interval = Math.max(5, Math.ceil(span / MAX_CANDLES / 5) * 5);
    const candles = aggregateCandles(path.map((p) => ({ receivedAt: p.timestamp * 1000, price: p.price })), interval * 1000);
    const spreadBps = path.map((p) => bps(p.spread, p.price) ?? 0);
    const opened = Math.max(0, path.findIndex((p) => p.spread > 0)); // before the open orders pile up and there is no spread
    const trades = report.order_flow.trades;
    const tradedVolume = trades.reduce((total, t) => total + t.quantity, 0);
    const vwap = tradedVolume ? trades.reduce((total, t) => total + t.price * t.quantity, 0) / tradedVolume : null;
    const stressRows = report.warning_timeline.filter((w) => w.detector === 'liquidity_stress');
    const peak = stressRows.reduce<(typeof stressRows)[number] | null>((best, row) => (!best || peakScore(row) > peakScore(best) ? row : best), null);
    const warnWindows: Array<[number, number]> = [];
    stressRows.forEach((row) => {
      if (row.warning_level !== 'warning' && row.warning_level !== 'critical') return;
      warnWindows.push([cell(row.timestamp) * 1000, cell(row.until ?? row.timestamp) * 1000]);
    });
    return {
      path, interval, candles, spreadBps, tradedVolume, vwap, peak, warnWindows,
      medianSpread: median(spreadBps.filter((value) => value > 0)),
      medianDepth: median(path.slice(opened).map((p) => p.depth)),
      maxSpreadIndex: spreadBps.reduce((best, v, i) => (v > spreadBps[best] ? i : best), 0),
      minDepthIndex: path.reduce((best, p, i) => (i > opened && p.depth < path[best].depth ? i : best), opened),
      groups: groupByType(report.agent_metrics),
    };
  }, [report]);

  const downloadPdf = async () => {
    setPdfBusy(true);
    try {
      download(await api.downloadSimulationReportPdf(), `sentinel-session-${report?.run_config.seed ?? 'unseeded'}.pdf`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'PDF download failed.');
    } finally {
      setPdfBusy(false);
    }
  };

  const header = (
    <AppHeader
      context={<Link href="/dashboard" className="inline-flex min-h-10 items-center text-fg-muted no-underline">← Dashboard</Link>}
      actions={report ? <>
        <button type="button" className="btn" onClick={() => download(new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' }), `sentinel-session-${report.run_config.seed ?? 'unseeded'}.json`)}>Download JSON</button>
        <button type="button" className="btn btn-light" onClick={downloadPdf} disabled={pdfBusy}>{pdfBusy ? 'Preparing PDF…' : 'Download PDF'}</button>
      </> : null}
    />
  );

  if (!report || !derived) {
    return (
      <div className="min-h-screen bg-ink text-fg">
        {header}
        <main className="mx-auto max-w-[1200px] px-4 py-16 sm:px-6">
          {error ? (
            <div className="flex max-w-xl flex-col items-start gap-3 rounded-panel bg-ink-2 p-6">
              <h1 className="m-0 font-display text-2xl font-semibold">No session report yet.</h1>
              <p className="m-0 text-fg-muted">Stop a running session, or let one reach the close, to freeze its report here.</p>
              <Link href="/dashboard" className="btn">Back to the dashboard</Link>
            </div>
          ) : <p role="status" className="m-0 text-fg-muted">Assembling the session record…</p>}
        </main>
      </div>
    );
  }

  const { run_config: run, order_flow: flow } = report;
  // The backend stores 'custom' as the preset; recover the launched preset when this is that run.
  const launched = loadRunMeta();
  const preset = run.preset === 'custom' && launched && launched.seed === run.seed ? launched.preset : run.preset;
  const { path, peak } = derived;
  const { replay } = run;
  const forecast = report.nse_forecast;
  const clock = (seconds: unknown) => sessionClock(seconds, false, Boolean(replay));
  const peakTime = (row: Record<string, unknown>) => clock(cell(row.peak_time ?? row.timestamp));
  const candleName = `${derived.interval}-${replay ? 'minute' : 'second'} candles`;
  const elapsed = replay ? `${int(run.elapsed_seconds)} minutes` : duration(run.elapsed_seconds);
  const open = path[0]?.price ?? run.initial_price;
  const close = path.at(-1)?.price ?? open;
  const change = open ? close / open - 1 : 0;
  const maxSpread = derived.spreadBps[derived.maxSpreadIndex] ?? 0;
  const minDepth = path[derived.minDepthIndex]?.depth ?? 0;
  const maxPnl = Math.max(1, ...derived.groups.map((g) => Math.abs(g.total)));
  const stressChanges = report.warning_timeline.filter((w) => w.detector === 'liquidity_stress');
  const largeFlags = report.warning_timeline.filter((w) => w.detector === 'visible_liquidity');

  const summary = [
    `The price moved ${signed(change * 100, 2, '%')} from ${num(open, 3)} to ${num(close, 3)} over ${elapsed} of ${replay ? 'replayed' : 'simulated'} trading.`,
    peak
      ? `Liquidity stress peaked at ${num(peakScore(peak))} out of 1.00 (${String(peak.warning_level)}) at ${peakTime(peak)}.`
      : 'SENTINEL raised no liquidity warning: the market stayed safe throughout.',
    `At its widest, the gap between buyers and sellers was ${num(maxSpread, 1)} bps${derived.medianSpread ? ` (${num(maxSpread / derived.medianSpread, 1)}× the usual gap)` : ''} at ${clock(path[derived.maxSpreadIndex]?.timestamp)}, and at the thinnest moment ${int(minDepth)} shares were waiting${derived.medianDepth ? ` (${pct(minDepth / derived.medianDepth)} of the usual amount)` : ''}.`,
    largeFlags.length ? `${largeFlags.length} unusually large order${largeFlags.length === 1 ? ' was' : 's were'} flagged.` : '',
    `The bots made ${int(flow.summary.fills)} trades from ${int(flow.summary.submitted)} orders.`,
  ].filter(Boolean).join(' ');

  return (
    <div className="min-h-screen bg-ink text-fg [font-variant-numeric:tabular-nums]">
      <div className="no-print">{header}</div>
      <main className="mx-auto flex max-w-[1200px] flex-col gap-3.5 px-4 pb-16 pt-7 sm:px-6">
        <section className="flex flex-col gap-1 pb-1.5">
          <h1 className="m-0 font-display text-[36px] font-semibold leading-tight tracking-[-0.02em]">{humanize(run.scenario)}, {humanize(preset).toLowerCase()} population</h1>
          <p className="m-0 text-[15px] text-fg-muted">{replay ? `Session report from a replay of ${replay.symbol} on ${dayLabel(replay.date)}` : `Session report from a simulated ${run.venue} venue`}</p>
        </section>

        <section aria-label="Configuration" className="grid grid-cols-2 gap-px overflow-hidden rounded-panel bg-line sm:grid-cols-4 lg:grid-cols-7 [&>:last-child]:col-span-2 lg:[&>:last-child]:col-span-1">
          {[
            ['Scenario', humanize(run.scenario)],
            ['Population', `${humanize(preset)}, ${run.agent_count}`],
            ['Seed', run.seed == null ? 'Random' : String(run.seed)],
            ['Latency', humanize(run.latency_mode.toLowerCase())],
            ['Oracle', run.informed_access ? 'On' : 'Off'],
            ['Elapsed', elapsed],
            ['Generated', new Date(report.generated_at).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' })],
          ].map(([label, value]) => (
            <div key={label} className="min-w-0 bg-ink-2 px-3.5 py-3"><span className="block text-xs text-fg-muted">{label}</span><span className="block truncate font-semibold">{value}</span></div>
          ))}
        </section>

        <section aria-labelledby="summary" className="flex flex-col gap-2.5 rounded-panel bg-paper px-6 py-[22px] text-ink">
          <h2 id="summary" className="m-0 text-[15px] font-semibold">Summary</h2>
          <p className="m-0 max-w-[900px] text-base [text-wrap:pretty]">{summary}</p>
        </section>

        <section aria-label="Key measurements" className="grid grid-cols-2 gap-px overflow-hidden rounded-panel bg-line sm:grid-cols-3 lg:grid-cols-6">
          {[
            ['Close', num(close, 3), `from ${num(open, 3)} · ${signed(change * 100, 2, '%')}`],
            ['Peak stress', peak ? num(peakScore(peak)) : '—', peak ? `${String(peak.warning_level)}, ${peakTime(peak)}` : 'no warning raised'],
            ['Max spread', `${num(maxSpread, 1)} bps`, derived.medianSpread ? `${num(maxSpread / derived.medianSpread, 1)}× session median` : ''],
            ['Min visible depth', int(minDepth), derived.medianDepth ? `${pct(minDepth / derived.medianDepth)} of median` : ''],
            ['VWAP', num(derived.vwap, 3), `${int(derived.tradedVolume)} shares traded`],
            ['Volatility', report.validation_metrics.volatility_mean ? `${num(report.validation_metrics.volatility_mean * 100, 1)}%` : '—', 'whole session, annualized'],
          ].map(([label, value, note]) => (
            <div key={label} className="flex min-w-0 flex-col gap-0.5 bg-ink-2 px-4 py-3.5">
              <span className="text-xs text-fg-muted">{label}</span>
              <span className="truncate font-display text-2xl font-semibold">{value}</span>
              <span className="truncate text-xs text-fg-muted">{note}</span>
            </div>
          ))}
        </section>

        <Card id="tape" title="Price, spread and depth" aside={`${candleName} · shaded where stress reached warning`}>
          {derived.candles.length ? (
            <>
              <CandleChart candles={derived.candles} shade={derived.warnWindows} height={260} showVolume={false}
                timeLabel={(ms) => clock(ms / 1000)} label={`${candleName} for the whole run`} />
              <Sparkline label="Spread, bps" digits={1} points={path.map((p, i) => [p.timestamp, derived.spreadBps[i]])} span={derived.candles.length * derived.interval} color="var(--accent)" />
              <Sparkline label="Visible depth, shares" digits={0} points={path.map((p) => [p.timestamp, p.depth])} span={derived.candles.length * derived.interval} color="var(--fg-2)" />
            </>
          ) : <p className="m-0 text-fg-muted">No price observations were recorded.</p>}
        </Card>

        {forecast && (
          <Card id="forecast" title="NSE forecast" aside={`trained model · ${forecast.horizon_minutes} minutes ahead`}>
            <Pairs rows={[
              ['Price range held', forecast.ranges ? `${int(forecast.inside)} of ${int(forecast.ranges)} times (${pct(forecast.inside / forecast.ranges)}, aiming for 80%)` : 'no forecast came due'],
              ['Sharp moves after a raised reading', forecast.raised ? `${int(forecast.raised_sharp)} of ${int(forecast.raised)}` : 'no raised readings'],
              ['Sharp moves after the others', forecast.ranges > forecast.raised ? `${int(forecast.sharp_moves - forecast.raised_sharp)} of ${int(forecast.ranges - forecast.raised)}` : '—'],
            ]} />
            <p className="m-0 text-xs text-fg-muted">Each forecast was made before the prices it was scored on. One stock on one day is a small sample: in testing, 8 days in 10 landed between 70% and 89%.</p>
          </Card>
        )}

        <div className="flex flex-wrap items-stretch gap-3.5">
          <Card id="detectors" title="Warnings" aside="liquidity stress" className="flex-[1_1_520px]">
            {stressChanges.length ? <WarningTable rows={stressChanges} clock={clock} /> : <p className="m-0 text-[13px] text-fg-muted">No liquidity warning was raised during this run.</p>}
            {largeFlags.length > 0 && (
              <details className="border-t border-line pt-2.5">
                <summary className="cursor-pointer text-[13px] text-fg-muted hover:text-fg">{int(largeFlags.length)} unusually large order{largeFlags.length === 1 ? '' : 's'} flagged{largeFlags.length > MAX_LARGE_ROWS ? `, first ${MAX_LARGE_ROWS} listed` : ''}</summary>
                <WarningTable rows={largeFlags.slice(0, MAX_LARGE_ROWS)} clock={clock} />
              </details>
            )}
          </Card>
          <Card id="accounting" title="Orders and execution" className="flex-[1_1_380px]">
            <Pairs rows={[
              ['Orders submitted', int(flow.submitted_orders)],
              ['Fills', int(flow.summary.fills)],
              ['Cancel requests', int(flow.cancel_requests)],
              ['Accepted cancels', int(flow.accepted_cancels)],
              ['Expired / terminal cancels', int(flow.terminal_cancels)],
              ['Match rate', `${num(flow.summary.match_rate, 0)}%`],
              ['Traded volume', int(derived.tradedVolume)],
              ['Mean impact', `${num(report.validation_metrics.impact_bps_mean, 2)} bps`],
              ['Mean slippage', `${num(report.validation_metrics.slippage_bps_mean, 2)} bps`],
              ['Agents halted', int(derived.groups.reduce((total, g) => total + g.halted, 0))],
            ]} />
          </Card>
        </div>

        <section aria-labelledby="outcomes" className="overflow-hidden rounded-panel bg-ink-2">
          <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line px-[18px] py-3.5">
            <h2 id="outcomes" className="m-0 text-[15px] font-semibold">Who made money</h2>
            <span className="text-xs text-fg-muted">PnL marked to the final mid, {num(close, 3)}</span>
          </div>
          <div className="overflow-x-auto">
            <table className="data-table min-w-[780px]">
              <thead><tr><th scope="col">Agent type</th><th scope="col" className="num">Count</th><th scope="col" className="num">Trades</th><th scope="col" className="num">Net position</th><th scope="col" className="num">Halted</th><th scope="col" className="w-[200px]">PnL distribution</th><th scope="col" className="num">Total PnL</th></tr></thead>
              <tbody>
                {derived.groups.map((g) => (
                  <tr key={g.type}>
                    <td className="font-semibold">{humanize(g.type)}</td>
                    <td className="num text-fg-muted">{g.count}</td>
                    <td className="num">{int(g.trades)}</td>
                    <td className="num">{signed(g.position, 0)}</td>
                    <td className="num">{g.halted}</td>
                    <td>
                      <span className="grid h-2 grid-cols-2" aria-hidden="true">
                        <span className="flex justify-end border-r border-line-dim"><span className="h-2 rounded-l bg-accent" style={{ width: `${(Math.max(0, -g.total) / maxPnl) * 100}%` }} /></span>
                        <span className="flex"><span className="h-2 rounded-r bg-fg" style={{ width: `${(Math.max(0, g.total) / maxPnl) * 100}%` }} /></span>
                      </span>
                    </td>
                    <td className="num font-bold" style={{ color: g.total < 0 ? 'var(--accent)' : 'var(--fg)' }}>{signed(g.total)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <div className="flex flex-wrap items-stretch gap-3.5">
          <Card id="coverage" title="Data coverage" className="flex-[1_1_380px]">
            <Pairs rows={[
              ['Simulation steps', int(run.steps)],
              [replay ? 'Elapsed (replayed)' : 'Elapsed (simulated)', elapsed],
              ['Price samples', int(path.length)],
              [candleName[0].toUpperCase() + candleName.slice(1), int(derived.candles.length)],
              ['Recorded trades', int(flow.trades.length)],
              ['Exchange events', int(report.events.length)],
              ['Detector transitions', int(report.warning_timeline.length)],
            ]} />
            <p className="m-0 text-xs text-fg-muted">A short run should not be treated as a stable estimate.</p>
          </Card>
          <Card id="method" title="Method and limitations" className="flex-[2_1_560px]">
            <p className="m-0 text-fg-2">Values are calculated from the simulator&apos;s recorded state path and final execution counters. Agent PnL is marked to the final simulated price. VWAP uses the recorded trades.</p>
            <p className="m-0 text-fg-2">This is one synthetic run under the listed seed, scenario, population and latency assumptions. It is not evidence of real-market profitability or a forecast of future prices. Repeat with other seeds before drawing conclusions.</p>
          </Card>
        </div>

        <Card id="terms" title="Terms used in this report">
          <dl className="m-0 grid gap-x-6 gap-y-3 text-[13px]" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 260px), 1fr))' }}>
            {TERMS.map(([term, meaning]) => (
              <div key={term}><dt className="font-semibold">{term}</dt><dd className="m-0 mt-0.5 text-fg-muted">{meaning}</dd></div>
            ))}
          </dl>
        </Card>
      </main>
    </div>
  );
}

/** One row per change; stress rows also say how long the level lasted. */
function WarningTable({ rows, clock }: { rows: SimulationReport['warning_timeline']; clock: (seconds: unknown) => string }) {
  return (
    <div className="max-h-[360px] overflow-auto">
      <table className="data-table min-w-[420px]">
        <thead><tr><th scope="col">From</th><th scope="col">Until</th><th scope="col">Warning</th><th scope="col" className="num">Score</th></tr></thead>
        <tbody>
          {rows.map((row, index) => {
            const stress = row.detector === 'liquidity_stress';
            const level = String(row.warning_level ?? '');
            return (
              <tr key={`${row.timestamp}-${index}`}>
                <td className="text-fg-muted">{clock(cell(row.timestamp))}</td>
                <td className="text-fg-muted">{row.until == null ? '—' : clock(cell(row.until))}</td>
                <td className="font-semibold" style={{ color: stress ? LEVEL_COLOR[level] : 'var(--accent)' }}>
                  {stress ? humanize(level) : `${humanize(String(row.side ?? ''))} ${int(cell(row.estimated_size))} shares`}
                </td>
                <td className="num">{num(stress ? peakScore(row) : cell(row.confidence))}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** A one-line series under the candles, on the same time axis: `span` seconds across the candle plot. */
function Sparkline({ label, points, span, digits, color }: { label: string; points: Array<[number, number]>; span: number; digits: number; color: string }) {
  const stride = Math.max(1, Math.ceil(points.length / 600));
  const values = points.map(([, value]) => value);
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  // Keep each stride's largest move, so a one-second spike survives downsampling.
  const middle = median(values) ?? lo;
  const kept: Array<[number, number]> = [];
  for (let i = 0; i < points.length; i += stride) {
    kept.push(points.slice(i, i + stride).reduce((best, point) => (Math.abs(point[1] - middle) > Math.abs(best[1] - middle) ? point : best)));
  }
  const line = kept.map(([t, v]) => `${((t / span) * 1000).toFixed(1)},${(36 - ((v - lo) / Math.max(1e-9, hi - lo)) * 32).toFixed(1)}`).join(' ');
  return (
    <div className="flex flex-col gap-1 border-t border-line pt-2.5">
      <span className="flex justify-between gap-3 text-xs text-fg-muted">{label}<span>low {num(lo, digits)}, high {num(hi, digits)}</span></span>
      <svg viewBox="0 0 1000 40" preserveAspectRatio="none" className="mr-16 h-11 min-w-0" role="img" aria-label={`${label} over the run, from ${num(lo, digits)} to ${num(hi, digits)}`}>
        <polyline points={line} fill="none" stroke={color} strokeWidth="1.5" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
      </svg>
    </div>
  );
}
