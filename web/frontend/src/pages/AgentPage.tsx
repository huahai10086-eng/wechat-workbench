import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ImperativePanelHandle, Panel, PanelGroup } from 'react-resizable-panels';
import {
  ArrowUpRight,
  MessageSquarePlus,
  Send,
  Settings2,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { apiGet, apiPost, errorMessage } from '../api/client';
import { ResizeHandle } from '../components/ui/ResizeHandle';
import { EmptyState } from '../components/ui/StateViews';
import { useWorkbench } from '../context/WorkbenchContext';
import type { AgentMessage, AgentThread } from '../types/api';
import { renderSafeMarkdownHtml } from '../utils/format';

const QUICK_PROMPTS = [
  '帮我梳理最近一周各会话里提到的待办事项、排期或约定',
  '最近有哪些群聊讨论了 AI 落地、获客或实操方法？',
  '帮我查找近期关于合同、报价、排期或结算的沟通记录',
  '总结一下最近三天我收到的重要提问与尚未回复的事项',
];

export const AgentPage: React.FC = () => {
  const {
    accountVersion,
    settings,
    uncollapsedSessions,
    sessions,
    agentInitialScope,
    selectSession,
    setCurrentView,
    showToast,
  } = useWorkbench();

  const leftPanelRef = useRef<ImperativePanelHandle | null>(null);
  const msgEndRef = useRef<HTMLDivElement | null>(null);

  const [threads, setThreads] = useState<AgentThread[]>([]);
  const [activeThreadId, setActiveThreadId] = useState<number | null>(null);
  const [messages, setMessages] = useState<AgentMessage[]>([]);
  const [scopeTalker, setScopeTalker] = useState<string>(agentInitialScope || '');
  const [question, setQuestion] = useState('');
  const [asking, setAsking] = useState(false);

  useEffect(() => {
    if (agentInitialScope) {
      setScopeTalker(agentInitialScope);
    }
  }, [agentInitialScope]);

  const loadThreads = useCallback(async (tid: number | null = activeThreadId) => {
    try {
      const res = await apiGet<{
        status: string;
        threads: AgentThread[];
        messages: AgentMessage[];
      }>(`/api/agent/threads?thread_id=${tid || 0}`);
      if (res.status === 'ok') {
        setThreads(res.threads || []);
        if (tid) {
          setMessages(res.messages || []);
        }
      }
    } catch {
      // Ignore
    }
  }, [activeThreadId]);

  useEffect(() => {
    if (accountVersion > 0) {
      setActiveThreadId(null);
      setMessages([]);
      setScopeTalker('');
      loadThreads(null);
      return;
    }
    loadThreads(activeThreadId);
  }, [accountVersion]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    msgEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, asking]);

  const handleSelectThread = async (t: AgentThread) => {
    setActiveThreadId(t.id);
    setScopeTalker(t.scope_talker || '');
    await loadThreads(t.id);
  };

  const handleDeleteThread = async (tid: number, e: React.MouseEvent) => {
    e.stopPropagation();
    try {
      await apiPost('/api/agent/delete_thread', { thread_id: tid });
      if (activeThreadId === tid) {
        setActiveThreadId(null);
        setMessages([]);
      }
      await loadThreads(activeThreadId === tid ? null : activeThreadId);
    } catch {
      showToast('删除对话失败');
    }
  };

  const handleAsk = async (promptOverride?: string) => {
    const q = (promptOverride ?? question).trim();
    if (!q || asking) return;
    if (!settings.aiEnabled) {
      showToast('AI 问答需要在设置里填你自己的 AI 接口并打开总开关；也可以用 Workbuddy/Claude 等 Agent 通过本机接口直接读取');
      return;
    }

    setAsking(true);
    setQuestion('');
    setMessages((prev) => [...prev, { role: 'user', content: q }]);

    try {
      const res = await apiPost<{ status: string; thread_id: number }>('/api/agent/ask', {
        question: q,
        scope_talker: scopeTalker,
        thread_id: activeThreadId,
      });
      if (res.status === 'ok') {
        setActiveThreadId(res.thread_id);
        await loadThreads(res.thread_id);
      }
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          content: errorMessage(err, '这次提问没完成，稍后再试一次'),
        },
      ]);
    } finally {
      setAsking(false);
    }
  };

  const sessionOptions = (uncollapsedSessions.length ? uncollapsedSessions : sessions).filter(
    (s) => !s.is_biz_folder,
  );

  return (
    <div className="feature-page-shell" data-testid="page-agent">
      <PanelGroup direction="horizontal" autoSaveId="wx-agent-split-v2">
        <Panel
          ref={leftPanelRef}
          defaultSize={24}
          minSize={18}
          maxSize={38}
          style={{
            background: 'var(--bg-sidebar)',
            display: 'flex',
            flexDirection: 'column',
          }}
        >
          <div
            style={{
              padding: '14px 14px 10px',
              borderBottom: '1px solid var(--border-default)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
            }}
          >
            <span style={{ fontSize: 14, fontWeight: 650 }}>AI 问答线程</span>
            <button
              type="button"
              className="btn btn-primary btn-xs"
              onClick={() => {
                setActiveThreadId(null);
                setMessages([]);
              }}
            >
              <MessageSquarePlus size={12} />
              <span>新建提问</span>
            </button>
          </div>

          <div style={{ padding: '10px 12px', borderBottom: '1px solid var(--border-subtle)' }}>
            <div style={{ fontSize: 11, color: 'var(--text-tertiary)', marginBottom: 5 }}>
              限定检索范围
            </div>
            <select
              className="wx-select"
              style={{ width: '100%' }}
              value={scopeTalker}
              onChange={(e) => setScopeTalker(e.target.value)}
            >
              <option value="">全部聊天记录（跨会话检索）</option>
              {sessionOptions.slice(0, 140).map((s) => (
                <option key={s.username} value={s.username}>
                  {s.display_name}
                </option>
              ))}
            </select>
          </div>

          <div style={{ flex: 1, overflowY: 'auto', padding: 8 }}>
            {threads.length === 0 ? (
              <EmptyState
                icon={<Sparkles size={20} />}
                title="暂无历史问答"
                description="发起提问后会自动在此归档多轮上下文。"
              />
            ) : (
              threads.map((t) => {
                const active = t.id === activeThreadId;
                return (
                  <div
                    key={t.id}
                    onClick={() => handleSelectThread(t)}
                    style={{
                      padding: '9px 11px',
                      borderRadius: 8,
                      marginBottom: 4,
                      cursor: 'pointer',
                      background: active ? 'var(--accent-soft)' : 'transparent',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 8,
                    }}
                  >
                    <div style={{ minWidth: 0, flex: 1 }}>
                      <div
                        style={{
                          fontSize: 13,
                          fontWeight: active ? 600 : 500,
                          color: active ? 'var(--accent)' : 'var(--text-primary)',
                          whiteSpace: 'nowrap',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                        }}
                      >
                        {t.title}
                      </div>
                      <div style={{ fontSize: 11, color: 'var(--text-tertiary)', marginTop: 2 }}>
                        {t.scope_name || '全库检索'} · {t.updated_time}
                      </div>
                    </div>
                    <button
                      type="button"
                      className="icon-btn"
                      style={{ width: 24, height: 24 }}
                      onClick={(e) => handleDeleteThread(t.id, e)}
                      title="删除对话"
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                );
              })
            )}
          </div>
        </Panel>

        <ResizeHandle onReset={() => leftPanelRef.current?.resize(24)} />

        <Panel defaultSize={76} minSize={45}>
          <div style={{ height: '100%', display: 'flex', flexDirection: 'column', background: 'var(--bg-canvas)' }}>
            <header className="feature-page-header">
              <div>
                <h1 className="feature-page-title">向本地微信记录提问</h1>
                <p className="feature-page-sub">
                  基于本机聊天记录检索原始对话证据 · 由已配置的 AI 模型 ({settings.aiModel || '未指定模型'}) 生成可溯源回答
                </p>
              </div>
              <span
                style={{
                  padding: '4px 10px',
                  borderRadius: 99,
                  fontSize: 11.5,
                  fontWeight: 600,
                  background: settings.aiEnabled ? 'var(--accent-soft)' : 'var(--bg-input)',
                  color: settings.aiEnabled ? 'var(--accent)' : 'var(--text-secondary)',
                }}
              >
                {settings.aiEnabled ? `AI 已开启 (${settings.aiModel || '默认模型'})` : 'AI 默认关闭'}
              </span>
            </header>

            {!settings.aiEnabled ? (
              <div
                style={{
                  margin: '14px 24px 0',
                  padding: '10px 16px',
                  borderRadius: 'var(--radius-md)',
                  background: 'var(--warning-soft)',
                  border: '1px solid rgba(217, 119, 6, 0.25)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 12,
                }}
              >
                <span style={{ fontSize: 12.5, color: 'var(--text-primary)' }}>
                  AI 功能当前默认处于关闭状态（保护隐私，零后台外发）。开启后即可对单聊、群聊或全库聊天自由提问。
                </span>
                <button
                  type="button"
                  className="btn btn-primary btn-xs"
                  onClick={() => setCurrentView('settings')}
                >
                  <Settings2 size={12} />
                  <span>前往开启 AI</span>
                </button>
              </div>
            ) : null}

            <div style={{ flex: 1, overflowY: 'auto', padding: '20px 28px' }}>
              {messages.length === 0 ? (
                <div
                  style={{
                    maxWidth: 640,
                    margin: '48px auto 0',
                    textAlign: 'center',
                  }}
                >
                  <div
                    style={{
                      width: 56,
                      height: 56,
                      borderRadius: 18,
                      background: 'var(--accent-soft)',
                      color: 'var(--accent)',
                      display: 'inline-flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      marginBottom: 12,
                    }}
                  >
                    <Sparkles size={26} />
                  </div>
                  <h2 style={{ fontSize: 18, fontWeight: 650, marginBottom: 6 }}>
                    用自然语言检索与盘点你的微信记忆
                  </h2>
                  <p style={{ fontSize: 13, color: 'var(--text-secondary)', marginBottom: 22 }}>
                    所有检索均在本机 SQLite 只读副本完成，每一条结论自动附带发言人与原始时间引用胶囊。
                  </p>
                  <div className="grid-2-col" style={{ textAlign: 'left', gap: 10 }}>
                    {QUICK_PROMPTS.map((p) => (
                      <button
                        key={p}
                        type="button"
                        className="surface-card"
                        style={{
                          padding: '12px 14px',
                          textAlign: 'left',
                          fontSize: 12.5,
                          lineHeight: 1.5,
                          display: 'flex',
                          alignItems: 'flex-start',
                          justifyContent: 'space-between',
                          gap: 8,
                        }}
                        onClick={() => handleAsk(p)}
                      >
                        <span>{p}</span>
                        <ArrowUpRight size={14} style={{ color: 'var(--text-tertiary)', flexShrink: 0 }} />
                      </button>
                    ))}
                  </div>
                </div>
              ) : (
                <div style={{ maxWidth: 820, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 16 }}>
                  {messages.map((m, idx) => (
                    <div
                      key={idx}
                      style={{
                        alignSelf: m.role === 'user' ? 'flex-end' : 'flex-start',
                        maxWidth: m.role === 'user' ? '76%' : '90%',
                        padding: m.role === 'user' ? '10px 15px' : '16px 20px',
                        borderRadius: 14,
                        background: m.role === 'user' ? 'var(--accent)' : 'var(--bg-card)',
                        color: m.role === 'user' ? '#fff' : 'var(--text-primary)',
                        border: m.role === 'user' ? 'none' : '1px solid var(--border-default)',
                        boxShadow: 'var(--shadow-xs)',
                      }}
                    >
                      {m.role === 'user' ? (
                        <div style={{ fontSize: 13.5, lineHeight: 1.6, whiteSpace: 'pre-wrap' }}>
                          {m.content}
                        </div>
                      ) : (
                        <>
                          <div
                            className="md-prose"
                            dangerouslySetInnerHTML={{ __html: renderSafeMarkdownHtml(m.content) }}
                          />
                          {m.citations && m.citations.length > 0 ? (
                            <div
                              style={{
                                marginTop: 12,
                                paddingTop: 10,
                                borderTop: '1px solid var(--border-subtle)',
                                display: 'flex',
                                flexWrap: 'wrap',
                                gap: 6,
                              }}
                            >
                              {m.citations.map((c, ci) => (
                                <button
                                  key={ci}
                                  type="button"
                                  className="btn btn-outline btn-xs"
                                  title={c.snippet}
                                  onClick={() => selectSession(c.talker, c.session)}
                                >
                                  <span>{c.session || '会话'}</span>
                                  <span className="tabular-nums" style={{ color: 'var(--text-tertiary)' }}>
                                    {(c.time || '').slice(5, 16)}
                                  </span>
                                </button>
                              ))}
                            </div>
                          ) : null}
                        </>
                      )}
                    </div>
                  ))}

                  {asking ? (
                    <div
                      className="surface-card"
                      style={{ maxWidth: 360, padding: '12px 16px', color: 'var(--text-secondary)' }}
                    >
                      正在本地只读检索相关记录并请求 {settings.aiModel || 'AI 模型'}...
                    </div>
                  ) : null}
                  <div ref={msgEndRef} />
                </div>
              )}
            </div>

            <div
              style={{
                padding: '14px 28px 18px',
                borderTop: '1px solid var(--border-default)',
                background: 'var(--bg-card)',
              }}
            >
              <div
                style={{
                  maxWidth: 820,
                  margin: '0 auto',
                  display: 'flex',
                  gap: 10,
                  alignItems: 'flex-end',
                }}
              >
                <textarea
                  className="wx-textarea"
                  rows={2}
                  style={{ flex: 1 }}
                  placeholder="输入你的问题（Enter 发送，Shift+Enter 换行）..."
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.shiftKey) {
                      e.preventDefault();
                      handleAsk();
                    }
                  }}
                />
                <button
                  type="button"
                  className="btn btn-primary"
                  style={{ height: 42, padding: '0 18px' }}
                  disabled={asking || !question.trim()}
                  onClick={() => handleAsk()}
                >
                  <Send size={14} />
                  <span>发送提问</span>
                </button>
              </div>
            </div>
          </div>
        </Panel>
      </PanelGroup>
    </div>
  );
};
