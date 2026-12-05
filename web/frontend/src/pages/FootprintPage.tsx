import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { AtSign, Clock, Download, MessageSquare, Search, Sparkles, X } from 'lucide-react';
import { apiGet, apiPost } from '../api/client';
import { SegmentedTabs } from '../components/ui/SegmentedTabs';
import { DashboardSkeleton, EmptyState } from '../components/ui/StateViews';
import { useWorkbench } from '../context/WorkbenchContext';
import type { FootprintData, RelationshipTimelineData } from '../types/api';

type RangePreset = '1' | '7' | '30' | '90' | 'custom';

export const FootprintPage: React.FC = () => {
  const {
    accountVersion,
    settings,
    uncollapsedSessions,
    sessions,
    footprintInitialMode,
    footprintInitialPartner,
    selectSession,
    setCurrentView,
    refreshStatus,
    showToast,
  } = useWorkbench();

  const [mode, setMode] = useState<'my' | 'relation'>(footprintInitialMode || 'my');
  const [preset, setPreset] = useState<RangePreset>('7');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [query, setQuery] = useState('');
  const [partner, setPartner] = useState(footprintInitialPartner || '');

  const [fpData, setFpData] = useState<FootprintData | null>(null);
  const [relData, setRelData] = useState<RelationshipTimelineData | null>(null);
  // 首次挂载即处于加载态：先出骨架，避免“0 项/没有找到”空状态闪一下再变成真实内容
  const [loading, setLoading] = useState(true);

  const friends = useMemo(
    () =>
      (uncollapsedSessions.length ? uncollapsedSessions : sessions).filter(
        (s) => !s.is_biz_folder && !s.is_chatroom && !s.biz_type && !s.username.startsWith('gh_'),
      ),
    [sessions, uncollapsedSessions],
  );

  useEffect(() => {
    if (footprintInitialMode) setMode(footprintInitialMode);
    if (footprintInitialPartner) setPartner(footprintInitialPartner);
  }, [footprintInitialMode, footprintInitialPartner]);

  useEffect(() => {
    if (!partner && friends.length > 0) setPartner(friends[0].username);
  }, [friends, partner]);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      if (mode === 'my') {
        const params = new URLSearchParams();
        if (preset === 'custom' && startDate && endDate) {
          params.set('start_date', startDate);
          params.set('end_date', endDate);
          params.set('days', '30');
        } else {
          params.set('days', preset === 'custom' ? '7' : preset);
        }
        if (query.trim()) params.set('query', query.trim());

        const res = await apiGet<FootprintData>(`/api/footprint?${params.toString()}`);
        setFpData(res);
      } else if (partner) {
        const res = await apiGet<RelationshipTimelineData>(
          `/api/relationship_timeline?talker=${encodeURIComponent(partner)}`,
        );
        setRelData(res);
      }
    } catch {
      // Ignore
    } finally {
      setLoading(false);
    }
  }, [endDate, mode, partner, preset, query, startDate]);

  useEffect(() => {
    if (accountVersion > 0) setPartner('');
  }, [accountVersion]);

  useEffect(() => {
    const t = window.setTimeout(() => {
      loadData();
    }, query ? 200 : 0);
    return () => window.clearTimeout(t);
  }, [loadData, query, accountVersion]);

  const handleAiSummary = async () => {
    if (!settings.aiEnabled) {
      showToast('AI 功能默认关闭，请先前往【设置 → AI 设置】开启');
      setCurrentView('settings');
      return;
    }
    showToast('正在生成 AI 足迹复盘并写入灵感信箱...');
    try {
      await apiPost('/api/ai/footprint_summary', {
        days: preset === 'custom' ? 7 : Number(preset),
        start_date: preset === 'custom' ? startDate : '',
        end_date: preset === 'custom' ? endDate : '',
      });
      await refreshStatus();
      showToast('AI 足迹复盘已存入灵感信箱');
      setCurrentView('inbox');
    } catch (err) {
      showToast(err instanceof Error ? err.message : '生成足迹总结失败');
    }
  };

  const handleExport = async (fmt: 'csv' | 'json') => {
    try {
      const res = await apiPost<{ status: string; file_name: string }>('/api/footprint/export', {
        format: fmt,
        days: preset === 'custom' ? 7 : Number(preset),
        start_date: preset === 'custom' ? startDate : '',
        end_date: preset === 'custom' ? endDate : '',
      });
      showToast(`已导出足迹至 exports/${res.file_name}`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : '导出失败');
    }
  };

  return (
    <div className="feature-page-shell" data-testid="page-footprint">
      <header className="feature-page-header">
        <div>
          <h1 className="feature-page-title">我的足迹与共同旅程</h1>
          <p className="feature-page-sub">
            联络分段轨迹、群聊 @我 聚合直达，以及与单个好友的关系里程碑时间线
          </p>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <SegmentedTabs
            id="fp-mode"
            value={mode}
            onChange={setMode}
            options={[
              { value: 'my', label: '我的联络足迹' },
              { value: 'relation', label: '好友共同旅程' },
            ]}
          />

          {mode === 'my' ? (
            <>
              <select
                className="wx-select"
                value={preset}
                onChange={(e) => setPreset(e.target.value as RangePreset)}
                aria-label="足迹时间范围"
              >
                <option value="1">今天</option>
                <option value="7">近 7 天</option>
                <option value="30">近 30 天</option>
                <option value="90">近 90 天</option>
                <option value="custom">自定义日期区间</option>
              </select>

              {preset === 'custom' ? (
                <div style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
                  <input
                    type="date"
                    className="wx-input tabular-nums"
                    value={startDate}
                    onChange={(e) => setStartDate(e.target.value)}
                  />
                  <span style={{ color: 'var(--text-tertiary)' }}>至</span>
                  <input
                    type="date"
                    className="wx-input tabular-nums"
                    value={endDate}
                    onChange={(e) => setEndDate(e.target.value)}
                  />
                </div>
              ) : null}

              <div className="search-box-wrap" style={{ width: 190, flex: 'none' }}>
                <span className="search-box-icon">
                  <Search size={13} />
                </span>
                <input
                  type="text"
                  className="search-box-input"
                  placeholder="过滤联系人或内容..."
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

              <button type="button" className="btn btn-outline btn-sm" onClick={handleAiSummary}>
                <Sparkles size={13} />
                <span>AI 复盘</span>
              </button>
              <button
                type="button"
                className="btn btn-outline btn-sm"
                onClick={() => handleExport('csv')}
              >
                <Download size={13} />
                <span>CSV</span>
              </button>
              <button
                type="button"
                className="btn btn-outline btn-sm"
                onClick={() => handleExport('json')}
              >
                <span>JSON</span>
              </button>
            </>
          ) : (
            <select
              className="wx-select"
              style={{ maxWidth: 220 }}
              value={partner}
              onChange={(e) => setPartner(e.target.value)}
              aria-label="选择共同旅程好友"
            >
              {friends.slice(0, 150).map((f) => (
                <option key={f.username} value={f.username}>
                  {f.display_name}
                </option>
              ))}
            </select>
          )}
        </div>
      </header>

      <div className="feature-page-scroll">
        <div className="page-max-container">
          {loading ? (
            <DashboardSkeleton />
          ) : mode === 'my' ? (
            !fpData ? (
              <EmptyState icon={<Clock size={24} />} title="暂无联络足迹数据" />
            ) : (
              <>
                <div className="kpi-grid-4">
                  <div className="kpi-metric-card">
                    <span className="kpi-metric-label">收到消息好友数</span>
                    <span className="kpi-metric-value accent">{fpData.incoming_contacts || 0}</span>
                    <span className="kpi-metric-foot">已回复其中 {fpData.replied_contacts || 0} 人</span>
                  </div>
                  <div className="kpi-metric-card">
                    <span className="kpi-metric-label">私聊回复率</span>
                    <span className="kpi-metric-value">{fpData.reply_rate || 0}%</span>
                    <span className="kpi-metric-foot">范围：{fpData.range_label}</span>
                  </div>
                  <div className="kpi-metric-card">
                    <span className="kpi-metric-label">主动联系好友数</span>
                    <span className="kpi-metric-value">{fpData.outgoing_contacts || 0}</span>
                    <span className="kpi-metric-foot">参与活跃群聊 {fpData.involved_groups || 0} 个</span>
                  </div>
                  <div className="kpi-metric-card">
                    <span className="kpi-metric-label">群聊 @我 次数</span>
                    <span className="kpi-metric-value accent">{fpData.mention_count || 0}</span>
                    <span className="kpi-metric-foot">点击下方卡片直达对应群聊</span>
                  </div>
                </div>

                {(fpData.mentions || []).length > 0 ? (
                  <div className="surface-card">
                    <div className="surface-card-head">
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        <AtSign size={16} style={{ color: 'var(--accent)' }} />
                        <span className="surface-card-title">
                          群聊 @我 聚合提醒 ({fpData.mentions.length})
                        </span>
                      </div>
                    </div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                      {fpData.mentions.slice(0, 16).map((m, idx) => (
                        <div
                          key={idx}
                          style={{
                            padding: '10px 14px',
                            borderRadius: 9,
                            background: 'var(--bg-subtle)',
                            border: '1px solid var(--border-subtle)',
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            gap: 12,
                          }}
                        >
                          <div style={{ minWidth: 0 }}>
                            <div style={{ fontSize: 12.5 }}>
                              <strong>{m.group_name}</strong>
                              <span style={{ color: 'var(--text-tertiary)', marginLeft: 8 }}>
                                {m.sender_name} · {m.create_time}
                              </span>
                            </div>
                            <div style={{ fontSize: 13, marginTop: 3, color: 'var(--text-secondary)' }}>
                              {m.content}
                            </div>
                          </div>
                          <button
                            type="button"
                            className="btn btn-outline btn-xs"
                            onClick={() => selectSession(m.group_username, m.group_name)}
                          >
                            跳转群聊
                          </button>
                        </div>
                      ))}
                    </div>
                  </div>
                ) : null}

                <div className="surface-card">
                  <div className="surface-card-head">
                    <span className="surface-card-title">
                      联络分段轨迹 ({(fpData.timeline || []).length} 个时间段节点)
                    </span>
                    <span className="surface-card-sub">按时间倒序聚合连续对话片段与群 @我 事件</span>
                  </div>

                  {(fpData.timeline || []).length === 0 ? (
                    <EmptyState title="该时间范围内暂无联络事件" />
                  ) : (
                    <div style={{ position: 'relative', paddingLeft: 18, borderLeft: '2px solid var(--border-default)', display: 'flex', flexDirection: 'column', gap: 12 }}>
                      {fpData.timeline.map((ev, idx) => {
                        const isMention = ev.kind === 'mention';
                        return (
                          <div
                            key={idx}
                            style={{
                              position: 'relative',
                              padding: '12px 15px',
                              borderRadius: 10,
                              background: 'var(--bg-subtle)',
                              border: '1px solid var(--border-subtle)',
                            }}
                          >
                            <span
                              style={{
                                position: 'absolute',
                                left: -24,
                                top: 16,
                                width: 10,
                                height: 10,
                                borderRadius: '50%',
                                background: isMention ? 'var(--warning)' : 'var(--accent)',
                                border: '2px solid var(--bg-card)',
                              }}
                            />
                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                                <span
                                  style={{
                                    padding: '1px 7px',
                                    borderRadius: 4,
                                    fontSize: 11,
                                    fontWeight: 600,
                                    background: isMention ? 'var(--warning-soft)' : 'var(--accent-soft)',
                                    color: isMention ? 'var(--warning)' : 'var(--accent)',
                                  }}
                                >
                                  {isMention ? '群聊 @我' : '私聊分段'}
                                </span>
                                <strong style={{ fontSize: 13.5 }}>{ev.display_name}</strong>
                              </div>

                              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                                <span className="tabular-nums" style={{ fontSize: 11.5, color: 'var(--text-tertiary)' }}>
                                  {ev.start_time}
                                  {!isMention
                                    ? ` · 持续 ${ev.duration_min || 1} 分钟（收 ${ev.incoming_count || 0} / 发 ${ev.outgoing_count || 0}）`
                                    : ''}
                                </span>
                                <button
                                  type="button"
                                  className="btn btn-ghost btn-xs"
                                  onClick={() => selectSession(ev.username, ev.display_name)}
                                >
                                  <MessageSquare size={12} />
                                  <span>打开</span>
                                </button>
                              </div>
                            </div>
                            {ev.summary ? (
                              <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', marginTop: 6 }}>
                                {ev.summary}
                              </div>
                            ) : null}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              </>
            )
          ) : !relData || !relData.total_messages ? (
            <EmptyState title="与该好友暂无足够对话整理共同旅程" />
          ) : (
            <div className="editorial-canvas">
              <div className="editorial-hero">
                <div className="editorial-kicker">SHARED JOURNEY · 共同旅程里程碑</div>
                <h2 className="editorial-headline">
                  与「{relData.display_name}」并肩走过的{' '}
                  <span className="tabular-nums" style={{ color: 'var(--accent)' }}>
                    {relData.span_days || 1}
                  </span>{' '}
                  天
                </h2>
                <p className="tabular-nums" style={{ fontSize: 13.5, color: 'var(--text-secondary)' }}>
                  在 {relData.active_days || 1} 个有对话的日子里，你们共留下了{' '}
                  {relData.total_messages.toLocaleString()} 条真实记录
                </p>
              </div>

              <div className="grid-2-col">
                {(relData.milestones || []).map((ms, idx) => (
                  <div key={idx} className="surface-card" style={{ background: 'var(--editorial-card)' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                      <span
                        style={{
                          padding: '2px 8px',
                          borderRadius: 99,
                          fontSize: 11,
                          fontWeight: 600,
                          background: 'var(--accent-soft)',
                          color: 'var(--accent)',
                        }}
                      >
                        {ms.badge}
                      </span>
                      <span className="tabular-nums" style={{ fontSize: 11.5, color: 'var(--text-tertiary)' }}>
                        {ms.date}
                      </span>
                    </div>
                    <h3 style={{ fontSize: 15.5, fontWeight: 650, marginBottom: 6 }}>{ms.title}</h3>
                    <p style={{ fontSize: 13, color: 'var(--text-secondary)', lineHeight: 1.6 }}>
                      {ms.desc}
                    </p>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
