'use client';

import { useState } from 'react';
import { Panel, Segmented, EmptyState, Term } from '@/components/ui/primitives';
import { TERM_GLOSSARY } from '@/lib/glossary';
import { groupByType, humanize, int, num, sessionClock, signed } from '@/lib/format';
import type { MarketUpdate } from '@/types/market';

type Tab = 'agents' | 'orders' | 'events';

const TABS: Array<{ value: Tab; label: string }> = [
  { value: 'agents', label: 'Agents' },
  { value: 'orders', label: 'Recent orders' },
  { value: 'events', label: 'Event log' },
];

const SEVERITY_COLOR: Record<string, string> = { critical: 'var(--accent)', warning: 'var(--accent)', info: 'var(--fg-muted)' };

/** What each bot does, in a few words. */
const ROLE: Record<string, string> = {
  MarketMaker: 'Always offers to both buy and sell',
  HFT: 'Reacts in a microsecond for tiny profits',
  Institutional: 'Big fund splitting up large orders',
  Retail: 'Small trader following gut feeling',
  Informed: 'Knows roughly what the stock is worth',
  Noise: 'Trades at random',
  Momentum: 'Buys what is rising, sells what is falling',
  MeanReversion: 'Bets that big moves will reverse',
  Sentiment: 'Follows the mood of the market',
  LiquidityTrader: 'Has to trade a set amount, whatever the price',
  Spoofing: 'Shows large orders it plans to cancel',
};

/** The simple view: who is trading, why, and who is winning. */
export function TradersPanel({ data }: { data: MarketUpdate | null }) {
  const agents = groupByType(data?.agent_metrics ?? {});
  return (
    <Panel title="Who is trading" caption="most profitable first" flush className="flex-[1_1_560px]">
      {agents.length ? (
        <div className="overflow-x-auto">
          <table className="data-table min-w-[520px]">
            <thead><tr><th scope="col">Trader</th><th scope="col">What it does</th><th scope="col" className="num">Trades</th><th scope="col" className="num"><Term label="Profit or loss" info={TERM_GLOSSARY['Total PnL']} /></th></tr></thead>
            <tbody>
              {agents.map((row) => (
                <tr key={row.type}>
                  <td className="whitespace-nowrap font-semibold">{humanize(row.type)} <span className="font-normal text-fg-muted">× {row.count}</span></td>
                  <td className="text-fg-muted">{ROLE[row.type] ?? ''}</td>
                  <td className="num">{int(row.trades)}</td>
                  <td className="num font-bold" style={{ color: row.total < 0 ? 'var(--accent)' : 'var(--fg)' }}>{signed(row.total, 0)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <div className="p-4"><EmptyState>Traders appear once a session is running.</EmptyState></div>}
    </Panel>
  );
}

export default function ActivityPanel({ data }: { data: MarketUpdate | null }) {
  const [tab, setTab] = useState<Tab>('agents');
  const agents = groupByType(data?.agent_metrics ?? {});
  const orders = data?.recent_orders ?? [];
  const events = data?.events ?? [];
  const replay = Boolean(data?.replay);

  return (
    <Panel title="Activity" flush actions={<Segmented label="Activity view" role="tab" options={TABS} value={tab} onChange={setTab} />}>
      <div className="overflow-x-auto" role="tabpanel">
        {tab === 'agents' && (agents.length ? (
          <table className="data-table min-w-[860px]">
            <thead><tr><th scope="col"><Term label="Agent type" info={TERM_GLOSSARY['Agent type']} /></th><th scope="col" className="num"><Term label="Count" info={TERM_GLOSSARY['Count']} /></th><th scope="col" className="num"><Term label="Net position" info={TERM_GLOSSARY['Net position']} /></th><th scope="col" className="num"><Term label="Trades" info={TERM_GLOSSARY['Trades']} /></th><th scope="col" className="num"><Term label="Realized PnL" info={TERM_GLOSSARY['Realized PnL']} /></th><th scope="col" className="num"><Term label="Unrealized PnL" info={TERM_GLOSSARY['Unrealized PnL']} /></th><th scope="col" className="num"><Term label="Total PnL" info={TERM_GLOSSARY['Total PnL']} /></th><th scope="col"><Term label="Status" info={TERM_GLOSSARY['Status']} /></th></tr></thead>
            <tbody>
              {agents.map((row) => (
                <tr key={row.type}>
                  <td className="font-semibold">{humanize(row.type)}</td>
                  <td className="num text-fg-muted">{row.count}</td>
                  <td className="num">{signed(row.position, 0)}</td>
                  <td className="num">{int(row.trades)}</td>
                  <td className="num">{signed(row.realized)}</td>
                  <td className="num">{signed(row.unrealized)}</td>
                  <td className="num font-bold" style={{ color: row.total < 0 ? 'var(--accent)' : 'var(--fg)' }}>{signed(row.total)}</td>
                  <td style={{ color: row.halted ? 'var(--accent)' : 'var(--fg-muted)' }}>{row.halted ? `${row.halted} halted · risk limit` : 'Active'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <div className="p-4"><EmptyState>Agent results appear once a session is running.</EmptyState></div>)}

        {tab === 'orders' && (orders.length ? (
          <table className="data-table min-w-[860px]">
            <thead><tr><th scope="col">Time</th><th scope="col">Order ID</th><th scope="col">Agent</th><th scope="col">Side</th><th scope="col" className="num">Price</th><th scope="col" className="num">Qty</th><th scope="col">Status</th></tr></thead>
            <tbody>
              {orders.map((order, index) => (
                <tr key={`${order.id}-${order.status}-${index}`}>
                  <td className="text-fg-muted">{sessionClock(order.timestamp, true, replay)}</td>
                  <td className="text-fg-muted">{order.id}</td>
                  <td>{order.agent_id}</td>
                  <td className="font-semibold" style={{ color: order.side === 'SELL' ? 'var(--accent)' : 'var(--fg)' }}>{humanize(order.side.toLowerCase())}</td>
                  <td className="num">{num(order.price, 2)}</td>
                  <td className="num">{int(order.quantity)}</td>
                  <td>{humanize(order.status)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <div className="p-4"><EmptyState>No orders recorded yet.</EmptyState></div>)}

        {tab === 'events' && (events.length ? (
          <table className="data-table min-w-[860px]">
            <thead><tr><th scope="col">Time</th><th scope="col">Step</th><th scope="col">Type</th><th scope="col">Severity</th><th scope="col">Message</th></tr></thead>
            <tbody>
              {events.map((event) => (
                <tr key={event.id}>
                  <td className="text-fg-muted">{sessionClock(event.timestamp, true, replay)}</td>
                  <td className="text-fg-muted">{int(event.step)}</td>
                  <td>{humanize(event.type)}</td>
                  <td className="font-semibold" style={{ color: SEVERITY_COLOR[event.severity] ?? 'var(--fg-muted)' }}>{humanize(event.severity)}</td>
                  <td>{event.message}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <div className="p-4"><EmptyState>No exchange events yet.</EmptyState></div>)}
      </div>
    </Panel>
  );
}
