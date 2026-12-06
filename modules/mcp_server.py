#!/usr/bin/env python3
"""
微信本地数据 Model Context Protocol (MCP) 服务端
遵循标准 MCP JSON-RPC 2.0 stdio 协议，供 Antigravity、Codex、Claude、Hermes 等 AI 助手随时查询微信上下文。
支持纯文本、聊天图片（MCP 原生 image 块）、朋友圈图文、原始卡片 XML/小程序/附件信息与收藏夹只读查询。
"""

import argparse
import base64
import contextlib
import io
import json
import logging
import os
import re
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))
_LIB_DIR = _PROJECT_ROOT / "lib"
if _LIB_DIR.is_dir() and str(_LIB_DIR) not in sys.path:
    sys.path.insert(0, str(_LIB_DIR))
from parser import WeChatParser
from modules.account_manager import (
    AccountManager,
    resolve_default_config_path,
    resolve_default_decrypted_dir,
    resolve_default_exports_dir,
)

try:
    from PIL import Image
except ImportError:
    Image = None

try:
    from modules.user_messages import explain as _explain
except ImportError:
    _explain = None

try:
    from modules.health import collect_health as _collect_health
except ImportError:
    _collect_health = None

BJ_TZ = timezone(timedelta(hours=8))
_LOG = logging.getLogger(__name__)
_FALLBACK_ERROR_TITLE = "出了点问题，可以导出诊断发给我们"
_ACCOUNT_PARAMETER = {
    "type": "string",
    "default": "",
    "description": "目标微信账号（wxid、昵称或账号标签），留空使用当前账号。范围受限模式仅接受留空。",
}


def _tool_error(code: str) -> Dict[str, Any]:
    title = _FALLBACK_ERROR_TITLE
    if _explain is not None:
        try:
            title = _explain(code, {}).get("title") or title
        except Exception:
            _LOG.exception("MCP 错误文案不可用")
    return {"error": {"code": code, "title": title}}


def _exception_code(exc: Exception) -> str:
    if isinstance(exc, PermissionError):
        return "FDA_DENIED"
    if isinstance(exc, FileNotFoundError):
        return "DATA_ROOT_NOT_FOUND"
    if isinstance(exc, sqlite3.OperationalError):
        sqlite_code = getattr(exc, "sqlite_errorcode", None)
        if sqlite_code is not None and (sqlite_code & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return "DB_LOCKED"
    return "GENERAL_RETRYABLE"


_HEALTH_FIELDS = {
    "service": {"port": None, "pid": None},
    "wechat": {"app_signature_ok": None, "logged_in_wxid": "", "logged_in_nickname": "", "accounts_on_disk": []},
    "active_account": {"wxid": "", "nickname": ""},
    "key": {"obtained_at": "", "covers_dbs": 0, "total_dbs": 0},
    "permissions": {"full_disk_access": None, "developer_tools": None, "fda_state": "unknown"},
    "sync": {"last_success_at": "", "last_error": None, "messages": 0},
}
_ACCOUNT_HEALTH_FIELDS = {"wxid": "", "nickname": "", "alias": "", "last_db_write_at": ""}
_IDENTITY_FIELDS = {"wxid", "logged_in_wxid", "alias", "nickname", "logged_in_nickname"}
_HEALTH_STATE = {"ok", "warn", "error", "unknown"}
_SYNC_ERROR_CODES = {
    "FDA_DENIED", "FDA_MISMATCH", "DATA_ROOT_NOT_FOUND", "DB_LOCKED", "KEY_ABSENT", "KEY_PARTIAL",
}
_HEALTH_REDACTIONS = (
    (re.compile(r"(?i)[0-9a-f]{64,}"), "<已隐藏>"),
    (re.compile(r"(?i)wxid_[a-z0-9_-]+"), "<已隐藏>"),
    (re.compile(r"(?<!\d)\d{11}(?!\d)"), "<已隐藏>"),
    (re.compile(r"/Users/[^/\s]+"), "/Users/<user>"),
)


def _health_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    if any(marker in value.casefold() for marker in ("traceback", "eperm", "errno", "undefined", "null")):
        return ""
    for pattern, replacement in _HEALTH_REDACTIONS:
        value = pattern.sub(replacement, value)
    return value


def _health_fields(source: Dict[str, Any], defaults: Dict[str, Any]) -> Dict[str, Any]:
    result = {}
    for field, default in defaults.items():
        value = source.get(field, default)
        if field in _IDENTITY_FIELDS:
            result[field] = "***" if isinstance(value, str) and value else ""
        elif isinstance(default, str):
            result[field] = _health_text(value) or default
        elif value is None or type(value) in (int, bool):
            result[field] = value
        else:
            result[field] = default
    return result


def _mcp_health(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """Use the health contract's public fields and redact machine and account identifiers."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    result = {
        "version": _health_text(snapshot.get("version")) or "2.2.2",
        "data_root": _health_text(snapshot.get("data_root")),
    }
    for dimension, defaults in _HEALTH_FIELDS.items():
        source = snapshot.get(dimension)
        source = source if isinstance(source, dict) else {}
        state = source.get("state")
        result[dimension] = {
            **_health_fields(source, defaults),
            "state": state if isinstance(state, str) and state in _HEALTH_STATE else "unknown",
            "checked_at": _health_text(source.get("checked_at")) or now,
        }
    wechat = snapshot.get("wechat") or {}
    if isinstance(wechat, dict) and isinstance(wechat.get("accounts_on_disk"), list):
        result["wechat"]["accounts_on_disk"] = [
            _health_fields(account, _ACCOUNT_HEALTH_FIELDS)
            if isinstance(account, dict) else {"wxid": "***"}
            for account in wechat["accounts_on_disk"]
        ]
    sync = snapshot.get("sync")
    error = sync.get("last_error") if isinstance(sync, dict) else None
    if error:
        code = error.get("code") if isinstance(error, dict) else error
        if not isinstance(code, str) or code not in _SYNC_ERROR_CODES:
            code = "GENERAL_RETRYABLE"
        result["sync"]["last_error"] = _tool_error(code)["error"]
    summary = snapshot.get("summary")
    summary = summary if isinstance(summary, dict) else {}
    state = summary.get("state")
    result["summary"] = {
        "state": state if isinstance(state, str) and state in _HEALTH_STATE else "unknown",
        "title": _health_text(summary.get("title")) or "检测中",
        "updated_at": _health_text(summary.get("updated_at")) or now,
    }
    return result


class _AccountMCPRuntime:
    """单个微信账号在 MCP 进程内的隔离运行时句柄（按需懒加载媒体/朋友圈/分析组件）。"""

    def __init__(
        self,
        wxid: str,
        decrypted_dir: Path,
        exports_dir: Path,
        wxid_dir: Optional[Path],
        config_path: Optional[Path],
        read_only: bool,
        keychain_backend: Any = None,
    ) -> None:
        self.wxid = wxid
        self.decrypted_dir = Path(decrypted_dir)
        self.exports_dir = Path(exports_dir)
        self.wxid_dir = Path(wxid_dir) if wxid_dir is not None else None
        self.config_path = Path(config_path) if config_path is not None else None
        self.read_only = read_only
        self.keychain_backend = keychain_backend
        self.parser = WeChatParser(self.decrypted_dir, my_wxid=wxid, read_only=read_only)
        self.sync_engine = None
        self.crm_profiler = None
        self.group_intel = None
        self._media_decoder = None
        self._moments_browser = None
        self._analytics_engine = None

        if not read_only:
            from modules.sync_engine import SyncEngine
            from modules.crm_profiler import CRMProfiler
            from modules.group_intel import GroupIntel

            if self.config_path is not None and self.config_path.exists() and wxid:
                try:
                    self.sync_engine = SyncEngine(
                        self.config_path,
                        decrypted_dir=self.decrypted_dir,
                        account=wxid,
                        keychain_backend=keychain_backend,
                    )
                except Exception:
                    self.sync_engine = None
            self.crm_profiler = CRMProfiler(self.decrypted_dir, self.exports_dir, parser=self.parser)
            self.group_intel = GroupIntel(self.decrypted_dir, self.exports_dir, parser=self.parser)

    def get_media_decoder(self):
        if self._media_decoder is None:
            from modules.media_decoder import MediaDecoder

            decoder = MediaDecoder(
                decrypted_dir=self.decrypted_dir,
                exports_dir=self.exports_dir,
                config_path=self.config_path,
                read_only=self.read_only,
                account=self.wxid or None,
                keychain_backend=self.keychain_backend,
            )
            if self.wxid_dir is not None and (self.wxid_dir / "msg" / "attach").is_dir():
                decoder.attach_dir = self.wxid_dir / "msg" / "attach"
            self._media_decoder = decoder
        return self._media_decoder

    def get_moments_browser(self):
        if self._moments_browser is None:
            from modules.moments_browser import MomentsBrowser

            self._moments_browser = MomentsBrowser(
                self.decrypted_dir,
                parser=self.parser,
                wxid_dir=self.wxid_dir,
                exports_dir=self.exports_dir,
            )
        return self._moments_browser

    def get_analytics_engine(self):
        if self._analytics_engine is None:
            from modules.analytics_engine import AnalyticsEngine

            self._analytics_engine = AnalyticsEngine(self.decrypted_dir, self.parser)
        return self._analytics_engine


class WeChatMCPServer:
    """微信本地智能数据 MCP 服务端。

    默认模式保持原有管理能力。read_only 模式仅使用 SQLite 只读连接，且
    不触发同步、导出或分析文件生成，不创建任何输出目录；图片解密与朋友圈
    媒体读取全部在内存中完成。支持多账号按“当前账号”或可选 `account` 参数路由。
    """

    def __init__(
        self,
        read_only: bool = False,
        decrypted_dir: Optional[Path] = None,
        allowed_session_ids: Optional[Iterable[str]] = None,
        wxid_dir: Optional[Path] = None,
        config_path: Optional[Path] = None,
        keychain_backend: Any = None,
    ):
        self.read_only = read_only
        if allowed_session_ids is not None and not read_only:
            raise ValueError("会话范围限制只适用于只读 MCP")
        self.allowed_session_ids = (
            frozenset(
                str(session_id).strip()
                for session_id in allowed_session_ids
                if str(session_id).strip()
            )
            if allowed_session_ids is not None
            else None
        )
        self.project_root = Path(__file__).resolve().parent.parent
        self._custom_decrypted_dir = decrypted_dir is not None
        self.decrypted_dir = Path(decrypted_dir) if decrypted_dir else resolve_default_decrypted_dir()
        self.exports_dir = (
            self.decrypted_dir.parent / "exports"
            if self._custom_decrypted_dir
            else resolve_default_exports_dir()
        )
        self._explicit_wxid_dir = Path(wxid_dir) if wxid_dir else None
        self._explicit_config_path = Path(config_path) if config_path else None
        self._keychain_backend = keychain_backend
        self._account_runtimes: Dict[str, _AccountMCPRuntime] = {}

        default_rt = self._resolve_or_create_runtime(None)
        self.parser = default_rt.parser
        self.sync_engine = default_rt.sync_engine
        self.crm_profiler = default_rt.crm_profiler
        self.group_intel = default_rt.group_intel
        self._media_decoder = None
        self._moments_browser = None
        self._analytics_engine = None

    @staticmethod
    def _format_beijing_time(timestamp: Any) -> str:
        try:
            ts = int(timestamp)
        except (TypeError, ValueError):
            return ""
        if ts <= 0:
            return ""
        if ts > 10**12:
            ts //= 1000
        return datetime.fromtimestamp(ts, tz=BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")

    def _effective_config_path(self) -> Optional[Path]:
        """Resolve config.json only for explicit config_path or default workspace."""
        if self._explicit_config_path is not None:
            return self._explicit_config_path if self._explicit_config_path.exists() else None
        if self._custom_decrypted_dir:
            return None
        candidate = resolve_default_config_path()
        return candidate if candidate.exists() else None

    def _account_manager(self) -> Optional[AccountManager]:
        eff_cfg = self._effective_config_path()
        if eff_cfg is None:
            return None
        return AccountManager(
            config_path=eff_cfg,
            base_decrypted_dir=self.decrypted_dir,
            base_exports_dir=self.exports_dir,
            keychain_backend=self._keychain_backend,
            read_only=self.read_only,
        )

    def _resolve_or_create_runtime(self, account_query: Optional[str] = None) -> _AccountMCPRuntime:
        mgr = self._account_manager()
        if mgr is None:
            if account_query and str(account_query).strip():
                raise KeyError("当前 MCP 实例为固定单目录模式，不支持指定其他 account")
            cache_key = "__fixed__"
            with AccountManager.get_account_lock(cache_key):
                rt = self._account_runtimes.get(cache_key)
                if rt is None:
                    wxid_d = self._explicit_wxid_dir if (self._explicit_wxid_dir and self._explicit_wxid_dir.is_dir()) else None
                    rt = _AccountMCPRuntime(
                        wxid="",
                        decrypted_dir=self.decrypted_dir,
                        exports_dir=self.exports_dir,
                        wxid_dir=wxid_d,
                        config_path=None,
                        read_only=self.read_only,
                        keychain_backend=self._keychain_backend,
                    )
                    self._account_runtimes[cache_key] = rt
                return rt

        rec = mgr.resolve_account_record(account_query)
        wxid = str(rec.get("wxid") or "").strip()
        dec_dir = Path(rec.get("decryptedDir") or self.decrypted_dir)
        exp_dir = Path(rec.get("exportsDir") or self.exports_dir)
        wxid_dir: Optional[Path] = None
        if self._explicit_wxid_dir is not None and not account_query:
            wxid_dir = self._explicit_wxid_dir if self._explicit_wxid_dir.is_dir() else None
        else:
            db_base = str(rec.get("dbPath") or "").strip()
            if db_base and wxid:
                cand = Path(db_base).expanduser() / wxid
                if cand.is_dir():
                    wxid_dir = cand

        cache_key = f"{wxid}:{dec_dir}"
        with AccountManager.get_account_lock(wxid or "__empty__"):
            rt = self._account_runtimes.get(cache_key)
            if rt is None:
                rt = _AccountMCPRuntime(
                    wxid=wxid,
                    decrypted_dir=dec_dir,
                    exports_dir=exp_dir,
                    wxid_dir=wxid_dir,
                    config_path=mgr.config_path,
                    read_only=self.read_only,
                    keychain_backend=self._keychain_backend,
                )
                self._account_runtimes[cache_key] = rt
            else:
                rt.parser._ensure_fresh_metadata()
            if not account_query:
                self.parser = rt.parser
                self.sync_engine = rt.sync_engine
                self.crm_profiler = rt.crm_profiler
                self.group_intel = rt.group_intel
            return rt

    def _resolve_wxid_dir(self) -> Optional[Path]:
        rt = self._resolve_or_create_runtime(None)
        return rt.wxid_dir

    def _get_media_decoder(self):
        return self._resolve_or_create_runtime(None).get_media_decoder()

    def _get_moments_browser(self):
        return self._resolve_or_create_runtime(None).get_moments_browser()

    def _get_analytics_engine(self):
        return self._resolve_or_create_runtime(None).get_analytics_engine()

    def _fetch_workbench_image_fallback(
        self, session_username: str, img_md5: str, account_wxid: str = ""
    ) -> Optional[Dict[str, Any]]:
        """Loopback-only fallback when the MCP host lacks macOS TCC permission for WeChat's container."""
        if self._custom_decrypted_dir and self._explicit_config_path is None:
            return None
        base_url = str(os.environ.get("WECHAT_WORKBENCH_URL", "http://127.0.0.1:28765") or "").strip().rstrip("/")
        if not base_url:
            return None
        parsed = urllib.parse.urlsplit(base_url)
        if parsed.scheme not in ("http", "https") or parsed.hostname not in ("127.0.0.1", "localhost"):
            return None
        q_dict = {"session": session_username or "", "md5": img_md5}
        if account_wxid:
            q_dict["account"] = account_wxid
        query = urllib.parse.urlencode(q_dict)
        url = f"{base_url}/api/image?{query}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(url, timeout=8) as resp:
                if int(getattr(resp, "status", 200) or 200) != 200:
                    return None
                data = resp.read(25 * 1024 * 1024 + 1)
                if not data or len(data) > 25 * 1024 * 1024:
                    return None
                mime = str(resp.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip()
                if not mime.startswith("image/"):
                    return None
                return {
                    "payload": data,
                    "mime": mime,
                    "width": int(resp.headers.get("X-WeChat-Image-Width") or 0),
                    "height": int(resp.headers.get("X-WeChat-Image-Height") or 0),
                    "variant": str(resp.headers.get("X-WeChat-Image-Variant") or ""),
                    "quality": str(resp.headers.get("X-WeChat-Image-Quality") or ""),
                    "source": f"workbench-loopback:{resp.headers.get('X-WeChat-Image-Source') or 'local'}",
                    "bytes": len(data),
                }
        except (OSError, ValueError, urllib.error.URLError):
            return None

    @staticmethod
    def _prepare_mcp_image(
        payload: bytes,
        mime: str,
        max_dimension: int = 1568,
    ) -> Tuple[bytes, str, int, int, int, int]:
        """Resize/compress image in memory so MCP clients can inspect it cleanly."""
        max_dim = max(256, min(int(max_dimension or 1568), 4096))
        if Image is None:
            return payload, mime or "image/jpeg", 0, 0, 0, 0
        try:
            with Image.open(io.BytesIO(payload)) as img:
                img.load()
                orig_w, orig_h = img.size
                need_resize = max(orig_w, orig_h) > max_dim
                need_reencode = need_resize or len(payload) > 1_500_000 or mime not in (
                    "image/jpeg",
                    "image/png",
                    "image/webp",
                    "image/gif",
                )
                if not need_reencode:
                    return payload, mime, orig_w, orig_h, orig_w, orig_h

                working = img.copy()
                if need_resize:
                    working.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS)
                new_w, new_h = working.size

                buf = io.BytesIO()
                has_alpha = working.mode in ("RGBA", "LA") or (
                    working.mode == "P" and "transparency" in working.info
                )
                if has_alpha:
                    working.save(buf, format="PNG", optimize=True)
                    return buf.getvalue(), "image/png", new_w, new_h, orig_w, orig_h
                if working.mode != "RGB":
                    working = working.convert("RGB")
                working.save(buf, format="JPEG", quality=85, optimize=True)
                return buf.getvalue(), "image/jpeg", new_w, new_h, orig_w, orig_h
        except Exception:
            return payload, mime or "image/jpeg", 0, 0, 0, 0

    def _build_query_tools(self) -> List[Dict[str, Any]]:
        scoped = self.allowed_session_ids is not None
        tools: List[Dict[str, Any]] = [
            {
                "name": "wechat_search_messages",
                "annotations": {"readOnlyHint": True},
                "_returns": "对象 {results[], total_matches}。每条结果包含会话、消息时间、local_id 和内容；只读模式使用 contact 和 time_bj。",
                "description": (
                    "只读全文搜索已授权微信群的既有副本；不会同步、导出或写入。"
                    if scoped
                    else "只读全文搜索本机已解密的微信聊天记录；不会同步、导出或写入。"
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "关键词，如：合同、报价、打款、发票"},
                        "limit": {"type": "integer", "default": 20, "description": "返回条数上限（最多 100；可用 offset 继续读取）"},
                        "offset": {"type": "integer", "default": 0, "description": "只读模式跳过已读结果的条数"},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "wechat_get_chat_history",
                "annotations": {"readOnlyHint": True},
                "_returns": "对象 {contact, count, messages[]}，管理模式另含 username。消息含发送人、时间、类型、内容、server_id 和 local_id；图片消息可含 img_md5。",
                "description": (
                    "只读获取已授权微信群的最近聊天记录（含图片 img_md5 与消息 server_id）；不会同步、导出或写入。"
                    if scoped
                    else "只读获取指定联系人或群聊的最近聊天记录（含图片 img_md5 与消息 server_id）；不会同步、导出或写入。"
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "contact_name": {"type": "string", "description": "联系人备注、昵称或群聊名称"},
                        "limit": {"type": "integer", "default": 30, "description": "拉取条数上限（最多 200；可用 offset 继续读取更早消息）"},
                        "offset": {"type": "integer", "default": 0, "description": "只读模式从最近消息向更早消息跳过的条数"},
                    },
                    "required": ["contact_name"],
                },
            },
            {
                "name": "wechat_list_sessions",
                "annotations": {"readOnlyHint": True},
                "_returns": "会话数组。只读模式每项为 {contact, last_time, last_time_bj, unread_count, summary, is_chatroom}；管理模式返回原始会话字段。",
                "description": (
                    "只读获取已授权微信群的最近会话及最后消息摘要；不会同步、导出或写入。"
                    if scoped
                    else "只读获取最近活跃会话及最后消息摘要；不会同步、导出或写入。"
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "default": 50 if self.read_only else 15, "description": "会话数量上限（只读模式最多 500）"},
                        "offset": {"type": "integer", "default": 0, "description": "只读模式跳过已读会话的条数"},
                    },
                },
            },
            {
                "name": "wechat_list_chat_images",
                "annotations": {"readOnlyHint": True},
                "_returns": "对象 {contact, count, images[]}，每张图含时间、发送人、is_self、server_id、local_id 和 img_md5。",
                "description": (
                    "只读列出已授权微信群的图片消息清单（含 img_md5、发送人、时间），可配合 wechat_get_image 看图。"
                    if scoped
                    else "只读列出指定联系人或群聊的图片消息清单（含 img_md5、发送人、时间），可配合 wechat_get_image 看图。"
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "contact_name": {"type": "string", "description": "联系人备注、昵称或群聊名称"},
                        "limit": {"type": "integer", "default": 20, "description": "返回图片条数上限（最多 100）"},
                        "offset": {"type": "integer", "default": 0, "description": "跳过较新图片的条数"},
                    },
                    "required": ["contact_name"],
                },
            },
            {
                "name": "wechat_get_image",
                "annotations": {"readOnlyHint": False},
                "_returns": "JSON 文本块含 status、md5、contact、MIME、原始和返回尺寸、quality、variant、source 和字节数，另有 MCP 原生 image 块。",
                "description": "查看微信聊天图片。读取本地图片失败时可通过工作台获取，工作台可能写入本机图片缓存。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "md5": {"type": "string", "description": "图片 32 位十六进制 MD5（来自 wechat_get_chat_history 或 wechat_list_chat_images 的 img_md5）"},
                        "contact_name": {"type": "string", "default": "", "description": "联系人备注、昵称或群聊名称（提供后可更快定位，范围受限模式下必填）"},
                        "max_dimension": {"type": "integer", "default": 1568, "description": "最长边像素上限（256-4096，默认 1568）"},
                    },
                    "required": ["md5", "contact_name"] if scoped else ["md5"],
                },
            },
            {
                "name": "wechat_get_message_raw",
                "annotations": {"readOnlyHint": True},
                "_returns": "单条消息对象，含 contact、标识、发送人、类型、时间、visible_content、extracted、raw_content、raw_truncated 及 img_md5。",
                "description": "只读获取单条微信消息的原始解压内容与结构化字段（卡片 XML、小程序路径、直播/外链、文件附件名、引用消息等）。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "contact_name": {"type": "string", "description": "联系人备注、昵称或群聊名称"},
                        "server_id": {"type": "string", "default": "", "description": "消息 server_id（来自历史记录，与 local_id 至少填一个）"},
                        "local_id": {"type": "integer", "description": "消息 local_id（与 server_id 至少填一个）"},
                    },
                    "required": ["contact_name"],
                },
            },
        ]

        if not scoped:
            tools.extend(
                [
                    {
                        "name": "wechat_health",
                        "annotations": {"readOnlyHint": True},
                        "_returns": "健康状态对象 {version, service, wechat, active_account, key, permissions, sync, data_root, summary}。各维度含 state 和 checked_at，账号标识已隐藏。指定 account 时另含 requested_account.matches_active。",
                        "description": "读取工作台健康状态。查看当前服务、账号、权限、钥匙覆盖和同步是否就绪。",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "account": {"type": "string", "default": "", "description": "填 wxid 或昵称可核对是否为当前账号，留空直接查看当前状态"},
                            },
                            "additionalProperties": False,
                        },
                    },
                    {
                        "name": "wechat_get_data_summary",
                        "annotations": {"readOnlyHint": True},
                        "_returns": "对象 {status, sessions, message_stores, totals}，含各类会话计数、消息分库统计及最早和最后消息时间。",
                        "description": "只读汇总本机已导入微信数据的会话类型、消息库数量和时间范围；不会同步、导出或写入。",
                        "inputSchema": {"type": "object", "properties": {}},
                    },
                    {
                        "name": "wechat_list_moments",
                        "annotations": {"readOnlyHint": True},
                        "_returns": "对象 {total, offset, limit, has_more, moments[]}。动态含 post_id、tid、作者、时间、正文、位置、分享信息和媒体摘要。",
                        "description": "只读查询或搜索微信朋友圈动态（含正文、作者、北京时间、地点、分享链接及图片引用，可配合 wechat_get_moment_image 看图）。",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "contact_name": {"type": "string", "default": "", "description": "按发圈人备注、昵称或 wxid 筛选"},
                                "query": {"type": "string", "default": "", "description": "按正文、标题、地点或作者关键词筛选"},
                                "limit": {"type": "integer", "default": 20, "description": "返回条数上限（最多 100）"},
                                "offset": {"type": "integer", "default": 0, "description": "跳过较新朋友圈的条数"},
                                "only_with_media": {"type": "boolean", "default": False, "description": "是否仅返回包含图片/视频的朋友圈"},
                            },
                        },
                    },
                    {
                        "name": "wechat_get_moment_image",
                        "annotations": {"readOnlyHint": self.read_only},
                        "_returns": "JSON 文本块含 status、post_id、作者、时间、媒体标识、MIME、原始和返回尺寸、source 和字节数，另有 MCP 原生 image 块。",
                        "description": "获取微信朋友圈图片。优先读取本机缓存，可从微信 CDN 获取原图。管理模式可写入本机图片缓存。",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "post_id": {"type": "string", "description": "朋友圈 post_id 或 tid（来自 wechat_list_moments）"},
                                "media_id": {"type": "string", "default": "", "description": "指定图片 media_id（留空则按 media_index 取图）"},
                                "media_index": {"type": "integer", "default": 0, "description": "未传 media_id 时按序号取第几张图（从 0 开始）"},
                                "allow_remote": {"type": "boolean", "default": True, "description": "本机缓存缺失时是否允许按需从微信 CDN 拉取并解密单张图"},
                                "max_dimension": {"type": "integer", "default": 1568, "description": "最长边像素上限（256-4096，默认 1568）"},
                            },
                            "required": ["post_id"],
                        },
                    },
                    {
                        "name": "wechat_list_favorites",
                        "annotations": {"readOnlyHint": True},
                        "_returns": "对象 {items[], total, offset, limit, has_more}。收藏项含类型、标题、摘要、时间及来源等可用字段。",
                        "description": "只读查询或搜索本机微信收藏夹（笔记、网页文章、文件、聊天摘录、小程序卡片等）。",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "query": {"type": "string", "default": "", "description": "搜索关键词"},
                                "limit": {"type": "integer", "default": 20, "description": "返回条数上限（最多 100）"},
                                "offset": {"type": "integer", "default": 0, "description": "跳过条数"},
                            },
                        },
                    },
                ]
            )
        return tools

    def get_tools_manifest(self) -> List[Dict[str, Any]]:
        tools = self._build_query_tools()
        if not self.read_only:
            tools.extend(
                [
                    {
                        "name": "wechat_get_customer_crm",
                        "annotations": {"readOnlyHint": False},
                        "_returns": "对象含 contact_name、username、stats、contracts、financials、commitments、meetings 和 raw_messages_count。",
                        "description": "获取重点商业客户的 360° 全景画像（含打款承诺、合同版本更迭、关键会议）",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "contact_name": {"type": "string", "description": "客户名称或备注"}
                            },
                            "required": ["contact_name"],
                        },
                    },
                    {
                        "name": "wechat_get_group_intel",
                        "annotations": {"readOnlyHint": False},
                        "_returns": "对象含 group_name、group_id、消息及降噪计数、opportunities、tech_trends、issues_bugs、shared_assets 和 action_items。",
                        "description": "对指定微信群进行智能降噪与商业情报提炼（商机线索、技术动态、踩坑答疑、待办）",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "group_name": {"type": "string", "description": "群聊名称，如：项目协作群"},
                                "limit": {"type": "integer", "default": 200, "description": "扫描消息条数"},
                            },
                            "required": ["group_name"],
                        },
                    },
                    {
                        "name": "wechat_sync_databases",
                        "annotations": {"readOnlyHint": False},
                        "_returns": "对象 {account, has_updates, synced[], skipped[], errors[], duration_ms, timestamp}。部分完成时 errors 项含 db 和结构化 error。",
                        "description": "触发微信本地数据库的毫秒级增量检测与解密同步",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "force": {"type": "boolean", "default": False, "description": "是否强制全量解密"}
                            },
                        },
                    },
                    {
                        "name": "wechat_get_word_cloud",
                        "annotations": {"readOnlyHint": True},
                        "_returns": "对象 {status, scope, word_cloud_mode, word_cloud_scope_note, word_cloud[]}，热词项含词及计数。",
                        "description": (
                            "只读统计微信高频热词云（默认仅统计真人群聊与真人私聊纯文本，自动排除公众号/服务号、"
                            "机器人/系统号、优惠券/红包广告及撤回/引用壳；可设 include_marketing=true 包含公众号与营销）。"
                        ),
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "year": {"type": "integer", "default": 0, "description": "年份（如 2026；0 表示全量历史）"},
                                "contact_name": {"type": "string", "default": "", "description": "指定联系人或群聊名称（留空则统计全库）"},
                                "include_marketing": {
                                    "type": "boolean",
                                    "default": False,
                                    "description": "是否包含公众号/服务号与营销消息（默认 false 只统计真实聊天）",
                                },
                                "limit": {"type": "integer", "default": 30, "description": "返回热词数量上限（最多 50）"},
                            },
                        },
                    },
                ]
            )

        for tool in tools:
            tool.pop("_returns")
            schema = tool["inputSchema"]
            if schema.get("additionalProperties") is not False:
                schema["properties"].setdefault("account", dict(_ACCOUNT_PARAMETER))
        return tools

    @staticmethod
    def _bounded_limit(value: Any, default: int, maximum: int) -> int:
        try:
            limit = int(value)
        except (TypeError, ValueError):
            limit = default
        return max(1, min(limit, maximum))

    @staticmethod
    def _bounded_offset(value: Any, maximum: int = 10_000) -> int:
        try:
            offset = int(value)
        except (TypeError, ValueError):
            offset = 0
        return max(0, min(offset, maximum))

    def _resolve_readonly_contact(self, contact_name: Any, parser: Optional[WeChatParser] = None):
        active_parser = parser or self.parser
        needle = str(contact_name or "").strip().casefold()
        if not needle:
            return None, None, _tool_error("INVALID_ARGUMENT")

        exact_matches = []
        partial_matches = []
        # A public/service account may have a message table and a SessionTable
        # row without a corresponding contact.db entry.  Build the resolver's
        # candidate set from every local metadata source so an all-record
        # read-only query cannot report a false "not found" for those sessions.
        candidate_usernames = set(active_parser._contacts)
        candidate_usernames.update(active_parser._msg_name2id.values())
        candidate_usernames.update(active_parser._biz_name2id.values())
        try:
            candidate_usernames.update(
                session["username"]
                for session in active_parser.list_sessions(limit=0, include_empty=True)
                if session.get("username")
            )
        except Exception:
            # Metadata resolution remains read-only and fail-closed; the
            # already-loaded contact/message maps are still safe candidates.
            pass
        if self.allowed_session_ids is not None:
            candidate_usernames.update(self.allowed_session_ids)

        for username in candidate_usernames:
            if self.allowed_session_ids is not None and username not in self.allowed_session_ids:
                continue
            display_name = active_parser.get_contact_display_name(username)
            display_key = display_name.casefold()
            username_key = username.casefold()
            if needle == display_key or needle == username_key:
                exact_matches.append((username, display_name))
            elif needle in display_key or needle in username_key:
                partial_matches.append((username, display_name))

        matches = exact_matches or partial_matches
        if not matches:
            return None, None, _tool_error("NOT_FOUND")
        if len(matches) > 1:
            return None, None, _tool_error("AMBIGUOUS_MATCH")
        return matches[0][0], matches[0][1], None

    def _resolve_contact_for_tool(self, contact_name: Any, parser: Optional[WeChatParser] = None):
        active_parser = parser or self.parser
        if self.read_only:
            return self._resolve_readonly_contact(contact_name, parser=active_parser)
        needle = str(contact_name or "").strip().lower()
        if not needle:
            return None, None, _tool_error("INVALID_ARGUMENT")
        for u in active_parser._contacts:
            dn = active_parser.get_contact_display_name(u)
            if needle in dn.lower() or needle in u.lower():
                return u, dn, None
        return self._resolve_readonly_contact(contact_name, parser=active_parser)

    def _verify_image_in_session(
        self, session_username: str, img_md5: str, parser: Optional[WeChatParser] = None
    ) -> bool:
        """Fail-closed check that an md5 belongs to an allowed session."""
        active_parser = parser or self.parser
        target = img_md5.lower().strip()
        offset = 0
        while offset < 2000:
            batch = active_parser.get_chat_images(session_username, limit=200, offset=offset)
            if not batch:
                return False
            for item in batch:
                if str(item.get("img_md5") or "").lower() == target:
                    return True
            if len(batch) < 200:
                return False
            offset += 200
        return False

    def handle_tool_call(self, tool_name: str, arguments: Dict[str, Any]) -> Any:
        if not isinstance(tool_name, str) or (arguments is not None and not isinstance(arguments, dict)):
            return _tool_error("INVALID_ARGUMENT")
        try:
            return self._call_tool(tool_name, arguments or {})
        except Exception as exc:
            _LOG.exception("MCP 工具执行失败")
            return _tool_error(_exception_code(exc))

    def _call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Any:
        if tool_name == "wechat_health":
            if self.allowed_session_ids is not None:
                return _tool_error("SCOPE_DENIED")
            requested = arguments.get("account", "")
            if not isinstance(requested, str) or arguments.keys() - {"account"}:
                return _tool_error("INVALID_ARGUMENT")
            snapshot = _collect_health() if _collect_health is not None else {}
            health = _mcp_health(snapshot)
            requested = requested.strip().casefold()
            if requested:
                active = snapshot.get("active_account")
                active = active if isinstance(active, dict) else {}
                health["requested_account"] = {
                    "matches_active": any(
                        isinstance(value, str) and value.strip().casefold() == requested
                        for value in (active.get("wxid"), active.get("nickname"))
                    ),
                }
            return health

        account_arg = str(arguments.get("account", "") or "").strip()
        if account_arg and self.allowed_session_ids is not None:
            return _tool_error("SCOPE_DENIED")
        try:
            rt = self._resolve_or_create_runtime(account_arg or None)
        except KeyError:
            return _tool_error("NOT_FOUND")

        active_parser = rt.parser

        if tool_name == "wechat_search_messages":
            q = str(arguments.get("query") or "").strip()
            if not q:
                return _tool_error("INVALID_ARGUMENT")
            limit = self._bounded_limit(arguments.get("limit"), 20, 100) if self.read_only else arguments.get("limit", 20)
            offset = self._bounded_offset(arguments.get("offset")) if self.read_only else 0
            res = active_parser.search_messages(
                q,
                limit=limit,
                allowed_session_usernames=self.allowed_session_ids,
                offset=offset,
            )
            if self.allowed_session_ids is not None:
                res = [
                    item
                    for item in res
                    if item.get("session_username") in self.allowed_session_ids
                ]
            if self.read_only:
                return {
                    "results": [
                        {
                            "contact": item["session_title"],
                            "time": item["create_time"],
                            "time_bj": self._format_beijing_time(item.get("timestamp")),
                            "local_id": item.get("local_id"),
                            "content": item["content"],
                        }
                        for item in res
                    ],
                    "total_matches": len(res),
                }
            return {"results": res, "total_matches": len(res)}

        elif tool_name == "wechat_get_chat_history":
            cname = arguments.get("contact_name", "")
            limit = self._bounded_limit(arguments.get("limit"), 30, 200) if self.read_only else arguments.get("limit", 30)
            offset = self._bounded_offset(arguments.get("offset")) if self.read_only else 0
            target_u, target_dn, resolution_error = self._resolve_contact_for_tool(cname, parser=active_parser)
            if resolution_error:
                return resolution_error
            msgs = active_parser.get_messages(target_u, limit=limit, offset=offset)
            recent = msgs[-limit:] if len(msgs) > limit else msgs
            formatted_messages = []
            for m in recent:
                entry: Dict[str, Any] = {
                    "time": m["create_time"],
                    "time_bj": self._format_beijing_time(m.get("timestamp")),
                    "sender": m["sender_name"],
                    "is_self": m["is_self"],
                    "type": m.get("type"),
                    "type_name": m.get("type_name"),
                    "server_id": m.get("server_id"),
                    "local_id": m.get("local_id"),
                    "content": m["content"],
                }
                if m.get("img_md5"):
                    entry["img_md5"] = m["img_md5"]
                formatted_messages.append(entry)
            result: Dict[str, Any] = {
                "contact": target_dn,
                "count": len(formatted_messages),
                "messages": formatted_messages,
            }
            if not self.read_only:
                result["username"] = target_u
            return result

        elif tool_name == "wechat_list_sessions":
            limit = self._bounded_limit(arguments.get("limit"), 50, 500) if self.read_only else arguments.get("limit", 15)
            offset = self._bounded_offset(arguments.get("offset")) if self.read_only else 0
            sessions = active_parser.list_sessions(
                limit=limit,
                allowed_usernames=self.allowed_session_ids,
                offset=offset,
            )
            if self.allowed_session_ids is not None:
                sessions = [
                    session
                    for session in sessions
                    if session.get("username") in self.allowed_session_ids
                ]
            if self.read_only:
                return [
                    {
                        "contact": session["display_name"],
                        "last_time": session["last_time"],
                        "last_time_bj": self._format_beijing_time(session.get("timestamp")),
                        "unread_count": session["unread_count"],
                        "summary": session["summary"],
                        "is_chatroom": session["is_chatroom"],
                    }
                    for session in sessions
                ]
            return sessions

        elif tool_name == "wechat_list_chat_images":
            cname = arguments.get("contact_name", "")
            limit = self._bounded_limit(arguments.get("limit"), 20, 100)
            offset = self._bounded_offset(arguments.get("offset"))
            target_u, target_dn, resolution_error = self._resolve_contact_for_tool(cname, parser=active_parser)
            if resolution_error:
                return resolution_error
            images = active_parser.get_chat_images(target_u, limit=limit, offset=offset)
            return {
                "contact": target_dn,
                "count": len(images),
                "images": [
                    {
                        "time": img["create_time"],
                        "time_bj": self._format_beijing_time(img.get("timestamp")),
                        "sender": img["sender_name"],
                        "is_self": img["is_self"],
                        "server_id": img["server_id"],
                        "local_id": img["local_id"],
                        "img_md5": img["img_md5"],
                    }
                    for img in images
                ],
            }

        elif tool_name == "wechat_get_image":
            md5 = str(arguments.get("md5", "") or "").lower().strip()
            if len(md5) != 32 or any(ch not in "0123456789abcdef" for ch in md5):
                return _tool_error("INVALID_ARGUMENT")
            cname = str(arguments.get("contact_name", "") or "").strip()
            max_dimension = self._bounded_limit(arguments.get("max_dimension"), 1568, 4096)

            session_username = ""
            contact_display = ""
            if self.allowed_session_ids is not None:
                if not cname:
                    return _tool_error("INVALID_ARGUMENT")
                target_u, target_dn, resolution_error = self._resolve_readonly_contact(cname, parser=active_parser)
                if resolution_error:
                    return resolution_error
                if not self._verify_image_in_session(target_u, md5, parser=active_parser):
                    return _tool_error("SCOPE_DENIED")
                session_username, contact_display = target_u, target_dn
            elif cname:
                target_u, target_dn, resolution_error = self._resolve_contact_for_tool(cname, parser=active_parser)
                if resolution_error:
                    return resolution_error
                session_username, contact_display = target_u, target_dn

            decoder = rt.get_media_decoder()
            info = decoder.decrypt_image_bytes(session_username, md5)
            if not info:
                info = self._fetch_workbench_image_fallback(session_username, md5, account_wxid=rt.wxid)
            if not info:
                return _tool_error("NOT_FOUND")

            final_bytes, final_mime, width, height, orig_w, orig_h = self._prepare_mcp_image(
                info["payload"],
                info["mime"],
                max_dimension=max_dimension,
            )
            result = {
                "status": "ok",
                "md5": md5,
                "contact": contact_display or None,
                "mime_type": final_mime,
                "width": width,
                "height": height,
                "original_width": orig_w or info.get("width", 0),
                "original_height": orig_h or info.get("height", 0),
                "quality": info.get("quality", ""),
                "variant": info.get("variant", ""),
                "source": info.get("source", ""),
                "bytes": len(final_bytes),
                "_mcp_image": {
                    "data": base64.b64encode(final_bytes).decode("ascii"),
                    "mimeType": final_mime,
                },
            }
            return result

        elif tool_name == "wechat_get_message_raw":
            cname = arguments.get("contact_name", "")
            server_id = str(arguments.get("server_id", "") or "").strip() or None
            local_id = arguments.get("local_id")
            if local_id is not None:
                try:
                    local_id = int(local_id)
                except (TypeError, ValueError):
                    return _tool_error("INVALID_ARGUMENT")
            if not server_id and local_id is None:
                return _tool_error("INVALID_ARGUMENT")
            target_u, target_dn, resolution_error = self._resolve_contact_for_tool(cname, parser=active_parser)
            if resolution_error:
                return resolution_error
            raw_info = active_parser.get_message_raw(target_u, server_id=server_id, local_id=local_id)
            if not raw_info:
                return _tool_error("NOT_FOUND")
            raw_info["contact"] = target_dn
            raw_info["time_bj"] = self._format_beijing_time(raw_info.get("timestamp"))
            return raw_info

        elif tool_name == "wechat_get_data_summary":
            if self.allowed_session_ids is not None:
                return _tool_error("SCOPE_DENIED")
            return active_parser.get_data_summary()

        elif tool_name == "wechat_list_moments":
            if self.allowed_session_ids is not None:
                return _tool_error("SCOPE_DENIED")
            limit = self._bounded_limit(arguments.get("limit"), 20, 100)
            offset = self._bounded_offset(arguments.get("offset"))
            query = str(arguments.get("query", "") or "").strip()
            cname = str(arguments.get("contact_name", "") or "").strip()
            only_with_media = bool(arguments.get("only_with_media", False))

            username = ""
            if cname:
                target_u, _target_dn, resolution_error = self._resolve_contact_for_tool(cname, parser=active_parser)
                if resolution_error:
                    return resolution_error
                username = target_u

            browser = rt.get_moments_browser()
            if only_with_media:
                # Filter on full matched set when only_with_media is requested.
                full_page = browser.get_moments_page(limit=100, offset=0, username=username, query=query)
                all_items = [m for m in full_page.get("moments", []) if m.get("media")]
                page_items = all_items[offset : offset + limit]
                total = len(all_items)
                has_more = offset + len(page_items) < total
            else:
                page = browser.get_moments_page(limit=limit, offset=offset, username=username, query=query)
                page_items = page.get("moments", [])
                total = page.get("total", 0)
                has_more = page.get("has_more", False)

            moments_out = []
            for item in page_items:
                media_summary = []
                for idx, med in enumerate(item.get("media", [])):
                    media_summary.append(
                        {
                            "index": idx,
                            "type": med.get("type", "image"),
                            "media_id": med.get("media_id", ""),
                            "md5": med.get("md5", ""),
                            "width": med.get("width", 0),
                            "height": med.get("height", 0),
                            "has_local_cache": bool(med.get("local_url")),
                            "has_remote_url": bool(med.get("url")),
                        }
                    )
                moments_out.append(
                    {
                        "post_id": item.get("id", ""),
                        "tid": item.get("tid", ""),
                        "author": item.get("author_name", ""),
                        "time": item.get("create_time", ""),
                        "time_bj": self._format_beijing_time(item.get("timestamp")),
                        "text": item.get("text", ""),
                        "location": item.get("location", ""),
                        "shared_title": item.get("shared_title", ""),
                        "shared_url": item.get("shared_url", ""),
                        "media_count": len(media_summary),
                        "media": media_summary,
                    }
                )
            return {
                "total": total,
                "offset": offset,
                "limit": limit,
                "has_more": has_more,
                "moments": moments_out,
            }

        elif tool_name == "wechat_get_moment_image":
            if self.allowed_session_ids is not None:
                return _tool_error("SCOPE_DENIED")
            post_id = str(arguments.get("post_id", "") or "").strip()
            if not post_id:
                return _tool_error("INVALID_ARGUMENT")
            media_id = str(arguments.get("media_id", "") or "").strip()
            try:
                media_index = max(0, int(arguments.get("media_index", 0) or 0))
            except (TypeError, ValueError):
                media_index = 0
            allow_remote = bool(arguments.get("allow_remote", True))
            max_dimension = self._bounded_limit(arguments.get("max_dimension"), 1568, 4096)

            browser = rt.get_moments_browser()
            moment = browser.get_moment_by_id(post_id)
            if not moment:
                return _tool_error("NOT_FOUND")

            media_list = moment.get("media", [])
            if not media_list:
                return _tool_error("NOT_FOUND")

            chosen = None
            if media_id:
                for med in media_list:
                    if str(med.get("media_id", "")).strip() == media_id:
                        chosen = med
                        break
                if chosen is None:
                    return _tool_error("NOT_FOUND")
            else:
                if media_index >= len(media_list):
                    return _tool_error("NOT_FOUND")
                chosen = media_list[media_index]

            decoded: Optional[bytes] = None
            mime = ""
            source = "local-cache"
            local_thumb_fallback: Optional[Dict[str, Any]] = None

            # 1. Try local SNS cache first, preferring `_2` full-size HD over `_1` feed thumbnail
            if hasattr(browser, "resolve_best_local_media"):
                local_info = browser.resolve_best_local_media(
                    moment.get("id", post_id),
                    chosen.get("media_id", ""),
                    post_type=moment.get("post_type", 1),
                    media_type=chosen.get("media_type", 2),
                    md5=chosen.get("md5", ""),
                    alternate_post_id=moment.get("tid", ""),
                    prefer_hd=True,
                    media_decoder=rt.get_media_decoder(),
                )
                if local_info is not None:
                    if local_info.get("is_hd") or not allow_remote or not chosen.get("url"):
                        decoded = local_info.get("payload")
                        mime = str(local_info.get("mime") or "")
                        source = "local-hd" if local_info.get("is_hd") else "local-thumb"
                    else:
                        local_thumb_fallback = local_info
            else:
                local_path = browser.resolve_cached_media_path(
                    moment.get("id", post_id),
                    chosen.get("media_id", ""),
                    post_type=moment.get("post_type", 1),
                    media_type=chosen.get("media_type", 2),
                    md5=chosen.get("md5", ""),
                    alternate_post_id=moment.get("tid", ""),
                )
                if local_path is not None:
                    try:
                        raw = local_path.read_bytes()
                    except OSError:
                        raw = b""
                    if raw:
                        from modules.media_decoder import is_valid_image

                        if is_valid_image(raw):
                            decoded = raw
                            mime = browser._image_mime(raw)
                        else:
                            dec = rt.get_media_decoder().decrypt_raw_dat(raw)
                            if dec and is_valid_image(dec[0]):
                                decoded = dec[0]
                                mime = browser._image_mime(decoded)

            # 2. Fallback to on-demand Tencent CDN fetch + WxIsaac64 decrypt
            if decoded is None and allow_remote and chosen.get("url"):
                remote = browser.fetch_remote_image(
                    chosen.get("url", ""),
                    token=chosen.get("token", ""),
                    key=chosen.get("key", ""),
                    keep_thumbnail=False,
                    write_cache=not self.read_only,
                )
                if remote:
                    decoded = remote.get("payload")
                    mime = str(remote.get("mime") or "")
                    source = str(remote.get("source") or "remote")

            if decoded is None and local_thumb_fallback is not None:
                decoded = local_thumb_fallback.get("payload")
                mime = str(local_thumb_fallback.get("mime") or "")
                source = "local-thumb-fallback"

            if decoded is None:
                return _tool_error("NOT_FOUND")

            final_bytes, final_mime, width, height, orig_w, orig_h = self._prepare_mcp_image(
                decoded,
                mime or browser._image_mime(decoded) or "image/jpeg",
                max_dimension=max_dimension,
            )
            return {
                "status": "ok",
                "post_id": moment.get("id", post_id),
                "author": moment.get("author_name", ""),
                "time_bj": self._format_beijing_time(moment.get("timestamp")),
                "media_id": chosen.get("media_id", ""),
                "media_type": chosen.get("type", "image"),
                "mime_type": final_mime,
                "width": width,
                "height": height,
                "original_width": orig_w,
                "original_height": orig_h,
                "source": source,
                "bytes": len(final_bytes),
                "_mcp_image": {
                    "data": base64.b64encode(final_bytes).decode("ascii"),
                    "mimeType": final_mime,
                },
            }

        elif tool_name == "wechat_list_favorites":
            if self.allowed_session_ids is not None:
                return _tool_error("SCOPE_DENIED")
            query = str(arguments.get("query", "") or "").strip()
            limit = self._bounded_limit(arguments.get("limit"), 20, 100)
            offset = self._bounded_offset(arguments.get("offset"))
            res = active_parser.list_favorites(query=query, limit=limit, offset=offset)
            for item in res.get("items", []):
                item["time_bj"] = self._format_beijing_time(item.get("timestamp"))
            return res

        elif self.read_only:
            return _tool_error("TOOL_NOT_AVAILABLE")

        elif tool_name == "wechat_get_customer_crm":
            cname = str(arguments.get("contact_name") or "").strip()
            if not cname:
                return _tool_error("INVALID_ARGUMENT")
            dossier = rt.crm_profiler.analyze_contact(cname) if rt.crm_profiler else None
            if not dossier:
                return _tool_error("NOT_FOUND")
            return dossier

        elif tool_name == "wechat_get_group_intel":
            gname = str(arguments.get("group_name") or "").strip()
            if not gname:
                return _tool_error("INVALID_ARGUMENT")
            limit = arguments.get("limit", 200)
            intel = rt.group_intel.analyze_group(gname, limit=limit) if rt.group_intel else None
            if not intel:
                return _tool_error("NOT_FOUND")
            return intel

        elif tool_name == "wechat_sync_databases":
            force = arguments.get("force", False)
            if not rt.sync_engine:
                return _tool_error("DATA_ROOT_NOT_FOUND")
            res = rt.sync_engine.sync(force=force)
            if res.get("has_updates") or force:
                active_parser._ensure_fresh_metadata()
            if res.get("errors"):
                _LOG.error("MCP 同步失败详情：%s", res["errors"])
                failure = _tool_error("GENERAL_RETRYABLE")
                if not res.get("has_updates"):
                    return failure
                res = {**res, "errors": [{"db": item["db"], **failure} for item in res["errors"]]}
            return res

        elif tool_name == "wechat_get_word_cloud":
            try:
                year = max(0, min(int(arguments.get("year") or 0), 2100))
            except (TypeError, ValueError):
                return _tool_error("INVALID_ARGUMENT")
            inc_mkt = bool(arguments.get("include_marketing", False))
            limit = self._bounded_limit(arguments.get("limit"), 30, 50)
            cname = str(arguments.get("contact_name") or "").strip()
            engine = rt.get_analytics_engine()
            if cname:
                target_u, target_dn, resolution_error = self._resolve_contact_for_tool(cname, parser=active_parser)
                if resolution_error:
                    return resolution_error
                if target_u.endswith("@chatroom"):
                    ga = engine.get_group_analytics(target_u, limit=5000, include_marketing=inc_mkt)
                    return {
                        "status": "ok",
                        "scope": target_dn,
                        "word_cloud_mode": ga.get("word_cloud_mode"),
                        "word_cloud_scope_note": ga.get("word_cloud_scope_note"),
                        "word_cloud": ga.get("word_cloud", [])[:limit],
                    }
                st = active_parser.get_chat_stats(target_u, limit=3000, include_marketing=inc_mkt)
                return {
                    "status": "ok",
                    "scope": target_dn,
                    "word_cloud_mode": st.get("word_cloud_mode"),
                    "word_cloud_scope_note": st.get("word_cloud_scope_note"),
                    "word_cloud": st.get("top_keywords", [])[:limit],
                }

            ov = engine.get_global_overview(year=year, include_marketing=inc_mkt)
            return {
                "status": "ok",
                "scope": f"{year} 年度" if year > 0 else "历史全量",
                "word_cloud_mode": ov.get("word_cloud_mode"),
                "word_cloud_scope_note": ov.get("word_cloud_scope_note"),
                "word_cloud": ov.get("word_cloud", [])[:limit],
            }

        return _tool_error("TOOL_NOT_AVAILABLE")

    @staticmethod
    def _format_mcp_content(tool_res: Any) -> List[Dict[str, Any]]:
        """Convert tool result into standard MCP content blocks (text + optional native image)."""
        if isinstance(tool_res, dict) and isinstance(tool_res.get("_mcp_image"), dict):
            img_block = tool_res["_mcp_image"]
            meta = {k: v for k, v in tool_res.items() if k != "_mcp_image"}
            blocks: List[Dict[str, Any]] = [
                {"type": "text", "text": json.dumps(meta, ensure_ascii=False, indent=2)}
            ]
            if img_block.get("data") and img_block.get("mimeType"):
                blocks.append(
                    {
                        "type": "image",
                        "data": img_block["data"],
                        "mimeType": img_block["mimeType"],
                    }
                )
            return blocks
        return [{"type": "text", "text": json.dumps(tool_res, ensure_ascii=False, indent=2)}]

    def run_stdio(self):
        """标准 JSON-RPC stdio 循环"""
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except Exception:
                continue
            if not isinstance(req, dict):
                continue

            req_id = req.get("id")
            method = req.get("method")
            params = req.get("params", {})

            if method == "tools/list":
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"tools": self.get_tools_manifest()},
                }
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()

            elif method == "tools/call":
                if not isinstance(params, dict):
                    params = {}
                tool_name = params.get("name")
                args = params.get("arguments", {})
                with contextlib.redirect_stdout(sys.stderr):
                    try:
                        tool_res = self.handle_tool_call(tool_name, args)
                        content = self._format_mcp_content(tool_res)
                    except Exception:
                        _LOG.exception("MCP 工具响应生成失败")
                        tool_res = _tool_error("GENERAL_RETRYABLE")
                        content = self._format_mcp_content(tool_res)
                result = {"content": content}
                if isinstance(tool_res, dict) and "error" in tool_res:
                    result["isError"] = True
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": result,
                }
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()

            elif method == "ping":
                # Hermes sends periodic MCP keepalive probes.  Returning the
                # standard empty result keeps the long-lived stdio channel
                # healthy instead of forcing a needless reconnect every few
                # minutes.
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {},
                }
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()

            elif method == "initialize":
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {
                            "name": "local-wechat-mcp-readonly" if self.read_only else "local-wechat-mcp",
                            "version": "2.0.0",
                        },
                    },
                }
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()


if __name__ == "__main__":
    cli_parser = argparse.ArgumentParser(description="微信本地数据 MCP 服务")
    cli_parser.add_argument(
        "--readonly",
        action="store_true",
        help="仅开放只读查询与看图工具；不触发同步或生成分析文件",
    )
    cli_args = cli_parser.parse_args()
    server = WeChatMCPServer(read_only=cli_args.readonly)
    server.run_stdio()
