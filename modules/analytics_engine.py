#!/usr/bin/env python3
"""
微信数据工作台全景分析、年度/双人报告、我的足迹、关系时间线与防撤回排查引擎 (AnalyticsEngine)
严格使用 SQLite mode=ro + PRAGMA query_only=ON 只读连接，绝不修改任何源库或解密库。
"""

import hashlib
import re
import sqlite3
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from parser import WeChatParser, decompress_wechat_payload
from modules.shard_index import encode_shard_local_id, stat_file_sig
from modules.wordcloud_filter import (
    BLACKLIST_CONFIG_PATH,
    WORDCLOUD_SCOPE_NOTE_ALL,
    WORDCLOUD_SCOPE_NOTE_REAL,
    build_effective_stopwords,
    clean_message_for_wordcloud,
    is_bot_or_system_account,
    is_duplicate_template_message,
    is_marketing_group,
    is_official_or_biz_account,
    load_wordcloud_filter_config,
    strip_quote_and_system_shells,
    tokenize_for_wordcloud,
)

BASE_STOPWORDS = {
    "这个", "那个", "我们", "你们", "他们", "好的", "可以", "没有", "就是", "一下",
    "现在", "怎么", "什么", "不是", "因为", "所以", "知道", "觉得", "感觉", "应该",
    "还是", "这样", "那样", "如果", "但是", "然后", "已经", "一个", "还有", "大家",
    "有没有", "也是", "自己", "可能", "这么", "那么", "其实", "而且", "好像", "以后",
    "通过", "比如", "需要", "直接", "之前", "出来", "看到", "或者", "关于", "时候",
    "今天", "明天", "昨天", "这里", "那里", "的话", "不会", "不能", "看看", "谢谢",
    "收到", "嗯嗯", "哈哈", "哈哈哈", "图片", "表情", "动画表情", "语音消息", "分享卡片",
}

TYPE_BUCKETS = {
    1: "文本",
    3: "图片",
    34: "语音",
    43: "视频",
    47: "表情",
    48: "位置",
    49: "卡片/文件",
    50: "通话",
    10000: "系统",
    10002: "系统",
    25769803825: "卡片/文件",
    244813135921: "卡片/文件",
}


class AnalyticsEngine:
    """只读统计分析与报告生成引擎"""

    def __init__(self, decrypted_dir: Path, parser: WeChatParser):
        self.decrypted_dir = Path(decrypted_dir)
        self.parser = parser
        self._overview_cache: Optional[Tuple[float, str, Dict[str, Any]]] = None
        self._shard_overview_cache: Dict[Tuple[str, Tuple[int, int], int, tuple], Dict[str, Any]] = {}
        self._shard_bounds_cache: Dict[Tuple[str, Tuple[int, int]], Tuple[Optional[int], Optional[int]]] = {}

    def _resolve_shard_self_ids(self, conn: sqlite3.Connection, db_name: str) -> Set[int]:
        """根据当前分片自身的 Name2Id 表解析本人 sender_id，杜绝跨分片硬编码 rowid=1 错位。"""
        cached = self.parser._db_self_ids.get(db_name)
        db_map = self.parser._db_name2id.get(db_name)
        if db_map is not None:
            if self.parser._self_wxids:
                return set(cached or set())
            if not db_map or db_map.get(1) in (None, "", "wxid_self"):
                return {1}
            return {rid for rid, u in db_map.items() if u == "wxid_self"}

        self_ids: Set[int] = set()
        has_n2i = False
        try:
            for rowid, uname in conn.execute("SELECT rowid, user_name FROM Name2Id").fetchall():
                has_n2i = True
                if uname in self.parser._self_wxids or (not self.parser._self_wxids and uname == "wxid_self"):
                    self_ids.add(int(rowid))
        except Exception:
            pass
        if not has_n2i:
            self_ids.add(1)
        return self_ids

    def _get_shard_time_bounds(self, db_name: str) -> Tuple[Optional[int], Optional[int]]:
        """获取单分片的整体最小/最大时间戳（优先走 parser 缓存，用于按年份/日期剪枝分片）。"""
        sig = stat_file_sig(self.decrypted_dir / db_name)
        if not sig:
            return (None, None)
        ck = (db_name, sig)
        if ck in self._shard_bounds_cache:
            return self._shard_bounds_cache[ck]

        lo: Optional[int] = None
        hi: Optional[int] = None
        if db_name in self.parser._index_fresh_shards:
            for (s_db, _tn), (_cnt, mn_t, mx_t) in self.parser._table_stats_cache.items():
                if s_db != db_name:
                    continue
                if mn_t is not None:
                    lo = mn_t if lo is None else min(lo, mn_t)
                if mx_t is not None:
                    hi = mx_t if hi is None else max(hi, mx_t)
            self._shard_bounds_cache[ck] = (lo, hi)
            return (lo, hi)

        conn = self._open_ro(db_name)
        if conn:
            try:
                tables = [
                    r[0]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'"
                    ).fetchall()
                ]
                for t in tables:
                    qt = '"' + str(t).replace('"', '""') + '"'
                    try:
                        mn_t, mx_t = conn.execute(
                            f"SELECT MIN(CASE WHEN create_time > 0 THEN create_time END), MAX(create_time) FROM {qt}"
                        ).fetchone()
                        if mn_t is not None:
                            lo = int(mn_t) if lo is None else min(lo, int(mn_t))
                        if mx_t is not None:
                            hi = int(mx_t) if hi is None else max(hi, int(mx_t))
                    except sqlite3.Error:
                        continue
            finally:
                conn.close()
        self._shard_bounds_cache[ck] = (lo, hi)
        return (lo, hi)

    def _open_ro(self, db_name: str) -> Optional[sqlite3.Connection]:
        p = self.decrypted_dir / db_name
        if not p.exists():
            return None
        conn = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
        conn.execute("PRAGMA query_only = ON")
        return conn

    def _build_stopwords(
        self,
        extra_exclude: Optional[List[str]] = None,
        include_marketing: bool = False,
    ) -> Set[str]:
        return build_effective_stopwords(
            extra_exclude=extra_exclude,
            include_marketing=include_marketing,
        )

    @staticmethod
    def _tokenize_words(
        text: str,
        stopwords: Set[str],
        include_marketing: bool = False,
    ) -> List[str]:
        if not text:
            return []
        cleaned = re.sub(r"(?:https?://|mp://|#小程序://|weixin://)\S+", " ", text)
        return tokenize_for_wordcloud(cleaned, stopwords, include_marketing=include_marketing)

    # ------------------------------------------------------------------
    # ⑤ 全局聊天分析大屏 + 词云
    # ------------------------------------------------------------------
    def get_global_overview(
        self,
        excluded_users: Optional[List[str]] = None,
        exclude_words: Optional[List[str]] = None,
        year: int = 0,
        include_marketing: bool = False,
    ) -> Dict[str, Any]:
        self.parser._ensure_fresh_metadata()
        msg_shards = self.parser.list_message_shards()
        biz_shards = self.parser.list_biz_shards() if include_marketing else []
        shards = [*msg_shards, *biz_shards]
        if not shards:
            return {
                "status": "ok",
                "total_messages": 0,
                "word_cloud_mode": "include_marketing" if include_marketing else "real_chat",
                "word_cloud_scope_note": WORDCLOUD_SCOPE_NOTE_ALL if include_marketing else WORDCLOUD_SCOPE_NOTE_REAL,
            }

        filter_cfg = load_wordcloud_filter_config()
        bl_sig = stat_file_sig(BLACKLIST_CONFIG_PATH)

        # 加上当前各分片签名与黑名单配置签名，确保新分片同步或词表更新后不会返回旧缓存
        shards_sig_str = ",".join(
            f"{s}:{stat_file_sig(self.decrypted_dir / s)}" for s in shards
        )
        cache_key = (
            f"{year}:{int(bool(include_marketing))}:{bl_sig}:"
            f"{sorted(excluded_users or [])}:{sorted(exclude_words or [])}:{shards_sig_str}"
        )
        if self._overview_cache and (time.time() - self._overview_cache[0] < 45) and self._overview_cache[1] == cache_key:
            return self._overview_cache[2]

        excluded_set = set(excluded_users or []) | {
            "brandsessionholder",
            "brandservicesessionholder",
            "@placeholder_foldgroup",
            "notifymessage",
        }
        excluded_key = (tuple(sorted(excluded_set)), bool(include_marketing), bl_sig)
        stopwords = self._build_stopwords(exclude_words, include_marketing=include_marketing)

        start_ts = int(datetime(year, 1, 1).timestamp()) if year > 0 else 0
        end_ts = int(datetime(year + 1, 1, 1).timestamp()) if year > 0 else 4_102_444_800

        # 按 15 分钟桶缓存本地日期/月份/星期/小时，将 145 万次 strftime 缩减为 ~1.5 万次
        bucket_dt_cache: Dict[int, Optional[Tuple[int, int, str, str]]] = {}

        def _ts_parts(ts_val: int) -> Tuple[int, int, str, str]:
            b = ts_val // 900
            hit = bucket_dt_cache.get(b)
            if hit is not None:
                return hit
            dt0 = datetime.fromtimestamp(b * 900)
            dt1 = datetime.fromtimestamp(b * 900 + 899)
            if dt0.hour == dt1.hour and dt0.day == dt1.day:
                res = (dt0.hour, dt0.weekday(), dt0.strftime("%Y-%m"), dt0.strftime("%Y-%m-%d"))
                bucket_dt_cache[b] = res
                return res
            dt_exact = datetime.fromtimestamp(ts_val)
            return (dt_exact.hour, dt_exact.weekday(), dt_exact.strftime("%Y-%m"), dt_exact.strftime("%Y-%m-%d"))

        total_messages = 0
        sent_count = 0
        received_count = 0
        hourly = [0] * 24
        weekday_hour = [[0] * 24 for _ in range(7)]  # 0=Mon..6=Sun
        monthly: Counter = Counter()
        daily: Counter = Counter()
        type_counts: Counter = Counter()
        user_totals: Dict[str, List[int]] = {}  # username -> [total_cnt, sent_cnt]
        earliest_ts: Optional[int] = None
        latest_ts: Optional[int] = None
        earliest_talker = ""

        # 逐分片统计（历史分片 message_1..N.db 因文件签名恒定，首次算完后永久命中内存缓存）
        for db_name in shards:
            f_sig = stat_file_sig(self.decrypted_dir / db_name)
            if not f_sig:
                continue
            if year > 0:
                s_lo, s_hi = self._get_shard_time_bounds(db_name)
                if s_lo is not None and s_hi is not None and (s_hi < start_ts or s_lo >= end_ts):
                    continue

            s_cache_key = (db_name, f_sig, year, excluded_key)
            shard_part = self._shard_overview_cache.get(s_cache_key)
            if shard_part is None:
                conn = self._open_ro(db_name)
                if not conn:
                    continue
                self_sender_ids = self._resolve_shard_self_ids(conn, db_name)
                s_total = 0
                s_sent = 0
                s_hourly = [0] * 24
                s_wd_hour = [[0] * 24 for _ in range(7)]
                s_monthly: Counter = Counter()
                s_daily: Counter = Counter()
                s_types: Counter = Counter()
                s_users: Dict[str, Tuple[int, int]] = {}
                s_earliest_ts: Optional[int] = None
                s_earliest_user = ""
                s_latest_ts: Optional[int] = None

                try:
                    tables = [
                        r[0]
                        for r in conn.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'"
                        ).fetchall()
                    ]
                    for t in tables:
                        md5_hash = t[4:]
                        user = self.parser._hash2user.get(md5_hash, "")
                        if not user or user in excluded_set or user.endswith("@weclaw"):
                            continue
                        if not include_marketing:
                            if is_official_or_biz_account(user, self.parser):
                                continue
                            if is_bot_or_system_account(user, parser=self.parser, cfg=filter_cfg):
                                continue

                        qt = '"' + t.replace('"', '""') + '"'
                        try:
                            if year > 0:
                                rows = conn.execute(
                                    f"SELECT local_type, real_sender_id, create_time FROM {qt} WHERE create_time >= ? AND create_time < ?",
                                    (start_ts, end_ts),
                                ).fetchall()
                            else:
                                rows = conn.execute(
                                    f"SELECT local_type, real_sender_id, create_time FROM {qt}"
                                ).fetchall()
                        except sqlite3.Error:
                            continue

                        if not rows:
                            continue

                        t_count = len(rows)
                        t_self = 0
                        for ltype, sid, ts in rows:
                            if sid in self_sender_ids:
                                t_self += 1
                            bucket = TYPE_BUCKETS.get(ltype) or TYPE_BUCKETS.get(int(ltype or 0) & 0xFFFFFFFF, "其他")
                            s_types[bucket] += 1
                            if ts and ts > 0:
                                if s_earliest_ts is None or ts < s_earliest_ts:
                                    s_earliest_ts = ts
                                    s_earliest_user = user
                                if s_latest_ts is None or ts > s_latest_ts:
                                    s_latest_ts = ts
                                hr, wd, ym, ymd = _ts_parts(int(ts))
                                s_hourly[hr] += 1
                                s_wd_hour[wd][hr] += 1
                                s_monthly[ym] += 1
                                s_daily[ymd] += 1

                        s_total += t_count
                        s_sent += t_self
                        prev_u = s_users.get(user, (0, 0))
                        s_users[user] = (prev_u[0] + t_count, prev_u[1] + t_self)
                finally:
                    conn.close()

                shard_part = {
                    "total": s_total,
                    "sent": s_sent,
                    "hourly": s_hourly,
                    "wd_hour": s_wd_hour,
                    "monthly": s_monthly,
                    "daily": s_daily,
                    "types": s_types,
                    "users": s_users,
                    "earliest_ts": s_earliest_ts,
                    "earliest_user": s_earliest_user,
                    "latest_ts": s_latest_ts,
                }
                if len(self._shard_overview_cache) > 64:
                    self._shard_overview_cache.clear()
                self._shard_overview_cache[s_cache_key] = shard_part

            total_messages += shard_part["total"]
            sent_count += shard_part["sent"]
            for h in range(24):
                hourly[h] += shard_part["hourly"][h]
                for wd in range(7):
                    weekday_hour[wd][h] += shard_part["wd_hour"][wd][h]
            monthly.update(shard_part["monthly"])
            daily.update(shard_part["daily"])
            type_counts.update(shard_part["types"])
            for u, (uc, us) in shard_part["users"].items():
                slot = user_totals.get(u)
                if slot is None:
                    user_totals[u] = [uc, us]
                else:
                    slot[0] += uc
                    slot[1] += us
            s_et = shard_part["earliest_ts"]
            if s_et is not None and (earliest_ts is None or s_et < earliest_ts):
                earliest_ts = s_et
                earliest_talker = shard_part["earliest_user"]
            s_lt = shard_part["latest_ts"]
            if s_lt is not None and (latest_ts is None or s_lt > latest_ts):
                latest_ts = s_lt

        received_count = total_messages - sent_count
        private_ranking: List[Dict[str, Any]] = []
        group_ranking: List[Dict[str, Any]] = []
        for user, (u_cnt, u_sent) in user_totals.items():
            disp_name = self.parser.get_contact_display_name(user)
            if not include_marketing and not user.endswith("@chatroom"):
                if is_bot_or_system_account(
                    user,
                    display_name=disp_name,
                    parser=self.parser,
                    sent_count=u_sent,
                    total_count=u_cnt,
                    cfg=filter_cfg,
                ):
                    continue
            entry = {
                "username": user,
                "display_name": disp_name,
                "avatar_url": self.parser.get_contact_avatar(user),
                "count": u_cnt,
                "sent_count": u_sent,
                "received_count": u_cnt - u_sent,
            }
            if user.endswith("@chatroom"):
                entry["member_count"] = self.parser._chatroom_member_count.get(user, 0)
                group_ranking.append(entry)
            else:
                private_ranking.append(entry)

        private_ranking.sort(key=lambda x: x["count"], reverse=True)
        group_ranking.sort(key=lambda x: x["count"], reverse=True)

        # 提取全局词云：
        # - 默认模式（只统计真实聊天）：仅从非机器人的真人私聊与非营销福利群中采样，且优先覆盖本人有发言互动的会话；
        #   单条仅纳入 local_type=1 纯文本，剔除系统提示、撤回、引用壳及外链/优惠券/红包广告。
        # - 包含公众号/营销模式：允许公众号/服务号、营销会话及卡片标题描述参与词云统计。
        word_counter: Counter = Counter()
        if not include_marketing:
            real_priv_candidates = [
                x for x in private_ranking
                if not is_official_or_biz_account(x["username"], self.parser)
                and not is_bot_or_system_account(
                    x["username"],
                    display_name=x["display_name"],
                    parser=self.parser,
                    sent_count=x["sent_count"],
                    total_count=x["count"],
                    cfg=filter_cfg,
                )
            ]
            real_priv_candidates.sort(
                key=lambda x: (1 if (x["sent_count"] > 0 or x["count"] < 20) else 0, x["count"]),
                reverse=True,
            )
            real_grp_candidates = [
                x for x in group_ranking
                if not is_marketing_group(
                    x["username"],
                    display_name=x["display_name"],
                    sent_count=x["sent_count"],
                    total_count=x["count"],
                    cfg=filter_cfg,
                )
            ]
            # 优先采样本人真正开口互动过的群（对超千条刷屏大群要求本人至少发言 >=5 条且占比 >=0.2%，防止几万条广告群因早年回过1句而挤占名额）
            def _group_real_engage_tier(g: Dict[str, Any]) -> Tuple[int, int]:
                cnt = int(g.get("count") or 0)
                sent = int(g.get("sent_count") or 0)
                if cnt < 200:
                    return (1, cnt)
                if sent >= 5 and (sent / max(cnt, 1)) >= 0.002:
                    return (2, cnt)
                if sent > 0:
                    return (0, cnt)
                return (-1, cnt)

            real_grp_candidates.sort(key=_group_real_engage_tier, reverse=True)
            sample_targets = (
                [x["username"] for x in real_priv_candidates[:20]]
                + [x["username"] for x in real_grp_candidates[:15]]
            )
        else:
            sample_targets = (
                [x["username"] for x in private_ranking[:18]]
                + [x["username"] for x in group_ranking[:12]]
            )

        open_conns: Dict[str, sqlite3.Connection] = {}
        try:
            for target_u in sample_targets:
                t_name, u_shards, _ = self.parser._resolve_session_shards(target_u)
                if not u_shards:
                    continue
                qt = '"' + t_name.replace('"', '""') + '"'
                is_room = target_u.endswith("@chatroom")
                valid_target = 160
                sql_scan_cap = 320
                seen_session_texts: Dict[str, int] = {}
                for db_n in u_shards:
                    if valid_target <= 0 or sql_scan_cap <= 0:
                        break
                    if year > 0:
                        s_lo, s_hi = self._get_shard_time_bounds(db_n)
                        if s_lo is not None and s_hi is not None and (s_hi < start_ts or s_lo >= end_ts):
                            continue
                    if db_n not in open_conns:
                        c_obj = self._open_ro(db_n)
                        if c_obj:
                            open_conns[db_n] = c_obj
                    c_obj = open_conns.get(db_n)
                    if not c_obj:
                        continue
                    try:
                        type_clause = (
                            "local_type = 1"
                            if not include_marketing
                            else "local_type NOT IN (3, 34, 43, 47, 48, 50, 10000, 10002)"
                        )
                        if year > 0:
                            t_rows = c_obj.execute(
                                f"SELECT local_type, message_content, compress_content FROM {qt} WHERE {type_clause} AND create_time >= ? AND create_time < ? ORDER BY create_time DESC LIMIT ?",
                                (start_ts, end_ts, sql_scan_cap),
                            ).fetchall()
                        else:
                            t_rows = c_obj.execute(
                                f"SELECT local_type, message_content, compress_content FROM {qt} WHERE {type_clause} ORDER BY create_time DESC LIMIT ?",
                                (sql_scan_cap,),
                            ).fetchall()
                        sql_scan_cap -= len(t_rows)
                        for ltype, mc, cc in t_rows:
                            if valid_target <= 0:
                                break
                            raw = decompress_wechat_payload(mc) or decompress_wechat_payload(cc)
                            _, raw = self.parser._strip_group_prefix(raw, is_room)
                            if include_marketing and ltype != 1:
                                _, raw = self.parser._visible_message_text(raw, int(ltype or 0))
                            cleaned_txt = clean_message_for_wordcloud(
                                raw,
                                ltype=int(ltype or 1),
                                include_marketing=include_marketing,
                                cfg=filter_cfg,
                            )
                            if not cleaned_txt:
                                continue
                            if not include_marketing and is_duplicate_template_message(cleaned_txt, seen_session_texts):
                                continue
                            valid_target -= 1
                            for w in tokenize_for_wordcloud(
                                cleaned_txt, stopwords, include_marketing=include_marketing
                            ):
                                word_counter[w] += 1
                    except sqlite3.Error:
                        continue
        finally:
            for c_obj in open_conns.values():
                c_obj.close()

        peak_day, peak_day_cnt = daily.most_common(1)[0] if daily else ("", 0)
        peak_hour = max(range(24), key=lambda h: hourly[h]) if any(hourly) else 0
        sorted_months = [{"month": k, "count": monthly[k]} for k in sorted(monthly.keys())[-12:]]

        # Recent 30 active days trend
        sorted_days = [{"date": k, "count": daily[k]} for k in sorted(daily.keys())[-30:]]

        result = {
            "status": "ok",
            "year": year,
            "total_messages": total_messages,
            "sent_count": sent_count,
            "received_count": received_count,
            "sent_ratio": round(sent_count / max(total_messages, 1) * 100, 1),
            "active_days": len(daily),
            "private_chat_count": len(private_ranking),
            "group_chat_count": len(group_ranking),
            "peak_hour": peak_hour,
            "peak_day": peak_day,
            "peak_day_count": peak_day_cnt,
            "earliest_time": datetime.fromtimestamp(earliest_ts).strftime("%Y-%m-%d %H:%M:%S") if earliest_ts else "",
            "earliest_contact": self.parser.get_contact_display_name(earliest_talker) if earliest_talker else "",
            "latest_time": datetime.fromtimestamp(latest_ts).strftime("%Y-%m-%d %H:%M:%S") if latest_ts else "",
            "hourly_distribution": hourly,
            "weekday_heatmap": weekday_hour,
            "monthly_trend": sorted_months,
            "daily_trend": sorted_days,
            "type_counts": dict(type_counts),
            "top_contacts": private_ranking[:20],
            "top_groups": group_ranking[:20],
            "word_cloud": [{"word": w, "count": c} for w, c in word_counter.most_common(50)],
            "word_cloud_mode": "include_marketing" if include_marketing else "real_chat",
            "word_cloud_scope_note": WORDCLOUD_SCOPE_NOTE_ALL if include_marketing else WORDCLOUD_SCOPE_NOTE_REAL,
        }
        self._overview_cache = (time.time(), cache_key, result)
        return result

    # ------------------------------------------------------------------
    # ⑤ 群聊深度分析（群成员发言排行、夜猫子、群词云）
    # ------------------------------------------------------------------
    def get_group_analytics(
        self,
        group_username: str,
        limit: int = 5000,
        exclude_words: Optional[List[str]] = None,
        include_marketing: bool = False,
    ) -> Dict[str, Any]:
        msgs = self.parser.get_messages(group_username, limit=limit)
        group_name = self.parser.get_contact_display_name(group_username)
        member_total = self.parser._chatroom_member_count.get(group_username, 0)
        scope_mode = "include_marketing" if include_marketing else "real_chat"
        scope_note = WORDCLOUD_SCOPE_NOTE_ALL if include_marketing else WORDCLOUD_SCOPE_NOTE_REAL
        if not msgs:
            return {
                "status": "ok",
                "talker": group_username,
                "display_name": group_name,
                "member_count": member_total,
                "total_messages": 0,
                "members_ranking": [],
                "word_cloud_mode": scope_mode,
                "word_cloud_scope_note": scope_note,
            }

        filter_cfg = load_wordcloud_filter_config()
        stopwords = self._build_stopwords(exclude_words, include_marketing=include_marketing)
        speaker_counts = Counter()
        speaker_night = Counter()
        speaker_meta: Dict[str, Dict[str, str]] = {}
        hourly = [0] * 24
        type_counts = Counter()
        word_counter = Counter()
        active_days = set()
        seen_group_texts: Dict[str, int] = {}

        for m in msgs:
            m_type = int(m.get("type") or 0)
            if m_type in (10000, 10002):
                continue
            su = m.get("sender_username") or m.get("sender_name") or "unknown"
            sname = m.get("sender_name") or "群成员"
            speaker_counts[su] += 1
            if su not in speaker_meta:
                speaker_meta[su] = {
                    "username": su,
                    "display_name": sname,
                    "avatar_url": m.get("sender_avatar") or self.parser.get_contact_avatar(su),
                }
            type_counts[m.get("type_name") or "其他"] += 1
            ts = m.get("timestamp")
            if ts:
                dt = datetime.fromtimestamp(ts)
                hourly[dt.hour] += 1
                active_days.add(dt.strftime("%Y-%m-%d"))
                if dt.hour >= 23 or dt.hour < 5:
                    speaker_night[su] += 1

            # 群内若混入机器人账号发言，默认真实聊天词云中跳过该机器人消息
            if not include_marketing and is_bot_or_system_account(su, display_name=sname, parser=self.parser, cfg=filter_cfg):
                continue
            cleaned_txt = clean_message_for_wordcloud(
                str(m.get("content") or ""),
                ltype=m_type,
                include_marketing=include_marketing,
                cfg=filter_cfg,
            )
            if cleaned_txt:
                if not include_marketing and is_duplicate_template_message(cleaned_txt, seen_group_texts):
                    continue
                for w in tokenize_for_wordcloud(cleaned_txt, stopwords, include_marketing=include_marketing):
                    word_counter[w] += 1

        total_eff = sum(speaker_counts.values()) or 1
        ranking = []
        for su, cnt in speaker_counts.most_common(25):
            meta = speaker_meta.get(su, {})
            ranking.append({
                "username": su,
                "display_name": meta.get("display_name", su),
                "avatar_url": meta.get("avatar_url", ""),
                "count": cnt,
                "ratio": round(cnt / total_eff * 100, 1),
                "night_count": speaker_night[su],
            })

        return {
            "status": "ok",
            "talker": group_username,
            "display_name": group_name,
            "member_count": max(member_total, len(speaker_counts)),
            "active_speakers": len(speaker_counts),
            "total_messages": len(msgs),
            "active_days": len(active_days),
            "hourly_distribution": hourly,
            "type_counts": dict(type_counts),
            "members_ranking": ranking,
            "word_cloud": [{"word": w, "count": c} for w, c in word_counter.most_common(40)],
            "word_cloud_mode": scope_mode,
            "word_cloud_scope_note": scope_note,
        }

    # ------------------------------------------------------------------
    # ⑤ 年度报告 + 双人报告
    # ------------------------------------------------------------------
    def get_available_years(self) -> List[int]:
        self.parser._ensure_fresh_metadata()
        shards = self.parser.list_message_shards()
        if not shards:
            return [datetime.now().year]
        years: Set[int] = set()
        for db_name in shards:
            s_lo, s_hi = self._get_shard_time_bounds(db_name)
            if s_lo and s_lo > 946684800:
                years.add(datetime.fromtimestamp(s_lo).year)
            if s_hi and s_hi > 946684800:
                years.add(datetime.fromtimestamp(s_hi).year)
        if years:
            lo, hi = min(years), max(years)
            return list(range(hi, lo - 1, -1))
        return [datetime.now().year]

    def get_annual_report(
        self,
        year: int = 0,
        exclude_words: Optional[List[str]] = None,
        include_marketing: bool = False,
    ) -> Dict[str, Any]:
        overview = self.get_global_overview(
            exclude_words=exclude_words,
            year=year,
            include_marketing=include_marketing,
        )
        start_ts = int(datetime(year, 1, 1).timestamp()) if year > 0 else 0
        end_ts = int(datetime(year + 1, 1, 1).timestamp()) if year > 0 else 4_102_444_800

        # Compute late-night companion (23:00 - 04:59 private chat) & first message quote across all shards
        night_counter: Counter = Counter()
        month_12 = [0] * 12
        first_quote = ""
        first_quote_time = ""
        first_quote_contact = ""

        shards = self.parser.list_message_shards()
        active_shards = []
        for db_n in shards:
            if year > 0:
                s_lo, s_hi = self._get_shard_time_bounds(db_n)
                if s_lo is not None and s_hi is not None and (s_hi < start_ts or s_lo >= end_ts):
                    continue
            active_shards.append(db_n)

        open_conns: Dict[str, sqlite3.Connection] = {}
        try:
            for db_n in active_shards:
                c_obj = self._open_ro(db_n)
                if c_obj:
                    open_conns[db_n] = c_obj

            for cand in overview.get("top_contacts", [])[:30]:
                u = cand["username"]
                t_name, u_shards, _ = self.parser._resolve_session_shards(u)
                qt = '"' + t_name.replace('"', '""') + '"'
                for db_n in u_shards:
                    c_obj = open_conns.get(db_n)
                    if not c_obj:
                        continue
                    try:
                        rows = c_obj.execute(
                            f"SELECT create_time FROM {qt} WHERE create_time >= ? AND create_time < ?",
                            (start_ts, end_ts),
                        ).fetchall()
                        for (ts,) in rows:
                            if not ts:
                                continue
                            dt = datetime.fromtimestamp(ts)
                            month_12[dt.month - 1] += 1
                            if dt.hour >= 23 or dt.hour < 5:
                                night_counter[u] += 1
                    except sqlite3.Error:
                        continue

            # Fetch earliest message text in period from top contacts (search oldest shard first)
            earliest_row_ts = None
            for cand in overview.get("top_contacts", [])[:25]:
                u = cand["username"]
                t_name, u_shards, _ = self.parser._resolve_session_shards(u)
                qt = '"' + t_name.replace('"', '""') + '"'
                for db_n in reversed(u_shards):
                    c_obj = open_conns.get(db_n)
                    if not c_obj:
                        continue
                    try:
                        r = c_obj.execute(
                            f"SELECT create_time, message_content, compress_content FROM {qt} WHERE local_type = 1 AND create_time >= ? AND create_time < ? ORDER BY create_time ASC LIMIT 5",
                            (start_ts, end_ts),
                        ).fetchall()
                        for row_ts, row_mc, row_cc in r:
                            if not row_ts:
                                continue
                            raw_txt = (decompress_wechat_payload(row_mc) or decompress_wechat_payload(row_cc)).strip()
                            txt = strip_quote_and_system_shells(raw_txt)
                            if txt:
                                if earliest_row_ts is None or row_ts < earliest_row_ts:
                                    earliest_row_ts = row_ts
                                    first_quote = txt[:100]
                                    first_quote_time = datetime.fromtimestamp(row_ts).strftime("%Y-%m-%d %H:%M")
                                    first_quote_contact = cand["display_name"]
                                break
                    except sqlite3.Error:
                        continue
        finally:
            for c_obj in open_conns.values():
                c_obj.close()

        night_buddy = None
        if night_counter:
            nu, ncnt = night_counter.most_common(1)[0]
            night_buddy = {
                "username": nu,
                "display_name": self.parser.get_contact_display_name(nu),
                "avatar_url": self.parser.get_contact_avatar(nu),
                "night_messages": ncnt,
            }

        sent = overview.get("sent_count", 0)
        recv = overview.get("received_count", 0)
        balance_rate = round(min(sent, recv) / max(sent, recv, 1) * 100, 1)

        return {
            "status": "ok",
            "year": year,
            "period_label": f"{year} 年度" if year > 0 else "历史全量",
            "available_years": self.get_available_years(),
            "total_messages": overview.get("total_messages", 0),
            "sent_count": sent,
            "received_count": recv,
            "balance_rate": balance_rate,
            "active_days": overview.get("active_days", 0),
            "private_chat_count": overview.get("private_chat_count", 0),
            "group_chat_count": overview.get("group_chat_count", 0),
            "peak_day": overview.get("peak_day", ""),
            "peak_day_count": overview.get("peak_day_count", 0),
            "peak_hour": overview.get("peak_hour", 0),
            "first_memory": {
                "time": first_quote_time or overview.get("earliest_time", ""),
                "contact": first_quote_contact or overview.get("earliest_contact", ""),
                "quote": first_quote,
            },
            "night_companion": night_buddy,
            "month_12_counts": month_12,
            "top_friends": overview.get("top_contacts", [])[:10],
            "top_groups": overview.get("top_groups", [])[:5],
            "word_cloud": overview.get("word_cloud", [])[:30],
            "word_cloud_mode": overview.get("word_cloud_mode", "real_chat"),
            "word_cloud_scope_note": overview.get("word_cloud_scope_note", WORDCLOUD_SCOPE_NOTE_REAL),
        }

    def get_dual_report(
        self,
        talker: str,
        year: int = 0,
        exclude_words: Optional[List[str]] = None,
        include_marketing: bool = False,
    ) -> Dict[str, Any]:
        all_msgs = self.parser.get_messages(talker, limit=0)
        if year > 0:
            start_ts = int(datetime(year, 1, 1).timestamp())
            end_ts = int(datetime(year + 1, 1, 1).timestamp())
            msgs = [m for m in all_msgs if start_ts <= int(m.get("timestamp") or 0) < end_ts]
        else:
            msgs = all_msgs

        partner_name = self.parser.get_contact_display_name(talker)
        partner_avatar = self.parser.get_contact_avatar(talker)
        scope_mode = "include_marketing" if include_marketing else "real_chat"
        scope_note = WORDCLOUD_SCOPE_NOTE_ALL if include_marketing else WORDCLOUD_SCOPE_NOTE_REAL
        if not msgs:
            return {
                "status": "ok",
                "talker": talker,
                "display_name": partner_name,
                "avatar_url": partner_avatar,
                "year": year,
                "total_messages": 0,
                "word_cloud_mode": scope_mode,
                "word_cloud_scope_note": scope_note,
            }

        filter_cfg = load_wordcloud_filter_config()
        stopwords = self._build_stopwords(exclude_words, include_marketing=include_marketing)
        self_cnt = 0
        other_cnt = 0
        self_chars = 0
        other_chars = 0
        weekday_hour = [[0] * 24 for _ in range(7)]
        daily = Counter()
        self_words = Counter()
        other_words = Counter()
        reply_latencies_self: List[int] = []
        reply_latencies_other: List[int] = []

        prev_is_self = None
        prev_ts = 0
        first_text_msg = None
        seen_dual_texts: Dict[str, int] = {}

        for m in msgs:
            is_self = bool(m.get("is_self"))
            ts = int(m.get("timestamp") or 0)
            txt = str(m.get("content") or "")
            if is_self:
                self_cnt += 1
                if m.get("type") == 1:
                    self_chars += len(txt)
            else:
                other_cnt += 1
                if m.get("type") == 1:
                    other_chars += len(txt)

            if first_text_msg is None and m.get("type") == 1 and txt:
                clean_first = strip_quote_and_system_shells(txt, cfg=filter_cfg)
                if clean_first:
                    first_text_msg = {
                        "time": m.get("create_time", ""),
                        "sender": "我" if is_self else partner_name,
                        "content": clean_first[:140],
                    }

            if ts > 0:
                dt = datetime.fromtimestamp(ts)
                weekday_hour[dt.weekday()][dt.hour] += 1
                daily[dt.strftime("%Y-%m-%d")] += 1
                if prev_is_self is not None and prev_is_self != is_self and 0 < (ts - prev_ts) <= 7200:
                    if is_self:
                        reply_latencies_self.append(ts - prev_ts)
                    else:
                        reply_latencies_other.append(ts - prev_ts)
                prev_is_self = is_self
                prev_ts = ts

            cleaned_txt = clean_message_for_wordcloud(
                txt,
                ltype=int(m.get("type") or 0),
                include_marketing=include_marketing,
                cfg=filter_cfg,
            )
            if cleaned_txt:
                if include_marketing or not is_duplicate_template_message(cleaned_txt, seen_dual_texts):
                    for w in tokenize_for_wordcloud(cleaned_txt, stopwords, include_marketing=include_marketing):
                        if is_self:
                            self_words[w] += 1
                        else:
                            other_words[w] += 1

        # Compute longest consecutive streak days
        sorted_dates = sorted(daily.keys())
        max_streak = 0
        cur_streak = 0
        prev_date_obj = None
        for ds in sorted_dates:
            d_obj = datetime.strptime(ds, "%Y-%m-%d").date()
            if prev_date_obj and (d_obj - prev_date_obj).days == 1:
                cur_streak += 1
            else:
                cur_streak = 1
            max_streak = max(max_streak, cur_streak)
            prev_date_obj = d_obj

        # Peak weekday + hour
        best_wd, best_hr, best_val = 0, 0, 0
        for wd in range(7):
            for hr in range(24):
                if weekday_hour[wd][hr] > best_val:
                    best_val = weekday_hour[wd][hr]
                    best_wd, best_hr = wd, hr
        wd_names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

        def _median_sec(arr: List[int]) -> int:
            if not arr:
                return 0
            s = sorted(arr)
            return s[len(s) // 2]

        shared_words = []
        for w in set(self_words.keys()) & set(other_words.keys()):
            shared_words.append({"word": w, "count": self_words[w] + other_words[w]})
        shared_words.sort(key=lambda x: x["count"], reverse=True)

        first_ts = int(msgs[0].get("timestamp") or 0)
        last_ts = int(msgs[-1].get("timestamp") or 0)
        span_days = max(1, (last_ts - first_ts) // 86400 + 1) if (first_ts and last_ts) else 1
        peak_day, peak_day_cnt = daily.most_common(1)[0] if daily else ("", 0)

        return {
            "status": "ok",
            "talker": talker,
            "display_name": partner_name,
            "avatar_url": partner_avatar,
            "year": year,
            "period_label": f"{year} 年" if year > 0 else "相识以来",
            "total_messages": len(msgs),
            "span_days": span_days,
            "active_days": len(daily),
            "max_streak_days": max_streak,
            "peak_day": peak_day,
            "peak_day_count": peak_day_cnt,
            "self_count": self_cnt,
            "other_count": other_cnt,
            "self_chars": self_chars,
            "other_chars": other_chars,
            "balance_rate": round(min(self_cnt, other_cnt) / max(self_cnt, other_cnt, 1) * 100, 1),
            "median_reply_self_sec": _median_sec(reply_latencies_self),
            "median_reply_other_sec": _median_sec(reply_latencies_other),
            "peak_slot_label": f"{wd_names[best_wd]} {best_hr:02d}:00",
            "weekday_heatmap": weekday_hour,
            "first_story": first_text_msg or {
                "time": msgs[0].get("create_time", ""),
                "sender": msgs[0].get("sender_name", ""),
                "content": msgs[0].get("content", ""),
            },
            "shared_words": shared_words[:18],
            "self_top_words": [{"word": w, "count": c} for w, c in self_words.most_common(12)],
            "other_top_words": [{"word": w, "count": c} for w, c in other_words.most_common(12)],
            "word_cloud_mode": scope_mode,
            "word_cloud_scope_note": scope_note,
        }

    # ------------------------------------------------------------------
    # ⑥ 我的足迹（联络时间线 + @我聚合） & 关系时间线里程碑
    # ------------------------------------------------------------------
    def get_my_footprint(
        self,
        days: int = 7,
        start_date: str = "",
        end_date: str = "",
        query: str = "",
    ) -> Dict[str, Any]:
        now = datetime.now()
        if start_date and end_date:
            try:
                start_dt = datetime.strptime(start_date, "%Y-%m-%d")
                end_dt = datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)
                range_label = f"{start_date} 至 {end_date}"
            except ValueError:
                start_dt = now - timedelta(days=max(1, days))
                end_dt = now + timedelta(minutes=5)
                range_label = f"近 {days} 天"
        else:
            days = max(1, min(int(days or 7), 365))
            if days == 1:
                start_dt = now.replace(hour=0, minute=0, second=0, microsecond=0)
                range_label = "今天"
            else:
                start_dt = now - timedelta(days=days)
                range_label = f"近 {days} 天"
            end_dt = now + timedelta(minutes=5)

        start_ts = int(start_dt.timestamp())
        end_ts = int(end_dt.timestamp())
        needle = str(query or "").strip().casefold()

        # Identify my display nickname for @mention detection
        my_names = {"所有人"}
        for sid in self.parser._self_wxids:
            c = self.parser._contacts.get(sid)
            if c and c.get("nick_name"):
                my_names.add(c["nick_name"])

        self.parser._ensure_fresh_metadata()
        shards = self.parser.list_message_shards()
        if not shards:
            return {"status": "ok", "timeline": [], "mentions": []}

        # 仅打开与目标时间段 [start_ts, end_ts) 有交集的分片（如近 7 天查询 0.1ms 剪掉历史分片）
        active_shards: List[str] = []
        for db_n in shards:
            s_lo, s_hi = self._get_shard_time_bounds(db_n)
            if s_lo is not None and s_hi is not None and (s_hi < start_ts or s_lo >= end_ts):
                continue
            active_shards.append(db_n)

        if not active_shards:
            return {
                "status": "ok",
                "range_label": range_label,
                "incoming_contacts": 0,
                "replied_contacts": 0,
                "outgoing_contacts": 0,
                "reply_rate": 100.0,
                "mention_count": 0,
                "involved_groups": 0,
                "mentions": [],
                "timeline": [],
            }

        incoming_peers: Set[str] = set()
        replied_peers: Set[str] = set()
        outgoing_peers: Set[str] = set()
        mentions: List[Dict[str, Any]] = []
        involved_groups: Set[str] = set()
        timeline_events: List[Dict[str, Any]] = []

        open_conns: Dict[str, sqlite3.Connection] = {}
        self_ids_by_db: Dict[str, Set[int]] = {}
        try:
            for db_n in active_shards:
                c_obj = self._open_ro(db_n)
                if c_obj:
                    open_conns[db_n] = c_obj
                    self_ids_by_db[db_n] = self._resolve_shard_self_ids(c_obj, db_n)

            active_set = set(active_shards)
            for t, t_shards in self.parser._msg_table_shards.items():
                rel_shards = [s for s in t_shards if s in active_set]
                if not rel_shards:
                    continue
                md5_hash = t[4:]
                user = self.parser._hash2user.get(md5_hash, "")
                if not user or user.endswith("@weclaw") or self.parser.get_biz_category(user):
                    continue
                if user in ("brandsessionholder", "brandservicesessionholder", "@placeholder_foldgroup", "notifymessage"):
                    continue

                qt = '"' + t.replace('"', '""') + '"'
                merged_rows: List[Tuple[str, int, int, int, int, Any, Any]] = []
                seen_svr: Set[str] = set()
                for db_n in rel_shards:
                    _cnt, t_mn, t_mx = self.parser._get_table_stats(db_n, t)
                    if t_mx is not None and t_mx < start_ts:
                        continue
                    if t_mn is not None and t_mn >= end_ts:
                        continue
                    c_obj = open_conns.get(db_n)
                    if not c_obj:
                        continue
                    try:
                        part_rows = c_obj.execute(
                            f"""
                            SELECT local_id, server_id, local_type, real_sender_id, create_time, message_content, compress_content
                            FROM {qt}
                            WHERE create_time >= ? AND create_time < ?
                            ORDER BY create_time ASC
                            """,
                            (start_ts, end_ts),
                        ).fetchall()
                        for lid, srv_id, ltype, sid, ts, mc, cc in part_rows:
                            srv_s = str(srv_id) if (srv_id is not None and str(srv_id) not in ("", "0")) else ""
                            if srv_s:
                                if srv_s in seen_svr:
                                    continue
                                seen_svr.add(srv_s)
                            merged_rows.append((db_n, lid, ltype, sid, ts, mc, cc))
                    except sqlite3.Error:
                        continue

                if not merged_rows:
                    continue
                if len(rel_shards) > 1:
                    merged_rows.sort(key=lambda item: item[4])

                disp_name = self.parser.get_contact_display_name(user)
                is_room = user.endswith("@chatroom")

                if is_room:
                    involved_groups.add(user)
                    for db_n, lid, ltype, sid, ts, mc, cc in merged_rows:
                        self_sender_ids = self_ids_by_db.get(db_n, set())
                        if sid in self_sender_ids or (
                            ltype != 1 and (int(ltype or 0) & 0xFFFFFFFF) != 49
                        ):
                            continue
                        raw = decompress_wechat_payload(mc) or decompress_wechat_payload(cc)
                        prefix, body = self.parser._strip_group_prefix(raw, True)
                        _, vis = self.parser._visible_message_text(body, ltype)
                        is_at_me = False
                        for mn in my_names:
                            if f"@{mn}" in vis or f"＠{mn}" in vis:
                                is_at_me = True
                                break
                        if not is_at_me and "<atuserlist>" in raw:
                            for sw in self.parser._self_wxids:
                                if sw in raw:
                                    is_at_me = True
                                    break
                        if is_at_me:
                            db_map = self.parser._db_name2id.get(db_n, {})
                            su = db_map.get(sid) or prefix or ""
                            sname = self.parser.get_contact_display_name(su, room_username=user) if su else "群成员"
                            dt_str = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
                            enc_lid = encode_shard_local_id(db_n, lid)
                            item_m = {
                                "group_username": user,
                                "group_name": disp_name,
                                "sender_name": sname,
                                "local_id": enc_lid,
                                "timestamp": ts,
                                "create_time": dt_str,
                                "content": vis.strip()[:240],
                            }
                            if not needle or needle in f"{disp_name} {sname} {vis}".casefold():
                                mentions.append(item_m)
                                timeline_events.append({
                                    "kind": "mention",
                                    "username": user,
                                    "display_name": disp_name,
                                    "avatar_url": self.parser.get_contact_avatar(user),
                                    "sender_name": sname,
                                    "start_ts": ts,
                                    "start_time": dt_str,
                                    "end_time": dt_str,
                                    "duration_min": 1,
                                    "summary": vis.strip()[:140],
                                })
                else:
                    # Segment private conversation (gap > 45 min starts a new segment)
                    has_in = False
                    has_out = False
                    segments = []
                    cur_seg = None
                    for db_n, lid, ltype, sid, ts, mc, cc in merged_rows:
                        if ltype in (10000, 10002):
                            continue
                        is_self = sid in self_ids_by_db.get(db_n, set())
                        if is_self:
                            has_out = True
                        else:
                            has_in = True
                        raw = decompress_wechat_payload(mc) or decompress_wechat_payload(cc)
                        _, vis = self.parser._visible_message_text(raw, ltype)
                        if cur_seg and (ts - cur_seg["end_ts"] <= 2700):
                            cur_seg["end_ts"] = ts
                            if is_self:
                                cur_seg["out_cnt"] += 1
                            else:
                                cur_seg["in_cnt"] += 1
                            if vis and len(cur_seg["sample"]) < 80:
                                cur_seg["sample"] = vis.strip()[:120]
                        else:
                            cur_seg = {
                                "start_ts": ts,
                                "end_ts": ts,
                                "in_cnt": 0 if is_self else 1,
                                "out_cnt": 1 if is_self else 0,
                                "sample": vis.strip()[:120] if vis else "",
                            }
                            segments.append(cur_seg)

                    if has_in:
                        incoming_peers.add(user)
                        if has_out:
                            replied_peers.add(user)
                    if has_out:
                        outgoing_peers.add(user)

                    for seg in segments:
                        if needle and needle not in f"{disp_name} {seg['sample']}".casefold():
                            continue
                        timeline_events.append({
                            "kind": "private_segment",
                            "username": user,
                            "display_name": disp_name,
                            "avatar_url": self.parser.get_contact_avatar(user),
                            "start_ts": seg["start_ts"],
                            "start_time": datetime.fromtimestamp(seg["start_ts"]).strftime("%Y-%m-%d %H:%M"),
                            "end_time": datetime.fromtimestamp(seg["end_ts"]).strftime("%H:%M"),
                            "duration_min": max(1, round((seg["end_ts"] - seg["start_ts"]) / 60)),
                            "incoming_count": seg["in_cnt"],
                            "outgoing_count": seg["out_cnt"],
                            "replied": seg["in_cnt"] > 0 and seg["out_cnt"] > 0,
                            "summary": seg["sample"],
                        })
        finally:
            for c_obj in open_conns.values():
                c_obj.close()

        mentions.sort(key=lambda x: x["timestamp"], reverse=True)
        timeline_events.sort(key=lambda x: x["start_ts"], reverse=True)
        reply_rate = round(len(replied_peers) / max(len(incoming_peers), 1) * 100, 1) if incoming_peers else 100.0

        return {
            "status": "ok",
            "range_label": range_label,
            "incoming_contacts": len(incoming_peers),
            "replied_contacts": len(replied_peers),
            "outgoing_contacts": len(outgoing_peers),
            "reply_rate": reply_rate,
            "mention_count": len(mentions),
            "involved_groups": len(involved_groups),
            "mentions": mentions[:100],
            "timeline": timeline_events[:150],
        }

    def get_relationship_timeline(self, talker: str) -> Dict[str, Any]:
        """计算与某位好友的关系时间线 / 共同旅程里程碑"""
        msgs = self.parser.get_messages(talker, limit=0)
        disp_name = self.parser.get_contact_display_name(talker)
        if not msgs:
            return {"status": "ok", "talker": talker, "display_name": disp_name, "milestones": [], "total_messages": 0}

        milestones: List[Dict[str, Any]] = []
        first_m = msgs[0]
        last_m = msgs[-1]
        milestones.append({
            "badge": "起点",
            "title": "故事的第一页",
            "date": first_m.get("create_time", ""),
            "desc": f"{first_m.get('sender_name','')}：{first_m.get('content','')[:100]}",
        })

        first_img = next((m for m in msgs if m.get("type") == 3), None)
        if first_img:
            milestones.append({
                "badge": "影像",
                "title": "第一次分享画面",
                "date": first_img.get("create_time", ""),
                "desc": f"由 {first_img.get('sender_name','')} 发出了本地记录里的第一张图片",
            })

        first_voice = next((m for m in msgs if m.get("type") == 34), None)
        if first_voice:
            milestones.append({
                "badge": "声音",
                "title": "第一条语音记忆",
                "date": first_voice.get("create_time", ""),
                "desc": f"由 {first_voice.get('sender_name','')} 留下了最早的一条语音消息",
            })

        # Longest continuous conversation (gap <= 20 min) & longest silence gap
        best_session = (0, 0, "", 0)  # (duration_sec, count, start_time, start_ts)
        cur_start_ts = int(msgs[0].get("timestamp") or 0)
        cur_start_str = msgs[0].get("create_time", "")
        cur_prev_ts = cur_start_ts
        cur_cnt = 1

        max_gap_sec = 0
        gap_resume_msg = None
        daily = Counter()
        best_night = None

        for m in msgs[1:]:
            ts = int(m.get("timestamp") or 0)
            if not ts:
                continue
            dt = datetime.fromtimestamp(ts)
            daily[dt.strftime("%Y-%m-%d")] += 1
            if (dt.hour >= 23 or dt.hour < 4) and best_night is None and m.get("type") == 1:
                best_night = m

            gap = ts - cur_prev_ts
            if gap <= 1200:
                cur_cnt += 1
            else:
                dur = cur_prev_ts - cur_start_ts
                if cur_cnt >= 6 and (dur, cur_cnt) > (best_session[0], best_session[1]):
                    best_session = (dur, cur_cnt, cur_start_str, cur_start_ts)
                if gap > max_gap_sec:
                    max_gap_sec = gap
                    gap_resume_msg = m
                cur_start_ts = ts
                cur_start_str = m.get("create_time", "")
                cur_cnt = 1
            cur_prev_ts = ts

        dur = cur_prev_ts - cur_start_ts
        if cur_cnt >= 6 and (dur, cur_cnt) > (best_session[0], best_session[1]):
            best_session = (dur, cur_cnt, cur_start_str, cur_start_ts)

        if best_session[1] >= 6:
            mins = max(1, round(best_session[0] / 60))
            milestones.append({
                "badge": "深聊",
                "title": "最投入的一次长谈",
                "date": best_session[2],
                "desc": f"连续对话持续 {mins} 分钟，双方一口气往来了 {best_session[1]} 条消息",
            })

        if daily:
            pday, pcnt = daily.most_common(1)[0]
            if pcnt >= 10:
                milestones.append({
                    "badge": "峰值",
                    "title": "聊得最热火朝天的一天",
                    "date": pday,
                    "desc": f"在 {pday} 这一天，你们共留下了 {pcnt} 条聊天记录",
                })

        if best_night:
            milestones.append({
                "badge": "星光",
                "title": "深夜未眠的陪伴",
                "date": best_night.get("create_time", ""),
                "desc": f"{best_night.get('sender_name','')}：“{best_night.get('content','')[:80]}”",
            })

        if max_gap_sec >= 7 * 86400 and gap_resume_msg:
            gap_days = max_gap_sec // 86400
            milestones.append({
                "badge": "重逢",
                "title": f"留白 {gap_days} 天后的重逢",
                "date": gap_resume_msg.get("create_time", ""),
                "desc": f"时隔 {gap_days} 天再次响起消息：{gap_resume_msg.get('sender_name','')}「{gap_resume_msg.get('content','')[:70]}」",
            })

        milestones.append({
            "badge": "当下",
            "title": "最近一次停留",
            "date": last_m.get("create_time", ""),
            "desc": f"{last_m.get('sender_name','')}：{last_m.get('content','')[:100]}",
        })

        span_days = max(1, (int(last_m.get("timestamp") or 0) - int(first_m.get("timestamp") or 0)) // 86400 + 1)
        return {
            "status": "ok",
            "talker": talker,
            "display_name": disp_name,
            "avatar_url": self.parser.get_contact_avatar(talker),
            "total_messages": len(msgs),
            "span_days": span_days,
            "active_days": len(daily) or 1,
            "milestones": milestones,
        }

    # ------------------------------------------------------------------
    # ⑫ 防撤回只读排查面板
    # ------------------------------------------------------------------
    def get_recalled_messages(
        self,
        state_store: Any,
        talker: str = "",
        limit: int = 80,
    ) -> Dict[str, Any]:
        targets = [talker] if talker else [s["username"] for s in self.parser.list_sessions(limit=120, collapse_biz=False)]
        items: List[Dict[str, Any]] = []
        recovered_cnt = 0
        overwritten_cnt = 0

        for u in targets:
            if not u or u.startswith("gh_"):
                continue
            snaps = state_store.get_session_snapshots(u) if state_store else {}
            msgs = self.parser.get_messages(u, limit=400, snapshot_lookup=snaps)
            disp = self.parser.get_contact_display_name(u)
            for m in msgs:
                if not m.get("is_recalled"):
                    continue
                orig = m.get("recalled_original") or ""
                if orig:
                    recovered_cnt += 1
                else:
                    overwritten_cnt += 1
                items.append({
                    "session_username": u,
                    "session_title": disp,
                    "local_id": m.get("local_id"),
                    "server_id": m.get("server_id"),
                    "create_time": m.get("create_time"),
                    "timestamp": m.get("timestamp") or 0,
                    "notice_text": m.get("content", ""),
                    "recalled_original": orig,
                    "recall_source": m.get("recall_source", "overwritten"),
                })

        items.sort(key=lambda x: x["timestamp"], reverse=True)
        return {
            "status": "ok",
            "total_recalled": len(items),
            "recovered_count": recovered_cnt,
            "overwritten_count": overwritten_cnt,
            "items": items[:limit],
            "note": (
                "本工作台严格只读：仅展示数据库中通过【引用回复节点残留】或【工作台同步前只读快照】"
                "可查到的撤回消息原文；已被微信客户端原地覆写的历史撤回记录无法凭空恢复。"
            ),
        }
