import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { ApiError, apiGet, apiPost, errorMessage } from '../api/client';
import { GENERIC_ERROR_TITLE, explainErrorBody, isSafeUserText } from '../api/errors';
import type { HealthResponse } from '../types/health';

const NOW = new Date();
const pad = (n: number) => String(n).padStart(2, '0');
const isoAt = (h: number, m: number) => {
  const d = new Date(NOW);
  d.setHours(h, m, 0, 0);
  return d.toISOString();
};

function baseHealth(): HealthResponse {
  const t = isoAt(12, 34);
  return {
    version: '2.2.3',
    summary: { state: 'ok', title: '已就绪 · 数据更新 12:34', updated_at: t },
    service: { state: 'ok', checked_at: t, port: 28765, pid: 1 },
    wechat: {
      state: 'ok',
      checked_at: t,
      logged_in_wxid: 'wxid_demo_main',
      logged_in_nickname: '演示主号',
      accounts_on_disk: [
        { wxid: 'wxid_demo_main', nickname: '演示主号' },
        { wxid: 'wxid_demo_alt', nickname: '演示小号' },
      ],
    },
    active_account: { state: 'ok', checked_at: t, wxid: 'wxid_demo_main', nickname: '演示主号' },
    key: { state: 'ok', checked_at: t, obtained_at: t, covers_dbs: 8, total_dbs: 8 },
    permissions: { state: 'ok', checked_at: t, full_disk_access: true, developer_tools: true, fda_state: 'ok' },
    sync: { state: 'ok', checked_at: t, last_success_at: t, last_error: null, messages: 128 },
    signing: { state: 'ok', checked_at: t },
    data_root: '/Users/x/data',
  };
}

interface MockCtl {
  health: HealthResponse;
  calls: { path: string; body: Record<string, unknown> }[];
  fetch: ReturnType<typeof vi.fn>;
}

function installFetch(health: HealthResponse, overrides: Record<string, (body: Record<string, unknown>) => Response> = {}): MockCtl {
  const ctl: MockCtl = { health, calls: [], fetch: vi.fn() };
  const json = (data: unknown, status = 200) =>
    new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
  ctl.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const raw = typeof input === 'string' ? input : input.toString();
    const path = new URL(raw, 'http://127.0.0.1:28798').pathname;
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {};
    ctl.calls.push({ path, body });
    if (overrides[path]) return overrides[path](body);
    switch (path) {
      case '/api/auth/status':
        return json({ status: 'ok', auth_enabled: false, locked: false, has_password: false, touch_id: { available: false } });
      case '/api/status':
        return json({
          status: 'ok',
          current_account: 'wxid_demo_main',
          account_wxid: 'wxid_demo_main',
          accounts: [
            { wxid: 'wxid_demo_main', display_name: '演示主号', nickname: '演示主号', is_current: true },
            { wxid: 'wxid_demo_alt', display_name: '演示小号', nickname: '演示小号', is_current: false },
          ],
          needs_sync: false,
        });
      case '/api/health':
        return json(ctl.health);
      case '/api/accounts/switch':
        return json({ status: 'ok', current_account: body.wxid, account_info: { wxid: body.wxid, display_name: '演示小号' } });
      case '/api/actions/open':
        return json({ ok: true });
      case '/api/repair/data_root':
        return json({ ok: true, data_root: '/Users/x/data', sync_started: false });
      case '/api/diagnostics/export':
        return json({ ok: true, path: '/Users/someone/Desktop/工作台诊断-20261205-1234.zip' });
      default:
        return json({ status: 'ok' });
    }
  });
  vi.stubGlobal('fetch', ctl.fetch);
  return ctl;
}

const healthCalls = (ctl: MockCtl) => ctl.calls.filter((c) => c.path === '/api/health').length;

describe('统一错误展示', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('已映射的 code 只显示 title 和 actions', () => {
    const r = explainErrorBody({
      error: {
        code: 'DATA_ROOT_NOT_FOUND',
        title: '找不到你的数据位置',
        actions: [{ kind: 'repair_data_root', label: '一键修复数据路径' }, { kind: 'weird', label: '乱来' }],
      },
    });
    expect(r.title).toBe('找不到你的数据位置');
    expect(r.actions.map((a) => a.kind)).toEqual(['repair_data_root']);
  });

  it('不认识的 code、带异常原文的 title、旧接口原始字符串一律走通用文案', () => {
    expect(explainErrorBody({ error: { code: 'NEW_THING', title: '新问题' } }).title).toBe(GENERIC_ERROR_TITLE);
    expect(explainErrorBody({ error: { code: 'DB_LOCKED', title: 'Traceback (most recent call last)' } }).title).toBe(
      GENERIC_ERROR_TITLE,
    );
    expect(explainErrorBody({ error: "[Errno 1] Operation not permitted: '/Users/x'" }).title).toBe(GENERIC_ERROR_TITLE);
    expect(explainErrorBody({ error: '数据库读取失败: database is locked' }).title).toBe(GENERIC_ERROR_TITLE);
    expect(explainErrorBody({ error: '密码不正确' }).title).toBe('密码不正确');
    expect(isSafeUserText('undefined')).toBe(false);
    expect(isSafeUserText('null 值')).toBe(false);
  });

  it('没配 AI 密钥：AI 问答给出“填自己的接口 / 用 Agent 读本机接口”的明确指引，不报“出了点问题”', async () => {
    const body = {
      error: {
        code: 'AI_NOT_CONFIGURED',
        title: 'AI 问答需要在设置里填你自己的 AI 接口',
        detail: '也可以用 Workbuddy/Claude 等 Agent 通过本机接口直接读取',
        actions: [],
      },
    };
    const r = explainErrorBody(body);
    expect(r.known).toBe(true);
    expect(r.code).toBe('AI_NOT_CONFIGURED');
    expect(r.title).toBe('AI 问答需要在设置里填你自己的 AI 接口');
    expect(r.detail).toBe('也可以用 Workbuddy/Claude 等 Agent 通过本机接口直接读取');
    // 补充说明同样挡掉异常原文
    expect(
      explainErrorBody({ error: { ...body.error, detail: 'RuntimeError: keychain /Users/x 读取失败' } }).detail,
    ).toBeUndefined();

    installFetch(baseHealth(), {
      '/api/agent/ask': () => new Response(JSON.stringify(body), { status: 412 }),
    });
    const err = await apiPost('/api/agent/ask', { question: '最近谁找过我' }).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    const msg = errorMessage(err, '这次提问没完成，稍后再试一次');
    expect(msg).toBe('AI 问答需要在设置里填你自己的 AI 接口\n也可以用 Workbuddy/Claude 等 Agent 通过本机接口直接读取');
    expect(msg).not.toContain(GENERIC_ERROR_TITLE);
  });

  it('接口 500 / 非 JSON 时 ApiError 的 message 不含 code 与原文', async () => {
    installFetch(baseHealth(), {
      '/api/x': () => new Response('<html>Internal Server Error</html>', { status: 500 }),
      '/api/y': () =>
        new Response(JSON.stringify({ error: { code: 'FDA_DENIED', title: '权限失效了，需要重新授权一次', actions: [] } }), {
          status: 403,
        }),
    });
    const e1 = await apiGet('/api/x').catch((e) => e);
    expect(e1).toBeInstanceOf(ApiError);
    expect(e1.message).toBe(GENERIC_ERROR_TITLE);
    const e2 = await apiGet('/api/y').catch((e) => e);
    expect(e2.message).toBe('权限失效了，需要重新授权一次');
    expect(e2.message).not.toContain('FDA_DENIED');
  });
});

describe('顶部体检条', () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => {
    vi.unstubAllGlobals();
    sessionStorage.clear();
    delete (window as unknown as { webkit?: unknown }).webkit;
  });

  it('全绿收成一行显示 summary.title，点开展开六维，且不轮询', async () => {
    const ctl = installFetch(baseHealth());
    render(<App />);
    const summary = await screen.findByTestId('health-summary');
    expect(summary).toHaveTextContent('已就绪 · 数据更新 12:34');
    expect(screen.queryByTestId('health-chip-key')).toBeNull();
    fireEvent.click(summary);
    for (const id of ['wechat', 'key', 'permissions', 'service', 'sync', 'signing']) {
      expect(screen.getByTestId(`health-chip-${id}`)).toBeInTheDocument();
    }
    const before = healthCalls(ctl);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 3400));
    });
    expect(healthCalls(ctl)).toBe(before);
  }, 10000);

  it('有红项：红项排最左、F1 未授权卡自动展开、每 3 秒轮询，转绿后停', async () => {
    const h = baseHealth();
    h.summary = { state: 'error', title: '有 1 项需要处理', updated_at: h.summary!.updated_at };
    h.permissions = { ...h.permissions!, state: 'error', fda_state: 'missing', full_disk_access: false };
    const ctl = installFetch(h);
    render(<App />);
    const chips = await screen.findAllByRole('listitem');
    expect(chips[0]).toHaveAttribute('data-testid', 'health-chip-permissions');
    expect(chips[0]).toHaveAttribute('data-state', 'error');
    const card = await screen.findByTestId('health-card-permissions');
    expect(card).toHaveAttribute('data-fda-state', 'missing');
    expect(within(card).getByText('完全磁盘访问还没开启')).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: '去开启完全磁盘访问' })).toBeInTheDocument();

    const before = healthCalls(ctl);
    await waitFor(() => expect(healthCalls(ctl)).toBeGreaterThan(before), { timeout: 4000 });

    // 后端转绿后停止轮询
    ctl.health = baseHealth();
    await waitFor(() => expect(screen.getByTestId('health-summary')).toBeInTheDocument(), { timeout: 4000 });
    const settled = healthCalls(ctl);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 3400));
    });
    expect(healthCalls(ctl)).toBe(settled);
  }, 15000);

  it('F1 失配卡明写先删旧条目再加新的，按钮优先走原生桥', async () => {
    const h = baseHealth();
    h.summary = { state: 'error', title: '有 1 项需要处理' };
    h.permissions = { ...h.permissions!, state: 'error', fda_state: 'mismatch', full_disk_access: false };
    const ctl = installFetch(h);
    const postMessage = vi.fn();
    (window as unknown as { webkit: unknown }).webkit = { messageHandlers: { workbench: { postMessage } } };
    render(<App />);
    const card = await screen.findByTestId('health-card-permissions');
    expect(card).toHaveTextContent('先删旧条目再加新的');
    expect(card).toHaveTextContent('先在列表里删掉旧的「微信数据工作台」，再把新的拖进去');
    fireEvent.click(within(card).getByRole('button', { name: '去重新授权' }));
    await waitFor(() => expect(postMessage).toHaveBeenCalled());
    expect(postMessage.mock.calls[0][0]).toMatchObject({ kind: 'open_settings' });
    expect(String(postMessage.mock.calls[0][0].url)).toContain('Privacy_AllFiles');
    expect(ctl.calls.some((c) => c.path === '/api/actions/open')).toBe(false);
  });

  it('F1 失配：后端给了 title/detail/actions 就原样用，「稍后」作次按钮', async () => {
    const h = baseHealth();
    h.summary = { state: 'error', title: '权限失效了，需要重新授权一次' };
    h.permissions = {
      ...h.permissions!,
      state: 'error',
      fda_state: 'mismatch',
      code: 'FDA_MISMATCH',
      title: '后端标题：权限要重新授权',
      detail: '新版换了签名，系统把旧的授权作废了，原来的数据不受影响。先在列表里删掉旧的「微信数据工作台」，再把新的拖进去。',
      actions: [
        { kind: 'open_settings', label: '去开启完全磁盘访问', primary: true, url: 'x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles' },
        { kind: 'none', label: '稍后' },
      ],
    };
    h.signing = { state: 'warn', title: '签名变化，需重新授权', code: 'FDA_MISMATCH', checked_at: h.signing!.checked_at };
    installFetch(h);
    render(<App />);
    const card = await screen.findByTestId('health-card-permissions');
    expect(card).toHaveTextContent('后端标题：权限要重新授权');
    expect(card).not.toHaveTextContent('权限失效了，需要重新授权一次');
    expect(card).toHaveTextContent('新版换了签名，系统把旧的授权作废了，原来的数据不受影响。');
    expect(card).toHaveTextContent('先在列表里删掉旧的「微信数据工作台」，再把新的拖进去。');
    // 不再混入前端兜底文案和兜底按钮
    expect(card).not.toHaveTextContent('打开开关后回到这里，会自动变绿。');
    expect(within(card).queryByRole('button', { name: '去重新授权' })).toBeNull();
    const buttons = within(card).getAllByRole('button').map((b) => b.textContent);
    expect(buttons).toEqual(['去开启完全磁盘访问', '稍后']);
    expect(within(card).getByRole('button', { name: '稍后' })).toHaveClass('hb-btn-ghost');
    expect(within(card).getByRole('button', { name: '去开启完全磁盘访问' })).toHaveClass('hb-btn-primary');
    // 版本项是黄色，显示后端文案
    const signing = screen.getByTestId('health-chip-signing');
    expect(signing).toHaveAttribute('data-state', 'warn');
    expect(signing).toHaveTextContent('签名变化，需重新授权');
  });

  it('F1 后端只给了标题、缺 detail/actions 时用前端兜底说明和按钮', async () => {
    const h = baseHealth();
    h.summary = { state: 'error', title: '有 1 项需要处理' };
    h.permissions = { ...h.permissions!, state: 'error', fda_state: 'missing', title: '后端：还没开完全磁盘访问' };
    installFetch(h);
    render(<App />);
    const card = await screen.findByTestId('health-card-permissions');
    expect(card).toHaveTextContent('后端：还没开完全磁盘访问');
    expect(card).toHaveTextContent('开启后才能读到本机聊天记录，只读、不上传。');
    expect(within(card).getByRole('button', { name: '去开启完全磁盘访问' })).toBeInTheDocument();
  });

  it('没有原生桥时 open_settings 回落 POST /api/actions/open', async () => {
    const h = baseHealth();
    h.summary = { state: 'error', title: '有 1 项需要处理' };
    h.permissions = { ...h.permissions!, state: 'error', fda_state: 'missing' };
    const ctl = installFetch(h);
    render(<App />);
    const card = await screen.findByTestId('health-card-permissions');
    fireEvent.click(within(card).getByRole('button', { name: '去开启完全磁盘访问' }));
    await waitFor(() => expect(ctl.calls.some((c) => c.path === '/api/actions/open')).toBe(true));
    const call = ctl.calls.find((c) => c.path === '/api/actions/open')!;
    expect(call.body.kind).toBe('open_settings');
  });

  it('F2 黄条：用昵称说明，一键切换调 /api/accounts/switch；知道了本次收起', async () => {
    const h = baseHealth();
    h.summary = { state: 'warn', title: '有 1 项需要留意' };
    h.wechat = { ...h.wechat!, state: 'warn', logged_in_wxid: 'wxid_demo_alt', logged_in_nickname: '演示小号' };
    const ctl = installFetch(h);
    render(<App />);
    const banner = await screen.findByTestId('health-f2-banner');
    expect(banner).toHaveTextContent('你的微信现在登的是「演示小号」，「演示主号」不会更新');
    // 不自动切
    expect(ctl.calls.some((c) => c.path === '/api/accounts/switch')).toBe(false);
    fireEvent.click(within(banner).getByRole('button', { name: '看「演示小号」的数据' }));
    await waitFor(() => expect(ctl.calls.some((c) => c.path === '/api/accounts/switch')).toBe(true));
    expect(ctl.calls.find((c) => c.path === '/api/accounts/switch')!.body.wxid).toBe('wxid_demo_alt');

    fireEvent.click(within(screen.getByTestId('health-f2-banner')).getByRole('button', { name: '知道了' }));
    await waitFor(() => expect(screen.queryByTestId('health-f2-banner')).toBeNull());
  });

  it('注册 window.__workbenchRefreshHealth，调用即刷新', async () => {
    const ctl = installFetch(baseHealth());
    render(<App />);
    await screen.findByTestId('health-summary');
    expect(typeof window.__workbenchRefreshHealth).toBe('function');
    const before = healthCalls(ctl);
    act(() => window.__workbenchRefreshHealth!());
    await waitFor(() => expect(healthCalls(ctl)).toBe(before + 1));
    act(() => {
      window.dispatchEvent(new Event('focus'));
    });
    await waitFor(() => expect(healthCalls(ctl)).toBe(before + 2));
  });

  it('一键修复数据路径：调接口并刷新 health；诊断导出提示保存位置', async () => {
    const h = baseHealth();
    h.summary = { state: 'error', title: '有 1 项需要处理' };
    h.sync = {
      ...h.sync!,
      state: 'error',
      title: '同步没成功：找不到你的数据位置',
      actions: [
        { kind: 'repair_data_root', label: '一键修复数据路径', primary: true },
        { kind: 'export_diagnostics', label: '导出诊断' },
      ],
    };
    const ctl = installFetch(h);
    render(<App />);
    fireEvent.click(await screen.findByTestId('health-chip-sync'));
    const card = await screen.findByTestId('health-card-sync');
    expect(card).toHaveTextContent('同步没成功：找不到你的数据位置');
    fireEvent.click(within(card).getByRole('button', { name: '导出诊断' }));
    expect(await screen.findByText('诊断包已保存到桌面「工作台诊断-20261205-1234.zip」')).toBeInTheDocument();

    fireEvent.click(await screen.findByTestId('health-chip-sync'));
    const card2 = await screen.findByTestId('health-card-sync');
    const before = healthCalls(ctl);
    fireEvent.click(within(card2).getByRole('button', { name: '一键修复数据路径' }));
    await waitFor(() => expect(ctl.calls.some((c) => c.path === '/api/repair/data_root')).toBe(true));
    await waitFor(() => expect(healthCalls(ctl)).toBeGreaterThan(before));
  });

  it('D1：修复后同步时间一更新就收起进度胶囊并立刻刷新会话列表', async () => {
    const h = baseHealth();
    h.summary = { state: 'error', title: '有 1 项需要处理' };
    h.sync = {
      ...h.sync!,
      state: 'error',
      title: '同步没成功：找不到你的数据位置',
      last_success_at: '',
      actions: [{ kind: 'repair_data_root', label: '一键修复数据路径', primary: true }],
    };
    let sessionsReady = false;
    const ctl = installFetch(h, {
      '/api/repair/data_root': () => {
        // 后端修好后 1 秒内同步完成
        setTimeout(() => {
          ctl.health = baseHealth();
          sessionsReady = true;
        }, 300);
        return new Response(JSON.stringify({ ok: true, data_root: '/Users/x/data', sync_started: true }), { status: 200 });
      },
      '/api/sessions': () =>
        new Response(
          JSON.stringify({
            status: 'ok',
            sessions: sessionsReady
              ? [{ username: 'wxid_demo_contact', display_name: '演示联系人', summary: '好的', timestamp: 1764800500, last_time: '2026-12-05 09:20:00', unread_count: 0, is_chatroom: false }]
              : [],
          }),
          { status: 200 },
        ),
    });
    render(<App />);
    fireEvent.click(await screen.findByTestId('health-chip-sync'));
    const card = await screen.findByTestId('health-card-sync');
    const t0 = Date.now();
    fireEvent.click(within(card).getByRole('button', { name: '一键修复数据路径' }));
    await waitFor(() => expect(screen.getAllByText('演示联系人').length).toBeGreaterThan(0), { timeout: 4000 });
    expect(Date.now() - t0).toBeLessThan(3500);
    await waitFor(() => expect(screen.getByTestId('health-repair-progress')).toHaveTextContent('数据位置已修好'));
  }, 10000);

  it('kind=none 的「稍后」按钮只收起详情卡', async () => {
    const h = baseHealth();
    h.summary = { state: 'error', title: '有 1 项需要处理' };
    h.permissions = {
      ...h.permissions!,
      state: 'error',
      fda_state: 'mismatch',
      actions: [
        { kind: 'open_settings', label: '去开启完全磁盘访问', url: 'x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles', primary: true },
        { kind: 'none', label: '稍后' },
      ],
    };
    const ctl = installFetch(h);
    render(<App />);
    const card = await screen.findByTestId('health-card-permissions');
    const before = ctl.calls.length;
    fireEvent.click(within(card).getByRole('button', { name: '稍后' }));
    await waitFor(() => expect(screen.queryByTestId('health-card-permissions')).toBeNull());
    expect(ctl.calls.slice(before).some((c) => c.path === '/api/actions/open')).toBe(false);
  });

  it('旧后端没有 /api/health 时整条隐藏', async () => {
    installFetch(baseHealth(), {
      '/api/health': () => new Response(JSON.stringify({ error: 'not found' }), { status: 404 }),
    });
    render(<App />);
    await screen.findByTestId('workbench-shell');
    await act(async () => {
      await new Promise((r) => setTimeout(r, 300));
    });
    expect(screen.queryByTestId('health-bar')).toBeNull();
  });
});

void pad;
