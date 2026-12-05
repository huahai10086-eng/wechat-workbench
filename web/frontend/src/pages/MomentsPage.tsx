import React, { useCallback, useEffect, useState } from 'react';
import { Compass, ExternalLink, MapPin, RefreshCw, Search, UserCheck, X } from 'lucide-react';
import { Virtuoso } from 'react-virtuoso';
import { apiGet } from '../api/client';
import { Avatar } from '../components/ui/Avatar';
import { EmptyState, ErrorState } from '../components/ui/StateViews';
import { useWorkbench } from '../context/WorkbenchContext';
import type { LightboxImageItem, MomentItem, MomentsFreshness } from '../types/api';
import { renderWeChatRichText } from '../utils/wechatEmojis';

export const MomentsPage: React.FC = () => {
  const {
    accountVersion,
    uncollapsedSessions,
    sessions,
    openLightbox,
    setContactMomentsTarget,
  } = useWorkbench();

  const [items, setItems] = useState<MomentItem[]>([]);
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  // 首次挂载即处于加载态：先出骨架，避免“0 项/没有找到”空状态闪一下再变成真实内容
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [freshness, setFreshness] = useState<MomentsFreshness | null>(null);

  const [query, setQuery] = useState('');
  const [authorFilter, setAuthorFilter] = useState('');

  const fetchPage = useCallback(
    async (reset: boolean, currentOffset: number) => {
      if (reset) {
        setLoading(true);
        setError(null);
      } else {
        setLoadingMore(true);
      }
      try {
        const params = new URLSearchParams({
          limit: '60',
          offset: String(reset ? 0 : currentOffset),
        });
        if (query.trim()) params.set('query', query.trim());
        if (authorFilter) params.set('username', authorFilter);

        const res = await apiGet<{
          status: string;
          moments: MomentItem[];
          total: number;
          has_more: boolean;
          freshness?: MomentsFreshness;
        }>(`/api/moments?${params.toString()}&_=${Date.now()}`);

        const page = res.moments || [];
        setItems((prev) => (reset ? page : [...prev, ...page]));
        setTotal(Number(res.total || page.length));
        setHasMore(Boolean(res.has_more));
        if (reset) setFreshness(res.freshness || null);
      } catch (err) {
        if (reset) {
          setError(err instanceof Error ? err.message : '读取朋友圈记录失败');
        }
      } finally {
        setLoading(false);
        setLoadingMore(false);
      }
    },
    [authorFilter, query],
  );

  useEffect(() => {
    if (accountVersion > 0) {
      setAuthorFilter('');
      setQuery('');
    }
  }, [accountVersion]);

  useEffect(() => {
    const t = window.setTimeout(() => {
      fetchPage(true, 0);
    }, query ? 220 : 0);
    return () => window.clearTimeout(t);
  }, [query, authorFilter, accountVersion, fetchPage]);

  const friendOptions = (uncollapsedSessions.length ? uncollapsedSessions : sessions).filter(
    (s) => !s.is_biz_folder && !s.is_chatroom && !s.biz_type && !s.username.startsWith('gh_'),
  );

  return (
    <div className="feature-page-shell" data-testid="page-moments">
      <header className="feature-page-header">
        <div>
          <h1 className="feature-page-title">朋友圈时间线</h1>
          <p className="feature-page-sub" data-testid="moments-subtitle">
            {loading && items.length === 0
              ? '正在读取本机朋友圈…'
              : `已加载 ${items.length.toLocaleString()} / ${total.toLocaleString()} 条本机朋友圈动态`}
            {freshness?.latest_timeline_time ? ` · 本机最新一条 ${freshness.latest_timeline_time}` : ''}
            {' · '}点击好友头像可打开个人专属朋友圈画廊
          </p>
          {freshness && Number(freshness.unloaded_newer_count || 0) > 0 && !query && !authorFilter ? (
            <p className="moments-freshness-note" data-testid="moments-freshness-note">
              微信里还有 {freshness.unloaded_newer_count} 条更新的动态
              {freshness.latest_feed_notify_time ? `（最新 ${freshness.latest_feed_notify_time}）` : ''}
              没下载到本机：在微信里打开「朋友圈」往下刷一刷，回来点「刷新」就能看到。
            </p>
          ) : null}
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <select
            className="wx-select"
            style={{ maxWidth: 190 }}
            value={authorFilter}
            onChange={(e) => setAuthorFilter(e.target.value)}
            aria-label="按好友筛选朋友圈"
          >
            <option value="">全部好友动态</option>
            {friendOptions.slice(0, 140).map((f) => (
              <option key={f.username} value={f.username}>
                {f.display_name}
              </option>
            ))}
          </select>

          <div className="search-box-wrap" style={{ width: 240, flex: 'none' }}>
            <span className="search-box-icon">
              <Search size={14} />
            </span>
            <input
              type="text"
              className="search-box-input"
              placeholder="搜索动态文案、好友或地点..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            {query ? (
              <button
                type="button"
                className="search-box-clear"
                onClick={() => setQuery('')}
                aria-label="清空"
              >
                <X size={12} />
              </button>
            ) : null}
          </div>

          <button
            type="button"
            className="btn btn-outline btn-sm"
            onClick={() => fetchPage(true, 0)}
          >
            <RefreshCw size={13} />
            <span>刷新</span>
          </button>
        </div>
      </header>

      <div style={{ flex: 1, minHeight: 0 }}>
        {loading && items.length === 0 ? (
          <div style={{ padding: 48, textAlign: 'center', color: 'var(--text-tertiary)' }}>
            正在解析本机朋友圈数据库 (sns.db)...
          </div>
        ) : error ? (
          <ErrorState message={error} onRetry={() => fetchPage(true, 0)} />
        ) : items.length === 0 ? (
          <EmptyState
            icon={<Compass size={24} />}
            title="未检索到朋友圈动态"
            description="本机 sns.db 中没有匹配当前筛选条件的朋友圈记录。"
            action={
              query || authorFilter ? (
                <button
                  type="button"
                  className="btn btn-outline btn-sm"
                  onClick={() => {
                    setQuery('');
                    setAuthorFilter('');
                  }}
                >
                  重置筛选条件
                </button>
              ) : null
            }
          />
        ) : (
          <Virtuoso
            style={{ height: '100%' }}
            data={items}
            initialItemCount={Math.min(items.length, 16)}
            computeItemKey={(_, item) => `${item.id}-${item.tid}`}
            endReached={() => {
              if (hasMore && !loadingMore) {
                fetchPage(false, items.length);
              }
            }}
            components={{
              Header: () => <div style={{ height: 18 }} />,
              Footer: () => (
                <div style={{ padding: '10px 0 32px', textAlign: 'center' }}>
                  {hasMore ? (
                    <button
                      type="button"
                      className="btn btn-outline btn-sm"
                      disabled={loadingMore}
                      onClick={() => fetchPage(false, items.length)}
                    >
                      {loadingMore ? '正在加载更多动态...' : '加载更早的朋友圈'}
                    </button>
                  ) : (
                    <span style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                      已展示全部 {items.length} 条动态
                    </span>
                  )}
                </div>
              ),
            }}
            itemContent={(_, post) => {
              const authorName = post.author_name || post.username;
              const imgs = (post.media || []).filter((m) => m.type !== 'video');
              const lightboxList: LightboxImageItem[] = imgs.map((m) => ({
                url: m.full_url || m.local_url || m.remote_url || m.url || m.thumb,
                sender: authorName,
                time: post.create_time,
                caption: post.text,
              }));
              const gridCols =
                post.media.length === 1 ? 'cols-1' : post.media.length <= 4 ? 'cols-2' : 'cols-3';

              return (
                <div className="moments-feed-wrap" style={{ padding: '0 20px' }}>
                  <article className="moment-post-card">
                    <Avatar
                      name={authorName}
                      url={post.avatar_url}
                      size={42}
                      onClick={() =>
                        setContactMomentsTarget({
                          username: post.username,
                          displayName: authorName,
                          avatarUrl: post.avatar_url,
                        })
                      }
                      title={`查看 ${authorName} 的全部朋友圈`}
                    />

                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                        <button
                          type="button"
                          className="moment-author-btn"
                          onClick={() =>
                            setContactMomentsTarget({
                              username: post.username,
                              displayName: authorName,
                              avatarUrl: post.avatar_url,
                            })
                          }
                        >
                          {authorName}
                        </button>

                        <button
                          type="button"
                          className="btn btn-ghost btn-xs"
                          onClick={() =>
                            setContactMomentsTarget({
                              username: post.username,
                              displayName: authorName,
                              avatarUrl: post.avatar_url,
                            })
                          }
                          title="只看TA"
                        >
                          <UserCheck size={12} />
                          <span>个人相册</span>
                        </button>
                      </div>

                      {post.text ? <div className="moment-body-text">{renderWeChatRichText(post.text)}</div> : null}

                      {post.media && post.media.length > 0 ? (
                        <div className={`moment-grid ${gridCols}`}>
                          {post.media.map((m, idx) => {
                            if (m.type === 'video') {
                              return (
                                <div
                                  key={`${m.media_id}-${idx}`}
                                  className="moment-thumb-cell"
                                  style={{
                                    display: 'flex',
                                    alignItems: 'center',
                                    justifyContent: 'center',
                                    fontSize: 12,
                                    color: 'var(--text-tertiary)',
                                  }}
                                >
                                  朋友圈视频
                                </div>
                              );
                            }
                            const previewUrl = m.thumb_url || m.local_thumb_url || m.remote_thumb_url || m.local_url || m.thumb || m.url;
                            const imgIdx = imgs.indexOf(m);
                            return (
                              <div
                                key={`${m.media_id}-${idx}`}
                                className="moment-thumb-cell"
                                role="button"
                                tabIndex={0}
                                onClick={() => openLightbox(lightboxList, Math.max(0, imgIdx))}
                              >
                                <img src={previewUrl} alt="" loading="lazy" />
                              </div>
                            );
                          })}
                        </div>
                      ) : null}

                      {post.shared_title ? (
                        <div
                          style={{
                            marginTop: 9,
                            padding: '9px 12px',
                            borderRadius: 8,
                            background: 'var(--bg-subtle)',
                            border: '1px solid var(--border-subtle)',
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            gap: 10,
                          }}
                        >
                          <span style={{ fontSize: 12.5, fontWeight: 500 }}>{post.shared_title}</span>
                          {post.shared_url ? (
                            <a
                              href={post.shared_url}
                              target="_blank"
                              rel="noreferrer"
                              style={{ color: 'var(--accent)', flexShrink: 0 }}
                            >
                              <ExternalLink size={14} />
                            </a>
                          ) : null}
                        </div>
                      ) : null}

                      <div
                        style={{
                          marginTop: 8,
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 10,
                          fontSize: 11.5,
                          color: 'var(--text-tertiary)',
                        }}
                      >
                        <span className="tabular-nums">{post.create_time}</span>
                        {post.location ? (
                          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                            <MapPin size={12} />
                            <span>{post.location}</span>
                          </span>
                        ) : null}
                      </div>
                    </div>
                  </article>
                </div>
              );
            }}
          />
        )}
      </div>
    </div>
  );
};
