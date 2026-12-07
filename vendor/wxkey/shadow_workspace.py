#!/usr/bin/env python3
"""
wxkey 隔离工作目录与按需数据克隆管理 (ShadowWorkspaceManager)

参考实现: r266-tech/wxkey (MIT License, cmd/wxkey/shadowhome.go & cmd/wxkey/main.go)
核心职责:
1. 在用户受控目录下构建一次性隔离工作区，包含应用副本目录与按需克隆的数据主目录 (Shadow Home)。
2. 通过 APFS 写时复制 (cp -c) 仅克隆数据库与配置小文件，自动跳过 msg / cache / temp / log / radium 等大体积目录；
   真实容器目录全程只读，绝不写入。
3. 提供严格的防符号链接逃逸校验与 finally 事务级清理回滚保证（任何步骤异常或中断均自动清空临时副本与残留状态）。
"""
from __future__ import annotations

import os
import re
import secrets
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

SHADOW_APP_NAME = "WeChat-shadow.app"
SHADOW_HOME_NAME = "WeChat-shadow-home"
CONTAINER_REL_DOCUMENTS = Path("Library/Containers/com.tencent.xinWeChat/Data/Documents")

# macOS 自带的顶层符号链接（/var、/tmp、/etc -> /private/...），不属于需要拦截的越界路径。
SYSTEM_ANCESTOR_SYMLINKS = {"/var", "/tmp", "/etc"}

SKIP_ACCOUNT_DIRS: Set[str] = {"msg", "cache", "temp", "business", "apm_record"}
SKIP_APP_DATA_DIRS: Set[str] = {"log", "radium", "crashinfo", "xplugin", "xplayer"}
SKIP_TOP_DOCS_DIRS: Set[str] = {"log"}

LS_ASN_PATTERN = re.compile(r"ASN:(0x[0-9a-fA-F]+-0x[0-9a-fA-F]+)")

# Data/Library 里不需要带进影子的目录：缓存/日志，以及微信 3.x 遗留的整套聊天与媒体库
# （Application Support/com.tencent.xinWeChat/2.0b4.0.9 这类版本目录，老用户可达几十 GB、几十万个文件，
# 整目录克隆会让「准备临时微信」卡几分钟甚至超时；4.x 登录态不在这里）。
SKIP_LIBRARY_DIRS: Set[str] = {"Caches", "Logs"}
LEGACY_3X_VERSION_DIR = re.compile(r"^\d+\.\d+b\d+(\.\d+)*$")

# 克隆影子数据目录的总时限（秒）。超过即判定为「准备临时微信太慢」，立即停下、清理并重新打开官方微信，
# 不让用户对着「约 5～10 秒」的转圈干等几分钟。
DEFAULT_SHADOW_CLONE_BUDGET_SECONDS = 120.0


class ShadowPrepareTimeout(RuntimeError):
    """准备临时微信（复制应用 / 克隆数据目录）超出时限。"""

    error_code = "SHADOW_PREPARE_TIMEOUT"


def is_offline_only() -> bool:
    return os.environ.get("WECHAT_KEY_OFFLINE_ONLY", "").strip().lower() in ("1", "true", "yes")


def default_cmd_runner(cmd: List[str], timeout: float = 60.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def default_shadow_root(user_home: Path) -> Path:
    # 路径必须无空格：lldb `settings set target.env-vars HOME=<路径>` 以空格分隔多个 KEY=VALUE，
    # 若 HOME 含空格（如 "Application Support"）会被截断，导致影子回退读真实 ~/Documents 而非隔离 home。
    return Path(user_home).expanduser().resolve() / "Library/local-wechat-extractor-wxkey"


def ensure_safe_directory(root_path: Path, base_boundary: Optional[Path] = None) -> Path:
    """校验受控目录路径不包含符号链接组件，且不逃逸指定边界目录。"""
    raw_target = Path(os.path.abspath(str(root_path)))
    if base_boundary is not None:
        abs_base = Path(os.path.abspath(str(base_boundary)))
        try:
            rel = raw_target.relative_to(abs_base)
        except ValueError as exc:
            raise PermissionError(f"隔离目录超出受控用户目录边界: {raw_target}") from exc
        cur = abs_base
        if cur.is_symlink():
            raise PermissionError(f"受控根目录不允许为符号链接: {cur}")
        for part in rel.parts:
            cur = cur / part
            if cur.exists() or cur.is_symlink():
                if cur.is_symlink():
                    raise PermissionError(f"拒绝包含符号链接的隔离目录组件: {cur}")
                if not cur.is_dir():
                    raise PermissionError(f"隔离目录路径组件非真实目录: {cur}")
    else:
        for anc in [raw_target, *raw_target.parents]:
            if anc.is_symlink():
                # macOS 的 /var、/tmp、/etc 是系统自带的符号链接（指向 /private），
                # 属正常布局；只拒绝用户空间里被植入的符号链接。
                if str(anc) in SYSTEM_ANCESTOR_SYMLINKS:
                    continue
                raise PermissionError(f"拒绝包含符号链接的隔离目录路径: {anc}")

    raw_target.mkdir(parents=True, exist_ok=True)
    os.chmod(raw_target, 0o700)
    if raw_target.is_symlink() or not raw_target.is_dir():
        raise PermissionError(f"隔离目录创建后校验未通过: {raw_target}")
    never_index = raw_target / ".metadata_never_index"
    if not never_index.exists():
        try:
            never_index.write_bytes(b"")
        except OSError:
            pass
    return raw_target


def container_documents_for_account_root(account_root: Path) -> Optional[Path]:
    """若账号目录位于标准容器 .../Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/<wxid>，返回对应 Data/Documents。"""
    clean = Path(os.path.normpath(str(account_root)))
    parent = clean.parent
    if parent.name != "xwechat_files":
        return None
    docs = parent.parent
    suffix = str(os.sep) + str(CONTAINER_REL_DOCUMENTS)
    if str(docs).endswith(suffix):
        return docs
    return None


def shadow_home_env(shadow_home: Optional[Path]) -> Dict[str, str]:
    if shadow_home is None:
        return {}
    h = str(shadow_home)
    return {
        "HOME": h,
        "CFFIXED_USER_HOME": h,
    }


class _CloneProgress:
    """克隆进度与时限：每处理一项计数，按节流回调上报；超出总时限抛 ShadowPrepareTimeout。"""

    def __init__(
        self,
        on_progress: Optional[Callable[[int, float], None]] = None,
        budget_seconds: Optional[float] = None,
        clock: Callable[[], float] = time.monotonic,
        report_interval: float = 2.0,
    ) -> None:
        self.on_progress = on_progress
        self.budget_seconds = budget_seconds
        self.clock = clock
        self.report_interval = report_interval
        self.started = clock()
        self.items = 0
        self.skipped: List[str] = []
        self._last_report = self.started

    def elapsed(self) -> float:
        return max(0.0, self.clock() - self.started)

    def check_deadline(self) -> None:
        if self.budget_seconds is not None and self.elapsed() > self.budget_seconds:
            raise ShadowPrepareTimeout(
                f"准备临时微信超过 {int(self.budget_seconds)} 秒还没完成（电脑上的微信数据比较多），"
                "已自动停下、清理临时文件并重新打开你的微信。"
            )

    def tick(self) -> None:
        self.items += 1
        now = self.clock()
        if self.on_progress is not None and (now - self._last_report) >= self.report_interval:
            self._last_report = now
            try:
                self.on_progress(self.items, self.elapsed())
            except Exception:
                pass
        self.check_deadline()


def _clone_single_entry(
    src: Path,
    dst_dir: Path,
    cmd_runner: Callable[[List[str]], subprocess.CompletedProcess],
    strict: bool = True,
    progress: Optional[_CloneProgress] = None,
) -> None:
    """APFS 写时复制单个条目。

    strict=True（目标账号库与登录配置）：克隆失败回退普通复制，仍失败或超时即报错。
    strict=False（Data/Library、SystemData 等登录辅助状态）：只做写时复制；目录克隆失败或单条命令超时就跳过，
    绝不回退成整目录真实复制（老用户这里可能有几十 GB，真实复制会卡死且吃光磁盘）。
    """
    dst_arg = str(dst_dir) + os.sep
    try:
        cp_cow = cmd_runner(["/bin/cp", "-c", "-pR", str(src), dst_arg])
    except subprocess.TimeoutExpired:
        if not strict:
            if progress is not None:
                progress.skipped.append(src.name)
            return
        raise ShadowPrepareTimeout(f"复制微信数据条目 {src.name} 超时，已自动停下并重新打开你的微信。")
    if cp_cow.returncode == 0:
        return
    if not strict and src.is_dir():
        if progress is not None:
            progress.skipped.append(src.name)
        return
    try:
        cp_fallback = cmd_runner(["/bin/cp", "-pR", str(src), dst_arg])
    except subprocess.TimeoutExpired:
        if not strict:
            if progress is not None:
                progress.skipped.append(src.name)
            return
        raise ShadowPrepareTimeout(f"复制微信数据条目 {src.name} 超时，已自动停下并重新打开你的微信。")
    if cp_fallback.returncode != 0:
        if not strict:
            if progress is not None:
                progress.skipped.append(src.name)
            return
        err = (cp_fallback.stderr or cp_cow.stderr or "复制失败").strip()
        raise RuntimeError(f"克隆数据条目失败 ({src.name}): {err}")


def clone_container_documents(
    src_docs: Path,
    dst_docs: Path,
    target_account_name: str = "",
    cmd_runner: Callable[[List[str]], subprocess.CompletedProcess] = default_cmd_runner,
    progress: Optional[_CloneProgress] = None,
) -> None:
    """按需克隆容器 Data/Documents，仅保留目标账号与全局登录配置，跳过其他账号及媒体/缓存/日志大目录。"""
    src_docs = Path(src_docs)
    dst_docs = Path(dst_docs)
    if not src_docs.is_dir():
        raise FileNotFoundError(f"源容器 Documents 目录不存在: {src_docs}")

    clean_acct = str(target_account_name or "").strip()
    base_acct = clean_acct
    if clean_acct.startswith("wxid_"):
        parts = clean_acct.rsplit("_", 1)
        if len(parts) == 2 and len(parts[1]) == 4 and parts[0] != "wxid":
            base_acct = parts[0]

    def _descend_skip(cur_dir: Path, child_name: str) -> Optional[Set[str]]:
        if cur_dir == src_docs and child_name == "app_data":
            return SKIP_APP_DATA_DIRS
        if cur_dir == src_docs and child_name == "xwechat_files":
            if not clean_acct:
                return set()
            x_dir = cur_dir / child_name
            skip_other_accts: Set[str] = set()
            if x_dir.is_dir():
                for sub in x_dir.iterdir():
                    if sub.name not in (clean_acct, "all_users"):
                        skip_other_accts.add(sub.name)
            return skip_other_accts
        if cur_dir.name == "xwechat_files" and child_name == "all_users":
            return set()
        if cur_dir.name == "all_users" and child_name == "login" and clean_acct:
            login_dir = cur_dir / child_name
            skip_other_logins: Set[str] = set()
            if login_dir.is_dir():
                for sub in login_dir.iterdir():
                    if sub.name not in (clean_acct, base_acct):
                        skip_other_logins.add(sub.name)
            return skip_other_logins
        if cur_dir.name == "xwechat_files":
            if (cur_dir / child_name / "db_storage").is_dir():
                return SKIP_ACCOUNT_DIRS
        return None

    def _walk_clone(cur_src: Path, cur_dst: Path, skip_names: Set[str]) -> None:
        cur_dst.mkdir(parents=True, exist_ok=True)
        os.chmod(cur_dst, 0o700)
        for entry in sorted(cur_src.iterdir(), key=lambda p: p.name):
            if entry.name in skip_names:
                continue
            if cur_src == src_docs and entry.name in SKIP_TOP_DOCS_DIRS:
                continue
            if entry.is_symlink():
                continue
            if entry.is_dir():
                sub_skip = _descend_skip(cur_src, entry.name)
                if sub_skip is not None:
                    _walk_clone(entry, cur_dst / entry.name, sub_skip)
                    continue
            _clone_single_entry(entry, cur_dst, cmd_runner, strict=True, progress=progress)
            if progress is not None:
                progress.tick()

    _walk_clone(src_docs, dst_docs, set())


def _clone_library_tree(
    lib_src: Path,
    lib_dst: Path,
    cmd_runner: Callable[[List[str]], subprocess.CompletedProcess],
    progress: Optional[_CloneProgress],
) -> None:
    """克隆 Data/Library 登录辅助状态：跳过缓存/日志与微信 3.x 遗留聊天库，失败条目跳过不报错。"""
    lib_dst.mkdir(parents=True, exist_ok=True)
    os.chmod(lib_dst, 0o700)
    for entry in sorted(lib_src.iterdir(), key=lambda p: p.name):
        if entry.name in SKIP_LIBRARY_DIRS:
            continue
        if entry.name == "Application Support" and entry.is_dir() and not entry.is_symlink():
            as_dst = lib_dst / entry.name
            as_dst.mkdir(parents=True, exist_ok=True)
            os.chmod(as_dst, 0o700)
            for as_entry in sorted(entry.iterdir(), key=lambda p: p.name):
                if as_entry.name == "com.tencent.xinWeChat" and as_entry.is_dir() and not as_entry.is_symlink():
                    wx_dst = as_dst / as_entry.name
                    wx_dst.mkdir(parents=True, exist_ok=True)
                    os.chmod(wx_dst, 0o700)
                    for wx_entry in sorted(as_entry.iterdir(), key=lambda p: p.name):
                        if wx_entry.is_dir() and LEGACY_3X_VERSION_DIR.match(wx_entry.name):
                            if progress is not None:
                                progress.skipped.append(f"legacy3x:{wx_entry.name}")
                            continue
                        _clone_single_entry(wx_entry, wx_dst, cmd_runner, strict=False, progress=progress)
                        if progress is not None:
                            progress.tick()
                    continue
                _clone_single_entry(as_entry, as_dst, cmd_runner, strict=False, progress=progress)
                if progress is not None:
                    progress.tick()
            continue
        _clone_single_entry(entry, lib_dst, cmd_runner, strict=False, progress=progress)
        if progress is not None:
            progress.tick()


def prepare_shadow_home(
    account_root: Path,
    shadow_root: Path,
    force_clone: bool = False,
    cmd_runner: Callable[[List[str]], subprocess.CompletedProcess] = default_cmd_runner,
    on_progress: Optional[Callable[[int, float], None]] = None,
    budget_seconds: Optional[float] = DEFAULT_SHADOW_CLONE_BUDGET_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> Optional[Path]:
    """构建隔离的 WeChat-shadow-home，包含 APFS 写时复制的数据目录与 Documents 软链。"""
    docs = container_documents_for_account_root(account_root)
    if docs is None:
        if force_clone:
            # 当测试或自定义布局位于非标准路径但要求强制隔离克隆时，以 xwechat_files 的父级作为 Documents 源
            parent = Path(account_root).parent
            if parent.name == "xwechat_files" and parent.parent.is_dir():
                docs = parent.parent
            else:
                raise RuntimeError(f"微信 4.2+ 模式要求克隆容器目录，但无法定位 Documents 源目录: {account_root}")
        else:
            return None

    shadow_home = shadow_root / SHADOW_HOME_NAME
    if shadow_home.is_symlink():
        raise PermissionError(f"拒绝符号链接形式的 shadow home: {shadow_home}")
    if shadow_home.exists():
        shutil.rmtree(shadow_home)

    dst_docs = shadow_home / CONTAINER_REL_DOCUMENTS
    dst_docs.mkdir(parents=True, exist_ok=True)
    os.chmod(shadow_home, 0o700)

    progress = _CloneProgress(on_progress=on_progress, budget_seconds=budget_seconds, clock=clock)
    try:
        clone_container_documents(
            docs,
            dst_docs,
            target_account_name=Path(account_root).name,
            cmd_runner=cmd_runner,
            progress=progress,
        )
        docs_link = shadow_home / "Documents"
        os.symlink(str(CONTAINER_REL_DOCUMENTS), str(docs_link))
        # 补克隆登录态：Data/Library（跳 Caches/Logs 大目录）与 Data/SystemData。
        # 微信 4.x 的登录会话态在 Data/Library 里；只克隆 Documents 会让影子以为未登录而出扫码界面，
        # 从而派生出一把对不上本机老库的"新设备"钥匙。带上登录态后影子可直接"进入微信"、不扫码。
        data_src = docs.parent
        data_dst = dst_docs.parent
        lib_src = data_src / "Library"
        if lib_src.is_dir() and not lib_src.is_symlink():
            _clone_library_tree(lib_src, data_dst / "Library", cmd_runner, progress)
        sysdata_src = data_src / "SystemData"
        if sysdata_src.exists() and not sysdata_src.is_symlink():
            _clone_single_entry(sysdata_src, data_dst, cmd_runner, strict=False, progress=progress)
            progress.tick()
    except BaseException:
        shutil.rmtree(shadow_home, ignore_errors=True)
        raise

    return shadow_home


def pids_under_app(ps_output: str, app_path: Path) -> List[int]:
    clean_app = os.path.normpath(str(app_path))
    prefix = clean_app + os.sep
    found: List[int] = []
    for raw_line in (ps_output or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or not parts[0].isdigit():
            continue
        pid = int(parts[0])
        comm = os.path.normpath(parts[1].strip())
        if pid > 0 and pid != os.getpid() and (comm == clean_app or comm.startswith(prefix)):
            found.append(pid)
    return found


def parse_lsappinfo_asns(output: str) -> List[str]:
    return [f"ASN:{m}:" for m in LS_ASN_PATTERN.findall(output or "")]


def cleanup_shadow_processes_and_ls(
    shadow_app_path: Path,
    cmd_runner: Callable[[List[str]], subprocess.CompletedProcess] = default_cmd_runner,
) -> None:
    """清理隔离副本主进程及辅助子进程，并注销 LaunchServices 残留实例记录。"""
    if is_offline_only():
        return
    ps_res = cmd_runner(["/bin/ps", "-axo", "pid=,comm="])
    if ps_res.returncode == 0:
        for pid in pids_under_app(ps_res.stdout or "", shadow_app_path):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    ls_res = cmd_runner(["/usr/bin/lsappinfo", "find", f"bundlepath={shadow_app_path}"])
    if ls_res.returncode == 0:
        for asn in parse_lsappinfo_asns(ls_res.stdout or ""):
            cmd_runner(["/usr/bin/lsappinfo", "quit", "-asn", asn, "-exitstatus", "0"])


def remove_shadow_artifacts(shadow_root: Path) -> None:
    """删除受控工作区内的全部临时副本、预备目录与克隆数据主目录（不跟随符号链接）。"""
    if not shadow_root.exists() and not shadow_root.is_symlink():
        return
    if shadow_root.is_symlink():
        raise PermissionError(f"受控根目录异常变为符号链接，拒绝递归删除: {shadow_root}")

    for child in list(shadow_root.iterdir()):
        name = child.name
        if (
            name == SHADOW_APP_NAME
            or name == SHADOW_HOME_NAME
            or name == ".metadata_never_index"
            or name.startswith(".wxkey-shadow-stage-")
            or name.startswith(".wxkey-debug-ent-")
        ):
            if child.is_symlink() or child.is_file():
                try:
                    child.unlink()
                except OSError:
                    pass
            elif child.is_dir():
                shutil.rmtree(child, ignore_errors=True)


def stage_debuggable_app_copy(
    source_app_path: Path,
    shadow_root: Path,
    cmd_runner: Callable[[List[str]], subprocess.CompletedProcess] = default_cmd_runner,
) -> Path:
    """将官方原版 App 通过 APFS 克隆到用户受控目录并赋予本地开发调试属性（原版 App 零修改）。"""
    real_wechat = Path("/Applications/WeChat.app")
    if is_offline_only() and os.path.normpath(str(source_app_path)) == str(real_wechat):
        raise RuntimeError("WECHAT_KEY_OFFLINE_ONLY=1 已启用，禁止读取或操作真实 /Applications/WeChat.app")

    nonce = secrets.token_hex(8)
    stage_dir = shadow_root / f".wxkey-shadow-stage-{nonce}"
    ent_plist = shadow_root / f".wxkey-debug-ent-{nonce}.plist"
    final_app = shadow_root / SHADOW_APP_NAME

    stage_dir.mkdir(parents=True, exist_ok=False)
    os.chmod(stage_dir, 0o700)
    staged_app = stage_dir / SHADOW_APP_NAME

    try:
        cp_res = cmd_runner(["/bin/cp", "-cR", str(source_app_path), str(staged_app)])
        if cp_res.returncode != 0:
            cp_fb = cmd_runner(["/bin/cp", "-pR", str(source_app_path), str(staged_app)])
            if cp_fb.returncode != 0:
                err = (cp_fb.stderr or cp_res.stderr or "复制失败").strip()
                raise RuntimeError(f"创建隔离应用副本失败: {err}")

        # 先让整个副本可写：微信 4.2 的 WeChatAppEx 里有只读文件(如 gpu_shader_cache.bin)，
        # 否则 xattr -cr 会在这些文件上 Permission denied。
        cmd_runner(["/bin/chmod", "-R", "u+w", str(staged_app)])
        # 清扩展属性(主要为去 com.apple.quarantine)。个别文件清不掉不致命——
        # 关键是顶层 bundle 去隔离即可，下面会整体重签，残留的无害 xattr 不影响调试拉起。
        xattr_res = cmd_runner(["/usr/bin/xattr", "-cr", str(staged_app)])
        if xattr_res.returncode != 0:
            # 兜底：至少清顶层 bundle 的隔离属性；逐文件失败忽略。
            cmd_runner(["/usr/bin/xattr", "-d", "com.apple.quarantine", str(staged_app)])

        deep_sign = cmd_runner(["/usr/bin/codesign", "--force", "--deep", "--sign", "-", str(staged_app)])
        if deep_sign.returncode != 0:
            combined_out = ((deep_sign.stdout or "") + "\n" + (deep_sign.stderr or "")).strip()
            nested_plugin = staged_app / "Contents/Frameworks/vlc_plugins/librtp_mpeg4_plugin.dylib"
            if "signature in use" in combined_out.lower() and nested_plugin.exists():
                rm_res = cmd_runner(["/usr/bin/codesign", "--remove-signature", str(nested_plugin)])
                if rm_res.returncode != 0:
                    raise RuntimeError(f"清理嵌套插件签名失败: {(rm_res.stderr or rm_res.stdout or '').strip()}")
                deep_sign = cmd_runner(["/usr/bin/codesign", "--force", "--deep", "--sign", "-", str(staged_app)])
            if deep_sign.returncode != 0:
                err = (deep_sign.stderr or deep_sign.stdout or "codesign 失败").strip()
                raise RuntimeError(f"隔离副本内部组件签名准备失败: {err}")

        ent_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            "<plist version=\"1.0\">\n<dict>\n"
            "    <key>com.apple.security.get-task-allow</key>\n"
            "    <true/>\n"
            "    <key>com.apple.security.cs.disable-library-validation</key>\n"
            "    <true/>\n"
            "</dict>\n</plist>\n"
        )
        ent_plist.write_text(ent_xml, encoding="utf-8")
        os.chmod(ent_plist, 0o600)

        top_sign = cmd_runner(
            [
                "/usr/bin/codesign",
                "--force",
                "--sign",
                "-",
                "--options",
                "runtime",
                "--entitlements",
                str(ent_plist),
                str(staged_app),
            ]
        )
        if top_sign.returncode != 0:
            err = (top_sign.stderr or top_sign.stdout or "顶层签名失败").strip()
            raise RuntimeError(f"隔离副本顶层调试授权准备失败: {err}")

        if final_app.is_symlink():
            final_app.unlink()
        elif final_app.exists():
            shutil.rmtree(final_app)

        os.rename(staged_app, final_app)
        return final_app
    finally:
        if ent_plist.exists():
            try:
                ent_plist.unlink()
            except OSError:
                pass
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)


class WxkeyShadowStateMachine:
    """wxkey 隔离副本 + 容器克隆取钥事务状态机。

    核心不变量：
    1. 官方原版 WeChat.app 全程只读，绝不修改其任何字节或签名。
    2. 官方微信容器目录全程只读，隔离副本仅访问 WeChat-shadow-home 克隆目录。
    3. 无论成功、超时、中途命令报错或收到中断信号，finally 必销毁隔离副本与克隆目录，
       并二次核验原版客户端官方签名完好。
    """

    def __init__(
        self,
        source_app_path: Path,
        account_root: Path,
        shadow_root: Path,
        official_checker: Callable[[Path], Tuple[bool, str]],
        require_shadow_home: bool = True,
        base_boundary: Optional[Path] = None,
        cmd_runner: Callable[[List[str]], subprocess.CompletedProcess] = default_cmd_runner,
        stop_official_wechat: Optional[Callable[[], bool]] = None,
        reopen_official_wechat: Optional[Callable[[], None]] = None,
        on_phase: Optional[Callable[[str, str], None]] = None,
        clone_budget_seconds: Optional[float] = DEFAULT_SHADOW_CLONE_BUDGET_SECONDS,
    ) -> None:
        self.clone_budget_seconds = clone_budget_seconds
        self.source_app_path = Path(source_app_path)
        self.account_root = Path(account_root)
        self.shadow_root = Path(shadow_root)
        self.official_checker = official_checker
        self.require_shadow_home = require_shadow_home
        self.base_boundary = base_boundary
        self.cmd_runner = cmd_runner
        self.stop_official_wechat = stop_official_wechat
        self.reopen_official_wechat = reopen_official_wechat
        self.on_phase = on_phase
        self.state = "idle"
        self.history: List[str] = ["idle"]

    def _transition(self, new_state: str, message: str = "") -> None:
        self.state = new_state
        self.history.append(new_state)
        if message and self.on_phase is not None:
            self.on_phase(new_state, message)

    def execute(self, capture_fn: Callable[[Path, Optional[Path]], Any]) -> Any:
        real_wechat = Path("/Applications/WeChat.app")
        if is_offline_only() and os.path.normpath(str(self.source_app_path)) == str(real_wechat):
            raise RuntimeError("WECHAT_KEY_OFFLINE_ONLY=1 已启用，禁止触碰真实 /Applications/WeChat.app")

        self._transition("verifying_official_app", "正在校验官方原版微信客户端完整性…")
        ok_before, detail_before = self.official_checker(self.source_app_path)
        if not ok_before:
            raise PermissionError(detail_before or "未通过官方原版微信签名完整性校验，已拒绝执行")

        safe_root = ensure_safe_directory(self.shadow_root, base_boundary=self.base_boundary)
        self._transition("cleaning_stale_shadow", "正在清理历史残留的临时隔离目录…")
        remove_shadow_artifacts(safe_root)

        # 官方微信只在「应用副本已备好、要克隆数据目录前」才关：复制+重签名 WeChat.app 可能要几十秒，
        # 这段时间不该让用户的微信已经消失。
        had_running = False

        shadow_app: Optional[Path] = None
        shadow_home: Optional[Path] = None
        cleanup_error: Optional[BaseException] = None

        in_main_thread = threading.current_thread() is threading.main_thread()
        old_sigint = None
        old_sigterm = None
        if in_main_thread:
            def _handle_sig(signum: int, _frame: Any) -> None:
                raise KeyboardInterrupt(f"收到中断信号 ({signum})，立即清理临时影子环境")

            old_sigint = signal.getsignal(signal.SIGINT)
            old_sigterm = signal.getsignal(signal.SIGTERM)
            signal.signal(signal.SIGINT, _handle_sig)
            signal.signal(signal.SIGTERM, _handle_sig)

        try:
            self._transition(
                "staging_shadow_app",
                "正在创建用户空间独立微信调试副本（不修改原版微信客户端与官方签名）…",
            )
            shadow_app = stage_debuggable_app_copy(
                source_app_path=self.source_app_path,
                shadow_root=safe_root,
                cmd_runner=self.cmd_runner,
            )

            if self.stop_official_wechat is not None:
                had_running = bool(self.stop_official_wechat())

            self._transition(
                "cloning_shadow_home",
                "正在通过 APFS 写时复制克隆轻量数据库目录（跳过媒体与缓存，原容器全程只读）…",
            )

            def _clone_progress(items: int, elapsed: float) -> None:
                if self.on_phase is not None:
                    self.on_phase(
                        "cloning_shadow_home",
                        f"正在准备临时微信的数据（已处理 {items} 项，已用 {int(elapsed)} 秒）…你的微信结束后会自动重新打开。",
                    )

            shadow_home = prepare_shadow_home(
                account_root=self.account_root,
                shadow_root=safe_root,
                force_clone=self.require_shadow_home,
                cmd_runner=self.cmd_runner,
                on_progress=_clone_progress,
                budget_seconds=self.clone_budget_seconds,
            )

            self._transition("capturing_keys")
            return capture_fn(shadow_app, shadow_home)
        finally:
            if in_main_thread:
                if old_sigint is not None:
                    signal.signal(signal.SIGINT, old_sigint)
                if old_sigterm is not None:
                    signal.signal(signal.SIGTERM, old_sigterm)

            self._transition("cleaning_shadow", "正在销毁临时影子副本与克隆目录，并恢复原版环境…")
            try:
                target_shadow_app = shadow_app or (safe_root / SHADOW_APP_NAME)
                cleanup_shadow_processes_and_ls(target_shadow_app, cmd_runner=self.cmd_runner)
                remove_shadow_artifacts(safe_root)
                ok_after, detail_after = self.official_checker(self.source_app_path)
                if not ok_after:
                    raise RuntimeError(f"原版微信签名复核异常: {detail_after}")
                self._transition("cleaned_verified")
            except BaseException as c_exc:
                self._transition("cleanup_failed")
                cleanup_error = c_exc
            finally:
                # 回滚硬约束：只要本次关过官方微信，无论清理是否顺利都要重新打开它，绝不让用户的微信消失。
                if had_running and self.reopen_official_wechat is not None:
                    try:
                        self.reopen_official_wechat()
                        self.history.append("official_reopened")
                    except Exception:
                        self.history.append("official_reopen_failed")

        if cleanup_error is not None:
            raise RuntimeError(f"清理临时影子环境时发生异常: {cleanup_error}") from cleanup_error
