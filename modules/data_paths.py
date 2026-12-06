#!/usr/bin/env python3
"""
工作台代码根目录与用户可变数据目录统一解析器 (data_paths)

设计原则：
1. 代码与用户数据分离：
   - 独立打包分发时，Python 运行时代码位于 `微信数据工作台.app/Contents/Resources/workbench_core`（只读）。
   - 新用户的 `config.json`(0600)、`decrypted/`、`exports/`、`workbench_state.sqlite` 默认存放在
     `~/Library/Application Support/微信数据工作台/`。
2. 老用户零迁移、零丢数据兼容：
   - 若通过打包 `.app` 启动，且 `~/Library/Application Support/微信数据工作台/` 下尚无配置，
     但检测到本机历史开发目录（如 `~/local-wechat-extractor` 或 `~/Documents/github/local-wechat-extractor`）
     中已存在 `config.json` 或已解密库，则继续原地使用老目录，不搬迁、不覆盖、不丢任何数据，
     显式修复时将解析指针记录在 Application Support 下。
3. 开发态与测试态 100% 兼容：
   - 若设置了环境变量 `WECHAT_WORKBENCH_DATA_DIR`，优先使用该目录；
   - 若直接从 Git 仓库运行 `python3 cli.py`（非 `.app/Contents/Resources/workbench_core`），默认继续使用仓库根目录。
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Optional

APP_SUPPORT_FOLDER_NAME = "微信数据工作台"
WORKBENCH_VERSION = "2.2.2"
WORKBENCH_BUILD = "6"
BUNDLED_RUNTIME_MARKER = ".bundled_app_runtime"
DATA_POINTER_FILENAME = "data_root_pointer.json"
ENV_STATE_FILENAME = "env.json"
FDA_GRANT_STATE_FILENAME = "fda_grant_state.json"


def resolve_user_home(user_home: Optional[str] = None) -> Path:
    if user_home and str(user_home).strip():
        return Path(str(user_home).strip()).expanduser()
    env_home = os.environ.get("WECHAT_REAL_USER_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser()
    return Path.home()


def default_app_support_dir(user_home: Optional[str] = None) -> Path:
    home = resolve_user_home(user_home)
    return home / "Library" / "Application Support" / APP_SUPPORT_FOLDER_NAME


def read_env_state(user_home: Optional[str] = None) -> dict:
    """读取桌面壳维护的 env.json。"""
    try:
        value = json.loads((default_app_support_dir(user_home) / ENV_STATE_FILENAME).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def workbench_port(default: int = 28765) -> int:
    try:
        port = int(os.environ.get("WECHAT_WORKBENCH_PORT", ""))
    except ValueError:
        return default
    return port if 0 < port <= 65535 else default


def is_bundled_app_runtime(code_root: Path) -> bool:
    root = Path(code_root).resolve()
    if (root / BUNDLED_RUNTIME_MARKER).exists():
        return True
    posix_path = root.as_posix()
    return ".app/Contents/Resources/workbench_core" in posix_path


def is_configured_config_dict(obj: object) -> bool:
    """判断解析后的 config.json 字典是否包含有效已配置账号（兼容旧单账号与多账号钥匙串 Schema v2）。"""
    if not isinstance(obj, dict):
        return False
    accounts = obj.get("accounts")
    if isinstance(accounts, dict) and accounts:
        for acct_key, acct_val in accounts.items():
            if not isinstance(acct_val, dict):
                continue
            wxid = str(acct_val.get("wxid") or acct_key or "").strip()
            db_path = str(acct_val.get("dbPath") or "").strip()
            key_storage = str(acct_val.get("keyStorage") or "").strip()
            key_service = str(acct_val.get("keyService") or "").strip()
            inline_key = str(acct_val.get("decryptKey") or "").strip()
            if wxid and (inline_key or key_storage in ("keychain", "config_0600") or key_service or db_path):
                return True
    legacy_wxid = str(obj.get("myWxid") or "").strip()
    legacy_key = str(obj.get("decryptKey") or "").strip()
    legacy_db = str(obj.get("dbPath") or "").strip()
    return bool(legacy_wxid and (legacy_key or legacy_db))


def _has_existing_workbench_data(directory: Path) -> bool:
    try:
        if not directory.is_dir():
            return False
        cfg_file = directory / "config.json"
        if cfg_file.is_file():
            try:
                parsed = json.loads(cfg_file.read_text(encoding="utf-8"))
                if is_configured_config_dict(parsed):
                    return True
            except Exception:
                # 即使 JSON 存在轻微格式问题，只要非空也保留老目录供用户/修复流程处理，绝不静默切走丢数据
                if cfg_file.stat().st_size > 2:
                    return True
        dec = directory / "decrypted"
        if dec.exists() and any(dec.glob("*.db")):
            return True
        accts_dir = directory / "accounts"
        if accts_dir.is_dir() and any(accts_dir.iterdir()):
            return True
    except OSError:
        return False
    return False


def save_data_root_pointer(pointer_file: Path, data_root: Path) -> None:
    pointer_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = json.dumps({"data_root": str(data_root), "mode": "healed"}, ensure_ascii=False) + "\n"
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=pointer_file.parent, delete=False) as handle:
            tmp = Path(handle.name)
            handle.write(payload)
        os.replace(tmp, pointer_file)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def resolve_data_root(
    code_root: Optional[Path] = None,
    user_home: Optional[str] = None,
) -> Path:
    """解析当前运行实例应当读写的配置与解密数据根目录。"""
    env_cfg = os.environ.get("WECHAT_CONFIG_PATH", "").strip()
    if env_cfg:
        return Path(env_cfg).expanduser().parent

    env_data = os.environ.get("WECHAT_WORKBENCH_DATA_DIR", "").strip()
    if env_data:
        return Path(env_data).expanduser()

    resolved_code = (
        Path(code_root).resolve()
        if code_root is not None
        else Path(__file__).resolve().parent.parent
    )

    app_support = default_app_support_dir(user_home)
    pointer_file = app_support / DATA_POINTER_FILENAME
    env_root = read_env_state(user_home).get("data_root")
    try:
        pointer = json.loads(pointer_file.read_text(encoding="utf-8"))
        saved_root = pointer.get("data_root") if isinstance(pointer, dict) else None
    except (OSError, ValueError):
        saved_root = None

    saved_path = Path(saved_root).expanduser() if isinstance(saved_root, str) and saved_root.strip() else None
    if isinstance(env_root, str) and env_root.strip():
        env_path = Path(env_root).expanduser()
        if _has_existing_workbench_data(env_path) or saved_path is None or not _has_existing_workbench_data(saved_path):
            return env_path
    if saved_path is not None and _has_existing_workbench_data(saved_path):
        return saved_path

    if not is_bundled_app_runtime(resolved_code):
        return resolved_code

    if _has_existing_workbench_data(app_support):
        return app_support

    # 3. 打包版 .app 无环境变量时自识别老用户历史开发目录（与 Swift WorkbenchDataRootResolver 同一规则）
    if os.environ.get("WECHAT_SKIP_LEGACY_DEV_PROBE", "").strip() != "1":
        home = resolve_user_home(user_home)
        legacy_candidates = [
            home / "local-wechat-extractor",
            home / "Documents" / "github" / "local-wechat-extractor",
        ]
        for cand in legacy_candidates:
            if _has_existing_workbench_data(cand):
                return cand

    return app_support


def record_fda_granted_marker(user_home: Optional[str] = None) -> None:
    """当只读确认『完全磁盘访问权限』已生效时，在 Application Support 记录非敏感标记，用于后续升级后识别权限失效。"""
    import time

    marker = default_app_support_dir(user_home) / FDA_GRANT_STATE_FILENAME
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"ever_granted": True, "updated_at": int(time.time())}) + "\n"
        tmp = marker.with_name(f".{marker.name}.tmp.{os.getpid()}")
        tmp.write_text(payload, encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, marker)
        os.chmod(marker, 0o600)
    except OSError:
        pass


def has_ever_granted_fda_or_configured(
    config_path: Optional[Path] = None,
    user_home: Optional[str] = None,
) -> bool:
    """判断该机器此前是否已成功授过磁盘权限或完成过配置（用于识别软件重装/升级后 TCC 开关看似开着实则失效）。"""
    marker = default_app_support_dir(user_home) / FDA_GRANT_STATE_FILENAME
    if marker.is_file():
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
            if data.get("ever_granted") is True:
                return True
        except Exception:
            pass

    if config_path is not None:
        cfg_p = Path(config_path)
        if cfg_p.is_file():
            return True
        dec_p = cfg_p.parent / "decrypted"
        try:
            if dec_p.is_dir() and any(dec_p.glob("*.db")):
                return True
        except OSError:
            pass
    return False
