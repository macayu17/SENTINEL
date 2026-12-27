import Link from 'next/link';
import type { ReactNode } from 'react';

// AURORA's recorded sessions, a separate static site served at /aurora (see next.config.mjs).
// A developer machine can point this elsewhere, as "Label|/path" in .env.local.
const [localLabel, localHref] = (process.env.NEXT_PUBLIC_LOCAL_LINK ?? 'AURORA|/aurora').split('|');

/** A plain anchor: /aurora is not a page of this app, so it needs a full page load. */
export function LocalNavLink({ className = 'btn' }: { className?: string }) {
  return localHref ? <a href={localHref} className={className}>{localLabel}</a> : null;
}

/** Top bar for the internal screens: wordmark, context on the left, actions on the right. */
export default function AppHeader({ context, actions, wide = false, children }: {
  context?: ReactNode;
  actions?: ReactNode;
  /** Dashboard runs full width; other screens sit in a centred column. */
  wide?: boolean;
  children?: ReactNode;
}) {
  return (
    <header className="border-b border-line">
      <div className={`flex flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6 ${wide ? '' : 'mx-auto max-w-[1320px]'}`}>
        <div className="flex min-w-0 flex-wrap items-center gap-x-5 gap-y-1">
          <Link href="/" className="inline-flex min-h-10 items-center font-display text-xl font-bold tracking-[-0.02em] text-fg no-underline">
            SENTINEL
          </Link>
          {context}
        </div>
        <div className="flex flex-wrap items-center gap-2"><LocalNavLink />{actions}</div>
      </div>
      {children}
    </header>
  );
}
