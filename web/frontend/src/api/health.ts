import { apiGet, apiPost } from './client';
import type {
  DiagnosticsExportResponse,
  HealthAction,
  HealthResponse,
  RepairDataRootResponse,
} from '../types/health';

export const FDA_SETTINGS_URL =
  'x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles';

export function fetchHealth(): Promise<HealthResponse> {
  return apiGet<HealthResponse>(`/api/health?_=${Date.now()}`);
}

interface NativeBridge {
  postMessage: (payload: { kind: string; url: string }) => void;
}

function nativeWorkbenchBridge(): NativeBridge | null {
  if (typeof window === 'undefined') return null;
  const wk = (window as unknown as { webkit?: { messageHandlers?: { workbench?: NativeBridge } } }).webkit;
  const handler = wk?.messageHandlers?.workbench;
  return handler && typeof handler.postMessage === 'function' ? handler : null;
}

/**
 * open_settings / open_wechat（契约第六节第 7 条）：
 * 优先交给桌面壳原生桥（会打开设置页 + 弹拖拽浮层 + 每秒检测）；浏览器里打开时回落到后端 open。
 */
export async function openExternal(kind: 'open_settings' | 'open_wechat', url = ''): Promise<'native' | 'server'> {
  const finalUrl = url || (kind === 'open_settings' ? FDA_SETTINGS_URL : '');
  const bridge = nativeWorkbenchBridge();
  if (bridge) {
    try {
      bridge.postMessage({ kind, url: finalUrl });
      return 'native';
    } catch {
      // 原生桥异常时回落到后端
    }
  }
  await apiPost('/api/actions/open', { kind, url: finalUrl });
  return 'server';
}

export function repairDataRoot(): Promise<RepairDataRootResponse> {
  return apiPost<RepairDataRootResponse>('/api/repair/data_root', {});
}

export function exportDiagnostics(): Promise<DiagnosticsExportResponse> {
  return apiPost<DiagnosticsExportResponse>('/api/diagnostics/export', {});
}

/** 把保存路径改成给人看的说法：桌面上的直接说"桌面"，其它路径把家目录缩成 ~。 */
export function describeSavedPath(path?: string): string {
  const p = String(path || '').trim();
  if (!p) return '桌面';
  const name = p.split('/').filter(Boolean).pop() || '';
  if (/\/Desktop\/[^/]+$/.test(p)) return `桌面「${name}」`;
  return p.replace(/^\/Users\/[^/]+/, '~');
}

export function actionKey(a: HealthAction): string {
  return `${a.kind}:${a.label}`;
}
