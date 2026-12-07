#!/usr/bin/env python3
"""
本机微信数据库密钥管理与同步编排模块 (KeyManager)

职责：
1. 纯只读前置环境诊断（微信安装版本、腾讯官方代码签名完整性护栏、SIP 状态、本机账号目录探测、当前密钥就绪度）。
2. 复用 MIT 开源实现 `vendor.wcdb_key_tool.wcdb_key_tool_macos`（上游 TANGandXUE/wcdb-key-tool）
   及兼容 `pandorafuture/wx-cli` 本地缓存与离线图片密钥推导公式，按安全分级获取/导入密钥。
3. 校验本地数据库第 1 页 HMAC-SHA512 后，按现有 `config.json` 格式原子写入（权限 0600，保留原件备份），
   并无缝衔接 `SyncEngine.sync(force=True)` 生成解密副本。

安全红线：
- 日常运行 100% 保持官方正版签名 (TeamIdentifier=5A4RE8SF68)；<=4.1.x 不改签名，>=4.2 仅在 APFS 克隆备份保护下临时加 get-task-allow 约 1 分钟，取完或任何一步失败立刻秒还原官方备份并校验 5A4RE8SF68。
- 严禁向微信注入第三方 dylib/Frida。
- 微信源库全程只读，绝不写入。
- 绝不在返回值、标准输出、异常信息或普通文档中输出任何密钥明文或片段。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import plistlib
import pwd
import re
import shutil
import signal
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import sys
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from decryptor import WeChatDecryptor
from modules.account_manager import (
    AccountManager,
    KeychainBackend,
    persist_captured_account_credentials,
    resolve_default_config_path,
)
from modules.data_paths import (
    has_ever_granted_fda_or_configured,
    read_env_state,
    record_fda_granted_marker,
)
from modules.media_decoder import MediaDecoder
from modules.sync_engine import SyncEngine
from vendor.wcdb_key_tool import wcdb_key_tool_macos as wcdb_tool
from vendor.wxkey.kvcomm_image import derive_image_keys_via_kvcomm
from vendor.wxkey.shadow_workspace import ShadowPrepareTimeout
from vendor.wxkey.wxkey_subprocess import execute_wxkey_capture

OFFICIAL_WECHAT_IDENTIFIER = "com.tencent.xinWeChat"
OFFICIAL_WECHAT_TEAM_ID = "5A4RE8SF68"

CORE_DB_CANDIDATES = [
    "session/session.db",
    "contact/contact.db",
    "message/message_0.db",
    "favorite/favorite.db",
    "sns/sns.db",
]


def _resolve_target_owner(reference_path: Path) -> Optional[Tuple[int, int]]:
    """当在 sudo/root 提权子进程中运行时，定位真实桌面用户的 (uid, gid) 以便归还派生文件属主。"""
    if os.geteuid() != 0:
        return None
    sudo_user = os.environ.get("SUDO_USER", "").strip()
    if sudo_user and sudo_user != "root":
        try:
            pw = pwd.getpwnam(sudo_user)
            return (pw.pw_uid, pw.pw_gid)
        except KeyError:
            pass
    try:
        st = reference_path.stat()
        if st.st_uid != 0:
            return (st.st_uid, st.st_gid)
    except OSError:
        pass
    return None


def _chown_if_needed(path: Path, owner: Optional[Tuple[int, int]]) -> None:
    if owner is None or not path.exists():
        return
    uid, gid = owner
    try:
        os.chown(path, uid, gid)
        if path.is_dir():
            for child in path.rglob("*"):
                try:
                    os.chown(child, uid, gid)
                except OSError:
                    pass
    except OSError:
        pass


def _is_offline_only() -> bool:
    return os.environ.get("WECHAT_KEY_OFFLINE_ONLY", "").strip().lower() in ("1", "true", "yes")


def parse_version_tuple(version_str: str) -> Tuple[int, int, int]:
    parts = [int(x) for x in re.findall(r"\d+", str(version_str or ""))[:3]]
    while len(parts) < 3:
        parts.append(0)
    return (parts[0], parts[1], parts[2])


def resolve_default_mode(wechat_app_info: Dict[str, Any]) -> str:
    """根据本机微信客户端版本决定默认取钥匙路线（主线统一走免关 SIP 独立副本 wxkey）：
    - WeChat >= 4.1.10（含 4.2+，或未识别版本）：走 `wxkey`（独立临时副本，不关 SIP、不改官方微信签名；
      按版本在内部再细分 wxkey_41 / wxkey_42）
    - WeChat 4.0.x ~ 4.1.9 旧版：走 `scan`（只读内存扫描，旧版密钥仍驻留内存）

    已弃用（仅旧系统手动兜底，不再作为任何版本的默认）：
    - `lldb_42`：4.2+ 临时重签路线。在 macOS 15/26/27 上 SIP 开启时 LLDB 无法附加（实测证伪），
      仅供 macOS 14 及以下旧系统在 wxkey 走不通时手动选择。
    - `lldb`：4.1.10+ 免重签退出重登捕获，需关 SIP，仅手动兜底。
    """
    if not wechat_app_info.get("installed"):
        return "wxkey"
    ver_str = str(wechat_app_info.get("version") or "").strip()
    if not ver_str:
        return "wxkey"
    ver = parse_version_tuple(ver_str)
    if (4, 0, 0) <= ver < (4, 1, 10):
        return "scan"
    return "wxkey"


def resolve_wxkey_mode(wechat_app_info: Dict[str, Any]) -> str:
    """根据微信客户端版本自动选择免关 SIP 第二路径 (wxkey) 的具体执行档位：
    - WeChat >= 4.2.0：走 `wxkey_42`（独立调试副本 + 强制隔离容器目录克隆 + 多主密钥/全分片盐值覆盖）
    - WeChat 4.1.10 ~ 4.1.x（或更早/未知版本）：走 `wxkey_41`（独立调试副本 + 按需容器克隆 + 单主密钥离线全库派生早停）
    """
    if not wechat_app_info.get("installed"):
        return "wxkey_41"
    ver_str = str(wechat_app_info.get("version") or "").strip()
    if not ver_str:
        return "wxkey_41"
    if parse_version_tuple(ver_str) >= (4, 2, 0):
        return "wxkey_42"
    return "wxkey_41"


def default_backup_app_path(wechat_app_path: Path = Path("/Applications/WeChat.app")) -> Path:
    app_p = Path(wechat_app_path)
    return app_p.parent / f".{app_p.stem}.official_backup.app"


def write_status_event(
    status_file: Optional[Path],
    phase: str,
    message: str,
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    """向受控状态文件原子写入向导阶段进度（权限 0600，绝不含任何密钥信息），并同步追加轨迹至 keywizard-status.json。"""
    if status_file is None:
        return
    target = Path(status_file)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        owner = _resolve_target_owner(target.parent)
        now_ts = time.time()
        payload: Dict[str, Any] = {
            "phase": phase,
            "message": message,
            "timestamp": now_ts,
            "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        if extra:
            payload.update(extra)
        if payload.get("deadline_epoch") is not None and "remaining_seconds" not in payload:
            try:
                payload["remaining_seconds"] = max(0, int(round(float(payload["deadline_epoch"]) - now_ts)))
            except Exception:
                pass
        payload.setdefault("candidates_count", int(payload.get("salt_key_count") or 0))
        payload.setdefault("verified_dbs_count", int(payload.get("synced_count") or 0))
        if phase in ("timeout", "error", "canceled"):
            payload.setdefault("rollback_confirmed", True)
            payload.setdefault("rollback_notice", "临时文件已清理，官方微信已重新打开，原版状态未改动")

        # 原子写入实时单帧文件
        tmp = target.with_name(f".{target.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.chmod(tmp, 0o600)
        _chown_if_needed(tmp, owner)
        os.replace(tmp, target)
        os.chmod(target, 0o600)
        _chown_if_needed(target, owner)

        # 同步维护脱敏轨迹文件 keywizard-status.json（供一键导出诊断包读取，严格剥离任何长十六进制）
        hist_file = target.parent / "keywizard-status.json"
        hist_obj: Dict[str, Any] = {"updated_at": payload["checked_at"], "events": []}
        if hist_file.is_file() and phase != "preparing":
            try:
                old = json.loads(hist_file.read_text(encoding="utf-8"))
                if isinstance(old, dict) and isinstance(old.get("events"), list):
                    hist_obj["events"] = list(old["events"])[-59:]
            except Exception:
                hist_obj["events"] = []
        safe_ev = {
            k: v
            for k, v in payload.items()
            if k not in ("decryptKey", "dbSaltKeys", "manual_key_hex", "primary_key")
        }
        hist_obj["events"].append(safe_ev)
        hist_obj["latest"] = safe_ev
        hist_tmp = hist_file.with_name(f".{hist_file.name}.tmp.{os.getpid()}")
        hist_tmp.write_text(json.dumps(hist_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.chmod(hist_tmp, 0o600)
        _chown_if_needed(hist_tmp, owner)
        os.replace(hist_tmp, hist_file)
        os.chmod(hist_file, 0o600)
        _chown_if_needed(hist_file, owner)
    except OSError:
        pass


def inspect_wechat_app(wechat_app_path: Path = Path("/Applications/WeChat.app")) -> Dict[str, Any]:
    """只读检查本机微信客户端安装状态、版本号与腾讯官方代码签名完整性。"""
    app_path = Path(wechat_app_path)
    info_plist = app_path / "Contents" / "Info.plist"
    offline_default = _is_offline_only() and app_path == Path("/Applications/WeChat.app")
    if offline_default or not app_path.exists() or not info_plist.exists():
        return {
            "installed": False,
            "path": str(app_path),
            "version": "",
            "build": "",
            "identifier": "",
            "team_identifier": "",
            "signature_valid": False,
            "signature_tampered": False,
            "signature_detail": "未在 /Applications/WeChat.app 检测到微信客户端",
            "is_4_1_10_plus": False,
            "is_4_2_plus": False,
        }

    version = ""
    build = ""
    try:
        pl = plistlib.loads(info_plist.read_bytes())
        version = str(pl.get("CFBundleShortVersionString") or "")
        build = str(pl.get("CFBundleVersion") or "")
    except Exception as exc:
        return {
            "installed": True,
            "path": str(app_path),
            "version": "",
            "build": "",
            "identifier": "",
            "team_identifier": "",
            "signature_valid": False,
            "signature_tampered": False,
            "signature_detail": f"读取微信 Info.plist 失败: {exc}",
            "is_4_1_10_plus": False,
            "is_4_2_plus": False,
        }

    sig_valid = False
    sig_tampered = False
    sig_detail = ""
    ident = ""
    team = ""
    try:
        proc = subprocess.run(
            ["/usr/bin/codesign", "-dv", str(app_path)],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        id_match = re.search(r"^Identifier=(.+)$", out, re.MULTILINE)
        team_match = re.search(r"^TeamIdentifier=(.+)$", out, re.MULTILINE)
        sig_match = re.search(r"^Signature=(.+)$", out, re.MULTILINE)

        ident = id_match.group(1).strip() if id_match else ""
        team = team_match.group(1).strip() if team_match else ""
        sig_kind = sig_match.group(1).strip() if sig_match else ""

        if sig_kind == "adhoc" or (team and team != OFFICIAL_WECHAT_TEAM_ID):
            sig_tampered = True
            sig_detail = (
                f"检测到微信客户端签名已被篡改 (TeamIdentifier={team or 'adhoc'})！"
                "使用重签名版微信极易触发异常封号，已禁止在此客户端上提取密钥，请先重新安装腾讯官方原版微信。"
            )
        elif ident == OFFICIAL_WECHAT_IDENTIFIER and team == OFFICIAL_WECHAT_TEAM_ID:
            sig_valid = True
            sig_detail = f"腾讯官方原版签名完好 (TeamIdentifier={OFFICIAL_WECHAT_TEAM_ID})"
        else:
            sig_detail = f"未能确认微信签名标识 (Identifier={ident}, TeamIdentifier={team})"
    except Exception as exc:
        sig_detail = f"调用 codesign 检查失败: {exc}"

    ver_tuple = parse_version_tuple(version)
    return {
        "installed": True,
        "path": str(app_path),
        "version": version,
        "build": build,
        "identifier": ident,
        "team_identifier": team,
        "is_v4": ver_tuple[0] >= 4,
        "is_4_1_10_plus": ver_tuple >= (4, 1, 10),
        "is_4_2_plus": ver_tuple >= (4, 2, 0),
        "signature_valid": sig_valid,
        "signature_tampered": sig_tampered,
        "signature_detail": sig_detail,
    }


def _default_cmd_runner(cmd: List[str], timeout: float = 60.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _with_privilege_if_needed(cmd: List[str], target_path: Path) -> List[str]:
    """当进程尚未提权且目标目录不可写时前置 sudo -n；root 或本地沙盒测试目录直接执行。"""
    if os.geteuid() == 0:
        return cmd
    check_target = target_path if target_path.exists() else target_path.parent
    if os.access(check_target, os.W_OK) and os.access(target_path.parent, os.W_OK):
        return cmd
    return ["/usr/bin/sudo", "-n", *cmd]


def _terminate_wechat_processes() -> None:
    """平滑终止正在运行的微信进程，确保备份、临时重签或还原官方包体时无残留进程句柄。"""
    if _is_offline_only():
        return
    try:
        subprocess.run(["/usr/bin/killall", "WeChat"], capture_output=True, timeout=3.0, check=False)
        for _ in range(12):
            if not wcdb_tool.find_wechat_pids():
                return
            time.sleep(0.25)
        subprocess.run(["/usr/bin/killall", "-9", "WeChat"], capture_output=True, timeout=3.0, check=False)
    except Exception:
        pass


def prepare_temp_entitlements_plist(
    target_app: Path,
    ent_plist: Path,
    cmd_runner: Callable[[List[str]], subprocess.CompletedProcess] = _default_cmd_runner,
) -> Path:
    """导出目标 App 原有 entitlements，并通过 PlistBuddy 添加 com.apple.security.get-task-allow=true。"""
    export_res = cmd_runner(
        ["/usr/bin/codesign", "-d", "--entitlements", "-", "--xml", str(target_app)]
    )
    xml_text = (export_res.stdout or "").strip()
    if export_res.returncode != 0 or "<plist" not in xml_text:
        fallback_res = cmd_runner(
            ["/usr/bin/codesign", "-d", "--entitlements", ":-", str(target_app)]
        )
        if fallback_res.returncode != 0:
            err_msg = (fallback_res.stderr or export_res.stderr or "codesign 导出失败").strip()
            raise RuntimeError(f"导出微信原有 entitlements 失败: {err_msg}")
        xml_text = (fallback_res.stdout or "").strip()

    idx = xml_text.find("<?xml")
    if idx >= 0:
        xml_text = xml_text[idx:]
    elif "<plist" in xml_text:
        xml_text = xml_text[xml_text.find("<plist") :]
    else:
        xml_text = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0">\n<dict/>\n</plist>\n'
        )

    ent_plist.parent.mkdir(parents=True, exist_ok=True)
    ent_plist.write_text(xml_text, encoding="utf-8")
    os.chmod(ent_plist, 0o600)

    plist_buddy = "/usr/libexec/PlistBuddy"
    # 移除与本地临时测试签名冲突的 developer.team-identifier，保留 app-sandbox 等原有权限以防 SIP 下启动报 137
    cmd_runner([plist_buddy, "-c", "Delete :com.apple.developer.team-identifier", str(ent_plist)])

    set_res = cmd_runner(
        [plist_buddy, "-c", "Set :com.apple.security.get-task-allow true", str(ent_plist)]
    )
    if set_res.returncode != 0:
        add_res = cmd_runner(
            [plist_buddy, "-c", "Add :com.apple.security.get-task-allow bool true", str(ent_plist)]
        )
        if add_res.returncode != 0:
            err_msg = (add_res.stderr or add_res.stdout or set_res.stderr or "").strip()
            raise RuntimeError(f"PlistBuddy 写入 get-task-allow 失败: {err_msg}")

    return ent_plist


def _is_official_wechat_signature(info: Dict[str, Any]) -> bool:
    if not info.get("signature_valid"):
        return False
    team = str(info.get("team_identifier") or "").strip()
    if team and team != OFFICIAL_WECHAT_TEAM_ID:
        return False
    detail = str(info.get("signature_detail") or "")
    return (team == OFFICIAL_WECHAT_TEAM_ID) or (OFFICIAL_WECHAT_TEAM_ID in detail)


def restore_official_wechat_bundle(
    wechat_app_path: Path = Path("/Applications/WeChat.app"),
    backup_app_path: Optional[Path] = None,
    inspector: Callable[[Path], Dict[str, Any]] = inspect_wechat_app,
    kill_running: bool = True,
    process_killer: Callable[[], None] = _terminate_wechat_processes,
    cmd_runner: Callable[[List[str]], subprocess.CompletedProcess] = _default_cmd_runner,
) -> Dict[str, Any]:
    """将临时重签的 WeChat.app 立即原子还原为 APFS 官方备份，并严格校验 TeamIdentifier=5A4RE8SF68。"""
    target_app = Path(wechat_app_path)
    backup_app = Path(backup_app_path) if backup_app_path is not None else default_backup_app_path(target_app)

    real_wechat = Path("/Applications/WeChat.app")
    if _is_offline_only() and str(target_app) == str(real_wechat):
        raise RuntimeError("WECHAT_KEY_OFFLINE_ONLY=1 已启用，严禁触碰真实 /Applications/WeChat.app")

    if not backup_app.exists():
        cur_info = inspector(target_app)
        if _is_official_wechat_signature(cur_info):
            return {
                "restored": True,
                "already_official": True,
                "team_identifier": OFFICIAL_WECHAT_TEAM_ID,
                "detail": cur_info.get("signature_detail", ""),
            }
        raise RuntimeError(f"未找到官方微信备份包 ({backup_app})，且当前客户端非官方签名。")

    bak_info = inspector(backup_app)
    if not _is_official_wechat_signature(bak_info):
        raise RuntimeError(f"备份包签名校验未通过，拒绝覆盖还原: {bak_info.get('signature_detail')}")

    if kill_running:
        process_killer()

    discard_path = target_app.parent / f".{target_app.stem}.discard_{os.getpid()}.app"
    if discard_path.exists():
        shutil.rmtree(discard_path, ignore_errors=True)

    moved_old = False
    try:
        if target_app.exists():
            os.rename(target_app, discard_path)
            moved_old = True
        os.rename(backup_app, target_app)
    except Exception as exc:
        if moved_old and not target_app.exists() and discard_path.exists():
            try:
                os.rename(discard_path, target_app)
            except OSError:
                pass
        raise RuntimeError(f"还原官方微信包体失败: {exc}") from exc
    finally:
        if discard_path.exists():
            shutil.rmtree(discard_path, ignore_errors=True)

    restored_info = inspector(target_app)
    if not _is_official_wechat_signature(restored_info):
        raise RuntimeError(
            f"还原后官方签名校验未通过 (期望 TeamIdentifier={OFFICIAL_WECHAT_TEAM_ID}): "
            f"{restored_info.get('signature_detail')}"
        )

    if inspector is inspect_wechat_app:
        verify_res = cmd_runner(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(target_app)])
        if verify_res.returncode != 0:
            v_err = (verify_res.stderr or verify_res.stdout or "").strip()
            raise RuntimeError(f"还原后 codesign 完整性深层校验未通过: {v_err}")

    return {
        "restored": True,
        "already_official": False,
        "team_identifier": OFFICIAL_WECHAT_TEAM_ID,
        "detail": restored_info.get("signature_detail", ""),
    }


class WeChat42BundleStateMachine:
    """微信 4.2+ 备份 → 临时重签(get-task-allow) → LLDB 登录捕获 → 秒还原官签 事务状态机。

    状态约束：一旦进入备份后阶段，无论导出 entitlements、PlistBuddy、codesign、xattr、
    LLDB 捕获、登录超时或信号中断哪一步失败，必进 restoring_official 回滚至官方备份并校验 5A4RE8SF68。
    """

    def __init__(
        self,
        wechat_app_path: Path = Path("/Applications/WeChat.app"),
        backup_app_path: Optional[Path] = None,
        status_file: Optional[Path] = None,
        inspector: Callable[[Path], Dict[str, Any]] = inspect_wechat_app,
        cmd_runner: Callable[[List[str]], subprocess.CompletedProcess] = _default_cmd_runner,
        process_killer: Callable[[], None] = _terminate_wechat_processes,
        kill_running: bool = True,
    ) -> None:
        self.target_app = Path(wechat_app_path)
        self.backup_app = (
            Path(backup_app_path) if backup_app_path is not None else default_backup_app_path(self.target_app)
        )
        self.status_file = status_file
        self.inspector = inspector
        self.cmd_runner = cmd_runner
        self.process_killer = process_killer
        self.kill_running = kill_running
        self.state = "idle"
        self.history: List[str] = ["idle"]

    def _transition(self, new_state: str) -> None:
        self.state = new_state
        self.history.append(new_state)

    def execute(self, capture_action: Callable[[Path], List[str]]) -> List[str]:
        real_wechat = Path("/Applications/WeChat.app")
        if _is_offline_only() and str(self.target_app) == str(real_wechat):
            raise RuntimeError("WECHAT_KEY_OFFLINE_ONLY=1 已启用，严禁触碰真实 /Applications/WeChat.app")

        # Step 0: 若上次异常中断遗留了完好官方备份，先自动回滚恢复官方签名
        if self.backup_app.exists() and _is_official_wechat_signature(self.inspector(self.backup_app)):
            self._transition("recovering_stale_backup")
            write_status_event(
                self.status_file,
                "restoring_signature",
                "检测到上次未还原的官方备份，正在先秒级恢复腾讯官方正版签名…",
            )
            restore_official_wechat_bundle(
                wechat_app_path=self.target_app,
                backup_app_path=self.backup_app,
                inspector=self.inspector,
                kill_running=self.kill_running,
                process_killer=self.process_killer,
                cmd_runner=self.cmd_runner,
            )

        self._transition("verifying_official")
        orig_info = self.inspector(self.target_app)
        if not _is_official_wechat_signature(orig_info):
            raise PermissionError(
                orig_info.get("signature_detail")
                or f"当前 WeChat.app 非腾讯官方正版签名 (TeamIdentifier={OFFICIAL_WECHAT_TEAM_ID})，拒绝执行临时重签流程，请先安装官方原版微信。"
            )

        # Step 1: 停止运行中的微信并执行 APFS 克隆备份 (cp -cR)
        self._transition("backing_up")
        write_status_event(
            self.status_file,
            "backing_up",
            "第 2/4 步：正在通过 APFS 克隆备份官方原版 WeChat.app（日常仍保官签）…",
        )
        if self.kill_running:
            self.process_killer()

        if self.backup_app.exists():
            shutil.rmtree(self.backup_app, ignore_errors=True)

        cp_cmd = _with_privilege_if_needed(
            ["/bin/cp", "-cR", str(self.target_app), str(self.backup_app)],
            self.backup_app,
        )
        cp_res = self.cmd_runner(cp_cmd)
        if cp_res.returncode != 0:
            err_out = (cp_res.stderr or cp_res.stdout or "").strip()
            if "operation not permitted" in err_out.lower():
                raise PermissionError(
                    "系统阻止克隆备份 /Applications/WeChat.app（Operation not permitted）。"
                    "请在「系统设置 → 隐私与安全性 → App 管理（及完全磁盘访问权限）」中允许「微信数据工作台」，然后重试。"
                )
            # 非 APFS 测试卷回退 cp -pR
            cp_fallback_cmd = _with_privilege_if_needed(
                ["/bin/cp", "-pR", str(self.target_app), str(self.backup_app)],
                self.backup_app,
            )
            cp_fallback = self.cmd_runner(cp_fallback_cmd)
            if cp_fallback.returncode != 0:
                shutil.rmtree(self.backup_app, ignore_errors=True)
                raise RuntimeError(f"克隆备份官方微信失败: {(cp_fallback.stderr or err_out).strip()}")

        bak_check = self.inspector(self.backup_app)
        if not _is_official_wechat_signature(bak_check):
            shutil.rmtree(self.backup_app, ignore_errors=True)
            raise RuntimeError(
                f"官方备份包签名核验失败，已中止且未改动原微信: {bak_check.get('signature_detail')}"
            )

        ent_plist = self.backup_app.parent / f".wx_entitlements_{os.getpid()}.plist"
        captured_candidates: List[str] = []
        restore_error: Optional[BaseException] = None

        in_main_thread = threading.current_thread() is threading.main_thread()
        old_sigint = None
        old_sigterm = None
        if in_main_thread:
            def _raise_interrupt(signum: int, _frame: Any) -> None:
                raise KeyboardInterrupt(f"收到中断信号 ({signum})，立即回滚还原官方微信签名")

            old_sigint = signal.getsignal(signal.SIGINT)
            old_sigterm = signal.getsignal(signal.SIGTERM)
            signal.signal(signal.SIGINT, _raise_interrupt)
            signal.signal(signal.SIGTERM, _raise_interrupt)

        # Step 2 & 3: 临时重签 + LLDB 登录截全密钥（强保证 finally 必回滚至官方备份）
        try:
            self._transition("temp_resigning")
            write_status_event(
                self.status_file,
                "temp_signing",
                "第 2/4 步：正在准备一次性读取环境，完成后立刻恢复官方原版签名…",
            )
            prepare_temp_entitlements_plist(
                target_app=self.target_app,
                ent_plist=ent_plist,
                cmd_runner=self.cmd_runner,
            )

            cs_cmd = _with_privilege_if_needed(
                [
                    "/usr/bin/codesign",
                    "--force",
                    "--deep",
                    "--sign",
                    "-",
                    "--entitlements",
                    str(ent_plist),
                    str(self.target_app),
                ],
                self.target_app,
            )
            cs_proc = self.cmd_runner(cs_cmd)
            if cs_proc.returncode != 0:
                cs_err = (cs_proc.stderr or cs_proc.stdout or "").strip()
                raise RuntimeError(f"临时重签 WeChat.app 失败（将立即自动回滚官方备份）: {cs_err}")

            xattr_cmd = _with_privilege_if_needed(
                ["/usr/bin/xattr", "-cr", str(self.target_app)],
                self.target_app,
            )
            xattr_proc = self.cmd_runner(xattr_cmd)
            if xattr_proc.returncode != 0:
                xattr_err = (xattr_proc.stderr or xattr_proc.stdout or "").strip()
                raise RuntimeError(f"清理扩展属性 xattr -cr 失败（将立即自动回滚官方备份）: {xattr_err}")

            self._transition("capturing_keys")
            captured_candidates = [
                str(x).strip().lower() for x in (capture_action(self.target_app) or []) if str(x).strip()
            ]
        finally:
            if in_main_thread:
                if old_sigint is not None:
                    signal.signal(signal.SIGINT, old_sigint)
                if old_sigterm is not None:
                    signal.signal(signal.SIGTERM, old_sigterm)

            try:
                if ent_plist.exists():
                    ent_plist.unlink()
            except OSError:
                pass

            self._transition("restoring_official")
            write_status_event(
                self.status_file,
                "restoring_signature",
                f"正在终止临时进程并秒级还原、校验腾讯官方正版签名 (TeamIdentifier={OFFICIAL_WECHAT_TEAM_ID})…",
            )
            try:
                restore_official_wechat_bundle(
                    wechat_app_path=self.target_app,
                    backup_app_path=self.backup_app,
                    inspector=self.inspector,
                    kill_running=self.kill_running,
                    process_killer=self.process_killer,
                    cmd_runner=self.cmd_runner,
                )
                self._transition("restored_verified")
            except BaseException as r_exc:
                self._transition("rollback_failed")
                restore_error = r_exc

        if restore_error is not None:
            raise RuntimeError(f"严重告警：回滚还原官方微信签名时发生异常: {restore_error}") from restore_error

        return captured_candidates


def run_42_temp_resign_capture(
    db_storage: Path,
    wechat_app_path: Path = Path("/Applications/WeChat.app"),
    backup_app_path: Optional[Path] = None,
    lldb_timeout: int = 300,
    status_file: Optional[Path] = None,
    inspector: Callable[[Path], Dict[str, Any]] = inspect_wechat_app,
    cmd_runner: Callable[[List[str]], subprocess.CompletedProcess] = _default_cmd_runner,
    process_killer: Callable[[], None] = _terminate_wechat_processes,
    passphrase_list_provider: Optional[Callable[[], List[str]]] = None,
    state_history_out: Optional[List[str]] = None,
) -> Tuple[str, Dict[str, str]]:
    """执行微信 4.2+ 事务化取钥匙全流程：
    ① APFS 克隆备份官方 WeChat.app (cp -cR)
    ② 临时重签加 com.apple.security.get-task-allow=true（导出 entitlements → PlistBuddy 加 → codesign --force --deep --sign - --entitlements → xattr -cr）
    ③ 挂 LLDB 停登录界面再登 → 截全密钥
    ④ 立刻 killall WeChat → 还原官方备份 → codesign 校验 TeamIdentifier=5A4RE8SF68 确认恢复官签
    任何一步失败自动回滚到官方备份。
    """
    target_app = Path(wechat_app_path)
    live_mode = passphrase_list_provider is None and not _is_offline_only()

    db_files, salt_to_dbs = wcdb_tool.collect_db_files(str(db_storage))
    if not db_files:
        raise RuntimeError(f"在 {db_storage} 未找到加密数据库文件")

    machine = WeChat42BundleStateMachine(
        wechat_app_path=target_app,
        backup_app_path=backup_app_path,
        status_file=status_file,
        inspector=inspector,
        cmd_runner=cmd_runner,
        process_killer=process_killer,
        kill_running=live_mode,
    )

    def _capture_step(signed_app: Path) -> List[str]:
        if passphrase_list_provider is not None:
            now_ts = time.time()
            write_status_event(
                status_file,
                "waiting_relogin",
                "微信登录界面已就绪：请点击「进入微信」并在手机确认登录（临时改签名约 1 分钟，取完立刻秒还原官方签名）！",
                {"timeout_seconds": int(lldb_timeout), "deadline_epoch": now_ts + int(lldb_timeout)},
            )
            return list(passphrase_list_provider() or [])

        def _notify_42_waiting(deadline_ts: float, total_sec: int) -> None:
            write_status_event(
                status_file,
                "waiting_relogin",
                "微信已拉起至登录界面：请点击「进入微信」手机确认登录（若自动进了主界面请点『设置→退出登录』再重登一次；取完秒还原官方签名）！",
                {"timeout_seconds": total_sec, "deadline_epoch": deadline_ts},
            )

        covered_salts: set[str] = set()
        checked_cands: set[str] = set()

        def _check_all_salts_covered(cands: List[str]) -> bool:
            for ch in cands:
                if ch in checked_cands or len(ch) != 64:
                    continue
                checked_cands.add(ch)
                d_map = wcdb_tool.derive_keys_from_passphrase(bytes.fromhex(ch), db_files, salt_to_dbs)
                covered_salts.update(d_map.keys())
            return bool(salt_to_dbs) and len(covered_salts) >= len(salt_to_dbs)

        real_user = os.environ.get("SUDO_USER", "").strip()
        return wcdb_tool.capture_multi_passphrases_lldb_42(
            timeout=lldb_timeout,
            launch_user=real_user,
            wechat_app_path=str(signed_app),
            on_waiting_login=_notify_42_waiting,
            is_complete=_check_all_salts_covered,
        )

    try:
        captured_candidates = machine.execute(_capture_step)
    finally:
        if state_history_out is not None:
            state_history_out.extend(machine.history)

    if not captured_candidates:
        raise wcdb_tool.CaptureTimeoutError(
            "没抓到密钥（官方正版签名已秒级自动还原）；请在倒计时内完成微信登录确认后重试。"
        )

    write_status_event(
        status_file,
        "captured_syncing",
        f"官方正版签名已秒级还原并校验通过 (TeamIdentifier={OFFICIAL_WECHAT_TEAM_ID})！正在校验全库密钥并同步解密…",
    )

    merged_salt_keys: Dict[str, str] = {}
    primary_passphrase = ""
    for cand_hex in captured_candidates:
        if len(cand_hex) != 64 or not all(c in "0123456789abcdef" for c in cand_hex):
            continue
        derived_map = wcdb_tool.derive_keys_from_passphrase(bytes.fromhex(cand_hex), db_files, salt_to_dbs)
        if derived_map:
            if not primary_passphrase:
                primary_passphrase = cand_hex
            merged_salt_keys.update(derived_map)
            if len(merged_salt_keys) >= len(salt_to_dbs):
                break

    if not primary_passphrase or not merged_salt_keys:
        raise RuntimeError(
            f"捕获到的登录参数未能通过本地数据库第 1 页 HMAC 校验（微信官方正版签名 TeamIdentifier={OFFICIAL_WECHAT_TEAM_ID} 已安全还原）"
        )

    # 真实运行成功后，以桌面用户身份重新打开已恢复官方正版签名的 WeChat.app
    if live_mode:
        try:
            real_user = os.environ.get("SUDO_USER", "").strip()
            if real_user and real_user != "root" and os.geteuid() == 0:
                uid = pwd.getpwnam(real_user).pw_uid
                subprocess.Popen(
                    ["/bin/launchctl", "asuser", str(uid), "/usr/bin/open", "-a", str(target_app)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                subprocess.Popen(
                    ["/usr/bin/open", "-a", str(target_app)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except Exception:
            pass

    return primary_passphrase, merged_salt_keys


def check_sip_status() -> Dict[str, Any]:
    """只读检查 macOS SIP (System Integrity Protection) 状态。"""
    try:
        proc = subprocess.run(
            ["/usr/bin/csrutil", "status"],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        out = ((proc.stdout or "") + " " + (proc.stderr or "")).strip()
        low = out.lower()
        disabled = ("disabled" in low) or ("debugging restrictions: disabled" in low)
        return {
            "sip_disabled": bool(disabled),
            "raw": out,
            "detail": (
                "备用连接环境已就绪"
                if disabled
                else "系统默认状态正常，可直接按向导连接"
            ),
        }
    except Exception as exc:
        return {"sip_disabled": False, "raw": "", "detail": f"系统状态检查未返回: {exc}"}


def check_lldb_status() -> Dict[str, Any]:
    lldb_path = "/usr/bin/lldb" if os.path.exists("/usr/bin/lldb") else shutil.which("lldb")
    ready = bool(lldb_path)
    devtools_enabled = False
    if os.path.exists("/usr/sbin/DevToolsSecurity"):
        try:
            dt = subprocess.run(
                ["/usr/sbin/DevToolsSecurity", "-status"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            devtools_enabled = "enabled" in ((dt.stdout or "") + " " + (dt.stderr or "")).lower()
        except Exception:
            devtools_enabled = False
    return {
        "lldb_ready": ready,
        "devtools_enabled": devtools_enabled,
        "path": lldb_path or "",
        "detail": "苹果系统辅助组件已就绪" if ready else "尚未安装苹果系统辅助组件",
    }


def run_wxkey_subprocess_capture(
    account_root: Path,
    wechat_app_path: Path = Path("/Applications/WeChat.app"),
    shadow_root: Optional[Path] = None,
    user_home: Optional[str] = None,
    requested_profile: str = "auto",
    lldb_timeout: int = 300,
    status_file: Optional[Path] = None,
    inspector: Callable[[Path], Dict[str, Any]] = inspect_wechat_app,
    cmd_runner: Callable[[List[str]], subprocess.CompletedProcess] = _default_cmd_runner,
    wxkey_candidate_provider: Optional[Callable[[Path, Optional[Path], Dict[str, Any]], List[str]]] = None,
    state_history_out: Optional[List[str]] = None,
    keychain_backend: Optional[KeychainBackend] = None,
) -> Dict[str, Any]:
    """调用 vendor/wxkey 执行免关 SIP 独立副本 + 容器克隆取钥流程。
    真实运行走独立子进程并通过匿名内存管道 (--result-fd) 接收结果，零临时密钥文件落盘、零密码存储；
    传入 wxkey_candidate_provider 时支持纯离线注入测试状态机与清理回滚。
    """
    if wxkey_candidate_provider is not None:
        def _inspected_official(app_p: Path) -> Tuple[bool, str, str]:
            info = inspector(app_p)
            return (
                _is_official_wechat_signature(info),
                str(info.get("version") or ""),
                str(info.get("signature_detail") or ""),
            )

        return execute_wxkey_capture(
            account_root=Path(account_root),
            wechat_app_path=Path(wechat_app_path),
            shadow_root=shadow_root,
            user_home=Path(user_home) if user_home else None,
            requested_profile=requested_profile,
            timeout=lldb_timeout,
            status_file=status_file,
            official_checker=_inspected_official,
            cmd_runner=cmd_runner,
            candidate_provider=wxkey_candidate_provider,
            state_history_out=state_history_out,
        )

    script_path = PROJECT_ROOT / "vendor" / "wxkey" / "wxkey_subprocess.py"
    read_fd, write_fd = os.pipe()
    cmd = [
        sys.executable,
        str(script_path),
        "--account-root",
        str(account_root),
        "--wechat-app",
        str(wechat_app_path),
        "--profile",
        requested_profile,
        "--timeout",
        str(max(20, int(lldb_timeout))),
        "--result-fd",
        str(write_fd),
    ]
    if shadow_root is not None:
        cmd.extend(["--shadow-root", str(shadow_root)])
    if user_home:
        cmd.extend(["--user-home", str(user_home)])
    if status_file is not None:
        cmd.extend(["--status-file", str(status_file)])

    proc = subprocess.Popen(
        cmd,
        pass_fds=(write_fd,),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    os.close(write_fd)

    pipe_chunks: List[bytes] = []
    try:
        while True:
            chunk = os.read(read_fd, 65536)
            if not chunk:
                break
            pipe_chunks.append(chunk)
    finally:
        os.close(read_fd)

    _stdout_txt, stderr_txt = proc.communicate(timeout=max(30, int(lldb_timeout) + 45))
    raw_pipe = b"".join(pipe_chunks).decode("utf-8", errors="replace").strip()
    payload: Dict[str, Any] = {}
    if raw_pipe:
        try:
            payload = json.loads(raw_pipe)
        except json.JSONDecodeError:
            payload = {}

    if proc.returncode == 0 and payload.get("status") == "ok":
        return payload

    err_code = str(payload.get("error_code") or "")
    err_msg = str(payload.get("error") or stderr_txt or "wxkey 子进程执行失败").strip()
    if proc.returncode == 2 or err_code == "CAPTURE_TIMEOUT":
        raise wcdb_tool.CaptureTimeoutError(err_msg)
    if err_code == "PERMISSION_DENIED":
        raise PermissionError(err_msg)
    if err_code == "SHADOW_PREPARE_TIMEOUT":
        raise ShadowPrepareTimeout(err_msg)
    raise RuntimeError(err_msg)


def default_xwechat_root(user_home: Optional[str] = None) -> Path:
    home = Path(wcdb_tool.resolve_real_user_home(user_home))
    return home / "Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files"


def extract_base_wxid(account_dir_name: str) -> str:
    """从目录名（如 wxid_a1_ef45）提取基础 wxid（wxid_a1）。"""
    name = str(account_dir_name or "").strip()
    parts = name.rsplit("_", 1)
    if name.startswith("wxid_") and len(parts) == 2 and len(parts[1]) == 4 and parts[0] != "wxid":
        return parts[0]
    return name


def probe_local_container_avatar_data_uri(
    xwechat_root: Path,
    account_dir_name: str,
    user_home: Optional[str] = None,
) -> str:
    """当账号尚未解密 contact.db 时，尝试通过 kvcomm UIN 从 all_users/head_imgs 提取本机未加密头像缩略图 (data URI)。"""
    try:
        root = Path(xwechat_root)
        head_root = root / "all_users" / "head_imgs"
        if not head_root.is_dir():
            return ""
        kv = derive_image_keys_via_kvcomm(
            root,
            account_dir_name,
            user_home=Path(user_home) if user_home else None,
        )
        matched_uin = kv.get("matchedUin")
        if not matched_uin:
            return ""
        uin_dir = head_root / str(int(matched_uin))
        if not uin_dir.is_dir():
            return ""
        best_file: Optional[Path] = None
        best_mtime = -1.0
        for fp in sorted(uin_dir.iterdir()):
            if not fp.is_file() or fp.is_symlink():
                continue
            st = fp.stat()
            if 16 <= st.st_size <= 512 * 1024 and st.st_mtime >= best_mtime:
                best_mtime = st.st_mtime
                best_file = fp
        if best_file is None:
            return ""
        raw = best_file.read_bytes()
        import base64

        if raw.startswith(b"\xff\xd8\xff"):
            return "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
        if raw.startswith(b"\x89PNG"):
            return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
    except Exception:
        return ""
    return ""


def discover_wechat_accounts(xwechat_root: Optional[Path] = None) -> List[Dict[str, Any]]:
    """只读扫描 xwechat_files 下的全部本机微信账号目录，按最近活跃时间倒序排列。"""
    root = Path(xwechat_root) if xwechat_root is not None else default_xwechat_root()
    accounts: List[Dict[str, Any]] = []
    skip_names = {"all_users", "WMPF", "Backup", "Applet"}
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name)
    except OSError:
        return []

    for entry in entries:
        if entry.name.startswith(".") or entry.name in skip_names:
            continue
        db_storage = entry / "db_storage"
        try:
            if not db_storage.is_dir():
                continue
            db_files = [p for p in db_storage.rglob("*.db") if p.is_file()]
        except OSError:
            continue
        if not db_files:
            continue
        latest_mtime = 0.0
        for p in db_files:
            try:
                latest_mtime = max(latest_mtime, p.stat().st_mtime)
                wal = p.parent / f"{p.name}-wal"
                if wal.exists():
                    latest_mtime = max(latest_mtime, wal.stat().st_mtime)
            except OSError:
                continue

        accounts.append({
            "myWxid": entry.name,
            "baseWxid": extract_base_wxid(entry.name),
            "dbPath": str(root),
            "dbStoragePath": str(db_storage),
            "dbCount": len(db_files),
            "latestMtime": latest_mtime,
            "latestActive": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(latest_mtime)) if latest_mtime else "-",
        })

    accounts.sort(key=lambda item: item["latestMtime"], reverse=True)
    return accounts


def _run_lsof_for_pids(pids: List[int], timeout_sec: float = 2.0) -> str:
    if not pids:
        return ""
    lsof_bin = "/usr/sbin/lsof" if os.path.exists("/usr/sbin/lsof") else shutil.which("lsof")
    if not lsof_bin:
        return ""
    pid_arg = ",".join(str(int(p)) for p in pids[:8] if int(p) > 0)
    if not pid_arg:
        return ""
    try:
        proc = subprocess.run(
            [lsof_bin, "-Fn", "-p", pid_arg],
            capture_output=True,
            text=True,
            timeout=max(0.5, float(timeout_sec)),
            check=False,
        )
        return proc.stdout or ""
    except Exception:
        return ""


def detect_logged_in_wechat_account(
    accounts: Optional[List[Dict[str, Any]]] = None,
    wechat_app_path: Path = Path("/Applications/WeChat.app"),
    running_pids: Optional[List[int]] = None,
    logged_in_wxid_override: Optional[str] = None,
    lsof_output_override: Optional[str] = None,
    now_ts: Optional[float] = None,
    account_manager: Optional[AccountManager] = None,
) -> Dict[str, Any]:
    """只读识别当前电脑微信是否处于已登录状态，以及当前登录的是哪个微信号。

    判定优先级：
    1. 测试显式注入的 `logged_in_wxid_override`；
    2. 官方微信主进程当前打开的 `<wxid>/db_storage/*.db(-wal|-shm)` 文件句柄（lsof 只读探测，即使挂机数小时无新消息也 100% 准确，且退出到扫码/进入微信页时立即变为空）；
    3. 微信进程在跑（或离线测试目录）且任一账号 `db_storage` 在最近 5 分钟（300 秒）内有写入。
    """
    eff_now = float(now_ts) if now_ts is not None else time.time()
    eff_accounts = list(accounts) if accounts is not None else discover_wechat_accounts()
    pub_by_wxid: Dict[str, Dict[str, Any]] = {}
    if account_manager is not None:
        try:
            for item in account_manager.list_accounts_public().get("accounts", []):
                w = str(item.get("wxid") or "").strip()
                if w:
                    pub_by_wxid[w] = item
        except Exception:
            pub_by_wxid = {}

    by_wxid: Dict[str, Dict[str, Any]] = {}
    by_base: Dict[str, Dict[str, Any]] = {}
    for acct in eff_accounts:
        wx = str(acct.get("myWxid") or "").strip()
        bw = str(acct.get("baseWxid") or extract_base_wxid(wx)).strip()
        if wx:
            by_wxid[wx] = acct
        if bw and bw not in by_base:
            by_base[bw] = acct

    def _pack_matched(wxid_val: str, src: str) -> Dict[str, Any]:
        clean = str(wxid_val or "").strip()
        if not clean:
            return {
                "logged_in": False,
                "wxid": "",
                "logged_in_wxid": "",
                "logged_in_nickname": "",
                "logged_in_display_name": "",
                "logged_in_alias": "",
                "source": src,
            }
        rec = by_wxid.get(clean) or by_base.get(extract_base_wxid(clean)) or {}
        resolved_wxid = str(rec.get("myWxid") or clean)
        pub_rec = pub_by_wxid.get(resolved_wxid) or {}
        nick = str(rec.get("nickname") or pub_rec.get("nickname") or "").strip()
        disp = str(rec.get("display_name") or pub_rec.get("display_name") or nick or resolved_wxid).strip()
        alias_s = str(rec.get("alias") or pub_rec.get("alias") or "").strip()
        return {
            "logged_in": True,
            "wxid": resolved_wxid,
            "logged_in_wxid": resolved_wxid,
            "logged_in_nickname": nick or disp,
            "logged_in_display_name": disp,
            "logged_in_alias": alias_s,
            "source": src,
        }

    if logged_in_wxid_override is not None:
        return _pack_matched(logged_in_wxid_override, "override")

    db_open_re = re.compile(r"/xwechat_files/([^/\n]+)/db_storage/(.+\.db(?:-wal|-shm)?)$")
    core_db_suffixes = ("session/session.db", "contact/contact.db", "message/message_0.db")

    def _match_from_lsof(raw_lsof: str) -> str:
        if not raw_lsof:
            return ""
        core_hits: List[str] = []
        any_hits: List[str] = []
        for raw_line in raw_lsof.splitlines():
            if not raw_line.startswith("n"):
                continue
            fpath = raw_line[1:].strip()
            m = db_open_re.search(fpath)
            if not m:
                continue
            cand_wxid = m.group(1).strip()
            rel_db = m.group(2).strip()
            if cand_wxid in ("all_users", "WMPF", "Backup", "Applet") or cand_wxid.startswith("."):
                continue
            if cand_wxid not in any_hits:
                any_hits.append(cand_wxid)
            base_rel = re.sub(r"-(?:wal|shm)$", "", rel_db)
            if base_rel in core_db_suffixes and cand_wxid not in core_hits:
                core_hits.append(cand_wxid)
        candidates = core_hits or any_hits
        if not candidates:
            return ""
        candidates.sort(
            key=lambda w: float((by_wxid.get(w) or {}).get("latestMtime") or 0.0),
            reverse=True,
        )
        return candidates[0]

    if lsof_output_override is not None:
        hit = _match_from_lsof(lsof_output_override)
        if hit:
            return _pack_matched(hit, "lsof_open_db")
        return _pack_matched("", "lsof_none")

    if _is_offline_only():
        # 离线单测模式：绝不触碰宿主机真实 WeChat 进程，仅根据沙盒目录内 5 分钟内活跃库判定
        if running_pids is not None and len(running_pids) == 0:
            return _pack_matched("", "offline_not_running")
        for acct in eff_accounts:
            mtime = float(acct.get("latestMtime") or 0.0)
            if mtime > 0 and (eff_now - mtime) <= 300.0:
                return _pack_matched(str(acct.get("myWxid") or ""), "recent_db_mtime")
        return _pack_matched("", "offline_no_recent_write")

    official_exec = Path(wechat_app_path) / "Contents" / "MacOS" / "WeChat"
    official_pids = wcdb_tool.find_pids_by_exec_path(str(official_exec))
    if not official_pids and running_pids:
        official_pids = [int(p) for p in running_pids if int(p) > 0]
    if not official_pids:
        return _pack_matched("", "process_not_running")

    lsof_txt = _run_lsof_for_pids(official_pids)
    lsof_wxid = _match_from_lsof(lsof_txt)
    if lsof_wxid:
        return _pack_matched(lsof_wxid, "lsof_open_db")
    if lsof_txt:
        # lsof 正常返回了进程句柄但没有任何账号 db_storage/*.db 被打开 -> 微信停在未登录/扫码/点进入微信页
        return _pack_matched("", "wechat_at_login_screen")

    # lsof 不可用时回退：5 分钟内 db_storage 有写入视为已登录
    for acct in eff_accounts:
        mtime = float(acct.get("latestMtime") or 0.0)
        if mtime > 0 and (eff_now - mtime) <= 300.0:
            return _pack_matched(str(acct.get("myWxid") or ""), "recent_db_mtime")
    return _pack_matched("", "no_recent_db_write")


def derive_image_keys_offline(xwechat_root: Path, account_dir_name: str) -> Dict[str, Any]:
    """纯本地文件离线推导微信 4.x 图片 V2 AES 密钥与 XOR 密钥（零进程接触）。

    算法来源：pandorafuture/wx-cli (MIT License) `crates/wx-media/src/key.rs`。
    """
    root = Path(xwechat_root)
    acct_dir = root / account_dir_name
    base_wxid = extract_base_wxid(account_dir_name)
    parts = account_dir_name.rsplit("_", 1)
    suffix = parts[1].lower() if (len(parts) == 2 and len(parts[1]) == 4) else None

    derived_aes: Optional[str] = None
    ilink_candidates = [
        acct_dir / "app_data" / "radium" / "ilink",
        root.parent / "app_data" / "radium" / "ilink",
    ]
    for ilink_dir in ilink_candidates:
        if not ilink_dir.is_dir():
            continue
        ini_files = list(ilink_dir.rglob("config.ini"))
        # 若存在账号 4 位后缀目录，优先匹配对应子目录
        if suffix:
            ini_files.sort(key=lambda p: (0 if suffix in str(p).lower() else 1, str(p)))
        for ini in ini_files:
            try:
                txt = ini.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            m = re.search(r"last_uin\s*=\s*([A-Za-z0-9+/=]+)", txt)
            if not m:
                continue
            raw_uin = m.group(1).strip()
            try:
                uin = base64.b64decode(raw_uin).decode("utf-8").strip()
            except Exception:
                uin = raw_uin
            if uin and uin != "0":
                derived_aes = hashlib.md5(f"{uin}{base_wxid}".encode("utf-8")).hexdigest()[:16]
                break
        if derived_aes:
            break

    derived_xor: Optional[int] = None
    attach_dir = acct_dir / "msg" / "attach"
    if attach_dir.is_dir():
        checked = 0
        for dat_path in attach_dir.rglob("*_t.dat"):
            checked += 1
            if checked > 40:
                break
            try:
                raw = dat_path.read_bytes()
            except OSError:
                continue
            if len(raw) > 32 and raw[:6] == b"\x07\x08V2\x08\x07":
                k1 = raw[-2] ^ 0xFF
                k2 = raw[-1] ^ 0xD9
                if k1 == k2:
                    derived_xor = int(k1)
                    break
            elif len(raw) >= 4 and not raw.startswith(b"\x07\x08V1\x08\x07"):
                k1 = raw[0] ^ 0xFF
                k2 = raw[1] ^ 0xD8
                if k1 == k2:
                    derived_xor = int(k1)
                    break

    if derived_aes is None or derived_xor is None:
        kv_res = derive_image_keys_via_kvcomm(root, account_dir_name)
        if derived_aes is None and kv_res.get("imageAesKey"):
            derived_aes = str(kv_res["imageAesKey"])[:16]
        if derived_xor is None and kv_res.get("imageXorKey") is not None:
            derived_xor = int(kv_res["imageXorKey"])

    return {
        "imageAesKey": derived_aes or MediaDecoder.DEFAULT_AES_KEY.decode("ascii"),
        "imageAesDerived": derived_aes is not None,
        "imageXorKey": derived_xor if derived_xor is not None else MediaDecoder.DEFAULT_XOR_KEY,
        "imageXorDerived": derived_xor is not None,
    }


def _parse_wx_cli_keys_toml(toml_path: Path) -> List[Dict[str, Any]]:
    """无第三方依赖解析 pandorafuture/wx-cli 生成的 keys.toml 缓存文件。"""
    if not toml_path.is_file():
        return []
    try:
        text = toml_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []

    entries: List[Dict[str, Any]] = []
    # 解析顶层 data_key 与 enc_keys 表
    current: Optional[Dict[str, Any]] = None
    in_enc_item = False
    current_enc: Dict[str, str] = {}

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[[") and line.endswith(".enc_keys]]"):
            if current is not None and current_enc.get("salt") and current_enc.get("enc_key"):
                current["salt_keys"][current_enc["salt"]] = current_enc["enc_key"]
            in_enc_item = True
            current_enc = {}
            continue
        if line.startswith("[") and line.endswith("]"):
            if current is not None:
                if current_enc.get("salt") and current_enc.get("enc_key"):
                    current["salt_keys"][current_enc["salt"]] = current_enc["enc_key"]
                entries.append(current)
            in_enc_item = False
            current_enc = {}
            header = line[1:-1].strip()
            if header.startswith("accounts."):
                acct_id = header[len("accounts."):].strip().strip('"').strip("'")
                current = {"account_id": acct_id, "data_key": "", "image_aes_key": "", "salt_keys": {}}
            else:
                current = None
            continue

        kv = re.match(r'^([A-Za-z0-9_]+)\s*=\s*"([^"]*)"', line)
        if not kv or current is None:
            continue
        k, v = kv.group(1), kv.group(2).strip()
        if in_enc_item:
            if k in ("salt", "enc_key"):
                current_enc[k] = v.lower()
        else:
            if k == "data_key":
                current["data_key"] = v.lower()
            elif k == "account_id" and v:
                current["account_id"] = v
            elif k == "image_aes_key" and v:
                current["image_aes_key"] = v

    if current is not None:
        if current_enc.get("salt") and current_enc.get("enc_key"):
            current["salt_keys"][current_enc["salt"]] = current_enc["enc_key"]
        entries.append(current)
    return entries


def discover_cached_key_candidates(user_home: Optional[str] = None) -> List[Dict[str, Any]]:
    """探测本机已有的开源工具密钥缓存（wcdb-key-tool 与 wx-cli），不返回任何密钥原文供外部展示。"""
    home = Path(wcdb_tool.resolve_real_user_home(user_home))
    candidates: List[Dict[str, Any]] = []

    ph = wcdb_tool.load_cached_passphrase(str(home))
    if ph:
        candidates.append({
            "source": "wcdb-key-tool",
            "path": wcdb_tool.get_passphrase_cache_path(str(home)),
            "decrypt_key": ph,
            "salt_keys": {},
        })

    toml_paths = [
        home / ".wx-cli" / "keys.toml",
        home / ".config" / "wx-cli" / "keys.toml",
        home / "Library" / "Application Support" / "wx-cli" / "keys.toml",
    ]
    for tp in toml_paths:
        for item in _parse_wx_cli_keys_toml(tp):
            dk = item.get("data_key", "")
            sk = item.get("salt_keys", {})
            if (len(dk) == 64) or sk:
                rep_key = dk if len(dk) == 64 else next(iter(sk.values()))
                candidates.append({
                    "source": "wx-cli",
                    "path": str(tp),
                    "account_id": item.get("account_id", ""),
                    "decrypt_key": rep_key,
                    "salt_keys": sk,
                })
    return candidates


def validate_key_against_account(
    db_storage_dir: Path,
    decrypt_key: str,
    salt_keys: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """使用 WeChatDecryptor 只读校验候选密钥能否解开目标账号下的加密数据库第 1 页。"""
    dec = WeChatDecryptor(decrypt_key, salt_keys=salt_keys)
    verified_dbs: List[str] = []
    modes_seen: List[str] = []

    # 优先验证核心库以缩短 PBKDF2 校验等待时间
    check_paths: List[Tuple[str, Path]] = []
    seen_abs = set()
    for rel in CORE_DB_CANDIDATES:
        p = db_storage_dir / rel
        if p.is_file() and p.stat().st_size >= 4096:
            check_paths.append((rel, p))
            seen_abs.add(p.resolve())

    if not check_paths:
        for p in sorted(db_storage_dir.rglob("*.db")):
            if p.is_file() and not p.name.endswith("-wal") and not p.name.endswith("-shm") and p.stat().st_size >= 4096:
                if p.resolve() not in seen_abs:
                    check_paths.append((str(p.relative_to(db_storage_dir)), p))
                    if len(check_paths) >= 5:
                        break

    for rel, p in check_paths:
        ok, mode, _ = dec.verify_key(p)
        if ok:
            verified_dbs.append(rel)
            if mode not in modes_seen:
                modes_seen.append(mode)
            # 若是统一 sqlcipher_passphrase 验证通过 2 个核心库即可确信全库通用
            if mode == "sqlcipher_passphrase" and len(verified_dbs) >= 2:
                break

    return {
        "valid": len(verified_dbs) > 0,
        "verified_dbs": verified_dbs,
        "modes": modes_seen,
        "checked_count": len(check_paths),
    }


def evaluate_account_key_coverage(
    db_storage_dir: Path,
    decrypt_key: str,
    salt_keys: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """快速只读评估密钥对目标账号全部加密库的覆盖数量（用于识别 F5 钥匙覆盖不全）。"""
    storage = Path(db_storage_dir)
    if not storage.is_dir():
        return {"valid": False, "covers_dbs": 0, "total_dbs": 0, "partial": False}
    try:
        db_files, salt_to_dbs = wcdb_tool.collect_db_files(str(storage))
    except OSError:
        return {"valid": False, "covers_dbs": 0, "total_dbs": 0, "partial": False}

    total_dbs = len(db_files)
    if total_dbs == 0:
        return {"valid": False, "covers_dbs": 0, "total_dbs": 0, "partial": False}

    core_v = validate_key_against_account(storage, decrypt_key, salt_keys=salt_keys)
    if not core_v.get("valid"):
        return {"valid": False, "covers_dbs": 0, "total_dbs": total_dbs, "partial": False}

    norm_salts = (
        {str(k).lower(): str(v).lower() for k, v in salt_keys.items() if len(str(v)) == 64}
        if isinstance(salt_keys, dict) and salt_keys
        else {}
    )
    covered_salts: set[str] = set()
    for _rel, _path, _sz, salt_hex, page1 in db_files:
        s_low = str(salt_hex).lower()
        if s_low in covered_salts:
            continue
        enc_hex = norm_salts.get(s_low, "")
        if len(enc_hex) == 64:
            try:
                if wcdb_tool.verify_enc_key(bytes.fromhex(enc_hex), page1):
                    covered_salts.add(s_low)
                    continue
            except ValueError:
                pass
        if len(decrypt_key) == 64:
            try:
                if wcdb_tool.verify_enc_key(bytes.fromhex(decrypt_key), page1):
                    covered_salts.add(s_low)
                    continue
            except ValueError:
                pass

    remaining_salts = [s for s in salt_to_dbs.keys() if s.lower() not in covered_salts]
    if remaining_salts and "sqlcipher_passphrase" in core_v.get("modes", []):
        rem_db_files = [it for it in db_files if it[3].lower() not in covered_salts]
        rem_map = {s: dbs for s, dbs in salt_to_dbs.items() if s.lower() not in covered_salts}
        try:
            derived = wcdb_tool.derive_keys_from_passphrase(bytes.fromhex(decrypt_key), rem_db_files, rem_map)
            covered_salts.update(k.lower() for k in derived.keys())
        except ValueError:
            pass

    covered_count = sum(len(dbs) for s, dbs in salt_to_dbs.items() if s.lower() in covered_salts)
    covered_count = max(len(core_v.get("verified_dbs", [])), min(covered_count, total_dbs))
    return {
        "valid": covered_count > 0,
        "covers_dbs": covered_count,
        "total_dbs": total_dbs,
        "partial": 0 < covered_count < total_dbs,
    }


SHADOW_DISK_HEADROOM_MULTIPLIER = 2.5
DEFAULT_ESTIMATED_WECHAT_APP_BYTES = int(1.4 * 1024 * 1024 * 1024)


def format_bytes_human(num_bytes: int) -> str:
    val = max(0, int(num_bytes))
    gb = val / (1024 ** 3)
    if gb >= 1.0:
        return f"{gb:.1f} GB"
    mb = val / (1024 ** 2)
    if mb >= 1.0:
        return f"{mb:.0f} MB"
    kb = val / 1024.0
    return f"{max(1, int(round(kb)))} KB"


def _sysctl_str(name: str) -> str:
    try:
        proc = subprocess.run(
            ["/usr/sbin/sysctl", "-n", name],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if proc.returncode == 0:
            return (proc.stdout or "").strip()
    except Exception:
        pass
    return ""


def _sysctl_bool(name: str) -> bool:
    return _sysctl_str(name) == "1"


def inspect_hardware_and_os(
    uname_machine: Optional[str] = None,
    brand_string: Optional[str] = None,
    running_under_rosetta: Optional[bool] = None,
    has_arm64_hw: Optional[bool] = None,
    macos_version: Optional[str] = None,
) -> Dict[str, Any]:
    """只读检测本机芯片架构（Apple 芯片 / Intel，含 Rosetta 识别）与 macOS 系统版本。"""
    import platform

    raw_arch = (uname_machine if uname_machine is not None else platform.machine()).strip().lower()
    rosetta = running_under_rosetta if running_under_rosetta is not None else _sysctl_bool("sysctl.proc_translated")
    arm64_cap = has_arm64_hw if has_arm64_hw is not None else _sysctl_bool("hw.optional.arm64")
    is_apple_silicon = raw_arch.startswith("arm64") or raw_arch.startswith("aarch64") or bool(rosetta) or bool(arm64_cap)

    cpu_brand = (
        brand_string
        if brand_string is not None
        else (_sysctl_str("machdep.cpu.brand_string") or ("Apple Silicon" if is_apple_silicon else "Intel Mac"))
    ).strip()

    ver_str = (macos_version if macos_version is not None else platform.mac_ver()[0]).strip()
    if not ver_str:
        try:
            sw = subprocess.run(
                ["/usr/bin/sw_vers", "-productVersion"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            ver_str = (sw.stdout or "").strip()
        except Exception:
            ver_str = ""

    ver_tuple = parse_version_tuple(ver_str) if ver_str else (0, 0, 0)
    macos_major = ver_tuple[0]
    macos_supported = (macos_major >= 11) if ver_str else True

    return {
        "arch": "arm64" if is_apple_silicon else (raw_arch or "x86_64"),
        "model": _sysctl_str("hw.model"),
        "raw_arch": raw_arch or "unknown",
        "is_apple_silicon": is_apple_silicon,
        "running_under_rosetta": bool(rosetta),
        "brand": cpu_brand,
        "macos_version": ver_str or "未知版本",
        "macos_major": macos_major,
        "macos_supported": macos_supported,
    }


def _measure_directory_bytes(target_path: Path) -> int:
    """快速只读估算目录逻辑体积（优先调用系统 C 实现 du -sk，失败回退轻量遍历）。"""
    if not target_path.exists():
        return 0
    try:
        proc = subprocess.run(
            ["/usr/bin/du", "-sk", str(target_path)],
            capture_output=True,
            text=True,
            timeout=4.0,
            check=False,
        )
        if proc.returncode == 0 and (proc.stdout or "").strip():
            kb_str = proc.stdout.strip().split()[0]
            if kb_str.isdigit():
                return int(kb_str) * 1024
    except Exception:
        pass

    total = 0
    try:
        for p in target_path.rglob("*"):
            if not p.is_symlink() and p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    continue
    except OSError:
        pass
    return total


def inspect_shadow_disk_space(
    wechat_app_path: Path = Path("/Applications/WeChat.app"),
    user_home: Optional[str] = None,
    shadow_root: Optional[Path] = None,
    wechat_app_bytes_override: Optional[int] = None,
    free_bytes_override: Optional[int] = None,
    headroom_multiplier: float = SHADOW_DISK_HEADROOM_MULTIPLIER,
) -> Dict[str, Any]:
    """只读核算隔离临时副本所需磁盘空间（微信.app 体积 × 余量系数）与目标卷剩余可用空间。"""
    from vendor.wxkey.shadow_workspace import default_shadow_root

    home_path = Path(wcdb_tool.resolve_real_user_home(user_home))
    target_shadow = Path(shadow_root) if shadow_root is not None else default_shadow_root(home_path)

    probe_dir = target_shadow
    while not probe_dir.exists() and probe_dir.parent != probe_dir:
        probe_dir = probe_dir.parent
    if not probe_dir.exists():
        probe_dir = Path("/")

    if wechat_app_bytes_override is not None:
        app_bytes = max(0, int(wechat_app_bytes_override))
    elif Path(wechat_app_path).exists():
        app_bytes = _measure_directory_bytes(Path(wechat_app_path))
    else:
        app_bytes = 0

    effective_app_bytes = app_bytes if app_bytes > 0 else DEFAULT_ESTIMATED_WECHAT_APP_BYTES
    required_bytes = max(int(effective_app_bytes * float(headroom_multiplier)), 64 * 1024 * 1024)

    if free_bytes_override is not None:
        free_bytes = max(0, int(free_bytes_override))
    else:
        try:
            free_bytes = int(shutil.disk_usage(str(probe_dir)).free)
        except OSError:
            free_bytes = required_bytes * 2

    sufficient = free_bytes >= required_bytes
    shortfall_bytes = max(0, required_bytes - free_bytes)

    app_human = format_bytes_human(effective_app_bytes)
    req_human = format_bytes_human(required_bytes)
    free_human = format_bytes_human(free_bytes)
    shortfall_human = format_bytes_human(shortfall_bytes)
    storage_url = "x-apple.systempreferences:com.apple.settings.Storage"

    if not sufficient:
        level = "error"
        badge = "❌"
        summary = f"电脑剩余空间不足：当前仅剩 {free_human}，建议至少留出 {req_human}（还差约 {shortfall_human}）。"
        remedy = (
            f"请打开「系统设置 → 通用 → 储存空间」，先清空「废纸篓」或整理「下载（~/Downloads）」文件夹，"
            f"留出 {req_human} 以上再点「重新检测」。"
        )
    elif free_bytes < int(required_bytes * 1.4):
        level = "warn"
        badge = "⚠️"
        summary = f"可用空间略偏紧（当前剩余 {free_human}），可以直接继续。"
        remedy = "如聊天记录较多，建议顺手清空废纸篓或清理「下载」文件夹腾出几 GB 空间。"
    else:
        level = "ok"
        badge = "✅"
        summary = f"可用空间充足（当前剩余 {free_human}），可以放心继续。"
        remedy = ""

    return {
        "wechat_app_bytes": app_bytes,
        "effective_wechat_app_bytes": effective_app_bytes,
        "headroom_multiplier": float(headroom_multiplier),
        "required_bytes": required_bytes,
        "free_bytes": free_bytes,
        "shortfall_bytes": shortfall_bytes,
        "sufficient": sufficient,
        "target_path": str(target_shadow),
        "level": level,
        "badge": badge,
        "title": "电脑可用空间",
        "summary": summary,
        "remedy": remedy,
        "settings_url": storage_url,
    }


def _probe_one_wechat_db_readable(xwechat_dir: Path) -> Optional[Tuple[str, str]]:
    """在可列举的 xwechat_files 目录内抽样打开一个真实 .db 文件验证文件级读取权限（防仅能 stat/列目录却无法 open 的假绿）。"""
    try:
        entries = sorted(os.listdir(str(xwechat_dir)))
    except PermissionError:
        return ("denied", "macOS 隐私保护拦截了微信数据目录读取（需开启「完全磁盘访问权限」）")
    except OSError:
        return None

    rel_candidates = ("session/session.db", "contact/contact.db", "message/message_0.db")
    for name in entries:
        acct_db_storage = xwechat_dir / name / "db_storage"
        try:
            if not acct_db_storage.is_dir():
                continue
        except PermissionError:
            return ("denied", "macOS 隐私保护拦截了微信账号数据库目录读取")
        except OSError:
            continue

        for rel in rel_candidates:
            db_file = acct_db_storage / rel
            try:
                if not db_file.exists():
                    continue
                with open(db_file, "rb") as fh:
                    fh.read(16)
                return ("granted", f"已可正常只读读取微信数据库文件（{db_file.name}）")
            except PermissionError:
                return ("denied", "macOS 隐私保护拦截了微信数据库文件读取（需开启「完全磁盘访问权限」）")
            except OSError:
                continue
    return None


def _default_fda_probe(user_home: Path, xwechat_root: Optional[Path] = None) -> Tuple[str, str]:
    """纯只读探测当前进程是否具备读取本机微信数据容器所需的「完全磁盘访问权限」。
    返回 (state, detail)，state 取值: 'granted' | 'denied' | 'unknown'。
    优先对真实 xwechat_files 目录及内部 .db 文件执行列目录 + 16 字节只读 open 校验，绝不触碰系统私有数据库。
    """
    override = os.environ.get("WECHAT_WORKBENCH_FDA_PROBE_PATH", "").strip()
    default = user_home / "Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files"
    target = Path(override).expanduser() if override else xwechat_root or default
    try:
        os.listdir(str(target))
    except PermissionError:
        return ("denied", "尚未开启完全磁盘访问权限")
    except OSError:
        return ("unknown", "暂未检测到微信数据文件夹")

    db_probe = _probe_one_wechat_db_readable(target) if not override else None
    return db_probe or ("granted", "完全磁盘访问权限已开启")


def signing_metadata(user_home: Optional[str] = None) -> Dict[str, Any]:
    signing = read_env_state(user_home).get("signing")
    return signing if isinstance(signing, dict) else {}


def probe_fda_state(
    user_home: Optional[str] = None,
    xwechat_root: Optional[Path] = None,
    probe_fn: Optional[Callable[[Path, Optional[Path]], Tuple[str, str]]] = None,
    signing: Optional[Dict[str, Any]] = None,
) -> str:
    home = Path(wcdb_tool.resolve_real_user_home(user_home))
    try:
        result, _ = (probe_fn or _default_fda_probe)(home, xwechat_root)
    except PermissionError:
        result = "denied"
    if result == "granted":
        return "ok"
    if result == "denied":
        metadata = signing if signing is not None else signing_metadata(user_home)
        return "mismatch" if metadata.get("changed_since_last_run") is True else "missing"
    return "unknown"


def _detect_tccd_code_requirement_mismatch(
    bundle_id: str = "com.local.wechat.workbench",
    timeout_sec: float = 2.0,
) -> bool:
    """只读查询最近 15 分钟 macOS tccd 日志是否出现当前应用的签名/版本授权失配记录。"""
    if os.environ.get("WECHAT_KEY_OFFLINE_ONLY") == "1":
        return False
    log_bin = Path("/usr/bin/log")
    if not log_bin.is_file():
        return False
    predicate = (
        f'process == "tccd" AND eventMessage CONTAINS "{bundle_id}" '
        'AND eventMessage CONTAINS "Failed to match existing code requirement"'
    )
    try:
        res = subprocess.run(
            [str(log_bin), "show", "--last", "15m", "--style", "compact", "--predicate", predicate],
            capture_output=True,
            text=True,
            timeout=max(0.5, float(timeout_sec)),
            check=False,
        )
        return "Failed to match existing code requirement" in (res.stdout or "")
    except Exception:
        return False


def _is_current_user_admin(user_home: Optional[str] = None) -> bool:
    import grp

    if os.geteuid() == 0:
        return True
    try:
        admin_gid = grp.getgrnam("admin").gr_gid
        if admin_gid in os.getgroups():
            return True
    except Exception:
        pass
    try:
        real_home = Path(wcdb_tool.resolve_real_user_home(user_home))
        pw = pwd.getpwuid(real_home.stat().st_uid)
        admin_members = grp.getgrnam("admin").gr_mem
        return pw.pw_name in admin_members
    except Exception:
        return False


def inspect_macos_permissions(
    user_home: Optional[str] = None,
    xwechat_root: Optional[Path] = None,
    lldb_info: Optional[Dict[str, Any]] = None,
    fda_probe_fn: Optional[Callable[[Path, Optional[Path]], Tuple[str, str]]] = None,
    is_admin_override: Optional[bool] = None,
    config_path: Optional[Path] = None,
    had_prior_setup_override: Optional[bool] = None,
    tccd_mismatch_override: Optional[bool] = None,
    use_shell_signing: bool = False,
) -> Dict[str, Any]:
    """按代码真实需要逐项检测 macOS 权限状态（仅列真实用到的权限，绝不列未使用的辅助功能/自动化）。

    F1 完全磁盘访问权限严格拆分为三态：
    - 'granted'（有效）
    - 'mismatch'（授权失配/换了版本：读容器失败 + 曾授权过或 tccd 日志出现 Failed to match existing code requirement）
    - 'unauthorized'（未授权：首次使用尚未开启）
    """
    home_path = Path(wcdb_tool.resolve_real_user_home(user_home))
    lldb_data = lldb_info if lldb_info is not None else check_lldb_status()
    probe = fda_probe_fn or _default_fda_probe
    if use_shell_signing:
        fda_probe_state = probe_fda_state(user_home, xwechat_root, probe)
        fda_state = {"ok": "granted", "missing": "denied", "mismatch": "denied"}.get(fda_probe_state, "unknown")
    else:
        fda_state, _fda_detail = probe(home_path, xwechat_root)

    tccd_mismatch = False
    if use_shell_signing:
        had_prior_setup = fda_probe_state == "mismatch"
    else:
        had_prior_setup = (
            had_prior_setup_override
            if had_prior_setup_override is not None
            else has_ever_granted_fda_or_configured(config_path=config_path, user_home=str(home_path))
        )
        if tccd_mismatch_override is not None:
            tccd_mismatch = bool(tccd_mismatch_override)
        elif fda_state == "denied" and not had_prior_setup:
            tccd_mismatch = _detect_tccd_code_requirement_mismatch()

    fda_url = "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"
    stale_after_upgrade = False
    if fda_state == "granted":
        fda_status = "granted"
        if not use_shell_signing and (fda_probe_fn is None or user_home is not None):
            record_fda_granted_marker(str(home_path))
        fda_item = {
            "id": "full_disk_access",
            "title": "完全磁盘访问权限（已开启）",
            "required": True,
            "granted": True,
            "fda_status": fda_status,
            "stale_after_upgrade": False,
            "level": "ok",
            "badge": "✅",
            "summary": "已开启。只读取你自己电脑上的聊天记录，不会修改、上传或删除任何数据。",
            "remedy": "",
            "settings_url": fda_url,
            "button_label": "查看系统设置",
        }
    elif fda_state == "denied" and (had_prior_setup or tccd_mismatch):
        fda_status = "mismatch"
        stale_after_upgrade = True
        fda_item = {
            "id": "full_disk_access",
            "title": "完全磁盘访问权限（需重新打开一次）",
            "required": True,
            "granted": False,
            "fda_status": fda_status,
            "stale_after_upgrade": True,
            "level": "error",
            "badge": "⚠️",
            "summary": "因为换了新版本，要先在列表里删掉旧的“微信数据工作台”再把新的拖进去。",
            "remedy": "点右侧「去重新授权」，在列表里选中旧的“微信数据工作台”点左下角「−」删掉，再从「应用程序」把新的拖进去并打开开关（原来的数据不受影响）。",
            "settings_url": fda_url,
            "button_label": "去重新授权",
        }
    elif fda_state == "denied":
        fda_status = "unauthorized"
        fda_item = {
            "id": "full_disk_access",
            "title": "完全磁盘访问权限（未授权）",
            "required": True,
            "granted": False,
            "fda_status": fda_status,
            "stale_after_upgrade": False,
            "level": "error",
            "badge": "❌",
            "summary": "还没开启。开启后本工具才能只读查看你电脑上的微信聊天记录。",
            "remedy": "点右侧「去开启权限」，在「完全磁盘访问权限」里把“微信数据工作台”拖进去并打开开关。打开后这里会自动变绿。",
            "settings_url": fda_url,
            "button_label": "去开启权限",
        }
    else:
        fda_status = "unauthorized"
        fda_item = {
            "id": "full_disk_access",
            "title": "完全磁盘访问权限（未授权）",
            "required": True,
            "granted": False,
            "fda_status": fda_status,
            "stale_after_upgrade": False,
            "level": "warn",
            "badge": "⚠️",
            "summary": "暂未确认开关状态（可能还没在这台电脑上登录过微信）。",
            "remedy": "点右侧「去开启权限」确认开关已打开，并确保电脑微信已登录过一次。",
            "settings_url": fda_url,
            "button_label": "去开启权限",
        }

    lldb_ready = bool(lldb_data.get("lldb_ready"))
    devtools_enabled = bool(lldb_data.get("devtools_enabled"))
    devtools_url = "x-apple.systempreferences:com.apple.preference.security?Privacy_DevTools"
    if not lldb_ready:
        dev_item = {
            "id": "developer_tools",
            "title": "苹果系统辅助组件",
            "required": True,
            "granted": False,
            "lldb_ready": False,
            "devtools_enabled": False,
            "level": "error",
            "badge": "❌",
            "summary": "电脑还缺少一项苹果官方自带的基础组件。",
            "remedy": "点右侧「安装苹果官方组件」，在弹出的系统窗口中点「安装」，装好后会自动变绿。",
            "settings_url": "x-apple.systempreferences:com.apple.Software-Update-Settings.extension",
            "button_label": "安装苹果官方组件",
        }
    elif devtools_enabled:
        dev_item = {
            "id": "developer_tools",
            "title": "苹果系统辅助组件",
            "required": True,
            "granted": True,
            "lldb_ready": True,
            "devtools_enabled": True,
            "level": "ok",
            "badge": "✅",
            "summary": "已准备就绪，无需额外设置。",
            "remedy": "",
            "settings_url": devtools_url,
            "button_label": "查看系统设置",
        }
    else:
        dev_item = {
            "id": "developer_tools",
            "title": "苹果系统辅助组件",
            "required": True,
            "granted": False,
            "lldb_ready": True,
            "devtools_enabled": False,
            "level": "warn",
            "badge": "⚠️",
            "summary": "已安装。下一步连接微信时如果弹出指纹或开机密码框，确认一下即可。",
            "remedy": "可以直接点「下一步」，也可点右侧提前开启。",
            "settings_url": devtools_url,
            "button_label": "打开系统设置",
        }

    is_admin = is_admin_override if is_admin_override is not None else _is_current_user_admin(user_home)
    users_url = "x-apple.systempreferences:com.apple.Users-Groups-Settings.extension"
    if devtools_enabled or is_admin:
        admin_item = {
            "id": "admin_auth",
            "title": "电脑账户验证",
            "required": False,
            "granted": True,
            "is_admin": is_admin,
            "level": "ok",
            "badge": "✅",
            "summary": "已就绪。遇到苹果系统确认框时按指纹或输开机密码即可（本工具绝不保存你的电脑密码）。",
            "remedy": "",
            "settings_url": users_url,
            "button_label": "查看用户与群组",
        }
    else:
        admin_item = {
            "id": "admin_auth",
            "title": "电脑账户验证",
            "required": False,
            "granted": False,
            "is_admin": False,
            "level": "warn",
            "badge": "⚠️",
            "summary": "当前登录的是普通账户，系统弹窗确认时需输入这台电脑管理员的用户名与密码。",
            "remedy": "请准备好这台电脑的管理员账号和密码。",
            "settings_url": users_url,
            "button_label": "打开用户与群组",
        }

    items = [fda_item, dev_item, admin_item]
    can_proceed = (fda_item["level"] == "ok") and lldb_ready
    all_green = all(it["level"] == "ok" for it in items)

    return {
        "can_proceed": can_proceed,
        "all_green": all_green,
        "full_disk_access_granted": fda_item["granted"],
        "fda_status": fda_status,
        "fda_state": {"granted": "ok", "denied": "mismatch" if stale_after_upgrade else "missing"}.get(fda_state, "unknown"),
        "stale_after_upgrade": stale_after_upgrade,
        "lldb_ready": lldb_ready,
        "devtools_enabled": devtools_enabled,
        "is_admin": is_admin,
        "omitted_note": "安心说明：本工具不控制你的鼠标键盘、不操作其他软件，因此不需要「辅助功能」或「自动化」权限。",
        "items": items,
    }


def build_environment_report(
    hw_info: Dict[str, Any],
    app_info: Dict[str, Any],
    disk_info: Dict[str, Any],
    sip_info: Dict[str, Any],
    accounts: List[Dict[str, Any]],
    fda_granted: bool = True,
) -> Dict[str, Any]:
    """生成开箱首屏 6 项软硬件环境预检报告（每项含 ✅/⚠️/❌ + 一句人话说明 + 不满足时怎么办）。"""
    is_as = bool(hw_info.get("is_apple_silicon"))
    rosetta = bool(hw_info.get("running_under_rosetta"))
    brand = str(hw_info.get("brand") or ("Apple 芯片" if is_as else "Intel 芯片"))

    # 1. 电脑型号
    if is_as:
        chip_item = {
            "id": "chip",
            "title": "电脑型号",
            "level": "ok",
            "badge": "✅",
            "value": f"Apple 芯片 · {brand}",
            "summary": f"检测到 Apple 芯片（{brand}），可直接按向导一键连接微信。",
            "remedy": "",
            "settings_url": "",
        }
    else:
        chip_item = {
            "id": "chip",
            "title": "电脑型号",
            "level": "warn",
            "badge": "⚠️",
            "value": f"Intel 芯片 · {brand}",
            "summary": f"当前为 Intel 芯片（{brand}），连接微信时按向导的分步指引操作即可。",
            "remedy": "第三步可直接使用已有连接码，或点「查看备用连接步骤」按图文提示完成。",
            "settings_url": "",
        }

    # 2. 系统版本
    mac_ver = str(hw_info.get("macos_version") or "未知")
    mac_ok = bool(hw_info.get("macos_supported", True))
    if mac_ok:
        macos_item = {
            "id": "macos",
            "title": "系统版本",
            "level": "ok",
            "badge": "✅",
            "value": f"macOS {mac_ver}",
            "summary": f"当前系统为 macOS {mac_ver}，满足运行要求。",
            "remedy": "",
            "settings_url": "",
        }
    else:
        macos_item = {
            "id": "macos",
            "title": "系统版本",
            "level": "error",
            "badge": "❌",
            "value": f"macOS {mac_ver}",
            "summary": f"当前系统版本（macOS {mac_ver}）过低，需要 macOS 11.0 或更高版本。",
            "remedy": "请打开「系统设置 → 通用 → 软件更新」升级系统后再使用。",
            "settings_url": "x-apple.systempreferences:com.apple.Software-Update-Settings.extension",
        }

    # 3. 电脑微信版本
    installed = bool(app_info.get("installed"))
    wx_ver = str(app_info.get("version") or "").strip()
    ver_t = parse_version_tuple(wx_ver) if wx_ver else (0, 0, 0)
    acct_note = (
        f"，已识别 {len(accounts)} 个登录过的微信号"
        if accounts
        else ("（请确认已在电脑微信扫码登录过一次）" if fda_granted else "（下一步开启权限后会自动识别你的微信号）")
    )

    if not installed or not wx_ver:
        wx_tier = "missing"
        wx_route = "none"
        wx_route_label = "需先安装官方微信"
        wx_ver_item = {
            "id": "wechat_version",
            "title": "电脑微信版本",
            "level": "error",
            "badge": "❌",
            "value": "未检测到电脑微信",
            "tier": wx_tier,
            "route": wx_route,
            "route_label": wx_route_label,
            "summary": "尚未在「应用程序」文件夹找到电脑版微信。",
            "remedy": "请先从微信官网（weixin.qq.com）或 Mac App Store 安装官方版微信，扫码登录一次后再点「重新检测」。",
            "settings_url": "",
        }
    elif ver_t[0] < 4:
        wx_tier = "unsupported"
        wx_route = "none"
        wx_route_label = "版本过旧需升级"
        wx_ver_item = {
            "id": "wechat_version",
            "title": "电脑微信版本",
            "level": "error",
            "badge": "❌",
            "value": f"微信 v{wx_ver}",
            "tier": wx_tier,
            "route": wx_route,
            "route_label": wx_route_label,
            "summary": f"当前微信版本（v{wx_ver}）过旧，需要 Mac 微信 4.0 及以上版本。",
            "remedy": "请在微信内检查更新，或去微信官网下载最新版微信并登录一次后再点「重新检测」。",
            "settings_url": "",
        }
    elif ver_t >= (4, 2, 0):
        wx_tier = "4.2+"
        wx_route = "B_wxkey_42" if is_as else "A_lldb_sip"
        wx_route_label = "一键连接" if is_as else "备用连接步骤"
        wx_ver_item = {
            "id": "wechat_version",
            "title": "电脑微信版本",
            "level": "ok" if is_as else "warn",
            "badge": "✅" if is_as else "⚠️",
            "value": f"微信 v{wx_ver}",
            "tier": wx_tier,
            "route": wx_route,
            "route_label": wx_route_label,
            "summary": (
                f"已安装微信 v{wx_ver}{acct_note}。到第三步连接时，在弹出的微信窗口点一下「进入微信」即可完成。"
                if is_as
                else f"已安装微信 v{wx_ver}{acct_note}。到第三步可按向导分步指引完成连接。"
            ),
            "remedy": "" if is_as else "在第三步点击「查看备用连接步骤」照着做即可。",
            "settings_url": "",
        }
    elif ver_t >= (4, 1, 10):
        wx_tier = "4.15"
        wx_route = "B_wxkey_41" if is_as else "A_lldb_sip"
        wx_route_label = "自动连接" if is_as else "备用连接步骤"
        wx_ver_item = {
            "id": "wechat_version",
            "title": "电脑微信版本",
            "level": "ok" if is_as else "warn",
            "badge": "✅" if is_as else "⚠️",
            "value": f"微信 v{wx_ver}",
            "tier": wx_tier,
            "route": wx_route,
            "route_label": wx_route_label,
            "summary": (
                f"已安装微信 v{wx_ver}{acct_note}。到第三步连接时通常会自动进入并完成，无需复杂操作。"
                if is_as
                else f"已安装微信 v{wx_ver}{acct_note}。到第三步可按向导分步指引完成连接。"
            ),
            "remedy": "" if is_as else "在第三步点击「查看备用连接步骤」照着做即可。",
            "settings_url": "",
        }
    else:
        # 4.0.0 <= ver < 4.1.10
        wx_tier = "4.0-4.1.9"
        wx_route = "A_legacy_scan"
        wx_route_label = "建议先更新微信"
        wx_ver_item = {
            "id": "wechat_version",
            "title": "电脑微信版本",
            "level": "warn",
            "badge": "⚠️",
            "value": f"微信 v{wx_ver}",
            "tier": wx_tier,
            "route": wx_route,
            "route_label": wx_route_label,
            "summary": f"当前微信版本较早（v{wx_ver}{acct_note}）。更新到最新版微信后连接最省事。",
            "remedy": "建议去微信官网或 App Store 把微信更新到最新版后点「重新检测」；不想更新也可在第三步用备用步骤连接。",
            "settings_url": "",
        }

    # 4. 微信官方正版状态（不向用户暴露任何代码签名术语）
    sig_valid = bool(app_info.get("signature_valid"))
    sig_tampered = bool(app_info.get("signature_tampered"))
    if not installed:
        sig_item = {
            "id": "wechat_signature",
            "title": "微信官方正版状态",
            "level": "error",
            "badge": "❌",
            "value": "待安装微信",
            "summary": "尚未检测到电脑版微信。",
            "remedy": "安装腾讯官方正版微信后点「重新检测」即可。",
            "settings_url": "",
        }
    elif sig_tampered or not sig_valid:
        sig_item = {
            "id": "wechat_signature",
            "title": "微信官方正版状态",
            "level": "error",
            "badge": "❌",
            "value": "非腾讯官方原版",
            "summary": "检测到当前电脑上的微信被第三方工具改动过（非腾讯官方原版），为保护你的账号安全已暂停操作。",
            "remedy": "请把「应用程序」里的微信移到废纸篓，从微信官网（weixin.qq.com）或 App Store 重新安装腾讯官方正版微信后再试（聊天记录不会丢）。",
            "settings_url": "",
        }
    else:
        sig_item = {
            "id": "wechat_signature",
            "title": "微信官方正版状态",
            "level": "ok",
            "badge": "✅",
            "value": "腾讯官方正版",
            "summary": "已确认是腾讯官方正版微信。本工具只读取你自己电脑上的聊天记录，不会修改、上传或删除任何数据。",
            "remedy": "",
            "settings_url": "",
        }

    # 5. 电脑可用空间
    disk_item = {
        "id": "disk_space",
        "title": disk_info["title"],
        "level": disk_info["level"],
        "badge": disk_info["badge"],
        "value": f"剩余 {format_bytes_human(disk_info['free_bytes'])}",
        "summary": disk_info["summary"],
        "remedy": disk_info["remedy"],
        "settings_url": disk_info["settings_url"] if disk_info["level"] != "ok" else "",
    }

    sip_disabled = bool(sip_info.get("sip_disabled"))
    b_available = is_as and installed and (not sig_tampered) and sig_valid and (ver_t >= (4, 1, 10))
    items = [chip_item, macos_item, wx_ver_item, sig_item, disk_item]
    if not b_available and not sip_disabled and installed and not sig_tampered and ver_t[0] >= 4:
        items.append(
            {
                "id": "fallback_hint",
                "title": "连接准备提示",
                "level": "warn",
                "badge": "⚠️",
                "value": "建议先更新微信",
                "summary": "当前环境未能直接使用一键连接，先把微信更新到最新版会省事很多。",
                "remedy": "若使用 Apple 芯片电脑，更新微信到最新版即可直接一键连接；否则可在第三步按图文指引操作。",
                "settings_url": "",
            }
        )
    has_error = any(it["level"] == "error" for it in items)
    has_warn = any(it["level"] == "warn" for it in items)
    overall = "error" if has_error else ("warn" if has_warn else "ok")

    return {
        "overall_level": overall,
        "can_proceed": not has_error,
        "mainline_b_available": b_available,
        "chip": hw_info,
        "wechat_tier": wx_tier,
        "wechat_route": wx_route,
        "wechat_route_label": wx_route_label,
        "disk": disk_info,
        "items": items,
    }


def build_entry_gates(
    app_info: Dict[str, Any],
    permissions_report: Dict[str, Any],
    lldb_info: Dict[str, Any],
    login_info: Dict[str, Any],
    accounts: List[Dict[str, Any]],
    configured_wxid: str,
    configured_display_name: str,
    config_ready: bool,
    pending_official_backup: bool = False,
    disk_info: Optional[Dict[str, Any]] = None,
    hw_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """构建开箱第一屏 6 项入口拦截门禁（六项任一不满足当场给出一步动作，不进后续流程再失败）：
    1. 微信官方正版状态未变
    2. 完全磁盘访问权限在不在
    3. 苹果系统辅助组件可用
    4. 电脑微信是否已登录
    5. 当前登录的是哪个微信号
    6. 当前微信号钥匙在不在
    """
    fda_url = "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"
    wx_download_url = "https://weixin.qq.com/"

    installed = bool(app_info.get("installed"))
    wx_ver = str(app_info.get("version") or "").strip()
    ver_t = parse_version_tuple(wx_ver) if wx_ver else (0, 0, 0)
    sig_valid = bool(app_info.get("signature_valid"))
    sig_tampered = bool(app_info.get("signature_tampered"))

    if not installed or not wx_ver:
        gate_official = {
            "id": "official_wechat",
            "title": "电脑微信官方正版",
            "level": "error",
            "badge": "❌",
            "value": "未安装",
            "summary": "尚未检测到电脑版微信。",
            "remedy": "点右侧「前往官网下载微信」，安装官方正版并登录一次后再点重新检测。",
            "action_id": "open_wechat_download",
            "button_label": "前往官网下载微信",
            "settings_url": wx_download_url,
            "required": True,
            "granted": False,
        }
    elif ver_t[0] < 4:
        gate_official = {
            "id": "official_wechat",
            "title": "电脑微信官方正版",
            "level": "error",
            "badge": "❌",
            "value": f"v{wx_ver} 需升级",
            "summary": f"当前微信版本（v{wx_ver}）过旧，需要更新到 4.0 及以上版本。",
            "remedy": "点右侧「前往官网更新微信」，升级登录一次后再点重新检测（聊天记录不会丢）。",
            "action_id": "open_wechat_download",
            "button_label": "前往官网更新微信",
            "settings_url": wx_download_url,
            "required": True,
            "granted": False,
        }
    elif sig_tampered or not sig_valid:
        if pending_official_backup:
            gate_official = {
                "id": "official_wechat",
                "title": "电脑微信官方正版",
                "level": "error",
                "badge": "❌",
                "value": "待恢复正版",
                "summary": "检测到电脑微信还未恢复为腾讯官方原版，已暂停后续流程保护账号安全。",
                "remedy": "点右侧「恢复官方正版微信」，几秒即可恢复完成。",
                "action_id": "restore_official_wechat",
                "button_label": "恢复官方正版微信",
                "settings_url": "",
                "required": True,
                "granted": False,
            }
        else:
            gate_official = {
                "id": "official_wechat",
                "title": "电脑微信官方正版",
                "level": "error",
                "badge": "❌",
                "value": "非腾讯官方原版",
                "summary": "检测到当前微信被其他工具改动过，为保护账号安全已暂停连接。",
                "remedy": "点右侧「前往官网重装正版微信」覆盖安装官方微信即可（本地聊天记录不会丢失）。",
                "action_id": "open_wechat_download",
                "button_label": "前往官网重装正版微信",
                "settings_url": wx_download_url,
                "required": True,
                "granted": False,
            }
    else:
        gate_official = {
            "id": "official_wechat",
            "title": "电脑微信官方正版",
            "level": "ok",
            "badge": "✅",
            "value": f"腾讯官方正版 v{wx_ver}",
            "summary": f"已确认是腾讯官方正版微信（v{wx_ver}），只读取本地记录，绝不改动或上传。",
            "remedy": "",
            "action_id": "",
            "button_label": "",
            "settings_url": "",
            "required": True,
            "granted": True,
        }

    fda_granted = bool(permissions_report.get("full_disk_access_granted"))
    fda_status = str(permissions_report.get("fda_status") or ("granted" if fda_granted else "unauthorized"))
    stale_fda = bool(permissions_report.get("stale_after_upgrade"))
    if fda_granted:
        gate_fda = {
            "id": "full_disk_access",
            "title": "完全磁盘访问权限",
            "level": "ok",
            "badge": "✅",
            "value": "已开启",
            "fda_status": "granted",
            "stale_after_upgrade": False,
            "summary": "已开启。工作台可以正常只读查看你的本地微信聊天记录。",
            "remedy": "",
            "action_id": "",
            "button_label": "",
            "settings_url": fda_url,
            "required": True,
            "granted": True,
        }
    elif fda_status == "mismatch" or stale_fda:
        gate_fda = {
            "id": "full_disk_access",
            "title": "完全磁盘访问权限",
            "level": "error",
            "badge": "❌",
            "value": "需重新打开一次",
            "fda_status": "mismatch",
            "stale_after_upgrade": True,
            "summary": "因为换了新版本，需要先在列表里删掉旧的“微信数据工作台”再把新的拖进去。",
            "remedy": "点右侧「去重新授权」，按弹出的引导把图标拖进列表并打开开关，生效后自动继续（原数据不受影响）。",
            "action_id": "open_fda_settings",
            "button_label": "去重新授权",
            "settings_url": fda_url,
            "required": True,
            "granted": False,
        }
    else:
        gate_fda = {
            "id": "full_disk_access",
            "title": "完全磁盘访问权限",
            "level": "error",
            "badge": "❌",
            "value": "尚未开启",
            "fda_status": "unauthorized",
            "stale_after_upgrade": False,
            "summary": "还没开启。开启后本工具才能只读查看你电脑上的微信聊天记录。",
            "remedy": "点右侧「去开启完全磁盘访问」，把“微信数据工作台”拖进列表并打开开关，打开后会自动变绿。",
            "action_id": "open_fda_settings",
            "button_label": "去开启完全磁盘访问",
            "settings_url": fda_url,
            "required": True,
            "granted": False,
        }

    lldb_ok = bool(lldb_info.get("lldb_ready"))
    if lldb_ok:
        gate_lldb = {
            "id": "lldb_ready",
            "title": "苹果系统辅助组件",
            "level": "ok",
            "badge": "✅",
            "value": "已就绪",
            "lldb_ready": True,
            "summary": "苹果系统自带辅助组件已就绪，无需额外安装。",
            "remedy": "",
            "action_id": "",
            "button_label": "",
            "settings_url": "",
            "required": True,
            "granted": True,
        }
    else:
        gate_lldb = {
            "id": "lldb_ready",
            "title": "苹果系统辅助组件",
            "level": "error",
            "badge": "❌",
            "value": "待安装",
            "lldb_ready": False,
            "summary": "电脑还缺少一项苹果系统自带的基础辅助组件。",
            "remedy": "点右侧「安装苹果官方组件」，在系统弹窗点「安装」，装好后会自动继续。",
            "action_id": "install_clt",
            "button_label": "安装苹果官方组件",
            "settings_url": "x-apple.systempreferences:com.apple.Software-Update-Settings.extension",
            "required": True,
            "granted": False,
        }

    logged_in = bool(login_info.get("logged_in"))
    logged_wxid = str(login_info.get("logged_in_wxid") or "").strip()
    logged_disp = str(login_info.get("logged_in_display_name") or login_info.get("logged_in_nickname") or "").strip()
    logged_alias = str(login_info.get("logged_in_alias") or "").strip()
    if logged_in and logged_wxid:
        acct_human = logged_disp or "当前微信号"
        if logged_alias and logged_alias != logged_wxid and logged_alias not in acct_human:
            acct_human_full = f"{acct_human}（微信号：{logged_alias}）"
        else:
            acct_human_full = acct_human
        gate_login = {
            "id": "wechat_logged_in",
            "title": "电脑微信登录状态",
            "level": "ok",
            "badge": "✅",
            "value": "已登录",
            "summary": "电脑版微信当前已登录并正常写入本地消息。",
            "remedy": "",
            "action_id": "",
            "button_label": "",
            "settings_url": "",
            "required": True,
            "granted": True,
        }
        gate_acct = {
            "id": "logged_in_account",
            "title": "当前登录的微信号",
            "level": "ok",
            "badge": "✅",
            "value": acct_human,
            "summary": f"当前电脑微信正在登录：{acct_human_full}。",
            "remedy": "",
            "action_id": "",
            "button_label": "",
            "settings_url": "",
            "required": True,
            "granted": True,
        }
    elif not fda_granted:
        gate_login = {
            "id": "wechat_logged_in",
            "title": "电脑微信登录状态",
            "level": "error",
            "badge": "⏳",
            "value": "待开启磁盘权限后确认",
            "summary": "开启上方「完全磁盘访问权限」后，会自动识别微信登录状态（并非未登录微信）。",
            "remedy": "请先点击上方「去开启完全磁盘访问」或「去重新授权」打开开关。",
            "action_id": "open_fda_settings",
            "button_label": "去开启完全磁盘访问",
            "settings_url": fda_url,
            "required": True,
            "granted": False,
        }
        gate_acct = {
            "id": "logged_in_account",
            "title": "当前登录的微信号",
            "level": "error",
            "badge": "⏳",
            "value": "待开启磁盘权限后识别",
            "summary": "开启完全磁盘访问权限后，会自动显示你的微信昵称与头像。",
            "remedy": "先开启上方完全磁盘访问权限即可自动显示。",
            "action_id": "open_fda_settings",
            "button_label": "去开启完全磁盘访问",
            "settings_url": fda_url,
            "required": True,
            "granted": False,
        }
    else:
        gate_login = {
            "id": "wechat_logged_in",
            "title": "电脑微信登录状态",
            "level": "error",
            "badge": "❌",
            "value": "未检测到登录",
            "summary": "没有检测到已登录的电脑微信。",
            "remedy": "点右侧「打开微信」，在电脑微信里扫码或点「进入微信」登录好后再继续。",
            "action_id": "open_wechat",
            "button_label": "打开微信",
            "settings_url": "",
            "required": True,
            "granted": False,
        }
        gate_acct = {
            "id": "logged_in_account",
            "title": "当前登录的微信号",
            "level": "error",
            "badge": "❌",
            "value": "等待微信登录",
            "summary": "请先在电脑微信上登录你要查看的微信号，登录后这里会自动显示账号名称。",
            "remedy": "点右侧「打开微信」，登录完成后会自动识别当前微信号。",
            "action_id": "open_wechat",
            "button_label": "打开微信",
            "settings_url": "",
            "required": True,
            "granted": False,
        }

    by_wxid = {str(a.get("myWxid") or ""): a for a in accounts}
    target_wxid = logged_wxid or configured_wxid or (str(accounts[0].get("myWxid") or "") if accounts else "")
    target_acct = by_wxid.get(target_wxid) or {}
    target_name = str(
        target_acct.get("display_name")
        or (configured_display_name if target_wxid == configured_wxid else "")
        or logged_disp
        or "当前微信号"
    ).strip()
    target_key_valid = bool(target_acct.get("key_valid")) or (
        bool(config_ready) and bool(configured_wxid) and target_wxid == configured_wxid
    )
    target_key_partial = bool(target_acct.get("key_partial", False))
    target_covers = int(target_acct.get("covers_dbs") or 0)
    target_total = int(target_acct.get("total_dbs") or target_acct.get("dbCount") or 0)

    prereq_gates = [gate_official, gate_fda, gate_lldb, gate_login, gate_acct]
    disk_ok = bool((disk_info or {}).get("sufficient", True))
    macos_ok = bool((hw_info or {}).get("macos_supported", True))
    prerequisites_ready = (
        all(g["level"] == "ok" for g in prereq_gates)
        and disk_ok
        and macos_ok
    )

    if target_key_valid and not target_key_partial:
        gate_key = {
            "id": "key_status",
            "title": "当前微信号钥匙状态",
            "level": "ok",
            "badge": "✅",
            "value": "已连接 ✓",
            "summary": f"「{target_name}」钥匙已就绪，不用重复获取，可直接进入工作台查看记录。",
            "remedy": "",
            "action_id": "enter_workbench",
            "button_label": "直接进入工作台",
            "settings_url": "",
            "required": True,
            "granted": True,
        }
    elif target_key_valid and target_key_partial:
        gate_key = {
            "id": "key_status",
            "title": "当前微信号钥匙状态",
            "level": "warn",
            "badge": "⚠️",
            "value": f"覆盖 {target_covers}/{target_total} 个库",
            "summary": f"「{target_name}」已连接，但还有少量新增本地库未覆盖（{target_covers}/{target_total}）。",
            "remedy": "可直接进入工作台使用，或在方便时点右侧「补取钥匙」补齐。",
            "action_id": "start_key_capture" if prerequisites_ready else "",
            "button_label": "补取钥匙" if prerequisites_ready else "",
            "settings_url": "",
            "required": False,
            "granted": True,
        }
    else:
        gate_key = {
            "id": "key_status",
            "title": "当前微信号钥匙状态",
            "level": "error",
            "badge": "🔑",
            "value": "尚未获取钥匙",
            "summary": (
                f"前五项环境已就绪，现在点右侧「获取钥匙」即可连接「{target_name}」。"
                if prerequisites_ready
                else "还没有钥匙；请先按上方提示补齐标红的环境或权限项，再获取钥匙。"
            ),
            "remedy": (
                "点右侧「获取钥匙」，按提示点一下「进入微信」即可完成连接。"
                if prerequisites_ready
                else "先补齐上方未就绪项后，这里即可一键获取钥匙。"
            ),
            "action_id": "start_key_capture" if prerequisites_ready else "",
            "button_label": "获取钥匙" if prerequisites_ready else "",
            "settings_url": "",
            "required": True,
            "granted": False,
        }

    gate_items = [gate_official, gate_fda, gate_lldb, gate_login, gate_acct, gate_key]

    if not macos_ok:
        mac_ver = str((hw_info or {}).get("macos_version") or "未知")
        gate_items.insert(
            0,
            {
                "id": "macos_version",
                "title": "电脑系统版本",
                "level": "error",
                "badge": "❌",
                "value": f"macOS {mac_ver}",
                "summary": f"当前系统版本（macOS {mac_ver}）过低，需要 macOS 11.0 或以上。",
                "remedy": "点右侧「打开软件更新」升级系统后再使用。",
                "action_id": "open_software_update",
                "button_label": "打开软件更新",
                "settings_url": "x-apple.systempreferences:com.apple.Software-Update-Settings.extension",
                "required": True,
                "granted": False,
            },
        )
    if disk_info is not None and not disk_ok:
        gate_items.insert(
            0,
            {
                "id": "disk_space",
                "title": "电脑可用空间",
                "level": "error",
                "badge": "❌",
                "value": f"剩余 {format_bytes_human(disk_info['free_bytes'])}",
                "summary": disk_info["summary"],
                "remedy": disk_info["remedy"],
                "action_id": "open_storage_settings",
                "button_label": "打开储存空间清理",
                "settings_url": disk_info["settings_url"],
                "required": True,
                "granted": False,
            },
        )

    can_enter_directly = bool(target_key_valid and fda_granted and gate_official["level"] == "ok")
    first_prereq_blocker = next(
        (g for g in gate_items if g["id"] != "key_status" and g["level"] == "error"),
        None,
    )
    blocking_gate = first_prereq_blocker or (gate_key if gate_key["level"] == "error" else None)

    return {
        "all_six_ready": all(g["level"] == "ok" for g in gate_items),
        "prerequisites_ready": prerequisites_ready,
        "can_start_key_capture": prerequisites_ready,
        "can_enter_workbench_directly": can_enter_directly,
        "target_wxid": target_wxid,
        "target_display_name": target_name,
        "blocking_gate_id": str(blocking_gate["id"]) if blocking_gate else "",
        "blocking_remedy": str(blocking_gate["remedy"] or blocking_gate["summary"]) if blocking_gate else "",
        "blocking_action_id": str(blocking_gate.get("action_id") or "") if blocking_gate else "",
        "blocking_button_label": str(blocking_gate.get("button_label") or "") if blocking_gate else "",
        "items": gate_items,
    }


def preflight_check(
    config_path: Optional[Path] = None,
    xwechat_root: Optional[Path] = None,
    wechat_app_path: Path = Path("/Applications/WeChat.app"),
    backup_app_path: Optional[Path] = None,
    shadow_root: Optional[Path] = None,
    user_home: Optional[str] = None,
    inspector: Callable[[Path], Dict[str, Any]] = inspect_wechat_app,
    hw_overrides: Optional[Dict[str, Any]] = None,
    disk_overrides: Optional[Dict[str, Any]] = None,
    fda_probe_fn: Optional[Callable[[Path, Optional[Path]], Tuple[str, str]]] = None,
    is_admin_override: Optional[bool] = None,
    had_prior_setup_override: Optional[bool] = None,
    keychain_backend: Optional[KeychainBackend] = None,
    lldb_override: Optional[Dict[str, Any]] = None,
    logged_in_wxid_override: Optional[str] = None,
    lsof_output_override: Optional[str] = None,
    running_pids_override: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """执行纯只读前置环境、权限与密钥就绪状态检查（供桌面壳开箱引导与 CLI 展示，零明文密钥输出）。"""
    config_path = (
        Path(config_path)
        if config_path is not None
        else resolve_default_config_path(code_root=PROJECT_ROOT, user_home=user_home)
    )
    app_info = inspector(wechat_app_path)
    bak_path = Path(backup_app_path) if backup_app_path is not None else default_backup_app_path(wechat_app_path)
    pending_backup = bak_path.exists() and _is_official_wechat_signature(inspector(bak_path))
    if pending_backup and app_info.get("signature_tampered"):
        app_info = dict(app_info)
        app_info["signature_tampered"] = False
        app_info["signature_detail"] = (
            f"检测到上次未还原的官方正版备份，启动获取或点击恢复将立即秒级还原官方签名 (TeamIdentifier={OFFICIAL_WECHAT_TEAM_ID})"
        )

    sip_info = check_sip_status()
    lldb_info = dict(lldb_override) if lldb_override is not None else check_lldb_status()
    accounts = discover_wechat_accounts(xwechat_root)
    caches = discover_cached_key_candidates(user_home)

    config_exists = config_path.is_file()
    config_valid = False
    config_key_saved = False
    configured_wxid = ""
    configured_display_name = ""
    config_detail = "首次使用，待连接电脑微信"

    configured_db_base = ""
    acct_mgr = AccountManager(
        config_path=config_path,
        keychain_backend=keychain_backend,
        read_only=True,
    )
    pub_by_wxid: Dict[str, Dict[str, Any]] = {}
    if config_exists:
        try:
            pub_bundle = acct_mgr.list_accounts_public()
            pub_by_wxid = {str(a.get("wxid") or ""): a for a in pub_bundle.get("accounts", [])}
            acct_rec = acct_mgr.resolve_account_record()
            configured_wxid = str(acct_rec.get("wxid") or "")
            cur_pub = pub_by_wxid.get(configured_wxid) or {}
            configured_display_name = str(cur_pub.get("display_name") or configured_wxid or "")
            has_decrypted_copy = bool(cur_pub.get("has_decrypted_data", False))
            db_base = str(acct_rec.get("dbPath") or "").strip()
            configured_db_base = db_base
            sec_res = acct_mgr.resolve_account_secret(configured_wxid) if configured_wxid else {"secret": None}
            sec_bundle = sec_res.get("secret") or {}
            dk = str(sec_bundle.get("decryptKey") or "").strip()
            config_key_saved = bool(dk and configured_wxid)
            salt_map = sec_bundle.get("dbSaltKeys") if isinstance(sec_bundle.get("dbSaltKeys"), dict) else None
            storage_tag = "本机安全保存" if sec_res.get("key_storage") == "keychain" else "本机受保护文件"
            if dk and configured_wxid and db_base:
                db_storage = Path(db_base).expanduser() / configured_wxid / "db_storage"
                try:
                    if db_storage.is_dir():
                        v = validate_key_against_account(db_storage, dk, salt_keys=salt_map)
                        config_valid = bool(v["valid"])
                        config_detail = (
                            f"已连接微信号（{configured_display_name} · {storage_tag}）"
                            if config_valid
                            else f"当前微信号连接需重新确认（{configured_display_name}）"
                        )
                    elif has_decrypted_copy:
                        config_valid = True
                        config_detail = f"已连接微信号 {configured_display_name}（{storage_tag}；同步新消息前请刷新完全磁盘访问权限）"
                    else:
                        config_detail = "当前微信数据文件夹暂不可访问"
                except PermissionError:
                    if has_decrypted_copy or config_key_saved:
                        config_valid = True
                        config_detail = f"已连接微信号 {configured_display_name}（{storage_tag}；请在系统设置刷新完全磁盘访问权限以同步新消息）"
                    else:
                        config_detail = "尚未开启完全磁盘访问权限"
            else:
                config_detail = "当前微信号尚未完成连接"
        except Exception as exc:
            config_detail = f"读取或验证账号配置失败: {exc}"

    # 为每个扫描到的本机账号补齐 昵称 + 微信号(alias) + 头像（含本地 head_imgs 缓存回退）与已连接标记
    enriched_accounts: List[Dict[str, Any]] = []
    for idx, item in enumerate(accounts, start=1):
        wxid_item = str(item.get("myWxid") or "").strip()
        pub_entry = pub_by_wxid.get(wxid_item)
        already_added = pub_entry is not None
        key_saved = False
        key_valid = False
        key_storage = "missing"
        raw_nick = str(pub_entry.get("nickname") or "") if pub_entry else ""
        if raw_nick.startswith("账号") and raw_nick[2:].isdigit():
            raw_nick = ""
        alias_item = str(pub_entry.get("alias") or "") if pub_entry else ""
        avatar_item = str(pub_entry.get("avatar_url") or "") if pub_entry else ""

        sec_cand: Optional[Dict[str, Any]] = None
        if already_added:
            sec_info = acct_mgr.resolve_account_secret(wxid_item)
            sec_cand = sec_info.get("secret")
            key_storage = str(sec_info.get("key_storage") or "missing")
        elif acct_mgr.keychain.is_available() and wxid_item:
            kc_sec, _ = acct_mgr.keychain.get_secret(wxid_item)
            if kc_sec and kc_sec.get("decryptKey"):
                sec_cand = kc_sec
                key_storage = "keychain"

        if sec_cand and sec_cand.get("decryptKey"):
            dk_item = str(sec_cand.get("decryptKey") or "").strip()
            salts_item = sec_cand.get("dbSaltKeys") if isinstance(sec_cand.get("dbSaltKeys"), dict) else None
            key_saved = bool(dk_item)
            try:
                cov_item = evaluate_account_key_coverage(
                    Path(item["dbStoragePath"]),
                    dk_item,
                    salt_keys=salts_item,
                )
                key_valid = bool(cov_item["valid"])
                covers_dbs = int(cov_item["covers_dbs"])
                total_dbs = int(cov_item["total_dbs"])
                key_partial = bool(cov_item["partial"])
            except Exception:
                key_valid = False
                covers_dbs = 0
                total_dbs = int(item.get("dbCount") or 0)
                key_partial = False
        else:
            covers_dbs = 0
            total_dbs = int(item.get("dbCount") or 0)
            key_partial = False

        if not avatar_item:
            avatar_item = probe_local_container_avatar_data_uri(
                Path(item["dbPath"]),
                wxid_item,
                user_home=user_home,
            )

        date_only = str(item.get("latestActive") or "-").split(" ")[0]
        fallback_label = f"账号{idx}（最近活跃 {date_only}）"
        human_display_name = raw_nick if raw_nick else fallback_label

        enriched_accounts.append(
            {
                **item,
                "already_added": already_added,
                "key_saved": key_saved,
                "key_valid": key_valid,
                "key_partial": key_partial,
                "covers_dbs": covers_dbs,
                "total_dbs": total_dbs,
                "key_storage": key_storage,
                "nickname": raw_nick,
                "alias": alias_item,
                "avatar_url": avatar_item,
                "display_name": human_display_name,
            }
        )
    accounts = enriched_accounts

    running_pids = (
        list(running_pids_override)
        if running_pids_override is not None
        else ([] if _is_offline_only() else wcdb_tool.find_wechat_pids())
    )
    login_info = detect_logged_in_wechat_account(
        accounts=accounts,
        wechat_app_path=wechat_app_path,
        running_pids=running_pids_override if running_pids_override is not None else (None if _is_offline_only() else running_pids),
        logged_in_wxid_override=logged_in_wxid_override,
        lsof_output_override=lsof_output_override,
    )
    logged_in_wxid = str(login_info.get("logged_in_wxid") or "").strip()
    if len(accounts) == 1:
        recommended_wxid = str(accounts[0]["myWxid"])
    elif logged_in_wxid and any(a["myWxid"] == logged_in_wxid for a in accounts):
        recommended_wxid = logged_in_wxid
    else:
        recommended_wxid = configured_wxid or (accounts[0]["myWxid"] if accounts else "")
    recommended_mode = resolve_default_mode(app_info)
    recommended_wxkey_mode = resolve_wxkey_mode(app_info)

    hw_info = inspect_hardware_and_os(**(hw_overrides or {}))
    disk_kw = dict(disk_overrides or {})
    disk_info = inspect_shadow_disk_space(
        wechat_app_path=wechat_app_path,
        user_home=user_home,
        shadow_root=shadow_root,
        **disk_kw,
    )
    effective_xwechat_root: Optional[Path] = (
        Path(xwechat_root)
        if xwechat_root is not None
        else (Path(configured_db_base).expanduser() if configured_db_base else None)
    )
    permissions_report = inspect_macos_permissions(
        user_home=user_home,
        xwechat_root=effective_xwechat_root,
        lldb_info=lldb_info,
        fda_probe_fn=fda_probe_fn,
        is_admin_override=is_admin_override,
        config_path=config_path,
        had_prior_setup_override=had_prior_setup_override,
        use_shell_signing=True,
    )
    environment_report = build_environment_report(
        hw_info=hw_info,
        app_info=app_info,
        disk_info=disk_info,
        sip_info=sip_info,
        accounts=accounts,
        fda_granted=bool(permissions_report.get("full_disk_access_granted", True)),
    )
    entry_gates = build_entry_gates(
        app_info=app_info,
        permissions_report=permissions_report,
        lldb_info=lldb_info,
        login_info=login_info,
        accounts=accounts,
        configured_wxid=configured_wxid,
        configured_display_name=configured_display_name,
        config_ready=config_valid,
        pending_official_backup=pending_backup,
        disk_info=disk_info,
        hw_info=hw_info,
    )

    return {
        "status": "ok",
        "data_root": str(config_path.parent),
        "config_exists": config_exists,
        "config_ready": config_valid,
        "config_key_saved": config_key_saved,
        "config_detail": config_detail,
        "configured_wxid": configured_wxid,
        "configured_display_name": configured_display_name,
        "recommended_wxid": recommended_wxid,
        "recommended_mode": recommended_mode,
        "recommended_wxkey_mode": recommended_wxkey_mode,
        "wxkey_ready": bool(
            lldb_info.get("lldb_ready")
            and app_info.get("installed")
            and not app_info.get("signature_tampered")
            and environment_report.get("mainline_b_available", False)
            and disk_info.get("sufficient", True)
        ),
        "pending_official_backup": pending_backup,
        "wechat_running": len(running_pids) > 0 or bool(login_info.get("logged_in")),
        "wechat_logged_in": bool(login_info.get("logged_in")),
        "logged_in_wxid": logged_in_wxid,
        "logged_in_nickname": str(login_info.get("logged_in_nickname") or ""),
        "logged_in_display_name": str(login_info.get("logged_in_display_name") or ""),
        "logged_in_alias": str(login_info.get("logged_in_alias") or ""),
        "wechat_app": app_info,
        "sip": sip_info,
        "lldb": lldb_info,
        "environment": environment_report,
        "permissions": permissions_report,
        "entry_gates": entry_gates,
        "accounts": [
            {
                "myWxid": a["myWxid"],
                "dbPath": a["dbPath"],
                "dbCount": a["dbCount"],
                "latestActive": a["latestActive"],
                "already_added": bool(a.get("already_added", False)),
                "key_saved": bool(a.get("key_saved", False)),
                "key_valid": bool(a.get("key_valid", False)),
                "key_partial": bool(a.get("key_partial", False)),
                "covers_dbs": int(a.get("covers_dbs") or 0),
                "total_dbs": int(a.get("total_dbs") or a.get("dbCount") or 0),
                "key_storage": str(a.get("key_storage") or "missing"),
                "nickname": str(a.get("nickname") or ""),
                "alias": str(a.get("alias") or ""),
                "avatar_url": str(a.get("avatar_url") or ""),
                "display_name": str(a.get("display_name") or ""),
                "is_logged_in": bool(logged_in_wxid and a["myWxid"] == logged_in_wxid),
            }
            for a in accounts
        ],
        "external_cache_available": len(caches) > 0,
        "external_cache_sources": sorted({c["source"] for c in caches}),
    }


def save_config_safely(
    config_path: Path,
    decrypt_key: str,
    my_wxid: str,
    db_path: str,
    image_xor_key: int,
    image_aes_key: str,
    db_salt_keys: Optional[Dict[str, str]] = None,
    base_decrypted_dir: Optional[Path] = None,
    keychain_backend: Optional[KeychainBackend] = None,
) -> Path:
    """取钥匙模块写配置的统一出口：接入多账号隔离存储与 macOS 钥匙串优先保存（不可用时自动回退 0600 config.json）。"""
    config_path = Path(config_path)
    persist_captured_account_credentials(
        config_path=config_path,
        decrypt_key=decrypt_key,
        my_wxid=my_wxid,
        db_path=db_path,
        image_xor_key=image_xor_key,
        image_aes_key=image_aes_key,
        db_salt_keys=db_salt_keys,
        base_decrypted_dir=base_decrypted_dir,
        keychain_backend=keychain_backend,
        set_current=True,
    )
    return config_path


def setup_key_and_sync(
    mode: str = "auto",
    config_path: Optional[Path] = None,
    decrypted_dir: Optional[Path] = None,
    target_wxid: str = "",
    xwechat_root: Optional[Path] = None,
    manual_key_hex: str = "",
    wechat_app_path: Path = Path("/Applications/WeChat.app"),
    backup_app_path: Optional[Path] = None,
    shadow_root: Optional[Path] = None,
    user_home: Optional[str] = None,
    run_sync: bool = True,
    lldb_timeout: int = 300,
    status_file: Optional[Path] = None,
    inspector: Callable[[Path], Dict[str, Any]] = inspect_wechat_app,
    cmd_runner: Callable[[List[str]], subprocess.CompletedProcess] = _default_cmd_runner,
    process_killer: Callable[[], None] = _terminate_wechat_processes,
    memory_provider: Optional[Callable[[], List[bytes]]] = None,
    passphrase_provider: Optional[Callable[[], str]] = None,
    passphrase_list_provider: Optional[Callable[[], List[str]]] = None,
    wxkey_candidate_provider: Optional[Callable[[Path, Optional[Path], Dict[str, Any]], List[str]]] = None,
    state_history_out: Optional[List[str]] = None,
    keychain_backend: Optional[KeychainBackend] = None,
    switch_current: bool = False,
    fda_probe_fn: Optional[Callable[[Path, Optional[Path]], Tuple[str, str]]] = None,
) -> Dict[str, Any]:
    """执行密钥获取/导入 -> HMAC 校验 -> 写入 config.json -> 触发 SyncEngine 解密的完整闭环。

    mode 取值：
    - "auto": 默认推荐！按微信版本自动路由：>=4.2 走 `lldb_42`（临时改签名约1分钟再秒还原官签）；4.1.10~4.1.x 走 `lldb`；4.0~4.1.9 走 `scan`
    - "wxkey": 免进恢复模式关 SIP 的第二路径！自动检测微信版本（>=4.2 选 `wxkey_42`，4.1.10+ 选 `wxkey_41`），在用户空间创建独立调试副本与克隆容器取钥，不改动原版微信
    - "wxkey_41": 免关 SIP 微信 4.1.10+ 档位（独立副本 + 按需克隆 + 单主密钥极速派生）
    - "wxkey_42": 免关 SIP 微信 4.2+ 档位（独立副本 + 强制隔离容器克隆 + 多主密钥全分片收敛）
    - "lldb_42": 微信 4.2+ 专用（APFS 克隆备份 → 临时加 get-task-allow → 挂 LLDB 停登录界面再登截全密钥 → 立刻 killall 秒还原官签并校验 5A4RE8SF68）
    - "lldb": 微信 4.1.10~4.1.x 免重签『退出登录 → 重新登录』瞬间读取系统库派生参数
    - "scan": 仅适用于微信 4.0~4.1.9 旧版的只读内存扫描
    - "cache": 从本机已有 wcdb-key-tool / wx-cli 缓存导入并校验
    - "manual": 用户手动输入或粘贴已有 64 位十六进制密钥（无需关 SIP、无需管理员权限）
    """
    requested_mode = str(mode or "auto").strip().lower()
    if requested_mode not in ("auto", "wxkey", "wxkey_41", "wxkey_42", "manual", "cache", "scan", "lldb", "lldb_42"):
        raise ValueError(f"不支持的密钥获取模式: {requested_mode}")

    write_status_event(status_file, "preparing", "正在检查电脑上的微信账号与环境…")

    config_path = (
        Path(config_path)
        if config_path is not None
        else resolve_default_config_path(code_root=PROJECT_ROOT, user_home=user_home)
    )
    accounts = discover_wechat_accounts(xwechat_root)
    if not accounts:
        probe_fn = fda_probe_fn or _default_fda_probe
        fda_state, _fda_detail = probe_fn(Path(wcdb_tool.resolve_real_user_home(user_home)), xwechat_root)
        if fda_state == "denied":
            real_home = str(Path(wcdb_tool.resolve_real_user_home(user_home)))
            is_mismatch = has_ever_granted_fda_or_configured(config_path=config_path, user_home=real_home) or _detect_tccd_code_requirement_mismatch()
            if is_mismatch:
                err_code = "FDA_PERMISSION_STALE"
                err_msg = (
                    "无法读取本机微信数据目录（完全磁盘访问权限失配）："
                    "因为换了新版本，要先在列表里删掉旧的“微信数据工作台”再把新的拖进去，打开开关后重试。"
                )
            else:
                err_code = "PERMISSION_DENIED"
                err_msg = (
                    "尚未开启「完全磁盘访问权限」，无法读取本机微信数据目录。"
                    "请打开「系统设置 → 隐私与安全性 → 完全磁盘访问权限」，把“微信数据工作台”拖进去并打开开关后重试。"
                )
            write_status_event(
                status_file,
                "error",
                err_msg,
                {
                    "error_code": err_code,
                    "settings_url": "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles",
                },
            )
            raise PermissionError(err_msg)
        root_hint = xwechat_root or default_xwechat_root(user_home)
        err_msg = f"未在本机微信容器目录 ({root_hint}) 下找到聊天数据库，请先在电脑微信登录一次账号。"
        write_status_event(status_file, "error", err_msg, {"error_code": "NO_ACCOUNT_DB"})
        raise RuntimeError(err_msg)

    requested_initial_wxid = str(target_wxid or "").strip()
    archived_different_account = False

    selected_acct = None
    if target_wxid:
        for a in accounts:
            if a["myWxid"] == target_wxid or a["baseWxid"] == target_wxid:
                selected_acct = a
                break
        if selected_acct is None:
            raise ValueError(f"未找到指定的本机微信账号目录: {target_wxid}")
    else:
        selected_acct = accounts[0]

    db_path = Path(selected_acct["dbPath"])
    my_wxid = selected_acct["myWxid"]
    db_storage = Path(selected_acct["dbStoragePath"])

    app_info = inspector(wechat_app_path)
    if requested_mode == "auto":
        effective_mode = resolve_default_mode(app_info)
        # 默认主线现在统一是免关 SIP 独立副本，再细分到具体档位 wxkey_41 / wxkey_42
        if effective_mode == "wxkey":
            effective_mode = resolve_wxkey_mode(app_info)
    elif requested_mode == "wxkey":
        effective_mode = resolve_wxkey_mode(app_info)
    else:
        effective_mode = requested_mode

    # 在 <=4.1.x 免重签接触运行中微信进程的模式下，严格执行官方原版签名护栏
    if effective_mode in ("scan", "lldb") and memory_provider is None and passphrase_provider is None:
        if app_info.get("signature_tampered"):
            write_status_event(status_file, "error", app_info["signature_detail"], {"error_code": "SIGNATURE_TAMPERED"})
            raise PermissionError(app_info["signature_detail"])

    chosen_decrypt_key = ""
    chosen_salt_keys: Optional[Dict[str, str]] = None
    source_used = effective_mode
    official_signature_restored = False
    shadow_cleaned = False

    if effective_mode == "manual":
        write_status_event(status_file, "captured_syncing", "正在核对你粘贴的连接码…")
        clean_manual = re.sub(r"^0x", "", str(manual_key_hex or "").strip(), flags=re.IGNORECASE).lower()
        if len(clean_manual) != 64 or not all(c in "0123456789abcdef" for c in clean_manual):
            raise ValueError("请输入有效的 64 位十六进制密钥（0-9, a-f，共 64 个字符）")
        candidate_accounts = [selected_acct] + [a for a in accounts if a["myWxid"] != my_wxid]
        matched_v = None
        for cand in candidate_accounts:
            v = validate_key_against_account(Path(cand["dbStoragePath"]), clean_manual)
            if v["valid"]:
                selected_acct = cand
                db_path = Path(cand["dbPath"])
                my_wxid = cand["myWxid"]
                db_storage = Path(cand["dbStoragePath"])
                matched_v = v
                break
        if not matched_v:
            raise RuntimeError("所填密钥未能通过本机微信数据库第 1 页 HMAC 校验，请核对密钥是否属于当前微信账号")
        chosen_decrypt_key = clean_manual
        source_used = "manual_input"

    elif effective_mode in ("cache", "scan"):
        # 优先复用当前/目标账号已在钥匙串或本机配置中保存的有效密钥（零弹窗、零开影子）
        prior_mgr = AccountManager(
            config_path=config_path,
            keychain_backend=keychain_backend,
            read_only=True,
        )
        prior_sec_bundle = None
        if config_path.is_file():
            prior_sec_bundle = (prior_mgr.resolve_account_secret(my_wxid) or {}).get("secret")
        if not prior_sec_bundle and prior_mgr.keychain.is_available():
            prior_sec_bundle, _ = prior_mgr.keychain.get_secret(my_wxid)
        if prior_sec_bundle and prior_sec_bundle.get("decryptKey"):
            p_dk = str(prior_sec_bundle["decryptKey"]).strip().lower()
            p_salts = prior_sec_bundle.get("dbSaltKeys") if isinstance(prior_sec_bundle.get("dbSaltKeys"), dict) else None
            v_prior = validate_key_against_account(db_storage, p_dk, salt_keys=p_salts)
            if v_prior["valid"]:
                chosen_decrypt_key = p_dk
                chosen_salt_keys = p_salts
                source_used = "cache:keychain_existing"

        if not chosen_decrypt_key:
            for cand in discover_cached_key_candidates(user_home):
                for acct in ([selected_acct] + [a for a in accounts if a["myWxid"] != my_wxid]):
                    v = validate_key_against_account(
                        Path(acct["dbStoragePath"]),
                        cand["decrypt_key"],
                        salt_keys=cand.get("salt_keys") or None,
                    )
                    if v["valid"]:
                        selected_acct = acct
                        db_path = Path(acct["dbPath"])
                        my_wxid = acct["myWxid"]
                        db_storage = Path(acct["dbStoragePath"])
                        chosen_decrypt_key = cand["decrypt_key"]
                        chosen_salt_keys = cand.get("salt_keys") or None
                        source_used = f"cache:{cand['source']}"
                        break
                if chosen_decrypt_key:
                    break

        if not chosen_decrypt_key:
            if effective_mode == "cache":
                raise RuntimeError("未在本机检测到可用的历史密钥缓存文件")

            if memory_provider is None:
                sip = check_sip_status()
                if not sip["sip_disabled"]:
                    err_msg = (
                        "自动提取需要 macOS SIP 处于关闭状态（当前 SIP 为开启）。"
                        "请先按向导说明在恢复模式临时执行 `csrutil disable`（取完一次即可重新开启），"
                        "或直接使用「手动粘贴已有密钥」。"
                    )
                    write_status_event(status_file, "error", err_msg, {"error_code": "SIP_ENABLED"})
                    raise PermissionError(err_msg)
            write_status_event(status_file, "scanning", "正在执行旧版微信（4.0~4.1.9）只读内存扫描…")
            key_map = wcdb_tool.scan_memory_raw_keys(str(db_storage), memory_provider=memory_provider)
            rep_key = next(iter(key_map.values()))
            v = validate_key_against_account(db_storage, rep_key, salt_keys=key_map)
            if not v["valid"]:
                raise RuntimeError("只读内存扫描拿到的候选密钥未能通过核心库二次校验")
            chosen_decrypt_key = rep_key
            chosen_salt_keys = key_map
            source_used = "mach_vm_readonly_scan"

    elif effective_mode == "lldb":
        # 先检查本机是否已有当前数据库验证通过的缓存，避免重复让用户重登
        if requested_mode == "auto" and passphrase_provider is None:
            for cand in discover_cached_key_candidates(user_home):
                for acct in ([selected_acct] + [a for a in accounts if a["myWxid"] != my_wxid]):
                    v = validate_key_against_account(
                        Path(acct["dbStoragePath"]),
                        cand["decrypt_key"],
                        salt_keys=cand.get("salt_keys") or None,
                    )
                    if v["valid"]:
                        selected_acct = acct
                        db_path = Path(acct["dbPath"])
                        my_wxid = acct["myWxid"]
                        db_storage = Path(acct["dbStoragePath"])
                        chosen_decrypt_key = cand["decrypt_key"]
                        chosen_salt_keys = cand.get("salt_keys") or None
                        source_used = f"cache:{cand['source']}"
                        break
                if chosen_decrypt_key:
                    break

        if not chosen_decrypt_key:
            try:
                if passphrase_provider is not None:
                    now_ts = time.time()
                    write_status_event(
                        status_file,
                        "waiting_relogin",
                        "现在请到电脑微信里执行「退出登录 → 重新登录一次」，登回来就会自动抓到密钥！",
                        {"timeout_seconds": int(lldb_timeout), "deadline_epoch": now_ts + int(lldb_timeout)},
                    )
                    passphrase_hex = str(passphrase_provider() or "").strip().lower()
                else:
                    sip = check_sip_status()
                    if not sip["sip_disabled"]:
                        err_msg = (
                            "从原版微信获取密钥需要先临时关闭一次 macOS SIP（当前 SIP 为开启）。"
                            "请按向导提示进入恢复模式执行 `csrutil disable` 重启后再点此按钮（取完密钥即可 `csrutil enable` 恢复），"
                            "或直接在下方粘贴已有密钥。"
                        )
                        write_status_event(status_file, "error", err_msg, {"error_code": "SIP_ENABLED"})
                        raise PermissionError(err_msg)

                    def _notify_waiting(deadline_ts: float, total_sec: int) -> None:
                        write_status_event(
                            status_file,
                            "waiting_relogin",
                            "现在请到电脑微信里执行「退出登录 → 重新登录一次」，登回来就会自动抓到密钥！",
                            {"timeout_seconds": total_sec, "deadline_epoch": deadline_ts},
                        )

                    passphrase_hex = wcdb_tool.capture_passphrase_lldb(
                        timeout=lldb_timeout,
                        on_waiting_relogin=_notify_waiting,
                    )
            except wcdb_tool.CaptureTimeoutError as exc:
                write_status_event(
                    status_file,
                    "timeout",
                    str(exc),
                    {"error_code": "CAPTURE_TIMEOUT"},
                )
                raise

            write_status_event(
                status_file,
                "captured_syncing",
                "已连接成功！正在为你整理本地聊天记录（请稍候约 10~30 秒）…",
            )
            matched_v = None
            for acct in ([selected_acct] + [a for a in accounts if a["myWxid"] != my_wxid]):
                v = validate_key_against_account(Path(acct["dbStoragePath"]), passphrase_hex)
                if v["valid"]:
                    selected_acct = acct
                    db_path = Path(acct["dbPath"])
                    my_wxid = acct["myWxid"]
                    db_storage = Path(acct["dbStoragePath"])
                    matched_v = v
                    break
            if not matched_v:
                err_msg = "抓到的登录参数未能通过本机数据库第 1 页 HMAC 校验，请确认登录的是目标微信账号后重试。"
                write_status_event(status_file, "error", err_msg, {"error_code": "HMAC_MISMATCH"})
                raise RuntimeError(err_msg)
            chosen_decrypt_key = passphrase_hex
            source_used = "lldb_commoncrypto_pbkdf2"

    elif effective_mode == "lldb_42":
        # 先检查本机是否已有覆盖全部数据库 salt 的历史缓存
        if requested_mode == "auto" and passphrase_list_provider is None:
            _all_dbs, all_salts = wcdb_tool.collect_db_files(str(db_storage))
            for cand in discover_cached_key_candidates(user_home):
                sk = cand.get("salt_keys") or {}
                if all_salts and all(s in sk for s in all_salts):
                    v = validate_key_against_account(db_storage, cand["decrypt_key"], salt_keys=sk)
                    if v["valid"]:
                        chosen_decrypt_key = cand["decrypt_key"]
                        chosen_salt_keys = sk
                        source_used = f"cache:{cand['source']}"
                        break

        if not chosen_decrypt_key:
            try:
                primary_ph, salt_map = run_42_temp_resign_capture(
                    db_storage=db_storage,
                    wechat_app_path=wechat_app_path,
                    backup_app_path=backup_app_path,
                    lldb_timeout=lldb_timeout,
                    status_file=status_file,
                    inspector=inspector,
                    cmd_runner=cmd_runner,
                    process_killer=process_killer,
                    passphrase_list_provider=passphrase_list_provider,
                    state_history_out=state_history_out,
                )
            except wcdb_tool.CaptureTimeoutError as exc:
                write_status_event(
                    status_file,
                    "timeout",
                    str(exc),
                    {"error_code": "CAPTURE_TIMEOUT", "official_signature_restored": True},
                )
                raise
            except Exception as exc:
                write_status_event(
                    status_file,
                    "error",
                    str(exc),
                    {"error_code": "SETUP_42_FAILED"},
                )
                raise

            chosen_decrypt_key = primary_ph
            chosen_salt_keys = salt_map
            source_used = "lldb_42_temp_resign_restored"
            official_signature_restored = True

    elif effective_mode in ("wxkey_41", "wxkey_42"):
        if requested_mode == "wxkey" and wxkey_candidate_provider is None:
            _all_dbs, all_salts = wcdb_tool.collect_db_files(str(db_storage))
            for cand in discover_cached_key_candidates(user_home):
                sk = cand.get("salt_keys") or {}
                if all_salts and all(s in sk for s in all_salts):
                    v = validate_key_against_account(db_storage, cand["decrypt_key"], salt_keys=sk)
                    if v["valid"]:
                        chosen_decrypt_key = cand["decrypt_key"]
                        chosen_salt_keys = sk
                        source_used = f"cache:{cand['source']}"
                        break

        if not chosen_decrypt_key:
            try:
                wxkey_res = run_wxkey_subprocess_capture(
                    account_root=db_path / my_wxid,
                    wechat_app_path=wechat_app_path,
                    shadow_root=shadow_root,
                    user_home=user_home,
                    requested_profile="auto" if requested_mode == "wxkey" else effective_mode,
                    lldb_timeout=lldb_timeout,
                    status_file=status_file,
                    inspector=inspector,
                    cmd_runner=cmd_runner,
                    wxkey_candidate_provider=wxkey_candidate_provider,
                    state_history_out=state_history_out,
                )
            except wcdb_tool.CaptureTimeoutError as exc:
                write_status_event(
                    status_file,
                    "timeout",
                    str(exc),
                    {"error_code": "CAPTURE_TIMEOUT", "shadow_cleaned": True},
                )
                raise
            except PermissionError as exc:
                write_status_event(
                    status_file,
                    "error",
                    str(exc),
                    {"error_code": "SIGNATURE_TAMPERED" if ("非腾讯官方签名" in str(exc) or "已被篡改" in str(exc)) else "PERMISSION_DENIED"},
                )
                raise
            except Exception as exc:
                write_status_event(
                    status_file,
                    "error",
                    str(exc),
                    {"error_code": getattr(exc, "error_code", "") or "WXKEY_SETUP_FAILED"},
                )
                raise

            primary_ph = str(wxkey_res.get("primary_key") or "").strip().lower()
            salt_map = dict(wxkey_res.get("salt_keys") or {})
            sub_matched_wxid = str(wxkey_res.get("matched_wxid") or "").strip()
            if sub_matched_wxid and sub_matched_wxid != my_wxid:
                for cand_acct in accounts:
                    if cand_acct["myWxid"] == sub_matched_wxid:
                        selected_acct = cand_acct
                        db_path = Path(cand_acct["dbPath"])
                        my_wxid = cand_acct["myWxid"]
                        db_storage = Path(cand_acct["dbStoragePath"])
                        archived_different_account = True
                        break

            v_chk = validate_key_against_account(db_storage, primary_ph, salt_keys=salt_map)
            if not v_chk["valid"]:
                # 再兜底检查本机所有已发现账号目录：若匹配实际登录的另一个微信号，直接归档给实际账号而不报错
                matched_alt = None
                for cand_acct in accounts:
                    if cand_acct["myWxid"] == my_wxid:
                        continue
                    cand_storage = Path(cand_acct["dbStoragePath"])
                    cand_dbs, cand_salts = wcdb_tool.collect_db_files(str(cand_storage))
                    cand_map = dict(salt_map)
                    if not cand_map and len(primary_ph) == 64:
                        cand_map = wcdb_tool.derive_keys_from_passphrase(bytes.fromhex(primary_ph), cand_dbs, cand_salts)
                    v_alt = validate_key_against_account(cand_storage, primary_ph, salt_keys=cand_map or None)
                    if v_alt["valid"]:
                        matched_alt = (cand_acct, cand_map or salt_map)
                        break
                if matched_alt is not None:
                    cand_acct, alt_map = matched_alt
                    selected_acct = cand_acct
                    db_path = Path(cand_acct["dbPath"])
                    my_wxid = cand_acct["myWxid"]
                    db_storage = Path(cand_acct["dbStoragePath"])
                    salt_map = alt_map
                    archived_different_account = True
                else:
                    err_msg = "wxkey 影子副本提取的密钥未能通过主进程二次 HMAC 校验"
                    write_status_event(status_file, "error", err_msg, {"error_code": "HMAC_MISMATCH"})
                    raise RuntimeError(err_msg)

            if requested_initial_wxid and my_wxid != requested_initial_wxid:
                archived_different_account = True
            chosen_decrypt_key = primary_ph
            chosen_salt_keys = salt_map
            effective_mode = str(wxkey_res.get("wxkey_profile") or effective_mode)
            source_used = f"{effective_mode}_shadow_copy_isolated"
            shadow_cleaned = bool(wxkey_res.get("shadow_cleaned", True))

    if requested_initial_wxid and my_wxid != requested_initial_wxid:
        archived_different_account = True

    write_status_event(
        status_file,
        "captured_syncing",
        "已连接成功！正在为你整理本地聊天记录…",
    )

    # 离线推导当前账号对应的图片密钥
    img_keys = derive_image_keys_offline(db_path, my_wxid)

    persisted_acct = persist_captured_account_credentials(
        config_path=config_path,
        decrypt_key=chosen_decrypt_key,
        my_wxid=my_wxid,
        db_path=str(db_path),
        image_xor_key=img_keys["imageXorKey"],
        image_aes_key=img_keys["imageAesKey"],
        db_salt_keys=chosen_salt_keys,
        base_decrypted_dir=decrypted_dir,
        keychain_backend=keychain_backend,
        set_current=switch_current,
    )
    acct_decrypted_dir = Path(persisted_acct["decrypted_dir"])

    sync_summary: Optional[Dict[str, Any]] = None
    if run_sync:
        engine = SyncEngine(
            config_path=config_path,
            decrypted_dir=acct_decrypted_dir,
            account=my_wxid,
            keychain_backend=keychain_backend,
        )
        sync_res = engine.sync(force=True)
        owner = _resolve_target_owner(config_path.parent)
        _chown_if_needed(engine.decrypted_dir, owner)
        sync_summary = {
            "synced_count": len(sync_res.get("synced", [])),
            "synced_files": sync_res.get("synced", []),
            "errors": sync_res.get("errors", []),
            "duration_ms": sync_res.get("duration_ms", 0),
        }

    refreshed_pub = AccountManager(
        config_path=config_path,
        keychain_backend=keychain_backend,
        read_only=True,
    ).get_account_public(my_wxid)
    human_acct_title = str(refreshed_pub.get("display_name") or my_wxid)
    switched_notice = (
        f"取到的是「{human_acct_title}」的钥匙，已自动归档保存。"
        if archived_different_account
        else ""
    )
    done_msg = (
        f"{switched_notice}连接完成，聊天记录已整理就绪！"
        if switched_notice
        else "连接完成，聊天记录已整理就绪！"
    )

    done_payload = {
        "status": "ok",
        "requested_mode": requested_mode,
        "effective_mode": effective_mode,
        "source": source_used,
        "account": my_wxid,
        "account_display_name": human_acct_title,
        "matched_different_account": archived_different_account,
        "account_switched_notice": switched_notice,
        "db_path": str(db_path),
        "decrypted_dir": str(acct_decrypted_dir),
        "config_path": str(config_path),
        "key_storage": persisted_acct.get("key_storage", ""),
        "key_warning": persisted_acct.get("key_warning", ""),
        "has_salt_key_map": bool(chosen_salt_keys),
        "salt_key_count": len(chosen_salt_keys) if chosen_salt_keys else 0,
        "official_signature_restored": official_signature_restored,
        "shadow_cleaned": shadow_cleaned,
        "image_aes_derived": img_keys["imageAesDerived"],
        "image_xor_derived": img_keys["imageXorDerived"],
        "sync": sync_summary,
    }
    write_status_event(
        status_file,
        "done",
        done_msg,
        {
            "account": my_wxid,
            "account_display_name": human_acct_title,
            "matched_different_account": archived_different_account,
            "account_switched_notice": switched_notice,
            "synced_count": (sync_summary or {}).get("synced_count", 0),
            "official_signature_restored": official_signature_restored,
            "shadow_cleaned": shadow_cleaned,
        },
    )
    return done_payload
