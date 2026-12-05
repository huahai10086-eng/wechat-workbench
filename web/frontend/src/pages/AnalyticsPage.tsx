import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ImperativePanelHandle, Panel, PanelGroup } from 'react-resizable-panels';
import { Plus, RefreshCw } from 'lucide-react';
import { apiGet } from '../api/client';
import { Avatar } from '../components/ui/Avatar';
import { EChartBox } from '../components/ui/EChartBox';
import { ResizeHandle } from '../components/ui/ResizeHandle';
import { SegmentedTabs } from '../components/ui/SegmentedTabs';
import { DashboardSkeleton, EmptyState, ErrorState } from '../components/ui/StateViews';
import { useWorkbench } from '../context/WorkbenchContext';
import type {
  AnalyticsOverview,
  GroupAnalyticsData,
  RecalledAuditData,
  SingleChatStats,
} from '../types/api';

type SubTab = 'overview' | 'private' | 'group' | 'recalled';
type WordCloudScope = 'real' | 'all';

const WEEKDAY_NAMES = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
const DEFAULT_SCOPE_NOTE_REAL =
  '仅统计真人群聊与真人私聊的纯文本消息；已默认排除公众号/服务号、机器人/系统号、外链与小程序卡片、优惠券/红包等营销消息，以及系统提示、撤回与引用壳。';
const DEFAULT_SCOPE_NOTE_ALL =
  '当前包含公众号/服务号推送、营销会话及带链接文本（仍自动排除系统提示、撤回通知与引用壳）。';

export const AnalyticsPage: React.FC = () => {
  const {
    accountVersion,
    settings,
    effectiveTheme,
    uncollapsedSessions,
    sessions,
    selectSession,
    saveSettingsPatch,
    showToast,
  } = useWorkbench();

  const groupSplitRef = useRef<ImperativePanelHandle | null>(null);

  const [subTab, setSubTab] = useState<SubTab>('overview');
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [loadingOverview, setLoadingOverview] = useState(true);
  const [overviewError, setOverviewError] = useState<string | null>(null);

  const [privateTalker, setPrivateTalker] = useState('');
  const [privateStats, setPrivateStats] = useState<SingleChatStats | null>(null);
  const [loadingPrivate, setLoadingPrivate] = useState(false);

  const [groupTalker, setGroupTalker] = useState('');
  const [groupSearch, setGroupSearch] = useState('');
  const [groupData, setGroupData] = useState<GroupAnalyticsData | null>(null);
  const [loadingGroup, setLoadingGroup] = useState(false);

  const [recalledData, setRecalledData] = useState<RecalledAuditData | null>(null);
  const [loadingRecalled, setLoadingRecalled] = useState(false);

  const [stopwordInput, setStopwordInput] = useState('');
  const includeMarketing = Boolean(settings.wordCloudIncludeMarketing);
  const scopeValue: WordCloudScope = includeMarketing ? 'all' : 'real';
  const defaultScopeNote = includeMarketing ? DEFAULT_SCOPE_NOTE_ALL : DEFAULT_SCOPE_NOTE_REAL;

  const accent = settings.accentColor || '#07c160';
  const axisTextColor = effectiveTheme === 'dark' ? '#9ca3af' : '#64748b';
  const splitLineColor =
    effectiveTheme === 'dark' ? 'rgba(255,255,255,0.06)' : 'rgba(15,23,42,0.06)';

  const baseSessions = useMemo(
    () => (uncollapsedSessions.length ? uncollapsedSessions : sessions).filter((s) => !s.is_biz_folder),
    [sessions, uncollapsedSessions],
  );
  const privateList = useMemo(
    () => baseSessions.filter((s) => !s.is_chatroom && !s.biz_type && !s.username.startsWith('gh_')),
    [baseSessions],
  );
  const groupList = useMemo(
    () => baseSessions.filter((s) => s.is_chatroom),
    [baseSessions],
  );

  useEffect(() => {
    if (!privateTalker && privateList.length > 0) setPrivateTalker(privateList[0].username);
    if (!groupTalker && groupList.length > 0) setGroupTalker(groupList[0].username);
  }, [groupList, groupTalker, privateList, privateTalker]);

  const fetchOverview = useCallback(
    async (force = false, overrideIncludeMarketing?: boolean) => {
      if (overview && !force) return;
      const mktFlag = overrideIncludeMarketing ?? includeMarketing;
      setLoadingOverview(true);
      setOverviewError(null);
      try {
        const res = await apiGet<AnalyticsOverview>(
          `/api/analytics/overview?include_marketing=${mktFlag ? '1' : '0'}`,
        );
        setOverview(res);
      } catch (err) {
        setOverviewError(err instanceof Error ? err.message : '计算全局统计失败');
      } finally {
        setLoadingOverview(false);
      }
    },
    [includeMarketing, overview],
  );

  useEffect(() => {
    if (accountVersion > 0) {
      setPrivateTalker('');
      setGroupTalker('');
      fetchOverview(true);
    }
  }, [accountVersion]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (subTab === 'overview') fetchOverview(false);
  }, [subTab, fetchOverview]);

  useEffect(() => {
    if (subTab !== 'private' || !privateTalker) return;
    setLoadingPrivate(true);
    apiGet<SingleChatStats>(
      `/api/stats?talker=${encodeURIComponent(privateTalker)}&limit=6000&include_marketing=${includeMarketing ? '1' : '0'}`,
    )
      .then((d) => setPrivateStats(d))
      .catch(() => setPrivateStats(null))
      .finally(() => setLoadingPrivate(false));
  }, [subTab, privateTalker, includeMarketing]);

  useEffect(() => {
    if (subTab !== 'group' || !groupTalker) return;
    setLoadingGroup(true);
    apiGet<GroupAnalyticsData>(
      `/api/analytics/group?talker=${encodeURIComponent(groupTalker)}&limit=6000&include_marketing=${includeMarketing ? '1' : '0'}`,
    )
      .then((d) => setGroupData(d))
      .catch(() => setGroupData(null))
      .finally(() => setLoadingGroup(false));
  }, [subTab, groupTalker, includeMarketing]);

  const handleScopeChange = async (nextScope: WordCloudScope) => {
    const nextInclude = nextScope === 'all';
    if (nextInclude === includeMarketing) return;
    const ok = await saveSettingsPatch({ wordCloudIncludeMarketing: nextInclude }, true);
    if (ok) {
      showToast(
        nextInclude
          ? '已切换为「包含公众号/营销」统计口径'
          : '已切换为「只统计真实聊天」统计口径',
      );
      if (subTab === 'overview') {
        fetchOverview(true, nextInclude);
      }
    }
  };

  useEffect(() => {
    if (subTab !== 'recalled') return;
    setLoadingRecalled(true);
    apiGet<RecalledAuditData>('/api/recalled_messages?limit=120')
      .then((d) => setRecalledData(d))
      .catch(() => setRecalledData(null))
      .finally(() => setLoadingRecalled(false));
  }, [subTab, accountVersion]);

  const handleAddStopword = async (word?: string) => {
    const w = (word ?? stopwordInput).trim();
    if (!w) return;
    const next = Array.from(new Set([...(settings.wordCloudExcludeWords || []), w]));
    const ok = await saveSettingsPatch({ wordCloudExcludeWords: next }, true);
    if (ok) {
      setStopwordInput('');
      showToast(`已将「${w}」加入停用词并重新计算`);
      fetchOverview(true);
    }
  };

  // 构建星期×小时热力图 ECharts 数据
  const buildHeatmapOption = (matrix?: number[][]) => {
    const pts: [number, number, number][] = [];
    let maxVal = 1;
    (matrix || []).forEach((row, wd) => {
      row.forEach((val, hr) => {
        if (val > maxVal) maxVal = val;
        pts.push([hr, 6 - wd, val]);
      });
    });
    return {
      tooltip: {
        position: 'top' as const,
        formatter: (p: unknown) => {
          const item = p as { data: [number, number, number] };
          const [hr, invWd, val] = item.data;
          return `${WEEKDAY_NAMES[6 - invWd]} ${String(hr).padStart(2, '0')}:00 · <b>${val}</b> 条消息`;
        },
      },
      grid: { left: 46, right: 16, top: 10, bottom: 26 },
      xAxis: {
        type: 'category' as const,
        data: Array.from({ length: 24 }, (_, h) => `${h}`),
        splitArea: { show: false },
        axisLabel: { color: axisTextColor, fontSize: 10.5 },
      },
      yAxis: {
        type: 'category' as const,
        data: [...WEEKDAY_NAMES].reverse(),
        axisLabel: { color: axisTextColor, fontSize: 11 },
      },
      visualMap: {
        min: 0,
        max: maxVal,
        show: false,
        inRange: {
          color:
            effectiveTheme === 'dark'
              ? ['#1f242c', accent]
              : ['#eef2f6', accent],
        },
      },
      series: [
        {
          type: 'heatmap' as const,
          data: pts,
          itemStyle: {
            borderRadius: 3,
            borderColor: effectiveTheme === 'dark' ? '#1b1d22' : '#ffffff',
            borderWidth: 2,
          },
        },
      ],
    };
  };

  const filteredGroups = groupSearch.trim()
    ? groupList.filter((g) => g.display_name.toLowerCase().includes(groupSearch.toLowerCase()))
    : groupList;

  return (
    <div className="feature-page-shell" data-testid="page-analytics">
      <header className="feature-page-header">
        <div>
          <h1 className="feature-page-title">聊天分析与词云大屏</h1>
          <p className="feature-page-sub">
            全库消息趋势、星期×小时活跃热力图、联系人与群成员排行、自定义词云及只读防撤回核查
          </p>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <SegmentedTabs
            id="analytics-sub"
            value={subTab}
            onChange={setSubTab}
            options={[
              { value: 'overview', label: '全局总览' },
              { value: 'private', label: '私聊分析' },
              { value: 'group', label: '群聊分析' },
              { value: 'recalled', label: '防撤回核查' },
            ]}
          />

          {subTab !== 'recalled' ? (
            <SegmentedTabs
              id="analytics-wc-scope"
              value={scopeValue}
              onChange={handleScopeChange}
              options={[
                { value: 'real', label: '只统计真实聊天' },
                { value: 'all', label: '包含公众号/营销' },
              ]}
            />
          ) : null}

          {subTab === 'private' ? (
            <select
              className="wx-select"
              style={{ maxWidth: 210 }}
              value={privateTalker}
              onChange={(e) => setPrivateTalker(e.target.value)}
            >
              {privateList.slice(0, 150).map((p) => (
                <option key={p.username} value={p.username}>
                  {p.display_name}
                </option>
              ))}
            </select>
          ) : null}

          <button
            type="button"
            className="btn btn-outline btn-sm"
            onClick={() => {
              if (subTab === 'overview') fetchOverview(true);
              else if (subTab === 'private' && privateTalker) setPrivateTalker(privateTalker);
            }}
          >
            <RefreshCw size={13} />
            <span>刷新看板</span>
          </button>
        </div>
      </header>

      {/* 群聊分析采用独立左右可拖拽分栏布局 */}
      {subTab === 'group' ? (
        <div style={{ flex: 1, minHeight: 0 }}>
          <PanelGroup direction="horizontal" autoSaveId="wx-group-analytics-split-v2">
            <Panel
              ref={groupSplitRef}
              defaultSize={26}
              minSize={18}
              maxSize={40}
              style={{ background: 'var(--bg-sidebar)', display: 'flex', flexDirection: 'column' }}
            >
              <div style={{ padding: 12, borderBottom: '1px solid var(--border-default)' }}>
                <input
                  type="text"
                  className="search-box-input"
                  style={{ paddingLeft: 10 }}
                  placeholder={`搜索群聊 (${groupList.length})...`}
                  value={groupSearch}
                  onChange={(e) => setGroupSearch(e.target.value)}
                />
              </div>
              <div style={{ flex: 1, overflowY: 'auto' }}>
                {filteredGroups.map((g) => (
                  <div
                    key={g.username}
                    className={`session-row ${g.username === groupTalker ? 'active' : ''}`}
                    onClick={() => setGroupTalker(g.username)}
                  >
                    <Avatar name={g.display_name} url={g.avatar_url} size={36} />
                    <div className="session-row-body">
                      <div className="session-row-title">{g.display_name}</div>
                      <div className="session-row-snippet">{g.summary || '点击分析群成员'}</div>
                    </div>
                  </div>
                ))}
              </div>
            </Panel>

            <ResizeHandle onReset={() => groupSplitRef.current?.resize(26)} />

            <Panel defaultSize={74} minSize={45}>
              <div className="feature-page-scroll">
                {loadingGroup ? (
                  <DashboardSkeleton />
                ) : !groupData || !groupData.total_messages ? (
                  <EmptyState title="该群聊暂无足够消息生成排行统计" />
                ) : (
                  <div className="page-max-container">
                    <div className="kpi-grid-4">
                      <div className="kpi-metric-card">
                        <span className="kpi-metric-label">群聊名称</span>
                        <span className="kpi-metric-value" style={{ fontSize: 18 }}>
                          {groupData.display_name}
                        </span>
                        <span className="kpi-metric-foot">登记成员 {groupData.member_count || 0} 人</span>
                      </div>
                      <div className="kpi-metric-card">
                        <span className="kpi-metric-label">统计样本消息</span>
                        <span className="kpi-metric-value accent">
                          {groupData.total_messages.toLocaleString()}
                        </span>
                        <span className="kpi-metric-foot">近 6,000 条有效样本</span>
                      </div>
                      <div className="kpi-metric-card">
                        <span className="kpi-metric-label">活跃发言成员</span>
                        <span className="kpi-metric-value">{groupData.active_speakers}</span>
                        <span className="kpi-metric-foot">群内开口发言人数</span>
                      </div>
                      <div className="kpi-metric-card">
                        <span className="kpi-metric-label">活跃自然日</span>
                        <span className="kpi-metric-value">{groupData.active_days}</span>
                        <span className="kpi-metric-foot">有群聊记录的天数</span>
                      </div>
                    </div>

                    <div className="grid-2-col">
                      <div className="surface-card">
                        <div className="surface-card-head">
                          <span className="surface-card-title">群成员发言龙虎榜 Top 25</span>
                          <span className="surface-card-sub">含深夜 23:00–05:00 夜聊统计</span>
                        </div>
                        <div style={{ maxHeight: 380, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 4 }}>
                          {(groupData.members_ranking || []).map((m, idx) => {
                            const maxC = groupData.members_ranking[0]?.count || 1;
                            return (
                              <div key={m.username} className="rank-item-row" style={{ cursor: 'default' }}>
                                <span
                                  className={`rank-badge ${idx === 0 ? 'top-1' : idx === 1 ? 'top-2' : idx === 2 ? 'top-3' : ''}`}
                                >
                                  {idx + 1}
                                </span>
                                <Avatar name={m.display_name} url={m.avatar_url} size={28} />
                                <div style={{ flex: 1, minWidth: 0 }}>
                                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12.5 }}>
                                    <span style={{ fontWeight: 500 }}>
                                      {m.display_name}{' '}
                                      {(m.night_count || 0) > 5 ? (
                                        <span style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>
                                          · 夜聊 {m.night_count}
                                        </span>
                                      ) : null}
                                    </span>
                                    <strong className="tabular-nums">
                                      {m.count} ({m.ratio}%)
                                    </strong>
                                  </div>
                                  <div className="rank-progress-track">
                                    <div
                                      className="rank-progress-bar"
                                      style={{ width: `${Math.round((m.count / maxC) * 100)}%` }}
                                    />
                                  </div>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </div>

                      <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                        <div className="surface-card">
                          <div className="surface-card-head">
                            <span className="surface-card-title">群聊 24 小时活跃分布</span>
                          </div>
                          <EChartBox
                            theme={effectiveTheme}
                            height={180}
                            option={{
                              tooltip: { trigger: 'axis' },
                              grid: { left: 36, right: 12, top: 12, bottom: 24 },
                              xAxis: {
                                type: 'category',
                                data: Array.from({ length: 24 }, (_, h) => `${h}时`),
                                axisLabel: { color: axisTextColor, fontSize: 10.5 },
                              },
                              yAxis: {
                                type: 'value',
                                splitLine: { lineStyle: { color: splitLineColor } },
                              },
                              series: [
                                {
                                  type: 'bar',
                                  data: groupData.hourly_distribution || [],
                                  itemStyle: { color: accent, borderRadius: [4, 4, 0, 0] },
                                },
                              ],
                            }}
                          />
                        </div>

                        <div className="surface-card">
                          <div className="surface-card-head">
                            <div>
                              <div className="surface-card-title">群聊高频词云</div>
                              <div className="surface-card-sub" style={{ fontSize: 11.5 }}>
                                口径说明：{groupData.word_cloud_scope_note || defaultScopeNote}
                              </div>
                            </div>
                          </div>
                          <div className="word-cloud-stage" style={{ minHeight: 130 }}>
                            {(groupData.word_cloud || []).length === 0 ? (
                              <span style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                                当前过滤口径下暂无真实聊天热词（该群可能主要为营销链接或非文本消息）
                              </span>
                            ) : (
                              (groupData.word_cloud || []).map((w, i) => (
                                <span
                                  key={w.word}
                                  className={`wc-pill ${i < 5 ? 'rank-lg' : i < 14 ? 'rank-md' : 'rank-sm'}`}
                                >
                                  <span>{w.word}</span>
                                  <span className="wc-count">{w.count}</span>
                                </span>
                              ))
                            )}
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>
                )}
              </div>
            </Panel>
          </PanelGroup>
        </div>
      ) : (
        <div className="feature-page-scroll">
          {subTab === 'overview' ? (
            loadingOverview ? (
              <DashboardSkeleton />
            ) : overviewError ? (
              <ErrorState message={overviewError} onRetry={() => fetchOverview(true)} />
            ) : !overview ? null : (
              <div className="page-max-container">
                <div className="kpi-grid-4">
                  <div className="kpi-metric-card">
                    <span className="kpi-metric-label">全库本地消息总量</span>
                    <span className="kpi-metric-value accent">
                      {(overview.total_messages || 0).toLocaleString()}
                    </span>
                    <span className="kpi-metric-foot">
                      发出 {(overview.sent_count || 0).toLocaleString()} ({overview.sent_ratio}%) · 收到{' '}
                      {(overview.received_count || 0).toLocaleString()}
                    </span>
                  </div>

                  <div className="kpi-metric-card">
                    <span className="kpi-metric-label">累计活跃天数</span>
                    <span className="kpi-metric-value">{overview.active_days || 0}</span>
                    <span className="kpi-metric-foot">
                      单日最高 {overview.peak_day || '—'} ({overview.peak_day_count || 0} 条)
                    </span>
                  </div>

                  <div className="kpi-metric-card">
                    <span className="kpi-metric-label">私聊 / 群聊会话数</span>
                    <span className="kpi-metric-value">
                      {overview.private_chat_count || 0} / {overview.group_chat_count || 0}
                    </span>
                    <span className="kpi-metric-foot">已自动排除系统折叠占位</span>
                  </div>

                  <div className="kpi-metric-card">
                    <span className="kpi-metric-label">黄金活跃时段</span>
                    <span className="kpi-metric-value">
                      {String(overview.peak_hour || 0).padStart(2, '0')}:00
                    </span>
                    <span className="kpi-metric-foot">
                      最早记录始于 {(overview.earliest_time || '').slice(0, 10) || '—'}
                    </span>
                  </div>
                </div>

                {/* ECharts 趋势曲线 + 消息类型环形图 */}
                <div className="grid-2-col">
                  <div className="surface-card">
                    <div className="surface-card-head">
                      <div>
                        <div className="surface-card-title">近期活跃消息趋势</div>
                        <div className="surface-card-sub">按活跃自然日统计全库收发总量</div>
                      </div>
                    </div>
                    <EChartBox
                      theme={effectiveTheme}
                      height={220}
                      option={{
                        tooltip: { trigger: 'axis' },
                        grid: { left: 42, right: 16, top: 14, bottom: 26 },
                        xAxis: {
                          type: 'category',
                          data: (overview.daily_trend || []).map((d) => d.date.slice(5)),
                          axisLabel: { color: axisTextColor, fontSize: 11 },
                        },
                        yAxis: {
                          type: 'value',
                          splitLine: { lineStyle: { color: splitLineColor } },
                          axisLabel: { color: axisTextColor, fontSize: 11 },
                        },
                        series: [
                          {
                            type: 'line',
                            smooth: true,
                            symbol: 'none',
                            data: (overview.daily_trend || []).map((d) => d.count),
                            lineStyle: { width: 2.5, color: accent },
                            areaStyle: {
                              color: {
                                type: 'linear',
                                x: 0,
                                y: 0,
                                x2: 0,
                                y2: 1,
                                colorStops: [
                                  { offset: 0, color: `${accent}44` },
                                  { offset: 1, color: `${accent}03` },
                                ],
                              },
                            },
                          },
                        ],
                      }}
                    />
                  </div>

                  <div className="surface-card">
                    <div className="surface-card-head">
                      <div>
                        <div className="surface-card-title">全库消息类型构成</div>
                        <div className="surface-card-sub">文本、富媒体与卡片附件分布</div>
                      </div>
                    </div>
                    <EChartBox
                      theme={effectiveTheme}
                      height={220}
                      option={{
                        tooltip: { trigger: 'item' },
                        legend: {
                          orient: 'vertical',
                          right: 12,
                          top: 'middle',
                          textStyle: { color: axisTextColor, fontSize: 12 },
                        },
                        series: [
                          {
                            type: 'pie',
                            radius: ['52%', '78%'],
                            center: ['36%', '50%'],
                            avoidLabelOverlap: true,
                            itemStyle: {
                              borderRadius: 6,
                              borderColor: effectiveTheme === 'dark' ? '#1b1d22' : '#ffffff',
                              borderWidth: 2,
                            },
                            label: { show: false },
                            data: Object.entries(overview.type_counts || {}).map(([name, value]) => ({
                              name,
                              value,
                            })),
                          },
                        ],
                      }}
                    />
                  </div>
                </div>

                {/* 24h 柱状图 + 星期×小时热力图 */}
                <div className="grid-2-col">
                  <div className="surface-card">
                    <div className="surface-card-head">
                      <span className="surface-card-title">24 小时全库消息分布</span>
                      <span className="surface-card-sub">峰值 {overview.peak_hour}:00</span>
                    </div>
                    <EChartBox
                      theme={effectiveTheme}
                      height={210}
                      option={{
                        tooltip: { trigger: 'axis' },
                        grid: { left: 42, right: 14, top: 14, bottom: 26 },
                        xAxis: {
                          type: 'category',
                          data: Array.from({ length: 24 }, (_, h) => `${h}:00`),
                          axisLabel: { color: axisTextColor, fontSize: 10.5 },
                        },
                        yAxis: {
                          type: 'value',
                          splitLine: { lineStyle: { color: splitLineColor } },
                          axisLabel: { color: axisTextColor, fontSize: 11 },
                        },
                        series: [
                          {
                            type: 'bar',
                            data: overview.hourly_distribution || [],
                            itemStyle: { color: accent, borderRadius: [4, 4, 0, 0] },
                          },
                        ],
                      }}
                    />
                  </div>

                  <div className="surface-card">
                    <div className="surface-card-head">
                      <span className="surface-card-title">星期 × 小时活跃热力图</span>
                      <span className="surface-card-sub">悬停查看具体时段消息密度</span>
                    </div>
                    <EChartBox
                      theme={effectiveTheme}
                      height={210}
                      option={buildHeatmapOption(overview.weekday_heatmap)}
                    />
                  </div>
                </div>

                {/* 私聊 Top 15 & 群聊 Top 15 */}
                <div className="grid-2-col">
                  <div className="surface-card">
                    <div className="surface-card-head">
                      <span className="surface-card-title">私聊互动排行榜 Top 15</span>
                      <span className="surface-card-sub">点击条目直达对话</span>
                    </div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                      {(overview.top_contacts || []).slice(0, 15).map((item, idx) => {
                        const maxC = overview.top_contacts[0]?.count || 1;
                        return (
                          <div
                            key={item.username}
                            className="rank-item-row"
                            onClick={() => selectSession(item.username, item.display_name)}
                          >
                            <span
                              className={`rank-badge ${idx === 0 ? 'top-1' : idx === 1 ? 'top-2' : idx === 2 ? 'top-3' : ''}`}
                            >
                              {idx + 1}
                            </span>
                            <Avatar name={item.display_name} url={item.avatar_url} size={28} />
                            <div style={{ flex: 1, minWidth: 0 }}>
                              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12.5 }}>
                                <span style={{ fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                                  {item.display_name}
                                </span>
                                <strong className="tabular-nums">{item.count.toLocaleString()}</strong>
                              </div>
                              <div className="rank-progress-track">
                                <div
                                  className="rank-progress-bar"
                                  style={{ width: `${Math.round((item.count / maxC) * 100)}%` }}
                                />
                              </div>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  <div className="surface-card">
                    <div className="surface-card-head">
                      <span className="surface-card-title">活跃群聊排行榜 Top 15</span>
                      <span className="surface-card-sub">点击切入群成员龙虎榜</span>
                    </div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                      {(overview.top_groups || []).slice(0, 15).map((item, idx) => {
                        const maxC = overview.top_groups[0]?.count || 1;
                        return (
                          <div
                            key={item.username}
                            className="rank-item-row"
                            onClick={() => {
                              setGroupTalker(item.username);
                              setSubTab('group');
                            }}
                          >
                            <span
                              className={`rank-badge ${idx === 0 ? 'top-1' : idx === 1 ? 'top-2' : idx === 2 ? 'top-3' : ''}`}
                            >
                              {idx + 1}
                            </span>
                            <Avatar name={item.display_name} url={item.avatar_url} size={28} />
                            <div style={{ flex: 1, minWidth: 0 }}>
                              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12.5 }}>
                                <span style={{ fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                                  {item.display_name}
                                </span>
                                <strong className="tabular-nums">{item.count.toLocaleString()}</strong>
                              </div>
                              <div className="rank-progress-track">
                                <div
                                  className="rank-progress-bar"
                                  style={{ width: `${Math.round((item.count / maxC) * 100)}%` }}
                                />
                              </div>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                </div>

                {/* 高频互动词云 */}
                <div className="surface-card">
                  <div className="surface-card-head" style={{ alignItems: 'flex-start', gap: 12, flexWrap: 'wrap' }}>
                    <div>
                      <div className="surface-card-title">全库高频互动词云</div>
                      <div className="surface-card-sub">
                        点击任意热词可一键加入停用词表过滤，或手动输入排除词
                      </div>
                      <div
                        data-testid="wordcloud-scope-note"
                        style={{ fontSize: 11.5, color: 'var(--text-tertiary)', marginTop: 3 }}
                      >
                        统计口径：{overview.word_cloud_scope_note || defaultScopeNote}
                      </div>
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <SegmentedTabs
                        id="analytics-wc-card-scope"
                        value={scopeValue}
                        onChange={handleScopeChange}
                        options={[
                          { value: 'real', label: '只统计真实聊天' },
                          { value: 'all', label: '包含公众号/营销' },
                        ]}
                      />
                      <input
                        type="text"
                        className="wx-input"
                        style={{ width: 150, height: 29 }}
                        placeholder="添加排除热词..."
                        value={stopwordInput}
                        onChange={(e) => setStopwordInput(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') handleAddStopword();
                        }}
                      />
                      <button
                        type="button"
                        className="btn btn-outline btn-sm"
                        onClick={() => handleAddStopword()}
                      >
                        <Plus size={13} />
                        <span>排除</span>
                      </button>
                    </div>
                  </div>

                  <div className="word-cloud-stage">
                    {(overview.word_cloud || []).map((w, i) => (
                      <span
                        key={w.word}
                        className={`wc-pill ${i < 6 ? 'rank-lg' : i < 18 ? 'rank-md' : 'rank-sm'}`}
                        title={`点击将「${w.word}」加入排除词`}
                        onClick={() => handleAddStopword(w.word)}
                      >
                        <span>{w.word}</span>
                        <span className="wc-count">{w.count}</span>
                      </span>
                    ))}
                  </div>
                </div>
              </div>
            )
          ) : null}

          {subTab === 'private' ? (
            loadingPrivate ? (
              <DashboardSkeleton />
            ) : !privateStats || !privateStats.total_messages ? (
              <EmptyState title="该联系人暂无足够文本统计" />
            ) : (
              <div className="page-max-container">
                <div className="kpi-grid-4">
                  <div className="kpi-metric-card">
                    <span className="kpi-metric-label">往来总消息数</span>
                    <span className="kpi-metric-value accent">
                      {privateStats.total_messages.toLocaleString()}
                    </span>
                    <span className="kpi-metric-foot">
                      我方 {privateStats.self_ratio}% · 对方 {privateStats.other_ratio}%
                    </span>
                  </div>
                  <div className="kpi-metric-card">
                    <span className="kpi-metric-label">互动活跃天数</span>
                    <span className="kpi-metric-value">{privateStats.active_days_count || 1}</span>
                    <span className="kpi-metric-foot">
                      首次记录 {(privateStats.first_time || '').slice(0, 10)}
                    </span>
                  </div>
                  <div className="kpi-metric-card">
                    <span className="kpi-metric-label">高频畅聊时刻</span>
                    <span className="kpi-metric-value">
                      {String(privateStats.peak_hour || 0).padStart(2, '0')}:00
                    </span>
                    <span className="kpi-metric-foot">24h 峰值时段</span>
                  </div>
                  <div className="kpi-metric-card">
                    <span className="kpi-metric-label">单日峰值记录</span>
                    <span className="kpi-metric-value">{privateStats.peak_day_count || 0}</span>
                    <span className="kpi-metric-foot">{privateStats.peak_day || '—'}</span>
                  </div>
                </div>

                <div className="grid-2-col">
                  <div className="surface-card">
                    <div className="surface-card-head">
                      <span className="surface-card-title">24 小时对话时段分布</span>
                    </div>
                    <EChartBox
                      theme={effectiveTheme}
                      height={220}
                      option={{
                        tooltip: { trigger: 'axis' },
                        grid: { left: 40, right: 16, top: 14, bottom: 26 },
                        xAxis: {
                          type: 'category',
                          data: Array.from({ length: 24 }, (_, h) => `${h}:00`),
                          axisLabel: { color: axisTextColor, fontSize: 11 },
                        },
                        yAxis: {
                          type: 'value',
                          splitLine: { lineStyle: { color: splitLineColor } },
                        },
                        series: [
                          {
                            type: 'bar',
                            data: privateStats.hourly_distribution || [],
                            itemStyle: { color: accent, borderRadius: [4, 4, 0, 0] },
                          },
                        ],
                      }}
                    />
                  </div>

                  <div className="surface-card">
                    <div className="surface-card-head">
                      <div>
                        <div className="surface-card-title">双方高频热词云</div>
                        <div className="surface-card-sub" style={{ fontSize: 11.5 }}>
                          口径说明：{privateStats.word_cloud_scope_note || defaultScopeNote}
                        </div>
                      </div>
                    </div>
                    <div className="word-cloud-stage">
                      {(privateStats.top_keywords || []).map((w, i) => (
                        <span
                          key={w.word}
                          className={`wc-pill ${i < 5 ? 'rank-lg' : i < 14 ? 'rank-md' : 'rank-sm'}`}
                        >
                          <span>{w.word}</span>
                          <span className="wc-count">{w.count}</span>
                        </span>
                      ))}
                    </div>
                  </div>
                </div>
              </div>
            )
          ) : null}

          {subTab === 'recalled' ? (
            loadingRecalled ? (
              <DashboardSkeleton />
            ) : !recalledData ? (
              <EmptyState title="暂无防撤回核查数据" />
            ) : (
              <div className="page-max-container">
                <div className="kpi-grid-4">
                  <div className="kpi-metric-card">
                    <span className="kpi-metric-label">扫描到的撤回通知</span>
                    <span className="kpi-metric-value">{recalledData.total_recalled || 0}</span>
                    <span className="kpi-metric-foot">本地库 revokemsg 系统记录</span>
                  </div>
                  <div className="kpi-metric-card">
                    <span className="kpi-metric-label">成功只读还原原文</span>
                    <span className="kpi-metric-value accent">
                      {recalledData.recovered_count || 0}
                    </span>
                    <span className="kpi-metric-foot">来自引用回复残留或同步前快照</span>
                  </div>
                  <div className="kpi-metric-card">
                    <span className="kpi-metric-label">已被微信原地覆写</span>
                    <span className="kpi-metric-value">{recalledData.overwritten_count || 0}</span>
                    <span className="kpi-metric-foot">源库无原文残留，诚实标注</span>
                  </div>
                  <div className="kpi-metric-card">
                    <span className="kpi-metric-label">安全准则</span>
                    <span className="kpi-metric-value" style={{ fontSize: 16 }}>
                      100% 只读
                    </span>
                    <span className="kpi-metric-foot">绝不改动电脑微信任何数据</span>
                  </div>
                </div>

                <div className="surface-card">
                  <div className="surface-card-head">
                    <div>
                      <div className="surface-card-title">撤回消息核查明细</div>
                      <div className="surface-card-sub">{recalledData.note}</div>
                    </div>
                  </div>

                  <div className="modern-table-wrap">
                    <table className="modern-table">
                      <thead>
                        <tr>
                          <th>时间</th>
                          <th>所属会话</th>
                          <th>撤回系统提示</th>
                          <th>只读还原结果</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(recalledData.items || []).map((it, idx) => (
                          <tr key={idx}>
                            <td className="tabular-nums" style={{ color: 'var(--text-tertiary)' }}>
                              {it.create_time}
                            </td>
                            <td>
                              <button
                                type="button"
                                className="btn btn-ghost btn-xs"
                                style={{ color: 'var(--accent)', paddingLeft: 0 }}
                                onClick={() => selectSession(it.session_username, it.session_title)}
                              >
                                {it.session_title}
                              </button>
                            </td>
                            <td>{it.notice_text}</td>
                            <td>
                              {it.recalled_original ? (
                                <span>
                                  <span className="recall-badge">已还原</span>
                                  {it.recalled_original}
                                </span>
                              ) : (
                                <span style={{ color: 'var(--text-tertiary)' }}>
                                  微信客户端已原地覆写，库内无原文残留
                                </span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            )
          ) : null}
        </div>
      )}
    </div>
  );
};
