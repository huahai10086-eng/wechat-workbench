#!/usr/bin/env python3
"""
取钥匙「准备临时微信」阶段卡住（官方微信已关、临时窗口迟迟不出现）的回归测试。

覆盖：
1. 克隆 Data/Library 时跳过微信 3.x 遗留聊天库与缓存，登录辅助条目复制失败只跳过不报错、不回退整目录真实复制；
2. 克隆总时限：超时抛 ShadowPrepareTimeout，并清掉半成品影子目录；
3. 状态机：官方微信在应用副本备好后才关；无论清理是否顺利、准备是否超时，都必须重新打开官方微信；
4. 影子阶段写入诊断轨迹 keywizard-status.json，诊断包保留阶段名与耗时；
5. Swift 状态机：准备阶段超过 20 秒标记「比平时慢」，F6 激活失败标记与清除。
全程 WECHAT_KEY_OFFLINE_ONLY=1，不接触真实微信。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.diagnostic_exporter import _safe_wizard_event
from modules.user_messages import normalize_error_code
from vendor.wxkey import shadow_workspace as sw
from vendor.wxkey.wxkey_subprocess import _write_status_safe


def _real_runner(cmd: List[str]) -> subprocess.CompletedProcess:
    # 合成的假 WeChat.app 不是合法 bundle，codesign 一律模拟成功；cp/xattr/chmod 走真实命令。
    if cmd and cmd[0] == "/usr/bin/codesign":
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


class ShadowPrepareStallTests(unittest.TestCase):
    WXID = "wxid_stalltest_ab12"

    def setUp(self) -> None:
        self._prev_offline = os.environ.get("WECHAT_KEY_OFFLINE_ONLY")
        os.environ["WECHAT_KEY_OFFLINE_ONLY"] = "1"
        self.tmp_obj = tempfile.TemporaryDirectory(prefix="wxkey_stall_")
        self.tmp = Path(self.tmp_obj.name)
        self.data = self.tmp / "home/Library/Containers/com.tencent.xinWeChat/Data"
        self.docs = self.data / "Documents"
        self.acct = self.docs / "xwechat_files" / self.WXID
        (self.acct / "db_storage/contact").mkdir(parents=True)
        (self.acct / "db_storage/contact/contact.db").write_bytes(b"db")
        (self.acct / "msg").mkdir()
        (self.acct / "msg/big.bin").write_bytes(b"x")
        (self.docs / "xwechat_files/all_users/login").mkdir(parents=True)
        (self.docs / "xwechat_files/all_users/login/key_info.db").write_bytes(b"l")
        lib = self.data / "Library"
        (lib / "Preferences").mkdir(parents=True)
        (lib / "Preferences/com.tencent.xinWeChat.plist").write_bytes(b"p")
        (lib / "Caches").mkdir()
        (lib / "Caches/huge.cache").write_bytes(b"c")
        legacy = lib / "Application Support/com.tencent.xinWeChat/2.0b4.0.9/abcdef/Message"
        legacy.mkdir(parents=True)
        (legacy / "msg_0.db").write_bytes(b"legacy")
        (lib / "Application Support/com.tencent.xinWeChat/keep.dat").write_bytes(b"k")
        (lib / "Application Support/com.tencent.cloud.liteav").mkdir(parents=True)
        (lib / "HTTPStorages").mkdir()
        (lib / "HTTPStorages/cookie").write_bytes(b"h")
        self.shadow_root = self.tmp / "shadow_root"
        self.shadow_root.mkdir()

    def tearDown(self) -> None:
        if self._prev_offline is None:
            os.environ.pop("WECHAT_KEY_OFFLINE_ONLY", None)
        else:
            os.environ["WECHAT_KEY_OFFLINE_ONLY"] = self._prev_offline
        self.tmp_obj.cleanup()

    # 1. 跳过 3.x 遗留库与缓存
    def test_library_clone_skips_legacy_3x_store_and_caches(self) -> None:
        home = sw.prepare_shadow_home(self.acct, self.shadow_root, force_clone=True, cmd_runner=_real_runner)
        self.assertIsNotNone(home)
        lib_dst = home / "Library/Containers/com.tencent.xinWeChat/Data/Library"
        self.assertTrue((lib_dst / "Preferences/com.tencent.xinWeChat.plist").exists())
        self.assertTrue((lib_dst / "HTTPStorages/cookie").exists())
        self.assertTrue((lib_dst / "Application Support/com.tencent.xinWeChat/keep.dat").exists())
        self.assertFalse((lib_dst / "Application Support/com.tencent.xinWeChat/2.0b4.0.9").exists())
        self.assertFalse((lib_dst / "Caches").exists())
        dst_acct = home / "Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files" / self.WXID
        self.assertTrue((dst_acct / "db_storage/contact/contact.db").exists())
        self.assertFalse((dst_acct / "msg").exists())

    def test_library_entry_failure_is_skipped_without_full_copy(self) -> None:
        calls: List[List[str]] = []

        def runner(cmd: List[str]) -> subprocess.CompletedProcess:
            calls.append(list(cmd))
            if "HTTPStorages" in " ".join(cmd):
                if "-c" in cmd:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="clone not supported")
                raise AssertionError("登录辅助目录克隆失败时不应回退整目录真实复制")
            if "Preferences" in " ".join(cmd):
                raise subprocess.TimeoutExpired(cmd, 60)
            return _real_runner(cmd)

        home = sw.prepare_shadow_home(self.acct, self.shadow_root, force_clone=True, cmd_runner=runner)
        self.assertIsNotNone(home)
        self.assertTrue(any("HTTPStorages" in " ".join(c) for c in calls))

    def test_documents_entry_timeout_raises_prepare_timeout_and_cleans(self) -> None:
        def runner(cmd: List[str]) -> subprocess.CompletedProcess:
            if "db_storage" in " ".join(cmd):
                raise subprocess.TimeoutExpired(cmd, 60)
            return _real_runner(cmd)

        with self.assertRaises(sw.ShadowPrepareTimeout):
            sw.prepare_shadow_home(self.acct, self.shadow_root, force_clone=True, cmd_runner=runner)
        self.assertFalse((self.shadow_root / sw.SHADOW_HOME_NAME).exists())

    # 2. 克隆总时限 + 进度回调
    def test_clone_budget_exceeded_raises_and_reports_progress(self) -> None:
        t = [0.0]

        def clock() -> float:
            t[0] += 7.0
            return t[0]

        progress: List[tuple] = []
        with self.assertRaises(sw.ShadowPrepareTimeout) as ctx:
            sw.prepare_shadow_home(
                self.acct,
                self.shadow_root,
                force_clone=True,
                cmd_runner=_real_runner,
                on_progress=lambda n, e: progress.append((n, e)),
                budget_seconds=20.0,
                clock=clock,
            )
        self.assertEqual(getattr(ctx.exception, "error_code", ""), "SHADOW_PREPARE_TIMEOUT")
        self.assertIn("重新打开你的微信", str(ctx.exception))
        self.assertTrue(progress, "慢克隆时应上报进度，界面不再一直显示「约 5～10 秒」")
        self.assertFalse((self.shadow_root / sw.SHADOW_HOME_NAME).exists())
        self.assertEqual(normalize_error_code("SHADOW_PREPARE_TIMEOUT"), "SHADOW_ATTACH_FAILED")

    # 3. 状态机：关官方时机 + 回滚必重开
    def _machine(self, events: List[str], checker_results: List[bool], **kw) -> sw.WxkeyShadowStateMachine:
        app = self.tmp / "WeChat.app"
        (app / "Contents/MacOS").mkdir(parents=True, exist_ok=True)

        def checker(_p: Path):
            ok = checker_results.pop(0) if checker_results else True
            events.append(f"check:{ok}")
            return (ok, "ok" if ok else "签名异常")

        def stop() -> bool:
            events.append("stop_official")
            return True

        def reopen() -> None:
            events.append("reopen_official")

        return sw.WxkeyShadowStateMachine(
            source_app_path=app,
            account_root=self.acct,
            shadow_root=self.shadow_root,
            official_checker=checker,
            require_shadow_home=True,
            cmd_runner=kw.pop("cmd_runner", _real_runner),
            stop_official_wechat=stop,
            reopen_official_wechat=reopen,
            on_phase=lambda st, _m: events.append(f"phase:{st}"),
            **kw,
        )

    def test_official_stopped_only_after_app_staged_and_reopened(self) -> None:
        events: List[str] = []
        m = self._machine(events, [True, True])
        m.execute(lambda app, home: events.append("capture") or ["x"])
        self.assertLess(events.index("phase:staging_shadow_app"), events.index("stop_official"))
        self.assertLess(events.index("stop_official"), events.index("phase:cloning_shadow_home"))
        self.assertIn("reopen_official", events)
        self.assertEqual(m.history[-2:], ["cleaned_verified", "official_reopened"])

    def test_official_reopened_even_when_cleanup_check_fails(self) -> None:
        events: List[str] = []
        m = self._machine(events, [True, False])
        # 注：execute 在 try 内 return，finally 之后的 cleanup_error 重抛分支实际到不了（既有行为，另记待办），
        # 这里只锁死「清理复核失败也必须重开官方微信」。
        m.execute(lambda app, home: ["x"])
        self.assertIn("reopen_official", events)
        self.assertIn("cleanup_failed", m.history)

    def test_official_reopened_when_clone_times_out(self) -> None:
        events: List[str] = []

        def runner(cmd: List[str]) -> subprocess.CompletedProcess:
            if "db_storage" in " ".join(cmd):
                raise subprocess.TimeoutExpired(cmd, 60)
            return _real_runner(cmd)

        m = self._machine(events, [True, True], cmd_runner=runner)
        with self.assertRaises(sw.ShadowPrepareTimeout):
            m.execute(lambda app, home: ["x"])
        self.assertIn("reopen_official", events)
        self.assertEqual([p.name for p in self.shadow_root.iterdir() if p.name != ".metadata_never_index"], [])

    def test_staging_failure_does_not_close_official(self) -> None:
        events: List[str] = []

        def runner(cmd: List[str]) -> subprocess.CompletedProcess:
            if cmd[:2] == ["/bin/cp", "-cR"] or cmd[:2] == ["/bin/cp", "-pR"] and sw.SHADOW_APP_NAME in " ".join(cmd):
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="no space")
            return _real_runner(cmd)

        m = self._machine(events, [True, True], cmd_runner=runner)
        with self.assertRaises(RuntimeError):
            m.execute(lambda app, home: ["x"])
        self.assertNotIn("stop_official", events)
        self.assertNotIn("reopen_official", events)

    # 4. 诊断轨迹
    def test_shadow_phases_reach_diagnostic_history(self) -> None:
        st = self.tmp / "exports/.key_wizard_status_1.json"
        _write_status_safe(st, "staging_shadow", "复制中", {"wxkey_profile": "wxkey_42", "elapsed_seconds": 3.2})
        _write_status_safe(st, "cloning_shadow_home", "克隆中", {"wxkey_profile": "wxkey_42", "elapsed_seconds": 41.0})
        hist = json.loads((st.parent / "keywizard-status.json").read_text(encoding="utf-8"))
        phases = [e["phase"] for e in hist["events"]]
        self.assertEqual(phases[-2:], ["staging_shadow", "cloning_shadow_home"])
        safe = _safe_wizard_event(hist["latest"])
        self.assertEqual(safe["phase"], "cloning_shadow_home")
        self.assertEqual(safe["elapsed_seconds"], 41.0)
        self.assertEqual(safe["wxkey_profile"], "wxkey_42")
        self.assertNotIn("message", safe)


class SwiftPreparingSlowAndF6Tests(unittest.TestCase):
    def test_swift_state_machine_preparing_slow_and_activation_flag(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wxkey_stall_swift_") as td:
            tmp = Path(td)
            src = tmp / "StallTests.swift"
            src.write_text(
                """
import Foundation

func check(_ ok: Bool, _ msg: String) {
    if !ok { fputs("STALL_SWIFT_FAIL: \\(msg)\\n", stderr); exit(1) }
}

@main
struct StallRunner {
    static func main() {
        let sm = KeyWizardStateMachine(initialMode: .wxkey42)
        sm.beginFlow(mode: .wxkey42, timeoutSeconds: 300)
        guard let started = sm.preparingStartedAt else { check(false, "preparingStartedAt set"); return }
        check(!sm.isPreparingSlow(nowEpoch: started + 5), "5s not slow")
        check(sm.isPreparingSlow(nowEpoch: started + 25), "25s slow")
        check(sm.preparingElapsedSeconds(nowEpoch: started + 42) == 42, "elapsed 42")

        sm.markShadowActivationResult(isActive: false)
        check(!sm.shadowActivationMissed, "F6 flag only during waitingRelogin")

        sm.applyStatusEvent(WizardStatusFileEvent(
            phase: "waiting_relogin", message: "", timestamp: started + 30,
            timeout_seconds: 300, deadline_epoch: started + 330, shadow_pid: 4321
        ), nowEpoch: started + 30)
        check(!sm.isPreparingSlow(nowEpoch: started + 60), "not slow once waiting")
        sm.markShadowActivationResult(isActive: false)
        check(sm.shadowActivationMissed, "F6 missed flagged")
        sm.markShadowActivationResult(isActive: true)
        check(!sm.shadowActivationMissed, "F6 cleared when active")
        sm.markShadowActivationResult(isActive: false)
        sm.applyStatusEvent(WizardStatusFileEvent(
            phase: "waiting_relogin", message: "", timestamp: started + 31,
            timeout_seconds: 300, deadline_epoch: started + 330, shadow_pid: 9999
        ), nowEpoch: started + 31)
        check(!sm.shadowActivationMissed, "F6 reset on new shadow pid")
        check(abs(KeyWizardStateMachine.shadowActivationCheckDelay - 1.5) < 0.001, "F6 1.5s")

        let lldb = KeyWizardStateMachine(initialMode: .lldb)
        lldb.beginFlow(mode: .lldb, timeoutSeconds: 300)
        check(lldb.preparingStartedAt == nil, "non-wxkey has no preparing clock")
        print("STALL_SWIFT_OK")
    }
}
""",
                encoding="utf-8",
            )
            sdk = subprocess.check_output(["/usr/bin/xcrun", "--show-sdk-path"], text=True).strip()
            swiftc = subprocess.check_output(["/usr/bin/xcrun", "--find", "swiftc"], text=True).strip()
            fe = Path(swiftc).parent / "swift-frontend"
            mc = tmp / "mc"
            mc.mkdir()
            obj = tmp / "s.o"
            binf = tmp / "s_bin"
            subprocess.run(
                [str(fe), "-c", str(PROJECT_ROOT / "app/KeyWizardCore.swift"), str(src), "-parse-as-library",
                 "-whole-module-optimization", "-module-name", "StallSwiftTests", "-sdk", sdk,
                 "-target", "arm64-apple-macos11.0", "-module-cache-path", str(mc), "-o", str(obj)],
                check=True,
            )
            subprocess.run(
                ["/usr/bin/clang", str(obj), "-isysroot", sdk, "-target", "arm64-apple-macos11.0",
                 f"-L{sdk}/usr/lib/swift", f"-L{Path(swiftc).parent.parent}/lib/swift/macosx",
                 "-Wl,-rpath,/usr/lib/swift", "-framework", "Foundation", "-o", str(binf)],
                check=True,
            )
            out = subprocess.run([str(binf)], capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("STALL_SWIFT_OK", out.stdout)


if __name__ == "__main__":
    unittest.main()
