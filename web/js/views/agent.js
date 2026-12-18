/* ==========================================================================
   Agent Bridge View — Unified MCP Setup, Skill Install & Active CDP Sessions
   ========================================================================== */

import { api } from '../core/api.js';
import { store, refreshState } from '../core/state.js';
import { $, t, esc, codeLabel, toast, withButtonBusy } from '../core/utils.js';

export const UNIFIED_TAB_FILES = {
  claude_code: '@terminal',
  cursor_json: 'mcp.json',
  antigravity_json: 'mcp_config.json',
  codex_toml: 'config.toml',
  opencode_json: 'opencode.json',
  gemini_cli_json: 'settings.json',
  vscode_json: 'mcp.json',
  trae_json: 'mcp.json',
  cline_json: 'cline_mcp_settings.json',
  generic_json: 'JSON',
};

export const UNIFIED_TOOL_NAMES = {
  claude_code: 'Claude Code',
  cursor_json: 'Cursor',
  antigravity_json: 'Antigravity',
  codex_toml: 'Codex',
  opencode_json: 'OpenCode',
  gemini_cli_json: 'Gemini CLI',
  vscode_json: 'VS Code',
  trae_json: 'Trae',
  cline_json: 'Cline / Roo',
};

export const AGENT_SETUP_KEY = 'handoff_agent_setup_v1';

export function renderUnifiedMcpCapabilities(tools) {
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

export function renderUnifiedMcpTab(tab) {
  store.unifiedMcpTab = tab;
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
  $('agentMcpPre').textContent = (store.unifiedMcpData && store.unifiedMcpData[tab]) || t('agent.mcp_empty_snippet');
  const installBtn = $('installAgentMcpBtn');
  if (installBtn) {
    const supported = (store.unifiedMcpData && store.unifiedMcpData.auto_install_clients) || [];
    installBtn.style.display = supported.includes(tab) ? '' : 'none';
  }
}

export async function installUnifiedMcpToClient(btn) {
  const client = store.unifiedMcpTab || '';
  if (!client) return;
  await withButtonBusy(btn, '接入中...', async () => {
    const res = await api('/api/mcp/install', {
      method: 'POST',
      body: JSON.stringify({ client, include_skill: true }),
    });
    toast(res.message || 'MCP 与 Skill 已接入', 'success');
  });
}

export async function installSkillToLocalDirs(btn) {
  await withButtonBusy(btn, '安装中...', async () => {
    const res = await api('/api/skill/install', {
      method: 'POST',
      body: '{}',
    });
    toast(res.message || 'Skill 已安装到本机目录');
  });
}

export function renderSkillTab(tab) {
  store.skillTab = tab;
  document.querySelectorAll('[data-skill-tab]').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.skillTab === tab);
  });
  const skill = (store.unifiedMcpData && store.unifiedMcpData.skill) || {};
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

export function readAgentSetup() {
  try {
    const raw = localStorage.getItem(AGENT_SETUP_KEY);
    const data = raw ? JSON.parse(raw) : null;
    return data && typeof data === 'object' ? data : {};
  } catch {
    return {};
  }
}

export function writeAgentSetup(data) {
  try {
    localStorage.setItem(AGENT_SETUP_KEY, JSON.stringify(data || {}));
  } catch {}
}

export function unifiedToolName(tab) {
  return UNIFIED_TOOL_NAMES[tab] || t('agent.tab_generic');
}

export function renderAgentRuntimeBanner() {
  const bar = $('agentRuntimeBar');
  const textEl = $('agentRuntimeText');
  const warmupBtn = $('agentWarmupBtn');
  const nodeLink = $('agentNodeDownloadLink');
  if (!bar || !textEl) return;
  const rt = store.state.mcp_runtime || {};
  if (!rt.mode || rt.mode === 'ready') {
    bar.style.display = 'none';
    return;
  }
  bar.style.display = 'flex';
  if (rt.mode === 'no_node') {
    bar.className = 'cdp-banner warn';
    textEl.innerHTML = '<strong>仅管理模式（缺少网页驱动）</strong>：未检测到 Node.js，AI 目前只能管理账号与验证码，无法点击/读取网页。安装 Node.js 后点击预热即可启用全部 <code>browser_*</code> 工具。';
    if (warmupBtn) warmupBtn.style.display = 'none';
    if (nodeLink) nodeLink.style.display = '';
  } else {
    bar.className = 'cdp-banner warn';
    textEl.innerHTML = '<strong>网页驱动尚未预热</strong>：已检测到 Node.js，建议先点击右侧按钮一键预热 <code>@playwright/mcp</code> 缓存，避免 AI 首次调用网页操作时等待下载。';
    if (warmupBtn) warmupBtn.style.display = '';
    if (nodeLink) nodeLink.style.display = 'none';
  }
}

export async function runPlaywrightWarmup(btn) {
  await withButtonBusy(btn, '预热中...', async () => {
    const res = await api('/api/mcp/warmup', { method: 'POST', body: '{}' });
    toast(res.message || '网页驱动预热完成');
    await refreshState();
    renderAgentRuntimeBanner();
  });
}

export function renderAgentSetupState() {
  renderAgentRuntimeBanner();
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

export function reopenAgentGuide() {
  const setup = readAgentSetup();
  writeAgentSetup({ ...setup, done: false });
  renderAgentSetupState();
  if (setup.tool && store.unifiedMcpData) renderUnifiedMcpTab(setup.tool);
  if (!store.unifiedMcpData) loadUnifiedMcp();
}

export function getTryPromptText() {
  const first = (store.state.accounts || [])[0];
  return first && first.label
    ? t('agent.try_prompt', { label: first.label })
    : t('agent.try_prompt_empty');
}

export function renderTryPrompt() {
  const el = $('agentTryPrompt');
  if (el) el.textContent = getTryPromptText();
}

export async function loadUnifiedMcp() {
  $('agentMcpLoading').style.display = 'flex';
  $('agentMcpError').style.display = 'none';
  $('agentMcpReady').style.display = 'none';
  try {
    const data = await api('/api/mcp/unified');
    store.unifiedMcpData = data;
    const savedTool = readAgentSetup().tool;
    if (savedTool && Object.prototype.hasOwnProperty.call(UNIFIED_TAB_FILES, savedTool) && store.unifiedMcpTab === 'claude_code') {
      store.unifiedMcpTab = savedTool;
    }
    renderUnifiedMcpCapabilities(data.tools || []);
    renderUnifiedMcpTab(store.unifiedMcpTab || 'claude_code');
    renderSkillTab(store.skillTab || 'local');
    $('agentMcpLoading').style.display = 'none';
    $('agentMcpReady').style.display = 'block';
  } catch (e) {
    $('agentMcpLoading').style.display = 'none';
    $('agentMcpError').style.display = 'block';
    $('agentMcpErrorText').textContent = t('agent.mcp_load_fail', { msg: e.message });
  }
}

export function renderAgentActiveCdp() {
  const wrap = $('agentActiveCdpList');
  if (!wrap) return;
  const active = (store.state.accounts || []).filter((a) => Boolean(a.cdp_port));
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
