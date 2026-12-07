import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';

function buildMockFetch() {
  let activeWxid = 'wxid_self';
  let accountsState = [
    {
      wxid: 'wxid_self',
      base_wxid: 'wxid_self',
      label: '账号1',
      nickname: '林晓',
      display_name: '林晓',
      avatar_url: '',
      last_sync_at: '2026-12-04 09:20:00',
      is_current: true,
      has_decrypted_data: true,
      key_saved: true,
      key_status_label: '已保存',
      key_storage: 'keychain',
      key_storage_label: 'macOS 钥匙串安全存储',
      key_warning: '',
    },
    {
      wxid: 'wxid_demo_alt_sub',
      base_wxid: 'wxid_demo_alt',
      label: '账号2',
      nickname: '演示小号',
      display_name: '演示小号',
      avatar_url: '',
      last_sync_at: '2026-12-04 09:15:00',
      is_current: false,
      has_decrypted_data: true,
      key_saved: true,
      key_status_label: '已保存',
      key_storage: 'keychain',
      key_storage_label: 'macOS 钥匙串安全存储',
      key_warning: '',
    },
  ];

  const sessionsFor = (wxid: string) =>
    wxid === 'wxid_demo_alt_sub'
      ? [
          {
            username: 'wxid_sub1',
            display_name: '小号合作方孙经理',
            summary: '小号合同尾款已结清',
            timestamp: 1764800900,
            last_time: '2026-12-04 09:35:00',
            unread_count: 0,
            is_chatroom: false,
          },
        ]
      : [
          {
            username: 'wxid_zhou',
            display_name: '周明',
            summary: '明天确认合同细节',
            timestamp: 1764800500,
            last_time: '2026-12-04 09:20:00',
            unread_count: 1,
            is_chatroom: false,
          },
          {
            username: 'room_101@chatroom',
            display_name: '周明、陈楠',
            summary: '合作方案已上传',
            timestamp: 1764800400,
            last_time: '2026-12-04 09:10:00',
            unread_count: 0,
            is_chatroom: true,
          },
          {
            username: 'brandsessionholder',
            display_name: '订阅号消息',
            summary: '新华社: 今日晨报要闻',
            timestamp: 1764800200,
            last_time: '2026-12-04 08:30:00',
            unread_count: 3,
            is_chatroom: false,
            is_biz_folder: true,
            folder_type: 'subscription' as const,
          },
        ];

  const buildStatusObj = () => {
    const cur = accountsState.find((a) => a.wxid === activeWxid) || accountsState[0];
    return {
      status: 'ok',
      account: cur?.wxid || '',
      account_wxid: cur?.wxid || '',
      account_name: cur?.display_name || '',
      current_account: cur?.wxid || '',
      accounts: accountsState.map((a) => ({ ...a, is_current: a.wxid === activeWxid })),
      needs_sync: false,
      tracked_databases: [],
      ai_enabled: false,
      unread_insights: 2,
      theme_mode: 'light',
      accent_color: '#07c160',
    };
  };

  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const rawUrl = typeof input === 'string' ? input : input.toString();
    const u = new URL(rawUrl, 'http://127.0.0.1:28798');
    const path = u.pathname;

    const jsonResp = (data: unknown, status = 200) =>
      new Response(JSON.stringify(data), {
        status,
        headers: { 'Content-Type': 'application/json' },
      });

    if (path === '/api/auth/status') {
      return jsonResp({
        status: 'ok',
        auth_enabled: false,
        use_touch_id: false,
        has_password: false,
        locked: false,
        touch_id: { available: false },
        theme_mode: 'light',
        accent_color: '#07c160',
      });
    }

    if (path === '/api/status') {
      return jsonResp(buildStatusObj());
    }

    if (path === '/api/accounts') {
      return jsonResp({
        status: 'ok',
        current_account: activeWxid,
        accounts: accountsState.map((a) => ({ ...a, is_current: a.wxid === activeWxid })),
        count: accountsState.length,
        keychain_available: true,
      });
    }

    if (path === '/api/accounts/preflight') {
      return jsonResp({
        status: 'ok',
        config_exists: true,
        config_ready: true,
        config_detail: '现有密钥已就绪',
        configured_wxid: activeWxid,
        recommended_wxid: 'wxid_new1',
        recommended_mode: 'wxkey',
        recommended_wxkey_mode: 'wxkey_42',
        wxkey_ready: true,
        wechat_running: true,
        external_cache_available: false,
        external_cache_sources: [],
        wechat_app: {
          installed: true,
          version: '4.2.2',
          signature_valid: true,
          signature_tampered: false,
          signature_detail: '腾讯官方原版签名完好',
        },
        sip: { sip_disabled: false, detail: 'SIP 开启' },
        accounts: [
          {
            myWxid: 'wxid_new1',
            dbPath: '/mock/xwechat_files',
            dbCount: 9,
            latestActive: '2026-12-04 09:00:00',
            already_added: false,
          },
        ],
      });
    }

    if (path === '/api/accounts/switch' && init?.method === 'POST') {
      const body = JSON.parse(String(init.body || '{}'));
      activeWxid = String(body.wxid || activeWxid);
      const nextSessions = sessionsFor(activeWxid);
      return jsonResp({
        status: 'ok',
        current_account: activeWxid,
        account_info: accountsState.find((a) => a.wxid === activeWxid),
        workbench_status: buildStatusObj(),
        initial_sessions: nextSessions,
      });
    }

    if (path === '/api/accounts/delete' && init?.method === 'POST') {
      const body = JSON.parse(String(init.body || '{}'));
      if (!body.confirmed || body.confirm_wxid !== body.wxid) {
        return jsonResp({ error: '需要二次确认' }, 400);
      }
      accountsState = accountsState.filter((a) => a.wxid !== body.wxid);
      if (activeWxid === body.wxid) {
        activeWxid = accountsState[0]?.wxid || '';
      }
      return jsonResp({
        status: 'ok',
        deleted_wxid: body.wxid,
        current_account: activeWxid,
        workbench_status: buildStatusObj(),
        initial_sessions: sessionsFor(activeWxid),
      });
    }

    if (path === '/api/settings') {
      if (init?.method === 'POST') {
        const body = JSON.parse(String(init.body || '{}'));
        return jsonResp({ status: 'ok', settings: body });
      }
      return jsonResp({
        status: 'ok',
        settings: {
          themeMode: 'light',
          accentColor: '#07c160',
          aiEnabled: false,
          wordCloudExcludeWords: [],
          exportAutomationTasks: [],
        },
        voice_models: { ffmpeg_available: true, models: [] },
        touch_id: { available: false },
        api_service: { http_origin: 'http://127.0.0.1:28798', db_mode: 'SQLite mode=ro' },
      });
    }

    if (path === '/api/sessions') {
      const bizFolder = u.searchParams.get('biz_folder');
      const search = (u.searchParams.get('search') || '').toLowerCase();
      if (bizFolder === 'subscription') {
        return jsonResp({
          status: 'ok',
          total: 1,
          sessions: [
            {
              username: 'gh_sub_xinhua',
              display_name: '新华社',
              summary: '今日晨报要闻',
              timestamp: 1764800200,
              last_time: '2026-12-04 08:30:00',
              unread_count: 3,
              is_chatroom: false,
              biz_type: 'subscription',
            },
          ],
        });
      }

      const base = sessionsFor(activeWxid);

      const filtered = search
        ? base.filter((s) => s.display_name.toLowerCase().includes(search))
        : base;
      return jsonResp({ status: 'ok', total: filtered.length, sessions: filtered });
    }

    if (path === '/api/messages') {
      const talker = u.searchParams.get('talker') || 'wxid_zhou';
      if (talker === 'wxid_sub1') {
        return jsonResp({
          status: 'ok',
          talker,
          display_name: '小号合作方孙经理',
          member_count: 0,
          total_count: 1,
          count: 1,
          offset: 0,
          limit: 500,
          messages: [
            {
              local_id: 1,
              server_id: '7001',
              type: 1,
              type_name: '文本',
              create_time: '2026-12-04 09:35:00',
              timestamp: 1764800900,
              sender_username: 'wxid_sub1',
              sender_name: '小号合作方孙经理',
              is_self: false,
              content: '小号合同尾款已结清，请查收电子回单',
            },
          ],
        });
      }
      const offset = Number(u.searchParams.get('offset') || '0');
      if (offset > 0) {
        return jsonResp({
          status: 'ok',
          talker,
          display_name: '周明',
          member_count: 0,
          total_count: 620,
          count: 2,
          offset,
          limit: 500,
          messages: [
            {
              local_id: 1,
              server_id: '900',
              type: 1,
              type_name: '文本',
              create_time: '2026-12-01 10:00:00',
              timestamp: 1764554400,
              sender_username: 'wxid_zhou',
              sender_name: '周明',
              is_self: false,
              content: '这是更早加载的历史记录锚点',
            },
          ],
        });
      }

      // Build 120 virtualized messages + quote + orphan quote + file card
      const bulkMsgs: Record<string, unknown>[] = Array.from({ length: 118 }, (_, i) => ({
        local_id: 100 + i,
        server_id: String(2000 + i),
        type: 1,
        type_name: '文本',
        create_time: '2026-12-04 09:00:00',
        timestamp: 1764800000 + i,
        sender_username: i % 2 === 0 ? 'wxid_zhou' : 'wxid_self',
        sender_name: i % 2 === 0 ? '周明' : '我',
        is_self: i % 2 === 1,
        content: `批量测试消息 #${i + 1}`,
      }));

      bulkMsgs.push(
        {
          local_id: 301,
          server_id: '3001',
          type: 49,
          type_name: '卡片/附件',
          create_time: '2026-12-04 09:18:00',
          timestamp: 1764801000,
          sender_username: 'wxid_self',
          sender_name: '我',
          is_self: true,
          content: '「收到确认」 ↳ 引用 @周明：“批量测试消息 #118”',
          quote_info: {
            svr_id: '2117',
            sender: '周明',
            content: '批量测试消息 #118',
            reply_text: '收到确认',
          },
        },
        {
          local_id: 302,
          server_id: '3002',
          type: 49,
          type_name: '卡片/附件',
          create_time: '2026-12-04 09:19:00',
          timestamp: 1764801060,
          sender_username: 'wxid_zhou',
          sender_name: '周明',
          is_self: false,
          content: '「远古回复」 ↳ 引用 @我：“不存在的远古消息”',
          quote_info: {
            svr_id: '99999999',
            sender: '我',
            content: '不存在的远古消息XYZ',
            reply_text: '远古回复',
          },
        },
      );

      return jsonResp({
        status: 'ok',
        talker,
        display_name: talker.endsWith('@chatroom') ? '周明、陈楠' : '周明',
        member_count: talker.endsWith('@chatroom') ? 3 : 0,
        total_count: 620,
        count: bulkMsgs.length,
        offset: 0,
        limit: 500,
        messages: bulkMsgs,
      });
    }

    if (path === '/api/messages/search') {
      return jsonResp({
        status: 'ok',
        query: u.searchParams.get('query') || '',
        count: 1,
        items: [
          {
            session_title: '周明、陈楠',
            session_username: 'room_101@chatroom',
            local_id: 88,
            timestamp: 1764800300,
            create_time: '2026-12-04 09:05:00',
            content: '年度预算审批方案已确认',
          },
        ],
      });
    }

    if (path === '/api/crm') {
      return jsonResp({
        status: 'ok',
        dossier: {
          stats: { total_messages: 120, sent_by_me: 60, received_from_client: 60 },
          commitments: [{ sender: '周明', text: '周五前交付初版方案', time: '2026-12-04' }],
          financials: [],
        },
      });
    }

    if (path === '/api/analytics/overview') {
      const incMkt = u.searchParams.get('include_marketing') === '1';
      return jsonResp({
        status: 'ok',
        year: 0,
        total_messages: 1280,
        sent_count: 600,
        received_count: 680,
        sent_ratio: 46.9,
        active_days: 45,
        private_chat_count: 18,
        group_chat_count: 6,
        peak_hour: 21,
        peak_day: '2026-12-01',
        peak_day_count: 96,
        earliest_time: '2026-01-05 09:00:00',
        earliest_contact: '周明',
        latest_time: '2026-12-04 09:20:00',
        hourly_distribution: Array.from({ length: 24 }, (_, i) => i * 2),
        weekday_heatmap: Array.from({ length: 7 }, () => Array.from({ length: 24 }, () => 3)),
        monthly_trend: [{ month: '2026-12', count: 320 }],
        daily_trend: [{ date: '2026-12-04', count: 58 }],
        type_counts: { 文本: 1100, 图片: 180 },
        top_contacts: [{ username: 'wxid_zhou', display_name: '周明', count: 520 }],
        top_groups: [{ username: 'room_101@chatroom', display_name: '周明、陈楠', count: 310 }],
        word_cloud: incMkt
          ? [{ word: '公众号早报', count: 66 }, { word: '合作方案', count: 28 }]
          : [{ word: '合作方案', count: 28 }],
        word_cloud_mode: incMkt ? 'include_marketing' : 'real_chat',
        word_cloud_scope_note: incMkt
          ? '当前包含公众号/服务号推送、营销会话及带链接文本（仍自动排除系统提示、撤回通知与引用壳）。'
          : '仅统计真人群聊与真人私聊的纯文本消息；已默认排除公众号/服务号、机器人/系统号、外链与小程序卡片、优惠券/红包等营销消息，以及系统提示、撤回与引用壳。',
      });
    }

    return jsonResp({ status: 'ok' });
  });
}

describe('微信数据工作台前端核心交互测试', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.stubGlobal('fetch', buildMockFetch());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('1. 会话列表：渲染无名群成员名、支持折叠订阅号二级目录进入与返回', async () => {
    const user = userEvent.setup();
    render(<App />);

    const sidebar = await screen.findByTestId('session-sidebar');
    await waitFor(() => {
      expect(within(sidebar).getByText('周明')).toBeInTheDocument();
      expect(within(sidebar).getByText('周明、陈楠')).toBeInTheDocument();
      expect(within(sidebar).getByText('订阅号消息')).toBeInTheDocument();
    });

    // 点进「订阅号消息」折叠夹
    await user.click(within(sidebar).getByText('订阅号消息'));

    await waitFor(() => {
      expect(within(sidebar).getByText('返回 · 订阅号消息')).toBeInTheDocument();
      expect(within(sidebar).getByText('新华社')).toBeInTheDocument();
    });

    // 点击返回回到主会话列表
    await user.click(within(sidebar).getByText('返回 · 订阅号消息'));
    await waitFor(() => {
      expect(within(sidebar).getByText('周明、陈楠')).toBeInTheDocument();
    });
  });

  it('2. 聊天虚拟滚动：长列表按需虚拟渲染、引用消息点击定位与不存在提示、加载更早记录', async () => {
    const user = userEvent.setup();
    render(<App />);

    const viewport = await screen.findByTestId('chat-viewport');
    await waitFor(() => {
      expect(within(viewport).getByText(/显示最近 120 条 \/ 共 620 条消息/)).toBeInTheDocument();
    });

    // 验证虚拟滚动：总共 120 条消息不会一次性全部塞进 DOM（远小于 120 个 msg-row-outer）
    const renderedMsgNodes = viewport.querySelectorAll('.msg-row-outer');
    expect(renderedMsgNodes.length).toBeGreaterThan(0);
    expect(renderedMsgNodes.length).toBeLessThan(80);

    // 点击不存在的远古引用消息 -> 弹出底部浮动提示胶囊
    const orphanQuote = within(viewport).getByText('不存在的远古消息XYZ');
    await user.click(orphanQuote);
    expect(
      await within(viewport).findByText('引用消息不在当前已加载窗口，或原消息不存在'),
    ).toBeInTheDocument();

    // 点击顶部「加载更早的 500 条消息」
    const loadOlderBtn = within(viewport).getByRole('button', { name: /加载更早的 500 条消息/ });
    await user.click(loadOlderBtn);
    await waitFor(() => {
      expect(within(viewport).getByText(/显示最近 121 条/)).toBeInTheDocument();
    });
  });

  it('3. 四栏可拖动侧栏：导航展开记忆持久化、双击分隔线复位默认宽度、右侧档案栏按需开合', async () => {
    const user = userEvent.setup();
    const { unmount } = render(<App />);

    const nav = await screen.findByTestId('nav-rail');
    expect(nav).toHaveClass('is-compact');

    // 展开左侧导航栏 -> 记住到 localStorage
    const panelLayoutKey = 'react-resizable-panels:wx-workbench-4col-v2';
    await user.click(screen.getByRole('button', { name: '展开导航侧栏' }));
    expect(nav).not.toHaveClass('is-compact');
    expect(localStorage.getItem('wx_workbench_nav_compact_v2')).toBe('0');
    // 分栏宽度是防抖（约 100ms）后才落盘的；等新宽度真正写进去再卸载，
    // 否则满载并行跑测试时会用旧的窄宽度重挂载，被 onResize 判回紧凑态（偶发失败）。
    await waitFor(() => {
      const saved = JSON.parse(localStorage.getItem(panelLayoutKey) || '{}') as Record<string, { layout?: number[] }>;
      const navSizes = Object.values(saved).map((entry) => entry?.layout?.[0] ?? 0);
      expect(navSizes.some((size) => size >= 14)).toBe(true);
    });

    // 卸载并重新挂载 App，验证宽度/展开偏好自动恢复
    unmount();
    render(<App />);
    const navAfterRemount = await screen.findByTestId('nav-rail');
    expect(navAfterRemount).not.toHaveClass('is-compact');

    // 双击左侧导航分隔条 -> 复位回紧凑默认宽度
    const navHandle = screen.getByTitle('拖动调整左侧导航宽度，双击恢复紧凑默认宽度');
    fireEvent.doubleClick(navHandle);
    expect(navAfterRemount).toHaveClass('is-compact');
    expect(localStorage.getItem('wx_workbench_nav_compact_v2')).toBe('1');

    // 展开右侧第四栏「档案」抽屉并验证可双击分隔线复位
    const archiveBtn = await screen.findByRole('button', { name: /档案/ });
    await user.click(archiveBtn);
    const drawer = await screen.findByTestId('inspector-drawer');
    expect(within(drawer).getByText('周五前交付初版方案')).toBeInTheDocument();

    const drawerHandle = screen.getByTitle('拖动调整右侧档案面板宽度，双击恢复默认宽度');
    fireEvent.doubleClick(drawerHandle);
    expect(drawer).toBeInTheDocument();
  });

  it('4. ⌘K 全局命令面板：跨页快捷键唤起、模糊搜群聊跳转、全文消息检索与跳功能页', async () => {
    const user = userEvent.setup();
    render(<App />);

    await screen.findByTestId('session-sidebar');

    // 按下 ⌘K 唤起命令面板
    fireEvent.keyDown(window, { key: 'k', metaKey: true });
    const cmdInput = await screen.findByPlaceholderText(
      '搜索好友、群聊、历史消息，或输入功能页名称...',
    );
    expect(cmdInput).toBeInTheDocument();

    // 输入满 2 个字触发全库消息检索
    await user.type(cmdInput, '预算审批');
    expect(await screen.findByText('年度预算审批方案已确认')).toBeInTheDocument();

    // 清空并选择跳转到「工作台设置与应用锁」功能页
    await user.clear(cmdInput);
    await user.type(cmdInput, '工作台设置');
    const settingsOption = await screen.findByText('工作台设置与应用锁');
    await user.click(settingsOption);

    expect(await screen.findByTestId('page-settings')).toBeInTheDocument();
  });

  it('5. 词云统计口径：默认只统计真实聊天并显示口径说明，可切换包含公众号/营销', async () => {
    const user = userEvent.setup();
    render(<App />);

    await screen.findByTestId('session-sidebar');
    await user.click(screen.getByRole('button', { name: '分析' }));

    const analyticsPage = await screen.findByTestId('page-analytics');
    await waitFor(() => {
      expect(within(analyticsPage).getByText('合作方案')).toBeInTheDocument();
      expect(within(analyticsPage).queryByText('公众号早报')).not.toBeInTheDocument();
    });

    const scopeNote = within(analyticsPage).getByTestId('wordcloud-scope-note');
    expect(scopeNote.textContent).toContain('仅统计真人群聊与真人私聊的纯文本消息');

    const mktTabs = within(analyticsPage).getAllByRole('tab', { name: '包含公众号/营销' });
    await user.click(mktTabs[0]);

    await waitFor(() => {
      expect(within(analyticsPage).getByText('公众号早报')).toBeInTheDocument();
      expect(within(analyticsPage).getByTestId('wordcloud-scope-note').textContent).toContain(
        '当前包含公众号/服务号推送',
      );
    });
  });

  it('6. 左上角多账号切换器：下拉展示双账号与已保存状态、一键切换即时刷新、向导与二次确认删除', async () => {
    const user = userEvent.setup();
    render(<App />);

    const sidebar = await screen.findByTestId('session-sidebar');
    await waitFor(() => {
      expect(within(sidebar).getByText('周明')).toBeInTheDocument();
    });

    // 1. 点击左上角账号切换器，查看双账号列表与钥匙已保存状态
    const trigger = screen.getByTestId('account-switcher-trigger');
    await user.click(trigger);

    const menu = await screen.findByTestId('account-switcher-menu');
    expect(within(menu).getByText('林晓')).toBeInTheDocument();
    expect(within(menu).getByText('演示小号')).toBeInTheDocument();
    expect(within(menu).getAllByText('已保存').length).toBeGreaterThanOrEqual(2);

    // 2. 点击切换到第二个账号「演示小号」，会话列表与聊天正文即时刷新为小号独立数据
    await user.click(within(menu).getByTestId('account-option-wxid_demo_alt_sub'));
    await waitFor(() => {
      expect(within(sidebar).getByText('小号合作方孙经理')).toBeInTheDocument();
      expect(within(sidebar).queryByText('周明')).not.toBeInTheDocument();
    });
    expect(await screen.findByText('小号合同尾款已结清，请查收电子回单')).toBeInTheDocument();

    // 3. 从切换器点击「添加账号（取钥匙向导）」，打开取钥匙向导且密钥输入框强制掩码
    await user.click(screen.getByTestId('account-switcher-trigger'));
    const menu2 = await screen.findByTestId('account-switcher-menu');
    await user.click(within(menu2).getByTestId('account-switcher-add-btn'));

    const wizard = await screen.findByTestId('key-setup-wizard-modal');
    const pwdInput = within(wizard).getByTestId('wizard-manual-key-input');
    expect(pwdInput).toHaveAttribute('type', 'password');
    await user.click(within(wizard).getByRole('button', { name: '关闭向导' }));

    // 4. 打开「管理账号与钥匙安全…」，验证删除账号必须经过二次确认弹窗并回切到剩余主号
    await user.click(screen.getByTestId('account-switcher-trigger'));
    const menu3 = await screen.findByTestId('account-switcher-menu');
    await user.click(within(menu3).getByTestId('account-switcher-manage-btn'));

    const managerModal = await screen.findByTestId('account-manager-modal');
    expect(within(managerModal).getByTestId('key-status-wxid_demo_alt_sub').textContent).toContain(
      '已保存',
    );
    await user.click(within(managerModal).getByTestId('delete-account-wxid_demo_alt_sub'));

    const confirmDialog = await screen.findByTestId('delete-account-confirm-dialog');
    expect(confirmDialog.textContent).toContain('绝不触碰或修改电脑微信客户端内的原始聊天数据');
    await user.click(within(confirmDialog).getByTestId('confirm-delete-account-btn'));

    await waitFor(() => {
      expect(within(sidebar).getByText('周明')).toBeInTheDocument();
    });
  });
});
