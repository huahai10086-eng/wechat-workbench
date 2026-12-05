import React from 'react';
import * as Tooltip from '@radix-ui/react-tooltip';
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
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Settings,
  Sparkles,
  Sun,
  Users,
} from 'lucide-react';
import { useWorkbench } from '../../context/WorkbenchContext';
import type { NavViewId } from '../../types/api';
import { AccountSwitcher } from './AccountSwitcher';

interface NavRailProps {
  compact: boolean;
  onToggleCompact: () => void;
}

const NAV_ITEMS: { id: NavViewId; label: string; shortLabel: string; icon: React.ReactNode }[] = [
  { id: 'chat', label: '聊天记录', shortLabel: '聊天', icon: <MessageSquare size={19} strokeWidth={1.8} /> },
  { id: 'agent', label: 'AI 聊天问答', shortLabel: 'AI问答', icon: <Sparkles size={19} strokeWidth={1.8} /> },
  { id: 'moments', label: '朋友圈', shortLabel: '朋友圈', icon: <Compass size={19} strokeWidth={1.8} /> },
  { id: 'inbox', label: '灵感信箱', shortLabel: '信箱', icon: <Inbox size={19} strokeWidth={1.8} /> },
  { id: 'contacts', label: '通讯录', shortLabel: '通讯录', icon: <Users size={19} strokeWidth={1.8} /> },
  { id: 'resources', label: '资源浏览', shortLabel: '资源', icon: <FolderOpen size={19} strokeWidth={1.8} /> },
  { id: 'analytics', label: '聊天分析', shortLabel: '分析', icon: <BarChart3 size={19} strokeWidth={1.8} /> },
  { id: 'annual', label: '年度与双人报告', shortLabel: '年报', icon: <BookOpen size={19} strokeWidth={1.8} /> },
  { id: 'footprint', label: '我的足迹', shortLabel: '足迹', icon: <Clock size={19} strokeWidth={1.8} /> },
  { id: 'export', label: '导出与备份', shortLabel: '导出', icon: <Download size={19} strokeWidth={1.8} /> },
];

export const NavRail: React.FC<NavRailProps> = ({ compact, onToggleCompact }) => {
  const {
    status,
    settings,
    effectiveTheme,
    currentView,
    setCurrentView,
    setCommandOpen,
    toggleQuickTheme,
    lockWorkbenchNow,
  } = useWorkbench();

  const unreadInsights = Number(status?.unread_insights || 0);
  const canLock = Boolean(settings.authEnabled && settings.hasPassword);

  return (
    <Tooltip.Provider delayDuration={240}>
      <nav
        className={`nav-rail ${compact ? 'is-compact' : ''}`}
        aria-label="主功能导航栏"
        data-testid="nav-rail"
      >
        <div>
          <div className="nav-rail-header">
            <AccountSwitcher compact={compact} />

            <button
              type="button"
              className="icon-btn"
              onClick={onToggleCompact}
              title={compact ? '展开导航侧栏' : '收起为紧凑图标栏'}
              aria-label={compact ? '展开导航侧栏' : '收起导航侧栏'}
            >
              {compact ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
            </button>
          </div>

          {!compact ? (
            <button
              type="button"
              className="nav-cmdk-trigger"
              onClick={() => setCommandOpen(true)}
              aria-label="打开全局命令面板"
            >
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <Search size={13} />
                <span>搜索与命令...</span>
              </span>
              <span className="kbd-shortcut">⌘K</span>
            </button>
          ) : (
            <div style={{ display: 'flex', justifyContent: 'center', marginBottom: 6 }}>
              <button
                type="button"
                className="icon-btn"
                onClick={() => setCommandOpen(true)}
                title="全局搜索与命令面板 (⌘K)"
                aria-label="打开全局命令面板"
              >
                <Search size={17} />
              </button>
            </div>
          )}
        </div>

        <div className="nav-menu-scroll">
          {NAV_ITEMS.map((item) => {
            const active = currentView === item.id;
            const showBadge = item.id === 'inbox' && unreadInsights > 0;

            const btn = (
              <button
                key={item.id}
                type="button"
                data-view={item.id}
                className={`nav-item-btn ${active ? 'active' : ''}`}
                onClick={() => setCurrentView(item.id)}
              >
                <span className="nav-item-icon-wrap">
                  {item.icon}
                  {showBadge ? (
                    <span className="nav-unread-pill">
                      {unreadInsights > 99 ? '99+' : unreadInsights}
                    </span>
                  ) : null}
                </span>
                <span>{compact ? item.shortLabel : item.label}</span>
              </button>
            );

            if (!compact) return btn;
            return (
              <Tooltip.Root key={item.id}>
                <Tooltip.Trigger asChild>{btn}</Tooltip.Trigger>
                <Tooltip.Portal>
                  <Tooltip.Content side="right" sideOffset={8} className="wx-tooltip-content">
                    {item.label}
                  </Tooltip.Content>
                </Tooltip.Portal>
              </Tooltip.Root>
            );
          })}
        </div>

        <div className="nav-rail-footer">
          <button
            type="button"
            className="nav-item-btn"
            onClick={toggleQuickTheme}
            title={`当前：${effectiveTheme === 'dark' ? '深色' : '浅色'}，点击切换`}
          >
            <span className="nav-item-icon-wrap">
              {effectiveTheme === 'dark' ? <Sun size={18} /> : <Moon size={18} />}
            </span>
            <span>{compact ? (effectiveTheme === 'dark' ? '浅色' : '深色') : `切换${effectiveTheme === 'dark' ? '浅色' : '深色'}主题`}</span>
          </button>

          {canLock ? (
            <button
              type="button"
              className="nav-item-btn"
              onClick={lockWorkbenchNow}
              title="立即锁定工作台"
            >
              <span className="nav-item-icon-wrap">
                <Lock size={18} />
              </span>
              <span>{compact ? '锁定' : '立即锁定'}</span>
            </button>
          ) : null}

          <button
            type="button"
            data-view="settings"
            className={`nav-item-btn ${currentView === 'settings' ? 'active' : ''}`}
            onClick={() => setCurrentView('settings')}
            title="工作台设置"
          >
            <span className="nav-item-icon-wrap">
              <Settings size={19} strokeWidth={1.8} />
            </span>
            <span>设置</span>
          </button>
        </div>
      </nav>
    </Tooltip.Provider>
  );
};
