#!/usr/bin/env python3
"""
开箱环境预检 (Environment Report) 与 macOS 权限一站式检测 (Permissions Report) 离线单元测试
覆盖：
1. Apple 芯片 / Rosetta / Intel 芯片架构识别与提示；
2. macOS 版本判定（>=11 通过，<11 报错并给软件更新深链）；
3. 微信版本分档路由（未安装 / 3.x / 4.0~4.1.9 / 4.15 / 4.2+）与官方正版签名校验；
4. 隔离副本磁盘空间核算（微信.app 体积 × 余量，充足/偏紧/不足三态及清理路径指引）；
5. SIP 状态结合主线 B 可用性的智能提示；
6. macOS 权限按代码真实需要列举（完全磁盘访问、开发者工具、管理员能力，绝不列辅助功能/自动化）及深链校验；
7. 全量文案护栏：不含“破解/注入”字样，明确包含“只读”与“签名”保护说明。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.key_manager import (
    OFFICIAL_WECHAT_IDENTIFIER,
    OFFICIAL_WECHAT_TEAM_ID,
    inspect_hardware_and_os,
    inspect_macos_permissions,
    inspect_shadow_disk_space,
    preflight_check,
)


class TestOnboardingPreflightAndPermissions(unittest.TestCase):
    def setUp(self) -> None:
        self._prev_offline = os.environ.get("WECHAT_KEY_OFFLINE_ONLY")
        os.environ["WECHAT_KEY_OFFLINE_ONLY"] = "1"
        self.tmp_obj = tempfile.TemporaryDirectory(prefix="onboard_pf_")
        self.tmp = Path(self.tmp_obj.name)
        self.config_path = self.tmp / "config.json"
        self.xwechat_root = self.tmp / "xwechat_files"
        self.xwechat_root.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        if self._prev_offline is None:
            os.environ.pop("WECHAT_KEY_OFFLINE_ONLY", None)
        else:
            os.environ["WECHAT_KEY_OFFLINE_ONLY"] = self._prev_offline
        self.tmp_obj.cleanup()

    @staticmethod
    def _fake_inspector(
        installed: bool = True,
        version: str = "4.2.1",
        official: bool = True,
        tampered: bool = False,
    ):
        def _inspect(app_p: Path) -> dict:
            if not installed:
                return {
                    "installed": False,
                    "path": str(app_p),
                    "version": "",
                    "build": "",
                    "identifier": "",
                    "team_identifier": "",
                    "signature_valid": False,
                    "signature_tampered": False,
                    "signature_detail": "未安装",
                    "is_4_1_10_plus": False,
                    "is_4_2_plus": False,
                }
            return {
                "installed": True,
                "path": str(app_p),
                "version": version,
                "build": "280201",
                "identifier": OFFICIAL_WECHAT_IDENTIFIER,
                "team_identifier": OFFICIAL_WECHAT_TEAM_ID if official else "adhoc",
                "is_v4": not version.startswith("3."),
                "is_4_1_10_plus": version >= "4.1.10",
                "is_4_2_plus": version >= "4.2.0",
                "signature_valid": official and not tampered,
                "signature_tampered": tampered,
                "signature_detail": "官方签名完好" if (official and not tampered) else "非官方签名",
            }

        return _inspect

    def test_hardware_and_os_detection_matrix(self) -> None:
        as_native = inspect_hardware_and_os(
            uname_machine="arm64",
            brand_string="Apple M3",
            running_under_rosetta=False,
            has_arm64_hw=True,
            macos_version="15.2",
        )
        self.assertTrue(as_native["is_apple_silicon"])
        self.assertTrue(as_native["macos_supported"])
        self.assertEqual(as_native["macos_major"], 15)

        as_rosetta = inspect_hardware_and_os(
            uname_machine="x86_64",
            brand_string="Apple M2",
            running_under_rosetta=True,
            has_arm64_hw=True,
            macos_version="14.6.1",
        )
        self.assertTrue(as_rosetta["is_apple_silicon"])
        self.assertTrue(as_rosetta["running_under_rosetta"])

        intel_old = inspect_hardware_and_os(
            uname_machine="x86_64",
            brand_string="Intel Core i7",
            running_under_rosetta=False,
            has_arm64_hw=False,
            macos_version="10.15.7",
        )
        self.assertFalse(intel_old["is_apple_silicon"])
        self.assertFalse(intel_old["macos_supported"])

    def test_shadow_disk_space_sufficient_tight_and_insufficient(self) -> None:
        gb = 1024 ** 3
        # 1. 空间充足：微信 1.2 GB，2.5 倍需 3.0 GB，可用 20 GB -> ✅
        ok_disk = inspect_shadow_disk_space(
            user_home=str(self.tmp),
            shadow_root=self.tmp / "shadow",
            wechat_app_bytes_override=int(1.2 * gb),
            free_bytes_override=20 * gb,
            headroom_multiplier=2.5,
        )
        self.assertEqual(ok_disk["level"], "ok")
        self.assertEqual(ok_disk["badge"], "✅")
        self.assertTrue(ok_disk["sufficient"])

        # 2. 空间偏紧：微信 1.2 GB（需 3.0 GB），可用 3.5 GB -> ⚠️
        warn_disk = inspect_shadow_disk_space(
            user_home=str(self.tmp),
            shadow_root=self.tmp / "shadow",
            wechat_app_bytes_override=int(1.2 * gb),
            free_bytes_override=int(3.5 * gb),
            headroom_multiplier=2.5,
        )
        self.assertEqual(warn_disk["level"], "warn")
        self.assertEqual(warn_disk["badge"], "⚠️")
        self.assertTrue(warn_disk["sufficient"])
        self.assertTrue(warn_disk["remedy"])

        # 3. 空间不足：微信 1.2 GB（需 3.0 GB），可用 1.8 GB -> ❌ + 明确去哪腾空间
        err_disk = inspect_shadow_disk_space(
            user_home=str(self.tmp),
            shadow_root=self.tmp / "shadow",
            wechat_app_bytes_override=int(1.2 * gb),
            free_bytes_override=int(1.8 * gb),
            headroom_multiplier=2.5,
        )
        self.assertEqual(err_disk["level"], "error")
        self.assertEqual(err_disk["badge"], "❌")
        self.assertFalse(err_disk["sufficient"])
        self.assertIn("储存空间", err_disk["remedy"])
        self.assertIn("废纸篓", err_disk["remedy"])
        self.assertIn("Downloads", err_disk["remedy"])
        self.assertEqual(err_disk["settings_url"], "x-apple.systempreferences:com.apple.settings.Storage")

    def test_wechat_version_route_tiers_40_415_42_and_blockers(self) -> None:
        gb = 1024 ** 3
        base_hw = {
            "uname_machine": "arm64",
            "brand_string": "Apple M4",
            "running_under_rosetta": False,
            "has_arm64_hw": True,
            "macos_version": "15.1",
        }
        base_disk = {"wechat_app_bytes_override": gb, "free_bytes_override": 30 * gb}

        # 4.2+ -> B_wxkey_42（提示停在确认页点「进入微信」）
        pf_42 = preflight_check(
            config_path=self.config_path,
            xwechat_root=self.xwechat_root,
            wechat_app_path=self.tmp / "WeChat.app",
            user_home=str(self.tmp),
            inspector=self._fake_inspector(version="4.2.2"),
            hw_overrides=base_hw,
            disk_overrides=base_disk,
            fda_probe_fn=lambda _h, _x: ("granted", "ok"),
            is_admin_override=True,
        )
        env_42 = pf_42["environment"]
        self.assertTrue(env_42["can_proceed"])
        self.assertTrue(env_42["mainline_b_available"])
        self.assertEqual(env_42["wechat_tier"], "4.2+")
        self.assertEqual(env_42["wechat_route"], "B_wxkey_42")
        wx_item_42 = next(x for x in env_42["items"] if x["id"] == "wechat_version")
        self.assertIn("进入微信", wx_item_42["summary"])

        # 4.15 -> B_wxkey_41（提示自动进入拿到钥匙）
        pf_415 = preflight_check(
            config_path=self.config_path,
            xwechat_root=self.xwechat_root,
            wechat_app_path=self.tmp / "WeChat.app",
            user_home=str(self.tmp),
            inspector=self._fake_inspector(version="4.1.15"),
            hw_overrides=base_hw,
            disk_overrides=base_disk,
            fda_probe_fn=lambda _h, _x: ("granted", "ok"),
            is_admin_override=True,
        )
        env_415 = pf_415["environment"]
        self.assertEqual(env_415["wechat_tier"], "4.15")
        self.assertEqual(env_415["wechat_route"], "B_wxkey_41")
        wx_item_415 = next(x for x in env_415["items"] if x["id"] == "wechat_version")
        self.assertIn("自动进入", wx_item_415["summary"])

        # 4.0~4.1.9 -> A_legacy_scan（警告提示更新微信或走后备路线，但不硬阻断）
        pf_40 = preflight_check(
            config_path=self.config_path,
            xwechat_root=self.xwechat_root,
            wechat_app_path=self.tmp / "WeChat.app",
            user_home=str(self.tmp),
            inspector=self._fake_inspector(version="4.0.8"),
            hw_overrides=base_hw,
            disk_overrides=base_disk,
            fda_probe_fn=lambda _h, _x: ("granted", "ok"),
            is_admin_override=True,
        )
        env_40 = pf_40["environment"]
        self.assertTrue(env_40["can_proceed"])
        self.assertFalse(env_40["mainline_b_available"])
        self.assertEqual(env_40["wechat_tier"], "4.0-4.1.9")
        self.assertEqual(env_40["wechat_route"], "A_legacy_scan")

        # 签名被篡改 -> can_proceed=False
        pf_tampered = preflight_check(
            config_path=self.config_path,
            xwechat_root=self.xwechat_root,
            wechat_app_path=self.tmp / "WeChat.app",
            user_home=str(self.tmp),
            inspector=self._fake_inspector(version="4.2.0", official=False, tampered=True),
            hw_overrides=base_hw,
            disk_overrides=base_disk,
            fda_probe_fn=lambda _h, _x: ("granted", "ok"),
            is_admin_override=True,
        )
        self.assertFalse(pf_tampered["environment"]["can_proceed"])
        sig_item = next(x for x in pf_tampered["environment"]["items"] if x["id"] == "wechat_signature")
        self.assertEqual(sig_item["badge"], "❌")
        self.assertTrue(sig_item["remedy"])

    def test_permissions_only_lists_real_needed_items_and_deep_links(self) -> None:
        # 尚未给完全磁盘访问、未开启 devtools、非管理员标准账户
        perm_denied = inspect_macos_permissions(
            user_home=str(self.tmp),
            xwechat_root=self.xwechat_root,
            lldb_info={"lldb_ready": True, "devtools_enabled": False},
            fda_probe_fn=lambda _h, _x: ("denied", "blocked"),
            is_admin_override=False,
        )
        self.assertFalse(perm_denied["can_proceed"])
        ids = [it["id"] for it in perm_denied["items"]]
        self.assertEqual(ids, ["full_disk_access", "developer_tools", "admin_auth"])

        # 严禁把代码未使用的「辅助功能」「自动化」列为待授权项
        titles = " ".join(it["title"] for it in perm_denied["items"])
        self.assertNotIn("辅助功能", titles)
        self.assertNotIn("自动化", titles)
        self.assertIn("不需要「辅助功能」或「自动化」", perm_denied["omitted_note"])

        for it in perm_denied["items"]:
            self.assertTrue(it["settings_url"].startswith("x-apple.systempreferences:"))

        # 授予完全磁盘访问后自动放行 can_proceed=True
        perm_granted = inspect_macos_permissions(
            user_home=str(self.tmp),
            xwechat_root=self.xwechat_root,
            lldb_info={"lldb_ready": True, "devtools_enabled": True},
            fda_probe_fn=lambda _h, _x: ("granted", "ok"),
            is_admin_override=True,
        )
        self.assertTrue(perm_granted["can_proceed"])
        self.assertTrue(perm_granted["all_green"])

    def test_copy_guardrail_no_crack_or_inject_terms_in_preflight(self) -> None:
        gb = 1024 ** 3
        pf = preflight_check(
            config_path=self.config_path,
            xwechat_root=self.xwechat_root,
            wechat_app_path=self.tmp / "WeChat.app",
            user_home=str(self.tmp),
            inspector=self._fake_inspector(version="4.2.1"),
            hw_overrides={
                "uname_machine": "arm64",
                "brand_string": "Apple M3",
                "running_under_rosetta": False,
                "has_arm64_hw": True,
                "macos_version": "15.0",
            },
            disk_overrides={"wechat_app_bytes_override": gb, "free_bytes_override": 20 * gb},
            fda_probe_fn=lambda _h, _x: ("granted", "ok"),
            is_admin_override=True,
        )
        serialized = json.dumps(pf["environment"], ensure_ascii=False) + json.dumps(pf["permissions"], ensure_ascii=False)
        self.assertNotIn("破解", serialized)
        self.assertNotIn("注入", serialized)
        self.assertNotIn("影子副本", serialized)
        self.assertNotIn("钥匙串", serialized)
        self.assertNotIn("SIP", serialized)
        self.assertIn("不会修改", serialized)

        # CLI key-check 文本模式同样无“破解/注入”
        env = dict(os.environ)
        env["WECHAT_KEY_OFFLINE_ONLY"] = "1"
        cli_proc = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "cli.py"), "key-check"],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        self.assertNotIn("破解", cli_proc.stdout)
        self.assertNotIn("注入", cli_proc.stdout)
        self.assertIn("软硬件环境预检", cli_proc.stdout)
        self.assertIn("macOS 权限准备状态", cli_proc.stdout)

    def test_swift_ui_sources_natural_chinese_copy_guardrail(self) -> None:
        app_dir = PROJECT_ROOT / "app"
        combined_swift = ""
        for swift_file in sorted(app_dir.glob("*.swift")):
            txt = swift_file.read_text(encoding="utf-8")
            self.assertNotIn("破解", txt, f"{swift_file.name} 不应包含'破解'")
            self.assertNotIn("注入", txt, f"{swift_file.name} 不应包含'注入'")
            combined_swift += "\n" + txt
        self.assertIn("只读取你自己电脑上的聊天记录", combined_swift)
        self.assertIn("不会修改、上传或删除任何数据", combined_swift)

    def test_swift_onboarding_state_machine_and_42_vs_415_confirm_offline(self) -> None:
        swift_src = self.tmp / "OnboardingSwiftTests.swift"
        swift_src.write_text(
            """
import Foundation

func check(_ ok: Bool, _ msg: String) {
    if !ok {
        fputs("ONBOARDING_SWIFT_FAIL: \\(msg)\\n", stderr)
        exit(1)
    }
}

@main
struct OnboardingSwiftRunner {
    static func mkPreflight(
        ver: String = "4.2.1",
        envCanProceed: Bool = true,
        mainlineB: Bool = true,
        permCanProceed: Bool = true,
        fdaGranted: Bool = true
    ) -> KeyPreflightResponse {
        let envRep = EnvironmentReport(
            overall_level: envCanProceed ? "ok" : "error",
            can_proceed: envCanProceed,
            mainline_b_available: mainlineB,
            wechat_tier: ver >= "4.2.0" ? "4.2+" : "4.15",
            wechat_route: ver >= "4.2.0" ? "B_wxkey_42" : "B_wxkey_41",
            items: [
                PreflightCheckItem(
                    id: "disk_space",
                    title: "隔离副本所需磁盘空间",
                    level: envCanProceed ? "ok" : "error",
                    badge: envCanProceed ? "✅" : "❌",
                    summary: envCanProceed ? "充足" : "不足",
                    remedy: envCanProceed ? "" : "请清理废纸篓腾出空间"
                )
            ]
        )
        let permRep = PermissionsReport(
            can_proceed: permCanProceed,
            all_green: permCanProceed,
            full_disk_access_granted: fdaGranted,
            lldb_ready: true,
            devtools_enabled: permCanProceed,
            is_admin: true,
            omitted_note: "无需辅助功能或自动化",
            items: []
        )
        return KeyPreflightResponse(
            status: "ok",
            config_exists: false,
            config_ready: false,
            config_detail: "unconfigured",
            configured_wxid: "",
            recommended_wxid: "wxid_demo",
            recommended_mode: ver >= "4.2.0" ? "lldb_42" : "lldb",
            recommended_wxkey_mode: ver >= "4.2.0" ? "wxkey_42" : "wxkey_41",
            wxkey_ready: mainlineB,
            wechat_running: true,
            wechat_app: WeChatAppStatus(
                installed: true,
                path: "/Applications/WeChat.app",
                version: ver,
                build: "280201",
                is_v4: true,
                is_4_1_10_plus: ver >= "4.1.10",
                is_4_2_plus: ver >= "4.2.0",
                signature_valid: true,
                signature_tampered: false,
                signature_detail: "OK"
            ),
            sip: SipStatus(sip_disabled: false, detail: "enabled"),
            lldb: LldbStatus(lldb_ready: true, detail: "ready"),
            environment: envRep,
            permissions: permRep,
            accounts: [AccountCandidate(myWxid: "wxid_demo", dbPath: "/tmp", dbCount: 12, latestActive: "2026-12-04")],
            external_cache_available: false,
            external_cache_sources: []
        )
    }

    static func main() {
        let sm = OnboardingStateMachine(initialStep: .preflight, chip: .appleSilicon)
        check(sm.currentStep == .preflight, "starts at preflight")
        check(!sm.canGoBack, "cannot go back from step 1")

        // 1. 环境预检不满足时拦截并给出人话提示，恢复后放行
        sm.updatePreflight(mkPreflight(envCanProceed: false))
        check(!sm.advanceFromPreflight(), "blocked when disk insufficient")
        check((sm.stepWarningMessage ?? "").contains("废纸篓"), "warning explains remedy")

        sm.updatePreflight(mkPreflight(envCanProceed: true, permCanProceed: false, fdaGranted: false))
        check(sm.stepWarningMessage == nil, "recheck clears preflight warning")
        check(sm.advanceFromPreflight(), "advances to permissions")
        check(sm.currentStep == .permissions, "at permissions")
        check(sm.canGoBack, "can go back from permissions")

        // 2. 权限未开启时拦截，授权后自动重检清除警告并放行
        check(!sm.advanceFromPermissions(), "blocked without FDA")
        check((sm.stepWarningMessage ?? "").contains("完全磁盘访问"), "explains FDA needed")
        sm.updatePreflight(mkPreflight(ver: "4.2.1", envCanProceed: true, mainlineB: true, permCanProceed: true, fdaGranted: true))
        check(sm.stepWarningMessage == nil, "auto-recheck clears permission warning")
        check(sm.advanceFromPermissions(), "advances to keyCapture")
        check(sm.currentStep == .keyCapture, "at keyCapture")

        // 3. 主线 B 可用且未失败前，绝不露出路线 A 兜底
        check(!sm.shouldExposeRouteAFallback, "route A hidden initially when B available")

        // 4. 微信 4.2 副本停在「进入微信」确认页 -> 显示醒目提示与倒计时；4.15 自动进 -> 不显示该确认页
        let t0: Double = 3_000_000.0
        sm.keyMachine.beginFlow(mode: .wxkey, timeoutSeconds: 180)
        check(!sm.canGoBack, "cannot go back while busy")
        sm.keyMachine.applyStatusEvent(WizardStatusFileEvent(
            phase: "waiting_relogin",
            message: "请点进入微信",
            timestamp: t0,
            timeout_seconds: 180,
            deadline_epoch: t0 + 180.0,
            wxkey_profile: "wxkey_42"
        ), nowEpoch: t0 + 10.0)
        check(sm.keyMachine.shouldShow42EnterWeChatPrompt, "4.2 shows Enter WeChat prompt")
        check(!sm.keyMachine.isAutoEntering415Shadow, "4.2 is not 4.15 auto-entering")

        // 切到 4.15 档位验证不显示 4.2 确认页
        sm.keyMachine.applyStatusEvent(WizardStatusFileEvent(
            phase: "waiting_relogin",
            message: "4.15 自动进",
            timestamp: t0,
            timeout_seconds: 180,
            deadline_epoch: t0 + 180.0,
            wxkey_profile: "wxkey_41"
        ), nowEpoch: t0 + 12.0)
        check(!sm.keyMachine.shouldShow42EnterWeChatPrompt, "4.15 hides 4.2 Enter WeChat prompt")
        check(sm.keyMachine.isAutoEntering415Shadow, "4.15 enters auto-reading shadow state")

        // 5. B 主线超时失败 -> 给人话原因，并露出路线 A 兜底按钮
        sm.keyMachine.finishProcess(
            exitCode: 2,
            response: KeySetupResponse(status: "error", error_code: "CAPTURE_TIMEOUT", error: "等待超时"),
            stderrText: ""
        )
        sm.recordKeyCaptureOutcome()
        check(sm.shouldExposeRouteAFallback, "route A fallback exposed after B timeout")
        check(sm.canGoBack, "can go back after failure")

        // 6. 重试 B 成功后，自动跳转到第 4 步「首次同步」
        sm.keyMachine.beginFlow(mode: .wxkey, timeoutSeconds: 180)
        sm.keyMachine.finishProcess(
            exitCode: 0,
            response: KeySetupResponse(
                status: "ok",
                requested_mode: "wxkey",
                effective_mode: "wxkey_42",
                source: "wxkey_42_shadow_copy_isolated",
                account: "wxid_demo",
                shadow_cleaned: true
            ),
            stderrText: ""
        )
        sm.recordKeyCaptureOutcome()
        check(sm.currentStep == .firstSync, "auto-advances to firstSync on key capture success")
        check(sm.syncStage.isBusy, "firstSync starts running")

        // 7. 首次同步失败可停留在第 4 步重试或回退；同步成功进入第 5 步「进入工作台」
        sm.finishFirstSync(ok: false, syncedCount: 0, rawError: "No space left on device")
        check(sm.currentStep == .firstSync, "stays on firstSync when sync fails")
        if case .failed(let err) = sm.syncStage {
            check(err.headline.contains("空间"), "friendly disk error headline")
            check(!err.nextStep.isEmpty, "friendly nextStep provided")
        } else {
            check(false, "expected failed syncStage")
        }
        check(sm.goBack() && sm.currentStep == .keyCapture, "can go back from failed sync")
        sm.beginFirstSync()
        sm.finishFirstSync(ok: true, syncedCount: 16, durationMs: 2500)
        check(sm.currentStep == .readyToEnter, "advances to readyToEnter on sync success")
        check(sm.goBack() && sm.currentStep == .firstSync, "can go back from readyToEnter")

        print("ONBOARDING_SWIFT_TESTS_OK")
    }
}
""",
            encoding="utf-8",
        )

        sdk_path = subprocess.check_output(["/usr/bin/xcrun", "--show-sdk-path"], text=True).strip()
        swiftc_path = subprocess.check_output(["/usr/bin/xcrun", "--find", "swiftc"], text=True).strip()
        swift_fe = Path(swiftc_path).parent / "swift-frontend"
        mc_dir = self.tmp / "swift_mc_onboard"
        mc_dir.mkdir(parents=True, exist_ok=True)
        obj_file = self.tmp / "onboard_swift.o"
        bin_file = self.tmp / "onboard_swift_bin"

        subprocess.run(
            [
                str(swift_fe),
                "-c",
                str(PROJECT_ROOT / "app/KeyWizardCore.swift"),
                str(swift_src),
                "-parse-as-library",
                "-whole-module-optimization",
                "-module-name",
                "OnboardingSwiftTests",
                "-sdk",
                sdk_path,
                "-target",
                "arm64-apple-macos11.0",
                "-module-cache-path",
                str(mc_dir),
                "-o",
                str(obj_file),
            ],
            check=True,
        )
        subprocess.run(
            [
                "/usr/bin/clang",
                str(obj_file),
                "-isysroot",
                sdk_path,
                "-target",
                "arm64-apple-macos11.0",
                f"-L{sdk_path}/usr/lib/swift",
                f"-L{Path(swiftc_path).parent.parent}/lib/swift/macosx",
                "-Wl,-rpath,/usr/lib/swift",
                "-framework",
                "Foundation",
                "-o",
                str(bin_file),
            ],
            check=True,
        )
        out = subprocess.run([str(bin_file)], capture_output=True, text=True, check=True)
        self.assertIn("ONBOARDING_SWIFT_TESTS_OK", out.stdout)


if __name__ == "__main__":
    unittest.main()
