/* ==========================================================================
   Modals — Per-Account CDP Bridge, Local Browser Importer & Official Login
   ========================================================================== */

import { api } from '../core/api.js';
import { store, refreshState } from '../core/state.js';
import {
  I18n,
  $,
  t,
  esc,
  codeLabel,
  parseTagsInput,
  toast,
  withButtonBusy,
} from '../core/utils.js';

export const CDP_TAB_FILES = {
  claude_code: '@terminal',
  playwright_mcp: 'JSON',
  chrome_devtools_mcp: 'JSON',
  playwright_py: 'Python',
};

export function renderCdpSnippetTab(tab) {
  store.cdpActiveTab = tab;
  document.querySelectorAll('[data-cdp-tab]').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.cdpTab === tab);
  });
  const snippets = (store.cdpData && store.cdpData.snippets) || {};
  $('cdpSnippetFilename').textContent = codeLabel(CDP_TAB_FILES[tab] || 'JSON');
  $('cdpSnippetPre').textContent = snippets[tab] || t('agent.mcp_empty_snippet');
}

export function applyCdpReadyView(res) {
  store.cdpData = res;
  $('cdpLoadingBox').style.display = 'none';
  $('cdpErrorBox').style.display = 'none';
  $('cdpReadyBox').style.display = 'block';
  $('cdpStatusMessage').textContent = I18n.getLang() === 'en'
    ? t('cdp.ready_default', { port: res.cdp_port })
    : (res.message || t('cdp.ready_default', { port: res.cdp_port }));
  $('cdpPortBadge').textContent = `127.0.0.1:${res.cdp_port}`;
  $('cdpHttpVal').textContent = res.cdp_http || '';
  $('cdpWsVal').textContent = res.cdp_ws || t('cdp.ws_unavailable');
  renderCdpSnippetTab(store.cdpActiveTab || 'claude_code');
}

export async function openCdpModal(accId) {
  const acc = (store.state.accounts || []).find((a) => a.id === accId);
  store.cdpAccountId = accId;
  store.cdpData = null;

  $('cdpModalTitle').textContent = t('cdp.title_with_label', { label: acc ? acc.label : accId });
  $('cdpErrorBox').style.display = 'none';

  const activePort = acc && acc.cdp_port ? Number(acc.cdp_port) : 0;
  const cacheKey = activePort ? `${accId}:${activePort}` : '';
  const cached = cacheKey ? store.cdpModalCache[cacheKey] : null;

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
    if (store.cdpAccountId !== accId) return;
    if (res.cdp_port) {
      store.cdpModalCache[`${accId}:${res.cdp_port}`] = res;
    }
    applyCdpReadyView(res);
    if (!cached || !res.reused) {
      refreshState();
    }
  } catch (e) {
    if (store.cdpAccountId !== accId) return;
    if (cacheKey) delete store.cdpModalCache[cacheKey];
    $('cdpLoadingBox').style.display = 'none';
    $('cdpReadyBox').style.display = 'none';
    $('cdpErrorBox').style.display = 'block';
    $('cdpErrorText').textContent = t('cdp.fail', { msg: e.message });
  }
}

export function closeCdpModal() {
  $('cdpModal').classList.remove('open');
  store.cdpAccountId = null;
}


export function renderImportBrowserSection(browserKey, title, info) {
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

export function renderImportScanContent(data) {
  const browsers = (data && data.browsers) || {};
  $('importContent').innerHTML =
    renderImportBrowserSection('edge', 'Microsoft Edge', browsers.edge) +
    renderImportBrowserSection('chrome', 'Google Chrome', browsers.chrome);
}

export async function scanLocalProfiles() {
  $('importLoadingBox').style.display = 'flex';
  $('importErrorBox').style.display = 'none';
  $('importContent').style.display = 'none';
  $('importResultNotice').style.display = 'none';

  try {
    const data = await api('/api/import/scan');
    store.lastImportScanData = data;
    renderImportScanContent(data);
    $('importLoadingBox').style.display = 'none';
    $('importContent').style.display = 'block';
  } catch (e) {
    $('importLoadingBox').style.display = 'none';
    $('importErrorBox').style.display = 'block';
    $('importErrorText').textContent = t('import.scan_fail', { msg: e.message });
  }
}

export function openImportModal() {
  $('importModal').classList.add('open');
  scanLocalProfiles();
}

export function closeImportModal() {
  $('importModal').classList.remove('open');
}

export async function cloneLocalProfile(btn) {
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


export function setStepperState(step) {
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

export function openOfficialLoginModal() {
  clearInterval(store.olPollTimer);
  store.olProfileId = null;
  store.olBrowser = store.state.settings.default_browser || 'edge';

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

export async function launchOfficialLoginWindow(btn) {
  const startUrl = ($('olStartUrl').value || '').trim() || 'about:blank';
  return withButtonBusy(btn, t('common.busy_opening'), async () => {
    try {
      const res = await api('/api/official-login/start', {
        method: 'POST',
        body: JSON.stringify({ start_url: startUrl }),
      });
      store.olProfileId = res.profile_id;
      store.olBrowser = res.browser || 'edge';

      $('olStartUrlRow').style.display = 'none';
      $('olEmailRow').style.display = '';
      $('olStatusBox').style.display = 'flex';
      $('olStatusBox').className = 'ol-status-box';
      $('olSpinner').style.display = 'block';
      $('olStatusTitle').textContent = t('ol.status_opened', { browser: store.olBrowser.toUpperCase(), proxy: res.proxy });
      $('olStatusSub').textContent = t('ol.status_opened_sub');
      $('olLaunchBtn').style.display = 'none';
      $('olFinishBtn').style.display = '';
      setStepperState(2);

      clearInterval(store.olPollTimer);
      store.olPollTimer = setInterval(pollOfficialLogin, 2000);
    } catch (e) {
      toast(t('toast.ol_start_fail', { msg: e.message }), 'error');
    }
  });
}

export async function pollOfficialLogin() {
  if (!store.olProfileId) return;
  try {
    const info = await api(`/api/official-login/poll/${store.olProfileId}`);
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

export async function finishOfficialLogin(btn) {
  if (!store.olProfileId) return;
  clearInterval(store.olPollTimer);
  const pid = store.olProfileId;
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
          browser: store.olBrowser,
        }),
      });
      store.olProfileId = null;
      $('officialLoginModal').classList.remove('open');
      toast(t('toast.ol_saved', { label: acc.label }), 'success');
      refreshState();
    } catch (e) {
      toast(t('toast.save_fail', { msg: e.message }), 'error');
    }
  });
}

export async function cancelOfficialLogin() {
  clearInterval(store.olPollTimer);
  const pid = store.olProfileId;
  store.olProfileId = null;
  $('officialLoginModal').classList.remove('open');
  if (pid) {
    try {
      await api('/api/official-login/cancel', { method: 'POST', body: JSON.stringify({ profile_id: pid }) });
    } catch {}
  }
}
