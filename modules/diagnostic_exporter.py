#!/usr/bin/env python3
"""
一键导出脱敏排障诊断包模块 (diagnostic_exporter)

严格遵循 `docs/故障态与引导规范.md` 第八章：
1. 生成 `工作台诊断-YYYYMMDD-HHMM.zip`（默认存至桌面，测试可指定 `out_dir`）；
2. 压缩包固定包含 5 份排障文件：
   - `health.json`（脱敏后的 `/api/health` 全量状态）
   - `app.log`（最近 2000 行运行日志，路径用户名替换为 `<user>`）
   - `keywizard-status.json`（最近一次取钥匙状态机轨迹）
   - `env.json`（data_root、端口、版本）
   - `sysinfo.txt`（macOS 版本、芯片架构、微信版本、SIP 状态、官方包 TeamIdentifier、工作台版本）
3. 严苛脱敏红线：
   - 剔除所有密钥字段（`decryptKey`、`dbSaltKeys`、`imageAesKey`、`imageXorKey` 等）；
   - 抹除一切 64 位十六进制串（确保解压后正则 `[0-9a-fA-F]{64}` 检索 100% 为空）；
   - 微信号、`wxid_*` 与大陆手机号仅保留前 4 位与后 2 位（如 `wxid***01`、`1380***99`）；
   - 本机用户名与 `/Users/<name>` 统一替换为 `/Users/<user>`；
   - 绝不读取任何聊天数据库表或消息正文。
"""
from __future__ import annotations

import getpass
import json
import os
import platform
import pwd
import re
import zipfile
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from modules.account_manager import resolve_default_config_path, resolve_default_exports_dir
from modules.data_paths import WORKBENCH_BUILD, WORKBENCH_VERSION, default_app_support_dir, read_env_state, resolve_user_home
from modules.health_service import build_health_object
from modules.key_manager import check_lldb_status, check_sip_status, inspect_hardware_and_os, inspect_wechat_app
from modules.user_messages import KNOWN_ERROR_CODES, normalize_error_code

_FORBIDDEN_SECRET_KEYS = frozenset(
    {
        "decryptkey",
        "dbsaltkeys",
        "imageaeskey",
        "imagexorkey",
        "manual_key_hex",
        "primary_key",
        "passphrase",
        "authpasswordhash",
        "authsalt",
        "aiapikey",
        "api_key",
        "token",
        "cookie",
        "secret",
    }
)

_LONG_HEX_RE = re.compile(r"[0-9a-fA-F]{32,}")
_WXID_RE = re.compile(r"\bwxid_[A-Za-z0-9_-]{3,64}\b")
_CN_PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d{9})(?!\d)")
_USERS_PATH_RE = re.compile(r"/Users/([^/\s\"'\\]+)")
_IDENTIFIER_FIELDS = {
    "wxid", "mywxid", "logged_in_wxid", "target_wxid", "configured_wxid",
    "current_account", "account", "alias", "phone", "mobile", "phone_number",
}
_LOG_METADATA = re.compile(
    r"\b\d{4}-\d\d-\d\d(?:[T ]\d\d:\d\d:\d\d(?:[+-]\d\d:\d\d)?)?\b"
    r"|\b(?:INFO|DEBUG|WARNING|ERROR|CRITICAL|PermissionError|FileNotFoundError|OperationalError|EPERM|EACCES|ENOENT)\b"
    r"|\b(?:GET|POST|HEAD|OPTIONS) /api/[a-z_/]+"
    r"|/Users/<user>/(?:Desktop|Documents|Library)\b"
)
_WIZARD_PHASES = {
    "preparing", "checking", "starting", "capturing", "waiting", "waiting_for_login",
    "waiting_enter_wechat", "waiting_relogin", "launching", "verifying", "saving", "syncing",
    "scanning", "captured_syncing",
    "staging_shadow", "cloning_shadow_home", "cleaning_shadow",
    "done", "error", "timeout", "canceled",
}
_WXKEY_PROFILES = {"wxkey_41", "wxkey_42"}


def mask_keep_4_2(token: str) -> str:
    """保留前 4 位 + `***` + 后 2 位（不足 7 位时保留前 2 位 + `***`）。"""
    s = str(token or "").strip()
    if not s:
        return ""
    if len(s) <= 6:
        return f"{s[:2]}***"
    return f"{s[:4]}***{s[-2:]}"


def _detect_local_usernames(user_home: Optional[str] = None) -> List[str]:
    names: List[str] = []
    try:
        home_p = resolve_user_home(user_home)
        if home_p.parent.name == "Users" and home_p.name:
            names.append(home_p.name)
    except Exception:
        pass
    for candidate in (
        os.environ.get("SUDO_USER", ""),
        os.environ.get("USER", ""),
        os.environ.get("LOGNAME", ""),
    ):
        c = str(candidate or "").strip()
        if c and c not in ("root", "<user>") and c not in names:
            names.append(c)
    try:
        gp = getpass.getuser()
        if gp and gp not in ("root", "<user>") and gp not in names:
            names.append(gp)
    except Exception:
        pass
    try:
        pw_name = pwd.getpwuid(os.getuid()).pw_name
        if pw_name and pw_name not in ("root", "<user>") and pw_name not in names:
            names.append(pw_name)
    except Exception:
        pass
    return [n for n in names if len(n) >= 2]


def redact_diagnostic_text(
    raw_text: str,
    usernames: Optional[Iterable[str]] = None,
    extra_identifiers: Optional[Iterable[str]] = None,
) -> str:
    """对任意文本执行全量脱敏（去 64 位 hex、去用户名、掩码 wxid/微信号/手机号）。"""
    text = str(raw_text or "")
    if not text:
        return ""

    # 1. 抹除所有 64 位十六进制及疑似长十六进制摘要/盐值
    text = _LONG_HEX_RE.sub("<redacted-hex>", text)

    # 2. 替换 /Users/<name> 与已知用户名
    text = _USERS_PATH_RE.sub("/Users/<user>", text)
    for uname in (usernames or []):
        if uname and uname != "<user>":
            text = text.replace(f"/Users/{uname}", "/Users/<user>")

    # 3. 掩码 wxid_* 与大陆 11 位手机号（保留前 4 后 2）
    text = _WXID_RE.sub(lambda m: mask_keep_4_2(m.group(0)), text)
    text = _CN_PHONE_RE.sub(lambda m: mask_keep_4_2(m.group(1)), text)

    # 4. 掩码已知自定义微信号 alias
    for ident in (extra_identifiers or []):
        clean_id = str(ident or "").strip()
        if len(clean_id) >= 5 and clean_id not in ("fixed-self-signed", "<user>"):
            text = text.replace(clean_id, mask_keep_4_2(clean_id))

    return text


def redact_diagnostic_structure(
    node: Any,
    usernames: Optional[Iterable[str]] = None,
    extra_identifiers: Optional[Iterable[str]] = None,
) -> Any:
    """递归清洗字典/列表中的敏感键名与敏感字符串。"""
    if isinstance(node, dict):
        cleaned: Dict[str, Any] = {}
        for k, v in node.items():
            k_str = str(k)
            k_low = k_str.lower()
            if k_low in _FORBIDDEN_SECRET_KEYS or "decrypt" in k_low and "key" in k_low or "salt_key" in k_low:
                continue
            if k_low in _IDENTIFIER_FIELDS and type(v) in (str, int):
                cleaned[k_str] = mask_keep_4_2(str(v))
                continue
            safe_key = redact_diagnostic_text(k_str, usernames, extra_identifiers)
            cleaned[safe_key] = redact_diagnostic_structure(v, usernames=usernames, extra_identifiers=extra_identifiers)
        return cleaned
    if isinstance(node, list):
        return [redact_diagnostic_structure(item, usernames=usernames, extra_identifiers=extra_identifiers) for item in node]
    if isinstance(node, str):
        return redact_diagnostic_text(node, usernames=usernames, extra_identifiers=extra_identifiers)
    if type(node) is int and _CN_PHONE_RE.fullmatch(str(node)):
        return mask_keep_4_2(str(node))
    return node


def _collect_recent_app_log_lines(
    data_root: Path,
    exports_dir: Path,
    user_home: Path,
    max_lines: int = 2000,
) -> str:
    """只读收集工作台自身运行日志最近 2000 行（不读任何聊天内容文件）。"""
    log_candidates = [
        data_root / "app.log",
        exports_dir / "app.log",
        default_app_support_dir(str(user_home)) / "app.log",
        user_home / "Library" / "Logs" / "WeChatWorkbench.log",
    ]
    collected: List[str] = []
    for lp in log_candidates:
        if lp.is_file():
            try:
                with lp.open(encoding="utf-8", errors="replace") as log:
                    collected.extend(line.rstrip("\r\n") for line in deque(log, maxlen=max_lines))
                break
            except OSError:
                continue
    if not collected:
        now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        collected = [
            f"[{now_iso}] WeChat Data Workbench v{WORKBENCH_VERSION} (build {WORKBENCH_BUILD}) diagnostic snapshot",
            f"[{now_iso}] No standalone app.log errors recorded; see health.json and keywizard-status.json.",
        ]
    return "\n".join(collected[-max_lines:]) + "\n"


def _safe_log(raw: str, usernames: List[str], identifiers: List[str]) -> str:
    # Only export diagnostic metadata from each line, since error text can quote a message.
    lines = []
    masked = {mask_keep_4_2(value) for value in identifiers}
    for line in raw.splitlines()[-2000:]:
        redacted = redact_diagnostic_text(line, usernames, identifiers)
        fields = _LOG_METADATA.findall(redacted)
        fields.extend(re.findall(r"(?:wxid|1[3-9]\d{2})\*\*\*[A-Za-z0-9]{2}\b", redacted))
        fields.extend(value for value in sorted(masked) if value and value in redacted)
        lines.append(" ".join(dict.fromkeys(fields)) if fields else "[已隐藏日志正文]")
    return "\n".join(lines) + "\n"


def _safe_wizard_event(event: dict) -> dict:
    safe = {}
    phase = event.get("phase")
    if isinstance(phase, str) and phase in _WIZARD_PHASES:
        safe["phase"] = phase
    code = event.get("code") or event.get("error_code")
    if isinstance(code, str) and normalize_error_code(code) in KNOWN_ERROR_CODES:
        safe["code"] = normalize_error_code(code)
    profile = event.get("wxkey_profile")
    if isinstance(profile, str) and profile in _WXKEY_PROFILES:
        safe["wxkey_profile"] = profile
    for key in ("timestamp", "deadline_epoch", "remaining_seconds", "candidates_count", "verified_dbs_count", "rollback_confirmed", "elapsed_seconds", "shadow_pid", "needs_manual_enter_click"):
        value = event.get(key)
        if type(value) in (int, float, bool):
            safe[key] = value
    return safe


def export_diagnostic_bundle(
    out_dir: Optional[Path] = None,
    config_path: Optional[Path] = None,
    user_home: Optional[str] = None,
    health_override: Optional[Dict[str, Any]] = None,
    extra_log_lines: Optional[List[str]] = None,
    now_dt: Optional[datetime] = None,
    exports_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """生成一键脱敏排障诊断包 `工作台诊断-YYYYMMDD-HHMM.zip` 并返回文件路径与摘要。"""
    home_path = resolve_user_home(user_home)
    eff_now = now_dt or datetime.now().astimezone()
    eff_cfg = (
        Path(config_path)
        if config_path is not None
        else resolve_default_config_path(user_home=str(home_path))
    )
    data_root = eff_cfg.parent
    exports_dir = exports_dir or (
        data_root / "exports"
        if config_path is not None
        else resolve_default_exports_dir(user_home=str(home_path))
    )

    target_dir = Path(out_dir).expanduser() if out_dir is not None else (home_path / "Desktop")
    target_dir.mkdir(parents=True, exist_ok=True)

    ts_stamp = eff_now.strftime("%Y%m%d-%H%M")
    usernames = _detect_local_usernames(str(home_path))
    extra_aliases: List[str] = []
    if eff_cfg.is_file():
        try:
            raw_cfg = json.loads(eff_cfg.read_text(encoding="utf-8"))
            if isinstance(raw_cfg, dict):
                accounts = raw_cfg.get("accounts")
                for rec in [raw_cfg, *(accounts.values() if isinstance(accounts, dict) else [])]:
                    if isinstance(rec, dict):
                        for field in ("alias", "wxid", "myWxid", "baseWxid"):
                            identifier = rec.get(field)
                            if isinstance(identifier, str) and len(identifier) >= 5:
                                extra_aliases.append(identifier)
        except Exception:
            pass

    # 1. health.json
    raw_health = (
        dict(health_override)
        if health_override is not None
        else build_health_object(config_path=eff_cfg, user_home=str(home_path))
    )
    clean_health = redact_diagnostic_structure(raw_health, usernames=usernames, extra_identifiers=extra_aliases)
    health_json_txt = redact_diagnostic_text(
        json.dumps(clean_health, ensure_ascii=False, indent=2) + "\n",
        usernames=usernames,
        extra_identifiers=extra_aliases,
    )

    # 2. app.log (最近 2000 行)
    raw_log = _collect_recent_app_log_lines(data_root, exports_dir, home_path, max_lines=2000)
    if extra_log_lines:
        merged_lines = (raw_log.splitlines() + [str(x) for x in extra_log_lines])[-2000:]
        raw_log = "\n".join(merged_lines) + "\n"
    clean_log_txt = _safe_log(raw_log, usernames, extra_aliases)

    # 3. keywizard-status.json
    kw_candidates = [
        exports_dir / "keywizard-status.json",
        data_root / "exports" / "keywizard-status.json",
    ]
    raw_kw: Dict[str, Any] = {"events": [], "note": "尚未执行过取钥匙向导"}
    for kw_p in kw_candidates:
        if kw_p.is_file():
            try:
                parsed_kw = json.loads(kw_p.read_text(encoding="utf-8"))
                if isinstance(parsed_kw, dict):
                    events = parsed_kw.get("events")
                    if isinstance(events, list):
                        raw_kw = {"events": [_safe_wizard_event(event) for event in events[-60:] if isinstance(event, dict)]}
                    break
            except Exception:
                continue
    clean_kw = redact_diagnostic_structure(raw_kw, usernames=usernames, extra_identifiers=extra_aliases)
    kw_json_txt = redact_diagnostic_text(
        json.dumps(clean_kw, ensure_ascii=False, indent=2) + "\n",
        usernames=usernames,
        extra_identifiers=extra_aliases,
    )

    # 4. env.json
    raw_env = {
        "data_root": str(data_root),
        "port": int((raw_health.get("service") or {}).get("port") or 28765),
        "version": WORKBENCH_VERSION,
        "build": WORKBENCH_BUILD,
    }
    shell_env = read_env_state(user_home=str(home_path))
    if isinstance(shell_env.get("signing"), dict):
        signing = shell_env["signing"]
        raw_env["signing"] = {k: signing[k] for k in ("team_id", "cdhash", "changed_since_last_run") if k in signing}
    clean_env = redact_diagnostic_structure(raw_env, usernames=usernames, extra_identifiers=extra_aliases)
    env_json_txt = redact_diagnostic_text(
        json.dumps(clean_env, ensure_ascii=False, indent=2) + "\n",
        usernames=usernames,
        extra_identifiers=extra_aliases,
    )

    # 5. sysinfo.txt
    hw = inspect_hardware_and_os()
    wx_app = inspect_wechat_app()
    sip = check_sip_status()
    lldb = check_lldb_status()
    sysinfo_lines = [
        f"Workbench Version: {WORKBENCH_VERSION} (build {WORKBENCH_BUILD})",
        f"Exported At: {eff_now.isoformat(timespec='seconds')}",
        f"macOS Version: {hw.get('macos_version', '')} ({platform.platform()})",
        f"Hardware Model: {hw.get('model') or 'Unknown'}",
        f"Architecture: {hw.get('arch') or platform.machine()} (arm64={hw.get('is_apple_silicon', False)})",
        f"WeChat Installed: {wx_app.get('installed', False)}",
        f"WeChat Version: {wx_app.get('version', '')} (build {wx_app.get('build', '')})",
        f"WeChat TeamIdentifier: {wx_app.get('team_identifier', '')} (official_valid={wx_app.get('signature_valid', False)})",
        f"SIP Disabled: {sip.get('sip_disabled', False)}",
        f"LLDB Ready: {lldb.get('lldb_ready', False)} (devtools_enabled={lldb.get('devtools_enabled', False)})",
        "Privacy Redaction: 64-hex stripped, keys excluded, chat bodies excluded, user paths masked.",
    ]
    sysinfo_txt = redact_diagnostic_text(
        "\n".join(sysinfo_lines) + "\n",
        usernames=usernames,
        extra_identifiers=extra_aliases,
    )

    files_map = {
        "health.json": health_json_txt,
        "app.log": clean_log_txt,
        "keywizard-status.json": kw_json_txt,
        "env.json": env_json_txt,
        "sysinfo.txt": sysinfo_txt,
    }

    sequence = 1
    while True:
        suffix = "" if sequence == 1 else f"-{sequence}"
        zip_path = target_dir / f"工作台诊断-{ts_stamp}{suffix}.zip"
        try:
            fd = os.open(zip_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            break
        except FileExistsError:
            sequence += 1
    try:
        with os.fdopen(fd, "wb") as output, zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for arcname, content in files_map.items():
                zf.writestr(arcname, _LONG_HEX_RE.sub("<redacted-hex>", content).encode("utf-8"))
    except Exception:
        zip_path.unlink(missing_ok=True)
        raise

    return {
        "status": "ok",
        "zip_path": str(zip_path),
        "file_name": zip_path.name,
        "files": list(files_map.keys()),
        "exported_at": eff_now.isoformat(timespec="seconds"),
    }
