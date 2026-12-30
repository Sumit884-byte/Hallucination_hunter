// background/service-worker.ts - MV3 service worker
import { api, getErrorMessage } from '../shared/api';
import { storage } from '../shared/storage';
import { VerificationMode, VerificationResult } from '../shared/types';

const MENU_SELECTION = 'hh-verify-selection';
const MENU_PAGE = 'hh-verify-page';
const AI_PAGES = ['https://chat.openai.com/*', 'https://chatgpt.com/*', 'https://claude.ai/*', 'https://gemini.google.com/*', 'https://www.perplexity.ai/*'];
const MIN_LENGTH = 20;
const MAX_LENGTH = 50000;

let autoOpen = true;   // cached: opening the panel must happen at once, during the click
let running = 0;

async function applySettings(): Promise<void> {
  const settings = await api.getSettings();
  autoOpen = settings.autoOpenSidePanel;
  // Reading lastError quietly covers the moment before the menu exists.
  chrome.contextMenus.update(MENU_PAGE, { visible: settings.verifyPageEnabled }, () => void chrome.runtime.lastError);
}

chrome.runtime.onInstalled.addListener(async ({ reason }) => {
  await chrome.contextMenus.removeAll();
  chrome.contextMenus.create({ id: MENU_SELECTION, title: 'Check this text for errors', contexts: ['selection'] });
  chrome.contextMenus.create({ id: MENU_PAGE, title: 'Check the latest AI answer', contexts: ['page'], documentUrlPatterns: AI_PAGES });
  await applySettings();
  if (reason === 'install') chrome.tabs.create({ url: chrome.runtime.getURL('src/popup/welcome.html') });
});
chrome.storage.onChanged.addListener((changes) => { if (changes.hh_settings) applySettings(); });
applySettings();

function openPanel(tabId?: number): void {
  if (autoOpen && tabId) chrome.sidePanel.open({ tabId }).catch(() => {});
}

chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (!tab?.id) return;
  openPanel(tab.id);
  if (info.menuItemId === MENU_SELECTION) check(info.selectionText || '').catch(() => {});
  else checkPage(tab.id);
});

chrome.commands.onCommand.addListener((command, tab) => {
  if (command !== 'verify-selection' || !tab?.id) return;
  openPanel(tab.id);
  readFromTab(tab.id, () => window.getSelection()?.toString() || '').then((text) => check(text || '')).catch(() => {});
});

chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.id !== chrome.runtime.id) return;
  if (message.type === 'VERIFY_TEXT') {
    openPanel(sender.tab?.id);
    check(String(message.text || ''), message.mode).then(
      (result) => respond({ success: true, result }),
      (error) => respond({ success: false, error: getErrorMessage(error) }),
    );
    return true;
  }
  if (message.type === 'VERIFY_PAGE' && message.tabId) checkPage(message.tabId);
  if (message.type === 'OPEN_SIDE_PANEL') openPanel(sender.tab?.id);
});

/** Current state is stored, so the panel shows it whenever it opens. */
async function publish(state: Record<string, unknown>): Promise<void> {
  await chrome.storage.session.set({ hh_current: { ...state, at: Date.now() } });
}

async function check(raw: string, mode?: VerificationMode): Promise<VerificationResult | undefined> {
  const id = ++running;
  const text = raw.trim();
  const settings = await api.getSettings();
  try {
    if (text.length < MIN_LENGTH) throw new Error(`Select at least ${MIN_LENGTH} characters.`);
    if (text.length > MAX_LENGTH) throw new Error('That text is too long. Select a smaller part.');
    await publish({ status: 'loading' });
    const result = await api.verify(
      { text, mode: mode || settings.defaultMode, source_type: 'extension' },
      (event) => { if (id === running) publish({ status: 'loading', event }); },
    );
    await storage.saveVerification(result);
    if (id === running) await publish({ status: 'complete', result });
    if (settings.showNotifications) {
      notify('Check finished', result.total_claims
        ? `${result.verified} supported, ${result.false} contradicted, ${result.unverifiable} without enough evidence`
        : 'No checkable claims were found.');
    }
    return result;
  } catch (error) {
    if (id === running) await publish({ status: 'error', message: getErrorMessage(error) });
    if (settings.showNotifications) notify('Check failed', getErrorMessage(error));
    throw error;
  }
}

function notify(title: string, message: string): void {
  chrome.notifications.create({ type: 'basic', iconUrl: chrome.runtime.getURL('assets/icons/icon48.png'), title, message });
}

async function readFromTab<T>(tabId: number, func: () => T): Promise<T | undefined> {
  const [frame] = await chrome.scripting.executeScript({ target: { tabId }, func }).catch(() => []);
  return frame?.result as T | undefined;
}

async function checkPage(tabId: number): Promise<void> {
  const text = await readFromTab(tabId, () => {
    const selectors = ['[data-message-author-role="assistant"]', '.font-claude-message, [data-testid="assistant-message"]',
      '.model-response-text, [data-response-index]', '[data-testid="answer-content"], .prose'];
    for (const s of selectors) {
      const found = [...document.querySelectorAll<HTMLElement>(s)].map((e) => e.innerText.trim()).filter((t) => t.length > 50);
      if (found.length) return found[found.length - 1];
    }
    return '';
  });
  if (!text) { await publish({ status: 'error', message: 'No AI answer was found on this page. Select the text and try again.' }); return; }
  await check(text).catch(() => {});
}
