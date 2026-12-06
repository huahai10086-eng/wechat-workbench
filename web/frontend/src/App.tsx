import React, { useEffect, useRef, useState } from 'react';
import { AnimatePresence, MotionConfig, motion } from 'motion/react';
import { ImperativePanelHandle, Panel, PanelGroup } from 'react-resizable-panels';
import { ChatViewport } from './components/chat/ChatViewport';
import { InspectorDrawer } from './components/layout/InspectorDrawer';
import { NavRail } from './components/layout/NavRail';
import { SessionSidebar } from './components/layout/SessionSidebar';
import { AppLockOverlay } from './components/overlays/AppLockOverlay';
import { AccountManagerModal } from './components/overlays/AccountManagerModal';
import { CommandPalette } from './components/overlays/CommandPalette';
import { ContactMomentsDialog } from './components/overlays/ContactMomentsDialog';
import { ImageViewerModal } from './components/overlays/ImageViewerModal';
import { KeySetupWizardModal } from './components/overlays/KeySetupWizardModal';
import { VideoPlayerModal } from './components/overlays/VideoPlayerModal';
import { ResizeHandle } from './components/ui/ResizeHandle';
import { WorkbenchProvider, useWorkbench } from './context/WorkbenchContext';
import { HealthProvider } from './context/HealthContext';
import { HealthBar } from './components/health/HealthBar';
import { HealthActionButton } from './components/health/HealthActionButton';
import { AgentPage } from './pages/AgentPage';
import { AnalyticsPage } from './pages/AnalyticsPage';
import { AnnualReportPage } from './pages/AnnualReportPage';
import { ContactsPage } from './pages/ContactsPage';
import { ExportBackupPage } from './pages/ExportBackupPage';
import { FootprintPage } from './pages/FootprintPage';
import { InboxPage } from './pages/InboxPage';
import { MomentsPage } from './pages/MomentsPage';
import { ResourcesPage } from './pages/ResourcesPage';
import { SettingsPage } from './pages/SettingsPage';

const NAV_COMPACT_KEY = 'wx_workbench_nav_compact_v2';
const DEFAULT_NAV_COMPACT_SIZE = 5.5;
const DEFAULT_NAV_EXPANDED_SIZE = 14.5;
const DEFAULT_SESSION_SIZE = 22;
const DEFAULT_DRAWER_SIZE = 24;

const WorkbenchShell: React.FC = () => {
  const { currentView, drawerOpen, toastMessage, toastActions, accountVersion } = useWorkbench();

  const navPanelRef = useRef<ImperativePanelHandle | null>(null);
  const sessionPanelRef = useRef<ImperativePanelHandle | null>(null);
  const drawerPanelRef = useRef<ImperativePanelHandle | null>(null);

  const [navCompact, setNavCompact] = useState<boolean>(() => {
    try {
      const saved = localStorage.getItem(NAV_COMPACT_KEY);
      return saved === null ? true : saved === '1';
    } catch {
      return true;
    }
  });

  useEffect(() => {
    try {
      localStorage.setItem(NAV_COMPACT_KEY, navCompact ? '1' : '0');
    } catch {
      // Ignore
    }
  }, [navCompact]);

  const safeResize = (ref: React.RefObject<ImperativePanelHandle | null>, size: number) => {
    try {
      ref.current?.resize(size);
    } catch {
      // Ignore when panel group is mid-remount or in zero-size jsdom
    }
  };

  const handleToggleNavCompact = () => {
    const nextCompact = !navCompact;
    setNavCompact(nextCompact);
    safeResize(
      navPanelRef,
      nextCompact ? DEFAULT_NAV_COMPACT_SIZE : DEFAULT_NAV_EXPANDED_SIZE,
    );
  };

  const handleResetNav = () => {
    setNavCompact(true);
    safeResize(navPanelRef, DEFAULT_NAV_COMPACT_SIZE);
  };

  // 页面保活：访问过的页面保持挂载、切走时只隐藏。再切回来直接显示原有内容与滚动位置，
  // 不再重新拉接口，也不会出现“先显示旧内容再整块替换”的闪动。
  const [visitedViews, setVisitedViews] = useState<string[]>(() => [currentView]);
  useEffect(() => {
    setVisitedViews((prev) => (prev.includes(currentView) ? prev : [...prev, currentView]));
  }, [currentView]);

  // 切换账号时：保留当前正在看的页面挂载（原位无闪烁刷新数据），卸载隐藏后台页防止旧账号缓存残留与并发抢锁
  useEffect(() => {
    if (accountVersion > 0) {
      setVisitedViews([currentView]);
    }
  }, [accountVersion]); // eslint-disable-line react-hooks/exhaustive-deps

  const renderFeature = (view: string) => {
    switch (view) {
      case 'agent':
        return <AgentPage />;
      case 'moments':
        return <MomentsPage />;
      case 'inbox':
        return <InboxPage />;
      case 'contacts':
        return <ContactsPage />;
      case 'resources':
        return <ResourcesPage />;
      case 'analytics':
        return <AnalyticsPage />;
      case 'annual':
        return <AnnualReportPage />;
      case 'footprint':
        return <FootprintPage />;
      case 'export':
        return <ExportBackupPage />;
      case 'settings':
        return <SettingsPage />;
      default:
        return <ChatViewport />;
    }
  };

  // 启动后空闲时依次在后台预挂载其余页面（隐藏状态下拉取首屏数据），第一次点进去也能秒开。
  useEffect(() => {
    // 资源页会批量解码图片缩略图、较重，不预挂载（其列表接口本身 0.1 秒内返回）
    const order = ['moments', 'contacts', 'inbox', 'footprint', 'analytics', 'annual', 'agent', 'export', 'settings', 'chat'];
    let cancelled = false;
    let timer = 0;
    let i = 0;
    const step = () => {
      if (cancelled || i >= order.length) return;
      const view = order[i++];
      setVisitedViews((prev) => (prev.includes(view) ? prev : [...prev, view]));
      timer = window.setTimeout(step, 1200);
    };
    timer = window.setTimeout(step, 3000);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, []);

  const mountedViews = visitedViews.includes(currentView) ? visitedViews : [...visitedViews, currentView];

  const isChatView = currentView === 'chat';
  const navDefault = navCompact ? DEFAULT_NAV_COMPACT_SIZE : DEFAULT_NAV_EXPANDED_SIZE;
  const stageDefault = isChatView
    ? 100 - navDefault - DEFAULT_SESSION_SIZE - (drawerOpen ? DEFAULT_DRAWER_SIZE : 0)
    : 100 - navDefault;

  return (
    <div className="workbench-shell has-health" data-testid="workbench-shell">
      <AppLockOverlay />

      {/* 顶部体检条：只渲染后端 /api/health 给的状态，全绿时收成一行 */}
      <HealthBar />

      <div className="workbench-body">

      {/* 四栏可拖拽工作台（自动持久化记忆宽度 + 双击任意分隔线复位默认宽度） */}
      <PanelGroup
        direction="horizontal"
        autoSaveId="wx-workbench-4col-v2"
        style={{ width: '100%', height: '100%' }}
      >
        {/* 第一栏：主导航栏（拖宽自动展开文字标签，拖窄自动切换紧凑图标栏） */}
        <Panel
          id="col-nav"
          order={1}
          ref={navPanelRef}
          defaultSize={navCompact ? DEFAULT_NAV_COMPACT_SIZE : DEFAULT_NAV_EXPANDED_SIZE}
          minSize={4.8}
          maxSize={19}
          onResize={(sizePercent) => {
            const px = (window.innerWidth * sizePercent) / 100;
            if (px >= 118 && navCompact) setNavCompact(false);
            else if (px < 106 && !navCompact) setNavCompact(true);
          }}
        >
          <NavRail compact={navCompact} onToggleCompact={handleToggleNavCompact} />
        </Panel>

        <ResizeHandle
          id="handle-nav"
          label="拖动调整左侧导航宽度，双击恢复紧凑默认宽度"
          onReset={handleResetNav}
        />

        {/* 第二栏：会话列表侧栏（聊天视图下展示） */}
        {isChatView ? (
          <>
            <Panel
              id="col-sessions"
              order={2}
              ref={sessionPanelRef}
              defaultSize={DEFAULT_SESSION_SIZE}
              minSize={15}
              maxSize={36}
            >
              <SessionSidebar />
            </Panel>

            <ResizeHandle
              id="handle-sessions"
              label="拖动调整会话列表宽度，双击恢复默认宽度"
              onReset={() => safeResize(sessionPanelRef, DEFAULT_SESSION_SIZE)}
            />
          </>
        ) : null}

        {/* 第三栏：主舞台（聊天消息流 或 10 大全屏功能页） */}
        <Panel id="col-stage" order={3} defaultSize={stageDefault} minSize={32}>
          {mountedViews.map((view) => (
            <div
              key={view}
              className="stage-view-keepalive"
              data-view={view}
              aria-hidden={view !== currentView}
              style={{
                width: '100%',
                height: '100%',
                display: view === currentView ? 'block' : 'none',
              }}
            >
              {renderFeature(view)}
            </div>
          ))}
        </Panel>

        {/* 第四栏：右侧客户档案与商机抽屉（按需展开，记住拖拽宽度，双击复位） */}
        {isChatView && drawerOpen ? (
          <>
            <ResizeHandle
              id="handle-drawer"
              label="拖动调整右侧档案面板宽度，双击恢复默认宽度"
              onReset={() => safeResize(drawerPanelRef, DEFAULT_DRAWER_SIZE)}
            />
            <Panel
              id="col-drawer"
              order={4}
              ref={drawerPanelRef}
              defaultSize={DEFAULT_DRAWER_SIZE}
              minSize={18}
              maxSize={38}
            >
              <InspectorDrawer />
            </Panel>
          </>
        ) : null}
      </PanelGroup>
      </div>

      {/* 全局覆盖层：⌘K 命令面板、多账号与钥匙安全弹窗、取钥匙向导、图片/视频查看窗、好友朋友圈弹窗 */}
      <CommandPalette />
      <AccountManagerModal />
      <KeySetupWizardModal />
      <ImageViewerModal />
      <VideoPlayerModal />
      <ContactMomentsDialog />

      <AnimatePresence>
        {toastMessage ? (
          <motion.div
            initial={{ opacity: 0, y: 12, x: '-50%' }}
            animate={{ opacity: 1, y: 0, x: '-50%' }}
            exit={{ opacity: 0, y: 8, x: '-50%' }}
            transition={{ duration: 0.16 }}
            className={`wx-toast${toastActions.length ? ' has-actions' : ''}`}
            role="status"
          >
            <span>{toastMessage}</span>
            {toastActions.length ? (
              <span className="wx-toast-actions">
                {toastActions.slice(0, 2).map((a) => (
                  <HealthActionButton key={`${a.kind}:${a.label}`} action={a} variant="secondary" />
                ))}
              </span>
            ) : null}
          </motion.div>
        ) : null}
      </AnimatePresence>
    </div>
  );
};

export const App: React.FC = () => (
  <MotionConfig reducedMotion="user">
    <WorkbenchProvider>
      <HealthProvider>
        <WorkbenchShell />
      </HealthProvider>
    </WorkbenchProvider>
  </MotionConfig>
);

export default App;
