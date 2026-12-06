import React, { useEffect, useMemo, useState } from 'react';
import * as Switch from '@radix-ui/react-switch';
import {
  Bell,
  Check,
  Cpu,
  Filter,
  Lock,
  Palette,
  Save,
  Server,
  Sparkles,
  Volume2,
} from 'lucide-react';
import { apiPost, setAuthToken } from '../api/client';
import { SearchableMultiSelect } from '../components/ui/SearchableMultiSelect';
import { HealthActionButton } from '../components/health/HealthActionButton';
import { useWorkbench } from '../context/WorkbenchContext';
import type { ThemeMode, WorkbenchSettings } from '../types/api';

type SettingsSection = 'appearance' | 'ai' | 'notif' | 'media' | 'stopwords' | 'security' | 'about';

const ACCENT_SWATCHES = [
  { color: '#07c160', name: '经典微信绿' },
  { color: '#10a37f', name: '竹影青碧' },
  { color: '#2563eb', name: '拂晓群青蓝' },
  { color: '#6366f1', name: '极光靛青紫' },
  { color: '#0d9488', name: '晴山松石青' },
  { color: '#c98a2c', name: '鎏金暖琥珀' },
];

const NAV_SECTIONS: { id: SettingsSection; label: string; icon: React.ReactNode }[] = [
  { id: 'appearance', label: '外观与显示', icon: <Palette size={15} /> },
  { id: 'ai', label: 'AI 中转站配置', icon: <Sparkles size={15} /> },
  { id: 'notif', label: '通知与只读防撤回', icon: <Bell size={15} /> },
  { id: 'media', label: '语音与媒体解码', icon: <Volume2 size={15} /> },
  { id: 'stopwords', label: '词云排除词管理', icon: <Filter size={15} /> },
  { id: 'security', label: '安全与应用锁', icon: <Lock size={15} /> },
  { id: 'about', label: '本地服务与只读边界', icon: <Server size={15} /> },
];

export const SettingsPage: React.FC = () => {
  const {
    settings,
    voiceModels,
    touchIdInfo,
    apiServiceInfo,
    uncollapsedSessions,
    sessions,
    applyThemePreview,
    saveSettingsPatch,
    refreshSettings,
    lockWorkbenchNow,
    setAccountManagerOpen,
    openKeyWizard,
    accounts,
    showToast,
    showError,
  } = useWorkbench();

  const [section, setSection] = useState<SettingsSection>('appearance');
  const [draft, setDraft] = useState<WorkbenchSettings>(settings);
  const [stopwordsText, setStopwordsText] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [testingAi, setTestingAi] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    refreshSettings();
  }, [refreshSettings]);

  useEffect(() => {
    setDraft(settings);
    setStopwordsText((settings.wordCloudExcludeWords || []).join(', '));
  }, [settings]);

  const baseList = useMemo(
    () => (uncollapsedSessions.length ? uncollapsedSessions : sessions).filter((s) => !s.is_biz_folder),
    [sessions, uncollapsedSessions],
  );
  const groupsOnly = useMemo(() => baseList.filter((s) => s.is_chatroom), [baseList]);

  const handleSaveAll = async () => {
    setSaving(true);
    const parsedStopwords = stopwordsText
      .split(/[,，]/)
      .map((s) => s.trim())
      .filter(Boolean);
    await saveSettingsPatch({
      ...draft,
      wordCloudExcludeWords: parsedStopwords,
    });
    setSaving(false);
  };

  const handleTestAi = async () => {
    setTestingAi(true);
    try {
      await saveSettingsPatch(draft, true);
      const res = await apiPost<{
        status: string;
        model?: string;
        reply?: string;
        duration_ms?: number;
      }>('/api/ai/test', {});
      showToast(`中转站连通正常：${res.model} 回复「${res.reply}」(${res.duration_ms}ms)`);
    } catch (err) {
      showError(err, '连通测试没通过，检查地址和模型后再试');
    } finally {
      setTestingAi(false);
    }
  };

  const handleSetPassword = async () => {
    if (newPassword.length < 4) {
      showToast('应用锁密码请至少输入 4 位字符');
      return;
    }
    try {
      const res = await apiPost<{ status: string; token?: string }>('/api/auth/set_password', {
        password: newPassword,
        enable_lock: draft.authEnabled,
      });
      if (res.token) setAuthToken(res.token);
      setNewPassword('');
      await refreshSettings();
      showToast('应用锁密码已安全保存');
    } catch (err) {
      showError(err, '保存密码失败');
    }
  };

  return (
    <div className="feature-page-shell" data-testid="page-settings">
      <header className="feature-page-header">
        <div>
          <h1 className="feature-page-title">工作台设置</h1>
          <p className="feature-page-sub">
            外观主题、AI 中转站（默认关闭）、系统通知、只读防撤回、语音模型与应用锁
          </p>
        </div>

        <button
          type="button"
          className="btn btn-primary btn-sm"
          disabled={saving}
          onClick={handleSaveAll}
        >
          <Save size={14} />
          <span>{saving ? '保存中...' : '保存全部设置'}</span>
        </button>
      </header>

      <div style={{ flex: 1, minHeight: 0, display: 'flex', overflow: 'hidden' }}>
        {/* 左侧分类导航 */}
        <aside
          style={{
            width: 224,
            flexShrink: 0,
            background: 'var(--bg-sidebar)',
            borderRight: '1px solid var(--border-default)',
            padding: 12,
            display: 'flex',
            flexDirection: 'column',
            gap: 4,
            overflowY: 'auto',
          }}
        >
          {NAV_SECTIONS.map((sec) => {
            const active = section === sec.id;
            return (
              <button
                key={sec.id}
                type="button"
                onClick={() => setSection(sec.id)}
                style={{
                  border: 'none',
                  borderRadius: 8,
                  padding: '9px 12px',
                  background: active ? 'var(--accent-soft)' : 'transparent',
                  color: active ? 'var(--accent)' : 'var(--text-secondary)',
                  fontWeight: active ? 600 : 500,
                  display: 'flex',
                  alignItems: 'center',
                  gap: 10,
                  textAlign: 'left',
                  fontSize: 13,
                }}
              >
                {sec.icon}
                <span>{sec.label}</span>
              </button>
            );
          })}
        </aside>

        {/* 右侧设置详情面板 */}
        <div className="feature-page-scroll" style={{ flex: 1 }}>
          <div style={{ maxWidth: 760, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 16 }}>
            {section === 'appearance' ? (
              <div className="surface-card">
                <div className="surface-card-head">
                  <div>
                    <div className="surface-card-title">外观模式与主题强调色</div>
                    <div className="surface-card-sub">支持浅色、深色与跟随 macOS 系统外观实时切换</div>
                  </div>
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 16 }}>
                    <div>
                      <div style={{ fontWeight: 600 }}>界面色彩模式</div>
                      <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                        选择浅色纸感模式、深邃石墨深色模式，或自动跟随系统
                      </div>
                    </div>
                    <select
                      className="wx-select"
                      value={draft.themeMode}
                      onChange={(e) => {
                        const m = e.target.value as ThemeMode;
                        setDraft((d) => ({ ...d, themeMode: m }));
                        applyThemePreview(m, draft.accentColor);
                      }}
                    >
                      <option value="light">浅色模式</option>
                      <option value="dark">深色模式</option>
                      <option value="system">跟随系统外观</option>
                    </select>
                  </div>

                  <div style={{ paddingTop: 16, borderTop: '1px solid var(--border-subtle)', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
                    <div>
                      <div style={{ fontWeight: 600 }}>品牌主题强调色</div>
                      <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                        同步驱动导航激活态、分隔线光效、主按钮与 ECharts 图表配色
                      </div>
                    </div>
                    <div style={{ display: 'flex', gap: 10 }}>
                      {ACCENT_SWATCHES.map((sw) => {
                        const selected = draft.accentColor.toLowerCase() === sw.color.toLowerCase();
                        return (
                          <button
                            key={sw.color}
                            type="button"
                            title={sw.name}
                            onClick={() => {
                              setDraft((d) => ({ ...d, accentColor: sw.color }));
                              applyThemePreview(draft.themeMode, sw.color);
                            }}
                            style={{
                              width: 28,
                              height: 28,
                              borderRadius: '50%',
                              border: selected ? '2px solid var(--text-primary)' : '2px solid transparent',
                              background: sw.color,
                              color: '#fff',
                              display: 'inline-flex',
                              alignItems: 'center',
                              justifyContent: 'center',
                              boxShadow: 'var(--shadow-xs)',
                            }}
                          >
                            {selected ? <Check size={14} strokeWidth={2.8} /> : null}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                </div>
              </div>
            ) : null}

            {section === 'ai' ? (
              <div className="surface-card">
                <div className="surface-card-head">
                  <div>
                    <div className="surface-card-title">AI 设置（自家中转站 · 默认关闭）</div>
                    <div className="surface-card-sub">
                      凭据仅保存在本机系统安全保护中，绝不在界面或数据库明文保存
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn btn-outline btn-xs"
                    disabled={testingAi}
                    onClick={handleTestAi}
                  >
                    <Cpu size={12} />
                    <span>{testingAi ? '测试中...' : '测试中转站连通性'}</span>
                  </button>
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <div>
                      <div style={{ fontWeight: 600 }}>启用 AI 总开关</div>
                      <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                        默认关闭；开启后可使用 AI 问答、群总结、沉默联系人破冰与消息深度解析
                      </div>
                    </div>
                    <Switch.Root
                      className="wx-radix-switch"
                      checked={draft.aiEnabled}
                      onCheckedChange={(c) => setDraft((d) => ({ ...d, aiEnabled: c }))}
                    >
                      <Switch.Thumb className="wx-radix-switch-thumb" />
                    </Switch.Root>
                  </div>

                  <div className="grid-2-col" style={{ gap: 12 }}>
                    <div>
                      <label style={{ fontSize: 12, color: 'var(--text-secondary)', display: 'block', marginBottom: 4 }}>
                        中转站接口地址
                      </label>
                      <input
                        type="text"
                        className="wx-input"
                        style={{ width: '100%' }}
                        value={draft.aiBaseUrl}
                        onChange={(e) => setDraft((d) => ({ ...d, aiBaseUrl: e.target.value }))}
                      />
                    </div>
                    <div>
                      <label style={{ fontSize: 12, color: 'var(--text-secondary)', display: 'block', marginBottom: 4 }}>
                        默认模型名称
                      </label>
                      <input
                        type="text"
                        className="wx-input"
                        style={{ width: '100%' }}
                        value={draft.aiModel}
                        onChange={(e) => setDraft((d) => ({ ...d, aiModel: e.target.value }))}
                      />
                    </div>
                  </div>

                  <div>
                    <label style={{ fontSize: 12, color: 'var(--text-secondary)', display: 'block', marginBottom: 4 }}>
                      本机安全凭据引用（请勿填入 sk- 明文）
                    </label>
                    <input
                      type="text"
                      className="wx-input"
                      style={{ width: '100%', fontFamily: 'var(--font-mono)', fontSize: 12 }}
                      value={draft.aiKeyRef}
                      onChange={(e) => setDraft((d) => ({ ...d, aiKeyRef: e.target.value }))}
                    />
                  </div>

                  <div style={{ paddingTop: 14, borderTop: '1px solid var(--border-subtle)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <div>
                      <div style={{ fontWeight: 600 }}>群聊定时自动总结</div>
                      <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                        按间隔小时后台总结所选群聊并归档至灵感信箱
                      </div>
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <span style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>每</span>
                      <input
                        type="number"
                        className="wx-input tabular-nums"
                        style={{ width: 64 }}
                        min={1}
                        max={168}
                        value={draft.aiGroupSummaryIntervalHours}
                        onChange={(e) =>
                          setDraft((d) => ({
                            ...d,
                            aiGroupSummaryIntervalHours: Number(e.target.value) || 12,
                          }))
                        }
                      />
                      <span style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>小时</span>
                      <Switch.Root
                        className="wx-radix-switch"
                        checked={draft.aiGroupSummaryEnabled}
                        onCheckedChange={(c) => setDraft((d) => ({ ...d, aiGroupSummaryEnabled: c }))}
                      >
                        <Switch.Thumb className="wx-radix-switch-thumb" />
                      </Switch.Root>
                    </div>
                  </div>

                  <SearchableMultiSelect
                    items={groupsOnly}
                    selected={draft.aiGroupSummaryFilterList || []}
                    onChange={(list) => setDraft((d) => ({ ...d, aiGroupSummaryFilterList: list }))}
                    height={150}
                    placeholder="搜索要参与定时总结的微信群..."
                    allowTypeFilter={false}
                  />
                </div>
              </div>
            ) : null}

            {section === 'notif' ? (
              <div className="surface-card">
                <div className="surface-card-head">
                  <span className="surface-card-title">新消息系统通知与只读防撤回</span>
                  <button
                    type="button"
                    className="btn btn-outline btn-xs"
                    onClick={async () => {
                      try {
                        const res = await apiPost<{ message?: string }>('/api/notifications/test', {});
                        showToast(res.message || '已发送 macOS 测试通知');
                      } catch (err) {
                        showError(err, '发送测试通知失败');
                      }
                    }}
                  >
                    发送测试桌面通知
                  </button>
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <div>
                      <div style={{ fontWeight: 600 }}>启用 macOS 新消息桌面提醒</div>
                      <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                        增量同步检测到新消息时弹出系统原生通知横幅
                      </div>
                    </div>
                    <Switch.Root
                      className="wx-radix-switch"
                      checked={draft.notificationEnabled}
                      onCheckedChange={(c) => setDraft((d) => ({ ...d, notificationEnabled: c }))}
                    >
                      <Switch.Thumb className="wx-radix-switch-thumb" />
                    </Switch.Root>
                  </div>

                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <div>
                      <div style={{ fontWeight: 600 }}>仅提醒高优消息（含 @我 / 合同 / 报价 / 待办）</div>
                      <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                        自动过滤日常群聊闲聊消息，避免打扰
                      </div>
                    </div>
                    <Switch.Root
                      className="wx-radix-switch"
                      checked={draft.notificationImportantOnly}
                      onCheckedChange={(c) =>
                        setDraft((d) => ({ ...d, notificationImportantOnly: c }))
                      }
                    >
                      <Switch.Thumb className="wx-radix-switch-thumb" />
                    </Switch.Root>
                  </div>

                  <div>
                    <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>
                      指定通知监控名单（留空代表监控全部会话）
                    </div>
                    <SearchableMultiSelect
                      items={baseList}
                      selected={draft.notificationFilterList || []}
                      onChange={(list) => setDraft((d) => ({ ...d, notificationFilterList: list }))}
                      height={150}
                    />
                  </div>

                  <div style={{ paddingTop: 14, borderTop: '1px solid var(--border-subtle)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <div>
                      <div style={{ fontWeight: 600 }}>只读防撤回（引用残留提取 + 同步前置快照）</div>
                      <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                        严格只读不Hook微信客户端；诚实区分已还原原文与微信原地覆写记录
                      </div>
                    </div>
                    <Switch.Root
                      className="wx-radix-switch"
                      checked={draft.antiRecallEnabled}
                      onCheckedChange={(c) => setDraft((d) => ({ ...d, antiRecallEnabled: c }))}
                    >
                      <Switch.Thumb className="wx-radix-switch-thumb" />
                    </Switch.Root>
                  </div>
                </div>
              </div>
            ) : null}

            {section === 'media' ? (
              <div className="surface-card">
                <div className="surface-card-head">
                  <div>
                    <div className="surface-card-title">本地语音模型与高清媒体解码</div>
                    <div className="surface-card-sub">仅使用本机 ~/.cache/whisper 已有缓存，不自动联网下载</div>
                  </div>
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
                    <div>
                      <div style={{ fontWeight: 600 }}>本机 Whisper 语音转写模型状态</div>
                      <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                        用于聊天流内点击「离线转写文字」
                      </div>
                    </div>
                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                      {(voiceModels?.models || []).map((m) => (
                        <span
                          key={m.name}
                          style={{
                            padding: '4px 10px',
                            borderRadius: 99,
                            fontSize: 12,
                            background: m.cached ? 'var(--accent-soft)' : 'var(--bg-subtle)',
                            color: m.cached ? 'var(--accent)' : 'var(--text-tertiary)',
                            fontWeight: 600,
                          }}
                        >
                          {m.name}: {m.cached ? `已就绪 (${m.size_mb}MB)` : '未缓存'}
                        </span>
                      ))}
                    </div>
                  </div>

                  <div style={{ paddingTop: 14, borderTop: '1px solid var(--border-subtle)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <div>
                      <div style={{ fontWeight: 600 }}>优先解码本机高清原图 (_h.dat / wxgf HEVC)</div>
                      <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                        本机 ffmpeg 检测状态：{voiceModels?.ffmpeg_available ? '已就绪' : '未检测到'}
                      </div>
                    </div>
                    <Switch.Root
                      className="wx-radix-switch"
                      checked={draft.autoDownloadHighRes}
                      onCheckedChange={(c) => setDraft((d) => ({ ...d, autoDownloadHighRes: c }))}
                    >
                      <Switch.Thumb className="wx-radix-switch-thumb" />
                    </Switch.Root>
                  </div>
                </div>
              </div>
            ) : null}

            {section === 'stopwords' ? (
              <div className="surface-card">
                <div className="surface-card-head">
                  <div>
                    <div className="surface-card-title">聊天分析与年度报告词云过滤规则</div>
                    <div className="surface-card-sub">
                      内置广告/停用词黑名单位于 config/wordcloud_blacklist.json（支持热更新），下方可补充个人排除词
                    </div>
                  </div>
                </div>

                <div
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    gap: 16,
                    paddingBottom: 14,
                    marginBottom: 14,
                    borderBottom: '1px solid var(--border-subtle)',
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 600 }}>词云默认统计口径</div>
                    <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                      默认「只统计真实聊天」（自动排除公众号/服务号、机器人、外链卡片及优惠券/红包广告）；开启右侧开关则包含公众号与营销内容
                    </div>
                  </div>
                  <select
                    className="wx-select"
                    value={draft.wordCloudIncludeMarketing ? 'all' : 'real'}
                    onChange={(e) =>
                      setDraft((d) => ({ ...d, wordCloudIncludeMarketing: e.target.value === 'all' }))
                    }
                  >
                    <option value="real">只统计真实聊天（默认）</option>
                    <option value="all">包含公众号/营销</option>
                  </select>
                </div>

                <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>
                  自定义补充排除词（多个词请用逗号分隔，保存后对全站词云生效）
                </div>
                <textarea
                  className="wx-textarea"
                  rows={4}
                  style={{ width: '100%' }}
                  placeholder="例如：收到, 好的, 谢谢, 明天..."
                  value={stopwordsText}
                  onChange={(e) => setStopwordsText(e.target.value)}
                />
              </div>
            ) : null}

            {section === 'security' ? (
              <>
                <div className="surface-card">
                  <div className="surface-card-head">
                    <div>
                      <span className="surface-card-title">已连接的微信账号管理</span>
                      <div className="surface-card-sub">
                        当前已添加 {accounts.length} 个微信账号 · 只读取你自己电脑上的聊天记录，不会修改或上传原数据
                      </div>
                    </div>
                    <div style={{ display: 'flex', gap: 8 }}>
                      <button
                        type="button"
                        className="btn btn-outline btn-xs"
                        onClick={() => openKeyWizard('')}
                      >
                        + 添加账号
                      </button>
                      <button
                        type="button"
                        className="btn btn-primary btn-xs"
                        onClick={() => setAccountManagerOpen(true)}
                      >
                        管理已连接账号
                      </button>
                    </div>
                  </div>
                </div>

                <div className="surface-card">
                  <div className="surface-card-head">
                    <span className="surface-card-title">工作台应用锁（密码 + macOS Touch ID）</span>
                  {settings.hasPassword ? (
                    <button
                      type="button"
                      className="btn btn-outline btn-xs"
                      onClick={lockWorkbenchNow}
                    >
                      立即测试锁屏
                    </button>
                  ) : null}
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <div>
                      <div style={{ fontWeight: 600 }}>启用工作台访问密码锁</div>
                      <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                        {settings.hasPassword ? '已开启密码保护' : '请先在下方设置至少 4 位密码'}
                      </div>
                    </div>
                    <Switch.Root
                      className="wx-radix-switch"
                      checked={draft.authEnabled}
                      onCheckedChange={(c) => setDraft((d) => ({ ...d, authEnabled: c }))}
                    >
                      <Switch.Thumb className="wx-radix-switch-thumb" />
                    </Switch.Root>
                  </div>

                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <div>
                      <div style={{ fontWeight: 600 }}>允许使用 macOS Touch ID 指纹快速解锁</div>
                      <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                        {touchIdInfo.detail || touchIdInfo.reason || '本机生物识别模块状态'}
                      </div>
                    </div>
                    <Switch.Root
                      className="wx-radix-switch"
                      disabled={!touchIdInfo.available}
                      checked={draft.authUseTouchId}
                      onCheckedChange={(c) => setDraft((d) => ({ ...d, authUseTouchId: c }))}
                    >
                      <Switch.Thumb className="wx-radix-switch-thumb" />
                    </Switch.Root>
                  </div>

                  <div style={{ paddingTop: 14, borderTop: '1px solid var(--border-subtle)', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
                    <div>
                      <div style={{ fontWeight: 600 }}>设置或更换锁屏密码</div>
                      <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                        密码仅在本机安全保存，锁定后需验证密码或指纹才可查看
                      </div>
                    </div>
                    <div style={{ display: 'flex', gap: 8 }}>
                      <input
                        type="password"
                        className="wx-input"
                        style={{ width: 180 }}
                        placeholder="输入新密码 (>=4位)"
                        value={newPassword}
                        onChange={(e) => setNewPassword(e.target.value)}
                      />
                      <button
                        type="button"
                        className="btn btn-outline btn-sm"
                        onClick={handleSetPassword}
                      >
                        保存密码
                      </button>
                    </div>
                  </div>
                </div>
              </div>
              </>
            ) : null}

            {section === 'about' ? (
              <>
                <div className="surface-card" data-testid="settings-diagnostics">
                  <div className="hb-settings-diag">
                    <div>
                      <div className="surface-card-title">遇到问题？导出诊断发给我们</div>
                      <div className="surface-card-sub">
                        打包运行状态到桌面，不含聊天内容和钥匙
                      </div>
                    </div>
                    <HealthActionButton
                      action={{ kind: 'export_diagnostics', label: '导出诊断', primary: true }}
                      variant="secondary"
                    />
                  </div>
                </div>

              <div className="surface-card">
                <div className="surface-card-head">
                  <span className="surface-card-title">本地数据安全承诺</span>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 12, fontSize: 13 }}>
                  <div style={{ color: 'var(--text-secondary)', lineHeight: 1.65 }}>
                    本工作台只是一个帮你整理、查找和备份聊天记录的本地工具。所有聊天记录只保存在你自己的电脑上，只读不改，不会修改、上传或删除微信里的任何原始数据。
                  </div>
                  <details style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                    <summary style={{ cursor: 'pointer', userSelect: 'none' }}>诊断信息</summary>
                    <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 8 }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                        <span>本地服务地址</span>
                        <code style={{ fontFamily: 'var(--font-mono)' }}>
                          {apiServiceInfo.http_origin || window.location.origin}
                        </code>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12 }}>
                        <span style={{ flexShrink: 0 }}>只读工具入口</span>
                        <code style={{ fontFamily: 'var(--font-mono)', fontSize: 12, textAlign: 'right' }}>
                          {apiServiceInfo.readonly_mcp || 'modules/mcp_readonly_server.py'}
                        </code>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                        <span>数据读取方式</span>
                        <span style={{ color: 'var(--accent)', fontWeight: 600 }}>
                          全程只读（不改动微信原文件）
                        </span>
                      </div>
                    </div>
                  </details>
                </div>
              </div>
              </>
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
};
