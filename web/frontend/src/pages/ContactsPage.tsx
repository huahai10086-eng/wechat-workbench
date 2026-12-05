import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ImperativePanelHandle, Panel, PanelGroup } from 'react-resizable-panels';
import { BookOpen, Clock, Compass, MessageSquare, Search, Users, X } from 'lucide-react';
import { Virtuoso } from 'react-virtuoso';
import { apiGet } from '../api/client';
import { Avatar } from '../components/ui/Avatar';
import { ResizeHandle } from '../components/ui/ResizeHandle';
import { EmptyState, SessionSkeletonList } from '../components/ui/StateViews';
import { useWorkbench } from '../context/WorkbenchContext';
import type { ContactItem } from '../types/api';

const CAT_TABS: { id: string; label: string }[] = [
  { id: 'friend', label: '好友' },
  { id: 'chatroom', label: '群聊' },
  { id: 'subscription', label: '订阅号' },
  { id: 'service', label: '服务号' },
];

const CAT_LABELS: Record<string, string> = {
  friend: '微信好友',
  chatroom: '微信群聊',
  subscription: '订阅号',
  service: '服务号',
};

export const ContactsPage: React.FC = () => {
  const {
    accountVersion,
    selectSession,
    setContactMomentsTarget,
    openDualReportFor,
    openRelationTimelineFor,
  } = useWorkbench();

  const leftRef = useRef<ImperativePanelHandle | null>(null);

  const [category, setCategory] = useState('friend');
  const [query, setQuery] = useState('');
  const [contacts, setContacts] = useState<ContactItem[]>([]);
  const [total, setTotal] = useState(0);
  // 首次挂载即处于加载态：先出骨架，避免“0 项/没有找到”空状态闪一下再变成真实内容
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<ContactItem | null>(null);

  const loadContacts = useCallback(async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams({
        category,
        query: query.trim(),
        limit: '1000',
      });
      const res = await apiGet<{
        status: string;
        total: number;
        contacts: ContactItem[];
      }>(`/api/contacts?${params.toString()}`);
      if (res.status === 'ok') {
        const list = res.contacts || [];
        setContacts(list);
        setTotal(Number(res.total || list.length));
        setSelected((prev) =>
          prev && list.some((c) => c.username === prev.username) ? prev : list[0] || null,
        );
      }
    } catch {
      setContacts([]);
      setTotal(0);
    } finally {
      setLoading(false);
    }
  }, [category, query]);

  useEffect(() => {
    const t = window.setTimeout(() => {
      loadContacts();
    }, query ? 160 : 0);
    return () => window.clearTimeout(t);
  }, [category, query, accountVersion, loadContacts]);

  return (
    <div className="feature-page-shell" data-testid="page-contacts">
      <PanelGroup direction="horizontal" autoSaveId="wx-contacts-split-v2">
        <Panel
          ref={leftRef}
          defaultSize={30}
          minSize={22}
          maxSize={46}
          style={{
            background: 'var(--bg-sidebar)',
            display: 'flex',
            flexDirection: 'column',
          }}
        >
          <div style={{ padding: '14px 14px 8px', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <span style={{ fontSize: 15, fontWeight: 650 }}>通讯录</span>
            <span className="tabular-nums" style={{ fontSize: 11.5, color: 'var(--text-tertiary)' }}>
              {loading && total === 0 ? '读取中…' : `共 ${total.toLocaleString()} 项`}
            </span>
          </div>

          <div style={{ padding: '0 12px 8px' }}>
            <div className="search-box-wrap">
              <span className="search-box-icon">
                <Search size={14} />
              </span>
              <input
                type="text"
                className="search-box-input"
                placeholder="搜索备注、昵称或微信号..."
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

          <div className="session-filter-bar">
            {CAT_TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                className={`session-filter-pill ${category === t.id ? 'active' : ''}`}
                onClick={() => setCategory(t.id)}
              >
                {t.label}
              </button>
            ))}
          </div>

          <div style={{ flex: 1, minHeight: 0 }}>
            {loading && contacts.length === 0 ? (
              <SessionSkeletonList count={9} />
            ) : contacts.length === 0 ? (
              <EmptyState icon={<Users size={22} />} title="没有找到匹配的联系人" />
            ) : (
              <Virtuoso
                style={{ height: '100%' }}
                data={contacts}
                initialItemCount={Math.min(contacts.length, 24)}
                computeItemKey={(_, item) => item.username}
                itemContent={(_, c) => {
                  const active = selected?.username === c.username;
                  const sub =
                    c.category === 'chatroom' && c.member_count
                      ? `${c.member_count} 位群成员`
                      : c.alias || c.nick_name || c.username;

                  return (
                    <div
                      className={`session-row ${active ? 'active' : ''}`}
                      onClick={() => setSelected(c)}
                    >
                      <Avatar name={c.display_name} url={c.avatar_url} size={38} />
                      <div className="session-row-body">
                        <div className="session-row-title">{c.display_name}</div>
                        <div className="session-row-snippet">{sub}</div>
                      </div>
                    </div>
                  );
                }}
              />
            )}
          </div>
        </Panel>

        <ResizeHandle onReset={() => leftRef.current?.resize(30)} />

        <Panel defaultSize={70} minSize={44}>
          <div
            style={{
              height: '100%',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              padding: 32,
              background: 'var(--bg-canvas)',
              overflowY: 'auto',
            }}
          >
            {!selected ? (
              <EmptyState icon={<Users size={26} />} title="选择左侧联系人或群聊查看详细名片" />
            ) : (
              <div
                className="surface-card"
                style={{
                  width: 'min(520px, 100%)',
                  padding: '28px 30px',
                }}
              >
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 18,
                    paddingBottom: 20,
                    borderBottom: '1px solid var(--border-default)',
                  }}
                >
                  <Avatar name={selected.display_name} url={selected.avatar_url} size={64} />
                  <div style={{ minWidth: 0 }}>
                    <h2 style={{ fontSize: 20, fontWeight: 650, marginBottom: 6 }}>
                      {selected.display_name}
                    </h2>
                    <span
                      style={{
                        padding: '2px 9px',
                        borderRadius: 99,
                        fontSize: 11.5,
                        fontWeight: 600,
                        background: 'var(--accent-soft)',
                        color: 'var(--accent)',
                      }}
                    >
                      {CAT_LABELS[selected.category] || selected.category}
                    </span>
                  </div>
                </div>

                <div style={{ padding: '16px 0', display: 'flex', flexDirection: 'column', gap: 11 }}>
                  {selected.remark ? (
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 13 }}>
                      <span style={{ color: 'var(--text-tertiary)' }}>备注名称</span>
                      <span style={{ fontWeight: 500 }}>{selected.remark}</span>
                    </div>
                  ) : null}
                  {selected.nick_name ? (
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 13 }}>
                      <span style={{ color: 'var(--text-tertiary)' }}>微信昵称</span>
                      <span>{selected.nick_name}</span>
                    </div>
                  ) : null}
                  {selected.alias ? (
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 13 }}>
                      <span style={{ color: 'var(--text-tertiary)' }}>微信号</span>
                      <span style={{ fontFamily: 'var(--font-mono)', fontSize: 12.5 }}>
                        {selected.alias}
                      </span>
                    </div>
                  ) : null}
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 13 }}>
                    <span style={{ color: 'var(--text-tertiary)' }}>本地标识</span>
                    <span
                      style={{
                        fontFamily: 'var(--font-mono)',
                        fontSize: 12,
                        color: 'var(--text-secondary)',
                      }}
                    >
                      {selected.username}
                    </span>
                  </div>
                  {selected.member_count ? (
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 13 }}>
                      <span style={{ color: 'var(--text-tertiary)' }}>群成员数</span>
                      <span className="tabular-nums">{selected.member_count} 人</span>
                    </div>
                  ) : null}
                  {selected.last_time ? (
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 13 }}>
                      <span style={{ color: 'var(--text-tertiary)' }}>最近互动时间</span>
                      <span className="tabular-nums">{selected.last_time}</span>
                    </div>
                  ) : null}
                  {selected.description ? (
                    <div style={{ display: 'flex', justifyContent: 'space-between', gap: 16, fontSize: 13 }}>
                      <span style={{ color: 'var(--text-tertiary)', flexShrink: 0 }}>个性签名</span>
                      <span style={{ textAlign: 'right', color: 'var(--text-secondary)' }}>
                        {selected.description}
                      </span>
                    </div>
                  ) : null}
                </div>

                <div
                  style={{
                    paddingTop: 18,
                    borderTop: '1px solid var(--border-default)',
                    display: 'flex',
                    flexWrap: 'wrap',
                    gap: 8,
                  }}
                >
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => selectSession(selected.username, selected.display_name)}
                  >
                    <MessageSquare size={14} />
                    <span>查看聊天记录</span>
                  </button>

                  {selected.category === 'friend' ? (
                    <>
                      <button
                        type="button"
                        className="btn btn-outline"
                        onClick={() =>
                          setContactMomentsTarget({
                            username: selected.username,
                            displayName: selected.display_name,
                            avatarUrl: selected.avatar_url,
                          })
                        }
                      >
                        <Compass size={14} />
                        <span>TA的朋友圈</span>
                      </button>
                      <button
                        type="button"
                        className="btn btn-outline"
                        onClick={() => openDualReportFor(selected.username)}
                      >
                        <BookOpen size={14} />
                        <span>双人年度报告</span>
                      </button>
                      <button
                        type="button"
                        className="btn btn-outline"
                        onClick={() => openRelationTimelineFor(selected.username)}
                      >
                        <Clock size={14} />
                        <span>共同旅程时间线</span>
                      </button>
                    </>
                  ) : null}
                </div>
              </div>
            )}
          </div>
        </Panel>
      </PanelGroup>
    </div>
  );
};
