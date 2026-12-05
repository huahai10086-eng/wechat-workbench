#!/usr/bin/env python3
"""wcdb-key-tool (macOS) — 微信数据库密钥提取工具（安全加固集成版）

上游开源项目: https://github.com/TANGandXUE/wcdb-key-tool
基线版本: commit 79f1b5b92e12 (MIT License)

本地集成安全加固说明（遵循工作台账号安全与隐私红线）:
1. 严禁修改微信客户端签名（移除上游引导执行 `codesign` 重签名 WeChat.app 的提示，统一采用临时关闭 SIP 保持官方签名原貌的方案，避免客户端签名异常触发风控）。
2. 日志零明文密钥输出（移除 stdout/stderr 中任何完整或截断的密钥十六进制打印）。
3. 兼容 macOS 系统自带 `/usr/bin/python3` (Python 3.9+) 及 `sudo` 下的真实用户目录解析（`SUDO_USER`）。
4. 增加 `WECHAT_KEY_OFFLINE_ONLY=1` 离线防呆护栏，确保离线验证与单元测试绝不触碰运行中的微信进程；不使用全局 `pkill lldb` 以免误伤其他调试会话。
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import hashlib
import hmac as hmac_mod
import json
import logging
import os
import pathlib
import pwd
import re
import select
import shutil
import struct
import subprocess
import sys
import time
from typing import Callable, Optional, Tuple

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)

_print = lambda *a, **kw: print(*a, flush=True, **kw)  # noqa: E731

# ============================================================
# Constants
# ============================================================
PAGE_SZ = 4096
KEY_SZ = 32
SALT_SZ = 16
IV_SZ = 16
HMAC_SZ = 64
RESERVE_SZ = 80  # IV(16) + HMAC(64)
SQLITE_HDR = b"SQLite format 3\x00"


def resolve_real_user_home(explicit_home: Optional[str] = None) -> str:
    """在普通用户或 sudo 提权子进程下解析真实登录用户的家目录。"""
    if explicit_home:
        return os.path.expanduser(explicit_home)
    env_home = os.environ.get("WECHAT_REAL_USER_HOME", "").strip()
    if env_home:
        return os.path.expanduser(env_home)
    sudo_user = os.environ.get("SUDO_USER", "").strip()
    if sudo_user and sudo_user != "root":
        try:
            return pwd.getpwnam(sudo_user).pw_dir
        except KeyError:
            pass
    return os.path.expanduser("~")


def get_passphrase_cache_path(user_home: Optional[str] = None) -> str:
    base = resolve_real_user_home(user_home)
    return os.path.join(base, ".wcdb-key-tool", "wechat-passphrase.json")


def _ensure_live_access_allowed() -> None:
    if os.environ.get("WECHAT_KEY_OFFLINE_ONLY", "").strip() in ("1", "true", "yes"):
        raise RuntimeError("当前处于 WECHAT_KEY_OFFLINE_ONLY=1 离线保护模式，禁止接触运行中的微信进程")


# ============================================================
# AES-CBC via CommonCrypto (macOS 系统自带，无需第三方依赖)
# ============================================================

_libSystem = ctypes.CDLL(ctypes.util.find_library("System"))
_libSystem.CCCrypt.argtypes = [
    ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
    ctypes.c_char_p, ctypes.c_size_t,
    ctypes.c_char_p,
    ctypes.c_char_p, ctypes.c_size_t,
    ctypes.c_char_p, ctypes.c_size_t,
    ctypes.POINTER(ctypes.c_size_t),
]
_libSystem.CCCrypt.restype = ctypes.c_int32

_kCCDecrypt = 1
_kCCAlgorithmAES = 0


def aes_cbc_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    """AES-256-CBC 解密（无 padding），走 CommonCrypto 的 CCCrypt。"""
    out_buf = ctypes.create_string_buffer(len(data) + 32)
    out_len = ctypes.c_size_t(0)
    status = _libSystem.CCCrypt(
        _kCCDecrypt, _kCCAlgorithmAES, 0,
        key, len(key),
        iv,
        data, len(data),
        out_buf, len(out_buf),
        ctypes.byref(out_len),
    )
    if status != 0:
        raise RuntimeError(f"CCCrypt 解密失败: status={status}")
    return out_buf.raw[: out_len.value]


# ============================================================
# HMAC Verification（与 SQLCipher4 规范一致，跨平台通用）
# ============================================================

def verify_enc_key(enc_key: bytes, db_page1: bytes) -> bool:
    """通过 HMAC-SHA512 校验 page 1 验证 enc_key 是否正确。"""
    if len(db_page1) < PAGE_SZ or len(enc_key) != KEY_SZ:
        return False
    salt = db_page1[:SALT_SZ]
    mac_salt = bytes(b ^ 0x3A for b in salt)
    mac_key = hashlib.pbkdf2_hmac("sha512", enc_key, mac_salt, 2, dklen=KEY_SZ)
    hmac_data = db_page1[SALT_SZ: PAGE_SZ - RESERVE_SZ + IV_SZ]
    stored_hmac = db_page1[PAGE_SZ - HMAC_SZ: PAGE_SZ]
    hm = hmac_mod.new(mac_key, hmac_data, hashlib.sha512)
    hm.update(struct.pack("<I", 1))
    return hmac_mod.compare_digest(hm.digest(), stored_hmac)


# ============================================================
# DB File Collection（纯只读读取各库前 4096B 第 1 页）
# ============================================================

def collect_db_files(db_dir: str) -> tuple[list, dict]:
    """遍历 db_dir 收集所有加密 .db 文件及其 salt（纯只读，自动跳过 WCDB .factory 修复备份目录）。"""
    db_files: list = []
    salt_to_dbs: dict[str, list[str]] = {}
    for root, dirs, files in os.walk(db_dir):
        dirs[:] = [d for d in dirs if not d.endswith(".factory")]
        for name in sorted(files):
            if not name.endswith(".db") or name.endswith("-wal") or name.endswith("-shm"):
                continue
            path = os.path.join(root, name)
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            if size < PAGE_SZ:
                continue
            try:
                with open(path, "rb") as f:
                    page1 = f.read(PAGE_SZ)
            except OSError:
                continue
            if len(page1) < PAGE_SZ or page1.startswith(SQLITE_HDR):
                continue
            rel = os.path.relpath(path, db_dir)
            salt = page1[:SALT_SZ].hex()
            db_files.append((rel, path, size, salt, page1))
            salt_to_dbs.setdefault(salt, []).append(rel)
    return db_files, salt_to_dbs


# ============================================================
# 纯外部只读内存扫描（Mach VM Read-Only Scan，不挂调试器、不改签名）
# ============================================================

KERN_SUCCESS = 0
VM_REGION_BASIC_INFO_64 = 9
VM_REGION_BASIC_INFO_COUNT_64 = 9
VM_PROT_READ = 0x01

# 兼容 x'<64hex>' / x'<96hex>' / x'<98..192hex>'
_WECHAT_KEY_PATTERN = re.compile(rb"x'([0-9a-fA-F]{64,192})'")


class vm_region_basic_info_64(ctypes.Structure):
    _fields_ = [
        ("protection", ctypes.c_int32),
        ("max_protection", ctypes.c_int32),
        ("inheritance", ctypes.c_uint32),
        ("shared", ctypes.c_uint32),
        ("reserved", ctypes.c_uint32),
        ("offset", ctypes.c_uint64),
        ("behavior", ctypes.c_int32),
        ("user_wired_count", ctypes.c_uint16),
    ]


class TaskAccessDeniedError(PermissionError):
    """task_for_pid 被内核拒绝（SIP 未关闭或未以管理员权限运行）。"""


class KeysNotFoundError(RuntimeError):
    """能读取内存但未扫到明文派生密钥（微信可能未登录，或为 4.1.10+ 仅保留登录期 passphrase 的版本）。"""


def scan_memory_chunks_for_keys(
    chunks: list[bytes],
    db_files: list,
    salt_to_dbs: dict,
) -> dict[str, str]:
    """在内存字节块列表中匹配 SQLCipher x'<hex>' 字面量并执行本地 DB 第 1 页 HMAC 校验。

    抽离为纯函数以便离线单元测试注入合成内存块，无需接触真实进程。
    返回 {salt_hex: enc_key_hex}。
    """
    key_map: dict[str, str] = {}
    remaining_salts = set(salt_to_dbs.keys())

    for data in chunks:
        if not remaining_salts or not data:
            continue
        for m in _WECHAT_KEY_PATTERN.finditer(data):
            hex_str = m.group(1).decode("ascii").lower()
            hex_len = len(hex_str)
            if hex_len not in (64, 96) and not (96 < hex_len <= 192 and hex_len % 2 == 0):
                continue
            enc_key_hex = hex_str[:64]
            embedded_salt = hex_str[-32:] if hex_len >= 96 else None

            try:
                enc_key = bytes.fromhex(enc_key_hex)
            except ValueError:
                continue

            if embedded_salt:
                if embedded_salt not in remaining_salts:
                    continue
                for _rel, _path, _sz, s, page1 in db_files:
                    if s == embedded_salt and verify_enc_key(enc_key, page1):
                        key_map[embedded_salt] = enc_key_hex
                        remaining_salts.discard(embedded_salt)
                        _print(f"  [FOUND] 已验证数据库分片密钥 (salt={embedded_salt[:8]}..., key=<REDACTED>)")
                        break
            else:
                for check_salt in list(remaining_salts):
                    matched = False
                    for _rel, _path, _sz, s, page1 in db_files:
                        if s == check_salt and verify_enc_key(enc_key, page1):
                            key_map[check_salt] = enc_key_hex
                            remaining_salts.discard(check_salt)
                            _print(f"  [FOUND] 已验证数据库分片密钥 (salt={check_salt[:8]}..., key=<REDACTED>)")
                            matched = True
                            break
                    if matched:
                        break
    return key_map


def _task_for_pid(pid: int) -> int:
    _ensure_live_access_allowed()
    task = ctypes.c_uint32(0)
    kr = _libSystem.task_for_pid(_libSystem.mach_task_self(), ctypes.c_int(pid), ctypes.byref(task))
    if kr != KERN_SUCCESS:
        raise TaskAccessDeniedError(
            f"task_for_pid 访问被系统内核拒绝 (PID={pid}, kern_return={kr})。"
            "请确认：(1) 已在 macOS 恢复模式临时关闭 SIP（csrutil disable）；(2) 已授予管理员权限。"
            "请勿对 WeChat.app 执行重签名。"
        )
    return task.value


def _enum_readable_regions(task: int) -> list[tuple[int, int]]:
    regions: list[tuple[int, int]] = []
    address = ctypes.c_uint64(0)
    size = ctypes.c_uint64(0)
    info = vm_region_basic_info_64()
    info_count = ctypes.c_uint32(VM_REGION_BASIC_INFO_COUNT_64)
    object_name = ctypes.c_uint32(0)

    while True:
        kr = _libSystem.mach_vm_region(
            ctypes.c_uint32(task),
            ctypes.byref(address),
            ctypes.byref(size),
            ctypes.c_int(VM_REGION_BASIC_INFO_64),
            ctypes.byref(info),
            ctypes.byref(info_count),
            ctypes.byref(object_name),
        )
        if kr != KERN_SUCCESS:
            break

        reg_size = size.value
        if (info.protection & VM_PROT_READ) and 0 < reg_size < 500 * 1024 * 1024:
            regions.append((address.value, reg_size))

        next_addr = address.value + reg_size
        if next_addr <= address.value:
            break
        address.value = next_addr

    return regions


def _read_memory(task: int, address: int, size: int) -> Optional[bytes]:
    data_ptr = ctypes.c_uint64(0)
    data_size = ctypes.c_uint64(0)
    kr = _libSystem.mach_vm_read(
        ctypes.c_uint32(task),
        ctypes.c_uint64(address),
        ctypes.c_uint64(size),
        ctypes.byref(data_ptr),
        ctypes.byref(data_size),
    )
    if kr != KERN_SUCCESS:
        return None
    try:
        return ctypes.string_at(data_ptr.value, data_size.value)
    finally:
        _libSystem.mach_vm_deallocate(_libSystem.mach_task_self(), data_ptr, data_size)


def find_wechat_pids() -> list[int]:
    try:
        r = subprocess.run(["/usr/bin/pgrep", "-x", "WeChat"], capture_output=True, text=True, check=False)
        return [int(p) for p in r.stdout.strip().split() if p.strip().isdigit()]
    except (FileNotFoundError, ValueError):
        return []


def find_pids_by_exec_path(exec_path: str) -> list[int]:
    """按可执行文件绝对路径精确匹配微信主进程。

    官方原版、影子副本、以及各 App 的子进程都叫 `WeChat`，用 `--name WeChat` 附加会随机
    命中其中一个（命中官方硬化进程必然被内核拒绝）。这里只认绝对路径，且只认主可执行文件。
    """
    target = os.path.normpath(str(exec_path))
    try:
        r = subprocess.run(
            ["/bin/ps", "-axo", "pid=,command="],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return []
    pids: list[int] = []
    for line in r.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        pid_str, _, cmd = line.partition(" ")
        cmd = cmd.strip()
        if not pid_str.isdigit() or not cmd:
            continue
        if cmd == target or cmd.startswith(target + " "):
            pids.append(int(pid_str))
    return pids


def wait_for_exec_pid(exec_path: str, deadline: float, poll_interval: float = 0.1) -> "int | None":
    """在 deadline 前轮询等待指定可执行文件的微信主进程出现。"""
    while time.time() < deadline:
        pids = find_pids_by_exec_path(exec_path)
        if pids:
            return pids[0]
        time.sleep(poll_interval)
    return None


def describe_running_wechat_processes() -> str:
    """列出当前所有名字含 WeChat 的进程路径，用于失败时的可复现诊断。"""
    try:
        r = subprocess.run(
            ["/bin/ps", "-axo", "pid=,command="],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return "（无法读取进程列表）"
    rows = []
    for line in r.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        pid_str, _, cmd = line.partition(" ")
        if ".app/Contents/MacOS/" in cmd and "WeChat" in cmd:
            rows.append(f"pid={pid_str.strip()} path={cmd.strip()}")
    return " | ".join(rows) if rows else "（没有正在运行的 WeChat 进程）"


def scan_memory_raw_keys(
    db_dir: str,
    memory_provider: Optional[Callable[[], list[bytes]]] = None,
) -> dict[str, str]:
    """只读扫描微信进程内存中的 SQLCipher 派生密钥并验证 HMAC。

    若传入 `memory_provider`（仅用于离线测试），则从回调读取字节块而不访问任何进程。
    """
    db_files, salt_to_dbs = collect_db_files(db_dir)
    if not db_files:
        raise RuntimeError(f"在 {db_dir} 未找到可解密的加密 .db 文件")

    if memory_provider is not None:
        chunks = memory_provider()
        key_map = scan_memory_chunks_for_keys(chunks, db_files, salt_to_dbs)
        if not key_map:
            raise KeysNotFoundError("离线模拟内存块中未找到匹配当前数据库的密钥")
        return key_map

    _ensure_live_access_allowed()
    pids = find_wechat_pids()
    if not pids:
        raise RuntimeError("未检测到正在运行的微信进程，请先启动并登录微信")

    key_map: dict[str, str] = {}
    remaining_salts = set(salt_to_dbs.keys())
    task_ok_count = 0
    last_perm_err: Optional[Exception] = None

    for pid in pids:
        if not remaining_salts:
            break
        try:
            task = _task_for_pid(pid)
            task_ok_count += 1
        except TaskAccessDeniedError as e:
            last_perm_err = e
            continue

        regions = _enum_readable_regions(task)
        carry = b""
        chunk_step = 4 * 1024 * 1024
        overlap = 256
        for base, reg_size in regions:
            if not remaining_salts:
                break
            offset = 0
            carry = b""
            while offset < reg_size and remaining_salts:
                read_len = min(chunk_step, reg_size - offset)
                block = _read_memory(task, base + offset, read_len)
                offset += read_len
                if not block:
                    carry = b""
                    continue
                window = carry + block
                found = scan_memory_chunks_for_keys(
                    [window],
                    [df for df in db_files if df[3] in remaining_salts],
                    {k: v for k, v in salt_to_dbs.items() if k in remaining_salts},
                )
                if found:
                    key_map.update(found)
                    remaining_salts.difference_update(found.keys())
                carry = block[-overlap:] if len(block) > overlap else block

    if not key_map:
        if task_ok_count == 0:
            raise TaskAccessDeniedError(
                str(last_perm_err or "无法只读访问微信进程内存（请确认已关闭 SIP 并授予管理员权限，切勿重签名微信）")
            )
        raise KeysNotFoundError(
            "只读内存扫描未发现明文派生密钥（微信可能尚未登录打开聊天库，或当前为 WeChat 4.1.10+ 仅在登录瞬间计算主密钥的版本）"
        )

    return key_map


# ============================================================
# 系统 CommonCrypto 登录期瞬时捕获（WeChat 4.1.10+ 可选路径）
# ============================================================

DEFAULT_TIMEOUT = 300


def activate_app_window(
    app_path: str,
    target_pid: Optional[int] = None,
    launch_user: Optional[str] = None,
) -> bool:
    """将已启动的微信（或临时副本）窗口置顶拉到屏幕最前；离线测试模式下严格不执行。"""
    if os.environ.get("WECHAT_KEY_OFFLINE_ONLY", "").strip().lower() in ("1", "true", "yes"):
        return False
    clean_app = os.path.normpath(str(app_path or "").strip())
    if not clean_app or not os.path.exists(clean_app):
        return False

    activated = False
    try:
        ls_res = subprocess.run(
            ["/usr/bin/lsappinfo", "find", f"bundlepath={clean_app}"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        has_asn = "ASN:" in (ls_res.stdout or "")
        if has_asn:
            open_cmd = ["/usr/bin/open", "-a", clean_app]
            if launch_user and launch_user != "root" and os.geteuid() == 0:
                uid = pwd.getpwnam(launch_user).pw_uid
                subprocess.Popen(
                    ["/bin/launchctl", "asuser", str(uid), *open_cmd],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                subprocess.Popen(
                    open_cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            activated = True
    except Exception:
        pass

    if target_pid is not None and int(target_pid) > 0:
        script = (
            f'tell application "System Events" to set frontmost of '
            f'(every process whose unix id is {int(target_pid)}) to true'
        )
        try:
            osa_cmd = ["/usr/bin/osascript", "-e", script]
            if launch_user and launch_user != "root" and os.geteuid() == 0:
                uid = pwd.getpwnam(launch_user).pw_uid
                subprocess.Popen(
                    ["/bin/launchctl", "asuser", str(uid), *osa_cmd],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                subprocess.Popen(
                    osa_cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            activated = True
        except Exception:
            pass
    return activated


class CaptureError(RuntimeError):
    pass


class CaptureTimeoutError(CaptureError):
    """在规定倒计时内未检测到重新登录事件。"""
    pass


def check_lldb_prerequisites() -> list[str]:
    issues = []
    if not (shutil.which("lldb") or os.path.exists("/usr/bin/lldb")):
        issues.append("未检测到系统 lldb，请先安装 Xcode Command Line Tools: xcode-select --install")
    return issues


def parse_all_lldb_passphrases(out: str) -> list[str]:
    """从 lldb 多轮断点输出中提取所有不重复的 32 字节（64 hex）派生密码。"""
    found: list[str] = []
    seen: set[str] = set()
    cur_bytes: list[str] = []
    for line in out.splitlines():
        m = re.match(r"\s*0x[0-9a-fA-F]+:\s+((?:0x[0-9a-fA-F]{2}\s*)+)$", line)
        if m:
            cur_bytes.extend(re.findall(r"0x([0-9a-fA-F]{2})", m.group(1)))
            while len(cur_bytes) >= 32:
                cand = "".join(cur_bytes[:32]).lower()
                cur_bytes = cur_bytes[32:]
                if cand not in seen and any(c != "0" for c in cand):
                    seen.add(cand)
                    found.append(cand)
        else:
            if len(cur_bytes) >= 32:
                cand = "".join(cur_bytes[:32]).lower()
                if cand not in seen and any(c != "0" for c in cand):
                    seen.add(cand)
                    found.append(cand)
            cur_bytes = []
    return found


def parse_lldb_passphrase_output(out: str) -> Optional[str]:
    """从 lldb `memory read --size 1 --count 32 --format x` 输出解析首个 32 字节（64 hex）主密钥。"""
    all_ph = parse_all_lldb_passphrases(out)
    return all_ph[0] if all_ph else None


def _run_single_lldb_session(
    lldb_bin: str,
    attach_clause: str,
    pw_reg: str,
    len_reg: str,
    deadline: float,
    on_ready: Optional[Callable[[], None]] = None,
) -> Tuple[Optional[str], bool]:
    """执行单次 LLDB 会话读取派生参数。返回 (passphrase_hex_or_none, target_exited_early)。"""
    commands = (
        "settings set target.preload-symbols false\n"
        f"{attach_clause}\n"
        f"breakpoint set -n CCKeyDerivationPBKDF -c '${len_reg} == 32'\n"
        "breakpoint command add 1\n"
        f"memory read --size 1 --count 32 --format x ${pw_reg}\n"
        "detach\n"
        "quit\n"
        "DONE\n"
        "process continue\n"
    )

    env = dict(os.environ)
    env["TERM"] = "dumb"
    proc = subprocess.Popen(
        [lldb_bin],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
        start_new_session=True,
    )
    buf = ""
    notified_ready = False
    target_exited = False
    try:
        assert proc.stdin is not None
        assert proc.stdout is not None
        proc.stdin.write(commands)
        proc.stdin.flush()

        while time.time() < deadline:
            r, _, _ = select.select([proc.stdout], [], [], 1.0)
            if r:
                line = proc.stdout.readline()
                if not line:
                    if proc.poll() is not None:
                        target_exited = True
                        break
                    continue
                buf += line
                low = line.lower()
                if "attach failed" in low or "operation not permitted" in low or "cannot attach" in low:
                    raise CaptureError(
                        "系统拒绝读取微信登录参数，请确认已在恢复模式临时关闭 SIP（csrutil disable）并完成管理员密码授权。"
                    )
                if not notified_ready and (
                    "breakpoint 1:" in low or "process " in low or "waiting for" in low
                ):
                    notified_ready = True
                    if on_ready is not None:
                        on_ready()
                if "exited with status" in low or "detached" in low:
                    if not parse_lldb_passphrase_output(buf):
                        target_exited = True
                        break
            else:
                if not notified_ready and on_ready is not None:
                    notified_ready = True
                    on_ready()

            ph_now = parse_lldb_passphrase_output(buf)
            if ph_now:
                return ph_now, False
    finally:
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    return parse_lldb_passphrase_output(buf), target_exited


def capture_passphrase_lldb(
    timeout: int = DEFAULT_TIMEOUT,
    on_waiting_relogin: Optional[Callable[[float, int], None]] = None,
) -> str:
    """在微信『退出登录 → 重新登录』瞬间读取一次 CommonCrypto 32B 参数并立即释放。

    同时兼容用户在微信设置内退出登录（同进程 PID）或将整个微信退出重开（新进程 PID）。
    """
    _ensure_live_access_allowed()
    import platform

    issues = check_lldb_prerequisites()
    if issues:
        raise CaptureError("; ".join(issues))

    if os.geteuid() == 0 and os.path.exists("/usr/sbin/DevToolsSecurity"):
        try:
            subprocess.run(
                ["/usr/sbin/DevToolsSecurity", "-enable"],
                capture_output=True,
                timeout=5.0,
                check=False,
            )
        except Exception:
            pass

    is_arm = platform.machine() in ("arm64", "aarch64")
    pw_reg, len_reg = ("x1", "x2") if is_arm else ("rsi", "rdx")
    lldb_bin = "/usr/bin/lldb" if os.path.exists("/usr/bin/lldb") else (shutil.which("lldb") or "lldb")

    total_timeout = max(20, int(timeout))
    deadline = time.time() + total_timeout
    ready_fired = False

    def _fire_ready() -> None:
        nonlocal ready_fired
        if not ready_fired:
            ready_fired = True
            if on_waiting_relogin is not None:
                on_waiting_relogin(deadline, total_timeout)

    pids = find_wechat_pids()
    if pids:
        ph, exited_early = _run_single_lldb_session(
            lldb_bin=lldb_bin,
            attach_clause=f"process attach -p {pids[0]}",
            pw_reg=pw_reg,
            len_reg=len_reg,
            deadline=deadline,
            on_ready=_fire_ready,
        )
        if ph:
            logger.info("系统 CommonCrypto 密钥派生参数读取完成（密钥已脱敏，不在日志输出）")
            return ph
        # 若用户在等待期间直接关掉了整个微信客户端，自动切入等待新微信进程启动并登录
        if exited_early and time.time() + 3.0 < deadline:
            _fire_ready()
            ph2, _ = _run_single_lldb_session(
                lldb_bin=lldb_bin,
                attach_clause="process attach --name WeChat --waitfor",
                pw_reg=pw_reg,
                len_reg=len_reg,
                deadline=deadline,
                on_ready=None,
            )
            if ph2:
                logger.info("微信重启后密钥派生参数读取完成（密钥已脱敏，不在日志输出）")
                return ph2
    else:
        # 微信当前尚未启动：直接等待用户打开微信并登录
        _fire_ready()
        ph, _ = _run_single_lldb_session(
            lldb_bin=lldb_bin,
            attach_clause="process attach --name WeChat --waitfor",
            pw_reg=pw_reg,
            len_reg=len_reg,
            deadline=deadline,
            on_ready=None,
        )
        if ph:
            logger.info("微信启动登录期密钥派生参数读取完成（密钥已脱敏，不在日志输出）")
            return ph

    raise CaptureTimeoutError("没抓到密钥，请在倒计时内到微信完成『退出登录 → 重新登录一次』后点击重试。")


def capture_multi_passphrases_lldb_42(
    timeout: int = DEFAULT_TIMEOUT,
    settle_seconds: float = 2.5,
    launch_user: Optional[str] = None,
    wechat_app_path: str = "/Applications/WeChat.app",
    child_home: Optional[str] = None,
    launch_under_lldb: bool = False,
    stop_on_first_hit: bool = False,
    on_waiting_login: Optional[Callable[[float, int], None]] = None,
    is_complete: Optional[Callable[[list[str]], bool]] = None,
    on_poll_tick: Optional[Callable[[float, float, Optional[int]], None]] = None,
) -> list[str]:
    """面向微信 4.2+（已在临时备份保护窗口开启 get-task-allow）：
    挂载 LLDB 等待登录界面确认登录，连续记录登录期间打开全部数据库触发的 32B 派生参数，
    在全库校验齐备或静候 settle_seconds 后立即 detach 释放。
    """
    _ensure_live_access_allowed()
    import platform

    issues = check_lldb_prerequisites()
    if issues:
        raise CaptureError("; ".join(issues))

    if os.geteuid() == 0 and os.path.exists("/usr/sbin/DevToolsSecurity"):
        try:
            subprocess.run(
                ["/usr/sbin/DevToolsSecurity", "-enable"],
                capture_output=True,
                timeout=5.0,
                check=False,
            )
        except Exception:
            pass

    is_arm = platform.machine() in ("arm64", "aarch64")
    pw_reg, len_reg = ("x1", "x2") if is_arm else ("rsi", "rdx")
    lldb_bin = "/usr/bin/lldb" if os.path.exists("/usr/bin/lldb") else (shutil.which("lldb") or "lldb")

    total_timeout = max(20, int(timeout))
    deadline = time.time() + total_timeout

    target_exe = str(pathlib.Path(wechat_app_path) / "Contents" / "MacOS" / "WeChat")

    env = dict(os.environ)
    env["TERM"] = "dumb"

    if launch_under_lldb:
        # 影子副本模式：由 lldb 直接拉起目标，环境变量在调试器里注入。
        # 实测这是关键差别——用 `open --env` 拉起时 HOME 重定向不生效，
        # 而且 `attach --name` 会撞上同名的官方微信；`process launch` 两条都绕开。
        env_lines = ""
        if child_home:
            env_lines = f"settings set target.env-vars HOME={child_home} CFFIXED_USER_HOME={child_home}\n"
        target_pid = -1
        commands = (
            "settings set target.preload-symbols false\n"
            f'target create "{target_exe}"\n'
            + env_lines
            + f"breakpoint set -n CCKeyDerivationPBKDF -c '${len_reg} == 32'\n"
            "breakpoint command add 1\n"
            f"memory read --size 1 --count 32 --format x ${pw_reg}\n"
            "continue\n"
            "DONE\n"
            "process launch --stop-at-entry\n"
            "continue\n"
        )
        logger.info("LLDB 将以 process launch 方式直接拉起目标：%s", target_exe)
    else:
        open_cmd: list[str]
        if child_home:
            open_cmd = [
                "/usr/bin/open",
                "-n",
                "--env",
                f"HOME={child_home}",
                "--env",
                f"CFFIXED_USER_HOME={child_home}",
                wechat_app_path,
            ]
        else:
            open_cmd = ["/usr/bin/open", "-a", wechat_app_path]

        try:
            if launch_user and launch_user != "root" and os.geteuid() == 0:
                uid = pwd.getpwnam(launch_user).pw_uid
                subprocess.Popen(
                    ["/bin/launchctl", "asuser", str(uid), *open_cmd],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                subprocess.Popen(
                    open_cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except Exception:
            pass

        # 先等目标可执行文件的主进程出现，再按 PID 附加。
        # 官方原版、影子副本、子进程都叫 WeChat，`process attach --name WeChat --waitfor`
        # 会随机命中其中一个；命中官方硬化签名进程必然被内核拒绝，看起来就像"系统不让调试"。
        target_pid = wait_for_exec_pid(target_exe, min(deadline, time.time() + 30.0))
        if target_pid is None:
            raise CaptureError(
                "未等到目标微信主进程启动（期望路径: {p}）。当前 WeChat 进程: {d}".format(
                    p=target_exe, d=describe_running_wechat_processes()
                )
            )
        logger.info("LLDB 附加目标已锁定：pid=%s path=%s", target_pid, target_exe)

        commands = (
            "settings set target.preload-symbols false\n"
            f"process attach -p {target_pid}\n"
            f"breakpoint set -n CCKeyDerivationPBKDF -c '${len_reg} == 32'\n"
            "breakpoint command add 1\n"
            f"memory read --size 1 --count 32 --format x ${pw_reg}\n"
            "process continue\n"
            "DONE\n"
            "process continue\n"
        )

    proc = subprocess.Popen(
        [lldb_bin],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
        start_new_session=True,
    )

    if on_waiting_login is not None:
        on_waiting_login(deadline, total_timeout)

    buf = ""
    last_hit_ts: Optional[float] = None
    last_count = 0
    wait_started_ts = time.time()
    detected_pid: Optional[int] = target_pid if target_pid > 0 else None
    activation_milestones: set[int] = set()
    try:
        assert proc.stdin is not None
        assert proc.stdout is not None
        proc.stdin.write(commands)
        proc.stdin.flush()

        while time.time() < deadline:
            r, _, _ = select.select([proc.stdout], [], [], 0.4)
            if r:
                line = proc.stdout.readline()
                if not line:
                    if proc.poll() is not None:
                        break
                    continue
                buf += line
                low = line.lower()
                # 仅把 LLDB 自身的附加失败当致命错。launch_under_lldb(process launch)模式下没有 attach 动作，
                # 影子进程自身 stdout/stderr（如启动时往真容器写日志被拒的 "open file error ... Operation not permitted"）
                # 会混进 lldb 输出缓冲；这类无害日志绝不能当成附加失败而中止捕获，否则影子刚起来就被误杀。
                fatal_attach_error = (
                    "attach failed" in low
                    or "cannot attach" in low
                    or (not launch_under_lldb and "operation not permitted" in low)
                )
                if fatal_attach_error:
                    raise CaptureError(
                        "LLDB 未能附加到目标微信进程（pid={pid} path={path}）：{line}".format(
                            pid=target_pid,
                            path=target_exe,
                            line=line.strip()[:400],
                        )
                    )

            captured = parse_all_lldb_passphrases(buf)
            if not captured:
                elapsed_wait = max(0.0, time.time() - wait_started_ts)
                if detected_pid is None:
                    pids_now = find_pids_by_exec_path(target_exe)
                    if pids_now:
                        detected_pid = pids_now[0]
                for ms_sec in (1, 3, 20):
                    if elapsed_wait >= float(ms_sec) and ms_sec not in activation_milestones:
                        activation_milestones.add(ms_sec)
                        activate_app_window(wechat_app_path, detected_pid, launch_user=launch_user)
                if on_poll_tick is not None:
                    try:
                        on_poll_tick(elapsed_wait, deadline, detected_pid)
                    except Exception:
                        pass
            if captured:
                now = time.time()
                if len(captured) > last_count:
                    last_count = len(captured)
                    last_hit_ts = now
                    if is_complete is not None:
                        try:
                            if is_complete(captured):
                                break
                        except Exception:
                            pass
                    if stop_on_first_hit:
                        break
                if last_hit_ts is not None and (now - last_hit_ts) >= settle_seconds:
                    break
    finally:
        try:
            if proc.stdin:
                proc.stdin.write("process detach\nquit\n")
                proc.stdin.flush()
                proc.stdin.close()
        except Exception:
            pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    all_found = parse_all_lldb_passphrases(buf)
    if all_found:
        logger.info("微信 4.2+ 登录期密钥集合读取完成（共 %d 个候选派生源，密钥已脱敏）", len(all_found))
        return all_found
    raise CaptureTimeoutError("没抓到密钥，官方签名已自动还原；请在倒计时内点击微信『进入微信』完成登录后重试。")


def load_cached_passphrase(user_home: Optional[str] = None) -> Optional[str]:
    path = get_passphrase_cache_path(user_home)
    try:
        with open(path, "r", encoding="utf-8") as f:
            val = str(json.load(f).get("passphrase", "")).strip().lower()
        if len(val) == 64 and all(c in "0123456789abcdef" for c in val):
            return val
    except (FileNotFoundError, json.JSONDecodeError, OSError, AttributeError):
        pass
    return None


def derive_keys_from_passphrase(passphrase: bytes, db_files: list, salt_to_dbs: dict) -> dict[str, str]:
    key_map: dict[str, str] = {}
    for salt_hex in salt_to_dbs:
        salt = bytes.fromhex(salt_hex)
        enc_key = hashlib.pbkdf2_hmac("sha512", passphrase, salt, 256000, dklen=KEY_SZ)
        for _rel, _path, _sz, s, page1 in db_files:
            if s == salt_hex and verify_enc_key(enc_key, page1):
                key_map[salt_hex] = enc_key.hex()
                break
    return key_map


def auto_detect_db_dir(user_home: Optional[str] = None) -> Optional[str]:
    container_root = os.path.join(
        resolve_real_user_home(user_home),
        "Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files",
    )
    if not os.path.isdir(container_root):
        return None

    candidates = []
    for entry in sorted(os.listdir(container_root)):
        db_storage = os.path.join(container_root, entry, "db_storage")
        if os.path.isdir(db_storage):
            candidates.append(db_storage)

    for candidate in candidates:
        for _ in pathlib.Path(candidate).rglob("*.db"):
            return candidate
    return candidates[0] if candidates else None
