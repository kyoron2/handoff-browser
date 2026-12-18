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
} from '../core/utils.js';

export function populateEditForm(acc) {
  $('accId').value = acc ? acc.id : '';
  $('accLabel').value = acc ? acc.label : '';
  $('accEmail').value = acc ? acc.email : '';
  $('accTags').value = acc && Array.isArray(acc.tags) ? acc.tags.join(', ') : '';
  $('accBrowser').value = acc ? acc.browser : (store.state.settings.default_browser || 'edge');
  $('accProxy').value = acc ? acc.proxy_url : '';
  $('accUrl').value = acc ? acc.app_url : 'https://mail.google.com';
  $('accNotes').value = acc ? acc.notes : '';
  $('accPass').value = '';
  $('accTotp').value = '';
  $('accBackup').value = '';
  $('accExtra').value = '';
  renderColorSwatches(acc ? acc.color : '#2563eb');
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
  closePlaybookForm();
  resetDrawerRevealState();
}

export async function saveDrawerAccount() {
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
    toast(t('toast.save_fail', { msg: e.message }), 'error');
  }
}
