#!/usr/bin/env python3
"""
开源完整版端到端冒烟与边界测试：
1. 验证取钥匙相关模块（modules.key_manager、vendor.wxkey、vendor.wcdb_key_tool）可正常 import 且离线护栏生效；
2. 验证 AI 默认处于关闭状态且不包含任何私有服务默认地址或凭据引用；
3. 验证 demo_data + web/server.py 在合成数据下完整跑通页面加载、会话列表、全文搜索、统计年报、朋友圈与 CSV 导出，且源数据库字节零修改；
4. 验证根目录 README.md 面向普通用户（不含底层方案黑话，包含只读不改承诺与免责说明）。
"""
from __future__ import annotations

import hashlib
import http.client
import importlib
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestOpenSourceSnapshotSmoke(unittest.TestCase):
    def setUp(self) -> None:
        self._prev_offline = os.environ.get("WECHAT_KEY_OFFLINE_ONLY")
        os.environ["WECHAT_KEY_OFFLINE_ONLY"] = "1"

    def tearDown(self) -> None:
        if self._prev_offline is None:
            os.environ.pop("WECHAT_KEY_OFFLINE_ONLY", None)
        else:
            os.environ["WECHAT_KEY_OFFLINE_ONLY"] = self._prev_offline

    def test_key_extraction_and_core_modules_import_cleanly(self) -> None:
        modules_to_check = (
            "cli",
            "decryptor",
            "parser",
            "exporter",
            "demo_data",
            "modules.key_manager",
            "modules.account_manager",
            "modules.sync_engine",
            "modules.ai_service",
            "modules.workbench_settings",
            "vendor.wxkey",
            "vendor.wxkey.kvcomm_image",
            "vendor.wxkey.shadow_workspace",
            "vendor.wxkey.wxkey_subprocess",
            "vendor.wcdb_key_tool",
            "vendor.wcdb_key_tool.wcdb_key_tool_macos",
            "web.server",
        )
        for mod_name in modules_to_check:
            mod = importlib.import_module(mod_name)
            self.assertIsNotNone(mod, f"无法导入模块: {mod_name}")

    def test_ai_defaults_are_disabled_and_empty(self) -> None:
        from modules.ai_service import (
            DEFAULT_KEY_REF,
            DEFAULT_MODEL,
            DEFAULT_ROOT_BASE,
            DEFAULT_SUB2API_BASE,
        )
        from modules.workbench_settings import DEFAULT_SETTINGS

        self.assertFalse(DEFAULT_SETTINGS["aiEnabled"])
        self.assertEqual(DEFAULT_SETTINGS["aiBaseUrl"], "")
        self.assertEqual(DEFAULT_SETTINGS["aiModel"], "")
        self.assertEqual(DEFAULT_SETTINGS["aiKeyRef"], "")
        self.assertEqual(DEFAULT_ROOT_BASE, "")
        self.assertEqual(DEFAULT_SUB2API_BASE, "")
        self.assertEqual(DEFAULT_MODEL, "")
        self.assertEqual(DEFAULT_KEY_REF, "")

    def test_demo_workspace_serves_full_workbench_and_keeps_source_dbs_untouched(self) -> None:
        import web.server as web_server
        from demo_data import create_demo_workspace

        old_api = web_server.API_INSTANCE
        old_cfg = web_server.CONFIG_PATH
        old_dec = web_server.DEC_DIR
        old_exp = web_server.EXPORTS_DIR

        with tempfile.TemporaryDirectory(prefix="oss_demo_smoke_") as tmp:
            ws = create_demo_workspace(Path(tmp))
            dec_dir = ws["decrypted_dir"]
            before_digests = {
                p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(dec_dir.glob("*.db"))
            }
            self.assertGreaterEqual(len(before_digests), 4)

            web_server.CONFIG_PATH = ws["config_path"]
            web_server.DEC_DIR = dec_dir
            web_server.EXPORTS_DIR = ws["exports_dir"]
            web_server.API_INSTANCE = web_server.WeChatAPIServer(
                config_path=ws["config_path"],
                base_decrypted_dir=dec_dir,
                base_exports_dir=ws["exports_dir"],
            )
            httpd = web_server.ThreadingHTTPServer(("127.0.0.1", 0), web_server.WeChatRequestHandler)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            port = httpd.server_port

            def request_json(method: str, path: str, body: dict | None = None):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                headers = {}
                payload = None
                if body is not None:
                    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
                    headers["Content-Type"] = "application/json"
                    headers["Origin"] = f"http://127.0.0.1:{port}"
                conn.request(method, path, body=payload, headers=headers)
                resp = conn.getresponse()
                raw = resp.read()
                conn.close()
                return resp.status, raw

            try:
                st, html_raw = request_json("GET", "/")
                self.assertEqual(st, 200)
                self.assertIn("微信数据工作台", html_raw.decode("utf-8"))

                st, sess_raw = request_json("GET", "/api/sessions")
                self.assertEqual(st, 200)
                sessions = json.loads(sess_raw)["sessions"]
                names = {s["display_name"] for s in sessions}
                self.assertIn("林晓", names)
                self.assertIn("周末观星交流群", names)

                st, search_raw = request_json("GET", "/api/messages/search?query=%E6%9C%9B%E8%BF%9C%E9%95%9C")
                self.assertEqual(st, 200)
                hits = json.loads(search_raw)["items"]
                self.assertEqual(len(hits), 1)
                self.assertIn("双筒望远镜", hits[0]["content"])

                st, ov_raw = request_json("GET", "/api/analytics/overview")
                self.assertEqual(st, 200)
                self.assertGreaterEqual(json.loads(ov_raw)["total_messages"], 5)

                st, mom_raw = request_json("GET", "/api/moments")
                self.assertEqual(st, 200)
                self.assertEqual(json.loads(mom_raw)["total"], 2)

                st, exp_raw = request_json("POST", "/api/export", {"talker": "wxid_lin", "format": "csv"})
                self.assertEqual(st, 200)
                exp_info = json.loads(exp_raw)
                csv_file = ws["exports_dir"] / exp_info["file_name"]
                self.assertTrue(csv_file.is_file())
                self.assertIn("双筒望远镜", csv_file.read_text(encoding="utf-8-sig"))

                after_digests = {
                    p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in sorted(dec_dir.glob("*.db"))
                }
                self.assertEqual(before_digests, after_digests)
            finally:
                httpd.shutdown()
                thread.join(timeout=3)
                httpd.server_close()
                web_server.API_INSTANCE = old_api
                web_server.CONFIG_PATH = old_cfg
                web_server.DEC_DIR = old_dec
                web_server.EXPORTS_DIR = old_exp

    def test_readme_is_non_technical_and_contains_required_sections(self) -> None:
        readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
        for required_phrase in (
            "适用系统",
            "右键点击",
            "完全磁盘访问权限",
            "进入微信",
            "隐私承诺",
            "风险与免责",
            "MIT",
        ):
            self.assertIn(required_phrase, readme, f"README 缺少关键要素: {required_phrase}")
        for jargon in ("影子副本", "重签", "lldb", "SQLCipher", "HMAC", "PBKDF2", "csrutil"):
            self.assertNotIn(jargon, readme, f"README 面向普通用户，不应出现技术术语: {jargon}")
        # SIP：正文只允许以“默认不用关 / 这不是关”的口径出现；关 SIP 的老办法只能放在折叠的「旧版本兜底」里，并写明默认不需要。
        self.assertIn("默认不用关 SIP", readme)
        legacy_start = readme.find("<summary>旧版本兜底（一般用不到）</summary>")
        self.assertGreater(legacy_start, 0, "关 SIP 说明必须收进「旧版本兜底（一般用不到）」折叠段")
        legacy_end = readme.find("</details>", legacy_start)
        self.assertGreater(legacy_end, legacy_start)
        self.assertIn("默认不需要关 SIP", readme[legacy_start:legacy_end])
        outside = readme[:legacy_start] + readme[legacy_end:]
        idx = outside.find("SIP")
        while idx != -1:
            self.assertIn(outside[max(0, idx - 4):idx], ("不用关 ", "不是关 "), "README 正文提到 SIP 只能是“不用关/不是关”")
            idx = outside.find("SIP", idx + 3)


if __name__ == "__main__":
    unittest.main()
