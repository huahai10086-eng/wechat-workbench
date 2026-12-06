import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { ChevronDown, ChevronUp, LoaderCircle, TriangleAlert } from 'lucide-react';
import { useHealth } from '../../context/HealthContext';
import { HealthActionButton } from './HealthActionButton';
import { HealthDetailCard, StateIcon, fdaStateOf } from './HealthDetailCard';
import {
  accountName,
  collectDimensions,
  hasIssue,
  isAccountMismatch,
  sortDimensions,
  summaryState,
  summaryTitle,
} from './healthModel';
import type { HealthDimensionId } from '../../types/health';

const REPAIR_TEXT: Record<string, string> = {
  locating: '正在找你的数据位置…',
  syncing: '已找到，正在同步聊天记录…',
  done: '数据位置已修好',
  error: '这次没修好',
};

/** F2 黄条：微信登的号与工作台在看的号不一致（不自动切，由你决定）。 */
export const AccountMismatchBanner: React.FC = () => {
  const { health, accountBannerDismissed, dismissAccountBanner } = useHealth();
  const show = isAccountMismatch(health) && !accountBannerDismissed;
  const logged = accountName(health, 'logged_in');
  const active = accountName(health, 'active');
  return (
    <AnimatePresence initial={false}>
      {show ? (
        <motion.div
          key="f2"
          className="hb-f2"
          role="alert"
          data-testid="health-f2-banner"
          initial={{ height: 0, opacity: 0 }}
          animate={{ height: 'auto', opacity: 1 }}
          exit={{ height: 0, opacity: 0 }}
          transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
        >
          <div className="hb-f2-inner">
            <TriangleAlert size={15} strokeWidth={2.2} className="hb-icon hb-icon-warn" aria-hidden />
            <span className="hb-f2-text">
              你的微信现在登的是「{logged}」，「{active}」不会更新
            </span>
            <div className="hb-f2-actions">
              <HealthActionButton
                action={{
                  kind: 'switch_account',
                  label: `看「${logged}」的数据`,
                  wxid: health?.wechat?.logged_in_wxid || '',
                  primary: true,
                }}
                variant="primary"
              />
              <button type="button" className="hb-btn hb-btn-ghost" onClick={dismissAccountBanner}>
                知道了
              </button>
            </div>
          </div>
        </motion.div>
      ) : null}
    </AnimatePresence>
  );
};

/** 顶部体检条（规范第三节）。全绿收成一行；有红/黄时红项排最左，点某项展开详情卡。 */
export const HealthBar: React.FC = () => {
  const { health, available, repairPhase } = useHealth();
  const [expanded, setExpanded] = useState(false);
  const [openId, setOpenId] = useState<HealthDimensionId | null>(null);
  const [cardLeft, setCardLeft] = useState(12);
  const stripRef = useRef<HTMLDivElement | null>(null);
  const cardRef = useRef<HTMLDivElement | null>(null);
  const chipRefs = useRef<Partial<Record<HealthDimensionId, HTMLButtonElement | null>>>({});

  const dims = useMemo(() => sortDimensions(collectDimensions(health)), [health]);
  const issue = hasIssue(health);
  const sState = summaryState(health);
  const collapsed = !issue && !expanded;
  const openView = dims.find((d) => d.id === openId) || null;

  // 权限失效/失配时，主动把 F1 卡摊开一次（就地引导）
  const fda = fdaStateOf(health);
  const autoOpenedRef = useRef<string>('');
  useEffect(() => {
    if ((fda === 'missing' || fda === 'mismatch') && autoOpenedRef.current !== fda) {
      autoOpenedRef.current = fda;
      if (dims.some((d) => d.id === 'permissions')) setOpenId('permissions');
    }
    if (fda === 'ok') autoOpenedRef.current = '';
  }, [fda, dims]);

  // 定位详情卡到被点的那一项下方
  useLayoutEffect(() => {
    if (!openId) return;
    const chip = chipRefs.current[openId];
    const strip = stripRef.current;
    if (!chip || !strip) return;
    const sr = strip.getBoundingClientRect();
    const cr = chip.getBoundingClientRect();
    const maxLeft = Math.max(12, sr.width - 372);
    setCardLeft(Math.min(Math.max(12, cr.left - sr.left), maxLeft));
  }, [openId, dims, collapsed]);

  // 点外面 / Esc 关闭
  useEffect(() => {
    if (!openId) return;
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node;
      if (cardRef.current?.contains(t)) return;
      if (stripRef.current?.contains(t)) return;
      setOpenId(null);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpenId(null);
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [openId]);

  useEffect(() => {
    if (collapsed) setOpenId(null);
  }, [collapsed]);

  if (!available || !health) return null;

  const repairing = repairPhase !== 'idle';

  return (
    <div className="hb-root" data-testid="health-bar" data-summary-state={sState}>
      <div className={`hb-strip${collapsed ? ' is-collapsed' : ''}`} ref={stripRef}>
        {collapsed ? (
          <button
            type="button"
            className="hb-summary"
            onClick={() => setExpanded(true)}
            aria-expanded={false}
            data-testid="health-summary"
          >
            <span className={`hb-dot hb-dot-${sState}`} aria-hidden />
            <span className="hb-summary-title">{summaryTitle(health)}</span>
            <ChevronDown size={13} className="hb-chevron" aria-hidden />
          </button>
        ) : (
          <>
            <div className="hb-chips" role="list">
              {dims.map((d) => (
                <button
                  key={d.id}
                  type="button"
                  role="listitem"
                  ref={(el) => {
                    chipRefs.current[d.id] = el;
                  }}
                  className={`hb-chip hb-chip-${d.state}${openId === d.id ? ' is-open' : ''}`}
                  data-testid={`health-chip-${d.id}`}
                  data-state={d.state}
                  aria-expanded={openId === d.id}
                  onClick={() => setOpenId((cur) => (cur === d.id ? null : d.id))}
                >
                  <StateIcon state={d.state} size={13} />
                  <span className="hb-chip-label">{d.label}</span>
                  {issue && d.state === 'ok' ? null : (
                    <>
                      <span className="hb-chip-text">{d.text}</span>
                      {d.time ? <span className="hb-chip-time hb-num">{d.time}</span> : null}
                    </>
                  )}
                </button>
              ))}
            </div>
            {!issue ? (
              <button
                type="button"
                className="hb-collapse"
                onClick={() => setExpanded(false)}
                aria-label="收起体检条"
                title="收起"
              >
                <ChevronUp size={14} aria-hidden />
              </button>
            ) : null}
          </>
        )}
        {repairing ? (
          <div className={`hb-progress-pill hb-progress-${repairPhase}`} role="status" data-testid="health-repair-progress">
            {repairPhase === 'locating' || repairPhase === 'syncing' ? (
              <LoaderCircle size={13} className="hb-spin" aria-hidden />
            ) : (
              <StateIcon state={repairPhase === 'done' ? 'ok' : 'error'} size={13} />
            )}
            <span>{REPAIR_TEXT[repairPhase]}</span>
          </div>
        ) : null}
        {repairPhase === 'locating' || repairPhase === 'syncing' ? <div className="hb-indeterminate" aria-hidden /> : null}
      </div>

      <AnimatePresence>
        {openView ? (
          <motion.div
            key={openView.id}
            className="hb-card-wrap"
            style={{ left: cardLeft }}
            initial={{ opacity: 0, y: -4, scale: 0.985 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -4, scale: 0.985 }}
            transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
          >
            <HealthDetailCard ref={cardRef} view={openView} health={health} onClose={() => setOpenId(null)} />
          </motion.div>
        ) : null}
      </AnimatePresence>

      <AccountMismatchBanner />
    </div>
  );
};
