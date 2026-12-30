// shared/storage.ts - Storage utilities for the extension
import { VerificationResult } from './types';

const STORAGE_KEYS = {
  HISTORY: 'hh_history',
  MAX_HISTORY_ITEMS: 100,
} as const;

export const storage = {
  async getHistory(): Promise<VerificationResult[]> {
    const result = await chrome.storage.local.get(STORAGE_KEYS.HISTORY);
    return result[STORAGE_KEYS.HISTORY] || [];
  },

  async saveVerification(verification: VerificationResult): Promise<void> {
    const history = await this.getHistory();
    // Remove existing if same ID (update)
    const filtered = history.filter(v => v.verification_id !== verification.verification_id);
    // Add new at beginning
    const updated = [verification, ...filtered].slice(0, STORAGE_KEYS.MAX_HISTORY_ITEMS);
    await chrome.storage.local.set({ [STORAGE_KEYS.HISTORY]: updated });
  },

  async deleteVerification(id: string): Promise<void> {
    const history = await this.getHistory();
    const filtered = history.filter(v => v.verification_id !== id);
    await chrome.storage.local.set({ [STORAGE_KEYS.HISTORY]: filtered });
  },

  async clearHistory(): Promise<void> {
    await chrome.storage.local.remove(STORAGE_KEYS.HISTORY);
  },
};
