import { explainErrorBody, GENERIC_ERROR_ACTIONS, GENERIC_ERROR_TITLE } from './errors';
import type { HealthAction } from '../types/health';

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

/**
 * 接口错误：message 永远等于可上屏的 title（人话），不携带 code / 异常原文。
 */
export class ApiError extends Error {
  status: number;
  locked: boolean;
  title: string;
  actions: HealthAction[];
  known: boolean;
  code: string;
  detail: string;

  constructor(
    title: string,
    status: number,
    actions: HealthAction[] = [],
    known = true,
    locked = false,
    code = '',
    detail = '',
  ) {
    super(title);
    this.name = 'ApiError';
    this.status = status;
    this.locked = locked;
    this.title = title;
    this.actions = actions;
    this.known = known;
    this.code = code;
    this.detail = detail;
  }
}

/** 任意错误 → 能给用户看的一句话。非接口错误（网络断开等）用调用方给的人话兜底。 */
export function errorTitle(err: unknown, fallback = GENERIC_ERROR_TITLE): string {
  if (err instanceof ApiError) return err.title;
  return fallback || GENERIC_ERROR_TITLE;
}

/** 任意错误 → 能给用户点的按钮（来自后端 error.actions）。 */
/** 标题 + 补充说明（有的话另起一行），给需要把话说全的地方用（如 AI 问答气泡）。 */
export function errorMessage(err: unknown, fallback = GENERIC_ERROR_TITLE): string {
  if (err instanceof ApiError) return err.detail ? `${err.title}\n${err.detail}` : err.title;
  return fallback || GENERIC_ERROR_TITLE;
}

export function errorActions(err: unknown): HealthAction[] {
  if (err instanceof ApiError) return err.actions;
  return [];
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
    throw new ApiError('工作台已锁定，先解锁再继续', 423, [], true, true);
  }

  const text = await resp.text();
  let parsed: Record<string, unknown> = {};
  let parsedOk = false;
  if (text) {
    try {
      parsed = JSON.parse(text) as Record<string, unknown>;
      parsedOk = true;
    } catch {
      parsedOk = false;
    }
  }

  if (!resp.ok) {
    if (!parsedOk) {
      throw new ApiError(GENERIC_ERROR_TITLE, resp.status, GENERIC_ERROR_ACTIONS, false);
    }
    const explained = explainErrorBody(parsed);
    throw new ApiError(
      explained.title,
      resp.status,
      explained.actions,
      explained.known,
      false,
      explained.code || '',
      explained.detail || '',
    );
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
