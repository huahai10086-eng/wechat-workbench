#!/usr/bin/env python3
"""
wxkey 独立子进程取钥编排入口 (wxkey_subprocess)

职责:
1. 按客户端版本号自动选择 4.1.10+ (`wxkey_41` 单主密钥极速收敛) 与 4.2+ (`wxkey_42` 强制容器克隆 + 多主密钥全分片收敛) 档位。
2. 串联 `WxkeyShadowStateMachine`（独立副本 + APFS 轻量容器克隆 + 强制回滚清理）与 `wxkey_crypto_helper` (arm64 CommonCrypto Page-1 HMAC 校验)。
3. 子进程 CLI 模式强制要求 `--result-fd <fd>`（拒绝 fd<=2 的标准流），所有密钥材料仅经由父子进程间内存匿名管道传递，
   绝不写入任何临时 JSON 文件、绝不存储用户密码、绝不在 stdout/stderr 打印任何密钥字符。
"""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import pwd
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from vendor.wcdb_key_tool import wcdb_key_tool_macos as wcdb_tool
from vendor.wxkey.shadow_workspace import (
    ShadowPrepareTimeout,
    WxkeyShadowStateMachine,
    default_cmd_runner,
    default_shadow_root,
    is_offline_only,
)

OFFICIAL_WECHAT_IDENTIFIER = "com.tencent.xinWeChat"
OFFICIAL_WECHAT_TEAM_ID = "5A4RE8SF68"
HELPER_BIN = Path(__file__).resolve().parent / "wxkey_crypto_helper"


def parse_version_tuple(version_str: str) -> Tuple[int, int, int]:
    nums = [int(x) for x in re.findall(r"\d+", str(version_str or ""))[:3]]
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


def select_wxkey_profile(version_str: str) -> Dict[str, Any]:
    """根据微信客户端版本自动选择 wxkey 执行档位（覆盖 4.1.10+ 与 4.2+ 两档）。"""
    ver = parse_version_tuple(version_str)
    if ver >= (4, 2, 0):
        return {
            "profile": "wxkey_42",
            "version_tuple": ver,
            "require_shadow_home": True,
            "stop_on_first_master": False,
            "settle_seconds": 2.5,
            "reason": "WeChat >= 4.2.0 启用强制隔离数据目录克隆与多数据库分片全盐值收敛",
        }
    return {
        "profile": "wxkey_41",
        "version_tuple": ver,
        "require_shadow_home": False,
        "stop_on_first_master": True,
        "settle_seconds": 0.5,
        "reason": "WeChat 4.1.10 ~ 4.1.x 启用隔离副本与单主密钥离线全量扩展早停",
    }


def check_official_bundle_signature(
    app_path: Path,
    cmd_runner: Callable[[List[str]], subprocess.CompletedProcess] = default_cmd_runner,
) -> Tuple[bool, str, str]:
    """只读检查客户端包体版本号与腾讯官方正版签名 (TeamIdentifier=5A4RE8SF68)。返回 (is_official, version, detail)。"""
    app_p = Path(app_path)
    info_plist = app_p / "Contents/Info.plist"
    if not app_p.exists() or not info_plist.exists():
        return (False, "", f"未找到微信客户端包体: {app_p}")

    version = ""
    try:
        pl = plistlib.loads(info_plist.read_bytes())
        version = str(pl.get("CFBundleShortVersionString") or "")
    except Exception as exc:
        return (False, "", f"读取 Info.plist 失败: {exc}")

    proc = cmd_runner(["/usr/bin/codesign", "-dv", str(app_p)])
    out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    id_m = re.search(r"^Identifier=(.+)$", out, re.MULTILINE)
    team_m = re.search(r"^TeamIdentifier=(.+)$", out, re.MULTILINE)
    sig_m = re.search(r"^Signature=(.+)$", out, re.MULTILINE)
    ident = id_m.group(1).strip() if id_m else ""
    team = team_m.group(1).strip() if team_m else ""
    sig_kind = sig_m.group(1).strip() if sig_m else ""

    if sig_kind == "adhoc" or (team and team != OFFICIAL_WECHAT_TEAM_ID):
        return (
            False,
            version,
            f"检测到微信客户端非腾讯官方签名 (TeamIdentifier={team or 'adhoc'})，拒绝基于被篡改客户端创建副本，请先重装官方原版微信。",
        )
    if ident == OFFICIAL_WECHAT_IDENTIFIER and team == OFFICIAL_WECHAT_TEAM_ID:
        return (True, version, f"腾讯官方原版签名完好 (TeamIdentifier={OFFICIAL_WECHAT_TEAM_ID})")
    return (False, version, f"无法确认官方微信签名标识 (Identifier={ident}, TeamIdentifier={team})")


def verify_and_derive_with_arm64_helper(
    candidate_hex: str,
    db_files: list,
    salt_to_dbs: dict,
    mode: str = "auto",
) -> Tuple[Dict[str, str], str]:
    """优先通过原生 arm64 wxkey_crypto_helper 在匿名管道中完成 SQLCipher 4 Page-1 校验与全库派生。
    返回 ({salt_hex: enc_key_hex}, matched_mode)。
    """
    cand_clean = str(candidate_hex or "").strip().lower()
    if len(cand_clean) != 64 or not all(c in "0123456789abcdef" for c in cand_clean):
        return ({}, "")

    if HELPER_BIN.is_file() and os.access(HELPER_BIN, os.X_OK):
        # 每个不同 salt 仅取 1 个代表库第 1 页送入管道，避免重复 PBKDF2 开销
        seen_salts: set[str] = set()
        lines = [mode, cand_clean]
        for rel, _path, _sz, salt_hex, page1 in db_files:
            if salt_hex in seen_salts:
                continue
            seen_salts.add(salt_hex)
            lines.append(f"{rel}\t{page1.hex()}")
        stdin_text = "\n".join(lines) + "\n"

        proc = subprocess.run(
            [str(HELPER_BIN), "verify-page1"],
            input=stdin_text,
            capture_output=True,
            text=True,
            timeout=30.0,
            check=False,
        )
        if proc.returncode == 0 and (proc.stdout or "").strip():
            out_map: Dict[str, str] = {}
            matched_mode = ""
            for row in (proc.stdout or "").splitlines():
                parts = row.strip().split("\t")
                if len(parts) == 4:
                    _rel, s_hex, k_hex, m_kind = parts
                    if len(s_hex) == 32 and len(k_hex) == 64:
                        out_map[s_hex.lower()] = k_hex.lower()
                        if not matched_mode:
                            matched_mode = m_kind
            if out_map:
                return (out_map, matched_mode)

    # 纯 Python 回退路径
    cand_bytes = bytes.fromhex(cand_clean)
    if mode in ("auto", "enc_key"):
        enc_hits: Dict[str, str] = {}
        for _rel, _path, _sz, salt_hex, page1 in db_files:
            if salt_hex not in enc_hits and wcdb_tool.verify_enc_key(cand_bytes, page1):
                enc_hits[salt_hex] = cand_clean
        if enc_hits:
            return (enc_hits, "enc_key")

    if mode in ("auto", "password"):
        pw_hits = wcdb_tool.derive_keys_from_passphrase(cand_bytes, db_files, salt_to_dbs)
        if pw_hits:
            return (pw_hits, "password")

    return ({}, "")


def _write_status_safe(
    status_file: Optional[Path],
    phase: str,
    message: str,
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    if status_file is None:
        return
    target = Path(status_file)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        payload: Dict[str, Any] = {
            "phase": phase,
            "message": message,
            "timestamp": time.time(),
        }
        if extra:
            payload.update(extra)
        tmp = target.with_name(f".{target.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
        os.chmod(target, 0o600)
    except OSError:
        return
    _append_wizard_history(target.parent / "keywizard-status.json", payload)


_HISTORY_DROP_KEYS = ("decryptKey", "dbSaltKeys", "manual_key_hex", "primary_key", "salt_keys")


def _append_wizard_history(hist_file: Path, payload: Dict[str, Any]) -> None:
    """把影子流程各阶段（复制应用 / 克隆数据 / 等进入微信 / 清理）也追加进诊断轨迹 keywizard-status.json，
    否则诊断包里只看得到 preparing 和最终 error，看不出卡在哪一步。只写阶段名与数字字段，不含任何密钥。"""
    try:
        hist_obj: Dict[str, Any] = {"events": []}
        if hist_file.is_file():
            try:
                old = json.loads(hist_file.read_text(encoding="utf-8"))
                if isinstance(old, dict) and isinstance(old.get("events"), list):
                    hist_obj["events"] = list(old["events"])[-59:]
            except (OSError, ValueError):
                hist_obj["events"] = []
        safe_ev = {k: v for k, v in payload.items() if k not in _HISTORY_DROP_KEYS}
        hist_obj["events"].append(safe_ev)
        hist_obj["latest"] = safe_ev
        hist_obj["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        tmp = hist_file.with_name(f".{hist_file.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps(hist_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, hist_file)
    except OSError:
        pass


def execute_wxkey_capture(
    account_root: Path,
    wechat_app_path: Path = Path("/Applications/WeChat.app"),
    shadow_root: Optional[Path] = None,
    user_home: Optional[Path] = None,
    requested_profile: str = "auto",
    timeout: int = 300,
    status_file: Optional[Path] = None,
    official_checker: Optional[Callable[[Path], Tuple[bool, str, str]]] = None,
    cmd_runner: Callable[[List[str]], subprocess.CompletedProcess] = default_cmd_runner,
    stop_official_fn: Optional[Callable[[], bool]] = None,
    reopen_official_fn: Optional[Callable[[], None]] = None,
    candidate_provider: Optional[Callable[[Path, Optional[Path], Dict[str, Any]], List[str]]] = None,
    state_history_out: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """执行免关 SIP 影子副本 + 克隆容器取钥核心流程（内存返回，零密钥落盘）。"""
    acct_root = Path(account_root)
    db_storage = acct_root / "db_storage"
    db_files, salt_to_dbs = wcdb_tool.collect_db_files(str(db_storage))
    if not db_files:
        raise RuntimeError(f"在 {db_storage} 未找到可校验的加密数据库文件")

    resolved_home = Path(user_home) if user_home is not None else Path(wcdb_tool.resolve_real_user_home())
    managed_shadow_root = Path(shadow_root) if shadow_root is not None else default_shadow_root(resolved_home)
    boundary = resolved_home if shadow_root is None else None

    checker_3 = official_checker or (lambda p: check_official_bundle_signature(p, cmd_runner=cmd_runner))
    is_off_ok, detected_ver, off_detail = checker_3(Path(wechat_app_path))
    if not is_off_ok:
        raise PermissionError(off_detail)

    if requested_profile in ("wxkey_41", "wxkey_42"):
        base_prof = select_wxkey_profile("4.2.0" if requested_profile == "wxkey_42" else "4.1.15")
        base_prof["detected_version"] = detected_ver
    else:
        base_prof = select_wxkey_profile(detected_ver)
        base_prof["detected_version"] = detected_ver

    profile_name = base_prof["profile"]
    live_mode = (candidate_provider is None) and (not is_offline_only())

    def _default_stop_official() -> bool:
        if not live_mode:
            return False
        pids = wcdb_tool.find_wechat_pids()
        if not pids:
            return False
        subprocess.run(["/usr/bin/killall", "WeChat"], capture_output=True, timeout=3.0, check=False)
        for _ in range(12):
            if not wcdb_tool.find_wechat_pids():
                return True
            time.sleep(0.25)
        subprocess.run(["/usr/bin/killall", "-9", "WeChat"], capture_output=True, timeout=3.0, check=False)
        return True

    def _default_reopen_official() -> None:
        if not live_mode:
            return
        try:
            real_user = os.environ.get("SUDO_USER", "").strip()
            if real_user and real_user != "root" and os.geteuid() == 0:
                uid = pwd.getpwnam(real_user).pw_uid
                subprocess.Popen(
                    ["/bin/launchctl", "asuser", str(uid), "/usr/bin/open", "-a", str(wechat_app_path)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                subprocess.Popen(
                    ["/usr/bin/open", "-a", str(wechat_app_path)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except Exception:
            pass

    flow_started = time.monotonic()

    def _phase_hook(state_name: str, msg: str) -> None:
        phase_map = {
            "staging_shadow_app": "staging_shadow",
            "cloning_shadow_home": "cloning_shadow_home",
            "cleaning_shadow": "cleaning_shadow",
        }
        mapped = phase_map.get(state_name)
        if mapped:
            _write_status_safe(
                status_file,
                mapped,
                msg,
                {"wxkey_profile": profile_name, "elapsed_seconds": round(time.monotonic() - flow_started, 1)},
            )

    machine = WxkeyShadowStateMachine(
        source_app_path=Path(wechat_app_path),
        account_root=acct_root,
        shadow_root=managed_shadow_root,
        official_checker=lambda p: (checker_3(p)[0], checker_3(p)[2]),
        require_shadow_home=bool(base_prof["require_shadow_home"]),
        base_boundary=boundary,
        cmd_runner=cmd_runner,
        stop_official_wechat=stop_official_fn or _default_stop_official,
        reopen_official_wechat=reopen_official_fn or _default_reopen_official,
        on_phase=_phase_hook,
    )

    merged_salt_keys: Dict[str, str] = {}
    primary_key: str = ""
    checked_candidates: set[str] = set()

    def _ingest_candidates(cands: List[str]) -> bool:
        nonlocal primary_key
        for raw_c in cands:
            ch = str(raw_c or "").strip().lower()
            if not ch or ch in checked_candidates or len(ch) != 64:
                continue
            checked_candidates.add(ch)
            hit_map, matched_mode = verify_and_derive_with_arm64_helper(
                ch, db_files, salt_to_dbs, mode="auto"
            )
            if hit_map:
                if not primary_key:
                    primary_key = ch if matched_mode == "password" else next(iter(hit_map.values()))
                merged_salt_keys.update(hit_map)
        if base_prof["stop_on_first_master"] and merged_salt_keys:
            return len(merged_salt_keys) >= len(salt_to_dbs) or bool(primary_key)
        return bool(salt_to_dbs) and len(merged_salt_keys) >= len(salt_to_dbs)

    def _capture_action(shadow_app: Path, shadow_home: Optional[Path]) -> List[str]:
        if candidate_provider is not None:
            now_ts = time.time()
            _write_status_safe(
                status_file,
                "waiting_relogin",
                "👀 请看屏幕最前面那个微信窗口：若自动进入聊天将自动完成；若停在登录页请点「进入微信」（原版微信零改动）！",
                {
                    "timeout_seconds": int(timeout),
                    "deadline_epoch": now_ts + int(timeout),
                    "waiting_started_epoch": now_ts,
                    "wxkey_profile": profile_name,
                    "shadow_app_path": str(shadow_app),
                    "needs_manual_enter_click": profile_name == "wxkey_42",
                },
            )
            raw_list = list(candidate_provider(shadow_app, shadow_home, base_prof) or [])
            _ingest_candidates(raw_list)
            return raw_list

        wait_state: Dict[str, Any] = {
            "started_ts": time.time(),
            "total_sec": int(timeout),
            "last_pid": None,
            "manual_switched": (profile_name == "wxkey_42"),
        }

        def _emit_waiting_status(deadline_ts: float, total_sec: int, shadow_pid: Optional[int], manual_click: bool) -> None:
            if manual_click:
                msg = (
                    "👉 请看屏幕最前面那个微信窗口：点击里面的绿色按钮「进入微信」"
                    "（若显示的不是当前微信号，先点下方「切换账号」；若手机弹出确认框请点确认登录）！"
                )
            else:
                msg = (
                    "👀 请看屏幕最前面那个微信窗口：正在自动进入聊天；"
                    "若窗口停在登录确认页，不用等，直接点击「进入微信」即可！"
                )
            extra_payload: Dict[str, Any] = {
                "timeout_seconds": total_sec,
                "deadline_epoch": deadline_ts,
                "waiting_started_epoch": wait_state["started_ts"],
                "wxkey_profile": profile_name,
                "shadow_app_path": str(shadow_app),
                "needs_manual_enter_click": bool(manual_click),
            }
            if shadow_pid is not None and shadow_pid > 0:
                extra_payload["shadow_pid"] = int(shadow_pid)
            _write_status_safe(status_file, "waiting_relogin", msg, extra_payload)

        def _notify_waiting(deadline_ts: float, total_sec: int) -> None:
            wait_state["started_ts"] = time.time()
            wait_state["total_sec"] = int(total_sec)
            _emit_waiting_status(deadline_ts, int(total_sec), None, bool(wait_state["manual_switched"]))

        def _handle_poll_tick(elapsed_sec: float, deadline_ts: float, shadow_pid: Optional[int]) -> None:
            pid_changed = (shadow_pid is not None and shadow_pid != wait_state["last_pid"])
            switched_now = False
            if elapsed_sec >= 20.0 and not wait_state["manual_switched"]:
                wait_state["manual_switched"] = True
                switched_now = True
            if pid_changed or switched_now:
                if shadow_pid is not None:
                    wait_state["last_pid"] = shadow_pid
                _emit_waiting_status(
                    deadline_ts,
                    int(wait_state["total_sec"]),
                    wait_state["last_pid"],
                    bool(wait_state["manual_switched"]),
                )

        real_user = os.environ.get("SUDO_USER", "").strip()
        raw_list = wcdb_tool.capture_multi_passphrases_lldb_42(
            timeout=timeout,
            settle_seconds=float(base_prof["settle_seconds"]),
            launch_user=real_user,
            wechat_app_path=str(shadow_app),
            child_home=str(shadow_home) if shadow_home is not None else None,
            launch_under_lldb=True,
            stop_on_first_hit=False,
            on_waiting_login=_notify_waiting,
            is_complete=_ingest_candidates,
            on_poll_tick=_handle_poll_tick,
        )
        _ingest_candidates(raw_list)
        return raw_list

    try:
        captured_raw = machine.execute(_capture_action)
    finally:
        if state_history_out is not None:
            state_history_out.extend(machine.history)

    if not captured_raw:
        raise wcdb_tool.CaptureTimeoutError(
            "未能在倒计时内从影子微信获取密钥（临时副本与克隆目录已全部自动清理）；若窗口停在登录界面，请点击「进入微信」并在手机确认登录后重试。"
        )

    if not primary_key or not merged_salt_keys:
        # 若用户在影子微信实际登录确认的是本机另一个账号：自动扫描同容器兄弟账号目录匹配并归档，不报错中断
        parent_xf = acct_root.parent
        matched_other_root: Optional[Path] = None
        if parent_xf.is_dir():
            for sib in sorted(parent_xf.iterdir(), key=lambda p: p.name):
                if sib == acct_root or sib.is_symlink() or not sib.is_dir():
                    continue
                sib_storage = sib / "db_storage"
                if not sib_storage.is_dir():
                    continue
                sib_dbs, sib_salts = wcdb_tool.collect_db_files(str(sib_storage))
                if not sib_dbs:
                    continue
                sib_merged: Dict[str, str] = {}
                sib_primary = ""
                for raw_c in captured_raw:
                    ch = str(raw_c or "").strip().lower()
                    if len(ch) != 64:
                        continue
                    h_map, m_mode = verify_and_derive_with_arm64_helper(
                        ch, sib_dbs, sib_salts, mode="auto"
                    )
                    if h_map:
                        if not sib_primary:
                            sib_primary = ch if m_mode == "password" else next(iter(h_map.values()))
                        sib_merged.update(h_map)
                if sib_primary and sib_merged:
                    matched_other_root = sib
                    primary_key = sib_primary
                    merged_salt_keys = sib_merged
                    salt_to_dbs = sib_salts
                    break

        if not primary_key or not merged_salt_keys:
            raise RuntimeError(
                "从影子微信捕获的派生参数未能通过本地数据库第 1 页 HMAC 校验（临时副本与克隆目录已安全清理，原版微信未受影响）。"
            )
        return {
            "status": "ok",
            "wxkey_profile": profile_name,
            "detected_version": detected_ver,
            "primary_key": primary_key,
            "salt_keys": merged_salt_keys,
            "covered_salts": len(merged_salt_keys),
            "total_salts": len(salt_to_dbs),
            "matched_wxid": matched_other_root.name if matched_other_root else acct_root.name,
            "matched_account_root": str(matched_other_root) if matched_other_root else str(acct_root),
            "switched_from_selected": matched_other_root is not None,
            "shadow_cleaned": True,
        }

    return {
        "status": "ok",
        "wxkey_profile": profile_name,
        "detected_version": detected_ver,
        "primary_key": primary_key,
        "salt_keys": merged_salt_keys,
        "covered_salts": len(merged_salt_keys),
        "total_salts": len(salt_to_dbs),
        "matched_wxid": acct_root.name,
        "matched_account_root": str(acct_root),
        "switched_from_selected": False,
        "shadow_cleaned": True,
    }


def _cli_main() -> int:
    ap = argparse.ArgumentParser(description="wxkey isolated subprocess runner (pipe-FD IPC only)")
    ap.add_argument("--account-root", required=True, help="账号目录 .../xwechat_files/<wxid>")
    ap.add_argument("--wechat-app", default="/Applications/WeChat.app", help="官方原版微信 App 路径")
    ap.add_argument("--shadow-root", default="", help="可选受控影子工作目录")
    ap.add_argument("--user-home", default="", help="真实用户家目录")
    ap.add_argument("--profile", choices=["auto", "wxkey_41", "wxkey_42"], default="auto")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--status-file", default="")
    ap.add_argument(
        "--result-fd",
        type=int,
        required=True,
        help="父进程匿名管道写端 FD (>2)，密钥仅写入该内存管道，绝不输出到 stdout/stderr 或磁盘文件",
    )
    ap.add_argument(
        "--mock-candidates-fd",
        type=int,
        default=-1,
        help="仅用于离线单元测试：从匿名管道 FD 读取模拟候选密钥列表",
    )
    ap.add_argument(
        "--sandbox-unverified-app",
        action="store_true",
        help="仅在 WECHAT_KEY_OFFLINE_ONLY=1 离线沙盒测试中允许模拟测试包体",
    )
    args = ap.parse_args()

    if args.result_fd <= 2:
        print("[-] 拒绝使用标准流 (fd<=2) 传输密钥结果，必须传入专用匿名管道 FD", file=sys.stderr)
        return 2

    mock_provider = None
    if args.mock_candidates_fd > 2:
        with os.fdopen(args.mock_candidates_fd, "r", encoding="utf-8") as m_fh:
            mock_data = json.loads(m_fh.read() or "[]")
        mock_provider = lambda _app, _home, _prof: list(mock_data)

    checker_fn = None
    if args.sandbox_unverified_app:
        if not is_offline_only():
            print("[-] --sandbox-unverified-app 仅允许在 WECHAT_KEY_OFFLINE_ONLY=1 下使用", file=sys.stderr)
            return 2

        def _sandbox_chk(app_p: Path) -> Tuple[bool, str, str]:
            pl = plistlib.loads((app_p / "Contents/Info.plist").read_bytes())
            ver = str(pl.get("CFBundleShortVersionString") or "4.2.0")
            return (True, ver, "sandbox_official_ok")

        checker_fn = _sandbox_chk

    try:
        res = execute_wxkey_capture(
            account_root=Path(args.account_root),
            wechat_app_path=Path(args.wechat_app),
            shadow_root=Path(args.shadow_root) if args.shadow_root else None,
            user_home=Path(args.user_home) if args.user_home else None,
            requested_profile=args.profile,
            timeout=args.timeout,
            status_file=Path(args.status_file) if args.status_file else None,
            official_checker=checker_fn,
            candidate_provider=mock_provider,
        )
        with os.fdopen(args.result_fd, "w", encoding="utf-8") as out_fh:
            out_fh.write(json.dumps(res, ensure_ascii=False))
            out_fh.flush()
        # 标准错误仅打印完全脱敏的统计摘要
        print(
            f"[wxkey-subprocess] profile={res['wxkey_profile']} salts={res['covered_salts']}/{res['total_salts']} shadow_cleaned=True",
            file=sys.stderr,
        )
        return 0
    except wcdb_tool.CaptureTimeoutError as exc:
        err_payload = {"status": "error", "error_code": "CAPTURE_TIMEOUT", "error": str(exc)}
        try:
            with os.fdopen(args.result_fd, "w", encoding="utf-8") as out_fh:
                out_fh.write(json.dumps(err_payload, ensure_ascii=False))
        except OSError:
            pass
        print(f"[wxkey-subprocess] timeout: {exc}", file=sys.stderr)
        return 2
    except ShadowPrepareTimeout as exc:
        err_payload = {"status": "error", "error_code": "SHADOW_PREPARE_TIMEOUT", "error": str(exc)}
        try:
            with os.fdopen(args.result_fd, "w", encoding="utf-8") as out_fh:
                out_fh.write(json.dumps(err_payload, ensure_ascii=False))
        except OSError:
            pass
        print(f"[wxkey-subprocess] shadow prepare timeout: {exc}", file=sys.stderr)
        return 1
    except PermissionError as exc:
        err_payload = {"status": "error", "error_code": "PERMISSION_DENIED", "error": str(exc)}
        try:
            with os.fdopen(args.result_fd, "w", encoding="utf-8") as out_fh:
                out_fh.write(json.dumps(err_payload, ensure_ascii=False))
        except OSError:
            pass
        print(f"[wxkey-subprocess] permission denied: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        err_payload = {"status": "error", "error_code": "WXKEY_FAILED", "error": str(exc)}
        try:
            with os.fdopen(args.result_fd, "w", encoding="utf-8") as out_fh:
                out_fh.write(json.dumps(err_payload, ensure_ascii=False))
        except OSError:
            pass
        print(f"[wxkey-subprocess] error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(_cli_main())
