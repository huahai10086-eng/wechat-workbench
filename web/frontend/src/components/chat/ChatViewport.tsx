import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import * as Popover from '@radix-ui/react-popover';
import {
  BarChart2,
  ChevronDown,
  ChevronUp,
  Command as CommandIcon,
  Download,
  ExternalLink,
  Image as ImageIcon,
  MessageSquare,
  Mic,
  PanelRight,
  Pause,
  Play,
  Search,
  SlidersHorizontal,
  Smile,
  Sparkles,
  Wand2,
  X,
} from 'lucide-react';
import { Virtuoso, VirtuosoHandle } from 'react-virtuoso';
import { apiGet, apiPost } from '../../api/client';
import { useWorkbench } from '../../context/WorkbenchContext';
import type {
  ChatMessage,
  LightboxImageItem,
  MessageSearchHit,
  MessagesResponse,
  SingleChatStats,
} from '../../types/api';
import {
  copyToClipboard,
  formatBytes,
  getFileBadgeStyle,
  parseLegacyRichContent,
} from '../../utils/format';
import { renderWeChatRichText } from '../../utils/wechatEmojis';
import { Avatar } from '../ui/Avatar';
import { EChartBox } from '../ui/EChartBox';
import { ChatSkeletonList, EmptyState, ErrorState } from '../ui/StateViews';
import { JumpToDatePopover } from './JumpToDatePopover';

type MsgFilterType = 'all' | 'text' | 'image' | 'voice' | 'video' | 'file';
type ChatDimType = 'all' | 'other' | 'self' | 'commit' | 'fin' | 'recalled' | 'star';

interface RenderRow {
  rowKey: string;
  showDateDivider: string | null;
  msg: ChatMessage;
}

const BASE_FIRST_INDEX = 1_000_000;
const IS_JSDOM_ENV =
  typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent || '');
const WAVE_BARS = [6, 12, 16, 9, 15, 18, 12, 8, 14, 7, 13, 9];

const EmoticonBubble: React.FC<{
  msg: ChatMessage;
  onPreview: (url: string) => void;
}> = ({ msg, onPreview }) => {
  const url = msg.emoji_info?.url || '';
  const caption = msg.emoji_info?.caption || '';
  const [loadFailed, setLoadFailed] = useState(false);

  useEffect(() => {
    setLoadFailed(false);
  }, [url]);

  if (url && !loadFailed) {
    const w = msg.emoji_info?.width || 0;
    const h = msg.emoji_info?.height || 0;
    let sizeStyle: React.CSSProperties | undefined;
    if (w > 0 && h > 0) {
      const scale = Math.min(132 / w, 132 / h, 1);
      sizeStyle = {
        width: Math.max(56, Math.round(w * scale)),
        height: Math.max(56, Math.round(h * scale)),
      };
    }
    return (
      <img
        src={url}
        alt={caption ? `[表情：${caption}]` : '[表情]'}
        title={caption || '表情'}
        className="chat-emoticon-img"
        style={sizeStyle}
        loading="lazy"
        onError={() => setLoadFailed(true)}
        onClick={() => onPreview(url)}
      />
    );
  }

  return (
    <div className="chat-emoticon-fallback" title={caption ? `表情：${caption}` : '表情'}>
      <Smile size={22} strokeWidth={1.65} />
      <span>{caption ? `[表情 · ${caption}]` : '[表情]'}</span>
    </div>
  );
};

export const ChatViewport: React.FC = () => {
  const {
    selectedTalker,
    selectedDisplayName,
    targetChatDate,
    highlightLocalId,
    clearHighlightLocalId,
    selectSession,
    syncTick,
    accountVersion,
    settings,
    effectiveTheme,
    setCurrentView,
    drawerOpen,
    setDrawerOpen,
    setDrawerTab,
    openAgentWithScope,
    openLightbox,
    openVideoModal,
    setContactMomentsTarget,
    setCommandOpen,
    refreshStatus,
    showToast,
  } = useWorkbench();

  const virtuosoRef = useRef<VirtuosoHandle | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const [messages, setMessages] = useState<ChatMessage[]>([]);
  // 记录当前会话，防止切换会话后旧会话的静默刷新结果迟到并混入新会话
  const activeTalkerRef = useRef(selectedTalker);
  activeTalkerRef.current = selectedTalker;
  const [displayName, setDisplayName] = useState('');
  const [memberCount, setMemberCount] = useState(0);
  const [totalCount, setTotalCount] = useState(0);
  const [loading, setLoading] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [firstItemIndex, setFirstItemIndex] = useState(BASE_FIRST_INDEX);

  const [msgType, setMsgType] = useState<MsgFilterType>('all');
  const [chatDim, setChatDim] = useState<ChatDimType>('all');

  // 会话内搜索
  const [inSearchOpen, setInSearchOpen] = useState(false);
  const [inSearchQuery, setInSearchQuery] = useState('');
  const [inSearchCursor, setInSearchCursor] = useState(0);
  const [deepSearchHits, setDeepSearchHits] = useState<MessageSearchHit[] | null>(null);
  const [deepSearching, setDeepSearching] = useState(false);

  // 高亮与浮动胶囊提示
  const [highlightedLocalId, setHighlightedLocalId] = useState<number | null>(null);
  const [floatingTip, setFloatingTip] = useState<string | null>(null);
  const [starTick, setStarTick] = useState(0);

  // 语音播放与离线转写缓存
  const [playingSvrId, setPlayingSvrId] = useState<string | null>(null);
  const [voiceWavMap, setVoiceWavMap] = useState<Record<string, string>>({});
  const [transcripts, setTranscripts] = useState<Record<string, string>>({});
  const [transcribingId, setTranscribingId] = useState<string | null>(null);

  // 图片墙与单会话统计弹窗
  const [galleryOpen, setGalleryOpen] = useState(false);
  const [galleryImages, setGalleryImages] = useState<LightboxImageItem[]>([]);
  const [galleryLoading, setGalleryLoading] = useState(false);

  const [statsModalOpen, setStatsModalOpen] = useState(false);
  const [statsLoading, setStatsLoading] = useState(false);
  const [singleStats, setSingleStats] = useState<SingleChatStats | null>(null);

  const showFloatingTip = useCallback((tip: string) => {
    setFloatingTip(tip);
    window.setTimeout(() => {
      setFloatingTip((prev) => (prev === tip ? null : prev));
    }, 2400);
  }, []);

  const flashHighlight = useCallback((localId: number) => {
    setHighlightedLocalId(localId);
    window.setTimeout(() => {
      setHighlightedLocalId((prev) => (prev === localId ? null : prev));
    }, 2400);
  }, []);

  // 加载当前会话消息
  const fetchSessionMessages = useCallback(
    async (isSilentRefresh = false) => {
      if (!selectedTalker) return;
      if (!isSilentRefresh) {
        setLoading(true);
        setError(null);
        setFirstItemIndex(BASE_FIRST_INDEX);
        setDeepSearchHits(null);
      }
      try {
        let url = `/api/messages?talker=${encodeURIComponent(selectedTalker)}&limit=500&offset=0`;
        if (targetChatDate) {
          url += `&date=${encodeURIComponent(targetChatDate)}`;
        }
        const data = await apiGet<MessagesResponse>(url);
        if (isSilentRefresh && activeTalkerRef.current !== selectedTalker) return;
        setDisplayName(data.display_name || selectedDisplayName || selectedTalker);
        setMemberCount(Number(data.member_count || 0));
        const latest = data.messages || [];
        setTotalCount(Number(data.total_count || latest.length));
        if (isSilentRefresh) {
          // 后台同步静默刷新：只把最新一页合并到尾部，保留用户已向上加载的更早历史，
          // 避免每次 6 秒同步心跳把上万条已加载记录重置回最近 500 条、视图跳回底部。
          setMessages((prev) => {
            if (prev.length === 0) return latest;
            const keyOf = (m: { local_id: number; server_id: string }) => `${m.local_id}-${m.server_id}`;
            const latestMap = new Map(latest.map((m) => [keyOf(m), m] as const));
            const prevKeys = new Set(prev.map(keyOf));
            const fresh = latest.filter((m) => !prevKeys.has(keyOf(m)));
            // 已加载的消息原位更新（如撤回状态变化），只把真正新到的消息追加到尾部，永不缩短已加载历史
            const merged = prev.map((m) => latestMap.get(keyOf(m)) ?? m);
            return fresh.length ? [...merged, ...fresh] : merged;
          });
        } else {
          setMessages(latest);
        }
      } catch (err) {
        if (!isSilentRefresh) {
          setError(err instanceof Error ? err.message : '读取聊天记录失败');
        }
      } finally {
        if (!isSilentRefresh) setLoading(false);
      }
    },
    [selectedDisplayName, selectedTalker, targetChatDate],
  );

  useEffect(() => {
    if (!selectedTalker) {
      setMessages([]);
      setDisplayName('');
      setTotalCount(0);
      return;
    }
    setMsgType('all');
    setChatDim('all');
    fetchSessionMessages(false);
  }, [selectedTalker, targetChatDate, accountVersion]); // eslint-disable-line react-hooks/exhaustive-deps

  // 后台同步心跳触发静默更新
  useEffect(() => {
    if (syncTick > 0 && selectedTalker && !targetChatDate) {
      fetchSessionMessages(true);
    }
  }, [syncTick, selectedTalker, targetChatDate, fetchSessionMessages]);

  // 加载更早 500 条消息（保持滚动位置不跳动）
  const hasMoreOlder = !targetChatDate && totalCount > messages.length;
  const loadEarlierMessages = async () => {
    if (!selectedTalker || loadingOlder || !hasMoreOlder) return;
    setLoadingOlder(true);
    try {
      const offset = messages.length;
      const data = await apiGet<MessagesResponse>(
        `/api/messages?talker=${encodeURIComponent(selectedTalker)}&limit=500&offset=${offset}`,
      );
      // 加载期间若有新消息入库，offset 会整体后移，按 local_id+server_id 去重避免边界重复
      const existing = new Set(messages.map((m) => `${m.local_id}-${m.server_id}`));
      const older = (data.messages || []).filter((m) => !existing.has(`${m.local_id}-${m.server_id}`));
      if (older.length > 0) {
        setFirstItemIndex((idx) => idx - older.length);
        setMessages((prev) => [...older, ...prev]);
      } else {
        setTotalCount(messages.length);
      }
    } catch (err) {
      showToast(err instanceof Error ? err.message : '加载更早消息失败');
    } finally {
      setLoadingOlder(false);
    }
  };

  // 过滤消息流
  const filteredMessages = useMemo(() => {
    void starTick;
    let list = messages;
    if (msgType === 'text') list = list.filter((m) => m.type === 1);
    else if (msgType === 'image') list = list.filter((m) => m.type === 3);
    else if (msgType === 'voice') list = list.filter((m) => m.type === 34);
    else if (msgType === 'video') list = list.filter((m) => m.type === 43);
    else if (msgType === 'file') list = list.filter((m) => Boolean(m.file_info));

    if (chatDim === 'other') list = list.filter((m) => !m.is_self && !m.is_recalled);
    else if (chatDim === 'self') list = list.filter((m) => Boolean(m.is_self));
    else if (chatDim === 'commit') {
      const re = /安排|介绍|发你|发给|对接|下周|明天|核实|跟进|准备|确认|承诺|尽快|联系|处理/;
      list = list.filter((m) => re.test(m.content || ''));
    } else if (chatDim === 'fin') {
      const re = /\d+(?:\.\d+)?\s*(?:元|块|万|k|\/月|服务费|定金|总计|报价|价格|合同|打款)/i;
      list = list.filter((m) => re.test(m.content || ''));
    } else if (chatDim === 'recalled') {
      list = list.filter((m) => Boolean(m.is_recalled));
    } else if (chatDim === 'star' && selectedTalker) {
      list = list.filter(
        (m) => localStorage.getItem(`star_${selectedTalker}_${m.local_id}`) === 'true',
      );
    }
    return list;
  }, [chatDim, messages, msgType, selectedTalker, starTick]);

  const displayRows = useMemo<RenderRow[]>(() => {
    let lastDate = '';
    return filteredMessages.map((msg) => {
      const dt = (msg.create_time || '').split(' ')[0] || '';
      const showDateDivider = dt && dt !== lastDate ? dt : null;
      if (dt) lastDate = dt;
      return {
        rowKey: `${msg.local_id}-${msg.server_id}`,
        showDateDivider,
        msg,
      };
    });
  }, [filteredMessages]);

  // 当前已加载的所有图片集合（供点击单图时支持左右键连看！）
  const sessionLightboxImages = useMemo<LightboxImageItem[]>(() => {
    return filteredMessages
      .filter((m) => m.type === 3 && m.img_url)
      .map((m) => ({
        url: m.img_url as string,
        sender: m.sender_name,
        time: m.create_time,
      }));
  }, [filteredMessages]);

  // 外部命令面板跳转定位某条 local_id
  useEffect(() => {
    if (!highlightLocalId || displayRows.length === 0) return;
    const idx = displayRows.findIndex((r) => r.msg.local_id === highlightLocalId);
    if (idx >= 0) {
      window.setTimeout(() => {
        virtuosoRef.current?.scrollToIndex({ index: idx, align: 'center', behavior: 'smooth' });
        flashHighlight(highlightLocalId);
        clearHighlightLocalId();
      }, 120);
    }
  }, [clearHighlightLocalId, displayRows, flashHighlight, highlightLocalId]);

  // 会话内匹配索引列表
  const localMatchIndices = useMemo(() => {
    const q = inSearchQuery.trim().toLowerCase();
    if (!q) return [];
    const indices: number[] = [];
    displayRows.forEach((r, idx) => {
      if ((r.msg.content || '').toLowerCase().includes(q)) {
        indices.push(idx);
      }
    });
    return indices;
  }, [displayRows, inSearchQuery]);

  const jumpToSearchMatch = (nextCursor: number) => {
    if (!localMatchIndices.length) return;
    const safe = (nextCursor + localMatchIndices.length) % localMatchIndices.length;
    setInSearchCursor(safe);
    const rowIdx = localMatchIndices[safe];
    const target = displayRows[rowIdx];
    if (target) {
      virtuosoRef.current?.scrollToIndex({ index: rowIdx, align: 'center', behavior: 'smooth' });
      flashHighlight(target.msg.local_id);
    }
  };

  const runDeepHistorySearch = async () => {
    if (!selectedTalker || !inSearchQuery.trim()) return;
    setDeepSearching(true);
    try {
      const res = await apiGet<{ status: string; items: MessageSearchHit[] }>(
        `/api/messages/search?talker=${encodeURIComponent(selectedTalker)}&query=${encodeURIComponent(
          inSearchQuery.trim(),
        )}&limit=60`,
      );
      setDeepSearchHits(res.items || []);
    } catch {
      setDeepSearchHits([]);
    } finally {
      setDeepSearching(false);
    }
  };

  // 点击引用块溯源跳转原消息
  const handleQuoteJump = (svrId?: string, fallbackContent?: string) => {
    let idx = -1;
    if (svrId) {
      idx = displayRows.findIndex((r) => String(r.msg.server_id) === String(svrId));
    }
    if (idx < 0 && fallbackContent) {
      const snippet = fallbackContent.slice(0, 24);
      idx = displayRows.findIndex(
        (r) => !r.msg.quote_info && (r.msg.content || '').includes(snippet),
      );
    }
    if (idx >= 0) {
      virtuosoRef.current?.scrollToIndex({ index: idx, align: 'center', behavior: 'smooth' });
      flashHighlight(displayRows[idx].msg.local_id);
    } else {
      showFloatingTip('引用消息不在当前已加载窗口，或原消息不存在');
    }
  };

  // 播放语音 / Whisper 转写
  const handleVoicePlay = async (m: ChatMessage) => {
    const svrId = String(m.svr_id || m.server_id || '');
    if (!svrId) return;
    if (!audioRef.current) {
      audioRef.current = new Audio();
    }
    const player = audioRef.current;

    if (playingSvrId === svrId && !player.paused) {
      player.pause();
      setPlayingSvrId(null);
      return;
    }

    let wavUrl = voiceWavMap[svrId] || m.wav_url || '';
    if (!wavUrl) {
      setTranscribingId(svrId);
      try {
        const res = await apiGet<{ status: string; wav_url: string; text?: string }>(
          `/api/voice_decode?svr_id=${encodeURIComponent(svrId)}`,
        );
        wavUrl = res.wav_url;
        setVoiceWavMap((prev) => ({ ...prev, [svrId]: wavUrl }));
        if (res.text) {
          setTranscripts((prev) => ({ ...prev, [svrId]: res.text || '' }));
        }
      } catch {
        showToast('本机未找到该条语音缓存或解码失败');
        setTranscribingId(null);
        return;
      } finally {
        setTranscribingId(null);
      }
    }

    player.src = wavUrl;
    setPlayingSvrId(svrId);
    player.onended = () => setPlayingSvrId(null);
    player.play().catch(() => setPlayingSvrId(null));
  };

  const handleVoiceTranscribe = async (m: ChatMessage) => {
    const svrId = String(m.svr_id || m.server_id || '');
    if (!svrId) return;
    setTranscribingId(svrId);
    try {
      const res = await apiGet<{ status: string; wav_url?: string; text?: string }>(
        `/api/voice_decode?svr_id=${encodeURIComponent(svrId)}`,
      );
      if (res.wav_url) {
        setVoiceWavMap((prev) => ({ ...prev, [svrId]: res.wav_url as string }));
      }
      setTranscripts((prev) => ({
        ...prev,
        [svrId]: res.text || '(未识别出清晰语音文字)',
      }));
    } catch (err) {
      showToast(err instanceof Error ? err.message : '离线语音转写失败');
    } finally {
      setTranscribingId(null);
    }
  };

  // AI 总结当前群聊/会话
  const handleAiChatSummary = async () => {
    if (!selectedTalker) return;
    if (!settings.aiEnabled) {
      showToast('AI 功能默认关闭，请先在【设置 → AI 设置】中开启');
      setCurrentView('settings');
      return;
    }
    showToast('正在调用 AI 模型生成总结...');
    try {
      await apiPost('/api/ai/group_summary', {
        talker: selectedTalker,
        hours: settings.aiGroupSummaryIntervalHours || 24,
      });
      await refreshStatus();
      showToast('总结已生成并归档至灵感信箱');
      setCurrentView('inbox');
    } catch (err) {
      showToast(err instanceof Error ? err.message : '生成总结失败');
    }
  };

  const handleDeepParseMsg = async (localId: number) => {
    if (!selectedTalker) return;
    if (!settings.aiEnabled) {
      showToast('AI 功能默认关闭，请先在【设置 → AI 设置】开启后再解析消息');
      return;
    }
    showToast('正在结合上下文深度解析消息意图...');
    try {
      await apiPost('/api/ai/parse_message', {
        talker: selectedTalker,
        local_id: localId,
      });
      await refreshStatus();
      showToast('深度解析完成，已存入灵感信箱');
      setCurrentView('inbox');
    } catch (err) {
      showToast(err instanceof Error ? err.message : '消息解析失败');
    }
  };

  const addCustomDossierItem = (
    prefix: 'custom_commitments' | 'custom_financials',
    msg: ChatMessage,
  ) => {
    if (!selectedTalker || !msg.content) return;
    const key = `${prefix}_${selectedTalker}`;
    let list: unknown[] = [];
    try {
      list = JSON.parse(localStorage.getItem(key) || '[]');
    } catch {
      list = [];
    }
    list.unshift({
      uid: `${prefix}_${Date.now()}`,
      sender: msg.sender_name || '记录',
      text: msg.content,
      time: msg.create_time,
    });
    localStorage.setItem(key, JSON.stringify(list));
    setDrawerTab('crm');
    setDrawerOpen(true);
    window.dispatchEvent(new CustomEvent('wx-custom-dossier-updated'));
    showToast(prefix === 'custom_commitments' ? '已收录到双方履约约定' : '已收录到报价款项节点');
  };

  const toggleStar = (localId: number) => {
    if (!selectedTalker) return;
    const key = `star_${selectedTalker}_${localId}`;
    if (localStorage.getItem(key) === 'true') {
      localStorage.removeItem(key);
    } else {
      localStorage.setItem(key, 'true');
    }
    setStarTick((x) => x + 1);
  };

  const handleExportCurrent = async (fmt: string) => {
    if (!selectedTalker) return;
    showToast(`正在导出当前会话为 ${fmt.toUpperCase()}...`);
    try {
      const res = await apiPost<{ status: string; file_name: string }>('/api/export', {
        talker: selectedTalker,
        format: fmt,
        limit: 2000,
      });
      showToast(`已导出至 exports/${res.file_name}`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : '导出失败');
    }
  };

  const openChatGallery = async () => {
    if (!selectedTalker) return;
    setGalleryOpen(true);
    setGalleryLoading(true);
    try {
      const res = await apiGet<{
        status: string;
        images: { img_url: string; sender_name: string; create_time: string }[];
      }>(`/api/chat_images?talker=${encodeURIComponent(selectedTalker)}`);
      setGalleryImages(
        (res.images || []).map((it) => ({
          url: it.img_url,
          sender: it.sender_name,
          time: it.create_time,
        })),
      );
    } catch {
      setGalleryImages([]);
    } finally {
      setGalleryLoading(false);
    }
  };

  const openSessionStats = async () => {
    if (!selectedTalker) return;
    setStatsModalOpen(true);
    setStatsLoading(true);
    try {
      const res = await apiGet<SingleChatStats>(
        `/api/stats?talker=${encodeURIComponent(selectedTalker)}&limit=5000`,
      );
      setSingleStats(res);
    } catch {
      setSingleStats(null);
    } finally {
      setStatsLoading(false);
    }
  };

  // 若尚未选中会话，展示温润高级欢迎页
  if (!selectedTalker) {
    return (
      <main className="chat-stage" data-testid="chat-viewport">
        <div className="empty-state-box">
          <div
            style={{
              width: 64,
              height: 64,
              borderRadius: 20,
              background: 'var(--accent-soft)',
              color: 'var(--accent)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              marginBottom: 6,
            }}
          >
            <MessageSquare size={30} strokeWidth={1.65} />
          </div>
          <h2 style={{ fontSize: 18, fontWeight: 650, color: 'var(--text-primary)' }}>
            每一条消息背后，都藏着一段真实的往来
          </h2>
          <p className="empty-state-desc">
            在左侧选择联系人或群聊浏览历史记录，或按下快捷键随时搜索对话。只读取你自己电脑上的聊天记录，不会修改、上传或删除任何数据。
          </p>
          <button
            type="button"
            className="btn btn-outline btn-sm"
            style={{ marginTop: 8 }}
            onClick={() => setCommandOpen(true)}
          >
            <CommandIcon size={13} />
            <span>唤起全局命令面板 (⌘K)</span>
          </button>
        </div>
      </main>
    );
  }

  const isChatroom = selectedTalker.endsWith('@chatroom');
  const subtitle = targetChatDate
    ? `按日期定位：${targetChatDate} · 当日共 ${messages.length} 条记录`
    : totalCount > messages.length
      ? `显示最近 ${messages.length.toLocaleString()} 条 / 共 ${totalCount.toLocaleString()} 条消息`
      : `共 ${messages.length.toLocaleString()} 条消息`;

  return (
    <main className="chat-stage" data-testid="chat-viewport">
      {/* 顶部单行克制工具栏 */}
      <header className="chat-topbar">
        <div className="chat-topbar-title-wrap">
          <div className="chat-topbar-title">
            <span
              style={{
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
                cursor: !isChatroom && !selectedTalker.startsWith('gh_') ? 'pointer' : 'default',
              }}
              onClick={() => {
                if (!isChatroom && !selectedTalker.startsWith('gh_')) {
                  setContactMomentsTarget({
                    username: selectedTalker,
                    displayName: displayName || selectedDisplayName,
                  });
                }
              }}
              title={!isChatroom ? '点击查看该好友朋友圈动态' : undefined}
            >
              {displayName || selectedDisplayName}
            </span>
            {isChatroom && memberCount > 0 ? (
              <span className="chat-member-count">({memberCount})</span>
            ) : null}
          </div>
          <div className="chat-topbar-sub">{subtitle}</div>
        </div>

        <div className="chat-topbar-actions">
          <Popover.Root>
            <Popover.Trigger asChild>
              <button
                type="button"
                className={`btn btn-xs ${msgType !== 'all' || chatDim !== 'all' ? 'btn-primary' : 'btn-outline'}`}
                style={{ height: 29, padding: '0 9px' }}
                title="按消息类型与商业维度筛选当前会话"
                aria-label="筛选消息类型与视角"
              >
                <SlidersHorizontal size={13} />
                <span>
                  {msgType === 'all' && chatDim === 'all'
                    ? '筛选'
                    : '已筛选'}
                </span>
              </button>
            </Popover.Trigger>
            <Popover.Portal>
              <Popover.Content
                sideOffset={8}
                align="end"
                className="popover-surface"
                style={{ width: 268, display: 'flex', flexDirection: 'column', gap: 12 }}
              >
                <div>
                  <div style={{ fontSize: 11.5, fontWeight: 600, color: 'var(--text-secondary)', marginBottom: 6 }}>
                    消息类型
                  </div>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 5 }}>
                    {(
                      [
                        ['all', '全部'],
                        ['text', '文字'],
                        ['image', '图片'],
                        ['voice', '语音'],
                        ['video', '视频'],
                        ['file', '文件'],
                      ] as [MsgFilterType, string][]
                    ).map(([k, lbl]) => (
                      <button
                        key={k}
                        type="button"
                        className={`btn btn-xs ${msgType === k ? 'btn-primary' : 'btn-outline'}`}
                        onClick={() => setMsgType(k)}
                      >
                        {lbl}
                      </button>
                    ))}
                  </div>
                </div>

                <div>
                  <div style={{ fontSize: 11.5, fontWeight: 600, color: 'var(--text-secondary)', marginBottom: 6 }}>
                    商业维度与视角
                  </div>
                  <select
                    className="wx-select"
                    style={{ width: '100%' }}
                    value={chatDim}
                    onChange={(e) => setChatDim(e.target.value as ChatDimType)}
                    aria-label="对话商业视角过滤"
                  >
                    <option value="all">全部消息</option>
                    <option value="other">仅看对方发言</option>
                    <option value="self">仅看我方发言</option>
                    <option value="commit">承诺与排期约定</option>
                    <option value="fin">报价与合同款项</option>
                    <option value="recalled">防撤回记录</option>
                    <option value="star">已星标消息</option>
                  </select>
                </div>

                {msgType !== 'all' || chatDim !== 'all' ? (
                  <button
                    type="button"
                    className="btn btn-ghost btn-xs"
                    onClick={() => {
                      setMsgType('all');
                      setChatDim('all');
                    }}
                  >
                    重置全部筛选
                  </button>
                ) : null}
              </Popover.Content>
            </Popover.Portal>
          </Popover.Root>

          <button
            type="button"
            className={`icon-btn ${inSearchOpen ? 'active' : ''}`}
            onClick={() => {
              setInSearchOpen((o) => !o);
              setDeepSearchHits(null);
            }}
            title="搜索当前会话消息"
            aria-label="搜索当前会话消息"
          >
            <Search size={16} />
          </button>

          <JumpToDatePopover
            talker={selectedTalker}
            activeDate={targetChatDate}
            onSelectDate={(dt) =>
              selectSession(selectedTalker, displayName || selectedDisplayName, {
                targetDate: dt,
              })
            }
          />

          <button
            type="button"
            className="icon-btn"
            onClick={() => openAgentWithScope(selectedTalker)}
            title="在 AI 问答中针对该会话提问"
            aria-label="在 AI 问答中提问此会话"
          >
            <Wand2 size={16} />
          </button>

          <button
            type="button"
            className="icon-btn"
            onClick={handleAiChatSummary}
            title="AI 总结本会话并归档灵感信箱"
            aria-label="AI 总结当前会话"
          >
            <Sparkles size={16} />
          </button>

          <button
            type="button"
            className="icon-btn"
            onClick={openChatGallery}
            title="打开本会话图片墙"
            aria-label="打开本会话图片墙"
          >
            <ImageIcon size={16} />
          </button>

          <button
            type="button"
            className="icon-btn"
            onClick={openSessionStats}
            title="本会话统计与词云"
            aria-label="查看本会话统计"
          >
            <BarChart2 size={16} />
          </button>

          <DropdownMenu.Root>
            <DropdownMenu.Trigger asChild>
              <button
                type="button"
                className="icon-btn"
                title="导出当前会话聊天记录"
                aria-label="导出当前会话"
              >
                <Download size={16} />
              </button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content
                sideOffset={6}
                align="end"
                className="popover-surface"
                style={{ padding: 5, minWidth: 164 }}
              >
                {[
                  ['html', '导出 HTML 网页'],
                  ['xlsx', '导出 Excel (.xlsx)'],
                  ['md', '导出 Markdown'],
                  ['csv', '导出 CSV 表格'],
                  ['txt', '导出 TXT 纯文本'],
                  ['json', '导出 JSON 数据'],
                ].map(([fmt, label]) => (
                  <DropdownMenu.Item
                    key={fmt}
                    onSelect={() => handleExportCurrent(fmt)}
                    style={{
                      padding: '7px 10px',
                      borderRadius: 6,
                      fontSize: 12.5,
                      cursor: 'pointer',
                      outline: 'none',
                    }}
                  >
                    {label}
                  </DropdownMenu.Item>
                ))}
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>

          <button
            type="button"
            className={`btn btn-sm ${drawerOpen ? 'btn-primary' : 'btn-outline'}`}
            onClick={() => {
              const next = !drawerOpen;
              if (next) {
                setDrawerTab(isChatroom ? 'intel' : 'crm');
              }
              setDrawerOpen(next);
            }}
            title="展开或收起右侧客户档案与商机面板"
          >
            <PanelRight size={14} />
            <span>档案</span>
          </button>
        </div>
      </header>

      {/* 可收折会话内搜索条 */}
      {inSearchOpen ? (
        <div>
          <div className="chat-insearch-bar">
            <div className="search-box-wrap" style={{ maxWidth: 340 }}>
              <span className="search-box-icon">
                <Search size={13} />
              </span>
              <input
                type="text"
                className="search-box-input"
                placeholder="输入关键词在会话内定位..."
                value={inSearchQuery}
                onChange={(e) => {
                  setInSearchQuery(e.target.value);
                  setInSearchCursor(0);
                  setDeepSearchHits(null);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') jumpToSearchMatch(inSearchCursor + 1);
                }}
                autoFocus
              />
            </div>

            {inSearchQuery.trim() ? (
              <>
                <span className="tabular-nums" style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                  已加载窗口命中 {localMatchIndices.length} 处
                </span>
                <button
                  type="button"
                  className="icon-btn"
                  disabled={!localMatchIndices.length}
                  onClick={() => jumpToSearchMatch(inSearchCursor - 1)}
                  title="上一处"
                >
                  <ChevronUp size={15} />
                </button>
                <button
                  type="button"
                  className="icon-btn"
                  disabled={!localMatchIndices.length}
                  onClick={() => jumpToSearchMatch(inSearchCursor + 1)}
                  title="下一处"
                >
                  <ChevronDown size={15} />
                </button>
                <button
                  type="button"
                  className="btn btn-outline btn-xs"
                  onClick={runDeepHistorySearch}
                  disabled={deepSearching}
                >
                  {deepSearching ? '正在搜全表...' : '搜本会话全部历史'}
                </button>
              </>
            ) : null}

            <button
              type="button"
              className="icon-btn"
              style={{ marginLeft: 'auto' }}
              onClick={() => {
                setInSearchOpen(false);
                setInSearchQuery('');
                setDeepSearchHits(null);
              }}
              aria-label="关闭会话内搜索"
            >
              <X size={15} />
            </button>
          </div>

          {deepSearchHits !== null ? (
            <div
              style={{
                maxHeight: 190,
                overflowY: 'auto',
                padding: '8px 16px',
                background: 'var(--bg-subtle)',
                borderBottom: '1px solid var(--border-default)',
              }}
            >
              {deepSearchHits.length === 0 ? (
                <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
                  全表历史记录中未找到「{inSearchQuery}」
                </div>
              ) : (
                deepSearchHits.map((hit) => (
                  <div
                    key={hit.local_id}
                    onClick={() => {
                      const dt = (hit.create_time || '').split(' ')[0] || null;
                      selectSession(selectedTalker, displayName || selectedDisplayName, {
                        targetDate: dt,
                        highlightLocalId: hit.local_id,
                      });
                      setDeepSearchHits(null);
                    }}
                    style={{
                      padding: '6px 8px',
                      borderRadius: 6,
                      cursor: 'pointer',
                      display: 'flex',
                      justifyContent: 'space-between',
                      gap: 12,
                      fontSize: 12,
                    }}
                  >
                    <span
                      style={{
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {hit.content}
                    </span>
                    <span className="tabular-nums" style={{ color: 'var(--text-tertiary)', flexShrink: 0 }}>
                      {hit.create_time}
                    </span>
                  </div>
                ))
              )}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* 聊天消息虚拟滚动流 */}
      <div className="chat-stream-area">
        {loading ? (
          <ChatSkeletonList />
        ) : error ? (
          <ErrorState message={error} onRetry={() => fetchSessionMessages(false)} />
        ) : displayRows.length === 0 ? (
          <EmptyState
            title="当前筛选条件下暂无消息"
            description={
              targetChatDate
                ? `${targetChatDate} 当天没有符合筛选条件的消息记录。`
                : '可以切换上方消息类型或视角筛选查看全部记录。'
            }
            action={
              targetChatDate || msgType !== 'all' || chatDim !== 'all' ? (
                <button
                  type="button"
                  className="btn btn-outline btn-sm"
                  onClick={() => {
                    setMsgType('all');
                    setChatDim('all');
                    if (targetChatDate) {
                      selectSession(selectedTalker, displayName, { targetDate: null });
                    }
                  }}
                >
                  清除筛选返回最新记录
                </button>
              ) : null
            }
          />
        ) : (
          <Virtuoso
            ref={virtuosoRef}
            style={{ height: '100%' }}
            data={displayRows}
            firstItemIndex={firstItemIndex}
            initialTopMostItemIndex={targetChatDate ? 0 : Math.max(0, displayRows.length - 1)}
            initialItemCount={IS_JSDOM_ENV ? Math.min(displayRows.length, 28) : undefined}
            skipAnimationFrameInResizeObserver
            computeItemKey={(_, row) => row.rowKey}
            components={{
              Header: () => (
                <div style={{ padding: '12px 22px 4px', textAlign: 'center' }}>
                  {targetChatDate ? (
                    <button
                      type="button"
                      className="btn btn-outline btn-xs"
                      onClick={() =>
                        selectSession(selectedTalker, displayName, { targetDate: null })
                      }
                    >
                      当前定位日期 {targetChatDate} · 点击返回最新消息流
                    </button>
                  ) : hasMoreOlder ? (
                    <button
                      type="button"
                      className="btn btn-outline btn-xs"
                      disabled={loadingOlder}
                      onClick={loadEarlierMessages}
                    >
                      {loadingOlder
                        ? '正在读取更早的 500 条消息...'
                        : `加载更早的 500 条消息（剩余 ${(totalCount - messages.length).toLocaleString()} 条）`}
                    </button>
                  ) : (
                    <span style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>
                      已到达本地记录起点
                    </span>
                  )}
                </div>
              ),
            }}
            itemContent={(_, row) => {
              const m = row.msg;
              const isSelf = Boolean(m.is_self);
              const isSystem = m.type === 10000 || m.type === 10002 || Boolean(m.is_recalled);
              const timeShort = (m.create_time || '').split(' ')[1]?.slice(0, 5) || '';
              const isStarred =
                localStorage.getItem(`star_${selectedTalker}_${m.local_id}`) === 'true';
              const isHighlighted = highlightedLocalId === m.local_id;

              if (isSystem) {
                const srcLabel =
                  m.recall_source === 'snapshot'
                    ? '前置只读快照还原'
                    : '引用回复残留还原';
                return (
                  <div className="msg-row-outer">
                    {row.showDateDivider ? (
                      <div className="msg-date-pill-row">
                        <span className="msg-date-pill">{row.showDateDivider}</span>
                      </div>
                    ) : null}
                    <div className="msg-system-row">
                      <span className="msg-system-pill">{m.content || '系统通知'}</span>
                      {m.is_recalled ? (
                        m.recalled_original ? (
                          <div className="recall-card">
                            <span className="recall-badge">只读防撤回 · {srcLabel}</span>
                            <span>{renderWeChatRichText(m.recalled_original)}</span>
                          </div>
                        ) : (
                          <span className="recall-overwritten-note">
                            该消息已被微信客户端原地覆写，源数据库中无残留原文
                          </span>
                        )
                      ) : null}
                    </div>
                  </div>
                );
              }

              // 判断富媒体卡片渲染
              const isEmoticon = (m.type & 0xffffffff) === 47 || Boolean(m.emoji_info);
              const isMediaCard =
                (m.type === 3 && Boolean(m.img_url)) ||
                Boolean(m.video_info) ||
                Boolean(m.file_info) ||
                Boolean(m.card_info) ||
                Boolean(m.link_info);

              const renderBubbleInner = () => {
                // 1. 图片消息
                if (m.type === 3) {
                  if (!m.img_url) {
                    return <span style={{ color: 'var(--text-tertiary)' }}>[本机未缓存该图片]</span>;
                  }
                  const imgIdx = sessionLightboxImages.findIndex((it) => it.url === m.img_url);
                  return (
                    <img
                      src={m.img_url}
                      alt="聊天图片"
                      className="chat-img-thumb"
                      loading="lazy"
                      onClick={() =>
                        openLightbox(
                          sessionLightboxImages.length
                            ? sessionLightboxImages
                            : [{ url: m.img_url as string, sender: m.sender_name, time: m.create_time }],
                          Math.max(0, imgIdx),
                        )
                      }
                    />
                  );
                }

                // 1b. 自定义表情包 / GIF 动图
                if (isEmoticon) {
                  return (
                    <EmoticonBubble
                      msg={m}
                      onPreview={(emoUrl) =>
                        openLightbox(
                          [{ url: emoUrl, sender: m.sender_name, time: m.create_time }],
                          0,
                        )
                      }
                    />
                  );
                }

                // 2. 视频消息
                if (m.type === 43 && m.video_info) {
                  const vi = m.video_info;
                  return (
                    <div
                      className="chat-video-card"
                      onClick={() => {
                        if (vi.has_video && vi.video_url) {
                          openVideoModal(
                            vi.video_url,
                            `${displayName} · 视频消息`,
                            `${m.sender_name} · ${m.create_time}`,
                          );
                        } else {
                          showToast('该视频仅在本机留有缩略封面，尚未在微信内下载原视频');
                        }
                      }}
                    >
                      {vi.thumb_url ? <img src={vi.thumb_url} alt="视频封面" loading="lazy" /> : null}
                      <span className="chat-video-play-pill">
                        <Play size={18} fill="currentColor" />
                      </span>
                      <span
                        className="tabular-nums"
                        style={{
                          position: 'absolute',
                          right: 8,
                          bottom: 6,
                          fontSize: 10.5,
                          color: '#fff',
                          background: 'rgba(0,0,0,0.55)',
                          padding: '1px 6px',
                          borderRadius: 4,
                        }}
                      >
                        {vi.has_video
                          ? vi.size_bytes
                            ? formatBytes(vi.size_bytes)
                            : '可播放'
                          : '仅封面'}
                      </span>
                    </div>
                  );
                }

                // 3. 文件附件卡片
                if (m.file_info) {
                  const fi = m.file_info;
                  const badge = getFileBadgeStyle(fi.ext);
                  return (
                    <div className="chat-file-card">
                      <div
                        className="chat-file-ext-box"
                        style={{ background: badge.bg, color: badge.color }}
                      >
                        {badge.label}
                      </div>
                      <div className="chat-file-meta">
                        <div className="chat-file-title" title={fi.title}>
                          {fi.title}
                        </div>
                        <div className="chat-file-sub">
                          <span className="tabular-nums">
                            {fi.size_bytes ? formatBytes(fi.size_bytes) : fi.ext.toUpperCase()}
                          </span>
                          {fi.has_local_file && fi.download_url ? (
                            <a
                              href={fi.download_url}
                              download
                              style={{
                                color: 'var(--accent)',
                                textDecoration: 'none',
                                fontWeight: 600,
                              }}
                            >
                              下载原件
                            </a>
                          ) : (
                            <span>微信未落盘</span>
                          )}
                        </div>
                      </div>
                    </div>
                  );
                }

                // 4. 语音消息（带时长 + 波形播放 + 本地 Whisper 转写）
                if (m.type === 34) {
                  const svrId = String(m.svr_id || m.server_id || '');
                  const isPlaying = playingSvrId === svrId;
                  const isTrans = transcribingId === svrId;
                  const transText = transcripts[svrId];
                  const durSec = m.voice_duration_sec || '';

                  return (
                    <div className="voice-bubble-card">
                      <div className="voice-main-row">
                        <button
                          type="button"
                          className="voice-play-circle"
                          onClick={() => handleVoicePlay(m)}
                          aria-label={isPlaying ? '暂停语音' : '播放语音'}
                        >
                          {isPlaying ? <Pause size={13} /> : <Play size={13} />}
                        </button>
                        <div className={`voice-bars ${isPlaying ? 'playing' : ''}`}>
                          {WAVE_BARS.map((h, i) => (
                            <span
                              key={i}
                              className="voice-bar"
                              style={{ height: h, animationDelay: `${i * 60}ms` }}
                            />
                          ))}
                        </div>
                        <span className="tabular-nums" style={{ fontSize: 11.5, opacity: 0.78 }}>
                          {durSec ? `${durSec}"` : '语音'}
                        </span>
                      </div>

                      <div className="voice-transcript-box">
                        {isTrans ? (
                          <span style={{ opacity: 0.75 }}>正在使用本机缓存 Whisper 模型转写...</span>
                        ) : transText ? (
                          <div>
                            <div
                              style={{
                                display: 'flex',
                                justifyContent: 'space-between',
                                fontSize: 10.5,
                                opacity: 0.7,
                                marginBottom: 2,
                              }}
                            >
                              <span>离线语音转文字</span>
                              <button
                                type="button"
                                style={{
                                  border: 'none',
                                  background: 'transparent',
                                  textDecoration: 'underline',
                                  padding: 0,
                                  fontSize: 10.5,
                                }}
                                onClick={async () => {
                                  await copyToClipboard(transText);
                                  showToast('已复制语音转写文本');
                                }}
                              >
                                复制
                              </button>
                            </div>
                            <div>{transText}</div>
                          </div>
                        ) : (
                          <button
                            type="button"
                            style={{
                              border: 'none',
                              background: 'transparent',
                              padding: 0,
                              fontSize: 11.5,
                              opacity: 0.85,
                              display: 'inline-flex',
                              alignItems: 'center',
                              gap: 4,
                            }}
                            onClick={() => handleVoiceTranscribe(m)}
                          >
                            <Mic size={12} />
                            <span>离线转写文字</span>
                          </button>
                        )}
                      </div>
                    </div>
                  );
                }

                // 5. 结构化引用回复（支持点击跳原消息！）
                if (m.quote_info) {
                  const qi = m.quote_info;
                  return (
                    <div>
                      <div>{renderWeChatRichText(qi.reply_text)}</div>
                      <div
                        className="quoted-block"
                        role="button"
                        tabIndex={0}
                        title="点击定位引用的原始消息"
                        onClick={() => handleQuoteJump(qi.svr_id, qi.content)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            handleQuoteJump(qi.svr_id, qi.content);
                          }
                        }}
                      >
                        {qi.sender ? <span className="quoted-sender">@{qi.sender}:</span> : null}
                        <span>{qi.content ? renderWeChatRichText(qi.content) : '原消息'}</span>
                      </div>
                    </div>
                  );
                }

                // 6. 微信名片 / 公众号名片 / 小程序 / 视频号 / 分享链接等通用结构化卡片
                if (m.card_info) {
                  const ci = m.card_info;
                  const isContactCard =
                    ci.kind === 'official_account' ||
                    ci.kind === 'personal_contact' ||
                    ci.kind === 'wecom_contact' ||
                    ci.kind === 'channels_card';
                  const footerText = ci.source ? `${ci.badge} · ${ci.source}` : ci.badge;
                  return (
                    <div className="chat-share-card">
                      <div className="chat-share-card-main">
                        {isContactCard || ci.avatar_url ? (
                          <Avatar
                            name={ci.title || ci.badge}
                            url={ci.avatar_url}
                            size={isContactCard ? 40 : 34}
                          />
                        ) : null}
                        <div className="chat-share-card-body">
                          <div className="chat-share-card-title" title={ci.title}>
                            {ci.title}
                          </div>
                          {ci.subtitle ? (
                            <div
                              className={`chat-share-card-sub ${ci.kind === 'chat_record' ? 'is-multiline' : ''}`}
                              title={ci.subtitle}
                            >
                              {ci.subtitle}
                            </div>
                          ) : null}
                        </div>
                      </div>
                      <div className="chat-share-card-foot">
                        <span>{footerText}</span>
                        {ci.url ? (
                          <a
                            href={ci.url}
                            target="_blank"
                            rel="noreferrer"
                            className="chat-link-anchor"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <span>打开</span>
                            <ExternalLink size={11} />
                          </a>
                        ) : null}
                      </div>
                    </div>
                  );
                }

                // 6b. 兼容旧版 link_info 卡片
                if (m.link_info) {
                  const li = m.link_info;
                  return (
                    <div className="chat-link-card">
                      <div className="chat-link-title">{li.title}</div>
                      {li.desc ? <div className="chat-link-desc">{li.desc}</div> : null}
                      {li.url ? (
                        <a
                          href={li.url}
                          target="_blank"
                          rel="noreferrer"
                          className="chat-link-anchor"
                        >
                          <span>打开链接</span>
                          <ExternalLink size={12} />
                        </a>
                      ) : null}
                    </div>
                  );
                }

                // 7. 兼容旧版文本解析兜底
                const legacy = parseLegacyRichContent(m.content);
                if (legacy.kind === 'quote') {
                  return (
                    <div>
                      <div>{renderWeChatRichText(legacy.text)}</div>
                      <div
                        className="quoted-block"
                        onClick={() => handleQuoteJump(undefined, legacy.referContent)}
                      >
                        <span className="quoted-sender">@{legacy.referUser}:</span>
                        <span>{renderWeChatRichText(legacy.referContent)}</span>
                      </div>
                    </div>
                  );
                }
                if (legacy.kind === 'appmsg') {
                  return (
                    <div className="chat-link-card">
                      <div className="chat-link-title">{legacy.title}</div>
                      {legacy.desc ? <div className="chat-link-desc">{legacy.desc}</div> : null}
                      {legacy.url ? (
                        <a
                          href={legacy.url}
                          target="_blank"
                          rel="noreferrer"
                          className="chat-link-anchor"
                        >
                          <span>打开原文链接</span>
                          <ExternalLink size={12} />
                        </a>
                      ) : null}
                    </div>
                  );
                }

                return renderWeChatRichText(legacy.text || m.content);
              };

              return (
                <div className="msg-row-outer" data-localid={m.local_id}>
                  {row.showDateDivider ? (
                    <div className="msg-date-pill-row">
                      <span className="msg-date-pill">{row.showDateDivider}</span>
                    </div>
                  ) : null}

                  <div className={`msg-item-flex ${isSelf ? 'is-self' : ''}`}>
                    <Avatar
                      name={isSelf ? '我' : m.sender_name || displayName}
                      url={m.sender_avatar}
                      size={36}
                      onClick={
                        !isSelf && m.sender_username && !m.sender_username.startsWith('gh_')
                          ? () =>
                              setContactMomentsTarget({
                                username: m.sender_username,
                                displayName: m.sender_name || m.sender_username,
                                avatarUrl: m.sender_avatar,
                              })
                          : undefined
                      }
                      title={!isSelf ? `${m.sender_name} · 点击查看朋友圈` : '我'}
                    />

                    <div className="msg-col">
                      <div className="msg-meta-line">
                        <span>{isSelf ? '我' : m.sender_name || displayName}</span>
                        <span>{timeShort}</span>
                      </div>

                      <div className="msg-bubble-container">
                        <div
                          className={[
                            'msg-bubble',
                            isMediaCard ? 'is-media' : '',
                            isEmoticon ? 'is-emoticon' : '',
                            isStarred ? 'is-starred' : '',
                            isHighlighted ? 'is-highlighted' : '',
                          ]
                            .filter(Boolean)
                            .join(' ')}
                        >
                          {renderBubbleInner()}
                        </div>

                        <div className="msg-hover-dock">
                          <button
                            type="button"
                            className="dock-action-btn"
                            onClick={async () => {
                              await copyToClipboard(m.content || '');
                              showToast('已复制消息内容');
                            }}
                          >
                            复制
                          </button>
                          {!isSelf && m.type === 1 && settings.aiMessageParseEnabled !== false ? (
                            <button
                              type="button"
                              className="dock-action-btn"
                              onClick={() => handleDeepParseMsg(m.local_id)}
                            >
                              AI解析
                            </button>
                          ) : null}
                          <button
                            type="button"
                            className="dock-action-btn"
                            onClick={() => addCustomDossierItem('custom_commitments', m)}
                          >
                            记约定
                          </button>
                          <button
                            type="button"
                            className="dock-action-btn"
                            onClick={() => addCustomDossierItem('custom_financials', m)}
                          >
                            记报价
                          </button>
                          <button
                            type="button"
                            className={`dock-action-btn ${isStarred ? 'starred' : ''}`}
                            onClick={() => toggleStar(m.local_id)}
                          >
                            {isStarred ? '已星标' : '星标'}
                          </button>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              );
            }}
          />
        )}

        {floatingTip ? <div className="floating-pill-tip">{floatingTip}</div> : null}
      </div>

      {/* 会话图片墙 Modal */}
      <Dialog.Root open={galleryOpen} onOpenChange={setGalleryOpen}>
        <Dialog.Portal>
          <Dialog.Overlay className="dialog-overlay" />
          <Dialog.Content
            className="dialog-content"
            style={{ width: 'min(780px, calc(100vw - 32px))', height: 'min(680px, 84vh)' }}
          >
            <div
              style={{
                padding: '14px 20px',
                borderBottom: '1px solid var(--border-default)',
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
              }}
            >
              <Dialog.Title style={{ fontSize: 15.5, fontWeight: 650 }}>
                {displayName} · 聊天图片墙 ({galleryImages.length})
              </Dialog.Title>
              <Dialog.Close asChild>
                <button type="button" className="icon-btn" aria-label="关闭">
                  <X size={16} />
                </button>
              </Dialog.Close>
            </div>
            <div style={{ flex: 1, overflowY: 'auto', padding: 18 }}>
              {galleryLoading ? (
                <div style={{ padding: 36, textAlign: 'center', color: 'var(--text-tertiary)' }}>
                  正在扫描本会话图片...
                </div>
              ) : galleryImages.length === 0 ? (
                <EmptyState title="本会话暂无本地缓存图片" />
              ) : (
                <div
                  style={{
                    display: 'grid',
                    gridTemplateColumns: 'repeat(auto-fill, minmax(128px, 1fr))',
                    gap: 10,
                  }}
                >
                  {galleryImages.map((img, idx) => (
                    <div
                      key={`${img.url}-${idx}`}
                      className="moment-thumb-cell"
                      onClick={() => openLightbox(galleryImages, idx)}
                    >
                      <img src={img.url} alt="" loading="lazy" />
                    </div>
                  ))}
                </div>
              )}
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>

      {/* 单会话互动统计弹窗（ECharts 24h 曲线 + 词云） */}
      <Dialog.Root open={statsModalOpen} onOpenChange={setStatsModalOpen}>
        <Dialog.Portal>
          <Dialog.Overlay className="dialog-overlay" />
          <Dialog.Content
            className="dialog-content"
            style={{ width: 'min(760px, calc(100vw - 32px))', maxHeight: '86vh' }}
          >
            <div
              style={{
                padding: '14px 20px',
                borderBottom: '1px solid var(--border-default)',
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
              }}
            >
              <Dialog.Title style={{ fontSize: 15.5, fontWeight: 650 }}>
                {displayName} · 会话离线统计
              </Dialog.Title>
              <Dialog.Close asChild>
                <button type="button" className="icon-btn" aria-label="关闭">
                  <X size={16} />
                </button>
              </Dialog.Close>
            </div>

            <div style={{ flex: 1, overflowY: 'auto', padding: 20 }}>
              {statsLoading ? (
                <div style={{ padding: 36, textAlign: 'center', color: 'var(--text-tertiary)' }}>
                  正在汇总本会话互动指标...
                </div>
              ) : !singleStats || !singleStats.total_messages ? (
                <EmptyState title="暂无足够消息样本生成统计" />
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 12 }}>
                    <div className="kpi-metric-card">
                      <span className="kpi-metric-label">总消息数</span>
                      <span className="kpi-metric-value accent">
                        {singleStats.total_messages.toLocaleString()}
                      </span>
                      <span className="kpi-metric-foot">
                        我方 {singleStats.self_ratio}% · 对方 {singleStats.other_ratio}%
                      </span>
                    </div>
                    <div className="kpi-metric-card">
                      <span className="kpi-metric-label">累计活跃天数</span>
                      <span className="kpi-metric-value">{singleStats.active_days_count || 1}</span>
                      <span className="kpi-metric-foot">
                        始于 {(singleStats.first_time || '').slice(0, 10)}
                      </span>
                    </div>
                    <div className="kpi-metric-card">
                      <span className="kpi-metric-label">最活跃时段</span>
                      <span className="kpi-metric-value">
                        {String(singleStats.peak_hour || 0).padStart(2, '0')}:00
                      </span>
                      <span className="kpi-metric-foot">
                        峰值日 {singleStats.peak_day || '—'} ({singleStats.peak_day_count || 0} 条)
                      </span>
                    </div>
                  </div>

                  <div className="surface-card">
                    <div className="surface-card-head">
                      <span className="surface-card-title">24 小时时段消息分布</span>
                    </div>
                    <EChartBox
                      theme={effectiveTheme}
                      height={200}
                      option={{
                        tooltip: { trigger: 'axis' },
                        grid: { left: 36, right: 16, top: 14, bottom: 26 },
                        xAxis: {
                          type: 'category',
                          data: Array.from({ length: 24 }, (_, h) => `${h}:00`),
                          axisLabel: { color: effectiveTheme === 'dark' ? '#9ca3af' : '#64748b', fontSize: 11 },
                        },
                        yAxis: {
                          type: 'value',
                          splitLine: {
                            lineStyle: {
                              color: effectiveTheme === 'dark' ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)',
                            },
                          },
                        },
                        series: [
                          {
                            type: 'bar',
                            data: singleStats.hourly_distribution || [],
                            itemStyle: {
                              color: settings.accentColor || '#07c160',
                              borderRadius: [4, 4, 0, 0],
                            },
                          },
                        ],
                      }}
                    />
                  </div>

                  {(singleStats.top_keywords || []).length > 0 ? (
                    <div className="surface-card">
                      <div className="surface-card-head">
                        <span className="surface-card-title">会话高频热词</span>
                      </div>
                      <div className="word-cloud-stage" style={{ minHeight: 110 }}>
                        {singleStats.top_keywords.slice(0, 28).map((w, i) => (
                          <span
                            key={w.word}
                            className={`wc-pill ${i < 4 ? 'rank-lg' : i < 12 ? 'rank-md' : 'rank-sm'}`}
                          >
                            <span>{w.word}</span>
                            <span className="wc-count">{w.count}</span>
                          </span>
                        ))}
                      </div>
                    </div>
                  ) : null}
                </div>
              )}
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </main>
  );
};
