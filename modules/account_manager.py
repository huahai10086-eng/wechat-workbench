#!/usr/bin/env python3
"""
多账号数据隔离与钥匙串安全管理模块 (AccountManager)

职责：
1. 管理多微信账号元数据（wxid 主键、昵称、头像、最后同步时间、独立 decrypted/exports 数据目录）与当前激活账号切换。
2. 自动将旧版单账号 config.json 无损迁移为“账号1”，完整保留主号既有 decrypted/ 与 exports/ 路径及百万级索引数据，零重同步、零搬迁。
3. 数据库密钥安全分级存储：
   - 优先写入 macOS 钥匙串（service 名为 `local-wechat-extractor.<wxid>`，通过 `/usr/bin/security -i` 标准输入传参，不在进程参数或普通文件落明文）；
   - 当钥匙串不可用或读取失败时，自动回退至权限 0600 的 config.json 存储并向界面返回明确提示；
   - 对外所有公共查询接口（list_accounts_public 等）严格剥离密钥原文，仅返回“已保存/未保存”与存储后端状态。
4. 安全删除账号：强制校验二次确认标识，仅清理工作台自身派生的解密副本、索引、缓存与已存密钥，绝不触碰微信原始数据目录。
5. 提供按账号隔离的进程内锁与跨进程文件锁辅助能力。
"""

from __future__ import annotations

import base64
import fcntl
import json
import os
import pwd
import re
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol, Tuple


def _resolve_desktop_owner(reference_path: Path) -> Optional[Tuple[int, int, str]]:
    """若当前在 sudo/root 下运行，解析真实桌面用户的 (uid, gid, username)。"""
    if os.geteuid() != 0:
        return None
    sudo_user = os.environ.get("SUDO_USER", "").strip()
    if sudo_user and sudo_user != "root":
        try:
            pw = pwd.getpwnam(sudo_user)
            return (pw.pw_uid, pw.pw_gid, pw.pw_name)
        except KeyError:
            pass
    try:
        st = reference_path.stat()
        if st.st_uid != 0:
            pw = pwd.getpwuid(st.st_uid)
            return (pw.pw_uid, pw.pw_gid, pw.pw_name)
    except (OSError, KeyError):
        pass
    return None


def _chown_file_if_needed(path: Path, owner: Optional[Tuple[int, int, str]]) -> None:
    if owner is None or not path.exists():
        return
    try:
        os.chown(path, owner[0], owner[1])
    except OSError:
        pass

from modules.data_root import resolve_unified_data_root

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_KEYCHAIN_SERVICE_PREFIX = "local-wechat-extractor"
ACCOUNT_SCHEMA_VERSION = 2

# 永远不允许在公共账号信息中暴露的敏感字段名
SECRET_FIELD_NAMES = frozenset(
    {
        "decryptKey",
        "dbSaltKeys",
        "imageAesKey",
        "imageXorKey",
    }
)


def extract_base_wxid(account_dir_name: str) -> str:
    """从目录名（如 wxid_a1_ef45）提取基础 wxid（wxid_a1）。"""
    name = str(account_dir_name or "").strip()
    parts = name.rsplit("_", 1)
    if name.startswith("wxid_") and len(parts) == 2 and len(parts[1]) == 4 and parts[0] != "wxid":
        return parts[0]
    return name


def sanitize_account_dirname(wxid: str) -> str:
    """生成安全的单层账号目录名，杜绝路径穿越。"""
    cleaned = re.sub(r"[^A-Za-z0-9._@-]", "_", str(wxid or "").strip()).strip("._")
    if not cleaned or cleaned in (".", ".."):
        raise ValueError(f"无效的账号标识: {wxid!r}")
    return cleaned[:128]


def build_keychain_service_name(wxid: str, prefix: Optional[str] = None) -> str:
    """构造带 local-wechat-extractor + wxid 的 macOS 钥匙串 service 名称。"""
    eff_prefix = (
        str(prefix or "").strip()
        or os.environ.get("WECHAT_KEYCHAIN_SERVICE_PREFIX", "").strip()
        or DEFAULT_KEYCHAIN_SERVICE_PREFIX
    )
    clean_wxid = str(wxid or "").strip()
    if not clean_wxid:
        raise ValueError("wxid 不能为空")
    if DEFAULT_KEYCHAIN_SERVICE_PREFIX not in eff_prefix:
        eff_prefix = f"{DEFAULT_KEYCHAIN_SERVICE_PREFIX}-{eff_prefix}"
    return f"{eff_prefix}.{clean_wxid}"


def resolve_default_config_path(
    code_root: Optional[Path] = None,
    user_home: Optional[str] = None,
) -> Path:
    env_p = os.environ.get("WECHAT_CONFIG_PATH", "").strip()
    if env_p:
        return Path(env_p).expanduser()
    return resolve_unified_data_root(code_root or PROJECT_ROOT, user_home=user_home) / "config.json"


def resolve_default_decrypted_dir(
    code_root: Optional[Path] = None,
    user_home: Optional[str] = None,
) -> Path:
    env_p = os.environ.get("WECHAT_DECRYPTED_DIR", "").strip()
    if env_p:
        return Path(env_p).expanduser()
    return resolve_unified_data_root(code_root or PROJECT_ROOT, user_home=user_home) / "decrypted"


def resolve_default_exports_dir(
    code_root: Optional[Path] = None,
    user_home: Optional[str] = None,
) -> Path:
    env_p = os.environ.get("WECHAT_EXPORTS_DIR", "").strip()
    if env_p:
        return Path(env_p).expanduser()
    return resolve_unified_data_root(code_root or PROJECT_ROOT, user_home=user_home) / "exports"


def _encode_secret_bundle(bundle: Dict[str, Any]) -> str:
    compact = json.dumps(bundle, ensure_ascii=False, separators=(",", ":"))
    b64 = base64.b64encode(compact.encode("utf-8")).decode("ascii")
    return f"b64:{b64}"


def _decode_secret_bundle(raw_value: str) -> Optional[Dict[str, Any]]:
    text = str(raw_value or "").strip()
    if not text:
        return None
    if text.startswith("b64:"):
        try:
            decoded = base64.b64decode(text[4:].encode("ascii")).decode("utf-8")
            obj = json.loads(decoded)
            if isinstance(obj, dict) and obj.get("decryptKey"):
                return obj
        except Exception:
            return None
    if len(text) == 64 and all(c in "0123456789abcdefABCDEF" for c in text):
        return {"decryptKey": text.lower()}
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and obj.get("decryptKey"):
            return obj
    except Exception:
        pass
    return None


class KeychainBackend(Protocol):
    """钥匙串后端抽象协议（支持真实 macOS Keychain 与离线测试 Mock）。"""

    def is_available(self) -> bool:
        ...

    def service_name(self, wxid: str) -> str:
        ...

    def set_secret(self, wxid: str, secret_bundle: Dict[str, Any]) -> Tuple[bool, str]:
        ...

    def get_secret(self, wxid: str) -> Tuple[Optional[Dict[str, Any]], str]:
        ...

    def delete_secret(self, wxid: str) -> Tuple[bool, str]:
        ...


class MacOSKeychainBackend:
    """基于 macOS `/usr/bin/security` 的原生钥匙串后端。

    安全特性：
    - 写入走 `security -i` 标准输入管道，避免密钥出现在子进程命令行参数 (`ps`) 中；
    - 任何异常信息均脱敏，绝不回显密钥内容；
    - 当设置 `WECHAT_DISABLE_KEYCHAIN=1` 或离线单测锁 `WECHAT_KEY_OFFLINE_ONLY=1`（且未指定独立测试 keychain 文件）时，
      自动返回不可用，交由上层平滑回退至 0600 config.json。
    """

    def __init__(
        self,
        service_prefix: Optional[str] = None,
        keychain_path: Optional[Path] = None,
        security_bin: str = "/usr/bin/security",
    ) -> None:
        self._service_prefix = service_prefix
        self._keychain_path = Path(keychain_path) if keychain_path is not None else None
        self._security_bin = security_bin

    def service_name(self, wxid: str) -> str:
        return build_keychain_service_name(wxid, self._service_prefix)

    def is_available(self) -> bool:
        if os.environ.get("WECHAT_DISABLE_KEYCHAIN", "").strip().lower() in ("1", "true", "yes"):
            return False
        if (
            self._keychain_path is None
            and os.environ.get("WECHAT_KEY_OFFLINE_ONLY", "").strip().lower() in ("1", "true", "yes")
        ):
            return False
        if sys.platform != "darwin" or not os.path.exists(self._security_bin):
            return False
        return True

    def _wrap_security_cmd(self, cmd: List[str]) -> List[str]:
        if self._keychain_path is None and os.geteuid() == 0:
            owner = _resolve_desktop_owner(PROJECT_ROOT)
            if owner is not None:
                uid, _gid, uname = owner
                return ["/bin/launchctl", "asuser", str(uid), "/usr/bin/sudo", "-u", uname, *cmd]
        return cmd

    def set_secret(self, wxid: str, secret_bundle: Dict[str, Any]) -> Tuple[bool, str]:
        if not self.is_available():
            return False, "当前环境未启用 macOS 钥匙串"
        clean_wxid = str(wxid or "").strip()
        svc = self.service_name(clean_wxid)
        encoded = _encode_secret_bundle(secret_bundle)
        cmd_parts = [
            "add-generic-password",
            "-U",
            "-s",
            svc,
            "-a",
            clean_wxid,
            "-w",
            encoded,
        ]
        if self._keychain_path is not None:
            cmd_parts.append(str(self._keychain_path))
        stdin_line = " ".join(shlex.quote(part) for part in cmd_parts) + "\n"
        try:
            proc = subprocess.run(
                self._wrap_security_cmd([self._security_bin, "-i"]),
                input=stdin_line,
                text=True,
                capture_output=True,
                timeout=5.0,
                check=False,
            )
            if proc.returncode != 0:
                return False, "写入 macOS 钥匙串失败（钥匙串可能已锁定或无交互权限）"
            read_back, err = self.get_secret(clean_wxid)
            if not read_back or read_back.get("decryptKey") != secret_bundle.get("decryptKey"):
                return False, err or "写入 macOS 钥匙串后读回校验未通过"
            return True, ""
        except Exception:
            return False, "调用 macOS 钥匙串超时或异常"

    def get_secret(self, wxid: str) -> Tuple[Optional[Dict[str, Any]], str]:
        if not self.is_available():
            return None, "当前环境未启用 macOS 钥匙串"
        clean_wxid = str(wxid or "").strip()
        svc = self.service_name(clean_wxid)
        cmd = [
            self._security_bin,
            "find-generic-password",
            "-s",
            svc,
            "-a",
            clean_wxid,
            "-w",
        ]
        if self._keychain_path is not None:
            cmd.append(str(self._keychain_path))
        try:
            proc = subprocess.run(
                self._wrap_security_cmd(cmd),
                text=True,
                capture_output=True,
                timeout=4.0,
                check=False,
            )
            if proc.returncode != 0:
                return None, "macOS 钥匙串中未找到该账号密钥或当前无法读取"
            parsed = _decode_secret_bundle(proc.stdout)
            if not parsed:
                return None, "macOS 钥匙串中的密钥格式无法解析"
            return parsed, ""
        except Exception:
            return None, "读取 macOS 钥匙串超时或异常"

    def delete_secret(self, wxid: str) -> Tuple[bool, str]:
        if not self.is_available():
            return True, ""
        clean_wxid = str(wxid or "").strip()
        svc = self.service_name(clean_wxid)
        cmd = [
            self._security_bin,
            "delete-generic-password",
            "-s",
            svc,
            "-a",
            clean_wxid,
        ]
        if self._keychain_path is not None:
            cmd.append(str(self._keychain_path))
        try:
            proc = subprocess.run(
                self._wrap_security_cmd(cmd),
                text=True,
                capture_output=True,
                timeout=4.0,
                check=False,
            )
            stderr_low = ((proc.stderr or "") + " " + (proc.stdout or "")).lower()
            if proc.returncode == 0 or "could not be found" in stderr_low or "item could not be found" in stderr_low:
                return True, ""
            return False, "从 macOS 钥匙串移除密钥条目失败"
        except Exception:
            return False, "清理 macOS 钥匙串条目异常"


class InMemoryKeychainBackend:
    """用于单元测试的内存钥匙串模拟后端（支持模拟读写失败以测试 0600 回退）。"""

    def __init__(
        self,
        service_prefix: str = DEFAULT_KEYCHAIN_SERVICE_PREFIX,
        available: bool = True,
        fail_write: bool = False,
        fail_read: bool = False,
    ) -> None:
        self._service_prefix = service_prefix
        self.available = available
        self.fail_write = fail_write
        self.fail_read = fail_read
        self._items: Dict[Tuple[str, str], str] = {}
        self._lock = threading.RLock()

    def service_name(self, wxid: str) -> str:
        return build_keychain_service_name(wxid, self._service_prefix)

    def is_available(self) -> bool:
        return bool(self.available)

    def set_secret(self, wxid: str, secret_bundle: Dict[str, Any]) -> Tuple[bool, str]:
        if not self.available or self.fail_write:
            return False, "模拟钥匙串不可写"
        svc = self.service_name(wxid)
        with self._lock:
            self._items[(svc, wxid)] = _encode_secret_bundle(secret_bundle)
        return True, ""

    def get_secret(self, wxid: str) -> Tuple[Optional[Dict[str, Any]], str]:
        if not self.available or self.fail_read:
            return None, "模拟钥匙串不可读"
        svc = self.service_name(wxid)
        with self._lock:
            raw = self._items.get((svc, wxid))
        if not raw:
            return None, "钥匙串中不存在该条目"
        parsed = _decode_secret_bundle(raw)
        return (parsed, "") if parsed else (None, "条目损坏")

    def delete_secret(self, wxid: str) -> Tuple[bool, str]:
        svc = self.service_name(wxid)
        with self._lock:
            self._items.pop((svc, wxid), None)
        return True, ""

    def has_raw_entry(self, wxid: str) -> bool:
        svc = self.service_name(wxid)
        with self._lock:
            return (svc, wxid) in self._items


def probe_self_profile_from_decrypted(decrypted_dir: Path, wxid: str, *, immutable: bool = False) -> Dict[str, str]:
    """纯只读从已解密的 contact.db 与分片时间戳探测本账号昵称、微信号(alias)、头像和最后同步时间。"""
    dec_dir = Path(decrypted_dir)
    out = {"nickname": "", "alias": "", "avatar_url": "", "last_sync_at": ""}
    if not dec_dir.is_dir():
        return out

    # 1. 探测最近同步时间（取核心解密库最大 mtime）
    latest_mtime = 0.0
    for candidate in ("session.db", "message_0.db", "contact.db", "sns.db"):
        p = dec_dir / candidate
        try:
            if p.is_file():
                latest_mtime = max(latest_mtime, p.stat().st_mtime)
        except OSError:
            continue
    if latest_mtime > 0:
        out["last_sync_at"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(latest_mtime))

    # 2. 只读读取 contact.db 中本人行记录（含昵称与自定义微信号 alias）
    contact_db = dec_dir / "contact.db"
    if not contact_db.is_file():
        return out

    base_wxid = extract_base_wxid(wxid)
    candidates = [u for u in dict.fromkeys([str(wxid or "").strip(), base_wxid]) if u]
    if not candidates:
        return out

    conn: Optional[sqlite3.Connection] = None
    try:
        mode = "?mode=ro&immutable=1" if immutable else "?mode=ro"
        conn = sqlite3.connect(contact_db.resolve().as_uri() + mode, uri=True, timeout=3.0)
        conn.execute("PRAGMA query_only = ON")
        placeholders = ",".join("?" for _ in candidates)
        for table_name in ("contact", "stranger"):
            try:
                cols = {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}
                if not cols:
                    continue
                alias_expr = "alias" if "alias" in cols else "'' AS alias"
                rows = conn.execute(
                    f"SELECT username, {alias_expr}, nick_name, remark, small_head_url, big_head_url "
                    f"FROM {table_name} WHERE username IN ({placeholders})",
                    tuple(candidates),
                ).fetchall()
            except sqlite3.Error:
                continue
            for _u, raw_alias, nick, remark, s_head, b_head in rows:
                nick_s = str(nick or remark or "").strip()
                alias_s = str(raw_alias or "").strip()
                if alias_s in candidates:
                    alias_s = ""
                head_s = str(s_head or b_head or "").strip()
                if nick_s and not out["nickname"]:
                    out["nickname"] = nick_s
                if alias_s and not out["alias"]:
                    out["alias"] = alias_s
                if head_s and not out["avatar_url"]:
                    out["avatar_url"] = head_s
            if out["nickname"] or out["avatar_url"] or out["alias"]:
                break
    except (OSError, sqlite3.Error):
        pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return out


class AccountManager:
    """多账号配置、路径隔离与钥匙安全存取管理器。"""

    _guard = threading.Lock()
    _account_locks: Dict[str, threading.RLock] = {}
    _config_locks: Dict[str, threading.RLock] = {}

    def __init__(
        self,
        config_path: Optional[Path] = None,
        base_decrypted_dir: Optional[Path] = None,
        base_exports_dir: Optional[Path] = None,
        keychain_backend: Optional[KeychainBackend] = None,
        read_only: bool = False,
    ) -> None:
        default_cfg = resolve_default_config_path()
        default_dec = resolve_default_decrypted_dir()
        self.config_path = Path(config_path) if config_path is not None else default_cfg
        if base_decrypted_dir is not None:
            self.base_decrypted_dir = Path(base_decrypted_dir)
        elif config_path is not None and Path(config_path).resolve(strict=False) != default_cfg.resolve(strict=False):
            self.base_decrypted_dir = Path(config_path).parent / "decrypted"
        else:
            self.base_decrypted_dir = default_dec

        if base_exports_dir is not None:
            self.base_exports_dir = Path(base_exports_dir)
        elif self.base_decrypted_dir.resolve(strict=False) != default_dec.resolve(strict=False):
            self.base_exports_dir = self.base_decrypted_dir.parent / "exports"
        else:
            self.base_exports_dir = resolve_default_exports_dir()

        self.keychain: KeychainBackend = keychain_backend if keychain_backend is not None else MacOSKeychainBackend()
        self.read_only = bool(read_only)

    @classmethod
    def get_account_lock(cls, wxid: str) -> threading.RLock:
        key = str(wxid or "__default__").strip() or "__default__"
        with cls._guard:
            lk = cls._account_locks.get(key)
            if lk is None:
                lk = threading.RLock()
                cls._account_locks[key] = lk
            return lk

    @classmethod
    def _get_config_lock(cls, config_path: Path) -> threading.RLock:
        key = str(config_path.resolve(strict=False))
        with cls._guard:
            lk = cls._config_locks.get(key)
            if lk is None:
                lk = threading.RLock()
                cls._config_locks[key] = lk
            return lk

    @property
    def accounts_root(self) -> Path:
        """返回新增账号独立存储根目录。

        若默认 decrypted 为指向外置归档目录的符号链接，
        新增账号自动落盘在同卷兄弟目录 `<归档根目录>/accounts/<wxid>/{decrypted,exports}`，
        既不挤占内置盘空间，又与主号“账号1”目录彻底物理隔离。
        """
        if self.base_decrypted_dir.is_symlink():
            try:
                resolved_parent = self.base_decrypted_dir.resolve().parent
                return resolved_parent / "accounts"
            except OSError:
                pass
        return self.base_decrypted_dir.parent / "accounts"

    # ------------------------------------------------------------------
    # Config Read / Write / Legacy Single-Account Migration
    # ------------------------------------------------------------------
    def _read_raw_config(self) -> Dict[str, Any]:
        if not self.config_path.is_file():
            return {}
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _write_raw_config_atomic(self, data: Dict[str, Any], create_backup_if_legacy: bool = False) -> None:
        if self.read_only:
            return
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        owner = _resolve_desktop_owner(self.config_path.parent)
        lock_file = self.config_path.with_name(f".{self.config_path.name}.lock")
        with self._get_config_lock(self.config_path):
            with open(lock_file, "a", encoding="utf-8") as lfh:
                try:
                    os.chmod(lock_file, 0o600)
                    _chown_file_if_needed(lock_file, owner)
                except OSError:
                    pass
                fcntl.flock(lfh, fcntl.LOCK_EX)
                try:
                    if self.config_path.is_file() and create_backup_if_legacy:
                        bak_path = self.config_path.with_name(self.config_path.name + ".bak")
                        raw_old = self.config_path.read_text(encoding="utf-8")
                        bak_path.write_text(raw_old, encoding="utf-8")
                        os.chmod(bak_path, 0o600)
                        _chown_file_if_needed(bak_path, owner)

                    tmp_path = self.config_path.with_name(
                        f".{self.config_path.name}.tmp.{os.getpid()}.{threading.get_ident()}"
                    )
                    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
                    tmp_path.write_text(payload, encoding="utf-8")
                    os.chmod(tmp_path, 0o600)
                    _chown_file_if_needed(tmp_path, owner)
                    os.replace(tmp_path, self.config_path)
                    os.chmod(self.config_path, 0o600)
                    _chown_file_if_needed(self.config_path, owner)
                finally:
                    fcntl.flock(lfh, fcntl.LOCK_UN)

    @staticmethod
    def resolve_current_account_wxid(state: Dict[str, Any]) -> str:
        """从内存态 config 字典唯一确定当前激活账号 wxid（全模块单源回退顺序：currentAccount -> myWxid -> 首个账号）。"""
        accounts = state.get("accounts") if isinstance(state.get("accounts"), dict) else {}
        cur = str(state.get("currentAccount") or "").strip()
        if cur and cur in accounts:
            return cur
        legacy = str(state.get("myWxid") or "").strip()
        if legacy and legacy in accounts:
            return legacy
        if accounts:
            return str(next(iter(accounts.keys())))
        return ""

    def _migrate_in_memory_or_disk(self, raw: Dict[str, Any], persist: bool) -> Dict[str, Any]:
        """将旧版单账号配置无损迁移为多账号结构（主号自动成为“账号1”，保留原路径不重同步）。"""
        if not raw:
            return {
                "schemaVersion": ACCOUNT_SCHEMA_VERSION,
                "currentAccount": "",
                "accounts": {},
            }

        has_multi = isinstance(raw.get("accounts"), dict)
        legacy_wxid = str(raw.get("myWxid") or "").strip()

        if has_multi:
            cfg = dict(raw)
            accounts_copy: Dict[str, Dict[str, Any]] = {}
            for k, v in cfg["accounts"].items():
                if isinstance(v, dict):
                    accounts_copy[str(k)] = dict(v)
            cfg["accounts"] = accounts_copy
            cur = self.resolve_current_account_wxid(cfg)
            cfg["currentAccount"] = cur
            return cfg

        # 旧版单账号配置 -> 自动迁移为“账号1”
        cfg = dict(raw)
        cfg["schemaVersion"] = ACCOUNT_SCHEMA_VERSION
        accounts_map: Dict[str, Dict[str, Any]] = {}

        if legacy_wxid:
            probed = probe_self_profile_from_decrypted(self.base_decrypted_dir, legacy_wxid, immutable=self.read_only)
            nickname = probed["nickname"] or "账号1"
            acct_entry: Dict[str, Any] = {
                "wxid": legacy_wxid,
                "baseWxid": extract_base_wxid(legacy_wxid),
                "label": "账号1",
                "nickname": nickname,
                "alias": probed["alias"],
                "avatarUrl": probed["avatar_url"],
                "lastSyncAt": probed["last_sync_at"],
                "dbPath": str(raw.get("dbPath") or "").strip(),
                "decryptedDir": str(self.base_decrypted_dir),
                "exportsDir": str(self.base_exports_dir),
                "isLegacyRoot": True,
                "keyService": self.keychain.service_name(legacy_wxid),
            }

            legacy_key = str(raw.get("decryptKey") or "").strip().lower()
            legacy_salts = raw.get("dbSaltKeys") if isinstance(raw.get("dbSaltKeys"), dict) else None
            legacy_xor = int(raw["imageXorKey"]) if "imageXorKey" in raw and raw["imageXorKey"] is not None else None
            legacy_aes = str(raw.get("imageAesKey") or "").strip()[:16]

            if legacy_key:
                secret_bundle: Dict[str, Any] = {"decryptKey": legacy_key}
                if legacy_salts:
                    secret_bundle["dbSaltKeys"] = {
                        str(s).lower(): str(k).lower() for s, k in legacy_salts.items()
                    }
                if legacy_xor is not None:
                    secret_bundle["imageXorKey"] = legacy_xor
                if legacy_aes:
                    secret_bundle["imageAesKey"] = legacy_aes

                if persist and not self.read_only:
                    kc_ok, kc_err = self.keychain.set_secret(legacy_wxid, secret_bundle)
                    if kc_ok:
                        acct_entry["keyStorage"] = "keychain"
                        acct_entry.pop("decryptKey", None)
                        acct_entry.pop("dbSaltKeys", None)
                        cfg.pop("decryptKey", None)
                        cfg.pop("dbSaltKeys", None)
                    else:
                        acct_entry["keyStorage"] = "config_0600"
                        acct_entry["keyWarning"] = kc_err or "钥匙串不可用，已回退使用 0600 本地配置文件保存密钥"
                        acct_entry["decryptKey"] = legacy_key
                        if legacy_salts:
                            acct_entry["dbSaltKeys"] = secret_bundle["dbSaltKeys"]
                else:
                    # 只读内存态：不改写磁盘，优先探测钥匙串是否已存，否则标记回退 config_0600
                    kc_sec, _ = self.keychain.get_secret(legacy_wxid)
                    if kc_sec and kc_sec.get("decryptKey"):
                        acct_entry["keyStorage"] = "keychain"
                    else:
                        acct_entry["keyStorage"] = "config_0600"
                        acct_entry["decryptKey"] = legacy_key
                        if legacy_salts:
                            acct_entry["dbSaltKeys"] = secret_bundle["dbSaltKeys"]

            if legacy_xor is not None:
                acct_entry["imageXorKey"] = legacy_xor
            if legacy_aes:
                acct_entry["imageAesKey"] = legacy_aes

            accounts_map[legacy_wxid] = acct_entry
            cfg["currentAccount"] = legacy_wxid
            cfg["myWxid"] = legacy_wxid
        else:
            cfg["currentAccount"] = ""

        cfg["accounts"] = accounts_map
        if persist and not self.read_only and self.config_path.is_file():
            self._write_raw_config_atomic(cfg, create_backup_if_legacy=True)
        return cfg

    def load_state(self, persist_migration: bool = False) -> Dict[str, Any]:
        with self._get_config_lock(self.config_path):
            raw = self._read_raw_config()
            needs_migration = bool(raw and not isinstance(raw.get("accounts"), dict))
            return self._migrate_in_memory_or_disk(
                raw, persist=bool(persist_migration and needs_migration and not self.read_only)
            )

    def ensure_migrated(self) -> Dict[str, Any]:
        """在可写服务（Web 服务 / SyncEngine / CLI）启动时确保单账号配置已完成持久化迁移。"""
        return self.load_state(persist_migration=not self.read_only)

    # ------------------------------------------------------------------
    # Secret Resolution (Keychain First -> 0600 Config Fallback)
    # ------------------------------------------------------------------
    def _check_config_0600_warning(self) -> str:
        if not self.config_path.is_file():
            return ""
        try:
            mode_bits = stat.S_IMODE(self.config_path.stat().st_mode)
            if mode_bits != 0o600:
                if not self.read_only:
                    try:
                        os.chmod(self.config_path, 0o600)
                    except OSError:
                        return f"警告：config.json 权限当前为 {oct(mode_bits)}，建议立即收紧为 0600"
                else:
                    return f"提示：回退读取 config.json（当前权限 {oct(mode_bits)}）"
        except OSError:
            pass
        return ""

    def resolve_account_secret(
        self,
        wxid: Optional[str] = None,
        _preloaded_state: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """解析指定账号（默认当前账号）的密钥包。

        返回字典包含：
        - secret: Optional[Dict[str, Any]]（含 decryptKey, dbSaltKeys, imageXorKey, imageAesKey；仅内存使用！）
        - key_saved: bool
        - key_storage: "keychain" | "config_0600" | "missing"
        - warning: str（当钥匙串读不到、退回 0600 config 时给出明确提示）
        """
        state = _preloaded_state if _preloaded_state is not None else self.load_state(persist_migration=False)
        target_wxid = str(wxid or "").strip() or self.resolve_current_account_wxid(state)
        if not target_wxid:
            return {
                "wxid": "",
                "secret": None,
                "key_saved": False,
                "key_storage": "missing",
                "warning": "尚未配置任何微信账号",
            }

        acct = (state.get("accounts") or {}).get(target_wxid, {})

        # 1. 优先尝试从 macOS 钥匙串读取
        kc_secret, kc_err = self.keychain.get_secret(target_wxid)
        if kc_secret and kc_secret.get("decryptKey"):
            merged_secret = dict(kc_secret)
            if "imageXorKey" not in merged_secret and "imageXorKey" in acct:
                merged_secret["imageXorKey"] = int(acct["imageXorKey"])
            if "imageAesKey" not in merged_secret and acct.get("imageAesKey"):
                merged_secret["imageAesKey"] = str(acct["imageAesKey"])
            return {
                "wxid": target_wxid,
                "secret": merged_secret,
                "key_saved": True,
                "key_storage": "keychain",
                "warning": "",
            }

        # 2. 钥匙串未命中或不可用时，回退读取 0600 config.json（账号级或兼容顶层字段）
        fallback_key = str(acct.get("decryptKey") or "").strip().lower()
        fallback_salts = acct.get("dbSaltKeys") if isinstance(acct.get("dbSaltKeys"), dict) else None
        if not fallback_key and str(state.get("myWxid") or "").strip() == target_wxid:
            fallback_key = str(state.get("decryptKey") or "").strip().lower()
            if fallback_salts is None and isinstance(state.get("dbSaltKeys"), dict):
                fallback_salts = state.get("dbSaltKeys")

        if len(fallback_key) == 64 and all(c in "0123456789abcdef" for c in fallback_key):
            perm_warn = self._check_config_0600_warning()
            reason = kc_err or "macOS 钥匙串不可用"
            warn_msg = f"{reason}，已回退使用本地 0600 配置文件密钥"
            if perm_warn:
                warn_msg = f"{warn_msg}（{perm_warn}）"
            fb_bundle: Dict[str, Any] = {"decryptKey": fallback_key}
            if fallback_salts:
                fb_bundle["dbSaltKeys"] = {
                    str(s).lower(): str(k).lower() for s, k in fallback_salts.items()
                }
            if "imageXorKey" in acct and acct["imageXorKey"] is not None:
                fb_bundle["imageXorKey"] = int(acct["imageXorKey"])
            elif "imageXorKey" in state and state["imageXorKey"] is not None:
                fb_bundle["imageXorKey"] = int(state["imageXorKey"])
            if acct.get("imageAesKey"):
                fb_bundle["imageAesKey"] = str(acct["imageAesKey"])[:16]
            elif state.get("imageAesKey"):
                fb_bundle["imageAesKey"] = str(state["imageAesKey"])[:16]
            return {
                "wxid": target_wxid,
                "secret": fb_bundle,
                "key_saved": True,
                "key_storage": "config_0600",
                "warning": warn_msg,
            }

        return {
            "wxid": target_wxid,
            "secret": None,
            "key_saved": False,
            "key_storage": "missing",
            "warning": "尚未保存该账号的数据库密钥",
        }

    # ------------------------------------------------------------------
    # Account Lookup, Upsert, Switch, Refresh Metadata, Delete
    # ------------------------------------------------------------------
    def _next_account_label(self, accounts: Dict[str, Dict[str, Any]]) -> str:
        used = {str(v.get("label") or "") for v in accounts.values()}
        idx = 1
        while f"账号{idx}" in used:
            idx += 1
        return f"账号{idx}"

    def _sync_top_level_compat_fields(self, state: Dict[str, Any]) -> None:
        """同步顶层 myWxid / dbPath 兼容字段；仅当当前账号处于 config_0600 回退态时保留顶层 decryptKey。"""
        accounts = state.get("accounts") or {}
        cur = str(state.get("currentAccount") or "").strip()
        if cur and cur in accounts:
            acct = accounts[cur]
            state["myWxid"] = cur
            state["dbPath"] = str(acct.get("dbPath") or state.get("dbPath") or "").strip()
            if "imageXorKey" in acct:
                state["imageXorKey"] = int(acct["imageXorKey"])
            if acct.get("imageAesKey"):
                state["imageAesKey"] = str(acct["imageAesKey"])[:16]

            if acct.get("keyStorage") == "config_0600" and acct.get("decryptKey"):
                state["decryptKey"] = acct["decryptKey"]
                if acct.get("dbSaltKeys"):
                    state["dbSaltKeys"] = dict(acct["dbSaltKeys"])
                else:
                    state.pop("dbSaltKeys", None)
            else:
                state.pop("decryptKey", None)
                state.pop("dbSaltKeys", None)
        else:
            state["currentAccount"] = ""
            state["myWxid"] = ""
            state.pop("decryptKey", None)
            state.pop("dbSaltKeys", None)

    def upsert_account_credentials(
        self,
        wxid: str,
        db_path: str,
        decrypt_key: str,
        image_xor_key: Optional[int] = None,
        image_aes_key: Optional[str] = None,
        db_salt_keys: Optional[Dict[str, str]] = None,
        set_current: bool = False,
        nickname: Optional[str] = None,
        avatar_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        """新增或更新账号密钥与独立数据目录配置（供 KeyManager 写配置出口与 API 统一调用）。"""
        clean_wxid = str(wxid or "").strip()
        if not clean_wxid:
            raise ValueError("wxid 不能为空")
        clean_key = str(decrypt_key or "").strip().lower()
        if len(clean_key) != 64 or not all(c in "0123456789abcdef" for c in clean_key):
            raise ValueError("密钥格式无效：必须为 64 位十六进制字符串")

        with self._get_config_lock(self.config_path), self.get_account_lock(clean_wxid):
            had_file = self.config_path.is_file()
            raw_before = self._read_raw_config()
            state = self._migrate_in_memory_or_disk(raw_before, persist=False)
            state["schemaVersion"] = ACCOUNT_SCHEMA_VERSION
            accounts: Dict[str, Dict[str, Any]] = state.setdefault("accounts", {})

            existing = dict(accounts.get(clean_wxid) or {})
            if existing:
                dec_dir = Path(existing["decryptedDir"])
                exp_dir = Path(existing["exportsDir"])
                is_legacy_root = bool(existing.get("isLegacyRoot", False))
                label = str(existing.get("label") or self._next_account_label(accounts))
            else:
                legacy_claimed = any(bool(v.get("isLegacyRoot")) for v in accounts.values()) or bool(
                    state.get("legacyRootReleased", False)
                )
                if not accounts and not legacy_claimed:
                    # 首个账号且主目录未被占用：沿用 base_decrypted_dir，确保单账号向后兼容
                    dec_dir = self.base_decrypted_dir
                    exp_dir = self.base_exports_dir
                    is_legacy_root = True
                    label = "账号1"
                else:
                    safe_sub = sanitize_account_dirname(clean_wxid)
                    acct_root = self.accounts_root / safe_sub
                    dec_dir = acct_root / "decrypted"
                    exp_dir = acct_root / "exports"
                    is_legacy_root = False
                    label = self._next_account_label(accounts)

            probed = probe_self_profile_from_decrypted(dec_dir, clean_wxid)
            eff_nick = (
                str(nickname or "").strip()
                or probed["nickname"]
                or str(existing.get("nickname") or "").strip()
                or label
            )
            eff_avatar = (
                str(avatar_url or "").strip()
                or probed["avatar_url"]
                or str(existing.get("avatarUrl") or "").strip()
            )
            eff_alias = probed["alias"] or str(existing.get("alias") or "").strip()
            eff_last_sync = str(existing.get("lastSyncAt") or probed["last_sync_at"] or "").strip()

            clean_salts = (
                {str(s).lower(): str(k).lower() for s, k in db_salt_keys.items()}
                if db_salt_keys
                else None
            )
            secret_bundle: Dict[str, Any] = {"decryptKey": clean_key}
            if clean_salts:
                secret_bundle["dbSaltKeys"] = clean_salts
            if image_xor_key is not None:
                secret_bundle["imageXorKey"] = int(image_xor_key)
            if image_aes_key is not None and str(image_aes_key).strip():
                secret_bundle["imageAesKey"] = str(image_aes_key).strip()[:16]

            kc_ok, kc_err = self.keychain.set_secret(clean_wxid, secret_bundle)

            entry: Dict[str, Any] = {
                **{k: v for k, v in existing.items() if k not in ("decryptKey", "dbSaltKeys", "keyWarning")},
                "wxid": clean_wxid,
                "baseWxid": extract_base_wxid(clean_wxid),
                "label": label,
                "nickname": eff_nick,
                "alias": eff_alias,
                "avatarUrl": eff_avatar,
                "lastSyncAt": eff_last_sync,
                "dbPath": str(db_path or existing.get("dbPath") or state.get("dbPath") or "").strip(),
                "decryptedDir": str(dec_dir),
                "exportsDir": str(exp_dir),
                "isLegacyRoot": is_legacy_root,
                "keyService": self.keychain.service_name(clean_wxid),
            }
            if image_xor_key is not None:
                entry["imageXorKey"] = int(image_xor_key)
            if image_aes_key is not None and str(image_aes_key).strip():
                entry["imageAesKey"] = str(image_aes_key).strip()[:16]

            if kc_ok:
                entry["keyStorage"] = "keychain"
            else:
                entry["keyStorage"] = "config_0600"
                entry["keyWarning"] = kc_err or "钥匙串不可用，已回退至 0600 本地配置文件保存密钥"
                entry["decryptKey"] = clean_key
                if clean_salts:
                    entry["dbSaltKeys"] = clean_salts

            accounts[clean_wxid] = entry
            if set_current or not state.get("currentAccount"):
                state["currentAccount"] = clean_wxid

            self._sync_top_level_compat_fields(state)
            self._write_raw_config_atomic(state, create_backup_if_legacy=had_file)
            return self.get_account_public(clean_wxid, _preloaded_state=state)

    def refresh_account_metadata_after_sync(
        self,
        wxid: str,
        sync_timestamp: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """同步完成后刷新账号的最后同步时间、昵称与头像元数据。"""
        if self.read_only or not self.config_path.is_file():
            return None
        clean_wxid = str(wxid or "").strip()
        if not clean_wxid:
            return None
        with self._get_config_lock(self.config_path), self.get_account_lock(clean_wxid):
            state = self.load_state(persist_migration=True)
            accounts = state.get("accounts") or {}
            acct = accounts.get(clean_wxid)
            if not isinstance(acct, dict):
                return None
            dec_dir = Path(acct.get("decryptedDir") or self.base_decrypted_dir)
            probed = probe_self_profile_from_decrypted(dec_dir, clean_wxid)
            changed = False

            ts = str(sync_timestamp or probed["last_sync_at"] or time.strftime("%Y-%m-%d %H:%M:%S")).strip()
            if ts and acct.get("lastSyncAt") != ts:
                acct["lastSyncAt"] = ts
                changed = True
            if probed["nickname"] and acct.get("nickname") != probed["nickname"]:
                acct["nickname"] = probed["nickname"]
                changed = True
            if probed["alias"] and acct.get("alias") != probed["alias"]:
                acct["alias"] = probed["alias"]
                changed = True
            if probed["avatar_url"] and acct.get("avatarUrl") != probed["avatar_url"]:
                acct["avatarUrl"] = probed["avatar_url"]
                changed = True

            if changed:
                self._write_raw_config_atomic(state, create_backup_if_legacy=False)
            return self.get_account_public(clean_wxid, _preloaded_state=state)

    def resolve_account_record(
        self,
        account_query: Optional[str] = None,
        _preloaded_state: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """按 wxid / baseWxid / 标签（如“账号1”）/ 昵称解析账号内部元数据（不含密钥原文）。"""
        state = _preloaded_state if _preloaded_state is not None else self.load_state(persist_migration=False)
        accounts: Dict[str, Dict[str, Any]] = state.get("accounts") or {}
        query = str(account_query or "").strip()

        if not query:
            cur = self.resolve_current_account_wxid(state)
            if cur and cur in accounts:
                return dict(accounts[cur])
            # 尚未配置任何账号时返回默认空壳，保证空库只读启动不崩溃
            return {
                "wxid": "",
                "baseWxid": "",
                "label": "未配置账号",
                "nickname": "",
                "avatarUrl": "",
                "lastSyncAt": "",
                "dbPath": "",
                "decryptedDir": str(self.base_decrypted_dir),
                "exportsDir": str(self.base_exports_dir),
                "isLegacyRoot": True,
            }

        if query in accounts:
            return dict(accounts[query])

        q_fold = query.casefold()
        exact_hits: List[Dict[str, Any]] = []
        partial_hits: List[Dict[str, Any]] = []
        for wxid_key, rec in accounts.items():
            base_w = str(rec.get("baseWxid") or extract_base_wxid(wxid_key))
            label = str(rec.get("label") or "")
            nick = str(rec.get("nickname") or "")
            candidates = [wxid_key, base_w, label, nick]
            if any(c and c.casefold() == q_fold for c in candidates):
                exact_hits.append(rec)
            elif any(c and q_fold in c.casefold() for c in candidates):
                partial_hits.append(rec)

        matched = exact_hits or partial_hits
        if not matched:
            raise KeyError(f"未找到匹配的微信账号: {query}")
        if len(matched) > 1 and not exact_hits:
            names = [f"{r.get('nickname') or r.get('label')}({r.get('wxid')})" for r in matched]
            raise KeyError(f"账号标识 {query!r} 匹配到多个账号，请指定准确的 wxid: {', '.join(names)}")
        return dict(matched[0])

    def switch_account(self, account_query: str, manual: bool = True) -> Dict[str, Any]:
        """切换当前激活账号并持久化到 config.json（用户手动切换时标记 userSelectedAccount=True）。"""
        if self.read_only:
            raise PermissionError("只读模式下不允许切换持久化当前账号")
        with self._get_config_lock(self.config_path):
            state = self.ensure_migrated()
            target = self.resolve_account_record(account_query)
            target_wxid = str(target.get("wxid") or "").strip()
            if not target_wxid or target_wxid not in (state.get("accounts") or {}):
                raise KeyError(f"账号不存在: {account_query}")
            state["currentAccount"] = target_wxid
            if manual:
                state["userSelectedAccount"] = True
                state["pinned"] = True
            self._sync_top_level_compat_fields(state)
            self._write_raw_config_atomic(state, create_backup_if_legacy=False)
            return self.get_account_public(target_wxid, _preloaded_state=state)

    def is_account_user_selected(self) -> bool:
        """返回用户是否曾手动明确选择过当前显示账号。"""
        state = self.load_state(persist_migration=False)
        return bool(state.get("pinned") or state.get("userSelectedAccount"))

    def follow_logged_in_account_if_unselected(self, logged_in_wxid: str) -> Dict[str, Any]:
        """账号自动跟随自愈：
        当用户尚未手动明确选过账号（`userSelectedAccount == False`）时，若微信当前登录的号已在工作台保存过有效钥匙，
        默认将当前账号跟随至微信当前登录号。
        红线护栏：绝不静默启动临时微信、绝不关闭正在运行的微信、未配置钥匙的账号绝不后台自动取钥匙。
        """
        state = self.load_state(persist_migration=not self.read_only)
        cur = self.resolve_current_account_wxid(state)
        clean_logged = str(logged_in_wxid or "").strip()
        if state.get("pinned") or state.get("userSelectedAccount"):
            return {
                "followed": False,
                "reason": "user_explicitly_selected",
                "current_account": cur,
                "logged_in_wxid": clean_logged,
            }
        if not clean_logged:
            return {
                "followed": False,
                "reason": "no_logged_in_wechat",
                "current_account": cur,
                "logged_in_wxid": "",
            }

        accounts: Dict[str, Dict[str, Any]] = state.get("accounts") or {}
        matched_wxid = ""
        if clean_logged in accounts:
            matched_wxid = clean_logged
        else:
            base_target = extract_base_wxid(clean_logged)
            for k, rec in accounts.items():
                if str(rec.get("baseWxid") or extract_base_wxid(k)) == base_target:
                    matched_wxid = k
                    break

        if not matched_wxid:
            return {
                "followed": False,
                "reason": "logged_in_account_not_configured",
                "current_account": cur,
                "logged_in_wxid": clean_logged,
            }

        sec_info = self.resolve_account_secret(matched_wxid, _preloaded_state=state)
        if not sec_info.get("key_saved"):
            return {
                "followed": False,
                "reason": "logged_in_account_missing_key",
                "current_account": cur,
                "logged_in_wxid": matched_wxid,
            }

        if cur == matched_wxid:
            return {
                "followed": False,
                "reason": "already_following",
                "current_account": cur,
                "logged_in_wxid": matched_wxid,
            }

        if self.read_only:
            return {
                "followed": False,
                "reason": "read_only_manager",
                "current_account": cur,
                "logged_in_wxid": matched_wxid,
            }

        with self._get_config_lock(self.config_path):
            fresh_state = self.ensure_migrated()
            if fresh_state.get("pinned") or fresh_state.get("userSelectedAccount"):
                return {
                    "followed": False,
                    "reason": "user_explicitly_selected",
                    "current_account": self.resolve_current_account_wxid(fresh_state),
                    "logged_in_wxid": matched_wxid,
                }
            prev_cur = self.resolve_current_account_wxid(fresh_state)
            if matched_wxid not in fresh_state.get("accounts", {}):
                return {
                    "followed": False,
                    "reason": "logged_in_account_not_configured",
                    "current_account": prev_cur,
                    "logged_in_wxid": matched_wxid,
                }
            fresh_state["currentAccount"] = matched_wxid
            fresh_state["userSelectedAccount"] = False
            self._sync_top_level_compat_fields(fresh_state)
            self._write_raw_config_atomic(fresh_state, create_backup_if_legacy=False)
            return {
                "followed": True,
                "reason": "auto_followed_logged_in",
                "previous_account": prev_cur,
                "current_account": matched_wxid,
                "logged_in_wxid": matched_wxid,
            }

    def _format_public_account(self, rec: Dict[str, Any], current_wxid: str) -> Dict[str, Any]:
        wxid = str(rec.get("wxid") or "").strip()
        dec_dir = Path(rec.get("decryptedDir") or self.base_decrypted_dir)
        exp_dir = Path(rec.get("exportsDir") or self.base_exports_dir)
        probed = probe_self_profile_from_decrypted(dec_dir, wxid, immutable=self.read_only) if wxid else {
            "nickname": "",
            "avatar_url": "",
            "last_sync_at": "",
        }

        label = str(rec.get("label") or "账号1")
        raw_nick = str(rec.get("nickname") or "").strip()
        nickname = probed["nickname"] or raw_nick or label
        alias = str(probed.get("alias") or rec.get("alias") or "").strip()
        if alias in (wxid, extract_base_wxid(wxid)):
            alias = ""
        avatar_url = str(probed["avatar_url"] or rec.get("avatarUrl") or "").strip()
        last_sync_at = str(rec.get("lastSyncAt") or probed["last_sync_at"] or "").strip()

        sec_info = self.resolve_account_secret(wxid) if wxid else {
            "key_saved": False,
            "key_storage": "missing",
            "warning": "",
        }
        key_saved = bool(sec_info["key_saved"])
        key_storage = str(sec_info["key_storage"])
        if key_storage == "keychain":
            storage_label = "本机安全保存"
        elif key_storage == "config_0600":
            storage_label = "本机受保护文件"
        else:
            storage_label = "待连接"

        has_data = dec_dir.is_dir() and any(
            (dec_dir / nm).is_file() for nm in ("session.db", "contact.db", "message_0.db")
        )
        public_obj = {
            "wxid": wxid,
            "base_wxid": str(rec.get("baseWxid") or extract_base_wxid(wxid)),
            "label": label,
            "nickname": nickname,
            "alias": alias,
            "display_name": nickname or label or wxid,
            "avatar_url": avatar_url,
            "last_sync_at": last_sync_at,
            "is_current": bool(wxid and wxid == current_wxid),
            "is_legacy_root": bool(rec.get("isLegacyRoot", False)),
            "db_path": str(rec.get("dbPath") or ""),
            "decrypted_dir": str(dec_dir),
            "exports_dir": str(exp_dir),
            "has_decrypted_data": has_data,
            "key_saved": key_saved,
            "key_status_label": "已保存" if key_saved else "未保存",
            "key_storage": key_storage,
            "key_storage_label": storage_label,
            "key_service": self.keychain.service_name(wxid) if wxid else "",
            "key_warning": str(sec_info.get("warning") or rec.get("keyWarning") or "") if key_storage != "keychain" else "",
        }
        # 防呆断言：确保没有任何敏感键名混入公共字典
        for forbidden in SECRET_FIELD_NAMES:
            public_obj.pop(forbidden, None)
        return public_obj

    def get_account_public(
        self,
        wxid: Optional[str] = None,
        _preloaded_state: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        state = _preloaded_state if _preloaded_state is not None else self.load_state(persist_migration=False)
        cur = self.resolve_current_account_wxid(state)
        accounts = state.get("accounts") or {}
        target = str(wxid or "").strip() or cur
        if target and target in accounts:
            return self._format_public_account(accounts[target], cur)
        rec = self.resolve_account_record(target, _preloaded_state=state)
        return self._format_public_account(rec, cur)

    def list_accounts_public(
        self,
        _preloaded_state: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        state = (
            _preloaded_state
            if _preloaded_state is not None
            else self.load_state(persist_migration=not self.read_only)
        )
        cur = self.resolve_current_account_wxid(state)
        accounts_map: Dict[str, Dict[str, Any]] = state.get("accounts") or {}
        items = [self._format_public_account(rec, cur) for rec in accounts_map.values()]
        # 保持“账号1 / 当前账号”稳定清晰排序：按 label 序号与创建顺序排列
        return {
            "current_account": cur,
            "user_selected_account": bool(state.get("userSelectedAccount", False)),
            "accounts": items,
            "count": len(items),
            "keychain_available": self.keychain.is_available(),
            "has_fallback_warning": any(bool(it.get("key_warning")) for it in items),
        }

    # ------------------------------------------------------------------
    # Safe Account Deletion (Only Derived Copies + Saved Keys, Never WeChat Source!)
    # ------------------------------------------------------------------
    @staticmethod
    def _assert_not_wechat_source(target: Path, protected_roots: List[Path]) -> None:
        raw_str = str(target)
        resolved = target.resolve(strict=False)
        resolved_str = str(resolved)
        forbidden_tokens = ("com.tencent.xinWeChat", "xwechat_files", "WeChat.app")
        for tok in forbidden_tokens:
            if tok in raw_str or tok in resolved_str:
                raise PermissionError(f"安全护栏拦截：严禁删除或触碰微信原始数据路径 ({target})")
        for prot in protected_roots:
            prot_res = prot.resolve(strict=False)
            try:
                resolved.relative_to(prot_res)
                raise PermissionError(f"安全护栏拦截：目标路径位于受保护原始目录内 ({target})")
            except ValueError:
                pass
            try:
                prot_res.relative_to(resolved)
                raise PermissionError(f"安全护栏拦截：目标路径包含受保护目录 ({target})")
            except ValueError:
                pass

    def delete_account(self, wxid: str, confirm_wxid: str, confirmed: bool = False) -> Dict[str, Any]:
        """二次确认后删除指定账号的工作台解密副本、索引缓存与保存的密钥，绝不触碰微信原始数据。"""
        if self.read_only:
            raise PermissionError("只读模式下不允许删除账号")
        clean_wxid = str(wxid or "").strip()
        if not clean_wxid:
            raise ValueError("请指定要删除的账号 wxid")
        if not confirmed or str(confirm_wxid or "").strip() != clean_wxid:
            raise ValueError("删除账号需要二次确认且确认 wxid 必须完全一致")

        with self._get_config_lock(self.config_path), self.get_account_lock(clean_wxid):
            state = self.ensure_migrated()
            accounts: Dict[str, Dict[str, Any]] = state.get("accounts") or {}
            if clean_wxid not in accounts:
                raise KeyError(f"未找到账号: {clean_wxid}")

            acct = accounts[clean_wxid]
            protected_roots: List[Path] = [
                Path("/Applications/WeChat.app"),
                PROJECT_ROOT,
            ]
            db_base = str(acct.get("dbPath") or "").strip()
            if db_base:
                protected_roots.append(Path(db_base).expanduser())
                protected_roots.append(Path(db_base).expanduser() / clean_wxid)

            dec_dir = Path(acct.get("decryptedDir") or "")
            exp_dir = Path(acct.get("exportsDir") or "")
            is_legacy_root = bool(acct.get("isLegacyRoot", False))

            removed_paths: List[str] = []
            if not is_legacy_root and dec_dir.name == "decrypted":
                acct_container = dec_dir.parent
                self._assert_not_wechat_source(acct_container, protected_roots)
                # 确认位于 accounts_root 下且不是符号链接逃逸
                acct_root_res = self.accounts_root.resolve(strict=False)
                cont_res = acct_container.resolve(strict=False)
                cont_res.relative_to(acct_root_res)
                if acct_container.is_symlink():
                    acct_container.unlink()
                    removed_paths.append(str(acct_container))
                elif acct_container.exists():
                    shutil.rmtree(acct_container)
                    removed_paths.append(str(acct_container))
            else:
                # Legacy 根账号：仅清理其派生的解密库、索引、锁与媒体缓存，不删外置盘挂载点或符号链接本身
                if dec_dir.exists():
                    self._assert_not_wechat_source(dec_dir, protected_roots)
                    for item in list(dec_dir.iterdir()):
                        if item.name == "accounts":
                            continue
                        if item.is_file() and (
                            item.name.endswith(".db")
                            or item.name.endswith("-wal")
                            or item.name.endswith("-shm")
                            or item.name in (".msg_index.sqlite", ".sync.lock")
                        ):
                            item.unlink(missing_ok=True)
                            removed_paths.append(str(item))
                if exp_dir.exists():
                    self._assert_not_wechat_source(exp_dir, protected_roots)
                    for sub_name in ("media", "moments_remote", "crm", "intel", "knowledge", "auto_exports"):
                        sub_p = exp_dir / sub_name
                        if sub_p.is_dir() and not sub_p.is_symlink():
                            shutil.rmtree(sub_p)
                            removed_paths.append(str(sub_p))
                state["legacyRootReleased"] = True

            # 删除钥匙串条目与配置记录
            kc_deleted, _ = self.keychain.delete_secret(clean_wxid)
            accounts.pop(clean_wxid, None)

            if state.get("currentAccount") == clean_wxid:
                state["currentAccount"] = next(iter(accounts.keys()), "")

            self._sync_top_level_compat_fields(state)
            self._write_raw_config_atomic(state, create_backup_if_legacy=False)

            return {
                "deleted_wxid": clean_wxid,
                "keychain_cleaned": kc_deleted,
                "removed_derived_count": len(removed_paths),
                "current_account": state.get("currentAccount", ""),
                "remaining_accounts": self.list_accounts_public()["accounts"],
            }


def persist_captured_account_credentials(
    config_path: Path,
    decrypt_key: str,
    my_wxid: str,
    db_path: str,
    image_xor_key: int,
    image_aes_key: str,
    db_salt_keys: Optional[Dict[str, str]] = None,
    base_decrypted_dir: Optional[Path] = None,
    keychain_backend: Optional[KeychainBackend] = None,
    set_current: bool = False,
) -> Dict[str, Any]:
    """统一取钥匙模块（KeyManager / feat 分支向导）的“写配置”多账号适配器接口。

    对接约定：
    - 取钥匙模块无需关心多账号目录结构或钥匙串细节，只需在拿到并通过 HMAC 校验密钥后调用本函数；
    - 本函数自动完成旧单账号无损迁移、钥匙串优先写入（失败自动 0600 回退）、新账号独立目录分配；
    - 默认添加新账号时不篡改已有 currentAccount（仅首个账号或显式 set_current=True 时设为当前账号）；
    - 返回字典包含 `decrypted_dir`、`exports_dir`、`key_storage` 等公开元数据（不含任何明文密钥）。
    """
    mgr = AccountManager(
        config_path=Path(config_path),
        base_decrypted_dir=base_decrypted_dir,
        keychain_backend=keychain_backend,
        read_only=False,
    )
    return mgr.upsert_account_credentials(
        wxid=my_wxid,
        db_path=db_path,
        decrypt_key=decrypt_key,
        image_xor_key=image_xor_key,
        image_aes_key=image_aes_key,
        db_salt_keys=db_salt_keys,
        set_current=set_current,
    )
