/* ==========================================================================
   AI Cockpit Drawer — Live MCP Audit Feed & Per-Window Guardrail Overview
   ========================================================================== */

import { api, downloadWithAuth } from '../core/api.js';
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
let latestHitlRules = [];
let latestHitlApprovals = [];

function normalizeLeaseList(raw) {
  if (Array.isArray(raw)) return raw;
  if (raw && typeof raw === 'object') return Object.values(raw);
  return [];
}

function isBlockedAuditStatus(status) {
  const s = String(status || '');
  return (
    s === 'blocked'
    || s.startsWith('blocked_')
    || s === 'hitl_rejected'
    || s === 'hitl_readonly'
    || s === 'hitl_timeout'
  );
}

function buildCockpitFilterParams(extra = {}) {
  const qs = new URLSearchParams(extra);
  if (cockpitAccountFilter) qs.set('account_id', cockpitAccountFilter);
  if (cockpitToolFilter) qs.set('tool', cockpitToolFilter);
  if (cockpitStatusFilter) qs.set('status', cockpitStatusFilter);
  if (cockpitQuery.trim()) qs.set('q', cockpitQuery.trim());
  if (cockpitSinceHours) qs.set('since_hours', cockpitSinceHours);
  return qs;
}

function updateCockpitStats(leases, events, pendingApprovals = []) {
  const now = new Date();
  const startOfTodayMs = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const list = Array.isArray(events) ? events : [];
  const leaseList = normalizeLeaseList(leases);
  const pendingList = Array.isArray(pendingApprovals) ? pendingApprovals : [];
  const todayCount = list.filter((ev) => {
    const n = Number(ev.ts);
    if (!Number.isFinite(n) || n <= 0) return false;
    const ms = n > 1e12 ? n : n * 1000;
    return ms >= startOfTodayMs;
  }).length;
  const blockedCount = list.filter((ev) => isBlockedAuditStatus(ev.status)).length;

  const pendingEl = $('cockpitStatPending');
  const leaseEl = $('cockpitStatLeases');
  const todayEl = $('cockpitStatToday');
  const blockedEl = $('cockpitStatBlocked');
  if (pendingEl) pendingEl.textContent = String(pendingList.length);
  if (leaseEl) leaseEl.textContent = String(leaseList.length);
  if (todayEl) todayEl.textContent = String(todayCount);
  if (blockedEl) blockedEl.textContent = String(blockedCount);

  const badge = $('cockpitPendingBadge');
  if (badge) {
    badge.textContent = String(pendingList.length);
    badge.style.display = pendingList.length > 0 ? 'inline-flex' : 'none';
  }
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
    case 'blocked':
      return { label: '护栏已拦截', cls: 'is-danger' };
    case 'blocked_readonly':
      return { label: '只读已拦截', cls: 'is-warn' };
    case 'blocked_paused':
      return { label: '暂停已拦截', cls: 'is-danger' };
    case 'blocked_lease':
      return { label: '并发占用已拦截', cls: 'is-warn' };
    case 'blocked_domain':
      return { label: '域名白名单已拦截', cls: 'is-danger' };
    case 'hitl_pending':
      return { label: '等待人工审批', cls: 'is-warn' };
    case 'hitl_approved':
      return { label: '人工已放行', cls: 'is-ok' };
    case 'hitl_rejected':
      return { label: '人工已拒绝', cls: 'is-danger' };
    case 'hitl_readonly':
      return { label: '拒并切只读', cls: 'is-danger' };
    case 'hitl_timeout':
      return { label: '审批超时拦截', cls: 'is-warn' };
    case 'error':
      return { label: '失败', cls: 'is-danger' };
    default:
      return { label: status || '未知', cls: '' };
  }
}

function hitlActionTypeLabel(actionType) {
  switch (actionType) {
    case 'click_keyword':
      return '关键词点击/表单';
    case 'file_upload':
      return '文件上传';
    case 'evaluate':
      return 'JS 执行';
    case 'tool':
      return '指定工具';
    default:
      return actionType || '高危动作';
  }
}

function renderAccountFilterOptions() {
  const accounts = store.state.accounts || [];
  const sel = $('cockpitAccountFilter');
  if (sel) {
    const opts = ['<option value="">全部独立窗口</option>'];
    for (const a of accounts) {
      const selected = a.id === cockpitAccountFilter ? ' selected' : '';
      opts.push(`<option value="${esc(a.id)}"${selected}>${esc(a.label || a.email || a.id)}</option>`);
    }
    sel.innerHTML = opts.join('');
  }
  const ruleAccSel = $('hitlRuleAccountSelect');
  if (ruleAccSel) {
    const prev = ruleAccSel.value || '';
    const opts = ['<option value="">全部独立窗口</option>'];
    for (const a of accounts) {
      const selected = a.id === prev ? ' selected' : '';
      opts.push(`<option value="${esc(a.id)}"${selected}>${esc(a.label || a.email || a.id)}</option>`);
    }
    ruleAccSel.innerHTML = opts.join('');
  }
}

function renderHitlApprovals(approvals) {
  const wrap = $('cockpitHitlSection');
  if (!wrap) return;
  const list = Array.isArray(approvals) ? approvals : [];
  if (!list.length) {
    wrap.style.display = 'none';
    wrap.innerHTML = '';
    return;
  }
  wrap.style.display = 'block';
  wrap.innerHTML = `
    <div class="hitl-section-header">
      <span class="hitl-alert-dot"></span>
      <span>待人工审批的高危动作 (${list.length})</span>
    </div>
    <div class="hitl-cards-list">
      ${list
        .map((item) => {
          const accName = item.account_label || item.account_id || '全局窗口';
          const rem = Math.max(0, Number(item.remaining_sec || 0));
          return `
            <div class="hitl-approval-card" data-hitl-card="${esc(item.id)}">
              <div class="hitl-card-top">
                <div class="hitl-card-title">
                  <span class="cockpit-status-badge is-warn">待审批</span>
                  <strong>${esc(item.rule_name || '高危拦截规则')}</strong>
                  <span class="hitl-card-acc">${esc(accName)}</span>
                </div>
                <span class="hitl-countdown">剩余 ${rem}s</span>
              </div>
              <div class="hitl-card-meta">
                <code class="cockpit-tool-name">${esc(item.tool_name)}</code>
                <span class="pill-tag">${esc(hitlActionTypeLabel(item.action_type))}</span>
                ${item.domain ? `<span class="hitl-card-domain" title="${esc(item.domain)}">${esc(item.domain)}</span>` : ''}
              </div>
              ${item.summary ? `<div class="hitl-card-summary">${esc(item.summary)}</div>` : ''}
              ${item.args_preview ? `<pre class="hitl-card-args">${esc(item.args_preview)}</pre>` : ''}
              <div class="hitl-card-actions">
                <button class="btn btn-sm btn-primary" type="button" data-hitl-decide="${esc(item.id)}" data-decision="approve">放行本次</button>
                <button class="btn btn-sm btn-danger" type="button" data-hitl-decide="${esc(item.id)}" data-decision="reject">拒绝</button>
                <button class="btn btn-sm" type="button" data-hitl-decide="${esc(item.id)}" data-decision="readonly" title="拒绝本次操作并将该独立窗口立即切换为只读模式">拒并切只读</button>
              </div>
            </div>`;
        })
        .join('')}
    </div>`;
}

function renderHitlRules(rules) {
  const listEl = $('cockpitHitlRulesList');
  const badge = $('hitlRulesCountBadge');
  const list = Array.isArray(rules) ? rules : [];
  if (badge) badge.textContent = `${list.length} 条`;
  if (!listEl) return;
  if (!list.length) {
    listEl.innerHTML = '<div class="pp-empty">暂未配置高危审批规则；添加后 AI 命中关键词点击、文件上传或 JS 执行时将挂起等待你人工审批。</div>';
    return;
  }
  const accountsById = new Map((store.state.accounts || []).map((a) => [a.id, a]));
  listEl.innerHTML = list
    .map((r) => {
      const acc = r.account_id ? accountsById.get(r.account_id) : null;
      const scopeLabel = r.account_id ? ((acc && acc.label) || r.account_id) : '全部窗口';
      return `
        <div class="hitl-rule-row ${r.enabled ? '' : 'is-disabled'}">
          <div class="hitl-rule-info">
            <div class="hitl-rule-title-row">
              <strong>${esc(r.name)}</strong>
              <span class="pill-tag">${esc(hitlActionTypeLabel(r.action_type))}</span>
              <span class="pill-tag">${esc(scopeLabel)}</span>
              ${r.domain_pattern ? `<span class="pill-tag mono">${esc(r.domain_pattern)}</span>` : ''}
            </div>
            <div class="hitl-rule-sub">
              ${r.match_pattern ? `匹配：<code>${esc(r.match_pattern)}</code> · ` : ''}超时 ${Number(r.timeout_sec || 60)}s · ${r.enabled ? '已启用' : '已停用'}
            </div>
          </div>
          <div class="hitl-rule-actions">
            <button class="btn btn-sm" type="button" data-hitl-rule-toggle="${esc(r.id)}">${r.enabled ? '停用' : '启用'}</button>
            <button class="btn btn-sm btn-ghost" type="button" data-hitl-rule-delete="${esc(r.id)}" data-rule-name="${esc(r.name)}">删除</button>
          </div>
        </div>`;
    })
    .join('');
}

export async function decideHitlApproval(approvalId, decision, btn = null) {
  if (!approvalId || !decision) return;
  const run = async () => {
    try {
      const res = await api(`/api/hitl/approvals/${encodeURIComponent(approvalId)}/decide`, {
        method: 'POST',
        body: JSON.stringify({ decision }),
      });
      const labelMap = {
        approve: '已人工放行该高危操作',
        reject: '已拒绝该高危操作',
        readonly: '已拒绝该操作并将对应窗口切换为只读模式',
      };
      toast(labelMap[decision] || '审批已提交', decision === 'approve' ? 'success' : 'info');
      if (res && res.approval && res.approval.switched_readonly) {
        refreshState();
      } else {
        refreshState();
      }
      await refreshCockpitFeed();
    } catch (e) {
      toast(`审批处理失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '处理中...', run);
  return run();
}

export async function createHitlRule(btn = null) {
  const name = ($('hitlRuleNameInput')?.value || '').trim();
  const accountId = ($('hitlRuleAccountSelect')?.value || '').trim();
  const actionType = ($('hitlRuleTypeSelect')?.value || 'click_keyword').trim();
  const domainPattern = ($('hitlRuleDomainInput')?.value || '').trim();
  const matchPattern = ($('hitlRulePatternInput')?.value || '').trim();
  const timeoutSec = Math.max(5, Math.min(600, parseInt($('hitlRuleTimeoutInput')?.value || '60', 10) || 60));

  if (!name) {
    toast('请填写高危审批规则名称', 'info');
    return;
  }
  if ((actionType === 'click_keyword' || actionType === 'tool') && !matchPattern) {
    toast('关键词点击或工具规则必须填写匹配关键词/工具名', 'info');
    return;
  }
  const run = async () => {
    try {
      await api('/api/hitl/rules', {
        method: 'POST',
        body: JSON.stringify({
          name,
          account_id: accountId,
          action_type: actionType,
          domain_pattern: domainPattern,
          match_pattern: matchPattern,
          timeout_sec: timeoutSec,
          enabled: true,
        }),
      });
      if ($('hitlRuleNameInput')) $('hitlRuleNameInput').value = '';
      if ($('hitlRuleDomainInput')) $('hitlRuleDomainInput').value = '';
      if ($('hitlRulePatternInput')) $('hitlRulePatternInput').value = '';
      toast(`已添加高危审批规则「${name}」`, 'success');
      await refreshCockpitFeed();
    } catch (e) {
      toast(`添加规则失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '添加中...', run);
  return run();
}

export async function toggleHitlRule(ruleId, btn = null) {
  const rule = latestHitlRules.find((r) => r.id === ruleId);
  if (!rule) return;
  const run = async () => {
    try {
      await api(`/api/hitl/rules/${encodeURIComponent(ruleId)}`, {
        method: 'PUT',
        body: JSON.stringify({ ...rule, enabled: !rule.enabled }),
      });
      toast(rule.enabled ? `已停用规则「${rule.name}」` : `已启用规则「${rule.name}」`, 'info');
      await refreshCockpitFeed();
    } catch (e) {
      toast(`更新规则失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '切换中...', run);
  return run();
}

export async function deleteHitlRule(ruleId, name = '') {
  if (!ruleId) return;
  if (!confirm(`确定删除高危审批规则「${name || ruleId}」？`)) return;
  try {
    await api(`/api/hitl/rules/${encodeURIComponent(ruleId)}`, { method: 'DELETE' });
    toast('已删除高危审批规则', 'success');
    await refreshCockpitFeed();
  } catch (e) {
    toast(`删除规则失败：${e.message}`, 'error');
  }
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
  const list = normalizeLeaseList(leases);
  if (list.length === 0) {
    wrap.style.display = 'none';
    wrap.innerHTML = '';
    return;
  }
  const accountsById = new Map((store.state.accounts || []).map((a) => [a.id, a]));
  wrap.style.display = 'block';
  wrap.innerHTML = `
    <div class="cockpit-lease-header">
      <span class="lease-pulse-dot"></span>
      <span>当前活跃占用 (${list.length})</span>
    </div>
    <div class="cockpit-lease-list">
      ${list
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
      const [feedRes, leaseRes, approvalsRes, rulesRes] = await Promise.all([
        api(`/api/audit-feed?${qs.toString()}`),
        api('/api/ai-leases').catch(() => ({ leases: [] })),
        api('/api/hitl/approvals?status=pending&limit=30').catch(() => ({ approvals: [] })),
        api('/api/hitl/rules').catch(() => ({ rules: [] })),
      ]);
      const leases = normalizeLeaseList(leaseRes.leases);
      const events = feedRes.events || [];
      const approvals = Array.isArray(approvalsRes.approvals) ? approvalsRes.approvals : [];
      const rules = Array.isArray(rulesRes.rules) ? rulesRes.rules : [];
      latestCockpitEvents = events;
      latestHitlApprovals = approvals;
      latestHitlRules = rules;
      updateCockpitStats(leases, events, approvals);
      renderHitlApprovals(approvals);
      renderHitlRules(rules);
      renderActiveLeases(leases);
      renderAuditEvents(events);
      const countEl = $('cockpitTotalBadge');
      if (countEl) countEl.textContent = `${Number(feedRes.total ?? events.length)} 条`;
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

export async function exportCockpitAudit(format) {
  const fmt = format === 'json' ? 'json' : 'csv';
  const qs = buildCockpitFilterParams({ format: fmt });
  const url = `/api/audit-feed/export?${qs.toString()}`;
  try {
    await downloadWithAuth(url, `handoff-audit.${fmt}`);
    toast(`已导出 ${fmt.toUpperCase()} 审计报告`, 'success');
  } catch (e) {
    toast(`导出审计报告失败：${e.message}`, 'error');
  }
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
      const count = Number(res.affected_accounts ?? res.updated ?? res.affected ?? 0);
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
      const count = Number(res.affected_accounts ?? res.updated ?? res.affected ?? 0);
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
