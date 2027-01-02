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
    const codeUpper = String(data.code || '').toUpperCase();
    if ((res.status === 409 || res.status === 502) && codeUpper === 'PROXY_UNREACHABLE' && !opts._proxyFallbackRetried) {
      const target = data.host_port || data.proxy || '';
      const msg = `本地代理 ${target} 未运行或无法连接。\n\n是否忽略代理，改用直连启动独立窗口？`;
      if (typeof window !== 'undefined' && typeof window.confirm === 'function' && window.confirm(msg)) {
        let nextBody = {};
        if (typeof rest.body === 'string' && rest.body.trim()) {
          try {
            nextBody = JSON.parse(rest.body);
          } catch {
            nextBody = {};
          }
        }
        nextBody.allow_direct_fallback = true;
        return api(url, {
          ...opts,
          _proxyFallbackRetried: true,
          body: JSON.stringify(nextBody),
        });
      }
    }
    const err = new Error(data.error || translate('toast.request_fail', { status: res.status }));
    err.status = res.status;
    err.code = data.code || '';
    err.data = data;
    throw err;
  }
  return data;
}

/**
 * Authenticated file download via fetch + Blob (never leaks X-Handoff-Token in URL).
 */
export async function downloadWithAuth(url, filename) {
  const headers = {};
  const token = getApiToken();
  if (token && String(url).startsWith('/api/')) headers['X-Handoff-Token'] = token;

  let res;
  try {
    res = await fetch(url, { method: 'GET', headers });
  } catch {
    throw new Error(translate('toast.network_error'));
  }
  if (!res.ok) {
    let msg = translate('toast.request_fail', { status: res.status });
    try {
      const errData = await res.json();
      if (errData && errData.error) msg = errData.error;
    } catch {}
    throw new Error(msg);
  }
  const blob = await res.blob();
  const objUrl = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = objUrl;
  a.download = filename || 'download';
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(objUrl), 2000);
}
