import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Download, FolderOpen, ImageOff, MessageSquare, Play, Search, X } from 'lucide-react';
import { apiGet } from '../api/client';
import { SegmentedTabs } from '../components/ui/SegmentedTabs';
import { EmptyState, ErrorState } from '../components/ui/StateViews';
import { useWorkbench } from '../context/WorkbenchContext';
import type { LightboxImageItem, ResourceItem } from '../types/api';
import { formatBytes, getFileBadgeStyle } from '../utils/format';

const ResourceImageThumb: React.FC<{
  url?: string;
  alt: string;
  eager?: boolean;
  onClick: () => void;
}> = ({ url, alt, eager, onClick }) => {
  const [failed, setFailed] = useState(false);

  if (!url || failed) {
    return (
      <div
        className="moment-thumb-cell"
        style={{
          width: '100%',
          aspectRatio: '4 / 3',
          cursor: 'default',
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 6,
          color: 'var(--text-tertiary)',
          fontSize: 11,
        }}
      >
        <ImageOff size={18} strokeWidth={1.6} />
        <span>微信未缓存原图</span>
      </div>
    );
  }

  return (
    <div
      className="moment-thumb-cell"
      style={{ width: '100%', aspectRatio: '4 / 3' }}
      onClick={onClick}
    >
      <img
        src={url}
        alt={alt}
        loading={eager ? 'eager' : 'lazy'}
        onError={() => setFailed(true)}
      />
    </div>
  );
};

export const ResourcesPage: React.FC = () => {
  const {
    accountVersion,
    uncollapsedSessions,
    sessions,
    openLightbox,
    openVideoModal,
    selectSession,
    showToast,
  } = useWorkbench();

  const [kind, setKind] = useState<'image' | 'video' | 'file'>('image');
  const [talker, setTalker] = useState('');
  const [query, setQuery] = useState('');

  const [items, setItems] = useState<ResourceItem[]>([]);
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  // 首次挂载即处于加载态：先出骨架，避免“0 项/没有找到”空状态闪一下再变成真实内容
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadResources = useCallback(
    async (reset: boolean, offsetVal: number) => {
      if (reset) {
        setLoading(true);
        setError(null);
      } else {
        setLoadingMore(true);
      }
      try {
        const params = new URLSearchParams({
          kind,
          talker,
          query: query.trim(),
          limit: '72',
          offset: String(reset ? 0 : offsetVal),
        });
        const res = await apiGet<{
          status: string;
          total: number;
          has_more: boolean;
          items: ResourceItem[];
        }>(`/api/resources?${params.toString()}`);
        const page = res.items || [];
        setItems((prev) => (reset ? page : [...prev, ...page]));
        setTotal(Number(res.total || page.length));
        setHasMore(Boolean(res.has_more));
      } catch (err) {
        if (reset) setError(err instanceof Error ? err.message : '读取资源索引失败');
      } finally {
        setLoading(false);
        setLoadingMore(false);
      }
    },
    [kind, query, talker],
  );

  useEffect(() => {
    if (accountVersion > 0) setTalker('');
  }, [accountVersion]);

  useEffect(() => {
    const t = window.setTimeout(() => {
      loadResources(true, 0);
    }, query ? 200 : 0);
    return () => window.clearTimeout(t);
  }, [kind, talker, query, accountVersion, loadResources]);

  const sessionOpts = (uncollapsedSessions.length ? uncollapsedSessions : sessions).filter(
    (s) => !s.is_biz_folder && !s.username.startsWith('gh_'),
  );

  const imageLightboxItems = useMemo<LightboxImageItem[]>(() => {
    if (kind !== 'image') return [];
    return items
      .filter((it) => it.preview_url)
      .map((it) => ({
        url: it.preview_url as string,
        sender: `${it.session_title} · ${it.sender_name}`,
        time: it.create_time,
      }));
  }, [items, kind]);

  return (
    <div className="feature-page-shell" data-testid="page-resources">
      <header className="feature-page-header">
        <div>
          <h1 className="feature-page-title">本地资源中心</h1>
          <p className="feature-page-sub tabular-nums">
            {loading && items.length === 0
              ? '正在检索本机资源…'
              : `当前分类共检索到 ${total.toLocaleString()} 项本机资源（已加载 ${items.length.toLocaleString()} 项）`}
            · 严格只读访问本地缓存与导出媒体
          </p>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <SegmentedTabs
            id="res-kind"
            value={kind}
            onChange={setKind}
            options={[
              { value: 'image', label: '图片' },
              { value: 'video', label: '视频' },
              { value: 'file', label: '文件附件' },
            ]}
          />

          <select
            className="wx-select"
            style={{ maxWidth: 190 }}
            value={talker}
            onChange={(e) => setTalker(e.target.value)}
            aria-label="按会话筛选资源"
          >
            <option value="">全部活跃会话</option>
            {sessionOpts.slice(0, 140).map((s) => (
              <option key={s.username} value={s.username}>
                {s.display_name}
              </option>
            ))}
          </select>

          <div className="search-box-wrap" style={{ width: 210, flex: 'none' }}>
            <span className="search-box-icon">
              <Search size={14} />
            </span>
            <input
              type="text"
              className="search-box-input"
              placeholder="搜索文件名或发送人..."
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
        </div>
      </header>

      <div className="feature-page-scroll">
        <div className="page-max-container">
          {loading && items.length === 0 ? (
            <div style={{ padding: 48, textAlign: 'center', color: 'var(--text-tertiary)' }}>
              正在扫描本机富媒体与文件附件...
            </div>
          ) : error ? (
            <ErrorState message={error} onRetry={() => loadResources(true, 0)} />
          ) : items.length === 0 ? (
            <EmptyState
              icon={<FolderOpen size={24} />}
              title="当前筛选条件下暂无本地资源"
              description="可切换资源类型或清空筛选条件查看全部活跃会话附件。"
            />
          ) : kind === 'image' ? (
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fill, minmax(176px, 1fr))',
                gap: 12,
              }}
            >
              {items.map((it, idx) => (
                <div
                  key={`${it.session_username}-${it.local_id}-${idx}`}
                  className="surface-card"
                  style={{ padding: 8, display: 'flex', flexDirection: 'column', gap: 8 }}
                >
                  <ResourceImageThumb
                    url={it.preview_url}
                    alt={it.title}
                    eager={idx < 24}
                    onClick={() => openLightbox(imageLightboxItems, idx)}
                  />
                  <div style={{ padding: '0 4px 2px', minWidth: 0 }}>
                    <div
                      style={{
                        fontSize: 12.5,
                        fontWeight: 600,
                        whiteSpace: 'nowrap',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                      }}
                      title={it.session_title}
                    >
                      {it.session_title}
                    </div>
                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        marginTop: 2,
                        fontSize: 11,
                        color: 'var(--text-tertiary)',
                      }}
                    >
                      <span className="tabular-nums">{(it.create_time || '').slice(0, 10)}</span>
                      <button
                        type="button"
                        className="btn btn-ghost btn-xs"
                        style={{ height: 20, padding: '0 5px', fontSize: 11 }}
                        onClick={() =>
                          selectSession(it.session_username, it.session_title, {
                            targetDate: (it.create_time || '').split(' ')[0] || null,
                            highlightLocalId: it.local_id,
                          })
                        }
                      >
                        定位
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          ) : kind === 'video' ? (
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fill, minmax(220px, 1fr))',
                gap: 14,
              }}
            >
              {items.map((it, idx) => (
                <div
                  key={`${it.session_username}-${it.local_id}-${idx}`}
                  className="surface-card"
                  style={{ padding: 8, display: 'flex', flexDirection: 'column', gap: 8 }}
                >
                  <div
                    className="chat-video-card"
                    style={{ width: '100%', height: 142 }}
                    onClick={() => {
                      if (it.has_video && it.video_url) {
                        openVideoModal(
                          it.video_url,
                          `${it.session_title}`,
                          `${it.sender_name} · ${it.create_time}`,
                        );
                      } else {
                        showToast('该视频仅留有缩略图，原视频尚未在微信客户端下载缓存');
                      }
                    }}
                  >
                    {it.thumb_url ? <img src={it.thumb_url} alt="" loading="lazy" /> : null}
                    <span className="chat-video-play-pill">
                      <Play size={18} fill="currentColor" />
                    </span>
                    <span
                      className="tabular-nums"
                      style={{
                        position: 'absolute',
                        right: 8,
                        bottom: 6,
                        fontSize: 10.5,
                        padding: '2px 6px',
                        borderRadius: 4,
                        background: 'rgba(0,0,0,0.62)',
                        color: '#fff',
                      }}
                    >
                      {it.has_video ? (it.size_bytes ? formatBytes(it.size_bytes) : '可播放') : '仅封面'}
                    </span>
                  </div>
                  <div style={{ padding: '0 4px 2px' }}>
                    <div
                      style={{
                        fontSize: 12.5,
                        fontWeight: 600,
                        whiteSpace: 'nowrap',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                      }}
                    >
                      {it.session_title}
                    </div>
                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        fontSize: 11,
                        color: 'var(--text-tertiary)',
                        marginTop: 2,
                      }}
                    >
                      <span>{it.sender_name} · {(it.create_time || '').slice(0, 10)}</span>
                      <button
                        type="button"
                        className="btn btn-ghost btn-xs"
                        style={{ height: 20, padding: '0 5px', fontSize: 11 }}
                        onClick={() =>
                          selectSession(it.session_username, it.session_title, {
                            targetDate: (it.create_time || '').split(' ')[0] || null,
                            highlightLocalId: it.local_id,
                          })
                        }
                      >
                        定位
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="modern-table-wrap">
              <table className="modern-table">
                <thead>
                  <tr>
                    <th>格式</th>
                    <th>文件名称</th>
                    <th>文件大小</th>
                    <th>所属会话 / 发送人</th>
                    <th>发送时间</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((it, idx) => {
                    const badge = getFileBadgeStyle(it.file_ext);
                    return (
                      <tr key={`${it.session_username}-${it.local_id}-${idx}`}>
                        <td>
                          <span
                            style={{
                              display: 'inline-block',
                              padding: '2px 7px',
                              borderRadius: 5,
                              fontSize: 11,
                              fontWeight: 700,
                              background: badge.bg,
                              color: badge.color,
                            }}
                          >
                            {badge.label}
                          </span>
                        </td>
                        <td style={{ fontWeight: 500, maxWidth: 320, wordBreak: 'break-all' }}>
                          {it.title}
                        </td>
                        <td className="tabular-nums" style={{ color: 'var(--text-secondary)' }}>
                          {it.size_bytes ? formatBytes(it.size_bytes) : '—'}
                        </td>
                        <td>
                          <div style={{ fontWeight: 500 }}>{it.session_title}</div>
                          <div style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>
                            {it.sender_name}
                          </div>
                        </td>
                        <td className="tabular-nums" style={{ color: 'var(--text-tertiary)' }}>
                          {(it.create_time || '').slice(0, 16)}
                        </td>
                        <td>
                          <div style={{ display: 'flex', gap: 6 }}>
                            <button
                              type="button"
                              className="btn btn-ghost btn-xs"
                              onClick={() =>
                                selectSession(it.session_username, it.session_title, {
                                  targetDate: (it.create_time || '').split(' ')[0] || null,
                                  highlightLocalId: it.local_id,
                                })
                              }
                            >
                              <MessageSquare size={12} />
                              <span>定位</span>
                            </button>
                            {it.has_local_file && it.download_url ? (
                              <a
                                href={it.download_url}
                                download
                                className="btn btn-outline btn-xs"
                                style={{ textDecoration: 'none' }}
                              >
                                <Download size={12} />
                                <span>下载</span>
                              </a>
                            ) : (
                              <span style={{ fontSize: 11.5, color: 'var(--text-tertiary)', alignSelf: 'center' }}>
                                未落盘
                              </span>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          {hasMore ? (
            <div style={{ textAlign: 'center', marginTop: 12 }}>
              <button
                type="button"
                className="btn btn-outline btn-sm"
                disabled={loadingMore}
                onClick={() => loadResources(false, items.length)}
              >
                {loadingMore ? '正在加载更多资源...' : '加载更多本地资源'}
              </button>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
};
