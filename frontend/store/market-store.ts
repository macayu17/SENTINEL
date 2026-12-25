import { create } from 'zustand';
import type { MarketUpdate } from '@/types/market';

interface MarketStore {
  marketData: MarketUpdate | null;
  /** Every update since the last screen refresh, oldest first; marketData is the newest of them. */
  batch: MarketUpdate[];
  connected: boolean;
  simulationRunning: boolean;

  setMarketData: (batch: MarketUpdate[]) => void;
  setConnected: (connected: boolean) => void;
  resetSimulationData: () => void;
  setSimulationRunning: (running: boolean) => void;
}

export const useMarketStore = create<MarketStore>((set) => ({
  marketData: null,
  batch: [],
  connected: false,
  simulationRunning: false,

  setMarketData: (batch) => set({ marketData: batch.at(-1) ?? null, batch }),
  setConnected: (connected) => set({ connected }),
  resetSimulationData: () => set({ marketData: null, batch: [], simulationRunning: false }),
  setSimulationRunning: (running) => set({ simulationRunning: running }),
}));
