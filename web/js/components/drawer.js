/* ==========================================================================
   Account Drawer — Edit Form, On-Demand Secrets Vault & AI Playbooks
   ========================================================================== */

import { api } from '../core/api.js';
import { store, getElapsedSeconds, refreshState } from '../core/state.js';
import {
  $,
  t,
  esc,
  initialOf,
  parseTagsInput,
  formatTotp,
  toast,
  renderColorSwatches,
  withButtonBusy,
} from '../core/utils.js';

export function clearDrawerProxyTestResult() {
  store.drawerProxyTestSeq += 1;
  const box = $('drawerProxyTestResult');
  if (!box) return;
  box.hidden = true;
  box.className = 'proxy-test-result';
  box.innerHTML = '';
}

export function refreshDrawerProxyHint() {
  const mode = store.drawerProxyMode || 'inherit';
  const hintEl = $('drawerProxyModeHint');
  const authHintEl = $('accProxyAuthHint');

  if (hintEl) {
    if (mode === 'inherit') {
      const host = (store.state.settings.flclash_host || '').trim();
      const port = (store.state.settings.flclash_port || '').trim();
      hintEl.hidden = false;
      hintEl.textContent = (host && port)
        ? t('drawer.proxy_hint_inherit_proxy', { target: `${host}:${port}` })
        : t('drawer.proxy_hint_inherit_direct');
    } else if (mode === 'direct') {
      hintEl.hidden = false;
      hintEl.textContent = t('drawer.proxy_hint_direct');
    } else {
      hintEl.hidden = true;
      hintEl.textContent = '';
    }
  }

  if (authHintEl) {
    const curVal = ($('accProxy') ? $('accProxy').value : '').trim();
    const showAuthHint = (
      mode === 'custom'
      && store.drawerProxyHasAuth
      && Boolean(store.drawerOriginalProxyUrl)
      && curVal === store.drawerOriginalProxyUrl
    );
    authHintEl.hidden = !showAuthHint;
  }
}

export function setDrawerProxyMode(mode, opts = {}) {
  const nextMode = ['inherit', 'direct', 'custom'].includes(mode) ? mode : 'inherit';
  store.drawerProxyMode = nextMode;

  document.querySelectorAll('[data-proxy-mode]').forEach((btn) => {
    const active = btn.dataset.proxyMode === nextMode;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-checked', String(active));
  });

  const customWrap = $('accProxyCustomWrap');
  if (customWrap) {
    customWrap.hidden = nextMode !== 'custom';
  }

  refreshDrawerProxyHint();
  clearDrawerProxyTestResult();

  if (nextMode === 'custom' && opts.focusInput && $('accProxy')) {
    $('accProxy').focus();
  }
}

export function getEffectiveDrawerProxyPayload() {
  const mode = store.drawerProxyMode || 'inherit';
  if (mode === 'direct') return 'direct';
  if (mode === 'custom') return ($('accProxy') ? $('accProxy').value : '').trim();
  return '';
}

function renderProxyTestResult({ ok, latencyMs, ip, location, isp, error }) {
  const box = $('drawerProxyTestResult');
  if (!box) return;
  box.hidden = false;
  if (ok) {
    box.className = 'proxy-test-result is-ok';
    const msHtml = Number.isFinite(latencyMs)
      ? `<span class="proxy-latency-pill">${esc(latencyMs)} ms</span>`
      : '';
    const detailParts = [location, isp].filter(Boolean);
    const detailHtml = detailParts.length
      ? `<div class="proxy-test-sub">${esc(detailParts.join(' · '))}</div>`
      : '';
    box.innerHTML = `
      <div class="proxy-test-top">
        <span class="proxy-test-status">${esc(t('drawer.proxy_test_ok'))}</span>
        ${msHtml}
      </div>
      <div class="proxy-test-ip"><span>${esc(t('drawer.proxy_test_exit_ip'))}</span><code>${esc(ip || '-')}</code></div>
      ${detailHtml}
    `;
  } else {
    box.className = 'proxy-test-result is-error';
    const msHtml = Number.isFinite(latencyMs)
      ? `<span class="proxy-latency-pill">${esc(latencyMs)} ms</span>`
      : '';
    box.innerHTML = `
      <div class="proxy-test-top">
        <span class="proxy-test-status">${esc(t('drawer.proxy_test_fail'))}</span>
        ${msHtml}
      </div>
      <div class="proxy-test-sub">${esc(error || t('drawer.proxy_test_fail'))}</div>
    `;
  }
}

export async function testDrawerProxy(btn) {
  const mode = store.drawerProxyMode || 'inherit';
  const proxyUrl = getEffectiveDrawerProxyPayload();
  if (mode === 'custom' && !proxyUrl) {
    renderProxyTestResult({ ok: false, error: t('drawer.proxy_need_url') });
    if ($('accProxy')) $('accProxy').focus();
    return;
  }

  const seq = ++store.drawerProxyTestSeq;
  return withButtonBusy(btn, t('drawer.proxy_testing'), async () => {
    try {
      const res = await api('/api/proxy/test', {
        method: 'POST',
        body: JSON.stringify({
          proxy_url: proxyUrl,
          proxy_profile_id: ($('accProxyProfileId')?.value || '').trim(),
          account_id: store.drawerAccountId || '',
          check_exit_ip: true,
        }),
      });
      if (seq !== store.drawerProxyTestSeq) return;
      if (res && res.ok) {
        const loc = [res.country, res.region, res.city].filter(Boolean).join(' ');
        renderProxyTestResult({
          ok: true,
          latencyMs: typeof res.latency_ms === 'number' ? res.latency_ms : NaN,
          ip: res.ip,
          location: loc,
          isp: res.isp || '',
        });
      } else {
        renderProxyTestResult({
          ok: false,
          latencyMs: typeof res?.latency_ms === 'number' ? res.latency_ms : NaN,
          error: (res && res.error) || t('drawer.proxy_test_fail'),
        });
      }
    } catch (e) {
      if (seq !== store.drawerProxyTestSeq) return;
      renderProxyTestResult({
        ok: false,
        error: e.message || t('drawer.proxy_test_fail'),
      });
    }
  });
}

export function renderQuickUrlsEditor(items = []) {
  const listEl = $('accQuickUrlsList');
  if (!listEl) return;
  const rows = Array.isArray(items) ? items.slice(0, 3) : [];
  listEl.innerHTML = rows
    .map(
      (item, idx) => `
      <div class="quick-url-row" data-qurl-idx="${idx}">
        <input class="input quick-url-label" type="text" value="${esc(item.label || '')}" placeholder="名称（如 GitHub）" />
        <input class="input quick-url-href" type="url" value="${esc(item.url || '')}" placeholder="https://github.com" />
        <button class="btn btn-ghost btn-icon" type="button" data-qurl-remove="${idx}" aria-label="删除链接">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 6 6 18M6 6l12 12"/></svg>
        </button>
      </div>`
    )
    .join('');
  const addBtn = $('accAddQuickUrlBtn');
  if (addBtn) addBtn.disabled = rows.length >= 3;
}

export function collectQuickUrlsFromEditor() {
  const listEl = $('accQuickUrlsList');
  if (!listEl) return [];
  const res = [];
  listEl.querySelectorAll('.quick-url-row').forEach((row) => {
    const label = (row.querySelector('.quick-url-label')?.value || '').trim();
    const url = (row.querySelector('.quick-url-href')?.value || '').trim();
    if (url) {
      res.push({ label: label || url.replace(/^https?:\/\//i, '').split('/')[0], url });
    }
  });
  return res.slice(0, 3);
}

export function addQuickUrlRow() {
  const current = collectQuickUrlsFromEditor();
  const listEl = $('accQuickUrlsList');
  const existingCount = listEl ? listEl.querySelectorAll('.quick-url-row').length : current.length;
  if (existingCount >= 3) {
    toast('每个独立窗口最多配置 3 个常用直达链接', 'info');
    return;
  }
  const rows = [];
  if (listEl) {
    listEl.querySelectorAll('.quick-url-row').forEach((row) => {
      rows.push({
        label: row.querySelector('.quick-url-label')?.value || '',
        url: row.querySelector('.quick-url-href')?.value || '',
      });
    });
  }
  rows.push({ label: '', url: '' });
  renderQuickUrlsEditor(rows);
}

export function removeQuickUrlRow(idx) {
  const listEl = $('accQuickUrlsList');
  if (!listEl) return;
  const rows = [];
  listEl.querySelectorAll('.quick-url-row').forEach((row, i) => {
    if (i !== idx) {
      rows.push({
        label: row.querySelector('.quick-url-label')?.value || '',
        url: row.querySelector('.quick-url-href')?.value || '',
      });
    }
  });
  renderQuickUrlsEditor(rows);
}

export async function populateDrawerProxyProfiles(selectedId = '') {
  const sel = $('accProxyProfileId');
  if (!sel) return;
  let profiles = Array.isArray(store.proxyProfiles) ? store.proxyProfiles : [];
  if (profiles.length === 0) {
    try {
      const res = await api('/api/proxy-profiles');
      profiles = Array.isArray(res) ? res : (res && Array.isArray(res.profiles) ? res.profiles : []);
      store.proxyProfiles = profiles;
    } catch {
      profiles = [];
    }
  }
  const opts = ['<option value="">不绑定预设（按上方模式）</option>'];
  for (const p of profiles) {
    const shown = p.proxy_url_masked || p.proxy_url || '';
    const label = shown ? `${p.name} (${shown})` : p.name;
    opts.push(`<option value="${esc(p.id)}"${p.id === selectedId ? ' selected' : ''}>${esc(label)}</option>`);
  }
  sel.innerHTML = opts.join('');
  sel.value = selectedId || '';
}

export function populateEditForm(acc) {
  $('accId').value = acc ? acc.id : '';
  $('accLabel').value = acc ? acc.label : '';
  $('accEmail').value = acc ? acc.email : '';
  $('accTags').value = acc && Array.isArray(acc.tags) ? acc.tags.join(', ') : '';
  $('accBrowser').value = acc ? acc.browser : (store.state.settings.default_browser || 'edge');
  $('accUrl').value = acc ? acc.app_url : 'https://mail.google.com';
  $('accNotes').value = acc ? acc.notes : '';
  $('accPass').value = '';
  $('accTotp').value = '';
  $('accBackup').value = '';
  $('accExtra').value = '';
  renderColorSwatches(acc ? acc.color : '#2563eb');
  renderQuickUrlsEditor(acc && Array.isArray(acc.quick_urls) ? acc.quick_urls : []);
  populateDrawerProxyProfiles((acc && acc.proxy_profile_id) || '');

  const rawProxy = ((acc && acc.proxy_url) || '').trim();
  store.drawerProxyHasAuth = Boolean(acc && acc.proxy_has_auth);
  store.drawerOriginalProxyUrl = rawProxy;
  if (!rawProxy) {
    $('accProxy').value = '';
    setDrawerProxyMode('inherit');
  } else if (rawProxy.toLowerCase() === 'direct') {
    $('accProxy').value = '';
    setDrawerProxyMode('direct');
  } else {
    $('accProxy').value = rawProxy;
    setDrawerProxyMode('custom');
  }
}

export function resetDrawerRevealState() {
  store.drawerSecretsCache = null;
  store.drawerPassVisible = false;
  store.drawerBackupVisible = false;
  store.drawerExtraVisible = false;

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

export function refreshDrawerDynamicMeta(acc) {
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
  if (!acc && (store.drawerActiveTab === 'playbooks' || store.drawerActiveTab === 'maint')) {
    switchDrawerTab('basic');
  }
  if (acc) {
    setDrawerPbCount(Number(acc.playbooks_count || 0));
    if (store.drawerActiveTab === 'playbooks') renderDrawerPlaybooksList();
    $('drawerDiskSizeText').textContent = t('drawer.maint_disk_size', { mb: acc.size_mb ?? 0 });
  } else {
    setDrawerPbCount(0);
  }
}

export function setDrawerPbCount(count) {
  const el = $('drawerPbCount');
  if (!el) return;
  el.textContent = String(count);
  el.style.display = count > 0 ? '' : 'none';
}

export function switchDrawerTab(tab) {
  store.drawerActiveTab = tab;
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
  if (tab === 'playbooks' && store.drawerAccountId) loadDrawerPlaybooks(store.drawerAccountId);
}

export async function ensureDrawerSecretsLoaded() {
  const accId = store.drawerAccountId;
  if (!accId) return null;
  if (store.drawerSecretsCache && store.drawerSecretsCache.__accId === accId) return store.drawerSecretsCache;
  try {
    const secrets = await api(`/api/accounts/${encodeURIComponent(accId)}/secrets`);
    // Drawer switched or closed while waiting: never show these secrets elsewhere.
    if (store.drawerAccountId !== accId) return null;
    store.drawerSecretsCache = { ...(secrets || {}), __accId: accId };
    return store.drawerSecretsCache;
  } catch (e) {
    if (store.drawerAccountId === accId) toast(t('drawer.secrets_fail', { msg: e.message }), 'error');
    return null;
  }
}

export async function toggleDrawerSecretField(field) {
  if (field === 'password') {
    store.drawerPassVisible = !store.drawerPassVisible;
    const box = $('drawerPassReveal');
    const btn = $('drawerTogglePassBtn');
    if (!store.drawerPassVisible) {
      box.style.display = 'none';
      box.textContent = '';
      btn.textContent = t('drawer.show');
      return;
    }
    const s = await ensureDrawerSecretsLoaded();
    if (!s) { store.drawerPassVisible = false; return; }
    box.textContent = s.password || '';
    box.style.display = s.password ? 'block' : 'none';
    btn.textContent = t('drawer.hide');
    return;
  }
  if (field === 'backup_codes') {
    store.drawerBackupVisible = !store.drawerBackupVisible;
    const box = $('drawerBackupReveal');
    const btn = $('drawerRevealBackupBtn');
    if (!store.drawerBackupVisible) {
      box.style.display = 'none';
      box.textContent = '';
      btn.textContent = t('drawer.view_saved');
      return;
    }
    const s = await ensureDrawerSecretsLoaded();
    if (!s) { store.drawerBackupVisible = false; return; }
    box.textContent = s.backup_codes || '';
    box.style.display = s.backup_codes ? 'block' : 'none';
    btn.textContent = t('drawer.hide_saved');
    return;
  }
  if (field === 'extra_keys') {
    store.drawerExtraVisible = !store.drawerExtraVisible;
    const box = $('drawerExtraReveal');
    const btn = $('drawerRevealExtraBtn');
    if (!store.drawerExtraVisible) {
      box.style.display = 'none';
      box.textContent = '';
      btn.textContent = t('drawer.view_saved');
      return;
    }
    const s = await ensureDrawerSecretsLoaded();
    if (!s) { store.drawerExtraVisible = false; return; }
    box.textContent = s.extra_keys || '';
    box.style.display = s.extra_keys ? 'block' : 'none';
    btn.textContent = t('drawer.hide_saved');
  }
}

export function renderDrawerPlaybooksList() {
  const wrap = $('pbList');
  if (!wrap) return;
  if (!store.drawerPlaybooksCache || store.drawerPlaybooksCache.length === 0) {
    wrap.innerHTML = `<div class="pb-empty">${esc(t('pb.empty'))}</div>`;
    return;
  }
  wrap.innerHTML = store.drawerPlaybooksCache.map((pb) => {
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

export async function loadDrawerPlaybooks(accId) {
  if (!accId) return;
  try {
    const res = await api(`/api/accounts/${accId}/playbooks`);
    if (store.drawerAccountId !== accId) return;
    store.drawerPlaybooksCache = (res && res.playbooks) || [];
    setDrawerPbCount(store.drawerPlaybooksCache.length);
    renderDrawerPlaybooksList();
  } catch (e) {
    toast(e.message, 'error');
  }
}

export function openPlaybookForm(pb = null) {
  $('pbEditSlug').value = pb ? pb.slug : '';
  $('pbName').value = pb ? pb.name : '';
  $('pbSite').value = pb ? (pb.site === 'general' ? '' : pb.site) : '';
  $('pbDesc').value = pb ? pb.description : '';
  $('pbScope').value = pb ? (pb.scope || 'account') : 'account';
  $('pbContent').value = pb ? pb.content : '';
  $('pbForm').style.display = 'block';
  $('pbName').focus();
}

export function closePlaybookForm() {
  $('pbForm').style.display = 'none';
  $('pbEditSlug').value = '';
}

export async function saveDrawerPlaybook() {
  if (!store.drawerAccountId) return;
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
    await api(`/api/accounts/${store.drawerAccountId}/playbooks`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    closePlaybookForm();
    toast(t('pb.toast_saved'), 'success');
    await loadDrawerPlaybooks(store.drawerAccountId);
    refreshState();
  } catch (e) {
    toast(e.message, 'error');
  }
}

export async function verifyDrawerPlaybook(pbId) {
  const parts = String(pbId || '').split('/');
  if (parts.length !== 2) return;
  try {
    await api(`/api/playbooks/${encodeURIComponent(parts[0])}/${encodeURIComponent(parts[1])}/verify`, {
      method: 'POST',
      body: JSON.stringify({}),
    });
    toast(t('pb.toast_verified'), 'success');
    await loadDrawerPlaybooks(store.drawerAccountId);
    refreshState();
  } catch (e) {
    toast(e.message, 'error');
  }
}

export async function deleteDrawerPlaybook(pbId, name) {
  if (!confirm(t('pb.confirm_delete', { name }))) return;
  const parts = String(pbId || '').split('/');
  if (parts.length !== 2) return;
  try {
    await api(`/api/playbooks/${encodeURIComponent(parts[0])}/${encodeURIComponent(parts[1])}`, {
      method: 'DELETE',
    });
    toast(t('pb.toast_deleted'), 'success');
    await loadDrawerPlaybooks(store.drawerAccountId);
    refreshState();
  } catch (e) {
    toast(e.message, 'error');
  }
}

export function openAccountDrawer(acc, options = {}) {
  if (!options || typeof options !== 'object') options = {};
  store.drawerAccountId = acc ? acc.id : null;
  const isCreate = !acc;

  $('drawerTitle').textContent = isCreate ? t('drawer.create_title') : acc.label;
  const subText = isCreate ? t('drawer.create_sub') : (acc.email || '').trim();
  const subEl = $('drawerSubtitle');
  subEl.textContent = subText;
  subEl.style.display = subText ? '' : 'none';
  $('drawerAvatar').textContent = acc ? initialOf(acc.label, acc.email, 'H') : '+';
  $('drawerAvatar').style.background = acc ? (acc.color || '#2563eb') : '#2563eb';

  resetDrawerRevealState();
  store.drawerPlaybooksCache = [];
  closePlaybookForm();
  populateEditForm(acc);

  // Saved accounts open on credentials; new ones start with the required basics.
  let tab = options.tab || (isCreate ? 'basic' : 'creds');
  if (options.expandPlaybooks) tab = 'playbooks';
  if (isCreate && (tab === 'playbooks' || tab === 'maint')) tab = 'basic';
  store.drawerActiveTab = tab;
  refreshDrawerDynamicMeta(acc);
  switchDrawerTab(tab);
  $('accountDrawer').classList.add('open');
  if (options.focusField && $(options.focusField)) {
    setTimeout(() => $(options.focusField).focus(), 260);
  }
}

export function closeDrawer() {
  $('accountDrawer').classList.remove('open');
  store.drawerAccountId = null;
  store.drawerPlaybooksCache = [];
  store.drawerProxyHasAuth = false;
  store.drawerOriginalProxyUrl = '';
  clearDrawerProxyTestResult();
  closePlaybookForm();
  resetDrawerRevealState();
}

export async function saveDrawerAccount() {
  const id = $('accId').value;
  const proxyUrl = getEffectiveDrawerProxyPayload();
  if (store.drawerProxyMode === 'custom' && !proxyUrl) {
    switchDrawerTab('window');
    if ($('accProxy')) $('accProxy').focus();
    toast(t('drawer.proxy_need_url'), 'error');
    return;
  }

  const payload = {
    label: $('accLabel').value.trim(),
    email: $('accEmail').value.trim(),
    tags: parseTagsInput($('accTags').value),
    browser: $('accBrowser').value,
    proxy_url: proxyUrl,
    proxy_profile_id: ($('accProxyProfileId')?.value || '').trim(),
    app_url: $('accUrl').value.trim(),
    quick_urls: collectQuickUrlsFromEditor(),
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

  if (!payload.label && !payload.email) {
    switchDrawerTab('basic');
    $('accLabel').focus();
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
    if (e.code === 'INVALID_PROXY_URL') {
      switchDrawerTab('window');
      if ($('accProxy')) $('accProxy').focus();
    }
    toast(t('toast.save_fail', { msg: e.message }), 'error');
  }
}
