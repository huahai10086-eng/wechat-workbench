export type ThemeMode = 'light' | 'dark' | 'system';

export type NavViewId =
  | 'chat'
  | 'agent'
  | 'moments'
  | 'inbox'
  | 'contacts'
  | 'resources'
  | 'analytics'
  | 'annual'
  | 'footprint'
  | 'export'
  | 'settings';

export interface AuthStatusResponse {
  status: string;
  auth_enabled: boolean;
  use_touch_id: boolean;
  has_password: boolean;
  locked: boolean;
  touch_id: {
    available: boolean;
    detail?: string;
    reason?: string;
  };
  theme_mode: ThemeMode;
  accent_color: string;
}

export interface TrackedDatabaseItem {
  name?: string;
  db_name?: string;
  needs_sync?: boolean;
  size_bytes?: number;
}

export interface AccountItem {
  wxid: string;
  base_wxid: string;
  label: string;
  nickname: string;
  alias?: string;
  display_name: string;
  avatar_url: string;
  last_sync_at: string;
  is_current: boolean;
  is_legacy_root?: boolean;
  db_path?: string;
  decrypted_dir?: string;
  exports_dir?: string;
  has_decrypted_data: boolean;
  key_saved: boolean;
  key_status_label: '已保存' | '未保存' | string;
  key_storage: 'keychain' | 'config_0600' | 'missing' | string;
  key_storage_label: string;
  key_service?: string;
  key_warning?: string;
}

export interface DiscoveredLocalAccount {
  myWxid: string;
  dbPath: string;
  dbCount: number;
  latestActive: string;
  already_added?: boolean;
  key_saved?: boolean;
  key_valid?: boolean;
  key_storage?: string;
  nickname?: string;
  alias?: string;
  avatar_url?: string;
  display_name?: string;
}

export interface AccountsPreflightResponse {
  status: string;
  config_exists: boolean;
  config_ready: boolean;
  config_detail: string;
  configured_wxid: string;
  recommended_wxid: string;
  recommended_mode: string;
  recommended_wxkey_mode: string;
  wxkey_ready: boolean;
  wechat_running: boolean;
  keychain_available?: boolean;
  external_cache_available: boolean;
  external_cache_sources: string[];
  wechat_app: {
    installed: boolean;
    version: string;
    signature_valid: boolean;
    signature_tampered: boolean;
    signature_detail: string;
  };
  sip: {
    sip_disabled: boolean;
    detail: string;
  };
  permissions?: {
    can_proceed?: boolean;
    full_disk_access_granted?: boolean;
    stale_after_upgrade?: boolean;
  };
  accounts: DiscoveredLocalAccount[];
  configured_accounts?: AccountItem[];
  current_account?: string;
}

export interface StatusResponse {
  status: string;
  server_pid?: number;
  code_root?: string;
  data_root?: string;
  config_path?: string;
  data_signature?: string;
  account: string;
  account_wxid?: string;
  account_name: string;
  account_avatar?: string;
  account_label?: string;
  account_alias?: string;
  last_sync_at?: string;
  key_saved?: boolean;
  key_storage?: 'keychain' | 'config_0600' | 'missing' | string;
  src_any_readable?: boolean;
  src_permission_denied?: boolean;
  key_warning?: string;
  current_account?: string;
  accounts?: AccountItem[];
  keychain_available?: boolean;
  needs_sync: boolean;
  tracked_databases: TrackedDatabaseItem[];
  ai_enabled: boolean;
  unread_insights: number;
  theme_mode: ThemeMode;
  accent_color: string;
}

export interface SessionItem {
  username: string;
  display_name: string;
  summary: string;
  timestamp: number;
  last_time: string;
  unread_count: number;
  is_chatroom: boolean;
  avatar_url?: string;
  biz_type?: '' | 'subscription' | 'service';
  is_biz_folder?: boolean;
  folder_type?: 'subscription' | 'service';
}

export interface QuoteInfo {
  svr_id: string;
  sender: string;
  content: string;
  reply_text: string;
}

export interface VideoInfo {
  md5: string;
  duration_sec?: number;
  has_video: boolean;
  has_thumb: boolean;
  size_bytes: number;
  thumb_url: string;
  video_url: string;
}

export interface FileInfo {
  title: string;
  ext: string;
  size_bytes: number;
  has_local_file: boolean;
  download_url: string;
}

export interface LinkInfo {
  title: string;
  desc: string;
  url: string;
}

export interface EmojiInfo {
  md5: string;
  width: number;
  height: number;
  caption?: string;
  url: string;
}

export interface CardInfo {
  kind:
    | 'official_account'
    | 'personal_contact'
    | 'wecom_contact'
    | 'miniprogram'
    | 'channels'
    | 'channels_card'
    | 'chat_record'
    | 'music'
    | 'link'
    | string;
  badge: string;
  source?: string;
  title: string;
  subtitle?: string;
  avatar_url?: string;
  url?: string;
}

export interface ChatMessage {
  local_id: number;
  server_id: string;
  svr_id?: string | number;
  type: number;
  type_name: string;
  create_time: string;
  timestamp: number;
  sender_username: string;
  sender_name: string;
  sender_avatar?: string;
  is_self: boolean;
  content: string;
  is_recalled?: boolean;
  recalled_original?: string;
  recall_source?: 'snapshot' | 'quote' | 'overwritten';
  img_md5?: string;
  img_url?: string;
  wav_url?: string;
  voice_duration_sec?: number;
  quote_info?: QuoteInfo;
  video_info?: VideoInfo;
  file_info?: FileInfo;
  link_info?: LinkInfo;
  card_info?: CardInfo;
  emoji_info?: EmojiInfo;
}

export interface MessagesResponse {
  status: string;
  talker: string;
  display_name: string;
  member_count: number;
  biz_type: string;
  total_count: number;
  count: number;
  offset: number;
  limit: number;
  messages: ChatMessage[];
}

export interface MessageCalendarResponse {
  status: string;
  talker: string;
  dates: Record<string, number>;
  first_date: string;
  last_date: string;
  total_days: number;
  total_messages: number;
}

export interface MessageSearchHit {
  session_title: string;
  session_username: string;
  local_id: number;
  timestamp: number;
  create_time: string;
  content: string;
}

export interface ContactItem {
  username: string;
  display_name: string;
  nick_name?: string;
  remark?: string;
  alias?: string;
  avatar_url?: string;
  category: 'friend' | 'chatroom' | 'subscription' | 'service' | string;
  member_count?: number;
  last_time?: string;
  description?: string;
}

export interface MomentMedia {
  type: 'image' | 'video';
  media_type: string;
  media_id: string;
  url: string;
  thumb: string;
  local_url: string;
  remote_url: string;
  remote_thumb_url: string;
  // 后端统一给出的缩略图 / 大图地址（本地高清优先，缺失时走 CDN 高清代理）
  thumb_url?: string;
  full_url?: string;
  local_thumb_url?: string;
  has_local_hd?: boolean;
  has_local_thumb?: boolean;
  md5: string;
  width: number;
  height: number;
}

export interface MomentsFreshness {
  latest_timeline_time?: string;
  latest_feed_notify_time?: string;
  unloaded_newer_count?: number;
  unloaded_7d_count?: number;
  freshness_note?: string;
}

export interface MomentItem {
  id: string;
  tid: string;
  username: string;
  author_name: string;
  avatar_url: string;
  create_time: string;
  timestamp: number;
  text: string;
  location: string;
  shared_title: string;
  shared_url: string;
  post_type: number;
  media: MomentMedia[];
  media_count: number;
}

export interface AgentCitation {
  talker: string;
  session: string;
  time: string;
  snippet: string;
}

export interface AgentThread {
  id: number;
  title: string;
  scope_talker: string;
  scope_name: string;
  updated_time: string;
}

export interface AgentMessage {
  id?: number;
  role: 'user' | 'assistant';
  content: string;
  created_time?: string;
  citations?: AgentCitation[];
}

export interface InsightRecord {
  id: number;
  source_type: 'group_summary' | 'silence_reminder' | 'message_parse' | 'ai_footprint' | string;
  session_username: string;
  display_name: string;
  title: string;
  content: string;
  created_time: string;
  is_read: boolean | number;
}

export interface SilentContact {
  username: string;
  display_name: string;
  avatar_url?: string;
  silence_days: number;
  total_messages: number;
  last_time: string;
  last_summary: string;
}

export interface ResourceItem {
  kind: 'image' | 'video' | 'file';
  session_username: string;
  session_title: string;
  sender_name: string;
  is_self: boolean;
  local_id: number;
  timestamp: number;
  create_time: string;
  title: string;
  md5?: string;
  preview_url?: string;
  has_video?: boolean;
  has_thumb?: boolean;
  size_bytes?: number;
  thumb_url?: string;
  video_url?: string;
  file_ext?: string;
  has_local_file?: boolean;
  download_url?: string;
}

export interface WordCloudEntry {
  word: string;
  count: number;
}

export interface RankingEntry {
  username: string;
  display_name: string;
  avatar_url?: string;
  count: number;
  sent_count?: number;
  received_count?: number;
  member_count?: number;
  ratio?: number;
  night_count?: number;
}

export interface AnalyticsOverview {
  status: string;
  year: number;
  total_messages: number;
  sent_count: number;
  received_count: number;
  sent_ratio: number;
  active_days: number;
  private_chat_count: number;
  group_chat_count: number;
  peak_hour: number;
  peak_day: string;
  peak_day_count: number;
  earliest_time: string;
  earliest_contact: string;
  latest_time: string;
  hourly_distribution: number[];
  weekday_heatmap: number[][];
  monthly_trend: { month: string; count: number }[];
  daily_trend: { date: string; count: number }[];
  type_counts: Record<string, number>;
  top_contacts: RankingEntry[];
  top_groups: RankingEntry[];
  word_cloud: WordCloudEntry[];
  word_cloud_mode?: 'real_chat' | 'include_marketing';
  word_cloud_scope_note?: string;
}

export interface SingleChatStats {
  total_messages: number;
  self_count?: number;
  other_count?: number;
  self_ratio: number;
  other_ratio: number;
  active_days_count: number;
  first_time: string;
  peak_hour: number;
  peak_day: string;
  peak_day_count: number;
  hourly_distribution: number[];
  top_keywords: WordCloudEntry[];
  word_cloud_mode?: 'real_chat' | 'include_marketing';
  word_cloud_scope_note?: string;
}

export interface GroupAnalyticsData {
  status: string;
  talker: string;
  display_name: string;
  member_count: number;
  active_speakers: number;
  total_messages: number;
  active_days: number;
  hourly_distribution: number[];
  type_counts: Record<string, number>;
  members_ranking: RankingEntry[];
  word_cloud: WordCloudEntry[];
  word_cloud_mode?: 'real_chat' | 'include_marketing';
  word_cloud_scope_note?: string;
}

export interface RecalledAuditItem {
  create_time: string;
  session_username: string;
  session_title: string;
  notice_text: string;
  recalled_original: string;
  recall_source?: string;
}

export interface RecalledAuditData {
  status: string;
  note: string;
  total_recalled: number;
  recovered_count: number;
  overwritten_count: number;
  items: RecalledAuditItem[];
}

export interface AnnualReportData {
  status: string;
  year: number;
  period_label: string;
  available_years: number[];
  total_messages: number;
  sent_count: number;
  received_count: number;
  balance_rate: number;
  active_days: number;
  private_chat_count: number;
  group_chat_count: number;
  peak_day: string;
  peak_day_count: number;
  peak_hour: number;
  first_memory: {
    time: string;
    contact: string;
    quote: string;
  };
  night_companion: {
    username: string;
    display_name: string;
    avatar_url?: string;
    night_messages: number;
  } | null;
  month_12_counts: number[];
  top_friends: RankingEntry[];
  top_groups: RankingEntry[];
  word_cloud: WordCloudEntry[];
  word_cloud_mode?: 'real_chat' | 'include_marketing';
  word_cloud_scope_note?: string;
}

export interface DualReportData {
  status: string;
  talker: string;
  display_name: string;
  avatar_url?: string;
  year: number;
  period_label: string;
  total_messages: number;
  span_days: number;
  active_days: number;
  max_streak_days: number;
  peak_day: string;
  peak_day_count: number;
  peak_slot_label: string;
  balance_rate: number;
  self_count: number;
  other_count: number;
  self_chars: number;
  other_chars: number;
  median_reply_self_sec: number;
  median_reply_other_sec: number;
  first_story?: {
    time: string;
    sender: string;
    content: string;
  };
  weekday_heatmap: number[][];
  shared_words: WordCloudEntry[];
  word_cloud_mode?: 'real_chat' | 'include_marketing';
  word_cloud_scope_note?: string;
}

export interface FootprintMention {
  group_username: string;
  group_name: string;
  sender_name: string;
  create_time: string;
  content: string;
}

export interface FootprintNode {
  kind: 'mention' | 'segment' | string;
  username: string;
  display_name: string;
  start_time: string;
  end_time?: string;
  duration_min?: number;
  incoming_count?: number;
  outgoing_count?: number;
  summary: string;
}

export interface FootprintData {
  status: string;
  range_label: string;
  incoming_contacts: number;
  replied_contacts: number;
  reply_rate: number;
  outgoing_contacts: number;
  involved_groups: number;
  mention_count: number;
  mentions: FootprintMention[];
  timeline: FootprintNode[];
}

export interface RelationshipMilestone {
  badge: string;
  title: string;
  date: string;
  desc: string;
}

export interface RelationshipTimelineData {
  status: string;
  talker: string;
  display_name: string;
  avatar_url?: string;
  span_days: number;
  active_days: number;
  total_messages: number;
  milestones: RelationshipMilestone[];
}

export interface ExportTask {
  id: string;
  name: string;
  talkers: string[];
  format: 'html' | 'xlsx' | 'md' | 'csv' | 'txt' | 'json';
  intervalHours: number;
  limit: number;
  strategy: 'overwrite' | 'keep_copy';
  enabled: boolean;
  lastRunEpoch?: number;
  lastRunAt?: string;
  lastResult?: string;
  lastFiles?: string[];
}

export interface BackupRecord {
  id?: number;
  backup_name: string;
  file_name: string;
  db_count: number;
  table_count: number;
  row_count: number;
  size_bytes: number;
  sha256: string;
  created_time: string;
}

export interface WorkbenchSettings {
  themeMode: ThemeMode;
  accentColor: string;
  aiEnabled: boolean;
  aiBaseUrl: string;
  aiModel: string;
  aiKeyRef: string;
  aiGroupSummaryEnabled: boolean;
  aiGroupSummaryIntervalHours: number;
  aiGroupSummaryFilterList: string[];
  aiInsightEnabled: boolean;
  aiInsightSilenceDays: number;
  aiMessageParseEnabled: boolean;
  aiContextCount: number;
  notificationEnabled: boolean;
  notificationImportantOnly: boolean;
  notificationFilterList: string[];
  antiRecallEnabled: boolean;
  autoDownloadHighRes: boolean;
  wordCloudIncludeMarketing?: boolean;
  wordCloudExcludeWords: string[];
  analyticsExcludedUsers?: string[];
  exportAutomationTasks: ExportTask[];
  authEnabled: boolean;
  authUseTouchId: boolean;
  hasPassword?: boolean;
}

export interface LightboxImageItem {
  url: string;
  caption?: string;
  sender?: string;
  time?: string;
}
