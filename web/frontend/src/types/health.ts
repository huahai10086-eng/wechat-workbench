/** GET /api/health 契约（并行开发契约第二节 + 第六节集成人补充）。前端只读，不推断状态。 */

export type HealthState = 'ok' | 'warn' | 'error' | 'unknown';

export type HealthActionKind =
  | 'open_settings'
  | 'open_wechat'
  | 'switch_account'
  | 'repair_data_root'
  | 'get_key'
  | 'retry'
  | 'export_diagnostics'
  | 'none';

export interface HealthAction {
  kind: HealthActionKind;
  label: string;
  url?: string;
  wxid?: string;
  primary?: boolean;
}

/** 每个维度公共字段（第六节第 1 条）；title/detail/actions 为后端可选下发的文案与按钮。 */
export interface HealthDimensionBase {
  state?: HealthState;
  checked_at?: string | null;
  title?: string | null;
  detail?: string | null;
  code?: string | null;
  actions?: unknown;
}

export interface HealthAccountRef {
  wxid?: string | null;
  nickname?: string | null;
  alias?: string | null;
  last_db_write_at?: string | null;
}

export interface HealthResponse {
  version?: string | null;
  summary?: { state?: HealthState; title?: string | null; updated_at?: string | null } | null;
  service?: (HealthDimensionBase & { port?: number | null; pid?: number | null }) | null;
  wechat?:
    | (HealthDimensionBase & {
        logged_in_wxid?: string | null;
        logged_in_nickname?: string | null;
        accounts_on_disk?: HealthAccountRef[] | null;
      })
    | null;
  active_account?: (HealthDimensionBase & { wxid?: string | null; nickname?: string | null }) | null;
  key?:
    | (HealthDimensionBase & {
        obtained_at?: string | null;
        covers_dbs?: number | null;
        total_dbs?: number | null;
      })
    | null;
  permissions?:
    | (HealthDimensionBase & {
        full_disk_access?: boolean | null;
        developer_tools?: boolean | null;
        fda_state?: 'ok' | 'missing' | 'mismatch' | 'unknown' | null;
      })
    | null;
  sync?:
    | (HealthDimensionBase & {
        last_success_at?: string | null;
        last_error?: unknown;
        messages?: number | null;
      })
    | null;
  signing?: (HealthDimensionBase & { changed_since_last_run?: boolean | null }) | null;
  data_root?: string | null;
}

export type HealthDimensionId = 'wechat' | 'key' | 'permissions' | 'service' | 'sync' | 'signing';

export interface RepairDataRootResponse {
  ok?: boolean;
  data_root?: string;
  sync_started?: boolean;
}

export interface DiagnosticsExportResponse {
  ok?: boolean;
  path?: string;
}
