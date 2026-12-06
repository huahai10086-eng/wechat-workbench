import React from 'react';
import { CircleCheck, Clock, OctagonX, TriangleAlert } from 'lucide-react';
import { FDA_SETTINGS_URL } from '../../api/health';
import type { HealthAction, HealthResponse, HealthState } from '../../types/health';
import { HealthActionButton } from './HealthActionButton';
import { cardActions, detailLines, type DimensionView } from './healthModel';

export const StateIcon: React.FC<{ state: HealthState; size?: number }> = ({ state, size = 14 }) => {
  const common = { size, strokeWidth: 2.2, 'aria-hidden': true, className: `hb-icon hb-icon-${state}` };
  if (state === 'ok') return <CircleCheck {...common} />;
  if (state === 'warn') return <TriangleAlert {...common} />;
  if (state === 'error') return <OctagonX {...common} />;
  return <Clock {...common} />;
};

const STATE_WORD: Record<HealthState, string> = { ok: '正常', warn: '需要留意', error: '不可用', unknown: '检测中' };

export type FdaState = 'ok' | 'missing' | 'mismatch' | 'unknown';

export function fdaStateOf(h: HealthResponse | null): FdaState {
  const v = h?.permissions?.fda_state;
  return v === 'ok' || v === 'missing' || v === 'mismatch' ? v : 'unknown';
}

interface F1Copy {
  state: HealthState;
  title: string;
  chip?: string;
  lines: string[];
}

/** F1 三态卡文案（规范第五节 F1 + 契约第六节第 2 条）。 */
export function f1Copy(fda: FdaState): F1Copy {
  switch (fda) {
    case 'missing':
      return {
        state: 'error',
        title: '完全磁盘访问还没开启',
        lines: ['开启后才能读到本机聊天记录，只读、不上传。', '打开开关后回到这里，会自动变绿。'],
      };
    case 'mismatch':
      return {
        state: 'error',
        title: '权限失效了，需要重新授权一次',
        chip: '先删旧条目再加新的',
        lines: ['先在列表里删掉旧的「微信数据工作台」，再把新的拖进去。', '打开开关后回到这里，会自动变绿。'],
      };
    case 'ok':
      return { state: 'ok', title: '完全磁盘访问已开启', lines: ['可以正常读取本机微信数据。'] };
    default:
      return { state: 'unknown', title: '正在检测权限…', lines: ['几秒内会有结果，不用操作。'] };
  }
}

function f1Actions(view: DimensionView, fda: FdaState): HealthAction[] {
  const acts = cardActions(view);
  if (fda !== 'missing' && fda !== 'mismatch') return acts;
  if (acts.some((a) => a.kind === 'open_settings')) return acts;
  const open: HealthAction = {
    kind: 'open_settings',
    label: fda === 'mismatch' ? '去重新授权' : '去开启完全磁盘访问',
    url: FDA_SETTINGS_URL,
    primary: true,
  };
  return [open, ...acts.filter((a) => a.kind !== 'retry')].slice(0, 3);
}

interface CardProps {
  view: DimensionView;
  health: HealthResponse | null;
  onClose: () => void;
  style?: React.CSSProperties;
}

/** 详情卡：最多 5 行，必须有按钮。权限维度渲染 F1 三态卡。 */
export const HealthDetailCard = React.forwardRef<HTMLDivElement, CardProps>(({ view, health, onClose, style }, ref) => {
  const isF1 = view.id === 'permissions';
  const fda = fdaStateOf(health);
  // 规范：前端不得自行推断。后端给了 title/detail/actions 就原样用，f1Copy / f1Actions 只在后端缺字段时兜底。
  const f1 = isF1 && fda !== 'unknown' ? f1Copy(fda) : null;
  const state = view.state;
  const title = f1 && !view.fromBackend.title ? f1.title : view.text;
  const lines = f1 && !view.fromBackend.detail ? f1.lines : detailLines(view.detail);
  const actions = isF1 && !view.fromBackend.actions ? f1Actions(view, fda) : cardActions(view);

  return (
    <div
      ref={ref}
      className={`hb-card hb-card-${state}`}
      role="dialog"
      aria-label={`${view.label}详情`}
      data-testid={`health-card-${view.id}`}
      data-fda-state={isF1 ? fda : undefined}
      style={style}
      onKeyDown={(e) => {
        if (e.key === 'Escape') onClose();
      }}
    >
      <div className="hb-card-head">
        <StateIcon state={state} size={16} />
        <div className="hb-card-title">{title}</div>
      </div>
      {f1?.chip && fda === 'mismatch' ? <div className="hb-card-chip">{f1.chip}</div> : null}
      {lines.slice(0, 2).map((line) => (
        <p key={line} className="hb-card-line">
          {line}
        </p>
      ))}
      <div className="hb-card-meta">
        <span>{view.label}</span>
        <span className="hb-sep" aria-hidden>
          ·
        </span>
        <span>{STATE_WORD[state]}</span>
        {view.time ? (
          <>
            <span className="hb-sep" aria-hidden>
              ·
            </span>
            <span className="hb-num">{view.time} 检测</span>
          </>
        ) : null}
      </div>
      <div className="hb-card-actions">
        {actions.map((a, i) => (
          <HealthActionButton
            key={`${a.kind}:${a.label}`}
            action={a}
            variant={a.kind === 'none' ? 'ghost' : i === 0 && (a.primary || state !== 'ok') ? 'primary' : 'secondary'}
            onDone={a.kind === 'open_settings' || a.kind === 'open_wechat' ? undefined : onClose}
          />
        ))}
      </div>
    </div>
  );
});
HealthDetailCard.displayName = 'HealthDetailCard';
