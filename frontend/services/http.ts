const API_BASE_URL = import.meta.env.VITE_API_BASE_URL as string;

export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(status: number, detail: unknown) {
    super(typeof detail === 'string' ? detail : `Request failed with status ${status}`);
    this.status = status;
    this.detail = detail;
  }
}

/** The message to show a user for a failed request. */
export function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    if (typeof err.detail === 'string') return err.detail;
    // FastAPI validation errors: [{ msg, loc, ... }]
    if (Array.isArray(err.detail) && typeof err.detail[0]?.msg === 'string') return err.detail[0].msg;
  }
  return fallback;
}

let onUnauthorized: (() => void) | null = null;

export function setUnauthorizedHandler(handler: (() => void) | null) {
  onUnauthorized = handler;
}

let getToken: (() => string | null) | null = null;

export function setTokenGetter(getter: (() => string | null) | null) {
  getToken = getter;
}

// Exchanges the stored refresh token for a new access token. Resolves to the
// new access token, or null if the session can't be renewed.
let refreshSession: (() => Promise<string | null>) | null = null;

export function setSessionRefresher(refresher: (() => Promise<string | null>) | null) {
  refreshSession = refresher;
}

// Several requests can hit 401 at once when a token expires; they share one refresh.
let refreshInFlight: Promise<string | null> | null = null;

function refreshOnce(): Promise<string | null> {
  if (!refreshSession) return Promise.resolve(null);
  if (!refreshInFlight) {
    refreshInFlight = refreshSession()
      .catch(() => null)
      .finally(() => {
        refreshInFlight = null;
      });
  }
  return refreshInFlight;
}

interface ApiFetchOptions {
  method?: 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE';
  body?: unknown;
  auth?: boolean; // defaults to true
}

function send(path: string, options: ApiFetchOptions, token: string | null): Promise<Response> {
  const { method = 'GET', body } = options;
  const headers: Record<string, string> = {};
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }
  return fetch(`${API_BASE_URL}${path}`, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
}

export async function apiFetch<T>(path: string, options: ApiFetchOptions = {}): Promise<T> {
  const { auth = true } = options;

  let response = await send(path, options, auth ? getToken?.() ?? null : null);

  if (response.status === 401 && auth) {
    // The access token has probably expired: renew it once and retry.
    const renewed = await refreshOnce();
    if (renewed) {
      response = await send(path, options, renewed);
    }
    if (response.status === 401) {
      onUnauthorized?.();
    }
  }

  if (!response.ok) {
    let detail: unknown;
    try {
      const data = await response.json();
      detail = data?.detail ?? data;
    } catch {
      detail = response.statusText;
    }
    throw new ApiError(response.status, detail);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}
