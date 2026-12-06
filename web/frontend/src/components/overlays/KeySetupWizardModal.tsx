import React, { useCallback, useEffect, useRef, useState } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  KeyRound,
  Loader2,
  RefreshCw,
  Shield,
  Sparkles,
  X,
} from 'lucide-react';
import { apiGet, apiPost, errorTitle } from '../../api/client';
import { isSafeUserText } from '../../api/errors';
import { useWorkbench } from '../../context/WorkbenchContext';
import type { AccountsPreflightResponse, DiscoveredLocalAccount, SessionItem, StatusResponse } from '../../types/api';
import { Avatar } from '../ui/Avatar';

function sanitizeWizardMessage(raw?: string): string {
  if (!raw) return '';
  return raw
    .replace(/macOS\s*钥匙串/gi, '本机安全存储')
    .replace(/钥匙串/g, '本机安全存储')
    .replace(/免关\s*SIP\s*/gi, '')
    .replace(/SIP/gi, '系统保护')
    .replace(/独立临时副本|影子副本|临时副本/g, '微信登录窗口')
    .replace(/独立数据库解密同步|独立库同步|同步独立副本/g, '同步聊天记录')
    .replace(/独立副本/g, '本地记录')
    .replace(/解密数据库|解密库|解密/g, '整理')
    .replace(/第\s*1\s*页\s*HMAC|HMAC/gi, '连接')
    .replace(/密钥|钥匙/g, '连接信息');
}

export const KeySetupWizardModal: React.FC = () => {
  const {
    keyWizardOpen,
    keyWizardTargetWxid,
    closeKeyWizard,
    applyExternalAccountSnapshot,
    showToast,
  } = useWorkbench();

  const [preflight, setPreflight] = useState<AccountsPreflightResponse | null>(null);
  const [loadingPreflight, setLoadingPreflight] = useState(false);
  const [selectedWxid, setSelectedWxid] = useState('');
  const [manualKeyHex, setManualKeyHex] = useState('');

  const [busy, setBusy] = useState(false);
  const [stagePhase, setStagePhase] = useState<'idle' | 'running' | 'done' | 'error'>('idle');
  const [rawJobPhase, setRawJobPhase] = useState('');
  const [stageMessage, setStageMessage] = useState('');
  const [remainingSec, setRemainingSec] = useState<number | null>(null);
  const [needsManualClick, setNeedsManualClick] = useState(false);
  const [shadowTarget, setShadowTarget] = useState<{ pid?: number; path?: string } | null>(null);
  const [confirmReconnectOpen, setConfirmReconnectOpen] = useState(false);
  const waitingStartedRef = useRef<number | null>(null);
  const pollTimerRef = useRef<number | null>(null);

  const stopPolling = useCallback(() => {
    if (pollTimerRef.current) {
      window.clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  const loadPreflight = useCallback(async () => {
    setLoadingPreflight(true);
    try {
      const res = await apiGet<AccountsPreflightResponse>(
        `/api/accounts/preflight?_=${Date.now()}`,
      );
      setPreflight(res);
      if (keyWizardTargetWxid) {
        setSelectedWxid(keyWizardTargetWxid);
      } else {
        const unadded = (res.accounts || []).find((a) => !a.already_added);
        setSelectedWxid(
          unadded?.myWxid || res.accounts?.[0]?.myWxid || res.recommended_wxid || '',
        );
      }
    } catch {
      setPreflight(null);
    } finally {
      setLoadingPreflight(false);
    }
  }, [keyWizardTargetWxid]);

  useEffect(() => {
    if (keyWizardOpen) {
      setManualKeyHex('');
      setBusy(false);
      setStagePhase('idle');
      setRawJobPhase('');
      setStageMessage('');
      setRemainingSec(null);
      setNeedsManualClick(false);
      setShadowTarget(null);
      setConfirmReconnectOpen(false);
      waitingStartedRef.current = null;
      loadPreflight();
    } else {
      stopPolling();
    }
    return () => stopPolling();
  }, [keyWizardOpen, loadPreflight, stopPolling]);

  const startPollingJob = useCallback(
    (jobId: string) => {
      stopPolling();
      pollTimerRef.current = window.setInterval(async () => {
        try {
          const st = await apiGet<{
            status: string;
            phase: string;
            message?: string;
            error?: string;
            timeout_seconds?: number;
            deadline_epoch?: number;
            waiting_started_epoch?: number;
            wxkey_profile?: string;
            needs_manual_enter_click?: boolean;
            shadow_pid?: number;
            shadow_app_path?: string;
            workbench_status?: StatusResponse;
            initial_sessions?: SessionItem[];
          }>(`/api/accounts/key_setup/status?job_id=${encodeURIComponent(jobId)}&_=${Date.now()}`);

          const nowSec = Date.now() / 1000;
          if (st.deadline_epoch) {
            const rem = Math.max(0, Math.round(st.deadline_epoch - nowSec));
            setRemainingSec(rem);
          } else {
            setRemainingSec(null);
          }

          setRawJobPhase(st.phase || '');
          if (st.phase === 'waiting_relogin') {
            if (st.waiting_started_epoch) {
              waitingStartedRef.current = st.waiting_started_epoch;
            } else if (!waitingStartedRef.current) {
              waitingStartedRef.current = nowSec;
            }
            const elapsed = nowSec - (waitingStartedRef.current || nowSec);
            const is42 = st.wxkey_profile === 'wxkey_42';
            setNeedsManualClick(Boolean(st.needs_manual_enter_click) || is42 || elapsed >= 20);
            if (st.shadow_pid || st.shadow_app_path) {
              setShadowTarget({ pid: st.shadow_pid, path: st.shadow_app_path });
            }
          } else {
            waitingStartedRef.current = null;
            setNeedsManualClick(false);
          }

          if (st.status === 'ok' && st.phase === 'done') {
            stopPolling();
            setBusy(false);
            setStagePhase('done');
            setStageMessage(sanitizeWizardMessage(st.message) || '已连好微信并同步完聊天记录！');
            applyExternalAccountSnapshot(st.workbench_status, st.initial_sessions);
            showToast('微信账号已连接并同步完成');
            return;
          }

          if (st.status === 'error') {
            stopPolling();
            setBusy(false);
            setStagePhase('error');
            setStageMessage((isSafeUserText(st.error) ? sanitizeWizardMessage(st.error) : isSafeUserText(st.message) ? sanitizeWizardMessage(st.message) : '') || '连接未完成，请再试一次');
            return;
          }

          setStagePhase('running');
          setStageMessage(sanitizeWizardMessage(st.message) || '正在连接电脑微信，请稍候…');
        } catch (err) {
          stopPolling();
          setBusy(false);
          setStagePhase('error');
          setStageMessage(errorTitle(err, '暂时读不到进度，再试一次'));
        }
      }, 900);
    },
    [applyExternalAccountSnapshot, showToast, stopPolling],
  );

  const selectedAccountInfo = (preflight?.accounts || []).find((a) => a.myWxid === selectedWxid);
  const isSelectedAlreadyConnected = Boolean(
    selectedAccountInfo && (selectedAccountInfo.key_valid || selectedAccountInfo.key_saved),
  );
  const fdaDenied = preflight?.permissions?.full_disk_access_granted === false;

  const formatAccountHumanTitle = (a: DiscoveredLocalAccount, idx: number): string => {
    const nick = (a.nickname || '').trim();
    const disp = (a.display_name || '').trim();
    const dateOnly = (a.latestActive || '-').split(' ')[0];
    return nick || disp || `账号${idx + 1}（最近活跃 ${dateOnly}）`;
  };

  const handleOpenPrivacyFDA = async () => {
    try {
      await apiPost('/api/system/open_privacy_fda', {});
      showToast('已打开系统设置 → 完全磁盘访问权限，请将开关先关掉再重新打开一次');
    } catch {
      // ignore
    }
  };

  const handleBringShadowToFront = async () => {
    try {
      await apiPost('/api/accounts/bring_shadow_front', {
        shadow_pid: shadowTarget?.pid,
        shadow_app_path: shadowTarget?.path || '',
      });
      showToast('已尝试把临时微信窗口拉到屏幕最前');
    } catch {
      // best-effort UI helper
    }
  };

  const runSetupMode = async (mode: 'wxkey' | 'cache' | 'manual', confirmedReconnect = false) => {
    if (busy) return;
    if (mode === 'wxkey' && isSelectedAlreadyConnected && !confirmedReconnect) {
      setConfirmReconnectOpen(true);
      return;
    }
    setConfirmReconnectOpen(false);
    if (mode === 'manual' && manualKeyHex.trim().replace(/^0x/i, '').length !== 64) {
      setStagePhase('error');
      setStageMessage('请输入完整的 64 位连接码（0-9, a-f）');
      return;
    }

    setBusy(true);
    setStagePhase('running');
    setRawJobPhase('preparing');
    setRemainingSec(null);
    setNeedsManualClick(false);
    waitingStartedRef.current = null;
    setStageMessage(
      mode === 'manual'
        ? '正在核对连接码并整理聊天记录…'
        : mode === 'cache'
          ? '正在直接连接并整理聊天记录…'
          : '正在打开微信登录确认窗口，不会改动你的微信聊天记录…',
    );

    try {
      const res = await apiPost<{
        status: string;
        job_id?: string;
        phase?: string;
        message?: string;
        workbench_status?: StatusResponse;
        initial_sessions?: SessionItem[];
      }>('/api/accounts/key_setup', {
        mode,
        wxid: selectedWxid,
        timeout: 300,
        manual_key_hex: mode === 'manual' ? manualKeyHex.trim() : '',
      });

      if (res.status === 'accepted' && res.job_id) {
        setStageMessage(sanitizeWizardMessage(res.message) || '请在弹出的微信窗口点一下「进入微信」…');
        startPollingJob(res.job_id);
        return;
      }

      if (res.status === 'ok') {
        setManualKeyHex('');
        setBusy(false);
        setStagePhase('done');
        setStageMessage('已成功连接微信并同步完聊天记录！');
        applyExternalAccountSnapshot(res.workbench_status, res.initial_sessions);
        showToast('微信账号已连接就绪');
      }
    } catch (err) {
      setBusy(false);
      setStagePhase('error');
      setStageMessage(errorTitle(err, '连接没成功，再试一次'));
    }
  };

  return (
    <Dialog.Root
      open={keyWizardOpen}
      onOpenChange={(v) => {
        if (!v && !busy) closeKeyWizard();
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="dialog-overlay" />
        <Dialog.Content
          className="dialog-content"
          data-testid="key-setup-wizard-modal"
          style={{
            width: 'min(640px, calc(100vw - 32px))',
            maxHeight: 'min(86vh, 740px)',
            padding: 0,
            display: 'flex',
            flexDirection: 'column',
            overflow: 'hidden',
          }}
        >
          <div
            style={{
              padding: '18px 22px 14px',
              borderBottom: '1px solid var(--border-default)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 12,
            }}
          >
            <div>
              <Dialog.Title style={{ fontSize: 16, fontWeight: 650 }}>
                {keyWizardTargetWxid ? '重新连接微信账号' : '连接电脑上的微信'}
              </Dialog.Title>
              <Dialog.Description
                style={{ fontSize: 12, color: 'var(--text-tertiary)', marginTop: 2 }}
              >
                只读取你自己电脑上的聊天记录，不会修改、上传或删除任何数据。
              </Dialog.Description>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <button
                type="button"
                className="btn btn-outline btn-sm"
                disabled={busy || loadingPreflight}
                onClick={loadPreflight}
              >
                <RefreshCw size={13} className={loadingPreflight ? 'spin-anim' : ''} />
                <span>重新检测</span>
              </button>
              <Dialog.Close asChild>
                <button
                  type="button"
                  className="icon-btn"
                  disabled={busy}
                  aria-label="关闭连接向导"
                >
                  <X size={16} />
                </button>
              </Dialog.Close>
            </div>
          </div>

          <div
            style={{
              padding: '16px 22px',
              overflowY: 'auto',
              display: 'flex',
              flexDirection: 'column',
              gap: 14,
              flex: 1,
            }}
          >
            {/* 0. 升级后或首次缺少完全磁盘访问权限：醒目提示 + 一键跳系统设置（绝不误报未登录微信） */}
            {fdaDenied ? (
              <div
                data-testid="wizard-fda-stale-banner"
                style={{
                  padding: '12px 14px',
                  borderRadius: 10,
                  background: 'rgba(245, 158, 11, 0.12)',
                  border: '1px solid rgba(245, 158, 11, 0.45)',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 8,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 7, fontWeight: 650, fontSize: 13.5, color: '#b45309' }}>
                  <AlertTriangle size={16} />
                  <span>完全磁盘访问权限未生效（软件升级后需把开关先关再开一次）</span>
                </div>
                <div style={{ fontSize: 12.5, lineHeight: 1.55, color: 'var(--text-secondary)' }}>
                  当前无法读取本机微信数据目录（并非未登录微信）。请点击下方按钮跳到「系统设置 → 隐私与安全性 → 完全磁盘访问权限」，找到「微信数据工作台」将开关【先关掉再重新打开一次】（或删掉重加），再点右上角「重新检测」。
                </div>
                <div>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={handleOpenPrivacyFDA}
                  >
                    <ExternalLink size={13} />
                    <span>一键跳到系统设置 → 完全磁盘访问权限</span>
                  </button>
                </div>
              </div>
            ) : null}

            {/* 1. 选择要连接的微信号（只展示头像、昵称、微信号与活跃日期） */}
            <div className="surface-card" style={{ padding: '14px 16px' }}>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>
                第 1 步：选你要查看的微信号
              </div>

              {preflight ? (
                <div
                  style={{
                    fontSize: 12,
                    color: 'var(--text-secondary)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 4,
                    marginBottom: 10,
                  }}
                >
                  <div>
                    • 电脑版微信：
                    {preflight.wechat_app?.installed
                      ? `已安装（${preflight.wechat_app.version}）`
                      : '未检测到电脑版微信，请先安装并登录一次'}
                  </div>
                </div>
              ) : null}

              {preflight?.accounts && preflight.accounts.length > 0 ? (
                <div
                  role="listbox"
                  aria-label="本机发现的微信账号"
                  style={{ display: 'flex', flexDirection: 'column', gap: 8 }}
                >
                  {preflight.accounts.map((a, idx) => {
                    const selected = a.myWxid === selectedWxid;
                    const connected = Boolean(a.key_valid || a.key_saved);
                    const title = formatAccountHumanTitle(a, idx);
                    return (
                      <button
                        key={a.myWxid}
                        type="button"
                        role="option"
                        aria-selected={selected}
                        disabled={busy}
                        onClick={() => {
                          setSelectedWxid(a.myWxid);
                          setConfirmReconnectOpen(false);
                        }}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          gap: 10,
                          padding: '9px 12px',
                          borderRadius: 9,
                          border: selected
                            ? '1.5px solid var(--accent)'
                            : '1px solid var(--border-default)',
                          background: selected ? 'var(--accent-soft)' : 'var(--bg-card)',
                          textAlign: 'left',
                          cursor: busy ? 'not-allowed' : 'pointer',
                        }}
                      >
                        <Avatar name={title} url={a.avatar_url || ''} size={36} />
                        <div style={{ flex: 1, minWidth: 0 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 7, flexWrap: 'wrap' }}>
                            <span style={{ fontSize: 13.5, fontWeight: 650, color: 'var(--text-primary)' }}>
                              {title}
                            </span>
                            {a.alias ? (
                              <span style={{ fontSize: 12, color: 'var(--text-secondary)', fontWeight: 500 }}>
                                微信号：{a.alias}
                              </span>
                            ) : null}
                            {connected ? (
                              <span className="account-key-pill saved">已连接 ✓</span>
                            ) : null}
                          </div>
                          <div
                            className="tabular-nums"
                            style={{ fontSize: 11, color: 'var(--text-tertiary)', marginTop: 2 }}
                          >
                            最近登录活跃：{a.latestActive || '近期使用'}
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>
              ) : (
                <div style={{ fontSize: 12.5, color: 'var(--text-tertiary)', padding: '6px 0' }}>
                  {fdaDenied
                    ? '请先点击上方按钮刷新「完全磁盘访问权限」，再点右上角「重新检测」。'
                    : '暂未看到登录记录，请先在电脑微信上扫码登录一次，再点右上角「重新检测」。'}
                </div>
              )}
            </div>

            {/* 2. 一键连接主路径 */}
            <div className="surface-card" style={{ padding: '14px 16px' }}>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 6 }}>
                第 2 步：点击连接电脑微信
              </div>
              <p style={{ fontSize: 12, color: 'var(--text-secondary)', lineHeight: 1.6 }}>
                点击下方按钮后，屏幕会弹出微信窗口；如果停在登录确认页，点一下「进入微信」即可完成连接。
              </p>

              {isSelectedAlreadyConnected ? (
                <div
                  data-testid="wizard-already-connected-banner"
                  style={{
                    marginTop: 10,
                    padding: '10px 12px',
                    borderRadius: 8,
                    background: 'rgba(7, 193, 96, 0.09)',
                    border: '1px solid rgba(7, 193, 96, 0.35)',
                    fontSize: 12.5,
                    lineHeight: 1.55,
                  }}
                >
                  <div style={{ fontWeight: 650, color: 'var(--brand-primary)' }}>
                    已连接 ✓：这个微信号已经连好，可以直接查看聊天记录！
                  </div>
                  {confirmReconnectOpen ? (
                    <div style={{ marginTop: 8 }}>
                      <div style={{ fontWeight: 600, marginBottom: 6, color: '#b45309' }}>
                        这个账号已连接，确定要重新连接吗？（重新连接会暂时重启一下正在用的微信）
                      </div>
                      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          disabled={busy}
                          onClick={closeKeyWizard}
                        >
                          <span>不用重连，直接进入工作台</span>
                        </button>
                        <button
                          type="button"
                          className="btn btn-outline btn-sm"
                          data-testid="wizard-confirm-recapture-btn"
                          disabled={busy}
                          onClick={() => runSetupMode('wxkey', true)}
                        >
                          <span>确定重新连接</span>
                        </button>
                        <button
                          type="button"
                          className="btn btn-outline btn-sm"
                          disabled={busy}
                          onClick={() => setConfirmReconnectOpen(false)}
                        >
                          <span>取消</span>
                        </button>
                      </div>
                    </div>
                  ) : null}
                </div>
              ) : null}

              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 12 }}>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  data-testid="wizard-start-wxkey-btn"
                  disabled={busy}
                  onClick={() => runSetupMode('wxkey')}
                >
                  {busy ? <Loader2 size={14} className="spin-anim" /> : <Shield size={14} />}
                  <span>连接微信并同步聊天记录</span>
                </button>

                {preflight?.external_cache_available ? (
                  <button
                    type="button"
                    className="btn btn-outline btn-sm"
                    disabled={busy}
                    onClick={() => runSetupMode('cache')}
                  >
                    <Sparkles size={14} />
                    <span>直接完成连接</span>
                  </button>
                ) : null}
              </div>
            </div>

            {/* 3. 备选：粘贴已有连接码（全程密码框掩码不回显） */}
            <div className="surface-card" style={{ padding: '14px 16px' }}>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 6 }}>
                已有连接码？可直接粘贴（普通用户无需填写）
              </div>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                <input
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  data-testid="wizard-manual-key-input"
                  className="wx-input"
                  style={{ flex: 1, fontFamily: 'var(--font-mono)' }}
                  placeholder="如有 64 位连接码可粘贴于此，全程自动隐藏"
                  disabled={busy}
                  value={manualKeyHex}
                  onChange={(e) => setManualKeyHex(e.target.value)}
                />
                <button
                  type="button"
                  className="btn btn-outline btn-sm"
                  data-testid="wizard-manual-save-btn"
                  disabled={busy || !manualKeyHex.trim()}
                  onClick={() => runSetupMode('manual')}
                >
                  <KeyRound size={13} />
                  <span>验证并连接</span>
                </button>
              </div>
            </div>

            {/* 实时阶段反馈卡片 */}
            {stagePhase !== 'idle' ? (
              <div
                className={`wizard-stage-banner phase-${stagePhase}`}
                data-testid="wizard-stage-banner"
              >
                {stagePhase === 'running' ? (
                  <Loader2 size={16} className="spin-anim" style={{ flexShrink: 0 }} />
                ) : stagePhase === 'done' ? (
                  <CheckCircle2 size={16} style={{ flexShrink: 0 }} />
                ) : null}
                <div style={{ flex: 1 }}>
                  <div style={{ fontWeight: 650, fontSize: 13.5 }}>
                    {stagePhase === 'done'
                      ? '微信账号已连好'
                      : stagePhase === 'error'
                        ? '暂时还没连上'
                        : rawJobPhase === 'waiting_relogin'
                          ? needsManualClick
                            ? '👉 请看屏幕最前面那个微信窗口，点一下「进入微信」'
                            : '👀 请看屏幕最前面那个微信窗口（正在自动连接…）'
                          : '正在连接'}
                    {remainingSec !== null ? ` · ⏱ 剩余 ${remainingSec} 秒` : ''}
                  </div>
                  <div style={{ fontSize: 12, marginTop: 3, lineHeight: 1.55 }}>{stageMessage}</div>
                  {stagePhase === 'running' && rawJobPhase === 'waiting_relogin' ? (
                    <div style={{ marginTop: 8 }}>
                      <button
                        type="button"
                        className="btn btn-outline btn-sm"
                        onClick={handleBringShadowToFront}
                      >
                        <span>👀 没看到微信窗口？点此拉到最前</span>
                      </button>
                    </div>
                  ) : null}
                </div>
              </div>
            ) : null}
          </div>

          <div
            style={{
              padding: '12px 22px',
              borderTop: '1px solid var(--border-default)',
              background: 'var(--bg-subtle)',
              display: 'flex',
              justifyContent: 'flex-end',
              gap: 8,
            }}
          >
            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={busy}
              onClick={closeKeyWizard}
            >
              {stagePhase === 'done' ? '进入工作台查看该账号' : '关闭向导'}
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
};
