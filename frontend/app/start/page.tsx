'use client';

import { useRouter } from 'next/navigation';
import { useEffect, useMemo, useState } from 'react';
import AppHeader from '@/components/ui/AppHeader';
import { Meter, Segmented, StatusDot, Switch } from '@/components/ui/primitives';
import { api, type HistoricalDataset, type LatencyMode, type SandboxPreset, type SandboxScenario } from '@/lib/api-client';
import { dayLabel, humanize, num } from '@/lib/format';
import { saveRunMeta } from '@/lib/run-meta';
import { SCENARIO_STORY } from '@/lib/story';
import { getApiBaseUrl } from '@/lib/runtime-config';
import { useMarketStore } from '@/store/market-store';

const LATENCY_HELP: Record<LatencyMode, string> = {
  zero: 'No delay. Every order reaches the exchange instantly; useful for debugging strategy logic.',
  deterministic: 'Fixed one-way delay per tier: HFT 1 μs (co-located) up to retail and noise traders in milliseconds.',
  cubic: 'Each tier’s delay plus heavy-tailed congestion jitter, bounded at 50 ms.',
};

const LATENCIES: Array<{ value: LatencyMode; label: string }> = [
  { value: 'zero', label: 'Zero' },
  { value: 'deterministic', label: 'Deterministic' },
  { value: 'cubic', label: 'Cubic' },
];

const clamp = (value: number, fallback: number, min: number, max: number) =>
  Number.isFinite(value) ? Math.min(max, Math.max(min, value)) : fallback;

const total = (preset: SandboxPreset) => Object.values(preset.agents).reduce((sum, n) => sum + Math.max(0, n), 0);
/** Slow enough to watch each 15-minute forecast come due: a trading day in about three minutes. */
const REPLAY_SPEED = '0.2';
const FULL_DAY_MINUTES = 345;

/** The scenario that shows what SENTINEL is for. */
const SHOWCASE = 'liquidity_shock';

const CROWD: Record<string, string> = {
  minimal: 'A small, quiet market',
  balanced: 'A realistic mix of traders',
  institutional: 'More big funds',
  stress_test: 'A crowded, busy market',
};

const choice = (on: boolean) => `flex flex-col gap-1 rounded-[10px] border p-3.5 text-left transition-colors ${on ? 'border-accent bg-accent-wash' : 'border-line bg-ink hover:border-line-dim'}`;

const times = (value: number) => `${num(value, value % 1 ? 2 : 1)}×`;

function Section({ id, title, aside, children }: { id: string; title: string; aside?: string; children: React.ReactNode }) {
  return (
    <section aria-labelledby={id} className="flex flex-col gap-3 rounded-panel bg-ink-2 p-[18px]">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id={id} className="m-0 text-[15px] font-semibold">{title}</h2>
        {aside ? <span className="text-xs text-fg-muted">{aside}</span> : null}
      </div>
      {children}
    </section>
  );
}

export default function StartPage() {
  const router = useRouter();
  const resetSimulationData = useMarketStore((s) => s.resetSimulationData);
  const setSimulationRunning = useMarketStore((s) => s.setSimulationRunning);
  const [presets, setPresets] = useState<Record<string, SandboxPreset>>({});
  const [scenarios, setScenarios] = useState<SandboxScenario[]>([]);
  const [historicalDatasets, setHistoricalDatasets] = useState<HistoricalDataset[]>([]);
  const [historicalDatasetId, setHistoricalDatasetId] = useState('');
  const [historicalDay, setHistoricalDay] = useState('');
  const [importing, setImporting] = useState(false);
  const [preset, setPreset] = useState('balanced');
  const [scenario, setScenario] = useState('normal');
  const [latency, setLatency] = useState<LatencyMode>('deterministic');
  const [oracle, setOracle] = useState(false);
  const [initialPrice, setInitialPrice] = useState('100.00');
  const [seed, setSeed] = useState('');
  const [speed, setSpeed] = useState('1');
  const [backend, setBackend] = useState<'checking' | 'ready' | 'running' | 'offline'>('checking');
  const [error, setError] = useState('');
  const [importError, setImportError] = useState('');
  const [launching, setLaunching] = useState(false);

  useEffect(() => {
    let cancelled = false;
    Promise.all([api.getSandboxPresets(), api.getSandboxScenarios(), api.getHistoricalDatasets(), api.health()])
      .then(([nextPresets, nextScenarios, nextHistorical, health]) => {
        if (cancelled) return;
        const first = nextPresets.balanced ? 'balanced' : Object.keys(nextPresets)[0];
        setPresets(nextPresets);
        setScenarios(nextScenarios.scenarios);
        setHistoricalDatasets(nextHistorical.datasets);
        setPreset(first);
        setLatency(nextPresets[first].latency);
        setOracle(nextPresets[first].oracle);
        setBackend(health.simulation_active ? 'running' : 'ready');
      })
      .catch(() => { if (!cancelled) setBackend('offline'); });
    return () => { cancelled = true; };
  }, []);

  const selected = presets[preset];
  const selectedScenario = scenarios.find((s) => s.name === scenario);
  const composition = useMemo(() => Object.entries(selected?.agents ?? {}).filter(([, n]) => n > 0).sort((a, b) => b[1] - a[1]), [selected]);
  const largest = Math.max(1, ...composition.map(([, n]) => n));
  const host = useMemo(() => { try { return new URL(getApiBaseUrl()).host; } catch { return 'backend'; } }, []);

  const pickPreset = (key: string) => {
    setPreset(key);
    setLatency(presets[key].latency);
    setOracle(presets[key].oracle);
  };

  const dataset = historicalDatasets.find((item) => item.id === historicalDatasetId);

  const pickDataset = (item: HistoricalDataset | undefined) => {
    const days = item?.days ?? [];
    setHistoricalDatasetId(item?.id ?? '');
    setHistoricalDay((days.filter((day) => day.minutes >= FULL_DAY_MINUTES).at(-1) ?? days.at(-1))?.date ?? '');
    setSpeed((current) => (days.length ? (current === '1' ? REPLAY_SPEED : current) : current === REPLAY_SPEED ? '1' : current));
  };

  const launch = async () => {
    setLaunching(true);
    setError('');
    const seedValue = seed.trim() === '' ? undefined : Math.trunc(Number(seed));
    try {
      const response = await api.createSandbox({
        preset,
        scenario,
        initial_price: clamp(Number(initialPrice), 100, 0.01, 1_000_000),
        oracle_enabled: oracle,
        latency_mode: latency,
        speed: clamp(Number(speed), 1, 0.1, 20),
        ...(seedValue !== undefined && Number.isFinite(seedValue) ? { seed: seedValue } : {}),
        ...(historicalDatasetId ? { historical_dataset_id: historicalDatasetId } : {}),
        ...(historicalDay ? { historical_day: historicalDay } : {}),
      });
      // The create response also carries the seed the backend chose.
      const chosenSeed = (response as { seed?: number }).seed ?? seedValue ?? null;
      saveRunMeta({ preset, presetName: selected?.name ?? preset, scenario, seed: chosenSeed, agents: response.agents, latency, oracle });
      resetSimulationData();
      setSimulationRunning(true);
      router.push('/dashboard');
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Launch failed.');
      setLaunching(false);
    }
  };

  const importHistorical = async (file: File) => {
    setImporting(true); setImportError('');
    try {
      const imported = await api.importHistoricalCsv(file);
      setHistoricalDatasets((current) => [...current, imported]);
      pickDataset(imported);
    } catch (caught) {
      setImportError(caught instanceof Error ? caught.message : 'Historical import failed.');
    } finally { setImporting(false); }
  };

  const status = {
    checking: 'Connecting…',
    ready: 'Simulator ready',
    running: 'Session running',
    offline: `Simulator offline · ${host}`,
  }[backend];

  return (
    <div className="min-h-screen bg-ink text-fg [font-variant-numeric:tabular-nums]">
      <AppHeader context={<span className="text-fg-muted">New session</span>} actions={<StatusDot live={backend === 'ready' || backend === 'running'} label={status} />} />

      <main className="mx-auto flex max-w-[1320px] flex-wrap items-start gap-4 px-4 pb-14 pt-7 sm:px-6">
        <div className="flex min-w-0 flex-[999_1_640px] flex-col gap-4">
          <div className="flex flex-col gap-1 pb-2">
            <h1 className="m-0 font-display text-[34px] font-semibold leading-tight tracking-[-0.02em]">Set up a market</h1>
            <p className="m-0 text-[15px] text-fg-muted">Pick what happens and who trades, then press start. Everything else is already set.</p>
          </div>

          <Section id="scenario" title="What happens">
            <div role="radiogroup" aria-labelledby="scenario" className="grid gap-2" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 260px), 1fr))' }}>
              {scenarios.map((item) => {
                const on = item.name === scenario;
                return (
                  <button key={item.name} type="button" role="radio" aria-checked={on} onClick={() => setScenario(item.name)} className={choice(on)}>
                    <span className="flex items-center justify-between gap-2">
                      <span className="text-[15px] font-semibold">{item.label}</span>
                      {item.name === SHOWCASE && <span className="rounded-md bg-accent-chip px-2 py-0.5 text-[11px] font-semibold text-accent">Best demo</span>}
                    </span>
                    <span className="text-[13px] text-fg-muted">{SCENARIO_STORY[item.name]?.summary ?? item.description}</span>
                  </button>
                );
              })}
              {!scenarios.length && <p className="m-0 text-fg-muted">{backend === 'offline' ? 'Scenarios load once the simulator is running.' : 'Loading scenarios…'}</p>}
            </div>
          </Section>

          <Section id="preset" title="Who trades">
            <div role="radiogroup" aria-labelledby="preset" className="grid gap-2" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 170px), 1fr))' }}>
              {Object.entries(presets).map(([key, item]) => {
                const on = key === preset;
                return (
                  <button key={key} type="button" role="radio" aria-checked={on} onClick={() => pickPreset(key)}
                    className={choice(on)}>
                    <span className="font-semibold">{item.name}</span>
                    <span className="font-display text-[26px] font-semibold leading-tight">{total(item)} bots</span>
                    <span className="text-xs text-fg-muted">{CROWD[key] ?? item.description}</span>
                  </button>
                );
              })}
              {!Object.keys(presets).length && <p className="m-0 text-fg-muted">{backend === 'offline' ? 'Presets load from the backend once it is running.' : 'Loading presets…'}</p>}
            </div>
          </Section>

          <details className="group rounded-panel bg-ink-2">
            <summary className="flex cursor-pointer list-none flex-wrap items-baseline justify-between gap-2 rounded-panel p-[18px] [&::-webkit-details-marker]:hidden">
              <span className="text-[15px] font-semibold"><span aria-hidden="true" className="mr-2 inline-block text-fg-muted transition-transform group-open:rotate-90">›</span>Advanced settings</span>
              <span className="text-xs text-fg-muted">price, seed, speed, latency and hidden value</span>
            </summary>
            <div className="flex flex-col gap-3 px-[18px] pb-[18px]">
            <div className="grid gap-3" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 160px), 1fr))' }}>
              <label className="flex flex-col gap-1.5 text-xs text-fg-muted">Initial price
                <input className="field" type="number" min="0.01" step="0.01" value={initialPrice} onChange={(e) => setInitialPrice(e.target.value)} />
              </label>
              <label className="flex flex-col gap-1.5 text-xs text-fg-muted">Random seed
                <input className="field" type="number" step="1" placeholder="Random" value={seed} onChange={(e) => setSeed(e.target.value)} />
              </label>
              <label className="flex flex-col gap-1.5 text-xs text-fg-muted">Speed multiplier
                <input className="field" type="number" min="0.1" max="20" step="0.1" value={speed} onChange={(e) => setSpeed(e.target.value)} aria-describedby="speed-note" />
              </label>
            </div>
            <p id="speed-note" className="m-0 text-[13px] text-fg-muted">At 1× the market moves about ten simulated seconds every real second. The run ends at the close, or when you stop it.</p>
            <div className="flex flex-col gap-2">
              <span className="text-xs text-fg-muted">Latency model</span>
              <Segmented label="Latency model" options={LATENCIES} value={latency} onChange={setLatency} />
              <span className="text-[13px] text-fg-muted">{LATENCY_HELP[latency]}</span>
            </div>
            <div className="flex items-center justify-between gap-4 border-t border-line pt-3.5">
              <span className="flex flex-col">
                <span className="font-semibold">Fundamental value oracle</span>
                <span className="text-[13px] text-fg-muted">Gives informed agents a noisy read of the latent fair value; enables mispricing measurements.</span>
              </span>
              <Switch label="Fundamental value oracle" checked={oracle} onChange={setOracle} />
            </div>
            {selectedScenario && (
              <p className="m-0 border-t border-line pt-3.5 text-[13px] text-fg-muted">
                {selectedScenario.label} against a normal session: spread {times(selectedScenario.spread_multiplier)}, volatility {times(selectedScenario.oracle_sigma_multiplier)}, book depth {times(selectedScenario.seed_depth_multiplier)}, orders live {num(selectedScenario.order_ttl_seconds, 0)} s.
              </p>
            )}
            </div>
          </details>
          <Section id="historical" title="Replay real prices" aside="optional">
            <p className="m-0 max-w-[70ch] text-[13px] text-fg-muted">Upload an NSE chart or quote-history CSV, up to 2 MB. Prices replay oldest first while the agents and your scenario trade around them. With one-minute prices, a model also forecasts the next 15 minutes as the day unfolds.</p>
            <div className="flex flex-wrap items-center gap-3">
              <label className="btn" aria-disabled={importing}>
                {importing ? 'Importing…' : 'Choose CSV'}
                <input className="sr-only" type="file" accept=".csv,text/csv" disabled={importing} onChange={(e) => { const file = e.target.files?.[0]; e.target.value = ''; if (file) void importHistorical(file); }} />
              </label>
              {historicalDatasets.length > 0 && <select className="field !w-auto min-w-0 max-w-full flex-[1_1_260px]" value={historicalDatasetId} onChange={(e) => pickDataset(historicalDatasets.find((item) => item.id === e.target.value))} aria-label="Historical dataset">
                <option value="">Simulated prices (no replay)</option>
                {historicalDatasets.map((item) => <option key={item.id} value={item.id}>{item.symbol} · {item.points} points · {item.filename}</option>)}
              </select>}
            </div>
            {importError && <p role="alert" className="m-0 text-[13px] text-alert-fg">{importError}</p>}
            {dataset && dataset.days.length > 0 && (
              <label className="flex max-w-[260px] flex-col gap-1.5 text-xs text-fg-muted">Trading day
                <select className="field" value={historicalDay} onChange={(e) => setHistoricalDay(e.target.value)}>
                  {[...dataset.days].reverse().map((day) => <option key={day.date} value={day.date}>{dayLabel(day.date)}{day.minutes < FULL_DAY_MINUTES ? ' (part of the day)' : ''}</option>)}
                </select>
              </label>
            )}
            {dataset && <p role="status" className="m-0 max-w-[70ch] text-[13px] text-fg-2">{historicalDay
              ? `This run replays ${dataset.symbol} on ${dayLabel(historicalDay)}, one real minute per step. The model may use earlier days in the file, never later prices. At ${REPLAY_SPEED}× a full day takes about three minutes.`
              : 'This run replays the imported prices and ends with the last row.'}</p>}
            {dataset && dataset.days.length === 0 && <p role="note" className="m-0 max-w-[70ch] text-[13px] text-alert-fg">{`This file has ${dataset.points} prices and no full minute-by-minute day, so the replay is over after ${dataset.points - 1} steps and there is no 15-minute forecast. Use a file with one-minute prices for the full demo.`}</p>}
          </Section>
        </div>

        <aside aria-labelledby="summary" className="flex min-w-0 flex-[1_1_340px] flex-col gap-3.5 rounded-panel bg-ink-2 p-[18px] lg:sticky lg:top-4">
          <h2 id="summary" className="m-0 text-[15px] font-semibold">Your run</h2>
          <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-[13px]">
            {[
              ['Traders', selected ? `${selected.name}, ${total(selected)} bots` : '—'],
              ['Scenario', selectedScenario?.label ?? humanize(scenario)],
              ['Prices', dataset ? [dataset.symbol, historicalDay && dayLabel(historicalDay)].filter(Boolean).join(', ') : 'Simulated'],
              ['Seed', seed.trim() || 'Random'],
            ].map(([label, value]) => (
              <div key={label} className="contents"><dt className="text-fg-muted">{label}</dt><dd className="m-0 text-right font-semibold">{value}</dd></div>
            ))}
          </dl>
          <div className="flex flex-col gap-1.5 border-t border-line pt-3">
            <span className="text-xs text-fg-muted">Bots in this market</span>
            {composition.map(([type, count]) => (
              <div key={type} className="grid grid-cols-[120px_1fr_36px] items-center gap-2.5 text-[13px]">
                <span className="truncate">{humanize(type)}</span>
                <Meter value={count / largest} color={type === 'Spoofing' ? 'var(--accent)' : 'var(--fg-2)'} />
                <span className="text-right font-semibold">{count}</span>
              </div>
            ))}
          </div>
          {selectedScenario?.enable_spoofing && (
            <p className="m-0 rounded-[10px] bg-alert-bg px-3 py-2.5 text-[13px] text-alert-fg">This scenario adds spoofing agents on top of the preset.</p>
          )}
          {selectedScenario && selectedScenario.institutional_multiplier !== 1 && (
            <p className="m-0 text-[13px] text-fg-muted">Institutional activity × {num(selectedScenario.institutional_multiplier, 2)} in this scenario.</p>
          )}
          {backend === 'running' && <p className="m-0 text-[13px] text-fg-muted">A session is already running. Starting a new one replaces it.</p>}
          {error && <p role="alert" className="m-0 text-[13px] text-alert-fg">{error}</p>}
          <button type="button" onClick={launch} disabled={launching || backend === 'offline' || !selected}
            className="btn btn-accent min-h-12 text-[15px]">
            {launching ? 'Starting…' : 'Start the market'}
          </button>
        </aside>
      </main>
    </div>
  );
}
