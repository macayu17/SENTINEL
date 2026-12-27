import { getApiBaseUrl } from '@/lib/runtime-config';
import type {
  SimulationReport,
  SandboxCreateRequest,
  SandboxPreset,
  SandboxScenario,
  HistoricalDataset,
} from '@/types/api';

export type {
  LatencyMode,
  SandboxCreateRequest,
  SandboxPreset,
  SandboxScenario,
  HistoricalDataset,
  SimulationReport,
} from '@/types/api';

// For requests that are safe to repeat: reads and the CSV import. On a lossy network one request can hang while a fresh one is answered at
// once. The last try has no time limit, so a slow answer still arrives.
async function fetchWithRetry(url: string, init?: RequestInit, limitMs = 5000): Promise<Response> {
  for (const limit of [limitMs, limitMs]) {
    try {
      const response = await fetch(url, { ...init, signal: AbortSignal.timeout(limit) });
      return new Response(await response.blob(), response);
    } catch {
      // try again on a new connection
    }
  }
  return fetch(url, init);
}

class SentinelAPI {
  async request<T>(path: string, options?: RequestInit, retryAfterMs?: number): Promise<T> {
    const baseUrl = getApiBaseUrl();
    const url = `${baseUrl}${path}`;
    let response: Response;

    try {
      const init = { ...options, headers: { 'Content-Type': 'application/json', ...options?.headers } };
      response = await (options?.method && !retryAfterMs ? fetch(url, init) : fetchWithRetry(url, init, retryAfterMs));
    } catch {
      throw new Error(
        `Backend unavailable at ${baseUrl}. Start it with: py -3.11 -m uvicorn src.api.main:app --host 127.0.0.1 --port 8000`,
      );
    }

    if (!response.ok) {
      let detail = `${response.status} ${response.statusText}`;
      try {
        const payload = await response.json() as { detail?: string; error?: string };
        detail = payload.detail ?? payload.error ?? detail;
      } catch {
        // keep status text fallback
      }
      throw new Error(detail);
    }
    return response.json();
  }

  async health() {
    return this.request<{
      status: string;
      simulation_active: boolean;
      connected_clients: number;
    }>('/api/health');
  }

  async stopSimulation() {
    return this.request<{ status: string; report_available: boolean }>('/api/simulation/stop', { method: 'POST' });
  }

  async getSandboxPresets() {
    return this.request<Record<string, SandboxPreset>>('/api/sandbox/presets');
  }

  async getSandboxScenarios() {
    return this.request<{ scenarios: SandboxScenario[] }>('/api/sandbox/scenarios');
  }

  async getHistoricalDatasets() {
    return this.request<{ datasets: HistoricalDataset[] }>('/api/historical/datasets');
  }

  async importHistoricalCsv(file: File) {
    return this.request<HistoricalDataset>(`/api/historical/import?filename=${encodeURIComponent(file.name)}`, {
      method: 'POST', headers: { 'Content-Type': 'text/csv' }, body: file,
    }, 10_000);
  }

  async createSandbox(config: SandboxCreateRequest) {
    return this.request<{
      status: string;
      preset: string;
      agents: number;
      oracle_enabled: boolean;
      speed: number;
      scenario: string;
      historical_dataset_id?: string | null;
      historical_points?: number;
    }>('/api/sandbox/create', {
      method: 'POST',
      body: JSON.stringify(config),
    });
  }

  async setSandboxSpeed(speed: number) {
    return this.request<{ speed: number }>('/api/sandbox/speed', {
      method: 'PUT',
      body: JSON.stringify({ speed }),
    });
  }

  async setPaused(paused: boolean) {
    return this.request<{ paused: boolean }>('/api/sandbox/pause', { method: 'PUT', body: JSON.stringify({ paused }) });
  }

  async exportSimulation() {
    return this.request<Record<string, unknown>>('/api/simulation/export');
  }

  async getSimulationReport() {
    return this.request<SimulationReport>('/api/simulation/report');
  }

  async downloadSimulationReportPdf() {
    const response = await fetchWithRetry(`${getApiBaseUrl()}/api/simulation/report.pdf`);
    if (!response.ok) throw new Error(`API error: ${response.status} ${response.statusText}`);
    return response.blob();
  }
}

export const api = new SentinelAPI();
