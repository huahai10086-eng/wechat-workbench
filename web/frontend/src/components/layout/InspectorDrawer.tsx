import React, { useCallback, useEffect, useState } from 'react';
import { Bookmark, Copy, FilePlus2, RefreshCw, Search, X } from 'lucide-react';
import { apiGet, apiPost } from '../../api/client';
import { useWorkbench } from '../../context/WorkbenchContext';
import { copyToClipboard } from '../../utils/format';
import { ConfirmDialog } from '../ui/ConfirmDialog';
import { SegmentedTabs } from '../ui/SegmentedTabs';
import { EmptyState } from '../ui/StateViews';

interface CrmDossier {
  stats?: {
    total_messages?: number;
    sent_by_me?: number;
    received_from_client?: number;
  };
  commitments?: { sender?: string; text?: string; time?: string }[];
  financials?: { sender?: string; text?: string; time?: string }[];
}

interface IntelReport {
  effective_count?: number;
  effective_message_count?: number;
  opportunities?: { sender?: string; text?: string; time?: string }[];
  tech_trends?: { sender?: string; text?: string; time?: string }[];
}

interface FavoriteItem {
  type_name?: string;
  title?: string;
  desc?: string;
  time?: string;
}

function getLocalCustomList(
  prefix: string,
  talker: string | null,
): { sender: string; text: string; time: string }[] {
  if (!talker) return [];
  try {
    return JSON.parse(localStorage.getItem(`${prefix}_${talker}`) || '[]');
  } catch {
    return [];
  }
}

export const InspectorDrawer: React.FC = () => {
  const {
    selectedTalker,
    selectedDisplayName,
    accountVersion,
    drawerTab,
    setDrawerTab,
    setDrawerOpen,
    showToast,
  } = useWorkbench();

  const [crmLoading, setCrmLoading] = useState(false);
  const [crmData, setCrmData] = useState<CrmDossier | null>(null);

  const [intelLoading, setIntelLoading] = useState(false);
  const [intelData, setIntelData] = useState<IntelReport | null>(null);

  const [kbLoading, setKbLoading] = useState(false);
  const [kbItems, setKbItems] = useState<FavoriteItem[]>([]);
  const [kbQuery, setKbQuery] = useState('');

  const [confirmSaveKind, setConfirmSaveKind] = useState<'crm' | 'intel' | null>(null);
  const [customRefreshTick, setCustomRefreshTick] = useState(0);

  // Listen for custom commitment/financial additions from chat bubbles
  useEffect(() => {
    const handler = () => setCustomRefreshTick((x) => x + 1);
    window.addEventListener('wx-custom-dossier-updated', handler);
    return () => window.removeEventListener('wx-custom-dossier-updated', handler);
  }, []);

  const loadCrm = useCallback(async () => {
    if (!selectedTalker) return;
    setCrmLoading(true);
    try {
      const res = await apiGet<{ status: string; dossier: CrmDossier }>(
        `/api/crm?talker=${encodeURIComponent(selectedTalker)}`,
      );
      if (res.status === 'ok') {
        setCrmData(res.dossier);
      }
    } catch {
      setCrmData(null);
    } finally {
      setCrmLoading(false);
    }
  }, [selectedTalker]);

  const loadIntel = useCallback(async () => {
    if (!selectedTalker) return;
    setIntelLoading(true);
    try {
      const res = await apiGet<{ status: string; report: IntelReport }>(
        `/api/intel?talker=${encodeURIComponent(selectedTalker)}&limit=500`,
      );
      if (res.status === 'ok') {
        setIntelData(res.report);
      }
    } catch {
      setIntelData(null);
    } finally {
      setIntelLoading(false);
    }
  }, [selectedTalker]);

  const loadFavorites = useCallback(async () => {
    setKbLoading(true);
    try {
      const res = await apiGet<{ status: string; items: FavoriteItem[] }>('/api/knowledge');
      if (res.status === 'ok') {
        setKbItems(res.items || []);
      }
    } catch {
      setKbItems([]);
    } finally {
      setKbLoading(false);
    }
  }, []);

  useEffect(() => {
    if (accountVersion > 0) {
      setKbItems([]);
      setCrmData(null);
      setIntelData(null);
    }
  }, [accountVersion]);

  useEffect(() => {
    if (drawerTab === 'crm' && selectedTalker && !selectedTalker.endsWith('@chatroom')) {
      loadCrm();
    } else if (drawerTab === 'intel' && selectedTalker?.endsWith('@chatroom')) {
      loadIntel();
    } else if (drawerTab === 'knowledge') {
      loadFavorites();
    }
  }, [drawerTab, selectedTalker, accountVersion, loadCrm, loadIntel, loadFavorites]);

  const customCommits = getLocalCustomList('custom_commitments', selectedTalker);
  const customFins = getLocalCustomList('custom_financials', selectedTalker);
  void customRefreshTick;

  const allCommits = [...customCommits, ...(crmData?.commitments || [])];
  const allFins = [...customFins, ...(crmData?.financials || [])];

  const handleSaveToKb = async () => {
    if (!confirmSaveKind || !selectedTalker) return;
    let title = '';
    let content = '';
    if (confirmSaveKind === 'crm' && crmData) {
      title = `${selectedDisplayName}-客户CRM沟通档案`;
      const lines = allCommits.map((c) => `- [${c.sender || ''}] ${c.text || ''} (${c.time || ''})`);
      content = `# ${title}\n\n- 总消息数: ${crmData.stats?.total_messages || 0}\n\n## 双方履约约定\n${lines.join('\n') || '暂无'}\n`;
    } else if (confirmSaveKind === 'intel' && intelData) {
      title = `${selectedDisplayName}-社群商业情报简报`;
      const eff = intelData.effective_count ?? intelData.effective_message_count ?? 0;
      const lines = (intelData.opportunities || []).map((o) => `- [${o.sender || ''}] ${o.text || ''}`);
      content = `# ${title}\n\n- 有效讨论: ${eff} 条\n\n## 合作诉求\n${lines.join('\n') || '暂无'}\n`;
    } else {
      return;
    }

    try {
      const res = await apiPost<{ status: string; message?: string }>('/api/save_to_kb', {
        title,
        content,
        type: confirmSaveKind,
      });
      showToast(res.message || '已另存为知识库 Markdown 草稿');
    } catch (err) {
      showToast(err instanceof Error ? err.message : '保存知识库草稿失败');
    }
  };

  const filteredKb = kbQuery.trim()
    ? kbItems.filter(
        (it) =>
          (it.title || '').toLowerCase().includes(kbQuery.toLowerCase()) ||
          (it.desc || '').toLowerCase().includes(kbQuery.toLowerCase()),
      )
    : kbItems;

  return (
    <aside className="inspector-pane" aria-label="右侧客户档案与商机抽屉" data-testid="inspector-drawer">
      <div className="inspector-header">
        <SegmentedTabs
          id="inspector"
          value={drawerTab}
          onChange={setDrawerTab}
          options={[
            { value: 'crm', label: '客户档案' },
            { value: 'intel', label: '社群商机' },
            { value: 'knowledge', label: '收藏夹' },
          ]}
        />
        <button
          type="button"
          className="icon-btn"
          onClick={() => setDrawerOpen(false)}
          title="收起右侧面板"
          aria-label="收起右侧面板"
        >
          <X size={16} />
        </button>
      </div>

      <div className="inspector-scroll">
        {drawerTab === 'crm' ? (
          !selectedTalker || selectedTalker.endsWith('@chatroom') ? (
            <EmptyState
              title="请选择一位单聊联系人"
              description="选中私聊好友后，自动汇总双方往来统计、承诺约定节点与报价款项记录。"
            />
          ) : crmLoading ? (
            <div style={{ padding: 24, textAlign: 'center', color: 'var(--text-tertiary)' }}>
              正在提取客户沟通档案...
            </div>
          ) : (
            <>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span style={{ fontSize: 12, color: 'var(--text-secondary)', fontWeight: 600 }}>
                  {selectedDisplayName}
                </span>
                <div style={{ display: 'flex', gap: 4 }}>
                  <button
                    type="button"
                    className="btn btn-ghost btn-xs"
                    onClick={async () => {
                      const md = `# ${selectedDisplayName} 沟通档案\n- 总消息: ${crmData?.stats?.total_messages || 0}\n${allCommits
                        .slice(0, 10)
                        .map((c) => `- [${c.sender}] ${c.text}`)
                        .join('\n')}`;
                      await copyToClipboard(md);
                      showToast('已复制客户档案简报');
                    }}
                  >
                    <Copy size={12} />
                    <span>复制</span>
                  </button>
                  <button type="button" className="btn btn-ghost btn-xs" onClick={loadCrm}>
                    <RefreshCw size={12} />
                    <span>刷新</span>
                  </button>
                  {crmData ? (
                    <button
                      type="button"
                      className="btn btn-outline btn-xs"
                      onClick={() => setConfirmSaveKind('crm')}
                    >
                      <FilePlus2 size={12} />
                      <span>存知识库</span>
                    </button>
                  ) : null}
                </div>
              </div>

              <div className="bento-card">
                <div className="bento-head">
                  <span className="bento-title">沟通体量</span>
                </div>
                <div className="bento-stat-grid">
                  <div className="bento-stat-cell">
                    <div className="bento-stat-num">{crmData?.stats?.total_messages || 0}</div>
                    <div className="bento-stat-lbl">总消息</div>
                  </div>
                  <div className="bento-stat-cell">
                    <div className="bento-stat-num">{crmData?.stats?.sent_by_me || 0}</div>
                    <div className="bento-stat-lbl">我方发出</div>
                  </div>
                  <div className="bento-stat-cell">
                    <div className="bento-stat-num">{crmData?.stats?.received_from_client || 0}</div>
                    <div className="bento-stat-lbl">对方发来</div>
                  </div>
                </div>
              </div>

              <div className="bento-card">
                <div className="bento-head">
                  <span className="bento-title">双方履约约定</span>
                  <span className="tabular-nums" style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>
                    {allCommits.length} 项
                  </span>
                </div>
                {allCommits.length === 0 ? (
                  <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                    暂无约定记录（可在聊天气泡悬停点「记约定」手动收录）
                  </div>
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                    {allCommits.slice(0, 14).map((c, idx) => (
                      <div
                        key={idx}
                        style={{
                          padding: '8px 10px',
                          borderRadius: 7,
                          background: 'var(--bg-subtle)',
                          fontSize: 12,
                        }}
                      >
                        <div
                          style={{
                            display: 'flex',
                            justifyContent: 'space-between',
                            fontSize: 11,
                            color: 'var(--text-tertiary)',
                            marginBottom: 3,
                          }}
                        >
                          <span>{c.sender || '记录'}</span>
                          <span className="tabular-nums">{(c.time || '').slice(0, 10)}</span>
                        </div>
                        <div style={{ lineHeight: 1.5 }}>{c.text}</div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="bento-card">
                <div className="bento-head">
                  <span className="bento-title">报价与款项节点</span>
                  <span className="tabular-nums" style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>
                    {allFins.length} 项
                  </span>
                </div>
                {allFins.length === 0 ? (
                  <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>暂无报价与款项记录</div>
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                    {allFins.slice(0, 12).map((f, idx) => (
                      <div
                        key={idx}
                        style={{
                          padding: '8px 10px',
                          borderRadius: 7,
                          background: 'var(--bg-subtle)',
                          fontSize: 12,
                        }}
                      >
                        <div
                          style={{
                            display: 'flex',
                            justifyContent: 'space-between',
                            fontSize: 11,
                            color: 'var(--text-tertiary)',
                            marginBottom: 3,
                          }}
                        >
                          <span>{f.sender || '款项'}</span>
                          <span className="tabular-nums">{(f.time || '').slice(0, 10)}</span>
                        </div>
                        <div style={{ lineHeight: 1.5 }}>{f.text}</div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </>
          )
        ) : null}

        {drawerTab === 'intel' ? (
          !selectedTalker || !selectedTalker.endsWith('@chatroom') ? (
            <EmptyState
              title="请选择一个微信群聊"
              description="选中群聊后自动过滤表情刷屏噪音，提取群内合作采购诉求与技术讨论线索。"
            />
          ) : intelLoading ? (
            <div style={{ padding: 24, textAlign: 'center', color: 'var(--text-tertiary)' }}>
              正在提炼社群商机情报...
            </div>
          ) : (
            <>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)' }}>
                  {selectedDisplayName}
                </span>
                <div style={{ display: 'flex', gap: 4 }}>
                  <button type="button" className="btn btn-ghost btn-xs" onClick={loadIntel}>
                    <RefreshCw size={12} />
                    <span>刷新</span>
                  </button>
                  {intelData ? (
                    <button
                      type="button"
                      className="btn btn-outline btn-xs"
                      onClick={() => setConfirmSaveKind('intel')}
                    >
                      <FilePlus2 size={12} />
                      <span>存知识库</span>
                    </button>
                  ) : null}
                </div>
              </div>

              <div className="bento-card">
                <div className="bento-head">
                  <span className="bento-title">有效讨论漏斗</span>
                  <span
                    className="tabular-nums"
                    style={{ fontWeight: 700, color: 'var(--accent)', fontSize: 13 }}
                  >
                    {intelData?.effective_count ?? intelData?.effective_message_count ?? 0} 条有效发言
                  </span>
                </div>
                <div style={{ fontSize: 11.5, color: 'var(--text-tertiary)' }}>
                  已自动剔除短表情与寒暄刷屏消息
                </div>
              </div>

              <div className="bento-card">
                <div className="bento-head">
                  <span className="bento-title">合作与需求线索</span>
                  <span className="tabular-nums" style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>
                    {(intelData?.opportunities || []).length}
                  </span>
                </div>
                {(intelData?.opportunities || []).length === 0 ? (
                  <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>近期暂无明显合作求购线索</div>
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                    {(intelData?.opportunities || []).slice(0, 10).map((o, idx) => (
                      <div
                        key={idx}
                        style={{ padding: '8px 10px', borderRadius: 7, background: 'var(--bg-subtle)', fontSize: 12 }}
                      >
                        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: 'var(--accent)', marginBottom: 3 }}>
                          <span style={{ fontWeight: 600 }}>{o.sender}</span>
                          <span style={{ color: 'var(--text-tertiary)' }}>{(o.time || '').slice(5, 16)}</span>
                        </div>
                        <div>{o.text}</div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="bento-card">
                <div className="bento-head">
                  <span className="bento-title">行业与技术风向</span>
                </div>
                {(intelData?.tech_trends || []).length === 0 ? (
                  <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>暂无趋势讨论</div>
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                    {(intelData?.tech_trends || []).slice(0, 8).map((t, idx) => (
                      <div
                        key={idx}
                        style={{ padding: '8px 10px', borderRadius: 7, background: 'var(--bg-subtle)', fontSize: 12 }}
                      >
                        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: 'var(--text-tertiary)', marginBottom: 3 }}>
                          <span style={{ fontWeight: 600, color: 'var(--text-secondary)' }}>{t.sender}</span>
                          <span>{(t.time || '').slice(5, 16)}</span>
                        </div>
                        <div>{t.text}</div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </>
          )
        ) : null}

        {drawerTab === 'knowledge' ? (
          <>
            <div className="search-box-wrap" style={{ flex: 'none' }}>
              <span className="search-box-icon">
                <Search size={13} />
              </span>
              <input
                type="text"
                className="search-box-input"
                placeholder="搜索微信收藏夹笔记与链接..."
                value={kbQuery}
                onChange={(e) => setKbQuery(e.target.value)}
              />
            </div>

            {kbLoading ? (
              <div style={{ padding: 24, textAlign: 'center', color: 'var(--text-tertiary)' }}>
                正在读取本地收藏夹...
              </div>
            ) : filteredKb.length === 0 ? (
              <EmptyState
                icon={<Bookmark size={22} />}
                title="暂无匹配收藏"
                description="未在本地 favorites.db 中找到对应收藏条目。"
              />
            ) : (
              filteredKb.slice(0, 60).map((it, idx) => (
                <div key={idx} className="bento-card">
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: 'var(--text-tertiary)', marginBottom: 4 }}>
                    <span style={{ color: 'var(--accent)', fontWeight: 600 }}>{it.type_name || '收藏'}</span>
                    <span className="tabular-nums">{it.time || ''}</span>
                  </div>
                  <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 4 }}>
                    {it.title || '未命名收藏'}
                  </div>
                  {it.desc ? (
                    <div style={{ fontSize: 12, color: 'var(--text-secondary)', lineHeight: 1.5 }}>
                      {it.desc}
                    </div>
                  ) : null}
                </div>
              ))
            )}
          </>
        ) : null}
      </div>

      <ConfirmDialog
        open={Boolean(confirmSaveKind)}
        onOpenChange={(o) => !o && setConfirmSaveKind(null)}
        title="另存为长期知识库草稿"
        description="将在知识库输出目录创建一份新的 Markdown 草稿文件（自动防重名，绝不覆盖已有文件）。是否确认保存？"
        confirmLabel="确认保存草稿"
        onConfirm={handleSaveToKb}
      />
    </aside>
  );
};
