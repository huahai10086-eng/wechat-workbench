#!/usr/bin/env python3
"""
微信多分片数据库动态发现、跨片 local_id 编码与只读增量检索索引模块 (ShardIndex)

职责：
1. 动态发现 message_0..N.db、media_0..N.db、biz_message_0..N.db（严格排除 message_fts.db 与 message_resource.db）。
2. 为跨分片消息提供无碰撞、向后兼容（0 号分片保持原值）的 local_id 编解码。
3. 在 SyncEngine 锁保护下，基于原子临时文件替换构建/增量刷新 decrypted/.msg_index.sqlite（含分片级/会话表级统计与 FTS5 trigram 全文索引），供只读查询毫秒级命中。
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

MSG_SHARD_RE = re.compile(r"^message_(\d+)\.db$")
BIZ_SHARD_RE = re.compile(r"^biz_message_(\d+)\.db$")
MEDIA_SHARD_RE = re.compile(r"^media_(\d+)\.db$")

EXCLUDED_MESSAGE_DBS = frozenset({"message_fts.db", "message_resource.db"})

# 单分片最大行数约 45 万（实测最大 local_id ~ 10.2 万），1 亿步长可无碰撞容纳 0..19 共 20 个分片且不超过 32 位有符号整型上限
SHARD_LOCAL_ID_STRIDE = 100_000_000

INDEX_FILENAME = ".msg_index.sqlite"
INDEX_SCHEMA_VERSION = 1

PLACEHOLDER_BY_TYPE: Dict[int, str] = {
    3: "[图片]",
    34: "[语音消息]",
    43: "[视频]",
    47: "[表情]",
    48: "[位置分享]",
}
PLACEHOLDER_TYPES = tuple(PLACEHOLDER_BY_TYPE.keys())


def _pattern_for_kind(kind: str) -> Tuple[str, re.Pattern[str]]:
    if kind == "message":
        return "message_*.db", MSG_SHARD_RE
    if kind == "biz":
        return "biz_message_*.db", BIZ_SHARD_RE
    if kind == "media":
        return "media_*.db", MEDIA_SHARD_RE
    raise ValueError(f"Unsupported shard kind: {kind}")


def discover_shards_in_dir(directory: Path, kind: str = "message") -> List[str]:
    """在目标目录（源 message/ 或 decrypted/）按分片序号升序发现有效数据库分片文件名。"""
    directory = Path(directory)
    if not directory.is_dir():
        return []
    glob_pat, regex = _pattern_for_kind(kind)
    matched: List[Tuple[int, str]] = []
    try:
        for entry in directory.glob(glob_pat):
            name = entry.name
            if name in EXCLUDED_MESSAGE_DBS:
                continue
            m = regex.match(name)
            if not m:
                continue
            if entry.is_file():
                matched.append((int(m.group(1)), name))
    except OSError:
        return []
    matched.sort(key=lambda item: item[0])
    return [name for _, name in matched]


def shard_number(db_name: str) -> int:
    """提取分片序号（message_0.db -> 0, message_5.db -> 5）。"""
    for regex in (MSG_SHARD_RE, BIZ_SHARD_RE, MEDIA_SHARD_RE):
        m = regex.match(db_name)
        if m:
            return int(m.group(1))
    return 0


def encode_shard_local_id(db_name: str, raw_local_id: Any) -> int:
    """将分片内 local_id 编码为跨片唯一整数；0 号分片保持原值以保证 100% 向后兼容。"""
    try:
        lid = int(raw_local_id or 0)
    except (TypeError, ValueError):
        return 0
    if lid <= 0:
        return lid
    idx = shard_number(db_name)
    if idx <= 0:
        return lid
    return idx * SHARD_LOCAL_ID_STRIDE + lid


def decode_shard_local_id(encoded_local_id: Any) -> Tuple[int, int]:
    """将跨片 local_id 还原为 (shard_idx, raw_local_id)。"""
    val = int(encoded_local_id or 0)
    if val <= 0:
        return 0, val
    return val // SHARD_LOCAL_ID_STRIDE, val % SHARD_LOCAL_ID_STRIDE


def stat_file_sig(path: Path) -> Optional[Tuple[int, int]]:
    """返回文件 (st_mtime_ns, st_size) 签名。"""
    try:
        st = path.stat()
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return None


def _open_ro_sqlite(path: Path) -> Optional[sqlite3.Connection]:
    if not path.is_file():
        return None
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON")
    return conn


def _collect_hash2user(decrypted_dir: Path, shard_names: List[str]) -> Dict[str, str]:
    """只读收集 md5(username) -> username 映射，供索引期剥离群聊存储前缀。"""
    hash2user: Dict[str, str] = {}
    queries = [
        ("contact.db", "SELECT username FROM name2id"),
        ("contact.db", "SELECT username FROM contact"),
        ("contact.db", "SELECT username FROM stranger"),
        ("session.db", "SELECT username FROM SessionTable"),
    ]
    for db_name in shard_names:
        queries.append((db_name, "SELECT user_name FROM Name2Id"))

    by_db: Dict[str, List[str]] = {}
    for db_name, sql in queries:
        by_db.setdefault(db_name, []).append(sql)

    for db_name, sql_list in by_db.items():
        conn = _open_ro_sqlite(decrypted_dir / db_name)
        if not conn:
            continue
        try:
            for sql in sql_list:
                try:
                    for (uname,) in conn.execute(sql).fetchall():
                        if uname:
                            u_str = str(uname)
                            hash2user[hashlib.md5(u_str.encode("utf-8")).hexdigest()] = u_str
                except sqlite3.Error:
                    continue
        finally:
            conn.close()
    return hash2user


def _init_index_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        f"""
        CREATE TABLE IF NOT EXISTS index_info (
            key TEXT PRIMARY KEY,
            val TEXT
        );
        CREATE TABLE IF NOT EXISTS shard_meta (
            db_name TEXT PRIMARY KEY,
            is_biz INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL,
            file_size INTEGER NOT NULL,
            table_count INTEGER NOT NULL,
            row_count INTEGER NOT NULL,
            min_ts INTEGER,
            max_ts INTEGER,
            indexed_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS table_meta (
            db_name TEXT NOT NULL,
            table_name TEXT NOT NULL,
            md5_hash TEXT NOT NULL,
            row_count INTEGER NOT NULL,
            min_ts INTEGER,
            max_ts INTEGER,
            max_local_id INTEGER NOT NULL,
            recall_count INTEGER NOT NULL,
            PRIMARY KEY (db_name, table_name)
        );
        CREATE INDEX IF NOT EXISTS idx_table_meta_md5 ON table_meta(md5_hash);
        CREATE VIRTUAL TABLE IF NOT EXISTS msg_fts USING fts5(
            content,
            db_name UNINDEXED,
            md5_hash UNINDEXED,
            local_id UNINDEXED,
            server_id UNINDEXED,
            create_time UNINDEXED,
            tokenize='trigram'
        );
        INSERT OR REPLACE INTO index_info (key, val) VALUES ('schema_version', '{INDEX_SCHEMA_VERSION}');
        """
    )


def build_or_update_msg_index(
    decrypted_dir: Path,
    decompress_fn: Optional[Callable[[Any], str]] = None,
    strip_prefix_fn: Optional[Callable[[str, bool], Tuple[str, str]]] = None,
    visible_text_fn: Optional[Callable[[str, int], Tuple[str, str]]] = None,
) -> Dict[str, Any]:
    """
    增量构建或更新 decrypted/.msg_index.sqlite。
    - 历史分片（message_1..N.db）首次建好后因 mtime/size 不变，后续每次同步 0ms 直接跳过；
    - 活跃分片（message_0.db）按单表 (row_count, min_ts, max_ts, max_local_id, recall_count) 增量追加新消息；
    - 采用唯一临时文件写完后原子 os.replace，绝不阻塞线上只读查询连接。
    """
    decrypted_dir = Path(decrypted_dir)
    if not decrypted_dir.is_dir():
        return {"updated_shards": [], "skipped_shards": []}

    msg_shards = discover_shards_in_dir(decrypted_dir, "message")
    biz_shards = discover_shards_in_dir(decrypted_dir, "biz")
    all_shards: List[Tuple[str, int, Tuple[int, int]]] = []
    for name in msg_shards:
        sig = stat_file_sig(decrypted_dir / name)
        if sig and sig[1] > 0:
            all_shards.append((name, 0, sig))
    for name in biz_shards:
        sig = stat_file_sig(decrypted_dir / name)
        if sig and sig[1] > 0:
            all_shards.append((name, 1, sig))

    index_path = decrypted_dir / INDEX_FILENAME
    existing_meta: Dict[str, Tuple[int, int]] = {}
    schema_ok = False
    if index_path.is_file():
        ro_conn = _open_ro_sqlite(index_path)
        if ro_conn:
            try:
                ver_row = ro_conn.execute(
                    "SELECT val FROM index_info WHERE key='schema_version'"
                ).fetchone()
                if ver_row and str(ver_row[0]) == str(INDEX_SCHEMA_VERSION):
                    schema_ok = True
                    for db_n, mt_ns, f_sz in ro_conn.execute(
                        "SELECT db_name, mtime_ns, file_size FROM shard_meta"
                    ).fetchall():
                        existing_meta[str(db_n)] = (int(mt_ns), int(f_sz))
            except sqlite3.Error:
                schema_ok = False
            finally:
                ro_conn.close()

    current_names = {name for name, _, _ in all_shards}
    removed_names = set(existing_meta.keys()) - current_names
    dirty_shards = [
        (name, is_biz, sig)
        for name, is_biz, sig in all_shards
        if (not schema_ok) or existing_meta.get(name) != sig
    ]
    if schema_ok and not dirty_shards and not removed_names and index_path.is_file():
        return {
            "updated_shards": [],
            "skipped_shards": [name for name, _, _ in all_shards],
        }

    if decompress_fn is None or strip_prefix_fn is None or visible_text_fn is None:
        from parser import WeChatParser, decompress_wechat_payload

        helper_parser = WeChatParser.__new__(WeChatParser)
        decompress_fn = decompress_wechat_payload
        strip_prefix_fn = WeChatParser._strip_group_prefix
        visible_text_fn = helper_parser._visible_message_text

    hash2user = _collect_hash2user(decrypted_dir, [n for n, _, _ in all_shards])
    tmp_index = (
        decrypted_dir
        / f".{INDEX_FILENAME}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp_sqlite"
    )

    try:
        if schema_ok and index_path.is_file():
            cloned = False
            if os.uname().sysname == "Darwin":
                cp_res = subprocess.run(
                    ["/bin/cp", "-c", str(index_path), str(tmp_index)],
                    capture_output=True,
                    check=False,
                )
                cloned = cp_res.returncode == 0 and tmp_index.is_file()
            if not cloned:
                shutil.copy2(index_path, tmp_index)

        idx_conn = sqlite3.connect(str(tmp_index))
        try:
            idx_conn.execute("PRAGMA journal_mode = MEMORY")
            idx_conn.execute("PRAGMA synchronous = OFF")
            idx_conn.execute("PRAGMA temp_store = MEMORY")
            idx_conn.execute("PRAGMA cache_size = -65536")
            _init_index_schema(idx_conn)

            for rem in removed_names:
                idx_conn.execute("DELETE FROM msg_fts WHERE db_name = ?", (rem,))
                idx_conn.execute("DELETE FROM table_meta WHERE db_name = ?", (rem,))
                idx_conn.execute("DELETE FROM shard_meta WHERE db_name = ?", (rem,))

            now_epoch = int(time.time())
            updated_names: List[str] = []

            for db_name, is_biz, (mtime_ns, file_size) in dirty_shards:
                shard_conn = _open_ro_sqlite(decrypted_dir / db_name)
                if not shard_conn:
                    continue
                try:
                    old_tables: Dict[str, Tuple[int, Optional[int], Optional[int], int, int]] = {}
                    for t_n, r_cnt, mn_t, mx_t, mx_lid, r_rec in idx_conn.execute(
                        "SELECT table_name, row_count, min_ts, max_ts, max_local_id, recall_count "
                        "FROM table_meta WHERE db_name = ?",
                        (db_name,),
                    ).fetchall():
                        old_tables[str(t_n)] = (
                            int(r_cnt),
                            int(mn_t) if mn_t is not None else None,
                            int(mx_t) if mx_t is not None else None,
                            int(mx_lid),
                            int(r_rec),
                        )

                    tables = [
                        str(r[0])
                        for r in shard_conn.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'"
                        ).fetchall()
                    ]
                    table_set = set(tables)

                    # 清理该分片中已不存在的表
                    for stale_t in set(old_tables.keys()) - table_set:
                        stale_md5 = stale_t[4:]
                        idx_conn.execute(
                            "DELETE FROM msg_fts WHERE db_name = ? AND md5_hash = ?",
                            (db_name, stale_md5),
                        )
                        idx_conn.execute(
                            "DELETE FROM table_meta WHERE db_name = ? AND table_name = ?",
                            (db_name, stale_t),
                        )

                    shard_rows = 0
                    shard_min_ts: Optional[int] = None
                    shard_max_ts: Optional[int] = None
                    fts_batch: List[Tuple[str, str, str, int, str, int]] = []
                    meta_upserts: List[Tuple[str, str, str, int, Optional[int], Optional[int], int, int]] = []

                    for t_name in tables:
                        md5_hash = t_name[4:]
                        qt = '"' + t_name.replace('"', '""') + '"'
                        try:
                            stat_row = shard_conn.execute(
                                f"SELECT COUNT(*), MIN(CASE WHEN create_time > 0 THEN create_time END), "
                                f"MAX(create_time), COALESCE(MAX(local_id), 0), "
                                f"SUM(CASE WHEN local_type IN (10000, 10002) THEN 1 ELSE 0 END) "
                                f"FROM {qt}"
                            ).fetchone()
                        except sqlite3.Error:
                            continue

                        r_cnt = int(stat_row[0] or 0)
                        mn_t = int(stat_row[1]) if stat_row[1] is not None else None
                        mx_t = int(stat_row[2]) if stat_row[2] is not None else None
                        mx_lid = int(stat_row[3] or 0)
                        rec_cnt = int(stat_row[4] or 0)

                        shard_rows += r_cnt
                        if mn_t is not None:
                            shard_min_ts = mn_t if shard_min_ts is None else min(shard_min_ts, mn_t)
                        if mx_t is not None:
                            shard_max_ts = mx_t if shard_max_ts is None else max(shard_max_ts, mx_t)

                        cur_sig = (r_cnt, mn_t, mx_t, mx_lid, rec_cnt)
                        prev_sig = old_tables.get(t_name)
                        if prev_sig == cur_sig:
                            continue

                        user = hash2user.get(md5_hash, "")
                        is_chatroom = user.endswith("@chatroom")

                        # 判断是否可做纯尾部增量追加（行数增加、最小时间未变、撤回系统消息数未变）
                        can_append = (
                            prev_sig is not None
                            and r_cnt >= prev_sig[0]
                            and mn_t == prev_sig[1]
                            and rec_cnt == prev_sig[4]
                            and mx_lid >= prev_sig[3]
                        )

                        if can_append:
                            min_lid_exclusive = prev_sig[3]
                            row_sql = (
                                f"SELECT local_id, server_id, local_type, create_time, message_content, compress_content "
                                f"FROM {qt} WHERE local_id > ? AND local_type NOT IN (3, 34, 43, 47, 48)"
                            )
                            sql_params: Tuple[Any, ...] = (min_lid_exclusive,)
                        else:
                            if prev_sig is not None:
                                idx_conn.execute(
                                    "DELETE FROM msg_fts WHERE db_name = ? AND md5_hash = ?",
                                    (db_name, md5_hash),
                                )
                            row_sql = (
                                f"SELECT local_id, server_id, local_type, create_time, message_content, compress_content "
                                f"FROM {qt} WHERE local_type NOT IN (3, 34, 43, 47, 48)"
                            )
                            sql_params = ()

                        try:
                            rows = shard_conn.execute(row_sql, sql_params).fetchall()
                        except sqlite3.Error:
                            continue

                        for lid, srv_id, ltype, ts, mc, cc in rows:
                            raw_txt = decompress_fn(mc) or decompress_fn(cc)
                            if not raw_txt:
                                continue
                            _, stripped = strip_prefix_fn(raw_txt, is_chatroom)
                            _, vis = visible_text_fn(stripped, int(ltype or 0))
                            clean_vis = vis.strip() if vis else ""
                            if not clean_vis:
                                continue
                            fts_batch.append(
                                (
                                    clean_vis,
                                    db_name,
                                    md5_hash,
                                    int(lid or 0),
                                    str(srv_id or ""),
                                    int(ts or 0),
                                )
                            )
                            if len(fts_batch) >= 10_000:
                                idx_conn.executemany(
                                    "INSERT INTO msg_fts VALUES (?, ?, ?, ?, ?, ?)", fts_batch
                                )
                                fts_batch.clear()

                        meta_upserts.append(
                            (db_name, t_name, md5_hash, r_cnt, mn_t, mx_t, mx_lid, rec_cnt)
                        )

                    if fts_batch:
                        idx_conn.executemany(
                            "INSERT INTO msg_fts VALUES (?, ?, ?, ?, ?, ?)", fts_batch
                        )
                        fts_batch.clear()

                    if meta_upserts:
                        idx_conn.executemany(
                            "INSERT OR REPLACE INTO table_meta VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            meta_upserts,
                        )

                    idx_conn.execute(
                        "INSERT OR REPLACE INTO shard_meta VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            db_name,
                            is_biz,
                            mtime_ns,
                            file_size,
                            len(tables),
                            shard_rows,
                            shard_min_ts,
                            shard_max_ts,
                            now_epoch,
                        ),
                    )
                    idx_conn.commit()
                    updated_names.append(db_name)
                finally:
                    shard_conn.close()

            # 归一切回 DELETE 日志模式，确保后续只读 (?mode=ro) 连接无需创建 -wal/-shm
            idx_conn.execute("PRAGMA journal_mode = DELETE")
            idx_conn.commit()
        finally:
            idx_conn.close()

        os.replace(tmp_index, index_path)
        skipped_names = [n for n, _, _ in all_shards if n not in updated_names]
        return {"updated_shards": updated_names, "skipped_shards": skipped_names}
    except BaseException:
        if tmp_index.exists():
            tmp_index.unlink(missing_ok=True)
        raise
