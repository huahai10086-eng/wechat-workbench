/**
 * 体检条的展示模型：状态一律取后端给的 state，这里只负责把字段排成一句人话。
 */
import { normalizeActions } from '../../api/errors';
import type {
  HealthAction,
  HealthDimensionBase,
  HealthDimensionId,
  HealthResponse,
  HealthState,
} from '../../types/health';

export const DIMENSION_ORDER: HealthDimensionId[] = ['wechat', 'key', 'permissions', 'service', 'sync', 'signing'];

export const DIMENSION_LABEL: Record<HealthDimensionId, string> = {
  wechat: '微信账号',
  key: '钥匙',
  permissions: '权限',
  service: '服务',
  sync: '同步',
  signing: '版本',
};

const STATE_RANK: Record<HealthState, number> = { error: 0, warn: 1, unknown: 2, ok: 3 };

export interface DimensionView {
  id: HealthDimensionId;
  label: string;
  state: HealthState;
  text: string;
  detail: string;
  time: string;
  actions: HealthAction[];
  /** 后端是否自己给了 title / detail / actions（给了就原样用，前端文案只作兜底）。 */
  fromBackend: { title: boolean; detail: boolean; actions: boolean };
}

const RAW_STATUS_TEXT = /traceback|exception|errno|eperm|eacces|enoent|\bnull\b|\bundefined\b|error:|stack|0x[0-9a-f]{4,}/i;

/** 后端给的状态文案：含昵称、端口等英文数字是正常的，只拦异常原文。 */
export function displayableStatusText(text: unknown, maxLen = 60): string {
  if (typeof text !== 'string') return '';
  const s = text.trim();
  if (!s || s.length > maxLen || RAW_STATUS_TEXT.test(s)) return '';
  return s;
}

function normState(v: unknown): HealthState {
  return v === 'ok' || v === 'warn' || v === 'error' || v === 'unknown' ? v : 'unknown';
}

function dimensionOf(h: HealthResponse, id: HealthDimensionId): HealthDimensionBase | null {
  const d = (h as Record<string, unknown>)[id];
  if (!d || typeof d !== 'object') return null;
  const obj = d as HealthDimensionBase;
  return 'state' in obj ? obj : null;
}

function parseTime(iso?: string | null): Date | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

const pad = (n: number) => String(n).padStart(2, '0');

/** 今天的只写 12:34，其它写 11-26 12:34。 */
export function formatClock(iso?: string | null, now: Date = new Date()): string {
  const d = parseTime(iso);
  if (!d) return '';
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const sameDay =
    d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
  return sameDay ? hm : `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${hm}`;
}

export function formatDay(iso?: string | null): string {
  const d = parseTime(iso);
  return d ? `${pad(d.getMonth() + 1)}-${pad(d.getDate())}` : '';
}

function formatCount(n?: number | null): string {
  if (typeof n !== 'number' || !Number.isFinite(n) || n <= 0) return '';
  if (n >= 10000) return `${(n / 10000).toFixed(1).replace(/\.0$/, '')} 万条`;
  return `${n} 条`;
}

function joinDot(...parts: string[]): string {
  return parts.filter(Boolean).join(' · ');
}

export function accountName(h: HealthResponse | null, which: 'logged_in' | 'active'): string {
  if (!h) return '';
  if (which === 'logged_in') {
    const wxid = h.wechat?.logged_in_wxid || '';
    const disk = (h.wechat?.accounts_on_disk || []).find((a) => a && a.wxid === wxid);
    return displayableStatusText(h.wechat?.logged_in_nickname) || displayableStatusText(disk?.nickname) || '另一个账号';
  }
  const wxid = h.active_account?.wxid || '';
  const disk = (h.wechat?.accounts_on_disk || []).find((a) => a && a.wxid === wxid);
  return displayableStatusText(h.active_account?.nickname) || displayableStatusText(disk?.nickname) || '当前账号';
}

/** F2：契约规定的唯一触发条件（两边都有值且不相等）。 */
export function isAccountMismatch(h: HealthResponse | null): boolean {
  const logged = String(h?.wechat?.logged_in_wxid || '').trim();
  const active = String(h?.active_account?.wxid || '').trim();
  return Boolean(logged && active && logged !== active);
}

function fallbackText(h: HealthResponse, id: HealthDimensionId, state: HealthState): string {
  if (state === 'unknown') return '检测中…';
  switch (id) {
    case 'wechat':
      if (state === 'ok')
        return joinDot(accountName(h, 'active'), h.sync?.last_success_at ? `数据更新 ${formatClock(h.sync.last_success_at)}` : '');
      if (state === 'warn') return `微信现在登的是「${accountName(h, 'logged_in')}」`;
      return '没检测到已登录的微信';
    case 'key': {
      if (state === 'ok') return joinDot('已配置', h.key?.obtained_at ? `${formatDay(h.key.obtained_at)} 获取` : '');
      const covers = h.key?.covers_dbs;
      const total = h.key?.total_dbs;
      if (state === 'warn')
        return typeof covers === 'number' && typeof total === 'number' && total > 0
          ? `只覆盖 ${covers}/${total} 个库`
          : '只覆盖部分库';
      return '还没有钥匙';
    }
    case 'permissions': {
      if (state === 'ok') return '完全磁盘访问已开启';
      if (state === 'warn') return '开发者工具权限未开，取钥匙时才要';
      const fda = h.permissions?.fda_state;
      if (fda === 'mismatch') return '授权失配，需要重新授权一次';
      return '完全磁盘访问还没开启';
    }
    case 'service':
      if (state === 'ok') return joinDot('运行中', h.service?.port ? String(h.service.port) : '');
      if (state === 'warn') return '响应有点慢';
      return '后台服务没启动';
    case 'sync':
      if (state === 'ok')
        return joinDot(
          h.sync?.last_success_at ? `${formatClock(h.sync.last_success_at)} 同步成功` : '同步正常',
          formatCount(h.sync?.messages),
        );
      if (state === 'warn') return '超过一天没同步了';
      return '同步没成功';
    case 'signing':
      if (state === 'ok') return h.version ? `${h.version}` : '签名未变';
      if (state === 'warn') return '有新版本可以更新';
      return '签名变了，需要重新授权';
    default:
      return '';
  }
}

function fallbackDetail(id: HealthDimensionId, state: HealthState): string {
  if (state === 'ok' || state === 'unknown') return '';
  switch (id) {
    case 'wechat':
      return state === 'error' ? '打开微信并登录后，这里会自动变绿。' : '';
    case 'key':
      return state === 'error' ? '钥匙只在本机使用，不上传，取一次就好。' : '部分页面会是空的，补取一次就好。';
    case 'sync':
      return state === 'error' ? '自动修好的话这里会变绿；还不行就点下面。' : '';
    case 'service':
      return state === 'error' ? '重新打开工作台通常就能恢复。' : '';
    case 'signing':
      return state === 'error' ? '系统把旧授权作废了，数据不受影响。' : '';
    default:
      return '';
  }
}

export function collectDimensions(h: HealthResponse | null): DimensionView[] {
  if (!h) return [];
  const out: DimensionView[] = [];
  for (const id of DIMENSION_ORDER) {
    const d = dimensionOf(h, id);
    if (!d) continue;
    const state = normState(d.state);
    const backendTitle = displayableStatusText(d.title);
    const backendDetail = displayableStatusText(d.detail, 120);
    const actions = normalizeActions(d.actions);
    out.push({
      id,
      label: DIMENSION_LABEL[id],
      state,
      text: backendTitle || fallbackText(h, id, state),
      detail: backendDetail || fallbackDetail(id, state),
      time: formatClock(d.checked_at),
      actions,
      fromBackend: { title: Boolean(backendTitle), detail: Boolean(backendDetail), actions: actions.length > 0 },
    });
  }
  return out;
}

/** 红项最左，其次黄、灰，绿最后；同级保持固定顺序。 */
export function sortDimensions(dims: DimensionView[]): DimensionView[] {
  return dims
    .map((d, i) => ({ d, i }))
    .sort((a, b) => STATE_RANK[a.d.state] - STATE_RANK[b.d.state] || a.i - b.i)
    .map((x) => x.d);
}

export function hasRedDimension(h: HealthResponse | null): boolean {
  if (!h) return false;
  if (h.summary?.state === 'error') return true;
  return collectDimensions(h).some((d) => d.state === 'error');
}

export function hasIssue(h: HealthResponse | null): boolean {
  if (!h) return false;
  if (h.summary?.state === 'error' || h.summary?.state === 'warn') return true;
  return collectDimensions(h).some((d) => d.state === 'error' || d.state === 'warn');
}

export function summaryState(h: HealthResponse | null): HealthState {
  if (!h) return 'unknown';
  if (h.summary?.state) return normState(h.summary.state);
  const dims = collectDimensions(h);
  if (!dims.length) return 'unknown';
  return sortDimensions(dims)[0].state;
}

export function summaryTitle(h: HealthResponse | null): string {
  const t = displayableStatusText(h?.summary?.title);
  if (t) return t;
  return summaryState(h) === 'unknown' ? '正在检测…' : '已就绪';
}

/** 后端说明按句拆成最多 2 行（详情卡总共 ≤5 行）。 */
export function detailLines(detail: string): string[] {
  if (!detail) return [];
  const parts = detail.match(/[^。！？]+[。！？]?/g) || [detail];
  const lines = parts.map((p) => p.trim()).filter(Boolean);
  if (lines.length <= 2) return lines;
  return [lines[0], lines.slice(1).join('')];
}

/** 详情卡必须有按钮：后端没给就放一个「重新检测」。 */
export function cardActions(view: DimensionView): HealthAction[] {
  // kind=none（如「稍后」）保留为次按钮，点了只收起详情卡；但不能是唯一的按钮
  const acts = view.actions.slice(0, 3);
  if (acts.some((a) => a.kind !== 'none')) return acts;
  return [{ kind: 'retry', label: '重新检测', primary: view.state !== 'ok' }];
}
