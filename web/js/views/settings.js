/* ==========================================================================
   Settings View — Proxy, FlClash Presets, Cloud Sync, Autostart & Backup
   ========================================================================== */

import { api } from '../core/api.js';
import {
  store,
  clearDirty,
  snapshotFields,
  refreshState,
} from '../core/state.js';
import { $, t, esc, toast, withButtonBusy } from '../core/utils.js';

export function switchFlclashMode(mode) {
  store.flclashMode = mode;
  document.querySelectorAll('[data-flclash-mode]').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.flclashMode === mode);
  });
  $('flclashSinglePane').style.display = mode === 'single' ? '' : 'none';
  $('flclashMultiPane').style.display = mode === 'multi' ? '' : 'none';
}

export function renderFlclashAssignments(assignments) {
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

export async function loadFlclashRules() {
  try {
    store.flclashRules = await api('/api/flclash/rules');
    store.flclashRulesLoaded = true;
    $('flclashJsPre').textContent = store.flclashRules.js || '';
    $('flclashYamlPre').textContent = store.flclashRules.yaml || '';
    $('flclashMultiJsPre').textContent = store.flclashRules.multiport_js || '';
    $('flclashMultiYamlPre').textContent = store.flclashRules.multiport_yaml || '';
    renderFlclashAssignments(store.flclashRules.assignments || []);
  } catch (e) {
    toast(e.message, 'error');
  }
}

export async function assignFlclashMultiPorts(btn) {
  const basePort = parseInt($('multiBasePort').value || '17890', 10) || 17890;
  return withButtonBusy(btn, t('common.busy_assigning'), async () => {
    try {
      const res = await api('/api/flclash/assign-ports', {
        method: 'POST',
        body: JSON.stringify({ base_port: basePort }),
      });
      store.flclashRules.multiport_js = res.multiport_js || '';
      store.flclashRules.multiport_yaml = res.multiport_yaml || '';
      store.flclashRules.assignments = res.assignments || [];
      $('flclashMultiJsPre').textContent = store.flclashRules.multiport_js;
      $('flclashMultiYamlPre').textContent = store.flclashRules.multiport_yaml;
      renderFlclashAssignments(store.flclashRules.assignments);
      toast(t('toast.ports_assigned', { count: (res.assignments || []).length }), 'success');
      refreshState();
    } catch (e) {
      toast(t('toast.assign_fail', { msg: e.message }), 'error');
    }
  });
}

export async function saveFlclashSettings() {
  const snap = snapshotFields(['setHost', 'setPort']);
  try {
    await api('/api/settings', {
      method: 'POST',
      body: JSON.stringify({
        flclash_host: $('setHost').value.trim(),
        flclash_port: $('setPort').value.trim(),
      }),
    });
    clearDirty(snap);
    await refreshState();
    toast(t('toast.proxy_saved'), 'success');
  } catch (e) {
    toast(e.message, 'error');
  }
}

export async function probeExitIp() {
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
export async function saveSetting(key, value) {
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

export function commitClipSec() {
  const input = $('setClipSec');
  const raw = String(input.value || '').trim();
  let n = parseInt(raw === '' ? '0' : raw, 10);
  if (!Number.isFinite(n)) n = 0;
  n = Math.max(0, Math.min(300, n));
  input.value = String(n);
  const current = String((store.state.settings && store.state.settings.clipboard_clear_sec) ?? '');
  if (String(n) === current) {
    store.dirtyFields.delete('setClipSec');
    return;
  }
  const snap = { setClipSec: input.value };
  saveSetting('clipboard_clear_sec', String(n)).then((ok) => {
    if (ok) clearDirty(snap);
  });
}

export function switchSettingsTab(tab) {
  document.querySelectorAll('[data-settings-tab]').forEach((btn) => {
    const on = btn.dataset.settingsTab === tab;
    btn.classList.toggle('active', on);
    btn.setAttribute('aria-selected', String(on));
  });
  document.querySelectorAll('[data-settings-pane]').forEach((pane) => {
    pane.hidden = pane.dataset.settingsPane !== tab;
  });
}

/* Quick settings flyout (sidebar footer) */

export function openQuickPanel() {
  const panel = $('quickSettingsPanel');
  if (!panel) return;
  panel.hidden = false;
  $('quickSettingsBtn').setAttribute('aria-expanded', 'true');
}

export function closeQuickPanel() {
  const panel = $('quickSettingsPanel');
  if (!panel || panel.hidden) return;
  panel.hidden = true;
  $('quickSettingsBtn').setAttribute('aria-expanded', 'false');
}

export function isQuickPanelOpen() {
  const panel = $('quickSettingsPanel');
  return Boolean(panel && !panel.hidden);
}


export async function saveSyncConfig(btn) {
  const folder = $('syncFolderInput').value.trim();
  const passphrase = $('syncPassInput').value;
  const payload = { sync_folder: folder, sync_auto: store.syncAutoLocal };
  if (passphrase !== '') payload.passphrase = passphrase;
  const snap = snapshotFields(['syncFolderInput']);
  const savedAuto = store.syncAutoLocal;

  return withButtonBusy(btn, t('common.busy_saving'), async () => {
    try {
      await api('/api/sync/config', { method: 'POST', body: JSON.stringify(payload) });
      clearDirty(snap);
      if (store.syncAutoLocal === savedAuto) store.syncAutoDirty = false;
      $('syncPassInput').value = '';
      toast(t('toast.sync_saved'), 'success');
      refreshState();
    } catch (e) {
      toast(t('toast.save_fail', { msg: e.message }), 'error');
    }
  });
}

export async function pushCloudSync(btn) {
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

export async function pullCloudSync(btn) {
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

export function syncAutostartSwitches() {
  const on = Boolean(store.state.autostart);
  document.querySelectorAll('[data-autostart-switch]').forEach((sw) => {
    sw.classList.toggle('on', on);
    sw.setAttribute('aria-checked', String(on));
  });
}

export async function toggleAutostart() {
  try {
    const res = await api('/api/autostart', { method: 'POST', body: JSON.stringify({ enabled: !store.state.autostart }) });
    store.state.autostart = Boolean(res.autostart);
    syncAutostartSwitches();
    $('autostartMiniText').textContent = store.state.autostart ? t('sidebar.autostart_on') : t('sidebar.autostart_off');
    toast(store.state.autostart ? t('toast.autostart_on') : t('toast.autostart_off'), 'success');
  } catch (e) {
    toast(e.message, 'error');
  }
}

export async function exportVault() {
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

export async function importVault(evt) {
  const file = evt.target.files[0];
  evt.target.value = '';
  if (!file) return;
  let passphrase = ($('vaultPass') && $('vaultPass').value) || '';
  if (!passphrase && typeof window.prompt === 'function') {
    passphrase = window.prompt('请输入该 .ghub 备份文件的密码：') || '';
    if (passphrase && $('vaultPass')) $('vaultPass').value = passphrase;
  }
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

export async function pickSyncFolder(btn) {
  const input = $('syncFolderInput');
  return withButtonBusy(btn, t('common.busy_opening'), async () => {
    try {
      const res = await api('/api/dialog/folder', {
        method: 'POST',
        body: JSON.stringify({ initial_dir: (input && input.value.trim()) || '' }),
      });
      if (res && res.path && input) {
        input.value = res.path;
        store.dirtyFields.add('syncFolderInput');
      }
    } catch (e) {
      toast(e.message, 'error');
    }
  });
}

export async function detectLocalProxyToForm(btn) {
  return withButtonBusy(btn, '探测中...', async () => {
    try {
      const res = await api('/api/proxy/detect');
      if (res && res.found && res.host && res.port) {
        const hostEl = $('setHost');
        const portEl = $('setPort');
        if (hostEl) {
          hostEl.value = res.host;
          store.dirtyFields.add('setHost');
        }
        if (portEl) {
          portEl.value = res.port;
          store.dirtyFields.add('setPort');
        }
        toast(`已检测到本机代理 ${res.host}:${res.port}，请点击「保存代理」生效`, 'success');
      } else {
        toast('未检测到运行中的本机代理端口，当前保持直连即可', 'info');
      }
    } catch (e) {
      toast(e.message, 'error');
    }
  });
}

export async function pickDataDir(btn) {
  const input = $('setDataDirInput');
  return withButtonBusy(btn, t('common.busy_opening'), async () => {
    try {
      const res = await api('/api/dialog/folder', {
        method: 'POST',
        body: JSON.stringify({ initial_dir: (input && input.value.trim()) || '' }),
      });
      if (res && res.path && input) {
        input.value = res.path;
        store.dirtyFields.add('setDataDirInput');
      }
    } catch (e) {
      toast(e.message, 'error');
    }
  });
}

export async function applyDataDir(btn, resetToDefault = false) {
  const input = $('setDataDirInput');
  const migrateEl = $('dataDirMigrateCheck');
  const dataDir = resetToDefault ? '' : ((input && input.value.trim()) || '');
  if (!resetToDefault && !dataDir) {
    return toast(t('toast.data_dir_empty'), 'error');
  }
  const migrate = Boolean(migrateEl && migrateEl.checked);
  const snap = snapshotFields(['setDataDirInput']);
  return withButtonBusy(btn, t('common.busy_saving'), async () => {
    try {
      const res = await api('/api/data-dir', {
        method: 'POST',
        body: JSON.stringify({ data_dir: dataDir, migrate }),
      });
      clearDirty(snap);
      if (input && res.data_dir) input.value = res.data_dir;
      await refreshState();
      if (res.migrated) {
        toast(t('toast.data_dir_migrated', { count: res.accounts_count ?? 0 }), 'success');
      } else {
        toast(t('toast.data_dir_switched', { count: res.accounts_count ?? 0 }), 'success');
      }
    } catch (e) {
      toast(e.message, 'error');
    }
  });
}

export async function openDataDir() {
  try {
    await api('/api/data-dir/open', { method: 'POST', body: '{}' });
  } catch (e) {
    toast(e.message, 'error');
  }
}

let _latestUpdateInfo = null;
let _updatePollTimer = null;

export async function checkForAppUpdate(btn) {
  const statusEl = $('updateStatusText');
  const applyBtn = $('applyUpdateBtn');
  const linkEl = $('updateReleaseLink');
  return withButtonBusy(btn, t('settings.update_checking'), async () => {
    try {
      const info = await api('/api/update/check');
      _latestUpdateInfo = info;
      if (linkEl && info.release_url) {
        linkEl.href = info.release_url;
        linkEl.style.display = '';
      }
      if (info.has_update) {
        const sizeMb = info.asset_size ? ` (${(info.asset_size / (1024 * 1024)).toFixed(1)} MB)` : '';
        if (statusEl) {
          statusEl.textContent = t('settings.update_available', {
            latest: info.latest_version,
            current: info.current_version,
            size: sizeMb,
          });
        }
        if (applyBtn) {
          applyBtn.style.display = info.asset_url ? '' : 'none';
        }
        toast(t('toast.update_found', { latest: info.latest_version }), 'success');
      } else {
        if (statusEl) {
          statusEl.textContent = info.message || t('settings.update_latest', { current: info.current_version });
        }
        if (applyBtn) applyBtn.style.display = 'none';
        toast(info.message || t('toast.update_latest'), 'success');
      }
    } catch (e) {
      if (statusEl) statusEl.textContent = e.message;
      toast(e.message, 'error');
    }
  });
}

function _stopUpdatePoll() {
  if (_updatePollTimer) {
    clearInterval(_updatePollTimer);
    _updatePollTimer = null;
  }
}

export async function applyAppUpdate(btn) {
  const statusEl = $('updateStatusText');
  const progWrap = $('updateProgressWrap');
  const progBar = $('updateProgressBar');
  const info = _latestUpdateInfo || {};
  return withButtonBusy(btn, t('settings.update_downloading'), async () => {
    try {
      const res = await api('/api/update/apply', {
        method: 'POST',
        body: JSON.stringify({
          asset_url: info.asset_url || '',
          asset_name: info.asset_name || '',
          install_kind: info.install_kind || '',
        }),
      });
      if (progWrap) progWrap.style.display = '';
      if (progBar) progBar.style.width = `${res.progress || 5}%`;
      if (statusEl) statusEl.textContent = res.message || t('settings.update_downloading');
      _stopUpdatePoll();
      _updatePollTimer = setInterval(async () => {
        try {
          const st = await api('/api/update/status');
          if (progBar) progBar.style.width = `${st.progress || 0}%`;
          if (statusEl && st.message) statusEl.textContent = st.message;
          if (st.state === 'error') {
            _stopUpdatePoll();
            toast(st.message || t('settings.update_failed'), 'error');
          } else if (st.state === 'applying') {
            _stopUpdatePoll();
            toast(st.message || t('settings.update_restarting'), 'success');
          }
        } catch {
          // Server shutting down to apply update — expected!
          _stopUpdatePoll();
        }
      }, 600);
    } catch (e) {
      toast(e.message, 'error');
    }
  });
}

/* ==========================================================================
   Global Proxy Profiles Pool (v2.6)
   ========================================================================== */

const proxyProfileLatencyCache = new Map();

export function renderProxyProfilesList(items) {
  const listEl = $('proxyProfilesList');
  if (!listEl) return;
  const list = Array.isArray(items) ? items : [];
  if (list.length === 0) {
    listEl.innerHTML = '<div class="pp-empty">暂无已保存的代理预设，在上方填入名称与代理地址即可添加。</div>';
    return;
  }
  listEl.innerHTML = list
    .map((p) => {
      const cached = proxyProfileLatencyCache.get(p.id);
      const badgeHtml = cached
        ? cached.reachable
          ? `<span class="proxy-latency-badge is-ok">${Math.round(Number(cached.latency_ms || 0))} ms</span>`
          : `<span class="proxy-latency-badge is-fail" title="${esc(cached.error || '不可达')}">不可达</span>`
        : '';
      return `
        <div class="pp-row">
          <div class="pp-row-info">
            <div class="pp-row-title">
              <strong>${esc(p.name)}</strong>
              ${p.has_auth ? '<span class="pill-tag">含认证</span>' : ''}
              ${badgeHtml}
            </div>
            <div class="pp-row-sub">
              <code class="mono">${esc(p.proxy_url_masked || p.proxy_url || '')}</code>
              ${p.note ? `<span class="pp-note">· ${esc(p.note)}</span>` : ''}
            </div>
          </div>
          <div class="pp-row-actions">
            <button class="btn btn-sm" type="button" data-pp-test="${esc(p.id)}">测速</button>
            <button class="btn btn-sm btn-ghost" type="button" data-pp-delete="${esc(p.id)}" data-pp-name="${esc(p.name)}">删除</button>
          </div>
        </div>`;
    })
    .join('');
}

export async function loadProxyProfiles(btn = null) {
  const run = async () => {
    try {
      const res = await api('/api/proxy-profiles');
      const list = Array.isArray(res) ? res : (res && Array.isArray(res.profiles) ? res.profiles : []);
      store.proxyProfiles = list;
      renderProxyProfilesList(list);
      return list;
    } catch {
      store.proxyProfiles = store.proxyProfiles || [];
      renderProxyProfilesList(store.proxyProfiles);
      return store.proxyProfiles;
    }
  };
  if (btn) return withButtonBusy(btn, '刷新中...', run);
  return run();
}

export async function createProxyProfile(btn = null) {
  const name = ($('ppNameInput')?.value || '').trim();
  const proxyUrl = ($('ppUrlInput')?.value || '').trim();
  const note = ($('ppNoteInput')?.value || '').trim();
  if (!name || !proxyUrl) {
    toast('请填写预设名称与代理地址', 'info');
    return;
  }
  const run = async () => {
    try {
      await api('/api/proxy-profiles', {
        method: 'POST',
        body: JSON.stringify({ name, proxy_url: proxyUrl, note }),
      });
      if ($('ppNameInput')) $('ppNameInput').value = '';
      if ($('ppUrlInput')) $('ppUrlInput').value = '';
      if ($('ppNoteInput')) $('ppNoteInput').value = '';
      toast(`已添加代理预设「${name}」`, 'success');
      await loadProxyProfiles();
    } catch (e) {
      toast(`添加预设失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '添加中...', run);
  return run();
}

export async function testProxyProfile(id, btn = null) {
  if (!id) return;
  const run = async () => {
    try {
      const res = await api(`/api/proxy-profiles/${encodeURIComponent(id)}/test`, {
        method: 'POST',
        body: JSON.stringify({}),
      });
      proxyProfileLatencyCache.set(id, res);
      renderProxyProfilesList(store.proxyProfiles || []);
      if (res.reachable) {
        toast(`预设连通正常：${Math.round(Number(res.latency_ms || 0))} ms`, 'success');
      } else {
        toast(`预设不可达：${res.error || '连接失败'}`, 'error');
      }
    } catch (e) {
      proxyProfileLatencyCache.set(id, { reachable: false, error: e.message });
      renderProxyProfilesList(store.proxyProfiles || []);
      toast(`测速失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '测速中...', run);
  return run();
}

export async function deleteProxyProfile(id, name) {
  if (!id) return;
  if (!confirm(`确定删除代理预设「${name || id}」？`)) return;
  try {
    await api(`/api/proxy-profiles/${encodeURIComponent(id)}`, { method: 'DELETE' });
    proxyProfileLatencyCache.delete(id);
    toast('已删除代理预设', 'success');
    await loadProxyProfiles();
  } catch (e) {
    toast(`删除失败：${e.message}`, 'error');
  }
}

export function exportRedactedInventory(format) {
  const fmt = format === 'json' ? 'json' : 'markdown';
  const ext = fmt === 'json' ? 'json' : 'md';
  const url = `/api/accounts/export-inventory?format=${fmt}`;
  const a = document.createElement('a');
  a.href = url;
  a.download = `handoff-inventory.${ext}`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  toast(`正在导出脱敏资产清单 (${ext.toUpperCase()})`, 'info');
}

export async function importRedactedInventoryFile(file) {
  if (!file) return;
  try {
    const rawText = await file.text();
    const parsed = JSON.parse(rawText);
    const payload = Array.isArray(parsed) ? { accounts: parsed } : parsed;
    const res = await api('/api/accounts/import-inventory', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    const created = Number(res.created || 0);
    const skipped = Number(res.skipped || 0);
    toast(`已新建 ${created} 个独立窗口，跳过 ${skipped} 个已存在`, created > 0 ? 'success' : 'info');
    refreshState();
  } catch (e) {
    toast(`导入脱敏模板失败：${e.message}`, 'error');
  }
}

/* ==========================================================================
   Environment Doctor Card (v2.15)
   ========================================================================== */

let latestDoctorData = null;

function formatDoctorPlainSummary(d) {
  if (!d) return '';
  const browsers = d.browsers || {};
  const bList = ['edge', 'chrome', 'brave']
    .map((k) => {
      const info = browsers[k];
      const ok = typeof info === 'boolean' ? info : Boolean(info && (info.available || info.found || info.path));
      return `${k}: ${ok ? 'ready' : 'not found'}`;
    })
    .join(', ');
  const mcp = d.mcp || d.mcp_runtime || {};
  const mcpState = mcp.ready || mcp.playwright_ready || mcp.mode === 'ready' ? 'ready' : (mcp.mode || 'needs check');
  const counts = d.counts || {};
  const accCount = counts.accounts ?? d.accounts_count ?? (store.state.accounts || []).length;
  const ppCount = counts.proxy_profiles ?? d.proxy_profiles_count ?? (store.proxyProfiles || []).length;
  const wsCount = counts.workspace_sets ?? d.workspace_sets_count ?? (store.workspaceSets || []).length;

  return [
    'Handoff Environment Diagnostics (Redacted)',
    `- Version: ${d.version || d.app_version || 'unknown'}`,
    `- OS / Python: ${d.os || d.platform || 'unknown'} / ${d.python_version || 'unknown'}`,
    `- Browsers: ${bList}`,
    `- Playwright MCP: ${mcpState}${mcp.node_version ? ` (Node ${mcp.node_version})` : ''}`,
    `- Assets: ${accCount} isolated windows, ${ppCount} proxy profiles, ${wsCount} workspace sets`,
  ].join('\n');
}

export function renderDoctorCard(data) {
  const grid = $('doctorResultGrid');
  if (!grid) return;
  if (!data) {
    grid.innerHTML = '<div class="pp-empty">暂未获取到诊断数据，请点击「重新体检」。</div>';
    return;
  }

  const browsers = data.browsers || {};
  const browserPills = [
    { key: 'edge', label: 'Edge' },
    { key: 'chrome', label: 'Chrome' },
    { key: 'brave', label: 'Brave' },
  ]
    .map(({ key, label }) => {
      const info = browsers[key];
      const ok = typeof info === 'boolean' ? info : Boolean(info && (info.available || info.found || info.path));
      return `<span class="doctor-pill"><span class="status-dot ${ok ? 'online' : ''}"></span>${esc(label)}</span>`;
    })
    .join('');

  const mcp = data.mcp || data.mcp_runtime || {};
  const mcpReady = Boolean(mcp.ready || mcp.playwright_ready || mcp.mode === 'ready');
  const mcpLabel = mcpReady
    ? `已就绪${mcp.node_version ? ` (${mcp.node_version})` : ''}`
    : (mcp.message || mcp.mode || '需预热或检查 Node.js');

  const counts = data.counts || {};
  const accCount = counts.accounts ?? data.accounts_count ?? (store.state.accounts || []).length;
  const ppCount = counts.proxy_profiles ?? data.proxy_profiles_count ?? (store.proxyProfiles || []).length;
  const wsCount = counts.workspace_sets ?? data.workspace_sets_count ?? (store.workspaceSets || []).length;

  grid.innerHTML = `
    <div class="doctor-tile">
      <div class="doctor-tile-label">本机浏览器内核</div>
      <div class="doctor-pills-row">${browserPills}</div>
    </div>
    <div class="doctor-tile">
      <div class="doctor-tile-label">Playwright MCP 运行环境</div>
      <div class="doctor-tile-val">
        <span class="status-dot ${mcpReady ? 'online' : 'warn'}"></span>
        <span>${esc(mcpLabel)}</span>
      </div>
    </div>
    <div class="doctor-tile">
      <div class="doctor-tile-label">本地资产统计</div>
      <div class="doctor-tile-val">
        <span><strong>${accCount}</strong> 独立窗口 · <strong>${ppCount}</strong> 代理预设 · <strong>${wsCount}</strong> 情景组</span>
      </div>
    </div>`;
}

export async function runDoctorCheck(btn = null) {
  const run = async () => {
    try {
      const res = await api('/api/doctor');
      latestDoctorData = res;
      renderDoctorCard(res);
      if (btn) toast('环境体检完成', 'success');
    } catch (e) {
      renderDoctorCard(null);
      if (btn) toast(`环境体检失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '体检中...', run);
  return run();
}

export function copyDoctorSummary() {
  if (!latestDoctorData) {
    toast('请先点击「重新体检」获取诊断数据', 'info');
    return;
  }
  const text = formatDoctorPlainSummary(latestDoctorData);
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text)
      .then(() => toast('已复制脱敏诊断摘要，可直接粘贴到 GitHub Issue', 'success'))
      .catch(() => toast('复制失败，请检查剪贴板权限', 'error'));
  } else {
    toast('当前环境不支持直接写入剪贴板', 'info');
  }
}
