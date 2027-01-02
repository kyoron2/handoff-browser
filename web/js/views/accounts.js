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

// In-memory cache of latest zero-cookie login health check & proxy speed test per account
const loginHealthCache = new Map();
const proxyLatencyCache = new Map();

export function renderFilterBar(all, filteredCount = all.length) {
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

  const viewMode = store.accountsViewMode === 'list' ? 'list' : 'card';
  const sortBy = store.accountsSortBy || 'pinned';
  const sortSelectHtml = `
    <select class="input filter-sort-select" data-sort-select aria-label="排序方式" title="排序方式">
      <option value="pinned" ${sortBy === 'pinned' ? 'selected' : ''}>置顶优先</option>
      <option value="running" ${sortBy === 'running' ? 'selected' : ''}>运行中优先</option>
      <option value="recent" ${sortBy === 'recent' ? 'selected' : ''}>最近使用</option>
      <option value="frequency" ${sortBy === 'frequency' ? 'selected' : ''}>按使用频率</option>
      <option value="name" ${sortBy === 'name' ? 'selected' : ''}>名称 A-Z</option>
    </select>`;
  const launchRecentHtml = `<button type="button" class="btn btn-sm" data-bar-action="launch-recent" title="一键恢复最近 2 天内打开过的常用独立窗口">恢复常用窗口</button>`;
  const runningActionHtml = runningCount > 0
    ? `<button type="button" class="btn btn-sm" data-bar-action="batch-health-check" title="零 Cookie 批量巡检所有运行中独立窗口的登录态">一键巡检运行中 (${runningCount})</button>`
    : '';
  const multiSelectBtnHtml = `<button type="button" class="btn btn-sm ${store.multiSelectMode ? 'btn-primary' : ''}" data-bar-action="toggle-multiselect">${store.multiSelectMode ? '退出多选' : '多选'}</button>`;
  const viewSwitchHtml = `
    <div class="view-mode-switch" role="group" aria-label="视图切换">
      <button type="button" class="view-mode-btn ${viewMode === 'card' ? 'active' : ''}" data-view-mode="card" title="卡片视图">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/></svg>
        <span>卡片</span>
      </button>
      <button type="button" class="view-mode-btn ${viewMode === 'list' ? 'active' : ''}" data-view-mode="list" title="紧凑列表视图">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/></svg>
        <span>列表</span>
      </button>
    </div>`;

  const isFiltered = store.activeFilter !== 'all' || Boolean(store.searchQuery.trim());
  const matchCountHtml = isFiltered
    ? `<span class="filter-match-count">显示 ${filteredCount} / ${all.length} 个独立窗口</span>`
    : '';
  const manageTagsHtml = tagCounts.size > 0
    ? `<button type="button" class="filter-chip filter-chip-manage" data-bar-action="manage-tags" title="重命名、合并或清理标签">管理标签</button>`
    : '';
  const html = `<div class="filter-chips-group">${chipsHtml}${manageTagsHtml}${matchCountHtml}</div><div class="filter-right-group">${bundleActionsHtml}${launchRecentHtml}${runningActionHtml}${sortSelectHtml}${multiSelectBtnHtml}${viewSwitchHtml}</div>`;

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
  const winCard = $('bentoWindowsCard');
  if (winCard) {
    winCard.classList.toggle('is-active', store.activeFilter === 'running');
    winCard.setAttribute('aria-pressed', String(store.activeFilter === 'running'));
  }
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

  if (all.length === 0) {
    renderFilterBar(all, 0);
    renderWorkspaceSetsBar();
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
      const quickUrlText = (Array.isArray(a.quick_urls)
        ? a.quick_urls.map((u) => `${u.label || ''} ${u.url || ''}`).join(' ')
        : ''
      ).toLowerCase();
      const domainsText = (Array.isArray(a.ai_allowed_domains_list)
        ? a.ai_allowed_domains_list.join(' ')
        : String(a.ai_allowed_domains || '')
      ).toLowerCase();
      return (
        (a.label || '').toLowerCase().includes(q) ||
        (a.email || '').toLowerCase().includes(q) ||
        (a.notes || '').toLowerCase().includes(q) ||
        tagText.includes(q) ||
        quickUrlText.includes(q) ||
        domainsText.includes(q)
      );
    }
    return true;
  });

  renderFilterBar(all, filtered.length);
  renderWorkspaceSetsBar();
  if (!store.workspaceSetsLoaded) {
    loadWorkspaceSets();
  }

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
  const sortMode = store.accountsSortBy || 'pinned';
  indexed.sort((x, y) => {
    const px = x.a.pinned ? 1 : 0;
    const py = y.a.pinned ? 1 : 0;
    const rx = (x.a.running || x.a.cdp_port) ? 1 : 0;
    const ry = (y.a.running || y.a.cdp_port) ? 1 : 0;
    if (sortMode === 'running') {
      if (rx !== ry) return ry - rx;
      if (px !== py) return py - px;
      return x.idx - y.idx;
    }
    if (sortMode === 'name') {
      return String(x.a.label || '').localeCompare(String(y.a.label || ''), 'zh-CN');
    }
    if (sortMode === 'frequency') {
      const cx = Number(x.a.open_count || 0);
      const cy = Number(y.a.open_count || 0);
      if (cx !== cy) return cy - cx;
      const tx = Number(x.a.last_opened_at || 0);
      const ty = Number(y.a.last_opened_at || 0);
      if (tx !== ty) return ty - tx;
      return x.idx - y.idx;
    }
    if (sortMode === 'recent') {
      const tx = Number(x.a.last_opened_at || x.a.last_used_at || x.a.updated_at || 0);
      const ty = Number(y.a.last_opened_at || y.a.last_used_at || y.a.updated_at || 0);
      if (tx !== ty) return ty - tx;
      if (rx !== ry) return ry - rx;
      return x.idx - y.idx;
    }
    // default: pinned first
    if (px !== py) return py - px;
    if (rx !== ry) return ry - rx;
    return x.idx - y.idx;
  });
  store.renderedAccountIds = indexed.map((item) => item.a.id);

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
    if (!rows.length) return '';
    return `<div class="cred-strip">${rows.join('')}</div>`;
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

  const parseDomains = (a) => (
    Array.isArray(a.ai_allowed_domains_list)
      ? a.ai_allowed_domains_list
      : String(a.ai_allowed_domains || '').split(',').map((s) => s.trim()).filter(Boolean)
  );

  const parseQuickUrls = (a) => (
    Array.isArray(a.quick_urls)
      ? a.quick_urls.filter((q) => q && q.url && String(q.url).trim()).slice(0, 3)
      : []
  );

  const renderGuardPopover = (a, domains) => {
    const isOpen = store.openGuardAccId === a.id;
    const hasDomains = domains.length > 0;
    const activeCount = (a.ai_readonly ? 1 : 0) + (a.ai_paused ? 1 : 0) + (hasDomains ? 1 : 0);
    return `
      <div class="guard-anchor">
        <button class="btn btn-ghost btn-icon guard-trigger-btn ${activeCount > 0 ? 'has-active' : ''}" type="button"
          title="独立窗口 AI 护栏与登录态检测"
          aria-label="独立窗口 AI 护栏"
          data-action="toggle-guard-popover" data-id="${esc(a.id)}" aria-expanded="${isOpen}">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>
          ${activeCount > 0 ? `<span class="guard-count-dot">${activeCount}</span>` : ''}
        </button>
        <div class="guard-popover ${isOpen ? 'open' : ''}">
          <div class="guard-popover-title">安全护栏 · ${esc(a.label)}</div>
          <div class="guard-preset-row" role="group" aria-label="快捷安全预设">
            <button class="guard-preset-btn ${!a.ai_readonly && !a.ai_paused ? 'is-active' : ''}" type="button" data-action="apply-guard-preset" data-id="${esc(a.id)}" data-preset="normal">正常</button>
            <button class="guard-preset-btn ${a.ai_readonly && !a.ai_paused ? 'is-active' : ''}" type="button" data-action="apply-guard-preset" data-id="${esc(a.id)}" data-preset="readonly">只读观察</button>
            <button class="guard-preset-btn is-lock ${a.ai_paused ? 'is-active' : ''}" type="button" data-action="apply-guard-preset" data-id="${esc(a.id)}" data-preset="lock">紧急锁定</button>
          </div>
          <button class="guard-pop-item ${a.ai_readonly ? 'is-on' : ''}" type="button" data-action="toggle-ai-readonly" data-id="${esc(a.id)}" data-current="${a.ai_readonly ? '1' : '0'}">
            <span class="guard-pop-text"><strong>只读护栏</strong><small>拦截 AI 点击与输入</small></span>
            <span class="guard-pop-state">${a.ai_readonly ? '已开' : '关'}</span>
          </button>
          <button class="guard-pop-item ${a.ai_paused ? 'is-on is-danger' : ''}" type="button" data-action="toggle-ai-paused" data-id="${esc(a.id)}" data-current="${a.ai_paused ? '1' : '0'}">
            <span class="guard-pop-text"><strong>暂停 AI 接管</strong><small>仅影响 AI，不中断手动浏览</small></span>
            <span class="guard-pop-state">${a.ai_paused ? '已暂停' : '正常'}</span>
          </button>
          <button class="guard-pop-item ${hasDomains ? 'is-on' : ''}" type="button" data-action="edit-domains" data-id="${esc(a.id)}">
            <span class="guard-pop-text"><strong>域名白名单</strong><small>${hasDomains ? esc(domains.slice(0, 2).join(', ')) : '不限制访问域名'}</small></span>
            <span class="guard-pop-state">${hasDomains ? `${domains.length} 个` : '设置'}</span>
          </button>
          <div class="menu-divider"></div>
          <button class="guard-pop-item" type="button" data-action="check-health" data-id="${esc(a.id)}">
            <span class="guard-pop-text"><strong>检测登录态</strong><small>零 Cookie 检查页面状态</small></span>
            <span class="guard-pop-state">检测</span>
          </button>
        </div>
      </div>`;
  };

  const renderActiveGuardBadges = (a, domains) => {
    const badges = [];
    if (a.ai_readonly) {
      badges.push('<span class="active-guard-badge is-readonly" title="只读护栏已开启">只读</span>');
    }
    if (a.ai_paused) {
      badges.push('<span class="active-guard-badge is-paused" title="已暂停 AI 接管">已暂停 AI</span>');
    }
    if (domains.length > 0) {
      badges.push(`<span class="active-guard-badge is-domain" title="仅允许 AI 访问：${esc(domains.join(', '))}">域名限制 (${domains.length})</span>`);
    }
    const h = loginHealthCache.get(a.id);
    if (h) {
      if (h.status === 'healthy') {
        badges.push(`<span class="health-badge is-healthy" title="${esc(h.reason || '已检测页面均处于正常登录状态')}">登录正常</span>`);
      } else if (h.status === 'needs_login') {
        const tip = h.matched_url ? `命中登录页：${h.matched_url}（点击唤起独立窗口重新登录）` : (h.reason || '点击唤起独立窗口重新登录');
        badges.push(`<button type="button" class="health-badge is-warn is-clickable" data-action="launch" data-id="${esc(a.id)}" data-mode="normal" title="${esc(tip)}">需重新登录</button>`);
      } else if (h.status === 'not_running' || h.status === 'stopped') {
        badges.push(`<span class="health-badge is-muted" title="${esc(h.reason || '独立窗口未运行或未开启 CDP')}">未运行</span>`);
      }
    }
    if (!badges.length) return '';
    return `<div class="active-guard-row">${badges.join('')}</div>`;
  };

  const renderOverflowMenu = (a, menuOpen) => `
    <div class="menu-anchor">
      <button class="btn btn-ghost btn-icon" type="button" title="${esc(t('card.more_actions'))}" aria-label="${esc(t('card.more_actions'))}" data-action="toggle-menu" data-id="${esc(a.id)}" aria-expanded="${menuOpen}">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/></svg>
      </button>
      <div class="dropdown-menu ${menuOpen ? 'open' : ''}">
        <button class="menu-item" type="button" data-action="launch" data-id="${esc(a.id)}" data-mode="app">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18"/></svg>
          <span>${esc(t('card.menu_open_app'))}</span>
        </button>
        ${!a.has_totp ? `<button class="menu-item" type="button" data-action="add-cred" data-id="${esc(a.id)}" data-field="totp"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg><span>添加 2FA 验证码</span></button>` : ''}
        ${!a.has_password ? `<button class="menu-item" type="button" data-action="add-cred" data-id="${esc(a.id)}" data-field="password"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4"/></svg><span>保存登录密码</span></button>` : ''}
        <button class="menu-item" type="button" data-action="shortcut" data-id="${esc(a.id)}">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>
          <span>${esc(t('card.menu_shortcut'))}</span>
        </button>
        <button class="menu-item" type="button" data-action="copy-ai-prompt" data-id="${esc(a.id)}" data-label="${esc(a.label)}">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>
          <span>复制 AI 调用提示</span>
        </button>
        <button class="menu-item" type="button" data-action="open-cdp" data-id="${esc(a.id)}">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/></svg>
          <span>${esc(t('card.menu_cdp'))}</span>
        </button>
        <button class="menu-item" type="button" data-action="duplicate-account" data-id="${esc(a.id)}">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>
          <span>复制为新独立窗口</span>
        </button>
        <button class="menu-item" type="button" data-action="clear-cache" data-id="${esc(a.id)}">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="m19 6-1 14H6L5 6"/><path d="M10 11v6M14 11v6"/></svg>
          <span>清理缓存（不掉登录）</span>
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
    </div>`;

  const renderProxySpeedInline = (a, proxyChip) => {
    if (proxyChip.cls === 'is-direct') return '';
    const cached = proxyLatencyCache.get(a.id);
    const badgeHtml = cached
      ? cached.reachable
        ? `<span class="proxy-latency-badge is-ok" title="最近 TCP 握手延迟">${Math.round(Number(cached.latency_ms || 0))} ms</span>`
        : `<span class="proxy-latency-badge is-fail" title="${esc(cached.error || '代理端口无法连通')}">代理不可达</span>`
      : '';
    return `${badgeHtml}<button class="meta-speed-btn" type="button" data-action="test-proxy-speed" data-id="${esc(a.id)}" title="测试当前独立窗口代理的 TCP 连通延迟">测速</button>`;
  };

  const formatUsageText = (a) => {
    const count = Number(a.open_count || 0);
    if (count <= 0) return '';
    const rawTs = Number(a.last_opened_at || 0);
    let timeText = '';
    if (rawTs > 0) {
      const ms = rawTs > 1e12 ? rawTs : rawTs * 1000;
      const diffSec = Math.max(0, Math.floor((Date.now() - ms) / 1000));
      if (diffSec < 60) timeText = '刚刚打开';
      else if (diffSec < 3600) timeText = `${Math.floor(diffSec / 60)}分钟前打开`;
      else if (diffSec < 86400) timeText = `${Math.floor(diffSec / 3600)}小时前打开`;
      else timeText = `${Math.floor(diffSec / 86400)}天前打开`;
    }
    return timeText ? `${timeText} · 已用 ${count} 次` : `已用 ${count} 次`;
  };

  const formatUsageSummary = (a) => {
    const label = formatUsageText(a);
    return label ? `<div class="card-usage-line">${esc(label)}</div>` : '';
  };

  const renderCard = (a, displayIdx) => {
    const initial = esc(initialOf(a.label, a.email, 'H'));
    const avatarColor = resolveAccountAvatarColor(a, avatarColorMap);
    const proxyChip = resolveProxyChip(a);
    const isChrome = a.browser === 'chrome';
    const browserLabel = isChrome ? t('card.browser_chrome') : t('card.browser_edge');
    const menuOpen = store.openMenuAccId === a.id;
    const tags = Array.isArray(a.tags) ? a.tags : [];
    const showNote = !isDefaultAutoNote(a.notes);
    const domains = parseDomains(a);
    const quickUrls = parseQuickUrls(a);
    const hotkeyBadge = a.pinned && displayIdx < 9
      ? `<kbd class="kbd-hotkey-hint" title="按 Alt+${displayIdx + 1} 秒开此独立窗口">Alt+${displayIdx + 1}</kbd>`
      : '';

    const isSelected = store.selectedAccountIds.has(a.id);
    const isEditingNote = store.editingNoteAccId === a.id;
    const selectCheckboxHtml = store.multiSelectMode
      ? `<label class="multi-select-chk" title="勾选此独立窗口"><input type="checkbox" ${isSelected ? 'checked' : ''} data-action="toggle-select" data-id="${esc(a.id)}" /></label>`
      : '';

    const noteBlockHtml = isEditingNote
      ? `<input class="input card-note-inline-input" type="text" data-inline-note-id="${esc(a.id)}" value="${esc(showNote ? a.notes : '')}" placeholder="输入备注，回车或失焦自动保存..." />`
      : showNote
        ? `<div class="card-note is-editable" data-action="start-edit-note" data-id="${esc(a.id)}" title="点击就地编辑备注：${esc(a.notes)}">${esc(a.notes)}</div>`
        : '';

    return `
      <article class="account-card account-card-slim ${a.pinned ? 'is-pinned' : ''} ${a.running ? 'is-running' : ''} ${isSelected ? 'is-selected' : ''}" style="--card-accent:${esc(avatarColor)}">
        <div class="card-top">
          ${selectCheckboxHtml}
          <div class="avatar" style="background:${esc(avatarColor)}">
            ${initial}
            ${a.running ? `<span class="avatar-pulse" title="${esc(t('card.running_title'))}"></span>` : ''}
          </div>
          <div class="card-identity">
            <div class="card-name-row">
              <span class="card-name">${esc(a.label)}</span>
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
            ${renderGuardPopover(a, domains)}
            <button class="btn btn-ghost btn-icon" type="button" title="${esc(t('card.menu_edit'))}" aria-label="${esc(t('card.menu_edit'))}" data-action="open-edit" data-id="${esc(a.id)}">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/></svg>
            </button>
            <button class="btn btn-ghost btn-icon pin-btn ${a.pinned ? 'pinned' : ''}" type="button"
              title="${esc(a.pinned ? t('card.unpin_title') : t('card.pin_title'))}"
              aria-label="${esc(a.pinned ? t('card.unpin_title') : t('card.pin_title'))}"
              data-action="toggle-pin" data-id="${esc(a.id)}" aria-pressed="${Boolean(a.pinned)}">
              <svg viewBox="0 0 24 24" fill="${a.pinned ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 17v5"/><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/></svg>
            </button>
            ${renderOverflowMenu(a, menuOpen)}
          </div>
        </div>

        <div class="card-meta-line">
          <span>${esc(browserLabel)}</span>
          <span class="meta-dot">·</span>
          <button class="meta-inline-link ${proxyChip.cls}" type="button" data-action="open-proxy-edit" data-id="${esc(a.id)}" title="${esc(proxyChip.title)}">${esc(proxyChip.label)}</button>
          ${renderProxySpeedInline(a, proxyChip)}
          <span class="meta-dot">·</span>
          <span>${a.size_mb ?? 0} MB</span>
          ${a.playbooks_count > 0 ? `<span class="meta-dot">·</span><button class="meta-inline-link" type="button" data-action="open-playbooks" data-id="${esc(a.id)}" title="${esc(t('pb.card_badge_title'))}">${a.playbooks_count} 剧本</button>` : ''}
        </div>

        ${(tags.length > 0 || renderActiveGuardBadges(a, domains)) ? `
        <div class="card-tags-guards">
          ${tags.map((tg) => `<span class="tag-pill">${esc(tg)}</span>`).join('')}
          ${renderActiveGuardBadges(a, domains)}
        </div>` : ''}

        ${renderCredStrip(a)}

        ${noteBlockHtml}

        ${a.ai_lease ? `
        <div class="card-lease-bar" title="占用方：${esc(a.ai_lease.holder_label || a.ai_lease.holder_id || 'AI')}">
          <span class="lease-indicator">
            <span class="lease-pulse-dot"></span>
            <span class="lease-text">AI 正在操作${a.ai_lease.tool_name ? ` · ${esc(a.ai_lease.tool_name)}` : ''}</span>
          </span>
          <button class="lease-release-btn" type="button" data-action="release-ai-lease" data-id="${esc(a.id)}">释放</button>
        </div>` : ''}

        <div class="card-footer-stack">
          ${quickUrls.length > 0 ? `
          <div class="quick-launch-row">
            ${quickUrls.map((q) => `
              <button class="quick-launch-chip" type="button" data-action="launch-url" data-id="${esc(a.id)}" data-url="${esc(q.url)}" title="在独立窗口直达：${esc(q.url)}">
                <span>${esc(q.label || q.url)}</span>
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M7 17 17 7M7 7h10v10"/></svg>
              </button>
            `).join('')}
          </div>` : ''}

          <div class="card-actions card-actions-v2">
            ${a.running ? `
              <div class="running-cta-group">
                <span class="running-status-pill" title="${a.cdp_port ? `已挂载 CDP :${a.cdp_port}` : '手动无 CDP 模式运行（需 AI 接入时可一键重启切换）'}"><span class="running-pulse-dot"></span>${a.cdp_port ? 'AI 调试中' : '运行中'}</span>
                <div class="running-cta-btns">
                  <button class="btn btn-sm btn-card-focus-ghost" type="button" data-action="launch" data-id="${esc(a.id)}" data-mode="normal">聚焦</button>
                  <button class="btn btn-sm btn-card-stop-ghost" type="button" data-action="stop" data-id="${esc(a.id)}" title="${esc(t('card.stop_title'))}">关闭</button>
                </div>
              </div>
            ` : `
              <button class="btn btn-card-launch-clean" type="button" data-action="launch" data-id="${esc(a.id)}" data-mode="normal">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></svg>
                <span>打开窗口</span>
                ${hotkeyBadge}
              </button>
            `}
          </div>

          ${a.cdp_port ? `
          <button class="card-cdp-line" type="button" data-action="copy-cdp-url" data-port="${esc(a.cdp_port)}" title="点击一键复制本地 CDP 地址 http://127.0.0.1:${esc(a.cdp_port)}">
            <span>${esc(t('card.cdp_bar'))}</span>
            <code>CDP :${esc(a.cdp_port)}</code>
          </button>` : ''}

          ${formatUsageSummary(a)}
        </div>
      </article>`;
  };

  const renderListRow = (a) => {
    const initial = esc(initialOf(a.label, a.email, 'H'));
    const avatarColor = resolveAccountAvatarColor(a, avatarColorMap);
    const proxyChip = resolveProxyChip(a);
    const browserLabel = a.browser === 'chrome' ? t('card.browser_chrome') : t('card.browser_edge');
    const menuOpen = store.openMenuAccId === a.id;
    const tags = Array.isArray(a.tags) ? a.tags : [];
    const domains = parseDomains(a);
    const quickUrls = parseQuickUrls(a);

    const isSelected = store.selectedAccountIds.has(a.id);
    const selectCheckboxHtml = store.multiSelectMode
      ? `<label class="multi-select-chk" title="勾选此独立窗口"><input type="checkbox" ${isSelected ? 'checked' : ''} data-action="toggle-select" data-id="${esc(a.id)}" /></label>`
      : '';

    return `
      <div class="account-list-row ${a.pinned ? 'is-pinned' : ''} ${a.running ? 'is-running' : ''} ${isSelected ? 'is-selected' : ''}" style="--card-accent:${esc(avatarColor)}">
        ${selectCheckboxHtml}
        <div class="list-col-identity">
          <div class="avatar avatar-sm" style="background:${esc(avatarColor)}">
            ${initial}
            ${a.running ? `<span class="avatar-pulse"></span>` : ''}
          </div>
          <div class="list-name-wrap">
            <div class="list-name-line">
              <span class="card-name">${esc(a.label)}</span>
              ${tags.slice(0, 2).map((tg) => `<span class="tag-pill">${esc(tg)}</span>`).join('')}
            </div>
            ${(() => {
              const emailStr = (a.email || '').trim();
              const usageStr = formatUsageText(a);
              if (!emailStr && !usageStr) return '';
              return `<div class="list-sub-line">
                ${emailStr ? `<span class="list-email" title="${esc(emailStr)}">${esc(emailStr)}</span>` : ''}
                ${emailStr && usageStr ? '<span class="meta-dot">·</span>' : ''}
                ${usageStr ? `<span class="list-usage-hint">${esc(usageStr)}</span>` : ''}
              </div>`;
            })()}
          </div>
        </div>

        <div class="list-col-meta">
          <span>${esc(browserLabel)}</span>
          <span class="meta-dot">·</span>
          <button class="meta-inline-link ${proxyChip.cls}" type="button" data-action="open-proxy-edit" data-id="${esc(a.id)}" title="${esc(proxyChip.title)}">${esc(proxyChip.label)}</button>
          <span class="meta-dot">·</span>
          <span>${a.size_mb ?? 0} MB</span>
          ${a.cdp_port ? `<span class="meta-dot">·</span><button class="list-cdp-chip" type="button" data-action="copy-cdp-url" data-port="${esc(a.cdp_port)}" title="点击复制 http://127.0.0.1:${esc(a.cdp_port)}">CDP :${esc(a.cdp_port)}</button>` : ''}
        </div>

        <div class="list-col-guards">
          ${renderActiveGuardBadges(a, domains)}
          ${quickUrls.slice(0, 2).map((q) => `
            <button class="quick-launch-chip" type="button" data-action="launch-url" data-id="${esc(a.id)}" data-url="${esc(q.url)}" title="直达：${esc(q.url)}">${esc(q.label || q.url)}</button>
          `).join('')}
        </div>

        <div class="list-col-actions">
          ${a.running ? `
            <span class="running-status-pill"><span class="running-pulse-dot"></span>运行中</span>
            <button class="btn btn-sm btn-card-focus-ghost" type="button" data-action="launch" data-id="${esc(a.id)}" data-mode="normal">聚焦</button>
            <button class="btn btn-sm btn-card-stop-ghost" type="button" data-action="stop" data-id="${esc(a.id)}">关闭</button>
          ` : `
            <button class="btn btn-sm btn-card-launch-clean" type="button" data-action="launch" data-id="${esc(a.id)}" data-mode="normal">打开窗口</button>
          `}
          ${renderGuardPopover(a, domains)}
          <button class="btn btn-ghost btn-icon" type="button" title="${esc(t('card.menu_edit'))}" data-action="open-edit" data-id="${esc(a.id)}">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/></svg>
          </button>
          ${renderOverflowMenu(a, menuOpen)}
        </div>
      </div>`;
  };

  const globalPauseBanner = store.state.global_ai_paused
    ? `<div class="cdp-banner warn" id="globalAiPausedBanner" style="margin-bottom:14px;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap">
        <div style="font-size:13px;line-height:1.5">
          <strong>全局 AI 急停已开启</strong>：已暂停所有 AI / MCP 操控（不影响手动浏览），各账号独立护栏设置保持不变。
        </div>
        <button class="btn btn-sm btn-primary" type="button" data-action="resume-global-ai">一键恢复 AI 访问</button>
      </div>`
    : '';
  const dpapiBanner = store.state.dpapi_mismatch
    ? `<div class="cdp-banner error" style="margin-bottom:14px;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap">
        <div style="font-size:13px;line-height:1.5">
          <strong>检测到当前数据来自另一台电脑</strong>：本机 Windows 密钥无法解密原电脑加密保存的密码与 2FA 密钥（浏览器登录态也需重新登录）。请用原电脑导出的 <code>.ghub</code> 便携加密备份恢复密钥。
        </div>
        <button class="btn btn-sm btn-primary" type="button" data-action="goto-restore">前往从 .ghub 恢复</button>
      </div>`
    : '';
  const bodyHtml = store.accountsViewMode === 'list'
    ? `<div class="account-list">${indexed.map((item) => renderListRow(item.a)).join('')}</div>`
    : `<div class="account-grid">${indexed.map((item, displayIdx) => renderCard(item.a, displayIdx)).join('')}</div>`;
  const selectedCount = store.selectedAccountIds.size;
  const batchBarHtml = (store.multiSelectMode && selectedCount > 0)
    ? `<div class="accounts-batch-bar" id="accountsBatchBar">
        <span class="batch-bar-count">已选 <strong>${selectedCount}</strong> 个独立窗口</span>
        <div class="batch-bar-actions">
          <button class="btn btn-sm" type="button" data-action="batch-op" data-batch-op="add_tags">批量打标签</button>
          <button class="btn btn-sm" type="button" data-action="batch-op" data-batch-op="remove_tags">批量移除标签</button>
          <button class="btn btn-sm" type="button" data-action="batch-op" data-batch-op="pin">一键置顶</button>
          <button class="btn btn-sm" type="button" data-action="batch-op" data-batch-op="unpin">取消置顶</button>
          <button class="btn btn-sm btn-ghost" type="button" data-action="clear-select">清空</button>
        </div>
      </div>`
    : '';
  const html = `${globalPauseBanner}${dpapiBanner}${bodyHtml}${batchBarHtml}`;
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
    const res = await api(`/api/accounts/${id}/pin`, { method: 'POST', body: JSON.stringify({}) });
    const updated = (res && res.account) || res || {};
    toast(updated.pinned ? t('toast.pinned', { label: updated.label || id }) : t('toast.unpinned', { label: updated.label || id }), 'success');
    refreshState();
  } catch (e) {
    toast(t('toast.pin_fail', { msg: e.message }), 'error');
  }
}

export async function launchAccount(id, mode, btn = null, url = '') {
  return withButtonBusy(btn, mode === 'app' ? t('common.busy_starting') : t('common.busy_opening'), async () => {
    try {
      const payload = { mode };
      if (url && String(url).trim()) payload.url = String(url).trim();
      const res = await api(`/api/accounts/${id}/launch`, { method: 'POST', body: JSON.stringify(payload) });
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

export async function duplicateAccount(id) {
  try {
    await api(`/api/accounts/${id}/duplicate`, { method: 'POST', body: JSON.stringify({}) });
    toast('已复制独立窗口配置（不含密码与登录态），可按需修改名称后登录', 'success');
    refreshState();
  } catch (e) {
    toast(`复制独立窗口失败：${e.message}`, 'error');
  }
}

export async function clearCache(id) {
  try {
    const res = await api(`/api/accounts/${id}/clear-cache`, { method: 'POST', body: JSON.stringify({}) });
    const mb = Number(res.freed_mb || 0).toFixed(1);
    toast(`已释放 ${mb} MB 临时缓存，登录态不受影响`, 'success');
    refreshState();
  } catch (e) {
    toast(e.message, 'error');
  }
}

export async function clearAllIdleCaches(btn = null) {
  const run = async () => {
    try {
      const res = await api('/api/accounts/clear-cache/batch', { method: 'POST', body: JSON.stringify({}) });
      const cleaned = Number(res.cleaned || 0);
      const mb = Number(res.freed_mb || 0).toFixed(1);
      toast(`已安全清理 ${cleaned} 个空闲独立窗口，共释放 ${mb} MB，登录态不受影响`, 'success');
      refreshState();
    } catch (e) {
      toast(`批量清理缓存失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '清理中...', run);
  return run();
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

export async function applyAiGuardPreset(id, preset, btn = null) {
  const map = {
    normal: { ai_readonly: false, ai_paused: false, label: '正常模式' },
    readonly: { ai_readonly: true, ai_paused: false, label: '只读观察' },
    lock: { ai_readonly: true, ai_paused: true, label: '紧急锁定' },
  };
  const cfg = map[preset];
  if (!cfg) return;
  const run = async () => {
    try {
      await api(`/api/accounts/${id}/ai-guard`, {
        method: 'POST',
        body: JSON.stringify({ ai_readonly: cfg.ai_readonly, ai_paused: cfg.ai_paused }),
      });
      toast(`已切换护栏预设：${cfg.label}`, preset === 'lock' ? 'info' : 'success');
      refreshState();
    } catch (e) {
      toast(`切换护栏预设失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, null, run);
  return run();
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
        const launched = Array.isArray(res.launched_ids)
          ? res.launched_ids.length
          : (Array.isArray(res.launched) ? res.launched.length : Number(res.launched || 0));
        const reused = Array.isArray(res.reused_ids)
          ? res.reused_ids.length
          : (Array.isArray(res.reused) ? res.reused.length : 0);
        const failed = Array.isArray(res.failed_ids)
          ? res.failed_ids.length
          : (Array.isArray(res.failed) ? res.failed.length : 0);
        const parts = [];
        if (launched > 0) parts.push(`新启动 ${launched} 个`);
        if (reused > 0) parts.push(`已复用 ${reused} 个`);
        if (failed > 0) parts.push(`失败 ${failed} 个`);
        toast(
          `分组「${tag}」独立窗口：${parts.join('，') || '操作完成'}`,
          failed > 0 ? 'info' : 'success'
        );
      } else {
        const stopped = Array.isArray(res.stopped_ids)
          ? res.stopped_ids.length
          : (Array.isArray(res.stopped) ? res.stopped.length : Number(res.stopped || 0));
        const already = Array.isArray(res.already_stopped_ids)
          ? res.already_stopped_ids.length
          : (Array.isArray(res.already_stopped) ? res.already_stopped.length : 0);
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
      } else if (res.status === 'not_running' || res.status === 'stopped') {
        toast('该独立窗口当前未运行或未开启 CDP，请先打开窗口后再检测', 'info');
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

export async function runBatchHealthCheck(btn = null) {
  const run = async () => {
    try {
      const res = await api('/api/accounts/health/batch', {
        method: 'POST',
        body: JSON.stringify({ scope: 'running' }),
      });
      const list = Array.isArray(res.results) ? res.results : (Array.isArray(res.items) ? res.items : []);
      let healthy = 0;
      let needsLogin = 0;
      for (const item of list) {
        const accId = item.account_id || item.id;
        if (accId) loginHealthCache.set(accId, item);
        if (item.status === 'healthy') healthy += 1;
        else if (item.status === 'needs_login') needsLogin += 1;
      }
      store.lastAccountsHtml = null;
      renderAccounts();
      const total = Number(res.checked ?? list.length);
      toast(`已巡检 ${total} 个运行中窗口，正常 ${healthy}，需重登 ${needsLogin}`, needsLogin > 0 ? 'info' : 'success');
    } catch (e) {
      toast(`批量巡检失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '巡检中...', run);
  return run();
}

export async function runBatchAccountsAction(op, btn = null) {
  const ids = Array.from(store.selectedAccountIds);
  if (!ids.length) {
    toast('请先勾选至少一个独立窗口', 'info');
    return;
  }
  const payload = { account_ids: ids, action: op };
  if (op === 'add_tags' || op === 'remove_tags') {
    const promptLabel = op === 'add_tags'
      ? `为已选的 ${ids.length} 个独立窗口添加标签（逗号或空格分隔）：`
      : `从已选的 ${ids.length} 个独立窗口移除标签（逗号或空格分隔）：`;
    const raw = window.prompt(promptLabel, '');
    if (raw === null) return;
    const tags = raw.split(/[\s,，]+/).map((s) => s.trim()).filter(Boolean);
    if (!tags.length) {
      toast('未输入有效标签', 'info');
      return;
    }
    payload.tags = tags;
  }
  const run = async () => {
    try {
      const res = await api('/api/accounts/batch', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      const affected = Number(res.updated ?? res.affected ?? ids.length);
      toast(`已批量更新 ${affected} 个独立窗口`, 'success');
      store.selectedAccountIds.clear();
      store.lastAccountsHtml = null;
      store.lastFilterBarHtml = null;
      refreshState();
    } catch (e) {
      toast(`批量操作失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '处理中...', run);
  return run();
}

export async function saveInlineAccountNote(id, nextNote) {
  const acc = (store.state.accounts || []).find((a) => a.id === id);
  store.editingNoteAccId = null;
  store.lastAccountsHtml = null;
  if (!acc || String(acc.notes || '').trim() === String(nextNote || '').trim()) {
    renderAccounts();
    return;
  }
  try {
    await api(`/api/accounts/${id}`, {
      method: 'PUT',
      body: JSON.stringify({ notes: String(nextNote || '').trim() }),
    });
    toast('备注已保存', 'success');
    refreshState();
  } catch (e) {
    toast(`保存备注失败：${e.message}`, 'error');
    renderAccounts();
  }
}

export async function testAccountProxyLatency(id, btn = null) {
  const run = async () => {
    try {
      const res = await api(`/api/accounts/${id}/test-proxy`, {
        method: 'POST',
        body: JSON.stringify({}),
      });
      proxyLatencyCache.set(id, res);
      store.lastAccountsHtml = null;
      renderAccounts();
      if (res.mode === 'direct') {
        toast(res.message || '当前为直连模式', 'info');
      } else if (res.reachable) {
        toast(`代理连通正常：${Math.round(Number(res.latency_ms || 0))} ms`, 'success');
      } else {
        toast(`代理不可达：${res.error || '连接超时或被拒绝'}`, 'error');
      }
    } catch (e) {
      proxyLatencyCache.set(id, { reachable: false, error: e.message });
      store.lastAccountsHtml = null;
      renderAccounts();
      toast(`代理测速失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '测速中', run);
  return run();
}

export async function launchRecentAccounts(btn = null) {
  const run = async () => {
    try {
      const res = await api('/api/accounts/launch-recent', {
        method: 'POST',
        body: JSON.stringify({ days: 2 }),
      });
      const launched = Array.isArray(res.launched_ids)
        ? res.launched_ids.length
        : (Array.isArray(res.launched) ? res.launched.length : Number(res.launched || 0));
      const already = Array.isArray(res.already_running_ids)
        ? res.already_running_ids.length
        : (Array.isArray(res.already_running) ? res.already_running.length : Number(res.already_running || 0));
      const failed = Array.isArray(res.failed_ids)
        ? res.failed_ids.length
        : (Array.isArray(res.failed) ? res.failed.length : Number(res.failed || 0));
      if (launched === 0 && already === 0) {
        toast('近 2 天暂无可恢复的常用独立窗口', 'info');
      } else {
        const parts = [];
        if (launched > 0) parts.push(`已恢复 ${launched} 个`);
        if (already > 0) parts.push(`${already} 个已在运行`);
        if (failed > 0) parts.push(`${failed} 个启动失败`);
        toast(`常用独立窗口：${parts.join('，')}`, failed > 0 ? 'info' : 'success');
      }
      refreshState();
    } catch (e) {
      toast(`恢复常用窗口失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '恢复中...', run);
  return run();
}

/* ==========================================================================
   Workspace Sets (v2.10) — One-Click Multi-Window Launch & Stop
   ========================================================================== */

export function renderWorkspaceSetsBar() {
  const bar = $('workspaceSetsBar');
  if (!bar) return;
  const all = store.state.accounts || [];
  if (!all.length) {
    bar.style.display = 'none';
    return;
  }
  bar.style.display = 'flex';
  const sets = Array.isArray(store.workspaceSets) ? store.workspaceSets : [];
  const chipsHtml = sets
    .map((ws) => {
      const count = Array.isArray(ws.account_ids) ? ws.account_ids.length : 0;
      const dotColor = ws.color || '#5b6ad0';
      return `
        <div class="ws-chip" title="情景组：${esc(ws.name)}（包含 ${count} 个独立窗口）">
          <span class="ws-dot" style="background:${esc(dotColor)}"></span>
          <span class="ws-name">${esc(ws.name)}</span>
          <span class="ws-count">${count}</span>
          <button class="ws-act-btn is-launch" type="button" data-ws-action="launch" data-ws-id="${esc(ws.id)}" title="一键全开该情景组独立窗口">全开</button>
          <button class="ws-act-btn" type="button" data-ws-action="stop" data-ws-id="${esc(ws.id)}" title="一键全关该情景组运行中窗口">全关</button>
          <button class="ws-act-btn is-del" type="button" data-ws-action="delete" data-ws-id="${esc(ws.id)}" data-ws-name="${esc(ws.name)}" aria-label="删除情景组">×</button>
        </div>`;
    })
    .join('');

  const emptyHintHtml = sets.length === 0
    ? '<span class="ws-empty-hint">将常用窗口编组，一键同开</span>'
    : '';

  bar.innerHTML = `
    <span class="ws-bar-label">情景组</span>
    <div class="ws-chips-list">${chipsHtml}${emptyHintHtml}</div>
    <button class="ws-new-btn" type="button" data-ws-action="new">+ 新建情景组</button>`;
}

export async function loadWorkspaceSets() {
  store.workspaceSetsLoaded = true;
  try {
    const res = await api('/api/workspace-sets');
    const list = Array.isArray(res) ? res : (res && Array.isArray(res.sets) ? res.sets : (res && Array.isArray(res.workspace_sets) ? res.workspace_sets : []));
    store.workspaceSets = list;
  } catch {
    store.workspaceSets = store.workspaceSets || [];
  }
  renderWorkspaceSetsBar();
}

export function openWorkspaceSetModal() {
  const modal = $('workspaceSetModal');
  const listEl = $('wsAccountChecklist');
  const nameInput = $('wsNameInput');
  if (!modal || !listEl || !nameInput) return;
  nameInput.value = '';
  const all = store.state.accounts || [];
  listEl.innerHTML = all
    .map(
      (a) => `
      <label class="ws-check-row">
        <input type="checkbox" value="${esc(a.id)}" />
        <span class="ws-check-name">${esc(a.label)}</span>
        ${a.email ? `<span class="ws-check-email">${esc(a.email)}</span>` : ''}
      </label>`
    )
    .join('');
  modal.classList.add('open');
  window.setTimeout(() => nameInput.focus(), 20);
}

export function closeWorkspaceSetModal() {
  const modal = $('workspaceSetModal');
  if (modal) modal.classList.remove('open');
}

export async function saveWorkspaceSet(btn = null) {
  const name = ($('wsNameInput')?.value || '').trim();
  const checked = Array.from(document.querySelectorAll('#wsAccountChecklist input[type="checkbox"]:checked'))
    .map((el) => el.value)
    .filter(Boolean);
  if (!name) {
    toast('请填写情景组名称', 'info');
    return;
  }
  if (!checked.length) {
    toast('请至少勾选 1 个独立窗口', 'info');
    return;
  }
  const run = async () => {
    try {
      await api('/api/workspace-sets', {
        method: 'POST',
        body: JSON.stringify({ name, account_ids: checked }),
      });
      toast(`已创建情景组「${name}」`, 'success');
      closeWorkspaceSetModal();
      await loadWorkspaceSets();
    } catch (e) {
      toast(`保存情景组失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '保存中...', run);
  return run();
}

export async function launchWorkspaceSet(id, btn = null) {
  if (!id) return;
  const run = async () => {
    try {
      const res = await api(`/api/workspace-sets/${encodeURIComponent(id)}/launch`, {
        method: 'POST',
        body: JSON.stringify({}),
      });
      const launched = Array.isArray(res.launched_ids)
        ? res.launched_ids.length
        : (Array.isArray(res.launched) ? res.launched.length : Number(res.launched || 0));
      const already = Array.isArray(res.already_running_ids)
        ? res.already_running_ids.length
        : (Array.isArray(res.already_running) ? res.already_running.length : Number(res.already_running || 0));
      const failed = Array.isArray(res.failed_ids)
        ? res.failed_ids.length
        : (Array.isArray(res.failed) ? res.failed.length : Number(res.failed || 0));
      const parts = [];
      if (launched > 0) parts.push(`新启动 ${launched} 个`);
      if (already > 0) parts.push(`${already} 个已在运行`);
      if (failed > 0) parts.push(`${failed} 个失败`);
      toast(`情景组独立窗口：${parts.join('，') || '已完成'}`, failed > 0 ? 'info' : 'success');
      refreshState();
    } catch (e) {
      toast(`启动情景组失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '启动中', run);
  return run();
}

export async function stopWorkspaceSet(id, btn = null) {
  if (!id) return;
  const run = async () => {
    try {
      const res = await api(`/api/workspace-sets/${encodeURIComponent(id)}/stop`, {
        method: 'POST',
        body: JSON.stringify({}),
      });
      const stopped = Array.isArray(res.stopped) ? res.stopped.length : Number(res.stopped || 0);
      toast(stopped > 0 ? `已关闭情景组的 ${stopped} 个独立窗口` : '该情景组当前无运行中独立窗口', 'info');
      refreshState();
    } catch (e) {
      toast(`关闭情景组失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '关闭中', run);
  return run();
}

export async function deleteWorkspaceSet(id, name) {
  if (!id) return;
  if (!confirm(`确定删除情景组「${name || id}」？（不会删除里面的独立窗口）`)) return;
  try {
    await api(`/api/workspace-sets/${encodeURIComponent(id)}`, { method: 'DELETE' });
    toast('已删除情景组', 'success');
    await loadWorkspaceSets();
  } catch (e) {
    toast(`删除情景组失败：${e.message}`, 'error');
  }
}

/* ==========================================================================
   Global Tag Manager Modal (v2.13) — Rename / Merge / Delete Tags
   ========================================================================== */

export function renderTagManagerList() {
  const listEl = $('tagManagerList');
  if (!listEl) return;
  const counts = new Map();
  for (const a of (store.state.accounts || [])) {
    for (const tg of (Array.isArray(a.tags) ? a.tags : [])) {
      counts.set(tg, (counts.get(tg) || 0) + 1);
    }
  }
  const entries = Array.from(counts.entries()).sort((a, b) => b[1] - a[1]);
  if (!entries.length) {
    listEl.innerHTML = '<div class="pp-empty">暂无标签，可在编辑独立窗口时添加。</div>';
    return;
  }
  listEl.innerHTML = entries
    .map(
      ([tag, count]) => `
      <div class="tm-row">
        <div class="tm-info">
          <span class="tag-pill">${esc(tag)}</span>
          <span class="tm-count">${count} 个独立窗口</span>
        </div>
        <div class="tm-actions">
          <button class="btn btn-sm" type="button" data-tm-rename="${esc(tag)}">重命名 / 合并</button>
          <button class="btn btn-sm btn-ghost" type="button" data-tm-delete="${esc(tag)}">清理</button>
        </div>
      </div>`
    )
    .join('');
}

export function openTagManagerModal() {
  const modal = $('tagManagerModal');
  if (!modal) return;
  renderTagManagerList();
  modal.classList.add('open');
}

export function closeTagManagerModal() {
  const modal = $('tagManagerModal');
  if (modal) modal.classList.remove('open');
}

export async function renameTagGlobal(oldTag) {
  if (!oldTag) return;
  const next = window.prompt(`将标签「${oldTag}」重命名或合并为：`, oldTag);
  if (next === null) return;
  const newTag = next.trim();
  if (!newTag || newTag === oldTag) return;
  try {
    const res = await api('/api/tags/rename', {
      method: 'POST',
      body: JSON.stringify({ old_tag: oldTag, new_tag: newTag }),
    });
    const updated = Number(res.updated ?? res.affected ?? 0);
    toast(`已将「${oldTag}」更新为「${newTag}」（影响 ${updated} 个独立窗口）`, 'success');
    await refreshState();
    renderTagManagerList();
  } catch (e) {
    toast(`重命名标签失败：${e.message}`, 'error');
  }
}

export async function deleteTagGlobal(tag) {
  if (!tag) return;
  if (!confirm(`确定从所有独立窗口中移除标签「${tag}」？`)) return;
  try {
    const res = await api('/api/tags/delete', {
      method: 'POST',
      body: JSON.stringify({ tag }),
    });
    const updated = Number(res.updated ?? res.affected ?? 0);
    toast(`已清理标签「${tag}」（影响 ${updated} 个独立窗口）`, 'success');
    await refreshState();
    renderTagManagerList();
  } catch (e) {
    toast(`清理标签失败：${e.message}`, 'error');
  }
}
