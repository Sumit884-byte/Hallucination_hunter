// popup/popup.js - Extension Popup Script
import { api, getErrorMessage, SITE_URL } from '../shared/api';
import { storage } from '../shared/storage';

// ─── DOM Elements ───────────────────────────────────────────────────
const elements = {
  statusIndicator: document.getElementById('status-indicator'),
  statusDot: document.querySelector('.status-dot'),
  statusText: document.querySelector('.status-text'),
  verifyText: document.getElementById('verify-text'),
  charCount: document.getElementById('char-count'),
  verifyMode: document.getElementById('verify-mode'),
  verifyBtn: document.getElementById('verify-btn'),
  btnText: document.querySelector('.btn-text'),
  btnLoader: document.querySelector('.btn-loader'),
  errorMessage: document.getElementById('error-message'),
  recentSection: document.getElementById('recent-section'),
  recentCard: document.getElementById('recent-card'),
  verifySelectionBtn: document.getElementById('verify-selection-btn'),
  verifyPageBtn: document.getElementById('verify-page-btn'),
  openSidepanelBtn: document.getElementById('open-sidepanel-btn'),
  openDashboardBtn: document.getElementById('open-dashboard-btn'),
  viewFullBtn: document.getElementById('view-full-btn'),
  settingsLink: document.getElementById('settings-link'),
  helpLink: document.getElementById('help-link'),
};

// ─── State ──────────────────────────────────────────────────────────
let settings = null;
let recentVerification = null;
let currentTab = null; // known up front: the panel only opens during a click

// ─── Constants ──────────────────────────────────────────────────────
const TRUST_SCORE_CONFIG = (score) => {
  if (score >= 80) return { label: 'High Trust', color: '#10B981' };
  if (score >= 60) return { label: 'Moderate Trust', color: '#F59E0B' };
  if (score >= 40) return { label: 'Low Trust', color: '#F97316' };
  return { label: 'Unreliable', color: '#EF4444' };
};

const VERDICT_COLORS = {
  VERIFIED: '#10B981',
  FALSE: '#EF4444',
  UNVERIFIABLE: '#F59E0B',
};

// ─── Initialization ─────────────────────────────────────────────────
async function init() {
  [currentTab] = await chrome.tabs.query({ active: true, currentWindow: true });
  await loadSettings();
  await loadRecentVerification();
  setupEventListeners();
  checkConnection();
  renderRecentVerification();
}

async function loadSettings() {
  settings = await api.getSettings();
  elements.verifyMode.value = settings.defaultMode || 'standard';
}

async function loadRecentVerification() {
  const history = await storage.getHistory();
  if (history.length > 0) {
    recentVerification = history[0];
  }
}

function setupEventListeners() {
  // Text input
  elements.verifyText.addEventListener('input', handleTextInput);

  // Verify button
  elements.verifyBtn.addEventListener('click', handleVerify);

  // Quick actions
  elements.verifySelectionBtn.addEventListener('click', handleVerifySelection);
  elements.verifyPageBtn.addEventListener('click', handleVerifyPage);
  elements.openSidepanelBtn.addEventListener('click', handleOpenSidepanel);
  elements.openDashboardBtn.addEventListener('click', handleOpenDashboard);
  elements.viewFullBtn.addEventListener('click', handleViewFull);
  elements.settingsLink.addEventListener('click', handleOpenSettings);
  elements.helpLink.addEventListener('click', handleOpenHelp);
}

async function checkConnection() {
  try {
    const health = await api.health();
    setConnectionStatus(health.status === 'ok', health.status === 'ok' ? 'Connected' : 'Degraded');
  } catch (error) {
    setConnectionStatus(false, 'Offline');
  }
}

function setConnectionStatus(connected, text) {
  elements.statusDot.style.background = connected ? '#10B981' : '#EF4444';
  elements.statusText.textContent = text;
}

// ─── Event Handlers ─────────────────────────────────────────────────
function handleTextInput() {
  const text = elements.verifyText.value;
  const count = text.length;
  elements.charCount.textContent = count.toLocaleString();
  elements.verifyBtn.disabled = count === 0 || count > 50000;
  hideError();
}

async function handleVerify() {
  const text = elements.verifyText.value.trim();
  if (!text || text.length < 20) {
    showError('Please enter at least 20 characters');
    return;
  }
  if (text.length > 50000) {
    showError('Text too long (max 50,000 characters)');
    return;
  }

  openPanel();
  chrome.runtime.sendMessage({ type: 'VERIFY_TEXT', text, mode: elements.verifyMode.value });
  window.close();
}

function openPanel() {
  if (currentTab?.id) chrome.sidePanel.open({ tabId: currentTab.id }).catch(() => {});
}

async function handleVerifySelection() {
  if (!currentTab?.id) return;
  openPanel();
  try {
    const [frame] = await chrome.scripting.executeScript({
      target: { tabId: currentTab.id },
      func: () => window.getSelection()?.toString() || '',
    });
    chrome.runtime.sendMessage({ type: 'VERIFY_TEXT', text: frame?.result || '', mode: settings.defaultMode });
    window.close();
  } catch {
    showError('Chrome does not allow reading this page. Paste the text above instead.');
  }
}

function handleVerifyPage() {
  if (!currentTab?.id) return;
  openPanel();
  chrome.runtime.sendMessage({ type: 'VERIFY_PAGE', tabId: currentTab.id });
  window.close();
}

function handleOpenSidepanel() {
  openPanel();
  window.close();
}

function handleOpenDashboard() {
  chrome.tabs.create({ url: SITE_URL });
  window.close();
}

async function handleViewFull() {
  openPanel();
  if (recentVerification) {
    await chrome.storage.session.set({ hh_current: { status: 'complete', result: recentVerification, at: Date.now() } });
  }
  window.close();
}

async function handleOpenSettings(e) {
  e.preventDefault();
  openPanel();
  await chrome.storage.session.set({ hh_current: { status: 'settings', at: Date.now() } });
  window.close();
}

function handleOpenHelp(e) {
  e.preventDefault();
  chrome.tabs.create({ url: 'https://github.com/Sumit884-byte/Hallucination_hunter#readme' });
  window.close();
}

// ─── Rendering ──────────────────────────────────────────────────────
function renderRecentVerification() {
  if (!recentVerification) {
    elements.recentSection.style.display = 'none';
    return;
  }

  const result = recentVerification;
  const config = result.trust_score == null
    ? { label: 'Not judged', color: '#6B7280' } : TRUST_SCORE_CONFIG(result.trust_score);

  elements.recentCard.innerHTML = `
    <div class="recent-score" style="border-color: ${config.color}40;">
      <span class="score-value" style="color: ${config.color};">${result.trust_score ?? '—'}</span>
      <span class="score-label">${config.label}</span>
    </div>
    <div class="recent-breakdown">
      <span class="breakdown-item verified">✅ ${result.verified}</span>
      <span class="breakdown-item false">❌ ${result.false}</span>
      <span class="breakdown-item unverifiable">❓ ${result.unverifiable}</span>
    </div>
    <div class="recent-meta">
      ${result.total_claims} claims · ${Math.round((result.processing_time_ms ?? 0) / 1000)}s
    </div>
  `;
}

// ─── Helpers ────────────────────────────────────────────────────────
function showError(message) {
  elements.errorMessage.textContent = message;
  elements.errorMessage.classList.remove('hidden');
}

function hideError() {
  elements.errorMessage.classList.add('hidden');
}

// ─── Start ──────────────────────────────────────────────────────────
init();