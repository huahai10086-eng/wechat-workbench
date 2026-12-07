/**
 * 仅开发模式使用的本地假后端（npm run dev 后在地址后加 ?mock=<场景>）。
 * 生产构建里 import.meta.env.DEV 为 false，这个文件不会被打进 web/dist。
 *
 * 场景：green（全绿）/ red（未授权 + 同步失败，可一键修复）/ mismatch（授权失配）
 *       / f2（微信登的是另一个号）/ warn（钥匙覆盖不全）/ unknown（检测中）/ broken（所有接口报未映射错误）
 * 主题：再加 &theme=dark 看深色。
 */
import type { HealthResponse } from '../types/health';

const FDA_URL = 'x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles';

type Scenario = 'green' | 'red' | 'mismatch' | 'f2' | 'warn' | 'unknown' | 'broken';

function iso(offsetMin = 0): string {
  const d = new Date(Date.now() - offsetMin * 60_000);
  const tz = -d.getTimezoneOffset();
  const sign = tz >= 0 ? '+' : '-';
  const pad = (n: number) => String(Math.floor(Math.abs(n))).padStart(2, '0');
  return (
    `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:00` +
    `${sign}${pad(tz / 60)}:${pad(tz % 60)}`
  );
}

const ACCOUNTS = [
  { wxid: 'wxid_demo_main', nickname: '演示主号', display_name: '演示主号' },
  { wxid: 'wxid_demo_alt', nickname: '演示小号', display_name: '演示小号' },
];

export function installHealthMock(raw: string): void {
  const scenario = (['green', 'red', 'mismatch', 'f2', 'warn', 'unknown', 'broken'].includes(raw) ? raw : 'green') as Scenario;
  const theme = new URLSearchParams(window.location.search).get('theme') === 'dark' ? 'dark' : 'light';

  const state = {
    fda: (scenario === 'red' ? 'missing' : scenario === 'mismatch' ? 'mismatch' : 'ok') as 'ok' | 'missing' | 'mismatch',
    syncBroken: scenario === 'red',
    activeWxid: 'wxid_demo_main',
    loggedInWxid: scenario === 'f2' ? 'wxid_demo_alt' : 'wxid_demo_main',
    lastSync: iso(3),
    fdaFixAt: 0,
  };

  const health = (): HealthResponse => {
    const now = iso();
    if (state.fdaFixAt && Date.now() > state.fdaFixAt) state.fda = 'ok';
    const unknown = scenario === 'unknown';
    const fdaBad = state.fda !== 'ok';
    const f2 = state.loggedInWxid !== state.activeWxid;
    const keyWarn = scenario === 'warn';
    const nick = (w: string) => ACCOUNTS.find((a) => a.wxid === w)?.nickname || '';
    const anyRed = fdaBad || state.syncBroken;
    const anyWarn = f2 || keyWarn;
    const hm = state.lastSync.slice(11, 16);
    return {
      version: '2.2.3',
      summary: {
        state: unknown ? 'unknown' : anyRed ? 'error' : anyWarn ? 'warn' : 'ok',
        title: unknown ? '正在检测…' : anyRed ? '有 1 项需要处理' : `已就绪 · 数据更新 ${hm}`,
        updated_at: now,
      },
      service: { state: 'ok', checked_at: now, port: 28765, pid: 4321 },
      wechat: {
        state: unknown ? 'unknown' : f2 ? 'warn' : 'ok',
        checked_at: now,
        logged_in_wxid: state.loggedInWxid,
        logged_in_nickname: nick(state.loggedInWxid),
        accounts_on_disk: ACCOUNTS.map((a) => ({ wxid: a.wxid, nickname: a.nickname })),
        actions: f2 ? [{ kind: 'switch_account', label: `看「${nick(state.loggedInWxid)}」的数据`, wxid: state.loggedInWxid }] : [],
      },
      active_account: { state: 'ok', checked_at: now, wxid: state.activeWxid, nickname: nick(state.activeWxid) },
      key: keyWarn
        ? {
            state: 'warn',
            checked_at: now,
            obtained_at: iso(60 * 24 * 9),
            covers_dbs: 6,
            total_dbs: 8,
            actions: [{ kind: 'get_key', label: '补取钥匙', primary: true }, { kind: 'none', label: '先这样用' }],
          }
        : { state: unknown ? 'unknown' : 'ok', checked_at: now, obtained_at: iso(60 * 24 * 9), covers_dbs: 8, total_dbs: 8 },
      permissions: {
        state: unknown ? 'unknown' : fdaBad ? 'error' : 'ok',
        checked_at: now,
        full_disk_access: !fdaBad,
        developer_tools: true,
        fda_state: unknown ? 'unknown' : state.fda,
        actions: fdaBad
          ? [{ kind: 'open_settings', label: '去开启完全磁盘访问', url: FDA_URL, primary: true }]
          : [],
      },
      sync: state.syncBroken
        ? {
            state: 'error',
            checked_at: now,
            title: '同步没成功：找不到你的数据位置',
            last_success_at: state.lastSync,
            last_error: { code: 'DATA_ROOT_NOT_FOUND' },
            messages: 128,
            actions: [
              { kind: 'repair_data_root', label: '一键修复数据路径', primary: true },
              { kind: 'export_diagnostics', label: '导出诊断' },
            ],
          }
        : { state: unknown ? 'unknown' : 'ok', checked_at: now, last_success_at: state.lastSync, last_error: null, messages: 128 },
      signing: { state: 'ok', checked_at: now, changed_since_last_run: false },
      data_root: '/Users/demo/Library/Application Support/微信数据工作台',
    };
  };

  const json = (data: unknown, status = 200) =>
    new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
  const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

  const statusObj = () => ({
    status: 'ok',
    account: state.activeWxid,
    account_wxid: state.activeWxid,
    current_account: state.activeWxid,
    account_name: ACCOUNTS.find((a) => a.wxid === state.activeWxid)?.display_name,
    accounts: ACCOUNTS.map((a) => ({ ...a, base_wxid: a.wxid, label: a.nickname, is_current: a.wxid === state.activeWxid, has_decrypted_data: true, key_saved: true })),
    needs_sync: false,
    tracked_databases: [],
    theme_mode: theme,
    accent_color: '#07c160',
  });

  const realFetch = window.fetch.bind(window);
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.href : input.url, window.location.origin);
    const path = url.pathname;
    if (!path.startsWith('/api/')) return realFetch(input, init);
    await sleep(80);

    if (scenario === 'broken' && path !== '/api/auth/status' && path !== '/api/health') {
      return json({ error: { code: 'SOMETHING_NEW', title: 'Traceback: EPERM errno 1', actions: [] } }, 500);
    }

    switch (path) {
      case '/api/auth/status':
        return json({ status: 'ok', auth_enabled: false, locked: false, has_password: false, touch_id: { available: false }, theme_mode: theme, accent_color: '#07c160' });
      case '/api/settings':
        return json({ status: 'ok', settings: { themeMode: theme, accentColor: '#07c160' } });
      case '/api/status':
        return json(statusObj());
      case '/api/accounts':
        return json({ ...statusObj(), count: ACCOUNTS.length });
      case '/api/health':
        return json(health());
      case '/api/actions/open':
        // 模拟：去系统设置打开开关后 6 秒生效
        state.fdaFixAt = Date.now() + 6000;
        return json({ ok: true });
      case '/api/repair/data_root':
        await sleep(1400);
        setTimeout(() => {
          state.syncBroken = false;
          state.lastSync = iso(0);
        }, 4000);
        return json({ ok: true, data_root: '/Users/demo/Library/Application Support/微信数据工作台', sync_started: true });
      case '/api/diagnostics/export':
        await sleep(900);
        return json({ ok: true, path: '/Users/demo/Desktop/工作台诊断-20261205-1234.zip' });
      case '/api/accounts/switch': {
        const body = init?.body ? JSON.parse(String(init.body)) : {};
        state.activeWxid = String(body.wxid || state.activeWxid);
        return json({ status: 'ok', current_account: state.activeWxid, account_info: ACCOUNTS.find((a) => a.wxid === state.activeWxid), workbench_status: statusObj(), initial_sessions: [] });
      }
      case '/api/sessions':
        return json({ status: 'ok', sessions: [] });
      default:
        return json({ status: 'ok' });
    }
  };
  // eslint-disable-next-line no-console
  console.info(`[dev mock] health scenario = ${scenario}`);
}
