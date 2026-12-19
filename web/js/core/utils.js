/* ==========================================================================
   Core Utilities — i18n, Escaping, Avatar Palette, Toast & Clipboard
   ========================================================================== */

import { api } from './api.js';

export const I18n = window.HandoffI18n || {
  getLang: () => 'zh',
  setLang: () => {},
  t: (k) => k,
  applyDom: () => {},
  onChange: () => {},
};

export const t = (key, vars) => I18n.t(key, vars);

export const $ = (id) => document.getElementById(id);

export const SWATCH_PALETTE = [
  { color: '#5b6ad0', name: '靛蓝' },
  { color: '#10b981', name: '翠绿' },
  { color: '#d97706', name: '琥珀' },
  { color: '#e15b78', name: '玫瑰' },
  { color: '#7c3aed', name: '紫罗兰' },
  { color: '#0284c7', name: '天青' },
  { color: '#ea580c', name: '陶橙' },
  { color: '#475569', name: '石墨灰' },
];

export const SWATCH_COLORS = SWATCH_PALETTE.map((item) => item.color);

// Curated low-saturation 8-color avatar palette for accounts without a custom color
export const AVATAR_PALETTE = [
  '#5b6ad0', // Indigo
  '#10b981', // Emerald
  '#8b5cf6', // Violet
  '#e69138', // Amber
  '#e15b78', // Rose
  '#0d9488', // Teal
  '#0284c7', // Sky
  '#4f6d9a', // Slate Blue
];

export const DEFAULT_AUTO_NOTES = new Set([
  '通过官方登录自动保存独立会话',
  '自动保存独立会话',
  'saved isolated session via official login',
  'auto-saved isolated session',
]);

export const ICON_BROWSER_EDGE = '<svg class="browser-svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M19.5 14.5A8.5 8.5 0 1 1 12 3.5c4.2 0 7.6 2.8 8.3 6.6.3 1.7-1 3.4-2.8 3.4h-6.8a3.2 3.2 0 0 0 0 6.4c1.6 0 3.2-.6 4.4-1.6"/><circle cx="12" cy="11.5" r="2.2"/></svg>';
export const ICON_BROWSER_CHROME = '<svg class="browser-svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="3.5"/><path d="M12 8.5h8.2M8.9 13.7 4.8 6.6M15.1 13.7l-4.1 7.1"/></svg>';

export function isDefaultAccountColor(color) {
  const raw = String(color || '').trim().toLowerCase();
  return !raw || raw === '#2563eb' || raw === '#1677ff' || raw === '#3b82f6';
}

export function buildAvatarColorMap(accounts) {
  const map = new Map();
  const used = new Set();
  const list = [...(accounts || [])].sort((a, b) => String(a.id || '').localeCompare(String(b.id || '')));
  for (const acc of list) {
    if (!isDefaultAccountColor(acc.color)) {
      map.set(acc.id, acc.color);
      continue;
    }
    const seed = String(acc.id || acc.label || acc.email || 'handoff');
    let h = 2166136261;
    for (let i = 0; i < seed.length; i += 1) {
      h ^= seed.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    let idx = (h >>> 0) % AVATAR_PALETTE.length;
    for (let step = 0; step < AVATAR_PALETTE.length; step += 1) {
      const candidate = AVATAR_PALETTE[(idx + step) % AVATAR_PALETTE.length];
      if (!used.has(candidate)) {
        idx = (idx + step) % AVATAR_PALETTE.length;
        break;
      }
    }
    const chosen = AVATAR_PALETTE[idx];
    used.add(chosen);
    map.set(acc.id, chosen);
  }
  return map;
}

export function resolveAccountAvatarColor(acc, colorMap) {
  if (colorMap && acc && colorMap.has(acc.id)) return colorMap.get(acc.id);
  if (acc && !isDefaultAccountColor(acc.color)) return acc.color;
  const seed = String((acc && (acc.id || acc.label || acc.email)) || 'handoff');
  let h = 2166136261;
  for (let i = 0; i < seed.length; i += 1) {
    h ^= seed.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return AVATAR_PALETTE[(h >>> 0) % AVATAR_PALETTE.length];
}

export function isDefaultAutoNote(notes) {
  const s = String(notes || '').trim();
  if (!s) return true;
  return DEFAULT_AUTO_NOTES.has(s) || DEFAULT_AUTO_NOTES.has(s.toLowerCase());
}

export function codeLabel(name) {
  if (!name) return '';
  return name === '@terminal' ? t('code.terminal') : name;
}

// First visible character for avatars; safe for empty / whitespace-only strings.
export function initialOf(...candidates) {
  for (const c of candidates) {
    const s = String(c ?? '').trim();
    if (s) return s.charAt(0).toUpperCase();
  }
  return '?';
}

export function esc(str) {
  return String(str ?? '').replace(/[&<>"']/g, (m) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[m]));
}

export function parseTagsInput(raw) {
  const parts = String(raw || '')
    .split(/[,，\s]+/)
    .map((s) => s.trim())
    .filter(Boolean);
  const seen = new Set();
  const out = [];
  for (const tag of parts) {
    if (!seen.has(tag)) {
      seen.add(tag);
      out.push(tag);
    }
  }
  return out;
}

export function appendTagToInput(inputId, tag) {
  const input = $(inputId);
  if (!input) return;
  const current = parseTagsInput(input.value);
  if (!current.includes(tag)) current.push(tag);
  input.value = current.join(', ');
  input.focus();
}

export function formatTotp(code) {
  const s = String(code || '').replace(/\s+/g, '');
  if (s.length === 6) return `${s.slice(0, 3)} ${s.slice(3)}`;
  return s;
}

export function toast(msg, type = 'info') {
  const wrap = $('toastContainer');
  if (!wrap) return;
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => {
    el.style.opacity = '0';
    el.style.transform = 'translateY(8px)';
    el.style.transition = 'opacity 0.2s, transform 0.2s';
    setTimeout(() => el.remove(), 220);
  }, 3400);
}

export async function copyPlainText(text, successMsg, triggerBtn = null) {
  let copied = false;
  // 1. Modern Clipboard API
  if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
    try {
      await navigator.clipboard.writeText(text);
      copied = true;
    } catch {
      copied = false;
    }
  }
  // 2. Fallback: offscreen textarea + document.execCommand('copy')
  if (!copied) {
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.top = '-9999px';
      ta.style.left = '-9999px';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      copied = document.execCommand('copy');
      document.body.removeChild(ta);
    } catch {
      copied = false;
    }
  }
  // 3. Fallback: Native OS clipboard via local backend (100% reliable in WebView2)
  if (!copied) {
    try {
      await api('/api/clipboard', {
        method: 'POST',
        body: JSON.stringify({ text }),
      });
      copied = true;
    } catch {
      copied = false;
    }
  }

  if (copied) {
    toast(successMsg || t('toast.copied_clip'), 'success');
    if (triggerBtn && triggerBtn.classList.contains('code-copy-btn')) {
      triggerBtn.classList.add('is-copied');
      clearTimeout(triggerBtn._copiedTimer);
      triggerBtn._copiedTimer = setTimeout(() => triggerBtn.classList.remove('is-copied'), 1600);
    } else if (triggerBtn) {
      const prev = triggerBtn.textContent;
      triggerBtn.textContent = t('common.copied');
      setTimeout(() => {
        triggerBtn.textContent = prev;
      }, 1600);
    }
  } else {
    toast(t('toast.copy_fail'), 'error');
  }
}

export async function withButtonBusy(btn, busyText, fn) {
  if (!btn) return fn();
  if (btn.disabled) return;
  const origHtml = btn.innerHTML;
  btn.disabled = true;
  if (busyText) btn.textContent = busyText;
  try {
    return await fn();
  } finally {
    if (btn.isConnected) {
      btn.disabled = false;
      btn.innerHTML = origHtml;
    }
  }
}

export function renderColorSwatches(selected) {
  const wrap = $('colorSwatches');
  if (!wrap) return;
  const current = selected || SWATCH_PALETTE[0].color;
  $('accColor').value = current;
  wrap.innerHTML = SWATCH_PALETTE.map(
    ({ color, name }) => `<button type="button" class="swatch swatch-v29 ${color.toLowerCase() === current.toLowerCase() ? 'active' : ''}" data-color="${color}" style="background:${color}" title="${name}" aria-label="${name}"></button>`
  ).join('');
  wrap.querySelectorAll('.swatch').forEach((btn) => {
    btn.addEventListener('click', () => {
      const col = btn.dataset.color;
      $('accColor').value = col;
      $('drawerAvatar').style.background = col;
      wrap.querySelectorAll('.swatch').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
    });
  });
}
