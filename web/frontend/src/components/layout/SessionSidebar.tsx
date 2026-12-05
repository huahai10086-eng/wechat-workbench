import React from 'react';
import { ChevronLeft, MessageSquareOff, RefreshCw, Search, X } from 'lucide-react';
import { Virtuoso } from 'react-virtuoso';
import { useWorkbench } from '../../context/WorkbenchContext';
import type { SessionItem } from '../../types/api';
import { formatShortSessionTime } from '../../utils/format';
import { Avatar } from '../ui/Avatar';
import { EmptyState, ErrorState, SessionSkeletonList } from '../ui/StateViews';

const FILTER_TABS: { id: 'all' | 'single' | 'group' | 'gh'; label: string }[] = [
  { id: 'all', label: '全部' },
  { id: 'single', label: '单聊' },
  { id: 'group', label: '群聊' },
  { id: 'gh', label: '公众号' },
];

export const SessionSidebar: React.FC = () => {
  const {
    status,
    sessions,
    sessionsLoading,
    sessionsError,
    bizFolder,
    setBizFolder,
    sessionFilter,
    setSessionFilter,
    sessionQuery,
    setSessionQuery,
    selectedTalker,
    selectSession,
    reloadSessions,
    isSyncing,
    triggerManualSync,
  } = useWorkbench();

  const handleRowClick = (item: SessionItem) => {
    if (item.is_biz_folder && item.folder_type) {
      setBizFolder(item.folder_type);
      return;
    }
    selectSession(item.username, item.display_name);
  };

  return (
    <aside className="session-sidebar" aria-label="聊天会话列表" data-testid="session-sidebar">
      <div className="session-top-bar">
        <div className="search-box-wrap">
          <span className="search-box-icon">
            <Search size={14} />
          </span>
          <input
            type="text"
            className="search-box-input"
            placeholder="搜索会话或最近摘要..."
            aria-label="搜索会话"
            value={sessionQuery}
            onChange={(e) => setSessionQuery(e.target.value)}
          />
          {sessionQuery ? (
            <button
              type="button"
              className="search-box-clear"
              onClick={() => setSessionQuery('')}
              aria-label="清空会话搜索"
            >
              <X size={13} />
            </button>
          ) : null}
        </div>

        <button
          type="button"
          className="icon-btn"
          style={{ background: 'var(--bg-input)' }}
          onClick={triggerManualSync}
          disabled={isSyncing}
          title="同步最新聊天记录"
          aria-label="同步最新聊天记录"
        >
          <RefreshCw size={14} className={isSyncing ? 'spin-anim' : ''} />
        </button>
      </div>

      {bizFolder ? (
        <div className="biz-folder-banner">
          <button
            type="button"
            className="biz-back-trigger"
            onClick={() => setBizFolder(null)}
          >
            <ChevronLeft size={15} />
            <span>返回 · {bizFolder === 'subscription' ? '订阅号消息' : '服务号'}</span>
          </button>
          <span className="tabular-nums" style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>
            共 {sessions.length} 个账号
          </span>
        </div>
      ) : (
        <div className="session-filter-bar" role="tablist" aria-label="会话分类筛选">
          {FILTER_TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={sessionFilter === t.id}
              className={`session-filter-pill ${sessionFilter === t.id ? 'active' : ''}`}
              onClick={() => setSessionFilter(t.id)}
            >
              {t.label}
            </button>
          ))}
        </div>
      )}

      <div className="session-virtuoso-wrap">
        {sessionsLoading && sessions.length === 0 ? (
          <SessionSkeletonList count={9} />
        ) : sessionsError ? (
          <ErrorState message={sessionsError} onRetry={() => reloadSessions(false)} />
        ) : sessions.length === 0 ? (
          <EmptyState
            icon={<MessageSquareOff size={22} />}
            title="没有匹配的会话"
            description={
              sessionQuery
                ? `未找到包含「${sessionQuery}」的会话，可按 ⌘K 检索全库历史聊天正文。`
                : '当前分类下暂无本地会话记录。'
            }
          />
        ) : (
          <Virtuoso
            style={{ height: '100%' }}
            data={sessions}
            initialItemCount={Math.min(sessions.length, 24)}
            computeItemKey={(_, item) =>
              item.is_biz_folder ? `folder-${item.folder_type}` : item.username
            }
            itemContent={(_, item) => {
              const isFolder = Boolean(item.is_biz_folder);
              const isActive = !isFolder && item.username === selectedTalker;
              const unread = Number(item.unread_count || 0);
              const shortTime = formatShortSessionTime(item.last_time);

              return (
                <div
                  role="button"
                  tabIndex={0}
                  className={`session-row ${isActive ? 'active' : ''}`}
                  data-username={item.username}
                  onClick={() => handleRowClick(item)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      handleRowClick(item);
                    }
                  }}
                >
                  <div style={{ position: 'relative', flexShrink: 0 }}>
                    <Avatar
                      name={item.display_name}
                      url={item.avatar_url}
                      size={40}
                      folderType={isFolder ? item.folder_type || null : null}
                    />
                    {unread > 0 ? (
                      <span
                        className="nav-unread-pill"
                        style={{
                          top: -4,
                          right: -5,
                          boxShadow: '0 0 0 2px var(--bg-sidebar)',
                        }}
                      >
                        {unread > 99 ? '99+' : unread}
                      </span>
                    ) : null}
                  </div>

                  <div className="session-row-body">
                    <div className="session-row-top">
                      <span className="session-row-title" title={item.display_name}>
                        {item.display_name}
                      </span>
                      <span className="session-row-time">{shortTime}</span>
                    </div>
                    <div className="session-row-snippet" title={item.summary || ''}>
                      {item.summary || '暂无消息摘要'}
                    </div>
                  </div>
                </div>
              );
            }}
          />
        )}
      </div>

      <div className="session-footer-bar">
        <span
          style={{
            maxWidth: 140,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          {status?.account_name || status?.account || '本地只读模式'}
        </span>
        <span className="tabular-nums">
          {isSyncing ? '同步中...' : `${sessions.length} 会话 · 已同步`}
        </span>
      </div>
    </aside>
  );
};
