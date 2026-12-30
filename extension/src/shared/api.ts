// shared/api.ts - Backend API client for the extension
import { VerifyRequest, VerificationResult, ProgressEvent, ExtensionSettings } from './types';

const SETTINGS_KEY = 'hh_settings';
export const SITE_URL = 'https://truthlayer-quotes.vercel.app';
export const DEFAULT_SETTINGS: ExtensionSettings = {
  apiUrl: `${SITE_URL}/api/v1`,
  apiKey: '',
  llmKey: '',
  defaultMode: 'quick',
  autoOpenSidePanel: true,
  showNotifications: true,
  verifyPageEnabled: true,
};

export class APIError extends Error {}

export const getErrorMessage = (error: unknown): string => {
  if (error instanceof TypeError) return 'Could not reach the checker. Check your connection and the API address in Settings.';
  return error instanceof Error ? error.message : 'An unexpected error occurred.';
};

async function getSettings(): Promise<ExtensionSettings> {
  // Local, not sync: keys stay on this device.
  const stored = await chrome.storage.local.get(SETTINGS_KEY);
  return { ...DEFAULT_SETTINGS, ...stored[SETTINGS_KEY] };
}

async function send(path: string, init: RequestInit = {}): Promise<Response> {
  const settings = await getSettings();
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  if (settings.apiKey) headers['X-API-Key'] = settings.apiKey;
  if (settings.llmKey) headers['X-LLM-Key'] = settings.llmKey;
  const response = await fetch(`${settings.apiUrl.replace(/\/+$/, '')}${path}`, { ...init, headers });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new APIError(typeof body.detail === 'string' ? body.detail : `The check failed (${response.status}).`);
  }
  return response;
}

export const api = {
  getSettings,
  async saveSettings(changes: Partial<ExtensionSettings>): Promise<void> {
    await chrome.storage.local.set({ [SETTINGS_KEY]: { ...(await getSettings()), ...changes } });
  },
  async health(): Promise<Record<string, string>> {
    return (await send('/health')).json();
  },

  /** Verify text, reporting progress, and return the finished report. */
  async verify(request: VerifyRequest, onProgress: (e: ProgressEvent) => void): Promise<VerificationResult> {
    const response = await send('/verify/stream', { method: 'POST', body: JSON.stringify(request) });
    const reader = response.body!.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    for (;;) {
      const { done, value } = await reader.read();
      if (done) throw new APIError('The check stopped early. Try a shorter text.');
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() || '';
      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        const event = JSON.parse(line.slice(6)) as ProgressEvent;
        if (event.event === 'error') throw new APIError(String(event.data.message || 'The check failed.'));
        if (event.event === 'complete') return toResult(event.data as any);
        onProgress(event);
      }
    }
  },
};

/** The stream sends the agent's own report; give it the shape of the REST reply. */
function toResult(report: any): VerificationResult {
  return {
    ...report,
    verification_id: crypto.randomUUID(),
    status: 'complete',
    trust_score: report.trust_score ?? undefined,
    created_at: new Date().toISOString(),
    claims: (report.claims || []).map((c: any, i: number) => ({
      id: c.id || `claim_${i}`, claim_index: i, text: c.text, claim_type: c.type, importance: c.importance,
      verdict: c.verdict, confidence: c.confidence, severity: c.severity, reasoning: c.reasoning,
      correction: c.correction || undefined, correction_evidence: c.correction_evidence || undefined,
      evidence: (c.sources || []).slice(0, 4).map((s: any, j: number) => ({
        id: `${i}_${j}`, snippet: s.quote || String(s.content || '').slice(0, 400), quoted: Boolean(s.quote), stance: s.stance,
        source: {
          id: s.url, url: s.url, title: s.title, quality_score: s.quality_score,
          quality_reasons: s.quality_reasons, source_type: s.source_type,
        },
      })),
    })),
  };
}
