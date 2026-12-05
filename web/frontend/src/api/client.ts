let authTokenMemory = '';
let onLockedHandler: (() => void) | null = null;

export function setAuthToken(token: string) {
  authTokenMemory = token;
}

export function getAuthToken(): string {
  return authTokenMemory;
}

export function registerLockedHandler(cb: (() => void) | null) {
  onLockedHandler = cb;
}

export class ApiError extends Error {
  status: number;
  locked: boolean;

  constructor(message: string, status: number, locked = false) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.locked = locked;
  }
}

export async function apiRequest<T = Record<string, unknown>>(
  url: string,
  options: RequestInit = {},
): Promise<T> {
  const headers: Record<string, string> = {
    ...(options.headers as Record<string, string> | undefined),
  };
  if (authTokenMemory) {
    headers['X-Workbench-Token'] = authTokenMemory;
  }
  if (options.method === 'POST' && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json';
  }

  const resp = await fetch(url, {
    cache: 'no-store',
    ...options,
    headers,
  });

  if (resp.status === 423) {
    onLockedHandler?.();
    throw new ApiError('工作台已锁定，请先解锁', 423, true);
  }

  const text = await resp.text();
  let parsed: Record<string, unknown> = {};
  if (text) {
    try {
      parsed = JSON.parse(text) as Record<string, unknown>;
    } catch {
      if (!resp.ok) {
        throw new ApiError(`请求失败 (${resp.status})`, resp.status);
      }
    }
  }

  if (!resp.ok) {
    const errMsg =
      (typeof parsed.error === 'string' && parsed.error) ||
      `请求异常 (${resp.status})`;
    throw new ApiError(errMsg, resp.status);
  }

  return parsed as unknown as T;
}

export function apiGet<T = Record<string, unknown>>(url: string): Promise<T> {
  return apiRequest<T>(url, { method: 'GET' });
}

export function apiPost<T = Record<string, unknown>>(
  url: string,
  body: Record<string, unknown> = {},
): Promise<T> {
  return apiRequest<T>(url, {
    method: 'POST',
    body: JSON.stringify(body),
  });
}
