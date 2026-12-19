/* ==========================================================================
   Global Playbooks Drawer — Visual List, Risk Warnings, Verify & Markdown Editor
   ========================================================================== */

import { api } from '../core/api.js';
import { refreshState } from '../core/state.js';
import { $, esc, toast, withButtonBusy } from '../core/utils.js';

let pbSearchQuery = '';
let pbLoading = false;
let pbEditing = null; // { isNew, site, slug }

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
      const risks = Array.isArray(res.risk_warnings) ? res.risk_warnings : [];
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
