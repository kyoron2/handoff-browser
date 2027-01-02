/* ==========================================================================
   Core State Store — Centralized State, v2 Sanitized Cache & Dirty Tracking
   ========================================================================== */

import { api } from './api.js';
import { $, t, toast } from './utils.js';

// v2 only stores non-sensitive display fields; v1 (full plaintext snapshot) is purged on boot.
export const STATE_CACHE_KEY = 'handoff_state_cache_v2';
export const LEGACY_STATE_CACHE_KEYS = ['handoff_state_cache_v1'];

export const CACHED_ACCOUNT_FIELDS = [
  'id', 'label', 'color', 'pinned', 'running', 'tags', 'browser',
  'has_totp', 'has_password', 'has_backup_codes', 'has_extra_keys',
  'playbooks_count', 'size_mb', 'quick_urls',
  'proxy_profile_id', 'last_opened_at', 'open_count',
];
export const CACHED_SETTING_FIELDS = ['flclash_host', 'flclash_port', 'default_browser'];

// Form fields the 5s poll must not overwrite while they hold unsaved edits.
export const DIRTY_TRACKED_FIELDS = [
  'setHost', 'setPort', 'setClipSec',
  'setRouterFallback', 'setRouterPatterns', 'setDataDirInput', 'syncFolderInput',
];

export const store = {
  state: {
    accounts: [],
    settings: {},
    flclash_online: false,
    running_count: 0,
    autostart: false,
    router_registered: false,
    sync_configured: false,
    sync_has_passphrase: false,
    sync_last_at: 0,
  },
  hasInitialStateLoaded: false,
  // True only once a live /api/state response has been applied (not just the cache).
  stateIsFresh: false,
  // refreshState ordering: drop responses older than the last applied one.
  refreshSeq: 0,
  refreshAppliedSeq: 0,
  refreshInFlight: 0,
  // TOTP-expiry triggered refresh backoff (avoid a request storm while backend is down).
  totpRefreshNotBefore: 0,
  totpRefreshBackoffMs: 0,

  dirtyFields: new Set(),
  syncAutoDirty: false,
  syncAutoLocal: false,

  activeView: 'accounts',
  activeFilter: (() => {
    try {
      return localStorage.getItem('handoff_accounts_filter') || 'all';
    } catch {
      return 'all';
    }
  })(), // 'all' | 'running' | 'pinned' | 'tag:<name>'
  accountsSortBy: (() => {
    try {
      const s = localStorage.getItem('handoff_accounts_sort');
      return ['pinned', 'running', 'recent', 'frequency', 'name'].includes(s) ? s : 'pinned';
    } catch {
      return 'pinned';
    }
  })(),
  proxyProfiles: [],
  workspaceSets: [],
  workspaceSetsLoaded: false,
  renderedAccountIds: [],
  accountsViewMode: (() => {
    try {
      const v = localStorage.getItem('handoff_accounts_view');
      return v === 'list' ? 'list' : 'card';
    } catch {
      return 'card';
    }
  })(),
  searchQuery: '',
  openMenuAccId: null,
  openGuardAccId: null,
  multiSelectMode: false,
  selectedAccountIds: new Set(),
  editingNoteAccId: null,

  // Agent Unified MCP state
  unifiedMcpData: null,
  unifiedMcpTab: 'antigravity_json',

  // Drawer state
  drawerAccountId: null,
  drawerSecretsCache: null,
  drawerPassVisible: false,
  drawerBackupVisible: false,
  drawerExtraVisible: false,
  drawerBackdropMouseDown: false,
  drawerPlaybooksCache: [],
  drawerActiveTab: 'creds',
  drawerProxyMode: 'inherit', // 'inherit' | 'direct' | 'custom'
  drawerProxyHasAuth: false,
  drawerOriginalProxyUrl: '',
  drawerProxyTestSeq: 0,

  // Card credential strip: brief "copied" feedback, keyed by `${id}:${field}`
  copiedUntil: {},

  // Official login state
  olProfileId: null,
  olBrowser: 'edge',
  olPollTimer: null,

  // Per-account MCP / CDP modal state & cache
  cdpAccountId: null,
  cdpData: null,
  cdpActiveTab: 'claude_code',
  cdpModalCache: {},

  // TOTP live countdown tracking & DOM diff guard
  lastStateFetchMs: Date.now(),
  lastAccountsHtml: null,
  lastFilterBarHtml: null,
};

// UI render hooks registered once by main.js (keeps core/state.js free of view imports)
const hooks = {
  renderAccountsSkeleton: () => {},
  applyDynamicStateTexts: () => {},
  syncAutostartSwitches: () => {},
  renderAccounts: () => {},
  renderAgentActiveCdp: () => {},
  renderTryPrompt: () => {},
  refreshDrawerDynamicMeta: () => {},
};

export function registerStateHooks(partial) {
  Object.assign(hooks, partial);
}

export function getElapsedSeconds() {
  return Math.floor((Date.now() - store.lastStateFetchMs) / 1000);
}

export function markDirty(id) {
  store.dirtyFields.add(id);
}

// Clear dirty flags only for fields whose value still equals what was just saved,
// so typing that happened while the save was in flight is not lost.
export function clearDirty(snapshot) {
  for (const [id, val] of Object.entries(snapshot)) {
    const el = $(id);
    if (!el || el.value === val) store.dirtyFields.delete(id);
  }
}

export function snapshotFields(ids) {
  const out = {};
  for (const id of ids) {
    const el = $(id);
    if (el) out[id] = el.value;
  }
  return out;
}

export function applyStateToUI(nextState) {
  store.state = nextState || store.state;
  store.lastStateFetchMs = Date.now();

  hooks.applyDynamicStateTexts();
  hooks.syncAutostartSwitches();

  const unregBtn = $('routerUnregisterBtn');
  if (unregBtn) unregBtn.disabled = !Boolean(store.state.router_registered);

  if (!store.syncAutoDirty) {
    store.syncAutoLocal = Boolean(store.state.settings && store.state.settings.sync_auto === '1');
  }
  const syncAutoSw = $('syncAutoSwitch');
  if (syncAutoSw) {
    syncAutoSw.classList.toggle('on', store.syncAutoLocal);
    syncAutoSw.setAttribute('aria-checked', String(store.syncAutoLocal));
  }

  const s = store.state.settings || {};
  const dataDirStr = typeof store.state.data_dir === 'string'
    ? store.state.data_dir
    : (store.state.data_dir && store.state.data_dir.current) || '';
  const dataDirCustom = typeof store.state.data_dir_custom === 'boolean'
    ? store.state.data_dir_custom
    : Boolean(store.state.data_dir && store.state.data_dir.is_custom);

  const fieldMap = {
    setHost: s.flclash_host,
    setPort: s.flclash_port,
    setBrowser: s.default_browser,
    setClipSec: s.clipboard_clear_sec,
    setMaxWindows: s.max_active_windows ?? '0',
    setRouterFallback: s.router_fallback_browser || 'edge',
    setRouterPatterns: s.router_patterns ?? '',
    syncFolderInput: s.sync_folder ?? '',
    setDataDirInput: dataDirStr,
  };
  for (const [id, val] of Object.entries(fieldMap)) {
    const el = $(id);
    if (el && document.activeElement !== el && !store.dirtyFields.has(id)) el.value = val ?? '';
  }

  const syncPill = $('syncStatusPill');
  if (syncPill) {
    const configured = Boolean(store.state.sync_configured || (store.state.sync && store.state.sync.configured));
    syncPill.textContent = configured ? t('settings.cloud_configured') : t('settings.cloud_unconfigured');
    syncPill.className = configured ? 'pill-tag running' : 'pill-tag';
  }
  const syncPassInput = $('syncPassInput');
  if (syncPassInput) {
    const hasPass = Boolean(store.state.sync_has_passphrase || (store.state.sync && store.state.sync.has_passphrase));
    syncPassInput.placeholder = hasPass ? t('settings.cloud_pass_saved_ph') : t('settings.backup_pass_ph');
  }
  const syncLastEl = $('syncLastAtText');
  if (syncLastEl) {
    const lastTs = Number(store.state.sync_last_at || (store.state.sync && store.state.sync.last_at) || 0);
    if (lastTs > 0) {
      const d = new Date(lastTs > 1e12 ? lastTs : lastTs * 1000);
      syncLastEl.textContent = t('settings.cloud_last_at', { time: d.toLocaleString() });
    } else {
      syncLastEl.textContent = t('settings.cloud_last_never');
    }
  }

  const pendingCount = Number(store.state.hitl_pending_count || 0);
  const pendingBadge = $('cockpitPendingBadge');
  if (pendingBadge) {
    pendingBadge.textContent = String(pendingCount);
    pendingBadge.style.display = pendingCount > 0 ? 'inline-flex' : 'none';
  }

  const dataDirPill = $('dataDirModePill');
  if (dataDirPill) {
    dataDirPill.textContent = dataDirCustom ? t('settings.data_dir_custom_pill') : t('settings.data_dir_default_pill');
    dataDirPill.className = dataDirCustom ? 'pill-tag on' : 'pill-tag';
  }
  const verPill = $('appVersionPill');
  if (verPill && store.state.version) {
    verPill.textContent = `v${store.state.version}`;
  }

  hooks.renderAccounts();
  if (store.activeView === 'agent') {
    hooks.renderAgentActiveCdp();
    hooks.renderTryPrompt();
  }
  const drawerEl = $('accountDrawer');
  if (drawerEl && drawerEl.classList.contains('open') && store.drawerAccountId) {
    const curAcc = (store.state.accounts || []).find((a) => a.id === store.drawerAccountId);
    if (curAcc) hooks.refreshDrawerDynamicMeta(curAcc);
  }
}

export function hydrateCachedState() {
  try {
    for (const k of LEGACY_STATE_CACHE_KEYS) localStorage.removeItem(k);
  } catch {}
  try {
    const raw = localStorage.getItem(STATE_CACHE_KEY);
    if (!raw) {
      hooks.renderAccountsSkeleton();
      return false;
    }
    const cached = JSON.parse(raw);
    if (cached && Array.isArray(cached.accounts)) {
      store.hasInitialStateLoaded = true;
      applyStateToUI(cached);
      return true;
    }
  } catch {}
  hooks.renderAccountsSkeleton();
  return false;
}

export function saveCachedState(data) {
  try {
    // Never persist email / notes / proxy_url / TOTP codes etc. in plaintext localStorage.
    const pick = (obj, keys) => {
      const out = {};
      for (const k of keys) {
        if (obj && obj[k] !== undefined) out[k] = obj[k];
      }
      return out;
    };
    const snapshot = {
      accounts: (data.accounts || []).map((a) => pick(a, CACHED_ACCOUNT_FIELDS)),
      settings: pick(data.settings || {}, CACHED_SETTING_FIELDS),
      flclash_online: Boolean(data.flclash_online),
      running_count: Number(data.running_count || 0),
      autostart: Boolean(data.autostart),
      router_registered: Boolean(data.router_registered),
      sync_configured: Boolean(data.sync_configured),
      sync_has_passphrase: Boolean(data.sync_has_passphrase),
      sync_last_at: Number(data.sync_last_at || 0),
    };
    localStorage.setItem(STATE_CACHE_KEY, JSON.stringify(snapshot));
  } catch {}
}

// Resolves true on success. Concurrent calls are allowed, but a slow response that
// arrives after a newer one has been applied is discarded.
export async function refreshState() {
  const seq = ++store.refreshSeq;
  store.refreshInFlight += 1;
  try {
    const fresh = await api('/api/state');
    if (seq < store.refreshAppliedSeq) return true;
    store.refreshAppliedSeq = seq;
    store.hasInitialStateLoaded = true;
    store.stateIsFresh = true;
    applyStateToUI(fresh);
    saveCachedState(fresh);
    return true;
  } catch (err) {
    console.error('refreshState failed:', err);
    if (!store.hasInitialStateLoaded) hooks.renderAccounts();
    return false;
  } finally {
    store.refreshInFlight -= 1;
  }
}

export function requestTotpRefresh() {
  const now = Date.now();
  if (now < store.totpRefreshNotBefore) return;
  store.totpRefreshNotBefore = now + Math.max(1000, store.totpRefreshBackoffMs);
  refreshState().then((ok) => {
    store.totpRefreshBackoffMs = ok
      ? 0
      : Math.min(30000, store.totpRefreshBackoffMs ? store.totpRefreshBackoffMs * 2 : 2000);
    store.totpRefreshNotBefore = Date.now() + Math.max(1000, store.totpRefreshBackoffMs);
  });
}

// Editing needs the live account record (email / notes / proxy are not cached);
// saving a form populated from the cache would wipe those fields.
export async function withFreshAccount(id, fn) {
  if (!store.stateIsFresh) {
    const ok = await refreshState();
    if (!ok || !store.stateIsFresh) {
      toast(t('toast.network_error'), 'error');
      return;
    }
  }
  const acc = (store.state.accounts || []).find((a) => a.id === id);
  if (acc) fn(acc);
}
