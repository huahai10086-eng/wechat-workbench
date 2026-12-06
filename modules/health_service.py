"""Read-only observations behind the HTTP and MCP health snapshot."""
from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from modules.account_manager import (
    AccountManager,
    KeychainBackend,
    extract_base_wxid,
    resolve_default_config_path,
    resolve_default_decrypted_dir,
    resolve_default_exports_dir,
)
from modules.data_paths import WORKBENCH_VERSION, default_app_support_dir, read_env_state, workbench_port
from modules.key_manager import (
    check_lldb_status,
    detect_logged_in_wechat_account,
    discover_wechat_accounts,
    evaluate_account_key_coverage,
    inspect_wechat_app,
    probe_fda_state,
)
from modules.user_messages import contract_actions, explain

FDA_ERROR_CODES = {"missing": "FDA_DENIED", "mismatch": "FDA_MISMATCH"}
DEVTOOLS_SETTINGS = "x-apple.systempreferences:com.apple.preference.security?Privacy_DevTools"


def _mtime(path: Path) -> Optional[datetime]:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).astimezone()
    except OSError:
        return None


def _sync_time(value: str, directory: Path) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value).astimezone()
    except (TypeError, ValueError):
        return _mtime(directory / "session.db")


def _count_messages(directory: Path) -> int:
    """Count using the existing index, with read-only shard counts as a fallback."""
    index = directory / ".msg_index.sqlite"
    if index.is_file():
        try:
            with closing(sqlite3.connect(index.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
                return int(conn.execute("SELECT COUNT(*) FROM messages_fts_rowid").fetchone()[0])
        except sqlite3.Error:
            pass

    count = 0
    for db_file in directory.glob("message_*.db"):
        try:
            with closing(sqlite3.connect(db_file.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
                rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name GLOB 'Msg_*'")
                for (name,) in rows:
                    quoted_name = name.replace('"', '""')
                    count += int(conn.execute(f'SELECT COUNT(*) FROM "{quoted_name}"').fetchone()[0])
        except sqlite3.Error:
            continue
    return count


def _fault(code: str, *, wxid: str = "", **ctx: Any) -> dict:
    message = explain(code, ctx)
    return {
        "code": message["code"],
        "state": message["level"],
        "title": message["title"],
        "detail": message["detail"],
        "actions": contract_actions(message["actions"], wxid=wxid),
    }


def _action(kind: str, label: str, **fields: Any) -> dict:
    return {"kind": kind, "label": label, **fields}


def _signature_status(signing: dict, app: dict, fda_state: str) -> dict:
    if app.get("installed") and not app.get("signature_valid"):
        return _fault("SIGNATURE_CHANGED")
    if fda_state == "mismatch":
        return {"state": "warn", "title": "签名变化，需重新授权", "code": "FDA_MISMATCH"}
    if signing.get("changed_since_last_run") is True and fda_state != "ok":
        return {"state": "warn", "title": "工作台已更新，可以重新检测权限",
                "actions": [_action("retry", "重新检测权限")]}
    if not (signing.get("team_id") or signing.get("cdhash")):
        return {"state": "unknown", "title": "检测中"}
    return {"state": "ok", "title": "版本校验通过"}


def build_health_object(
    *,
    config_path: Optional[Path] = None,
    base_decrypted_dir: Optional[Path] = None,
    base_exports_dir: Optional[Path] = None,
    user_home: Optional[str] = None,
    service_port: Optional[int] = None,
    service_running: bool = False,
    last_sync_error: str = "",
    sync_updated_at: str = "",
    keychain_backend: Optional[KeychainBackend] = None,
) -> dict:
    now = datetime.now().astimezone()
    checked_at = now.isoformat(timespec="seconds")
    cfg = Path(config_path or resolve_default_config_path(user_home=user_home))
    dec_dir = Path(base_decrypted_dir or resolve_default_decrypted_dir(user_home=user_home))
    exports_dir = Path(base_exports_dir or resolve_default_exports_dir(user_home=user_home))
    shell_env = read_env_state(user_home)
    signing = shell_env.get("signing")
    signing = signing if isinstance(signing, dict) else {}
    raw_port = shell_env.get("port")
    default_port = raw_port if type(raw_port) is int and 0 < raw_port <= 65535 else 28765
    port = service_port or workbench_port(default_port)

    manager = AccountManager(
        config_path=cfg, base_decrypted_dir=dec_dir, base_exports_dir=exports_dir,
        keychain_backend=keychain_backend, read_only=True,
    )
    state = manager.load_state()
    active_wxid = manager.resolve_current_account_wxid(state)
    active = manager.resolve_account_record(_preloaded_state=state)
    public = manager.list_accounts_public(_preloaded_state=state)
    public_by_id = {account["wxid"]: account for account in public["accounts"]}
    active_public = public_by_id.get(active_wxid, {})
    active_nick = active_public.get("nickname") or ""
    active_dec_dir = Path(active.get("decryptedDir") or dec_dir)
    db_path = active.get("dbPath")
    source = Path(db_path).expanduser() if db_path else None
    fda_state = probe_fda_state(user_home, signing=signing)
    lldb = check_lldb_status()
    app = inspect_wechat_app()
    last_sync = _sync_time(sync_updated_at or active_public.get("last_sync_at", ""), active_dec_dir)
    has_history = any((active_dec_dir / name).is_file() for name in ("session.db", "contact.db", "message_0.db"))

    disk = discover_wechat_accounts(source) if fda_state not in FDA_ERROR_CODES else []
    login = (
        detect_logged_in_wechat_account(accounts=disk)
        if fda_state not in FDA_ERROR_CODES else {}
    )
    login_wxid = login.get("logged_in_wxid", "")
    login_nick = public_by_id.get(login_wxid, {}).get("nickname") or login.get("logged_in_nickname", "")
    disk_accounts = []
    for item in disk:
        wxid = item["myWxid"]
        info = public_by_id.get(wxid, {})
        mtime = item.get("latestMtime")
        disk_accounts.append({
            "wxid": wxid,
            "nickname": info.get("nickname", ""),
            "alias": info.get("alias", ""),
            "last_db_write_at": datetime.fromtimestamp(mtime).astimezone().isoformat(timespec="seconds") if mtime else "",
        })

    if fda_state in FDA_ERROR_CODES:
        wechat = {"state": "unknown", "title": "检测中"}
    elif not login_wxid:
        wechat = _fault("NO_WECHAT_LOGIN", has_local_history=has_history)
    elif active_wxid and extract_base_wxid(login_wxid) != extract_base_wxid(active_wxid):
        wechat = _fault("ACCOUNT_MISMATCH", wxid=login_wxid)
        if not any(extract_base_wxid(wxid) == extract_base_wxid(login_wxid) for wxid in public_by_id):
            wechat["actions"] = [_action("get_key", "连接当前微信号", wxid=login_wxid)]
    elif not active_wxid:
        wechat = {"state": "warn", "title": "微信已登录，等你连接工作台",
                  "actions": [_action("get_key", "连接当前微信号", wxid=login_wxid)]}
    else:
        wechat = {"state": "ok", "title": "工作台与微信账号一致"}
    wechat.update(
        app_signature_ok=bool(app.get("signature_valid")),
        version=str(app.get("version") or ""),
        logged_in_wxid=login_wxid, logged_in_nickname=login_nick, accounts_on_disk=disk_accounts,
    )

    bundle = manager.resolve_account_secret(active_wxid, _preloaded_state=state).get("secret") or {}
    saved_key = bundle.get("decryptKey")
    storage = source / active_wxid / "db_storage" if source and active_wxid else None
    covers, total = 0, 0
    if not saved_key:
        key = _fault("KEY_ABSENT", wxid=active_wxid or login_wxid)
    elif fda_state == "ok" and storage and storage.is_dir():
        coverage = evaluate_account_key_coverage(storage, saved_key, salt_keys=bundle.get("dbSaltKeys"))
        covers, total = coverage["covers_dbs"], coverage["total_dbs"]
        if not coverage["valid"]:
            key = _fault("KEY_ABSENT", wxid=active_wxid)
        elif coverage["partial"]:
            key = _fault("KEY_PARTIAL", wxid=active_wxid, covers_dbs=covers, total_dbs=total)
        else:
            key = {"state": "ok", "title": "钥匙已配置"}
    else:
        key = {"state": "unknown", "title": "钥匙已保存，等待检测覆盖范围"}
    key_time = _mtime(cfg) if saved_key else None
    key.update(obtained_at=key_time.isoformat(timespec="seconds") if key_time else "",
               covers_dbs=covers, total_dbs=total)

    if fda_state in FDA_ERROR_CODES:
        permissions = _fault(FDA_ERROR_CODES[fda_state], fda_status="unauthorized")
    elif fda_state == "unknown":
        permissions = {"state": "unknown", "title": "检测中",
                       "actions": [_action("retry", "重新检测权限")]}
    else:
        permissions = {"state": "ok", "title": "完全磁盘访问已开启"}
    permissions.update(fda_state=fda_state, full_disk_access=fda_state == "ok",
                       developer_tools=bool(lldb.get("lldb_ready") and lldb.get("devtools_enabled")))

    sync_error = last_sync_error
    if not cfg.parent.is_dir() and cfg.parent != default_app_support_dir(user_home):
        sync_error = sync_error or "DATA_ROOT_NOT_FOUND"
    if sync_error:
        sync = _fault(sync_error)
    elif not last_sync:
        sync = {"state": "unknown", "title": "等待首次同步"}
    elif now - last_sync > timedelta(hours=24):
        sync = {"state": "warn", "title": "超过一天未同步"}
    else:
        sync = {"state": "ok", "title": f"{last_sync:%H:%M} 同步成功"}
    sync_time = last_sync.isoformat(timespec="seconds") if last_sync else ""
    sync.update(last_success_at=sync_time, last_error=sync_error,
                messages=_count_messages(active_dec_dir) if has_history else 0)

    service = {
        "state": "ok" if service_running else "unknown",
        "title": f"服务运行中 · {port}" if service_running else "检测中",
        "port": port,
        "pid": os.getpid() if service_running else 0,
    }
    signature = _signature_status(signing, app, fda_state)
    signature["changed_since_last_run"] = signing.get("changed_since_last_run") is True
    dimensions = {
        "wechat": wechat, "key": key, "permissions": permissions, "service": service,
        "sync": sync, "signing": signature,
    }
    priority = [permissions, sync, wechat, key, signature, service]
    rank = {"error": 3, "warn": 2, "unknown": 1, "ok": 0}
    worst = max(priority, key=lambda dimension: rank[dimension["state"]])
    title = worst["title"]
    if worst["state"] == "ok":
        title = f"已就绪 · 数据更新 {last_sync:%H:%M}" if last_sync else "已就绪"
    return {
        "version": WORKBENCH_VERSION,
        "data_root": str(cfg.parent),
        "active_account": {
            "wxid": active_wxid, "nickname": active_nick,
            "alias": active_public.get("alias", ""), "pinned": bool(state.get("pinned") or state.get("userSelectedAccount")),
            "last_sync_at": sync_time,
        },
        "summary": {"state": worst["state"], "title": title, "updated_at": checked_at},
        **{name: {**value, "checked_at": checked_at} for name, value in dimensions.items()},
    }


def build_preflight_checks(preflight: dict, signing: dict) -> list[dict]:
    permissions = preflight["permissions"]
    lldb = preflight["lldb"]
    fda_state = permissions["fda_state"]
    if fda_state in FDA_ERROR_CODES:
        fda = _fault(FDA_ERROR_CODES[fda_state], fda_status="unauthorized")
    elif fda_state == "unknown":
        fda = {"state": "warn", "title": "暂未确认完全磁盘访问权限",
               "actions": [_action("retry", "重新检测权限")]}
    else:
        fda = {"state": "ok", "title": "完全磁盘访问已开启"}
    devtools = (
        {"state": "ok", "title": "开发者工具已授权"} if permissions.get("devtools_enabled")
        else {"state": "warn", "title": "开发者工具待授权",
              "actions": [_action("open_settings", "打开开发者工具设置", url=DEVTOOLS_SETTINGS)]}
    )
    login = (
        {"state": "ok", "title": "微信已登录"} if preflight.get("wechat_logged_in")
        else {"state": "warn", "title": "授权后检测微信登录状态"} if fda_state in FDA_ERROR_CODES
        else _fault("NO_WECHAT_LOGIN")
    )
    target = preflight.get("recommended_wxid")
    account = next((item for item in preflight.get("accounts", []) if item["myWxid"] == target), {})
    if account.get("key_partial"):
        key = _fault("KEY_PARTIAL", covers_dbs=account.get("covers_dbs"), total_dbs=account.get("total_dbs"))
    elif account.get("key_valid") or (not target and preflight.get("config_ready")):
        key = {"state": "ok", "title": "钥匙已配置"}
    else:
        key = _fault("KEY_ABSENT")
    signature = _signature_status(signing, preflight["wechat_app"], fda_state)
    if signature["state"] == "unknown":
        signature = {"state": "warn", "title": "暂未读取到工作台版本校验记录"}
    checks = {
        "fda": fda,
        "devtools": devtools,
        "wechat_login": login,
        "key": key,
        "lldb": {"state": "ok", "title": "系统辅助组件已就绪"} if lldb.get("lldb_ready") else _fault("NO_LLDB"),
        "signature": signature,
    }
    return [
        {
            "id": check_id, **{k: v for k, v in item.items() if k != "actions"},
            "action": (item.get("actions") or [_action("none", "")])[0],
        }
        for check_id, item in checks.items()
    ]
