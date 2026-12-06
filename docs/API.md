# 微信数据工作台接口

运行 `python3 tools/gen_api_doc.py` 从当前源码重新生成本页和 `docs/api_manifest.json`。

## MCP 工具（15）

工具出错时返回 `{"error":{"code":"…","title":"…"}}`。stdio 将结果放在 MCP 文本块，图片工具另附原生图片块。

只读标记按该运行模式下的一次调用是否可能写入本地数据或缓存填写。

### `wechat_get_chat_history`

只读获取指定联系人或群聊的最近聊天记录（含图片 img_md5 与消息 server_id）；不会同步、导出或写入。

对象 {contact, count, messages[]}，管理模式另含 username。消息含发送人、时间、类型、内容、server_id 和 local_id；图片消息可含 img_md5。

适用模式为管理、只读、范围受限只读。只读标记为是。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。 |
| `contact_name` | `string` | 是 | — | 联系人备注、昵称或群聊名称 |
| `limit` | `integer` | 否 | `30` | 拉取条数上限（最多 200；可用 offset 继续读取更早消息） |
| `offset` | `integer` | 否 | `0` | 只读模式从最近消息向更早消息跳过的条数 |

### `wechat_get_customer_crm`

获取重点商业客户的 360° 全景画像（含打款承诺、合同版本更迭、关键会议）

对象含 contact_name、username、stats、contracts、financials、commitments、meetings 和 raw_messages_count。

适用模式为管理。只读标记为否。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。 |
| `contact_name` | `string` | 是 | — | 客户名称或备注 |

### `wechat_get_data_summary`

只读汇总本机已导入微信数据的会话类型、消息库数量和时间范围；不会同步、导出或写入。

对象 {status, sessions, message_stores, totals}，含各类会话计数、消息分库统计及最早和最后消息时间。

适用模式为管理、只读。只读标记为是。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。 |

### `wechat_get_group_intel`

对指定微信群进行智能降噪与商业情报提炼（商机线索、技术动态、踩坑答疑、待办）

对象含 group_name、group_id、消息及降噪计数、opportunities、tech_trends、issues_bugs、shared_assets 和 action_items。

适用模式为管理。只读标记为否。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。 |
| `group_name` | `string` | 是 | — | 群聊名称，如：项目协作群 |
| `limit` | `integer` | 否 | `200` | 扫描消息条数 |

### `wechat_get_image`

查看微信聊天图片。读取本地图片失败时可通过工作台获取，工作台可能写入本机图片缓存。

JSON 文本块含 status、md5、contact、MIME、原始和返回尺寸、quality、variant、source 和字节数，另有 MCP 原生 image 块。

适用模式为管理、只读。只读标记为否。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。 |
| `contact_name` | `string` | 否 | `""` | 联系人备注、昵称或群聊名称（提供后可更快定位，范围受限模式下必填） |
| `max_dimension` | `integer` | 否 | `1568` | 最长边像素上限（256-4096，默认 1568） |
| `md5` | `string` | 是 | — | 图片 32 位十六进制 MD5（来自 wechat_get_chat_history 或 wechat_list_chat_images 的 img_md5） |

适用模式为范围受限只读。只读标记为否。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。 |
| `contact_name` | `string` | 是 | `""` | 联系人备注、昵称或群聊名称（提供后可更快定位，范围受限模式下必填） |
| `max_dimension` | `integer` | 否 | `1568` | 最长边像素上限（256-4096，默认 1568） |
| `md5` | `string` | 是 | — | 图片 32 位十六进制 MD5（来自 wechat_get_chat_history 或 wechat_list_chat_images 的 img_md5） |

### `wechat_get_message_raw`

只读获取单条微信消息的原始解压内容与结构化字段（卡片 XML、小程序路径、直播/外链、文件附件名、引用消息等）。

单条消息对象，含 contact、标识、发送人、类型、时间、visible_content、extracted、raw_content、raw_truncated 及 img_md5。

适用模式为管理、只读、范围受限只读。只读标记为是。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。 |
| `contact_name` | `string` | 是 | — | 联系人备注、昵称或群聊名称 |
| `local_id` | `integer` | 否 | — | 消息 local_id（与 server_id 至少填一个） |
| `server_id` | `string` | 否 | `""` | 消息 server_id（来自历史记录，与 local_id 至少填一个） |

### `wechat_get_moment_image`

获取微信朋友圈图片。优先读取本机缓存，可从微信 CDN 获取原图。管理模式可写入本机图片缓存。

JSON 文本块含 status、post_id、作者、时间、媒体标识、MIME、原始和返回尺寸、source 和字节数，另有 MCP 原生 image 块。

适用模式为管理。只读标记为否。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。 |
| `allow_remote` | `boolean` | 否 | `true` | 本机缓存缺失时是否允许按需从微信 CDN 拉取并解密单张图 |
| `max_dimension` | `integer` | 否 | `1568` | 最长边像素上限（256-4096，默认 1568） |
| `media_id` | `string` | 否 | `""` | 指定图片 media_id（留空则按 media_index 取图） |
| `media_index` | `integer` | 否 | `0` | 未传 media_id 时按序号取第几张图（从 0 开始） |
| `post_id` | `string` | 是 | — | 朋友圈 post_id 或 tid（来自 wechat_list_moments） |

适用模式为只读。只读标记为是。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。 |
| `allow_remote` | `boolean` | 否 | `true` | 本机缓存缺失时是否允许按需从微信 CDN 拉取并解密单张图 |
| `max_dimension` | `integer` | 否 | `1568` | 最长边像素上限（256-4096，默认 1568） |
| `media_id` | `string` | 否 | `""` | 指定图片 media_id（留空则按 media_index 取图） |
| `media_index` | `integer` | 否 | `0` | 未传 media_id 时按序号取第几张图（从 0 开始） |
| `post_id` | `string` | 是 | — | 朋友圈 post_id 或 tid（来自 wechat_list_moments） |

### `wechat_get_word_cloud`

只读统计微信高频热词云（默认仅统计真人群聊与真人私聊纯文本，自动排除公众号/服务号、机器人/系统号、优惠券/红包广告及撤回/引用壳；可设 include_marketing=true 包含公众号与营销）。

对象 {status, scope, word_cloud_mode, word_cloud_scope_note, word_cloud[]}，热词项含词及计数。

适用模式为管理。只读标记为是。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。 |
| `contact_name` | `string` | 否 | `""` | 指定联系人或群聊名称（留空则统计全库） |
| `include_marketing` | `boolean` | 否 | `false` | 是否包含公众号/服务号与营销消息（默认 false 只统计真实聊天） |
| `limit` | `integer` | 否 | `30` | 返回热词数量上限（最多 50） |
| `year` | `integer` | 否 | `0` | 年份（如 2026；0 表示全量历史） |

### `wechat_health`

读取工作台健康状态。查看当前服务、账号、权限、钥匙覆盖和同步是否就绪。

健康状态对象 {version, service, wechat, active_account, key, permissions, sync, data_root, summary}。各维度含 state 和 checked_at，账号标识已隐藏。指定 account 时另含 requested_account.matches_active。

适用模式为管理、只读。只读标记为是。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 填 wxid 或昵称可核对是否为当前账号，留空直接查看当前状态 |

### `wechat_list_chat_images`

只读列出指定联系人或群聊的图片消息清单（含 img_md5、发送人、时间），可配合 wechat_get_image 看图。

对象 {contact, count, images[]}，每张图含时间、发送人、is_self、server_id、local_id 和 img_md5。

适用模式为管理、只读、范围受限只读。只读标记为是。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。 |
| `contact_name` | `string` | 是 | — | 联系人备注、昵称或群聊名称 |
| `limit` | `integer` | 否 | `20` | 返回图片条数上限（最多 100） |
| `offset` | `integer` | 否 | `0` | 跳过较新图片的条数 |

### `wechat_list_favorites`

只读查询或搜索本机微信收藏夹（笔记、网页文章、文件、聊天摘录、小程序卡片等）。

对象 {items[], total, offset, limit, has_more}。收藏项含类型、标题、摘要、时间及来源等可用字段。

适用模式为管理、只读。只读标记为是。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。 |
| `limit` | `integer` | 否 | `20` | 返回条数上限（最多 100） |
| `offset` | `integer` | 否 | `0` | 跳过条数 |
| `query` | `string` | 否 | `""` | 搜索关键词 |

### `wechat_list_moments`

只读查询或搜索微信朋友圈动态（含正文、作者、北京时间、地点、分享链接及图片引用，可配合 wechat_get_moment_image 看图）。

对象 {total, offset, limit, has_more, moments[]}。动态含 post_id、tid、作者、时间、正文、位置、分享信息和媒体摘要。

适用模式为管理、只读。只读标记为是。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。 |
| `contact_name` | `string` | 否 | `""` | 按发圈人备注、昵称或 wxid 筛选 |
| `limit` | `integer` | 否 | `20` | 返回条数上限（最多 100） |
| `offset` | `integer` | 否 | `0` | 跳过较新朋友圈的条数 |
| `only_with_media` | `boolean` | 否 | `false` | 是否仅返回包含图片/视频的朋友圈 |
| `query` | `string` | 否 | `""` | 按正文、标题、地点或作者关键词筛选 |

### `wechat_list_sessions`

只读获取最近活跃会话及最后消息摘要；不会同步、导出或写入。

会话数组。只读模式每项为 {contact, last_time, last_time_bj, unread_count, summary, is_chatroom}；管理模式返回原始会话字段。

适用模式为管理。只读标记为是。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。 |
| `limit` | `integer` | 否 | `15` | 会话数量上限（只读模式最多 500） |
| `offset` | `integer` | 否 | `0` | 只读模式跳过已读会话的条数 |

适用模式为只读、范围受限只读。只读标记为是。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。 |
| `limit` | `integer` | 否 | `50` | 会话数量上限（只读模式最多 500） |
| `offset` | `integer` | 否 | `0` | 只读模式跳过已读会话的条数 |

### `wechat_search_messages`

只读全文搜索本机已解密的微信聊天记录；不会同步、导出或写入。

对象 {results[], total_matches}。每条结果包含会话、消息时间、local_id 和内容；只读模式使用 contact 和 time_bj。

适用模式为管理、只读、范围受限只读。只读标记为是。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。 |
| `limit` | `integer` | 否 | `20` | 返回条数上限（最多 100；可用 offset 继续读取） |
| `offset` | `integer` | 否 | `0` | 只读模式跳过已读结果的条数 |
| `query` | `string` | 是 | — | 关键词，如：合同、报价、打款、发票 |

### `wechat_sync_databases`

触发微信本地数据库的毫秒级增量检测与解密同步

对象 {account, has_updates, synced[], skipped[], errors[], duration_ms, timestamp}。部分完成时 errors 项含 db 和结构化 error。

适用模式为管理。只读标记为否。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `account` | `string` | 否 | `""` | 目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。 |
| `force` | `boolean` | 否 | `false` | 是否强制全量解密 |

## HTTP 路由（69）

下表列出 URL 查询和 JSON 请求体使用的字段。

| 方法 | 路径 | 查询参数 | JSON 字段 |
| --- | --- | --- | --- |
| `GET` | `/api/accounts` | — | — |
| `POST` | `/api/accounts/bring_shadow_front` | — | `shadow_app_path`, `shadow_pid` |
| `POST` | `/api/accounts/delete` | — | `confirm_wxid`, `confirmed`, `wxid` |
| `POST` | `/api/accounts/key_setup` | — | `manual_key_hex`, `mode`, `timeout`, `wxid` |
| `GET` | `/api/accounts/key_setup/status` | `job_id` | — |
| `GET` | `/api/accounts/preflight` | — | — |
| `POST` | `/api/accounts/switch` | — | `account`, `wxid` |
| `POST` | `/api/actions/open` | — | `kind`, `url` |
| `POST` | `/api/agent/ask` | — | `question`, `scope_talker`, `thread_id` |
| `POST` | `/api/agent/delete_thread` | — | `thread_id` |
| `GET` | `/api/agent/threads` | `thread_id` | — |
| `POST` | `/api/ai/footprint_summary` | — | `days`, `end_date`, `start_date` |
| `POST` | `/api/ai/group_summary` | — | `hours`, `talker` |
| `POST` | `/api/ai/parse_message` | — | `local_id`, `talker` |
| `GET` | `/api/ai/silent_contacts` | `days` | — |
| `POST` | `/api/ai/silent_scan` | — | `days`, `generate_ai`, `max_ai_count` |
| `POST` | `/api/ai/test` | — | — |
| `GET` | `/api/analytics/group` | `include_marketing`, `limit`, `talker` | — |
| `GET` | `/api/analytics/overview` | `include_marketing`, `year` | — |
| `GET` | `/api/annual_report` | `include_marketing`, `year` | — |
| `POST` | `/api/auth/lock` | — | — |
| `POST` | `/api/auth/set_password` | — | `enable_lock`, `password` |
| `GET` | `/api/auth/status` | — | — |
| `POST` | `/api/auth/touchid` | — | — |
| `POST` | `/api/auth/unlock` | — | `password` |
| `GET` | `/api/backups` | — | — |
| `POST` | `/api/backups/create` | — | — |
| `GET` | `/api/chat_images` | `talker` | — |
| `GET` | `/api/contacts` | `category`, `limit`, `offset`, `query` | — |
| `GET` | `/api/crm` | `talker` | — |
| `POST` | `/api/decrypt` | — | — |
| `POST` | `/api/diagnostics/export` | — | — |
| `GET` | `/api/dual_report` | `include_marketing`, `talker`, `year` | — |
| `GET` | `/api/emoticon` | `account`, `local_id`, `md5`, `session` | — |
| `POST` | `/api/export` | — | `format`, `limit`, `strategy`, `talker`, `talkers` |
| `POST` | `/api/export_tasks/run` | — | `task_id` |
| `POST` | `/api/export_tasks/save` | — | `tasks` |
| `GET` | `/api/footprint` | `days`, `end_date`, `query`, `start_date` | — |
| `POST` | `/api/footprint/export` | — | `days`, `end_date`, `format`, `start_date` |
| `GET` | `/api/health` | — | — |
| `GET` | `/api/image` | `account`, `content_md5`, `md5`, `session` | — |
| `GET` | `/api/insights` | `limit`, `query`, `source_type`, `talker` | — |
| `POST` | `/api/insights/delete` | — | `id` |
| `POST` | `/api/insights/mark_read` | — | `id`, `mark_all` |
| `GET` | `/api/intel` | `limit`, `talker` | — |
| `GET` | `/api/knowledge` | — | — |
| `GET` | `/api/messages` | `date`, `limit`, `offset`, `talker` | — |
| `GET` | `/api/messages/calendar` | `talker` | — |
| `GET` | `/api/messages/search` | `fast`, `limit`, `offset`, `query`, `talker` | — |
| `GET` | `/api/moment_media` | `key`, `md5`, `media_id`, `media_type`, `post_id`, `post_type`, `tid`, `token`, `url`, `variant` | — |
| `GET` | `/api/moments` | `limit`, `offset`, `query`, `username` | — |
| `POST` | `/api/notifications/test` | — | — |
| `GET` | `/api/preflight` | — | — |
| `GET` | `/api/recalled_messages` | `limit`, `talker` | — |
| `GET` | `/api/relationship_timeline` | `talker` | — |
| `POST` | `/api/repair/data_root` | — | — |
| `GET` | `/api/resource_file` | `month`, `name` | — |
| `GET` | `/api/resource_thumb` | `md5` | — |
| `GET` | `/api/resource_video` | `md5` | — |
| `GET` | `/api/resources` | `kind`, `limit`, `offset`, `query`, `talker` | — |
| `POST` | `/api/save_to_kb` | — | `content`, `title`, `type` |
| `GET` | `/api/sessions` | `biz_folder`, `collapse_biz`, `limit`, `offset`, `search`, `type` | — |
| `GET` | `/api/settings` | — | — |
| `POST` | `/api/settings` | — | `accentColor`, `aiBaseUrl`, `aiContextCount`, `aiEnabled`, `aiFootprintEnabled`, `aiGroupSummaryEnabled`, `aiGroupSummaryFilterList`, `aiGroupSummaryIntervalHours`, `aiInsightEnabled`, `aiInsightScanIntervalHours`, `aiInsightSilenceDays`, `aiInsightWhitelist`, `aiKeyRef`, `aiMessageParseEnabled`, `aiModel`, `analyticsExcludedUsers`, `antiRecallEnabled`, `authEnabled`, `authUseTouchId`, `autoDownloadHighRes`, `autoTranscribeVoice`, `exportAutomationTasks`, `notificationEnabled`, `notificationFilterList`, `notificationImportantOnly`, `themeMode`, `webauthnCredentialId`, `whisperModel`, `wordCloudExcludeWords`, `wordCloudIncludeMarketing` |
| `GET` | `/api/stats` | `include_marketing`, `limit`, `talker` | — |
| `GET` | `/api/status` | — | — |
| `POST` | `/api/sync` | — | `force` |
| `POST` | `/api/system/open_privacy_fda` | — | — |
| `GET` | `/api/voice_decode` | `svr_id` | — |
