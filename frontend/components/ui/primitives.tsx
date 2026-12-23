'use client';

import { useEffect, useId, useRef, useState, type ReactNode } from 'react';

/**
 * A dotted-underlined term that explains itself on hover, keyboard focus or tap.
 * The tooltip is fixed-positioned so panels with overflow hidden never clip it.
 */
export function InfoTip({ label, title, children }: { label: ReactNode; title?: string; children: ReactNode }) {
  const id = useId();
  const button = useRef<HTMLButtonElement>(null);
  const [pos, setPos] = useState<{ top: number; left: number; above: boolean } | null>(null);
  const show = () => {
    const rect = button.current?.getBoundingClientRect();
    if (!rect) return;
    const width = Math.min(280, window.innerWidth - 16);
    const left = Math.max(8, Math.min(rect.left + rect.width / 2 - width / 2, window.innerWidth - width - 8));
    const above = rect.bottom + 170 > window.innerHeight;  // no room below: open upwards
    setPos({ top: above ? rect.top - 6 : rect.bottom + 6, left, above });
  };
  const hide = () => setPos(null);
  useEffect(() => {
    if (!pos) return;
    const close = () => setPos(null);
    window.addEventListener('scroll', close, true);
    window.addEventListener('resize', close);
    return () => { window.removeEventListener('scroll', close, true); window.removeEventListener('resize', close); };
  }, [pos]);
  return (
    <span className="inline-flex min-w-0" onMouseEnter={show} onMouseLeave={hide}>
      <button
        ref={button}
        type="button"
        aria-describedby={id}
        aria-expanded={pos !== null}
        onClick={show}  /* a tap fires hover, focus and click: opening (never toggling) keeps it open */
        onFocus={show}
        onBlur={hide}
        onKeyDown={(event) => { if (event.key === 'Escape') hide(); }}
        className="min-w-0 cursor-help truncate border-0 bg-transparent p-0 text-left underline decoration-line-dim decoration-dotted decoration-1 underline-offset-[3px] transition-colors hover:text-fg hover:decoration-fg-muted focus-visible:text-fg"
      >
        {label}
      </button>
      <span
        id={id}
        role="tooltip"
        hidden={pos === null}
        className="pointer-events-none fixed z-[100] w-[min(280px,calc(100vw-16px))] rounded-[10px] border border-line-strong bg-ink-3 px-3 py-2.5 text-left text-xs font-normal normal-case leading-[1.45] tracking-normal text-fg shadow-[0_8px_28px_rgba(0,0,0,0.45)]"
        style={pos ? { top: pos.top, left: pos.left, transform: pos.above ? 'translateY(-100%)' : undefined } : undefined}
      >
        {title ? <strong className="mb-1 block text-[12.5px] font-semibold">{title}</strong> : null}
        {children}
      </span>
    </span>
  );
}

/** A label that explains itself when there is something to explain. */
export function Term({ label, info, title, className = '' }: { label: ReactNode; info?: string; title?: string; className?: string }) {
  if (!info) return <span className={className}>{label}</span>;
  return (
    <span className={`inline-flex min-w-0 ${className}`}>
      <InfoTip label={label} title={title}>{info}</InfoTip>
    </span>
  );
}

/** Rounded dark card with an h2 title and an optional caption on the right. */
export function Panel({ title, caption, actions, children, className = '', flush = false }: {
  title: string;
  caption?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  /** Drop the inner padding, for tables that run edge to edge. */
  flush?: boolean;
}) {
  const id = useId();
  return (
    <section aria-labelledby={id} className={`min-w-0 rounded-panel bg-ink-2 ${flush ? 'overflow-hidden' : 'flex flex-col gap-3 px-[18px] py-4'} ${className}`}>
      <div className={`flex flex-wrap justify-between gap-x-3 gap-y-1 ${actions ? 'items-center' : 'items-baseline'} ${flush ? 'border-b border-line px-[18px] py-3' : ''}`}>
        <h2 id={id} className="m-0 text-[15px] font-semibold">{title}</h2>
        {caption ? <span className={`text-xs text-fg-muted ${actions ? 'mr-auto' : ''}`}>{caption}</span> : null}
        {actions}
      </div>
      {children}
    </section>
  );
}

/** KPI strip: cells separated by 1px rules. */
export function StatGrid({ label, columns = 'grid-cols-[repeat(auto-fit,minmax(min(100%,150px),1fr))]', children }: {
  label: string;
  /** Column classes, for a cell count that should never leave a gap. */
  columns?: string;
  children: ReactNode;
}) {
  return (
    <section aria-label={label} className={`grid gap-px overflow-hidden rounded-panel bg-line ${columns}`}>
      {children}
    </section>
  );
}

export function Stat({ label, value, note, info, alert = false, size = 22 }: {
  label: string;
  /** Plain-language explanation behind an "i" button. */
  info?: string;
  value: ReactNode;
  note?: ReactNode;
  /** Tint the note orange: this reading is the reason to look. */
  alert?: boolean;
  size?: number;
}) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5 bg-ink-2 px-3.5 py-3">
      <Term label={label} info={info} className="text-xs text-fg-muted" />
      <span className="truncate font-display font-semibold tracking-[-0.01em]" style={{ fontSize: size }}>{value}</span>
      {note ? <span className={`truncate text-xs ${alert ? 'text-accent' : 'text-fg-muted'}`}>{note}</span> : null}
    </div>
  );
}

/** Segmented control. role="radio" for settings, role="tab" for view switches. */
export function Segmented<T extends string>({ label, options, value, onChange, role = 'radio', size = 'md' }: {
  label: string;
  options: Array<{ value: T; label: string }>;
  value: T;
  onChange: (value: T) => void;
  role?: 'radio' | 'tab';
  size?: 'sm' | 'md';
}) {
  return (
    <div role={role === 'tab' ? 'tablist' : 'radiogroup'} aria-label={label} className="flex w-fit max-w-full gap-0.5 overflow-x-auto rounded-[10px] bg-ink-3 p-[3px]">
      {options.map((option) => {
        const on = option.value === value;
        return (
          <button
            key={option.value}
            type="button"
            role={role}
            aria-checked={role === 'radio' ? on : undefined}
            aria-selected={role === 'tab' ? on : undefined}
            onClick={() => onChange(option.value)}
            className={`shrink-0 rounded-lg border-0 px-3 font-semibold ${size === 'sm' ? 'min-h-[30px] min-w-[44px] text-xs' : 'min-h-[34px] text-[13px]'} transition-colors ${on ? 'bg-line-strong text-fg' : 'bg-transparent text-fg-muted hover:text-fg'}`}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}

/** Thin horizontal bar; `value` is a 0–1 share of the track, `mark` a reference point on it. */
export function Meter({ value, mark, color = 'var(--fg-2)', height = 6 }: { value: number; mark?: number; color?: string; height?: number }) {
  const width = `${Math.max(0, Math.min(1, value)) * 100}%`;
  return (
    <span className="relative block overflow-hidden rounded-full bg-line" style={{ height }} aria-hidden="true">
      <span className="block h-full rounded-full" style={{ width, background: color }} />
      {mark !== undefined && <span className="absolute inset-y-0 w-0.5 bg-ink-2" style={{ left: `calc(${mark * 100}% - 1px)` }} />}
    </span>
  );
}

export function Switch({ label, checked, onChange }: { label: string; checked: boolean; onChange: (next: boolean) => void }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className={`flex h-[26px] w-[46px] flex-none rounded-full border-0 p-[3px] transition-colors duration-200 ${checked ? 'bg-accent' : 'bg-line-strong hover:bg-line-dim'}`}
    >
      <span className={`size-5 rounded-full bg-fg transition-transform duration-200 ease-out ${checked ? 'translate-x-5' : ''}`} />
    </button>
  );
}

export function StatusDot({ live, label }: { live: boolean; label: ReactNode }) {
  return (
    <span className="inline-flex items-center gap-2 text-[13px] font-semibold" role="status">
      <span className="size-2 rounded-full" style={{ background: live ? 'var(--live)' : 'var(--line-dim)' }} aria-hidden="true" />
      {label}
    </span>
  );
}

/** Label / value pairs in a grid. */
export function Facts({ items, columns = 3 }: { items: Array<{ label: string; value: ReactNode; accent?: boolean; info?: string }>; columns?: number }) {
  return (
    <dl className="m-0 grid gap-3" style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}>
      {items.map((item) => (
        <div key={item.label} className="min-w-0">
          <dt className="text-[11px] text-fg-muted"><Term label={item.label} info={item.info} /></dt>
          <dd className={`m-0 truncate font-semibold ${item.accent ? 'text-accent' : ''}`}>{item.value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function EmptyState({ children }: { children: ReactNode }) {
  return <p className="m-0 rounded-[10px] border border-dashed border-line px-4 py-8 text-center text-[13px] text-fg-muted">{children}</p>;
}
