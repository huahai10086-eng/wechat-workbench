#!/usr/bin/env python3
"""
微信本地数据工作台 Web 后端服务 (轻量原生标准库实现)
提供 RESTful API，驱动桌面 GUI 客户端，零外部框架依赖。
"""

import argparse
import csv
import errno
import http.cookies
import json
import logging
import mimetypes
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

def parse_startup_args():
    cli = argparse.ArgumentParser(description="微信数据工作台本地 Web 服务")
    cli.add_argument("port_pos", nargs="?", type=int, default=None, help="监听端口（兼容位置参数）")
    cli.add_argument("--port", type=int, default=None, help="监听端口（默认 28765，0 为自动分配）")
    cli.add_argument("--demo", action="store_true", help="使用内存/临时目录生成的虚构演示数据启动，不读取电脑微信")
    cli.add_argument("--data", type=Path, default=None, help="指定可读 SQLite 副本目录以只读方式浏览")
    parsed = cli.parse_args()

    if parsed.demo and parsed.data is not None:
        raise SystemExit("不能同时指定 --demo 与 --data")

    return parsed


# Set the isolated paths before any Workbench imports resolve their defaults.
if __name__ == "__main__":
    startup_args = parse_startup_args()
    if startup_args.demo or startup_args.data is not None:
        if startup_args.data is not None:
            startup_args.data = startup_args.data.expanduser().resolve()
        isolated_workspace = tempfile.TemporaryDirectory(prefix="wechat-workbench-local-")
        workspace_root = Path(isolated_workspace.name)
        os.environ.update({
            "WECHAT_KEY_OFFLINE_ONLY": "1",
            "WECHAT_SKIP_LEGACY_DEV_PROBE": "1",
            "WECHAT_REAL_USER_HOME": str(workspace_root / "home"),
            "WECHAT_WORKBENCH_DATA_DIR": str(workspace_root),
            "WECHAT_CONFIG_PATH": str(workspace_root / "config.json"),
            "WECHAT_DECRYPTED_DIR": str(startup_args.data or workspace_root / "decrypted"),
            "WECHAT_EXPORTS_DIR": str(workspace_root / "exports"),
            "WECHAT_WORKBENCH_STATE_DB": str(workspace_root / "exports" / "workbench_state.sqlite"),
            "WECHAT_KB_OUTPUT_DIR": str(workspace_root / "exports" / "knowledge_drafts"),
            "WECHAT_WORKBENCH_FDA_PROBE_PATH": str(workspace_root / "fda"),
        })


# 添加工程根目录及 lib 依赖库到 sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
LIB_DIR = PROJECT_ROOT / "lib"
if LIB_DIR.exists() and str(LIB_DIR) not in sys.path:
    sys.path.insert(0, str(LIB_DIR))

from decryptor import WeChatDecryptor
from exporter import WeChatExporter
from parser import WeChatParser
from modules.account_manager import (
    AccountManager,
    InMemoryKeychainBackend,
    KeychainBackend,
    resolve_default_config_path,
    resolve_default_decrypted_dir,
    resolve_default_exports_dir,
)
from modules.ai_service import AINotConfiguredError, AIService
from modules.analytics_engine import AnalyticsEngine
from modules.crm_profiler import CRMProfiler
from modules.data_paths import default_app_support_dir, read_env_state, workbench_port
from modules.data_root import heal_data_root
from modules.diagnostic_exporter import export_diagnostic_bundle
from modules.group_intel import GroupIntel
from modules.health import collect_health, health_runtime
from modules.health_service import FDA_ERROR_CODES, build_preflight_checks, DEVTOOLS_SETTINGS
from modules.key_manager import detect_logged_in_wechat_account, preflight_check, probe_fda_state, setup_key_and_sync
from modules.knowledge_extractor import KnowledgeExtractor
from modules.macos_bridge import (
    authenticate_touch_id,
    check_touch_id_available,
    send_macos_notification,
)
from modules.media_decoder import MediaDecoder, is_valid_image
from modules.moments_browser import MomentsBrowser
from modules.resource_manager import ResourceManager
from modules.shard_index import discover_shards_in_dir
from modules.sync_engine import SyncEngine
from modules.user_messages import (
    KNOWN_ERROR_CODES, PRIVACY_FDA_URL, SOFTWARE_UPDATE_URL, STORAGE_SETTINGS_URL,
    contract_actions, explain,
)
from modules.workbench_settings import WorkbenchStateStore
from modules.wordcloud_filter import BLACKLIST_CONFIG_PATH

CONFIG_PATH = resolve_default_config_path()
DEC_DIR = resolve_default_decrypted_dir()
EXPORTS_DIR = resolve_default_exports_dir()
STATIC_DIR = PROJECT_ROOT / "web" / "static"
DIST_DIR = PROJECT_ROOT / "web" / "dist"
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")
KB_EXPORTS_DIR = Path(
    os.environ.get("WECHAT_KB_OUTPUT_DIR") or str(EXPORTS_DIR / "knowledge_drafts")
)
MAX_REQUEST_BYTES = 512 * 1024
SUPPORTED_EXPORT_FORMATS = {"html", "md", "csv", "json", "txt", "xlsx"}
LOGGER = logging.getLogger(__name__)
WECHAT_APP = "/Applications/WeChat.app"
SETTINGS_URLS = {PRIVACY_FDA_URL, DEVTOOLS_SETTINGS, SOFTWARE_UPDATE_URL, STORAGE_SETTINGS_URL}
HTTP_ERROR_CODES = {
    400: "INVALID_ARGUMENT", 401: "AUTH_FAILED", 403: "SCOPE_DENIED", 404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED", 413: "REQUEST_TOO_LARGE", 415: "UNSUPPORTED_MEDIA_TYPE",
    423: "APP_LOCKED", 501: "METHOD_NOT_ALLOWED", 503: "SERVICE_UNAVAILABLE",
}


def _database_is_busy(exc: sqlite3.OperationalError) -> bool:
    # sqlite_errorcode is only available starting in Python 3.11.
    code = getattr(exc, "sqlite_errorcode", None)
    if code is not None:
        return code & 0xFF in (5, 6)  # SQLITE_BUSY / SQLITE_LOCKED
    return "database is locked" in str(exc).lower() or "database table is locked" in str(exc).lower()


def bounded_int(value, default: int, minimum: int, maximum: int) -> int:
    """Return a safe integer for untrusted query/body parameters."""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(parsed, maximum))


def safe_filename_component(value: object, fallback: str = "export") -> str:
    """Make a human-readable filename without allowing a path component."""
    text = str(value or "").strip()
    text = "".join(c for c in text if c not in "\\/:*?\"<>|\x00").strip(" .")
    return text[:100] or fallback


def resolve_allowed_file(root: Path, requested: str) -> Optional[Path]:
    """Resolve an URL suffix only when it stays inside the designated root."""
    if not requested or "\x00" in requested or "\\" in requested:
        return None
    relative = Path(requested)
    if relative.is_absolute() or any(part in ("", ".", "..") for part in relative.parts):
        return None
    root_resolved = root.resolve()
    try:
        target = (root_resolved / relative).resolve()
        target.relative_to(root_resolved)
    except (OSError, ValueError):
        return None
    return target if target.is_file() else None


def write_unique_markdown(directory: Path, title: object, content: str) -> Path:
    """Persist a user-confirmed draft without overwriting a previous note."""
    directory.mkdir(parents=True, exist_ok=True)
    stem = safe_filename_component(title, "未命名笔记")
    for number in range(10_000):
        suffix = "" if number == 0 else f" ({number})"
        target = directory / f"{stem}{suffix}.md"
        try:
            with target.open("x", encoding="utf-8") as handle:
                handle.write(content)
            return target
        except FileExistsError:
            continue
    raise RuntimeError("同名知识库草稿过多，未写入新文件")


def export_session_to_file(
    parser: WeChatParser,
    talker: str,
    fmt: str,
    limit: int,
    out_dir: Path,
    strategy: str = "overwrite",
    snapshot_lookup: Optional[Dict[str, str]] = None,
) -> Path:
    """Export one session into HTML / MD / CSV / JSON / TXT / XLSX safely."""
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        msgs = parser.get_messages(talker, limit=limit, snapshot_lookup=snapshot_lookup)
    except TypeError:
        msgs = parser.get_messages(talker, limit=limit)
    display_name = parser.get_contact_display_name(talker)
    safe_name = safe_filename_component(display_name, safe_filename_component(talker, "session"))

    out_file = out_dir / f"{safe_name}.{fmt}"
    if strategy == "keep_copy" and out_file.exists():
        ts_suffix = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_file = out_dir / f"{safe_name}_{ts_suffix}.{fmt}"

    if fmt == "html":
        WeChatExporter.export_html(safe_name, msgs, out_file)
    elif fmt == "csv":
        WeChatExporter.export_csv(msgs, out_file)
    elif fmt == "json":
        WeChatExporter.export_json(safe_name, msgs, out_file)
    elif fmt == "txt":
        WeChatExporter.export_txt(safe_name, msgs, out_file)
    elif fmt == "xlsx":
        WeChatExporter.export_xlsx(safe_name, msgs, out_file)
    else:
        WeChatExporter.export_markdown(safe_name, msgs, out_file)
    return out_file


# 全库统计（分析总览 / 年报）每次要扫完几十万条消息，耗时 1~3 秒，且是纯 Python CPU 计算（占 GIL）。
# 策略：按解密库签名缓存 + 同 key 单飞；库变化后先立即返回上一版结果，再在后台重算（最快 120 秒一次），
# 避免聊天活跃时每次同步都触发重算、把其他接口拖慢。
_ANALYTICS_CACHE: Dict[Any, Any] = {}
_ANALYTICS_CACHE_LOCK = threading.Lock()
_ANALYTICS_KEY_LOCKS: Dict[Any, threading.Lock] = {}
_ANALYTICS_REFRESHING: set = set()
_ANALYTICS_MIN_REFRESH_SEC = 120
_ANALYTICS_STATIC_DBS = ("contact.db", "session.db")


def _resolve_include_marketing(params: Dict[str, List[str]], pub_settings: Dict[str, Any]) -> bool:
    """Resolve word cloud scope from query param (?include_marketing=0|1) or saved settings."""
    if "include_marketing" in params and params["include_marketing"]:
        raw_flag = str(params["include_marketing"][0] or "").strip().lower()
        if raw_flag in ("1", "true", "yes", "on"):
            return True
        if raw_flag in ("0", "false", "no", "off"):
            return False
    return bool((pub_settings or {}).get("wordCloudIncludeMarketing", False))


def _analytics_signature(dec_dir: Optional[Path] = None) -> tuple:
    target_dec = Path(dec_dir) if dec_dir is not None else DEC_DIR
    shard_names = [
        *discover_shards_in_dir(target_dec, "message"),
        *discover_shards_in_dir(target_dec, "biz"),
        *_ANALYTICS_STATIC_DBS,
    ]
    sig = []
    for name in shard_names:
        try:
            st = (target_dec / name).stat()
            sig.append((name, st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append((name, 0, 0))
    try:
        bl_st = BLACKLIST_CONFIG_PATH.stat()
        sig.append(("wordcloud_blacklist.json", bl_st.st_mtime_ns, bl_st.st_size))
    except OSError:
        sig.append(("wordcloud_blacklist.json", 0, 0))
    return tuple(sig)


def _analytics_key_lock(key: Any) -> threading.Lock:
    with _ANALYTICS_CACHE_LOCK:
        lock = _ANALYTICS_KEY_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _ANALYTICS_KEY_LOCKS[key] = lock
        return lock


def _analytics_store(key: Any, signature: tuple, data: Any) -> None:
    with _ANALYTICS_CACHE_LOCK:
        if len(_ANALYTICS_CACHE) > 64 and key not in _ANALYTICS_CACHE:
            _ANALYTICS_CACHE.clear()
        _ANALYTICS_CACHE[key] = (signature, data, time.time())


def _evict_analytics_for_dir(dec_dir: Path) -> None:
    prefix = str(dec_dir)
    with _ANALYTICS_CACHE_LOCK:
        stale_keys = [
            k for k in _ANALYTICS_CACHE.keys()
            if isinstance(k, tuple) and k and str(k[0]) == prefix
        ]
        for k in stale_keys:
            _ANALYTICS_CACHE.pop(k, None)


def _has_decrypted_shards(sig: tuple) -> bool:
    return any(item[0].startswith("message_") and item[2] > 0 for item in sig)


def cached_analytics(key: Any, compute, dec_dir: Optional[Path] = None):
    eff_dec = Path(dec_dir) if dec_dir is not None else DEC_DIR
    scoped_key = (str(eff_dec), key)
    signature = _analytics_signature(eff_dec)
    hit = _ANALYTICS_CACHE.get(scoped_key)
    if hit is not None:
        cached_sig, data, computed_at = hit
        shard_set_changed = [s[0] for s in cached_sig] != [s[0] for s in signature]
        became_populated = (not _has_decrypted_shards(cached_sig)) and _has_decrypted_shards(signature)
        if not shard_set_changed and not became_populated:
            if cached_sig != signature and time.time() - computed_at >= _ANALYTICS_MIN_REFRESH_SEC:
                with _ANALYTICS_CACHE_LOCK:
                    start = scoped_key not in _ANALYTICS_REFRESHING
                    if start:
                        _ANALYTICS_REFRESHING.add(scoped_key)
                if start:
                    def _refresh():
                        try:
                            with _analytics_key_lock(scoped_key):
                                new_sig = _analytics_signature(eff_dec)
                                _analytics_store(scoped_key, new_sig, compute())
                        except Exception:
                            pass
                        finally:
                            with _ANALYTICS_CACHE_LOCK:
                                _ANALYTICS_REFRESHING.discard(scoped_key)

                    threading.Thread(target=_refresh, name="analytics-refresh", daemon=True).start()
            return data

    with _analytics_key_lock(scoped_key):
        hit = _ANALYTICS_CACHE.get(scoped_key)
        if hit is not None:
            cached_sig, data, _ = hit
            if [s[0] for s in cached_sig] == [s[0] for s in signature] and (
                _has_decrypted_shards(cached_sig) or not _has_decrypted_shards(signature)
            ):
                return data
        data = compute()
        _analytics_store(scoped_key, signature, data)
        return data


class _AccountServerContext:
    """单个微信账号在 Web 服务进程内的独立运行时上下文。"""

    def __init__(
        self,
        wxid: str,
        db_path: str,
        decrypted_dir: Path,
        exports_dir: Path,
        config_path: Path,
        state_db_path: Path,
        keychain_backend: Optional[KeychainBackend] = None,
    ) -> None:
        self.wxid = wxid
        self.db_path = db_path
        self.decrypted_dir = Path(decrypted_dir)
        self.exports_dir = Path(exports_dir)
        self.config_path = Path(config_path)
        self.keychain_backend = keychain_backend
        self.wxid_dir = self._resolve_wxid_dir()
        self.state_store = WorkbenchStateStore(state_db_path)
        self.sync_engine = self._build_sync_engine()
        self._build_engines()

    def _resolve_wxid_dir(self) -> Optional[Path]:
        if not self.db_path or not self.wxid:
            return None
        candidate = Path(self.db_path).expanduser() / self.wxid
        try:
            return candidate if candidate.is_dir() else None
        except OSError:
            return None

    def _build_sync_engine(self) -> Optional[SyncEngine]:
        if not self.config_path.exists() or not self.wxid:
            return None
        try:
            return SyncEngine(
                self.config_path,
                decrypted_dir=self.decrypted_dir,
                account=self.wxid,
                keychain_backend=self.keychain_backend,
            )
        except Exception:
            return None

    def _build_engines(self) -> None:
        self.wxid_dir = self._resolve_wxid_dir()
        self.parser = WeChatParser(self.decrypted_dir, self.wxid, read_only=True)
        self.media_decoder = MediaDecoder(
            self.decrypted_dir,
            self.exports_dir,
            self.config_path,
            account=self.wxid or None,
            keychain_backend=self.keychain_backend,
        )
        self.crm_profiler = CRMProfiler(self.decrypted_dir, self.exports_dir, parser=self.parser)
        self.group_intel = GroupIntel(self.decrypted_dir, self.exports_dir, parser=self.parser)
        self.knowledge = KnowledgeExtractor(self.decrypted_dir, self.exports_dir)
        self.moments_browser = MomentsBrowser(
            self.decrypted_dir,
            self.parser,
            self.wxid_dir,
            exports_dir=self.exports_dir,
        )
        self.analytics = AnalyticsEngine(self.decrypted_dir, self.parser)
        self.resource_manager = ResourceManager(
            self.decrypted_dir, self.exports_dir, self.parser, self.wxid_dir
        )

    def refresh(self) -> None:
        self.sync_engine = self._build_sync_engine()
        self._build_engines()


class WeChatAPIServer:
    def __init__(
        self,
        state_db_path: Optional[Path] = None,
        config_path: Optional[Path] = None,
        base_decrypted_dir: Optional[Path] = None,
        base_exports_dir: Optional[Path] = None,
        keychain_backend: Optional[KeychainBackend] = None,
    ):
        self.config_path = Path(config_path) if config_path is not None else Path(CONFIG_PATH)
        self.base_decrypted_dir = (
            Path(base_decrypted_dir) if base_decrypted_dir is not None
            else self.config_path.parent / "decrypted" if config_path is not None
            else Path(DEC_DIR)
        )
        self.base_exports_dir = (
            Path(base_exports_dir) if base_exports_dir is not None
            else self.config_path.parent / "exports" if config_path is not None
            else Path(EXPORTS_DIR)
        )
        # 只在默认根目录启动时自动尝试修复，显式路径由调用方决定。
        if (
            config_path is None
            and not self.config_path.exists()
            and os.environ.get("WECHAT_SKIP_LEGACY_DEV_PROBE", "").strip() != "1"
            and os.environ.get("WECHAT_CONFIG_PATH", "").strip() == ""
        ):
            healed = heal_data_root(code_root=PROJECT_ROOT, current_data_root=self.config_path.parent)
            if healed.get("healed"):
                healed_root = Path(healed["data_root"])
                self.config_path = healed_root / "config.json"
                if base_decrypted_dir is None:
                    self.base_decrypted_dir = healed_root / "decrypted"
                if base_exports_dir is None:
                    self.base_exports_dir = healed_root / "exports"
        if base_exports_dir is None and not self.config_path.parent.is_dir():
            self.base_exports_dir = default_app_support_dir() / "exports"
        self.keychain_backend = keychain_backend
        self._explicit_state_db_path = Path(state_db_path) if state_db_path is not None else None
        self._ctx_lock = threading.RLock()
        self._contexts: Dict[str, _AccountServerContext] = {}
        self._wizard_jobs_lock = threading.Lock()
        self._wizard_jobs: Dict[str, Dict[str, Any]] = {}
        self._repair_sync_thread: Optional[threading.Thread] = None
        self._sync_outcomes: Dict[str, Tuple[str, str]] = {}

        self.account_manager = AccountManager(
            config_path=self.config_path,
            base_decrypted_dir=self.base_decrypted_dir,
            base_exports_dir=self.base_exports_dir,
            keychain_backend=self.keychain_backend,
            read_only=False,
        )
        if self.config_path.exists():
            self.account_manager.ensure_migrated()

        root_state_db = Path(
            self._explicit_state_db_path
            or os.environ.get("WECHAT_WORKBENCH_STATE_DB", "")
            or (self.base_exports_dir / "workbench_state.sqlite")
        )
        # auth_store 统一承载应用锁与全局外观设置，保证切换账号不丢失解锁态与深浅色主题
        self.auth_store = WorkbenchStateStore(root_state_db)
        self.ai_service = AIService(PROJECT_ROOT)

        self._active_ctx: _AccountServerContext = self._get_or_create_context(None)
        self._sync_active_attributes(self._active_ctx)
        self._last_config_sig: Tuple[int, int, int, int, int] = self._stat_config_sig()
        self._prewarm_moments()
        self._prewarm_analytics()

        self._scheduler_started = False
        self._session_ts_baseline: Dict[Tuple[str, str], int] = {}
        self._last_sync_error_code: Optional[str] = None

    def _state_db_for_record(self, rec: Dict[str, Any]) -> Path:
        if bool(rec.get("isLegacyRoot", False)):
            if self._explicit_state_db_path is not None:
                return self._explicit_state_db_path
            env_db = os.environ.get("WECHAT_WORKBENCH_STATE_DB", "").strip()
            if env_db:
                return Path(env_db)
            return Path(rec.get("exportsDir") or self.base_exports_dir) / "workbench_state.sqlite"
        exp_dir = Path(rec.get("exportsDir") or self.base_exports_dir)
        return exp_dir / "workbench_state.sqlite"

    def _get_or_create_context(self, account_query: Optional[str]) -> _AccountServerContext:
        rec = self.account_manager.resolve_account_record(account_query)
        wxid = str(rec.get("wxid") or "").strip()
        dec_dir = Path(rec.get("decryptedDir") or self.base_decrypted_dir)
        exp_dir = Path(rec.get("exportsDir") or self.base_exports_dir)
        db_path = str(rec.get("dbPath") or "").strip()
        cache_key = wxid or "__unconfigured__"

        with self._ctx_lock, AccountManager.get_account_lock(cache_key):
            ctx = self._contexts.get(cache_key)
            if ctx is None or ctx.decrypted_dir != dec_dir:
                state_db = self._state_db_for_record(rec)
                ctx = _AccountServerContext(
                    wxid=wxid,
                    db_path=db_path,
                    decrypted_dir=dec_dir,
                    exports_dir=exp_dir,
                    config_path=self.config_path,
                    state_db_path=state_db,
                    keychain_backend=self.keychain_backend,
                )
                # 新账号首次建状态库时继承全局外观与 AI 开关配置（不含密码盐哈希）
                if state_db != self.auth_store.db_path:
                    try:
                        pub_global = self.auth_store.get_public_settings()
                        ctx.state_store.update_settings(
                            {
                                "themeMode": pub_global.get("themeMode", "light"),
                                "accentColor": pub_global.get("accentColor", "#07c160"),
                                "aiEnabled": pub_global.get("aiEnabled", False),
                                "aiBaseUrl": pub_global.get("aiBaseUrl", ""),
                                "aiModel": pub_global.get("aiModel", ""),
                            }
                        )
                    except Exception:
                        pass
                self._contexts[cache_key] = ctx
            return ctx

    def _sync_active_attributes(self, ctx: _AccountServerContext) -> None:
        self._active_ctx = ctx
        self.my_wxid = ctx.wxid
        self.decrypted_dir = ctx.decrypted_dir
        self.exports_dir = ctx.exports_dir
        self.sync_engine = ctx.sync_engine
        self.parser = ctx.parser
        self.media_decoder = ctx.media_decoder
        self.crm_profiler = ctx.crm_profiler
        self.group_intel = ctx.group_intel
        self.knowledge = ctx.knowledge
        self.moments_browser = ctx.moments_browser
        self.state_store = ctx.state_store
        self.analytics = ctx.analytics
        self.resource_manager = ctx.resource_manager
        self.config = {"myWxid": ctx.wxid, "dbPath": ctx.db_path}

    def get_context_for_account(self, account_query: Optional[str] = None) -> _AccountServerContext:
        if not account_query:
            return self._active_ctx
        return self._get_or_create_context(account_query)

    def _resolve_wxid_dir(self) -> Optional[Path]:
        return self._active_ctx.wxid_dir

    def refresh_parser(self):
        with self._ctx_lock, AccountManager.get_account_lock(self.my_wxid or "__unconfigured__"):
            self._active_ctx.refresh()
            self._sync_active_attributes(self._active_ctx)
        self._prewarm_moments()
        self._prewarm_analytics()

    def _stat_config_sig(self) -> Tuple[int, int, int, int, int]:
        try:
            lst = self.config_path.lstat()
            st = self.config_path.stat()
            return (
                int(st.st_mtime_ns),
                int(st.st_size),
                int(st.st_ino),
                int(lst.st_mtime_ns),
                int(lst.st_ino),
            )
        except OSError:
            return (-1, -1, -1, -1, -1)

    def resolve_current_context(self) -> _AccountServerContext:
        """统一解析并返回当前活跃账号上下文（所有接口唯一真源）：
        若磁盘 config.json 的 currentAccount 或目录发生外部变更，立即切换并刷新解析器元数据。
        """
        sig = self._stat_config_sig()
        if sig == self._last_config_sig:
            return self._active_ctx
        with self._ctx_lock:
            sig = self._stat_config_sig()
            if sig == self._last_config_sig:
                return self._active_ctx
            self._last_config_sig = sig
            try:
                disk_rec = self.account_manager.resolve_account_record(None)
                disk_wxid = str(disk_rec.get("wxid") or "").strip()
                disk_dec = Path(disk_rec.get("decryptedDir") or self.base_decrypted_dir)
            except Exception:
                return self._active_ctx
            cur_ctx = self._active_ctx
            needs_rebind = (
                disk_wxid != self.my_wxid
                or cur_ctx.decrypted_dir != disk_dec
                or (bool(disk_wxid) and cur_ctx.sync_engine is None)
            )
            if needs_rebind:
                self._contexts.pop("__unconfigured__", None)
                if disk_wxid and cur_ctx.wxid == disk_wxid and cur_ctx.sync_engine is None:
                    self._contexts.pop(disk_wxid, None)
                ctx = self._get_or_create_context(disk_wxid or None)
                ctx.parser._ensure_fresh_metadata()
                self._sync_active_attributes(ctx)
            return self._active_ctx

    def ensure_active_account_synced_with_disk(self) -> _AccountServerContext:
        return self.resolve_current_context()

    def switch_active_account(self, account_query: str) -> Dict[str, Any]:
        with self._ctx_lock:
            switched_pub = self.account_manager.switch_account(account_query, manual=True)
            target_wxid = switched_pub["wxid"]
            self._last_config_sig = self._stat_config_sig()
            ctx = self._get_or_create_context(target_wxid)
            ctx.parser._ensure_fresh_metadata()
            self._sync_active_attributes(ctx)
        self._prewarm_moments()
        self._prewarm_analytics()
        return switched_pub

    def try_auto_follow_logged_in_account(self, logged_in_wxid: Optional[str] = None) -> Dict[str, Any]:
        """仅跟随已配置且尚未手动固定的账号。"""
        manager = self.account_manager
        if not self.config_path.is_file():
            return {"followed": False, "reason": "not_configured"}
        if manager.is_account_user_selected():
            return {"followed": False, "reason": "user_explicitly_selected"}
        eff_wxid = str(logged_in_wxid or "").strip()
        if not eff_wxid:
            live = detect_logged_in_wechat_account()
            eff_wxid = str(live.get("wxid") or "").strip() if live.get("logged_in") else ""
        with self._ctx_lock:
            if manager is not self.account_manager:
                return {"followed": False}
            res = manager.follow_logged_in_account_if_unselected(eff_wxid)
            if res.get("followed"):
                target_wxid = str(res.get("current_account") or "").strip()
                self._last_config_sig = self._stat_config_sig()
                ctx = self._get_or_create_context(target_wxid or None)
                ctx.parser._ensure_fresh_metadata()
                self._sync_active_attributes(ctx)
        return res

    def heal_and_rebind_data_root(self, extra_candidates: Optional[List[Path]] = None) -> Dict[str, Any]:
        """F10 一键修复数据路径并热重载服务上下文。"""
        res = heal_data_root(
            code_root=PROJECT_ROOT,
            current_data_root=self.config_path.parent,
            extra_candidates=extra_candidates,
        )
        if res.get("healed"):
            new_root = Path(res["data_root"])
            with self._ctx_lock:
                self.config_path = new_root / "config.json"
                self.base_decrypted_dir = new_root / "decrypted"
                self.base_exports_dir = new_root / "exports"
                self.account_manager = AccountManager(
                    config_path=self.config_path,
                    base_decrypted_dir=self.base_decrypted_dir,
                    base_exports_dir=self.base_exports_dir,
                    keychain_backend=self.keychain_backend,
                    read_only=False,
                )
                if self.config_path.exists():
                    self.account_manager.ensure_migrated()
                if self._explicit_state_db_path is None and not os.environ.get("WECHAT_WORKBENCH_STATE_DB"):
                    self.auth_store = WorkbenchStateStore(self.base_exports_dir / "workbench_state.sqlite")
                self._contexts.clear()
                self._sync_outcomes.clear()
                self._last_config_sig = self._stat_config_sig()
                ctx = self._get_or_create_context(None)
                self._sync_active_attributes(ctx)
        return res

    def repair_data_root(self) -> dict:
        with self._ctx_lock:
            if self._repair_sync_thread and self._repair_sync_thread.is_alive():
                return {"ok": True, "data_root": str(self.config_path.parent), "sync_started": True}
            result = self.heal_and_rebind_data_root()
            if not result["healed"]:
                return {"ok": False, "data_root": result["data_root"], "sync_started": False}
            ctx = self._active_ctx
            if ctx.sync_engine is None:
                return {"ok": True, "data_root": result["data_root"], "sync_started": False}

            def sync_repaired_root():
                try:
                    self.sync_context(ctx, force=False)
                except Exception:
                    LOGGER.exception("修复数据目录后同步未完成")

            self._repair_sync_thread = threading.Thread(target=sync_repaired_root, daemon=True, name="repair-sync")
            self._repair_sync_thread.start()
            return {"ok": True, "data_root": result["data_root"], "sync_started": True}

    def sync_context(self, ctx: _AccountServerContext, *, force: bool) -> dict:
        code = ""
        updated_at = ""
        try:
            if not ctx.config_path.is_file() or not (ctx.sync_engine.db_root.is_dir()):
                raise FileNotFoundError(ctx.config_path)
            result = ctx.sync_engine.sync(force=force)
            if result.get("errors"):
                code = "SYNC_FAILED"
                LOGGER.warning("同步未完成: %r", result["errors"])
            else:
                updated_at = result.get("timestamp", "")
            if force or result.get("has_updates"):
                with self._ctx_lock:
                    if ctx is self._active_ctx:
                        self.refresh_parser()
            return result
        except FileNotFoundError:
            code = "DATA_ROOT_NOT_FOUND"
            raise
        except PermissionError:
            code = FDA_ERROR_CODES.get(probe_fda_state(), "FDA_DENIED")
            raise
        except sqlite3.OperationalError as exc:
            code = "DB_LOCKED" if _database_is_busy(exc) else "SYNC_FAILED"
            raise
        except Exception:
            code = "SYNC_FAILED"
            raise
        finally:
            with self._ctx_lock:
                if ctx.config_path == self.config_path:
                    previous_time = self._sync_outcomes.get(ctx.wxid, ("", ""))[1]
                    self._sync_outcomes[ctx.wxid] = (code, updated_at or previous_time)

    def reload_after_key_setup(self, wxid: str) -> Dict[str, Any]:
        clean_wxid = str(wxid or "").strip()
        if clean_wxid:
            try:
                self.account_manager.refresh_account_metadata_after_sync(clean_wxid)
            except Exception:
                pass
        with self._ctx_lock:
            self._contexts.pop(clean_wxid, None)
            self._contexts.pop("__unconfigured__", None)
            self._last_config_sig = self._stat_config_sig()
            cur_wxid = str(self.account_manager.resolve_account_record(None).get("wxid") or "").strip()
            ctx = self._get_or_create_context(cur_wxid or clean_wxid or None)
            self._sync_active_attributes(ctx)
        self._prewarm_moments()
        self._prewarm_analytics()
        return self.account_manager.get_account_public(clean_wxid or None)

    def delete_account_and_reload(
        self, wxid: str, confirm_wxid: str, confirmed: bool = False
    ) -> Dict[str, Any]:
        clean_wxid = str(wxid or "").strip()
        with self._ctx_lock:
            old_ctx = self._contexts.pop(clean_wxid, None)
            if old_ctx is not None:
                _evict_analytics_for_dir(old_ctx.decrypted_dir)
            del_res = self.account_manager.delete_account(
                clean_wxid, confirm_wxid=confirm_wxid, confirmed=confirmed
            )
            next_wxid = str(del_res.get("current_account") or "").strip()
            self._contexts.pop("__unconfigured__", None)
            next_ctx = self._get_or_create_context(next_wxid or None)
            self._sync_active_attributes(next_ctx)
        if next_wxid:
            self._prewarm_moments()
            self._prewarm_analytics()
        return del_res

    def build_status_payload(self, ctx: Optional[_AccountServerContext] = None) -> Dict[str, Any]:
        state_snap = self.account_manager.load_state(persist_migration=not self.account_manager.read_only)
        accounts_bundle = self.account_manager.list_accounts_public(_preloaded_state=state_snap)
        bundle_cur = str(accounts_bundle.get("current_account") or "").strip()
        active_ctx = ctx or self.resolve_current_context()
        if bundle_cur != active_ctx.wxid and (bundle_cur or active_ctx.wxid):
            with self._ctx_lock:
                self._last_config_sig = self._stat_config_sig()
                active_ctx = self._get_or_create_context(bundle_cur or None)
                active_ctx.parser._ensure_fresh_metadata()
                self._sync_active_attributes(active_ctx)

        if active_ctx.sync_engine is None and active_ctx.wxid and self.config_path.exists():
            active_ctx.sync_engine = active_ctx._build_sync_engine()
            if active_ctx is self._active_ctx:
                self.sync_engine = active_ctx.sync_engine

        items = active_ctx.sync_engine.check_status() if active_ctx.sync_engine else []
        needs_sync = any(it.get("needs_sync") for it in items)
        src_permission_denied = any(bool(it.get("src_permission_denied")) for it in items)
        src_any_readable = any(bool(it.get("src_readable")) for it in items)
        pub_global = self.auth_store.get_public_settings()
        acct_store = active_ctx.state_store
        pub_acct = acct_store.get_public_settings() if acct_store else pub_global
        inbox_info = acct_store.list_insights(limit=1) if acct_store else {"unread_count": 0}

        active_pub = next(
            (a for a in accounts_bundle.get("accounts", []) if a.get("wxid") == active_ctx.wxid),
            None,
        ) or next(
            (a for a in accounts_bundle.get("accounts", []) if a.get("is_current")),
            None,
        )

        if hasattr(active_ctx.parser, "_ensure_fresh_metadata"):
            try:
                active_ctx.parser._ensure_fresh_metadata()
            except Exception:
                pass

        display_me = ""
        avatar_me = ""
        if hasattr(active_ctx.parser, "_contacts"):
            c_me = active_ctx.parser._contacts.get(getattr(active_ctx.parser, "my_wxid", active_ctx.wxid), {})
            display_me = c_me.get("nick_name") or ""
            avatar_me = c_me.get("avatar_url") or ""
        if not display_me and active_pub:
            display_me = active_pub.get("nickname") or active_pub.get("display_name") or ""
        if not avatar_me and active_pub:
            avatar_me = active_pub.get("avatar_url") or ""

        cur_wxid = active_ctx.wxid
        last_sync_val = (active_pub or {}).get("last_sync_at", "")
        sig_parts = [cur_wxid, str(last_sync_val)]
        for core_db in ("session.db", "message_0.db", "contact.db"):
            try:
                dst_st = (active_ctx.decrypted_dir / core_db).stat()
                sig_parts.append(f"{core_db}:{dst_st.st_mtime_ns}:{dst_st.st_size}")
            except OSError:
                sig_parts.append(f"{core_db}:0:0")
        data_signature = "|".join(sig_parts)

        resolved_cfg = self.config_path.resolve(strict=False)
        return {
            "status": "ok",
            "server_pid": os.getpid(),
            "code_root": str(PROJECT_ROOT.resolve(strict=False)),
            "data_root": str(resolved_cfg.parent),
            "config_path": str(resolved_cfg),
            "data_signature": data_signature,
            "account": cur_wxid,
            "account_wxid": cur_wxid,
            "account_name": display_me,
            "account_avatar": avatar_me,
            "account_label": (active_pub or {}).get("label", ""),
            "account_alias": (active_pub or {}).get("alias", ""),
            "last_sync_at": (active_pub or {}).get("last_sync_at", ""),
            "key_saved": bool((active_pub or {}).get("key_saved", False)),
            "key_storage": (active_pub or {}).get("key_storage", "missing"),
            "key_warning": (active_pub or {}).get("key_warning", ""),
            "current_account": cur_wxid,
            "accounts": accounts_bundle.get("accounts", []),
            "keychain_available": accounts_bundle.get("keychain_available", True),
            "needs_sync": needs_sync,
            "src_any_readable": src_any_readable,
            "src_permission_denied": src_permission_denied,
            "tracked_databases": items,
            "ai_enabled": bool(pub_acct.get("aiEnabled", False)),
            "unread_insights": inbox_info.get("unread_count", 0),
            "theme_mode": pub_global.get("themeMode", "light"),
            "accent_color": pub_global.get("accentColor", "#07c160"),
        }

    def _prewarm_analytics(self):
        """后台线程预热跨分片全局分析缓存，切到分析页时秒开。"""
        state_store = getattr(self, "state_store", None)
        analytics = self.analytics
        dec_dir = self.decrypted_dir

        def _run():
            try:
                pub = state_store.get_public_settings() if state_store else {}
                excluded_users = pub.get("analyticsExcludedUsers", [])
                exclude_words = pub.get("wordCloudExcludeWords", [])
                inc_mkt = bool(pub.get("wordCloudIncludeMarketing", False))
                cached_analytics(
                    (
                        "overview",
                        0,
                        inc_mkt,
                        json.dumps([excluded_users, exclude_words], sort_keys=True, ensure_ascii=False),
                    ),
                    lambda: analytics.get_global_overview(
                        excluded_users=excluded_users,
                        exclude_words=exclude_words,
                        year=0,
                        include_marketing=inc_mkt,
                    ),
                    dec_dir=dec_dir,
                )
            except Exception:
                pass

        threading.Thread(target=_run, name="analytics-prewarm", daemon=True).start()

    def _prewarm_moments(self):
        """后台线程预热朋友圈列表缓存（sns.db 未变化时命中缓存立即返回），用户切到朋友圈时秒开。"""
        browser = self.moments_browser

        def _run():
            try:
                browser.get_moments_page(limit=1)
            except Exception:
                pass

        threading.Thread(target=_run, name="moments-prewarm", daemon=True).start()

    # ------------------------------------------------------------------
    # Background Scheduler (Notifications, Snapshots, AI Group Summary, Auto-Export)
    # ------------------------------------------------------------------
    def start_background_scheduler(self):
        if self._scheduler_started:
            return
        self._scheduler_started = True
        t = threading.Thread(target=self._scheduler_loop, name="workbench-scheduler", daemon=True)
        t.start()

    def _scheduler_loop(self):
        # Prime baseline so historic sessions never trigger desktop notification storms
        try:
            cur_wx = self.my_wxid
            for s in self.parser.list_sessions(limit=200, collapse_biz=False):
                self._session_ts_baseline[(cur_wx, s["username"])] = int(s.get("timestamp") or 0)
        except Exception:
            pass

        while True:
            time.sleep(15.0)
            try:
                self._scheduler_tick()
            except Exception as exc:
                print(f"[!] 后台调度轮询异常: {exc}", file=sys.stderr)

    def _scheduler_tick(self):
        if not os.environ.get("WECHAT_KEY_OFFLINE_ONLY"):
            self.try_auto_follow_logged_in_account()
        ctx = self.resolve_current_context()
        if ctx.sync_engine is None and ctx.wxid and self.config_path.exists():
            ctx.sync_engine = ctx._build_sync_engine()
            self.sync_engine = ctx.sync_engine
        # 0. 后台静默增量同步（含加密库 WAL 已提交帧合并），保证无需人工点同步也能跟进最新会话与朋友圈
        if self.sync_engine is not None:
            try:
                self.sync_context(ctx, force=False)
            except Exception:
                LOGGER.exception("后台同步未完成")

        settings = self.state_store.get_public_settings()
        now = int(time.time())
        cur_wx = self.my_wxid

        # 1. New message detection -> Anti-Recall Snapshot & macOS Notification
        sessions = self.parser.list_sessions(limit=80, collapse_biz=False)
        notif_enabled = bool(settings.get("notificationEnabled"))
        notif_filter = set(settings.get("notificationFilterList") or [])
        notif_imp_only = bool(settings.get("notificationImportantOnly"))
        anti_recall = bool(settings.get("antiRecallEnabled", True))

        for s in sessions:
            u = s["username"]
            ts = int(s.get("timestamp") or 0)
            b_key = (cur_wx, u)
            old_ts = self._session_ts_baseline.get(b_key, ts)
            self._session_ts_baseline[b_key] = ts
            if ts <= old_ts:
                continue

            if anti_recall and not u.startswith("gh_"):
                try:
                    recent = self.parser.get_messages(u, limit=20)
                    self.state_store.save_message_snapshots(u, recent)
                except Exception:
                    pass

            if notif_enabled:
                if notif_filter and u not in notif_filter:
                    continue
                summary = s.get("summary", "")
                if notif_imp_only and not any(
                    kw in summary for kw in ("@", "＠", "合同", "报价", "款", "急", "确认", "待办")
                ):
                    continue
                send_macos_notification(
                    title=f"微信新消息 · {s['display_name']}",
                    subtitle="微信数据工作台",
                    message=summary or "收到一条新消息",
                )

        # 2. Scheduled AI Group Summaries
        if settings.get("aiEnabled") and settings.get("aiGroupSummaryEnabled"):
            interval_h = max(1, int(settings.get("aiGroupSummaryIntervalHours", 12)))
            last_run = int(self.state_store.get_runtime_kv("last_group_summary_ts", 0) or 0)
            groups = settings.get("aiGroupSummaryFilterList") or []
            if groups and (now - last_run >= interval_h * 3600):
                self.state_store.set_runtime_kv("last_group_summary_ts", now)
                for g_user in groups[:10]:
                    try:
                        self.ai_service.summarize_group(
                            self.parser, self.state_store, settings, g_user, hours=interval_h
                        )
                    except Exception:
                        continue

        # 3. Scheduled AI Silence Insights
        if settings.get("aiEnabled") and settings.get("aiInsightEnabled"):
            interval_h = max(1, int(settings.get("aiInsightScanIntervalHours", 24)))
            last_scan = int(self.state_store.get_runtime_kv("last_insight_scan_ts", 0) or 0)
            if now - last_scan >= interval_h * 3600:
                self.state_store.set_runtime_kv("last_insight_scan_ts", now)
                try:
                    self.ai_service.scan_silent_contacts(
                        self.parser, self.state_store, settings, generate_ai=True, max_ai_count=2
                    )
                except Exception:
                    pass

        # 4. Scheduled Export Automation Tasks
        tasks = list(settings.get("exportAutomationTasks") or [])
        updated_tasks = False
        for task in tasks:
            if not task.get("enabled"):
                continue
            interval_h = max(1, int(task.get("intervalHours", 24)))
            last_epoch = int(task.get("lastRunEpoch") or 0)
            if now - last_epoch >= interval_h * 3600:
                self.run_export_task(task)
                updated_tasks = True
        if updated_tasks:
            self.state_store.update_settings({"exportAutomationTasks": tasks})

    def run_export_task(self, task: Dict[str, Any]) -> Dict[str, Any]:
        fmt = str(task.get("format", "html")).lower()
        if fmt not in SUPPORTED_EXPORT_FORMATS:
            fmt = "html"
        talkers = list(task.get("talkers") or [])
        limit = bounded_int(task.get("limit", 1000), 1000, 0, 50_000)
        strategy = str(task.get("strategy", "overwrite"))
        auto_dir = (getattr(self, "exports_dir", None) or EXPORTS_DIR) / "auto_exports"
        exported_files = []
        for tk in talkers[:30]:
            snaps = self.state_store.get_session_snapshots(tk)
            out = export_session_to_file(
                self.parser, tk, fmt, limit=limit, out_dir=auto_dir, strategy=strategy, snapshot_lookup=snaps
            )
            exported_files.append(out.name)
        now = int(time.time())
        task["lastRunEpoch"] = now
        task["lastRunAt"] = datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S")
        task["lastResult"] = f"成功导出 {len(exported_files)} 个文件"
        task["lastFiles"] = exported_files
        return task

    def build_health_payload(self, server_port: Optional[int] = None) -> Dict[str, Any]:
        with self._ctx_lock:
            wxid = self.account_manager.resolve_account_record().get("wxid", "")
            code, updated_at = self._sync_outcomes.get(wxid, ("", ""))
            runtime = dict(
                config_path=self.config_path, base_decrypted_dir=self.base_decrypted_dir,
                base_exports_dir=self.base_exports_dir, service_port=server_port, service_running=True,
                last_sync_error=code, sync_updated_at=updated_at, keychain_backend=self.keychain_backend,
            )
        token = health_runtime.set(runtime)
        try:
            return collect_health()
        finally:
            health_runtime.reset(token)

    def build_preflight_payload(self) -> Dict[str, Any]:
        pf = preflight_check(config_path=self.config_path, keychain_backend=self.keychain_backend)
        acct_bundle = self.account_manager.list_accounts_public()
        by_wxid = {a["wxid"]: a for a in acct_bundle.get("accounts", [])}
        enriched_discovered = []
        for item in pf.get("accounts", []):
            wxid = str(item.get("myWxid") or "")
            existing = by_wxid.get(wxid)
            key_saved = bool(item.get("key_saved")) or (bool(existing.get("key_saved")) if existing else False)
            enriched_discovered.append(
                {
                    **item,
                    "already_added": bool(item.get("already_added")) or (existing is not None),
                    "key_saved": key_saved,
                    "key_valid": bool(item.get("key_valid", key_saved)),
                    "key_storage": str(item.get("key_storage") or (existing.get("key_storage") if existing else "missing")),
                    "nickname": str((existing.get("nickname") if existing else "") or item.get("nickname") or ""),
                    "alias": str((existing.get("alias") if existing else "") or item.get("alias") or ""),
                    "avatar_url": str((existing.get("avatar_url") if existing else "") or item.get("avatar_url") or ""),
                    "display_name": (existing.get("display_name", "") if existing else "") or item.get("display_name", ""),
                }
            )
        pf["accounts"] = enriched_discovered
        pf["configured_accounts"] = acct_bundle.get("accounts", [])
        pf["current_account"] = acct_bundle.get("current_account", "")
        pf["keychain_available"] = acct_bundle.get("keychain_available", True)
        signing = read_env_state().get("signing")
        pf["checks"] = build_preflight_checks(pf, signing if isinstance(signing, dict) else {})
        return pf

    def start_or_run_key_setup(
        self,
        mode: str,
        target_wxid: str = "",
        manual_key_hex: str = "",
        timeout_sec: int = 300,
    ) -> Dict[str, Any]:
        clean_mode = str(mode or "wxkey").strip().lower()
        if clean_mode not in ("manual", "cache", "wxkey", "wxkey_41", "wxkey_42", "auto"):
            raise ValueError(f"Web 向导不支持模式: {clean_mode}")

        # manual / cache 模式数秒内即可完成校验与同步，同步执行并立即切换激活账号
        if clean_mode in ("manual", "cache"):
            res = setup_key_and_sync(
                mode=clean_mode,
                config_path=self.config_path,
                decrypted_dir=self.base_decrypted_dir,
                target_wxid=target_wxid,
                manual_key_hex=manual_key_hex,
                run_sync=True,
                lldb_timeout=timeout_sec,
                keychain_backend=self.keychain_backend,
            )
            acct_pub = self.reload_after_key_setup(res.get("account", target_wxid))
            try:
                init_sessions = self.parser.list_sessions(limit=200, collapse_biz=True)
            except Exception:
                init_sessions = []
            return {
                "status": "ok",
                "phase": "done",
                "account_info": acct_pub,
                "result": res,
                "workbench_status": self.build_status_payload(),
                "initial_sessions": init_sessions,
            }

        # wxkey / auto 等交互式向导模式走后台作业 + 状态文件轮询
        job_id = uuid.uuid4().hex[:12]
        self.base_exports_dir.mkdir(parents=True, exist_ok=True)
        status_file = self.base_exports_dir / f".web_key_wizard_{job_id}.json"
        with self._wizard_jobs_lock:
            self._wizard_jobs[job_id] = {
                "job_id": job_id,
                "mode": clean_mode,
                "target_wxid": target_wxid,
                "status_file": status_file,
                "finished": False,
                "reloaded": False,
                "result": None,
                "error": "",
                "created_at": time.time(),
            }

        def _worker():
            try:
                res = setup_key_and_sync(
                    mode=clean_mode,
                    config_path=self.config_path,
                    decrypted_dir=self.base_decrypted_dir,
                    target_wxid=target_wxid,
                    run_sync=True,
                    lldb_timeout=timeout_sec,
                    status_file=status_file,
                    keychain_backend=self.keychain_backend,
                )
                self.reload_after_key_setup(res.get("account", target_wxid))
                with self._wizard_jobs_lock:
                    if job_id in self._wizard_jobs:
                        self._wizard_jobs[job_id]["finished"] = True
                        self._wizard_jobs[job_id]["reloaded"] = True
                        self._wizard_jobs[job_id]["result"] = res
            except Exception as exc:
                LOGGER.exception("连接微信的后台任务未完成")
                with self._wizard_jobs_lock:
                    if job_id in self._wizard_jobs:
                        self._wizard_jobs[job_id]["finished"] = True
                        self._wizard_jobs[job_id]["error"] = str(exc)

        threading.Thread(target=_worker, name=f"key-wizard-{job_id}", daemon=True).start()
        return {
            "status": "accepted",
            "job_id": job_id,
            "phase": "preparing",
            "message": "正在准备连接电脑微信，请按页面提示操作…",
        }

    def get_key_setup_job_status(self, job_id: str) -> Dict[str, Any]:
        with self._wizard_jobs_lock:
            job = dict(self._wizard_jobs.get(job_id) or {})
        if not job:
            raise KeyError("未找到对应的取钥匙任务")

        status_file: Path = job["status_file"]
        file_ev: Dict[str, Any] = {}
        if status_file.is_file():
            try:
                file_ev = json.loads(status_file.read_text(encoding="utf-8"))
            except Exception:
                file_ev = {}

        if job.get("finished"):
            try:
                status_file.unlink(missing_ok=True)
            except OSError:
                pass
            if job.get("error"):
                message = explain(file_ev.get("error_code") or "SHADOW_ATTACH_FAILED")["title"]
                return {
                    "status": "error",
                    "job_id": job_id,
                    "phase": file_ev.get("phase") or "error",
                    "error": message,
                    "message": message,
                }
            try:
                init_sessions = self.parser.list_sessions(limit=200, collapse_biz=True)
            except Exception:
                init_sessions = []
            return {
                "status": "ok",
                "job_id": job_id,
                "phase": "done",
                "message": "已成功连接微信并同步完聊天记录！",
                "result": job.get("result"),
                "workbench_status": self.build_status_payload(),
                "initial_sessions": init_sessions,
            }

        message = file_ev.get("message") or "正在连接电脑微信…"
        if any(token in message.lower() for token in ("traceback", "errno", "eperm", "eacces", "enoent")):
            LOGGER.warning("连接微信的进度日志: %r", message)
            message = explain(file_ev.get("error_code") or "SHADOW_ATTACH_FAILED")["title"]
        return {
            "status": "running",
            "job_id": job_id,
            "phase": file_ev.get("phase") or "preparing",
            "message": message,
            "timeout_seconds": file_ev.get("timeout_seconds"),
            "deadline_epoch": file_ev.get("deadline_epoch"),
            "waiting_started_epoch": file_ev.get("waiting_started_epoch"),
            "wxkey_profile": file_ev.get("wxkey_profile"),
            "needs_manual_enter_click": file_ev.get("needs_manual_enter_click"),
            "shadow_pid": file_ev.get("shadow_pid"),
            "shadow_app_path": file_ev.get("shadow_app_path"),
        }


API_INSTANCE: Optional[WeChatAPIServer] = None


class WeChatRequestHandler(BaseHTTPRequestHandler):
    """Serve only the workbench UI and its explicit API routes."""

    def _send_json(
        self,
        data: dict,
        status_code: int = 200,
        extra_headers: Optional[Dict[str, str]] = None,
    ):
        if status_code >= 400 and self._is_api_request():
            raw = data.get("error")
            if raw:
                LOGGER.warning("本地接口返回 %s: %r", status_code, raw)
            code = data.get("code", HTTP_ERROR_CODES.get(status_code, "GENERAL_RETRYABLE"))
            message = explain(code if code in KNOWN_ERROR_CODES else "GENERAL_RETRYABLE", data.get("error_context"))
            error = {
                "code": message["code"], "title": message["title"],
                "actions": contract_actions(message["actions"]),
            }
            if message["detail"]:
                error["detail"] = message["detail"]
            data = {"error": error}
            if status_code == HTTPStatus.LOCKED:
                data["locked"] = True
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for hk, hv in (extra_headers or {}).items():
            self.send_header(str(hk), str(hv))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_ai_failure(self, exc: BaseException) -> None:
        """AI 接口调用失败：没配密钥给明确指引（AI_NOT_CONFIGURED），其余照旧按 502 走通用文案。"""
        if isinstance(exc, AINotConfiguredError):
            LOGGER.info("AI 接口未配置: %s", exc)
            self._send_json({"code": "AI_NOT_CONFIGURED"}, HTTPStatus.PRECONDITION_FAILED)
            return
        self._send_json({"error": str(exc)}, 502)

    def _is_api_request(self):
        return bool(getattr(self, "path", "") and self._request_parts()[0].startswith("/api/"))

    def send_error(self, code, message=None, explain=None):
        if self._is_api_request():
            self._send_json({}, code)
        else:
            super().send_error(code, message, explain)

    def _serve_request(self, handler):
        try:
            handler()
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            if not self._is_api_request():
                raise
            LOGGER.exception("本地接口处理失败")
            self._send_json({}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def _send_file(
        self,
        target: Path,
        default_mime: str = "application/octet-stream",
        extra_headers: Optional[dict[str, str]] = None,
    ):
        try:
            file_size = target.stat().st_size
        except OSError:
            self._send_json({"error": "File not found"}, HTTPStatus.NOT_FOUND)
            return

        mime, _ = mimetypes.guess_type(str(target))
        content_type = mime or default_mime

        # Support HTTP Range for smooth video/audio seeking
        range_header = self.headers.get("Range", "")
        if range_header.startswith("bytes=") and file_size > 0:
            try:
                spec = range_header[len("bytes="):].split(",")[0].strip()
                start_s, end_s = spec.split("-", 1)
                start = int(start_s) if start_s else 0
                end = int(end_s) if end_s else file_size - 1
                start = max(0, min(start, file_size - 1))
                end = max(start, min(end, file_size - 1))
                length = end - start + 1
                with target.open("rb") as fh:
                    fh.seek(start)
                    chunk = fh.read(length)
                self.send_response(HTTPStatus.PARTIAL_CONTENT)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(chunk)))
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                for hk, hv in (extra_headers or {}).items():
                    self.send_header(str(hk), str(hv))
                self.end_headers()
                self.wfile.write(chunk)
                return
            except Exception:
                pass

        try:
            content = target.read_bytes()
        except OSError:
            self._send_json({"error": "File not found"}, HTTPStatus.NOT_FOUND)
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for header_name, header_value in (extra_headers or {}).items():
            self.send_header(str(header_name), str(header_value))
        self.end_headers()
        self.wfile.write(content)

    def _send_bytes(
        self,
        content: bytes,
        mime: str,
        extra_headers: Optional[dict[str, str]] = None,
    ):
        body = bytes(content or b"")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for header_name, header_value in (extra_headers or {}).items():
            self.send_header(str(header_name), str(header_value))
        self.end_headers()
        self.wfile.write(body)

    def _request_parts(self):
        try:
            decoded_path = self.path.encode("iso-8859-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            decoded_path = self.path
        parsed = urllib.parse.urlparse(decoded_path)
        return urllib.parse.unquote(parsed.path), urllib.parse.parse_qs(parsed.query)

    def _is_same_origin_post(self) -> bool:
        origin = self.headers.get("Origin", "")
        expected = f"http://127.0.0.1:{self.server.server_port}"
        return origin == expected

    def _extract_auth_token(self) -> str:
        header_tok = self.headers.get("X-Workbench-Token", "").strip()
        if header_tok:
            return header_tok
        raw_cookie = self.headers.get("Cookie", "")
        if raw_cookie:
            try:
                jar = http.cookies.SimpleCookie()
                jar.load(raw_cookie)
                if "workbench_token" in jar:
                    return jar["workbench_token"].value
            except Exception:
                pass
        return ""

    def _check_unlocked(self, api: Any) -> bool:
        state_store = getattr(api, "auth_store", None) or getattr(api, "state_store", None)
        if state_store is None:
            return True
        return state_store.is_request_unlocked(self._extract_auth_token())

    def do_OPTIONS(self):
        self._send_json({"error": "Cross-origin requests are not supported"}, HTTPStatus.METHOD_NOT_ALLOWED)

    def do_HEAD(self):
        self._send_json({"error": "HEAD is not supported"}, HTTPStatus.METHOD_NOT_ALLOWED)

    def do_GET(self):
        self._serve_request(self._get)

    def _get(self):
        path, params = self._request_parts()

        # 1. 首页（优先托管 Vite 构建产物 web/dist，未构建时回退 web/static）
        if path in ("/", "/index.html"):
            dist_index = DIST_DIR / "index.html"
            if dist_index.is_file():
                self._send_file(dist_index, "text/html; charset=utf-8")
                return
            index_file = STATIC_DIR / "index.html"
            if index_file.exists():
                self._send_file(index_file, "text/html; charset=utf-8")
                return

        # 2. Vite 构建产物静态资源路由 /assets/... 与 /favicon.svg
        if path == "/favicon.svg":
            fav = resolve_allowed_file(DIST_DIR, "favicon.svg")
            if fav:
                self._send_file(fav, "image/svg+xml")
                return
            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            return

        if path.startswith("/assets/"):
            rel = path[len("/assets/"):]
            target = resolve_allowed_file(DIST_DIR / "assets", rel)
            if target:
                self._send_file(target)
                return
            self._send_json({"error": "Asset file not found"}, HTTPStatus.NOT_FOUND)
            return

        # 3. 兼容旧版静态资源路由 /static/...
        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            target = resolve_allowed_file(STATIC_DIR, rel)
            if target:
                self._send_file(target)
                return
            self._send_json({"error": "Static file not found"}, HTTPStatus.NOT_FOUND)
            return

        # 3. 导出的多媒体路由 /media/...
        if path.startswith("/media/"):
            if API_INSTANCE is not None and not self._check_unlocked(API_INSTANCE):
                self._send_json({"error": "Workbench is locked", "locked": True}, 423)
                return
            rel = path[len("/media/"):]
            exp_root = getattr(API_INSTANCE, "exports_dir", None) or EXPORTS_DIR
            target = resolve_allowed_file(exp_root / "media", rel)
            if target:
                self._send_file(target, "audio/wav")
                return
            self._send_json({"error": "Media file not found"}, HTTPStatus.NOT_FOUND)
            return

        if not path.startswith("/api/"):
            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            return

        if API_INSTANCE is None:
            self._send_json({"error": "Workbench service is not initialized"}, HTTPStatus.SERVICE_UNAVAILABLE)
            return

        api = API_INSTANCE
        if path == "/api/health":
            if not self._check_unlocked(api):
                self._send_json({}, HTTPStatus.LOCKED)
            elif hasattr(api, "build_health_payload"):
                self._send_json(api.build_health_payload(server_port=self.server.server_port))
            else:
                self._send_json(collect_health())
            return

        ctx = api.resolve_current_context() if hasattr(api, "resolve_current_context") else api
        state_store = getattr(ctx, "state_store", getattr(api, "state_store", None))
        auth_store = getattr(api, "auth_store", None) or state_store
        api_dec_dir = getattr(ctx, "decrypted_dir", getattr(api, "decrypted_dir", None)) or DEC_DIR
        api_exp_dir = getattr(ctx, "exports_dir", getattr(api, "exports_dir", None)) or EXPORTS_DIR
        req_parser = getattr(ctx, "parser", getattr(api, "parser", None))
        req_media_decoder = getattr(ctx, "media_decoder", getattr(api, "media_decoder", None))
        req_analytics = getattr(ctx, "analytics", getattr(api, "analytics", None))
        req_resource_mgr = getattr(ctx, "resource_manager", getattr(api, "resource_manager", None))
        req_moments = getattr(ctx, "moments_browser", getattr(api, "moments_browser", None))
        req_crm = getattr(ctx, "crm_profiler", getattr(api, "crm_profiler", None))
        req_intel = getattr(ctx, "group_intel", getattr(api, "group_intel", None))
        req_knowledge = getattr(ctx, "knowledge", getattr(api, "knowledge", None))

        # Auth status is always accessible so lock screen can render
        if path == "/api/auth/status":
            pub = auth_store.get_public_settings() if auth_store else {}
            unlocked = self._check_unlocked(api)
            self._send_json({
                "status": "ok",
                "auth_enabled": bool(pub.get("authEnabled") and pub.get("hasPassword")),
                "use_touch_id": bool(pub.get("authUseTouchId")),
                "has_password": bool(pub.get("hasPassword")),
                "locked": not unlocked,
                "touch_id": check_touch_id_available(),
                "theme_mode": pub.get("themeMode", "light"),
                "accent_color": pub.get("accentColor", "#07c160"),
            })
            return

        # Enforce App Lock on all other API endpoints
        if not self._check_unlocked(api):
            self._send_json({"error": "工作台已锁定，请先验证密码或 Touch ID", "locked": True}, 423)
            return

        if path == "/api/status":
            if hasattr(api, "build_status_payload"):
                try:
                    self._send_json(api.build_status_payload(ctx=ctx if isinstance(ctx, _AccountServerContext) else None))
                except TypeError:
                    self._send_json(api.build_status_payload())
                return
            items = api.sync_engine.check_status() if api.sync_engine else []
            needs_sync = any(it.get("needs_sync") for it in items)
            pub = state_store.get_public_settings() if state_store else {}
            inbox_info = state_store.list_insights(limit=1) if state_store else {"unread_count": 0}
            display_me = ""
            if hasattr(api.parser, "_contacts"):
                c_me = api.parser._contacts.get(getattr(api.parser, "my_wxid", ""), {})
                display_me = c_me.get("nick_name") or ""
            self._send_json({
                "status": "ok",
                "account": getattr(api.parser, "my_wxid", api.my_wxid),
                "account_name": display_me,
                "needs_sync": needs_sync,
                "tracked_databases": items,
                "ai_enabled": bool(pub.get("aiEnabled", False)),
                "unread_insights": inbox_info.get("unread_count", 0),
                "theme_mode": pub.get("themeMode", "light"),
                "accent_color": pub.get("accentColor", "#07c160"),
            })
            return

        if path == "/api/accounts":
            if hasattr(api, "account_manager"):
                self._send_json({"status": "ok", **api.account_manager.list_accounts_public()})
            else:
                self._send_json({"status": "ok", "current_account": getattr(api, "my_wxid", ""), "accounts": [], "count": 0})
            return

        if path in ("/api/preflight", "/api/accounts/preflight"):
            if hasattr(api, "build_preflight_payload"):
                self._send_json(api.build_preflight_payload())
            else:
                self._send_json({"error": "Account manager is not available"}, 501)
            return

        if path == "/api/accounts/key_setup/status":
            job_id = params.get("job_id", [""])[0].strip()[:64]
            if not job_id or not hasattr(api, "get_key_setup_job_status"):
                self._send_json({"error": "Missing job_id"}, 400)
                return
            try:
                self._send_json(api.get_key_setup_job_status(job_id))
            except KeyError as exc:
                self._send_json({"error": str(exc.args[0] if exc.args else exc)}, 404)
            return

        if path == "/api/sessions":
            limit = bounded_int(params.get("limit", [100])[0], 100, 1, 500)
            offset = bounded_int(params.get("offset", [0])[0], 0, 0, 1_000_000)
            kw = params.get("search", [""])[0].strip()[:200]
            filter_type = params.get("type", ["all"])[0]
            biz_folder = params.get("biz_folder", [""])[0].strip() or None
            collapse_flag = params.get("collapse_biz", ["1"])[0] != "0"

            try:
                if biz_folder in ("subscription", "service"):
                    sessions = req_parser.list_sessions(limit=0, collapse_biz=True, biz_folder=biz_folder)
                elif kw or filter_type in ("single", "group", "gh"):
                    # When searching or filtering by explicit type, inspect uncollapsed sessions if needed
                    use_collapse = collapse_flag and not kw and filter_type == "all"
                    sessions = req_parser.list_sessions(
                        limit=0,
                        collapse_biz=use_collapse,
                        include_empty=bool(kw),
                    )
                else:
                    sessions = req_parser.list_sessions(limit=0, collapse_biz=collapse_flag)
            except TypeError:
                sessions = req_parser.list_sessions(limit=0)

            if kw:
                kw_l = kw.lower()
                sessions = [
                    s
                    for s in sessions
                    if kw_l in s["display_name"].lower()
                    or kw_l in s["username"].lower()
                    or kw_l in s["summary"].lower()
                ]

            if not biz_folder:
                if filter_type == "single":
                    sessions = [
                        s
                        for s in sessions
                        if not s["is_chatroom"]
                        and not s.get("is_biz_folder")
                        and not s.get("biz_type")
                        and not s["username"].startswith("gh_")
                    ]
                elif filter_type == "group":
                    sessions = [s for s in sessions if s["is_chatroom"]]
                elif filter_type == "gh":
                    sessions = [
                        s for s in sessions if s.get("biz_type") in ("subscription", "service") or s["username"].startswith("gh_")
                    ]

            self._send_json({
                "status": "ok",
                "biz_folder": biz_folder or "",
                "total": len(sessions),
                "offset": offset,
                "limit": limit,
                "has_more": offset + min(limit, max(0, len(sessions) - offset)) < len(sessions),
                "sessions": sessions[offset : offset + limit],
            })
            return

        if path == "/api/messages":
            talker = params.get("talker", [""])[0].strip()[:512]
            limit = bounded_int(params.get("limit", [500])[0], 500, 1, 500)
            offset = bounded_int(params.get("offset", [0])[0], 0, 0, 1_000_000)
            date_str = params.get("date", [""])[0].strip() or None

            if not talker:
                self._send_json({"error": "Missing talker parameter"}, 400)
                return

            total_count = req_parser.get_message_count(talker)
            pub_settings = state_store.get_public_settings() if state_store else {}
            anti_recall_on = bool(pub_settings.get("antiRecallEnabled", True))
            snaps = state_store.get_session_snapshots(talker) if (state_store and anti_recall_on) else None

            try:
                msgs = req_parser.get_messages(
                    talker, limit=limit, offset=offset, date_str=date_str, snapshot_lookup=snaps
                )
            except TypeError:
                msgs = req_parser.get_messages(talker, limit=limit, offset=offset, date_str=date_str)

            if state_store and anti_recall_on and offset == 0 and not talker.startswith("gh_"):
                state_store.save_message_snapshots(talker, msgs[-40:])

            for m in msgs:
                if m.get("type") == 34:
                    svr_id = int(m.get("svr_id") or m.get("server_id") or 0)
                    wav_file = api_exp_dir / "media" / f"voice_{svr_id}.wav"
                    if wav_file.exists():
                        m["wav_url"] = f"/media/voice_{svr_id}.wav"

            rm = req_resource_mgr
            if rm is not None and hasattr(rm, "enrich_messages"):
                try:
                    rm.enrich_messages(msgs)
                except Exception:
                    pass

            self._send_json({
                "status": "ok",
                "talker": talker,
                "display_name": req_parser.get_contact_display_name(talker),
                "member_count": getattr(req_parser, "_chatroom_member_count", {}).get(talker, 0),
                "biz_type": req_parser.get_biz_category(talker) if hasattr(req_parser, "get_biz_category") else "",
                "total_count": total_count,
                "count": len(msgs),
                "offset": offset,
                "limit": limit,
                "messages": msgs,
            })
            return

        if path == "/api/messages/calendar":
            talker = params.get("talker", [""])[0].strip()[:512]
            if not talker:
                self._send_json({"error": "Missing talker parameter"}, 400)
                return
            if hasattr(req_parser, "get_message_calendar"):
                cal = req_parser.get_message_calendar(talker)
            else:
                cal = {"dates": {}, "first_date": "", "last_date": "", "total_days": 0, "total_messages": 0}
            self._send_json({"status": "ok", "talker": talker, **cal})
            return

        if path == "/api/messages/search":
            query = params.get("query", [""])[0].strip()[:200]
            talker = params.get("talker", [""])[0].strip()[:512]
            limit = bounded_int(params.get("limit", [60])[0], 60, 1, 200)
            offset = bounded_int(params.get("offset", [0])[0], 0, 0, 1_000_000)
            if not query:
                self._send_json({"status": "ok", "query": "", "talker": talker, "count": 0, "items": []})
                return
            fast_flag = params.get("fast", ["0"])[0] == "1"
            if talker:
                allowed = {talker}
            elif fast_flag and not getattr(req_parser, "_index_fresh_shards", None):
                # 仅在尚未建立 .msg_index.sqlite 的纯直扫场景下对快速面板限流，已建索引时毫秒级搜全库全部分片
                allowed = {
                    s["username"]
                    for s in req_parser.list_sessions(limit=60, collapse_biz=False)
                    if s.get("username")
                }
            else:
                allowed = None
            items = req_parser.search_messages(
                keyword=query, limit=limit, allowed_session_usernames=allowed, offset=offset
            )
            self._send_json({
                "status": "ok",
                "query": query,
                "talker": talker,
                "count": len(items),
                "items": items,
            })
            return

        if path == "/api/contacts":
            category = params.get("category", ["all"])[0].strip()
            query = params.get("query", [""])[0].strip()[:200]
            limit = bounded_int(params.get("limit", [300])[0], 300, 1, 1000)
            offset = bounded_int(params.get("offset", [0])[0], 0, 0, 1_000_000)
            data = req_parser.list_contacts(category=category, query=query, limit=limit, offset=offset)
            self._send_json({"status": "ok", **data})
            return

        if path == "/api/settings":
            pub = state_store.get_public_settings()
            self._send_json({
                "status": "ok",
                "settings": pub,
                "voice_models": ResourceManager.get_voice_model_status(),
                "touch_id": check_touch_id_available(),
                "api_service": {
                    "http_origin": f"http://127.0.0.1:{self.server.server_port}",
                    "readonly_mcp": str(PROJECT_ROOT / "modules" / "mcp_readonly_server.py"),
                    "db_mode": "SQLite mode=ro + PRAGMA query_only=ON (严格只读)",
                },
            })
            return

        if path == "/api/insights":
            source_type = params.get("source_type", ["all"])[0].strip()
            query = params.get("query", [""])[0].strip()[:200]
            talker = params.get("talker", [""])[0].strip()[:512]
            limit = bounded_int(params.get("limit", [100])[0], 100, 1, 500)
            data = state_store.list_insights(
                source_type=source_type, query=query, session_username=talker, limit=limit
            )
            self._send_json({"status": "ok", **data})
            return

        if path == "/api/ai/silent_contacts":
            pub = state_store.get_public_settings()
            days = bounded_int(
                params.get("days", [pub.get("aiInsightSilenceDays", 14)])[0], 14, 1, 3650
            )
            res = api.ai_service.scan_silent_contacts(
                api.parser, state_store, pub, silence_days=days, generate_ai=False
            )
            self._send_json({"status": "ok", **res})
            return

        if path == "/api/agent/threads":
            tid = bounded_int(params.get("thread_id", [0])[0], 0, 0, 1_000_000_000)
            threads = state_store.list_agent_threads()
            messages = state_store.get_agent_thread_messages(tid) if tid > 0 else []
            self._send_json({"status": "ok", "threads": threads, "messages": messages, "thread_id": tid})
            return

        if path == "/api/analytics/overview":
            pub = state_store.get_public_settings()
            year = bounded_int(params.get("year", [0])[0], 0, 0, 2100)
            excluded_users = pub.get("analyticsExcludedUsers", [])
            exclude_words = pub.get("wordCloudExcludeWords", [])
            inc_mkt = _resolve_include_marketing(params, pub)
            data = cached_analytics(
                (
                    "overview",
                    year,
                    inc_mkt,
                    json.dumps([excluded_users, exclude_words], sort_keys=True, ensure_ascii=False),
                ),
                lambda: api.analytics.get_global_overview(
                    excluded_users=excluded_users,
                    exclude_words=exclude_words,
                    year=year,
                    include_marketing=inc_mkt,
                ),
                dec_dir=api_dec_dir,
            )
            self._send_json(data)
            return

        if path == "/api/analytics/group":
            talker = params.get("talker", [""])[0].strip()[:512]
            limit = bounded_int(params.get("limit", [5000])[0], 5000, 50, 20_000)
            if not talker:
                self._send_json({"error": "Missing talker parameter"}, 400)
                return
            pub = state_store.get_public_settings()
            inc_mkt = _resolve_include_marketing(params, pub)
            data = api.analytics.get_group_analytics(
                talker,
                limit=limit,
                exclude_words=pub.get("wordCloudExcludeWords", []),
                include_marketing=inc_mkt,
            )
            self._send_json(data)
            return

        if path == "/api/annual_report":
            pub = state_store.get_public_settings()
            year = bounded_int(params.get("year", [0])[0], 0, 0, 2100)
            exclude_words = pub.get("wordCloudExcludeWords", [])
            inc_mkt = _resolve_include_marketing(params, pub)
            data = cached_analytics(
                ("annual", year, inc_mkt, json.dumps(exclude_words, sort_keys=True, ensure_ascii=False)),
                lambda: api.analytics.get_annual_report(
                    year=year,
                    exclude_words=exclude_words,
                    include_marketing=inc_mkt,
                ),
                dec_dir=api_dec_dir,
            )
            self._send_json(data)
            return

        if path == "/api/dual_report":
            talker = params.get("talker", [""])[0].strip()[:512]
            year = bounded_int(params.get("year", [0])[0], 0, 0, 2100)
            if not talker:
                self._send_json({"error": "Missing talker parameter"}, 400)
                return
            pub = state_store.get_public_settings()
            inc_mkt = _resolve_include_marketing(params, pub)
            data = api.analytics.get_dual_report(
                talker=talker,
                year=year,
                exclude_words=pub.get("wordCloudExcludeWords", []),
                include_marketing=inc_mkt,
            )
            self._send_json(data)
            return

        if path == "/api/footprint":
            days = bounded_int(params.get("days", [7])[0], 7, 1, 365)
            start_date = params.get("start_date", [""])[0].strip()[:20]
            end_date = params.get("end_date", [""])[0].strip()[:20]
            query = params.get("query", [""])[0].strip()[:200]
            data = api.analytics.get_my_footprint(
                days=days, start_date=start_date, end_date=end_date, query=query
            )
            self._send_json(data)
            return

        if path == "/api/relationship_timeline":
            talker = params.get("talker", [""])[0].strip()[:512]
            if not talker:
                self._send_json({"error": "Missing talker parameter"}, 400)
                return
            data = api.analytics.get_relationship_timeline(talker)
            self._send_json(data)
            return

        if path == "/api/recalled_messages":
            talker = params.get("talker", [""])[0].strip()[:512]
            limit = bounded_int(params.get("limit", [80])[0], 80, 1, 300)
            data = api.analytics.get_recalled_messages(state_store, talker=talker, limit=limit)
            self._send_json(data)
            return

        if path == "/api/resources":
            kind = params.get("kind", ["image"])[0].strip()
            talker = params.get("talker", [""])[0].strip()[:512]
            query = params.get("query", [""])[0].strip()[:200]
            limit = bounded_int(params.get("limit", [60])[0], 60, 1, 200)
            offset = bounded_int(params.get("offset", [0])[0], 0, 0, 1_000_000)
            data = api.resource_manager.list_resources(
                kind=kind, talker=talker, query=query, limit=limit, offset=offset
            )
            self._send_json(data)
            return

        if path == "/api/resource_thumb":
            md5 = params.get("md5", [""])[0].lower().strip()
            if len(md5) != 32 or any(c not in "0123456789abcdef" for c in md5):
                self._send_json({"error": "Invalid md5"}, 400)
                return
            target = api.resource_manager.resolve_video_thumb(md5)
            if target:
                self._send_file(target, "image/jpeg")
            else:
                self._send_json({"error": "Video thumbnail not found"}, 404)
            return

        if path == "/api/resource_video":
            md5 = params.get("md5", [""])[0].lower().strip()
            if len(md5) != 32 or any(c not in "0123456789abcdef" for c in md5):
                self._send_json({"error": "Invalid md5"}, 400)
                return
            target = api.resource_manager.resolve_video_mp4(md5)
            if target:
                self._send_file(target, "video/mp4")
            else:
                self._send_json({"error": "Local video file not cached in WeChat"}, 404)
            return

        if path == "/api/resource_file":
            month = params.get("month", [""])[0].strip()
            name = params.get("name", [""])[0].strip()
            target = api.resource_manager.resolve_chat_file(month, name)
            if target:
                encoded_name = urllib.parse.quote(target.name)
                self._send_file(
                    target,
                    "application/octet-stream",
                    {"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}"},
                )
            else:
                self._send_json({"error": "Local attachment file not found"}, 404)
            return

        if path == "/api/backups":
            records = state_store.list_backups() if state_store else []
            recent_exports = []
            if api_exp_dir.exists():
                try:
                    files = [
                        p
                        for p in api_exp_dir.iterdir()
                        if p.is_file() and p.suffix.lower() in {".html", ".md", ".csv", ".json", ".txt", ".xlsx"}
                    ]
                    files.sort(key=lambda x: x.stat().st_mtime, reverse=True)
                    for f in files[:30]:
                        st = f.stat()
                        recent_exports.append({
                            "name": f.name,
                            "size_bytes": st.st_size,
                            "modified_time": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                        })
                except OSError:
                    pass
            self._send_json({"status": "ok", "backups": records, "recent_exports": recent_exports})
            return

        if path == "/api/voice_decode":
            svr_id_str = params.get("svr_id", ["0"])[0]
            svr_id = bounded_int(svr_id_str, 0, 0, 9_223_372_036_854_775_807)
            if not svr_id:
                self._send_json({"error": "Invalid svr_id"}, 400)
                return

            res = api.media_decoder.decode_voice(svr_id, auto_transcribe=True)
            if res:
                self._send_json({
                    "status": "ok",
                    "svr_id": svr_id,
                    "wav_url": f"/media/voice_{svr_id}.wav",
                    "text": res.get("transcription", ""),
                })
            else:
                self._send_json({"error": "Voice data not found or decode failed"}, 404)
            return

        if path == "/api/crm":
            talker = params.get("talker", [""])[0].strip()[:512]
            if not talker:
                self._send_json({"error": "Missing talker parameter"}, 400)
                return

            try:
                import importlib
                import modules.crm_profiler

                importlib.reload(modules.crm_profiler)
                profiler = modules.crm_profiler.CRMProfiler(api_dec_dir, api_exp_dir, parser=api.parser)
                dossier = profiler.analyze_contact(talker)
            except Exception:
                dossier = api.crm_profiler.analyze_contact(talker) if api.crm_profiler else None

            if dossier:
                self._send_json({"status": "ok", "dossier": dossier})
            else:
                self._send_json({"error": f"No chat history or contact found for {talker}"}, 404)
            return

        if path == "/api/intel":
            talker = params.get("talker", [""])[0].strip()[:512]
            limit = bounded_int(params.get("limit", [500])[0], 500, 1, 2_000)
            if not talker:
                self._send_json({"error": "Missing talker parameter"}, 400)
                return

            report = api.group_intel.analyze_group(talker, limit=limit)
            if report:
                self._send_json({"status": "ok", "report": report})
            else:
                self._send_json({"error": f"No group messages found for {talker}"}, 404)
            return

        if path == "/api/knowledge":
            items = api.knowledge.extract_favorites()
            self._send_json({"status": "ok", "count": len(items), "items": items})
            return

        if path == "/api/stats":
            talker = params.get("talker", [""])[0].strip()[:512]
            limit = bounded_int(params.get("limit", [3000])[0], 3_000, 1, 10_000)
            if not talker:
                self._send_json({"error": "Missing talker parameter"}, 400)
                return
            pub = state_store.get_public_settings() if state_store else {}
            exclude_words = pub.get("wordCloudExcludeWords", [])
            inc_mkt = _resolve_include_marketing(params, pub)
            try:
                stats = api.parser.get_chat_stats(
                    talker,
                    limit=limit,
                    exclude_words=exclude_words,
                    include_marketing=inc_mkt,
                )
            except TypeError:
                stats = api.parser.get_chat_stats(talker, limit=limit)
            self._send_json(stats)
            return

        if path == "/api/image":
            session = params.get("session", [""])[0].strip()[:512]
            md5 = params.get("md5", [""])[0].lower().strip()
            content_md5 = params.get("content_md5", [""])[0].lower().strip()[:32]
            req_account = params.get("account", [""])[0].strip()[:128]
            if len(md5) != 32 or any(char not in "0123456789abcdef" for char in md5):
                self._send_json({"error": "Missing md5 parameter"}, 400)
                return

            target_decoder = api.media_decoder
            target_exp_dir = api_exp_dir
            if req_account and hasattr(api, "get_context_for_account"):
                try:
                    acct_ctx = api.get_context_for_account(req_account)
                    target_decoder = acct_ctx.media_decoder
                    target_exp_dir = acct_ctx.exports_dir
                except KeyError as exc:
                    self._send_json({"error": str(exc.args[0] if exc.args else exc)}, 404)
                    return

            image_info = None
            if hasattr(target_decoder, "get_or_decrypt_image_info"):
                try:
                    image_info = target_decoder.get_or_decrypt_image_info(
                        session, md5, content_md5=content_md5
                    )
                except TypeError:
                    image_info = target_decoder.get_or_decrypt_image_info(session, md5)
                img_path = image_info.get("path") if image_info else None
            else:
                img_path = target_decoder.get_or_decrypt_image(session, md5)
            safe_img_path = resolve_allowed_file(target_exp_dir / "media", img_path.name) if img_path else None
            if safe_img_path:
                ext = safe_img_path.suffix.lower()
                if ext in (".jpg", ".jpeg"):
                    mime = "image/jpeg"
                elif ext == ".png":
                    mime = "image/png"
                elif ext == ".gif":
                    mime = "image/gif"
                elif ext == ".webp":
                    mime = "image/webp"
                elif ext == ".bmp":
                    mime = "image/bmp"
                else:
                    mime = "image/jpeg"

                quality_headers = {}
                if image_info:
                    quality_headers = {
                        "X-WeChat-Image-Width": image_info.get("width", 0),
                        "X-WeChat-Image-Height": image_info.get("height", 0),
                        "X-WeChat-Image-Variant": image_info.get("variant", ""),
                        "X-WeChat-Image-Quality": image_info.get("quality", ""),
                        "X-WeChat-Image-Source": image_info.get("source", ""),
                    }
                self._send_file(safe_img_path, mime, quality_headers)
            else:
                self._send_json({"error": "Image not found or decode failed"}, 404)
            return

        if path == "/api/emoticon":
            session = params.get("session", [""])[0].strip()[:512]
            md5 = params.get("md5", [""])[0].lower().strip()
            local_id = bounded_int(params.get("local_id", ["0"])[0], 0, 0, 2_147_483_647)
            req_account = params.get("account", [""])[0].strip()[:128]
            if len(md5) != 32 or any(char not in "0123456789abcdef" for char in md5):
                self._send_json({"error": "Missing or invalid md5 parameter"}, 400)
                return

            target_decoder = req_media_decoder
            target_parser = req_parser
            target_exp_dir = api_exp_dir
            if req_account and hasattr(api, "get_context_for_account"):
                try:
                    acct_ctx = api.get_context_for_account(req_account)
                    target_decoder = acct_ctx.media_decoder
                    target_parser = acct_ctx.parser
                    target_exp_dir = acct_ctx.exports_dir
                except KeyError as exc:
                    self._send_json({"error": str(exc.args[0] if exc.args else exc)}, 404)
                    return

            meta = {}
            if target_parser is not None and hasattr(target_parser, "get_emoji_transport_meta"):
                try:
                    meta = target_parser.get_emoji_transport_meta(
                        session_username=session,
                        encoded_local_id=local_id,
                        md5=md5,
                    )
                except Exception:
                    meta = {}

            emo_res = None
            if target_decoder is not None and hasattr(target_decoder, "get_or_decode_emoticon"):
                emo_res = target_decoder.get_or_decode_emoticon(md5, meta=meta)

            if emo_res:
                emo_path = emo_res.get("path")
                emo_mime = emo_res.get("mime") or "image/gif"
                if emo_path is not None:
                    safe_emo = resolve_allowed_file(target_exp_dir / "media", Path(emo_path).name)
                    if safe_emo:
                        self._send_file(safe_emo, emo_mime)
                        return
                if emo_res.get("data"):
                    self._send_bytes(emo_res["data"], emo_mime)
                    return

            self._send_json({"error": "Emoticon not available"}, 404)
            return

        if path == "/api/chat_images":
            talker = params.get("talker", [""])[0].strip()[:512]
            if not talker:
                self._send_json({"error": "Missing talker parameter"}, 400)
                return

            if hasattr(api.parser, "get_chat_images"):
                raw_imgs = api.parser.get_chat_images(talker, limit=300, offset=0)
                images = [
                    {
                        "local_id": it["local_id"],
                        "create_time": it["create_time"],
                        "timestamp": it["timestamp"],
                        "sender_name": it["sender_name"],
                        "img_md5": it["img_md5"],
                        "img_url": it.get("img_url") or f"/api/image?session={talker}&md5={it['img_md5']}&v=2",
                    }
                    for it in raw_imgs
                    if it.get("img_md5")
                ]
            else:
                msgs = api.parser.get_messages(talker, limit=1_000)
                images = [
                    {
                        "local_id": m["local_id"],
                        "create_time": m["create_time"],
                        "timestamp": m["timestamp"],
                        "sender_name": m["sender_name"],
                        "img_md5": m["img_md5"],
                        "img_url": m["img_url"],
                    }
                    for m in msgs
                    if m.get("type") == 3 and m.get("img_md5")
                ]
            self._send_json({
                "status": "ok",
                "talker": talker,
                "display_name": api.parser.get_contact_display_name(talker),
                "count": len(images),
                "images": images,
            })
            return

        if path == "/api/moment_media":
            post_id = params.get("post_id", [""])[0].strip()[:128]
            media_id = params.get("media_id", [""])[0].strip()[:128]
            post_type = bounded_int(params.get("post_type", [1])[0], 1, 0, 1000)
            media_type = bounded_int(params.get("media_type", [2])[0], 2, 0, 1000)
            md5 = params.get("md5", [""])[0].strip().lower()[:64]
            alternate_post_id = params.get("tid", [""])[0].strip()[:128]
            remote_url = params.get("url", [""])[0].strip()[:2048]
            remote_token = params.get("token", [""])[0].strip()[:256]
            remote_key = params.get("key", [""])[0].strip()[:128]
            remote_variant = params.get("variant", ["full"])[0].strip().lower()
            if not post_id or (not media_id and not remote_url):
                self._send_json({"error": "Missing moment media reference"}, HTTPStatus.BAD_REQUEST)
                return

            want_hd = remote_variant != "thumb"
            decoded = None
            mime = ""
            source = "local-cache"
            out_w = 0
            out_h = 0
            local_fallback_info = None

            if media_id and hasattr(api.moments_browser, "resolve_best_local_media"):
                local_info = api.moments_browser.resolve_best_local_media(
                    post_id,
                    media_id,
                    post_type=post_type,
                    media_type=media_type,
                    md5=md5,
                    alternate_post_id=alternate_post_id,
                    prefer_hd=want_hd,
                    media_decoder=api.media_decoder,
                )
                if local_info is not None:
                    if not want_hd or local_info.get("is_hd"):
                        decoded = local_info.get("payload")
                        mime = str(local_info.get("mime") or "")
                        out_w = int(local_info.get("width") or 0)
                        out_h = int(local_info.get("height") or 0)
                        source = "local-hd" if local_info.get("is_hd") else "local-thumb"
                    else:
                        local_fallback_info = local_info
            else:
                try:
                    media_path = api.moments_browser.resolve_cached_media_path(
                        post_id,
                        media_id,
                        post_type=post_type,
                        media_type=media_type,
                        md5=md5,
                        alternate_post_id=alternate_post_id,
                    )
                except TypeError:
                    media_path = api.moments_browser.resolve_cached_media_path(
                        post_id,
                        media_id,
                        post_type=post_type,
                        media_type=media_type,
                        md5=md5,
                    )
                if media_path is not None:
                    try:
                        raw = media_path.read_bytes()
                    except OSError:
                        raw = b""
                    decoded = raw if is_valid_image(raw) else None
                    if decoded is None and raw:
                        decrypted = api.media_decoder.decrypt_raw_dat(raw)
                        if decrypted:
                            candidate, _ext = decrypted
                            if is_valid_image(candidate):
                                decoded = candidate

            # When `variant=full` and local only had a small thumbnail (or missed),
            # resolve remote URL/token/key from `sns.db` if omitted by caller, then fetch CDN HD.
            if decoded is None and not remote_url and hasattr(api.moments_browser, "get_moment_by_id"):
                moment_obj = api.moments_browser.get_moment_by_id(post_id) or (
                    api.moments_browser.get_moment_by_id(alternate_post_id) if alternate_post_id else None
                )
                if moment_obj:
                    matched_med = next(
                        (
                            item
                            for item in moment_obj.get("media", [])
                            if str(item.get("media_id") or "").strip() == media_id
                        ),
                        None,
                    )
                    if matched_med:
                        remote_url = str(
                            (matched_med.get("thumb") if not want_hd else matched_med.get("url"))
                            or matched_med.get("url")
                            or ""
                        ).strip()
                        remote_token = remote_token or str(matched_med.get("token") or "").strip()
                        remote_key = remote_key or str(matched_med.get("key") or "").strip()

            if decoded is None and remote_url and hasattr(api.moments_browser, "fetch_remote_image"):
                remote = api.moments_browser.fetch_remote_image(
                    remote_url,
                    token=remote_token,
                    key=remote_key,
                    keep_thumbnail=not want_hd,
                )
                if remote:
                    r_w = int(remote.get("width") or 0)
                    r_h = int(remote.get("height") or 0)
                    fb_area = (
                        int(local_fallback_info.get("width") or 0) * int(local_fallback_info.get("height") or 0)
                        if local_fallback_info
                        else 0
                    )
                    if r_w * r_h >= fb_area:
                        decoded = remote.get("payload")
                        mime = str(remote.get("mime") or "")
                        out_w, out_h = r_w, r_h
                        source = str(remote.get("source") or "remote")

            if decoded is None and local_fallback_info is not None:
                decoded = local_fallback_info.get("payload")
                mime = str(local_fallback_info.get("mime") or "")
                out_w = int(local_fallback_info.get("width") or 0)
                out_h = int(local_fallback_info.get("height") or 0)
                source = "local-thumb-fallback"

            if decoded is None:
                self._send_json(
                    {"error": "Moment image is not available locally or from the saved CDN source"},
                    HTTPStatus.NOT_FOUND,
                )
                return

            if not mime and decoded.startswith(b"\x89PNG"):
                mime = "image/png"
            elif not mime and decoded.startswith(b"GIF8"):
                mime = "image/gif"
            elif not mime and decoded.startswith(b"RIFF") and decoded[8:12] == b"WEBP":
                mime = "image/webp"
            elif not mime and decoded.startswith(b"BM"):
                mime = "image/bmp"
            elif not mime:
                mime = "image/jpeg"
            quality = "hd" if max(out_w, out_h) >= 900 else ("thumbnail" if 0 < max(out_w, out_h) <= 320 else "standard")
            extra_headers = {
                "X-WeChat-Moment-Source": source,
                "X-WeChat-Moment-Width": out_w,
                "X-WeChat-Moment-Height": out_h,
                "X-WeChat-Moment-Quality": quality,
            }
            self._send_bytes(decoded, mime, extra_headers)
            return

        if path == "/api/moments":
            limit = bounded_int(params.get("limit", [50])[0], 50, 1, 100)
            offset = bounded_int(params.get("offset", [0])[0], 0, 0, 1_000_000)
            query = params.get("query", [""])[0].strip()[:200]
            username = params.get("username", [""])[0].strip()[:512]

            page = api.moments_browser.get_moments_page(
                limit=limit, offset=offset, username=username, query=query
            )
            self._send_json({"status": "ok", **page})
            return

        self._send_json({"error": "Unknown API endpoint"}, HTTPStatus.NOT_FOUND)

    def do_POST(self):
        self._serve_request(self._post)

    def _post(self):
        path, _ = self._request_parts()
        if not self._is_same_origin_post():
            self._send_json({"error": "Only the local workbench may make write requests"}, HTTPStatus.FORBIDDEN)
            return

        if "application/json" not in self.headers.get("Content-Type", "").lower():
            self._send_json({"error": "Expected application/json request body"}, HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
            return

        try:
            content_len = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json({"error": "Invalid Content-Length"}, HTTPStatus.BAD_REQUEST)
            return
        if content_len < 0 or content_len > MAX_REQUEST_BYTES:
            self._send_json({"error": "Request body is too large"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return

        post_body = self.rfile.read(content_len) if content_len > 0 else b"{}"
        try:
            payload = json.loads(post_body.decode("utf-8")) if post_body else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json({"error": "Invalid JSON request body"}, HTTPStatus.BAD_REQUEST)
            return
        if not isinstance(payload, dict):
            self._send_json({"error": "JSON request body must be an object"}, HTTPStatus.BAD_REQUEST)
            return

        if API_INSTANCE is None:
            self._send_json({"error": "Workbench service is not initialized"}, HTTPStatus.SERVICE_UNAVAILABLE)
            return
        api = API_INSTANCE
        ctx = api.resolve_current_context() if hasattr(api, "resolve_current_context") else api
        state_store = getattr(ctx, "state_store", getattr(api, "state_store", None))
        auth_store = getattr(api, "auth_store", None) or state_store
        api_exp_dir = getattr(ctx, "exports_dir", getattr(api, "exports_dir", None)) or EXPORTS_DIR
        req_parser = getattr(ctx, "parser", getattr(api, "parser", None))
        req_sync_engine = getattr(ctx, "sync_engine", getattr(api, "sync_engine", None))

        # Auth unlock endpoints are accessible while locked
        if path == "/api/auth/unlock":
            pwd = str(payload.get("password", ""))
            if auth_store and auth_store.verify_app_password(pwd):
                tok = auth_store.issue_unlock_token()
                cookie_val = f"workbench_token={tok}; Path=/; HttpOnly; SameSite=Strict"
                self._send_json({"status": "ok", "token": tok}, 200, {"Set-Cookie": cookie_val})
            else:
                self._send_json({"error": "密码错误，请重试"}, HTTPStatus.UNAUTHORIZED)
            return

        if path == "/api/auth/touchid":
            pub = auth_store.get_public_settings() if auth_store else {}
            if not pub.get("authUseTouchId"):
                self._send_json({"error": "尚未在安全设置中启用 Touch ID 解锁"}, HTTPStatus.BAD_REQUEST)
                return
            res = authenticate_touch_id("请验证指纹以解锁微信数据工作台")
            if res.get("ok"):
                tok = auth_store.issue_unlock_token()
                cookie_val = f"workbench_token={tok}; Path=/; HttpOnly; SameSite=Strict"
                self._send_json({"status": "ok", "token": tok}, 200, {"Set-Cookie": cookie_val})
            else:
                self._send_json({"error": res.get("error", "Touch ID 验证失败")}, HTTPStatus.UNAUTHORIZED)
            return

        # All other POST endpoints require unlocked session
        if not self._check_unlocked(api):
            self._send_json({"error": "工作台已锁定", "locked": True}, 423)
            return

        if path == "/api/auth/lock":
            if auth_store:
                auth_store.lock_now()
            self._send_json(
                {"status": "ok", "locked": True},
                200,
                {"Set-Cookie": "workbench_token=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict"},
            )
            return

        if path == "/api/auth/set_password":
            new_pwd = str(payload.get("password", ""))
            enable_lock = bool(payload.get("enable_lock", True))
            try:
                auth_store.set_app_password(new_pwd, enable_lock=enable_lock)
                tok = auth_store.issue_unlock_token()
                cookie_val = f"workbench_token={tok}; Path=/; HttpOnly; SameSite=Strict"
                self._send_json(
                    {"status": "ok", "settings": auth_store.get_public_settings(), "token": tok},
                    200,
                    {"Set-Cookie": cookie_val},
                )
            except ValueError as e:
                self._send_json({"error": str(e)}, HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/accounts/switch":
            target_wxid = str(payload.get("wxid") or payload.get("account") or "").strip()
            if not target_wxid:
                self._send_json({"error": "请指定要切换的账号 wxid"}, HTTPStatus.BAD_REQUEST)
                return
            try:
                switched = api.switch_active_account(target_wxid)
                try:
                    init_sessions = api.parser.list_sessions(limit=200, collapse_biz=True)
                except Exception:
                    init_sessions = []
                self._send_json({
                    "status": "ok",
                    "current_account": switched["wxid"],
                    "account_info": switched,
                    "workbench_status": api.build_status_payload(),
                    "initial_sessions": init_sessions,
                })
            except KeyError as e:
                self._send_json({"error": str(e.args[0] if e.args else e)}, HTTPStatus.NOT_FOUND)
            except Exception as e:
                self._send_json({"error": str(e)}, HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/accounts/delete":
            target_wxid = str(payload.get("wxid") or "").strip()
            confirm_wxid = str(payload.get("confirm_wxid") or "").strip()
            confirmed = payload.get("confirmed") is True
            if not target_wxid or not confirmed or confirm_wxid != target_wxid:
                self._send_json(
                    {"error": "删除账号需要二次确认，且确认标识必须与目标 wxid 完全一致"},
                    HTTPStatus.BAD_REQUEST,
                )
                return
            try:
                del_res = api.delete_account_and_reload(
                    target_wxid, confirm_wxid=confirm_wxid, confirmed=True
                )
                try:
                    init_sessions = api.parser.list_sessions(limit=200, collapse_biz=True)
                except Exception:
                    init_sessions = []
                self._send_json({
                    "status": "ok",
                    **del_res,
                    "workbench_status": api.build_status_payload(),
                    "initial_sessions": init_sessions,
                })
            except KeyError as e:
                self._send_json({"error": str(e.args[0] if e.args else e)}, HTTPStatus.NOT_FOUND)
            except PermissionError as e:
                self._send_json({"error": str(e)}, HTTPStatus.FORBIDDEN)
            except ValueError as e:
                self._send_json({"error": str(e)}, HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/system/open_privacy_fda":
            target_url = "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"
            opened = False
            if os.environ.get("WECHAT_KEY_OFFLINE_ONLY", "").strip().lower() not in ("1", "true", "yes"):
                try:
                    subprocess.Popen(
                        ["/usr/bin/open", target_url],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    opened = True
                except Exception:
                    opened = False
            self._send_json({"status": "ok", "opened": opened, "url": target_url})
            return

        if path == "/api/accounts/bring_shadow_front":
            shadow_app_path = str(payload.get("shadow_app_path") or "").strip()
            raw_pid = payload.get("shadow_pid")
            shadow_pid = int(raw_pid) if isinstance(raw_pid, int) and raw_pid > 0 else None
            from vendor.wcdb_key_tool.wcdb_key_tool_macos import activate_app_window

            ok = activate_app_window(shadow_app_path, target_pid=shadow_pid)
            self._send_json({"status": "ok", "activated": ok})
            return

        if path == "/api/accounts/key_setup":
            mode = str(payload.get("mode") or "wxkey").strip().lower()
            target_wxid = str(payload.get("wxid") or "").strip()
            manual_key = str(payload.get("manual_key_hex") or "").strip()
            timeout_sec = bounded_int(payload.get("timeout", 300), 300, 20, 600)
            try:
                res = api.start_or_run_key_setup(
                    mode=mode,
                    target_wxid=target_wxid,
                    manual_key_hex=manual_key,
                    timeout_sec=timeout_sec,
                )
                self._send_json(res, 202 if res.get("status") == "accepted" else 200)
            except PermissionError as e:
                self._send_json({"error": str(e)}, HTTPStatus.FORBIDDEN)
            except ValueError as e:
                self._send_json({"error": str(e)}, HTTPStatus.BAD_REQUEST)
            except Exception as e:
                self._send_json({"error": str(e)}, HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/settings":
            try:
                updated = state_store.update_settings(payload)
                if auth_store is not None and auth_store is not state_store:
                    global_mirror = {
                        k: v
                        for k, v in payload.items()
                        if k
                        in {
                            "themeMode",
                            "accentColor",
                            "authEnabled",
                            "authUseTouchId",
                            "aiEnabled",
                            "aiBaseUrl",
                            "aiModel",
                            "aiKeyRef",
                        }
                    }
                    if global_mirror:
                        auth_store.update_settings(global_mirror)
                self._send_json({"status": "ok", "settings": updated})
            except ValueError as e:
                self._send_json({"error": str(e)}, HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/notifications/test":
            res = send_macos_notification(
                title="微信数据工作台 · 通知已就绪",
                subtitle="桌面提醒测试",
                message="当监控名单内联系人或群聊产生新消息时，将在此弹出提醒。",
            )
            if res.get("ok"):
                self._send_json({"status": "ok", "message": "已发送 macOS 原生桌面通知"})
            else:
                self._send_json({"error": res.get("error", "通知发送失败")}, 500)
            return

        if path == "/api/ai/test":
            pub = state_store.get_public_settings()
            try:
                res = api.ai_service.test_connection(pub)
                self._send_json(res)
            except Exception as e:
                self._send_ai_failure(e)
            return

        if path == "/api/ai/group_summary":
            talker = str(payload.get("talker", "")).strip()[:512]
            hours = bounded_int(payload.get("hours", 24), 24, 1, 720)
            if not talker:
                self._send_json({"error": "请选择要总结的群聊"}, 400)
                return
            pub = state_store.get_public_settings()
            try:
                rec = api.ai_service.summarize_group(
                    api.parser, state_store, pub, talker, hours=hours
                )
                self._send_json({"status": "ok", "record": rec})
            except PermissionError as e:
                self._send_json({"error": str(e)}, 403)
            except ValueError as e:
                self._send_json({"error": str(e)}, 400)
            except Exception as e:
                self._send_ai_failure(e)
            return

        if path == "/api/ai/silent_scan":
            pub = state_store.get_public_settings()
            days = bounded_int(payload.get("days", pub.get("aiInsightSilenceDays", 14)), 14, 1, 3650)
            gen_ai = bool(payload.get("generate_ai", True))
            max_cnt = bounded_int(payload.get("max_ai_count", 3), 3, 1, 5)
            try:
                res = api.ai_service.scan_silent_contacts(
                    api.parser, state_store, pub, silence_days=days, generate_ai=gen_ai, max_ai_count=max_cnt
                )
                self._send_json({"status": "ok", **res})
            except PermissionError as e:
                self._send_json({"error": str(e)}, 403)
            except Exception as e:
                self._send_ai_failure(e)
            return

        if path == "/api/ai/parse_message":
            talker = str(payload.get("talker", "")).strip()[:512]
            local_id = bounded_int(payload.get("local_id", 0), 0, 0, 2_000_000_000)
            if not talker or not local_id:
                self._send_json({"error": "缺少会话或目标消息 ID"}, 400)
                return
            pub = state_store.get_public_settings()
            try:
                rec = api.ai_service.parse_message_deeply(
                    api.parser, state_store, pub, talker, local_id
                )
                self._send_json({"status": "ok", "record": rec})
            except PermissionError as e:
                self._send_json({"error": str(e)}, 403)
            except ValueError as e:
                self._send_json({"error": str(e)}, 400)
            except Exception as e:
                self._send_ai_failure(e)
            return

        if path == "/api/ai/footprint_summary":
            pub = state_store.get_public_settings()
            days = bounded_int(payload.get("days", 7), 7, 1, 365)
            start_date = str(payload.get("start_date", "")).strip()[:20]
            end_date = str(payload.get("end_date", "")).strip()[:20]
            fp = api.analytics.get_my_footprint(days=days, start_date=start_date, end_date=end_date)
            try:
                rec = api.ai_service.summarize_footprint(fp, state_store, pub)
                self._send_json({"status": "ok", "record": rec})
            except PermissionError as e:
                self._send_json({"error": str(e)}, 403)
            except Exception as e:
                self._send_ai_failure(e)
            return

        if path == "/api/agent/ask":
            question = str(payload.get("question", "")).strip()[:4000]
            scope_talker = str(payload.get("scope_talker", "")).strip()[:512]
            thread_id = bounded_int(payload.get("thread_id", 0), 0, 0, 1_000_000_000) or None
            pub = state_store.get_public_settings()
            if not pub.get("aiEnabled"):
                self._send_json({"code": "AI_DISABLED"}, HTTPStatus.FORBIDDEN)
                return
            try:
                res = api.ai_service.ask_agent(
                    api.parser, state_store, pub, question=question, scope_talker=scope_talker, thread_id=thread_id
                )
                self._send_json({"status": "ok", **res})
            except PermissionError as e:
                self._send_json({"error": str(e)}, 403)
            except ValueError as e:
                self._send_json({"error": str(e)}, 400)
            except Exception as e:
                self._send_ai_failure(e)
            return

        if path == "/api/agent/delete_thread":
            tid = bounded_int(payload.get("thread_id", 0), 0, 0, 1_000_000_000)
            if tid:
                state_store.delete_agent_thread(tid)
            self._send_json({"status": "ok"})
            return

        if path == "/api/insights/mark_read":
            rid = payload.get("id")
            mark_all = bool(payload.get("mark_all", False))
            state_store.mark_insight_read(record_id=int(rid) if rid is not None else None, mark_all=mark_all)
            self._send_json({"status": "ok"})
            return

        if path == "/api/insights/delete":
            rid = bounded_int(payload.get("id", 0), 0, 0, 1_000_000_000)
            if rid:
                state_store.delete_insight(rid)
            self._send_json({"status": "ok"})
            return

        if path == "/api/repair/data_root":
            result = api.repair_data_root()
            if result["ok"]:
                self._send_json(result)
            else:
                self._send_json({"code": "DATA_ROOT_NOT_FOUND"}, HTTPStatus.NOT_FOUND)
            return

        if path == "/api/actions/open":
            kind, url = payload.get("kind"), payload.get("url", "")
            if kind == "open_wechat" and url in ("", WECHAT_APP, "file:///Applications/WeChat.app"):
                argv = ["/usr/bin/open", "-a", WECHAT_APP]
            elif kind == "open_settings" and isinstance(url, str) and url in SETTINGS_URLS:
                argv = ["/usr/bin/open", url]
            else:
                self._send_json({}, HTTPStatus.BAD_REQUEST)
                return
            if not os.environ.get("WECHAT_KEY_OFFLINE_ONLY"):
                subprocess.run(argv, check=True, capture_output=True, timeout=5)
            self._send_json({"ok": True})
            return

        if path == "/api/diagnostics/export":
            health_snap = api.build_health_payload(server_port=self.server.server_port)
            res = export_diagnostic_bundle(
                config_path=api.config_path,
                health_override=health_snap,
                exports_dir=api.exports_dir,
            )
            self._send_json({"ok": True, "path": res["zip_path"]})
            return

        if path in ("/api/sync", "/api/decrypt"):
            if req_sync_engine:
                force = path == "/api/decrypt" or payload.get("force") is True
                try:
                    if hasattr(api, "sync_context"):
                        result = api.sync_context(ctx, force=force)
                    else:
                        result = req_sync_engine.sync(force=force)
                        if force or result.get("has_updates"):
                            api.refresh_parser()
                except FileNotFoundError:
                    self._send_json({"code": "DATA_ROOT_NOT_FOUND"}, HTTPStatus.NOT_FOUND)
                    return
                except PermissionError:
                    code = FDA_ERROR_CODES.get(probe_fda_state(), "FDA_DENIED")
                    self._send_json({"code": code, "error_context": {"fda_status": "unauthorized"}}, HTTPStatus.FORBIDDEN)
                    return
                except sqlite3.OperationalError as exc:
                    if _database_is_busy(exc):
                        self._send_json({"code": "DB_LOCKED"}, HTTPStatus.SERVICE_UNAVAILABLE)
                        return
                    raise
                errors = result.get("errors", [])
                self._send_json({
                    "status": "ok" if not errors else "partial",
                    "result": {
                        "has_updates": bool(result.get("has_updates")),
                        "synced_count": len(result.get("synced", [])),
                        "files": result.get("synced", []),
                        "skipped": result.get("skipped", []),
                        "errors": [
                            {"db": item.get("db", ""), "error": explain("SYNC_FAILED")["title"]}
                            for item in errors
                        ],
                        "duration_ms": result.get("duration_ms"),
                        "timestamp": result.get("timestamp"),
                    },
                })
            else:
                if hasattr(api, "config_path") and not api.config_path.is_file():
                    with api._ctx_lock:
                        api._sync_outcomes[""] = ("DATA_ROOT_NOT_FOUND", "")
                    self._send_json({"code": "DATA_ROOT_NOT_FOUND"}, HTTPStatus.NOT_FOUND)
                else:
                    self._send_json({"code": "KEY_ABSENT"}, HTTPStatus.CONFLICT)
            return

        if path == "/api/export":
            talker = str(payload.get("talker", "")).strip()[:512]
            talkers = payload.get("talkers")
            fmt = str(payload.get("format", "html")).lower()
            limit = bounded_int(payload.get("limit", 500), 500, 0, 50_000)
            strategy = str(payload.get("strategy", "overwrite"))

            target_list = []
            if isinstance(talkers, list) and talkers:
                target_list = [str(x).strip()[:512] for x in talkers if str(x).strip()][:30]
            elif talker:
                target_list = [talker]

            if not target_list:
                self._send_json({"error": "Missing talker"}, HTTPStatus.BAD_REQUEST)
                return
            if fmt not in SUPPORTED_EXPORT_FORMATS:
                self._send_json({"error": "Unsupported export format"}, HTTPStatus.BAD_REQUEST)
                return

            try:
                exported_names = []
                for tk in target_list:
                    snaps = state_store.get_session_snapshots(tk) if state_store else None
                    out_file = export_session_to_file(
                        api.parser,
                        tk,
                        fmt,
                        limit=limit,
                        out_dir=api_exp_dir,
                        strategy=strategy,
                        snapshot_lookup=snaps,
                    )
                    exported_names.append(out_file.name)

                self._send_json({
                    "status": "ok",
                    "format": fmt,
                    "file_name": exported_names[0],
                    "files": exported_names,
                    "count": len(exported_names),
                })
            except Exception as e:
                self._send_json({"error": f"Export failed: {str(e)}"}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        if path == "/api/export_tasks/save":
            tasks = payload.get("tasks")
            if not isinstance(tasks, list):
                self._send_json({"error": "tasks must be a list"}, 400)
                return
            updated = state_store.update_settings({"exportAutomationTasks": tasks[:30]})
            self._send_json({"status": "ok", "tasks": updated.get("exportAutomationTasks", [])})
            return

        if path == "/api/export_tasks/run":
            task_id = str(payload.get("task_id", "")).strip()
            pub = state_store.get_public_settings()
            tasks = list(pub.get("exportAutomationTasks") or [])
            target_task = next((t for t in tasks if str(t.get("id")) == task_id), None)
            if not target_task:
                self._send_json({"error": "未找到对应的定时导出任务"}, 404)
                return
            try:
                api.run_export_task(target_task)
                state_store.update_settings({"exportAutomationTasks": tasks})
                self._send_json({"status": "ok", "task": target_task, "tasks": tasks})
            except Exception as e:
                self._send_json({"error": f"定时导出执行失败: {e}"}, 500)
            return

        if path == "/api/backups/create":
            try:
                rec = api.resource_manager.create_database_backup(state_store)
                self._send_json({"status": "ok", "backup": rec})
            except Exception as e:
                self._send_json({"error": f"数据库备份失败: {e}"}, 500)
            return

        if path == "/api/footprint/export":
            fmt = str(payload.get("format", "json")).lower()
            days = bounded_int(payload.get("days", 7), 7, 1, 365)
            start_date = str(payload.get("start_date", "")).strip()[:20]
            end_date = str(payload.get("end_date", "")).strip()[:20]
            fp = api.analytics.get_my_footprint(days=days, start_date=start_date, end_date=end_date)
            api_exp_dir.mkdir(parents=True, exist_ok=True)
            ts_str = datetime.now().strftime("%Y%m%d_%H%M%S")
            if fmt == "csv":
                out_file = api_exp_dir / f"我的足迹_{ts_str}.csv"
                with out_file.open("w", encoding="utf-8-sig", newline="") as fh:
                    writer = csv.writer(fh)
                    writer.writerow(["类型", "会话", "开始时间", "结束时间", "持续分钟", "收到条数", "发出条数", "摘要"])
                    for ev in fp.get("timeline", []):
                        writer.writerow([
                            "群@我" if ev.get("kind") == "mention" else "私聊分段",
                            ev.get("display_name", ""),
                            ev.get("start_time", ""),
                            ev.get("end_time", ""),
                            ev.get("duration_min", 1),
                            ev.get("incoming_count", 1 if ev.get("kind") == "mention" else 0),
                            ev.get("outgoing_count", 0),
                            ev.get("summary", ""),
                        ])
            else:
                out_file = api_exp_dir / f"我的足迹_{ts_str}.json"
                out_file.write_text(json.dumps(fp, ensure_ascii=False, indent=2), encoding="utf-8")
            self._send_json({"status": "ok", "file_name": out_file.name})
            return

        if path == "/api/save_to_kb":
            title = str(payload.get("title", "未命名笔记")).strip()
            content = str(payload.get("content", ""))
            kb_type = str(payload.get("type", "crm"))
            if kb_type not in {"crm", "intel", "insight"}:
                self._send_json({"error": "Unsupported knowledge draft type"}, HTTPStatus.BAD_REQUEST)
                return
            if len(content.encode("utf-8")) > MAX_REQUEST_BYTES:
                self._send_json({"error": "Knowledge draft is too large"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                return

            try:
                target_file = write_unique_markdown(KB_EXPORTS_DIR, title, content)
            except OSError as error:
                self._send_json(
                    {"error": f"Could not save knowledge draft: {error}"},
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                )
                return

            self._send_json({
                "status": "ok",
                "file_name": target_file.name,
                "message": f"已另存知识库草稿: {target_file.name}",
            })
            return

        self._send_json({"error": f"Unknown endpoint: {path}"}, HTTPStatus.NOT_FOUND)


def bind_server(port: int) -> ThreadingHTTPServer:
    for candidate in range(port, min(port + 10, 65536)):
        try:
            return ThreadingHTTPServer(("127.0.0.1", candidate), WeChatRequestHandler)
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
    raise OSError(errno.EADDRINUSE, explain("PORT_IN_USE")["title"])


def run_server(
    port: int = 28765,
    config_path: Optional[Path] = None,
    base_decrypted_dir: Optional[Path] = None,
    base_exports_dir: Optional[Path] = None,
):
    global API_INSTANCE
    isolated = any(path is not None for path in (config_path, base_decrypted_dir, base_exports_dir))
    preferred = port if isolated or port == 0 else workbench_port(port if 0 < port <= 65535 else 28765)
    with bind_server(preferred) as httpd:
        API_INSTANCE = WeChatAPIServer(
            config_path=config_path,
            base_decrypted_dir=base_decrypted_dir,
            base_exports_dir=base_exports_dir,
            keychain_backend=InMemoryKeychainBackend() if isolated else None,
        )
        if not isolated and not os.environ.get("WECHAT_KEY_OFFLINE_ONLY"):
            try:
                API_INSTANCE.try_auto_follow_logged_in_account()
            except Exception:
                LOGGER.exception("启动时检查微信登录账号失败")
        API_INSTANCE.start_background_scheduler()
        print(f"[*] 微信数据工作台服务已就绪: http://127.0.0.1:{httpd.server_port}", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n[!] 服务已停止")


if __name__ == "__main__":
    listen_port = startup_args.port if startup_args.port is not None else startup_args.port_pos
    if listen_port is None:
        listen_port = 28765
    if startup_args.demo:
        from demo_data import create_demo_workspace

        ws = create_demo_workspace(workspace_root)
        run_server(
            port=listen_port,
            config_path=ws["config_path"],
            base_decrypted_dir=ws["decrypted_dir"],
            base_exports_dir=ws["exports_dir"],
        )
    elif startup_args.data is not None:
        data_dir = startup_args.data
        if not (data_dir / "session.db").is_file():
            raise SystemExit(f"未在目录中找到 session.db：{data_dir}")
        exp_dir = workspace_root / "exports"
        exp_dir.mkdir(parents=True, exist_ok=True)
        cfg_path = workspace_root / "config.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "schemaVersion": 2,
                    "currentAccount": "wxid_local",
                    "myWxid": "wxid_local",
                    "accounts": {
                        "wxid_local": {
                            "wxid": "wxid_local",
                            "label": "本地副本",
                            "nickname": "本地副本",
                            "decryptedDir": str(data_dir),
                            "exportsDir": str(exp_dir),
                            "isLegacyRoot": True,
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        os.chmod(cfg_path, 0o600)
        run_server(
            port=listen_port,
            config_path=cfg_path,
            base_decrypted_dir=data_dir,
            base_exports_dir=exp_dir,
        )
    else:
        run_server(listen_port)
