/**
 * 体检状态层（规范第三节 + 契约第六节第 7/8 条）。
 * - 只读后端 /api/health，不自行推断任何状态；
 * - 注册 window.__workbenchRefreshHealth 供桌面壳在权限生效后调用；
 * - 只在有红项时每 3 秒轮询，全绿即停；窗口重新获得焦点 / 同步结束 / 取钥匙结束时刷新。
 */
import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { apiPost, errorTitle } from '../api/client';
import { describeSavedPath, exportDiagnostics, fetchHealth, openExternal, repairDataRoot } from '../api/health';
import type { AccountItem, SessionItem, StatusResponse } from '../types/api';
import type { HealthAction, HealthActionKind, HealthResponse } from '../types/health';
import { collectDimensions, hasRedDimension } from '../components/health/healthModel';
import { useWorkbench } from './WorkbenchContext';

export const HEALTH_POLL_MS = 3000;
export const REPAIR_POLL_MS = 1000;

export type RepairPhase = 'idle' | 'locating' | 'syncing' | 'done' | 'error';

interface HealthContextValue {
  health: HealthResponse | null;
  /** 后端是否提供了体检接口（旧后端没有时整条隐藏，不瞎猜）。 */
  available: boolean;
  refreshHealth: () => Promise<void>;
  runAction: (action: HealthAction) => Promise<void>;
  busyKind: HealthActionKind | null;
  repairPhase: RepairPhase;
  exportingDiagnostics: boolean;
  runExportDiagnostics: () => Promise<void>;
  accountBannerDismissed: boolean;
  dismissAccountBanner: () => void;
}

const HealthContext = createContext<HealthContextValue | null>(null);

declare global {
  interface Window {
    __workbenchRefreshHealth?: () => void;
  }
}

function mismatchKey(h: HealthResponse | null): string {
  return `${h?.wechat?.logged_in_wxid || ''}->${h?.active_account?.wxid || ''}`;
}

const DISMISS_STORAGE_KEY = 'wx_workbench_f2_dismissed';

export const HealthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const {
    booting,
    isLocked,
    isSyncing,
    syncTick,
    accountVersion,
    keyWizardDoneTick,
    showToast,
    showError,
    openKeyWizard,
    applyExternalAccountSnapshot,
    reloadWorkbenchData,
    currentAccountWxid,
  } = useWorkbench();

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [available, setAvailable] = useState(false);
  const [busyKind, setBusyKind] = useState<HealthActionKind | null>(null);
  const [repairPhase, setRepairPhase] = useState<RepairPhase>('idle');
  const [exportingDiagnostics, setExportingDiagnostics] = useState(false);
  const [dismissedKey, setDismissedKey] = useState<string>(() => {
    try {
      return sessionStorage.getItem(DISMISS_STORAGE_KEY) || '';
    } catch {
      return '';
    }
  });
  const inflightRef = useRef<Promise<void> | null>(null);
  const healthRef = useRef<HealthResponse | null>(null);
  healthRef.current = health;
  const blocked = booting || isLocked;

  const refreshHealth = useCallback(async () => {
    if (inflightRef.current) return inflightRef.current;
    const job = (async () => {
      try {
        const data = await fetchHealth();
        const looksLikeHealth =
          Boolean(data) && typeof data === 'object' && (Boolean(data.summary) || collectDimensions(data).length > 0);
        setAvailable(looksLikeHealth);
        // 立即同步到 ref：修复流程等不到下一次渲染就要读最新的同步时间
        healthRef.current = looksLikeHealth ? data : null;
        setHealth(looksLikeHealth ? data : null);
      } catch {
        // 体检接口本身失败时保留上一份结果，不在界面上编造状态
      } finally {
        inflightRef.current = null;
      }
    })();
    inflightRef.current = job;
    return job;
  }, []);

  // 首次与解锁后检测一次
  useEffect(() => {
    if (blocked) return;
    void refreshHealth();
  }, [blocked, refreshHealth]);

  // 全局刷新入口：桌面壳检测到权限生效后调用
  useEffect(() => {
    window.__workbenchRefreshHealth = () => {
      void refreshHealth();
    };
    return () => {
      delete window.__workbenchRefreshHealth;
    };
  }, [refreshHealth]);

  // 窗口重新获得焦点 / 回到前台
  useEffect(() => {
    if (blocked) return;
    const onFocus = () => void refreshHealth();
    const onVisible = () => {
      if (document.visibilityState === 'visible') void refreshHealth();
    };
    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      window.removeEventListener('focus', onFocus);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [blocked, refreshHealth]);

  // 同步结束（成功计数或同步态落下）、取钥匙结束、账号切换后
  const prevSyncingRef = useRef(isSyncing);
  useEffect(() => {
    const wasSyncing = prevSyncingRef.current;
    prevSyncingRef.current = isSyncing;
    if (wasSyncing && !isSyncing && !blocked) void refreshHealth();
  }, [isSyncing, blocked, refreshHealth]);

  const firstTickRef = useRef(true);
  useEffect(() => {
    if (firstTickRef.current) {
      firstTickRef.current = false;
      return;
    }
    if (!blocked) void refreshHealth();
  }, [syncTick, keyWizardDoneTick, accountVersion]); // eslint-disable-line react-hooks/exhaustive-deps

  // 只在有红项时每 3 秒轮询，全绿即停
  const hasRed = hasRedDimension(health);
  useEffect(() => {
    if (blocked || !hasRed) return;
    const id = window.setInterval(() => void refreshHealth(), HEALTH_POLL_MS);
    return () => window.clearInterval(id);
  }, [blocked, hasRed, refreshHealth]);

  const runExportDiagnostics = useCallback(async () => {
    if (exportingDiagnostics) return;
    setExportingDiagnostics(true);
    try {
      const res = await exportDiagnostics();
      if (res && res.ok !== false) {
        showToast(`诊断包已保存到${describeSavedPath(res.path)}`, 6000);
      } else {
        showToast('诊断包没生成出来，再试一次');
      }
    } catch (err) {
      showToast(errorTitle(err, '诊断包没生成出来，再试一次'), 4000);
    } finally {
      setExportingDiagnostics(false);
    }
  }, [exportingDiagnostics, showToast]);

  const runRepairDataRoot = useCallback(async () => {
    if (repairPhase === 'locating' || repairPhase === 'syncing') return;
    setRepairPhase('locating');
    try {
      const res = await repairDataRoot();
      if (!res || res.ok === false) {
        setRepairPhase('error');
        showToast('没找到你的数据位置，可以导出诊断发给我们', 5000);
        return;
      }
      if (res.sync_started) {
        setRepairPhase('syncing');
        // 修完后端会自动同步一次：最多等 60 秒，每秒看一次同步时间是否更新，更新就立刻收尾
        const before = healthRef.current?.sync?.last_success_at || '';
        const deadline = Date.now() + 60_000;
        while (Date.now() < deadline) {
          await new Promise((r) => window.setTimeout(r, REPAIR_POLL_MS));
          await refreshHealth();
          const after = healthRef.current?.sync?.last_success_at || '';
          if (after && after !== before) break;
        }
      }
      // 与切换账号同一套刷新：status / 账号 / 会话列表 / 各页面，避免“已就绪但没数据”
      await Promise.all([refreshHealth(), reloadWorkbenchData()]);
      setRepairPhase('done');
      showToast('数据位置已修好');
      window.setTimeout(() => setRepairPhase('idle'), 2400);
    } catch (err) {
      setRepairPhase('error');
      showError(err, '这次没修好，可以导出诊断发给我们');
      await refreshHealth();
    }
  }, [refreshHealth, reloadWorkbenchData, repairPhase, showError, showToast]);

  const runSwitchToLoggedIn = useCallback(
    async (wxid: string) => {
      const target = wxid.trim();
      if (!target) return;
      try {
        const res = await apiPost<{
          status: string;
          account_info?: AccountItem;
          workbench_status?: StatusResponse;
          initial_sessions?: SessionItem[];
        }>('/api/accounts/switch', { wxid: target });
        if (res.status === 'ok') {
          // 刷新全界面：账号快照、会话、各页面（accountVersion 递增触发重载）
          applyExternalAccountSnapshot(res.workbench_status, res.initial_sessions);
          const name =
            healthRef.current?.wechat?.logged_in_nickname || res.account_info?.display_name || '';
          showToast(name ? `已切到「${name}」的数据` : '已切到当前微信的账号');
        }
      } catch (err) {
        showError(err, '账号没切过去，再试一次');
      } finally {
        await refreshHealth();
      }
    },
    [applyExternalAccountSnapshot, refreshHealth, showError, showToast],
  );

  const runAction = useCallback(
    async (action: HealthAction) => {
      if (busyKind) return;
      setBusyKind(action.kind);
      try {
        switch (action.kind) {
          case 'open_settings':
          case 'open_wechat':
            try {
              await openExternal(action.kind, action.url);
            } catch (err) {
              showError(err, action.kind === 'open_wechat' ? '没能打开微信，手动打开也可以' : '没能打开系统设置，再试一次');
            }
            break;
          case 'switch_account':
            await runSwitchToLoggedIn(action.wxid || healthRef.current?.wechat?.logged_in_wxid || '');
            break;
          case 'repair_data_root':
            await runRepairDataRoot();
            break;
          case 'get_key':
            openKeyWizard(action.wxid || healthRef.current?.active_account?.wxid || currentAccountWxid || '');
            break;
          case 'export_diagnostics':
            await runExportDiagnostics();
            break;
          case 'retry':
            await refreshHealth();
            break;
          default:
            break;
        }
      } finally {
        setBusyKind(null);
      }
    },
    [
      busyKind,
      currentAccountWxid,
      openKeyWizard,
      refreshHealth,
      runExportDiagnostics,
      runRepairDataRoot,
      runSwitchToLoggedIn,
      showError,
    ],
  );

  const currentMismatch = mismatchKey(health);
  const accountBannerDismissed = Boolean(dismissedKey) && dismissedKey === currentMismatch;
  const dismissAccountBanner = useCallback(() => {
    const key = mismatchKey(healthRef.current);
    setDismissedKey(key);
    try {
      sessionStorage.setItem(DISMISS_STORAGE_KEY, key);
    } catch {
      // ignore
    }
  }, []);

  const value = useMemo<HealthContextValue>(
    () => ({
      health,
      available,
      refreshHealth,
      runAction,
      busyKind,
      repairPhase,
      exportingDiagnostics,
      runExportDiagnostics,
      accountBannerDismissed,
      dismissAccountBanner,
    }),
    [
      health,
      available,
      refreshHealth,
      runAction,
      busyKind,
      repairPhase,
      exportingDiagnostics,
      runExportDiagnostics,
      accountBannerDismissed,
      dismissAccountBanner,
    ],
  );

  return <HealthContext.Provider value={value}>{children}</HealthContext.Provider>;
};

export function useHealth(): HealthContextValue {
  const ctx = useContext(HealthContext);
  if (!ctx) throw new Error('useHealth must be used within HealthProvider');
  return ctx;
}
