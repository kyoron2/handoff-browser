/* ==========================================================================
   Core API Client — Per-Session Token & Unified Fetch Wrapper
   ========================================================================== */

let apiTokenCache = null;

function translate(key, vars) {
  const i18n = window.HandoffI18n;
  return i18n && typeof i18n.t === 'function' ? i18n.t(key, vars) : key;
}

/**
 * Read the per-launch API token injected into <meta name="handoff-token">.
 */
export function getApiToken() {
  if (apiTokenCache === null) {
    const meta = document.querySelector('meta[name="handoff-token"]');
    apiTokenCache = (meta && meta.content) || '';
  }
  return apiTokenCache;
}

/**
 * Unified JSON API client with automatic X-Handoff-Token header & error handling.
 */
export async function api(url, opts = {}) {
  const { headers: extraHeaders, ...rest } = opts || {};
  const headers = { 'Content-Type': 'application/json', ...(extraHeaders || {}) };
  const token = getApiToken();
  if (token && String(url).startsWith('/api/')) headers['X-Handoff-Token'] = token;

  let res;
  try {
    res = await fetch(url, { ...rest, headers });
  } catch {
    throw new Error(translate('toast.network_error'));
  }

  let data = {};
  try {
    data = await res.json();
  } catch {
    data = {};
  }

  if (!res.ok) {
    throw new Error(data.error || translate('toast.request_fail', { status: res.status }));
  }
  return data;
}
