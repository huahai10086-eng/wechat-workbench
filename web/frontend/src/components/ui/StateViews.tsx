import React from 'react';
import { AlertCircle, Inbox, RefreshCw } from 'lucide-react';

interface EmptyStateProps {
  icon?: React.ReactNode;
  title: string;
  description?: string;
  action?: React.ReactNode;
}

export const EmptyState: React.FC<EmptyStateProps> = ({
  icon,
  title,
  description,
  action,
}) => (
  <div className="empty-state-box">
    <div className="empty-state-icon">{icon || <Inbox size={24} strokeWidth={1.6} />}</div>
    <div className="empty-state-title">{title}</div>
    {description ? <div className="empty-state-desc">{description}</div> : null}
    {action ? <div style={{ marginTop: 8 }}>{action}</div> : null}
  </div>
);

interface ErrorStateProps {
  title?: string;
  message: string;
  onRetry?: () => void;
}

export const ErrorState: React.FC<ErrorStateProps> = ({
  title = '数据读取未完成',
  message,
  onRetry,
}) => (
  <div className="empty-state-box">
    <div
      className="empty-state-icon"
      style={{
        background: 'var(--danger-soft)',
        color: 'var(--danger)',
        borderColor: 'transparent',
      }}
    >
      <AlertCircle size={24} strokeWidth={1.75} />
    </div>
    <div className="empty-state-title">{title}</div>
    <div className="empty-state-desc">{message}</div>
    {onRetry ? (
      <button type="button" className="btn btn-outline btn-sm" onClick={onRetry} style={{ marginTop: 8 }}>
        <RefreshCw size={13} />
        <span>重新加载</span>
      </button>
    ) : null}
  </div>
);

export const SessionSkeletonList: React.FC<{ count?: number }> = ({ count = 8 }) => (
  <div style={{ padding: '6px 0' }} aria-busy="true" aria-label="正在加载会话列表">
    {Array.from({ length: count }).map((_, idx) => (
      <div
        key={idx}
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 11,
          padding: '10px 12px',
          borderBottom: '1px solid var(--border-subtle)',
        }}
      >
        <div className="skeleton-block" style={{ width: 40, height: 40, borderRadius: 7, flexShrink: 0 }} />
        <div style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: 7 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between' }}>
            <div className="skeleton-block" style={{ width: '48%', height: 13 }} />
            <div className="skeleton-block" style={{ width: 32, height: 10 }} />
          </div>
          <div className="skeleton-block" style={{ width: '76%', height: 11 }} />
        </div>
      </div>
    ))}
  </div>
);

export const ChatSkeletonList: React.FC = () => (
  <div style={{ padding: '24px 26px', display: 'flex', flexDirection: 'column', gap: 18 }} aria-busy="true">
    {[false, true, false, false, true].map((self, i) => (
      <div
        key={i}
        style={{
          display: 'flex',
          flexDirection: self ? 'row-reverse' : 'row',
          alignItems: 'flex-start',
          gap: 10,
        }}
      >
        <div className="skeleton-block" style={{ width: 36, height: 36, borderRadius: 7, flexShrink: 0 }} />
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: self ? 'flex-end' : 'flex-start', gap: 6 }}>
          <div className="skeleton-block" style={{ width: 72, height: 10 }} />
          <div
            className="skeleton-block"
            style={{
              width: i % 2 === 0 ? 240 : 180,
              height: i === 2 ? 68 : 42,
              borderRadius: 11,
            }}
          />
        </div>
      </div>
    ))}
  </div>
);

export const DashboardSkeleton: React.FC = () => (
  <div className="page-max-container" aria-busy="true">
    <div className="kpi-grid-4">
      {Array.from({ length: 4 }).map((_, i) => (
        <div key={i} className="kpi-metric-card">
          <div className="skeleton-block" style={{ width: 92, height: 12 }} />
          <div className="skeleton-block" style={{ width: 128, height: 28, marginTop: 4 }} />
          <div className="skeleton-block" style={{ width: 140, height: 11, marginTop: 4 }} />
        </div>
      ))}
    </div>
    <div className="grid-2-col">
      <div className="surface-card" style={{ height: 280 }}>
        <div className="skeleton-block" style={{ width: 140, height: 15, marginBottom: 16 }} />
        <div className="skeleton-block" style={{ width: '100%', height: 210, borderRadius: 10 }} />
      </div>
      <div className="surface-card" style={{ height: 280 }}>
        <div className="skeleton-block" style={{ width: 140, height: 15, marginBottom: 16 }} />
        <div className="skeleton-block" style={{ width: '100%', height: 210, borderRadius: 10 }} />
      </div>
    </div>
  </div>
);
