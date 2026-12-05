#!/usr/bin/env python3
"""
第二条取钥匙路径 (wxkey 免关 SIP 影子副本 + 容器克隆) 离线集成与回滚单元测试
全程启用 WECHAT_KEY_OFFLINE_ONLY=1，使用合成加密数据库与沙盒模拟客户端，绝不接触真实微信进程。
"""
from __future__ import annotations

import hashlib
import json
import os
import plistlib
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.key_manager import (
    OFFICIAL_WECHAT_IDENTIFIER,
    OFFICIAL_WECHAT_TEAM_ID,
    derive_image_keys_offline,
    preflight_check,
    resolve_wxkey_mode,
    setup_key_and_sync,
)
from tests.test_key_manager import build_synthetic_encrypted_wcdb
from vendor.wcdb_key_tool import wcdb_key_tool_macos as wcdb_tool
from vendor.wxkey.shadow_workspace import SHADOW_APP_NAME, SHADOW_HOME_NAME
from vendor.wxkey.wxkey_subprocess import HELPER_BIN, select_wxkey_profile


class TestWxkeyIntegrationOffline(unittest.TestCase):
    MASTER_KEY_A = "c1d2" * 16
    MASTER_KEY_B = "9988" * 16
    FAKE_WXID_DIR = "wxid_u2_7a6b"
    FAKE_BASE_WXID = "wxid_u2"
    FAKE_UIN_INT = 3665544332
    FAKE_XOR_KEY = 0x5C

    def setUp(self) -> None:
        self._prev_offline = os.environ.get("WECHAT_KEY_OFFLINE_ONLY")
        os.environ["WECHAT_KEY_OFFLINE_ONLY"] = "1"
        self.tmp_obj = tempfile.TemporaryDirectory(prefix="wxkey_unit_")
        self.tmp = Path(self.tmp_obj.name)

        # 标准容器路径结构 .../Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/<wxid>
        self.user_home = self.tmp / "mock_home"
        self.docs_dir = self.user_home / "Library/Containers/com.tencent.xinWeChat/Data/Documents"
        self.xwechat_root = self.docs_dir / "xwechat_files"
        self.acct_dir = self.xwechat_root / self.FAKE_WXID_DIR
        self.db_storage = self.acct_dir / "db_storage"
        self.shadow_root = self.user_home / "Library/Application Support/local-wechat-extractor/wxkey-shadow"

        self.salt_contact = bytes.fromhex("11223344556677889900aabbccddeeff")
        self.salt_session = bytes.fromhex("ffeeddccbbaa00998877665544332211")
        self.salt_fav = bytes.fromhex("0123456789abcdef0123456789abcdef")

        self.enc_contact = build_synthetic_encrypted_wcdb(
            self.db_storage / "contact/contact.db",
            self.MASTER_KEY_A,
            self.salt_contact,
            "wxkey_contact_ok",
        )
        self.enc_session = build_synthetic_encrypted_wcdb(
            self.db_storage / "session/session.db",
            self.MASTER_KEY_A,
            self.salt_session,
            "wxkey_session_ok",
        )
        self.enc_fav = build_synthetic_encrypted_wcdb(
            self.db_storage / "favorite/favorite.db",
            self.MASTER_KEY_A,
            self.salt_fav,
            "wxkey_fav_ok",
        )

        # 放入大目录噪声与 .factory 修复备份旧库，验证按需克隆跳过大目录且跳过 .factory
        (self.acct_dir / "msg/video").mkdir(parents=True, exist_ok=True)
        (self.acct_dir / "msg/video/huge_dummy.mp4").write_bytes(b"X" * 128)
        (self.acct_dir / "cache/tmp_blob").mkdir(parents=True, exist_ok=True)
        (self.docs_dir / "app_data/log").mkdir(parents=True, exist_ok=True)
        (self.docs_dir / "app_data/log/old.log").write_text("log", encoding="utf-8")
        (self.docs_dir / "app_data/login_meta").mkdir(parents=True, exist_ok=True)
        (self.docs_dir / "app_data/login_meta/session.bin").write_bytes(b"login_state_ok")

        stale_factory_db = self.db_storage / "contact/contact.db.factory/1700000000/contact.db"
        build_synthetic_encrypted_wcdb(
            stale_factory_db,
            "dd" * 32,
            bytes.fromhex("aaaaaaaaaaaaaaaa5555555555555555"),
            "factory_backup_ignored",
        )

        self.config_path = self.tmp / "config.json"
        self.decrypted_dir = self.tmp / "decrypted"

    def tearDown(self) -> None:
        if self._prev_offline is None:
            os.environ.pop("WECHAT_KEY_OFFLINE_ONLY", None)
        else:
            os.environ["WECHAT_KEY_OFFLINE_ONLY"] = self._prev_offline
        self.tmp_obj.cleanup()

    def _create_mock_official_wechat(self, app_path: Path, version: str, with_nested_plugin: bool = False) -> None:
        macos_dir = app_path / "Contents/MacOS"
        macos_dir.mkdir(parents=True, exist_ok=True)
        c_src = self.tmp / f"mock_bin_{version}.c"
        c_src.write_text("int main(void) { return 0; }\n", encoding="utf-8")
        exe_path = macos_dir / "WeChat"
        subprocess.run(
            ["/usr/bin/clang", "-target", "arm64-apple-macos11.0", str(c_src), "-o", str(exe_path)],
            check=True,
        )
        if with_nested_plugin:
            plugin_dir = app_path / "Contents/Frameworks/vlc_plugins"
            plugin_dir.mkdir(parents=True, exist_ok=True)
            p_src = self.tmp / "plugin.c"
            p_src.write_text("int plugin_entry(void) { return 1; }\n", encoding="utf-8")
            plugin_dylib = plugin_dir / "librtp_mpeg4_plugin.dylib"
            subprocess.run(
                ["/usr/bin/clang", "-dynamiclib", "-target", "arm64-apple-macos11.0", str(p_src), "-o", str(plugin_dylib)],
                check=True,
            )
            subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(plugin_dylib)], capture_output=True, check=True)

        (app_path / "Contents/Info.plist").write_bytes(
            plistlib.dumps(
                {
                    "CFBundleIdentifier": OFFICIAL_WECHAT_IDENTIFIER,
                    "CFBundleExecutable": "WeChat",
                    "CFBundleShortVersionString": version,
                    "CFBundleVersion": "280001",
                }
            )
        )
        orig_ent = self.tmp / f"orig_ent_{version}.plist"
        orig_ent.write_bytes(
            plistlib.dumps(
                {
                    "com.apple.developer.team-identifier": OFFICIAL_WECHAT_TEAM_ID,
                    "com.apple.security.app-sandbox": True,
                }
            )
        )
        subprocess.run(
            ["/usr/bin/codesign", "--force", "--deep", "--sign", "-", "--entitlements", str(orig_ent), str(app_path)],
            capture_output=True,
            check=True,
        )

    @staticmethod
    def _read_entitlements(app_path: Path) -> dict:
        proc = subprocess.run(
            ["/usr/bin/codesign", "-d", "--entitlements", "-", "--xml", str(app_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        out = proc.stdout or ""
        idx = out.find("<?xml")
        return plistlib.loads(out[idx:].encode("utf-8")) if idx >= 0 else {}

    def _mock_inspector(self, app_path: Path) -> dict:
        p = Path(app_path)
        pl = plistlib.loads((p / "Contents/Info.plist").read_bytes())
        ver = str(pl.get("CFBundleShortVersionString") or "")
        ent = self._read_entitlements(p)
        is_official = (
            ent.get("com.apple.developer.team-identifier") == OFFICIAL_WECHAT_TEAM_ID
            and not ent.get("com.apple.security.get-task-allow", False)
        )
        return {
            "installed": True,
            "path": str(p),
            "version": ver,
            "build": str(pl.get("CFBundleVersion") or ""),
            "identifier": OFFICIAL_WECHAT_IDENTIFIER,
            "team_identifier": OFFICIAL_WECHAT_TEAM_ID if is_official else "adhoc",
            "is_v4": True,
            "is_4_1_10_plus": True,
            "is_4_2_plus": ver.startswith("4.2") or ver.startswith("4.3"),
            "signature_valid": is_official,
            "signature_tampered": not is_official,
            "signature_detail": (
                f"腾讯官方原版签名完好 (TeamIdentifier={OFFICIAL_WECHAT_TEAM_ID})"
                if is_official
                else "检测到非官方签名"
            ),
        }

    def test_arm64_helper_binary_built_and_passes_selftest(self) -> None:
        helper_bin = HELPER_BIN
        if not helper_bin.is_file():
            helper_bin = self.tmp / "wxkey_crypto_helper"
            build_script = HELPER_BIN.parent / "build_wxkey.sh"
            subprocess.run(["/bin/bash", str(build_script), str(helper_bin)], capture_output=True, text=True, check=True)
        self.assertTrue(helper_bin.is_file(), f"缺少编译产物: {helper_bin}")
        arch_out = subprocess.check_output(["/usr/bin/lipo", "-archs", str(helper_bin)], text=True).strip()
        self.assertIn("arm64", arch_out)
        self_test = subprocess.run([str(helper_bin), "--self-test"], capture_output=True, text=True, check=True)
        self.assertIn("WXKEY_ARM64_HELPER_OK", self_test.stdout)

    def test_version_detection_auto_selects_41_and_42(self) -> None:
        self.assertEqual(resolve_wxkey_mode({"installed": True, "version": "4.1.10"}), "wxkey_41")
        self.assertEqual(resolve_wxkey_mode({"installed": True, "version": "4.1.15"}), "wxkey_41")
        self.assertEqual(resolve_wxkey_mode({"installed": False, "version": ""}), "wxkey_41")
        self.assertEqual(resolve_wxkey_mode({"installed": True, "version": "4.2.0"}), "wxkey_42")
        self.assertEqual(resolve_wxkey_mode({"installed": True, "version": "4.2.4"}), "wxkey_42")
        self.assertEqual(resolve_wxkey_mode({"installed": True, "version": "4.3.1"}), "wxkey_42")

        p41 = select_wxkey_profile("4.1.15")
        self.assertEqual(p41["profile"], "wxkey_41")
        self.assertTrue(p41["stop_on_first_master"])

        p42 = select_wxkey_profile("4.2.0")
        self.assertEqual(p42["profile"], "wxkey_42")
        self.assertTrue(p42["require_shadow_home"])
        self.assertFalse(p42["stop_on_first_master"])

    def test_wxkey_41_auto_route_shadow_clone_config_0600_and_sync(self) -> None:
        mock_app = self.tmp / "OfficialWeChat4115.app"
        self._create_mock_official_wechat(mock_app, "4.1.15")
        orig_exe_stat = (mock_app / "Contents/MacOS/WeChat").stat()

        # 预置旧配置与残留脏影子文件，验证 .bak 备份及启动前自动清理
        self.config_path.write_text(json.dumps({"preserveMe": True}), encoding="utf-8")
        stale_dir = self.shadow_root / SHADOW_HOME_NAME
        stale_dir.mkdir(parents=True, exist_ok=True)
        (stale_dir / "stale.txt").write_text("stale", encoding="utf-8")

        captured_observations: dict = {}

        def _mock_41_capture(shadow_app: Path, shadow_home: Path | None, prof: dict) -> list[str]:
            captured_observations["profile"] = prof["profile"]
            captured_observations["shadow_app_exists"] = shadow_app.is_dir()
            shadow_ent = self._read_entitlements(shadow_app)
            captured_observations["shadow_get_task_allow"] = shadow_ent.get("com.apple.security.get-task-allow")
            captured_observations["shadow_has_sandbox"] = "com.apple.security.app-sandbox" in shadow_ent
            # 原版客户端在取钥进行中也必须 100% 保持官方原样未变
            captured_observations["official_untouched_midflight"] = self._mock_inspector(mock_app)["signature_valid"]

            assert shadow_home is not None
            cloned_acct = shadow_home / "Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files" / self.FAKE_WXID_DIR
            captured_observations["cloned_db_exists"] = (cloned_acct / "db_storage/contact/contact.db").is_file()
            captured_observations["skipped_msg"] = not (cloned_acct / "msg").exists()
            captured_observations["skipped_cache"] = not (cloned_acct / "cache").exists()
            captured_observations["skipped_app_log"] = not (
                shadow_home / "Library/Containers/com.tencent.xinWeChat/Data/Documents/app_data/log"
            ).exists()
            captured_observations["kept_login_meta"] = (
                shadow_home / "Library/Containers/com.tencent.xinWeChat/Data/Documents/app_data/login_meta/session.bin"
            ).is_file()
            captured_observations["docs_symlink"] = (shadow_home / "Documents").is_symlink()
            return [self.MASTER_KEY_A]

        status_file = self.tmp / "wxkey_41_status.json"
        history: list[str] = []
        res = setup_key_and_sync(
            mode="wxkey",
            config_path=self.config_path,
            decrypted_dir=self.decrypted_dir,
            xwechat_root=self.xwechat_root,
            wechat_app_path=mock_app,
            shadow_root=self.shadow_root,
            user_home=str(self.user_home),
            status_file=status_file,
            inspector=self._mock_inspector,
            wxkey_candidate_provider=_mock_41_capture,
            state_history_out=history,
        )

        # 1. 验证自动选路 4.1.10+ -> wxkey_41 与隔离环境不变量
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["requested_mode"], "wxkey")
        self.assertEqual(res["effective_mode"], "wxkey_41")
        self.assertTrue(res["shadow_cleaned"])
        self.assertEqual(captured_observations["profile"], "wxkey_41")
        self.assertTrue(captured_observations["shadow_get_task_allow"])
        self.assertFalse(captured_observations["shadow_has_sandbox"])
        self.assertTrue(captured_observations["official_untouched_midflight"])
        self.assertTrue(captured_observations["cloned_db_exists"])
        self.assertTrue(captured_observations["skipped_msg"])
        self.assertTrue(captured_observations["skipped_cache"])
        self.assertTrue(captured_observations["skipped_app_log"])
        self.assertTrue(captured_observations["kept_login_meta"])
        self.assertTrue(captured_observations["docs_symlink"])

        # 2. 验证结束后影子副本与克隆目录已彻底销毁，原版 App inode/mtime/签名零变动
        self.assertFalse((self.shadow_root / SHADOW_APP_NAME).exists())
        self.assertFalse((self.shadow_root / SHADOW_HOME_NAME).exists())
        after_exe_stat = (mock_app / "Contents/MacOS/WeChat").stat()
        self.assertEqual(orig_exe_stat.st_ino, after_exe_stat.st_ino)
        self.assertTrue(self._mock_inspector(mock_app)["signature_valid"])
        self.assertEqual(history[-1], "cleaned_verified")

        # 3. 验证 config.json 0600 权限、.bak 原件备份及 SyncEngine 解密三库可读（.factory 已自动跳过）
        self.assertEqual(res["salt_key_count"], 3)
        self.assertEqual(res["sync"]["synced_count"], 3)
        self.assertEqual(stat.S_IMODE(self.config_path.stat().st_mode), 0o600)
        self.assertTrue(self.config_path.with_name("config.json.bak").is_file())
        cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(cfg["decryptKey"], self.MASTER_KEY_A)
        self.assertTrue(cfg["preserveMe"])

        for db_name, marker in (
            ("contact.db", "wxkey_contact_ok"),
            ("session.db", "wxkey_session_ok"),
            ("favorite.db", "wxkey_fav_ok"),
        ):
            with sqlite3.connect(self.decrypted_dir / db_name) as conn:
                val = conn.execute("SELECT note FROM test_records ORDER BY id ASC").fetchone()[0]
            self.assertEqual(val, marker)

        # 4. 验证返回值与状态文件零明文密钥泄露
        for text_blob in (json.dumps(res, ensure_ascii=False), status_file.read_text(encoding="utf-8")):
            self.assertNotIn(self.MASTER_KEY_A[:8], text_blob)
            self.assertNotIn(self.enc_contact[:8], text_blob)

    def test_wxkey_42_auto_route_multi_master_and_plugin_retry(self) -> None:
        mock_app = self.tmp / "OfficialWeChat422.app"
        self._create_mock_official_wechat(mock_app, "4.2.2", with_nested_plugin=True)

        # 新增由第二把主密码加密的 sns.db，验证 4.2+ 多主密码全分片收敛
        salt_sns = bytes.fromhex("2233445566778899aabbccddeeff0011")
        enc_sns = build_synthetic_encrypted_wcdb(
            self.db_storage / "sns/sns.db",
            self.MASTER_KEY_B,
            salt_sns,
            "wxkey_42_sns_multi_ok",
        )

        # 模拟第一次 codesign --deep 遇到 vlc_plugins signature in use，验证自动移除嵌套插件签名重试成功
        deep_attempts = 0
        real_runner = subprocess.run

        def _plugin_retry_runner(cmd: list[str]) -> subprocess.CompletedProcess:
            nonlocal deep_attempts
            if "/usr/bin/codesign" in cmd and "--deep" in cmd and "--sign" in cmd:
                deep_attempts += 1
                if deep_attempts == 1:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="librtp_mpeg4_plugin.dylib: signature in use")
            return real_runner(cmd, capture_output=True, text=True, check=False)

        history: list[str] = []
        res = setup_key_and_sync(
            mode="wxkey",
            config_path=self.config_path,
            decrypted_dir=self.decrypted_dir,
            xwechat_root=self.xwechat_root,
            wechat_app_path=mock_app,
            shadow_root=self.shadow_root,
            user_home=str(self.user_home),
            inspector=self._mock_inspector,
            cmd_runner=_plugin_retry_runner,
            wxkey_candidate_provider=lambda _app, _home, _prof: [self.MASTER_KEY_A, self.MASTER_KEY_B],
            state_history_out=history,
        )

        self.assertGreaterEqual(deep_attempts, 2)
        self.assertEqual(res["effective_mode"], "wxkey_42")
        self.assertEqual(res["salt_key_count"], 4)
        self.assertEqual(res["sync"]["synced_count"], 4)
        self.assertEqual(
            history,
            [
                "idle",
                "verifying_official_app",
                "cleaning_stale_shadow",
                "staging_shadow_app",
                "cloning_shadow_home",
                "capturing_keys",
                "cleaning_shadow",
                "cleaned_verified",
            ],
        )
        with sqlite3.connect(self.decrypted_dir / "sns.db") as conn:
            note = conn.execute("SELECT note FROM test_records ORDER BY id ASC").fetchone()[0]
        self.assertEqual(note, "wxkey_42_sns_multi_ok")
        self.assertNotIn(enc_sns[:8], json.dumps(res, ensure_ascii=False))

    def test_real_subprocess_pipe_fd_ipc_and_no_password_or_disk_key_storage(self) -> None:
        # 1. 静态代码审计：确认 vendor/wxkey 中彻底不存在存密码进钥匙串或写 ~/.config/wxcli 的代码
        wxkey_dir = PROJECT_ROOT / "vendor" / "wxkey"
        forbidden_tokens = [
            "r266.wx-mcp.sudo",
            "add-generic-password",
            "find-generic-password",
            ".config/wxcli",
            "sudo -S",
        ]
        for src_file in wxkey_dir.iterdir():
            if src_file.suffix in (".py", ".c", ".sh"):
                txt = src_file.read_text(encoding="utf-8")
                for tok in forbidden_tokens:
                    self.assertNotIn(tok, txt, f"{src_file.name} 中不应出现残留敏感调用: {tok}")

        # 2. 验证拒绝将密钥写入标准输出/标准错误 (fd <= 2)
        script = str(wxkey_dir / "wxkey_subprocess.py")
        bad_fd_proc = subprocess.run(
            [sys.executable, script, "--account-root", str(self.acct_dir), "--result-fd", "1"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(bad_fd_proc.returncode, 2)

        # 3. 真实拉起子进程通过匿名管道 (--result-fd) 端到端走完克隆、校验、回传与清理
        mock_app = self.tmp / "SubprocWeChat42.app"
        self._create_mock_official_wechat(mock_app, "4.2.1")
        status_file = self.tmp / "subproc_status.json"

        res_r, res_w = os.pipe()
        mock_r, mock_w = os.pipe()
        with os.fdopen(mock_w, "w", encoding="utf-8") as m_in:
            m_in.write(json.dumps([self.MASTER_KEY_A]))

        env = dict(os.environ)
        env["WECHAT_KEY_OFFLINE_ONLY"] = "1"
        child = subprocess.Popen(
            [
                sys.executable,
                script,
                "--account-root",
                str(self.acct_dir),
                "--wechat-app",
                str(mock_app),
                "--shadow-root",
                str(self.shadow_root),
                "--user-home",
                str(self.user_home),
                "--profile",
                "auto",
                "--status-file",
                str(status_file),
                "--result-fd",
                str(res_w),
                "--mock-candidates-fd",
                str(mock_r),
                "--sandbox-unverified-app",
            ],
            pass_fds=(res_w, mock_r),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        os.close(res_w)
        os.close(mock_r)

        chunks = []
        while True:
            buf = os.read(res_r, 16384)
            if not buf:
                break
            chunks.append(buf)
        os.close(res_r)

        out_str, err_str = child.communicate(timeout=30)
        self.assertEqual(child.returncode, 0, f"子进程异常退出: {err_str}")

        pipe_json = json.loads(b"".join(chunks).decode("utf-8"))
        self.assertEqual(pipe_json["status"], "ok")
        self.assertEqual(pipe_json["wxkey_profile"], "wxkey_42")
        self.assertEqual(pipe_json["covered_salts"], 3)

        # 子进程 stdout / stderr / 状态文件绝不含任何密钥片段，且影子目录已清空
        for stream_txt in (out_str, err_str, status_file.read_text(encoding="utf-8")):
            self.assertNotIn(self.MASTER_KEY_A[:8], stream_txt)
            self.assertNotIn(self.enc_contact[:8], stream_txt)
        self.assertEqual(list(self.shadow_root.iterdir()), [])

    def test_rollback_cleanup_on_every_failure_and_symlink_guard(self) -> None:
        mock_app = self.tmp / "RollbackWeChat42.app"
        self._create_mock_official_wechat(mock_app, "4.2.0")
        real_runner = subprocess.run

        def _failing_runner(fail_step: str):
            def _run(cmd: list[str]) -> subprocess.CompletedProcess:
                joined = " ".join(cmd)
                if fail_step == "cp_app" and "/bin/cp" in cmd and SHADOW_APP_NAME in joined:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="mock cp app error")
                if fail_step == "xattr" and "/usr/bin/xattr" in cmd:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="mock xattr error")
                if fail_step == "codesign_top" and "--entitlements" in cmd and "--sign" in cmd:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="mock top codesign error")
                if fail_step == "clone_docs" and "/bin/cp" in cmd and SHADOW_HOME_NAME in joined:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="mock clone docs error")
                return real_runner(cmd, capture_output=True, text=True, check=False)

            return _run

        for step_name in ("cp_app", "codesign_top", "clone_docs"):
            hist: list[str] = []
            with self.assertRaises(RuntimeError, msg=f"{step_name} 应当抛错并清理回滚"):
                setup_key_and_sync(
                    mode="wxkey",
                    config_path=self.config_path,
                    decrypted_dir=self.decrypted_dir,
                    xwechat_root=self.xwechat_root,
                    wechat_app_path=mock_app,
                    shadow_root=self.shadow_root,
                    user_home=str(self.user_home),
                    inspector=self._mock_inspector,
                    cmd_runner=_failing_runner(step_name),
                    wxkey_candidate_provider=lambda _a, _h, _p: [self.MASTER_KEY_A],
                    state_history_out=hist,
                )
            self.assertEqual(hist[-1], "cleaned_verified")
            self.assertEqual(list(self.shadow_root.iterdir()), [])
            self.assertTrue(self._mock_inspector(mock_app)["signature_valid"])

        # xattr 容错核验（280276a：微信 4.2 WeChatAppEx 只读文件导致 xattr -cr 报错时先 chmod u+w 并容错回退，不阻断取钥）
        xattr_cmds: list[list[str]] = []

        def _xattr_tolerant_runner(cmd: list[str]) -> subprocess.CompletedProcess:
            if "/bin/chmod" in cmd or "/usr/bin/xattr" in cmd:
                xattr_cmds.append(list(cmd))
            if "/usr/bin/xattr" in cmd:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Permission denied")
            return real_runner(cmd, capture_output=True, text=True, check=False)

        xattr_cfg = self.tmp / "xattr_tolerant_config.json"
        hist_xattr: list[str] = []
        res_xattr = setup_key_and_sync(
            mode="wxkey",
            config_path=xattr_cfg,
            decrypted_dir=self.tmp / "xattr_tolerant_dec",
            xwechat_root=self.xwechat_root,
            wechat_app_path=mock_app,
            shadow_root=self.shadow_root,
            user_home=str(self.user_home),
            inspector=self._mock_inspector,
            cmd_runner=_xattr_tolerant_runner,
            wxkey_candidate_provider=lambda _a, _h, _p: [self.MASTER_KEY_A],
            state_history_out=hist_xattr,
        )
        self.assertEqual(res_xattr["status"], "ok")
        self.assertEqual(hist_xattr[-1], "cleaned_verified")
        self.assertTrue(any("/bin/chmod" in c and "u+w" in c for c in xattr_cmds))
        self.assertTrue(any("/usr/bin/xattr" in c and "-d" in c for c in xattr_cmds))
        self.assertEqual(list(self.shadow_root.iterdir()), [])

        # 超时回滚清理核验
        timeout_st = self.tmp / "wxkey_timeout.json"
        hist_to: list[str] = []
        with self.assertRaises(wcdb_tool.CaptureTimeoutError):
            setup_key_and_sync(
                mode="wxkey",
                config_path=self.config_path,
                decrypted_dir=self.decrypted_dir,
                xwechat_root=self.xwechat_root,
                wechat_app_path=mock_app,
                shadow_root=self.shadow_root,
                user_home=str(self.user_home),
                status_file=timeout_st,
                inspector=self._mock_inspector,
                wxkey_candidate_provider=lambda _a, _h, _p: [],
                state_history_out=hist_to,
            )
        self.assertEqual(hist_to[-1], "cleaned_verified")
        self.assertEqual(list(self.shadow_root.iterdir()), [])
        st_data = json.loads(timeout_st.read_text(encoding="utf-8"))
        self.assertEqual(st_data["phase"], "timeout")
        self.assertTrue(st_data["shadow_cleaned"])

        # HMAC 不匹配时清理回滚且不落盘 config.json
        with self.assertRaises(RuntimeError):
            setup_key_and_sync(
                mode="wxkey",
                config_path=self.config_path,
                decrypted_dir=self.decrypted_dir,
                xwechat_root=self.xwechat_root,
                wechat_app_path=mock_app,
                shadow_root=self.shadow_root,
                user_home=str(self.user_home),
                inspector=self._mock_inspector,
                wxkey_candidate_provider=lambda _a, _h, _p: ["ee" * 32],
            )
        self.assertFalse(self.config_path.exists())
        self.assertEqual(list(self.shadow_root.iterdir()), [])

        # 符号链接逃逸拦截核验
        real_outside = self.tmp / "outside_target"
        real_outside.mkdir(parents=True, exist_ok=True)
        symlink_shadow = self.tmp / "symlink_shadow_root"
        os.symlink(str(real_outside), str(symlink_shadow))
        with self.assertRaises(PermissionError):
            setup_key_and_sync(
                mode="wxkey",
                config_path=self.config_path,
                decrypted_dir=self.decrypted_dir,
                xwechat_root=self.xwechat_root,
                wechat_app_path=mock_app,
                shadow_root=symlink_shadow,
                user_home=str(self.user_home),
                inspector=self._mock_inspector,
                wxkey_candidate_provider=lambda _a, _h, _p: [self.MASTER_KEY_A],
            )

    def test_kvcomm_offline_image_key_derivation_via_arm64_helper(self) -> None:
        kv_dir = self.docs_dir / "app_data/net/kvcomm"
        kv_dir.mkdir(parents=True, exist_ok=True)
        (kv_dir / f"key_{self.FAKE_UIN_INT}_1700000001.statistic").write_bytes(b"stat")
        (kv_dir / "key_10000001_1700000001.statistic").write_bytes(b"noise")

        expected_aes = hashlib.md5(f"{self.FAKE_UIN_INT}{self.FAKE_BASE_WXID}".encode()).hexdigest()[:16]
        jpg_block = b"\xff\xd8\xff\xe0" + (b"\x42" * 12)
        enc_block = (
            Cipher(algorithms.AES(expected_aes.encode("ascii")), modes.ECB(), backend=default_backend())
            .encryptor()
            .update(jpg_block)
        )
        v4_hdr = struct.pack("<6sLLx", b"\x07\x08V2\x08\x07", 16, 2)
        tail = bytes([0xFF ^ self.FAKE_XOR_KEY, 0xD9 ^ self.FAKE_XOR_KEY])
        sample_dat = self.acct_dir / "msg/attach/chat1/2026-12/Img/thumb_t.dat"
        sample_dat.parent.mkdir(parents=True, exist_ok=True)
        sample_dat.write_bytes(v4_hdr + enc_block + (b"\x10" * 16) + tail)

        img_res = derive_image_keys_offline(self.xwechat_root, self.FAKE_WXID_DIR)
        self.assertTrue(img_res["imageAesDerived"])
        self.assertEqual(img_res["imageAesKey"], expected_aes)
        self.assertTrue(img_res["imageXorDerived"])
        self.assertEqual(img_res["imageXorKey"], self.FAKE_XOR_KEY)

    def test_swift_wxkey_routing_and_state_machine_arm64(self) -> None:
        mock_app = self.tmp / "PreflightWeChat42.app"
        self._create_mock_official_wechat(mock_app, "4.2.3")
        pf = preflight_check(
            config_path=self.config_path,
            xwechat_root=self.xwechat_root,
            wechat_app_path=mock_app,
            user_home=str(self.user_home),
            inspector=self._mock_inspector,
        )
        self.assertEqual(pf["recommended_wxkey_mode"], "wxkey_42")

        swift_src = self.tmp / "WxkeySwiftTests.swift"
        swift_src.write_text(
            """
import Foundation

func check(_ ok: Bool, _ msg: String) {
    if !ok {
        fputs("WXKEY_SWIFT_FAIL: \\(msg)\\n", stderr)
        exit(1)
    }
}

@main
struct WxkeySwiftRunner {
    static func mkPreflight(ver: String, sipDisabled: Bool = false) -> KeyPreflightResponse {
        return KeyPreflightResponse(
            status: "ok",
            config_exists: false,
            config_ready: false,
            config_detail: "none",
            configured_wxid: "",
            recommended_wxid: "wxid_demo",
            recommended_mode: nil,
            recommended_wxkey_mode: nil,
            wxkey_ready: true,
            wechat_running: true,
            wechat_app: WeChatAppStatus(
                installed: true,
                path: "/Applications/WeChat.app",
                version: ver,
                build: "280000",
                signature_valid: true,
                signature_tampered: false,
                signature_detail: "OK"
            ),
            sip: SipStatus(sip_disabled: sipDisabled, detail: sipDisabled ? "disabled" : "enabled"),
            lldb: LldbStatus(lldb_ready: true, detail: "ready"),
            accounts: [],
            external_cache_available: false,
            external_cache_sources: []
        )
    }

    static func main() {
        check(KeyFetchMode.wxkey.isWxkeyFamily, "wxkey family")
        check(KeyFetchMode.wxkey41.isWxkeyFamily, "wxkey41 family")
        check(KeyFetchMode.wxkey42.isWxkeyFamily, "wxkey42 family")
        check(!KeyFetchMode.lldb.isWxkeyFamily, "lldb not wxkey family")

        check(KeyWizardStrategy.recommendedWxkeyMode(for: mkPreflight(ver: "4.1.15")) == .wxkey41, "4.1.15 -> wxkey41")
        check(KeyWizardStrategy.recommendedWxkeyMode(for: mkPreflight(ver: "4.2.0")) == .wxkey42, "4.2.0 -> wxkey42")
        check(KeyWizardStrategy.recommendedWxkeyMode(for: mkPreflight(ver: "4.2.5")) == .wxkey42, "4.2.5 -> wxkey42")

        let sm = KeyWizardStateMachine(initialMode: .lldb)
        sm.resetWithPreflight(mkPreflight(ver: "4.1.15", sipDisabled: false))
        sm.beginFlow(mode: .wxkey, timeoutSeconds: 180)
        if case .preparingShadowWxkey = sm.stage {
            check(sm.stage.isBusy, "preparingShadowWxkey must be busy")
        } else {
            check(false, "beginFlow(.wxkey) must enter preparingShadowWxkey")
        }

        let t0: Double = 2_000_000.0
        sm.applyStatusEvent(WizardStatusFileEvent(phase: "cloning_shadow_home", message: "克隆目录中", wxkey_profile: "wxkey_41"), nowEpoch: t0)
        check(sm.stage == .preparingShadowWxkey(message: "克隆目录中"), "cloning_shadow_home stage")

        sm.applyStatusEvent(WizardStatusFileEvent(
            phase: "waiting_relogin",
            message: "请确认登录",
            timestamp: t0,
            timeout_seconds: 180,
            deadline_epoch: t0 + 180.0
        ), nowEpoch: t0 + 20.0)
        check(sm.stage == .waitingRelogin(remainingSeconds: 160, totalSeconds: 180, is42Mode: false), "wxkey waitingRelogin")

        sm.applyStatusEvent(WizardStatusFileEvent(phase: "cleaning_shadow", message: "清理副本中"), nowEpoch: t0 + 25.0)
        check(sm.stage == .cleaningShadowWxkey(message: "清理副本中"), "cleaning_shadow stage")

        sm.finishProcess(
            exitCode: 0,
            response: KeySetupResponse(
                status: "ok",
                requested_mode: "wxkey",
                effective_mode: "wxkey_41",
                source: "wxkey_41_shadow_copy_isolated",
                account: "wxid_demo",
                shadow_cleaned: true,
                sync: SyncSummaryInfo(synced_count: 3, synced_files: ["contact.db"], duration_ms: 50.0)
            ),
            stderrText: ""
        )
        check(sm.stage == .succeeded(account: "wxid_demo", syncedCount: 3, restoredOfficialSig: false), "wxkey succeeded")
        print("WXKEY_SWIFT_ARM64_OK")
    }
}
""",
            encoding="utf-8",
        )

        sdk_path = subprocess.check_output(["/usr/bin/xcrun", "--show-sdk-path"], text=True).strip()
        swiftc_path = subprocess.check_output(["/usr/bin/xcrun", "--find", "swiftc"], text=True).strip()
        swift_fe = Path(swiftc_path).parent / "swift-frontend"
        mc_dir = self.tmp / "swift_mc_wxkey"
        mc_dir.mkdir(parents=True, exist_ok=True)
        obj_file = self.tmp / "wxkey_swift.o"
        bin_file = self.tmp / "wxkey_swift_bin"

        subprocess.run(
            [
                str(swift_fe),
                "-c",
                str(PROJECT_ROOT / "app/KeyWizardCore.swift"),
                str(swift_src),
                "-parse-as-library",
                "-whole-module-optimization",
                "-module-name",
                "WxkeySwiftTests",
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
        self.assertIn("WXKEY_SWIFT_ARM64_OK", out.stdout)


if __name__ == "__main__":
    unittest.main()
