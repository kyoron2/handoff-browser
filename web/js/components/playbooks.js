/* ==========================================================================
   Global Playbooks Drawer — Visual List, Risk Warnings, Verify & Markdown Editor
   ========================================================================== */

import { api } from '../core/api.js';
import { refreshState } from '../core/state.js';
import { $, esc, toast, withButtonBusy } from '../core/utils.js';

let pbSearchQuery = '';
let pbLoading = false;
let pbEditing = null; // { isNew, site, slug }
let pbTemplatesCache = null;

const BUILTIN_PLAYBOOK_TEMPLATES = [
  {
    site: 'github.com',
    slug: 'github-weekly-issues',
    name: 'GitHub 汇总本周 Issue 与 PR',
    description: '只读拉取仓库本周新开 Issue 与待评审 PR 清单',
    content: '1. 打开目标仓库的 Issues 页面（按 created 降序）\n2. 读取最近 7 天内新开 Issue 的标题、标签与作者\n3. 切换到 Pull Requests 页面汇总待 Review 列表\n4. 仅做只读整理，不执行关闭或合并操作',
  },
  {
    site: 'mail.google.com',
    slug: 'gmail-unread-digest',
    name: 'Gmail 筛查重要未读邮件',
    description: '按关键词检索未读邮件并生成每日待办摘要',
    content: '1. 打开 Gmail 收件箱并筛选 `is:unread`\n2. 提取近 24 小时内来自重要发件人的主题与发件时间\n3. 按「需回复 / 仅知会」分类输出摘要\n4. 禁止自动发送或删除邮件，草稿由人工确认',
  },
  {
    site: 'x.com',
    slug: 'x-topic-digest',
    name: 'X / Twitter 收集行业动态',
    description: '浏览指定列表或关键词，提炼高价值帖子与链接',
    content: '1. 打开已保存的行业 List 或搜索目标关键词（Latest）\n2. 采集前 20 条高互动帖子摘要与原文链接\n3. 去重后按主题归纳要点\n4. 仅浏览与读取，不执行点赞、转发或发帖',
  },
];

async function loadPlaybookTemplates() {
  if (pbTemplatesCache) return pbTemplatesCache;
  try {
    const res = await api('/api/playbooks/templates');
    const list = Array.isArray(res) ? res : (res && Array.isArray(res.templates) ? res.templates : []);
    pbTemplatesCache = list.length > 0 ? list : BUILTIN_PLAYBOOK_TEMPLATES;
  } catch {
    pbTemplatesCache = BUILTIN_PLAYBOOK_TEMPLATES;
  }
  return pbTemplatesCache;
}

function renderTemplateChips(templates) {
  const wrap = $('pbTemplateChips');
  if (!wrap) return;
  wrap.innerHTML = (templates || [])
    .map(
      (tpl, idx) =>
        `<button class="pb-template-chip" type="button" data-pb-apply-tpl="${idx}" title="${esc(tpl.description || tpl.name)}">+ ${esc(tpl.name)}</button>`
    )
    .join('');
}

export function applyPlaybookTemplate(idx) {
  const templates = pbTemplatesCache || BUILTIN_PLAYBOOK_TEMPLATES;
  const tpl = templates[idx];
  if (!tpl) return;
  openGlobalPlaybookNew();
  $('pbEdSite').value = tpl.site || '';
  $('pbEdSlug').value = tpl.slug || '';
  $('pbEdName').value = tpl.name || '';
  $('pbEdDesc').value = tpl.description || '';
  $('pbEdContent').value = tpl.content || '';
  toast(`已套用模板「${tpl.name}」，可微调后保存`, 'info');
}

function renderPlaybookList(items) {
  const listEl = $('pbGlobalList');
  if (!listEl) return;

  if (!Array.isArray(items) || items.length === 0) {
    listEl.innerHTML = `
      <div class="cockpit-empty">
        <div class="cockpit-empty-title">暂无操作剧本</div>
        <div class="cockpit-empty-desc">点击右上角「新建剧本」，把常用的网站操作步骤沉淀为标准手册，AI 操控独立窗口时会自动参考。</div>
      </div>`;
    return;
  }

  listEl.innerHTML = items
    .map((pb) => {
      const verified = pb.status === 'verified';
      const risks = Array.isArray(pb.risk_warnings) ? pb.risk_warnings : [];
      const riskHtml = risks.length
        ? `<div class="pb-risk-box">风控提示：${esc(risks.join('；'))}</div>`
        : '';
      return `
        <div class="pb-global-card">
          <div class="pb-global-top">
            <div class="pb-global-title-row">
              <span class="pb-site-chip">${esc(pb.site || 'general')}</span>
              <strong class="pb-global-name">${esc(pb.name || pb.slug)}</strong>
              <span class="cockpit-status-badge ${verified ? 'is-ok' : 'is-warn'}">${verified ? '已审核' : '待审核'}</span>
              ${risks.length ? `<span class="cockpit-status-badge is-danger">含 ${risks.length} 项风险</span>` : ''}
            </div>
            <div class="pb-global-actions">
              <button class="btn btn-sm" type="button" data-pb-global-edit="${esc(pb.site)}::${esc(pb.slug)}">编辑</button>
              ${!verified ? `<button class="btn btn-sm btn-primary" type="button" data-pb-global-verify="${esc(pb.site)}::${esc(pb.slug)}">审核通过</button>` : ''}
              <button class="btn btn-sm btn-ghost" type="button" data-pb-global-delete="${esc(pb.site)}::${esc(pb.slug)}" data-pb-name="${esc(pb.name || pb.slug)}">删除</button>
            </div>
          </div>
          ${pb.description ? `<div class="pb-global-desc">${esc(pb.description)}</div>` : ''}
          ${riskHtml}
        </div>`;
    })
    .join('');
}

export async function refreshPlaybooksDrawer(btn = null) {
  if (pbLoading) return;
  pbLoading = true;
  const run = async () => {
    try {
      const qs = new URLSearchParams();
      if (pbSearchQuery.trim()) qs.set('q', pbSearchQuery.trim());
      const url = qs.toString() ? `/api/playbooks?${qs.toString()}` : '/api/playbooks';
      const res = await api(url);
      const list = Array.isArray(res) ? res : (res.playbooks || []);
      renderPlaybookList(list);
      const badge = $('pbGlobalCountBadge');
      if (badge) badge.textContent = `${list.length} 份`;
    } catch (e) {
      toast(`加载操作剧本失败：${e.message}`, 'error');
    } finally {
      pbLoading = false;
    }
  };
  if (btn) return withButtonBusy(btn, '刷新中...', run);
  return run();
}

export function openPlaybooksDrawer() {
  const drawer = $('playbooksDrawer');
  if (!drawer) return;
  closeGlobalPlaybookEditor();
  drawer.classList.add('open');
  loadPlaybookTemplates().then(renderTemplateChips);
  refreshPlaybooksDrawer();
}

export function closePlaybooksDrawer() {
  const drawer = $('playbooksDrawer');
  if (drawer) drawer.classList.remove('open');
}

export function setPlaybookSearchQuery(q) {
  pbSearchQuery = q || '';
  refreshPlaybooksDrawer();
}

export function openGlobalPlaybookNew() {
  pbEditing = { isNew: true, site: '', slug: '' };
  const editor = $('pbGlobalEditor');
  if (!editor) return;
  $('pbEdSite').value = '';
  $('pbEdSite').disabled = false;
  $('pbEdSlug').value = '';
  $('pbEdSlug').disabled = false;
  $('pbEdName').value = '';
  $('pbEdDesc').value = '';
  $('pbEdContent').value = '';
  const warnBox = $('pbEdRiskWarnings');
  if (warnBox) {
    warnBox.style.display = 'none';
    warnBox.textContent = '';
  }
  editor.style.display = 'block';
  $('pbEdSite').focus();
}

export async function openGlobalPlaybookEdit(site, slug) {
  try {
    const res = await api(`/api/playbooks/${encodeURIComponent(site)}/${encodeURIComponent(slug)}`);
    const pb = res.playbook || res;
    pbEditing = { isNew: false, site: pb.site || site, slug: pb.slug || slug };
    const editor = $('pbGlobalEditor');
    if (!editor) return;
    $('pbEdSite').value = pb.site || site;
    $('pbEdSite').disabled = true;
    $('pbEdSlug').value = pb.slug || slug;
    $('pbEdSlug').disabled = true;
    $('pbEdName').value = pb.name || '';
    $('pbEdDesc').value = pb.description || '';
    $('pbEdContent').value = pb.content || '';
    const risks = Array.isArray(pb.risk_warnings) ? pb.risk_warnings : [];
    const warnBox = $('pbEdRiskWarnings');
    if (warnBox) {
      if (risks.length) {
        warnBox.style.display = 'block';
        warnBox.textContent = `风控提示：${risks.join('；')}`;
      } else {
        warnBox.style.display = 'none';
        warnBox.textContent = '';
      }
    }
    editor.style.display = 'block';
    $('pbEdName').focus();
  } catch (e) {
    toast(`读取剧本详情失败：${e.message}`, 'error');
  }
}

export function closeGlobalPlaybookEditor() {
  pbEditing = null;
  const editor = $('pbGlobalEditor');
  if (editor) editor.style.display = 'none';
}

export async function saveGlobalPlaybook(btn = null) {
  const site = ($('pbEdSite').value || '').trim();
  const slug = ($('pbEdSlug').value || '').trim();
  const name = ($('pbEdName').value || '').trim();
  const description = ($('pbEdDesc').value || '').trim();
  const content = ($('pbEdContent').value || '').trim();

  if (!site || !name || !content) {
    toast('请填写适用站点、剧本名称与操作步骤', 'info');
    return;
  }

  const run = async () => {
    try {
      const payload = {
        site,
        slug: slug || undefined,
        name,
        description,
        content,
      };
      const res = await api('/api/playbooks', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      const risks = Array.isArray(res.risk_warnings)
        ? res.risk_warnings
        : (res.playbook && Array.isArray(res.playbook.risk_warnings) ? res.playbook.risk_warnings : []);
      if (risks.length) {
        toast(`剧本已保存（注意：检测到 ${risks.length} 项静态风控提示）`, 'info');
      } else {
        toast(pbEditing && !pbEditing.isNew ? '剧本已更新' : '剧本已创建', 'success');
      }
      closeGlobalPlaybookEditor();
      refreshState();
      await refreshPlaybooksDrawer();
    } catch (e) {
      toast(`保存剧本失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '保存中...', run);
  return run();
}

export async function verifyGlobalPlaybook(site, slug, btn = null) {
  const run = async () => {
    try {
      await api(`/api/playbooks/${encodeURIComponent(site)}/${encodeURIComponent(slug)}/verify`, {
        method: 'POST',
        body: JSON.stringify({}),
      });
      toast('已标记为审核通过', 'success');
      refreshState();
      await refreshPlaybooksDrawer();
    } catch (e) {
      toast(`审核失败：${e.message}`, 'error');
    }
  };
  if (btn) return withButtonBusy(btn, '处理中...', run);
  return run();
}

export async function deleteGlobalPlaybook(site, slug, name) {
  if (!confirm(`确定删除操作剧本「${name || slug}」？`)) return;
  try {
    await api(`/api/playbooks/${encodeURIComponent(site)}/${encodeURIComponent(slug)}`, {
      method: 'DELETE',
    });
    toast('已删除操作剧本', 'success');
    refreshState();
    await refreshPlaybooksDrawer();
  } catch (e) {
    toast(`删除失败：${e.message}`, 'error');
  }
}
