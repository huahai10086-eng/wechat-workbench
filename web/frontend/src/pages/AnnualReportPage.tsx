import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Flame, Maximize2, Minimize2, Moon, Sparkles } from 'lucide-react';
import { apiGet } from '../api/client';
import { Avatar } from '../components/ui/Avatar';
import { EChartBox } from '../components/ui/EChartBox';
import { SegmentedTabs } from '../components/ui/SegmentedTabs';
import { DashboardSkeleton, EmptyState } from '../components/ui/StateViews';
import { useWorkbench } from '../context/WorkbenchContext';
import type { AnnualReportData, DualReportData } from '../types/api';

const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
const DEFAULT_ANNUAL_SCOPE_REAL =
  '默认仅统计真人群聊与真人私聊纯文本，已自动排除公众号/服务号、机器人/系统号、优惠券/红包广告及撤回/引用壳。';
const DEFAULT_ANNUAL_SCOPE_ALL =
  '当前包含公众号/服务号推送、营销会话及带链接文本（仍自动排除系统提示、撤回通知与引用壳）。';

export const AnnualReportPage: React.FC = () => {
  const {
    accountVersion,
    settings,
    effectiveTheme,
    uncollapsedSessions,
    sessions,
    annualInitialMode,
    annualInitialPartner,
    selectSession,
    saveSettingsPatch,
    showToast,
  } = useWorkbench();

  const [mode, setMode] = useState<'annual' | 'dual'>(annualInitialMode || 'annual');
  const [year, setYear] = useState<number>(2026);
  const [partner, setPartner] = useState<string>(annualInitialPartner || '');
  const [immersive, setImmersive] = useState(false);

  const [annualData, setAnnualData] = useState<AnnualReportData | null>(null);
  const [dualData, setDualData] = useState<DualReportData | null>(null);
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
    if (annualInitialMode) setMode(annualInitialMode);
    if (annualInitialPartner) setPartner(annualInitialPartner);
  }, [annualInitialMode, annualInitialPartner]);

  useEffect(() => {
    if (!partner && friends.length > 0) {
      setPartner(friends[0].username);
    }
  }, [friends, partner]);

  // 年度模式与“对比好友”无关：避免好友列表加载完自动选中对象时重复请求一遍年报
  const includeMarketing = Boolean(settings.wordCloudIncludeMarketing);
  const scopeNoteFallback = includeMarketing ? DEFAULT_ANNUAL_SCOPE_ALL : DEFAULT_ANNUAL_SCOPE_REAL;
  const partnerKey = mode === 'annual' ? '' : partner;
  const loadReport = useCallback(async () => {
    setLoading(true);
    try {
      const mktParam = `include_marketing=${includeMarketing ? '1' : '0'}`;
      if (mode === 'annual') {
        const res = await apiGet<AnnualReportData>(`/api/annual_report?year=${year}&${mktParam}`);
        setAnnualData(res);
      } else if (partner) {
        const res = await apiGet<DualReportData>(
          `/api/dual_report?talker=${encodeURIComponent(partner)}&year=${year}&${mktParam}`,
        );
        setDualData(res);
      }
    } catch {
      // Ignore
    } finally {
      setLoading(false);
    }
  }, [includeMarketing, mode, partnerKey, year]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (accountVersion > 0) {
      setPartner('');
    }
  }, [accountVersion]);

  useEffect(() => {
    loadReport();
  }, [loadReport, accountVersion]);

  const accent = settings.accentColor || '#07c160';
  const axisColor = effectiveTheme === 'dark' ? '#9ca3af' : '#64748b';
  const availYears = annualData?.available_years?.length
    ? annualData.available_years
    : [2026, 2025];

  const renderBody = () => {
    if (loading) return <DashboardSkeleton />;

    if (mode === 'annual') {
      if (!annualData || !annualData.total_messages) {
        return <EmptyState title="所选年份暂无微信消息记录" description="可切换为「历史全量」查看跨年度完整记忆报告。" />;
      }
      const d = annualData;
      return (
        <div className="editorial-canvas">
          <div className="editorial-hero">
            <div className="editorial-kicker">CHAPTER 01 · {d.period_label} 微信记忆长卷</div>
            <h2 className="editorial-headline">
              这一段时光，你在微信留下了{' '}
              <span className="tabular-nums" style={{ color: 'var(--accent)' }}>
                {d.total_messages.toLocaleString()}
              </span>{' '}
              条真实回响
            </h2>
            <p style={{ fontSize: 13.5, color: 'var(--text-secondary)' }} className="tabular-nums">
              横跨 {d.active_days} 个有对话的日子 · 发出 {d.sent_count.toLocaleString()} 条 / 收到{' '}
              {d.received_count.toLocaleString()} 条 · 收发平衡率高达 {d.balance_rate}%
            </p>

            {d.first_memory?.quote ? (
              <div className="editorial-quote-card">
                <div style={{ fontSize: 11.5, color: 'var(--text-tertiary)' }} className="tabular-nums">
                  一切的起点 · {d.first_memory.time} 与 {d.first_memory.contact}
                </div>
                <div className="editorial-quote-text">“{d.first_memory.quote}”</div>
              </div>
            ) : null}
          </div>

          <div className="grid-2-col">
            <div className="surface-card" style={{ background: 'var(--editorial-card)' }}>
              <div className="surface-card-head">
                <div>
                  <div className="editorial-chapter-num">02 / LATE NIGHT STARLIGHT</div>
                  <div className="surface-card-title">深夜时分最常对谈的伙伴</div>
                </div>
                <Moon size={18} style={{ color: 'var(--editorial-gold)' }} />
              </div>

              {d.night_companion ? (
                <div style={{ display: 'flex', alignItems: 'center', gap: 16, padding: '12px 0' }}>
                  <Avatar
                    name={d.night_companion.display_name}
                    url={d.night_companion.avatar_url}
                    size={56}
                  />
                  <div>
                    <div style={{ fontSize: 18, fontWeight: 700, marginBottom: 4 }}>
                      {d.night_companion.display_name}
                    </div>
                    <div style={{ fontSize: 13, color: 'var(--text-secondary)', lineHeight: 1.55 }}>
                      在 23:00 至凌晨 05:00 的静谧时刻，你们共往来了{' '}
                      <strong className="tabular-nums" style={{ color: 'var(--accent)' }}>
                        {d.night_companion.night_messages.toLocaleString()}
                      </strong>{' '}
                      条深夜对话。
                    </div>
                  </div>
                </div>
              ) : (
                <div style={{ color: 'var(--text-tertiary)', padding: '18px 0' }}>
                  作息规律，本周期暂无深夜长谈记录
                </div>
              )}
            </div>

            <div className="surface-card" style={{ background: 'var(--editorial-card)' }}>
              <div className="surface-card-head">
                <div>
                  <div className="editorial-chapter-num">03 / RIVER OF TWELVE MONTHS</div>
                  <div className="surface-card-title">十二个月的时间长河</div>
                </div>
                <span className="surface-card-sub tabular-nums">
                  峰值日 {d.peak_day || '—'} ({d.peak_day_count || 0} 条)
                </span>
              </div>
              <EChartBox
                theme={effectiveTheme}
                height={180}
                option={{
                  tooltip: { trigger: 'axis' },
                  grid: { left: 38, right: 12, top: 12, bottom: 24 },
                  xAxis: {
                    type: 'category',
                    data: Array.from({ length: 12 }, (_, i) => `${i + 1}月`),
                    axisLabel: { color: axisColor, fontSize: 11 },
                  },
                  yAxis: {
                    type: 'value',
                    splitLine: { lineStyle: { color: 'rgba(128,128,128,0.1)' } },
                    axisLabel: { color: axisColor, fontSize: 10.5 },
                  },
                  series: [
                    {
                      type: 'line',
                      smooth: true,
                      data: d.month_12_counts || [],
                      lineStyle: { width: 2.5, color: accent },
                      areaStyle: { color: `${accent}26` },
                    },
                  ],
                }}
              />
            </div>
          </div>

          <div className="grid-2-col">
            <div className="surface-card" style={{ background: 'var(--editorial-card)' }}>
              <div className="surface-card-head">
                <div>
                  <div className="editorial-chapter-num">04 / TOP COMPANIONS</div>
                  <div className="surface-card-title">年度十大挚友</div>
                </div>
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                {(d.top_friends || []).map((f, idx) => {
                  const maxC = d.top_friends[0]?.count || 1;
                  return (
                    <div
                      key={f.username}
                      className="rank-item-row"
                      onClick={() => selectSession(f.username, f.display_name)}
                    >
                      <span
                        className={`rank-badge ${idx === 0 ? 'top-1' : idx === 1 ? 'top-2' : idx === 2 ? 'top-3' : ''}`}
                      >
                        {idx + 1}
                      </span>
                      <Avatar name={f.display_name} url={f.avatar_url} size={28} />
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12.5 }}>
                          <span style={{ fontWeight: 500 }}>{f.display_name}</span>
                          <strong className="tabular-nums">{f.count.toLocaleString()}</strong>
                        </div>
                        <div className="rank-progress-track">
                          <div
                            className="rank-progress-bar"
                            style={{ width: `${Math.round((f.count / maxC) * 100)}%` }}
                          />
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            <div className="surface-card" style={{ background: 'var(--editorial-card)' }}>
              <div className="surface-card-head">
                <div>
                  <div className="editorial-chapter-num">05 / KEYWORDS OF MEMORY</div>
                  <div className="surface-card-title">年度记忆词典</div>
                  <div style={{ fontSize: 11.5, color: 'var(--text-tertiary)', marginTop: 3 }}>
                    统计口径：{d.word_cloud_scope_note || scopeNoteFallback}
                  </div>
                </div>
              </div>
              <div className="word-cloud-stage">
                {(d.word_cloud || []).map((w, i) => (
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
      );
    }

    // 双人专属报告
    if (!dualData || !dualData.total_messages) {
      return (
        <EmptyState
          title="所选时间范围内与该好友暂无往来记录"
          description="可切换年份为「历史全量」或选择另一位好友生成双人专属报告。"
        />
      );
    }
    const dr = dualData;
    const heatPts: [number, number, number][] = [];
    let maxHeat = 1;
    (dr.weekday_heatmap || []).forEach((row, wd) => {
      row.forEach((v, hr) => {
        if (v > maxHeat) maxHeat = v;
        heatPts.push([hr, 6 - wd, v]);
      });
    });

    return (
      <div className="editorial-canvas">
        <div className="editorial-hero">
          <div className="editorial-kicker">DUAL REPORT · 双人专属记忆档案 ({dr.period_label})</div>
          <h2 className="editorial-headline">
            你与「{dr.display_name}」共往来{' '}
            <span className="tabular-nums" style={{ color: 'var(--accent)' }}>
              {dr.total_messages.toLocaleString()}
            </span>{' '}
            条消息
          </h2>
          <p style={{ fontSize: 13.5, color: 'var(--text-secondary)' }} className="tabular-nums">
            相识跨度 {dr.span_days} 天 · 在 {dr.active_days} 个日子里留下对话 · 最长连续聊天火花{' '}
            <strong>{dr.max_streak_days} 天</strong>
          </p>

          {dr.first_story?.content ? (
            <div className="editorial-quote-card">
              <div style={{ fontSize: 11.5, color: 'var(--text-tertiary)' }} className="tabular-nums">
                故事的开始 · {dr.first_story.time} · {dr.first_story.sender}
              </div>
              <div className="editorial-quote-text">“{dr.first_story.content}”</div>
            </div>
          ) : null}
        </div>

        <div className="kpi-grid-4">
          <div className="kpi-metric-card" style={{ background: 'var(--editorial-card)' }}>
            <span className="kpi-metric-label">
              <span>最长连续畅聊记录</span>
              <Flame size={14} style={{ color: 'var(--warning)' }} />
            </span>
            <span className="kpi-metric-value accent">{dr.max_streak_days} 天</span>
            <span className="kpi-metric-foot">
              单日最高 {dr.peak_day} ({dr.peak_day_count} 条)
            </span>
          </div>

          <div className="kpi-metric-card" style={{ background: 'var(--editorial-card)' }}>
            <span className="kpi-metric-label">时空高频交叠</span>
            <span className="kpi-metric-value" style={{ fontSize: 20 }}>
              {dr.peak_slot_label}
            </span>
            <span className="kpi-metric-foot">最默契的聊天共振时刻</span>
          </div>

          <div className="kpi-metric-card" style={{ background: 'var(--editorial-card)' }}>
            <span className="kpi-metric-label">情感的天平</span>
            <span className="kpi-metric-value">{dr.balance_rate}%</span>
            <span className="kpi-metric-foot">
              我 {dr.self_count} 条 ({dr.self_chars}字) / 对方 {dr.other_count} 条
            </span>
          </div>

          <div className="kpi-metric-card" style={{ background: 'var(--editorial-card)' }}>
            <span className="kpi-metric-label">中位回应速度</span>
            <span className="kpi-metric-value" style={{ fontSize: 21 }}>
              {dr.median_reply_self_sec || '—'}s / {dr.median_reply_other_sec || '—'}s
            </span>
            <span className="kpi-metric-foot">我方回应秒数 / 对方回应秒数</span>
          </div>
        </div>

        <div className="grid-2-col">
          <div className="surface-card" style={{ background: 'var(--editorial-card)' }}>
            <div className="surface-card-head">
              <span className="surface-card-title">双人作息波纹热力图</span>
            </div>
            <EChartBox
              theme={effectiveTheme}
              height={210}
              option={{
                tooltip: { position: 'top' },
                grid: { left: 46, right: 14, top: 10, bottom: 24 },
                xAxis: {
                  type: 'category',
                  data: Array.from({ length: 24 }, (_, h) => `${h}`),
                  axisLabel: { color: axisColor, fontSize: 10.5 },
                },
                yAxis: {
                  type: 'category',
                  data: [...WEEKDAYS].reverse(),
                  axisLabel: { color: axisColor, fontSize: 11 },
                },
                visualMap: {
                  min: 0,
                  max: maxHeat,
                  show: false,
                  inRange: {
                    color: effectiveTheme === 'dark' ? ['#20232a', accent] : ['#eef2f6', accent],
                  },
                },
                series: [{ type: 'heatmap', data: heatPts, itemStyle: { borderRadius: 3 } }],
              }}
            />
          </div>

          <div className="surface-card" style={{ background: 'var(--editorial-card)' }}>
            <div className="surface-card-head">
              <div>
                <div className="surface-card-title">你们的共同专属词典</div>
                <div style={{ fontSize: 11.5, color: 'var(--text-tertiary)', marginTop: 3 }}>
                  统计口径：{dr.word_cloud_scope_note || scopeNoteFallback}
                </div>
              </div>
            </div>
            <div className="word-cloud-stage">
              {(dr.shared_words || []).map((w, i) => (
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
    );
  };

  return (
    <div
      className="feature-page-shell"
      data-testid="page-annual"
      style={
        immersive
          ? { position: 'fixed', inset: 0, zIndex: 180 }
          : undefined
      }
    >
      <header className="feature-page-header">
        <div>
          <h1 className="feature-page-title">年度报告与双人专属报告</h1>
          <p className="feature-page-sub">
            社论级叙事排版 · 回顾一切的起点、深夜星光、十二月长河与双人回应默契
          </p>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <SegmentedTabs
            id="annual-mode"
            value={mode}
            onChange={setMode}
            options={[
              { value: 'annual', label: '总年度报告' },
              { value: 'dual', label: '双人专属报告' },
            ]}
          />

          <SegmentedTabs
            id="annual-wc-scope"
            value={includeMarketing ? 'all' : 'real'}
            onChange={async (v) => {
              const nextInc = v === 'all';
              if (nextInc === includeMarketing) return;
              const ok = await saveSettingsPatch({ wordCloudIncludeMarketing: nextInc }, true);
              if (ok) {
                showToast(
                  nextInc
                    ? '已切换为「包含公众号/营销」词典口径'
                    : '已切换为「只统计真实聊天」词典口径',
                );
              }
            }}
            options={[
              { value: 'real', label: '只统计真实聊天' },
              { value: 'all', label: '包含公众号/营销' },
            ]}
          />

          <select
            className="wx-select"
            value={year}
            onChange={(e) => setYear(Number(e.target.value))}
            aria-label="选择年份"
          >
            {availYears.map((y) => (
              <option key={y} value={y}>
                {y} 年度
              </option>
            ))}
            <option value={0}>历史全量</option>
          </select>

          {mode === 'dual' ? (
            <select
              className="wx-select"
              style={{ maxWidth: 210 }}
              value={partner}
              onChange={(e) => setPartner(e.target.value)}
              aria-label="选择双人报告好友"
            >
              {friends.slice(0, 150).map((f) => (
                <option key={f.username} value={f.username}>
                  {f.display_name}
                </option>
              ))}
            </select>
          ) : null}

          <button type="button" className="btn btn-primary btn-sm" onClick={loadReport}>
            <Sparkles size={13} />
            <span>刷新报告</span>
          </button>

          <button
            type="button"
            className="btn btn-outline btn-sm"
            onClick={() => setImmersive((v) => !v)}
            title={immersive ? '退出全屏阅读' : '全屏沉浸阅读'}
          >
            {immersive ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
            <span>{immersive ? '退出沉浸' : '沉浸阅读'}</span>
          </button>
        </div>
      </header>

      <div className="feature-page-scroll">
        <div className="page-max-container">{renderBody()}</div>
      </div>
    </div>
  );
};
