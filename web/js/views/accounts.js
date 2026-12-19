/* ==========================================================================
   Accounts View — Bento Overview, Filter Bar, Account Cards & Actions
   ========================================================================== */

import { api } from '../core/api.js';
import {
  store,
  getElapsedSeconds,
  refreshState,
  requestTotpRefresh,
} from '../core/state.js';
import {
  $,
  t,
  esc,
  initialOf,
  formatTotp,
  toast,
  withButtonBusy,
  buildAvatarColorMap,
  resolveAccountAvatarColor,
  isDefaultAutoNote,
  ICON_BROWSER_EDGE,
  ICON_BROWSER_CHROME,
} from '../core/utils.js';
import { closeDrawer } from '../components/drawer.js';

// In-memory cache of latest zero-cookie login health check per account
const loginHealthCache = new Map();

export function renderFilterBar(all) {
  const bar = $('accountFilterBar');
  if (!all.length) {
    bar.style.display = 'none';
    store.lastFilterBarHtml = '';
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

  if (store.activeFilter.startsWith('tag:') && !tagCounts.has(store.activeFilter.slice(4))) {
    store.activeFilter = 'all';
  }

  const chips = [
    { key: 'all', label: t('filter.all'), count: all.length },
    { key: 'running', label: t('filter.running'), count: runningCount },
    { key: 'pinned', label: t('filter.pinned'), count: pinnedCount },
  ];
  for (const [tag, count] of tagCounts.entries()) {
    chips.push({ key: `tag:${tag}`, label: tag, count });
  }

  const chipsHtml = chips
    .map(
      (c) => `<button type="button" class="filter-chip ${store.activeFilter === c.key ? 'active' : ''}" data-filter="${esc(c.key)}">${esc(c.label)} <span class="filter-chip-count">${c.count}</span></button>`
    )
    .join('');

  let bundleActionsHtml = '';
  if (store.activeFilter.startsWith('tag:')) {
    const activeTag = store.activeFilter.slice(4);
    const tagTotal = tagCounts.get(activeTag) || 0;
    bundleActionsHtml = `
      <div class="bundle-actions">
        <button type="button" class="btn btn-sm btn-primary" data-bundle-action="launch" data-tag="${esc(activeTag)}">一键打开整组独立窗口 (${tagTotal})</button>
        <button type="button" class="btn btn-sm" data-bundle-action="stop" data-tag="${esc(activeTag)}">一键关闭整组</button>
      </div>`;
  }

  const html = `<div class="filter-chips-group">${chipsHtml}</div>${bundleActionsHtml}`;

  if (html !== store.lastFilterBarHtml) {
    bar.innerHTML = html;
    store.lastFilterBarHtml = html;
  }
}

export function renderBentoOverview() {
  const all = store.state.accounts || [];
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
  const host = (store.state.settings.flclash_host || '').trim();
  const port = (store.state.settings.flclash_port || '').trim();
  const proxyConfigured = Boolean(host && port);
  const proxyVal = $('bentoProxyVal');
  const proxyDot = $('bentoProxyDot');
  const proxySub = $('bentoProxySub');
  if (proxyVal) {
    proxyVal.textContent = proxyConfigured ? `:${port}` : t('bento.proxy_direct');
  }
  if (proxyDot) {
    proxyDot.className = proxyConfigured
      ? `status-dot ${store.state.flclash_online ? 'online' : 'offline'}`
      : 'status-dot';
  }
  if (proxySub) {
    if (proxyConfigured) {
      proxySub.textContent = store.state.flclash_online ? t('bento.proxy_online') : t('bento.proxy_offline');
    } else {
      proxySub.textContent = t('bento.proxy_direct_sub');
    }
  }

  // 3. AI Agent / MCP
  const mcpRuntime = store.state.mcp_runtime || {};
  const agentDot = $('bentoAgentDot');
  const agentStatus = $('bentoAgentStatus');
  if (agentDot && agentStatus) {
    if (mcpRuntime.mode === 'no_node') {
      agentDot.className = 'status-dot warn';
      agentStatus.textContent = '仅管理模式';
    } else if (mcpRuntime.mode === 'needs_warmup') {
      agentDot.className = 'status-dot warn';
      agentStatus.textContent = '需预热驱动';
    } else {
      agentDot.className = 'status-dot online';
      agentStatus.textContent = t('bento.agent_ready');
    }
  }
  const agentSub = $('bentoAgentSub');
  if (agentSub) {
    if (mcpRuntime.mode === 'no_node') {
      agentSub.textContent = '缺少 Node.js（点击查看修复）';
    } else if (mcpRuntime.mode === 'needs_warmup') {
      agentSub.textContent = '点击一键预热网页驱动';
    } else {
      const pbText = t('bento.agent_playbooks', { count: totalPlaybooks });
      const cdpSuffix = activeCdp > 0 ? t('bento.agent_cdp_active', { count: activeCdp }) : '';
      agentSub.textContent = `${pbText}${cdpSuffix}`;
    }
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

export function renderAccounts() {
  const wrap = $('accountsContainer');
  const all = store.state.accounts || [];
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
    const legacyList = Array.isArray(store.state.legacy_candidates) ? store.state.legacy_candidates : [];
    const legacyBanner = legacyList.length > 0
      ? `<div class="cdp-banner warn" style="margin-bottom:16px;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap">
          <div style="font-size:13px;line-height:1.5">
            <strong>检测到本机旧版 Handoff 数据</strong>：在 <code>${esc(legacyList[0].path)}</code> 发现 ${esc(legacyList[0].accounts_count)} 个历史账号，可一键迁移到当前目录。
          </div>
          <button class="btn btn-sm btn-primary" type="button" data-action="import-legacy" data-source-dir="${esc(legacyList[0].path)}">一键迁移旧版数据</button>
        </div>`
      : '';
    const emptyHtml = `
      ${legacyBanner}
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
          <button class="btn" type="button" data-action="goto-restore">从 .ghub 备份恢复</button>
          <button class="btn btn-ghost" type="button" data-action="manual-add">${esc(t('topbar.manual_add'))}</button>
        </div>
      </div>`;
    if (emptyHtml !== store.lastAccountsHtml) {
      wrap.innerHTML = emptyHtml;
      store.lastAccountsHtml = emptyHtml;
    }
    return;
  }

  const q = store.searchQuery.trim().toLowerCase();
  const filtered = all.filter((a) => {
    if (store.activeFilter === 'running' && !(a.running || a.cdp_port)) return false;
    if (store.activeFilter === 'pinned' && !a.pinned) return false;
    if (store.activeFilter.startsWith('tag:')) {
      const targetTag = store.activeFilter.slice(4);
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
    if (noMatchHtml !== store.lastAccountsHtml) {
      wrap.innerHTML = noMatchHtml;
      store.lastAccountsHtml = noMatchHtml;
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

  const defaultProxyPort = (store.state.settings.flclash_port || '').trim();
  const defaultProxyHost = (store.state.settings.flclash_host || '').trim();

  const ICON_COPY = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>';
  const nowMs = Date.now();
  const isCopied = (id, field) => (store.copiedUntil[`${id}:${field}`] || 0) > nowMs;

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

  const ICON_PROXY = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M2 12h20"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>';

  const redactProxyUrl = (raw) => {
    const s = String(raw || '').trim();
    if (!s || s.toLowerCase() === 'direct') return s;
    // Mask any userinfo (`user:pass@` or `user@`) defensively
    return s.replace(/^([a-zA-Z][a-zA-Z0-9+.-]*:\/\/)([^/@\s]+)@/, '$1***@');
  };

  const compactProxyTarget = (raw) => {
    const redacted = redactProxyUrl(raw);
    const noScheme = redacted.replace(/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//, '');
    const noAuth = noScheme.replace(/^[^/@\s]+@/, '');
    return noAuth.replace(/\/+$/, '');
  };

  const resolveProxyChip = (a) => {
    const raw = String(a.proxy_url || '').trim();
    if (raw.toLowerCase() === 'direct') {
      return {
        label: t('card.proxy_direct'),
        title: t('card.proxy_direct_forced_title'),
        cls: 'is-direct',
      };
    }
    if (raw) {
      const redacted = redactProxyUrl(raw);
      const target = compactProxyTarget(redacted) || redacted;
      return {
        label: t('card.proxy_custom', { target }),
        title: t('card.proxy_custom_title', { url: redacted }),
        cls: 'is-custom',
      };
    }
    if (defaultProxyHost && defaultProxyPort) {
      return {
        label: t('card.proxy_default', { port: defaultProxyPort }),
        title: t('card.proxy_default_title', { target: `${defaultProxyHost}:${defaultProxyPort}` }),
        cls: 'is-default',
      };
    }
    return {
      label: t('card.proxy_direct'),
      title: t('card.proxy_direct_title'),
      cls: 'is-direct',
    };
  };

  const renderCard = (a) => {
    const initial = esc(initialOf(a.label, a.email, 'H'));
    const avatarColor = resolveAccountAvatarColor(a, avatarColorMap);
    const proxyChip = resolveProxyChip(a);
    const isChrome = a.browser === 'chrome';
    const browserLabel = isChrome ? t('card.browser_chrome') : t('card.browser_edge');
    const browserIcon = isChrome ? ICON_BROWSER_CHROME : ICON_BROWSER_EDGE;
    const menuOpen = store.openMenuAccId === a.id;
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
            ${(a.email || '').trim() ? `
            <div class="card-email-row">
              <span class="card-email" title="${esc(a.email)}">${esc(a.email)}</span>
              <button class="copy-inline-btn" type="button" title="${esc(t('card.copy_email'))}" data-action="copy-email" data-email="${esc(a.email)}">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>
              </button>
            </div>` : ''}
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
          <button class="meta-chip meta-chip-proxy ${proxyChip.cls}" type="button" data-action="open-proxy-edit" data-id="${esc(a.id)}" title="${esc(proxyChip.title)}">${ICON_PROXY}<span>${esc(proxyChip.label)}</span></button>
          <span class="meta-chip">${esc(t('card.disk_size', { mb: a.size_mb ?? 0 }))}</span>
          ${a.playbooks_count > 0 ? `<button class="meta-chip pb-chip" type="button" data-action="open-playbooks" data-id="${esc(a.id)}" title="${esc(t('pb.card_badge_title'))}"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1 0-5H20"/></svg>${a.playbooks_count}</button>` : ''}
          ${tags.map((tg) => `<span class="tag-pill">${esc(tg)}</span>`).join('')}
        </div>

        ${showNote ? `<div class="card-note" title="${esc(a.notes)}">${esc(a.notes)}</div>` : ''}

        ${a.ai_lease ? `
        <div class="card-lease-bar" title="占用方：${esc(a.ai_lease.holder_label || a.ai_lease.holder_id || 'AI')}">
          <span class="lease-indicator">
            <span class="lease-pulse-dot"></span>
            <span class="lease-text">AI 正在操作${a.ai_lease.tool_name ? ` · ${esc(a.ai_lease.tool_name)}` : ''}</span>
          </span>
          <button class="lease-release-btn" type="button" data-action="release-ai-lease" data-id="${esc(a.id)}">释放</button>
        </div>` : ''}

        <div class="card-guard-row">
          <button
            class="guard-pill ${a.ai_readonly ? 'is-readonly' : ''}"
            type="button"
            data-action="toggle-ai-readonly"
            data-id="${esc(a.id)}"
            data-current="${a.ai_readonly ? '1' : '0'}"
            title="只读护栏：允许 AI 查看与截图，自动拦截点击和输入等写操作"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>
            <span>${a.ai_readonly ? '只读护栏已开' : '只读护栏'}</span>
          </button>
          <button
            class="guard-pill ${a.ai_paused ? 'is-paused' : ''}"
            type="button"
            data-action="toggle-ai-paused"
            data-id="${esc(a.id)}"
            data-current="${a.ai_paused ? '1' : '0'}"
            title="一键急停：暂停 AI 接管此独立窗口，不影响你手动浏览"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="6" y="4" width="4" height="16" rx="1"/><rect x="14" y="4" width="4" height="16" rx="1"/></svg>
            <span>${a.ai_paused ? '已暂停 AI' : '暂停 AI'}</span>
          </button>
          ${(() => {
            const domains = Array.isArray(a.ai_allowed_domains_list)
              ? a.ai_allowed_domains_list
              : String(a.ai_allowed_domains || '').split(',').map((s) => s.trim()).filter(Boolean);
            const hasDomains = domains.length > 0;
            return `<button
              class="guard-pill ${hasDomains ? 'is-domain' : ''}"
              type="button"
              data-action="edit-domains"
              data-id="${esc(a.id)}"
              title="${hasDomains ? `仅允许 AI 访问：${esc(domains.join(', '))}` : '设置允许 AI 访问的域名白名单'}"
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M2 12h20"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>
              <span>${hasDomains ? `域名限制 (${domains.length})` : '域名限制'}</span>
            </button>`;
          })()}
          <button
            class="guard-pill"
            type="button"
            data-action="check-health"
            data-id="${esc(a.id)}"
            title="零 Cookie 检测当前独立窗口页面是否仍处于已登录状态"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>
            <span>检测登录态</span>
          </button>
          ${(() => {
            const h = loginHealthCache.get(a.id);
            if (!h) return '';
            if (h.status === 'healthy') {
              return `<span class="health-badge is-healthy" title="${esc(h.reason || '已检测页面均处于正常登录状态')}">登录正常</span>`;
            }
            if (h.status === 'needs_login') {
              const tip = h.matched_url ? `命中登录页：${h.matched_url}（点击唤起独立窗口重新登录）` : (h.reason || '点击唤起独立窗口重新登录');
              return `<button type="button" class="health-badge is-warn is-clickable" data-action="launch" data-id="${esc(a.id)}" data-mode="normal" title="${esc(tip)}">需重新登录</button>`;
            }
            if (h.status === 'not_running') {
              return `<span class="health-badge is-muted" title="${esc(h.reason || '独立窗口未运行')}">未运行</span>`;
            }
            return `<span class="health-badge is-muted" title="${esc(h.reason || '无法检测当前页面状态')}">状态未知</span>`;
          })()}
        </div>

        <div class="card-actions">
          <button class="${launchBtnCls}" type="button" data-action="launch" data-id="${esc(a.id)}" data-mode="normal">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></svg>
            <span>${esc(launchLabel)}</span>
          </button>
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

  const dpapiBanner = store.state.dpapi_mismatch
    ? `<div class="cdp-banner error" style="margin-bottom:14px;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap">
        <div style="font-size:13px;line-height:1.5">
          <strong>检测到当前数据来自另一台电脑</strong>：本机 Windows 密钥无法解密原电脑加密保存的密码与 2FA 密钥（浏览器登录态也需重新登录）。请用原电脑导出的 <code>.ghub</code> 便携加密备份恢复密钥。
        </div>
        <button class="btn btn-sm btn-primary" type="button" data-action="goto-restore">前往从 .ghub 恢复</button>
      </div>`
    : '';
  const html = `${dpapiBanner}<div class="account-grid">${indexed.map((item) => renderCard(item.a)).join('')}</div>`;
  if (html !== store.lastAccountsHtml) {
    wrap.innerHTML = html;
    store.lastAccountsHtml = html;
  }
}


export function renderAccountsSkeleton() {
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
  store.lastAccountsHtml = null;
}

export function tickTotpBars() {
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

export async function togglePinAccount(id) {
  try {
    const updated = await api(`/api/accounts/${id}/pin`, { method: 'POST', body: JSON.stringify({}) });
    toast(updated.pinned ? t('toast.pinned', { label: updated.label }) : t('toast.unpinned', { label: updated.label }), 'success');
    refreshState();
  } catch (e) {
    toast(t('toast.pin_fail', { msg: e.message }), 'error');
  }
}

export async function launchAccount(id, mode, btn = null) {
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

export async function stopAccount(id, btn = null) {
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

export async function reauthAccount(id, btn = null) {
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

export async function copyAccountSecret(id, field, opts = {}) {
  try {
    const res = await api(`/api/accounts/${id}/copy`, { method: 'POST', body: JSON.stringify({ field }) });
    const fieldLabel = t(`field.${field}`) !== `field.${field}` ? t(`field.${field}`) : t('field.default');
    toast(t('toast.secret_copied', { field: fieldLabel, sec: res.clear_after_sec }), 'success');
    if (opts.fromCard) {
      // Show "Copied" in place of the value for a moment; guarded so the 1s TOTP tick
      // and the 5s state poll re-render keep the label until it expires.
      const key = `${id}:${field}`;
      store.copiedUntil[key] = Date.now() + 1200;
      renderAccounts();
      setTimeout(() => {
        if ((store.copiedUntil[key] || 0) <= Date.now()) {
          delete store.copiedUntil[key];
          renderAccounts();
        }
      }, 1250);
    }
  } catch (e) {
    toast(e.message, 'error');
  }
}

export async function createShortcut(id) {
  try {
    const res = await api(`/api/accounts/${id}/shortcut`, { method: 'POST', body: JSON.stringify({ app_mode: false }) });
    toast(t('toast.shortcut_ok', { path: res.path }), 'success');
  } catch (e) {
    toast(e.message, 'error');
  }
}

export async function clearCache(id) {
  try {
    const res = await api(`/api/accounts/${id}/clear-cache`, { method: 'POST', body: JSON.stringify({}) });
    toast(t('toast.cache_cleared', { mb: res.freed_mb }), 'success');
    refreshState();
  } catch (e) {
    toast(e.message, 'error');
  }
}

export async function deleteAccount(id, label) {
  if (!confirm(t('confirm.delete', { label }))) return;
  try {
    await api(`/api/accounts/${id}?wipe=1`, { method: 'DELETE' });
    if (store.drawerAccountId === id) closeDrawer();
    toast(t('toast.deleted'), 'success');
    refreshState();
  } catch (e) {
    toast(e.message, 'error');
  }
}

export async function toggleAiGuard(id, field, currentVal, btn = null) {
  const nextVal = !currentVal;
  const payload = field === 'ai_readonly' ? { ai_readonly: nextVal } : { ai_paused: nextVal };
  const run = async () => {
    try {
      const res = await api(`/api/accounts/${id}/ai-guard`, {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      const label = (res.account && res.account.label) || id;
      if (field === 'ai_readonly') {
        toast(
          nextVal
            ? `独立窗口「${label}」已开启只读护栏（将拦截 AI 写操作）`
            : `独立窗口「${label}」已关闭只读护栏`,
          nextVal ? 'info' : 'success'
        );
      } else {
        toast(
          nextVal
            ? `已暂停 AI 接管独立窗口「${label}」`
            : `已恢复 AI 接管独立窗口「${label}」`,
          nextVal ? 'info' : 'success'
        );
      }
      refreshState();
    } catch (e) {
      toast(`护栏设置失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, null, run);
  return run();
}

export async function runBundleAction(action, tag, btn = null) {
  const isLaunch = action === 'launch';
  const endpoint = isLaunch ? '/api/bundles/launch' : '/api/bundles/stop';
  const busyText = isLaunch ? '启动整组中...' : '关闭整组中...';
  return withButtonBusy(btn, busyText, async () => {
    try {
      const res = await api(endpoint, {
        method: 'POST',
        body: JSON.stringify({ tag }),
      });
      if (isLaunch) {
        const launched = (res.launched || []).length;
        const reused = (res.reused || []).length;
        const failed = (res.failed || []).length;
        const parts = [];
        if (launched > 0) parts.push(`新启动 ${launched} 个`);
        if (reused > 0) parts.push(`已复用 ${reused} 个`);
        if (failed > 0) parts.push(`失败 ${failed} 个`);
        toast(
          `分组「${tag}」独立窗口：${parts.join('，') || '操作完成'}`,
          failed > 0 ? 'info' : 'success'
        );
      } else {
        const stopped = (res.stopped || []).length;
        const already = (res.already_stopped || []).length;
        toast(
          stopped > 0
            ? `已关闭分组「${tag}」的 ${stopped} 个独立窗口`
            : `分组「${tag}」当前没有运行中的独立窗口（${already} 个已关闭）`,
          'info'
        );
      }
      refreshState();
    } catch (e) {
      toast(`批量操作失败：${e.message}`, 'error');
    }
  });
}

export async function releaseAiLease(id, btn = null) {
  const run = async () => {
    try {
      const res = await api(`/api/accounts/${id}/ai-lease`, { method: 'DELETE' });
      toast(res.released ? '已释放该独立窗口的 AI 占用租约' : '当前无活跃占用', 'success');
      refreshState();
    } catch (e) {
      toast(`释放租约失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '释放中...', run);
  return run();
}

let domainGuardAccountId = null;

export function openDomainGuardModal(id) {
  const acc = (store.state.accounts || []).find((a) => a.id === id);
  const modal = $('domainGuardModal');
  const input = $('domainGuardInput');
  const title = $('domainGuardTitle');
  if (!modal || !input) return;
  domainGuardAccountId = id;
  if (title) {
    title.textContent = acc ? `允许 AI 访问的域名 · ${acc.label}` : '允许 AI 访问的域名';
  }
  input.value = (acc && acc.ai_allowed_domains) || '';
  modal.classList.add('open');
  window.setTimeout(() => input.focus(), 20);
}

export function closeDomainGuardModal() {
  domainGuardAccountId = null;
  const modal = $('domainGuardModal');
  if (modal) modal.classList.remove('open');
}

export async function saveDomainGuard(clearAll = false, btn = null) {
  if (!domainGuardAccountId) return;
  const input = $('domainGuardInput');
  const raw = clearAll ? '' : ((input && input.value) || '').trim();
  const run = async () => {
    try {
      const res = await api(`/api/accounts/${domainGuardAccountId}/ai-guard`, {
        method: 'POST',
        body: JSON.stringify({ ai_allowed_domains: raw }),
      });
      const label = (res.account && res.account.label) || domainGuardAccountId;
      const saved = (res.account && res.account.ai_allowed_domains) || '';
      toast(
        saved
          ? `独立窗口「${label}」已更新域名白名单：${saved}`
          : `独立窗口「${label}」已清空域名白名单限制`,
        'success'
      );
      closeDomainGuardModal();
      refreshState();
    } catch (e) {
      toast(`保存域名白名单失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '保存中...', run);
  return run();
}

export async function checkAccountHealth(id, btn = null) {
  const run = async () => {
    try {
      const res = await api(`/api/accounts/${id}/health-check`, {
        method: 'POST',
        body: JSON.stringify({}),
      });
      loginHealthCache.set(id, res);
      store.lastAccountsHtml = null;
      renderAccounts();
      if (res.status === 'healthy') {
        toast(`独立窗口登录态正常（已检查 ${res.tabs_checked || 0} 个标签页）`, 'success');
      } else if (res.status === 'needs_login') {
        toast('检测到独立窗口停留在登录页，可点击「需重新登录」直接唤起窗口', 'info');
      } else if (res.status === 'not_running') {
        toast('该独立窗口当前未运行，请先打开窗口后再检测', 'info');
      } else {
        toast(res.reason || '当前独立窗口暂无法检测登录态', 'info');
      }
    } catch (e) {
      toast(`检测登录态失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '检测中...', run);
  return run();
}
