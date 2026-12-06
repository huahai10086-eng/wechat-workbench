import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { apiGet, apiPost, errorActions, errorTitle, registerLockedHandler, setAuthToken } from '../api/client';
import type { HealthAction } from '../types/health';
import type {
  AccountItem,
  AuthStatusResponse,
  LightboxImageItem,
  NavViewId,
  SessionItem,
  StatusResponse,
  ThemeMode,
  WorkbenchSettings,
} from '../types/api';

const DEFAULT_SETTINGS: WorkbenchSettings = {
  themeMode: 'light',
  accentColor: '#07c160',
  aiEnabled: false,
  aiBaseUrl: '',
  aiModel: '',
  aiKeyRef: '',
  aiGroupSummaryEnabled: false,
  aiGroupSummaryIntervalHours: 12,
  aiGroupSummaryFilterList: [],
  aiInsightEnabled: false,
  aiInsightSilenceDays: 14,
  aiMessageParseEnabled: true,
  aiContextCount: 10,
  notificationEnabled: false,
  notificationImportantOnly: true,
  notificationFilterList: [],
  antiRecallEnabled: true,
  autoDownloadHighRes: true,
  wordCloudIncludeMarketing: false,
  wordCloudExcludeWords: [],
  exportAutomationTasks: [],
  authEnabled: false,
  authUseTouchId: false,
  hasPassword: false,
};

export interface SelectSessionOptions {
  targetDate?: string | null;
  highlightLocalId?: number | null;
  switchToChat?: boolean;
}

export interface VideoModalPayload {
  open: boolean;
  url: string;
  title: string;
  sub?: string;
}

export interface LightboxPayload {
  open: boolean;
  images: LightboxImageItem[];
  index: number;
}

export interface ContactMomentsTarget {
  username: string;
  displayName: string;
  avatarUrl?: string;
}

interface WorkbenchContextValue {
  booting: boolean;
  isLocked: boolean;
  authMeta: AuthStatusResponse | null;
  status: StatusResponse | null;
  accounts: AccountItem[];
  currentAccountWxid: string;
  activeAccount: AccountItem | null;
  accountVersion: number;
  switchingAccountWxid: string | null;
  switchAccount: (wxid: string) => Promise<boolean>;
  deleteAccount: (wxid: string, confirmWxid: string) => Promise<boolean>;
  refreshAccounts: () => Promise<void>;
  applyExternalAccountSnapshot: (
    workbenchStatus?: StatusResponse,
    initialSessions?: SessionItem[],
  ) => void;
  accountManagerOpen: boolean;
  setAccountManagerOpen: (open: boolean) => void;
  keyWizardOpen: boolean;
  keyWizardTargetWxid: string;
  openKeyWizard: (targetWxid?: string) => void;
  closeKeyWizard: () => void;
  settings: WorkbenchSettings;
  voiceModels: {
    ffmpeg_available?: boolean;
    models?: { name: string; cached: boolean; size_mb: number }[];
  } | null;
  touchIdInfo: { available: boolean; detail?: string; reason?: string };
  apiServiceInfo: { http_origin?: string; readonly_mcp?: string; db_mode?: string };
  effectiveTheme: 'light' | 'dark';

  currentView: NavViewId;
  setCurrentView: (v: NavViewId) => void;

  // 全局会话列表与折叠态
  sessions: SessionItem[];
  uncollapsedSessions: SessionItem[];
  sessionsLoading: boolean;
  sessionsError: string | null;
  bizFolder: 'subscription' | 'service' | null;
  setBizFolder: (f: 'subscription' | 'service' | null) => void;
  sessionFilter: 'all' | 'single' | 'group' | 'gh';
  setSessionFilter: (t: 'all' | 'single' | 'group' | 'gh') => void;
  sessionQuery: string;
  setSessionQuery: (q: string) => void;
  reloadSessions: (silent?: boolean) => Promise<void>;
  /** 数据位置修好/同步完成后立刻重拉 status、账号、会话并通知各页面刷新。 */
  reloadWorkbenchData: () => Promise<void>;

  // 当前选中聊天会话
  selectedTalker: string | null;
  selectedDisplayName: string;
  targetChatDate: string | null;
  highlightLocalId: number | null;
  clearHighlightLocalId: () => void;
  selectSession: (
    username: string,
    displayName?: string,
    opts?: SelectSessionOptions,
  ) => void;
  syncTick: number;
  isSyncing: boolean;
  triggerManualSync: () => Promise<void>;

  // 跨页联动参数（AI 提问指定对象 / 双人报告指定对象 / 共同旅程指定对象）
  agentInitialScope: string;
  openAgentWithScope: (talker: string) => void;
  annualInitialPartner: string;
  annualInitialMode: 'annual' | 'dual';
  openDualReportFor: (talker: string) => void;
  footprintInitialPartner: string;
  footprintInitialMode: 'my' | 'relation';
  openRelationTimelineFor: (talker: string) => void;

  // 右侧第四栏：客户档案抽屉
  drawerOpen: boolean;
  setDrawerOpen: (open: boolean) => void;
  drawerTab: 'crm' | 'intel' | 'knowledge';
  setDrawerTab: (t: 'crm' | 'intel' | 'knowledge') => void;

  // 全局覆盖层
  commandOpen: boolean;
  setCommandOpen: (open: boolean) => void;
  lightbox: LightboxPayload;
  openLightbox: (images: LightboxImageItem[], index?: number) => void;
  closeLightbox: () => void;
  videoModal: VideoModalPayload;
  openVideoModal: (url: string, title: string, sub?: string) => void;
  closeVideoModal: () => void;
  contactMomentsTarget: ContactMomentsTarget | null;
  setContactMomentsTarget: (target: ContactMomentsTarget | null) => void;

  // 主题、设置与应用锁动作
  applyThemePreview: (mode: ThemeMode, accent?: string) => void;
  toggleQuickTheme: () => Promise<void>;
  saveSettingsPatch: (patch: Partial<WorkbenchSettings>, silent?: boolean) => Promise<boolean>;
  refreshSettings: () => Promise<void>;
  refreshStatus: () => Promise<void>;
  unlockWithPassword: (pwd: string) => Promise<{ ok: boolean; error?: string }>;
  unlockWithTouchId: () => Promise<{ ok: boolean; error?: string }>;
  lockWorkbenchNow: () => Promise<void>;

  toastMessage: string | null;
  toastActions: HealthAction[];
  showToast: (msg: string, durationMs?: number) => void;
  /** 统一错误展示：只显示 error.title + error.actions，绝不显示异常原文。 */
  showError: (err: unknown, fallback?: string) => void;
  /** 同步/取钥匙等结束时递增，体检条据此刷新 health。 */
  keyWizardDoneTick: number;
}

const WorkbenchContext = createContext<WorkbenchContextValue | null>(null);

function notifyNativeAccountChanged(wxid?: string): void {
  if (typeof window === 'undefined') return;
  try {
    const wk = (
      window as unknown as {
        webkit?: {
          messageHandlers?: {
            workbenchAccountChanged?: { postMessage: (payload: { wxid: string }) => void };
          };
        };
      }
    ).webkit;
    wk?.messageHandlers?.workbenchAccountChanged?.postMessage({ wxid: String(wxid || '') });
  } catch {
    // Ignore outside macOS WKWebView host
  }
}

export const WorkbenchProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [booting, setBooting] = useState(true);
  const [isLocked, setIsLocked] = useState(false);
  const [authMeta, setAuthMeta] = useState<AuthStatusResponse | null>(null);
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [accountsList, setAccountsList] = useState<AccountItem[]>([]);
  const [accountVersion, setAccountVersion] = useState(0);
  const [switchingAccountWxid, setSwitchingAccountWxid] = useState<string | null>(null);
  const [accountManagerOpen, setAccountManagerOpen] = useState(false);
  const [keyWizardOpen, setKeyWizardOpen] = useState(false);
  const [keyWizardTargetWxid, setKeyWizardTargetWxid] = useState('');
  const [settings, setSettings] = useState<WorkbenchSettings>(DEFAULT_SETTINGS);
  const [voiceModels, setVoiceModels] = useState<WorkbenchContextValue['voiceModels']>(null);
  const [touchIdInfo, setTouchIdInfo] = useState<{ available: boolean; detail?: string; reason?: string }>({
    available: false,
  });
  const [apiServiceInfo, setApiServiceInfo] = useState<WorkbenchContextValue['apiServiceInfo']>({});
  const [effectiveTheme, setEffectiveTheme] = useState<'light' | 'dark'>('light');

  const [currentView, setCurrentView] = useState<NavViewId>('chat');

  const [sessions, setSessions] = useState<SessionItem[]>([]);
  const [uncollapsedSessions, setUncollapsedSessions] = useState<SessionItem[]>([]);
  const [sessionsLoading, setSessionsLoading] = useState(false);
  const [sessionsError, setSessionsError] = useState<string | null>(null);
  const [bizFolder, setBizFolder] = useState<'subscription' | 'service' | null>(null);
  const [sessionFilter, setSessionFilter] = useState<'all' | 'single' | 'group' | 'gh'>('all');
  const [sessionQuery, setSessionQuery] = useState('');

  const [selectedTalker, setSelectedTalker] = useState<string | null>(null);
  const [selectedDisplayName, setSelectedDisplayName] = useState('');
  const [targetChatDate, setTargetChatDate] = useState<string | null>(null);
  const [highlightLocalId, setHighlightLocalId] = useState<number | null>(null);
  const [syncTick, setSyncTick] = useState(0);
  const [isSyncing, setIsSyncing] = useState(false);

  const [agentInitialScope, setAgentInitialScope] = useState('');
  const [annualInitialPartner, setAnnualInitialPartner] = useState('');
  const [annualInitialMode, setAnnualInitialMode] = useState<'annual' | 'dual'>('annual');
  const [footprintInitialPartner, setFootprintInitialPartner] = useState('');
  const [footprintInitialMode, setFootprintInitialMode] = useState<'my' | 'relation'>('my');

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerTab, setDrawerTab] = useState<'crm' | 'intel' | 'knowledge'>('crm');

  const [commandOpen, setCommandOpen] = useState(false);
  const [lightbox, setLightbox] = useState<LightboxPayload>({ open: false, images: [], index: 0 });
  const [videoModal, setVideoModal] = useState<VideoModalPayload>({ open: false, url: '', title: '' });
  const [contactMomentsTarget, setContactMomentsTarget] = useState<ContactMomentsTarget | null>(null);

  const [toastMessage, setToastMessage] = useState<string | null>(null);
  const [toastActions, setToastActions] = useState<HealthAction[]>([]);
  const [keyWizardDoneTick, setKeyWizardDoneTick] = useState(0);
  const toastTimerRef = useRef<number | null>(null);
  const syncingRef = useRef(false);
  const autoSelectedRef = useRef(false);
  const activeWxidRef = useRef<string>('');
  const lastDataSigRef = useRef<string>('');
  const applyExternalSnapshotRef = useRef<
    (workbenchStatus?: StatusResponse, initialSessions?: SessionItem[]) => void
  >(() => {});

  const showToastWithActions = useCallback((msg: string, actions: HealthAction[], durationMs: number) => {
    setToastMessage(msg);
    setToastActions(actions);
    if (toastTimerRef.current) {
      window.clearTimeout(toastTimerRef.current);
    }
    toastTimerRef.current = window.setTimeout(() => {
      setToastMessage(null);
      setToastActions([]);
    }, durationMs);
  }, []);

  const showToast = useCallback(
    (msg: string, durationMs = 2600) => showToastWithActions(msg, [], durationMs),
    [showToastWithActions],
  );

  const showError = useCallback(
    (err: unknown, fallback?: string) => {
      const actions = errorActions(err).filter((a) => a.kind !== 'none');
      showToastWithActions(errorTitle(err, fallback), actions, actions.length ? 6000 : 3200);
    },
    [showToastWithActions],
  );

  const applyDomTheme = useCallback((mode: ThemeMode, accent: string) => {
    let resolved: 'light' | 'dark' = mode === 'dark' ? 'dark' : 'light';
    if (mode === 'system') {
      resolved =
        typeof window !== 'undefined' &&
        window.matchMedia?.('(prefers-color-scheme: dark)').matches
          ? 'dark'
          : 'light';
    }
    setEffectiveTheme(resolved);
    document.documentElement.setAttribute('data-theme', resolved);
    document.documentElement.style.setProperty('--accent', accent || '#07c160');
  }, []);

  const applyThemePreview = useCallback(
    (mode: ThemeMode, accent?: string) => {
      const nextAccent = accent || settings.accentColor || '#07c160';
      setSettings((prev) => ({ ...prev, themeMode: mode, accentColor: nextAccent }));
      applyDomTheme(mode, nextAccent);
    },
    [applyDomTheme, settings.accentColor],
  );

  // 监听 macOS 系统外观变化（当跟随系统时实时切换）
  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const onChange = () => {
      if (settings.themeMode === 'system') {
        applyDomTheme('system', settings.accentColor);
      }
    };
    mq.addEventListener?.('change', onChange);
    return () => mq.removeEventListener?.('change', onChange);
  }, [applyDomTheme, settings.themeMode, settings.accentColor]);

  // 全局 ⌘K / Ctrl+K 快捷键打开命令面板
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        if (!isLocked) {
          setCommandOpen((prev) => !prev);
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [isLocked]);

  useEffect(() => {
    registerLockedHandler(() => {
      setIsLocked(true);
    });
    return () => registerLockedHandler(null);
  }, []);

  const refreshStatus = useCallback(async () => {
    try {
      const data = await apiGet<StatusResponse>(`/api/status?_=${Date.now()}`);
      if (data.status === 'ok') {
        if (data.data_signature) {
          lastDataSigRef.current = data.data_signature;
        }
        setStatus(data);
        if (Array.isArray(data.accounts)) {
          setAccountsList(data.accounts);
        }
      }
    } catch {
      // Ignore background status errors
    }
  }, []);

  const refreshAccounts = useCallback(async () => {
    try {
      const data = await apiGet<{
        status: string;
        current_account?: string;
        accounts?: AccountItem[];
      }>(`/api/accounts?_=${Date.now()}`);
      if (data.status === 'ok' && Array.isArray(data.accounts)) {
        setAccountsList(data.accounts);
      }
    } catch {
      // Ignore when mocked endpoint is absent
    }
  }, []);

  const refreshSettings = useCallback(async () => {
    try {
      const data = await apiGet<{
        status: string;
        settings: Partial<WorkbenchSettings>;
        voice_models?: WorkbenchContextValue['voiceModels'];
        touch_id?: { available: boolean; detail?: string; reason?: string };
        api_service?: WorkbenchContextValue['apiServiceInfo'];
      }>(`/api/settings?_=${Date.now()}`);
      if (data.status === 'ok') {
        const merged = { ...DEFAULT_SETTINGS, ...(data.settings || {}) };
        setSettings(merged);
        setVoiceModels(data.voice_models || null);
        if (data.touch_id) setTouchIdInfo(data.touch_id);
        if (data.api_service) setApiServiceInfo(data.api_service);
        applyDomTheme(merged.themeMode, merged.accentColor);
      }
    } catch {
      // Handled by caller or lock screen
    }
  }, [applyDomTheme]);

  const reloadSessions = useCallback(
    async (silent = false) => {
      if (!silent) {
        setSessionsLoading(true);
        setSessionsError(null);
      }
      try {
        const params = new URLSearchParams({ limit: '500', offset: '0' });
        if (bizFolder) {
          params.set('biz_folder', bizFolder);
        } else {
          params.set('type', sessionFilter);
          if (sessionQuery.trim()) {
            params.set('search', sessionQuery.trim());
          }
        }
        const data = await apiGet<{
          status: string;
          total: number;
          sessions: SessionItem[];
        }>(`/api/sessions?${params.toString()}&_=${Date.now()}`);
        const list = data.sessions || [];
        setSessions(list);

        if (!bizFolder && sessionFilter === 'all' && !sessionQuery.trim()) {
          setUncollapsedSessions(list.filter((s) => !s.is_biz_folder));
        }

        if (!autoSelectedRef.current && list.length > 0) {
          const firstRegular = list.find((s) => !s.is_biz_folder);
          if (firstRegular) {
            autoSelectedRef.current = true;
            setSelectedTalker(firstRegular.username);
            setSelectedDisplayName(firstRegular.display_name);
          }
        }
      } catch (err) {
        if (!silent) {
          setSessionsError(errorTitle(err, '会话列表没读出来，稍后再试一次'));
        }
      } finally {
        if (!silent) setSessionsLoading(false);
      }
    },
    [bizFolder, sessionFilter, sessionQuery],
  );

  // Also ensure uncollapsedSessions is populated even when user starts with filter
  const loadUncollapsedBaseline = useCallback(async () => {
    try {
      const data = await apiGet<{ status: string; sessions: SessionItem[] }>(
        `/api/sessions?limit=500&offset=0&collapse_biz=0&_=${Date.now()}`,
      );
      if (data.sessions) {
        setUncollapsedSessions(data.sessions.filter((s) => !s.is_biz_folder));
      }
    } catch {
      // Ignore
    }
  }, []);

  const reloadWorkbenchData = useCallback(async () => {
    await Promise.all([refreshStatus(), refreshAccounts(), loadUncollapsedBaseline()]);
    await reloadSessions(true);
    setSyncTick((x) => x + 1);
  }, [refreshStatus, refreshAccounts, loadUncollapsedBaseline, reloadSessions]);

  const bootAfterUnlock = useCallback(async () => {
    setIsLocked(false);
    await Promise.all([refreshSettings(), refreshStatus(), loadUncollapsedBaseline()]);
    await reloadSessions(false);
  }, [refreshSettings, refreshStatus, loadUncollapsedBaseline, reloadSessions]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const auth = await apiGet<AuthStatusResponse>(`/api/auth/status?_=${Date.now()}`);
        if (cancelled) return;
        setAuthMeta(auth);
        if (auth.touch_id) setTouchIdInfo(auth.touch_id);
        applyDomTheme(auth.theme_mode || 'light', auth.accent_color || '#07c160');
        if (auth.locked) {
          setIsLocked(true);
          setBooting(false);
          return;
        }
      } catch {
        // Proceed to boot
      }
      if (!cancelled) {
        await bootAfterUnlock();
        setBooting(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Reload sessions whenever filter / folder / query changes (after initial boot)
  useEffect(() => {
    if (booting || isLocked) return;
    const t = window.setTimeout(() => {
      reloadSessions(true);
    }, sessionQuery ? 140 : 0);
    return () => window.clearTimeout(t);
  }, [bizFolder, sessionFilter, sessionQuery, booting, isLocked, reloadSessions]);

  // Background incremental sync check every 6s
  useEffect(() => {
    if (booting || isLocked) return;
    const id = window.setInterval(async () => {
      if (syncingRef.current) return;
      try {
        const st = await apiGet<StatusResponse>(`/api/status?_=${Date.now()}`);
        const nextAcct = st.current_account || st.account_wxid || st.account || '';
        if (nextAcct && activeWxidRef.current && nextAcct !== activeWxidRef.current) {
          applyExternalSnapshotRef.current(st);
          return;
        }
        setStatus(st);
        if (Array.isArray(st.accounts)) {
          setAccountsList(st.accounts);
        }
        const prevDataSig = lastDataSigRef.current;
        if (st.data_signature) {
          lastDataSigRef.current = st.data_signature;
        }
        if (st.needs_sync) {
          syncingRef.current = true;
          setIsSyncing(true);
          const syncRes = await apiPost<{ status: string }>(`/api/sync?_=${Date.now()}`, {});
          if (syncRes.status === 'ok') {
            await refreshStatus();
            await reloadSessions(true);
            setSyncTick((x) => x + 1);
          }
        } else if (prevDataSig && st.data_signature && st.data_signature !== prevDataSig) {
          // 服务端后台调度线程或外部 CLI 已静默完成增量解密：立即静默刷新会话列表与当前聊天视图
          await reloadSessions(true);
          setSyncTick((x) => x + 1);
        }
      } catch {
        // Ignore transient poll errors
      } finally {
        syncingRef.current = false;
        setIsSyncing(false);
      }
    }, 6000);
    return () => window.clearInterval(id);
  }, [booting, isLocked, refreshStatus, reloadSessions]);

  const selectSession = useCallback(
    (username: string, displayName?: string, opts: SelectSessionOptions = {}) => {
      if (!username) return;
      setSelectedTalker(username);
      if (displayName) {
        setSelectedDisplayName(displayName);
      } else {
        const matched =
          uncollapsedSessions.find((s) => s.username === username) ||
          sessions.find((s) => s.username === username);
        setSelectedDisplayName(matched?.display_name || username);
      }
      setTargetChatDate(opts.targetDate ?? null);
      setHighlightLocalId(opts.highlightLocalId ?? null);
      if (opts.switchToChat !== false) {
        setCurrentView('chat');
      }
      if (drawerOpen) {
        setDrawerTab(username.endsWith('@chatroom') ? 'intel' : 'crm');
      }
    },
    [drawerOpen, sessions, uncollapsedSessions],
  );

  const clearHighlightLocalId = useCallback(() => {
    setHighlightLocalId(null);
  }, []);

  const triggerManualSync = useCallback(async () => {
    if (syncingRef.current) return;
    syncingRef.current = true;
    setIsSyncing(true);
    showToast('正在同步最新微信聊天记录...');
    try {
      const res = await apiPost<{
        status: string;
        result?: { synced_count?: number };
      }>('/api/sync', {});
      await reloadSessions(true);
      await refreshStatus();
      setSyncTick((x) => x + 1);
      showToast(`同步检查完成（更新 ${res.result?.synced_count ?? 0} 个数据库）`);
    } catch (err) {
      showError(err, '这次同步没成功，稍后再试一次');
    } finally {
      syncingRef.current = false;
      setIsSyncing(false);
    }
  }, [refreshStatus, reloadSessions, showError, showToast]);

  const saveSettingsPatch = useCallback(
    async (patch: Partial<WorkbenchSettings>, silent = false): Promise<boolean> => {
      try {
        const res = await apiPost<{ status: string; settings: Partial<WorkbenchSettings> }>(
          '/api/settings',
          patch as Record<string, unknown>,
        );
        if (res.status === 'ok') {
          const next = { ...settings, ...(res.settings || patch) };
          setSettings(next);
          applyDomTheme(next.themeMode, next.accentColor);
          if (!silent) showToast('设置已保存生效');
          return true;
        }
        return false;
      } catch (err) {
        if (!silent) {
          showError(err, '设置没保存上，再试一次');
        }
        return false;
      }
    },
    [applyDomTheme, settings, showError, showToast],
  );

  const toggleQuickTheme = useCallback(async () => {
    const next: ThemeMode = effectiveTheme === 'dark' ? 'light' : 'dark';
    applyThemePreview(next, settings.accentColor);
    await saveSettingsPatch({ themeMode: next }, true);
  }, [applyThemePreview, effectiveTheme, saveSettingsPatch, settings.accentColor]);

  const unlockWithPassword = useCallback(
    async (pwd: string): Promise<{ ok: boolean; error?: string }> => {
      if (!pwd) return { ok: false, error: '请输入应用锁密码' };
      try {
        const res = await apiPost<{ status: string; token?: string }>('/api/auth/unlock', {
          password: pwd,
        });
        if (res.status === 'ok') {
          setAuthToken(res.token || '');
          await bootAfterUnlock();
          return { ok: true };
        }
        return { ok: false, error: '密码不正确' };
      } catch (err) {
        return { ok: false, error: errorTitle(err, '没能解锁，再试一次') };
      }
    },
    [bootAfterUnlock],
  );

  const unlockWithTouchId = useCallback(async (): Promise<{ ok: boolean; error?: string }> => {
    try {
      const res = await apiPost<{ status: string; token?: string }>('/api/auth/touchid', {});
      if (res.status === 'ok') {
        setAuthToken(res.token || '');
        await bootAfterUnlock();
        return { ok: true };
      }
      return { ok: false, error: 'Touch ID 未通过验证' };
    } catch (err) {
      return { ok: false, error: errorTitle(err, '指纹验证没通过，可以改用密码') };
    }
  }, [bootAfterUnlock]);

  const lockWorkbenchNow = useCallback(async () => {
    try {
      await apiPost('/api/auth/lock', {});
      setAuthToken('');
      setIsLocked(true);
    } catch (err) {
      showError(err, '没能锁定，再试一次');
    }
  }, [showError]);

  const openLightbox = useCallback((images: LightboxImageItem[], index = 0) => {
    if (!images.length) return;
    setLightbox({
      open: true,
      images,
      index: Math.max(0, Math.min(index, images.length - 1)),
    });
  }, []);

  const closeLightbox = useCallback(() => {
    setLightbox((prev) => ({ ...prev, open: false }));
  }, []);

  const openVideoModal = useCallback((url: string, title: string, sub?: string) => {
    setVideoModal({ open: true, url, title, sub });
  }, []);

  const closeVideoModal = useCallback(() => {
    setVideoModal({ open: false, url: '', title: '' });
  }, []);

  const accounts = useMemo<AccountItem[]>(() => {
    if (accountsList.length > 0) return accountsList;
    if (Array.isArray(status?.accounts) && status.accounts.length > 0) {
      return status.accounts;
    }
    if (status?.account) {
      return [
        {
          wxid: status.account_wxid || status.account,
          base_wxid: status.account,
          label: status.account_label || '账号1',
          nickname: status.account_name || status.account,
          display_name: status.account_name || status.account,
          avatar_url: status.account_avatar || '',
          last_sync_at: status.last_sync_at || '',
          is_current: true,
          has_decrypted_data: true,
          key_saved: status.key_saved ?? true,
          key_status_label: status.key_saved === false ? '未保存' : '已保存',
          key_storage: status.key_storage || 'keychain',
          key_storage_label:
            status.key_storage === 'config_0600'
              ? '本机受保护文件'
              : '本机安全保存',
          key_warning: status.key_warning || '',
        },
      ];
    }
    return [];
  }, [accountsList, status]);

  const activeAccount = useMemo<AccountItem | null>(() => {
    if (!accounts.length) return null;
    return accounts.find((a) => a.is_current) || accounts[0];
  }, [accounts]);

  const currentAccountWxid =
    activeAccount?.wxid || status?.current_account || status?.account_wxid || status?.account || '';
  activeWxidRef.current = currentAccountWxid;

  const applyExternalAccountSnapshot = useCallback(
    (workbenchStatus?: StatusResponse, initialSessions?: SessionItem[]) => {
      if (workbenchStatus) {
        lastDataSigRef.current = workbenchStatus.data_signature || '';
        setStatus(workbenchStatus);
        if (Array.isArray(workbenchStatus.accounts)) {
          setAccountsList(workbenchStatus.accounts);
        }
        notifyNativeAccountChanged(
          workbenchStatus.current_account || workbenchStatus.account_wxid || workbenchStatus.account,
        );
      } else {
        notifyNativeAccountChanged('');
      }
      setBizFolder(null);
      setSessionFilter('all');
      setSessionQuery('');
      setTargetChatDate(null);
      setHighlightLocalId(null);

      if (Array.isArray(initialSessions)) {
        setSessions(initialSessions);
        const regular = initialSessions.filter((s) => !s.is_biz_folder);
        setUncollapsedSessions(regular);
        const firstRegular = regular[0] || null;
        autoSelectedRef.current = Boolean(firstRegular);
        setSelectedTalker(firstRegular ? firstRegular.username : null);
        setSelectedDisplayName(firstRegular ? firstRegular.display_name : '');
      } else {
        autoSelectedRef.current = false;
        setSelectedTalker(null);
        setSelectedDisplayName('');
        void reloadSessions(true);
      }

      setAccountVersion((v) => v + 1);
      void refreshSettings();
      void loadUncollapsedBaseline();
    },
    [loadUncollapsedBaseline, refreshSettings, reloadSessions],
  );
  applyExternalSnapshotRef.current = applyExternalAccountSnapshot;

  const switchAccount = useCallback(
    async (wxid: string): Promise<boolean> => {
      const cleanWxid = String(wxid || '').trim();
      if (!cleanWxid || switchingAccountWxid) return false;
      if (cleanWxid === currentAccountWxid) return true;

      setSwitchingAccountWxid(cleanWxid);
      try {
        const res = await apiPost<{
          status: string;
          current_account?: string;
          account_info?: AccountItem;
          workbench_status?: StatusResponse;
          initial_sessions?: SessionItem[];
        }>('/api/accounts/switch', { wxid: cleanWxid });

        if (res.status === 'ok') {
          applyExternalAccountSnapshot(res.workbench_status, res.initial_sessions);
          const displayLabel =
            res.account_info?.display_name || res.workbench_status?.account_name || cleanWxid;
          showToast(`已切换至账号「${displayLabel}」`);
          return true;
        }
        return false;
      } catch (err) {
        showError(err, '账号没切过去，再试一次');
        return false;
      } finally {
        setSwitchingAccountWxid(null);
      }
    },
    [applyExternalAccountSnapshot, currentAccountWxid, showError, showToast, switchingAccountWxid],
  );

  const deleteAccount = useCallback(
    async (wxid: string, confirmWxid: string): Promise<boolean> => {
      try {
        const res = await apiPost<{
          status: string;
          deleted_wxid?: string;
          workbench_status?: StatusResponse;
          initial_sessions?: SessionItem[];
        }>('/api/accounts/delete', {
          wxid,
          confirm_wxid: confirmWxid,
          confirmed: true,
        });
        if (res.status === 'ok') {
          applyExternalAccountSnapshot(res.workbench_status, res.initial_sessions);
          showToast('已从工作台移除该账号的本地整理记录（微信原数据完好未动）');
          return true;
        }
        return false;
      } catch (err) {
        showError(err, '账号没移除成功，再试一次');
        return false;
      }
    },
    [applyExternalAccountSnapshot, showError, showToast],
  );

  const openKeyWizard = useCallback((targetWxid = '') => {
    const cleanTarget = String(targetWxid || '').trim();
    const nativeBridge = (
      window as unknown as { __WX_OPEN_NATIVE_KEY_WIZARD__?: (wxid?: string) => boolean }
    ).__WX_OPEN_NATIVE_KEY_WIZARD__;
    if (typeof nativeBridge === 'function') {
      try {
        if (nativeBridge(cleanTarget)) return;
      } catch {
        // Fallback to web wizard dialog
      }
    }
    setKeyWizardTargetWxid(cleanTarget);
    setKeyWizardOpen(true);
  }, []);

  const closeKeyWizard = useCallback(() => {
    setKeyWizardOpen(false);
    setKeyWizardDoneTick((x) => x + 1);
  }, []);

  const openAgentWithScope = useCallback((talker: string) => {
    setAgentInitialScope(talker);
    setCurrentView('agent');
  }, []);

  const openDualReportFor = useCallback((talker: string) => {
    setAnnualInitialPartner(talker);
    setAnnualInitialMode('dual');
    setCurrentView('annual');
  }, []);

  const openRelationTimelineFor = useCallback((talker: string) => {
    setFootprintInitialPartner(talker);
    setFootprintInitialMode('relation');
    setCurrentView('footprint');
  }, []);

  const value = useMemo<WorkbenchContextValue>(
    () => ({
      booting,
      isLocked,
      authMeta,
      status,
      accounts,
      currentAccountWxid,
      activeAccount,
      accountVersion,
      switchingAccountWxid,
      switchAccount,
      deleteAccount,
      refreshAccounts,
      applyExternalAccountSnapshot,
      accountManagerOpen,
      setAccountManagerOpen,
      keyWizardOpen,
      keyWizardTargetWxid,
      openKeyWizard,
      closeKeyWizard,
      settings,
      voiceModels,
      touchIdInfo,
      apiServiceInfo,
      effectiveTheme,
      currentView,
      setCurrentView,
      sessions,
      uncollapsedSessions,
      sessionsLoading,
      sessionsError,
      bizFolder,
      setBizFolder,
      sessionFilter,
      setSessionFilter,
      sessionQuery,
      setSessionQuery,
      reloadSessions,
      reloadWorkbenchData,
      selectedTalker,
      selectedDisplayName,
      targetChatDate,
      highlightLocalId,
      clearHighlightLocalId,
      selectSession,
      syncTick,
      isSyncing,
      triggerManualSync,
      agentInitialScope,
      openAgentWithScope,
      annualInitialPartner,
      annualInitialMode,
      openDualReportFor,
      footprintInitialPartner,
      footprintInitialMode,
      openRelationTimelineFor,
      drawerOpen,
      setDrawerOpen,
      drawerTab,
      setDrawerTab,
      commandOpen,
      setCommandOpen,
      lightbox,
      openLightbox,
      closeLightbox,
      videoModal,
      openVideoModal,
      closeVideoModal,
      contactMomentsTarget,
      setContactMomentsTarget,
      applyThemePreview,
      toggleQuickTheme,
      saveSettingsPatch,
      refreshSettings,
      refreshStatus,
      unlockWithPassword,
      unlockWithTouchId,
      lockWorkbenchNow,
      toastMessage,
      toastActions,
      showError,
      keyWizardDoneTick,
      showToast,
    }),
    [
      booting,
      isLocked,
      authMeta,
      status,
      accounts,
      currentAccountWxid,
      activeAccount,
      accountVersion,
      switchingAccountWxid,
      switchAccount,
      deleteAccount,
      refreshAccounts,
      applyExternalAccountSnapshot,
      accountManagerOpen,
      keyWizardOpen,
      keyWizardTargetWxid,
      openKeyWizard,
      closeKeyWizard,
      settings,
      voiceModels,
      touchIdInfo,
      apiServiceInfo,
      effectiveTheme,
      currentView,
      sessions,
      uncollapsedSessions,
      sessionsLoading,
      sessionsError,
      bizFolder,
      sessionFilter,
      sessionQuery,
      reloadSessions,
      reloadWorkbenchData,
      selectedTalker,
      selectedDisplayName,
      targetChatDate,
      highlightLocalId,
      clearHighlightLocalId,
      selectSession,
      syncTick,
      isSyncing,
      triggerManualSync,
      agentInitialScope,
      openAgentWithScope,
      annualInitialPartner,
      annualInitialMode,
      openDualReportFor,
      footprintInitialPartner,
      footprintInitialMode,
      openRelationTimelineFor,
      drawerOpen,
      drawerTab,
      commandOpen,
      lightbox,
      openLightbox,
      closeLightbox,
      videoModal,
      openVideoModal,
      closeVideoModal,
      contactMomentsTarget,
      applyThemePreview,
      toggleQuickTheme,
      saveSettingsPatch,
      refreshSettings,
      refreshStatus,
      unlockWithPassword,
      unlockWithTouchId,
      lockWorkbenchNow,
      toastMessage,
      toastActions,
      showError,
      keyWizardDoneTick,
      showToast,
    ],
  );

  return <WorkbenchContext.Provider value={value}>{children}</WorkbenchContext.Provider>;
};

export function useWorkbench(): WorkbenchContextValue {
  const ctx = useContext(WorkbenchContext);
  if (!ctx) {
    throw new Error('useWorkbench must be used inside WorkbenchProvider');
  }
  return ctx;
}
