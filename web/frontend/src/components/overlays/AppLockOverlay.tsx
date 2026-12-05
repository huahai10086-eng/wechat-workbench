import React, { useState } from 'react';
import { Fingerprint, Lock, ShieldCheck } from 'lucide-react';
import { motion } from 'motion/react';
import { useWorkbench } from '../../context/WorkbenchContext';

export const AppLockOverlay: React.FC = () => {
  const { isLocked, authMeta, settings, touchIdInfo, unlockWithPassword, unlockWithTouchId } =
    useWorkbench();
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  if (!isLocked) return null;

  const canTouchId = Boolean(
    (authMeta?.use_touch_id ?? settings.authUseTouchId) &&
      (authMeta?.touch_id?.available ?? touchIdInfo.available),
  );

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    const res = await unlockWithPassword(password);
    setBusy(false);
    if (!res.ok) {
      setError(res.error || '密码验证未通过');
    } else {
      setPassword('');
    }
  };

  const handleTouch = async () => {
    setBusy(true);
    setError('正在请求系统 Touch ID 指纹验证...');
    const res = await unlockWithTouchId();
    setBusy(false);
    if (!res.ok) {
      setError(res.error || 'Touch ID 验证取消或未通过');
    }
  };

  return (
    <div className="lock-screen-backdrop" role="dialog" aria-modal="true" aria-label="工作台已锁定">
      <motion.div
        initial={{ opacity: 0, scale: 0.96, y: 8 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        transition={{ duration: 0.18 }}
        className="lock-screen-card"
      >
        <div
          style={{
            width: 56,
            height: 56,
            borderRadius: 16,
            background: 'var(--accent-soft)',
            color: 'var(--accent)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
          }}
        >
          <Lock size={26} strokeWidth={1.85} />
        </div>

        <div>
          <h2 style={{ fontSize: 18, fontWeight: 650 }}>微信数据工作台已锁定</h2>
          <p style={{ fontSize: 12.5, color: 'var(--text-secondary)', marginTop: 4 }}>
            请输入应用锁密码或验证 Touch ID 查看本机聊天记录
          </p>
        </div>

        <form onSubmit={handleSubmit} style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: 10 }}>
          <input
            type="password"
            className="wx-input"
            style={{ width: '100%', height: 38, textAlign: 'center', fontSize: 14 }}
            placeholder="输入应用锁密码..."
            autoFocus
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
          <button
            type="submit"
            className="btn btn-primary"
            style={{ width: '100%', height: 38 }}
            disabled={busy}
          >
            <ShieldCheck size={15} />
            <span>{busy ? '正在验证...' : '解锁工作台'}</span>
          </button>
        </form>

        {canTouchId ? (
          <button
            type="button"
            className="btn btn-outline"
            style={{ width: '100%', height: 36 }}
            disabled={busy}
            onClick={handleTouch}
          >
            <Fingerprint size={15} />
            <span>使用 macOS Touch ID 解锁</span>
          </button>
        ) : null}

        {error ? (
          <div style={{ fontSize: 12, color: 'var(--danger)', minHeight: 18 }}>{error}</div>
        ) : null}
      </motion.div>
    </div>
  );
};
