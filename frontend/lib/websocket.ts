'use client';

import { useEffect, useRef, useCallback } from 'react';
import { useMarketStore } from '@/store/market-store';
import type { MarketUpdate } from '@/types/market';
import { getWsBaseUrl } from '@/lib/runtime-config';

const MAX_RETRIES = 5;
const HANDSHAKE_TIMEOUT_MS = 4000;
/** A fast run sends far more updates than a person can read: redraw ten times a second and keep them all. */
const REFRESH_MS = 90;
const SILENCE_TIMEOUT_MS = 3000; // the slowest session still sends one update a second

function finiteNumber(value: unknown, fallback: number): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

function normalizeMarketUpdate(data: Partial<MarketUpdate>): MarketUpdate {
  return {
    type: 'market_update',
    venue: data.venue ?? 'NASDAQ',
    timestamp: finiteNumber(data.timestamp, 0),
    price: finiteNumber(data.price, 0),
    spread: finiteNumber(data.spread, 0),
    depth: finiteNumber(data.depth, 0),
    order_book: data.order_book ?? { bids: [], asks: [] },
    liquidity_prediction: data.liquidity_prediction ?? null,
    large_order_detection: data.large_order_detection ?? null,
    nse_forecast: data.nse_forecast ?? null,
    replay: data.replay ?? null,
    agent_metrics: data.agent_metrics ?? {},
    step: finiteNumber(data.step, 0),
    paused: data.paused ?? false,
    volatility: finiteNumber(data.volatility, 0),
    session_phase: data.session_phase ?? 'CONTINUOUS',
    activity_multiplier: finiteNumber(data.activity_multiplier, 1),
    scenario: data.scenario ?? {
      name: 'normal',
      label: 'Normal Session',
      description: '',
      phase: 'ACTIVE',
    },
    latency_mode: data.latency_mode ?? 'DETERMINISTIC',
    events: data.events ?? [],
    order_flow: data.order_flow,
    recent_orders: data.recent_orders ?? [],
    oracle: data.oracle,
  };
}

export function useMarketWebSocket() {
  const wsRef = useRef<WebSocket | null>(null);
  const retriesRef = useRef(0);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const flushHandleRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pendingRef = useRef<MarketUpdate[]>([]);
  const flushedAtRef = useRef(0);
  const manuallyClosedRef = useRef(false);

  const setMarketData = useMarketStore((s) => s.setMarketData);
  const setConnected = useMarketStore((s) => s.setConnected);

  const flushLatestUpdate = useCallback(() => {
    flushHandleRef.current = null;
    const batch = pendingRef.current;
    if (batch.length) {
      pendingRef.current = [];
      flushedAtRef.current = performance.now();
      setMarketData(batch);
    }
  }, [setMarketData]);

  const scheduleFlush = useCallback(() => {
    if (flushHandleRef.current) {
      return;
    }

    flushHandleRef.current = setTimeout(flushLatestUpdate, Math.max(0, REFRESH_MS - (performance.now() - flushedAtRef.current)));
  }, [flushLatestUpdate]);

  const cancelScheduledFlush = useCallback(() => {
    const handle = flushHandleRef.current;
    if (!handle) {
      return;
    }

    clearTimeout(handle);
    flushHandleRef.current = null;
  }, []);

  const connect = useCallback(() => {
    if (
      wsRef.current?.readyState === WebSocket.OPEN ||
      wsRef.current?.readyState === WebSocket.CONNECTING
    ) {
      return;
    }

    try {
      manuallyClosedRef.current = false;
      const ws = new WebSocket(`${getWsBaseUrl()}/ws`);
      wsRef.current = ws;

      // On a lossy network a socket can hang for a minute, while opening or mid-session.
      // Replace it with a fresh one; if a socket opens after all, its onopen closes it.
      const replaceSocket = () => {
        if (wsRef.current !== ws) return;
        wsRef.current = null;
        if (ws.readyState === WebSocket.OPEN) ws.close();
        connect();
      };
      setTimeout(() => {
        if (ws.readyState === WebSocket.CONNECTING) replaceSocket();
      }, HANDSHAKE_TIMEOUT_MS);
      let silenceTimer: ReturnType<typeof setTimeout> | undefined;

      ws.onopen = () => {
        if (wsRef.current !== ws) {
          ws.close(); // the page moved on while this socket was still connecting
          return;
        }
        setConnected(true);
        retriesRef.current = 0;
      };

      ws.onmessage = (event) => {
        if (ws.readyState === WebSocket.OPEN) ws.send('ok'); // lets the server skip ahead when this link is slow
        try {
          const data = JSON.parse(event.data) as Partial<MarketUpdate>;
          if (data.type === 'market_update') {
            pendingRef.current.push(normalizeMarketUpdate(data));
            scheduleFlush();
            clearTimeout(silenceTimer);
            silenceTimer = setTimeout(replaceSocket, SILENCE_TIMEOUT_MS);
          }
        } catch {
          // ignore malformed messages
        }
      };

      ws.onclose = () => {
        clearTimeout(silenceTimer);
        if (wsRef.current !== ws) return; // a newer socket owns the connection state
        setConnected(false);
        wsRef.current = null;

        if (!manuallyClosedRef.current && retriesRef.current < MAX_RETRIES) {
          const delay = Math.min(1000 * Math.pow(2, retriesRef.current), 16000);
          retriesRef.current++;
          timerRef.current = setTimeout(connect, delay);
        }
      };

      ws.onerror = () => {
        // Let the browser and onclose handler manage a failed handshake.
        // Calling close() here can race with CONNECTING and emit
        // "closed before the connection is established".
      };
    } catch {
      setConnected(false);
    }
  }, [scheduleFlush, setConnected]);

  const disconnect = useCallback(() => {
    manuallyClosedRef.current = true;
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    cancelScheduledFlush();
    pendingRef.current = [];
    if (wsRef.current) {
      // close() on a CONNECTING WebSocket is browser implementation-dependent
      // and can surface "closed before the connection is established", so
      // onopen closes it instead.
      if (wsRef.current.readyState === WebSocket.OPEN) {
        wsRef.current.close();
      } else if (wsRef.current.readyState !== WebSocket.CONNECTING) {
        wsRef.current.close();
      }
    }
    wsRef.current = null;
    setConnected(false);
  }, [cancelScheduledFlush, setConnected]);

  useEffect(() => {
    connect();
    return () => disconnect();
  }, [connect, disconnect]);

  return { connect, disconnect };
}
