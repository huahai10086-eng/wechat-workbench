import React, { useState } from 'react';
import * as Popover from '@radix-ui/react-popover';
import * as Tooltip from '@radix-ui/react-tooltip';
import {
  AlertTriangle,
  Check,
  ChevronsUpDown,
  KeyRound,
  Loader2,
  Plus,
  ShieldCheck,
} from 'lucide-react';
import { useWorkbench } from '../../context/WorkbenchContext';
import { Avatar } from '../ui/Avatar';

interface AccountSwitcherProps {
  compact: boolean;
}

export const AccountSwitcher: React.FC<AccountSwitcherProps> = ({ compact }) => {
  const {
    status,
    accounts,
    activeAccount,
    isSyncing,
    switchingAccountWxid,
    switchAccount,
    openKeyWizard,
    setAccountManagerOpen,
  } = useWorkbench();

  const [open, setOpen] = useState(false);

  const accountTitle =
    activeAccount?.display_name || status?.account_name || status?.account || '本地微信';
  const accountAvatar = activeAccount?.avatar_url || status?.account_avatar || '';
  const hasKeyWarning = accounts.some((a) => Boolean(a.key_warning));
  const keyUnsaved = activeAccount ? !activeAccount.key_saved : false;

  const subStatusText = isSyncing
    ? '正在同步新消息'
    : keyUnsaved
      ? '待连接'
      : '本机只读就绪';

  const handleSelectAccount = async (wxid: string) => {
    if (wxid === activeAccount?.wxid) {
      setOpen(false);
      return;
    }
    const ok = await switchAccount(wxid);
    if (ok) {
      setOpen(false);
    }
  };

  const triggerButton = (
    <Popover.Trigger asChild>
      <button
        type="button"
        className={`nav-account-chip nav-account-trigger ${compact ? 'is-compact' : ''}`}
        data-testid="account-switcher-trigger"
        aria-label={`当前账号：${accountTitle}，点击切换或管理账号`}
      >
        <div style={{ position: 'relative', flexShrink: 0 }}>
          <Avatar name={accountTitle} url={accountAvatar} size={34} />
          <span
            className={`status-dot ${isSyncing ? 'syncing' : keyUnsaved ? 'warning' : ''}`}
            style={{
              position: 'absolute',
              right: -2,
              bottom: -2,
              border: '2px solid var(--bg-rail)',
              width: 10,
              height: 10,
            }}
          />
          {compact && accounts.length > 1 ? (
            <span className="nav-account-count-badge" title={`已配置 ${accounts.length} 个账号`}>
              {accounts.length}
            </span>
          ) : null}
        </div>

        {!compact ? (
          <>
            <div className="nav-account-meta">
              <div className="nav-account-name">{accountTitle}</div>
              <div className="nav-account-sub">
                <span>{subStatusText}</span>
              </div>
            </div>
            <ChevronsUpDown
              size={14}
              style={{ color: 'var(--text-tertiary)', flexShrink: 0 }}
            />
          </>
        ) : null}
      </button>
    </Popover.Trigger>
  );

  return (
    <Popover.Root open={open} onOpenChange={setOpen}>
      {compact ? (
        <Tooltip.Root>
          <Tooltip.Trigger asChild>{triggerButton}</Tooltip.Trigger>
          <Tooltip.Portal>
            <Tooltip.Content side="right" sideOffset={8} className="wx-tooltip-content">
              {accountTitle} · 点击切换或管理账号 ({accounts.length})
            </Tooltip.Content>
          </Tooltip.Portal>
        </Tooltip.Root>
      ) : (
        triggerButton
      )}

      <Popover.Portal>
        <Popover.Content
          side={compact ? 'right' : 'bottom'}
          align="start"
          sideOffset={8}
          collisionPadding={12}
          className="account-switcher-popover"
          data-testid="account-switcher-menu"
        >
          <div className="account-switcher-head">
            <span className="account-switcher-title">微信账号切换</span>
            <span className="account-switcher-count tabular-nums">
              共 {accounts.length} 个账号
            </span>
          </div>

          {hasKeyWarning ? (
            <div className="account-warning-strip" data-testid="account-key-fallback-banner">
              <AlertTriangle size={13} style={{ flexShrink: 0, marginTop: 1 }} />
              <span>当前连接信息保存在本机受保护文件中，仅你本人电脑账户可读取。</span>
            </div>
          ) : null}

          <div className="account-switcher-list" role="listbox" aria-label="已添加的微信账号">
            {accounts.length === 0 ? (
              <div className="account-switcher-empty">
                尚未添加微信账号，请点击下方「添加微信账号」完成连接。
              </div>
            ) : (
              accounts.map((acct) => {
                const isSwitching = switchingAccountWxid === acct.wxid;
                const showLabelBadge =
                  Boolean(acct.label) && acct.label !== acct.display_name;

                return (
                  <button
                    key={acct.wxid}
                    type="button"
                    role="option"
                    aria-selected={acct.is_current}
                    data-testid={`account-option-${acct.wxid}`}
                    className={`account-switcher-row ${acct.is_current ? 'active' : ''}`}
                    disabled={Boolean(switchingAccountWxid)}
                    onClick={() => handleSelectAccount(acct.wxid)}
                  >
                    <Avatar
                      name={acct.display_name}
                      url={acct.avatar_url}
                      size={36}
                    />

                    <div className="account-switcher-row-body">
                      <div className="account-switcher-row-top">
                        <span className="account-switcher-row-name">
                          {acct.display_name}
                        </span>
                        {acct.alias ? (
                          <span style={{ fontSize: 11.5, color: 'var(--text-secondary)', fontWeight: 500 }}>
                            微信号：{acct.alias}
                          </span>
                        ) : null}
                        {showLabelBadge ? (
                          <span className="account-tag-subtle">{acct.label}</span>
                        ) : null}
                        <span
                          className={`account-key-pill ${acct.key_saved ? 'saved' : 'unsaved'}`}
                        >
                          {acct.key_saved ? '已保存' : '待连接'}
                        </span>
                      </div>
                      <div className="account-switcher-row-sub tabular-nums" style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>
                        <span>
                          {acct.last_sync_at
                            ? `最近同步 ${acct.last_sync_at.slice(5, 16)}`
                            : '待同步'}
                        </span>
                      </div>
                    </div>

                    <div className="account-switcher-row-mark">
                      {isSwitching ? (
                        <Loader2 size={15} className="spin-anim" />
                      ) : acct.is_current ? (
                        <Check size={15} strokeWidth={2.4} />
                      ) : null}
                    </div>
                  </button>
                );
              })
            )}
          </div>

          <div className="account-switcher-footer">
            <button
              type="button"
              className="account-switcher-action"
              data-testid="account-switcher-add-btn"
              onClick={() => {
                setOpen(false);
                openKeyWizard('');
              }}
            >
              <Plus size={15} />
              <span>添加微信账号</span>
              <KeyRound size={13} style={{ marginLeft: 'auto', opacity: 0.65 }} />
            </button>

            <button
              type="button"
              className="account-switcher-action"
              data-testid="account-switcher-manage-btn"
              onClick={() => {
                setOpen(false);
                setAccountManagerOpen(true);
              }}
            >
              <ShieldCheck size={15} />
              <span>管理已连接账号…</span>
            </button>
          </div>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
};
