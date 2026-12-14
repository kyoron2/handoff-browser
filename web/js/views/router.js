/* ==========================================================================
   OAuth Link Router View — Windows Default Browser Registration & Rules
   ========================================================================== */

import { api } from '../core/api.js';
import { clearDirty, snapshotFields, refreshState } from '../core/state.js';
import { $, t, toast, withButtonBusy } from '../core/utils.js';

export const DEFAULT_ROUTER_PATTERNS = [
  'accounts.google.com/o/oauth2',
  'accounts.google.com/v3/signin',
  'accounts.google.com/ServiceLogin',
].join('\n');

export async function saveRouterSettings() {
  const snap = snapshotFields(['setRouterFallback', 'setRouterPatterns']);
  try {
    await api('/api/settings', {
      method: 'POST',
      body: JSON.stringify({
        router_fallback_browser: $('setRouterFallback').value,
        router_patterns: $('setRouterPatterns').value,
      }),
    });
    clearDirty(snap);
    await refreshState();
    toast(t('toast.router_saved'), 'success');
  } catch (e) {
    toast(t('toast.save_fail', { msg: e.message }), 'error');
  }
}

export async function registerRouter(btn) {
  return withButtonBusy(btn, t('common.busy_registering'), async () => {
    try {
      await api('/api/router/register', {
        method: 'POST',
        body: JSON.stringify({ open_settings: true }),
      });
      toast(t('toast.router_registered'), 'success');
      refreshState();
    } catch (e) {
      toast(t('toast.router_reg_fail', { msg: e.message }), 'error');
    }
  });
}

export async function unregisterRouter(btn) {
  return withButtonBusy(btn, t('common.busy_unregistering'), async () => {
    try {
      await api('/api/router/unregister', { method: 'POST', body: JSON.stringify({}) });
      toast(t('toast.router_unregistered'), 'info');
      refreshState();
    } catch (e) {
      toast(t('toast.router_unreg_fail', { msg: e.message }), 'error');
    }
  });
}

export async function openRouterSettings() {
  try {
    await api('/api/router/open-settings', { method: 'POST', body: JSON.stringify({}) });
    toast(t('toast.router_settings_opened'), 'success');
  } catch (e) {
    toast(e.message, 'error');
  }
}

export async function testRouterPopup(btn) {
  return withButtonBusy(btn, t('common.busy_popping'), async () => {
    try {
      await api('/api/router/test', { method: 'POST', body: JSON.stringify({}) });
      toast(t('toast.router_test_ok'), 'success');
    } catch (e) {
      toast(t('toast.router_test_fail', { msg: e.message }), 'error');
    }
  });
}
