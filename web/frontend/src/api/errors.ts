/**
 * 统一错误展示（契约第六节第 10 条）：
 * - 界面上只出现后端 error.title 与 error.actions；
 * - 不认识的 code、旧接口的原始字符串、网络异常一律落到通用文案；
 * - 绝不把 code、异常原文、堆栈渲染上屏。
 */
import type { HealthAction } from '../types/health';

export const GENERIC_ERROR_TITLE = '出了点问题，可以导出诊断发给我们';

export const GENERIC_ERROR_ACTIONS: HealthAction[] = [
  { kind: 'export_diagnostics', label: '导出诊断' },
];

/** 与 modules/user_messages.py 对齐的错误码全集（含别名）。不在表里的 code 视为未映射。 */
export const KNOWN_ERROR_CODES = new Set<string>([
  'FDA_DENIED',
  'FDA_TIMEOUT',
  'FDA_MISMATCH',
  'ACCOUNT_MISMATCH',
  'NO_WECHAT_LOGIN',
  'KEY_ABSENT',
  'KEY_PARTIAL',
  'SHADOW_ATTACH_FAILED',
  'SHADOW_TIMEOUT',
  'SHADOW_KEY_MISMATCH',
  'SIGNATURE_CHANGED',
  'DATA_ROOT_NOT_FOUND',
  'PORT_IN_USE',
  'DB_LOCKED',
  'NO_LLDB',
  'WECHAT_NOT_INSTALLED',
  'WECHAT_OUTDATED',
  'DISK_SPACE_LOW',
  'MACOS_OUTDATED',
  'PERMISSION_DENIED',
  'FDA_PERMISSION_STALE',
  'NO_ACCOUNT_DB',
  'CAPTURE_TIMEOUT',
  'HMAC_MISMATCH',
  'SIGNATURE_TAMPERED',
  'WXKEY_SETUP_FAILED',
  'SETUP_42_FAILED',
  'APP_LOCKED',
  'AI_DISABLED',
  'AI_NOT_CONFIGURED',
  'AUTH_FAILED',
  'GENERAL_RETRYABLE',
  'INVALID_ARGUMENT',
  'METHOD_NOT_ALLOWED',
  'NOT_FOUND',
  'REQUEST_TOO_LARGE',
  'SCOPE_DENIED',
  'SERVICE_UNAVAILABLE',
  'SYNC_FAILED',
  'UNSUPPORTED_MEDIA_TYPE',
]);

const RAW_TOKENS =
  /traceback|exception|errno|eperm|eacces|enoent|null|undefined|nan\b|error|stack|sqlite|json|http|\bat\s+\S+\s*\(|\/users\/|\\n|0x[0-9a-f]+|[{}<>]/i;

/**
 * 判断一段后端给的文字能不能直接给用户看：
 * 必须含中文、≤40 字、不含英文单词串（≥3 个连续字母）、不含异常/路径/代码痕迹。
 */
export function isSafeUserText(text: unknown): text is string {
  if (typeof text !== 'string') return false;
  const s = text.trim();
  if (!s || s.length > 40) return false;
  if (!/[一-鿿]/.test(s)) return false;
  if (RAW_TOKENS.test(s)) return false;
  if (/[A-Za-z_]{3,}/.test(s)) return false;
  return true;
}

const ACTION_ID_ALIASES: Record<string, HealthAction['kind']> = {
  open_settings: 'open_settings',
  open_fda_settings: 'open_settings',
  open_privacy_settings: 'open_settings',
  open_wechat: 'open_wechat',
  switch_account: 'switch_account',
  repair_data_root: 'repair_data_root',
  get_key: 'get_key',
  refetch_key: 'get_key',
  retry: 'retry',
  recheck: 'retry',
  export_diagnostics: 'export_diagnostics',
  dismiss: 'none',
  none: 'none',
};

/** 把后端给的动作规范成前端能执行的动作；认不出的动作直接丢掉（不出现点了没反应的按钮）。 */
export function normalizeActions(raw: unknown): HealthAction[] {
  if (!Array.isArray(raw)) return [];
  const out: HealthAction[] = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    const obj = item as Record<string, unknown>;
    const rawKind = String(obj.kind || obj.id || '').trim().toLowerCase();
    let kind = ACTION_ID_ALIASES[rawKind];
    const url = typeof obj.url === 'string' ? obj.url : '';
    if (!kind && rawKind.startsWith('open_') && url.startsWith('x-apple.systempreferences:')) {
      kind = 'open_settings';
    }
    if (!kind) continue;
    const label = isSafeUserText(obj.label) ? obj.label.trim() : '';
    if (!label) continue;
    out.push({
      kind,
      label,
      url: url || undefined,
      wxid: typeof obj.wxid === 'string' ? obj.wxid : undefined,
      primary: obj.primary === true,
    });
  }
  return out;
}

export interface UserFacingError {
  title: string;
  actions: HealthAction[];
  known: boolean;
  /** 后端错误码（仅已知 code 才带）。 */
  code?: string;
  /** 补充说明（仅已知 code、且通过安全检查才带）。 */
  detail?: string;
}

/**
 * 补充说明比标题宽松：允许出现产品名（如 Workbuddy/Claude），但同样必须含中文、≤80 字、
 * 不含异常/路径/代码痕迹。
 */
export function isSafeUserDetail(text: unknown): text is string {
  if (typeof text !== 'string') return false;
  const s = text.trim();
  if (!s || s.length > 80) return false;
  if (!/[一-鿿]/.test(s)) return false;
  if (RAW_TOKENS.test(s)) return false;
  return true;
}

/** 解析 4xx/5xx 响应体为可上屏的错误。 */
export function explainErrorBody(body: unknown): UserFacingError {
  const envelope = body && typeof body === 'object' ? (body as Record<string, unknown>).error : undefined;
  if (envelope && typeof envelope === 'object') {
    const e = envelope as Record<string, unknown>;
    const code = String(e.code || '').trim().toUpperCase();
    if (code && KNOWN_ERROR_CODES.has(code) && isSafeUserText(e.title)) {
      const detail = isSafeUserDetail(e.detail) ? e.detail.trim() : undefined;
      return { title: e.title.trim(), actions: normalizeActions(e.actions), known: true, code, detail };
    }
    return { title: GENERIC_ERROR_TITLE, actions: GENERIC_ERROR_ACTIONS, known: false };
  }
  // 旧接口：error 是一句话字符串。只有干净的中文短句才放行，原始异常一律走通用文案。
  if (isSafeUserText(envelope)) {
    return { title: envelope.trim(), actions: [], known: true };
  }
  return { title: GENERIC_ERROR_TITLE, actions: GENERIC_ERROR_ACTIONS, known: false };
}
