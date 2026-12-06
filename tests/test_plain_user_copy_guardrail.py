#!/usr/bin/env python3
"""
用户可见文案零技术术语与安心承诺护栏测试：
1. 三篇用户使用教程（快速上手.md / 完整教程.md / 常见问题.md）严禁出现底层方案术语，且必须明确告知只读不改数据；
2. 原生开箱向导 OnboardingView.swift 与预检返回卡片严禁暴露底层技术词；
3. Web 前端向导、账号切换器、账号管理与设置页严禁向用户展示底层技术词。
"""
from __future__ import annotations

import json
import os
import re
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
    preflight_check,
)


FORBIDDEN_TUTORIAL_TERMS = [
    "SIP",
    "影子副本",
    "独立副本",
    "临时副本",
    "重签",
    "签名",
    "lldb",
    "钥匙串",
    "Keychain",
    "keychain",
    "解密",
    "HMAC",
    "wxid",
    "TeamIdentifier",
    "SQLCipher",
    "WAL",
    "cdhash",
    "TCC",
    "注入",
    "破解",
    "PBKDF2",
    "csrutil",
    "make_signing_cert",
    "xcode-select",
    "0600",
]

FORBIDDEN_UI_JARGON = [
    "SIP",
    "影子副本",
    "独立副本",
    "临时副本",
    "重签",
    "钥匙串",
    "Keychain",
    "解密",
    "HMAC",
    "TeamIdentifier",
    "SQLCipher",
    "cdhash",
    "TCC",
    "注入",
    "破解",
    "PBKDF2",
    "csrutil",
]


class TestPlainUserCopyGuardrail(unittest.TestCase):
    def test_all_three_tutorial_docs_are_reassuring_and_zero_jargon(self) -> None:
        tutorial_dir = PROJECT_ROOT / "docs" / "使用教程"
        expected_docs = ["快速上手.md", "完整教程.md", "常见问题.md"]
        for name in expected_docs:
            doc_path = tutorial_dir / name
            self.assertTrue(doc_path.is_file(), f"缺少教程文件: {doc_path}")
            content = doc_path.read_text(encoding="utf-8")
            for term in FORBIDDEN_TUTORIAL_TERMS:
                self.assertNotIn(
                    term,
                    content,
                    f"{name} 面向普通用户，不应出现技术方案词「{term}」",
                )
            self.assertTrue(
                ("不会修改" in content) or ("不会改动" in content),
                f"{name} 应明确包含不修改/不改动用户微信数据的安心说明",
            )

    def test_native_onboarding_swift_has_reassuring_promise_and_no_scheme_jargon(self) -> None:
        onboarding_txt = (PROJECT_ROOT / "app" / "OnboardingView.swift").read_text(encoding="utf-8")
        self.assertIn("只读取你自己电脑上的聊天记录，不会修改、上传或删除任何数据", onboarding_txt)
        for swift_name in ("OnboardingView.swift", "PermissionGuideOverlay.swift"):
            swift_path = PROJECT_ROOT / "app" / swift_name
            if not swift_path.is_file():
                continue
            swift_txt = swift_path.read_text(encoding="utf-8")
            for line_no, line in enumerate(swift_txt.splitlines(), 1):
                stripped = line.strip()
                if stripped.startswith("//"):
                    continue
                literals = re.findall(r'"([^"\\]*(?:\\.[^"\\]*)*)"', stripped)
                joined = " ".join(literals)
                for term in FORBIDDEN_UI_JARGON + ["签名"]:
                    self.assertNotIn(
                        term,
                        joined,
                        f"{swift_name}:{line_no} 字符串字面量不应出现「{term}」: {joined}",
                    )

    def test_preflight_cards_have_zero_jargon(self) -> None:
        prev = os.environ.get("WECHAT_KEY_OFFLINE_ONLY")
        os.environ["WECHAT_KEY_OFFLINE_ONLY"] = "1"
        try:
            with tempfile.TemporaryDirectory(prefix="copy_guard_") as tmp_s:
                tmp = Path(tmp_s)
                xroot = tmp / "xwechat_files"
                xroot.mkdir(parents=True, exist_ok=True)
                gb = 1024 ** 3
                pf = preflight_check(
                    config_path=tmp / "config.json",
                    xwechat_root=xroot,
                    wechat_app_path=tmp / "WeChat.app",
                    user_home=str(tmp),
                    inspector=lambda p: {
                        "installed": True,
                        "path": str(p),
                        "version": "4.2.1",
                        "build": "280201",
                        "identifier": OFFICIAL_WECHAT_IDENTIFIER,
                        "team_identifier": OFFICIAL_WECHAT_TEAM_ID,
                        "is_v4": True,
                        "is_4_1_10_plus": True,
                        "is_4_2_plus": True,
                        "signature_valid": True,
                        "signature_tampered": False,
                        "signature_detail": "官方正版",
                    },
                    hw_overrides={
                        "uname_machine": "arm64",
                        "brand_string": "Apple M3",
                        "running_under_rosetta": False,
                        "has_arm64_hw": True,
                        "macos_version": "15.1",
                    },
                    disk_overrides={"wechat_app_bytes_override": gb, "free_bytes_override": 25 * gb},
                    fda_probe_fn=lambda _h, _x: ("granted", "ok"),
                    is_admin_override=True,
                )
                blob = (
                    json.dumps(pf["environment"], ensure_ascii=False)
                    + json.dumps(pf["permissions"], ensure_ascii=False)
                    + json.dumps(pf.get("entry_gates") or {}, ensure_ascii=False)
                )
                for term in FORBIDDEN_UI_JARGON + ["签名"]:
                    self.assertNotIn(term, blob, f"预检卡片不应出现技术词「{term}」")
        finally:
            if prev is None:
                os.environ.pop("WECHAT_KEY_OFFLINE_ONLY", None)
            else:
                os.environ["WECHAT_KEY_OFFLINE_ONLY"] = prev

    def test_web_frontend_components_have_zero_jargon_in_copy(self) -> None:
        fe_root = PROJECT_ROOT / "web" / "frontend" / "src"
        for tsx_path in sorted(fe_root.rglob("*.tsx")):
            if "/test/" in str(tsx_path):
                continue
            txt = tsx_path.read_text(encoding="utf-8")
            for line_no, line in enumerate(txt.splitlines(), 1):
                stripped = line.strip()
                if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
                    continue
                if ".replace(" in stripped or "个性签名" in stripped:
                    continue
                for term in FORBIDDEN_UI_JARGON + ["签名"]:
                    self.assertNotIn(
                        term,
                        stripped,
                        f"{tsx_path.relative_to(PROJECT_ROOT)}:{line_no} 不应向用户展示「{term}」",
                    )


if __name__ == "__main__":
    unittest.main()
