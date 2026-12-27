import { num, pct } from '@/lib/format';
import type { MarketUpdate } from '@/types/market';

/** What each scenario does, for someone who has never seen an order book. */
export const SCENARIO_STORY: Record<string, { summary: string; watch: string }> = {
  normal: {
    summary: 'An ordinary trading day. Nothing goes wrong on purpose.',
    watch: 'Stress should stay low most of the time.',
  },
  market_open: {
    summary: 'Orders pile up before the bell, match at one opening price, then trading starts fast.',
    watch: 'Nothing trades for about the first 90 seconds. The opening is rough, so expect a few warnings.',
  },
  liquidity_shock: {
    summary: 'One minute in, buyers and sellers suddenly pull their orders. The market recovers, then aftershocks hit.',
    watch: 'At 09:31:00 the orders vanish and stress jumps to critical. More shocks follow every minute or so.',
  },
  institutional_execution: {
    summary: 'Big funds trade large amounts, sliced into many small orders.',
    watch: 'Look for unusually large orders and steady one-way trading.',
  },
  volatility_spike: {
    summary: 'News moves the price sharply up, then sharply down.',
    watch: 'Watch for the jumps at 09:31 and 09:32.',
  },
  spoofing_stress: {
    summary: 'Cheating bots show large orders they plan to cancel, to trick the others.',
    watch: 'Look for large orders that appear and disappear.',
  },
  close_auction: {
    summary: 'The last stretch of the day: more orders waiting and more big funds trading.',
    watch: 'More orders are waiting than in a normal session.',
  },
};

export type StoryTone = 'learning' | 'calm' | 'watch' | 'danger';
export interface Story { tone: StoryTone; title: string; detail: string }

/** One plain sentence about the market right now, built only from what the detector and the book report. */
export function marketStory(data: MarketUpdate, now: { spreadRatio: number | null; lastWarning: string | null }): Story {
  const prediction = data.liquidity_prediction;
  if (data.session_phase === 'PREOPEN') {
    return { tone: 'learning', title: 'Waiting for the opening bell', detail: 'Buyers and sellers are placing orders. Nothing trades until the market opens.' };
  }
  if (!prediction || prediction.method === 'calibrating') {
    return { tone: 'learning', title: 'Learning what normal looks like', detail: 'SENTINEL watches the first minute of trading before it starts to judge.' };
  }
  const depth = prediction.features.depth_ratio;
  const spread = prediction.features.spread_ratio ?? now.spreadRatio;
  if (prediction.method === 'shock_rule') {
    if (!(data.spread > 0)) {
      return { tone: 'danger', title: 'Liquidity shock: one side of the market is empty', detail: 'There is nobody to trade with on that side right now.' };
    }
    if ((spread ?? 1) < 2.5 && (depth ?? 1) > 0.5) {
      return { tone: 'danger', title: 'The shock is passing', detail: 'Orders are coming back. The alarm stays on until the market has been calm for 10 seconds.' };
    }
    const facts = [
      spread != null && spread >= 1.5 ? `the gap between buyers and sellers is ${num(spread, 1)}× its usual size` : '',
      depth != null && depth < 0.9 ? `only ${pct(depth)} of the usual orders are waiting` : '',
    ].filter(Boolean).join(' and ');
    return { tone: 'danger', title: 'Liquidity shock: orders are disappearing', detail: facts ? `Right now ${facts}. Trading is expensive.` : 'Trading right now is expensive.' };
  }
  const chance = `SENTINEL puts the chance of a liquidity shock in the next ${prediction.horizon_seconds} ${data.replay ? 'steps' : 'seconds'} at ${prediction.stress_score < 0.01 ? 'under 1%' : pct(prediction.stress_score)}.`;
  if (prediction.warning_level === 'critical' || prediction.warning_level === 'warning') return { tone: 'danger', title: 'Trouble is likely soon', detail: chance };
  if (prediction.warning_level === 'caution') return { tone: 'watch', title: 'The market is getting nervous', detail: chance };
  return {
    tone: 'calm',
    title: now.lastWarning ? 'Calm again' : 'The market is calm',
    detail: now.lastWarning ? `The last warning was at ${now.lastWarning}. ${chance}` : `Plenty of buyers and sellers are waiting. ${chance}`,
  };
}

const SEVERITY: Record<StoryTone, number> = { learning: 0, calm: 0, watch: 1, danger: 2 };
const HOLD_MS = 2500;
export interface ShownStory { story: Story; since: number }

/** Worse news shows at once; better news waits until the current headline has been up long enough to read. */
export function steadyStory(shown: ShownStory | null, next: Story, now: number): ShownStory {
  if (!shown) return { story: next, since: now };
  if (next.title === shown.story.title) return { story: next, since: shown.since };
  if (SEVERITY[next.tone] > SEVERITY[shown.story.tone] || now - shown.since >= HOLD_MS) return { story: next, since: now };
  return shown;
}
