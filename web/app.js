/* ==========================================================================
   Handoff (handoff-browser) — Frontend Application Logic
   ========================================================================== */

(() => {
  'use strict';

  const I18n = window.HandoffI18n || {
    getLang: () => 'zh',
    setLang: () => {},
    t: (k) => k,
    applyDom: () => {},
    onChange: () => {},
  };
  const t = (key, vars) => I18n.t(key, vars);

  const SWATCH_COLORS = ['#2563eb', '#5b6ad0', '#10b981', '#8b5cf6', '#e69138', '#e15b78', '#0d9488', '#0284c7'];

  // Curated low-saturation avatar palette for accounts without a custom color
  const AVATAR_PALETTE = [
    '#5b6ad0', // Indigo
    '#10b981', // Emerald
    '#8b5cf6', // Violet
    '#e69138', // Amber
    '#e15b78', // Rose
    '#0d9488', // Teal
    '#0284c7', // Sky
    '#4f6d9a', // Slate Blue
  ];

  const DEFAULT_AUTO_NOTES = new Set([
    '通过官方登录自动保存独立会话',
    '自动保存独立会话',
    'saved isolated session via official login',
    'auto-saved isolated session',
  ]);

  function isDefaultAccountColor(color) {
    const raw = String(color || '').trim().toLowerCase();
    return !raw || raw === '#2563eb' || raw === '#1677ff' || raw === '#3b82f6';
  }

  function buildAvatarColorMap(accounts) {
    const map = new Map();
    const used = new Set();
    const list = [...(accounts || [])].sort((a, b) => String(a.id || '').localeCompare(String(b.id || '')));
    for (const acc of list) {
      if (!isDefaultAccountColor(acc.color)) {
        map.set(acc.id, acc.color);
        continue;
      }
      const seed = String(acc.id || acc.label || acc.email || 'handoff');
      let h = 2166136261;
      for (let i = 0; i < seed.length; i += 1) {
        h ^= seed.charCodeAt(i);
        h = Math.imul(h, 16777619);
      }
      let idx = (h >>> 0) % AVATAR_PALETTE.length;
      for (let step = 0; step < AVATAR_PALETTE.length; step += 1) {
        const candidate = AVATAR_PALETTE[(idx + step) % AVATAR_PALETTE.length];
        if (!used.has(candidate)) {
          idx = (idx + step) % AVATAR_PALETTE.length;
          break;
        }
      }
      const chosen = AVATAR_PALETTE[idx];
      used.add(chosen);
      map.set(acc.id, chosen);
    }
    return map;
  }

  function resolveAccountAvatarColor(acc, colorMap) {
    if (colorMap && acc && colorMap.has(acc.id)) return colorMap.get(acc.id);
    if (acc && !isDefaultAccountColor(acc.color)) return acc.color;
    const seed = String((acc && (acc.id || acc.label || acc.email)) || 'handoff');
    let h = 2166136261;
    for (let i = 0; i < seed.length; i += 1) {
      h ^= seed.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return AVATAR_PALETTE[(h >>> 0) % AVATAR_PALETTE.length];
  }

  function isDefaultAutoNote(notes) {
    const s = String(notes || '').trim();
    if (!s) return true;
    return DEFAULT_AUTO_NOTES.has(s) || DEFAULT_AUTO_NOTES.has(s.toLowerCase());
  }

  const ICON_BROWSER_EDGE = '<svg class="browser-svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M19.5 14.5A8.5 8.5 0 1 1 12 3.5c4.2 0 7.6 2.8 8.3 6.6.3 1.7-1 3.4-2.8 3.4h-6.8a3.2 3.2 0 0 0 0 6.4c1.6 0 3.2-.6 4.4-1.6"/><circle cx="12" cy="11.5" r="2.2"/></svg>';
  const ICON_BROWSER_CHROME = '<svg class="browser-svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="3.5"/><path d="M12 8.5h8.2M8.9 13.7 4.8 6.6M15.1 13.7l-4.1 7.1"/></svg>';

  // Plain labels shown above code blocks ('@terminal' is translated at render time)
  const CDP_TAB_FILES = {
    claude_code: '@terminal',
    playwright_mcp: 'JSON',
    chrome_devtools_mcp: 'JSON',
    playwright_py: 'Python',
  };

  const UNIFIED_TAB_FILES = {
    claude_code: '@terminal',
    cursor_json: 'mcp.json',
    antigravity_json: 'mcp_config.json',
    codex_toml: 'config.toml',
    windsurf_json: 'mcp_config.json',
    generic_json: 'JSON',
  };

  const UNIFIED_TOOL_NAMES = {
    claude_code: 'Claude Code',
    cursor_json: 'Cursor',
    antigravity_json: 'Antigravity',
    codex_toml: 'Codex',
    windsurf_json: 'Windsurf',
  };

  const AGENT_SETUP_KEY = 'handoff_agent_setup_v1';

  function codeLabel(name) {
    if (!name) return '';
    return name === '@terminal' ? t('code.terminal') : name;
  }

  const DEFAULT_ROUTER_PATTERNS = [
    'accounts.google.com/o/oauth2',
    'accounts.google.com/v3/signin',
    'accounts.google.com/ServiceLogin',
  ].join('\n');

  let state = {
    accounts: [],
    settings: {},
    flclash_online: false,
    running_count: 0,
    autostart: false,
    router_registered: false,
    sync_configured: false,
    sync_has_passphrase: false,
    sync_last_at: 0,
  };
  // v2 only stores non-sensitive display fields; v1 (full plaintext snapshot) is purged on boot.
  const STATE_CACHE_KEY = 'handoff_state_cache_v2';
  const LEGACY_STATE_CACHE_KEYS = ['handoff_state_cache_v1'];
  const CACHED_ACCOUNT_FIELDS = [
    'id', 'label', 'color', 'pinned', 'running', 'tags', 'browser',
    'has_totp', 'has_password', 'has_backup_codes', 'has_extra_keys',
    'playbooks_count', 'size_mb',
  ];
  const CACHED_SETTING_FIELDS = ['flclash_host', 'flclash_port', 'default_browser'];
  let hasInitialStateLoaded = false;
  // True only once a live /api/state response has been applied (not just the cache).
  let stateIsFresh = false;
  // refreshState ordering: drop responses older than the last applied one.
  let refreshSeq = 0;
  let refreshAppliedSeq = 0;
  let refreshInFlight = 0;
  // TOTP-expiry triggered refresh backoff (avoid a request storm while the backend is down).
  let totpRefreshNotBefore = 0;
  let totpRefreshBackoffMs = 0;

  // Form fields the 5s poll must not overwrite while they hold unsaved edits.
  const DIRTY_TRACKED_FIELDS = [
    'setHost', 'setPort', 'setGroup', 'setNode', 'setClipSec',
    'setRouterFallback', 'setRouterPatterns', 'syncFolderInput',
  ];
  const dirtyFields = new Set();
  let syncAutoDirty = false;
  let flclashRules = { js: '', yaml: '', multiport_js: '', multiport_yaml: '', assignments: [] };
  let flclashMode = 'single';
  let flclashRulesLoaded = false;

  let activeView = 'accounts';
  let activeFilter = 'all'; // 'all' | 'running' | 'pinned' | 'tag:<name>'
  let searchQuery = '';
  let openMenuAccId = null;

  // Agent Unified MCP & Skill state
  let unifiedMcpData = null;
  let unifiedMcpTab = 'claude_code';
  let skillTab = 'local'; // 'local' | 'github'

  // Cloud auto-sync switch state
  let syncAutoLocal = false;

  // Drawer state (single-page edit + on-demand secret reveal + playbooks)
  let drawerAccountId = null;
  let drawerSecretsCache = null;
  let drawerPassVisible = false;
  let drawerBackupVisible = false;
  let drawerExtraVisible = false;
  let drawerBackdropMouseDown = false;
  let drawerPlaybooksCache = [];
  let drawerActiveTab = 'creds';

  // Card credential strip: brief "copied" feedback, keyed by `${id}:${field}`
  const copiedUntil = {};

  // Official login state (2-phase: configure -> launch -> user-confirmed save)
  let olProfileId = null;
  let olBrowser = 'edge';
  let olPollTimer = null;

  // Per-account MCP / CDP modal state & cache
  let cdpAccountId = null;
  let cdpData = null;
  let cdpActiveTab = 'claude_code';
  const cdpModalCache = {};

  // Last local scan data (for live re-render on language switch)
  let lastImportScanData = null;

  // TOTP live countdown tracking & DOM diff guard
  let lastStateFetchMs = Date.now();
  let lastAccountsHtml = null;
  let lastFilterBarHtml = null;

  /* ------------------------------------------------------------------------
     Utilities
     ------------------------------------------------------------------------ */

  const $ = (id) => document.getElementById(id);

  // Per-launch API token injected by the local server as <meta name="handoff-token">.
  let apiTokenCache = null;
  function getApiToken() {
    if (apiTokenCache === null) {
      const meta = document.querySelector('meta[name="handoff-token"]');
      apiTokenCache = (meta && meta.content) || '';
    }
    return apiTokenCache;
  }

  // First visible character for avatars; safe for empty / whitespace-only strings.
  function initialOf(...candidates) {
    for (const c of candidates) {
      const s = String(c ?? '').trim();
      if (s) return s.charAt(0).toUpperCase();
    }
    return '?';
  }

  function markDirty(id) {
    dirtyFields.add(id);
  }

  // Clear dirty flags only for fields whose value still equals what was just saved,
  // so typing that happened while the save was in flight is not lost.
  function clearDirty(snapshot) {
    for (const [id, val] of Object.entries(snapshot)) {
      const el = $(id);
      if (!el || el.value === val) dirtyFields.delete(id);
    }
  }

  function snapshotFields(ids) {
    const out = {};
    for (const id of ids) {
      const el = $(id);
      if (el) out[id] = el.value;
    }
    return out;
  }

  function esc(str) {
    return String(str ?? '').replace(/[&<>"']/g, (m) => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;',
    }[m]));
  }

  function parseTagsInput(raw) {
    const parts = String(raw || '')
      .split(/[,，\s]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    const seen = new Set();
    const out = [];
    for (const tag of parts) {
      if (!seen.has(tag)) {
        seen.add(tag);
        out.push(tag);
      }
    }
    return out;
  }

  function appendTagToInput(inputId, tag) {
    const input = $(inputId);
    if (!input) return;
    const current = parseTagsInput(input.value);
    if (!current.includes(tag)) current.push(tag);
    input.value = current.join(', ');
    input.focus();
  }

  function formatTotp(code) {
    const s = String(code || '').replace(/\s+/g, '');
    if (s.length === 6) return `${s.slice(0, 3)} ${s.slice(3)}`;
    return s;
  }

  function toast(msg, type = 'info') {
    const wrap = $('toastContainer');
    const el = document.createElement('div');
    el.className = `toast ${type}`;
    el.textContent = msg;
    wrap.appendChild(el);
    setTimeout(() => {
      el.style.opacity = '0';
      el.style.transform = 'translateY(8px)';
      el.style.transition = 'opacity 0.2s, transform 0.2s';
      setTimeout(() => el.remove(), 220);
    }, 3400);
  }

  async function api(url, opts = {}) {
    const { headers: extraHeaders, ...rest } = opts || {};
    const headers = { 'Content-Type': 'application/json', ...(extraHeaders || {}) };
    const token = getApiToken();
    if (token && String(url).startsWith('/api/')) headers['X-Handoff-Token'] = token;
    let res;
    try {
      res = await fetch(url, { ...rest, headers });
    } catch {
      throw new Error(t('toast.network_error'));
    }
    let data = {};
    try {
      data = await res.json();
    } catch {
      data = {};
    }
    if (!res.ok) throw new Error(data.error || t('toast.request_fail', { status: res.status }));
    return data;
  }

  async function copyPlainText(text, successMsg, triggerBtn = null) {
    let copied = false;
    // 1. Modern Clipboard API
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      try {
        await navigator.clipboard.writeText(text);
        copied = true;
      } catch {
        copied = false;
      }
    }
    // 2. Fallback: offscreen textarea + document.execCommand('copy')
    if (!copied) {
      try {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.top = '-9999px';
        ta.style.left = '-9999px';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.focus();
        ta.select();
        copied = document.execCommand('copy');
        document.body.removeChild(ta);
      } catch {
        copied = false;
      }
    }
    // 3. Fallback: Native OS clipboard via local backend (100% reliable in WebView2)
    if (!copied) {
      try {
        await api('/api/clipboard', {
          method: 'POST',
          body: JSON.stringify({ text }),
        });
        copied = true;
      } catch {
        copied = false;
      }
    }

    if (copied) {
      toast(successMsg || t('toast.copied_clip'), 'success');
      if (triggerBtn && triggerBtn.classList.contains('code-copy-btn')) {
        // Icon-only copy buttons: swap to a check mark instead of replacing text
        triggerBtn.classList.add('is-copied');
        clearTimeout(triggerBtn._copiedTimer);
        triggerBtn._copiedTimer = setTimeout(() => triggerBtn.classList.remove('is-copied'), 1600);
      } else if (triggerBtn) {
        const prev = triggerBtn.textContent;
        triggerBtn.textContent = t('common.copied');
        setTimeout(() => {
          triggerBtn.textContent = prev;
        }, 1600);
      }
    } else {
      toast(t('toast.copy_fail'), 'error');
    }
  }

  async function withButtonBusy(btn, busyText, fn) {
    if (!btn) return fn();
    if (btn.disabled) return;
    const origHtml = btn.innerHTML;
    btn.disabled = true;
    if (busyText) btn.textContent = busyText;
    try {
      return await fn();
    } finally {
      if (btn.isConnected) {
        btn.disabled = false;
        btn.innerHTML = origHtml;
      }
    }
  }

  /* ------------------------------------------------------------------------
     Theme & Language Management
     ------------------------------------------------------------------------ */

  function applyTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    try {
      localStorage.setItem('gah_theme', theme);
    } catch {}
    document.querySelectorAll('[data-theme-set]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.themeSet === theme);
    });
  }

  function initTheme() {
    const current = document.documentElement.getAttribute('data-theme') || 'light';
    applyTheme(current);
    document.querySelectorAll('[data-theme-set]').forEach((btn) => {
      btn.addEventListener('click', () => applyTheme(btn.dataset.themeSet));
    });
  }

  function updateViewHeader(name) {
    const key = ['accounts', 'agent', 'router', 'settings'].includes(name) ? name : 'accounts';
    $('pageTitle').textContent = t(`view.${key}.title`);
    $('pageSubtitle').textContent = t(`view.${key}.subtitle`);
  }

  function applyDynamicStateTexts() {
    const host = (state.settings.flclash_host || '').trim();
    const port = (state.settings.flclash_port || '').trim();
    const proxyConfigured = Boolean(host && port);
    let proxyDotCls = 'status-dot';
    let proxyText = t('sidebar.proxy_direct');
    if (proxyConfigured) {
      proxyDotCls = `status-dot ${state.flclash_online ? 'online' : 'offline'}`;
      proxyText = state.flclash_online
        ? t('sidebar.proxy_online', { port })
        : t('sidebar.proxy_offline', { port });
    }
    $('proxyDot').className = proxyDotCls;
    $('proxyStatusText').textContent = proxyText;
    const quickDot = $('quickProxyDot');
    if (quickDot) quickDot.className = proxyDotCls;
    const quickText = $('quickProxyText');
    if (quickText) {
      quickText.textContent = proxyConfigured
        ? `${proxyText} · ${host}:${port}`
        : proxyText;
    }

    $('runningCountText').textContent = t('sidebar.running_count', { count: state.running_count || 0 });
    $('autostartMiniText').textContent = state.autostart ? t('sidebar.autostart_on') : t('sidebar.autostart_off');
    renderBentoOverview();

    const routerReg = Boolean(state.router_registered);
    const routerPill = $('routerStatusPill');
    if (routerPill) {
      routerPill.textContent = routerReg ? t('router.status_registered') : t('router.status_unregistered');
      routerPill.className = `pill-tag ${routerReg ? 'running' : ''}`;
    }

    const syncConfigured = Boolean(state.sync_configured);
    const syncPill = $('syncCloudPill');
    if (syncPill) {
      syncPill.textContent = syncConfigured ? t('settings.cloud_configured') : t('settings.cloud_unconfigured');
      syncPill.className = `pill-tag ${syncConfigured ? 'running' : ''}`;
    }
    const syncLastEl = $('syncLastAtText');
    if (syncLastEl) {
      const ts = Number(state.sync_last_at || 0);
      const locale = I18n.getLang() === 'en' ? 'en-US' : 'zh-CN';
      syncLastEl.textContent = ts > 0
        ? t('settings.cloud_last_at', { time: new Date(ts * 1000).toLocaleString(locale) })
        : t('settings.cloud_last_never');
    }
    const syncPassEl = $('syncPassInput');
    if (syncPassEl) {
      syncPassEl.placeholder = state.sync_has_passphrase
        ? t('settings.cloud_pass_saved_ph')
        : t('settings.backup_pass_ph');
    }
  }

  function rerenderForLanguage() {
    updateViewHeader(activeView);
    applyDynamicStateTexts();

    lastAccountsHtml = null;
    lastFilterBarHtml = null;
    renderAccounts();

    if (unifiedMcpData) {
      renderUnifiedMcpCapabilities(unifiedMcpData.tools || []);
      renderUnifiedMcpTab(unifiedMcpTab || 'claude_code');
      renderSkillTab(skillTab || 'local');
    }
    renderAgentSetupState();
    renderTryPrompt();
    renderAgentActiveCdp();
    renderFlclashAssignments(flclashRules.assignments || []);

    // Re-render open drawer / modals if visible
    if ($('accountDrawer').classList.contains('open')) {
      const acc = drawerAccountId ? (state.accounts || []).find((a) => a.id === drawerAccountId) : null;
      if (!acc) {
        $('drawerTitle').textContent = t('drawer.create_title');
        $('drawerSubtitle').textContent = t('drawer.create_sub');
      }
      refreshDrawerDynamicMeta(acc);
    }
    if ($('cdpModal').classList.contains('open') && cdpData) {
      const acc = (state.accounts || []).find((a) => a.id === cdpAccountId);
      $('cdpModalTitle').textContent = t('cdp.title_with_label', { label: acc ? acc.label : cdpAccountId });
      applyCdpReadyView(cdpData);
    }
    if ($('importModal').classList.contains('open') && lastImportScanData) {
      renderImportScanContent(lastImportScanData);
    }
  }

  function initLanguage() {
    I18n.applyDom(document);
    document.querySelectorAll('[data-lang-set]').forEach((btn) => {
      btn.addEventListener('click', () => I18n.setLang(btn.dataset.langSet));
    });
    I18n.onChange(() => rerenderForLanguage());
  }

  /* ------------------------------------------------------------------------
     View Navigation (4 Primary Views)
     ------------------------------------------------------------------------ */

  function switchView(name) {
    activeView = name;
    closeQuickPanel();
    document.querySelectorAll('.nav-item[data-view]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.view === name);
    });
    ['accounts', 'agent', 'router', 'settings'].forEach((v) => {
      const sec = $(`view-${v}`);
      if (sec) sec.style.display = v === name ? '' : 'none';
    });
    updateViewHeader(name);
    $('accountsTopbarActions').style.display = name === 'accounts' ? 'flex' : 'none';

    if (name === 'agent') {
      if (!unifiedMcpData) loadUnifiedMcp();
      renderAgentSetupState();
      renderTryPrompt();
      renderAgentActiveCdp();
    }
    if (name === 'settings' && !flclashRulesLoaded) {
      loadFlclashRules();
    }
  }

  /* ------------------------------------------------------------------------
     Color Swatches
     ------------------------------------------------------------------------ */

  function renderColorSwatches(selected) {
    const wrap = $('colorSwatches');
    const current = selected || '#2563eb';
    $('accColor').value = current;
    wrap.innerHTML = SWATCH_COLORS.map(
      (c) => `<button type="button" class="swatch ${c.toLowerCase() === current.toLowerCase() ? 'active' : ''}" data-color="${c}" style="background:${c}" title="${c}"></button>`
    ).join('');
    wrap.querySelectorAll('.swatch').forEach((btn) => {
      btn.addEventListener('click', () => {
        const col = btn.dataset.color;
        $('accColor').value = col;
        wrap.querySelectorAll('.swatch').forEach((b) => b.classList.toggle('active', b === btn));
        if ($('accountDrawer').classList.contains('open')) {
          $('drawerAvatar').style.background = col;
        }
      });
    });
  }

  /* ------------------------------------------------------------------------
     Accounts Rendering (Unified Grid + Filter Tag Bar + Pin/Running Sort)
     ------------------------------------------------------------------------ */

  function getElapsedSeconds() {
    return Math.floor((Date.now() - lastStateFetchMs) / 1000);
  }

  function renderFilterBar(all) {
    const bar = $('accountFilterBar');
    if (!all.length) {
      bar.style.display = 'none';
      lastFilterBarHtml = '';
      return;
    }
    bar.style.display = 'flex';

    const runningCount = all.filter((a) => a.running || a.cdp_port).length;
    const pinnedCount = all.filter((a) => a.pinned).length;
    const tagCounts = new Map();
    for (const a of all) {
      for (const tag of (Array.isArray(a.tags) ? a.tags : [])) {
        tagCounts.set(tag, (tagCounts.get(tag) || 0) + 1);
      }
    }

    if (activeFilter.startsWith('tag:') && !tagCounts.has(activeFilter.slice(4))) {
      activeFilter = 'all';
    }

    const chips = [
      { key: 'all', label: t('filter.all'), count: all.length },
      { key: 'running', label: t('filter.running'), count: runningCount },
      { key: 'pinned', label: t('filter.pinned'), count: pinnedCount },
    ];
    for (const [tag, count] of tagCounts.entries()) {
      chips.push({ key: `tag:${tag}`, label: tag, count });
    }

    const html = chips
      .map(
        (c) => `<button type="button" class="filter-chip ${activeFilter === c.key ? 'active' : ''}" data-filter="${esc(c.key)}">${esc(c.label)} <span class="filter-chip-count">${c.count}</span></button>`
      )
      .join('');

    if (html !== lastFilterBarHtml) {
      bar.innerHTML = html;
      lastFilterBarHtml = html;
    }
  }

  function renderBentoOverview() {
    const all = state.accounts || [];
    const total = all.length;
    const running = all.filter((a) => a.running || a.cdp_port).length;
    const activeCdp = all.filter((a) => Boolean(a.cdp_port)).length;
    const totalPlaybooks = all.reduce((sum, a) => sum + (Number(a.playbooks_count) || 0), 0);
    const totalMb = all.reduce((sum, a) => sum + (Number(a.size_mb) || 0), 0);

    // 1. Isolated Windows
    const runNum = $('bentoRunningNum');
    const totDen = $('bentoTotalDen');
    const winPill = $('bentoWindowsPill');
    const winSub = $('bentoWindowsSub');
    if (runNum) runNum.textContent = String(running);
    if (totDen) totDen.textContent = `/ ${total}`;
    if (winPill) {
      winPill.textContent = running > 0 ? t('bento.windows_running') : t('bento.windows_idle');
      winPill.className = `bento-pill ${running > 0 ? 'is-active' : ''}`;
    }
    if (winSub) {
      winSub.textContent = running > 0
        ? t('bento.windows_sub_active', { running, total })
        : t('bento.windows_sub_idle', { total });
    }

    // 2. Network & Proxy
    const host = (state.settings.flclash_host || '').trim();
    const port = (state.settings.flclash_port || '').trim();
    const proxyConfigured = Boolean(host && port);
    const proxyVal = $('bentoProxyVal');
    const proxyDot = $('bentoProxyDot');
    const proxySub = $('bentoProxySub');
    if (proxyVal) {
      proxyVal.textContent = proxyConfigured ? `:${port}` : t('bento.proxy_direct');
    }
    if (proxyDot) {
      proxyDot.className = proxyConfigured
        ? `status-dot ${state.flclash_online ? 'online' : 'offline'}`
        : 'status-dot';
    }
    if (proxySub) {
      if (proxyConfigured) {
        proxySub.textContent = state.flclash_online ? t('bento.proxy_online') : t('bento.proxy_offline');
      } else {
        proxySub.textContent = t('bento.proxy_direct_sub');
      }
    }

    // 3. AI Agent / MCP
    const agentSub = $('bentoAgentSub');
    if (agentSub) {
      const pbText = t('bento.agent_playbooks', { count: totalPlaybooks });
      const cdpSuffix = activeCdp > 0 ? t('bento.agent_cdp_active', { count: activeCdp }) : '';
      agentSub.textContent = `${pbText}${cdpSuffix}`;
    }

    // 4. Local Storage
    const storageVal = $('bentoStorageVal');
    const storageUnit = $('bentoStorageUnit');
    const storageCount = $('bentoStorageCount');
    const storageBar = $('bentoStorageBar');
    if (storageVal && storageUnit) {
      if (totalMb >= 1024) {
        storageVal.textContent = (totalMb / 1024).toFixed(2);
        storageUnit.textContent = 'GB';
      } else {
        storageVal.textContent = totalMb > 0 ? totalMb.toFixed(1) : '0';
        storageUnit.textContent = 'MB';
      }
    }
    if (storageCount) {
      storageCount.textContent = t('bento.storage_sub', { count: total });
    }
    if (storageBar) {
      // Soft visual gauge against a 10 GB reference budget (min 6% when > 0, max 100%)
      const pct = totalMb <= 0 ? 4 : Math.max(8, Math.min(100, (totalMb / 10240) * 100));
      storageBar.style.width = `${pct.toFixed(1)}%`;
    }
  }

  function renderAccounts() {
    const wrap = $('accountsContainer');
    const all = state.accounts || [];
    $('navAccountCount').textContent = String(all.length);
    $('accountSearchWrap').style.display = all.length > 0 ? 'flex' : 'none';
    renderBentoOverview();

    const activeCdpCount = all.filter((a) => Boolean(a.cdp_port)).length;
    const cdpBadge = $('navCdpCount');
    if (cdpBadge) {
      cdpBadge.textContent = String(activeCdpCount);
      cdpBadge.style.display = activeCdpCount > 0 ? '' : 'none';
    }

    renderFilterBar(all);

    if (all.length === 0) {
      const emptyHtml = `
        <div class="empty-hero">
          <div class="empty-icon">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M12 8v8M8 12h8"/></svg>
          </div>
          <h3>${esc(t('empty.title'))}</h3>
          <p>${esc(t('empty.desc'))}</p>
          <div class="empty-actions">
            <button class="btn btn-primary" type="button" data-action="official-login">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5v14M5 12h14"/></svg>
              <span>${esc(t('topbar.official_login'))}</span>
            </button>
            <button class="btn" type="button" data-action="import-local">${esc(t('topbar.import_local'))}</button>
            <button class="btn btn-ghost" type="button" data-action="manual-add">${esc(t('topbar.manual_add'))}</button>
          </div>
        </div>`;
      if (emptyHtml !== lastAccountsHtml) {
        wrap.innerHTML = emptyHtml;
        lastAccountsHtml = emptyHtml;
      }
      return;
    }

    const q = searchQuery.trim().toLowerCase();
    const filtered = all.filter((a) => {
      if (activeFilter === 'running' && !(a.running || a.cdp_port)) return false;
      if (activeFilter === 'pinned' && !a.pinned) return false;
      if (activeFilter.startsWith('tag:')) {
        const targetTag = activeFilter.slice(4);
        if (!Array.isArray(a.tags) || !a.tags.includes(targetTag)) return false;
      }
      if (q) {
        const tagText = (Array.isArray(a.tags) ? a.tags.join(' ') : '').toLowerCase();
        return (
          (a.label || '').toLowerCase().includes(q) ||
          (a.email || '').toLowerCase().includes(q) ||
          (a.notes || '').toLowerCase().includes(q) ||
          tagText.includes(q)
        );
      }
      return true;
    });

    if (filtered.length === 0) {
      const noMatchHtml = `
        <div class="empty-hero" style="padding:36px 24px">
          <h3 style="font-size:16px">${esc(t('empty.no_match_title'))}</h3>
          <p style="margin-bottom:0">${esc(t('empty.no_match_desc', { count: all.length }))}</p>
        </div>`;
      if (noMatchHtml !== lastAccountsHtml) {
        wrap.innerHTML = noMatchHtml;
        lastAccountsHtml = noMatchHtml;
      }
      return;
    }

    const indexed = filtered.map((a, idx) => ({ a, idx }));
    indexed.sort((x, y) => {
      const px = x.a.pinned ? 1 : 0;
      const py = y.a.pinned ? 1 : 0;
      if (px !== py) return py - px;
      const rx = (x.a.running || x.a.cdp_port) ? 1 : 0;
      const ry = (y.a.running || y.a.cdp_port) ? 1 : 0;
      if (rx !== ry) return ry - rx;
      return x.idx - y.idx;
    });

    const defaultProxyPort = (state.settings.flclash_port || '').trim();
    const defaultProxyHost = (state.settings.flclash_host || '').trim();

    const ICON_COPY = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>';
    const nowMs = Date.now();
    const isCopied = (id, field) => (copiedUntil[`${id}:${field}`] || 0) > nowMs;

    const renderCredStrip = (a) => {
      const rows = [];
      if (a.has_totp && a.totp) {
        const rem = Math.max(0, (a.totp.remaining || 0) - getElapsedSeconds());
        const pct = Math.max(0, Math.min(100, (rem / 30) * 100));
        const ringCls = rem <= 4 ? 'danger' : rem <= 8 ? 'warn' : '';
        const copied = isCopied(a.id, 'totp');
        rows.push(`
            <div class="cred-row" data-totp-acc="${esc(a.id)}" data-totp-base="${a.totp.remaining || 0}">
              <span class="cred-label">${esc(t('card.cred_totp'))}</span>
              <button class="cred-value ${copied ? 'is-copied' : 'is-totp'}" type="button" data-action="copy-secret" data-id="${esc(a.id)}" data-field="totp" title="${esc(t('card.click_to_copy'))}">${copied ? esc(t('common.copied')) : esc(formatTotp(a.totp.code))}</button>
              <span class="cred-meta" title="${esc(t('card.totp_remaining'))}">
                <svg class="totp-ring" viewBox="0 0 16 16" aria-hidden="true"><circle class="totp-ring-track" cx="8" cy="8" r="6" pathLength="100"/><circle class="totp-ring-fill ${ringCls}" cx="8" cy="8" r="6" pathLength="100" style="stroke-dashoffset:${(100 - pct).toFixed(1)}"/></svg>
                <span class="totp-sec">${rem}s</span>
              </span>
              <button class="cred-copy" type="button" data-action="copy-secret" data-id="${esc(a.id)}" data-field="totp" title="${esc(t('card.menu_copy_totp'))}" aria-label="${esc(t('card.menu_copy_totp'))}">${ICON_COPY}</button>
            </div>`);
      }
      if (a.has_password) {
        const copied = isCopied(a.id, 'password');
        rows.push(`
            <div class="cred-row">
              <span class="cred-label">${esc(t('card.cred_pass'))}</span>
              <button class="cred-value ${copied ? 'is-copied' : 'is-masked'}" type="button" data-action="copy-secret" data-id="${esc(a.id)}" data-field="password" title="${esc(t('card.click_to_copy'))}">${copied ? esc(t('common.copied')) : '&bull;&bull;&bull;&bull;&bull;&bull;&bull;&bull;'}</button>
              <span></span>
              <button class="cred-copy" type="button" data-action="copy-secret" data-id="${esc(a.id)}" data-field="password" title="${esc(t('card.menu_copy_pass'))}" aria-label="${esc(t('card.menu_copy_pass'))}">${ICON_COPY}</button>
            </div>`);
      }
      const adds = [];
      if (!a.has_totp) adds.push(`<button class="cred-add" type="button" data-action="add-cred" data-id="${esc(a.id)}" data-field="totp">+ ${esc(t('card.cred_totp'))}</button>`);
      if (!a.has_password) adds.push(`<button class="cred-add" type="button" data-action="add-cred" data-id="${esc(a.id)}" data-field="password">+ ${esc(t('card.cred_pass'))}</button>`);
      const addLine = adds.length ? `<div class="cred-add-line">${adds.join('')}</div>` : '';
      if (!rows.length) return addLine;
      return `<div class="cred-strip">${rows.join('')}${addLine}</div>`;
    };

    const avatarColorMap = buildAvatarColorMap(all);

    const renderCard = (a) => {
      const initial = esc(initialOf(a.label, a.email, 'H'));
      const avatarColor = resolveAccountAvatarColor(a, avatarColorMap);
      const proxyLabel = a.proxy_url
        ? a.proxy_url
        : (defaultProxyHost && defaultProxyPort ? t('card.proxy_default', { port: defaultProxyPort }) : t('card.proxy_direct'));
      const isChrome = a.browser === 'chrome';
      const browserLabel = isChrome ? t('card.browser_chrome') : t('card.browser_edge');
      const browserIcon = isChrome ? ICON_BROWSER_CHROME : ICON_BROWSER_EDGE;
      const menuOpen = openMenuAccId === a.id;
      const tags = Array.isArray(a.tags) ? a.tags : [];
      const showNote = !isDefaultAutoNote(a.notes);
      const launchLabel = a.running ? t('card.focus_window') : t('card.open_window');
      const launchBtnCls = a.running ? 'btn btn-primary btn-card-focus' : 'btn btn-card-launch';

      return `
        <article class="account-card ${a.pinned ? 'is-pinned' : ''} ${a.running ? 'is-running' : ''}">
          <div class="card-top">
            <div class="avatar" style="background:${esc(avatarColor)}">
              ${initial}
              ${a.running ? `<span class="avatar-pulse" title="${esc(t('card.running_title'))}"></span>` : ''}
            </div>
            <div class="card-identity">
              <div class="card-name-row">
                <span class="card-name">${esc(a.label)}</span>
                ${a.running ? `<span class="pill-tag running">${esc(t('card.running'))}</span>` : ''}
              </div>
              <div class="card-email-row">
                <span class="card-email" title="${esc(a.email)}">${esc(a.email)}</span>
                <button class="copy-inline-btn" type="button" title="${esc(t('card.copy_email'))}" data-action="copy-email" data-email="${esc(a.email)}">
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>
                </button>
              </div>
            </div>

            <div class="card-top-actions">
              <button class="btn btn-ghost btn-icon" type="button" title="${esc(t('card.menu_edit'))}" aria-label="${esc(t('card.menu_edit'))}" data-action="open-edit" data-id="${esc(a.id)}">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/></svg>
              </button>
              <button class="btn btn-ghost btn-icon pin-btn ${a.pinned ? 'pinned' : ''}" type="button"
                title="${esc(a.pinned ? t('card.unpin_title') : t('card.pin_title'))}"
                aria-label="${esc(a.pinned ? t('card.unpin_title') : t('card.pin_title'))}"
                data-action="toggle-pin" data-id="${esc(a.id)}" aria-pressed="${Boolean(a.pinned)}">
                <svg viewBox="0 0 24 24" fill="${a.pinned ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 17v5"/><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/></svg>
              </button>
              <div class="menu-anchor">
                <button class="btn btn-ghost btn-icon" type="button" title="${esc(t('card.more_actions'))}" aria-label="${esc(t('card.more_actions'))}" data-action="toggle-menu" data-id="${esc(a.id)}" aria-expanded="${menuOpen}">
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/></svg>
                </button>
                <div class="dropdown-menu ${menuOpen ? 'open' : ''}">
                  <button class="menu-item" type="button" data-action="launch" data-id="${esc(a.id)}" data-mode="app">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18"/></svg>
                    <span>${esc(t('card.menu_open_app'))}</span>
                  </button>
                  <button class="menu-item" type="button" data-action="shortcut" data-id="${esc(a.id)}">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>
                    <span>${esc(t('card.menu_shortcut'))}</span>
                  </button>
                  <button class="menu-item" type="button" data-action="open-cdp" data-id="${esc(a.id)}">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/></svg>
                    <span>${esc(t('card.menu_cdp'))}</span>
                  </button>
                  ${a.running ? `
                  <button class="menu-item" type="button" data-action="stop" data-id="${esc(a.id)}">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>
                    <span>${esc(t('card.menu_stop'))}</span>
                  </button>` : ''}
                  <div class="menu-divider"></div>
                  <button class="menu-item danger" type="button" data-action="delete" data-id="${esc(a.id)}" data-label="${esc(a.label)}">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M10 11v6M14 11v6"/></svg>
                    <span>${esc(t('card.menu_delete'))}</span>
                  </button>
                </div>
              </div>
            </div>
          </div>

          ${renderCredStrip(a)}

          <div class="meta-chips">
            <span class="meta-chip meta-chip-browser">${browserIcon}<span>${esc(browserLabel)}</span></span>
            <span class="meta-chip">${esc(proxyLabel)}</span>
            <span class="meta-chip">${esc(t('card.disk_size', { mb: a.size_mb ?? 0 }))}</span>
            ${a.playbooks_count > 0 ? `<button class="meta-chip pb-chip" type="button" data-action="open-playbooks" data-id="${esc(a.id)}" title="${esc(t('pb.card_badge_title'))}"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1 0-5H20"/></svg>${a.playbooks_count}</button>` : ''}
            ${tags.map((tg) => `<span class="tag-pill">${esc(tg)}</span>`).join('')}
          </div>

          ${showNote ? `<div class="card-note" title="${esc(a.notes)}">${esc(a.notes)}</div>` : ''}

          <div class="card-actions">
            <button class="${launchBtnCls}" type="button" data-action="launch" data-id="${esc(a.id)}" data-mode="normal">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></svg>
              <span>${esc(launchLabel)}</span>
            </button>
            <button class="btn btn-card-reauth" type="button" data-action="reauth" data-id="${esc(a.id)}" title="${esc(t('card.reauth_title'))}">${esc(t('card.reauth'))}</button>
            ${a.running ? `
            <button class="btn btn-icon btn-card-stop" type="button" data-action="stop" data-id="${esc(a.id)}" title="${esc(t('card.stop_title'))}" aria-label="${esc(t('card.stop_title'))}">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>
            </button>` : ''}
          </div>

          ${a.cdp_port ? `
          <button class="card-cdp-line" type="button" data-action="open-cdp" data-id="${esc(a.id)}" title="${esc(t('card.cdp_bar_title'))}">
            <span>${esc(t('card.cdp_bar'))}</span>
            <code>127.0.0.1:${esc(a.cdp_port)}</code>
          </button>` : ''}
        </article>`;
    };

    const html = `<div class="account-grid">${indexed.map((item) => renderCard(item.a)).join('')}</div>`;
    if (html !== lastAccountsHtml) {
      wrap.innerHTML = html;
      lastAccountsHtml = html;
    }
  }

  /* ------------------------------------------------------------------------
     Agent Bridge Page (Unified MCP + Skill + Active CDP Accounts)
     ------------------------------------------------------------------------ */

  function renderUnifiedMcpCapabilities(tools) {
    const wrap = $('agentMcpTools');
    if (!wrap) return;
    const items = (tools || []).map((tool) => {
      const name = typeof tool === 'string' ? tool : (tool && tool.name) || '';
      const fallbackDesc = typeof tool === 'object' && tool && tool.description ? tool.description : '';
      const i18nKey = `agent.cap_${name}`;
      const localized = t(i18nKey);
      const desc = localized !== i18nKey ? localized : fallbackDesc;
      return `
        <div class="mcp-cap-item">
          <div class="mcp-cap-desc">${esc(desc)}</div>
          <code class="mcp-cap-code">${esc(name)}</code>
        </div>`;
    });
    items.push(`
      <div class="mcp-cap-item mcp-cap-item-wide">
        <div class="mcp-cap-desc"><strong>${esc(t('agent.cap_playwright_title'))}</strong><br>${esc(t('agent.cap_playwright_desc'))}</div>
        <code class="mcp-cap-code">browser_*(account="...")</code>
      </div>`);
    wrap.innerHTML = items.join('');
  }

  function renderUnifiedMcpTab(tab) {
    unifiedMcpTab = tab;
    document.querySelectorAll('[data-unified-tab]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.unifiedTab === tab);
    });
    const hintEl = $('agentMcpHint');
    if (hintEl) {
      const hintKey = `agent.hint_${tab}`;
      const hintText = t(hintKey);
      hintEl.textContent = hintText !== hintKey ? hintText : '';
    }
    $('agentMcpFilename').textContent = codeLabel(UNIFIED_TAB_FILES[tab] || 'JSON');
    $('agentMcpPre').textContent = (unifiedMcpData && unifiedMcpData[tab]) || t('agent.mcp_empty_snippet');
  }

  function renderSkillTab(tab) {
    skillTab = tab;
    document.querySelectorAll('[data-skill-tab]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.skillTab === tab);
    });
    const skill = (unifiedMcpData && unifiedMcpData.skill) || {};
    const copyBtn = $('copySkillCmdBtn');
    if (tab === 'manual') {
      $('skillTabHint').textContent = t('agent.skill_hint_manual');
      $('skillCmdFilename').textContent = t('code.folder');
      $('skillCmdPre').textContent = skill.local_skill_dir || t('agent.skill_loading');
      if (copyBtn) {
        copyBtn.title = t('agent.skill_copy_path');
        copyBtn.setAttribute('aria-label', t('agent.skill_copy_path'));
      }
      return;
    }
    const isLocal = tab === 'local';
    $('skillTabHint').textContent = isLocal ? t('agent.skill_hint_local') : t('agent.skill_hint_github');
    $('skillCmdFilename').textContent = t('code.terminal');
    const cmd = isLocal
      ? (skill.local_cmd || t('agent.skill_loading'))
      : (skill.github_cmd || 'npx skills add kyoron2/handoff-browser');
    $('skillCmdPre').textContent = cmd;
    if (copyBtn) {
      copyBtn.title = t('agent.skill_copy');
      copyBtn.setAttribute('aria-label', t('agent.skill_copy'));
    }
  }

  /* Agent setup guide: first visit shows 3 steps; after "I'm set up" it collapses */

  function readAgentSetup() {
    try {
      const raw = localStorage.getItem(AGENT_SETUP_KEY);
      const data = raw ? JSON.parse(raw) : null;
      return data && typeof data === 'object' ? data : {};
    } catch {
      return {};
    }
  }

  function writeAgentSetup(data) {
    try {
      localStorage.setItem(AGENT_SETUP_KEY, JSON.stringify(data || {}));
    } catch {}
  }

  function unifiedToolName(tab) {
    return UNIFIED_TOOL_NAMES[tab] || t('agent.tab_generic');
  }

  function renderAgentSetupState() {
    const setup = readAgentSetup();
    const done = Boolean(setup.done);
    const bar = $('agentDoneBar');
    const guide = $('agentGuideCard');
    if (!bar || !guide) return;
    bar.style.display = done ? 'flex' : 'none';
    guide.style.display = done ? 'none' : '';
    if (done) {
      $('agentDoneText').textContent = t('agent.done_text', { tool: unifiedToolName(setup.tool || 'claude_code') });
    }
  }

  function reopenAgentGuide() {
    const setup = readAgentSetup();
    writeAgentSetup({ ...setup, done: false });
    renderAgentSetupState();
    if (setup.tool && unifiedMcpData) renderUnifiedMcpTab(setup.tool);
    if (!unifiedMcpData) loadUnifiedMcp();
  }

  function getTryPromptText() {
    const first = (state.accounts || [])[0];
    return first && first.label
      ? t('agent.try_prompt', { label: first.label })
      : t('agent.try_prompt_empty');
  }

  function renderTryPrompt() {
    const el = $('agentTryPrompt');
    if (el) el.textContent = getTryPromptText();
  }

  async function loadUnifiedMcp() {
    $('agentMcpLoading').style.display = 'flex';
    $('agentMcpError').style.display = 'none';
    $('agentMcpReady').style.display = 'none';
    try {
      const data = await api('/api/mcp/unified');
      unifiedMcpData = data;
      const savedTool = readAgentSetup().tool;
      if (savedTool && Object.prototype.hasOwnProperty.call(UNIFIED_TAB_FILES, savedTool) && unifiedMcpTab === 'claude_code') {
        unifiedMcpTab = savedTool;
      }
      renderUnifiedMcpCapabilities(data.tools || []);
      renderUnifiedMcpTab(unifiedMcpTab || 'claude_code');
      renderSkillTab(skillTab || 'local');
      $('agentMcpLoading').style.display = 'none';
      $('agentMcpReady').style.display = 'block';
    } catch (e) {
      $('agentMcpLoading').style.display = 'none';
      $('agentMcpError').style.display = 'block';
      $('agentMcpErrorText').textContent = t('agent.mcp_load_fail', { msg: e.message });
    }
  }

  function renderAgentActiveCdp() {
    const wrap = $('agentActiveCdpList');
    if (!wrap) return;
    const active = (state.accounts || []).filter((a) => Boolean(a.cdp_port));
    const countPill = $('agentCdpCountPill');
    if (countPill) {
      countPill.textContent = String(active.length);
      countPill.style.display = active.length > 0 ? '' : 'none';
    }
    if (active.length === 0) {
      wrap.innerHTML = `<div class="import-empty">${t('agent.active_cdp_empty_html')}</div>`;
      return;
    }
    wrap.innerHTML = `<div class="cdp-active-list">${active.map((a) => `
      <div class="cdp-active-row">
        <div>
          <strong style="font-size:13.5px">${esc(a.label)}</strong>
          <span style="font-size:12px;color:var(--text-muted);margin-left:6px">${esc(a.email)}</span>
          <div style="margin-top:4px"><span class="pill-tag cdp">${esc(a.cdp_http || `http://127.0.0.1:${a.cdp_port}`)}</span></div>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <button class="btn btn-sm" type="button" data-agent-copy-http="${esc(a.cdp_http || `http://127.0.0.1:${a.cdp_port}`)}">${esc(t('agent.copy_http'))}</button>
          <button class="btn btn-sm btn-indigo" type="button" data-agent-open-cdp="${esc(a.id)}">${esc(t('agent.view_config'))}</button>
          <button class="btn btn-sm" type="button" data-agent-stop="${esc(a.id)}">${esc(t('agent.close_window'))}</button>
        </div>
      </div>`).join('')}</div>`;
  }

  /* ------------------------------------------------------------------------
     State Polling & Smooth TOTP Ticker
     ------------------------------------------------------------------------ */

  function renderAccountsSkeleton() {
    const wrap = $('accountsContainer');
    if (!wrap) return;
    const skel = `
      <div class="account-grid accounts-skeleton-grid" aria-busy="true">
        ${[0, 1, 2].map(() => `
          <div class="account-card account-skeleton">
            <div class="skel-row">
              <div class="skel-avatar"></div>
              <div class="skel-lines">
                <div class="skel-line w-48"></div>
                <div class="skel-line w-72"></div>
              </div>
            </div>
            <div class="skel-chips">
              <div class="skel-chip"></div>
              <div class="skel-chip"></div>
            </div>
            <div class="skel-footer"></div>
          </div>`).join('')}
      </div>`;
    wrap.innerHTML = skel;
    lastAccountsHtml = null;
  }

  function applyStateToUI(nextState) {
    state = nextState || state;
    lastStateFetchMs = Date.now();

    applyDynamicStateTexts();

    syncAutostartSwitches();

    const unregBtn = $('routerUnregisterBtn');
    if (unregBtn) unregBtn.disabled = !Boolean(state.router_registered);

    if (!syncAutoDirty) syncAutoLocal = Boolean(state.settings && state.settings.sync_auto === '1');
    const syncAutoSw = $('syncAutoSwitch');
    if (syncAutoSw) {
      syncAutoSw.classList.toggle('on', syncAutoLocal);
      syncAutoSw.setAttribute('aria-checked', String(syncAutoLocal));
    }

    const s = state.settings || {};
    const fieldMap = {
      setHost: s.flclash_host,
      setPort: s.flclash_port,
      setGroup: s.flclash_group_name,
      setNode: s.flclash_node_name,
      setBrowser: s.default_browser,
      setClipSec: s.clipboard_clear_sec,
      setMaxWindows: s.max_active_windows ?? '0',
      setRouterFallback: s.router_fallback_browser || 'edge',
      setRouterPatterns: s.router_patterns ?? '',
      syncFolderInput: s.sync_folder ?? '',
    };
    for (const [id, val] of Object.entries(fieldMap)) {
      const el = $(id);
      if (el && document.activeElement !== el && !dirtyFields.has(id)) el.value = val ?? '';
    }

    renderAccounts();
    if (activeView === 'agent') {
      renderAgentActiveCdp();
      renderTryPrompt();
    }
    if ($('accountDrawer').classList.contains('open') && drawerAccountId) {
      const curAcc = (state.accounts || []).find((a) => a.id === drawerAccountId);
      if (curAcc) refreshDrawerDynamicMeta(curAcc);
    }
  }

  function hydrateCachedState() {
    try {
      for (const k of LEGACY_STATE_CACHE_KEYS) localStorage.removeItem(k);
    } catch {}
    try {
      const raw = localStorage.getItem(STATE_CACHE_KEY);
      if (!raw) {
        renderAccountsSkeleton();
        return false;
      }
      const cached = JSON.parse(raw);
      if (cached && Array.isArray(cached.accounts)) {
        hasInitialStateLoaded = true;
        applyStateToUI(cached);
        return true;
      }
    } catch {}
    renderAccountsSkeleton();
    return false;
  }

  function saveCachedState(data) {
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
  async function refreshState() {
    const seq = ++refreshSeq;
    refreshInFlight += 1;
    try {
      const fresh = await api('/api/state');
      if (seq < refreshAppliedSeq) return true;
      refreshAppliedSeq = seq;
      hasInitialStateLoaded = true;
      stateIsFresh = true;
      applyStateToUI(fresh);
      saveCachedState(fresh);
      return true;
    } catch (err) {
      console.error('refreshState failed:', err);
      if (!hasInitialStateLoaded) renderAccounts();
      return false;
    } finally {
      refreshInFlight -= 1;
    }
  }

  function requestTotpRefresh() {
    const now = Date.now();
    if (now < totpRefreshNotBefore) return;
    totpRefreshNotBefore = now + Math.max(1000, totpRefreshBackoffMs);
    refreshState().then((ok) => {
      totpRefreshBackoffMs = ok ? 0 : Math.min(30000, totpRefreshBackoffMs ? totpRefreshBackoffMs * 2 : 2000);
      totpRefreshNotBefore = Date.now() + Math.max(1000, totpRefreshBackoffMs);
    });
  }

  // Editing needs the live account record (email / notes / proxy are not cached);
  // saving a form populated from the cache would wipe those fields.
  async function withFreshAccount(id, fn) {
    if (!stateIsFresh) {
      const ok = await refreshState();
      if (!ok || !stateIsFresh) {
        toast(t('toast.network_error'), 'error');
        return;
      }
    }
    const acc = (state.accounts || []).find((a) => a.id === id);
    if (acc) fn(acc);
  }

  function tickTotpBars() {
    const elapsed = getElapsedSeconds();
    let needsRefresh = false;
    document.querySelectorAll('[data-totp-base]').forEach((widget) => {
      const base = parseInt(widget.dataset.totpBase || '0', 10);
      const rem = Math.max(0, base - elapsed);
      const secEl = widget.querySelector('.totp-sec');
      const fillEl = widget.querySelector('.totp-bar-fill');
      const ringEl = widget.querySelector('.totp-ring-fill');
      const pct = Math.max(0, Math.min(100, (rem / 30) * 100));
      if (secEl) secEl.textContent = `${rem}s`;
      if (fillEl) {
        fillEl.style.width = `${pct.toFixed(1)}%`;
        fillEl.classList.toggle('danger', rem <= 4);
        fillEl.classList.toggle('warn', rem > 4 && rem <= 8);
      }
      if (ringEl) {
        ringEl.style.strokeDashoffset = (100 - pct).toFixed(1);
        ringEl.classList.toggle('danger', rem <= 4);
        ringEl.classList.toggle('warn', rem > 4 && rem <= 8);
      }
      if (base > 0 && rem === 0) needsRefresh = true;
    });
    if (needsRefresh) requestTotpRefresh();
  }

  /* ------------------------------------------------------------------------
     Account Actions
     ------------------------------------------------------------------------ */

  async function togglePinAccount(id) {
    try {
      const updated = await api(`/api/accounts/${id}/pin`, { method: 'POST', body: JSON.stringify({}) });
      toast(updated.pinned ? t('toast.pinned', { label: updated.label }) : t('toast.unpinned', { label: updated.label }), 'success');
      refreshState();
    } catch (e) {
      toast(t('toast.pin_fail', { msg: e.message }), 'error');
    }
  }

  async function launchAccount(id, mode, btn = null) {
    return withButtonBusy(btn, mode === 'app' ? t('common.busy_starting') : t('common.busy_opening'), async () => {
      try {
        const res = await api(`/api/accounts/${id}/launch`, { method: 'POST', body: JSON.stringify({ mode }) });
        toast(res.message || t('toast.launched', { proxy: res.proxy }), 'success');
        refreshState();
      } catch (e) {
        toast(t('toast.launch_fail', { msg: e.message }), 'error');
      }
    });
  }

  async function stopAccount(id, btn = null) {
    return withButtonBusy(btn, null, async () => {
      try {
        const res = await api(`/api/accounts/${id}/stop`, { method: 'POST', body: JSON.stringify({}) });
        toast(res.stopped ? t('toast.stopped') : t('toast.not_running'), 'info');
        refreshState();
      } catch (e) {
        toast(t('toast.stop_fail', { msg: e.message }), 'error');
      }
    });
  }

  async function reauthAccount(id, btn = null) {
    return withButtonBusy(btn, t('common.busy_starting'), async () => {
      try {
        const res = await api(`/api/accounts/${id}/reauth`, { method: 'POST', body: JSON.stringify({}) });
        let msg = t('toast.reauth_ok');
        if (res.copied === 'password') msg += t('toast.reauth_pass', { sec: res.clear_after_sec });
        if (res.has_totp && res.totp) msg += t('toast.reauth_totp', { code: formatTotp(res.totp.code) });
        toast(msg, 'success');
        refreshState();
      } catch (e) {
        toast(t('toast.reauth_fail', { msg: e.message }), 'error');
      }
    });
  }

  async function copyAccountSecret(id, field, opts = {}) {
    try {
      const res = await api(`/api/accounts/${id}/copy`, { method: 'POST', body: JSON.stringify({ field }) });
      const fieldLabel = t(`field.${field}`) !== `field.${field}` ? t(`field.${field}`) : t('field.default');
      toast(t('toast.secret_copied', { field: fieldLabel, sec: res.clear_after_sec }), 'success');
      if (opts.fromCard) {
        // Show "Copied" in place of the value for a moment; guarded so the 1s TOTP tick
        // and the 5s state poll re-render keep the label until it expires.
        const key = `${id}:${field}`;
        copiedUntil[key] = Date.now() + 1200;
        renderAccounts();
        setTimeout(() => {
          if ((copiedUntil[key] || 0) <= Date.now()) {
            delete copiedUntil[key];
            renderAccounts();
          }
        }, 1250);
      }
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  async function createShortcut(id) {
    try {
      const res = await api(`/api/accounts/${id}/shortcut`, { method: 'POST', body: JSON.stringify({ app_mode: false }) });
      toast(t('toast.shortcut_ok', { path: res.path }), 'success');
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  async function clearCache(id) {
    try {
      const res = await api(`/api/accounts/${id}/clear-cache`, { method: 'POST', body: JSON.stringify({}) });
      toast(t('toast.cache_cleared', { mb: res.freed_mb }), 'success');
      refreshState();
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  async function deleteAccount(id, label) {
    if (!confirm(t('confirm.delete', { label }))) return;
    try {
      await api(`/api/accounts/${id}?wipe=1`, { method: 'DELETE' });
      if (drawerAccountId === id) closeDrawer();
      toast(t('toast.deleted'), 'success');
      refreshState();
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  /* ------------------------------------------------------------------------
     Account Editor Dialog (tabbed: credentials, basics, window, playbooks, storage)
     ------------------------------------------------------------------------ */

  function populateEditForm(acc) {
    $('accId').value = acc ? acc.id : '';
    $('accLabel').value = acc ? acc.label : '';
    $('accEmail').value = acc ? acc.email : '';
    $('accTags').value = acc && Array.isArray(acc.tags) ? acc.tags.join(', ') : '';
    $('accBrowser').value = acc ? acc.browser : (state.settings.default_browser || 'edge');
    $('accProxy').value = acc ? acc.proxy_url : '';
    $('accUrl').value = acc ? acc.app_url : 'https://mail.google.com';
    $('accNotes').value = acc ? acc.notes : '';
    $('accPass').value = '';
    $('accTotp').value = '';
    $('accBackup').value = '';
    $('accExtra').value = '';
    renderColorSwatches(acc ? acc.color : '#2563eb');
  }

  function resetDrawerRevealState() {
    drawerSecretsCache = null;
    drawerPassVisible = false;
    drawerBackupVisible = false;
    drawerExtraVisible = false;

    const passBox = $('drawerPassReveal');
    if (passBox) { passBox.style.display = 'none'; passBox.textContent = ''; }
    const backupBox = $('drawerBackupReveal');
    if (backupBox) { backupBox.style.display = 'none'; backupBox.textContent = ''; }
    const extraBox = $('drawerExtraReveal');
    if (extraBox) { extraBox.style.display = 'none'; extraBox.textContent = ''; }

    const togglePassBtn = $('drawerTogglePassBtn');
    if (togglePassBtn) togglePassBtn.textContent = t('drawer.show');
    const revBackupBtn = $('drawerRevealBackupBtn');
    if (revBackupBtn) revBackupBtn.textContent = t('drawer.view_saved');
    const revExtraBtn = $('drawerRevealExtraBtn');
    if (revExtraBtn) revExtraBtn.textContent = t('drawer.view_saved');
  }

  function refreshDrawerDynamicMeta(acc) {
    // 1. Sticky Live 2FA Banner
    const totpBanner = $('drawerTotpBanner');
    const totpWidget = $('drawerTotpWidget');
    if (acc && acc.has_totp && acc.totp) {
      const rem = Math.max(0, (acc.totp.remaining || 0) - getElapsedSeconds());
      const pct = Math.max(0, Math.min(100, (rem / 30) * 100));
      totpBanner.style.display = 'block';
      totpWidget.dataset.totpBase = String(acc.totp.remaining || 0);
      $('drawerTotpCode').textContent = formatTotp(acc.totp.code);
      $('drawerTotpSec').textContent = `${rem}s`;
      const bar = $('drawerTotpBar');
      bar.style.width = `${pct.toFixed(1)}%`;
      bar.classList.toggle('danger', rem <= 4);
      bar.classList.toggle('warn', rem > 4 && rem <= 8);
    } else {
      totpBanner.style.display = 'none';
      if (totpWidget) totpWidget.dataset.totpBase = '0';
    }

    // 2. Inline secret actions (only when a value is already saved)
    $('drawerPassActions').style.display = acc && acc.has_password ? 'inline-flex' : 'none';
    $('drawerBackupActions').style.display = acc && acc.has_backup_codes ? 'inline-flex' : 'none';
    $('drawerExtraActions').style.display = acc && acc.has_extra_keys ? 'inline-flex' : 'none';

    // 3. Tabs only meaningful for saved accounts (playbooks, maintenance)
    document.querySelectorAll('[data-drawer-tab="playbooks"], [data-drawer-tab="maint"]').forEach((tab) => {
      tab.style.display = acc ? '' : 'none';
    });
    if (!acc && (drawerActiveTab === 'playbooks' || drawerActiveTab === 'maint')) {
      switchDrawerTab('basic');
    }
    if (acc) {
      setDrawerPbCount(Number(acc.playbooks_count || 0));
      if (drawerActiveTab === 'playbooks') renderDrawerPlaybooksList();
      $('drawerDiskSizeText').textContent = t('drawer.maint_disk_size', { mb: acc.size_mb ?? 0 });
    } else {
      setDrawerPbCount(0);
    }
  }

  function setDrawerPbCount(count) {
    const el = $('drawerPbCount');
    if (!el) return;
    el.textContent = String(count);
    el.style.display = count > 0 ? '' : 'none';
  }

  function switchDrawerTab(tab) {
    drawerActiveTab = tab;
    const panel = document.querySelector('#accountDrawer .drawer-panel');
    if (panel) panel.dataset.activeTab = tab;
    document.querySelectorAll('[data-drawer-tab]').forEach((btn) => {
      const on = btn.dataset.drawerTab === tab;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-selected', String(on));
    });
    document.querySelectorAll('[data-drawer-pane]').forEach((pane) => {
      pane.hidden = pane.dataset.drawerPane !== tab;
    });
    if (tab === 'playbooks' && drawerAccountId) loadDrawerPlaybooks(drawerAccountId);
  }

  async function ensureDrawerSecretsLoaded() {
    const accId = drawerAccountId;
    if (!accId) return null;
    if (drawerSecretsCache && drawerSecretsCache.__accId === accId) return drawerSecretsCache;
    try {
      const secrets = await api(`/api/accounts/${encodeURIComponent(accId)}/secrets`);
      // Drawer switched or closed while waiting: never show these secrets elsewhere.
      if (drawerAccountId !== accId) return null;
      drawerSecretsCache = { ...(secrets || {}), __accId: accId };
      return drawerSecretsCache;
    } catch (e) {
      if (drawerAccountId === accId) toast(t('drawer.secrets_fail', { msg: e.message }), 'error');
      return null;
    }
  }

  async function toggleDrawerSecretField(field) {
    if (field === 'password') {
      drawerPassVisible = !drawerPassVisible;
      const box = $('drawerPassReveal');
      const btn = $('drawerTogglePassBtn');
      if (!drawerPassVisible) {
        box.style.display = 'none';
        box.textContent = '';
        btn.textContent = t('drawer.show');
        return;
      }
      const s = await ensureDrawerSecretsLoaded();
      if (!s) { drawerPassVisible = false; return; }
      box.textContent = s.password || '';
      box.style.display = s.password ? 'block' : 'none';
      btn.textContent = t('drawer.hide');
      return;
    }
    if (field === 'backup_codes') {
      drawerBackupVisible = !drawerBackupVisible;
      const box = $('drawerBackupReveal');
      const btn = $('drawerRevealBackupBtn');
      if (!drawerBackupVisible) {
        box.style.display = 'none';
        box.textContent = '';
        btn.textContent = t('drawer.view_saved');
        return;
      }
      const s = await ensureDrawerSecretsLoaded();
      if (!s) { drawerBackupVisible = false; return; }
      box.textContent = s.backup_codes || '';
      box.style.display = s.backup_codes ? 'block' : 'none';
      btn.textContent = t('drawer.hide_saved');
      return;
    }
    if (field === 'extra_keys') {
      drawerExtraVisible = !drawerExtraVisible;
      const box = $('drawerExtraReveal');
      const btn = $('drawerRevealExtraBtn');
      if (!drawerExtraVisible) {
        box.style.display = 'none';
        box.textContent = '';
        btn.textContent = t('drawer.view_saved');
        return;
      }
      const s = await ensureDrawerSecretsLoaded();
      if (!s) { drawerExtraVisible = false; return; }
      box.textContent = s.extra_keys || '';
      box.style.display = s.extra_keys ? 'block' : 'none';
      btn.textContent = t('drawer.hide_saved');
    }
  }

  function renderDrawerPlaybooksList() {
    const wrap = $('pbList');
    if (!wrap) return;
    if (!drawerPlaybooksCache || drawerPlaybooksCache.length === 0) {
      wrap.innerHTML = `<div class="pb-empty">${esc(t('pb.empty'))}</div>`;
      return;
    }
    wrap.innerHTML = drawerPlaybooksCache.map((pb) => {
      const isVerified = pb.status === 'verified';
      const statusBadge = isVerified
        ? `<span class="pill-tag running">${esc(t('pb.badge_verified'))}</span>`
        : `<span class="pill-tag hot">${esc(t('pb.badge_draft'))}</span>`;
      const scopeBadge = pb.scope === 'all'
        ? `<span class="pill-tag">${esc(t('pb.badge_all'))}</span>`
        : '';
      const siteChip = pb.site && pb.site !== 'general'
        ? `<span class="meta-chip mono">${esc(pb.site)}</span>`
        : '';
      const riskHtml = Array.isArray(pb.warnings) && pb.warnings.length > 0
        ? `<div class="pb-risk-banner">${esc(t('pb.risk_prefix'))}${esc(pb.warnings.join(', '))}</div>`
        : '';
      return `
        <div class="pb-item">
          <div class="pb-item-head">
            <div class="pb-item-title-row">
              <span class="pb-item-name">${esc(pb.name)}</span>
              ${statusBadge}
              ${scopeBadge}
              ${siteChip}
            </div>
          </div>
          ${pb.description ? `<div class="pb-item-desc">${esc(pb.description)}</div>` : ''}
          ${riskHtml}
          <div class="pb-item-actions">
            <button class="btn btn-sm" type="button" data-pb-edit="${esc(pb.id)}">${esc(t('pb.btn_edit'))}</button>
            ${!isVerified ? `<button class="btn btn-sm btn-primary" type="button" data-pb-verify="${esc(pb.id)}">${esc(t('pb.btn_verify'))}</button>` : ''}
            <button class="btn btn-sm btn-danger" type="button" data-pb-delete="${esc(pb.id)}" data-pb-name="${esc(pb.name)}">${esc(t('pb.btn_delete'))}</button>
          </div>
        </div>`;
    }).join('');
  }

  async function loadDrawerPlaybooks(accId) {
    if (!accId) return;
    try {
      const res = await api(`/api/accounts/${accId}/playbooks`);
      if (drawerAccountId !== accId) return;
      drawerPlaybooksCache = (res && res.playbooks) || [];
      setDrawerPbCount(drawerPlaybooksCache.length);
      renderDrawerPlaybooksList();
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  function openPlaybookForm(pb = null) {
    $('pbEditSlug').value = pb ? pb.slug : '';
    $('pbName').value = pb ? pb.name : '';
    $('pbSite').value = pb ? (pb.site === 'general' ? '' : pb.site) : '';
    $('pbDesc').value = pb ? pb.description : '';
    $('pbScope').value = pb ? (pb.scope || 'account') : 'account';
    $('pbContent').value = pb ? pb.content : '';
    $('pbForm').style.display = 'block';
    $('pbName').focus();
  }

  function closePlaybookForm() {
    $('pbForm').style.display = 'none';
    $('pbEditSlug').value = '';
  }

  async function saveDrawerPlaybook() {
    if (!drawerAccountId) return;
    const name = $('pbName').value.trim();
    const content = $('pbContent').value.trim();
    if (!name || !content) return toast(t('pb.need_fields'), 'error');
    const payload = {
      slug: $('pbEditSlug').value.trim() || undefined,
      name,
      site: $('pbSite').value.trim() || undefined,
      description: $('pbDesc').value.trim(),
      scope: $('pbScope').value,
      content,
    };
    try {
      await api(`/api/accounts/${drawerAccountId}/playbooks`, {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      closePlaybookForm();
      toast(t('pb.toast_saved'), 'success');
      await loadDrawerPlaybooks(drawerAccountId);
      refreshState();
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  async function verifyDrawerPlaybook(pbId) {
    const parts = String(pbId || '').split('/');
    if (parts.length !== 2) return;
    try {
      await api(`/api/playbooks/${encodeURIComponent(parts[0])}/${encodeURIComponent(parts[1])}/verify`, {
        method: 'POST',
        body: JSON.stringify({}),
      });
      toast(t('pb.toast_verified'), 'success');
      await loadDrawerPlaybooks(drawerAccountId);
      refreshState();
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  async function deleteDrawerPlaybook(pbId, name) {
    if (!confirm(t('pb.confirm_delete', { name }))) return;
    const parts = String(pbId || '').split('/');
    if (parts.length !== 2) return;
    try {
      await api(`/api/playbooks/${encodeURIComponent(parts[0])}/${encodeURIComponent(parts[1])}`, {
        method: 'DELETE',
      });
      toast(t('pb.toast_deleted'), 'success');
      await loadDrawerPlaybooks(drawerAccountId);
      refreshState();
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  function openAccountDrawer(acc, options = {}) {
    if (!options || typeof options !== 'object') options = {};
    drawerAccountId = acc ? acc.id : null;
    const isCreate = !acc;

    $('drawerTitle').textContent = isCreate ? t('drawer.create_title') : acc.label;
    $('drawerSubtitle').textContent = isCreate ? t('drawer.create_sub') : acc.email;
    $('drawerAvatar').textContent = acc ? initialOf(acc.label, acc.email, 'H') : '+';
    $('drawerAvatar').style.background = acc ? (acc.color || '#2563eb') : '#2563eb';

    resetDrawerRevealState();
    drawerPlaybooksCache = [];
    closePlaybookForm();
    populateEditForm(acc);

    // Saved accounts open on credentials; new ones start with the required basics.
    let tab = options.tab || (isCreate ? 'basic' : 'creds');
    if (options.expandPlaybooks) tab = 'playbooks';
    if (isCreate && (tab === 'playbooks' || tab === 'maint')) tab = 'basic';
    drawerActiveTab = tab;
    refreshDrawerDynamicMeta(acc);
    switchDrawerTab(tab);
    $('accountDrawer').classList.add('open');
    if (options.focusField && $(options.focusField)) {
      setTimeout(() => $(options.focusField).focus(), 260);
    }
  }

  function closeDrawer() {
    $('accountDrawer').classList.remove('open');
    drawerAccountId = null;
    drawerPlaybooksCache = [];
    closePlaybookForm();
    resetDrawerRevealState();
  }

  async function saveDrawerAccount() {
    const id = $('accId').value;
    const payload = {
      label: $('accLabel').value.trim(),
      email: $('accEmail').value.trim(),
      tags: parseTagsInput($('accTags').value),
      browser: $('accBrowser').value,
      proxy_url: $('accProxy').value.trim(),
      app_url: $('accUrl').value.trim(),
      color: $('accColor').value,
      notes: $('accNotes').value.trim(),
    };
    const pass = $('accPass').value;
    const totp = $('accTotp').value.trim();
    const backup = $('accBackup').value;
    const extra = $('accExtra').value;

    if (!id || pass !== '') payload.password = pass;
    if (!id || totp !== '') payload.totp_secret = totp;
    if (!id || backup !== '') payload.backup_codes = backup;
    if (!id || extra !== '') payload.extra_keys = extra;

    if (!payload.email) {
      switchDrawerTab('basic');
      $('accEmail').focus();
      toast(t('drawer.need_email'), 'error');
      return;
    }
    try {
      if (id) {
        await api(`/api/accounts/${id}`, { method: 'PUT', body: JSON.stringify(payload) });
        toast(t('toast.account_updated'), 'success');
      } else {
        await api('/api/accounts', { method: 'POST', body: JSON.stringify(payload) });
        toast(t('toast.account_created'), 'success');
      }
      closeDrawer();
      refreshState();
    } catch (e) {
      toast(t('toast.save_fail', { msg: e.message }), 'error');
    }
  }

  /* ------------------------------------------------------------------------
     Per-Account MCP / CDP Bridge Modal (Instant Cache + Background Refresh)
     ------------------------------------------------------------------------ */

  function renderCdpSnippetTab(tab) {
    cdpActiveTab = tab;
    document.querySelectorAll('[data-cdp-tab]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.cdpTab === tab);
    });
    const snippets = (cdpData && cdpData.snippets) || {};
    $('cdpSnippetFilename').textContent = codeLabel(CDP_TAB_FILES[tab] || 'JSON');
    $('cdpSnippetPre').textContent = snippets[tab] || t('agent.mcp_empty_snippet');
  }

  function applyCdpReadyView(res) {
    cdpData = res;
    $('cdpLoadingBox').style.display = 'none';
    $('cdpErrorBox').style.display = 'none';
    $('cdpReadyBox').style.display = 'block';
    $('cdpStatusMessage').textContent = I18n.getLang() === 'en'
      ? t('cdp.ready_default', { port: res.cdp_port })
      : (res.message || t('cdp.ready_default', { port: res.cdp_port }));
    $('cdpPortBadge').textContent = `127.0.0.1:${res.cdp_port}`;
    $('cdpHttpVal').textContent = res.cdp_http || '';
    $('cdpWsVal').textContent = res.cdp_ws || t('cdp.ws_unavailable');
    renderCdpSnippetTab(cdpActiveTab || 'claude_code');
  }

  async function openCdpModal(accId) {
    const acc = (state.accounts || []).find((a) => a.id === accId);
    cdpAccountId = accId;
    cdpData = null;

    $('cdpModalTitle').textContent = t('cdp.title_with_label', { label: acc ? acc.label : accId });
    $('cdpErrorBox').style.display = 'none';

    const activePort = acc && acc.cdp_port ? Number(acc.cdp_port) : 0;
    const cacheKey = activePort ? `${accId}:${activePort}` : '';
    const cached = cacheKey ? cdpModalCache[cacheKey] : null;

    if (cached) {
      applyCdpReadyView(cached);
    } else {
      const loadingTitle = $('cdpLoadingTitle');
      if (loadingTitle) {
        loadingTitle.textContent = activePort
          ? t('cdp.loading_reading', { port: activePort })
          : t('cdp.loading_starting');
      }
      $('cdpLoadingBox').style.display = 'flex';
      $('cdpReadyBox').style.display = 'none';
    }
    $('cdpModal').classList.add('open');

    try {
      const res = await api(`/api/accounts/${accId}/cdp`, { method: 'POST', body: JSON.stringify({}) });
      if (cdpAccountId !== accId) return;
      if (res.cdp_port) {
        cdpModalCache[`${accId}:${res.cdp_port}`] = res;
      }
      applyCdpReadyView(res);
      if (!cached || !res.reused) {
        refreshState();
      }
    } catch (e) {
      if (cdpAccountId !== accId) return;
      if (cacheKey) delete cdpModalCache[cacheKey];
      $('cdpLoadingBox').style.display = 'none';
      $('cdpReadyBox').style.display = 'none';
      $('cdpErrorBox').style.display = 'block';
      $('cdpErrorText').textContent = t('cdp.fail', { msg: e.message });
    }
  }

  function closeCdpModal() {
    $('cdpModal').classList.remove('open');
    cdpAccountId = null;
  }

  /* ------------------------------------------------------------------------
     Local Edge / Chrome Profile Importer Modal
     ------------------------------------------------------------------------ */

  function renderImportBrowserSection(browserKey, title, info) {
    const installed = Boolean(info && info.installed);
    const running = Boolean(info && info.browser_running);
    const profiles = (info && info.profiles) || [];

    const statusBadge = !installed
      ? `<span class="pill-tag">${esc(t('import.not_detected'))}</span>`
      : running
        ? `<span class="pill-tag hot">${esc(t('import.browser_running'))}</span>`
        : `<span class="pill-tag running">${esc(t('import.browser_idle'))}</span>`;

    const warningHtml = installed && running ? `
      <div class="import-warning">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4M12 17h.01"/></svg>
        <span>${esc(t('import.running_warn', { browser: title }))}</span>
      </div>` : '';

    let bodyHtml = '';
    if (!installed) {
      bodyHtml = `<div class="import-empty">${esc(t('import.not_installed', { browser: title }))}</div>`;
    } else if (profiles.length === 0) {
      bodyHtml = `<div class="import-empty">${esc(t('import.no_profiles'))}</div>`;
    } else {
      bodyHtml = `<div class="import-list">${profiles.map((p) => {
        const email = p.google_email || p.account_name || '';
        const defaultAlias = p.google_email ? p.google_email.split('@')[0] : (p.display_name || p.profile_dir);
        return `
          <div class="import-profile-row">
            <div class="import-profile-info">
              <div class="import-profile-top">
                <span class="import-profile-name">${esc(p.display_name || p.profile_dir)}</span>
                <span class="meta-chip mono">${esc(p.profile_dir)}</span>
                <span class="meta-chip">${p.size_mb ?? 0} MB</span>
                ${p.has_cookies ? `<span class="meta-chip">${esc(t('import.has_cookies'))}</span>` : ''}
              </div>
              <div class="import-profile-email">${email ? esc(email) : esc(t('import.no_email'))}</div>
            </div>
            <div class="import-profile-actions">
              <input class="input import-alias-input" type="text" value="${esc(defaultAlias)}" placeholder="${esc(t('import.alias_ph'))}" aria-label="${esc(t('import.alias_ph'))}" />
              <button class="btn btn-primary btn-sm" type="button"
                data-import-clone="1"
                data-browser="${esc(browserKey)}"
                data-profile-dir="${esc(p.profile_dir)}"
                data-email="${esc(p.google_email || p.account_name || '')}">
                ${esc(t('import.clone_btn'))}
              </button>
            </div>
          </div>`;
      }).join('')}</div>`;
    }

    return `
      <div class="import-section">
        <div class="import-section-head">
          <div class="import-browser-title">
            <span>${esc(title)}</span>
            <span class="pill-tag">${esc(t('import.profile_count', { count: profiles.length }))}</span>
          </div>
          ${statusBadge}
        </div>
        ${warningHtml}
        ${bodyHtml}
      </div>`;
  }

  function renderImportScanContent(data) {
    const browsers = (data && data.browsers) || {};
    $('importContent').innerHTML =
      renderImportBrowserSection('edge', 'Microsoft Edge', browsers.edge) +
      renderImportBrowserSection('chrome', 'Google Chrome', browsers.chrome);
  }

  async function scanLocalProfiles() {
    $('importLoadingBox').style.display = 'flex';
    $('importErrorBox').style.display = 'none';
    $('importContent').style.display = 'none';
    $('importResultNotice').style.display = 'none';

    try {
      const data = await api('/api/import/scan');
      lastImportScanData = data;
      renderImportScanContent(data);
      $('importLoadingBox').style.display = 'none';
      $('importContent').style.display = 'block';
    } catch (e) {
      $('importLoadingBox').style.display = 'none';
      $('importErrorBox').style.display = 'block';
      $('importErrorText').textContent = t('import.scan_fail', { msg: e.message });
    }
  }

  function openImportModal() {
    $('importModal').classList.add('open');
    scanLocalProfiles();
  }

  function closeImportModal() {
    $('importModal').classList.remove('open');
  }

  async function cloneLocalProfile(btn) {
    const row = btn.closest('.import-profile-row');
    const aliasInput = row ? row.querySelector('.import-alias-input') : null;
    const browser = btn.dataset.browser;
    const profileDir = btn.dataset.profileDir;
    const email = btn.dataset.email || '';
    const label = aliasInput ? aliasInput.value.trim() : '';

    let importedOk = false;
    await withButtonBusy(btn, t('common.busy_importing'), async () => {
      try {
        const res = await api('/api/import/clone', {
          method: 'POST',
          body: JSON.stringify({
            browser,
            profile_dir: profileDir,
            label,
            email,
          }),
        });
        importedOk = true;
        const accLabel = (res.account && res.account.label) || label || profileDir;
        if (res.warning) {
          $('importResultNotice').style.display = 'flex';
          $('importResultNotice').textContent = `${t('toast.import_warn', { label: accLabel, warn: res.warning })}`;
          toast(t('toast.import_warn', { label: accLabel, warn: res.warning }), 'info');
        } else {
          toast(t('toast.import_ok', { label: accLabel, mb: res.size_mb ?? 0 }), 'success');
        }
        refreshState();
      } catch (e) {
        toast(t('toast.import_fail', { msg: e.message }), 'error');
      }
    });
    if (importedOk && btn.isConnected) {
      btn.textContent = t('import.cloned_btn');
    }
  }

  /* ------------------------------------------------------------------------
     Official Login Flow (Configure -> Launch -> User-Confirmed Save)
     ------------------------------------------------------------------------ */

  function setStepperState(step) {
    const s1 = $('olStep1');
    const s2 = $('olStep2');
    const s3 = $('olStep3');

    if (step === 1) {
      s1.className = 'step-node active';
      s1.querySelector('.step-circle').textContent = '1';
      s2.className = 'step-node';
      s2.querySelector('.step-circle').textContent = '2';
      s3.className = 'step-node';
      s3.querySelector('.step-circle').textContent = '3';
    } else if (step === 2) {
      s1.className = 'step-node done';
      s1.querySelector('.step-circle').textContent = '✓';
      s2.className = 'step-node active';
      s2.querySelector('.step-circle').textContent = '2';
      s3.className = 'step-node';
      s3.querySelector('.step-circle').textContent = '3';
    } else {
      s1.className = 'step-node done';
      s1.querySelector('.step-circle').textContent = '✓';
      s2.className = 'step-node done';
      s2.querySelector('.step-circle').textContent = '✓';
      s3.className = 'step-node active';
      s3.querySelector('.step-circle').textContent = '3';
    }
  }

  function openOfficialLoginModal() {
    clearInterval(olPollTimer);
    olProfileId = null;
    olBrowser = state.settings.default_browser || 'edge';

    $('olLabel').value = '';
    $('olStartUrl').value = 'about:blank';
    $('olEmail').value = '';
    $('olTags').value = '';

    $('olStatusBox').style.display = 'none';
    $('olStatusBox').className = 'ol-status-box';
    $('olStartUrlRow').style.display = '';
    $('olEmailRow').style.display = 'none';
    $('olLaunchBtn').style.display = '';
    $('olFinishBtn').style.display = 'none';
    setStepperState(1);

    $('officialLoginModal').classList.add('open');
    $('olLabel').focus();
  }

  async function launchOfficialLoginWindow(btn) {
    const startUrl = ($('olStartUrl').value || '').trim() || 'about:blank';
    return withButtonBusy(btn, t('common.busy_opening'), async () => {
      try {
        const res = await api('/api/official-login/start', {
          method: 'POST',
          body: JSON.stringify({ start_url: startUrl }),
        });
        olProfileId = res.profile_id;
        olBrowser = res.browser || 'edge';

        $('olStartUrlRow').style.display = 'none';
        $('olEmailRow').style.display = '';
        $('olStatusBox').style.display = 'flex';
        $('olStatusBox').className = 'ol-status-box';
        $('olSpinner').style.display = 'block';
        $('olStatusTitle').textContent = t('ol.status_opened', { browser: olBrowser.toUpperCase(), proxy: res.proxy });
        $('olStatusSub').textContent = t('ol.status_opened_sub');
        $('olLaunchBtn').style.display = 'none';
        $('olFinishBtn').style.display = '';
        setStepperState(2);

        clearInterval(olPollTimer);
        olPollTimer = setInterval(pollOfficialLogin, 2000);
      } catch (e) {
        toast(t('toast.ol_start_fail', { msg: e.message }), 'error');
      }
    });
  }

  async function pollOfficialLogin() {
    if (!olProfileId) return;
    try {
      const info = await api(`/api/official-login/poll/${olProfileId}`);
      if (info.detected && info.email) {
        if (!$('olEmail').value) $('olEmail').value = info.email;
        if (!$('olLabel').value) {
          $('olLabel').value = info.name || info.email.split('@')[0];
        }
        $('olStatusBox').className = 'ol-status-box detected';
        $('olSpinner').style.display = 'none';
        $('olStatusTitle').textContent = t('ol.status_detected', { email: info.email });
        $('olStatusSub').textContent = t('ol.status_detected_sub');
        setStepperState(3);
      } else if (info.has_session) {
        $('olStatusBox').className = 'ol-status-box session';
        $('olStatusTitle').textContent = t('ol.status_session');
        $('olStatusSub').textContent = t('ol.status_session_sub');
      }
    } catch (e) {
      console.error('pollOfficialLogin error:', e);
    }
  }

  async function finishOfficialLogin(btn) {
    if (!olProfileId) return;
    clearInterval(olPollTimer);
    const pid = olProfileId;
    const rawStartUrl = ($('olStartUrl').value || '').trim();
    const appUrl = rawStartUrl && rawStartUrl !== 'about:blank' ? rawStartUrl : 'about:blank';
    const tags = parseTagsInput($('olTags').value);

    return withButtonBusy(btn, t('common.busy_saving'), async () => {
      try {
        const acc = await api('/api/official-login/finish', {
          method: 'POST',
          body: JSON.stringify({
            profile_id: pid,
            label: $('olLabel').value.trim(),
            email: $('olEmail').value.trim(),
            app_url: appUrl,
            tags,
            browser: olBrowser,
          }),
        });
        olProfileId = null;
        $('officialLoginModal').classList.remove('open');
        toast(t('toast.ol_saved', { label: acc.label }), 'success');
        refreshState();
      } catch (e) {
        toast(t('toast.save_fail', { msg: e.message }), 'error');
      }
    });
  }

  async function cancelOfficialLogin() {
    clearInterval(olPollTimer);
    const pid = olProfileId;
    olProfileId = null;
    $('officialLoginModal').classList.remove('open');
    if (pid) {
      try {
        await api('/api/official-login/cancel', { method: 'POST', body: JSON.stringify({ profile_id: pid }) });
      } catch {}
    }
  }

  /* ------------------------------------------------------------------------
     Network / Proxy (FlClash), Router, Settings & Backup/Restore
     ------------------------------------------------------------------------ */

  function switchFlclashMode(mode) {
    flclashMode = mode;
    document.querySelectorAll('[data-flclash-mode]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.flclashMode === mode);
    });
    $('flclashSinglePane').style.display = mode === 'single' ? '' : 'none';
    $('flclashMultiPane').style.display = mode === 'multi' ? '' : 'none';
  }

  function renderFlclashAssignments(assignments) {
    const wrap = $('flclashAssignmentsList');
    if (!wrap) return;
    if (!assignments || assignments.length === 0) {
      wrap.innerHTML = `<div class="import-empty">${esc(t('settings.multi_empty'))}</div>`;
      return;
    }
    wrap.innerHTML = assignments.map((item) => `
      <div class="assignment-row">
        <div><strong>${esc(item.label)}</strong> <span style="color:var(--text-muted)">(${esc(item.email || '')})</span></div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <span class="meta-chip mono">${esc(item.proxy_url || `http://127.0.0.1:${item.port}`)}</span>
          <span class="pill-tag cdp">${esc(item.group)}</span>
        </div>
      </div>`).join('');
  }

  async function loadFlclashRules() {
    try {
      flclashRules = await api('/api/flclash/rules');
      flclashRulesLoaded = true;
      $('flclashJsPre').textContent = flclashRules.js || '';
      $('flclashYamlPre').textContent = flclashRules.yaml || '';
      $('flclashMultiJsPre').textContent = flclashRules.multiport_js || '';
      $('flclashMultiYamlPre').textContent = flclashRules.multiport_yaml || '';
      renderFlclashAssignments(flclashRules.assignments || []);
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  async function assignFlclashMultiPorts(btn) {
    const basePort = parseInt($('multiBasePort').value || '17890', 10) || 17890;
    return withButtonBusy(btn, t('common.busy_assigning'), async () => {
      try {
        const res = await api('/api/flclash/assign-ports', {
          method: 'POST',
          body: JSON.stringify({ base_port: basePort }),
        });
        flclashRules.multiport_js = res.multiport_js || '';
        flclashRules.multiport_yaml = res.multiport_yaml || '';
        flclashRules.assignments = res.assignments || [];
        $('flclashMultiJsPre').textContent = flclashRules.multiport_js;
        $('flclashMultiYamlPre').textContent = flclashRules.multiport_yaml;
        renderFlclashAssignments(flclashRules.assignments);
        toast(t('toast.ports_assigned', { count: (res.assignments || []).length }), 'success');
        refreshState();
      } catch (e) {
        toast(t('toast.assign_fail', { msg: e.message }), 'error');
      }
    });
  }

  async function saveFlclashSettings() {
    const snap = snapshotFields(['setHost', 'setPort', 'setGroup', 'setNode']);
    try {
      await api('/api/settings', {
        method: 'POST',
        body: JSON.stringify({
          flclash_host: $('setHost').value.trim(),
          flclash_port: $('setPort').value.trim(),
          flclash_group_name: $('setGroup').value.trim(),
          flclash_node_name: $('setNode').value.trim(),
        }),
      });
      clearDirty(snap);
      await loadFlclashRules();
      await refreshState();
      toast(t('toast.proxy_saved'), 'success');
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  async function probeExitIp() {
    toast(t('toast.probing_ip'));
    const chip = $('sidebarExitIp');
    const panelRes = $('flclashProbeResult');
    try {
      const res = await api('/api/flclash/probe');
      if (res.ok) {
        const loc = [res.country, res.region, res.city].filter(Boolean).join(' ');
        chip.innerHTML = `<strong>${esc(res.ip)}</strong><br>${esc(loc)} · ${esc(res.isp || '')}`;
        chip.classList.add('visible');
        panelRes.className = 'probe-result visible';
        panelRes.innerHTML = `<span><strong>${esc(t('toast.probe_banner'))}</strong><code>${esc(res.ip)}</code> · ${esc(loc)}</span><span>${esc(res.isp || '')}</span>`;
        toast(t('toast.probe_ok', { ip: res.ip, loc }), 'success');
      } else {
        chip.textContent = res.error || t('toast.probe_fail');
        chip.classList.add('visible');
        panelRes.className = 'probe-result visible error';
        panelRes.textContent = res.error || t('toast.probe_fail');
        toast(res.error || t('toast.probe_fail'), 'error');
      }
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  // General settings save as soon as they change (POST /api/settings merges keys).
  async function saveSetting(key, value) {
    try {
      await api('/api/settings', {
        method: 'POST',
        body: JSON.stringify({ [key]: value }),
      });
      await refreshState();
      toast(t('toast.setting_saved'), 'success');
      return true;
    } catch (e) {
      toast(t('toast.save_fail', { msg: e.message }), 'error');
      return false;
    }
  }

  function commitClipSec() {
    const input = $('setClipSec');
    const raw = String(input.value || '').trim();
    let n = parseInt(raw === '' ? '0' : raw, 10);
    if (!Number.isFinite(n)) n = 0;
    n = Math.max(0, Math.min(300, n));
    input.value = String(n);
    const current = String((state.settings && state.settings.clipboard_clear_sec) ?? '');
    if (String(n) === current) {
      dirtyFields.delete('setClipSec');
      return;
    }
    const snap = { setClipSec: input.value };
    saveSetting('clipboard_clear_sec', String(n)).then((ok) => {
      if (ok) clearDirty(snap);
    });
  }

  function switchSettingsTab(tab) {
    document.querySelectorAll('[data-settings-tab]').forEach((btn) => {
      const on = btn.dataset.settingsTab === tab;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-selected', String(on));
    });
    document.querySelectorAll('[data-settings-pane]').forEach((pane) => {
      pane.hidden = pane.dataset.settingsPane !== tab;
    });
    if (tab === 'network' && !flclashRulesLoaded) loadFlclashRules();
  }

  /* Quick settings flyout (sidebar footer) */

  function openQuickPanel() {
    const panel = $('quickSettingsPanel');
    if (!panel) return;
    panel.hidden = false;
    $('quickSettingsBtn').setAttribute('aria-expanded', 'true');
  }

  function closeQuickPanel() {
    const panel = $('quickSettingsPanel');
    if (!panel || panel.hidden) return;
    panel.hidden = true;
    $('quickSettingsBtn').setAttribute('aria-expanded', 'false');
  }

  function isQuickPanelOpen() {
    const panel = $('quickSettingsPanel');
    return Boolean(panel && !panel.hidden);
  }

  async function saveRouterSettings() {
    const snap = snapshotFields(['setRouterFallback', 'setRouterPatterns']);
    try {
      await api('/api/settings', {
        method: 'POST',
        body: JSON.stringify({
          router_fallback_browser: $('setRouterFallback').value,
          router_patterns: $('setRouterPatterns').value,
        }),
      });
      clearDirty(snap);
      await refreshState();
      toast(t('toast.router_saved'), 'success');
    } catch (e) {
      toast(t('toast.save_fail', { msg: e.message }), 'error');
    }
  }

  async function registerRouter(btn) {
    return withButtonBusy(btn, t('common.busy_registering'), async () => {
      try {
        await api('/api/router/register', {
          method: 'POST',
          body: JSON.stringify({ open_settings: true }),
        });
        toast(t('toast.router_registered'), 'success');
        refreshState();
      } catch (e) {
        toast(t('toast.router_reg_fail', { msg: e.message }), 'error');
      }
    });
  }

  async function unregisterRouter(btn) {
    return withButtonBusy(btn, t('common.busy_unregistering'), async () => {
      try {
        await api('/api/router/unregister', { method: 'POST', body: JSON.stringify({}) });
        toast(t('toast.router_unregistered'), 'info');
        refreshState();
      } catch (e) {
        toast(t('toast.router_unreg_fail', { msg: e.message }), 'error');
      }
    });
  }

  async function openRouterSettings() {
    try {
      await api('/api/router/open-settings', { method: 'POST', body: JSON.stringify({}) });
      toast(t('toast.router_settings_opened'), 'success');
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  async function testRouterPopup(btn) {
    return withButtonBusy(btn, t('common.busy_popping'), async () => {
      try {
        await api('/api/router/test', { method: 'POST', body: JSON.stringify({}) });
        toast(t('toast.router_test_ok'), 'success');
      } catch (e) {
        toast(t('toast.router_test_fail', { msg: e.message }), 'error');
      }
    });
  }

  async function saveSyncConfig(btn) {
    const folder = $('syncFolderInput').value.trim();
    const passphrase = $('syncPassInput').value;
    const payload = { sync_folder: folder, sync_auto: syncAutoLocal };
    if (passphrase !== '') payload.passphrase = passphrase;
    const snap = snapshotFields(['syncFolderInput']);
    const savedAuto = syncAutoLocal;

    return withButtonBusy(btn, t('common.busy_saving'), async () => {
      try {
        await api('/api/sync/config', { method: 'POST', body: JSON.stringify(payload) });
        clearDirty(snap);
        if (syncAutoLocal === savedAuto) syncAutoDirty = false;
        $('syncPassInput').value = '';
        toast(t('toast.sync_saved'), 'success');
        refreshState();
      } catch (e) {
        toast(t('toast.save_fail', { msg: e.message }), 'error');
      }
    });
  }

  async function pushCloudSync(btn) {
    const payload = {};
    const folder = $('syncFolderInput').value.trim();
    const passphrase = $('syncPassInput').value;
    if (folder) payload.sync_folder = folder;
    if (passphrase) payload.passphrase = passphrase;

    return withButtonBusy(btn, t('common.busy_pushing'), async () => {
      try {
        const res = await api('/api/sync/push', { method: 'POST', body: JSON.stringify(payload) });
        toast(t('toast.sync_pushed', { count: res.accounts_count ?? 0 }), 'success');
        refreshState();
      } catch (e) {
        toast(t('toast.sync_push_fail', { msg: e.message }), 'error');
      }
    });
  }

  async function pullCloudSync(btn) {
    const payload = {};
    const folder = $('syncFolderInput').value.trim();
    const passphrase = $('syncPassInput').value;
    if (folder) payload.sync_folder = folder;
    if (passphrase) payload.passphrase = passphrase;

    return withButtonBusy(btn, t('common.busy_pulling'), async () => {
      try {
        const res = await api('/api/sync/pull', { method: 'POST', body: JSON.stringify(payload) });
        toast(t('toast.sync_pulled', { imported: res.imported ?? 0, updated: res.updated ?? 0 }), 'success');
        refreshState();
      } catch (e) {
        toast(t('toast.sync_pull_fail', { msg: e.message }), 'error');
      }
    });
  }

  function syncAutostartSwitches() {
    const on = Boolean(state.autostart);
    document.querySelectorAll('[data-autostart-switch]').forEach((sw) => {
      sw.classList.toggle('on', on);
      sw.setAttribute('aria-checked', String(on));
    });
  }

  async function toggleAutostart() {
    try {
      const res = await api('/api/autostart', { method: 'POST', body: JSON.stringify({ enabled: !state.autostart }) });
      state.autostart = Boolean(res.autostart);
      syncAutostartSwitches();
      $('autostartMiniText').textContent = state.autostart ? t('sidebar.autostart_on') : t('sidebar.autostart_off');
      toast(state.autostart ? t('toast.autostart_on') : t('toast.autostart_off'), 'success');
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  async function exportVault() {
    const passphrase = $('vaultPass').value;
    if (passphrase.length < 6) return toast(t('toast.pass_too_short'), 'error');
    try {
      const res = await api('/api/vault/export', {
        method: 'POST',
        body: JSON.stringify({ passphrase, save_to_disk: true, reveal: true }),
      });
      if (res && res.saved_path) {
        toast(t('toast.exported_path', { path: res.saved_path }), 'success');
        return;
      }
      const bundle = (res && res.bundle) || res;
      const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: 'application/json' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `handoff_backup_${new Date().toISOString().slice(0, 10)}.ghub`;
      a.click();
      URL.revokeObjectURL(a.href);
      toast(t('toast.exported'), 'success');
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  async function importVault(evt) {
    const file = evt.target.files[0];
    evt.target.value = '';
    if (!file) return;
    const passphrase = $('vaultPass').value;
    if (!passphrase) return toast(t('toast.need_pass'), 'error');
    try {
      const text = await file.text();
      const bundle = JSON.parse(text);
      const res = await api('/api/vault/import', { method: 'POST', body: JSON.stringify({ bundle, passphrase }) });
      toast(t('toast.imported_vault', { imported: res.imported, updated: res.updated }), 'success');
      refreshState();
    } catch (e) {
      toast(t('toast.import_vault_fail', { msg: e.message }), 'error');
    }
  }

  /* ------------------------------------------------------------------------
     Event Delegation & Wiring
     ------------------------------------------------------------------------ */

  function bindEvents() {
    // Sidebar nav
    document.querySelectorAll('.nav-item[data-view]').forEach((btn) => {
      btn.addEventListener('click', () => switchView(btn.dataset.view));
    });

    // Primary CTAs (topbar)
    $('topbarOfficialLoginBtn').addEventListener('click', openOfficialLoginModal);
    $('topbarImportLocalBtn').addEventListener('click', openImportModal);
    $('manualAddBtn').addEventListener('click', () => openAccountDrawer(null, 'create'));

    // Search & filter bar
    $('accountSearchInput').addEventListener('input', (e) => {
      searchQuery = e.target.value;
      renderAccounts();
    });
    $('accountFilterBar').addEventListener('click', (e) => {
      const chip = e.target.closest('[data-filter]');
      if (!chip) return;
      activeFilter = chip.dataset.filter || 'all';
      renderAccounts();
    });

    // Quick-add tag chips in Official Login modal & Account Drawer
    document.querySelectorAll('.quick-tags[data-tag-target]').forEach((wrap) => {
      const targetId = wrap.dataset.tagTarget;
      wrap.addEventListener('click', (e) => {
        const btn = e.target.closest('[data-add-tag]');
        if (!btn) return;
        const tag = btn.dataset.addTagKey ? t(btn.dataset.addTagKey) : btn.dataset.addTag;
        appendTagToInput(targetId, tag);
      });
    });

    // Account card & empty hero delegated clicks
    $('accountsContainer').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-action]');
      if (!btn) return;
      const action = btn.dataset.action;
      const id = btn.dataset.id;

      if (action === 'toggle-menu') {
        e.stopPropagation();
        openMenuAccId = openMenuAccId === id ? null : id;
        renderAccounts();
        return;
      }

      if (openMenuAccId) {
        openMenuAccId = null;
        renderAccounts();
      }

      if (action === 'official-login') return openOfficialLoginModal();
      if (action === 'import-local') return openImportModal();
      if (action === 'manual-add') return openAccountDrawer(null);
      if (action === 'toggle-pin') return togglePinAccount(id);
      if (action === 'launch') return launchAccount(id, btn.dataset.mode || 'normal', btn);
      if (action === 'reauth') return reauthAccount(id, btn);
      if (action === 'stop') return stopAccount(id, btn);
      if (action === 'open-cdp') return openCdpModal(id);
      if (action === 'copy-secret') return copyAccountSecret(id, btn.dataset.field, { fromCard: true });
      if (action === 'add-cred') {
        const focusField = btn.dataset.field === 'totp' ? 'accTotp' : 'accPass';
        return withFreshAccount(id, (acc) => openAccountDrawer(acc, { tab: 'creds', focusField }));
      }
      if (action === 'copy-email') return copyPlainText(btn.dataset.email, t('toast.copied_email'));
      if (action === 'shortcut') return createShortcut(id);
      if (action === 'clear-cache') return clearCache(id);
      if (action === 'delete') return deleteAccount(id, btn.dataset.label || '');
      if (action === 'open-edit') {
        return withFreshAccount(id, (acc) => openAccountDrawer(acc));
      }
      if (action === 'open-playbooks') {
        return withFreshAccount(id, (acc) => openAccountDrawer(acc, { expandPlaybooks: true }));
      }
    });

    // Close overflow menu on outside click
    document.addEventListener('click', (e) => {
      if (openMenuAccId && !e.target.closest('.menu-anchor')) {
        openMenuAccId = null;
        renderAccounts();
      }
    });

    // Drawer controls (single-page edit + on-demand secret actions + cache cleanup)
    $('drawerCloseBtn').addEventListener('click', closeDrawer);
    $('drawerCancelBtn').addEventListener('click', closeDrawer);
    $('drawerSaveBtn').addEventListener('click', saveDrawerAccount);
    $('drawerCopyTotpBtn').addEventListener('click', () => {
      if (drawerAccountId) copyAccountSecret(drawerAccountId, 'totp');
    });
    $('drawerTogglePassBtn').addEventListener('click', () => toggleDrawerSecretField('password'));
    $('drawerCopyPassBtn').addEventListener('click', () => {
      if (drawerAccountId) copyAccountSecret(drawerAccountId, 'password');
    });
    $('drawerRevealBackupBtn').addEventListener('click', () => toggleDrawerSecretField('backup_codes'));
    $('drawerCopyBackupBtn').addEventListener('click', () => {
      if (drawerAccountId) copyAccountSecret(drawerAccountId, 'backup_codes');
    });
    $('drawerRevealExtraBtn').addEventListener('click', () => toggleDrawerSecretField('extra_keys'));
    $('drawerCopyExtraBtn').addEventListener('click', () => {
      if (drawerAccountId) copyAccountSecret(drawerAccountId, 'extra_keys');
    });
    $('drawerClearCacheBtn').addEventListener('click', (e) => {
      if (!drawerAccountId) return;
      withButtonBusy(e.currentTarget, t('common.busy_starting'), () => clearCache(drawerAccountId));
    });
    document.querySelectorAll('[data-drawer-tab]').forEach((btn) => {
      btn.addEventListener('click', () => switchDrawerTab(btn.dataset.drawerTab));
    });
    $('pbNewBtn').addEventListener('click', () => openPlaybookForm(null));
    $('pbCancelBtn').addEventListener('click', closePlaybookForm);
    $('pbSaveBtn').addEventListener('click', saveDrawerPlaybook);
    $('pbList').addEventListener('click', (e) => {
      const editBtn = e.target.closest('[data-pb-edit]');
      if (editBtn) {
        const pb = drawerPlaybooksCache.find((p) => p.id === editBtn.dataset.pbEdit);
        if (pb) openPlaybookForm(pb);
        return;
      }
      const verBtn = e.target.closest('[data-pb-verify]');
      if (verBtn) return verifyDrawerPlaybook(verBtn.dataset.pbVerify);
      const delBtn = e.target.closest('[data-pb-delete]');
      if (delBtn) return deleteDrawerPlaybook(delBtn.dataset.pbDelete, delBtn.dataset.pbName || '');
    });
    document.querySelectorAll('[data-url-preset]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const urlInput = $('accUrl');
        urlInput.value = btn.dataset.urlPreset || '';
        urlInput.focus();
      });
    });
    $('accountDrawer').addEventListener('mousedown', (e) => {
      drawerBackdropMouseDown = e.target === $('accountDrawer');
    });
    $('accountDrawer').addEventListener('click', (e) => {
      if (drawerBackdropMouseDown && e.target === $('accountDrawer')) closeDrawer();
      drawerBackdropMouseDown = false;
    });

    // Official Login Modal controls
    $('olCancelBtn').addEventListener('click', cancelOfficialLogin);
    $('olCloseXBtn').addEventListener('click', cancelOfficialLogin);
    $('olLaunchBtn').addEventListener('click', (e) => launchOfficialLoginWindow(e.currentTarget));
    $('olFinishBtn').addEventListener('click', (e) => finishOfficialLogin(e.currentTarget));
    document.querySelectorAll('[data-ol-url]').forEach((btn) => {
      btn.addEventListener('click', () => {
        $('olStartUrl').value = btn.dataset.olUrl || 'about:blank';
        $('olStartUrl').focus();
      });
    });

    // Per-Account MCP / CDP Modal controls
    $('cdpCloseXBtn').addEventListener('click', closeCdpModal);
    $('cdpDoneBtn').addEventListener('click', closeCdpModal);
    $('cdpModal').addEventListener('click', (e) => {
      if (e.target === $('cdpModal')) closeCdpModal();
    });
    $('cdpRetryBtn').addEventListener('click', () => {
      if (cdpAccountId) openCdpModal(cdpAccountId);
    });
    $('cdpRefreshBtn').addEventListener('click', () => {
      if (cdpAccountId) openCdpModal(cdpAccountId);
    });
    $('cdpSwitchUnifiedBtn').addEventListener('click', () => {
      closeCdpModal();
      switchView('agent');
    });
    document.querySelectorAll('[data-cdp-tab]').forEach((btn) => {
      btn.addEventListener('click', () => renderCdpSnippetTab(btn.dataset.cdpTab));
    });
    $('copyCdpHttpBtn').addEventListener('click', (e) => {
      if (cdpData && cdpData.cdp_http) copyPlainText(cdpData.cdp_http, t('toast.copied_http'), e.currentTarget);
    });
    $('copyCdpWsBtn').addEventListener('click', (e) => {
      if (cdpData && cdpData.cdp_ws) copyPlainText(cdpData.cdp_ws, t('toast.copied_ws'), e.currentTarget);
    });
    $('copyCdpSnippetBtn').addEventListener('click', (e) => {
      const txt = (cdpData && cdpData.snippets && cdpData.snippets[cdpActiveTab]) || '';
      if (txt) copyPlainText(txt, t('toast.copied_mcp'), e.currentTarget);
    });

    // Agent Bridge View controls
    $('agentRefreshMcpBtn').addEventListener('click', loadUnifiedMcp);
    document.querySelectorAll('[data-unified-tab]').forEach((btn) => {
      btn.addEventListener('click', () => renderUnifiedMcpTab(btn.dataset.unifiedTab));
    });
    $('copyAgentMcpBtn').addEventListener('click', (e) => {
      const txt = (unifiedMcpData && unifiedMcpData[unifiedMcpTab]) || '';
      if (txt) copyPlainText(txt, t('toast.copied_unified'), e.currentTarget);
    });
    $('copyTryPromptBtn').addEventListener('click', (e) => {
      copyPlainText(getTryPromptText(), t('toast.copied_clip'), e.currentTarget);
    });
    $('agentMarkDoneBtn').addEventListener('click', () => {
      writeAgentSetup({ done: true, tool: unifiedMcpTab || 'claude_code', at: Date.now() });
      renderAgentSetupState();
      $('view-agent').scrollIntoView({ block: 'start' });
    });
    $('agentChangeToolBtn').addEventListener('click', reopenAgentGuide);
    $('agentReplayGuideBtn').addEventListener('click', reopenAgentGuide);
    document.querySelectorAll('[data-skill-tab]').forEach((btn) => {
      btn.addEventListener('click', () => renderSkillTab(btn.dataset.skillTab));
    });
    $('copySkillCmdBtn').addEventListener('click', (e) => {
      const skill = (unifiedMcpData && unifiedMcpData.skill) || {};
      const cmd = (
        skillTab === 'manual'
          ? skill.local_skill_dir
          : skillTab === 'local'
            ? skill.local_cmd
            : skill.github_cmd
      ) || $('skillCmdPre').textContent;
      if (cmd && cmd !== t('agent.skill_loading')) {
        copyPlainText(cmd.trim(), t('toast.copied_skill'), e.currentTarget);
      }
    });
    $('agentActiveCdpList').addEventListener('click', (e) => {
      const copyBtn = e.target.closest('[data-agent-copy-http]');
      if (copyBtn) return copyPlainText(copyBtn.dataset.agentCopyHttp, t('toast.copied_http'), copyBtn);
      const openBtn = e.target.closest('[data-agent-open-cdp]');
      if (openBtn) return openCdpModal(openBtn.dataset.agentOpenCdp);
      const stopBtn = e.target.closest('[data-agent-stop]');
      if (stopBtn) return stopAccount(stopBtn.dataset.agentStop, stopBtn);
    });

    // Local Edge / Chrome Importer Modal controls
    $('importCloseXBtn').addEventListener('click', closeImportModal);
    $('importDoneBtn').addEventListener('click', closeImportModal);
    $('importRescanBtn').addEventListener('click', scanLocalProfiles);
    $('importRetryBtn').addEventListener('click', scanLocalProfiles);
    $('importModal').addEventListener('click', (e) => {
      if (e.target === $('importModal')) closeImportModal();
    });
    $('importContent').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-import-clone]');
      if (btn) cloneLocalProfile(btn);
    });

    // Network / Proxy (FlClash) controls inside Settings
    document.querySelectorAll('[data-flclash-mode]').forEach((btn) => {
      btn.addEventListener('click', () => switchFlclashMode(btn.dataset.flclashMode));
    });
    $('flclashRulesDetails').addEventListener('toggle', (e) => {
      if (e.currentTarget.open && !flclashRulesLoaded) loadFlclashRules();
    });
    $('assignMultiPortsBtn').addEventListener('click', (e) => assignFlclashMultiPorts(e.currentTarget));
    $('copyMultiJsBtn').addEventListener('click', (e) => copyPlainText(flclashRules.multiport_js, t('toast.copied_multi_js'), e.currentTarget));
    $('copyMultiYamlBtn').addEventListener('click', (e) => copyPlainText(flclashRules.multiport_yaml, t('toast.copied_multi_yaml'), e.currentTarget));
    $('sidebarProbeBtn').addEventListener('click', probeExitIp);
    $('flclashProbeBtn').addEventListener('click', probeExitIp);
    $('saveFlclashBtn').addEventListener('click', saveFlclashSettings);
    $('saveFlclashRulesBtn').addEventListener('click', saveFlclashSettings);
    $('copyJsBtn').addEventListener('click', (e) => copyPlainText(flclashRules.js, t('toast.copied_js'), e.currentTarget));
    $('copyYamlBtn').addEventListener('click', (e) => copyPlainText(flclashRules.yaml, t('toast.copied_yaml'), e.currentTarget));

    // Backup & General Settings controls
    $('exportVaultBtn').addEventListener('click', exportVault);
    $('importVaultBtn').addEventListener('click', () => $('importFile').click());
    $('importFile').addEventListener('change', importVault);
    document.querySelectorAll('[data-autostart-switch]').forEach((sw) => {
      sw.addEventListener('click', toggleAutostart);
    });
    document.querySelectorAll('select[data-autosave]').forEach((sel) => {
      sel.addEventListener('change', () => saveSetting(sel.dataset.autosave, sel.value));
    });
    $('setClipSec').addEventListener('change', commitClipSec);
    // Unsaved edits in settings / router / sync forms survive the 5s state poll.
    for (const id of DIRTY_TRACKED_FIELDS) {
      const el = $(id);
      if (!el) continue;
      el.addEventListener('input', () => markDirty(id));
      if (el.tagName === 'SELECT') el.addEventListener('change', () => markDirty(id));
    }
    $('setClipSec').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') e.currentTarget.blur();
    });
    document.querySelectorAll('[data-settings-tab]').forEach((btn) => {
      btn.addEventListener('click', () => switchSettingsTab(btn.dataset.settingsTab));
    });

    // Bento overview card quick navigation
    const bentoWin = $('bentoWindowsCard');
    if (bentoWin) {
      bentoWin.addEventListener('click', () => {
        const hasRunning = (state.accounts || []).some((a) => a.running || a.cdp_port);
        activeFilter = activeFilter === 'running' ? 'all' : (hasRunning ? 'running' : 'all');
        renderAccounts();
      });
    }
    const bentoProxy = $('bentoProxyCard');
    if (bentoProxy) {
      bentoProxy.addEventListener('click', () => {
        switchView('settings');
        switchSettingsTab('network');
      });
    }
    const bentoAgent = $('bentoAgentCard');
    if (bentoAgent) {
      bentoAgent.addEventListener('click', () => {
        switchView('agent');
      });
    }

    // Quick settings flyout
    $('quickSettingsBtn').addEventListener('click', (e) => {
      e.stopPropagation();
      if (isQuickPanelOpen()) closeQuickPanel();
      else openQuickPanel();
    });
    $('quickOpenSettingsBtn').addEventListener('click', () => {
      closeQuickPanel();
      switchView('settings');
    });
    document.addEventListener('mousedown', (e) => {
      if (!isQuickPanelOpen()) return;
      if (e.target.closest('#quickSettingsPanel') || e.target.closest('#quickSettingsBtn')) return;
      closeQuickPanel();
    });

    // Cloud Folder Auto-Sync controls
    $('syncAutoSwitch').addEventListener('click', () => {
      syncAutoLocal = !syncAutoLocal;
      syncAutoDirty = true;
      const sw = $('syncAutoSwitch');
      sw.classList.toggle('on', syncAutoLocal);
      sw.setAttribute('aria-checked', String(syncAutoLocal));
    });
    $('syncSaveConfigBtn').addEventListener('click', (e) => saveSyncConfig(e.currentTarget));
    $('syncPushBtn').addEventListener('click', (e) => pushCloudSync(e.currentTarget));
    $('syncPullBtn').addEventListener('click', (e) => pullCloudSync(e.currentTarget));

    // OAuth Default Browser Router controls
    $('routerRegisterBtn').addEventListener('click', (e) => registerRouter(e.currentTarget));
    $('routerUnregisterBtn').addEventListener('click', (e) => unregisterRouter(e.currentTarget));
    $('routerOpenSettingsBtn').addEventListener('click', openRouterSettings);
    $('routerTestBtn').addEventListener('click', (e) => testRouterPopup(e.currentTarget));
    $('saveRouterSettingsBtn').addEventListener('click', saveRouterSettings);
    const resetRouterBtn = $('resetRouterPatternsBtn');
    if (resetRouterBtn) {
      resetRouterBtn.addEventListener('click', () => {
        $('setRouterPatterns').value = DEFAULT_ROUTER_PATTERNS;
        markDirty('setRouterPatterns');
        toast(t('router.toast_reset_done'), 'info');
      });
    }
    document.querySelectorAll('[data-router-preset]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const rule = (btn.dataset.routerPreset || '').trim();
        if (!rule) return;
        const ta = $('setRouterPatterns');
        const lines = String(ta.value || '')
          .split(/\r?\n/)
          .map((l) => l.trim())
          .filter(Boolean);
        if (lines.some((l) => l.toLowerCase() === rule.toLowerCase())) {
          toast(t('router.toast_preset_exists', { rule }), 'info');
          return;
        }
        lines.push(rule);
        ta.value = lines.join('\n');
        markDirty('setRouterPatterns');
        toast(t('router.toast_preset_added', { rule }), 'success');
      });
    });

    // Keyboard Escape
    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      if (isQuickPanelOpen()) {
        closeQuickPanel();
        $('quickSettingsBtn').focus();
      } else if (openMenuAccId) {
        openMenuAccId = null;
        renderAccounts();
      } else if ($('accountDrawer').classList.contains('open')) {
        closeDrawer();
      } else if ($('importModal').classList.contains('open')) {
        closeImportModal();
      } else if ($('cdpModal').classList.contains('open')) {
        closeCdpModal();
      } else if ($('officialLoginModal').classList.contains('open')) {
        cancelOfficialLogin();
      }
    });
  }

  /* ------------------------------------------------------------------------
     Bootstrap
     ------------------------------------------------------------------------ */

  initTheme();
  initLanguage();
  bindEvents();
  hydrateCachedState();
  refreshState();
  setInterval(() => {
    // Skip the poll while a previous /api/state is still pending (it can be slow).
    if (document.visibilityState !== 'hidden' && refreshInFlight === 0) refreshState();
  }, 5000);
  setInterval(() => {
    if (document.visibilityState !== 'hidden') tickTotpBars();
  }, 1000);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') refreshState();
  });
})();
