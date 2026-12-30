/* API client and exact decimal formatting.
 *
 * Monetary values are returned as strings by the FastAPI backend and NEVER
 * parsed to IEEE-754 Numbers for arithmetic. Every formatter operates on
 * strings directly.
 */

const KEY_STORAGE = 'aerora.apiKey';
const TOKEN_STORAGE = 'aerora.token';
const OPERATOR_STORAGE = 'aerora.operator';

let signedInAs: string | null = null;

export function getApiKey(): string {
  return sessionStorage.getItem(KEY_STORAGE) ?? '';
}

export function setApiKey(key: string): void {
  sessionStorage.setItem(KEY_STORAGE, key ?? '');
}

export function getToken(): string {
  return sessionStorage.getItem(TOKEN_STORAGE) ?? '';
}

export function setToken(token: string): void {
  sessionStorage.setItem(TOKEN_STORAGE, token);
}

export function setSignedInAs(name: string | null): void {
  signedInAs = name;
}

export function clearSession(): void {
  sessionStorage.removeItem(TOKEN_STORAGE);
  sessionStorage.removeItem(KEY_STORAGE);
  sessionStorage.removeItem(OPERATOR_STORAGE);
  signedInAs = null;
}

export function getOperator(): string {
  if (signedInAs) return signedInAs;
  const saved = sessionStorage.getItem(OPERATOR_STORAGE);
  if (saved) return saved;
  return 'operator';
}

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail || `Request failed (${status})`);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

interface RequestOptions {
  method?: string;
  body?: unknown;
  query?: Record<string, string | number | boolean | null | undefined>;
  blob?: boolean;
  file?: BodyInit;
  idempotencyKey?: string;
}

async function request<T = unknown>(
  path: string,
  { method = 'GET', body, query, blob, file, idempotencyKey }: RequestOptions = {},
): Promise<T> {
  const url = new URL(path, window.location.origin);
  if (query) {
    for (const [k, v] of Object.entries(query)) {
      if (v !== undefined && v !== null && v !== '') {
        url.searchParams.set(k, String(v));
      }
    }
  }

  const headers: Record<string, string> = { Accept: 'application/json' };
  const token = getToken();
  const apiKey = getApiKey();
  if (token) headers.Authorization = `Bearer ${token}`;
  else if (apiKey) headers['X-API-Key'] = apiKey;
  if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (file && !(file instanceof FormData)) {
    headers['Content-Type'] = 'application/octet-stream';
  }

  const response = await fetch(url, {
    method,
    headers,
    body: file ?? (body === undefined ? undefined : JSON.stringify(body)),
  });

  if (response.status === 204) return null as T;
  if (response.ok && blob) return (await response.blob()) as T;

  let payload: unknown = null;
  const text = await response.text();
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = { detail: text };
    }
  }

  if (!response.ok) {
    const raw =
      payload && typeof payload === 'object' && 'detail' in payload
        ? (payload as { detail: unknown }).detail
        : payload;
    const detail = Array.isArray(raw)
      ? raw
          .map((e: { loc?: string[]; msg?: string }) =>
            `${(e.loc ?? []).slice(1).join(' ')}: ${e.msg ?? ''}`.trim(),
          )
          .join('; ')
      : typeof raw === 'string'
        ? raw
        : JSON.stringify(raw ?? {});
    throw new ApiError(response.status, detail);
  }

  return payload as T;
}

export const api = {
  get: <T = any>(path: string, query?: RequestOptions['query']) =>
    request<T>(path, { query }),
  post: <T = any>(
    path: string,
    body?: unknown,
    query?: RequestOptions['query'],
    extra?: { idempotencyKey?: string },
  ) => request<T>(path, { method: 'POST', body, query, idempotencyKey: extra?.idempotencyKey }),
  put: <T = any>(path: string, body?: unknown) =>
    request<T>(path, { method: 'PUT', body }),
  patch: <T = any>(path: string, body?: unknown) =>
    request<T>(path, { method: 'PATCH', body }),
  file: (path: string, method = 'GET') =>
    request<Blob>(path, { blob: true, method }),
  upload: <T = any>(path: string, file: BodyInit, query?: RequestOptions['query']) =>
    request<T>(path, { method: 'POST', file, query }),
  del: <T = any>(path: string, query?: RequestOptions['query']) =>
    request<T>(path, { method: 'DELETE', query }),
};

/* -- Formatting helpers -------------------------------------------------- */

export function formatMoney(value: unknown, currency = ''): string {
  if (value === null || value === undefined || value === '') return '—';
  const text = String(value);
  const negative = text.startsWith('-');
  const unsigned = negative ? text.slice(1) : text;
  const [whole, fraction] = unsigned.split('.');
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  const rendered = fraction ? `${grouped}.${fraction}` : grouped;
  return `${negative ? '-' : ''}${currency ? `${currency} ` : ''}${rendered}`;
}

export function formatPercent(value: unknown, places = 1): string {
  if (value === null || value === undefined || value === '') return '—';
  const n = Number(value);
  if (Number.isNaN(n)) return String(value);
  const sign = n >= 0 ? '+' : '';
  return `${sign}${(n * 100).toFixed(places)}%`;
}

export function formatDate(value: unknown): string {
  if (!value) return '—';
  return String(value).slice(0, 10);
}

export function formatDateTime(value: unknown): string {
  if (!value) return '—';
  return String(value).replace('T', ' ').slice(0, 16);
}

export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
