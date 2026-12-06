import React from 'react';
import { LoaderCircle } from 'lucide-react';
import { useHealth } from '../../context/HealthContext';
import type { HealthAction } from '../../types/health';

interface Props {
  action: HealthAction;
  variant?: 'primary' | 'secondary' | 'ghost';
  onDone?: () => void;
  className?: string;
}

/** 体检条、详情卡、错误提示里共用的动作按钮：点了就执行，执行中显示转圈。 */
export const HealthActionButton: React.FC<Props> = ({ action, variant, onDone, className }) => {
  const { runAction, busyKind, repairPhase, exportingDiagnostics } = useHealth();
  const busy =
    busyKind === action.kind ||
    (action.kind === 'repair_data_root' && (repairPhase === 'locating' || repairPhase === 'syncing')) ||
    (action.kind === 'export_diagnostics' && exportingDiagnostics);
  const v = variant || (action.primary ? 'primary' : 'secondary');
  return (
    <button
      type="button"
      className={`hb-btn hb-btn-${v}${className ? ` ${className}` : ''}`}
      disabled={busy || (Boolean(busyKind) && busyKind !== action.kind)}
      aria-busy={busy}
      onClick={async () => {
        await runAction(action);
        onDone?.();
      }}
    >
      {busy ? <LoaderCircle size={13} className="hb-spin" aria-hidden /> : null}
      <span>{action.label}</span>
    </button>
  );
};
