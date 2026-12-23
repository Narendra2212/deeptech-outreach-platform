/* API client and shared formatting.
 *
 * Money is never parsed to a Number.
 * ----------------------------------
 * The API returns monetary values as strings on purpose: JSON has no decimal
 * type and JavaScript numbers are IEEE-754 doubles, so `parseFloat("70000.10")`
 * loses the exactness the database and the Python engine maintain. Every
 * formatter here works on the string. If you need arithmetic in the browser,
 * ask the API for the computed figure instead of calculating it.
 */

const KEY_STORAGE = 'aerora.apiKey';

export function getApiKey() {
  return sessionStorage.getItem(KEY_STORAGE) ?? '';
}

export function setApiKey(key) {
  sessionStorage.setItem(KEY_STORAGE, key ?? '');
}

const TOKEN_STORAGE = 'aerora.token';

/** A signed-in person's session. Kept until the tab closes, like the key. */
export function setToken(token) {
  sessionStorage.setItem(TOKEN_STORAGE, token);
}

let signedInAs = null;

/** Told by the shell who is signed in, so nobody is asked to type their name. */
export function setSignedInAs(name) {
  signedInAs = name;
}

export function clearApiKey() {
  sessionStorage.removeItem(TOKEN_STORAGE);
  sessionStorage.removeItem(KEY_STORAGE);
  sessionStorage.removeItem(OPERATOR_STORAGE);
}

const OPERATOR_STORAGE = 'aerora.operator';

/** Who is making a change, recorded against approvals and credential writes.
 *
 * For a signed-in person this is their account, and the server uses that whatever
 * is sent. With the shared key it is asked once per session and is only a claim.
 */
export function operator() {
  if (signedInAs) return signedInAs;
  let who = sessionStorage.getItem(OPERATOR_STORAGE);
  if (!who) {
    who =
      window.prompt('Your name or email, recorded against this action:')?.trim() ||
      'unknown';
    sessionStorage.setItem(OPERATOR_STORAGE, who);
  }
  return who;
}

export class ApiError extends Error {
  constructor(status, detail) {
    super(detail || `Request failed (${status})`);
    this.status = status;
    this.detail = detail;
  }
}

async function request(path, { method = 'GET', body, query, blob, file } = {}) {
  const url = new URL(path, window.location.origin);
  if (query) {
    for (const [k, v] of Object.entries(query)) {
      if (v !== undefined && v !== null && v !== '') url.searchParams.set(k, v);
    }
  }

  const headers = { Accept: 'application/json' };
  const apiKey = getApiKey();
  const token = sessionStorage.getItem(TOKEN_STORAGE);
  if (token) headers.Authorization = `Bearer ${token}`;
  else if (apiKey) headers['X-API-Key'] = apiKey;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (file) headers['Content-Type'] = 'application/octet-stream';

  const response = await fetch(url, {
    method,
    headers,
    body: file ?? (body === undefined ? undefined : JSON.stringify(body)),
  });

  if (response.status === 204) return null;
  if (response.ok && blob) return response.blob();

  let payload = null;
  const text = await response.text();
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = { detail: text };
    }
  }

  if (!response.ok) {
    const raw = payload?.detail ?? payload;
    // Validation errors arrive as a list, one entry per field.
    const detail = Array.isArray(raw)
      ? raw.map((e) => `${(e.loc ?? []).slice(1).join(' ')}: ${e.msg}`).join('; ')
      : raw;
    throw new ApiError(
      response.status,
      typeof detail === 'string' ? detail : JSON.stringify(detail ?? {}),
    );
  }

  return payload;
}

export const api = {
  get: (path, query) => request(path, { query }),
  post: (path, body, query) => request(path, { method: 'POST', body, query }),
  put: (path, body) => request(path, { method: 'PUT', body }),
  patch: (path, body) => request(path, { method: 'PATCH', body }),
  file: (path, method) => request(path, { blob: true, method }),
  upload: (path, file, query) => request(path, { method: 'POST', file, query }),
  del: (path, query) => request(path, { method: 'DELETE', query }),
};

/* -- formatting ---------------------------------------------------------- */

/** Format a decimal string as currency without converting it to a Number. */
export function money(value, currency = '') {
  if (value === null || value === undefined || value === '') return '—';

  const text = String(value);
  const negative = text.startsWith('-');
  const unsigned = negative ? text.slice(1) : text;
  const [whole, fraction] = unsigned.split('.');

  // Group the integer part by hand; Intl.NumberFormat would require a Number.
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  const rendered = fraction ? `${grouped}.${fraction}` : grouped;

  return `${negative ? '-' : ''}${currency ? currency + ' ' : ''}${rendered}`;
}

/** Format a decimal ratio string as a percentage. */
export function percent(value, places = 1) {
  if (value === null || value === undefined || value === '') return '—';
  // Display only, so a Number is acceptable here; the authoritative value
  // stays a string on the record.
  const asNumber = Number(value);
  if (Number.isNaN(asNumber)) return String(value);
  const sign = asNumber >= 0 ? '+' : '';
  return `${sign}${(asNumber * 100).toFixed(places)}%`;
}

export function date(value) {
  if (!value) return '—';
  return String(value).slice(0, 10);
}

export function dateTime(value) {
  if (!value) return '—';
  return String(value).replace('T', ' ').slice(0, 16);
}

export function escapeHtml(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

/** Render a review status as a coloured pill. */
export function statusPill(status) {
  const map = {
    approved: 'ok',
    draft: 'neutral',
    under_review: 'warn',
    rejected: 'bad',
    sent: 'ok',
    reserved: 'warn',
    failed_safe: 'bad',
    cancelled: 'neutral',
    ambiguous: 'bad',
  };
  const tone = map[String(status)] ?? 'neutral';
  return `<span class="pill ${tone}">${escapeHtml(status)}</span>`;
}
