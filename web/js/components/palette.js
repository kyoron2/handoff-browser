/* ==========================================================================
   Ctrl/Cmd + K Quick Switcher Palette (Zero innerHTML — pure DOM textContent)
   ========================================================================== */

import { store } from '../core/state.js';
import { $ } from '../core/utils.js';

let paletteOpen = false;
let paletteItems = [];
let paletteActiveIdx = 0;
let paletteHandlers = null;

export function registerPaletteHandlers(handlers) {
  paletteHandlers = handlers;
}

export function isPaletteOpen() {
  return paletteOpen;
}

function buildItems(rawQuery) {
  const q = (rawQuery || '').trim().toLowerCase();
  const accounts = store.state.accounts || [];
  const items = [];

  // 1. Independent windows
  for (const a of accounts) {
    const label = a.label || a.email || a.id;
    const tags = Array.isArray(a.tags) ? a.tags : [];
    const hay = `${label} ${a.email || ''} ${tags.join(' ')}`.toLowerCase();
    if (!q || hay.includes(q)) {
      items.push({
        group: '独立窗口',
        title: label,
        subtitle: a.email || (tags.length ? tags.join(' · ') : '独立浏览器窗口'),
        badge: a.running ? '运行中' : '打开',
        run: () => paletteHandlers && paletteHandlers.launchAccount(a.id),
      });
    }
  }

  // 2. Workspace Sets (情景组)
  const workspaceSets = Array.isArray(store.workspaceSets) ? store.workspaceSets : [];
  for (const ws of workspaceSets) {
    const wsName = ws.name || ws.id;
    const count = Array.isArray(ws.account_ids) ? ws.account_ids.length : 0;
    const hay = `${wsName} 情景组 workspace set 一键全开 齐开`.toLowerCase();
    if (!q || hay.includes(q)) {
      items.push({
        group: '情景组',
        title: `一键全开情景组：${wsName}`,
        subtitle: `批量启动该情景组包含的 ${count} 个独立窗口`,
        badge: `${count} 个`,
        run: () => paletteHandlers && paletteHandlers.launchWorkspaceSet && paletteHandlers.launchWorkspaceSet(ws.id),
      });
    }
  }

  // 3. Tag bundles
  const tagMap = new Map();
  for (const a of accounts) {
    for (const tg of (Array.isArray(a.tags) ? a.tags : [])) {
      tagMap.set(tg, (tagMap.get(tg) || 0) + 1);
    }
  }
  for (const [tag, count] of tagMap.entries()) {
    if (!q || tag.toLowerCase().includes(q) || '套件'.includes(q) || '整组'.includes(q)) {
      items.push({
        group: '独立窗口套件',
        title: `一键打开整组：${tag}`,
        subtitle: `批量启动该标签下的 ${count} 个独立窗口`,
        badge: `${count} 个`,
        run: () => paletteHandlers && paletteHandlers.launchBundle(tag),
      });
    }
  }

  // 3. Quick actions
  const actions = [
    {
      group: '快捷动作',
      title: '打开 AI 驾驶舱',
      subtitle: '查看独立窗口操作审计流与活跃占用',
      badge: '动作',
      keywords: 'ai cockpit 驾驶舱 审计 护栏',
      run: () => paletteHandlers && paletteHandlers.openCockpit(),
    },
    {
      group: '快捷动作',
      title: '打开操作剧本',
      subtitle: '管理、审核和编辑各站点操作剧本',
      badge: '动作',
      keywords: 'playbook 剧本 手册',
      run: () => paletteHandlers && paletteHandlers.openPlaybooks(),
    },
    {
      group: '快捷动作',
      title: '官方登录添加账号',
      subtitle: '创建新的独立窗口并完成人工登录',
      badge: '动作',
      keywords: 'add new login 登录 添加',
      run: () => paletteHandlers && paletteHandlers.openOfficialLogin(),
    },
  ];
  for (const act of actions) {
    const hay = `${act.title} ${act.subtitle} ${act.keywords}`.toLowerCase();
    if (!q || hay.includes(q)) {
      items.push(act);
    }
  }

  return items.slice(0, 18);
}

function renderPaletteList() {
  const listEl = $('quickPaletteList');
  if (!listEl) return;
  listEl.textContent = '';

  if (paletteItems.length === 0) {
    const empty = document.createElement('div');
    empty.className = 'palette-empty';
    empty.textContent = '没有找到匹配的独立窗口或快捷动作';
    listEl.appendChild(empty);
    return;
  }

  let lastGroup = '';
  paletteItems.forEach((item, idx) => {
    if (item.group !== lastGroup) {
      lastGroup = item.group;
      const gEl = document.createElement('div');
      gEl.className = 'palette-group-label';
      gEl.textContent = item.group;
      listEl.appendChild(gEl);
    }

    const row = document.createElement('button');
    row.type = 'button';
    row.className = `palette-item${idx === paletteActiveIdx ? ' is-active' : ''}`;
    row.addEventListener('mouseenter', () => {
      paletteActiveIdx = idx;
      updateActiveRowStyles();
    });
    row.addEventListener('click', () => {
      closePalette();
      item.run();
    });

    const left = document.createElement('div');
    left.className = 'palette-item-left';

    const titleEl = document.createElement('div');
    titleEl.className = 'palette-item-title';
    titleEl.textContent = item.title;
    left.appendChild(titleEl);

    if (item.subtitle) {
      const subEl = document.createElement('div');
      subEl.className = 'palette-item-sub';
      subEl.textContent = item.subtitle;
      left.appendChild(subEl);
    }

    const badgeEl = document.createElement('span');
    badgeEl.className = 'palette-item-badge';
    badgeEl.textContent = item.badge;

    row.appendChild(left);
    row.appendChild(badgeEl);
    listEl.appendChild(row);
  });
}

function updateActiveRowStyles() {
  const listEl = $('quickPaletteList');
  if (!listEl) return;
  const rows = listEl.querySelectorAll('.palette-item');
  rows.forEach((el, idx) => {
    el.classList.toggle('is-active', idx === paletteActiveIdx);
  });
}

export function openPalette() {
  const modal = $('quickPaletteModal');
  const input = $('quickPaletteInput');
  if (!modal || !input) return;
  paletteOpen = true;
  input.value = '';
  paletteItems = buildItems('');
  paletteActiveIdx = 0;
  renderPaletteList();
  modal.classList.add('open', 'show');
  window.setTimeout(() => input.focus(), 15);
}

export function closePalette() {
  const modal = $('quickPaletteModal');
  paletteOpen = false;
  if (modal) modal.classList.remove('open', 'show');
}

export function handlePaletteInput(value) {
  paletteItems = buildItems(value);
  paletteActiveIdx = 0;
  renderPaletteList();
}

export function handlePaletteKeydown(e) {
  if (!paletteOpen) return false;
  if (e.key === 'Escape') {
    e.preventDefault();
    closePalette();
    return true;
  }
  if (e.key === 'ArrowDown') {
    e.preventDefault();
    if (paletteItems.length > 0) {
      paletteActiveIdx = (paletteActiveIdx + 1) % paletteItems.length;
      updateActiveRowStyles();
    }
    return true;
  }
  if (e.key === 'ArrowUp') {
    e.preventDefault();
    if (paletteItems.length > 0) {
      paletteActiveIdx = (paletteActiveIdx - 1 + paletteItems.length) % paletteItems.length;
      updateActiveRowStyles();
    }
    return true;
  }
  if (e.key === 'Enter') {
    const selected = paletteItems[paletteActiveIdx];
    if (selected) {
      e.preventDefault();
      closePalette();
      selected.run();
      return true;
    }
  }
  return false;
}
