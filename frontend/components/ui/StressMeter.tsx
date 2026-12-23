import { InfoTip } from '@/components/ui/primitives';
import { LEVEL_COLOR, STRESS_BANDS, num } from '@/lib/format';
import { TERM_GLOSSARY } from '@/lib/glossary';

/** Big stress score, its level chip, and the four backend bands with the current one lit. */
export default function StressMeter({ stress, level, health }: { stress: number; level: string; health: number }) {
  return (
    <div className="flex flex-col gap-3.5">
      <div className="flex items-end justify-between gap-3">
        <span className="font-display text-5xl font-semibold leading-none tracking-[-0.02em]">{num(stress)}</span>
        <LevelChip level={level} />
      </div>
      <div className="flex flex-wrap justify-between gap-x-4 gap-y-1 text-xs text-fg-muted">
        <InfoTip label="Stress score" title="Stress score">{TERM_GLOSSARY['Stress score']}</InfoTip>
        <span className="inline-flex gap-1.5"><InfoTip label="Health" title="Health">{TERM_GLOSSARY.Health}</InfoTip><span className="font-semibold text-fg">{num(health / 100)}</span></span>
        <InfoTip label="Warning level" title="Warning level">{TERM_GLOSSARY['Warning level']}</InfoTip>
      </div>
      <div className="grid grid-cols-4 gap-[3px]" aria-label={`Stress bands; current level ${level}`}>
        {STRESS_BANDS.map((band) => {
          const current = band.level === level;
          return (
            <div key={band.level} className="flex flex-col gap-1">
              <span className="h-1.5 rounded-sm transition-colors duration-200" style={{ background: current ? LEVEL_COLOR[band.level] : 'var(--line)' }} />
              <span className={`text-[11px] ${current ? 'font-semibold text-fg' : 'text-fg-muted'}`}>
                {band.level}{band.from ? ` ${band.from.toFixed(2)}` : ''}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function LevelChip({ level }: { level: string }) {
  const raised = level === 'warning' || level === 'critical';
  return (
    <span
      className="rounded-md px-2.5 py-1 text-[13px] font-semibold capitalize transition-colors duration-200"
      style={{
        background: raised ? 'var(--accent-chip)' : 'var(--ink-3)',
        color: raised ? 'var(--accent)' : level === 'caution' ? 'var(--caution)' : 'var(--fg-muted)',
      }}
    >
      {level}
    </span>
  );
}
