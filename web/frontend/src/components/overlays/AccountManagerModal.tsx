import React, { useState } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import {
  AlertTriangle,
  CheckCircle2,
  FolderLock,
  KeyRound,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trash2,
  X,
} from 'lucide-react';
import { useWorkbench } from '../../context/WorkbenchContext';
import type { AccountItem } from '../../types/api';
import { Avatar } from '../ui/Avatar';

export const AccountManagerModal: React.FC = () => {
  const {
    accounts,
    accountManagerOpen,
    setAccountManagerOpen,
    switchingAccountWxid,
    switchAccount,
    deleteAccount,
    openKeyWizard,
  } = useWorkbench();

  const [confirmDeleteTarget, setConfirmDeleteTarget] = useState<AccountItem | null>(null);
  const [deleting, setDeleting] = useState(false);

  const handleConfirmDelete = async () => {
    if (!confirmDeleteTarget || deleting) return;
    setDeleting(true);
    try {
      const ok = await deleteAccount(confirmDeleteTarget.wxid, confirmDeleteTarget.wxid);
      if (ok) {
        setConfirmDeleteTarget(null);
      }
    } finally {
      setDeleting(false);
    }
  };

  return (
    <>
      <Dialog.Root open={accountManagerOpen} onOpenChange={setAccountManagerOpen}>
        <Dialog.Portal>
          <Dialog.Overlay className="dialog-overlay" />
          <Dialog.Content
            className="dialog-content"
            data-testid="account-manager-modal"
            style={{
              width: 'min(660px, calc(100vw - 32px))',
              maxHeight: 'min(82vh, 720px)',
              display: 'flex',
              flexDirection: 'column',
              padding: 0,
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
                  已连接的微信账号管理
                </Dialog.Title>
                <Dialog.Description
                  style={{ fontSize: 12, color: 'var(--text-tertiary)', marginTop: 2 }}
                >
                  只读取你自己电脑上的聊天记录，不会修改、上传或删除任何数据。
                </Dialog.Description>
              </div>
              <Dialog.Close asChild>
                <button type="button" className="icon-btn" aria-label="关闭账号管理窗口">
                  <X size={16} />
                </button>
              </Dialog.Close>
            </div>

            <div
              style={{
                padding: '16px 22px',
                overflowY: 'auto',
                display: 'flex',
                flexDirection: 'column',
                gap: 12,
                flex: 1,
              }}
            >
              <div className="account-security-callout">
                <ShieldCheck size={16} style={{ color: 'var(--accent)', flexShrink: 0, marginTop: 2 }} />
                <div>
                  <div style={{ fontWeight: 600, color: 'var(--text-primary)' }}>
                    数据仅保存在你自己的电脑上
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginTop: 2 }}>
                    我们只是一个帮你整理和查找聊天记录的本地工具：不同微信号的整理记录彼此分开存放，绝不改动你的电脑微信。
                  </div>
                </div>
              </div>

              {accounts.length === 0 ? (
                <div
                  style={{
                    padding: '36px 20px',
                    textAlign: 'center',
                    color: 'var(--text-tertiary)',
                    background: 'var(--bg-subtle)',
                    borderRadius: 'var(--radius-md)',
                    border: '1px dashed var(--border-default)',
                  }}
                >
                  尚未添加任何微信账号，请点击下方「添加新微信账号」连接电脑微信。
                </div>
              ) : (
                accounts.map((acct) => (
                  <div
                    key={acct.wxid}
                    className={`account-manage-card ${acct.is_current ? 'is-current' : ''}`}
                    data-testid={`manage-card-${acct.wxid}`}
                  >
                    <div style={{ display: 'flex', alignItems: 'flex-start', gap: 12 }}>
                      <Avatar name={acct.display_name} url={acct.avatar_url} size={42} />

                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                          <span style={{ fontSize: 14, fontWeight: 650 }}>{acct.display_name}</span>
                          {acct.alias ? (
                            <span style={{ fontSize: 12, color: 'var(--text-secondary)', fontWeight: 500 }}>
                              微信号：{acct.alias}
                            </span>
                          ) : null}
                          {acct.label && acct.label !== acct.display_name ? (
                            <span className="account-tag-subtle">{acct.label}</span>
                          ) : null}
                          {acct.is_current ? (
                            <span className="account-current-badge">
                              <CheckCircle2 size={11} />
                              <span>当前使用中</span>
                            </span>
                          ) : null}
                          <span
                            className={`account-key-pill ${acct.key_saved ? 'saved' : 'unsaved'}`}
                            data-testid={`key-status-${acct.wxid}`}
                          >
                            状态：{acct.key_saved ? '已保存' : '待连接'}
                          </span>
                        </div>

                        <div
                          className="tabular-nums"
                          style={{
                            fontSize: 12,
                            color: 'var(--text-secondary)',
                            marginTop: 4,
                            display: 'flex',
                            flexWrap: 'wrap',
                            gap: '4px 12px',
                          }}
                        >
                          <span>保存位置：{acct.key_storage_label}</span>
                          <span>最后同步：{acct.last_sync_at || '尚未同步'}</span>
                        </div>

                        <details style={{ marginTop: 6, fontSize: 11.5, color: 'var(--text-tertiary)' }}>
                          <summary style={{ cursor: 'pointer', userSelect: 'none' }}>诊断信息</summary>
                          <div style={{ marginTop: 4, display: 'flex', flexDirection: 'column', gap: 4 }}>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 5, wordBreak: 'break-all' }}>
                              <FolderLock size={12} style={{ flexShrink: 0 }} />
                              <span>本地整理目录：{acct.decrypted_dir || '默认目录'}</span>
                            </div>
                            <div>内部标识：{acct.wxid}</div>
                            {acct.key_warning ? (
                              <div className="account-warning-strip" style={{ marginTop: 2 }}>
                                <AlertTriangle size={13} style={{ flexShrink: 0, marginTop: 1 }} />
                                <span>{acct.key_warning}</span>
                              </div>
                            ) : null}
                          </div>
                        </details>
                      </div>
                    </div>

                    <div
                      style={{
                        marginTop: 12,
                        paddingTop: 10,
                        borderTop: '1px solid var(--border-subtle)',
                        display: 'flex',
                        justifyContent: 'flex-end',
                        gap: 8,
                        flexWrap: 'wrap',
                      }}
                    >
                      {!acct.is_current ? (
                        <button
                          type="button"
                          className="btn btn-outline btn-sm"
                          disabled={Boolean(switchingAccountWxid)}
                          onClick={() => switchAccount(acct.wxid)}
                        >
                          切换至此账号
                        </button>
                      ) : null}

                      <button
                        type="button"
                        className="btn btn-outline btn-sm"
                        data-testid={`refetch-key-${acct.wxid}`}
                        onClick={() => {
                          setAccountManagerOpen(false);
                          openKeyWizard(acct.wxid);
                        }}
                      >
                        <RefreshCw size={13} />
                        <span>重新连接</span>
                      </button>

                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        data-testid={`delete-account-${acct.wxid}`}
                        onClick={() => setConfirmDeleteTarget(acct)}
                      >
                        <Trash2 size={13} />
                        <span>删除账号</span>
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>

            <div
              style={{
                padding: '12px 22px',
                borderTop: '1px solid var(--border-default)',
                background: 'var(--bg-subtle)',
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
              }}
            >
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => {
                  setAccountManagerOpen(false);
                  openKeyWizard('');
                }}
              >
                <Plus size={14} />
                <span>添加新微信账号</span>
              </button>

              <Dialog.Close asChild>
                <button type="button" className="btn btn-outline btn-sm">
                  完成
                </button>
              </Dialog.Close>
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>

      {/* 删除账号二次确认弹窗 */}
      <Dialog.Root
        open={Boolean(confirmDeleteTarget)}
        onOpenChange={(v) => {
          if (!v && !deleting) setConfirmDeleteTarget(null);
        }}
      >
        <Dialog.Portal>
          <Dialog.Overlay className="dialog-overlay" />
          <Dialog.Content
            className="dialog-content"
            data-testid="delete-account-confirm-dialog"
            style={{ width: 'min(440px, calc(100vw - 32px))', padding: '22px 24px' }}
          >
            <Dialog.Title style={{ fontSize: 15.5, fontWeight: 650, color: 'var(--danger)' }}>
              确认从工作台移除账号「{confirmDeleteTarget?.display_name}」？
            </Dialog.Title>
            <Dialog.Description
              style={{
                fontSize: 13,
                color: 'var(--text-secondary)',
                lineHeight: 1.65,
                margin: '10px 0 18px',
              }}
            >
              此操作仅清理该微信号在本工作台内的本地整理记录、检索索引与连接信息。
              <br />
              <strong style={{ color: 'var(--text-primary)' }}>
                安全承诺：绝不触碰或修改电脑微信客户端内的原始聊天数据。
              </strong>
            </Dialog.Description>

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button
                type="button"
                className="btn btn-outline btn-sm"
                disabled={deleting}
                onClick={() => setConfirmDeleteTarget(null)}
              >
                取消
              </button>
              <button
                type="button"
                className="btn btn-danger btn-sm"
                data-testid="confirm-delete-account-btn"
                disabled={deleting}
                onClick={handleConfirmDelete}
              >
                <KeyRound size={13} />
                <span>{deleting ? '正在移除工作台记录…' : '确认从工作台移除'}</span>
              </button>
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
};
