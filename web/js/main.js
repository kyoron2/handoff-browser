/* ==========================================================================
   Main Application Orchestrator — Partials Mounting, Navigation & Bootstrap
   ========================================================================== */

import {
  store,
  DIRTY_TRACKED_FIELDS,
  markDirty,
  registerStateHooks,
  hydrateCachedState,
  refreshState,
  withFreshAccount,
} from './core/state.js';
import {
  I18n,
  $,
  t,
  appendTagToInput,
  toast,
  copyPlainText,
  withButtonBusy,
} from './core/utils.js';
import {
  renderBentoOverview,
  renderAccounts,
  renderAccountsSkeleton,
  tickTotpBars,
  togglePinAccount,
  launchAccount,
  stopAccount,
  reauthAccount,
  copyAccountSecret,
  createShortcut,
  clearCache,
  deleteAccount,
} from './views/accounts.js';
import {
  renderUnifiedMcpCapabilities,
  renderUnifiedMcpTab,
  renderSkillTab,
  writeAgentSetup,
  renderAgentSetupState,
  runPlaywrightWarmup,
  installUnifiedMcpToClient,
  installSkillToLocalDirs,
  reopenAgentGuide,
  getTryPromptText,
  renderTryPrompt,
  loadUnifiedMcp,
  renderAgentActiveCdp,
} from './views/agent.js';
import {
  DEFAULT_ROUTER_PATTERNS,
  saveRouterSettings,
  registerRouter,
  unregisterRouter,
  openRouterSettings,
  testRouterPopup,
} from './views/router.js';
import {
  switchFlclashMode,
  renderFlclashAssignments,
  loadFlclashRules,
  assignFlclashMultiPorts,
  saveFlclashSettings,
  probeExitIp,
  saveSetting,
  commitClipSec,
  switchSettingsTab,
  openQuickPanel,
  closeQuickPanel,
  isQuickPanelOpen,
  saveSyncConfig,
  pushCloudSync,
  pullCloudSync,
  syncAutostartSwitches,
  toggleAutostart,
  exportVault,
  importVault,
  pickSyncFolder,
  detectLocalProxyToForm,
  pickDataDir,
  applyDataDir,
  openDataDir,
  checkForAppUpdate,
  applyAppUpdate,
} from './views/settings.js';
import {
  refreshDrawerDynamicMeta,
  switchDrawerTab,
  toggleDrawerSecretField,
  openPlaybookForm,
  closePlaybookForm,
  saveDrawerPlaybook,
  verifyDrawerPlaybook,
  deleteDrawerPlaybook,
  openAccountDrawer,
  closeDrawer,
  saveDrawerAccount,
} from './components/drawer.js';
import {
  renderCdpSnippetTab,
  applyCdpReadyView,
  openCdpModal,
  closeCdpModal,
  renderImportScanContent,
  scanLocalProfiles,
  openImportModal,
  closeImportModal,
  cloneLocalProfile,
  openOfficialLoginModal,
  launchOfficialLoginWindow,
  finishOfficialLogin,
  cancelOfficialLogin,
} from './components/modals.js';

/* ------------------------------------------------------------------------
   HTML Partials Loader
   ------------------------------------------------------------------------ */

const VIEW_PARTIALS = [
  '/partials/view-accounts.html',
  '/partials/view-agent.html',
  '/partials/view-router.html',
  '/partials/view-settings.html',
];

async function fetchPartial(url) {
  const res = await fetch(url, { cache: 'no-cache' });
  if (!res.ok) throw new Error(`Failed to load partial ${url} (${res.status})`);
  return res.text();
}

async function mountPartials() {
  const [viewsHtml, overlaysHtml] = await Promise.all([
    Promise.all(VIEW_PARTIALS.map(fetchPartial)),
    fetchPartial('/partials/overlays.html'),
  ]);

  const contentInner = document.querySelector('.content-inner');
  if (contentInner) {
    contentInner.innerHTML = viewsHtml.join('\n');
  }

  const overlaysMount = $('overlaysMount');
  if (overlaysMount) {
    overlaysMount.outerHTML = overlaysHtml;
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
  const host = (store.state.settings.flclash_host || '').trim();
  const port = (store.state.settings.flclash_port || '').trim();
  const proxyConfigured = Boolean(host && port);
  let proxyDotCls = 'status-dot';
  let proxyText = t('sidebar.proxy_direct');
  if (proxyConfigured) {
    proxyDotCls = `status-dot ${store.state.flclash_online ? 'online' : 'offline'}`;
    proxyText = store.state.flclash_online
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

  $('runningCountText').textContent = t('sidebar.running_count', { count: store.state.running_count || 0 });
  $('autostartMiniText').textContent = store.state.autostart ? t('sidebar.autostart_on') : t('sidebar.autostart_off');
  renderBentoOverview();

  const routerReg = Boolean(store.state.router_registered);
  const routerPill = $('routerStatusPill');
  if (routerPill) {
    routerPill.textContent = routerReg ? t('router.status_registered') : t('router.status_unregistered');
    routerPill.className = `pill-tag ${routerReg ? 'running' : ''}`;
  }

  const syncConfigured = Boolean(store.state.sync_configured);
  const syncPill = $('syncCloudPill');
  if (syncPill) {
    syncPill.textContent = syncConfigured ? t('settings.cloud_configured') : t('settings.cloud_unconfigured');
    syncPill.className = `pill-tag ${syncConfigured ? 'running' : ''}`;
  }
  const syncLastEl = $('syncLastAtText');
  if (syncLastEl) {
    const ts = Number(store.state.sync_last_at || 0);
    const locale = I18n.getLang() === 'en' ? 'en-US' : 'zh-CN';
    syncLastEl.textContent = ts > 0
      ? t('settings.cloud_last_at', { time: new Date(ts * 1000).toLocaleString(locale) })
      : t('settings.cloud_last_never');
  }
  const syncPassEl = $('syncPassInput');
  if (syncPassEl) {
    syncPassEl.placeholder = store.state.sync_has_passphrase
      ? t('settings.cloud_pass_saved_ph')
      : t('settings.backup_pass_ph');
  }
}

function rerenderForLanguage() {
  updateViewHeader(store.activeView);
  applyDynamicStateTexts();

  store.lastAccountsHtml = null;
  store.lastFilterBarHtml = null;
  renderAccounts();

  if (store.unifiedMcpData) {
    renderUnifiedMcpCapabilities(store.unifiedMcpData.tools || []);
    renderUnifiedMcpTab(store.unifiedMcpTab || 'claude_code');
    renderSkillTab(store.skillTab || 'local');
  }
  renderAgentSetupState();
  renderTryPrompt();
  renderAgentActiveCdp();
  renderFlclashAssignments(store.flclashRules.assignments || []);

  // Re-render open drawer / modals if visible
  if ($('accountDrawer').classList.contains('open')) {
    const acc = store.drawerAccountId
      ? (store.state.accounts || []).find((a) => a.id === store.drawerAccountId)
      : null;
    if (!acc) {
      $('drawerTitle').textContent = t('drawer.create_title');
      $('drawerSubtitle').textContent = t('drawer.create_sub');
    }
    refreshDrawerDynamicMeta(acc);
  }
  if ($('cdpModal').classList.contains('open') && store.cdpData) {
    const acc = (store.state.accounts || []).find((a) => a.id === store.cdpAccountId);
    $('cdpModalTitle').textContent = t('cdp.title_with_label', { label: acc ? acc.label : store.cdpAccountId });
    applyCdpReadyView(store.cdpData);
  }
  if ($('importModal').classList.contains('open') && store.lastImportScanData) {
    renderImportScanContent(store.lastImportScanData);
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
  store.activeView = name;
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
    if (!store.unifiedMcpData) loadUnifiedMcp();
    renderAgentSetupState();
    renderTryPrompt();
    renderAgentActiveCdp();
  }
  if (name === 'settings' && !store.flclashRulesLoaded) {
    loadFlclashRules();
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
    store.searchQuery = e.target.value;
    renderAccounts();
  });
  $('accountFilterBar').addEventListener('click', (e) => {
    const chip = e.target.closest('[data-filter]');
    if (!chip) return;
    store.activeFilter = chip.dataset.filter || 'all';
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
      store.openMenuAccId = store.openMenuAccId === id ? null : id;
      renderAccounts();
      return;
    }

    if (store.openMenuAccId) {
      store.openMenuAccId = null;
      renderAccounts();
    }

    if (action === 'official-login') return openOfficialLoginModal();
    if (action === 'import-local') return openImportModal();
    if (action === 'manual-add') return openAccountDrawer(null);
    if (action === 'goto-restore') {
      switchView('settings');
      const tabBtn = document.querySelector('[data-settings-tab="backup"]');
      if (tabBtn) tabBtn.click();
      const el = $('vaultPass') || $('syncFolderInput');
      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
      return;
    }
    if (action === 'import-legacy') {
      const srcDir = btn.dataset.sourceDir || '';
      if (!srcDir) return;
      withButtonBusy(btn, '迁移中...', async () => {
        const res = await api('/api/data-dir/import-legacy', {
          method: 'POST',
          body: JSON.stringify({ source_dir: srcDir }),
        });
        toast(res.message || '旧版数据迁移成功');
        await refreshState();
      }).catch((err) => toast(err.message, 'error'));
      return;
    }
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
    if (store.openMenuAccId && !e.target.closest('.menu-anchor')) {
      store.openMenuAccId = null;
      renderAccounts();
    }
  });

  // Drawer controls
  $('drawerCloseBtn').addEventListener('click', closeDrawer);
  $('drawerCancelBtn').addEventListener('click', closeDrawer);
  $('drawerSaveBtn').addEventListener('click', saveDrawerAccount);
  $('drawerCopyTotpBtn').addEventListener('click', () => {
    if (store.drawerAccountId) copyAccountSecret(store.drawerAccountId, 'totp');
  });
  $('drawerTogglePassBtn').addEventListener('click', () => toggleDrawerSecretField('password'));
  $('drawerCopyPassBtn').addEventListener('click', () => {
    if (store.drawerAccountId) copyAccountSecret(store.drawerAccountId, 'password');
  });
  $('drawerRevealBackupBtn').addEventListener('click', () => toggleDrawerSecretField('backup_codes'));
  $('drawerCopyBackupBtn').addEventListener('click', () => {
    if (store.drawerAccountId) copyAccountSecret(store.drawerAccountId, 'backup_codes');
  });
  $('drawerRevealExtraBtn').addEventListener('click', () => toggleDrawerSecretField('extra_keys'));
  $('drawerCopyExtraBtn').addEventListener('click', () => {
    if (store.drawerAccountId) copyAccountSecret(store.drawerAccountId, 'extra_keys');
  });
  $('drawerClearCacheBtn').addEventListener('click', (e) => {
    if (!store.drawerAccountId) return;
    withButtonBusy(e.currentTarget, t('common.busy_starting'), () => clearCache(store.drawerAccountId));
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
      const pb = store.drawerPlaybooksCache.find((p) => p.id === editBtn.dataset.pbEdit);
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
    store.drawerBackdropMouseDown = e.target === $('accountDrawer');
  });
  $('accountDrawer').addEventListener('click', (e) => {
    if (store.drawerBackdropMouseDown && e.target === $('accountDrawer')) closeDrawer();
    store.drawerBackdropMouseDown = false;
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
    if (store.cdpAccountId) openCdpModal(store.cdpAccountId);
  });
  $('cdpRefreshBtn').addEventListener('click', () => {
    if (store.cdpAccountId) openCdpModal(store.cdpAccountId);
  });
  $('cdpSwitchUnifiedBtn').addEventListener('click', () => {
    closeCdpModal();
    switchView('agent');
  });
  document.querySelectorAll('[data-cdp-tab]').forEach((btn) => {
    btn.addEventListener('click', () => renderCdpSnippetTab(btn.dataset.cdpTab));
  });
  $('copyCdpHttpBtn').addEventListener('click', (e) => {
    if (store.cdpData && store.cdpData.cdp_http) {
      copyPlainText(store.cdpData.cdp_http, t('toast.copied_http'), e.currentTarget);
    }
  });
  $('copyCdpWsBtn').addEventListener('click', (e) => {
    if (store.cdpData && store.cdpData.cdp_ws) {
      copyPlainText(store.cdpData.cdp_ws, t('toast.copied_ws'), e.currentTarget);
    }
  });
  $('copyCdpSnippetBtn').addEventListener('click', (e) => {
    const txt = (store.cdpData && store.cdpData.snippets && store.cdpData.snippets[store.cdpActiveTab]) || '';
    if (txt) copyPlainText(txt, t('toast.copied_mcp'), e.currentTarget);
  });

  // Agent Bridge View controls
  $('agentRefreshMcpBtn').addEventListener('click', loadUnifiedMcp);
  const warmupBtn = $('agentWarmupBtn');
  if (warmupBtn) {
    warmupBtn.addEventListener('click', (e) => {
      runPlaywrightWarmup(e.currentTarget).catch((err) => toast(err.message, 'error'));
    });
  }
  document.querySelectorAll('[data-unified-tab]').forEach((btn) => {
    btn.addEventListener('click', () => renderUnifiedMcpTab(btn.dataset.unifiedTab));
  });
  const installMcpBtn = $('installAgentMcpBtn');
  if (installMcpBtn) {
    installMcpBtn.addEventListener('click', (e) => {
      installUnifiedMcpToClient(e.currentTarget).catch((err) => toast(err.message, 'error'));
    });
  }
  const installSkillBtn = $('installSkillLocalBtn');
  if (installSkillBtn) {
    installSkillBtn.addEventListener('click', (e) => {
      installSkillToLocalDirs(e.currentTarget).catch((err) => toast(err.message, 'error'));
    });
  }
  $('copyAgentMcpBtn').addEventListener('click', (e) => {
    const txt = (store.unifiedMcpData && store.unifiedMcpData[store.unifiedMcpTab]) || '';
    if (txt) copyPlainText(txt, t('toast.copied_unified'), e.currentTarget);
  });
  $('copyTryPromptBtn').addEventListener('click', (e) => {
    copyPlainText(getTryPromptText(), t('toast.copied_clip'), e.currentTarget);
  });
  $('agentMarkDoneBtn').addEventListener('click', () => {
    writeAgentSetup({ done: true, tool: store.unifiedMcpTab || 'claude_code', at: Date.now() });
    renderAgentSetupState();
    $('view-agent').scrollIntoView({ block: 'start' });
  });
  $('agentChangeToolBtn').addEventListener('click', reopenAgentGuide);
  $('agentReplayGuideBtn').addEventListener('click', reopenAgentGuide);
  document.querySelectorAll('[data-skill-tab]').forEach((btn) => {
    btn.addEventListener('click', () => renderSkillTab(btn.dataset.skillTab));
  });
  $('copySkillCmdBtn').addEventListener('click', (e) => {
    const skill = (store.unifiedMcpData && store.unifiedMcpData.skill) || {};
    const cmd = (
      store.skillTab === 'manual'
        ? skill.local_skill_dir
        : store.skillTab === 'local'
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
    if (e.currentTarget.open && !store.flclashRulesLoaded) loadFlclashRules();
  });
  $('assignMultiPortsBtn').addEventListener('click', (e) => assignFlclashMultiPorts(e.currentTarget));
  $('copyMultiJsBtn').addEventListener('click', (e) => {
    copyPlainText(store.flclashRules.multiport_js, t('toast.copied_multi_js'), e.currentTarget);
  });
  $('copyMultiYamlBtn').addEventListener('click', (e) => {
    copyPlainText(store.flclashRules.multiport_yaml, t('toast.copied_multi_yaml'), e.currentTarget);
  });
  $('sidebarProbeBtn').addEventListener('click', probeExitIp);
  $('flclashProbeBtn').addEventListener('click', probeExitIp);
  $('saveFlclashBtn').addEventListener('click', saveFlclashSettings);
  $('saveFlclashRulesBtn').addEventListener('click', saveFlclashSettings);
  $('copyJsBtn').addEventListener('click', (e) => {
    copyPlainText(store.flclashRules.js, t('toast.copied_js'), e.currentTarget);
  });
  $('copyYamlBtn').addEventListener('click', (e) => {
    copyPlainText(store.flclashRules.yaml, t('toast.copied_yaml'), e.currentTarget);
  });

  // Backup & General Settings controls
  $('exportVaultBtn').addEventListener('click', exportVault);
  $('importVaultBtn').addEventListener('click', () => {
    const passEl = $('vaultPass');
    if (passEl && !passEl.value.trim()) {
      passEl.focus();
    }
    $('importFile').click();
  });
  $('importFile').addEventListener('change', importVault);
  const pickSyncBtn = $('pickSyncFolderBtn');
  if (pickSyncBtn) {
    pickSyncBtn.addEventListener('click', (e) => pickSyncFolder(e.currentTarget));
  }
  const detectProxyBtn = $('detectProxyBtn');
  if (detectProxyBtn) {
    detectProxyBtn.addEventListener('click', (e) => detectLocalProxyToForm(e.currentTarget));
  }
  document.querySelectorAll('[data-autostart-switch]').forEach((sw) => {
    sw.addEventListener('click', toggleAutostart);
  });
  $('pickDataDirBtn').addEventListener('click', (e) => pickDataDir(e.currentTarget));
  $('applyDataDirBtn').addEventListener('click', (e) => applyDataDir(e.currentTarget, false));
  $('resetDataDirBtn').addEventListener('click', (e) => applyDataDir(e.currentTarget, true));
  $('openDataDirBtn').addEventListener('click', openDataDir);
  $('checkUpdateBtn').addEventListener('click', (e) => checkForAppUpdate(e.currentTarget));
  $('applyUpdateBtn').addEventListener('click', (e) => applyAppUpdate(e.currentTarget));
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
      const hasRunning = (store.state.accounts || []).some((a) => a.running || a.cdp_port);
      store.activeFilter = store.activeFilter === 'running' ? 'all' : (hasRunning ? 'running' : 'all');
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
    store.syncAutoLocal = !store.syncAutoLocal;
    store.syncAutoDirty = true;
    const sw = $('syncAutoSwitch');
    sw.classList.toggle('on', store.syncAutoLocal);
    sw.setAttribute('aria-checked', String(store.syncAutoLocal));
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
    } else if (store.openMenuAccId) {
      store.openMenuAccId = null;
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

export async function boot() {
  await mountPartials();

  registerStateHooks({
    renderAccountsSkeleton,
    applyDynamicStateTexts,
    syncAutostartSwitches,
    renderAccounts,
    renderAgentActiveCdp,
    renderTryPrompt,
    refreshDrawerDynamicMeta,
  });

  initTheme();
  initLanguage();
  bindEvents();
  hydrateCachedState();
  refreshState();

  setInterval(() => {
    // Skip the poll while a previous /api/state is still pending (it can be slow).
    if (document.visibilityState !== 'hidden' && store.refreshInFlight === 0) refreshState();
  }, 5000);

  setInterval(() => {
    if (document.visibilityState !== 'hidden') tickTotpBars();
  }, 1000);

  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') refreshState();
  });
}
