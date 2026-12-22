import type { Metadata, Viewport } from 'next';
import localFont from 'next/font/local';
import './globals.css';

// Bundled rather than fetched from Google at build time, which failed deployments intermittently.
const display = localFont({ src: './fonts/FunnelDisplay-latin.woff2', weight: '500 800', variable: '--font-display' });
const sans = localFont({ src: './fonts/FunnelSans-latin.woff2', weight: '400 700', variable: '--font-sans' });

export const metadata: Metadata = {
  title: 'SENTINEL — market microstructure simulator',
  description: 'A multi-agent order-book simulator that warns before liquidity runs out.',
};

export const viewport: Viewport = { themeColor: '#111114' };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${display.variable} ${sans.variable}`} data-scroll-behavior="smooth">
      <body>{children}</body>
    </html>
  );
}
