import React, { useEffect, useState } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import { Compass, ExternalLink, MapPin, MessageSquare, X } from 'lucide-react';
import { apiGet } from '../../api/client';
import { useWorkbench } from '../../context/WorkbenchContext';
import type { LightboxImageItem, MomentItem } from '../../types/api';
import { Avatar } from '../ui/Avatar';
import { EmptyState } from '../ui/StateViews';
import { renderWeChatRichText } from '../../utils/wechatEmojis';

export const ContactMomentsDialog: React.FC = () => {
  const {
    contactMomentsTarget,
    setContactMomentsTarget,
    openLightbox,
    selectSession,
  } = useWorkbench();

  const [items, setItems] = useState<MomentItem[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!contactMomentsTarget) return;
    let cancelled = false;
    setLoading(true);
    (async () => {
      try {
        const res = await apiGet<{
          status: string;
          moments: MomentItem[];
          total: number;
        }>(
          `/api/moments?username=${encodeURIComponent(contactMomentsTarget.username)}&limit=100&offset=0`,
        );
        if (!cancelled) {
          setItems(res.moments || []);
          setTotal(res.total || 0);
        }
      } catch {
        if (!cancelled) {
          setItems([]);
          setTotal(0);
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [contactMomentsTarget]);

  if (!contactMomentsTarget) return null;

  return (
    <Dialog.Root
      open={Boolean(contactMomentsTarget)}
      onOpenChange={(o) => !o && setContactMomentsTarget(null)}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="dialog-overlay" />
        <Dialog.Content
          className="dialog-content"
          style={{ width: 'min(660px, calc(100vw - 32px))', height: 'min(780px, 86vh)' }}
        >
          <div
            style={{
              padding: '16px 20px',
              borderBottom: '1px solid var(--border-default)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 12,
              background: 'var(--bg-subtle)',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 11, minWidth: 0 }}>
              <Avatar
                name={contactMomentsTarget.displayName}
                url={contactMomentsTarget.avatarUrl}
                size={38}
              />
              <div style={{ minWidth: 0 }}>
                <Dialog.Title style={{ fontSize: 15.5, fontWeight: 650 }}>
                  {contactMomentsTarget.displayName} 的朋友圈
                </Dialog.Title>
                <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }} className="tabular-nums">
                  本机只读共收录 {total} 条动态
                </div>
              </div>
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <button
                type="button"
                className="btn btn-outline btn-sm"
                onClick={() => {
                  const t = contactMomentsTarget;
                  setContactMomentsTarget(null);
                  selectSession(t.username, t.displayName);
                }}
              >
                <MessageSquare size={13} />
                <span>打开会话</span>
              </button>
              <Dialog.Close asChild>
                <button type="button" className="icon-btn" aria-label="关闭">
                  <X size={17} />
                </button>
              </Dialog.Close>
            </div>
          </div>

          <div style={{ flex: 1, overflowY: 'auto', padding: '16px 20px' }}>
            {loading ? (
              <div style={{ padding: 36, textAlign: 'center', color: 'var(--text-tertiary)' }}>
                正在读取该联系人的朋友圈时间线...
              </div>
            ) : items.length === 0 ? (
              <EmptyState
                icon={<Compass size={24} />}
                title="暂无该联系人的本地朋友圈记录"
                description="本机 sns.db 中未检索到该好友发布的历史朋友圈。"
              />
            ) : (
              items.map((post) => {
                const imgs = (post.media || []).filter((m) => m.type !== 'video');
                const lightboxList: LightboxImageItem[] = imgs.map((m) => ({
                  url: m.full_url || m.local_url || m.remote_url || m.url || m.thumb,
                  sender: post.author_name,
                  time: post.create_time,
                  caption: post.text,
                }));
                const cols =
                  post.media.length === 1 ? 'cols-1' : post.media.length <= 4 ? 'cols-2' : 'cols-3';

                return (
                  <div key={`${post.id}-${post.tid}`} className="moment-post-card">
                    <Avatar name={post.author_name} url={post.avatar_url} size={36} />
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
                        <span style={{ fontWeight: 600, fontSize: 13.5 }}>{post.author_name}</span>
                        <span className="tabular-nums" style={{ fontSize: 11.5, color: 'var(--text-tertiary)' }}>
                          {post.create_time}
                        </span>
                      </div>

                      {post.text ? <div className="moment-body-text">{renderWeChatRichText(post.text)}</div> : null}

                      {post.media && post.media.length > 0 ? (
                        <div className={`moment-grid ${cols}`}>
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
                                    fontSize: 11.5,
                                    color: 'var(--text-tertiary)',
                                  }}
                                >
                                  朋友圈视频
                                </div>
                              );
                            }
                            const thumbSrc = m.thumb_url || m.local_thumb_url || m.remote_thumb_url || m.local_url || m.thumb || m.url;
                            const imgIdx = imgs.indexOf(m);
                            return (
                              <div
                                key={`${m.media_id}-${idx}`}
                                className="moment-thumb-cell"
                                role="button"
                                tabIndex={0}
                                onClick={() => openLightbox(lightboxList, Math.max(0, imgIdx))}
                              >
                                <img src={thumbSrc} alt="" loading="lazy" />
                              </div>
                            );
                          })}
                        </div>
                      ) : null}

                      {post.shared_title ? (
                        <div
                          style={{
                            marginTop: 8,
                            padding: '8px 11px',
                            borderRadius: 7,
                            background: 'var(--bg-subtle)',
                            border: '1px solid var(--border-subtle)',
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            gap: 8,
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

                      {post.location ? (
                        <div
                          style={{
                            marginTop: 6,
                            fontSize: 11.5,
                            color: 'var(--text-tertiary)',
                            display: 'flex',
                            alignItems: 'center',
                            gap: 4,
                          }}
                        >
                          <MapPin size={12} />
                          <span>{post.location}</span>
                        </div>
                      ) : null}
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
};
