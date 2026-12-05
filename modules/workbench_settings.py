#!/usr/bin/env python3
"""
微信数据工作台本地状态与设置存储引擎 (WorkbenchStateStore)
管理所有工作台设置（AI 开关默认关、通知名单、防撤回快照、应用锁哈希、外观主题、词云排除词、自动导出任务）、
灵感信箱 (Insight Inbox)、AI Agent 会话记录以及数据库备份记录。
注意：仅读写工作台自身的衍生状态库 workbench_state.sqlite，绝不写入微信源库或 decrypted/*.db。
"""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


DEFAULT_SETTINGS: Dict[str, Any] = {
    # 外观主题
    "themeMode": "light",          # light | dark | system
    "accentColor": "#07c160",      # 经典微信绿默认
    # 桌面通知
    "notificationEnabled": False,
    "notificationFilterList": [],  # 为空表示监控全部新消息，非空表示仅监控名单内会话
    "notificationImportantOnly": False,
    # 防撤回（纯只读：本机增量消息快照 + 引用残留还原）
    "antiRecallEnabled": True,
    # 语音转写与缓存策略
    "autoTranscribeVoice": False,
    "whisperModel": "base",
    "autoDownloadHighRes": True,
    # 分析与词云
    "wordCloudIncludeMarketing": False,  # 默认 False=只统计真实聊天，True=包含公众号/营销
    "wordCloudExcludeWords": ["哈哈", "哈哈哈", "嗯嗯", "好的", "收到", "谢谢", "表情", "图片"],
    "analyticsExcludedUsers": [],
    # AI 设置（默认关闭！须在设置页手动开启）
    "aiEnabled": False,
    "aiBaseUrl": "",
    "aiModel": "",
    "aiKeyRef": "",
    # ① 群聊总结
    "aiGroupSummaryEnabled": False,
    "aiGroupSummaryIntervalHours": 12,
    "aiGroupSummaryFilterList": [],
    # ③ AI 见解（沉默联系人）
    "aiInsightEnabled": False,
    "aiInsightSilenceDays": 14,
    "aiInsightScanIntervalHours": 24,
    "aiInsightWhitelist": [],
    # ⑥ AI 足迹与消息深度解析
    "aiFootprintEnabled": False,
    "aiMessageParseEnabled": True,
    "aiContextCount": 10,
    # ⑧ 定时自动导出任务
    "exportAutomationTasks": [],
    # ⑨ 应用锁（密码 + Touch ID）
    "authEnabled": False,
    "authUseTouchId": False,
}

# 敏感内部键，永远不通过 GET /api/settings 返回前端
INTERNAL_SECRET_KEYS = {"authPasswordSalt", "authPasswordHash", "webauthnCredentialId"}


class WorkbenchStateStore:
    """线程安全的本地工作台状态 SQLite 管理器"""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._active_tokens: Dict[str, float] = {}  # token -> expire_epoch
        self._locked_override: bool = True  # 启动时若开启了 authEnabled，默认处于锁定态
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self):
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS insight_inbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_type TEXT NOT NULL,
                    session_username TEXT DEFAULT '',
                    display_name TEXT DEFAULT '',
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    meta_json TEXT DEFAULT '{}',
                    is_read INTEGER DEFAULT 0,
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_insight_created ON insight_inbox(created_at DESC);

                CREATE TABLE IF NOT EXISTS agent_threads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    scope_talker TEXT DEFAULT '',
                    scope_name TEXT DEFAULT '全部记录',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS agent_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    thread_id INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    citations_json TEXT DEFAULT '[]',
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_agent_msg_thread ON agent_messages(thread_id, id ASC);

                CREATE TABLE IF NOT EXISTS message_snapshots (
                    session_username TEXT NOT NULL,
                    server_id TEXT NOT NULL,
                    local_id INTEGER DEFAULT 0,
                    sender_name TEXT DEFAULT '',
                    content TEXT NOT NULL,
                    create_time TEXT DEFAULT '',
                    captured_at INTEGER NOT NULL,
                    PRIMARY KEY (session_username, server_id)
                );

                CREATE TABLE IF NOT EXISTS backup_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    backup_name TEXT NOT NULL,
                    file_name TEXT NOT NULL,
                    size_bytes INTEGER DEFAULT 0,
                    db_count INTEGER DEFAULT 0,
                    table_count INTEGER DEFAULT 0,
                    row_count INTEGER DEFAULT 0,
                    sha256 TEXT DEFAULT '',
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS runtime_kv (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                );
                """
            )

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    def get_all_raw_settings(self) -> Dict[str, Any]:
        merged = json.loads(json.dumps(DEFAULT_SETTINGS))
        with self._lock, self._connect() as conn:
            for row in conn.execute("SELECT key, value_json FROM settings").fetchall():
                try:
                    merged[row["key"]] = json.loads(row["value_json"])
                except Exception:
                    continue
        return merged

    def get_public_settings(self) -> Dict[str, Any]:
        raw = self.get_all_raw_settings()
        has_password = bool(raw.get("authPasswordHash"))
        public = {k: v for k, v in raw.items() if k not in INTERNAL_SECRET_KEYS}
        public["hasPassword"] = has_password
        return public

    def update_settings(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        now = int(time.time())
        allowed_keys = set(DEFAULT_SETTINGS.keys()) | {"webauthnCredentialId"}
        with self._lock, self._connect() as conn:
            for k, v in updates.items():
                if k not in allowed_keys:
                    continue
                # Never allow raw API keys to be stored in settings
                if k == "aiKeyRef":
                    val_str = str(v or "").strip()
                    if val_str and not val_str.startswith("keychain:") and not val_str.startswith("env:"):
                        raise ValueError("AI 密钥仅允许填写 env:<环境变量名> 或系统钥匙串服务引用，禁止保存明文密钥")
                conn.execute(
                    """
                    INSERT INTO settings (key, value_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                    """,
                    (k, json.dumps(v, ensure_ascii=False), now),
                )
        return self.get_public_settings()

    # ------------------------------------------------------------------
    # App Lock (Password PBKDF2 + Session Token)
    # ------------------------------------------------------------------
    def set_app_password(self, password: str, enable_lock: bool = True) -> None:
        pwd = str(password or "")
        if len(pwd) < 4:
            raise ValueError("应用锁密码长度至少为 4 位")
        salt = secrets.token_hex(16)
        digest = hashlib.pbkdf2_hmac("sha256", pwd.encode("utf-8"), salt.encode("utf-8"), 120_000).hex()
        now = int(time.time())
        with self._lock, self._connect() as conn:
            for k, v in (
                ("authPasswordSalt", salt),
                ("authPasswordHash", digest),
                ("authEnabled", bool(enable_lock)),
            ):
                conn.execute(
                    """
                    INSERT INTO settings (key, value_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                    """,
                    (k, json.dumps(v), now),
                )
            self._locked_override = False

    def verify_app_password(self, password: str) -> bool:
        raw = self.get_all_raw_settings()
        salt = str(raw.get("authPasswordSalt") or "")
        expected = str(raw.get("authPasswordHash") or "")
        if not salt or not expected:
            return False
        candidate = hashlib.pbkdf2_hmac(
            "sha256", str(password or "").encode("utf-8"), salt.encode("utf-8"), 120_000
        ).hex()
        return hmac.compare_digest(candidate, expected)

    def issue_unlock_token(self, ttl_seconds: int = 43_200) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._active_tokens[token] = time.time() + ttl_seconds
            self._locked_override = False
        return token

    def lock_now(self) -> None:
        with self._lock:
            self._active_tokens.clear()
            self._locked_override = True

    def is_request_unlocked(self, token: str) -> bool:
        raw = self.get_all_raw_settings()
        if not raw.get("authEnabled") or not raw.get("authPasswordHash"):
            return True
        if not token:
            return False
        with self._lock:
            exp = self._active_tokens.get(token)
            if not exp:
                return False
            if time.time() > exp:
                self._active_tokens.pop(token, None)
                return False
            return True

    # ------------------------------------------------------------------
    # Insight Inbox (灵感信箱)
    # ------------------------------------------------------------------
    def add_insight(
        self,
        source_type: str,
        title: str,
        content: str,
        session_username: str = "",
        display_name: str = "",
        meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        now = int(time.time())
        meta_str = json.dumps(meta or {}, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO insight_inbox (source_type, session_username, display_name, title, content, meta_json, is_read, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (source_type, session_username, display_name, title, content, meta_str, now),
            )
            rid = cur.lastrowid
        return {
            "id": rid,
            "source_type": source_type,
            "session_username": session_username,
            "display_name": display_name,
            "title": title,
            "content": content,
            "meta": meta or {},
            "is_read": False,
            "created_at": now,
            "created_time": datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S"),
        }

    def list_insights(
        self,
        source_type: str = "",
        query: str = "",
        session_username: str = "",
        limit: int = 100,
    ) -> Dict[str, Any]:
        limit = max(1, min(int(limit or 100), 500))
        today_start = int(datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        with self._lock, self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM insight_inbox").fetchone()[0]
            unread = conn.execute("SELECT COUNT(*) FROM insight_inbox WHERE is_read = 0").fetchone()[0]
            today_cnt = conn.execute(
                "SELECT COUNT(*) FROM insight_inbox WHERE created_at >= ?", (today_start,)
            ).fetchone()[0]

            sql = "SELECT * FROM insight_inbox WHERE 1=1"
            params: List[Any] = []
            if source_type and source_type != "all":
                sql += " AND source_type = ?"
                params.append(source_type)
            if session_username:
                sql += " AND session_username = ?"
                params.append(session_username)
            if query:
                sql += " AND (title LIKE ? OR content LIKE ? OR display_name LIKE ?)"
                q_like = f"%{query}%"
                params.extend([q_like, q_like, q_like])
            sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
            params.append(limit)
            rows = conn.execute(sql, params).fetchall()

        records = []
        for r in rows:
            try:
                meta = json.loads(r["meta_json"] or "{}")
            except Exception:
                meta = {}
            ts = int(r["created_at"] or 0)
            records.append({
                "id": r["id"],
                "source_type": r["source_type"],
                "session_username": r["session_username"],
                "display_name": r["display_name"],
                "title": r["title"],
                "content": r["content"],
                "meta": meta,
                "is_read": bool(r["is_read"]),
                "created_at": ts,
                "created_time": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S") if ts else "",
            })

        return {
            "total": total,
            "unread_count": unread,
            "today_count": today_cnt,
            "records": records,
        }

    def mark_insight_read(self, record_id: Optional[int] = None, mark_all: bool = False) -> None:
        with self._lock, self._connect() as conn:
            if mark_all:
                conn.execute("UPDATE insight_inbox SET is_read = 1 WHERE is_read = 0")
            elif record_id is not None:
                conn.execute("UPDATE insight_inbox SET is_read = 1 WHERE id = ?", (int(record_id),))

    def delete_insight(self, record_id: int) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM insight_inbox WHERE id = ?", (int(record_id),))

    # ------------------------------------------------------------------
    # AI Agent Threads
    # ------------------------------------------------------------------
    def create_agent_thread(self, title: str, scope_talker: str = "", scope_name: str = "全部记录") -> int:
        now = int(time.time())
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO agent_threads (title, scope_talker, scope_name, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (title[:100] or "新对话", scope_talker, scope_name or "全部记录", now, now),
            )
            return int(cur.lastrowid)

    def add_agent_message(
        self, thread_id: int, role: str, content: str, citations: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        now = int(time.time())
        cit_json = json.dumps(citations or [], ensure_ascii=False)
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO agent_messages (thread_id, role, content, citations_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (int(thread_id), role, content, cit_json, now),
            )
            conn.execute("UPDATE agent_threads SET updated_at = ? WHERE id = ?", (now, int(thread_id)))
            mid = int(cur.lastrowid)
        return {
            "id": mid,
            "thread_id": int(thread_id),
            "role": role,
            "content": content,
            "citations": citations or [],
            "created_at": now,
            "created_time": datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S"),
        }

    def list_agent_threads(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM agent_threads ORDER BY updated_at DESC, id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            {
                "id": r["id"],
                "title": r["title"],
                "scope_talker": r["scope_talker"],
                "scope_name": r["scope_name"],
                "updated_at": r["updated_at"],
                "updated_time": datetime.fromtimestamp(r["updated_at"]).strftime("%Y-%m-%d %H:%M"),
            }
            for r in rows
        ]

    def get_agent_thread_messages(self, thread_id: int) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM agent_messages WHERE thread_id = ? ORDER BY id ASC", (int(thread_id),)
            ).fetchall()
        out = []
        for r in rows:
            try:
                cits = json.loads(r["citations_json"] or "[]")
            except Exception:
                cits = []
            out.append({
                "id": r["id"],
                "role": r["role"],
                "content": r["content"],
                "citations": cits,
                "created_at": r["created_at"],
                "created_time": datetime.fromtimestamp(r["created_at"]).strftime("%Y-%m-%d %H:%M:%S"),
            })
        return out

    def delete_agent_thread(self, thread_id: int) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM agent_messages WHERE thread_id = ?", (int(thread_id),))
            conn.execute("DELETE FROM agent_threads WHERE id = ?", (int(thread_id),))

    # ------------------------------------------------------------------
    # Read-only Anti-Recall Snapshots (防撤回本机前置快照)
    # ------------------------------------------------------------------
    def save_message_snapshots(self, session_username: str, messages: List[Dict[str, Any]]) -> int:
        if not session_username or not messages:
            return 0
        now = int(time.time())
        to_insert = []
        for m in messages:
            if m.get("is_recalled") or m.get("type") in (10000, 10002):
                continue
            srv_id = str(m.get("server_id") or "").strip()
            content = str(m.get("content") or "").strip()
            if not srv_id or srv_id == "0" or not content:
                continue
            to_insert.append((
                session_username,
                srv_id,
                int(m.get("local_id") or 0),
                str(m.get("sender_name") or ""),
                content[:4000],
                str(m.get("create_time") or ""),
                now,
            ))
        if not to_insert:
            return 0
        with self._lock, self._connect() as conn:
            conn.executemany(
                """
                INSERT OR IGNORE INTO message_snapshots
                (session_username, server_id, local_id, sender_name, content, create_time, captured_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                to_insert,
            )
        return len(to_insert)

    def get_session_snapshots(self, session_username: str) -> Dict[str, str]:
        if not session_username:
            return {}
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT server_id, sender_name, content FROM message_snapshots WHERE session_username = ?",
                (session_username,),
            ).fetchall()
        out: Dict[str, str] = {}
        for r in rows:
            sender = r["sender_name"]
            body = r["content"]
            out[str(r["server_id"])] = f"{sender}: {body}" if sender else body
        return out

    # ------------------------------------------------------------------
    # Backup Records & Runtime KV
    # ------------------------------------------------------------------
    def record_backup(self, info: Dict[str, Any]) -> Dict[str, Any]:
        now = int(time.time())
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO backup_records (backup_name, file_name, size_bytes, db_count, table_count, row_count, sha256, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    info.get("backup_name", ""),
                    info.get("file_name", ""),
                    int(info.get("size_bytes", 0)),
                    int(info.get("db_count", 0)),
                    int(info.get("table_count", 0)),
                    int(info.get("row_count", 0)),
                    info.get("sha256", ""),
                    now,
                ),
            )
            rid = int(cur.lastrowid)
        return {
            **info,
            "id": rid,
            "created_at": now,
            "created_time": datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S"),
        }

    def list_backups(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM backup_records ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            {
                "id": r["id"],
                "backup_name": r["backup_name"],
                "file_name": r["file_name"],
                "size_bytes": r["size_bytes"],
                "db_count": r["db_count"],
                "table_count": r["table_count"],
                "row_count": r["row_count"],
                "sha256": r["sha256"],
                "created_at": r["created_at"],
                "created_time": datetime.fromtimestamp(r["created_at"]).strftime("%Y-%m-%d %H:%M:%S"),
            }
            for r in rows
        ]

    def get_runtime_kv(self, key: str, default: Any = None) -> Any:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT value_json FROM runtime_kv WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value_json"])
        except Exception:
            return default

    def set_runtime_kv(self, key: str, value: Any) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runtime_kv (key, value_json) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
                """,
                (key, json.dumps(value, ensure_ascii=False)),
            )
