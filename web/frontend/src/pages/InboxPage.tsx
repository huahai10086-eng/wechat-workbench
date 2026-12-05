import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ImperativePanelHandle, Panel, PanelGroup } from 'react-resizable-panels';
import {
  BellRing,
  CheckCheck,
  Copy,
  FilePlus2,
  Inbox,
  MessageSquare,
  Search,
  Sparkles,
  Trash2,
  Users,
} from 'lucide-react';
import { apiGet, apiPost } from '../api/client';
import { ConfirmDialog } from '../components/ui/ConfirmDialog';
import { ResizeHandle } from '../components/ui/ResizeHandle';
import { SegmentedTabs } from '../components/ui/SegmentedTabs';
import { EmptyState } from '../components/ui/StateViews';
import { useWorkbench } from '../context/WorkbenchContext';
import type { InsightRecord, SilentContact } from '../types/api';
import { copyToClipboard, renderSafeMarkdownHtml } from '../utils/format';

const TYPE_LABELS: Record<string, string> = {
  group_summary: '群聊总结',
  silence_reminder: '沉默提醒',
  message_parse: '单条消息详析',
  ai_footprint: 'AI 足迹复盘',
};

export const InboxPage: React.FC = () => {
  const {
    accountVersion,
    settings,
    uncollapsedSessions,
    sessions,
    selectSession,
    setCurrentView,
    refreshStatus,
    showToast,
  } = useWorkbench();

  const listPanelRef = useRef<ImperativePanelHandle | null>(null);

  const [sourceType, setSourceType] = useState('all');
  const [query, setQuery] = useState('');
  const [records, setRecords] = useState<InsightRecord[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [quickGroupTalker, setQuickGroupTalker] = useState('');
  const [summarizing, setSummarizing] = useState(false);

  // 沉默重要联系人扫描面板
  const [silentOpen, setSilentOpen] = useState(false);
  const [silentDays, setSilentDays] = useState(14);
  const [silentContacts, setSilentContacts] = useState<SilentContact[]>([]);
  const [silentLoading, setSilentLoading] = useState(false);

  const [kbTarget, setKbTarget] = useState<InsightRecord | null>(null);

  const loadRecords = useCallback(async () => {
    try {
      const params = new URLSearchParams({
        source_type: sourceType,
        query: query.trim(),
        limit: '120',
      });
      const res = await apiGet<{ status: string; records: InsightRecord[] }>(
        `/api/insights?${params.toString()}`,
      );
      if (res.status === 'ok') {
        const list = res.records || [];
        setRecords(list);
        if (list.length > 0 && (!selectedId || !list.some((r) => r.id === selectedId))) {
          setSelectedId(list[0].id);
        } else if (list.length === 0) {
          setSelectedId(null);
        }
      }
    } catch {
      // Ignore
    }
  }, [query, selectedId, sourceType]);

  useEffect(() => {
    if (accountVersion > 0) {
      setSelectedId(null);
      setQuickGroupTalker('');
    }
    loadRecords();
  }, [sourceType, query, accountVersion]); // eslint-disable-line react-hooks/exhaustive-deps

  const groups = (uncollapsedSessions.length ? uncollapsedSessions : sessions).filter(
    (s) => s.is_chatroom,
  );

  const activeRecord = records.find((r) => r.id === selectedId) || null;

  const handleQuickSummary = async () => {
    if (!quickGroupTalker) {
      showToast('请先选择一个群聊');
      return;
    }
    if (!settings.aiEnabled) {
      showToast('AI 功能默认关闭，请先在【设置 → AI 设置】开启');
      setCurrentView('settings');
      return;
    }
    setSummarizing(true);
    try {
      await apiPost('/api/ai/group_summary', { talker: quickGroupTalker, hours: 24 });
      await loadRecords();
      await refreshStatus();
      showToast('已完成本群近况梳理并归档');
    } catch (err) {
      showToast(err instanceof Error ? err.message : '群总结生成失败');
    } finally {
      setSummarizing(false);
    }
  };

  const scanSilent = async (withAi: boolean) => {
    if (withAi && !settings.aiEnabled) {
      showToast('AI 功能默认关闭，请先在【设置 → AI 设置】开启后再生成破冰建议');
      return;
    }
    setSilentLoading(true);
    try {
      const res = withAi
        ? await apiPost<{
            status: string;
            contacts: SilentContact[];
            generated_insights?: unknown[];
          }>('/api/ai/silent_scan', { days: silentDays, generate_ai: true, max_ai_count: 3 })
        : await apiGet<{ status: string; contacts: SilentContact[] }>(
            `/api/ai/silent_contacts?days=${silentDays}`,
          );
      setSilentContacts(res.contacts || []);
      if (withAi) {
        await loadRecords();
        await refreshStatus();
        showToast('已为重要沉默联系人生成破冰建议并写入信箱');
      }
    } catch (err) {
      showToast(err instanceof Error ? err.message : '扫描失败');
    } finally {
      setSilentLoading(false);
    }
  };

  return (
    <div className="feature-page-shell" data-testid="page-inbox">
      <header className="feature-page-header">
        <div>
          <h1 className="feature-page-title">灵感信箱</h1>
          <p className="feature-page-sub">
            收纳群聊 AI 总结、沉默重要联系人提醒、消息深度解析与足迹复盘
          </p>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <select
            className="wx-select"
            style={{ maxWidth: 190 }}
            value={quickGroupTalker}
            onChange={(e) => setQuickGroupTalker(e.target.value)}
          >
            <option value="">选择群聊快速总结...</option>
            {groups.slice(0, 90).map((g) => (
              <option key={g.username} value={g.username}>
                {g.display_name}
              </option>
            ))}
          </select>

          <button
            type="button"
            className="btn btn-outline btn-sm"
            disabled={summarizing}
            onClick={handleQuickSummary}
          >
            <Sparkles size={13} />
            <span>{summarizing ? '正在总结...' : '生成群总结'}</span>
          </button>

          <button
            type="button"
            className={`btn btn-sm ${silentOpen ? 'btn-primary' : 'btn-outline'}`}
            onClick={() => {
              const next = !silentOpen;
              setSilentOpen(next);
              if (next && silentContacts.length === 0) scanSilent(false);
            }}
          >
            <BellRing size={13} />
            <span>沉默联系人雷达</span>
          </button>

          <button
            type="button"
            className="btn btn-outline btn-sm"
            onClick={async () => {
              await apiPost('/api/insights/mark_read', { mark_all: true });
              await loadRecords();
              await refreshStatus();
              showToast('已全部标为已读');
            }}
          >
            <CheckCheck size={13} />
            <span>全部已读</span>
          </button>
        </div>
      </header>

      {silentOpen ? (
        <div
          style={{
            padding: '14px 24px',
            background: 'var(--bg-subtle)',
            borderBottom: '1px solid var(--border-default)',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10, gap: 12 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <Users size={15} style={{ color: 'var(--accent)' }} />
              <strong style={{ fontSize: 13 }}>历史高频互动但近期未联系的重要好友</strong>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span style={{ fontSize: 12, color: 'var(--text-secondary)' }}>超过</span>
              <input
                type="number"
                className="wx-input tabular-nums"
                style={{ width: 64, height: 27 }}
                min={1}
                max={365}
                value={silentDays}
                onChange={(e) => setSilentDays(Number(e.target.value) || 14)}
              />
              <span style={{ fontSize: 12, color: 'var(--text-secondary)' }}>天未联系</span>
              <button
                type="button"
                className="btn btn-outline btn-xs"
                disabled={silentLoading}
                onClick={() => scanSilent(false)}
              >
                本地重扫
              </button>
              <button
                type="button"
                className="btn btn-primary btn-xs"
                disabled={silentLoading}
                onClick={() => scanSilent(true)}
              >
                AI 生成破冰建议
              </button>
            </div>
          </div>

          {silentLoading ? (
            <div style={{ fontSize: 12, color: 'var(--text-tertiary)', padding: '8px 0' }}>
              正在扫描往来记录...
            </div>
          ) : silentContacts.length === 0 ? (
            <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
              暂无超过 {silentDays} 天未联系的重要联系人
            </div>
          ) : (
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fill, minmax(230px, 1fr))',
                gap: 10,
                maxHeight: 190,
                overflowY: 'auto',
              }}
            >
              {silentContacts.slice(0, 12).map((c) => (
                <div key={c.username} className="bento-card" style={{ padding: '10px 12px' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <strong style={{ fontSize: 13 }}>{c.display_name}</strong>
                    <span
                      className="tabular-nums"
                      style={{
                        fontSize: 11,
                        padding: '1px 6px',
                        borderRadius: 99,
                        background: 'var(--accent-soft)',
                        color: 'var(--accent)',
                      }}
                    >
                      {c.silence_days} 天
                    </span>
                  </div>
                  <div style={{ fontSize: 11.5, color: 'var(--text-tertiary)', marginTop: 3 }}>
                    历史往来 {c.total_messages} 条 · 上次 {(c.last_time || '').slice(0, 10)}
                  </div>
                  <button
                    type="button"
                    className="btn btn-ghost btn-xs"
                    style={{ marginTop: 6, paddingLeft: 0, color: 'var(--accent)' }}
                    onClick={() => selectSession(c.username, c.display_name)}
                  >
                    查看聊天记录 →
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      ) : null}

      <div style={{ flex: 1, minHeight: 0 }}>
        <PanelGroup direction="horizontal" autoSaveId="wx-inbox-split-v2">
          <Panel
            ref={listPanelRef}
            defaultSize={34}
            minSize={24}
            maxSize={50}
            style={{ background: 'var(--bg-sidebar)', display: 'flex', flexDirection: 'column' }}
          >
            <div style={{ padding: 12, borderBottom: '1px solid var(--border-default)', display: 'flex', flexDirection: 'column', gap: 8 }}>
              <SegmentedTabs
                id="inbox-src"
                value={sourceType}
                onChange={setSourceType}
                options={[
                  { value: 'all', label: '全部', badge: records.length },
                  { value: 'group_summary', label: '群总结' },
                  { value: 'silence_reminder', label: '沉默' },
                  { value: 'message_parse', label: '解析' },
                  { value: 'ai_footprint', label: '足迹' },
                ]}
              />
              <div className="search-box-wrap" style={{ flex: 'none' }}>
                <span className="search-box-icon">
                  <Search size={13} />
                </span>
                <input
                  type="text"
                  className="search-box-input"
                  placeholder="输入关键词查找信箱笔记..."
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
              </div>
            </div>

            <div style={{ flex: 1, overflowY: 'auto', padding: 8 }}>
              {records.length === 0 ? (
                <EmptyState
                  icon={<Inbox size={22} />}
                  title="灵感信箱暂无记录"
                  description="可通过上方「生成群总结」、「沉默联系人雷达」或聊天气泡悬停「AI解析」沉淀见解。"
                />
              ) : (
                records.map((r) => {
                  const selected = r.id === selectedId;
                  const unread = !r.is_read;
                  return (
                    <div
                      key={r.id}
                      onClick={async () => {
                        setSelectedId(r.id);
                        if (unread) {
                          await apiPost('/api/insights/mark_read', { id: r.id });
                          await loadRecords();
                          await refreshStatus();
                        }
                      }}
                      style={{
                        padding: '11px 12px',
                        borderRadius: 9,
                        marginBottom: 5,
                        cursor: 'pointer',
                        background: selected ? 'var(--bg-card)' : 'transparent',
                        border: selected ? '1px solid var(--border-default)' : '1px solid transparent',
                        boxShadow: selected ? 'var(--shadow-xs)' : 'none',
                      }}
                    >
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                        <span
                          style={{
                            fontSize: 10.5,
                            fontWeight: 600,
                            padding: '1px 6px',
                            borderRadius: 4,
                            background: 'var(--accent-soft)',
                            color: 'var(--accent)',
                          }}
                        >
                          {TYPE_LABELS[r.source_type] || r.source_type}
                        </span>
                        <span className="tabular-nums" style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>
                          {(r.created_time || '').slice(5, 16)}
                        </span>
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                        {unread ? <span className="status-dot" style={{ width: 6, height: 6 }} /> : null}
                        <span
                          style={{
                            fontWeight: unread ? 650 : 500,
                            fontSize: 13,
                            whiteSpace: 'nowrap',
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                          }}
                        >
                          {r.title}
                        </span>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </Panel>

          <ResizeHandle onReset={() => listPanelRef.current?.resize(34)} />

          <Panel defaultSize={66} minSize={40}>
            <div style={{ height: '100%', overflowY: 'auto', padding: '24px 32px', background: 'var(--bg-canvas)' }}>
              {!activeRecord ? (
                <EmptyState
                  icon={<Inbox size={24} />}
                  title="选择左侧见解卡片阅读全文"
                />
              ) : (
                <div className="surface-card" style={{ maxWidth: 820, margin: '0 auto', padding: '24px 28px' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 14, paddingBottom: 16, borderBottom: '1px solid var(--border-default)', marginBottom: 18 }}>
                    <div>
                      <span
                        style={{
                          fontSize: 11,
                          fontWeight: 600,
                          padding: '2px 8px',
                          borderRadius: 99,
                          background: 'var(--accent-soft)',
                          color: 'var(--accent)',
                        }}
                      >
                        {TYPE_LABELS[activeRecord.source_type] || activeRecord.source_type}
                      </span>
                      <h2 style={{ fontSize: 19, fontWeight: 650, marginTop: 8 }}>{activeRecord.title}</h2>
                      <div className="tabular-nums" style={{ fontSize: 12, color: 'var(--text-tertiary)', marginTop: 4 }}>
                        生成时间：{activeRecord.created_time}
                      </div>
                    </div>

                    <div style={{ display: 'flex', gap: 6, flexShrink: 0, flexWrap: 'wrap' }}>
                      {activeRecord.session_username ? (
                        <button
                          type="button"
                          className="btn btn-outline btn-xs"
                          onClick={() =>
                            selectSession(
                              activeRecord.session_username,
                              activeRecord.display_name || activeRecord.session_username,
                            )
                          }
                        >
                          <MessageSquare size={12} />
                          <span>打开会话</span>
                        </button>
                      ) : null}
                      <button
                        type="button"
                        className="btn btn-outline btn-xs"
                        onClick={async () => {
                          await copyToClipboard(`# ${activeRecord.title}\n\n${activeRecord.content}`);
                          showToast('已复制见解全文');
                        }}
                      >
                        <Copy size={12} />
                        <span>复制全文</span>
                      </button>
                      <button
                        type="button"
                        className="btn btn-outline btn-xs"
                        onClick={() => setKbTarget(activeRecord)}
                      >
                        <FilePlus2 size={12} />
                        <span>另存知识库</span>
                      </button>
                      <button
                        type="button"
                        className="btn btn-danger btn-xs"
                        onClick={async () => {
                          await apiPost('/api/insights/delete', { id: activeRecord.id });
                          await loadRecords();
                          await refreshStatus();
                          showToast('已删除该条记录');
                        }}
                      >
                        <Trash2 size={12} />
                        <span>删除</span>
                      </button>
                    </div>
                  </div>

                  <div
                    className="md-prose"
                    dangerouslySetInnerHTML={{ __html: renderSafeMarkdownHtml(activeRecord.content) }}
                  />
                </div>
              )}
            </div>
          </Panel>
        </PanelGroup>
      </div>

      <ConfirmDialog
        open={Boolean(kbTarget)}
        onOpenChange={(o) => !o && setKbTarget(null)}
        title="另存见解至长期知识库"
        description={`确认将「${kbTarget?.title || ''}」另存为长期知识库 Markdown 草稿吗？（不会覆盖已有同名文件）`}
        confirmLabel="确认保存"
        onConfirm={async () => {
          if (!kbTarget) return;
          const res = await apiPost<{ message?: string }>('/api/save_to_kb', {
            title: kbTarget.title,
            content: `# ${kbTarget.title}\n\n${kbTarget.content}`,
            type: 'insight',
          });
          showToast(res.message || '已另存至长期知识库');
        }}
      />
    </div>
  );
};
