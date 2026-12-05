#!/usr/bin/env python3
"""
macOS 原生桌面能力桥接模块 (macOS Notifications + Touch ID LocalAuthentication)
纯标准库 subprocess 调用，参数均通过 argv 安全隔离，防命令注入。
"""

import platform
import subprocess
from typing import Any, Dict


def send_macos_notification(title: str, subtitle: str = "", message: str = "") -> Dict[str, Any]:
    """通过 osascript argv 安全发送 macOS 系统原生桌面通知。"""
    if platform.system() != "Darwin":
        return {"ok": False, "error": "仅支持 macOS 桌面通知"}

    safe_title = str(title or "微信数据工作台")[:80]
    safe_sub = str(subtitle or "")[:80]
    safe_msg = str(message or "")[:200].replace("\n", " ")

    apple_script = (
        "on run argv\n"
        "  set t to item 1 of argv\n"
        "  set s to item 2 of argv\n"
        "  set m to item 3 of argv\n"
        "  if s is not \"\" then\n"
        "    display notification m with title t subtitle s\n"
        "  else\n"
        "    display notification m with title t\n"
        "  end if\n"
        "end run"
    )
    try:
        proc = subprocess.run(
            ["/usr/bin/osascript", "-e", apple_script, safe_title, safe_sub, safe_msg],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        if proc.returncode == 0:
            return {"ok": True}
        return {"ok": False, "error": (proc.stderr or proc.stdout or "osascript 调用失败").strip()}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def check_touch_id_available() -> Dict[str, Any]:
    """快速检测当前 Mac 是否支持并配置了 Touch ID 生物识别（不弹窗，纯只读检测）。"""
    if platform.system() != "Darwin":
        return {"available": False, "reason": "非 macOS 系统"}
    try:
        proc = subprocess.run(
            ["/usr/bin/bioutil", "-r"],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        # bioutil -r outputs "Touch ID for unlock: 1" or "Biometrics for unlock: 1"
        enabled = ("unlock: 1" in out.lower()) or ("functionality: 1" in out.lower())
        return {
            "available": bool(enabled),
            "detail": "本机已启用 Touch ID 生物识别" if enabled else "未检测到已启用的 Touch ID 指纹",
        }
    except Exception as exc:
        return {"available": False, "reason": str(exc)}


def authenticate_touch_id(reason: str = "验证指纹以解锁微信数据工作台") -> Dict[str, Any]:
    """调用 macOS LocalAuthentication 框架唤起系统 Touch ID 生物识别验证弹窗。"""
    if platform.system() != "Darwin":
        return {"ok": False, "error": "当前系统不支持 Touch ID"}

    swift_code = """
import Foundation
import LocalAuthentication

let context = LAContext()
var error: NSError?
let reason = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "解锁微信数据工作台"
let sema = DispatchSemaphore(value: 0)
var successResult = false
var errMsg = ""

if context.canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: &error) {
    context.evaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, localizedReason: reason) { success, evalError in
        successResult = success
        if let e = evalError {
            errMsg = e.localizedDescription
        }
        sema.signal()
    }
    _ = sema.wait(timeout: .now() + 30.0)
} else {
    errMsg = error?.localizedDescription ?? "当前环境不支持生物识别"
}

if successResult {
    print("TOUCHID_OK")
    exit(0)
} else {
    print("TOUCHID_ERR:" + errMsg)
    exit(1)
}
"""
    try:
        proc = subprocess.run(
            ["/usr/bin/swift", "-e", swift_code, str(reason)[:80]],
            capture_output=True,
            text=True,
            timeout=35.0,
            check=False,
        )
        stdout = (proc.stdout or "").strip()
        if proc.returncode == 0 and "TOUCHID_OK" in stdout:
            return {"ok": True}
        err = stdout.replace("TOUCHID_ERR:", "").strip() or (proc.stderr or "").strip() or "Touch ID 验证未通过"
        return {"ok": False, "error": err}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "Touch ID 验证超时"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
