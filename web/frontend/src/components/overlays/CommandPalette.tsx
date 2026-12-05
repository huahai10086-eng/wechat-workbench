import React, { useEffect, useMemo, useState } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import { Command } from 'cmdk';
import {
  BarChart3,
  BookOpen,
  Clock,
  Compass,
  Download,
  FolderOpen,
  Inbox,
  Lock,
  MessageSquare,
  Moon,
  PanelRight,
  RefreshCw,
  Search,
  Settings,
  Sparkles,
  Sun,
  Users,
} from 'lucide-react';
import { apiGet } from '../../api/client';
import { useWorkbench } from '../../context/WorkbenchContext';
import type { MessageSearchHit, NavViewId } from '../../types/api';
import { Avatar } from '../ui/Avatar';

const PAGE_ITEMS: { id: NavViewId; label: string; keywords: string; icon: React.ReactNode }[] = [
  { id: 'chat', label: '聊天主视窗', keywords: 'chat 会话 消息 微信', icon: <MessageSquare size={15} /> },
  { id: 'agent', label: 'AI 聊天问答', keywords: 'agent ai 提问 检索 gpt', icon: <Sparkles size={15} /> },
  { id: 'moments', label: '朋友圈动态', keywords: 'moments sns 朋友圈 九宫格', icon: <Compass size={15} /> },
  { id: 'inbox', label: '灵感信箱与沉默提醒', keywords: 'inbox 信箱 总结 沉默 破冰', icon: <Inbox size={15} /> },
  { id: 'contacts', label: '通讯录与名片', keywords: 'contacts 通讯录 好友 群聊 公众号', icon: <Users size={15} /> },
  { id: 'resources', label: '资源浏览（图片/视频/文件）', keywords: 'resources 资源 图片 视频 附件', icon: <FolderOpen size={15} /> },
  { id: 'analytics', label: '聊天分析与词云大屏', keywords: 'analytics 分析 统计 热力图 词云 防撤回', icon: <BarChart3 size={15} /> },
  { id: 'annual', label: '年度回顾与双人纪念', keywords: 'annual report 年报 双人 记忆', icon: <BookOpen size={15} /> },
  { id: 'footprint', label: '我的足迹与共同旅程', keywords: 'footprint 足迹 时间线 @我 里程碑', icon: <Clock size={15} /> },
  { id: 'export', label: '导出中心与数据库快照备份', keywords: 'export backup 导出 备份 excel html', icon: <Download size={15} /> },
  { id: 'settings', label: '工作台设置与应用锁', keywords: 'settings 设置 主题 密码 通知', icon: <Settings size={15} /> },
];

export const CommandPalette: React.FC = () => {
  const {
    commandOpen,
    setCommandOpen,
    uncollapsedSessions,
    sessions,
    selectSession,
    setCurrentView,
    effectiveTheme,
    toggleQuickTheme,
    triggerManualSync,
    drawerOpen,
    setDrawerOpen,
    settings,
    lockWorkbenchNow,
  } = useWorkbench();

  const [query, setQuery] = useState('');
  const [msgHits, setMsgHits] = useState<MessageSearchHit[]>([]);
  const [searchingMsgs, setSearchingMsgs] = useState(false);

  const candidateSessions = useMemo(() => {
    const base = uncollapsedSessions.length ? uncollapsedSessions : sessions;
    return base.filter((s) => !s.is_biz_folder);
  }, [sessions, uncollapsedSessions]);

  const friends = useMemo(
    () =>
      candidateSessions
        .filter((s) => !s.is_chatroom && !s.biz_type && !s.username.startsWith('gh_'))
        .slice(0, 80),
    [candidateSessions],
  );

  const groups = useMemo(
    () => candidateSessions.filter((s) => s.is_chatroom).slice(0, 80),
    [candidateSessions],
  );

  useEffect(() => {
    if (!commandOpen) {
      setQuery('');
      setMsgHits([]);
      return;
    }
  }, [commandOpen]);

  // 跨会话消息全文检索（输入满 2 字防抖触发）
  useEffect(() => {
    const q = query.trim();
    if (!commandOpen || q.length < 2) {
      setMsgHits([]);
      setSearchingMsgs(false);
      return;
    }
    let cancelled = false;
    setSearchingMsgs(true);
    const timer = window.setTimeout(async () => {
      try {
        const res = await apiGet<{ status: string; items: MessageSearchHit[] }>(
          `/api/messages/search?query=${encodeURIComponent(q)}&limit=12&fast=1`,
        );
        if (!cancelled) {
          setMsgHits(res.items || []);
        }
      } catch {
        if (!cancelled) setMsgHits([]);
      } finally {
        if (!cancelled) setSearchingMsgs(false);
      }
    }, 220);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [commandOpen, query]);

  const closeAndRun = (fn: () => void) => {
    setCommandOpen(false);
    fn();
  };

  return (
    <Dialog.Root open={commandOpen} onOpenChange={setCommandOpen}>
      <Dialog.Portal>
        <Dialog.Overlay className="dialog-overlay" />
        <Dialog.Content
          className="cmdk-dialog-content"
          aria-label="全局命令面板"
        >
          <Dialog.Title style={{ position: 'absolute', width: 1, height: 1, overflow: 'hidden', clip: 'rect(0,0,0,0)' }}>
            全局命令与搜索面板
          </Dialog.Title>
          <Command loop shouldFilter={true}>
            <div className="cmdk-input-row">
              <Search size={16} style={{ color: 'var(--text-tertiary)', flexShrink: 0 }} />
              <Command.Input
                value={query}
                onValueChange={setQuery}
                placeholder="搜索好友、群聊、历史消息，或输入功能页名称..."
                autoFocus
              />
              <span className="kbd-shortcut">ESC</span>
            </div>

            <Command.List>
              <Command.Empty>
                {searchingMsgs ? '正在检索本地聊天数据库...' : '没有找到匹配的联系人、群聊或命令'}
              </Command.Empty>

              <Command.Group heading="功能页面跳转">
                {PAGE_ITEMS.map((p) => (
                  <Command.Item
                    key={p.id}
                    value={`${p.label} ${p.keywords}`}
                    onSelect={() => closeAndRun(() => setCurrentView(p.id))}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                      <span style={{ color: 'var(--text-secondary)', display: 'inline-flex' }}>{p.icon}</span>
                      <span>{p.label}</span>
                    </div>
                    <span style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>前往页面</span>
                  </Command.Item>
                ))}
              </Command.Group>

              <Command.Group heading="快捷操作">
                <Command.Item
                  value="切换浅色深色主题 外观 toggle theme dark light"
                  onSelect={() => closeAndRun(() => toggleQuickTheme())}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                    {effectiveTheme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
                    <span>切换为{effectiveTheme === 'dark' ? '浅色' : '深色'}外观模式</span>
                  </div>
                  <span style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>外观</span>
                </Command.Item>

                <Command.Item
                  value="展开收起右侧客户档案商机抽屉 inspector crm drawer"
                  onSelect={() =>
                    closeAndRun(() => {
                      setCurrentView('chat');
                      setDrawerOpen(!drawerOpen);
                    })
                  }
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                    <PanelRight size={15} />
                    <span>{drawerOpen ? '收起右侧档案面板' : '展开右侧客户档案与商机面板'}</span>
                  </div>
                  <span style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>分栏</span>
                </Command.Item>

                <Command.Item
                  value="同步更新最新聊天记录 sync refresh"
                  onSelect={() => closeAndRun(() => triggerManualSync())}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                    <RefreshCw size={15} />
                    <span>立即同步最新聊天记录</span>
                  </div>
                  <span style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>只读同步</span>
                </Command.Item>

                {settings.authEnabled && settings.hasPassword ? (
                  <Command.Item
                    value="立即锁定工作台 锁屏 lock"
                    onSelect={() => closeAndRun(() => lockWorkbenchNow())}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                      <Lock size={15} />
                      <span>立即锁定工作台</span>
                    </div>
                    <span style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>安全</span>
                  </Command.Item>
                ) : null}
              </Command.Group>

              {friends.length > 0 ? (
                <Command.Group heading="单聊联系人">
                  {friends.map((f) => (
                    <Command.Item
                      key={`f-${f.username}`}
                      value={`好友 单聊 ${f.display_name} ${f.username} ${f.summary || ''}`}
                      onSelect={() =>
                        closeAndRun(() => selectSession(f.username, f.display_name))
                      }
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 9, minWidth: 0 }}>
                        <Avatar name={f.display_name} url={f.avatar_url} size={24} />
                        <span style={{ fontWeight: 500 }}>{f.display_name}</span>
                      </div>
                      <span
                        style={{
                          fontSize: 11,
                          color: 'var(--text-tertiary)',
                          maxWidth: 180,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {f.summary || '打开单聊'}
                      </span>
                    </Command.Item>
                  ))}
                </Command.Group>
              ) : null}

              {groups.length > 0 ? (
                <Command.Group heading="微信群聊">
                  {groups.map((g) => (
                    <Command.Item
                      key={`g-${g.username}`}
                      value={`群聊 ${g.display_name} ${g.username} ${g.summary || ''}`}
                      onSelect={() =>
                        closeAndRun(() => selectSession(g.username, g.display_name))
                      }
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 9, minWidth: 0 }}>
                        <Avatar name={g.display_name} url={g.avatar_url} size={24} />
                        <span style={{ fontWeight: 500 }}>{g.display_name}</span>
                      </div>
                      <span style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>打开群聊</span>
                    </Command.Item>
                  ))}
                </Command.Group>
              ) : null}

              {msgHits.length > 0 ? (
                <Command.Group heading={`全库聊天内容命中 (${msgHits.length})`}>
                  {msgHits.map((hit) => (
                    <Command.Item
                      key={`hit-${hit.session_username}-${hit.local_id}`}
                      value={`${query} 消息命中 ${hit.session_title} ${hit.content}`}
                      onSelect={() =>
                        closeAndRun(() => {
                          const dt = (hit.create_time || '').split(' ')[0] || null;
                          selectSession(hit.session_username, hit.session_title, {
                            targetDate: dt,
                            highlightLocalId: hit.local_id,
                          });
                        })
                      }
                    >
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div style={{ fontSize: 12.5, fontWeight: 600 }}>{hit.session_title}</div>
                        <div
                          style={{
                            fontSize: 11.5,
                            color: 'var(--text-secondary)',
                            whiteSpace: 'nowrap',
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                          }}
                        >
                          {hit.content}
                        </div>
                      </div>
                      <span
                        className="tabular-nums"
                        style={{ fontSize: 11, color: 'var(--text-tertiary)', flexShrink: 0 }}
                      >
                        {(hit.create_time || '').slice(0, 10)}
                      </span>
                    </Command.Item>
                  ))}
                </Command.Group>
              ) : null}
            </Command.List>

            <div className="cmdk-footer">
              <span>↑↓ 选择条目 · Enter 确认跳转</span>
              <span>本地 SQLite 只读检索 · ⌘K 随时唤起</span>
            </div>
          </Command>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
};
