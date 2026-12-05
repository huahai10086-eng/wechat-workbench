import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Clock,
  Database,
  Download,
  FileSpreadsheet,
  FileText,
  Globe,
  Play,
  Plus,
  ShieldCheck,
  Trash2,
} from 'lucide-react';
import { apiGet, apiPost } from '../api/client';
import { SearchableMultiSelect } from '../components/ui/SearchableMultiSelect';
import { useWorkbench } from '../context/WorkbenchContext';
import type { BackupRecord, ExportTask } from '../types/api';
import { formatBytes } from '../utils/format';

const FORMAT_CARDS: {
  id: 'html' | 'xlsx' | 'md' | 'csv' | 'txt' | 'json';
  title: string;
  desc: string;
  icon: React.ReactNode;
}[] = [
  { id: 'html', title: 'HTML 网页归档', desc: '仿微信气泡样式，浏览器直接离线翻阅', icon: <Globe size={16} /> },
  { id: 'xlsx', title: 'Excel 表格 (.xlsx)', desc: '结构化多列工作表，自动表格安全转义', icon: <FileSpreadsheet size={16} /> },
  { id: 'md', title: 'Markdown 笔记', desc: '适合沉淀进 Obsidian 与长期知识库', icon: <FileText size={16} /> },
  { id: 'csv', title: 'CSV 通用表格', desc: 'UTF-8 BOM 编码，兼容数据分析软件', icon: <FileSpreadsheet size={16} /> },
  { id: 'txt', title: 'TXT 纯文本', desc: '极简时间线对话流，体积最小', icon: <FileText size={16} /> },
  { id: 'json', title: 'JSON 标准结构', desc: '保留完整字段，便于二次脚本分析', icon: <Database size={16} /> },
];

export const ExportBackupPage: React.FC = () => {
  const {
    accountVersion,
    settings,
    uncollapsedSessions,
    sessions,
    refreshSettings,
    showToast,
  } = useWorkbench();

  const candidateSessions = useMemo(
    () => (uncollapsedSessions.length ? uncollapsedSessions : sessions).filter((s) => !s.is_biz_folder),
    [sessions, uncollapsedSessions],
  );

  const [selectedTalkers, setSelectedTalkers] = useState<string[]>([]);
  const [format, setFormat] = useState<'html' | 'xlsx' | 'md' | 'csv' | 'txt' | 'json'>('html');
  const [limit, setLimit] = useState<number>(2000);
  const [strategy, setStrategy] = useState<'overwrite' | 'keep_copy'>('overwrite');
  const [exporting, setExporting] = useState(false);

  // 定时自动导出
  const [autoTalker, setAutoTalker] = useState('');
  const [autoFmt, setAutoFmt] = useState<'xlsx' | 'html' | 'md' | 'json' | 'txt' | 'csv'>('xlsx');
  const [autoHours, setAutoHours] = useState(24);

  // 数据库快照备份与最近导出记录
  const [backups, setBackups] = useState<BackupRecord[]>([]);
  const [recentExports, setRecentExports] = useState<
    { name: string; size_bytes: number; modified_time: string }[]
  >([]);
  const [creatingBackup, setCreatingBackup] = useState(false);

  useEffect(() => {
    if (selectedTalkers.length === 0 && candidateSessions.length > 0) {
      setSelectedTalkers([candidateSessions[0].username]);
    }
    if (!autoTalker && candidateSessions.length > 0) {
      setAutoTalker(candidateSessions[0].username);
    }
  }, [autoTalker, candidateSessions, selectedTalkers.length]);

  const loadBackupState = useCallback(async () => {
    try {
      const res = await apiGet<{
        status: string;
        backups: BackupRecord[];
        recent_exports: { name: string; size_bytes: number; modified_time: string }[];
      }>('/api/backups');
      if (res.status === 'ok') {
        setBackups(res.backups || []);
        setRecentExports(res.recent_exports || []);
      }
    } catch {
      // Ignore
    }
  }, []);

  useEffect(() => {
    if (accountVersion > 0) {
      setSelectedTalkers([]);
      setAutoTalker('');
    }
    refreshSettings();
    loadBackupState();
  }, [loadBackupState, refreshSettings, accountVersion]);

  const handleBatchExport = async () => {
    if (selectedTalkers.length === 0) {
      showToast('请至少勾选一个要导出的会话');
      return;
    }
    setExporting(true);
    showToast(`正在批量导出 ${selectedTalkers.length} 个会话...`);
    try {
      const res = await apiPost<{ status: string; count: number; files: string[] }>('/api/export', {
        talkers: selectedTalkers,
        format,
        limit,
        strategy,
      });
      showToast(`成功导出 ${res.count} 个文件至 exports/ 目录`);
      await loadBackupState();
    } catch (err) {
      showToast(err instanceof Error ? err.message : '批量导出失败');
    } finally {
      setExporting(false);
    }
  };

  const handleAddAutoTask = async () => {
    if (!autoTalker) return;
    const target = candidateSessions.find((s) => s.username === autoTalker);
    const newTask: ExportTask = {
      id: `task_${Date.now()}`,
      name: target?.display_name || autoTalker,
      talkers: [autoTalker],
      format: autoFmt,
      intervalHours: autoHours,
      limit: 2000,
      strategy: 'keep_copy',
      enabled: true,
    };
    const nextTasks = [...(settings.exportAutomationTasks || []), newTask];
    try {
      await apiPost('/api/export_tasks/save', { tasks: nextTasks });
      await refreshSettings();
      showToast('已创建定时自动导出任务');
    } catch (err) {
      showToast(err instanceof Error ? err.message : '保存任务失败');
    }
  };

  const handleRunAutoTask = async (taskId: string) => {
    showToast('正在执行定时导出任务...');
    try {
      const res = await apiPost<{ status: string; task?: { lastResult?: string } }>(
        '/api/export_tasks/run',
        { task_id: taskId },
      );
      showToast(res.task?.lastResult || '定时导出任务执行完毕');
      await refreshSettings();
      await loadBackupState();
    } catch (err) {
      showToast(err instanceof Error ? err.message : '执行任务失败');
    }
  };

  const handleDeleteAutoTask = async (taskId: string) => {
    const nextTasks = (settings.exportAutomationTasks || []).filter((t) => t.id !== taskId);
    await apiPost('/api/export_tasks/save', { tasks: nextTasks });
    await refreshSettings();
  };

  const handleCreateBackup = async () => {
    setCreatingBackup(true);
    try {
      const res = await apiPost<{ status: string; backup?: { file_name: string } }>(
        '/api/backups/create',
        {},
      );
      showToast(`只读一致性快照备份完成：${res.backup?.file_name || ''}`);
      await loadBackupState();
    } catch (err) {
      showToast(err instanceof Error ? err.message : '创建快照备份失败');
    } finally {
      setCreatingBackup(false);
    }
  };

  return (
    <div className="feature-page-shell" data-testid="page-export">
      <header className="feature-page-header">
        <div>
          <h1 className="feature-page-title">导出中心与数据库只读备份</h1>
          <p className="feature-page-sub">
            支持 6 种格式可搜索批量导出、周期性自动导出任务与 SQLite 一致性只读快照打包
          </p>
        </div>
      </header>

      <div className="feature-page-scroll">
        <div className="page-max-container">
          <div className="grid-2-col">
            {/* 批量多格式导出 */}
            <div className="surface-card">
              <div className="surface-card-head">
                <div>
                  <div className="surface-card-title">多格式聊天记录批量导出</div>
                  <div className="surface-card-sub">搜索勾选单聊或群聊，一键导出至本机 exports/ 目录</div>
                </div>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                <SearchableMultiSelect
                  items={candidateSessions}
                  selected={selectedTalkers}
                  onChange={setSelectedTalkers}
                  height={180}
                />

                <div>
                  <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 8 }}>选择导出文件格式</div>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 8 }}>
                    {FORMAT_CARDS.map((fc) => {
                      const active = format === fc.id;
                      return (
                        <button
                          key={fc.id}
                          type="button"
                          onClick={() => setFormat(fc.id)}
                          style={{
                            padding: '10px 11px',
                            borderRadius: 9,
                            border: `1.5px solid ${active ? 'var(--accent)' : 'var(--border-default)'}`,
                            background: active ? 'var(--accent-soft)' : 'var(--bg-subtle)',
                            textAlign: 'left',
                            display: 'flex',
                            flexDirection: 'column',
                            gap: 4,
                          }}
                        >
                          <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 650, fontSize: 12.5, color: active ? 'var(--accent)' : 'var(--text-primary)' }}>
                            {fc.icon}
                            <span>{fc.title}</span>
                          </div>
                          <div style={{ fontSize: 11, color: 'var(--text-tertiary)', lineHeight: 1.4 }}>
                            {fc.desc}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                  <div>
                    <div style={{ fontSize: 11.5, color: 'var(--text-secondary)', marginBottom: 4 }}>
                      单会话消息条数上限
                    </div>
                    <select
                      className="wx-select"
                      style={{ width: '100%' }}
                      value={limit}
                      onChange={(e) => setLimit(Number(e.target.value))}
                    >
                      <option value={500}>最近 500 条</option>
                      <option value={2000}>最近 2,000 条</option>
                      <option value={10000}>最近 10,000 条</option>
                      <option value={0}>全量历史记录</option>
                    </select>
                  </div>
                  <div>
                    <div style={{ fontSize: 11.5, color: 'var(--text-secondary)', marginBottom: 4 }}>
                      同名文件冲突策略
                    </div>
                    <select
                      className="wx-select"
                      style={{ width: '100%' }}
                      value={strategy}
                      onChange={(e) => setStrategy(e.target.value as 'overwrite' | 'keep_copy')}
                    >
                      <option value="overwrite">更新覆盖同名文件</option>
                      <option value="keep_copy">追加时间戳保留历史副本</option>
                    </select>
                  </div>
                </div>

                <button
                  type="button"
                  className="btn btn-primary"
                  style={{ height: 38 }}
                  disabled={exporting || selectedTalkers.length === 0}
                  onClick={handleBatchExport}
                >
                  <Download size={15} />
                  <span>
                    {exporting
                      ? '正在执行安全导出...'
                      : `立即导出所选 ${selectedTalkers.length} 个会话 (.${format})`}
                  </span>
                </button>
              </div>
            </div>

            {/* 定时自动导出任务中心 */}
            <div className="surface-card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              <div className="surface-card-head" style={{ marginBottom: 0 }}>
                <div>
                  <div className="surface-card-title">定时自动导出任务</div>
                  <div className="surface-card-sub">后台按设定小时间隔静默归档至 exports/auto_exports/</div>
                </div>
                <Clock size={17} style={{ color: 'var(--text-tertiary)' }} />
              </div>

              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'minmax(0, 1.35fr) minmax(0, 0.9fr) minmax(0, 0.8fr) auto',
                  gap: 8,
                }}
              >
                <select
                  className="wx-select"
                  style={{ width: '100%', minWidth: 0 }}
                  value={autoTalker}
                  onChange={(e) => setAutoTalker(e.target.value)}
                >
                  {candidateSessions.slice(0, 120).map((s) => (
                    <option key={s.username} value={s.username}>
                      {s.display_name}
                    </option>
                  ))}
                </select>
                <select
                  className="wx-select"
                  style={{ width: '100%', minWidth: 0 }}
                  value={autoFmt}
                  onChange={(e) => setAutoFmt(e.target.value as typeof autoFmt)}
                >
                  <option value="xlsx">Excel (.xlsx)</option>
                  <option value="html">HTML (.html)</option>
                  <option value="md">Markdown (.md)</option>
                  <option value="json">JSON (.json)</option>
                  <option value="csv">CSV (.csv)</option>
                  <option value="txt">TXT (.txt)</option>
                </select>
                <select
                  className="wx-select"
                  style={{ width: '100%', minWidth: 0 }}
                  value={autoHours}
                  onChange={(e) => setAutoHours(Number(e.target.value))}
                >
                  <option value={6}>每 6 小时</option>
                  <option value={12}>每 12 小时</option>
                  <option value={24}>每 24 小时</option>
                </select>
                <button type="button" className="btn btn-outline" onClick={handleAddAutoTask}>
                  <Plus size={14} />
                  <span>新建</span>
                </button>
              </div>

              <div style={{ flex: 1, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 8 }}>
                {(settings.exportAutomationTasks || []).length === 0 ? (
                  <div style={{ padding: 28, textAlign: 'center', color: 'var(--text-tertiary)', fontSize: 12.5 }}>
                    还没有添加自动导出计划
                  </div>
                ) : (
                  (settings.exportAutomationTasks || []).map((t) => (
                    <div
                      key={t.id}
                      style={{
                        padding: '10px 12px',
                        borderRadius: 9,
                        background: 'var(--bg-subtle)',
                        border: '1px solid var(--border-subtle)',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 10,
                      }}
                    >
                      <div>
                        <div style={{ fontWeight: 600, fontSize: 13 }}>
                          {t.name} ·{' '}
                          <span style={{ color: 'var(--accent)' }}>{t.format.toUpperCase()}</span> · 每{' '}
                          {t.intervalHours}h
                        </div>
                        <div style={{ fontSize: 11.5, color: 'var(--text-tertiary)', marginTop: 2 }}>
                          {t.lastRunAt
                            ? `上次执行：${t.lastRunAt}（${t.lastResult || ''}）`
                            : '等待首次周期触发或手动执行'}
                        </div>
                      </div>
                      <div style={{ display: 'flex', gap: 6 }}>
                        <button
                          type="button"
                          className="btn btn-outline btn-xs"
                          onClick={() => handleRunAutoTask(t.id)}
                        >
                          <Play size={11} />
                          <span>立即执行</span>
                        </button>
                        <button
                          type="button"
                          className="btn btn-danger btn-xs"
                          onClick={() => handleDeleteAutoTask(t.id)}
                        >
                          <Trash2 size={11} />
                        </button>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>

          {/* SQLite 一致性只读快照备份 */}
          <div className="surface-card">
            <div className="surface-card-head">
              <div>
                <div className="surface-card-title" style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
                  <ShieldCheck size={17} style={{ color: 'var(--accent)' }} />
                  <span>SQLite 数据库只读一致性快照备份</span>
                </div>
                <div className="surface-card-sub">
                  采用 SQLite Online Backup 只读协议对 decrypted/*.db 生成带 SHA-256 校验清单的 ZIP 归档，零源库写入
                </div>
              </div>

              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={creatingBackup}
                onClick={handleCreateBackup}
              >
                <Database size={14} />
                <span>{creatingBackup ? '正在打包一致性快照...' : '创建新数据库快照'}</span>
              </button>
            </div>

            <div className="modern-table-wrap">
              <table className="modern-table">
                <thead>
                  <tr>
                    <th>快照名称</th>
                    <th>归档文件名</th>
                    <th>库 / 表 / 总行数</th>
                    <th>压缩体积</th>
                    <th>SHA-256 校验摘要</th>
                    <th>创建时间</th>
                  </tr>
                </thead>
                <tbody>
                  {backups.length === 0 ? (
                    <tr>
                      <td colSpan={6} style={{ textAlign: 'center', color: 'var(--text-tertiary)', padding: 24 }}>
                        尚无快照备份记录，点击右上角「创建新数据库快照」即可生成
                      </td>
                    </tr>
                  ) : (
                    backups.map((b, idx) => (
                      <tr key={idx}>
                        <td style={{ fontWeight: 600 }}>{b.backup_name}</td>
                        <td style={{ fontFamily: 'var(--font-mono)', fontSize: 12 }}>{b.file_name}</td>
                        <td className="tabular-nums">
                          {b.db_count} 库 / {b.table_count} 表 / {(b.row_count || 0).toLocaleString()} 行
                        </td>
                        <td className="tabular-nums">{formatBytes(b.size_bytes)}</td>
                        <td style={{ fontFamily: 'var(--font-mono)', fontSize: 11.5, color: 'var(--text-tertiary)' }}>
                          {(b.sha256 || '').slice(0, 16)}...
                        </td>
                        <td className="tabular-nums" style={{ color: 'var(--text-tertiary)' }}>
                          {b.created_time}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>

          {/* 最近导出的文件 */}
          <div className="surface-card">
            <div className="surface-card-head">
              <span className="surface-card-title">最近导出的文件 (exports/)</span>
            </div>
            {recentExports.length === 0 ? (
              <div style={{ color: 'var(--text-tertiary)', fontSize: 12.5 }}>暂无已导出文件</div>
            ) : (
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                {recentExports.slice(0, 24).map((f) => (
                  <span
                    key={f.name}
                    style={{
                      padding: '5px 11px',
                      borderRadius: 99,
                      background: 'var(--bg-subtle)',
                      border: '1px solid var(--border-default)',
                      fontSize: 12,
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 6,
                    }}
                  >
                    <span>{f.name}</span>
                    <span className="tabular-nums" style={{ color: 'var(--text-tertiary)', fontSize: 11 }}>
                      {formatBytes(f.size_bytes)}
                    </span>
                  </span>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
