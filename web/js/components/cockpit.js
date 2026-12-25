/* ==========================================================================
   AI Cockpit Drawer — Live MCP Audit Feed & Per-Window Guardrail Overview
   ========================================================================== */

import { api } from '../core/api.js';
import { store, refreshState } from '../core/state.js';
import { $, esc, toast, withButtonBusy } from '../core/utils.js';

let cockpitAccountFilter = '';
let cockpitToolFilter = '';
let cockpitStatusFilter = '';
let cockpitQuery = '';
let cockpitSinceHours = '';
let cockpitLoading = false;
let cockpitAutoRefreshTimer = null;
let latestCockpitEvents = [];

function buildCockpitFilterParams(extra = {}) {
  const qs = new URLSearchParams(extra);
  if (cockpitAccountFilter) qs.set('account_id', cockpitAccountFilter);
  if (cockpitToolFilter) qs.set('tool', cockpitToolFilter);
  if (cockpitStatusFilter) qs.set('status', cockpitStatusFilter);
  if (cockpitQuery.trim()) qs.set('q', cockpitQuery.trim());
  if (cockpitSinceHours) qs.set('since_hours', cockpitSinceHours);
  return qs;
}

function updateCockpitStats(leases, events) {
  const now = new Date();
  const startOfTodayMs = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const list = Array.isArray(events) ? events : [];
  const todayCount = list.filter((ev) => {
    const n = Number(ev.ts);
    if (!Number.isFinite(n) || n <= 0) return false;
    const ms = n > 1e12 ? n : n * 1000;
    return ms >= startOfTodayMs;
  }).length;
  const blockedCount = list.filter((ev) => String(ev.status || '').startsWith('blocked_')).length;

  const leaseEl = $('cockpitStatLeases');
  const todayEl = $('cockpitStatToday');
  const blockedEl = $('cockpitStatBlocked');
  if (leaseEl) leaseEl.textContent = String(Array.isArray(leases) ? leases.length : 0);
  if (todayEl) todayEl.textContent = String(todayCount);
  if (blockedEl) blockedEl.textContent = String(blockedCount);
}

export function setCockpitAutoRefresh(enabled) {
  if (cockpitAutoRefreshTimer) {
    clearInterval(cockpitAutoRefreshTimer);
    cockpitAutoRefreshTimer = null;
  }
  const chk = $('cockpitAutoRefreshChk');
  if (chk) chk.checked = Boolean(enabled);
  if (enabled) {
    cockpitAutoRefreshTimer = setInterval(() => {
      const drawer = $('cockpitDrawer');
      if (drawer && drawer.classList.contains('open')) {
        refreshCockpitFeed();
      } else {
        setCockpitAutoRefresh(false);
      }
    }, 5000);
  }
}

function formatEventTime(ts) {
  const n = Number(ts);
  if (!Number.isFinite(n) || n <= 0) return '--:--:--';
  const d = new Date(n > 1e12 ? n : n * 1000);
  if (Number.isNaN(d.getTime())) return '--:--:--';
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  const ss = String(d.getSeconds()).padStart(2, '0');
  return `${hh}:${mm}:${ss}`;
}

function statusMeta(status) {
  switch (status) {
    case 'ok':
      return { label: '已放行', cls: 'is-ok' };
    case 'blocked_readonly':
      return { label: '只读已拦截', cls: 'is-warn' };
    case 'blocked_paused':
      return { label: '暂停已拦截', cls: 'is-danger' };
    case 'blocked_lease':
      return { label: '并发占用已拦截', cls: 'is-warn' };
    case 'blocked_domain':
      return { label: '域名白名单已拦截', cls: 'is-danger' };
    case 'error':
      return { label: '失败', cls: 'is-danger' };
    default:
      return { label: status || '未知', cls: '' };
  }
}

function renderAccountFilterOptions() {
  const sel = $('cockpitAccountFilter');
  if (!sel) return;
  const accounts = store.state.accounts || [];
  const opts = ['<option value="">全部独立窗口</option>'];
  for (const a of accounts) {
    const selected = a.id === cockpitAccountFilter ? ' selected' : '';
    opts.push(`<option value="${esc(a.id)}"${selected}>${esc(a.label || a.email || a.id)}</option>`);
  }
  sel.innerHTML = opts.join('');
}

function renderAuditEvents(events) {
  const listEl = $('cockpitEventList');
  if (!listEl) return;

  if (!Array.isArray(events) || events.length === 0) {
    listEl.innerHTML = `
      <div class="cockpit-empty">
        <div class="cockpit-empty-title">暂无 AI 操作记录</div>
        <div class="cockpit-empty-desc">当 Claude Code、Cursor 等工具通过 MCP 操控独立窗口时，每次放行或护栏拦截都会实时记录在这里（输入密码与表单明文已自动脱敏）。</div>
      </div>`;
    return;
  }

  listEl.innerHTML = events
    .map((ev) => {
      const st = statusMeta(ev.status);
      const dur = Number(ev.duration_ms) > 0 ? `${Math.round(Number(ev.duration_ms))} ms` : '';
      const label = ev.account_label || ev.account_id || '独立窗口';
      const detail = (ev.detail || '').trim();
      return `
        <div class="cockpit-event">
          <div class="cockpit-event-top">
            <span class="cockpit-event-time">${esc(formatEventTime(ev.ts))}</span>
            <span class="cockpit-event-acc">${esc(label)}</span>
            <span class="cockpit-status-badge ${st.cls}">${esc(st.label)}</span>
            ${dur ? `<span class="cockpit-event-dur">${esc(dur)}</span>` : ''}
          </div>
          <div class="cockpit-event-body">
            <code class="cockpit-tool-name">${esc(ev.tool_name || '')}</code>
            ${detail ? `<span class="cockpit-event-detail" title="${esc(detail)}">${esc(detail)}</span>` : ''}
          </div>
        </div>`;
    })
    .join('');
}

function renderActiveLeases(leases) {
  const wrap = $('cockpitLeaseSection');
  if (!wrap) return;
  if (!Array.isArray(leases) || leases.length === 0) {
    wrap.style.display = 'none';
    wrap.innerHTML = '';
    return;
  }
  const accountsById = new Map((store.state.accounts || []).map((a) => [a.id, a]));
  wrap.style.display = 'block';
  wrap.innerHTML = `
    <div class="cockpit-lease-header">
      <span class="lease-pulse-dot"></span>
      <span>当前活跃占用 (${leases.length})</span>
    </div>
    <div class="cockpit-lease-list">
      ${leases
        .map((lease) => {
          const acc = accountsById.get(lease.account_id);
          const accName = (acc && acc.label) || lease.account_id || '独立窗口';
          const holder = lease.holder_label || lease.holder_id || 'AI 会话';
          const tool = lease.tool_name || '';
          return `
            <div class="cockpit-lease-item">
              <div class="cockpit-lease-meta">
                <strong>${esc(accName)}</strong>
                <span>${esc(holder)}${tool ? ` · ${esc(tool)}` : ''}</span>
              </div>
              <button class="btn btn-sm" type="button" data-cockpit-release-lease="${esc(lease.account_id)}">强制释放</button>
            </div>`;
        })
        .join('')}
    </div>`;
}

export async function refreshCockpitFeed(btn = null) {
  if (cockpitLoading) return;
  cockpitLoading = true;
  const run = async () => {
    try {
      const qs = buildCockpitFilterParams({ limit: '50' });
      const [feedRes, leaseRes] = await Promise.all([
        api(`/api/audit-feed?${qs.toString()}`),
        api('/api/ai-leases').catch(() => ({ leases: [] })),
      ]);
      const leases = leaseRes.leases || [];
      const events = feedRes.events || [];
      latestCockpitEvents = events;
      updateCockpitStats(leases, events);
      renderActiveLeases(leases);
      renderAuditEvents(events);
      const countEl = $('cockpitTotalBadge');
      if (countEl) countEl.textContent = `${Number(feedRes.total || events.length)} 条`;
    } catch (e) {
      toast(`读取 AI 操作审计流失败：${e.message}`, 'error');
    } finally {
      cockpitLoading = false;
    }
  };
  if (btn) return withButtonBusy(btn, '刷新中...', run);
  return run();
}

export async function forceReleaseCockpitLease(accountId, btn = null) {
  if (!accountId) return;
  const run = async () => {
    try {
      await api(`/api/accounts/${accountId}/ai-lease`, { method: 'DELETE' });
      toast('已强制释放独立窗口占用', 'success');
      refreshState();
      await refreshCockpitFeed();
    } catch (e) {
      toast(`强制释放失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '释放中...', run);
  return run();
}

export function openCockpitDrawer() {
  const drawer = $('cockpitDrawer');
  if (!drawer) return;
  renderAccountFilterOptions();
  drawer.classList.add('open');
  refreshCockpitFeed();
}

export function closeCockpitDrawer() {
  setCockpitAutoRefresh(false);
  const drawer = $('cockpitDrawer');
  if (drawer) drawer.classList.remove('open');
}

export function setCockpitAccountFilter(accountId) {
  cockpitAccountFilter = accountId || '';
  refreshCockpitFeed();
}

export function setCockpitToolFilter(tool) {
  cockpitToolFilter = tool || '';
  refreshCockpitFeed();
}

export function setCockpitStatusFilter(status) {
  cockpitStatusFilter = status || '';
  refreshCockpitFeed();
}

export function setCockpitQuery(q) {
  cockpitQuery = q || '';
  refreshCockpitFeed();
}

export function setCockpitSinceHours(hours) {
  cockpitSinceHours = String(hours || '').trim();
  const group = $('cockpitTimeRangeGroup');
  if (group) {
    group.querySelectorAll('[data-since-hours]').forEach((btn) => {
      btn.classList.toggle('active', (btn.dataset.sinceHours || '') === cockpitSinceHours);
    });
  }
  refreshCockpitFeed();
}

export function exportCockpitAudit(format) {
  const fmt = format === 'json' ? 'json' : 'csv';
  const qs = buildCockpitFilterParams({ format: fmt });
  const url = `/api/audit-feed/export?${qs.toString()}`;
  const a = document.createElement('a');
  a.href = url;
  a.download = `handoff-audit.${fmt}`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  toast(`正在导出 ${fmt.toUpperCase()} 审计报告`, 'info');
}

export function copyCockpitAuditSummary() {
  const list = Array.isArray(latestCockpitEvents) ? latestCockpitEvents.slice(0, 10) : [];
  if (!list.length) {
    toast('当前筛选条件下暂无可复制的审计记录', 'info');
    return;
  }
  const lines = [
    `Handoff AI 操作审计摘要（最近 ${list.length} 条，已脱敏）：`,
    ...list.map((ev) => {
      const time = formatEventTime(ev.ts);
      const label = ev.account_label || ev.account_id || '独立窗口';
      const st = statusMeta(ev.status).label;
      const tool = ev.tool_name || 'unknown';
      const detail = (ev.detail || '').trim();
      return `- [${time}] [${label}] [${st}] ${tool}${detail ? ` — ${detail}` : ''}`;
    }),
  ];
  const text = lines.join('\n');
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text)
      .then(() => toast(`已复制最近 ${list.length} 条脱敏审计摘要`, 'success'))
      .catch(() => toast('复制失败，请检查剪贴板权限', 'error'));
  } else {
    toast('当前环境不支持直接写入剪贴板', 'info');
  }
}

export async function clearCockpitFeed(btn = null) {
  const run = async () => {
    try {
      await api('/api/audit-feed', { method: 'DELETE' });
      toast('已清空 AI 操作审计记录', 'success');
      renderAuditEvents([]);
      const countEl = $('cockpitTotalBadge');
      if (countEl) countEl.textContent = '0 条';
    } catch (e) {
      toast(`清空失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '清空中...', run);
  return run();
}

export async function pauseAllAiGuards(btn = null) {
  const run = async () => {
    try {
      const res = await api('/api/ai-guard/pause-all', { method: 'POST', body: JSON.stringify({}) });
      const count = Number(res.updated ?? res.affected ?? 0);
      toast(`已紧急暂停全部 AI 接管（影响 ${count} 个独立窗口）`, 'info');
      refreshState();
      await refreshCockpitFeed();
    } catch (e) {
      toast(`暂停全部 AI 失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '暂停中...', run);
  return run();
}

export async function resumeAllAiGuards(btn = null) {
  const run = async () => {
    try {
      const res = await api('/api/ai-guard/resume-all', { method: 'POST', body: JSON.stringify({}) });
      const count = Number(res.updated ?? res.affected ?? 0);
      toast(`已恢复全部独立窗口的 AI 接管（共 ${count} 个）`, 'success');
      refreshState();
      await refreshCockpitFeed();
    } catch (e) {
      toast(`恢复全部 AI 失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '恢复中...', run);
  return run();
}

export async function copyCockpitMcpConfig() {
  let snippet = '';
  try {
    const info = await api('/api/mcp/unified');
    snippet = info.generic_json || JSON.stringify(
      { mcpServers: { handoff: { command: info.command, args: info.args || [] } } },
      null,
      2,
    );
  } catch (e) {
    toast(`获取 MCP 配置失败：${e.message}`, 'error');
    return;
  }
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(snippet)
      .then(() => toast('已复制 Handoff MCP 配置，可直接粘贴给 Claude Code / Cursor / Antigravity', 'success'))
      .catch(() => toast('复制失败，请检查剪贴板权限', 'error'));
  } else {
    toast('当前环境不支持直接写入剪贴板', 'info');
  }
}
