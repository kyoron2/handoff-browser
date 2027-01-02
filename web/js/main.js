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
  duplicateAccount,
  clearCache,
  clearAllIdleCaches,
  deleteAccount,
  toggleAiGuard,
  applyAiGuardPreset,
  runBundleAction,
  releaseAiLease,
  checkAccountHealth,
  runBatchHealthCheck,
  runBatchAccountsAction,
  saveInlineAccountNote,
  testAccountProxyLatency,
  launchRecentAccounts,
  openWorkspaceSetModal,
  closeWorkspaceSetModal,
  saveWorkspaceSet,
  launchWorkspaceSet,
  stopWorkspaceSet,
  deleteWorkspaceSet,
  openTagManagerModal,
  closeTagManagerModal,
  renameTagGlobal,
  deleteTagGlobal,
  openDomainGuardModal,
  closeDomainGuardModal,
  saveDomainGuard,
} from './views/accounts.js';
import {
  openCockpitDrawer,
  closeCockpitDrawer,
  refreshCockpitFeed,
  setCockpitAccountFilter,
  setCockpitToolFilter,
  setCockpitStatusFilter,
  setCockpitQuery,
  setCockpitSinceHours,
  setCockpitAutoRefresh,
  exportCockpitAudit,
  copyCockpitAuditSummary,
  copyCockpitMcpConfig,
  clearCockpitFeed,
  pauseAllAiGuards,
  resumeAllAiGuards,
  forceReleaseCockpitLease,
  decideHitlApproval,
  createHitlRule,
  toggleHitlRule,
  deleteHitlRule,
} from './components/cockpit.js';
import {
  openPlaybooksDrawer,
  closePlaybooksDrawer,
  refreshPlaybooksDrawer,
  setPlaybookSearchQuery,
  applyPlaybookTemplate,
  openGlobalPlaybookNew,
  openGlobalPlaybookEdit,
  closeGlobalPlaybookEditor,
  saveGlobalPlaybook,
  verifyGlobalPlaybook,
  deleteGlobalPlaybook,
} from './components/playbooks.js';
import {
  registerPaletteHandlers,
  isPaletteOpen,
  openPalette,
  closePalette,
  handlePaletteInput,
  handlePaletteKeydown,
} from './components/palette.js';
import {
  renderUnifiedMcpCapabilities,
  renderUnifiedMcpTab,
  writeAgentSetup,
  renderAgentSetupState,
  runPlaywrightWarmup,
  installUnifiedMcpToClient,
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
  saveFlclashSettings,
  probeExitIp,
  saveSetting,
  commitClipSec,
  switchSettingsTab,
  openQuickPanel,
  closeQuickPanel,
  isQuickPanelOpen,
  syncAutostartSwitches,
  toggleAutostart,
  exportVault,
  importVault,
  pickSyncFolder,
  saveSyncConfig,
  pushCloudSync,
  pullCloudSync,
  detectLocalProxyToForm,
  pickDataDir,
  applyDataDir,
  openDataDir,
  checkForAppUpdate,
  applyAppUpdate,
  loadProxyProfiles,
  createProxyProfile,
  testProxyProfile,
  deleteProxyProfile,
  exportRedactedInventory,
  importRedactedInventoryFile,
  runDoctorCheck,
  copyDoctorSummary,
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
  addQuickUrlRow,
  removeQuickUrlRow,
  setDrawerProxyMode,
  refreshDrawerProxyHint,
  clearDrawerProxyTestResult,
  testDrawerProxy,
} from './components/drawer.js';
import {
  renderCdpSnippetTab,
  applyCdpReadyView,
  openCdpModal,
  closeCdpModal,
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
}

function rerenderForLanguage() {
  updateViewHeader(store.activeView);
  applyDynamicStateTexts();

  store.lastAccountsHtml = null;
  store.lastFilterBarHtml = null;
  renderAccounts();

  if (store.unifiedMcpData) {
    renderUnifiedMcpCapabilities(store.unifiedMcpData.tools || []);
    renderUnifiedMcpTab(store.unifiedMcpTab || 'antigravity_json');
  }
  renderAgentSetupState();
  renderTryPrompt();
  renderAgentActiveCdp();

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
    refreshDrawerProxyHint();
  }
  if ($('cdpModal').classList.contains('open') && store.cdpData) {
    const acc = (store.state.accounts || []).find((a) => a.id === store.cdpAccountId);
    $('cdpModalTitle').textContent = t('cdp.title_with_label', { label: acc ? acc.label : store.cdpAccountId });
    applyCdpReadyView(store.cdpData);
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
  const scrollContainer = document.querySelector('.content-scroll');
  if (scrollContainer) scrollContainer.scrollTop = 0;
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
  if (name === 'settings') {
    loadProxyProfiles();
    runDoctorCheck();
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
  $('manualAddBtn').addEventListener('click', () => openAccountDrawer(null, 'create'));
  const clearIdleCacheBtn = $('clearIdleCacheBtn');
  if (clearIdleCacheBtn) {
    clearIdleCacheBtn.addEventListener('click', (e) => clearAllIdleCaches(e.currentTarget));
  }
  const openCockpitBtn = $('openCockpitBtn');
  if (openCockpitBtn) {
    openCockpitBtn.addEventListener('click', openCockpitDrawer);
  }
  const openPlaybooksBtn = $('openPlaybooksBtn');
  if (openPlaybooksBtn) {
    openPlaybooksBtn.addEventListener('click', openPlaybooksDrawer);
  }
  const openPaletteBtn = $('openPaletteBtn');
  if (openPaletteBtn) {
    openPaletteBtn.addEventListener('click', openPalette);
  }
  const shortcutsModal = $('shortcutsModal');
  const toggleShortcutsModal = (forceState) => {
    if (!shortcutsModal) return;
    const next = typeof forceState === 'boolean' ? forceState : !shortcutsModal.classList.contains('open');
    shortcutsModal.classList.toggle('open', next);
  };
  const openShortcutsBtn = $('openShortcutsBtn');
  if (openShortcutsBtn) {
    openShortcutsBtn.addEventListener('click', () => toggleShortcutsModal(true));
  }
  const scrollContainer = document.querySelector('.content-scroll');
  const scrollTopBtn = $('scrollTopBtn');
  if (scrollContainer && scrollTopBtn) {
    scrollContainer.addEventListener('scroll', () => {
      scrollTopBtn.classList.toggle('visible', scrollContainer.scrollTop > 360);
    }, { passive: true });
    scrollTopBtn.addEventListener('click', () => {
      scrollContainer.scrollTo({ top: 0, behavior: 'smooth' });
    });
  }
  const shortcutsCloseBtn = $('shortcutsCloseBtn');
  if (shortcutsCloseBtn) {
    shortcutsCloseBtn.addEventListener('click', () => toggleShortcutsModal(false));
  }
  if (shortcutsModal) {
    shortcutsModal.addEventListener('click', (e) => {
      if (e.target === shortcutsModal) toggleShortcutsModal(false);
    });
  }

  // Global power-user hotkeys: Alt+1..9 launch top windows, ? opens cheatsheet, Esc closes modals
  document.addEventListener('keydown', (e) => {
    const tag = (document.activeElement && document.activeElement.tagName || '').toLowerCase();
    const isTyping = tag === 'input' || tag === 'textarea' || tag === 'select' || (document.activeElement && document.activeElement.isContentEditable);

    if (e.key === 'Escape') {
      if (shortcutsModal && shortcutsModal.classList.contains('open')) {
        e.preventDefault();
        toggleShortcutsModal(false);
        return;
      }
      const tmM = $('tagManagerModal');
      if (tmM && tmM.classList.contains('open')) {
        e.preventDefault();
        closeTagManagerModal();
        return;
      }
      const wsM = $('workspaceSetModal');
      if (wsM && wsM.classList.contains('open')) {
        e.preventDefault();
        closeWorkspaceSetModal();
        return;
      }
      const dgM = $('domainGuardModal');
      if (dgM && dgM.classList.contains('open')) {
        e.preventDefault();
        closeDomainGuardModal();
        return;
      }
      if (store.openGuardAccId || store.openMenuAccId) {
        e.preventDefault();
        store.openGuardAccId = null;
        store.openMenuAccId = null;
        renderAccounts();
        return;
      }
      const cpD = $('cockpitDrawer');
      if (cpD && cpD.classList.contains('open')) {
        e.preventDefault();
        closeCockpitDrawer();
        return;
      }
      const pbD = $('playbooksDrawer');
      if (pbD && pbD.classList.contains('open')) {
        e.preventDefault();
        closePlaybooksDrawer();
        return;
      }
    }

    if (isTyping) return;

    if (e.key === '?' && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      toggleShortcutsModal();
      return;
    }

    if (e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey && /^[1-9]$/.test(e.key)) {
      const idx = Number(e.key) - 1;
      const targetId = Array.isArray(store.renderedAccountIds) ? store.renderedAccountIds[idx] : null;
      if (targetId) {
        e.preventDefault();
        launchAccount(targetId, 'normal');
      }
    }
  });

  // Register Ctrl/Cmd+K Palette handlers
  registerPaletteHandlers({
    launchAccount: (id) => launchAccount(id, 'normal'),
    launchWorkspaceSet: (id) => launchWorkspaceSet(id),
    launchBundle: (tag) => runBundleAction('launch', tag),
    openCockpit: openCockpitDrawer,
    openPlaybooks: openPlaybooksDrawer,
    openOfficialLogin: openOfficialLoginModal,
  });
  const paletteModal = $('quickPaletteModal');
  if (paletteModal) {
    paletteModal.addEventListener('click', (e) => {
      if (e.target === paletteModal) closePalette();
    });
  }
  const paletteInput = $('quickPaletteInput');
  if (paletteInput) {
    paletteInput.addEventListener('input', (e) => handlePaletteInput(e.target.value));
  }

  // Domain Guard Modal controls
  const dgCloseBtn = $('domainGuardCloseBtn');
  if (dgCloseBtn) dgCloseBtn.addEventListener('click', closeDomainGuardModal);
  const dgCancelBtn = $('domainGuardCancelBtn');
  if (dgCancelBtn) dgCancelBtn.addEventListener('click', closeDomainGuardModal);
  const dgClearBtn = $('domainGuardClearBtn');
  if (dgClearBtn) dgClearBtn.addEventListener('click', (e) => saveDomainGuard(true, e.currentTarget));
  const dgSaveBtn = $('domainGuardSaveBtn');
  if (dgSaveBtn) dgSaveBtn.addEventListener('click', (e) => saveDomainGuard(false, e.currentTarget));
  const dgModal = $('domainGuardModal');
  if (dgModal) {
    dgModal.addEventListener('click', (e) => {
      if (e.target === dgModal) closeDomainGuardModal();
    });
  }
  const dgInput = $('domainGuardInput');
  if (dgInput) {
    dgInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        saveDomainGuard(false, $('domainGuardSaveBtn'));
      }
    });
  }

  // Global Playbooks Drawer controls
  const pbCloseBtn = $('playbooksCloseBtn');
  if (pbCloseBtn) pbCloseBtn.addEventListener('click', closePlaybooksDrawer);
  const pbDrawer = $('playbooksDrawer');
  if (pbDrawer) {
    pbDrawer.addEventListener('click', (e) => {
      if (e.target === pbDrawer) closePlaybooksDrawer();
    });
  }
  const pbSearch = $('pbGlobalSearchInput');
  if (pbSearch) {
    pbSearch.addEventListener('input', (e) => setPlaybookSearchQuery(e.target.value));
  }
  const pbRefresh = $('pbGlobalRefreshBtn');
  if (pbRefresh) pbRefresh.addEventListener('click', (e) => refreshPlaybooksDrawer(e.currentTarget));
  const pbNew = $('pbGlobalNewBtn');
  if (pbNew) pbNew.addEventListener('click', openGlobalPlaybookNew);
  const pbEdCancel = $('pbEdCancelBtn');
  if (pbEdCancel) pbEdCancel.addEventListener('click', closeGlobalPlaybookEditor);
  const pbEdSave = $('pbEdSaveBtn');
  if (pbEdSave) pbEdSave.addEventListener('click', (e) => saveGlobalPlaybook(e.currentTarget));
  const pbGlobalList = $('pbGlobalList');
  if (pbGlobalList) {
    pbGlobalList.addEventListener('click', (e) => {
      const editBtn = e.target.closest('[data-pb-global-edit]');
      if (editBtn) {
        const [site, slug] = (editBtn.dataset.pbGlobalEdit || '').split('::');
        if (site && slug) openGlobalPlaybookEdit(site, slug);
        return;
      }
      const verBtn = e.target.closest('[data-pb-global-verify]');
      if (verBtn) {
        const [site, slug] = (verBtn.dataset.pbGlobalVerify || '').split('::');
        if (site && slug) verifyGlobalPlaybook(site, slug, verBtn);
        return;
      }
      const delBtn = e.target.closest('[data-pb-global-delete]');
      if (delBtn) {
        const [site, slug] = (delBtn.dataset.pbGlobalDelete || '').split('::');
        if (site && slug) deleteGlobalPlaybook(site, slug, delBtn.dataset.pbName || '');
      }
    });
  }

  // AI Cockpit Drawer controls
  const cockpitCloseBtn = $('cockpitCloseBtn');
  if (cockpitCloseBtn) cockpitCloseBtn.addEventListener('click', closeCockpitDrawer);
  const cockpitDrawer = $('cockpitDrawer');
  if (cockpitDrawer) {
    cockpitDrawer.addEventListener('click', (e) => {
      if (e.target === cockpitDrawer) closeCockpitDrawer();
    });
  }
  const cockpitFilter = $('cockpitAccountFilter');
  if (cockpitFilter) {
    cockpitFilter.addEventListener('change', (e) => setCockpitAccountFilter(e.target.value));
  }
  const cockpitToolFilter = $('cockpitToolFilter');
  if (cockpitToolFilter) {
    cockpitToolFilter.addEventListener('change', (e) => setCockpitToolFilter(e.target.value));
  }
  const cockpitStatusFilter = $('cockpitStatusFilter');
  if (cockpitStatusFilter) {
    cockpitStatusFilter.addEventListener('change', (e) => setCockpitStatusFilter(e.target.value));
  }
  const cockpitQueryInput = $('cockpitQueryInput');
  if (cockpitQueryInput) {
    let cqTimer = null;
    cockpitQueryInput.addEventListener('input', (e) => {
      const val = e.target.value;
      clearTimeout(cqTimer);
      cqTimer = setTimeout(() => setCockpitQuery(val), 220);
    });
  }
  const cockpitCopySummaryBtn = $('cockpitCopySummaryBtn');
  if (cockpitCopySummaryBtn) {
    cockpitCopySummaryBtn.addEventListener('click', copyCockpitAuditSummary);
  }
  const cockpitCopyMcpBtn = $('cockpitCopyMcpBtn');
  if (cockpitCopyMcpBtn) {
    cockpitCopyMcpBtn.addEventListener('click', copyCockpitMcpConfig);
  }
  const cockpitExportCsvBtn = $('cockpitExportCsvBtn');
  if (cockpitExportCsvBtn) {
    cockpitExportCsvBtn.addEventListener('click', () => exportCockpitAudit('csv'));
  }
  const cockpitExportJsonBtn = $('cockpitExportJsonBtn');
  if (cockpitExportJsonBtn) {
    cockpitExportJsonBtn.addEventListener('click', () => exportCockpitAudit('json'));
  }
  const cockpitTimeRangeGroup = $('cockpitTimeRangeGroup');
  if (cockpitTimeRangeGroup) {
    cockpitTimeRangeGroup.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-since-hours]');
      if (btn) setCockpitSinceHours(btn.dataset.sinceHours || '');
    });
  }
  const cockpitRefreshBtn = $('cockpitRefreshBtn');
  if (cockpitRefreshBtn) {
    cockpitRefreshBtn.addEventListener('click', (e) => refreshCockpitFeed(e.currentTarget));
  }
  const cockpitClearBtn = $('cockpitClearBtn');
  if (cockpitClearBtn) {
    cockpitClearBtn.addEventListener('click', (e) => clearCockpitFeed(e.currentTarget));
  }
  const cockpitPauseAllBtn = $('cockpitPauseAllBtn');
  if (cockpitPauseAllBtn) {
    cockpitPauseAllBtn.addEventListener('click', (e) => pauseAllAiGuards(e.currentTarget));
  }
  const cockpitResumeAllBtn = $('cockpitResumeAllBtn');
  if (cockpitResumeAllBtn) {
    cockpitResumeAllBtn.addEventListener('click', (e) => resumeAllAiGuards(e.currentTarget));
  }
  const exportInventoryMdBtn = $('exportInventoryMdBtn');
  if (exportInventoryMdBtn) {
    exportInventoryMdBtn.addEventListener('click', () => exportRedactedInventory('markdown'));
  }
  const exportInventoryJsonBtn = $('exportInventoryJsonBtn');
  if (exportInventoryJsonBtn) {
    exportInventoryJsonBtn.addEventListener('click', () => exportRedactedInventory('json'));
  }
  const importInventoryJsonBtn = $('importInventoryJsonBtn');
  const importInventoryFile = $('importInventoryFile');
  if (importInventoryJsonBtn && importInventoryFile) {
    importInventoryJsonBtn.addEventListener('click', () => {
      importInventoryFile.value = '';
      importInventoryFile.click();
    });
    importInventoryFile.addEventListener('change', (e) => {
      const f = e.target.files && e.target.files[0];
      if (f) importRedactedInventoryFile(f);
    });
  }
  const workspaceSetsBar = $('workspaceSetsBar');
  if (workspaceSetsBar) {
    workspaceSetsBar.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-ws-action]');
      if (!btn) return;
      const act = btn.dataset.wsAction;
      const wsId = btn.dataset.wsId || '';
      if (act === 'new') return openWorkspaceSetModal();
      if (act === 'launch') return launchWorkspaceSet(wsId, btn);
      if (act === 'stop') return stopWorkspaceSet(wsId, btn);
      if (act === 'delete') return deleteWorkspaceSet(wsId, btn.dataset.wsName || '');
    });
  }
  const wsModal = $('workspaceSetModal');
  if (wsModal) {
    wsModal.addEventListener('click', (e) => {
      if (e.target === wsModal) closeWorkspaceSetModal();
    });
  }
  if ($('wsCloseBtn')) $('wsCloseBtn').addEventListener('click', closeWorkspaceSetModal);
  if ($('wsCancelBtn')) $('wsCancelBtn').addEventListener('click', closeWorkspaceSetModal);
  if ($('wsSaveBtn')) $('wsSaveBtn').addEventListener('click', (e) => saveWorkspaceSet(e.currentTarget));
  if ($('doctorRefreshBtn')) $('doctorRefreshBtn').addEventListener('click', (e) => runDoctorCheck(e.currentTarget));
  if ($('doctorCopyBtn')) $('doctorCopyBtn').addEventListener('click', copyDoctorSummary);

  const tagManagerModal = $('tagManagerModal');
  if (tagManagerModal) {
    tagManagerModal.addEventListener('click', (e) => {
      if (e.target === tagManagerModal) closeTagManagerModal();
    });
  }
  if ($('tagManagerCloseBtn')) $('tagManagerCloseBtn').addEventListener('click', closeTagManagerModal);
  const tagManagerList = $('tagManagerList');
  if (tagManagerList) {
    tagManagerList.addEventListener('click', (e) => {
      const renBtn = e.target.closest('[data-tm-rename]');
      if (renBtn) return renameTagGlobal(renBtn.dataset.tmRename || '');
      const delBtn = e.target.closest('[data-tm-delete]');
      if (delBtn) return deleteTagGlobal(delBtn.dataset.tmDelete || '');
    });
  }
  const cockpitAutoRefreshChk = $('cockpitAutoRefreshChk');
  if (cockpitAutoRefreshChk) {
    cockpitAutoRefreshChk.addEventListener('change', (e) => setCockpitAutoRefresh(e.target.checked));
  }
  const pbTemplateChips = $('pbTemplateChips');
  if (pbTemplateChips) {
    pbTemplateChips.addEventListener('click', (e) => {
      const tplBtn = e.target.closest('[data-pb-apply-tpl]');
      if (tplBtn) {
        applyPlaybookTemplate(Number(tplBtn.dataset.pbApplyTpl));
      }
    });
  }
  const accAddQuickUrlBtn = $('accAddQuickUrlBtn');
  if (accAddQuickUrlBtn) {
    accAddQuickUrlBtn.addEventListener('click', addQuickUrlRow);
  }
  const accQuickUrlsList = $('accQuickUrlsList');
  if (accQuickUrlsList) {
    accQuickUrlsList.addEventListener('click', (e) => {
      const rmBtn = e.target.closest('[data-qurl-remove]');
      if (rmBtn) {
        removeQuickUrlRow(Number(rmBtn.dataset.qurlRemove));
      }
    });
  }
  const ppAddBtn = $('ppAddBtn');
  if (ppAddBtn) {
    ppAddBtn.addEventListener('click', (e) => createProxyProfile(e.currentTarget));
  }
  const ppRefreshBtn = $('ppRefreshBtn');
  if (ppRefreshBtn) {
    ppRefreshBtn.addEventListener('click', (e) => loadProxyProfiles(e.currentTarget));
  }
  const proxyProfilesList = $('proxyProfilesList');
  if (proxyProfilesList) {
    proxyProfilesList.addEventListener('click', (e) => {
      const testBtn = e.target.closest('[data-pp-test]');
      if (testBtn) return testProxyProfile(testBtn.dataset.ppTest, testBtn);
      const delBtn = e.target.closest('[data-pp-delete]');
      if (delBtn) return deleteProxyProfile(delBtn.dataset.ppDelete, delBtn.dataset.ppName || '');
    });
  }
  const cockpitLeaseSection = $('cockpitLeaseSection');
  if (cockpitLeaseSection) {
    cockpitLeaseSection.addEventListener('click', (e) => {
      const relBtn = e.target.closest('[data-cockpit-release-lease]');
      if (relBtn) {
        return forceReleaseCockpitLease(relBtn.dataset.cockpitReleaseLease, relBtn);
      }
    });
  }
  const cockpitHitlSection = $('cockpitHitlSection');
  if (cockpitHitlSection) {
    cockpitHitlSection.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-hitl-decide]');
      if (btn) {
        return decideHitlApproval(btn.dataset.hitlDecide, btn.dataset.decision, btn);
      }
    });
  }
  const hitlRuleAddBtn = $('hitlRuleAddBtn');
  if (hitlRuleAddBtn) {
    hitlRuleAddBtn.addEventListener('click', (e) => createHitlRule(e.currentTarget));
  }
  const cockpitHitlRulesList = $('cockpitHitlRulesList');
  if (cockpitHitlRulesList) {
    cockpitHitlRulesList.addEventListener('click', (e) => {
      const toggleBtn = e.target.closest('[data-hitl-rule-toggle]');
      if (toggleBtn) return toggleHitlRule(toggleBtn.dataset.hitlRuleToggle, toggleBtn);
      const delBtn = e.target.closest('[data-hitl-rule-delete]');
      if (delBtn) return deleteHitlRule(delBtn.dataset.hitlRuleDelete, delBtn.dataset.ruleName || '');
    });
  }

  // Search & filter bar (+ Workspace Bundles actions)
  $('accountSearchInput').addEventListener('input', (e) => {
    store.searchQuery = e.target.value;
    renderAccounts();
  });
  $('accountFilterBar').addEventListener('click', (e) => {
    const barActionBtn = e.target.closest('[data-bar-action]');
    if (barActionBtn) {
      const act = barActionBtn.dataset.barAction;
      if (act === 'toggle-multiselect') {
        store.multiSelectMode = !store.multiSelectMode;
        if (!store.multiSelectMode) store.selectedAccountIds.clear();
        store.lastFilterBarHtml = null;
        store.lastAccountsHtml = null;
        renderAccounts();
        return;
      }
      if (act === 'batch-health-check') {
        return runBatchHealthCheck(barActionBtn);
      }
      if (act === 'launch-recent') {
        return launchRecentAccounts(barActionBtn);
      }
      if (act === 'manage-tags') {
        return openTagManagerModal();
      }
    }
    const viewBtn = e.target.closest('[data-view-mode]');
    if (viewBtn) {
      const mode = viewBtn.dataset.viewMode === 'list' ? 'list' : 'card';
      store.accountsViewMode = mode;
      try {
        localStorage.setItem('handoff_accounts_view', mode);
      } catch {}
      store.lastFilterBarHtml = null;
      store.lastAccountsHtml = null;
      renderAccounts();
      return;
    }
    const bundleBtn = e.target.closest('[data-bundle-action]');
    if (bundleBtn) {
      return runBundleAction(bundleBtn.dataset.bundleAction, bundleBtn.dataset.tag || '', bundleBtn);
    }
    const chip = e.target.closest('[data-filter]');
    if (!chip) return;
    store.activeFilter = chip.dataset.filter || 'all';
    try {
      localStorage.setItem('handoff_accounts_filter', store.activeFilter);
    } catch {}
    renderAccounts();
  });
  $('accountFilterBar').addEventListener('change', (e) => {
    const sel = e.target.closest('[data-sort-select]');
    if (!sel) return;
    store.accountsSortBy = sel.value || 'pinned';
    try {
      localStorage.setItem('handoff_accounts_sort', store.accountsSortBy);
    } catch {}
    store.lastAccountsHtml = null;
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
      store.openGuardAccId = null;
      store.openMenuAccId = store.openMenuAccId === id ? null : id;
      renderAccounts();
      return;
    }
    if (action === 'toggle-guard-popover') {
      e.stopPropagation();
      store.openMenuAccId = null;
      store.openGuardAccId = store.openGuardAccId === id ? null : id;
      renderAccounts();
      return;
    }

    if (store.openMenuAccId || store.openGuardAccId) {
      store.openMenuAccId = null;
      store.openGuardAccId = null;
      renderAccounts();
    }

    if (action === 'official-login') return openOfficialLoginModal();
    if (action === 'manual-add') return openAccountDrawer(null);
    if (action === 'resume-global-ai') return resumeAllAiGuards(btn);
    if (action === 'goto-restore') {
      switchView('settings');
      const tabBtn = document.querySelector('[data-settings-tab="backup"]');
      if (tabBtn) tabBtn.click();
      const el = $('vaultPass');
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
    if (action === 'toggle-select') {
      if (store.selectedAccountIds.has(id)) {
        store.selectedAccountIds.delete(id);
      } else {
        store.selectedAccountIds.add(id);
      }
      store.lastAccountsHtml = null;
      renderAccounts();
      return;
    }
    if (action === 'clear-select') {
      store.selectedAccountIds.clear();
      store.lastAccountsHtml = null;
      renderAccounts();
      return;
    }
    if (action === 'batch-op') {
      return runBatchAccountsAction(btn.dataset.batchOp || '', btn);
    }
    if (action === 'start-edit-note') {
      store.editingNoteAccId = id;
      store.lastAccountsHtml = null;
      renderAccounts();
      const inp = document.querySelector(`[data-inline-note-id="${id}"]`);
      if (inp) {
        inp.focus();
        inp.select();
      }
      return;
    }
    if (action === 'toggle-pin') return togglePinAccount(id);
    if (action === 'toggle-ai-readonly') return toggleAiGuard(id, 'ai_readonly', btn.dataset.current === '1', btn);
    if (action === 'toggle-ai-paused') return toggleAiGuard(id, 'ai_paused', btn.dataset.current === '1', btn);
    if (action === 'apply-guard-preset') return applyAiGuardPreset(id, btn.dataset.preset || '', btn);
    if (action === 'edit-domains') return openDomainGuardModal(id);
    if (action === 'release-ai-lease') return releaseAiLease(id, btn);
    if (action === 'check-health') return checkAccountHealth(id, btn);
    if (action === 'test-proxy-speed') return testAccountProxyLatency(id, btn);
    if (action === 'launch') return launchAccount(id, btn.dataset.mode || 'normal', btn);
    if (action === 'launch-url') return launchAccount(id, 'normal', btn, btn.dataset.url || '');
    if (action === 'reauth') return reauthAccount(id, btn);
    if (action === 'stop') return stopAccount(id, btn);
    if (action === 'copy-ai-prompt') {
      const lbl = btn.dataset.label || id || '该账号';
      return copyPlainText(
        `请使用 Handoff 的「${lbl}」独立窗口帮我...`,
        '已复制，直接粘贴给 Claude Code / Cursor / Antigravity 即可',
      );
    }
    if (action === 'copy-cdp-url') {
      const port = btn.dataset.port || '';
      if (!port) return;
      return copyPlainText(
        `http://127.0.0.1:${port}`,
        '已复制本地 CDP 调试地址，可直接接入 Playwright / Browser-Use',
      );
    }
    if (action === 'open-cdp') return openCdpModal(id);
    if (action === 'copy-secret') return copyAccountSecret(id, btn.dataset.field, { fromCard: true });
    if (action === 'add-cred') {
      const focusField = btn.dataset.field === 'totp' ? 'accTotp' : 'accPass';
      return withFreshAccount(id, (acc) => openAccountDrawer(acc, { tab: 'creds', focusField }));
    }
    if (action === 'copy-email') return copyPlainText(btn.dataset.email, t('toast.copied_email'));
    if (action === 'shortcut') return createShortcut(id);
    if (action === 'duplicate-account') return duplicateAccount(id);
    if (action === 'clear-cache') return clearCache(id);
    if (action === 'delete') return deleteAccount(id, btn.dataset.label || '');
    if (action === 'open-edit') {
      return withFreshAccount(id, (acc) => openAccountDrawer(acc));
    }
    if (action === 'open-proxy-edit') {
      return withFreshAccount(id, (acc) => openAccountDrawer(acc, { tab: 'window' }));
    }
    if (action === 'open-playbooks') {
      return withFreshAccount(id, (acc) => openAccountDrawer(acc, { expandPlaybooks: true }));
    }
  });

  // Inline note save on Enter/Blur, cancel on Escape
  $('accountsContainer').addEventListener('keydown', (e) => {
    const inp = e.target.closest('.card-note-inline-input');
    if (!inp) return;
    if (e.key === 'Enter') {
      e.preventDefault();
      inp.blur();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      store.editingNoteAccId = null;
      store.lastAccountsHtml = null;
      renderAccounts();
    }
  });
  $('accountsContainer').addEventListener('focusout', (e) => {
    const inp = e.target.closest('.card-note-inline-input');
    if (!inp) return;
    const id = inp.dataset.inlineNoteId;
    if (id && store.editingNoteAccId === id) {
      saveInlineAccountNote(id, inp.value);
    }
  });

  // Close overflow menu & guard popover on outside click
  document.addEventListener('click', (e) => {
    let changed = false;
    if (store.openMenuAccId && !e.target.closest('.menu-anchor')) {
      store.openMenuAccId = null;
      changed = true;
    }
    if (store.openGuardAccId && !e.target.closest('.guard-anchor')) {
      store.openGuardAccId = null;
      changed = true;
    }
    if (changed) renderAccounts();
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
  document.querySelectorAll('[data-proxy-mode]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const mode = btn.dataset.proxyMode;
      setDrawerProxyMode(mode, { focusInput: mode === 'custom' });
    });
  });
  const accProxyInput = $('accProxy');
  if (accProxyInput) {
    accProxyInput.addEventListener('input', () => {
      clearDrawerProxyTestResult();
      refreshDrawerProxyHint();
    });
  }
  const drawerTestProxyBtn = $('drawerTestProxyBtn');
  if (drawerTestProxyBtn) {
    drawerTestProxyBtn.addEventListener('click', (e) => testDrawerProxy(e.currentTarget));
  }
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
  const cdpRestartForCdpBtn = $('cdpRestartForCdpBtn');
  if (cdpRestartForCdpBtn) {
    cdpRestartForCdpBtn.addEventListener('click', () => {
      if (store.cdpAccountId) openCdpModal(store.cdpAccountId, { restartForCdp: true });
    });
  }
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
  $('copyAgentMcpBtn').addEventListener('click', (e) => {
    const txt = (store.unifiedMcpData && store.unifiedMcpData[store.unifiedMcpTab]) || '';
    if (txt) copyPlainText(txt, t('toast.copied_unified'), e.currentTarget);
  });
  const copyPromptPrimaryBtn = $('copyAgentPromptPrimaryBtn');
  if (copyPromptPrimaryBtn) {
    copyPromptPrimaryBtn.addEventListener('click', (e) => {
      const txt = (store.unifiedMcpData && store.unifiedMcpData.ai_prompt) || '';
      if (txt) copyPlainText(txt, t('toast.copied_unified'), e.currentTarget);
    });
  }
  $('copyTryPromptBtn').addEventListener('click', (e) => {
    copyPlainText(getTryPromptText(), t('toast.copied_clip'), e.currentTarget);
  });
  $('agentMarkDoneBtn').addEventListener('click', () => {
    writeAgentSetup({ done: true, tool: store.unifiedMcpTab || 'antigravity_json', at: Date.now() });
    renderAgentSetupState();
    $('view-agent').scrollIntoView({ block: 'start' });
  });
  $('agentChangeToolBtn').addEventListener('click', reopenAgentGuide);
  $('agentReplayGuideBtn').addEventListener('click', reopenAgentGuide);
  $('agentActiveCdpList').addEventListener('click', (e) => {
    const copyBtn = e.target.closest('[data-agent-copy-http]');
    if (copyBtn) return copyPlainText(copyBtn.dataset.agentCopyHttp, t('toast.copied_http'), copyBtn);
    const openBtn = e.target.closest('[data-agent-open-cdp]');
    if (openBtn) return openCdpModal(openBtn.dataset.agentOpenCdp);
    const stopBtn = e.target.closest('[data-agent-stop]');
    if (stopBtn) return stopAccount(stopBtn.dataset.agentStop, stopBtn);
  });

  // Network / Proxy controls inside Settings
  $('sidebarProbeBtn').addEventListener('click', probeExitIp);
  $('flclashProbeBtn').addEventListener('click', probeExitIp);
  $('saveFlclashBtn').addEventListener('click', saveFlclashSettings);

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
  const pickSyncFolderBtn = $('pickSyncFolderBtn');
  if (pickSyncFolderBtn) pickSyncFolderBtn.addEventListener('click', (e) => pickSyncFolder(e.currentTarget));
  const saveSyncBtn = $('saveSyncBtn');
  if (saveSyncBtn) saveSyncBtn.addEventListener('click', (e) => saveSyncConfig(e.currentTarget));
  const pushSyncBtn = $('pushSyncBtn');
  if (pushSyncBtn) pushSyncBtn.addEventListener('click', (e) => pushCloudSync(e.currentTarget));
  const pullSyncBtn = $('pullSyncBtn');
  if (pullSyncBtn) pullSyncBtn.addEventListener('click', (e) => pullCloudSync(e.currentTarget));
  const syncAutoSwitch = $('syncAutoSwitch');
  if (syncAutoSwitch) {
    syncAutoSwitch.addEventListener('click', () => {
      store.syncAutoLocal = !store.syncAutoLocal;
      store.syncAutoDirty = true;
      syncAutoSwitch.classList.toggle('on', store.syncAutoLocal);
      syncAutoSwitch.setAttribute('aria-checked', String(store.syncAutoLocal));
    });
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
      store.activeFilter = store.activeFilter === 'running' ? 'all' : 'running';
      try {
        localStorage.setItem('handoff_accounts_filter', store.activeFilter);
      } catch {}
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

  // Keyboard Ctrl/Cmd + K & Escape
  document.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if (isPaletteOpen()) closePalette();
      else openPalette();
      return;
    }
    if (handlePaletteKeydown(e)) return;
    if (e.key !== 'Escape') return;
    if (isQuickPanelOpen()) {
      closeQuickPanel();
      $('quickSettingsBtn').focus();
    } else if (store.openMenuAccId) {
      store.openMenuAccId = null;
      renderAccounts();
    } else if ($('domainGuardModal') && $('domainGuardModal').classList.contains('open')) {
      closeDomainGuardModal();
    } else if ($('playbooksDrawer') && $('playbooksDrawer').classList.contains('open')) {
      closePlaybooksDrawer();
    } else if ($('cockpitDrawer') && $('cockpitDrawer').classList.contains('open')) {
      closeCockpitDrawer();
    } else if ($('accountDrawer').classList.contains('open')) {
      closeDrawer();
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
