#!/usr/bin/env python3
"""
微信 4.x 本地解密数据库解析模块
提供联系人映射、会话列表聚合、单会话消息提取、ZSTD 极速解压与多格式内容清洗。
"""

import base64
import bisect
import hashlib
import html as _html_mod
import json
import re
import sqlite3
import subprocess
import sys
import time
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple, Set

_LOCAL_LIB = Path(__file__).resolve().parent / "lib"
if _LOCAL_LIB.exists() and str(_LOCAL_LIB) not in sys.path:
    sys.path.insert(0, str(_LOCAL_LIB))

import threading

try:
    import zstandard as zstd
except ImportError:
    zstd = None

try:
    from compression import zstd as _stdlib_zstd  # Python 3.14+ 标准库原生 ZSTD
except ImportError:
    _stdlib_zstd = None

from modules.shard_index import (
    INDEX_FILENAME,
    INDEX_SCHEMA_VERSION,
    PLACEHOLDER_BY_TYPE,
    decode_shard_local_id,
    discover_shards_in_dir,
    encode_shard_local_id,
    shard_number,
    stat_file_sig,
)

# ZstdDecompressor 不是线程安全的：多个请求线程和后台调度线程共用同一个实例
# 会在 C 层段错误（2026-12-04 工作台崩溃的根因）。每个线程各用一个。
_tls = threading.local()


def _get_dctx():
    if zstd is None:
        return None
    d = getattr(_tls, "dctx", None)
    if d is None:
        d = zstd.ZstdDecompressor()
        _tls.dctx = d
    return d


def decompress_wechat_payload(data: Any) -> str:
    """解密/解压微信存储的 ZSTD 压缩包或纯文本"""
    if not data:
        return ""
    if isinstance(data, str):
        data = data.encode("utf-8", errors="ignore")
    if data.startswith(b"\x28\xb5\x2f\xfd"):
        _dctx = _get_dctx()
        if _dctx:
            try:
                dec = _dctx.decompress(data)
                return dec.decode("utf-8", errors="ignore")
            except Exception:
                pass
        if _stdlib_zstd is not None:
            try:
                dec = _stdlib_zstd.decompress(data)
                return dec.decode("utf-8", errors="ignore")
            except Exception:
                pass
        # 兼容备选：调用本地 zstd 命令行极速解压
        zstd_bin = "/opt/homebrew/bin/zstd" if Path("/opt/homebrew/bin/zstd").exists() else "zstd"
        try:
            p = subprocess.run([zstd_bin, "-d", "-q"], input=data, capture_output=True, timeout=1.0)
            if p.returncode == 0 and p.stdout:
                return p.stdout.decode("utf-8", errors="ignore")
        except Exception:
            pass
    return data.decode("utf-8", errors="ignore")


class WeChatParser:
    """微信数据库解析与查询引擎。"""

    def __init__(self, decrypted_dir: Path, my_wxid: str = "", read_only: bool = False):
        self.decrypted_dir = Path(decrypted_dir)
        raw_wxid = (my_wxid or "").strip()
        stripped_wxid = re.sub(r"_[0-9a-fA-F]{4}$", "", raw_wxid) if raw_wxid.count("_") >= 2 else raw_wxid
        self.my_wxid = stripped_wxid or raw_wxid
        self._self_wxids = {x for x in (raw_wxid, stripped_wxid) if x}
        self.read_only = read_only
        self._has_contact_local_type = False
        self._meta_lock = threading.RLock()
        self._metadata_sig: Optional[tuple] = None

        self._contacts: Dict[str, Dict[str, Any]] = {}
        self._strangers: Dict[str, Dict[str, str]] = {}
        self._biz_types: Dict[str, int] = {}
        self._chatroom_members: Dict[str, List[str]] = {}
        self._chatroom_member_count: Dict[str, int] = {}
        self._room_member_nicks: Dict[Tuple[str, str], str] = {}
        self._any_room_nick: Dict[str, str] = {}
        self._unnamed_room_titles: Dict[str, str] = {}
        self._name2id: Dict[int, str] = {}
        self._msg_name2id: Dict[int, str] = {}
        self._biz_name2id: Dict[int, str] = {}
        self._all_biz_users: Set[str] = set()
        self._db_name2id: Dict[str, Dict[int, str]] = {}
        self._db_self_ids: Dict[str, Set[int]] = {}
        self._hash2user: Dict[str, str] = {}
        self._msg_table_shards: Dict[str, List[str]] = {}
        self._biz_table_shards: Dict[str, List[str]] = {}
        self._table_stats_cache: Dict[Tuple[str, str], Tuple[int, Optional[int], Optional[int]]] = {}
        self._session_keys_cache: Dict[str, Tuple[tuple, List[Tuple[int, int, int, str, str]]]] = {}
        self._index_fresh_shards: Set[str] = set()
        self._emoticon_db_sig: tuple = ()
        self._emoticon_db_map: Dict[str, Dict[str, str]] = {}
        self._load_metadata()

    def list_message_shards(self) -> List[str]:
        """按分片序号升序返回已解密的聊天主库分片（message_0.db .. message_N.db）。"""
        return discover_shards_in_dir(self.decrypted_dir, "message")

    def list_biz_shards(self) -> List[str]:
        """按分片序号升序返回已解密的公众号/服务号消息分片（biz_message_0.db .. biz_message_N.db）。"""
        return discover_shards_in_dir(self.decrypted_dir, "biz")

    def list_media_shards(self) -> List[str]:
        """按分片序号升序返回已解密的语音媒体库分片（media_0.db .. media_N.db）。"""
        return discover_shards_in_dir(self.decrypted_dir, "media")

    def _compute_metadata_sig(self) -> tuple:
        if not self.decrypted_dir.is_dir():
            return ()
        names = [
            "contact.db",
            "session.db",
            INDEX_FILENAME,
            *self.list_message_shards(),
            *self.list_biz_shards(),
        ]
        sig_items = []
        for nm in names:
            sig_items.append((nm, stat_file_sig(self.decrypted_dir / nm)))
        return tuple(sig_items)

    def _ensure_fresh_metadata(self) -> None:
        cur_sig = self._compute_metadata_sig()
        if cur_sig == self._metadata_sig:
            return
        with self._meta_lock:
            cur_sig = self._compute_metadata_sig()
            if cur_sig != self._metadata_sig:
                self._load_metadata()

    def _open_db(self, db_name: str) -> Optional[sqlite3.Connection]:
        p = self.decrypted_dir / db_name
        if not p.exists():
            return None

        if self.read_only:
            # `mode=ro` prevents SQLite from opening a write-capable connection;
            # `query_only` is a second, SQL-level guard. Do not use immutable=1:
            # active WAL data must remain visible to chat queries.
            conn = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
            conn.execute("PRAGMA query_only = ON")
            return conn

        return sqlite3.connect(str(p))

    def _open_index_ro(self) -> Optional[sqlite3.Connection]:
        idx_path = self.decrypted_dir / INDEX_FILENAME
        if not idx_path.is_file():
            return None
        conn = sqlite3.connect(idx_path.resolve().as_uri() + "?mode=ro", uri=True)
        conn.execute("PRAGMA query_only = ON")
        return conn

    def _load_metadata(self):
        """建立联系人、分片独立 Name2Id、会话表到分片的精确路由以及 MD5 反向索引"""
        self._has_contact_local_type = False
        self._contacts.clear()
        self._strangers.clear()
        self._biz_types.clear()
        self._chatroom_members.clear()
        self._chatroom_member_count.clear()
        self._room_member_nicks.clear()
        self._any_room_nick.clear()
        self._unnamed_room_titles.clear()
        self._name2id.clear()
        self._msg_name2id.clear()
        self._biz_name2id.clear()
        self._all_biz_users.clear()
        self._db_name2id.clear()
        self._db_self_ids.clear()
        self._hash2user.clear()
        self._msg_table_shards.clear()
        self._biz_table_shards.clear()
        self._table_stats_cache.clear()
        self._session_keys_cache.clear()
        self._index_fresh_shards.clear()

        msg_shards = self.list_message_shards()
        biz_shards = self.list_biz_shards()
        msg_shard_set = set(msg_shards)
        biz_shard_set = set(biz_shards)

        # 0. 若存在只读增量索引 .msg_index.sqlite，优先直接装载已对齐分片的表路由与统计
        idx_conn = self._open_index_ro()
        if idx_conn:
            try:
                ver_row = idx_conn.execute(
                    "SELECT val FROM index_info WHERE key='schema_version'"
                ).fetchone()
                if ver_row and str(ver_row[0]) == str(INDEX_SCHEMA_VERSION):
                    for db_n, mt_ns, f_sz in idx_conn.execute(
                        "SELECT db_name, mtime_ns, file_size FROM shard_meta"
                    ).fetchall():
                        db_str = str(db_n)
                        if db_str not in msg_shard_set and db_str not in biz_shard_set:
                            continue
                        cur_f_sig = stat_file_sig(self.decrypted_dir / db_str)
                        if cur_f_sig == (int(mt_ns), int(f_sz)):
                            self._index_fresh_shards.add(db_str)

                    if self._index_fresh_shards:
                        ph = ",".join("?" for _ in self._index_fresh_shards)
                        for db_n, t_n, r_cnt, mn_t, mx_t in idx_conn.execute(
                            f"SELECT db_name, table_name, row_count, min_ts, max_ts "
                            f"FROM table_meta WHERE db_name IN ({ph})",
                            tuple(sorted(self._index_fresh_shards)),
                        ).fetchall():
                            db_str = str(db_n)
                            t_str = str(t_n)
                            self._table_stats_cache[(db_str, t_str)] = (
                                int(r_cnt or 0),
                                int(mn_t) if mn_t is not None else None,
                                int(mx_t) if mx_t is not None else None,
                            )
                            if db_str in msg_shard_set:
                                self._msg_table_shards.setdefault(t_str, []).append(db_str)
                            elif db_str in biz_shard_set:
                                self._biz_table_shards.setdefault(t_str, []).append(db_str)
            except sqlite3.Error:
                self._index_fresh_shards.clear()
                self._table_stats_cache.clear()
                self._msg_table_shards.clear()
                self._biz_table_shards.clear()
            finally:
                idx_conn.close()

        # 1. 加载全部 message_*.db 分片各自独立的 Name2Id 及未索引分片的表名路由
        for db_name in msg_shards:
            conn_m = self._open_db(db_name)
            if not conn_m:
                continue
            db_map: Dict[int, str] = {}
            self_rids: Set[int] = set()
            try:
                try:
                    for rowid, uname in conn_m.execute("SELECT rowid, user_name FROM Name2Id;").fetchall():
                        if uname:
                            rid = int(rowid)
                            u_str = str(uname)
                            db_map[rid] = u_str
                            if u_str in self._self_wxids:
                                self_rids.add(rid)
                            if db_name == "message_0.db" or rid not in self._msg_name2id:
                                self._msg_name2id[rid] = u_str
                            self._hash2user[hashlib.md5(u_str.encode()).hexdigest()] = u_str
                except Exception:
                    pass

                if db_name not in self._index_fresh_shards:
                    try:
                        for (t_n,) in conn_m.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%';"
                        ).fetchall():
                            if t_n:
                                self._msg_table_shards.setdefault(str(t_n), []).append(db_name)
                    except Exception:
                        pass
            finally:
                conn_m.close()
            self._db_name2id[db_name] = db_map
            self._db_self_ids[db_name] = self_rids

        # 2. 加载全部 biz_message_*.db 分片各自独立的 Name2Id 及表名路由
        for db_name in biz_shards:
            conn_b = self._open_db(db_name)
            if not conn_b:
                continue
            db_map = {}
            self_rids = set()
            try:
                try:
                    for rowid, uname in conn_b.execute("SELECT rowid, user_name FROM Name2Id;").fetchall():
                        if uname:
                            rid = int(rowid)
                            u_str = str(uname)
                            db_map[rid] = u_str
                            self._all_biz_users.add(u_str)
                            if u_str in self._self_wxids:
                                self_rids.add(rid)
                            if db_name == "biz_message_0.db" or rid not in self._biz_name2id:
                                self._biz_name2id[rid] = u_str
                            self._hash2user[hashlib.md5(u_str.encode()).hexdigest()] = u_str
                except Exception:
                    pass

                if db_name not in self._index_fresh_shards:
                    try:
                        for (t_n,) in conn_b.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%';"
                        ).fetchall():
                            if t_n:
                                self._biz_table_shards.setdefault(str(t_n), []).append(db_name)
                    except Exception:
                        pass
            finally:
                conn_b.close()
            self._db_name2id[db_name] = db_map
            self._db_self_ids[db_name] = self_rids

        # 确保每个会话的分片列表严格按 0 -> N（最新分片到最老分片）排序并去重
        for t_map in (self._msg_table_shards, self._biz_table_shards):
            for t_key, s_list in list(t_map.items()):
                deduped = sorted(set(s_list), key=shard_number)
                t_map[t_key] = deduped

        # 2. 加载 contact.db 中的联系人详情与真实头像 CDN URL
        conn_c = self._open_db("contact.db")
        if conn_c:
            cursor = conn_c.cursor()
            try:
                for rowid, uname in cursor.execute("SELECT rowid, username FROM name2id;").fetchall():
                    if uname:
                        self._name2id[rowid] = uname
                        self._hash2user[hashlib.md5(uname.encode()).hexdigest()] = uname
            except Exception:
                pass

            try:
                cols = {r[1] for r in cursor.execute("PRAGMA table_info(contact);").fetchall()}
                has_extra = {"local_type", "verify_flag", "description"}.issubset(cols)
                self._has_contact_local_type = "local_type" in cols
                if has_extra:
                    query = (
                        "SELECT username, alias, remark, nick_name, small_head_url, big_head_url, "
                        "local_type, verify_flag, description FROM contact;"
                    )
                    rows_c = cursor.execute(query).fetchall()
                else:
                    query = "SELECT username, alias, remark, nick_name, small_head_url, big_head_url FROM contact;"
                    rows_c = [(*r, 0, 0, "") for r in cursor.execute(query).fetchall()]

                for u, alias, remark, nick, s_head, b_head, ltype_c, vflag, desc in rows_c:
                    if not u:
                        continue
                    clean_remark = self._clean_display_text(remark or "")
                    clean_nick = self._clean_display_text(nick or "")
                    clean_alias = self._clean_display_text(alias or "")
                    display_name = clean_remark or clean_nick or (clean_alias if not u.endswith("@chatroom") else "") or u
                    self._contacts[u] = {
                        "username": u,
                        "alias": clean_alias,
                        "remark": clean_remark,
                        "nick_name": clean_nick,
                        "display_name": display_name,
                        "avatar_url": s_head or b_head or "",
                        "local_type": int(ltype_c or 0),
                        "verify_flag": int(vflag or 0),
                        "description": (desc or "").strip(),
                    }
                    self._hash2user[hashlib.md5(u.encode()).hexdigest()] = u
            except Exception:
                pass

            # 2b. 加载 stranger 表（补全群聊非好友成员昵称与头像）
            try:
                s_cols = {r[1] for r in cursor.execute("PRAGMA table_info(stranger);").fetchall()}
                s_sql = (
                    "SELECT username, alias, remark, nick_name, small_head_url, big_head_url FROM stranger;"
                    if "alias" in s_cols
                    else "SELECT username, '' AS alias, remark, nick_name, small_head_url, big_head_url FROM stranger;"
                )
                for u, alias, remark, nick, s_head, b_head in cursor.execute(s_sql).fetchall():
                    if not u:
                        continue
                    s_remark = self._clean_display_text(remark or "")
                    s_nick = self._clean_display_text(nick or "")
                    s_alias = self._clean_display_text(alias or "")
                    clean_name = s_remark or s_nick or s_alias or u
                    self._strangers[u] = {
                        "username": u,
                        "alias": s_alias,
                        "remark": s_remark,
                        "nick_name": s_nick,
                        "display_name": clean_name,
                        "avatar_url": s_head or b_head or "",
                    }
                    self._hash2user[hashlib.md5(u.encode()).hexdigest()] = u
            except Exception:
                pass

            # 2b2. 加载 chat_room.ext_buffer 中的群成员昵称（用于无备注/空白昵称好友及群成员发言兜底）
            try:
                for room_u, ext_buf in cursor.execute(
                    "SELECT username, ext_buffer FROM chat_room WHERE ext_buffer IS NOT NULL;"
                ).fetchall():
                    if not room_u or not isinstance(ext_buf, (bytes, bytearray)):
                        continue
                    for mu, raw_rnick in self._parse_chatroom_ext_buffer(bytes(ext_buf)).items():
                        clean_rn = self._clean_display_text(raw_rnick)
                        if clean_rn:
                            self._room_member_nicks[(room_u, mu)] = clean_rn
                            if mu not in self._any_room_nick:
                                self._any_room_nick[mu] = clean_rn

                # 若联系人无备注且无可见昵称，优先用群成员昵称补齐 display_name（再退微信号或 wxid）
                for u, c_info in self._contacts.items():
                    if u.endswith("@chatroom"):
                        continue
                    if not c_info.get("remark") and not c_info.get("nick_name"):
                        s_info = self._strangers.get(u, {})
                        fallback = (
                            s_info.get("remark")
                            or s_info.get("nick_name")
                            or self._any_room_nick.get(u)
                            or c_info.get("alias")
                            or s_info.get("alias")
                            or u
                        )
                        c_info["display_name"] = fallback
            except Exception:
                pass

            # 2c. 加载 biz_info 表（精确区分订阅号 type=0 与服务号 type=1）
            try:
                for u, btype, icon_url in cursor.execute(
                    "SELECT username, type, brand_icon_url FROM biz_info;"
                ).fetchall():
                    if u:
                        self._biz_types[u] = int(btype or 0)
                        if icon_url and u in self._contacts and not self._contacts[u].get("avatar_url"):
                            self._contacts[u]["avatar_url"] = icon_url
            except Exception:
                pass

            # 2d. 加载 chatroom_member 表（为未命名群聊自动拼接成员名，如“林晓、周明”）
            try:
                room_members_raw: Dict[int, List[int]] = {}
                for room_id, member_id in cursor.execute(
                    "SELECT room_id, member_id FROM chatroom_member;"
                ).fetchall():
                    room_members_raw.setdefault(int(room_id), []).append(int(member_id))

                for room_id, member_ids in room_members_raw.items():
                    room_uname = self._name2id.get(room_id, "")
                    if not room_uname or not room_uname.endswith("@chatroom"):
                        continue
                    member_unames = [self._name2id[mid] for mid in member_ids if mid in self._name2id]
                    self._chatroom_members[room_uname] = member_unames
                    self._chatroom_member_count[room_uname] = len(member_unames)

                    c_entry = self._contacts.get(room_uname)
                    has_explicit_name = bool(c_entry and (c_entry.get("remark") or c_entry.get("nick_name")))
                    if not has_explicit_name:
                        other_names: List[str] = []
                        self_name = ""
                        for mu in member_unames:
                            m_disp = self._resolve_member_short_name(mu, room_uname)
                            if not m_disp:
                                continue
                            if mu in self._self_wxids:
                                self_name = m_disp
                            elif m_disp not in other_names:
                                other_names.append(m_disp)
                        chosen = other_names[:5] if other_names else ([self_name] if self_name else [])
                        if chosen:
                            synthesized = "、".join(chosen)
                            self._unnamed_room_titles[room_uname] = synthesized
                            if c_entry is not None:
                                c_entry["display_name"] = synthesized
            except Exception:
                pass
            finally:
                conn_c.close()

        # 3. 加载 session.db
        conn_s = self._open_db("session.db")
        if conn_s:
            try:
                for (u,) in conn_s.execute("SELECT username FROM SessionTable;").fetchall():
                    if u:
                        self._hash2user[hashlib.md5(u.encode()).hexdigest()] = u
            except Exception:
                pass
            finally:
                conn_s.close()

        self._metadata_sig = self._compute_metadata_sig()

    def _resolve_session_shards(self, session_username: str) -> Tuple[str, List[str], bool]:
        """根据会话 username 精确路由其所在的分片列表（按 0..N 从新到旧排序）。"""
        target_md5 = hashlib.md5(session_username.encode()).hexdigest()
        table_name = f"Msg_{target_md5}"
        msg_shards = self._msg_table_shards.get(table_name)
        if msg_shards:
            return table_name, msg_shards, False
        biz_shards = self._biz_table_shards.get(table_name)
        if biz_shards:
            return table_name, biz_shards, True
        return table_name, [], False

    def _get_table_stats(self, db_name: str, table_name: str) -> Tuple[int, Optional[int], Optional[int]]:
        """获取单分片内某张消息表的 (row_count, min_ts, max_ts)，结果带内存缓存。"""
        cached = self._table_stats_cache.get((db_name, table_name))
        if cached is not None:
            return cached
        conn = self._open_db(db_name)
        if not conn:
            return (0, None, None)
        qt = '"' + str(table_name).replace('"', '""') + '"'
        try:
            row = conn.execute(
                f"SELECT COUNT(*), MIN(CASE WHEN create_time > 0 THEN create_time END), MAX(create_time) FROM {qt}"
            ).fetchone()
            res = (
                int(row[0] or 0),
                int(row[1]) if row[1] is not None else None,
                int(row[2]) if row[2] is not None else None,
            )
            self._table_stats_cache[(db_name, table_name)] = res
            return res
        except sqlite3.Error:
            return (0, None, None)
        finally:
            conn.close()

    def _resolve_sender_for_shard(
        self,
        db_name: str,
        is_biz: bool,
        session_username: str,
        is_chatroom: bool,
        partner_display: str,
        sender_id: Any,
        extracted_prefix: str,
    ) -> Tuple[str, str, bool]:
        """基于当前分片独立的 Name2Id 解析真实发言人与本人标记（杜绝跨片 rowid 错位）。"""
        db_map = self._db_name2id.get(db_name, {})
        sender_username = (
            db_map.get(sender_id)
            or extracted_prefix
            or ("" if db_map else self._name2id.get(sender_id, ""))
        )
        if self._self_wxids:
            if sender_username:
                is_self = sender_username in self._self_wxids
            else:
                self_rids = self._db_self_ids.get(db_name, set())
                is_self = (sender_id in self_rids) if db_map else (not is_biz and sender_id == 1)
        else:
            is_self = (sender_username == "wxid_self") or (
                not is_biz and sender_id == 1 and (not db_map or db_map.get(1) in (None, "", "wxid_self"))
            )

        if not is_chatroom and not sender_username:
            sender_username = self.my_wxid if is_self else session_username

        if is_self:
            sender_name = "我"
        elif sender_username:
            sender_name = self.get_contact_display_name(
                sender_username,
                room_username=session_username if is_chatroom else "",
            )
        elif not is_chatroom:
            sender_name = partner_display
        else:
            sender_name = f"群成员({sender_id})"

        return sender_username, sender_name, is_self

    def _get_deduped_session_keys(
        self, table_name: str, shards: List[str]
    ) -> List[Tuple[int, int, int, str, str]]:
        """
        对跨多分片的同一会话做轻量主键级合并、按 server_id (msgid) 去重、按时间升序排列。
        仅读取整型列 (local_id, server_id, create_time)，不触碰大字段 BLOB 与 ZSTD 解压；
        结果按该会话各分片文件签名做 LRU 缓存（最多保留 48 个活跃跨片会话）。
        返回列表元素：(create_time, -shard_rank, raw_local_id, db_name, srv_str)
        """
        shards_sig = tuple((s, stat_file_sig(self.decrypted_dir / s)) for s in shards)
        cached = self._session_keys_cache.get(table_name)
        if cached is not None and cached[0] == shards_sig:
            return cached[1]

        qt = '"' + str(table_name).replace('"', '""') + '"'
        seen_svr: Set[str] = set()
        keys: List[Tuple[int, int, int, str, str]] = []

        # shards 已按 0..N（最新 -> 最老）排序，优先保留最新分片中的同 server_id 记录
        for rank, db_name in enumerate(shards):
            conn = self._open_db(db_name)
            if not conn:
                continue
            try:
                rows = conn.execute(
                    f"SELECT local_id, server_id, create_time FROM {qt}"
                ).fetchall()
                for lid, srv_id, ts in rows:
                    srv_str = str(srv_id) if (srv_id is not None and str(srv_id) not in ("", "0")) else ""
                    if srv_str:
                        if srv_str in seen_svr:
                            continue
                        seen_svr.add(srv_str)
                    keys.append((int(ts or 0), -rank, int(lid or 0), db_name, srv_str))
            except sqlite3.Error:
                continue
            finally:
                conn.close()

        keys.sort()
        with self._meta_lock:
            if len(self._session_keys_cache) >= 48 and table_name not in self._session_keys_cache:
                oldest_k = next(iter(self._session_keys_cache))
                self._session_keys_cache.pop(oldest_k, None)
            self._session_keys_cache[table_name] = (shards_sig, keys)
        return keys

    @staticmethod
    def _read_varint(buf: bytes, pos: int) -> Tuple[int, int]:
        res = 0
        shift = 0
        n = len(buf)
        while pos < n:
            b = buf[pos]
            pos += 1
            res |= (b & 0x7F) << shift
            if not (b & 0x80):
                return res, pos
            shift += 7
            if shift > 63:
                break
        return res, pos

    @classmethod
    def _parse_chatroom_ext_buffer(cls, buf: bytes) -> Dict[str, str]:
        """解析 chat_room.ext_buffer Protobuf，提取 {member_wxid: 群昵称}。"""
        out: Dict[str, str] = {}
        pos = 0
        n = len(buf)
        while pos < n:
            tag, pos = cls._read_varint(buf, pos)
            wtype = tag & 7
            fnum = tag >> 3
            if wtype == 2:
                ln, pos = cls._read_varint(buf, pos)
                if ln < 0 or pos + ln > n:
                    break
                sub = buf[pos : pos + ln]
                pos += ln
                if fnum == 1:
                    sp = 0
                    sn = len(sub)
                    uname = ""
                    rnick = ""
                    while sp < sn:
                        stag, sp = cls._read_varint(sub, sp)
                        sw = stag & 7
                        sf = stag >> 3
                        if sw == 2:
                            sln, sp = cls._read_varint(sub, sp)
                            if sln < 0 or sp + sln > sn:
                                break
                            val = sub[sp : sp + sln]
                            sp += sln
                            if sf == 1:
                                uname = val.decode("utf-8", errors="ignore")
                            elif sf == 2:
                                rnick = val.decode("utf-8", errors="ignore")
                        elif sw == 0:
                            _, sp = cls._read_varint(sub, sp)
                        elif sw == 1:
                            sp += 8
                        elif sw == 5:
                            sp += 4
                        else:
                            break
                    if uname and rnick:
                        out[uname] = rnick
            elif wtype == 0:
                _, pos = cls._read_varint(buf, pos)
            elif wtype == 1:
                pos += 8
            elif wtype == 5:
                pos += 4
            else:
                break
        return out

    @staticmethod
    def _has_visible_glyph(text: str) -> bool:
        for ch in text:
            cp = ord(ch)
            if cp in (0x115F, 0x1160, 0x2800, 0x3164, 0xFFA0):
                continue
            if 0xFE00 <= cp <= 0xFE0F or 0xE0000 <= cp <= 0xE01EF:
                continue
            cat = unicodedata.category(ch)
            if cat in ("Cc", "Cf", "Cs", "Co", "Cn", "Zs", "Zl", "Zp"):
                continue
            return True
        return False

    @classmethod
    def _clean_display_text(cls, text: str) -> str:
        if not text:
            return ""
        chars: List[str] = []
        for ch in str(text):
            cp = ord(ch)
            # Keep ZWJ and VS16 so composite emojis render intact
            if cp in (0x200D, 0xFE0F):
                chars.append(ch)
                continue
            if 0xE0000 <= cp <= 0xE007F:
                continue
            cat = unicodedata.category(ch)
            if cat in ("Cc", "Cs", "Co", "Cn", "Zl", "Zp"):
                continue
            chars.append(ch)
        cleaned = "".join(chars)
        cleaned = re.sub(
            r"^[\s\u00a0\u115f\u1160\u180e\u2000-\u200c\u200e-\u200f\u2028-\u202f\u205f-\u206f\u2800\u3000\u3164\ufeff\uffa0]+"
            r"|[\s\u00a0\u115f\u1160\u180e\u2000-\u200c\u200e-\u200f\u2028-\u202f\u205f-\u206f\u2800\u3000\u3164\ufeff\uffa0]+$",
            "",
            cleaned,
        )
        if not cls._has_visible_glyph(cleaned):
            return ""
        return cleaned

    def _resolve_member_short_name(self, username: str, room_username: str = "") -> str:
        if not username:
            return ""
        c = self._contacts.get(username, {})
        s = self._strangers.get(username, {})
        candidates = [
            c.get("remark", ""),
            c.get("nick_name", ""),
            self._room_member_nicks.get((room_username, username), "") if room_username else "",
            s.get("remark", ""),
            s.get("nick_name", ""),
            self._any_room_nick.get(username, ""),
            c.get("alias", ""),
            s.get("alias", ""),
        ]
        for cand in candidates:
            if cand and not cand.endswith("@chatroom"):
                return cand
        return username if not username.endswith("@chatroom") else ""

    def _infer_chatroom_title_from_messages(self, room_username: str) -> str:
        """当未命名群聊不在 chatroom_member 表中时，跨消息分片从最近发送者推断成员名拼接。"""
        if room_username in self._unnamed_room_titles:
            return self._unnamed_room_titles[room_username]
        table_name, shards, _ = self._resolve_session_shards(room_username)
        names: List[str] = []
        quoted = '"' + table_name.replace('"', '""') + '"'
        for db_name in shards:
            conn = self._open_db(db_name)
            if not conn:
                continue
            db_map = self._db_name2id.get(db_name, {})
            try:
                rows = conn.execute(
                    f"SELECT real_sender_id, message_content, compress_content FROM {quoted} ORDER BY create_time DESC LIMIT 60;"
                ).fetchall()
                for sender_id, mc, cc in rows:
                    raw_s = decompress_wechat_payload(mc) or decompress_wechat_payload(cc)
                    prefix, _ = self._strip_group_prefix(raw_s, True)
                    su = db_map.get(sender_id) or prefix or ("" if db_map else self._name2id.get(sender_id, ""))
                    if not su or su in self._self_wxids:
                        continue
                    disp = self._resolve_member_short_name(su, room_username)
                    if disp and disp not in names:
                        names.append(disp)
                    if len(names) >= 5:
                        break
            except Exception:
                pass
            finally:
                conn.close()
            if len(names) >= 5:
                break
        title = "、".join(names[:5]) if names else "未命名群聊"
        self._unnamed_room_titles[room_username] = title
        return title

    def get_biz_category(self, username: str) -> str:
        """返回公众号类别：'subscription' (订阅号) | 'service' (服务号) | '' (普通单聊/群聊)"""
        if not username:
            return ""
        if username == "brandsessionholder":
            return "subscription_folder"
        if username == "brandservicesessionholder":
            return "service_folder"
        if username in self._biz_types:
            btype = self._biz_types[username]
            return "service" if btype >= 1 else "subscription"
        if username.startswith("gh_"):
            if username in ("gh_3dfda90e39d6",):
                return "service"
            return "subscription"
        return ""

    def get_contact_display_name(self, username: str, room_username: str = "") -> str:
        """获取友好显示名称（备注→昵称→群成员昵称→陌生人昵称→微信号→wxid；无名群显示成员名拼接，永不留空）"""
        if not username:
            return "未知联系人"
        if username in self._self_wxids:
            return "我"
        if username == "brandsessionholder":
            return "订阅号消息"
        if username == "brandservicesessionholder":
            return "服务号"
        if username == "filehelper":
            return "文件传输助手"
        if username == "weixin":
            return "微信团队"
        if username.endswith("@chatroom"):
            if username in self._contacts:
                c = self._contacts[username]
                if c.get("remark") or c.get("nick_name"):
                    return c.get("remark") or c.get("nick_name")
            if username in self._unnamed_room_titles and self._unnamed_room_titles[username]:
                return self._unnamed_room_titles[username]
            return self._infer_chatroom_title_from_messages(username) or username

        c = self._contacts.get(username, {})
        s = self._strangers.get(username, {})
        if room_username:
            # 群聊发言人严格对齐微信桌面版规则：群昵称 (chat_room.ext_buffer) > 备注 > 昵称 > 微信号 > wxid
            candidates = (
                self._room_member_nicks.get((room_username, username), ""),
                c.get("remark", ""),
                s.get("remark", ""),
                c.get("nick_name", ""),
                s.get("nick_name", ""),
                self._any_room_nick.get(username, ""),
                c.get("alias", ""),
                s.get("alias", ""),
            )
        else:
            candidates = (
                c.get("remark", ""),
                c.get("nick_name", ""),
                s.get("remark", ""),
                s.get("nick_name", ""),
                self._any_room_nick.get(username, ""),
                c.get("alias", ""),
                s.get("alias", ""),
            )
        for cand in candidates:
            cleaned = self._clean_display_text(cand) if cand else ""
            if cleaned:
                return cleaned
        return username

    def get_contact_avatar(self, username: str) -> str:
        """获取联系人真实头像 URL"""
        if not username:
            return ""
        return (
            self._contacts.get(username, {}).get("avatar_url", "")
            or self._strangers.get(username, {}).get("avatar_url", "")
        )

    def _collect_historical_only_sessions(
        self,
        existing_usernames: Set[str],
        normalized_allowed: Optional[Set[str]],
    ) -> List[Tuple[str, int, str, int, str]]:
        """补齐仅存在于历史分片 (message_1..N.db) 且已被移出 SessionTable 的归档会话。"""
        extra_rows: List[Tuple[str, int, str, int, str]] = []
        for t_name, shards in self._msg_table_shards.items():
            # 仅补充纯历史分片（不含 message_0.db）的归档会话，保持 message_0 / biz_message_0 原有测试语义不变
            if not shards or shards[0] == "message_0.db":
                continue
            md5_hash = t_name[4:]
            u = self._hash2user.get(md5_hash, "")
            if not u or u in existing_usernames or u.endswith("@weclaw"):
                continue
            if normalized_allowed is not None and u not in normalized_allowed:
                continue
            r_cnt, _mn, mx_ts = self._get_table_stats(shards[0], t_name)
            if r_cnt <= 0:
                continue
            extra_rows.append((u, 0, f"[历史归档 · {r_cnt} 条消息]", int(mx_ts or 0), ""))
        return extra_rows

    def list_sessions(
        self,
        limit: int = 50,
        include_empty: bool = False,
        allowed_usernames: Optional[set[str]] = None,
        offset: int = 0,
        collapse_biz: bool = False,
        biz_folder: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """获取按最近活跃时间排序的会话列表（跨全部分片补齐历史归档会话）。支持像微信桌面版一样折叠订阅号与服务号。"""
        self._ensure_fresh_metadata()
        conn = self._open_db("session.db")
        if not conn:
            return []
        cursor = conn.cursor()

        normalized_allowed = (
            {str(username).strip() for username in allowed_usernames if str(username).strip()}
            if allowed_usernames is not None
            else None
        )
        if normalized_allowed == set():
            conn.close()
            return []

        try:
            normalized_offset = max(0, int(offset))
        except (TypeError, ValueError):
            normalized_offset = 0

        if not collapse_biz and not biz_folder:
            query = """
                SELECT username, unread_count, summary, last_timestamp, last_sender_display_name
                FROM SessionTable
                WHERE username NOT LIKE '%@weclaw'
                  AND username NOT IN ('brandsessionholder', 'brandservicesessionholder', '@placeholder_foldgroup')
            """
            params: List[Any] = []
            if normalized_allowed is not None:
                placeholders = ", ".join("?" for _ in normalized_allowed)
                query += f" AND username IN ({placeholders})"
                params.extend(sorted(normalized_allowed))
            query += " ORDER BY last_timestamp DESC"

            db_rows = cursor.execute(query, params).fetchall()
            conn.close()

            seen_u = {str(r[0]) for r in db_rows if r[0]}
            hist_rows = self._collect_historical_only_sessions(seen_u, normalized_allowed)
            if hist_rows:
                db_rows = sorted(list(db_rows) + hist_rows, key=lambda r: int(r[3] or 0), reverse=True)

            sessions = []
            for u, unread, summary, last_ts, sender_dn in db_rows:
                if not include_empty and not summary and not last_ts:
                    continue
                dt_str = datetime.fromtimestamp(last_ts).strftime("%Y-%m-%d %H:%M:%S") if last_ts else ""
                display_name = self.get_contact_display_name(u)
                avatar_url = self.get_contact_avatar(u)
                sessions.append({
                    "username": u,
                    "display_name": display_name,
                    "avatar_url": avatar_url,
                    "unread_count": unread or 0,
                    "last_time": dt_str,
                    "timestamp": last_ts or 0,
                    "summary": self._clean_session_summary(summary or "", sender_dn or ""),
                    "is_chatroom": u.endswith("@chatroom"),
                    "biz_type": self.get_biz_category(u),
                    "member_count": self._chatroom_member_count.get(u, 0),
                })

            if limit > 0:
                return sessions[normalized_offset : normalized_offset + limit]
            if normalized_offset > 0:
                return sessions[normalized_offset:]
            return sessions

        # 折叠模式或二级公众号/服务号目录展开模式
        query = """
            SELECT username, unread_count, summary, last_timestamp, last_sender_display_name
            FROM SessionTable
            WHERE username NOT LIKE '%@weclaw' AND username != '@placeholder_foldgroup'
        """
        params = []
        if normalized_allowed is not None:
            placeholders = ", ".join("?" for _ in normalized_allowed)
            query += f" AND username IN ({placeholders})"
            params.extend(sorted(normalized_allowed))
        query += " ORDER BY last_timestamp DESC"
        raw_rows = list(cursor.execute(query, params).fetchall())
        conn.close()

        seen_u = {str(r[0]) for r in raw_rows if r[0]}
        hist_rows = self._collect_historical_only_sessions(seen_u, normalized_allowed)
        if hist_rows:
            raw_rows.extend(hist_rows)
            raw_rows.sort(key=lambda r: int(r[3] or 0), reverse=True)

        regular_sessions: List[Dict[str, Any]] = []
        sub_sessions: List[Dict[str, Any]] = []
        srv_sessions: List[Dict[str, Any]] = []
        holders: Dict[str, Tuple[int, str, int]] = {}

        for u, unread, summary, last_ts, sender_dn in raw_rows:
            if not u:
                continue
            if u in ("brandsessionholder", "brandservicesessionholder"):
                holders[u] = (int(unread or 0), self._clean_session_summary(summary or "", ""), int(last_ts or 0))
                continue
            if not include_empty and not summary and not last_ts:
                continue
            dt_str = datetime.fromtimestamp(last_ts).strftime("%Y-%m-%d %H:%M:%S") if last_ts else ""
            biz_cat = self.get_biz_category(u)
            item = {
                "username": u,
                "display_name": self.get_contact_display_name(u),
                "avatar_url": self.get_contact_avatar(u),
                "unread_count": int(unread or 0),
                "last_time": dt_str,
                "timestamp": int(last_ts or 0),
                "summary": self._clean_session_summary(summary or "", sender_dn or ""),
                "is_chatroom": u.endswith("@chatroom"),
                "is_biz_folder": False,
                "biz_type": biz_cat,
                "member_count": self._chatroom_member_count.get(u, 0),
            }
            if biz_cat == "subscription":
                sub_sessions.append(item)
            elif biz_cat == "service":
                srv_sessions.append(item)
            else:
                regular_sessions.append(item)

        if biz_folder == "subscription":
            return sub_sessions[normalized_offset : (normalized_offset + limit if limit > 0 else None)]
        if biz_folder == "service":
            return srv_sessions[normalized_offset : (normalized_offset + limit if limit > 0 else None)]

        combined = list(regular_sessions)
        if sub_sessions or "brandsessionholder" in holders:
            h_unread, h_sum, h_ts = holders.get("brandsessionholder", (0, "", 0))
            top_sub = sub_sessions[0] if sub_sessions else None
            max_ts = max([h_ts] + [s["timestamp"] for s in sub_sessions]) if (sub_sessions or h_ts) else 0
            if top_sub and top_sub["timestamp"] >= h_ts:
                folder_sum = f"{top_sub['display_name']}: {top_sub['summary']}" if top_sub["summary"] else top_sub["display_name"]
            else:
                folder_sum = h_sum or (f"{top_sub['display_name']}: {top_sub['summary']}" if top_sub else "暂无新推送")
            unread_accounts = sum(1 for s in sub_sessions if s["unread_count"] > 0) or h_unread
            combined.append({
                "username": "brandsessionholder",
                "display_name": "订阅号消息",
                "avatar_url": "",
                "unread_count": unread_accounts,
                "last_time": self._format_epoch(max_ts),
                "timestamp": max_ts,
                "summary": folder_sum,
                "is_chatroom": False,
                "is_biz_folder": True,
                "folder_type": "subscription",
                "biz_type": "subscription_folder",
                "child_count": len(sub_sessions),
                "member_count": 0,
            })

        if srv_sessions or "brandservicesessionholder" in holders:
            h_unread, h_sum, h_ts = holders.get("brandservicesessionholder", (0, "", 0))
            top_srv = srv_sessions[0] if srv_sessions else None
            max_ts = max([h_ts] + [s["timestamp"] for s in srv_sessions]) if (srv_sessions or h_ts) else 0
            if top_srv and top_srv["timestamp"] >= h_ts:
                folder_sum = f"{top_srv['display_name']}: {top_srv['summary']}" if top_srv["summary"] else top_srv["display_name"]
            else:
                folder_sum = h_sum or (f"{top_srv['display_name']}: {top_srv['summary']}" if top_srv else "暂无服务通知")
            unread_accounts = sum(1 for s in srv_sessions if s["unread_count"] > 0) or h_unread
            combined.append({
                "username": "brandservicesessionholder",
                "display_name": "服务号",
                "avatar_url": "",
                "unread_count": unread_accounts,
                "last_time": self._format_epoch(max_ts),
                "timestamp": max_ts,
                "summary": folder_sum,
                "is_chatroom": False,
                "is_biz_folder": True,
                "folder_type": "service",
                "biz_type": "service_folder",
                "child_count": len(srv_sessions),
                "member_count": 0,
            })

        combined.sort(key=lambda item: item.get("timestamp", 0), reverse=True)
        if limit > 0:
            return combined[normalized_offset : normalized_offset + limit]
        if normalized_offset > 0:
            return combined[normalized_offset:]
        return combined

    @staticmethod
    def _clean_session_summary(summary: str, sender_dn: str = "") -> str:
        if not summary:
            return ""
        txt = str(summary).replace("\r", " ").replace("\n", " ").strip()
        if ":\n" in summary:
            p, rest = summary.split(":\n", 1)
            if p.startswith("wxid_") or "@" in p:
                txt = f"{sender_dn}: {rest.strip()}" if sender_dn else rest.strip()
        elif txt.startswith("wxid_") and ":" in txt:
            _, rest = txt.split(":", 1)
            txt = f"{sender_dn}: {rest.strip()}" if sender_dn else rest.strip()
        return txt

    @staticmethod
    def _format_epoch(value: Any) -> str:
        try:
            timestamp = int(value)
        except (TypeError, ValueError):
            return ""
        return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S") if timestamp else ""

    def get_data_summary(self) -> Dict[str, Any]:
        """Return non-content counts for the all-record read-only MCP across all shards."""
        self._ensure_fresh_metadata()
        summary: Dict[str, Any] = {
            "status": "ok",
            "sessions": {
                "raw_rows": 0,
                "visible": 0,
                "active": 0,
                "group": 0,
                "public_account": 0,
                "direct_or_other": 0,
                "active_group": 0,
                "active_public_account": 0,
                "active_direct_or_other": 0,
                "excluded_system": 0,
            },
            "message_stores": {},
            "totals": {
                "message_shards": 0,
                "biz_shards": 0,
                "messages": 0,
                "biz_messages": 0,
                "all_messages": 0,
                "first_message_time": "",
                "last_message_time": "",
            },
        }

        session_conn = self._open_db("session.db")
        if session_conn:
            try:
                rows = session_conn.execute(
                    "SELECT username, summary, last_timestamp FROM SessionTable"
                ).fetchall()
                summary["sessions"]["raw_rows"] = len(rows)
                biz_users = self._all_biz_users or set(self._biz_name2id.values())
                for username, last_summary, last_timestamp in rows:
                    username = str(username or "")
                    if username.endswith("@weclaw") or username in (
                        "brandsessionholder",
                        "brandservicesessionholder",
                        "@placeholder_foldgroup",
                    ):
                        summary["sessions"]["excluded_system"] += 1
                        continue
                    summary["sessions"]["visible"] += 1
                    active = bool(last_summary or last_timestamp)
                    if active:
                        summary["sessions"]["active"] += 1
                    if username.endswith("@chatroom"):
                        summary["sessions"]["group"] += 1
                        if active:
                            summary["sessions"]["active_group"] += 1
                    elif username in biz_users:
                        summary["sessions"]["public_account"] += 1
                        if active:
                            summary["sessions"]["active_public_account"] += 1
                    else:
                        summary["sessions"]["direct_or_other"] += 1
                        if active:
                            summary["sessions"]["active_direct_or_other"] += 1
            except sqlite3.Error:
                summary["status"] = "partial"
            finally:
                session_conn.close()

        msg_shards = self.list_message_shards() or ["message_0.db"]
        biz_shards = self.list_biz_shards() or ["biz_message_0.db"]
        global_min_ts: Optional[int] = None
        global_max_ts: Optional[int] = None

        for db_name in [*msg_shards, *biz_shards]:
            is_biz_store = db_name.startswith("biz_")
            store: Dict[str, Any] = {
                "tables": 0,
                "messages": 0,
                "first_message_time": "",
                "last_message_time": "",
            }
            if db_name in self._index_fresh_shards:
                # 索引命中时毫秒级聚合，无需执行数千次单表 COUNT(*)
                t_entries = [
                    stats
                    for (s_db, _t_nm), stats in self._table_stats_cache.items()
                    if s_db == db_name
                ]
                store["tables"] = len(t_entries)
                first_ts = None
                last_ts = None
                for r_cnt, mn_t, mx_t in t_entries:
                    store["messages"] += int(r_cnt or 0)
                    if mn_t is not None:
                        first_ts = mn_t if first_ts is None else min(first_ts, mn_t)
                    if mx_t is not None:
                        last_ts = mx_t if last_ts is None else max(last_ts, mx_t)
                store["first_message_time"] = self._format_epoch(first_ts)
                store["last_message_time"] = self._format_epoch(last_ts)
                if (self.decrypted_dir / db_name).exists():
                    if is_biz_store:
                        summary["totals"]["biz_shards"] += 1
                        summary["totals"]["biz_messages"] += store["messages"]
                    else:
                        summary["totals"]["message_shards"] += 1
                        summary["totals"]["messages"] += store["messages"]
                    if first_ts is not None:
                        global_min_ts = first_ts if global_min_ts is None else min(global_min_ts, first_ts)
                    if last_ts is not None:
                        global_max_ts = last_ts if global_max_ts is None else max(global_max_ts, last_ts)
                summary["message_stores"][db_name] = store
                continue

            conn = self._open_db(db_name)
            if conn:
                try:
                    table_names = [
                        row[0]
                        for row in conn.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'"
                        ).fetchall()
                    ]
                    store["tables"] = len(table_names)
                    first_ts = None
                    last_ts = None
                    for table_name in table_names:
                        quoted_table = '"' + str(table_name).replace('"', '""') + '"'
                        try:
                            count, min_ts, max_ts = conn.execute(
                                f"SELECT COUNT(*), MIN(CASE WHEN create_time > 0 THEN create_time END), MAX(create_time) FROM {quoted_table}"
                            ).fetchone()
                        except sqlite3.Error:
                            summary["status"] = "partial"
                            continue
                        store["messages"] += int(count or 0)
                        if min_ts is not None:
                            first_ts = min_ts if first_ts is None else min(first_ts, min_ts)
                        if max_ts is not None:
                            last_ts = max_ts if last_ts is None else max(last_ts, max_ts)
                    store["first_message_time"] = self._format_epoch(first_ts)
                    store["last_message_time"] = self._format_epoch(last_ts)
                    if is_biz_store:
                        summary["totals"]["biz_shards"] += 1
                        summary["totals"]["biz_messages"] += store["messages"]
                    else:
                        summary["totals"]["message_shards"] += 1
                        summary["totals"]["messages"] += store["messages"]
                    if first_ts is not None:
                        global_min_ts = first_ts if global_min_ts is None else min(global_min_ts, first_ts)
                    if last_ts is not None:
                        global_max_ts = last_ts if global_max_ts is None else max(global_max_ts, last_ts)
                except sqlite3.Error:
                    summary["status"] = "partial"
                finally:
                    conn.close()
            summary["message_stores"][db_name] = store

        summary["totals"]["all_messages"] = (
            summary["totals"]["messages"] + summary["totals"]["biz_messages"]
        )
        summary["totals"]["first_message_time"] = self._format_epoch(global_min_ts)
        summary["totals"]["last_message_time"] = self._format_epoch(global_max_ts)
        return summary

    @classmethod
    def _unpack_forward_recorditem(cls, record_raw: str, depth: int = 0, budget: Optional[List[int]] = None) -> List[str]:
        """递归展开微信 type=19 合并转发 (<recorditem>) 内的聊天条目，最多 5 层 / 60 条。"""
        if depth >= 5 or not record_raw:
            return []
        if budget is None:
            budget = [60]
        import html as _html

        xml_body = record_raw.strip()
        for _ in range(2):
            if "<recordinfo" in xml_body or "<datalist" in xml_body:
                break
            unesc = _html.unescape(xml_body)
            if unesc == xml_body:
                break
            xml_body = unesc
        pos = xml_body.find("<")
        if pos > 0:
            xml_body = xml_body[pos:]
        try:
            r_root = ET.fromstring(xml_body)
        except Exception:
            return []
        rec_info = r_root if r_root.tag == "recordinfo" else r_root.find("recordinfo")
        if rec_info is None:
            return []
        dlist = rec_info.find("datalist")
        if dlist is None:
            return []

        lines: List[str] = []
        for ditem in dlist.findall("dataitem"):
            if budget[0] <= 0:
                lines.append("…（其余转发条目已省略）")
                break
            budget[0] -= 1
            src_name = (ditem.findtext("sourcename") or "").strip()
            src_time = (ditem.findtext("sourcetime") or "").strip()
            d_title = (ditem.findtext("datatitle") or "").strip()
            d_desc = (ditem.findtext("datadesc") or "").strip()
            dtype = (ditem.findtext("datatype") or "").strip()
            label_map = {"2": "[图片]", "3": "[语音]", "4": "[视频]", "8": "[文件]", "17": "[合并聊天记录]"}
            body_txt = d_desc or d_title or label_map.get(dtype, "[非文本消息]")
            prefix = f"{src_name}" + (f" ({src_time})" if src_time else "")
            lines.append(f"{prefix}: {body_txt}" if prefix else body_txt)
            nested = ditem.find("recorditem")
            if nested is not None and nested.text:
                sub_lines = cls._unpack_forward_recorditem(nested.text, depth=depth + 1, budget=budget)
                lines.extend("  " + sl for sl in sub_lines)
        return lines

    @staticmethod
    def _safe_parse_xml_root(raw_xml: str) -> Optional[ET.Element]:
        if not raw_xml:
            return None
        pos = raw_xml.find("<")
        if pos < 0:
            return None
        xml_text = raw_xml[pos:].strip()
        try:
            return ET.fromstring(xml_text)
        except Exception:
            sanitized = re.sub(
                r"&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[0-9a-fA-F]+;)",
                "&amp;",
                xml_text,
            )
            try:
                return ET.fromstring(sanitized)
            except Exception:
                return None

    @classmethod
    def _parse_contact_card_xml(cls, content_str: str, base_type: int = 42) -> Tuple[str, str, Optional[Dict[str, Any]]]:
        """解析微信 type=42 / type=66 名片消息（个人名片 / 公众号名片 / 企业微信名片）。"""
        root = cls._safe_parse_xml_root(content_str)
        if root is None:
            return ("名片", "[名片]", None)
        msg_node = root if root.tag == "msg" else (root.find("msg") or root)
        nickname = cls._clean_display_text(msg_node.get("nickname") or "")
        alias = (msg_node.get("alias") or "").strip()
        uname = (msg_node.get("username") or "").strip()
        certflag_raw = (msg_node.get("certflag") or "0").strip()
        certflag = int(certflag_raw) if certflag_raw.lstrip("-").isdigit() else 0
        certinfo = (msg_node.get("certinfo") or "").strip()
        sign = (msg_node.get("sign") or "").strip()
        openim_desc = (msg_node.get("openimdesc") or "").strip()
        brand_icon = (msg_node.get("brandIconUrl") or "").strip()
        head_img = (msg_node.get("smallheadimgurl") or msg_node.get("bigheadimgurl") or "").strip()
        raw_avatar = brand_icon or head_img
        avatar_url = raw_avatar if raw_avatar.lower().startswith(("http://", "https://")) else ""

        if certflag != 0 or uname.startswith("gh_") or bool(brand_icon):
            badge = "公众号名片"
            kind = "official_account"
            title = nickname or alias or uname or "公众号"
            subtitle = certinfo or (f"微信号：{alias}" if alias else "")
            plain = f"[{badge} · {title}]" + (f" {subtitle}" if subtitle else "")
        elif base_type == 66 or uname.endswith("@openim") or bool(openim_desc):
            badge = "企业微信名片"
            kind = "wecom_contact"
            title = nickname or alias or uname or "企业微信联系人"
            subtitle = openim_desc or sign or (f"账号：{alias}" if alias else "")
            plain = f"[{badge} · {title}]" + (f" {subtitle}" if subtitle else "")
        else:
            badge = "个人名片"
            kind = "personal_contact"
            title = nickname or alias or uname or "联系人"
            subtitle = (f"微信号：{alias}" if alias else "") or sign
            plain = f"[{badge} · {title}]" + (f" {subtitle}" if subtitle else "")

        card_info = {
            "kind": kind,
            "badge": badge,
            "source": "",
            "title": title,
            "subtitle": subtitle,
            "avatar_url": avatar_url,
            "url": "",
        }
        return (badge, plain, card_info)

    @staticmethod
    def _decode_emoji_protobuf_desc(desc_b64: str) -> str:
        """解析 <emoji desc='...'/> 中 Base64 编码的多语言标签（优先 zh_cn / default）。"""
        s = (desc_b64 or "").strip()
        if not s:
            return ""
        # 若本身就是可读中文/短词而非 Base64，直接返回
        if len(s) <= 16 and any("\u4e00" <= ch <= "\u9fff" for ch in s):
            return s
        try:
            raw = base64.b64decode(s, validate=False)
        except Exception:
            return ""
        if not raw:
            return ""

        def _read_varint(buf: bytes, idx: int) -> Tuple[int, int]:
            val = 0
            shift = 0
            while idx < len(buf):
                b = buf[idx]
                idx += 1
                val |= (b & 0x7F) << shift
                if not (b & 0x80):
                    return val, idx
                shift += 7
                if shift > 63:
                    break
            return val, idx

        by_lang: Dict[str, str] = {}
        pos = 0
        while pos < len(raw):
            tag, pos = _read_varint(raw, pos)
            if (tag & 0x7) != 2:
                break
            length, pos = _read_varint(raw, pos)
            entry = raw[pos : pos + length]
            pos += length
            ep = 0
            lang = ""
            cap = ""
            while ep < len(entry):
                etag, ep = _read_varint(entry, ep)
                if (etag & 0x7) != 2:
                    break
                elen, ep = _read_varint(entry, ep)
                sub = entry[ep : ep + elen]
                ep += elen
                fno = etag >> 3
                if fno == 1:
                    lang = sub.decode("utf-8", errors="ignore").strip().lower()
                elif fno == 2:
                    cap = sub.decode("utf-8", errors="ignore").strip()
            if cap and lang not in by_lang:
                by_lang[lang] = cap

        for pref in ("zh_cn", "default", "zh_tw", "zh_hk"):
            if by_lang.get(pref):
                return by_lang[pref]
        for val in by_lang.values():
            if val:
                return val
        return ""

    def _get_emoticon_db_map(self) -> Dict[str, Dict[str, str]]:
        """懒加载并缓存 decrypted/emoticon.db 中的表情包释义与 CDN 索引。"""
        emo_path = self.decrypted_dir / "emoticon.db"
        cur_sig = stat_file_sig(emo_path)
        if cur_sig == self._emoticon_db_sig:
            return self._emoticon_db_map
        with self._meta_lock:
            cur_sig = stat_file_sig(emo_path)
            if cur_sig == self._emoticon_db_sig:
                return self._emoticon_db_map
            mapping: Dict[str, Dict[str, str]] = {}
            conn = self._open_db("emoticon.db")
            if conn:
                try:
                    try:
                        rows = conn.execute(
                            "SELECT lower(md5_), language_, caption_ FROM kStoreEmoticonCaptionsTable WHERE caption_ != ''"
                        ).fetchall()
                        for m_hex, lang, cap in rows:
                            if not m_hex or not cap:
                                continue
                            rec = mapping.setdefault(str(m_hex), {})
                            lang_l = str(lang or "").lower()
                            if not rec.get("caption") or lang_l in ("zh_cn", "default"):
                                rec["caption"] = str(cap).strip()
                    except sqlite3.Error:
                        pass
                    try:
                        rows2 = conn.execute(
                            "SELECT lower(md5), caption, aes_key, cdn_url, encrypt_url, thumb_url FROM kNonStoreEmoticonTable"
                        ).fetchall()
                        for m_hex, cap, ak, cdn, enc, thm in rows2:
                            if not m_hex:
                                continue
                            rec = mapping.setdefault(str(m_hex), {})
                            if cap and not rec.get("caption"):
                                rec["caption"] = str(cap).strip()
                            if ak:
                                rec["aes_key"] = str(ak).strip()
                            if cdn:
                                rec["cdn_url"] = str(cdn).strip()
                            if enc:
                                rec["encrypt_url"] = str(enc).strip()
                            if thm:
                                rec["thumb_url"] = str(thm).strip()
                    except sqlite3.Error:
                        pass
                finally:
                    conn.close()
            self._emoticon_db_map = mapping
            self._emoticon_db_sig = cur_sig
            return self._emoticon_db_map

    def _parse_emoji_payload(self, raw_str: str, packed_buf: Any = None) -> Dict[str, Any]:
        """解析 local_type == 47 表情包载荷（支持 <emoji .../> XML、紧凑冒号格式及 emoticon.db 补全）。"""
        raw = (raw_str or "").strip()
        md5 = ""
        width = 0
        height = 0
        expected_len = 0
        caption = ""
        aes_key = ""
        cdn_url = ""
        encrypt_url = ""
        thumb_url = ""

        if "<emoji" in raw or "<msg" in raw:
            root = self._safe_parse_xml_root(raw)
            em = None
            if root is not None:
                em = root if root.tag == "emoji" else root.find(".//emoji")
            if em is not None:
                md5 = (em.get("md5") or "").strip().lower()
                aes_key = (em.get("aeskey") or "").strip()
                cdn_url = (em.get("cdnurl") or "").replace("&amp;", "&").strip()
                encrypt_url = (em.get("encrypturl") or "").replace("&amp;", "&").strip()
                thumb_url = (em.get("thumburl") or "").replace("&amp;", "&").strip()
                for attr_k, target in (("width", "w"), ("height", "h"), ("len", "l")):
                    v = (em.get(attr_k) or "").strip()
                    if v.isdigit():
                        iv = int(v)
                        if target == "w":
                            width = iv
                        elif target == "h":
                            height = iv
                        else:
                            expected_len = iv
                caption = (
                    (em.get("attachedtext") or "").strip()
                    or (em.get("caption") or "").strip()
                    or self._decode_emoji_protobuf_desc(em.get("desc") or "")
                )

        if not md5:
            m = re.search(r'md5="([0-9a-fA-F]{32})"', raw)
            if m:
                md5 = m.group(1).lower()
            else:
                m_compact = re.search(r"(?<![0-9a-fA-F])([0-9a-fA-F]{32})(?![0-9a-fA-F])", raw)
                if m_compact:
                    md5 = m_compact.group(1).lower()
                elif packed_buf and isinstance(packed_buf, bytes):
                    hashes = re.findall(rb"[0-9a-fA-F]{32}", packed_buf)
                    if hashes:
                        md5 = hashes[0].decode().lower()

        if md5:
            emo_rec = self._get_emoticon_db_map().get(md5)
            if emo_rec:
                if not caption and emo_rec.get("caption"):
                    caption = emo_rec["caption"]
                if not aes_key and emo_rec.get("aes_key"):
                    aes_key = emo_rec["aes_key"]
                if not cdn_url and emo_rec.get("cdn_url"):
                    cdn_url = emo_rec["cdn_url"]
                if not encrypt_url and emo_rec.get("encrypt_url"):
                    encrypt_url = emo_rec["encrypt_url"]
                if not thumb_url and emo_rec.get("thumb_url"):
                    thumb_url = emo_rec["thumb_url"]

        return {
            "md5": md5,
            "width": width,
            "height": height,
            "expected_len": expected_len,
            "caption": caption,
            "aes_key": aes_key,
            "cdn_url": cdn_url,
            "encrypt_url": encrypt_url,
            "thumb_url": thumb_url,
        }

    def get_emoji_transport_meta(
        self, session_username: str = "", encoded_local_id: int = 0, md5: str = ""
    ) -> Dict[str, Any]:
        """按会话与 local_id / md5 查询单条表情包服务端解码所需的加密与 CDN 参数（不向前端暴露）。"""
        self._ensure_fresh_metadata()
        clean_md5 = (md5 or "").strip().lower()
        base: Dict[str, Any] = {}
        if clean_md5:
            emo_rec = self._get_emoticon_db_map().get(clean_md5)
            if emo_rec:
                base.update(emo_rec)

        if session_username and encoded_local_id > 0:
            table_name, shards, _ = self._resolve_session_shards(session_username)
            if shards:
                shard_idx, raw_lid = decode_shard_local_id(encoded_local_id)
                cand_shards = [s for s in shards if shard_number(s) == shard_idx] or shards
                quoted_table = '"' + str(table_name).replace('"', '""') + '"'
                for db_name in cand_shards:
                    conn = self._open_db(db_name)
                    if not conn:
                        continue
                    try:
                        row = conn.execute(
                            f"""
                            SELECT message_content, compress_content, packed_info_data
                            FROM {quoted_table}
                            WHERE local_id = ?
                            LIMIT 1
                            """,
                            (raw_lid,),
                        ).fetchone()
                        if row:
                            raw_str = decompress_wechat_payload(row[0]) or decompress_wechat_payload(row[1])
                            _, raw_str = self._strip_group_prefix(raw_str, session_username.endswith("@chatroom"))
                            parsed = self._parse_emoji_payload(raw_str, row[2])
                            if not clean_md5 or parsed.get("md5") == clean_md5:
                                for k, v in parsed.items():
                                    if v and not base.get(k):
                                        base[k] = v
                                break
                    except sqlite3.Error:
                        pass
                    finally:
                        conn.close()
        return base

    def _parse_app_msg_xml(self, content_str: str) -> str:
        """解析 XML / AppMessage 内容为可读文本（区分公众号名片、小程序、视频号、链接、文件、合并转发等）。"""
        if not content_str or not ("<msg" in content_str or "<appmsg" in content_str):
            return content_str
        try:
            root = self._safe_parse_xml_root(content_str)
            if root is None:
                return "[暂无法解析的分享内容]"
            if root.tag == "emoji" or root.find(".//emoji") is not None:
                em_meta = self._parse_emoji_payload(content_str)
                cap = em_meta.get("caption") or ""
                return f"[表情：{cap}]" if cap else "[表情]"
            appmsg_node = root.find("appmsg")
            if appmsg_node is None and root.tag == "msg" and (root.get("nickname") or root.get("certflag") or root.get("username")):
                _badge, plain_card, _ci = self._parse_contact_card_xml(content_str, 42)
                return plain_card
            appmsg = appmsg_node if appmsg_node is not None else root
            title = (appmsg.findtext("title") or "").strip()
            des = (appmsg.findtext("des") or "").strip()
            type_code = (appmsg.findtext("type") or "0").strip()
            src_name = (appmsg.findtext("sourcedisplayname") or appmsg.findtext("appinfo/appname") or "").strip()

            # 纯文本型 AppMsg (type 1，如机器人长文通知)
            if type_code == "1" and title and not des:
                return title

            # 文件类
            if type_code == "6":
                return f"[文件] {title}" if title else "[文件附件]"

            # 合并转发聊天记录类 (type 19)
            if type_code == "19":
                rec_el = appmsg.find("recorditem")
                rec_lines = self._unpack_forward_recorditem(rec_el.text or "") if rec_el is not None else []
                header = f"[聊天记录] {title}" if title else "[聊天记录]"
                if rec_lines:
                    return header + "\n" + "\n".join(rec_lines)
                return f"{header} {des}".strip() if des else header

            # 小程序类 (type 33 / 36)
            if type_code in ("33", "36") or appmsg.find("weappinfo") is not None:
                weapp = appmsg.find("weappinfo")
                w_src = src_name or ((weapp.findtext("sourcedisplayname") if weapp is not None else "") or "").strip()
                tag = f"[小程序 · {w_src}]" if w_src else "[小程序]"
                main_t = title or des or w_src or "小程序卡片"
                return f"{tag} {main_t}"

            # 视频号动态类 (type 51)
            if type_code == "51" or appmsg.find("finderFeed") is not None:
                ff = appmsg.find("finderFeed")
                f_nick = ((ff.findtext("nickname") if ff is not None else "") or src_name).strip()
                f_desc = ((ff.findtext("desc") if ff is not None else "") or des or title).strip()
                tag = f"[视频号 · {f_nick}]" if f_nick else "[视频号]"
                return f"{tag} {f_desc}" if f_desc else tag

            # 视频号名片类 (type 50)
            if type_code == "50" or appmsg.find("finderNameCard") is not None:
                fc = appmsg.find("finderNameCard")
                f_nick = ((fc.findtext("nickname") if fc is not None else "") or title).strip()
                f_auth = ((fc.findtext("auth_job") if fc is not None else "") or des).strip()
                return f"[视频号名片 · {f_nick}]" + (f" {f_auth}" if f_auth else "") if f_nick else "[视频号名片]"

            # 音乐分享类 (type 3 / 76)
            if type_code in ("3", "76"):
                tag = f"[音乐 · {src_name}]" if src_name else "[音乐]"
                return f"{tag} {title}" + (f" - {des}" if des else "") if title else tag

            # 微信转账类 (type 2000)
            if type_code == "2000":
                pay = appmsg.find("wcpayinfo")
                if pay is not None:
                    fee = (pay.findtext("feedesc") or "").strip()
                    memo = (pay.findtext("pay_memo") or "").strip()
                    sub = (pay.findtext("paysubtype") or "").strip()
                    st_label = {"1": "发出", "3": "已收款", "4": "已退还"}.get(sub, "")
                    parts = ["[转账]"]
                    if fee:
                        parts.append(fee)
                    if memo:
                        parts.append(f"（备注：{memo}）")
                    if st_label:
                        parts.append(f"· {st_label}")
                    return " ".join(parts)

            # 引用回复类 (type 57)
            refer = appmsg.find("refermsg")
            if refer is not None:
                refer_content = refer.findtext("content", "").strip()
                refer_sender = refer.findtext("displayname", "").strip()
                main_title = title or "回复"
                if refer_content:
                    if "<msg" in refer_content or "<appmsg" in refer_content:
                        clean_ref = self._parse_app_msg_xml(refer_content)
                    else:
                        clean_ref = refer_content
                    clean_ref = re.sub(r"<[^>]+>", "", clean_ref).strip()
                    return f"「{main_title}」 ↳ 引用 @{refer_sender}：“{clean_ref}”"
                return f"「{main_title}」"

            url = (appmsg.findtext("url") or "").strip()
            if src_name and title:
                body = f"[{src_name}] {title}" + (f" — {des}" if des else "")
            else:
                body = f"[{title}] {des}" if title and des else f"[{title}]" if title else des or (f"[分享卡片 · {src_name}]" if src_name else "[分享卡片]")
            # The card's destination is user-facing content. Do not include
            # CDN/thumbnail URLs or other transport fields from the XML.
            if url.lower().startswith(("https://", "http://")) and url not in body:
                body += "\n" + url
            return body
        except Exception:
            return "[暂无法解析的分享内容]"

    def _visible_message_text(self, raw_str: str, ltype: int) -> Tuple[str, str]:
        """One user-visible representation for history and full-text search."""
        placeholders = {
            3: ("图片", "[图片]"), 34: ("语音", "[语音消息]"),
            43: ("视频", "[视频]"),
            48: ("位置", "[位置分享]"),
        }
        base_type = int(ltype or 0) & 0xFFFFFFFF
        if ltype == 1:
            return "文本", raw_str
        if base_type == 47:
            em_meta = self._parse_emoji_payload(raw_str)
            cap = em_meta.get("caption") or ""
            return "表情", (f"[表情：{cap}]" if cap else "[表情]")
        if ltype in placeholders:
            return placeholders[ltype]
        if ltype == 50:
            duration = raw_str.split("通话时长", 1)[1].split("]", 1)[0].strip() if "通话时长" in raw_str else ""
            return "语音通话", f"[语音通话，时长: {duration}]" if duration else "[语音通话]"
        if base_type in (42, 66):
            badge, plain_card, _ci = self._parse_contact_card_xml(raw_str, base_type)
            return badge, plain_card
        if base_type == 49 or ltype in (49, 25769803825, 244813135921):
            return "卡片/附件", self._parse_app_msg_xml(raw_str)
        if ltype in (10000, 10002):
            if not raw_str.lstrip().startswith("<"):
                return "系统提示", raw_str or "[系统通知]"
            try:
                root = ET.fromstring(raw_str)
                plain = root.findtext(".//plain") or root.findtext(".//content")
                if plain:
                    return "系统提示", plain.strip()
                template = root.findtext(".//template", "")
                if template:
                    for link in root.findall(".//link"):
                        name = link.get("name", "")
                        names = [node.text for node in link.findall(".//nickname") if node.text]
                        label = "、".join(names) or link.findtext(".//title") or "群成员"
                        if name:
                            template = template.replace("$" + name + "$", label)
                    return "系统提示", re.sub(r"\$[^$]+\$", "群成员", template)
            except ET.ParseError:
                pass
            return "系统提示", "[系统通知]"
        return f"类型_{ltype}", self._parse_app_msg_xml(raw_str) if ("<msg" in raw_str or "<appmsg" in raw_str) else raw_str

    @staticmethod
    def _strip_group_prefix(raw_str: str, is_chatroom: bool) -> Tuple[str, str]:
        if is_chatroom and ":\n" in raw_str:
            prefix, rest = raw_str.split(":\n", 1)
            if "@" in prefix or "wxid_" in prefix or len(prefix) < 40:
                return prefix.strip(), rest
        return "", raw_str

    def get_message_calendar(self, session_username: str) -> Dict[str, Any]:
        """跨全部分片按日统计指定会话的消息条数（只读且去重），支撑前端日历热力点与精准跳日"""
        self._ensure_fresh_metadata()
        table_name, shards, _ = self._resolve_session_shards(session_username)
        if not shards:
            return {
                "dates": {},
                "first_date": "",
                "last_date": "",
                "total_days": 0,
                "total_messages": 0,
            }

        if len(shards) == 1:
            quoted_table = '"' + str(table_name).replace('"', '""') + '"'
            conn = self._open_db(shards[0])
            if conn:
                try:
                    rows = conn.execute(
                        f"""
                        SELECT strftime('%Y-%m-%d', create_time, 'unixepoch', 'localtime') AS d, COUNT(*)
                        FROM {quoted_table}
                        WHERE create_time > 946684800
                        GROUP BY d
                        ORDER BY d ASC
                        """
                    ).fetchall()
                    dates = {str(d): int(cnt) for d, cnt in rows if d}
                    sorted_days = list(dates.keys())
                    return {
                        "dates": dates,
                        "first_date": sorted_days[0] if sorted_days else "",
                        "last_date": sorted_days[-1] if sorted_days else "",
                        "total_days": len(sorted_days),
                        "total_messages": sum(dates.values()),
                    }
                except Exception:
                    pass
                finally:
                    conn.close()

        # 多分片会话：基于跨片 server_id 去重后的时间轴统计每日条数（按 15 分钟桶缓存日期格式化，毫秒级完成）
        keys = self._get_deduped_session_keys(table_name, shards)
        dates_acc: Dict[str, int] = {}
        bucket_date_cache: Dict[int, str] = {}
        for ts, _neg_rank, _lid, _db_n, _srv in keys:
            if ts <= 946684800:
                continue
            b = ts // 900
            d_str = bucket_date_cache.get(b)
            if d_str is None:
                # 若同 15 分钟桶跨午夜边界，精确判断桶首尾是否同一天
                d0 = datetime.fromtimestamp(b * 900).strftime("%Y-%m-%d")
                d1 = datetime.fromtimestamp(b * 900 + 899).strftime("%Y-%m-%d")
                if d0 == d1:
                    bucket_date_cache[b] = d0
                    d_str = d0
                else:
                    d_str = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
            dates_acc[d_str] = dates_acc.get(d_str, 0) + 1

        sorted_days = sorted(dates_acc.keys())
        sorted_dates = {d: dates_acc[d] for d in sorted_days}
        return {
            "dates": sorted_dates,
            "first_date": sorted_days[0] if sorted_days else "",
            "last_date": sorted_days[-1] if sorted_days else "",
            "total_days": len(sorted_days),
            "total_messages": sum(sorted_dates.values()),
        }

    def _extract_structured_rich_meta(
        self, raw_str: str, ltype: int, packed_buf: Any = None
    ) -> Dict[str, Any]:
        """从原始消息载荷中提取引用溯源、语音时长、视频 MD5、文件元数据与分享链接卡片信息。"""
        extra: Dict[str, Any] = {}
        raw = raw_str or ""

        if ltype == 34:
            m_len = re.search(r'voicelength="(\d+)"', raw)
            if m_len:
                try:
                    ms = int(m_len.group(1))
                    if ms > 0:
                        extra["voice_duration_sec"] = max(1, min(60, round(ms / 1000)))
                except ValueError:
                    pass
            return extra

        if ltype == 43:
            vid_md5 = ""
            if packed_buf and isinstance(packed_buf, bytes):
                hashes = re.findall(rb"[a-fA-F0-9]{32}", packed_buf)
                if hashes:
                    vid_md5 = hashes[0].decode().lower()
            if not vid_md5:
                m = re.search(r'md5="([a-fA-F0-9]{32})"', raw)
                if m:
                    vid_md5 = m.group(1).lower()
            play_sec = 0
            m_pl = re.search(r'playlength="(\d+)"', raw)
            if m_pl:
                try:
                    play_sec = int(m_pl.group(1))
                except ValueError:
                    pass
            if vid_md5:
                extra["video_meta"] = {"md5": vid_md5, "duration_sec": play_sec}
            return extra

        base_type = int(ltype or 0) & 0xFFFFFFFF
        if base_type in (42, 66):
            _badge, _plain, card_info = self._parse_contact_card_xml(raw, base_type)
            if card_info:
                extra["card_info"] = card_info
            return extra

        if (base_type == 49 or ltype in (49, 25769803825, 244813135921)) and ("<msg" in raw or "<appmsg" in raw):
            try:
                root = self._safe_parse_xml_root(raw)
                if root is None:
                    return extra
                appmsg = root.find("appmsg") if root.find("appmsg") is not None else root
                title = (appmsg.findtext("title") or "").strip()
                des = (appmsg.findtext("des") or "").strip()
                type_code = (appmsg.findtext("type") or "0").strip()
                src_name = (appmsg.findtext("sourcedisplayname") or appmsg.findtext("appinfo/appname") or "").strip()

                if type_code == "1":
                    return extra

                if type_code == "6":
                    fext = (appmsg.findtext(".//fileext") or "").strip().lower()
                    fsize = 0
                    try:
                        fsize = int(appmsg.findtext(".//totallen") or 0)
                    except ValueError:
                        fsize = 0
                    disk_name = ""
                    if packed_buf and isinstance(packed_buf, bytes):
                        try:
                            dec_p = packed_buf.decode("utf-8", errors="ignore")
                            m_fn = re.findall(r"[\w\u4e00-\u9fa5\(\)\-\.\s·：_]+\.[a-zA-Z0-9]{1,8}", dec_p)
                            if m_fn:
                                disk_name = m_fn[-1].strip()
                        except Exception:
                            pass
                    if title:
                        extra["file_meta"] = {
                            "title": title,
                            "ext": fext or Path(title).suffix.lstrip(".").lower(),
                            "size_bytes": fsize,
                            "disk_name": disk_name,
                        }
                    return extra

                refer = appmsg.find("refermsg")
                if refer is not None:
                    svrid = (refer.findtext("svrid") or "").strip()
                    ref_sender = (refer.findtext("displayname") or "").strip()
                    ref_content = (refer.findtext("content") or "").strip()
                    if ref_content and ("<msg" in ref_content or "<appmsg" in ref_content):
                        ref_content = self._parse_app_msg_xml(ref_content)
                    ref_content = re.sub(r"<[^>]+>", "", ref_content).strip()
                    extra["quote_info"] = {
                        "svr_id": svrid,
                        "sender": ref_sender,
                        "content": ref_content,
                        "reply_text": title or "回复",
                    }
                    return extra

                url = (appmsg.findtext("url") or "").strip()
                safe_url = url if url.lower().startswith(("https://", "http://")) else ""

                # 小程序卡片 (type 33 / 36)
                if type_code in ("33", "36") or appmsg.find("weappinfo") is not None:
                    weapp = appmsg.find("weappinfo")
                    w_src = src_name or ((weapp.findtext("sourcedisplayname") if weapp is not None else "") or "").strip()
                    w_icon = ((weapp.findtext("weappiconurl") if weapp is not None else "") or "").strip()
                    extra["card_info"] = {
                        "kind": "miniprogram",
                        "badge": "小程序",
                        "source": w_src,
                        "title": title or des or w_src or "小程序卡片",
                        "subtitle": des if (title and des and des != title) else "",
                        "avatar_url": w_icon if w_icon.lower().startswith(("http://", "https://")) else "",
                        "url": safe_url,
                    }
                    return extra

                # 视频号动态卡片 (type 51)
                if type_code == "51" or appmsg.find("finderFeed") is not None:
                    ff = appmsg.find("finderFeed")
                    f_nick = ((ff.findtext("nickname") if ff is not None else "") or src_name).strip()
                    f_desc = ((ff.findtext("desc") if ff is not None else "") or des or title).strip()
                    f_avatar = ((ff.findtext("avatar") if ff is not None else "") or "").strip()
                    extra["card_info"] = {
                        "kind": "channels",
                        "badge": "视频号",
                        "source": f_nick,
                        "title": f_desc or (f"{f_nick} 的视频号动态" if f_nick else "视频号动态"),
                        "subtitle": "",
                        "avatar_url": f_avatar if f_avatar.lower().startswith(("http://", "https://")) else "",
                        "url": safe_url,
                    }
                    return extra

                # 视频号名片卡片 (type 50)
                if type_code == "50" or appmsg.find("finderNameCard") is not None:
                    fc = appmsg.find("finderNameCard")
                    f_nick = ((fc.findtext("nickname") if fc is not None else "") or title).strip()
                    f_auth = ((fc.findtext("auth_job") if fc is not None else "") or des).strip()
                    f_avatar = ((fc.findtext("avatar") if fc is not None else "") or "").strip()
                    extra["card_info"] = {
                        "kind": "channels_card",
                        "badge": "视频号名片",
                        "source": "",
                        "title": f_nick or "视频号名片",
                        "subtitle": f_auth,
                        "avatar_url": f_avatar if f_avatar.lower().startswith(("http://", "https://")) else "",
                        "url": safe_url,
                    }
                    return extra

                # 合并转发聊天记录卡片 (type 19)
                if type_code == "19":
                    rec_el = appmsg.find("recorditem")
                    rec_lines = self._unpack_forward_recorditem(rec_el.text or "") if rec_el is not None else []
                    extra["card_info"] = {
                        "kind": "chat_record",
                        "badge": "聊天记录",
                        "source": "",
                        "title": title or "合并转发的聊天记录",
                        "subtitle": "\n".join(rec_lines[:4]) if rec_lines else des,
                        "avatar_url": "",
                        "url": "",
                    }
                    return extra

                # 音乐卡片 (type 3 / 76)
                if type_code in ("3", "76"):
                    extra["card_info"] = {
                        "kind": "music",
                        "badge": "音乐分享",
                        "source": src_name,
                        "title": title or "音乐分享",
                        "subtitle": des,
                        "avatar_url": "",
                        "url": safe_url,
                    }
                    return extra

                # 网页链接 / 公众号文章卡片
                if safe_url or (title and type_code not in ("0", "1")):
                    extra["link_info"] = {
                        "title": title or src_name or "分享链接",
                        "desc": des,
                        "url": safe_url,
                    }
                    extra["card_info"] = {
                        "kind": "link",
                        "badge": "公众号文章" if src_name and "mp.weixin.qq.com" in safe_url else ("分享链接" if safe_url else "应用卡片"),
                        "source": src_name,
                        "title": title or src_name or "分享内容",
                        "subtitle": des,
                        "avatar_url": "",
                        "url": safe_url,
                    }
            except Exception:
                pass

        return extra

    def get_message_count(self, session_username: str) -> int:
        """获取指定会话跨全部分片去重后的消息总数"""
        self._ensure_fresh_metadata()
        table_name, shards, _ = self._resolve_session_shards(session_username)
        if not shards:
            return 0
        if len(shards) == 1:
            return self._get_table_stats(shards[0], table_name)[0]
        return len(self._get_deduped_session_keys(table_name, shards))

    def _extract_quote_originals(self, cursor: sqlite3.Cursor, table_name: str) -> Dict[str, str]:
        """只读扫描同会话引用回复节点 (<refermsg>)，还原被撤回前曾被引用过的消息原文。"""
        quoted_table = '"' + str(table_name).replace('"', '""') + '"'
        rescued: Dict[str, str] = {}
        try:
            rows = cursor.execute(
                f"""
                SELECT message_content, compress_content
                FROM {quoted_table}
                WHERE local_type NOT IN (1, 3, 34, 43, 47, 48, 50, 10000)
                """
            ).fetchall()
            for mc, cc in rows:
                raw = decompress_wechat_payload(mc) or decompress_wechat_payload(cc)
                if not raw or "<refermsg>" not in raw:
                    continue
                svrid = ""
                ref_content = ""
                ref_sender = ""
                try:
                    xml_start = raw.find("<")
                    if xml_start >= 0:
                        root = ET.fromstring(raw[xml_start:])
                        refer = root.find(".//refermsg")
                        if refer is not None:
                            svrid = (refer.findtext("svrid") or "").strip()
                            ref_content = (refer.findtext("content") or "").strip()
                            ref_sender = (refer.findtext("displayname") or "").strip()
                except Exception:
                    pass
                if not (svrid and ref_content):
                    m_ref = re.search(r"<refermsg>([\s\S]*?)</refermsg>", raw)
                    if m_ref:
                        seg = m_ref.group(1)
                        m_s = re.search(r"<svrid>(\d+)</svrid>", seg)
                        m_c = re.search(r"<content>([\s\S]*?)</content>", seg)
                        m_d = re.search(r"<displayname>([\s\S]*?)</displayname>", seg)
                        svrid = m_s.group(1).strip() if m_s else ""
                        ref_content = m_c.group(1).replace("<![CDATA[", "").replace("]]>", "").strip() if m_c else ""
                        ref_sender = m_d.group(1).replace("<![CDATA[", "").replace("]]>", "").strip() if m_d else ""
                if svrid and ref_content:
                    if "<msg" in ref_content or "<appmsg" in ref_content or "&lt;msg" in ref_content:
                        unesc = ref_content.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
                        ref_content = self._parse_app_msg_xml(unesc)
                    ref_content = re.sub(r"<[^>]+>", "", ref_content).strip()
                    if ref_content:
                        rescued[svrid] = f"{ref_sender}: {ref_content}" if ref_sender else ref_content
        except Exception:
            pass
        return rescued

    def get_messages(
        self,
        session_username: str,
        limit: int = 500,
        offset: int = 0,
        date_str: Optional[str] = None,
        snapshot_lookup: Optional[Dict[str, str]] = None,
    ) -> List[Dict[str, Any]]:
        """获取指定会话跨全部分片聚合、按 server_id 去重、按时间升序排列的聊天记录（支持日期筛选与倒序分页，绝不一次性全载）"""
        self._ensure_fresh_metadata()
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = 500
        try:
            offset = int(offset)
        except (TypeError, ValueError):
            offset = 0
        # `limit=0` is the documented CLI contract for an intentional full
        # export. HTTP callers are capped by the web layer before reaching here.
        limit = max(0, limit)
        offset = max(0, offset)

        table_name, shards, is_biz = self._resolve_session_shards(session_username)
        if not shards:
            return []
        quoted_table = '"' + str(table_name).replace('"', '""') + '"'

        start_ts = 0
        end_ts = 0
        if date_str:
            try:
                dt = datetime.strptime(date_str, "%Y-%m-%d")
                start_ts = int(dt.timestamp())
                end_ts = start_ts + 86400
            except Exception:
                date_str = None
        else:
            date_str = None

        shard_rows: List[Tuple[str, tuple]] = []

        if len(shards) == 1:
            db_name = shards[0]
            conn = self._open_db(db_name)
            if not conn:
                return []
            try:
                if date_str:
                    query = f"""
                        SELECT local_id, server_id, local_type, real_sender_id, create_time,
                               message_content, compress_content, packed_info_data
                        FROM {quoted_table}
                        WHERE create_time >= {start_ts} AND create_time < {end_ts}
                        ORDER BY create_time ASC, local_id ASC
                    """
                    if limit > 0:
                        query += f" LIMIT {limit} OFFSET {offset}"
                    elif offset > 0:
                        query += f" LIMIT -1 OFFSET {offset}"
                elif limit <= 0:
                    query = f"""
                        SELECT local_id, server_id, local_type, real_sender_id, create_time,
                               message_content, compress_content, packed_info_data
                        FROM {quoted_table}
                        ORDER BY create_time ASC, local_id ASC
                    """
                    if offset > 0:
                        query += f" LIMIT -1 OFFSET {offset}"
                else:
                    query = f"""
                        SELECT * FROM (
                            SELECT local_id, server_id, local_type, real_sender_id, create_time,
                                   message_content, compress_content, packed_info_data
                            FROM {quoted_table}
                            ORDER BY create_time DESC, local_id DESC
                            LIMIT {limit} OFFSET {offset}
                        ) ORDER BY create_time ASC, local_id ASC;
                    """
                raw_list = conn.execute(query).fetchall()
                shard_rows = [(db_name, r) for r in raw_list]
            finally:
                conn.close()
        else:
            # 跨多分片路径：先在轻量主键索引上完成跨片合并、server_id 去重与分页切片，再按主键精确回表读取当前页 BLOB
            keys = self._get_deduped_session_keys(table_name, shards)
            if date_str:
                lo = bisect.bisect_left(keys, (start_ts, -10**9, -1, "", ""))
                hi = bisect.bisect_left(keys, (end_ts, -10**9, -1, "", ""))
                window = keys[lo:hi]
                if offset > 0:
                    window = window[offset:]
                if limit > 0:
                    window = window[:limit]
            elif limit <= 0:
                window = keys[offset:] if offset > 0 else keys
            else:
                end_idx = len(keys) - offset
                if end_idx <= 0:
                    return []
                start_idx = max(0, end_idx - limit)
                window = keys[start_idx:end_idx]

            if not window:
                return []

            lids_by_db: Dict[str, List[int]] = {}
            for _ts, _neg_rank, raw_lid, db_name, _srv in window:
                lids_by_db.setdefault(db_name, []).append(raw_lid)

            row_lookup: Dict[Tuple[str, int], tuple] = {}
            for db_name, lids in lids_by_db.items():
                conn = self._open_db(db_name)
                if not conn:
                    continue
                try:
                    for i in range(0, len(lids), 900):
                        chunk = lids[i : i + 900]
                        ph = ",".join("?" for _ in chunk)
                        fetched = conn.execute(
                            f"""
                            SELECT local_id, server_id, local_type, real_sender_id, create_time,
                                   message_content, compress_content, packed_info_data
                            FROM {quoted_table}
                            WHERE local_id IN ({ph})
                            """,
                            chunk,
                        ).fetchall()
                        for r in fetched:
                            row_lookup[(db_name, int(r[0]))] = r
                finally:
                    conn.close()

            for _ts, _neg_rank, raw_lid, db_name, _srv in window:
                matched_r = row_lookup.get((db_name, raw_lid))
                if matched_r is not None:
                    shard_rows.append((db_name, matched_r))

        messages = []
        is_chatroom = session_username.endswith("@chatroom")
        partner_display = self.get_contact_display_name(session_username)
        quote_rescued_by_db: Dict[str, Dict[str, str]] = {}

        def _get_quote_rescued(target_db: str) -> Dict[str, str]:
            if target_db not in quote_rescued_by_db:
                q_conn = self._open_db(target_db)
                if q_conn:
                    try:
                        quote_rescued_by_db[target_db] = self._extract_quote_originals(
                            q_conn.cursor(), table_name
                        )
                    finally:
                        q_conn.close()
                else:
                    quote_rescued_by_db[target_db] = {}
            return quote_rescued_by_db[target_db]

        for db_name, (raw_local_id, srv_id, ltype, sender_id, ts, content, comp, packed_buf) in shard_rows:
            dt_str = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S") if ts else ""

            raw_str = decompress_wechat_payload(content) or decompress_wechat_payload(comp)
            extracted_prefix, raw_str = self._strip_group_prefix(raw_str, is_chatroom)

            sender_username, sender_name, is_self = self._resolve_sender_for_shard(
                db_name,
                is_biz,
                session_username,
                is_chatroom,
                partner_display,
                sender_id,
                extracted_prefix,
            )
            sender_avatar = self.get_contact_avatar(sender_username) if sender_username else ""

            type_desc, text_body = self._visible_message_text(raw_str, ltype)
            is_recalled = bool(
                ltype in (10000, 10002)
                and ("revokemsg" in (raw_str or "").lower() or "撤回了一条消息" in (text_body or ""))
            )

            img_md5 = ""
            content_md5 = ""
            if ltype == 3:
                m_xml = re.search(r'md5="([a-fA-F0-9]{32})"', raw_str or "")
                if m_xml:
                    content_md5 = m_xml.group(1).lower()
                # 优先从 packed_info_data 提取实际落盘文件的 MD5
                if packed_buf and isinstance(packed_buf, bytes):
                    hashes = re.findall(rb'[a-fA-F0-9]{32}', packed_buf)
                    if hashes:
                        img_md5 = hashes[0].decode().lower()
                if not img_md5:
                    img_md5 = content_md5

            encoded_lid = encode_shard_local_id(db_name, raw_local_id)
            msg_obj: Dict[str, Any] = {
                "local_id": encoded_lid,
                "server_id": str(srv_id),
                "type": ltype,
                "type_name": type_desc,
                "create_time": dt_str,
                "timestamp": ts,
                "sender_username": sender_username,
                "sender_name": sender_name,
                "sender_avatar": sender_avatar,
                "is_self": is_self,
                "content": text_body.strip() if text_body else "",
            }
            if is_recalled:
                msg_obj["is_recalled"] = True
                srv_key = str(srv_id)
                recovered = ""
                recovery_source = "overwritten"
                if snapshot_lookup and srv_key in snapshot_lookup:
                    recovered = snapshot_lookup[srv_key]
                    recovery_source = "snapshot"
                else:
                    q_map = _get_quote_rescued(db_name)
                    if srv_key in q_map:
                        recovered = q_map[srv_key]
                        recovery_source = "quote"
                    elif len(shards) > 1:
                        for alt_db in shards:
                            if alt_db == db_name:
                                continue
                            alt_map = _get_quote_rescued(alt_db)
                            if srv_key in alt_map:
                                recovered = alt_map[srv_key]
                                recovery_source = "quote"
                                break
                msg_obj["recalled_original"] = recovered
                msg_obj["recall_source"] = recovery_source

            if img_md5:
                msg_obj["img_md5"] = img_md5
                if content_md5 and content_md5 != img_md5:
                    msg_obj["content_md5"] = content_md5
                    msg_obj["img_url"] = f"/api/image?session={session_username}&md5={img_md5}&content_md5={content_md5}&v=2"
                else:
                    msg_obj["img_url"] = f"/api/image?session={session_username}&md5={img_md5}&v=2"

            if (int(ltype or 0) & 0xFFFFFFFF) == 47:
                em_meta = self._parse_emoji_payload(raw_str, packed_buf)
                em_md5 = em_meta.get("md5") or ""
                em_cap = em_meta.get("caption") or ""
                msg_obj["emoji_info"] = {
                    "md5": em_md5,
                    "width": int(em_meta.get("width") or 0),
                    "height": int(em_meta.get("height") or 0),
                    "caption": em_cap,
                    "url": (
                        f"/api/emoticon?session={urllib.parse.quote(session_username, safe='')}"
                        f"&local_id={encoded_lid}&md5={em_md5}"
                        if em_md5
                        else ""
                    ),
                }

            rich_extra = self._extract_structured_rich_meta(raw_str, ltype, packed_buf)
            if rich_extra:
                msg_obj.update(rich_extra)

            messages.append(msg_obj)

        return messages

    def search_messages(
        self,
        keyword: str,
        limit: int = 50,
        allowed_session_usernames: Optional[set[str]] = None,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """跨全部分片全文搜索消息内容（聊天主库 message_0..N 与公众号/服务号库 biz_message_0..N）。"""
        self._ensure_fresh_metadata()
        keyword = keyword.strip()
        if not keyword:
            return []
        folded_keyword = keyword.casefold()

        try:
            wanted_limit = max(1, int(limit))
        except (TypeError, ValueError):
            wanted_limit = 50
        try:
            wanted_offset = max(0, int(offset))
        except (TypeError, ValueError):
            wanted_offset = 0

        normalized_allowed = (
            {str(username).strip() for username in allowed_session_usernames if str(username).strip()}
            if allowed_session_usernames is not None
            else None
        )
        if normalized_allowed == set():
            return []

        allowed_hashes = (
            {hashlib.md5(username.encode()).hexdigest() for username in normalized_allowed}
            if normalized_allowed is not None
            else None
        )

        all_dbs = [*self.list_message_shards(), *self.list_biz_shards()]
        if not all_dbs:
            return []

        matched_placeholder_types = [
            lt for lt, label in PLACEHOLDER_BY_TYPE.items() if folded_keyword in label.casefold()
        ]
        # 固定标签词表：当原始文本不含搜索词且搜索词也不属于转换生成的固定中文标签时，无需解析 XML
        synthetic_labels = (
            "[文件][文件附件][聊天记录][转账]发出已收款已退还备注引用回复"
            "[表情][动画表情][分享卡片][暂无法解析的分享内容][语音通话，时长:][系统通知]群成员"
        ).casefold()
        kw_in_synthetic = folded_keyword in synthetic_labels
        is_cjk_exact = all(ord(c) > 127 for c in folded_keyword) and (folded_keyword == keyword)
        kw_utf8 = keyword.encode("utf-8") if is_cjk_exact else b""

        matches: List[Dict[str, Any]] = []
        seen_msg_keys: Set[Tuple[str, str]] = set()
        title_cache: Dict[str, Tuple[str, str]] = {}

        def _resolve_hash_meta(md5_h: str) -> Tuple[str, str]:
            hit = title_cache.get(md5_h)
            if hit is not None:
                return hit
            u = self._hash2user.get(md5_h, f"未知对象({md5_h[:8]})")
            t = self.get_contact_display_name(u)
            title_cache[md5_h] = (u, t)
            return u, t

        indexed_dbs = (
            [db_n for db_n in all_dbs if db_n in self._index_fresh_shards]
            if not matched_placeholder_types
            else []
        )
        direct_dbs = [db_n for db_n in all_dbs if db_n not in indexed_dbs]

        # 1. 优先通过只读 FTS5 trigram 索引毫秒级检索已同步分片
        if indexed_dbs:
            idx_conn = self._open_index_ro()
            if idx_conn:
                try:
                    db_ph = ",".join("?" for _ in indexed_dbs)
                    params_idx: List[Any] = list(indexed_dbs)
                    where_parts = [f"db_name IN ({db_ph})"]
                    if allowed_hashes is not None:
                        h_list = sorted(allowed_hashes)
                        h_ph = ",".join("?" for _ in h_list)
                        where_parts.append(f"md5_hash IN ({h_ph})")
                        params_idx.extend(h_list)

                    if len(folded_keyword) >= 3:
                        fts_phrase = '"' + folded_keyword.replace('"', '""') + '"'
                        where_parts.append("msg_fts MATCH ?")
                        params_idx.append(fts_phrase)
                    else:
                        esc = (
                            folded_keyword.replace("\\", "\\\\")
                            .replace("%", "\\%")
                            .replace("_", "\\_")
                        )
                        if not keyword.isascii() and keyword.lower() != keyword.upper():
                            esc_u = (
                                keyword.upper()
                                .replace("\\", "\\\\")
                                .replace("%", "\\%")
                                .replace("_", "\\_")
                            )
                            where_parts.append("(content LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\')")
                            params_idx.extend([f"%{esc}%", f"%{esc_u}%"])
                        else:
                            where_parts.append("content LIKE ? ESCAPE '\\'")
                            params_idx.append(f"%{esc}%")

                    sql_idx = (
                        "SELECT content, db_name, md5_hash, local_id, server_id, create_time "
                        "FROM msg_fts WHERE " + " AND ".join(where_parts)
                    )
                    # 按分片顺序排好，确保跨片同 server_id 去重优先保留最新分片
                    idx_rows = idx_conn.execute(sql_idx, params_idx).fetchall()
                    idx_rows.sort(key=lambda r: shard_number(str(r[1])))
                    for vis_txt, db_n, md5_h, raw_lid, srv_s, ts_val in idx_rows:
                        vis_s = str(vis_txt or "")
                        if folded_keyword not in vis_s.casefold():
                            continue
                        md5_s = str(md5_h)
                        srv_clean = str(srv_s or "")
                        if srv_clean and srv_clean != "0":
                            dedup_k = (md5_s, srv_clean)
                            if dedup_k in seen_msg_keys:
                                continue
                            seen_msg_keys.add(dedup_k)
                        user, title = _resolve_hash_meta(md5_s)
                        matches.append(
                            {
                                "session_title": title,
                                "session_username": user,
                                "local_id": encode_shard_local_id(str(db_n), raw_lid),
                                "timestamp": int(ts_val or 0),
                                "content": vis_s.strip(),
                            }
                        )
                except sqlite3.Error:
                    # 索引异常时无缝回退全部分片直扫，绝不丢数据
                    direct_dbs = list(all_dbs)
                    matches.clear()
                    seen_msg_keys.clear()
                finally:
                    idx_conn.close()
            else:
                direct_dbs = list(all_dbs)

        # 2. 对尚未入索引的分片（如单测动态写入或占位符搜索）执行 C 级预过滤分片直扫
        for db_name in direct_dbs:
            conn = self._open_db(db_name)
            if not conn:
                continue
            try:
                cursor = conn.cursor()
                tables = [
                    r[0]
                    for r in cursor.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%';"
                    ).fetchall()
                ]
                skip_media_clause = (
                    "" if matched_placeholder_types else "WHERE local_type NOT IN (3, 34, 43, 47, 48)"
                )
                for t in tables:
                    md5_hash = t[4:]
                    if allowed_hashes is not None and md5_hash not in allowed_hashes:
                        continue
                    quoted_table = '"' + str(t).replace('"', '""') + '"'
                    try:
                        rows = cursor.execute(
                            f"""
                            SELECT local_id, server_id, local_type, real_sender_id, create_time, message_content, compress_content
                            FROM {quoted_table}
                            {skip_media_clause}
                            ORDER BY create_time DESC;
                            """
                        ).fetchall()
                    except sqlite3.Error:
                        continue
                    if not rows:
                        continue

                    user, title = _resolve_hash_meta(md5_hash)
                    is_room = user.endswith("@chatroom")
                    for raw_lid, srv_id, ltype, _sid, ts_val, mc, cc in rows:
                        if ltype in PLACEHOLDER_BY_TYPE:
                            visible_text = PLACEHOLDER_BY_TYPE[ltype]
                            if folded_keyword not in visible_text.casefold():
                                continue
                        else:
                            raw_txt = decompress_wechat_payload(mc) or decompress_wechat_payload(cc)
                            if not raw_txt:
                                continue
                            if not kw_in_synthetic:
                                if is_cjk_exact:
                                    if keyword not in raw_txt and (
                                        "&" not in raw_txt or keyword not in _html_mod.unescape(raw_txt)
                                    ):
                                        continue
                                else:
                                    cf_raw = raw_txt.casefold()
                                    if folded_keyword not in cf_raw and (
                                        "&" not in raw_txt
                                        or folded_keyword not in _html_mod.unescape(raw_txt).casefold()
                                    ):
                                        continue
                            _, stripped = self._strip_group_prefix(raw_txt, is_room)
                            _, visible_text = self._visible_message_text(stripped, ltype)
                            if folded_keyword not in visible_text.casefold():
                                continue

                        srv_clean = str(srv_id) if (srv_id is not None and str(srv_id) not in ("", "0")) else ""
                        if srv_clean:
                            dedup_k = (md5_hash, srv_clean)
                            if dedup_k in seen_msg_keys:
                                continue
                            seen_msg_keys.add(dedup_k)

                        matches.append(
                            {
                                "session_title": title,
                                "session_username": user,
                                "local_id": encode_shard_local_id(db_name, raw_lid),
                                "timestamp": ts_val,
                                "content": visible_text.strip(),
                            }
                        )
            finally:
                conn.close()

        matches.sort(key=lambda item: item.get("timestamp", 0), reverse=True)
        page = matches[wanted_offset : wanted_offset + wanted_limit]
        # Local time conversion is only needed for messages returned to the caller.
        for item in page:
            timestamp = item["timestamp"]
            item["create_time"] = (
                datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S") if timestamp else ""
            )
        return page

    def get_chat_stats(
        self,
        talker: str,
        limit: int = 3000,
        exclude_words: Optional[List[str]] = None,
        include_marketing: bool = False,
    ) -> Dict[str, Any]:
        """统计会话互动全景数据（时段分布、双方发言比例、高频词、互动峰值）"""
        from collections import Counter
        from modules.wordcloud_filter import (
            WORDCLOUD_SCOPE_NOTE_ALL,
            WORDCLOUD_SCOPE_NOTE_REAL,
            build_effective_stopwords,
            clean_message_for_wordcloud,
            is_duplicate_template_message,
            load_wordcloud_filter_config,
            tokenize_for_wordcloud,
        )

        scope_mode = "include_marketing" if include_marketing else "real_chat"
        scope_note = WORDCLOUD_SCOPE_NOTE_ALL if include_marketing else WORDCLOUD_SCOPE_NOTE_REAL
        msgs = self.get_messages(talker, limit=limit)
        if not msgs:
            return {
                "status": "ok",
                "total_messages": 0,
                "display_name": self.get_contact_display_name(talker),
                "talker": talker,
                "word_cloud_mode": scope_mode,
                "word_cloud_scope_note": scope_note,
            }

        filter_cfg = load_wordcloud_filter_config()
        stopwords = build_effective_stopwords(
            extra_exclude=exclude_words,
            include_marketing=include_marketing,
            cfg=filter_cfg,
        )

        self_count = 0
        other_count = 0
        type_counts = Counter()
        hourly = [0] * 24
        daily = Counter()
        words = []
        seen_texts: Dict[str, int] = {}

        first_time = None
        last_time = None

        for m in msgs:
            if m.get("is_self"):
                self_count += 1
            else:
                other_count += 1

            type_name = m.get("type_name") or "其他"
            type_counts[type_name] += 1

            dt = m.get("create_time", "")
            if dt:
                if not first_time or dt < first_time:
                    first_time = dt
                if not last_time or dt > last_time:
                    last_time = dt

                date_part = dt.split(" ")[0]
                daily[date_part] += 1

                if len(dt) >= 13:
                    try:
                        h = int(dt[11:13])
                        if 0 <= h < 24:
                            hourly[h] += 1
                    except Exception:
                        pass

            # 词频提取（默认仅统计真实聊天纯文本，剔除系统提示、引用壳及广告外链）
            cleaned_txt = clean_message_for_wordcloud(
                str(m.get("content") or ""),
                ltype=int(m.get("type") or 0),
                include_marketing=include_marketing,
                cfg=filter_cfg,
            )
            if cleaned_txt:
                if include_marketing or not is_duplicate_template_message(cleaned_txt, seen_texts):
                    words.extend(
                        tokenize_for_wordcloud(
                            cleaned_txt,
                            stopwords,
                            include_marketing=include_marketing,
                        )
                    )

        peak_day_item = daily.most_common(1)
        peak_day = peak_day_item[0][0] if peak_day_item else ""
        peak_day_count = peak_day_item[0][1] if peak_day_item else 0

        peak_hour = max(range(24), key=lambda h: hourly[h]) if any(hourly) else 0

        top_keywords = [{"word": w, "count": c} for w, c in Counter(words).most_common(25)]

        return {
            "status": "ok",
            "talker": talker,
            "display_name": self.get_contact_display_name(talker),
            "total_messages": len(msgs),
            "self_count": self_count,
            "other_count": other_count,
            "self_ratio": round(self_count / max(len(msgs), 1) * 100, 1),
            "other_ratio": round(other_count / max(len(msgs), 1) * 100, 1),
            "type_counts": dict(type_counts),
            "hourly_distribution": hourly,
            "peak_hour": peak_hour,
            "peak_day": peak_day,
            "peak_day_count": peak_day_count,
            "active_days_count": len(daily),
            "first_time": first_time,
            "last_time": last_time,
            "top_keywords": top_keywords,
            "word_cloud_mode": scope_mode,
            "word_cloud_scope_note": scope_note,
        }

    def get_chat_images(
        self,
        session_username: str,
        limit: int = 30,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """只读获取指定会话跨全部分片的图片消息清单（倒序分页，支持跨长历史精准定位图片）。"""
        self._ensure_fresh_metadata()
        limit = max(1, min(int(limit or 30), 500))
        offset = max(0, int(offset or 0))
        table_name, shards, is_biz = self._resolve_session_shards(session_username)
        if not shards:
            return []
        quoted_table = '"' + str(table_name).replace('"', '""') + '"'

        is_chatroom = session_username.endswith("@chatroom")
        partner_display = self.get_contact_display_name(session_username)
        needed = offset + limit
        collected: List[Dict[str, Any]] = []
        seen_svr: Set[str] = set()

        for idx, db_name in enumerate(shards):
            # 若已收集够 offset+limit 张且下一历史分片的最大时间严格早于当前第 needed 张图的时间，可提前停止
            if len(collected) >= needed:
                _cnt, _mn, next_max_ts = self._get_table_stats(db_name, table_name)
                if next_max_ts is not None:
                    collected.sort(key=lambda x: x["timestamp"], reverse=True)
                    if next_max_ts < collected[needed - 1]["timestamp"]:
                        break

            conn = self._open_db(db_name)
            if not conn:
                continue
            try:
                rows = conn.execute(
                    f"""
                    SELECT local_id, server_id, real_sender_id, create_time,
                           message_content, compress_content, packed_info_data
                    FROM {quoted_table}
                    WHERE local_type = 3
                    ORDER BY create_time DESC
                    LIMIT ?;
                    """,
                    (needed if len(shards) > 1 else limit, ) if len(shards) > 1 else (limit,),
                ).fetchall() if (len(shards) > 1 or offset == 0) else conn.execute(
                    f"""
                    SELECT local_id, server_id, real_sender_id, create_time,
                           message_content, compress_content, packed_info_data
                    FROM {quoted_table}
                    WHERE local_type = 3
                    ORDER BY create_time DESC
                    LIMIT ? OFFSET ?;
                    """,
                    (limit, offset),
                ).fetchall()

                for raw_lid, srv_id, sender_id, ts, content, comp, packed_buf in rows:
                    srv_str = str(srv_id) if (srv_id is not None and str(srv_id) not in ("", "0")) else ""
                    if srv_str:
                        if srv_str in seen_svr:
                            continue
                        seen_svr.add(srv_str)

                    dt_str = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S") if ts else ""
                    raw_str = decompress_wechat_payload(content) or decompress_wechat_payload(comp)
                    extracted_prefix, raw_str = self._strip_group_prefix(raw_str, is_chatroom)

                    _su, sender_name, is_self = self._resolve_sender_for_shard(
                        db_name,
                        is_biz,
                        session_username,
                        is_chatroom,
                        partner_display,
                        sender_id,
                        extracted_prefix,
                    )

                    img_md5 = ""
                    content_md5 = ""
                    m_xml = re.search(r'md5="([a-fA-F0-9]{32})"', raw_str or "")
                    if m_xml:
                        content_md5 = m_xml.group(1).lower()
                    if packed_buf and isinstance(packed_buf, bytes):
                        hashes = re.findall(rb"[a-fA-F0-9]{32}", packed_buf)
                        if hashes:
                            img_md5 = hashes[0].decode().lower()
                    if not img_md5:
                        img_md5 = content_md5

                    img_url = ""
                    if img_md5:
                        if content_md5 and content_md5 != img_md5:
                            img_url = f"/api/image?session={session_username}&md5={img_md5}&content_md5={content_md5}&v=2"
                        else:
                            img_url = f"/api/image?session={session_username}&md5={img_md5}&v=2"

                    collected.append(
                        {
                            "local_id": encode_shard_local_id(db_name, raw_lid),
                            "server_id": str(srv_id),
                            "create_time": dt_str,
                            "timestamp": ts or 0,
                            "sender_name": sender_name,
                            "is_self": is_self,
                            "img_md5": img_md5,
                            "content_md5": content_md5,
                            "img_url": img_url,
                        }
                    )
            finally:
                conn.close()

        if len(shards) == 1 and offset > 0:
            return collected
        collected.sort(key=lambda x: x["timestamp"], reverse=True)
        return collected[offset : offset + limit]

    def get_message_raw(
        self,
        session_username: str,
        server_id: Optional[str] = None,
        local_id: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """跨全部分片只读获取单条消息的解压后原始结构（卡片 XML、小程序路径、附件名、直播/外链等）。"""
        self._ensure_fresh_metadata()
        if not server_id and local_id is None:
            return None
        table_name, shards, is_biz = self._resolve_session_shards(session_username)
        if not shards:
            return None
        quoted_table = '"' + str(table_name).replace('"', '""') + '"'

        is_chatroom = session_username.endswith("@chatroom")
        partner_display = self.get_contact_display_name(session_username)
        matched_db = ""
        row = None

        if server_id:
            srv_clean = str(server_id).strip()
            srv_int: Optional[int] = None
            try:
                srv_int = int(srv_clean)
            except ValueError:
                srv_int = None
            for db_name in shards:
                conn = self._open_db(db_name)
                if not conn:
                    continue
                try:
                    if srv_int is not None:
                        row = conn.execute(
                            f"""
                            SELECT local_id, server_id, local_type, real_sender_id, create_time,
                                   message_content, compress_content, packed_info_data
                            FROM {quoted_table}
                            WHERE server_id = ?
                            LIMIT 1;
                            """,
                            (srv_int,),
                        ).fetchone()
                    if row is None:
                        row = conn.execute(
                            f"""
                            SELECT local_id, server_id, local_type, real_sender_id, create_time,
                                   message_content, compress_content, packed_info_data
                            FROM {quoted_table}
                            WHERE CAST(server_id AS TEXT) = ?
                            LIMIT 1;
                            """,
                            (srv_clean,),
                        ).fetchone()
                    if row is not None:
                        matched_db = db_name
                        break
                finally:
                    conn.close()

        if row is None and local_id is not None:
            target_s_idx, raw_lid = decode_shard_local_id(local_id)
            ordered_candidates: List[Tuple[str, int]] = []
            for db_name in shards:
                if shard_number(db_name) == target_s_idx:
                    ordered_candidates.append((db_name, raw_lid))
            if target_s_idx == 0:
                for db_name in shards:
                    if shard_number(db_name) != 0:
                        ordered_candidates.append((db_name, int(local_id)))

            for db_name, q_lid in ordered_candidates:
                conn = self._open_db(db_name)
                if not conn:
                    continue
                try:
                    row = conn.execute(
                        f"""
                        SELECT local_id, server_id, local_type, real_sender_id, create_time,
                               message_content, compress_content, packed_info_data
                        FROM {quoted_table}
                        WHERE local_id = ?
                        LIMIT 1;
                        """,
                        (int(q_lid),),
                    ).fetchone()
                    if row is not None:
                        matched_db = db_name
                        break
                finally:
                    conn.close()

        if row is None:
            return None

        lid, srv_id, ltype, sender_id, ts, content, comp, packed_buf = row
        dt_str = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S") if ts else ""
        raw_str = decompress_wechat_payload(content) or decompress_wechat_payload(comp)
        extracted_prefix, raw_body = self._strip_group_prefix(raw_str, is_chatroom)

        _su, sender_name, is_self = self._resolve_sender_for_shard(
            matched_db,
            is_biz,
            session_username,
            is_chatroom,
            partner_display,
            sender_id,
            extracted_prefix,
        )

        type_desc, visible_text = self._visible_message_text(raw_body, ltype)
        img_md5 = ""
        if packed_buf and isinstance(packed_buf, bytes):
            hashes = re.findall(rb"[a-fA-F0-9]{32}", packed_buf)
            if hashes:
                img_md5 = hashes[0].decode().lower()
        if not img_md5:
            m = re.search(r'md5="([a-fA-F0-9]{32})"', raw_body or "")
            if m:
                img_md5 = m.group(1).lower()

        extracted: Dict[str, Any] = {}
        if raw_body and "<" in raw_body:
            xml_start = raw_body.find("<")
            try:
                root = ET.fromstring(raw_body[xml_start:])
                for tag_name, key_name in (
                    (".//appmsg/title", "title"),
                    (".//appmsg/des", "description"),
                    (".//appmsg/url", "url"),
                    (".//appmsg/sourcedisplayname", "source_name"),
                    (".//appmsg/weappinfo/pagepath", "weapp_path"),
                    (".//appmsg/weappinfo/appid", "weapp_appid"),
                    (".//appmsg/weappinfo/username", "weapp_username"),
                    (".//appinfo/appname", "app_name"),
                ):
                    val = root.findtext(tag_name)
                    if val and val.strip():
                        extracted[key_name] = val.strip()
            except Exception:
                pass

        links = list(dict.fromkeys(re.findall(r"https?://[^\s<>\"']+", raw_body or "")))
        if links:
            extracted["links"] = links[:20]

        max_raw_len = 30_000
        truncated = len(raw_body or "") > max_raw_len
        return {
            "local_id": encode_shard_local_id(matched_db, lid),
            "server_id": str(srv_id),
            "type": ltype,
            "type_name": type_desc,
            "create_time": dt_str,
            "timestamp": ts or 0,
            "sender": sender_name,
            "is_self": is_self,
            "visible_content": visible_text.strip() if visible_text else "",
            "img_md5": img_md5,
            "extracted": extracted,
            "raw_content": (raw_body or "")[:max_raw_len],
            "raw_truncated": truncated,
        }

    def list_favorites(
        self,
        query: str = "",
        limit: int = 20,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """只读查询 favorite.db（微信收藏夹），不写任何导出文件。"""
        fav_types = {
            1: "文本便签",
            2: "图片资产",
            3: "语音片段",
            4: "视频文件",
            5: "网页/文章",
            6: "位置标记",
            7: "音乐",
            8: "文件附件",
            14: "聊天记录摘录",
            16: "结构化笔记",
            18: "小程序卡片",
        }
        limit = max(1, min(int(limit or 20), 100))
        offset = max(0, int(offset or 0))
        needle = str(query or "").strip().casefold()

        conn = self._open_db("favorite.db")
        if conn is None:
            return {"items": [], "total": 0, "offset": offset, "limit": limit, "has_more": False}

        matched: List[Dict[str, Any]] = []
        try:
            rows = conn.execute(
                "SELECT local_id, type, update_time, content, fromusr FROM fav_db_item ORDER BY update_time DESC"
            ).fetchall()
            for lid, ftype, ts, xml_raw, from_usr in rows:
                xml_str = xml_raw.decode("utf-8", errors="ignore") if isinstance(xml_raw, bytes) else str(xml_raw or "")
                from_str = from_usr.decode("utf-8", errors="ignore") if isinstance(from_usr, bytes) else str(from_usr or "")
                dt_str = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S") if ts else ""
                type_name = fav_types.get(ftype, f"类型_{ftype}")
                title = ""
                desc = ""
                source = ""
                url = ""
                if xml_str:
                    try:
                        root = ET.fromstring(xml_str)
                        title = (root.findtext("title") or "").strip()
                        desc = (root.findtext("desc") or "").strip()
                        src_elem = root.find("source")
                        if src_elem is not None:
                            source = (
                                (src_elem.findtext("sourcename") or "").strip()
                                or (src_elem.findtext("fromusr") or "").strip()
                            )
                        dlist = root.find("datalist")
                        if dlist is not None:
                            for ditem in dlist.findall("dataitem"):
                                if not title:
                                    title = (ditem.findtext("datatitle") or "").strip()
                                if not desc:
                                    desc = (ditem.findtext("datadesc") or "").strip()
                                if not url:
                                    url = (
                                        (ditem.findtext("link") or "").strip()
                                        or (ditem.findtext("weburl") or "").strip()
                                    )
                    except Exception:
                        desc = xml_str[:300]

                item = {
                    "id": lid,
                    "type": ftype,
                    "type_name": type_name,
                    "timestamp": ts or 0,
                    "create_time": dt_str,
                    "title": title or "(无标题)",
                    "desc": desc,
                    "source": source or from_str,
                    "url": url,
                }
                if needle:
                    haystack = " ".join(
                        str(item.get(k) or "") for k in ("title", "desc", "source", "url", "type_name")
                    ).casefold()
                    if needle not in haystack:
                        continue
                matched.append(item)
        except sqlite3.Error:
            matched = []
        finally:
            conn.close()

        total = len(matched)
        page = matched[offset : offset + limit]
        return {
            "items": page,
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": offset + len(page) < total,
        }

    def list_contacts(
        self,
        category: str = "all",
        query: str = "",
        limit: int = 300,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """只读获取通讯录名录（好友、群聊、订阅号、服务号），含活跃会话时间与群人数。"""
        self._ensure_fresh_metadata()
        limit = max(1, min(int(limit or 300), 1000))
        offset = max(0, int(offset or 0))
        needle = str(query or "").strip().casefold()

        session_meta: Dict[str, Tuple[int, str]] = {}
        conn_s = self._open_db("session.db")
        if conn_s:
            try:
                for u, last_ts, summary in conn_s.execute(
                    "SELECT username, last_timestamp, summary FROM SessionTable"
                ).fetchall():
                    if u:
                        session_meta[u] = (int(last_ts or 0), self._clean_session_summary(summary or ""))
            except Exception:
                pass
            finally:
                conn_s.close()

        for u, _unr, hist_sum, hist_ts, _sdn in self._collect_historical_only_sessions(
            set(session_meta.keys()), None
        ):
            session_meta[u] = (hist_ts, hist_sum)

        system_skip = {
            "brandsessionholder",
            "brandservicesessionholder",
            "@placeholder_foldgroup",
            "notifymessage",
            "fmessage",
            "qmessage",
            "tmessage",
            "floatbottle",
            "medianote",
            "newsapp",
        }
        counts = {"all": 0, "friend": 0, "chatroom": 0, "subscription": 0, "service": 0}
        items: List[Dict[str, Any]] = []

        seen_users = set(self._contacts.keys()) | set(session_meta.keys())
        for u in seen_users:
            if not u or u in system_skip or u.endswith("@weclaw"):
                continue
            if u in self._self_wxids:
                continue

            c = self._contacts.get(u, {})
            ltype = int(c.get("local_type", 1) if c else 1)
            biz_cat = self.get_biz_category(u)

            if u.endswith("@chatroom"):
                # Only list saved/active chatrooms, not 800+ stale empty rooms unless in session_meta or named
                if self._has_contact_local_type and u not in session_meta and ltype not in (1, 2):
                    continue
                cat = "chatroom"
            elif biz_cat == "service":
                cat = "service"
            elif biz_cat == "subscription":
                cat = "subscription"
            else:
                if self._has_contact_local_type and ltype not in (1, 5, 6) and u not in session_meta:
                    continue
                cat = "friend"

            counts["all"] += 1
            counts[cat] = counts.get(cat, 0) + 1

            if category not in ("all", "") and cat != category:
                continue

            disp = self.get_contact_display_name(u)
            remark = c.get("remark", "")
            nick = c.get("nick_name", "")
            alias = c.get("alias", "")
            desc = c.get("description", "")
            last_ts, last_sum = session_meta.get(u, (0, ""))

            if needle:
                hay = f"{disp} {remark} {nick} {alias} {u} {desc}".casefold()
                if needle not in hay:
                    continue

            items.append({
                "username": u,
                "display_name": disp,
                "remark": remark,
                "nick_name": nick,
                "alias": alias,
                "description": desc,
                "avatar_url": self.get_contact_avatar(u),
                "category": cat,
                "member_count": self._chatroom_member_count.get(u, 0),
                "last_timestamp": last_ts,
                "last_time": self._format_epoch(last_ts),
                "last_summary": last_sum,
            })

        items.sort(key=lambda x: (x["last_timestamp"] > 0, x["last_timestamp"], x["display_name"]), reverse=True)
        total = len(items)
        return {
            "counts": counts,
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": offset + limit < total,
            "contacts": items[offset : offset + limit],
        }
