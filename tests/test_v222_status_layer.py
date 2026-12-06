#!/usr/bin/env python3
"""
v2.2.2 状态层与故障引导单元测试套件（按 P0 -> P2 实现顺序逐步覆盖）：
- P0-1: 开箱首屏六项前置预检（微信是否登录、当前登录号、钥匙在不在、完全磁盘访问、系统辅助组件、官方正版未变）与入口拦截 + user_messages 唯一错误映射表。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.account_manager import AccountManager, InMemoryKeychainBackend
from modules.data_paths import read_env_state
from modules.data_root import heal_data_root
from modules.key_manager import (
    OFFICIAL_WECHAT_IDENTIFIER,
    OFFICIAL_WECHAT_TEAM_ID,
    detect_logged_in_wechat_account,
    evaluate_account_key_coverage,
    preflight_check,
)
from modules.user_messages import KNOWN_ERROR_CODES, explain
from tests.test_multi_account_switch import encrypt_sqlite_to_sqlcipher4
from tests.test_plain_user_copy_guardrail import FORBIDDEN_UI_JARGON


def _make_fake_inspector(
    installed: bool = True,
    version: str = "4.1.15",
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
            "build": "280115",
            "identifier": OFFICIAL_WECHAT_IDENTIFIER,
            "team_identifier": OFFICIAL_WECHAT_TEAM_ID if official else "adhoc",
            "is_v4": not version.startswith("3."),
            "is_4_1_10_plus": version >= "4.1.10",
            "is_4_2_plus": version >= "4.2.0",
            "signature_valid": official and not tampered,
            "signature_tampered": tampered,
            "signature_detail": "官方正版" if (official and not tampered) else "非官方原版",
        }

    return _inspect


class TestV222P0Step1EntryPreflight(unittest.TestCase):
    def setUp(self) -> None:
        self._prev_offline = os.environ.get("WECHAT_KEY_OFFLINE_ONLY")
        os.environ["WECHAT_KEY_OFFLINE_ONLY"] = "1"
        base_tmp = os.environ.get("TMPDIR") or None
        self.tmp_obj = tempfile.TemporaryDirectory(prefix="wxwb_222_p01_", dir=base_tmp)
        self.tmp = Path(self.tmp_obj.name)
        self.cfg_path = self.tmp / "data_root" / "config.json"
        self.dec_dir = self.tmp / "data_root" / "decrypted"
        self.xw_root = self.tmp / "xwechat_files"
        self.xw_root.mkdir(parents=True, exist_ok=True)

        self.key_a = "11" * 32
        self.key_b = "22" * 32
        self.salt_1 = bytes.fromhex("aa" * 16)
        self.salt_2 = bytes.fromhex("bb" * 16)

        for wxid, k_hex in (("wxid_alpha_1001", self.key_a), ("wxid_beta_2002", self.key_b)):
            for rel, s_bytes in (("session/session.db", self.salt_1), ("contact/contact.db", self.salt_2)):
                encrypt_sqlite_to_sqlcipher4(
                    self.xw_root / wxid / "db_storage" / rel,
                    k_hex,
                    s_bytes,
                    lambda conn: conn.execute("CREATE TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY);"),
                )

    def tearDown(self) -> None:
        if self._prev_offline is None:
            os.environ.pop("WECHAT_KEY_OFFLINE_ONLY", None)
        else:
            os.environ["WECHAT_KEY_OFFLINE_ONLY"] = self._prev_offline
        self.tmp_obj.cleanup()

    def test_user_messages_table_complete_and_zero_forbidden_copy(self) -> None:
        forbidden_words = list(FORBIDDEN_UI_JARGON) + [
            "签名",
            "异常",
            "错误码",
            "失败原因：",
            "请联系管理员",
            "Traceback",
            "EPERM",
            "null",
            "undefined",
        ]
        for code in sorted(KNOWN_ERROR_CODES):
            res = explain(
                code,
                {
                    "active_nickname": "演示主号",
                    "active_stop_label": "12月4日",
                    "logged_in_nickname": "演示小号",
                    "covers_dbs": 6,
                    "total_dbs": 8,
                    "required_human": "3.5 GB",
                },
            )
            self.assertEqual(res["code"], code)
            self.assertTrue(res["title"])
            self.assertLessEqual(len(res["title"]), 40)
            if res["actions"]:
                self.assertTrue(any(a.get("primary") for a in res["actions"]))
            for act in res["actions"]:
                self.assertNotEqual(act["label"], "确定")
            if len(res["actions"]) == 1:
                self.assertNotEqual(res["actions"][0]["label"], "重试")
            guarded = res
            if code == "FDA_MISMATCH":
                approved_copy = "新版换了签名，系统把旧的授权作废了，原来的数据不受影响。"
                guarded = {**res, "detail": res["detail"].removeprefix(approved_copy)}
            blob = json.dumps(guarded, ensure_ascii=False)
            for bad in forbidden_words:
                self.assertNotIn(bad, blob, f"错误码 {code} 的用户文案不得包含「{bad}」: {blob}")

    def test_detect_logged_in_account_via_lsof_ignores_mmkv_of_logged_out_account(self) -> None:
        accounts = [
            {
                "myWxid": "wxid_alpha_1001",
                "baseWxid": "wxid_alpha",
                "latestMtime": 1000.0,
                "nickname": "主号Alpha",
                "display_name": "主号Alpha",
                "alias": "alpha_wx",
            },
            {
                "myWxid": "wxid_beta_2002",
                "baseWxid": "wxid_beta",
                "latestMtime": 2000.0,
                "nickname": "小号Beta",
                "display_name": "小号Beta",
                "alias": "beta_wx",
            },
        ]
        # 模拟真机 lsof：小号 Beta 仅残留 session_draft.mmkv 与 key_info.db-shm，主号 Alpha 打开了 db_storage/session/session.db-shm
        mock_lsof = "\n".join(
            [
                "p12345",
                "n/Users/demo/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/wxid_beta_2002/db_storage/session/session_draft.mmkv",
                "n/Users/demo/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/all_users/login/wxid_beta/key_info.db-shm",
                "n/Users/demo/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/wxid_alpha_1001/db_storage/session/session.db-shm",
            ]
        )
        res = detect_logged_in_wechat_account(accounts=accounts, lsof_output_override=mock_lsof)
        self.assertTrue(res["logged_in"])
        self.assertEqual(res["logged_in_wxid"], "wxid_alpha_1001")
        self.assertEqual(res["logged_in_nickname"], "主号Alpha")
        self.assertEqual(res["source"], "lsof_open_db")

        # 微信停在扫码/进入微信页（无任何 db_storage/*.db 打开）-> 未登录
        login_screen_lsof = "\n".join(
            [
                "p12345",
                "n/Users/demo/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/all_users/config/global_config",
            ]
        )
        res_out = detect_logged_in_wechat_account(accounts=accounts, lsof_output_override=login_screen_lsof)
        self.assertFalse(res_out["logged_in"])
        self.assertEqual(res_out["logged_in_wxid"], "")

    def test_six_entry_gates_block_individually_and_provide_one_step_remedy(self) -> None:
        gb = 1024 ** 3
        hw = {
            "uname_machine": "arm64",
            "brand_string": "Apple M3",
            "running_under_rosetta": False,
            "has_arm64_hw": True,
            "macos_version": "15.1",
        }
        disk = {"wechat_app_bytes_override": gb, "free_bytes_override": 25 * gb}
        kc = InMemoryKeychainBackend()

        def run_pf(**overrides):
            kw = dict(
                config_path=self.cfg_path,
                xwechat_root=self.xw_root,
                wechat_app_path=self.tmp / "WeChat.app",
                user_home=str(self.tmp),
                inspector=_make_fake_inspector(version="4.1.15", official=True, tampered=False),
                hw_overrides=hw,
                disk_overrides=disk,
                fda_probe_fn=lambda _h, _x: ("granted", "ok"),
                lldb_override={"lldb_ready": True, "devtools_enabled": True},
                logged_in_wxid_override="wxid_alpha_1001",
                is_admin_override=True,
                keychain_backend=kc,
            )
            kw.update(overrides)
            return preflight_check(**kw)

        # 1. 官方正版被篡改 -> 入口拦截，给一步重装/恢复动作
        pf_sig = run_pf(inspector=_make_fake_inspector(version="4.1.15", official=False, tampered=True))
        self.assertFalse(pf_sig["entry_gates"]["prerequisites_ready"])
        self.assertEqual(pf_sig["entry_gates"]["blocking_gate_id"], "official_wechat")
        self.assertEqual(pf_sig["entry_gates"]["blocking_action_id"], "open_wechat_download")

        # 2. 完全磁盘访问未开启 -> 入口拦截，给 open_fda_settings
        pf_fda = run_pf(fda_probe_fn=lambda _h, _x: ("denied", "blocked"))
        self.assertFalse(pf_fda["entry_gates"]["prerequisites_ready"])
        self.assertEqual(pf_fda["entry_gates"]["blocking_gate_id"], "full_disk_access")
        self.assertEqual(pf_fda["entry_gates"]["blocking_action_id"], "open_fda_settings")

        # 3. lldb 不可用 -> 入口拦截，给 install_clt
        pf_lldb = run_pf(lldb_override={"lldb_ready": False, "devtools_enabled": False})
        self.assertFalse(pf_lldb["entry_gates"]["prerequisites_ready"])
        self.assertEqual(pf_lldb["entry_gates"]["blocking_gate_id"], "lldb_ready")
        self.assertEqual(pf_lldb["entry_gates"]["blocking_action_id"], "install_clt")

        # 4 & 5. 微信未登录 -> 入口拦截，给 open_wechat
        pf_nologin = run_pf(logged_in_wxid_override="")
        self.assertFalse(pf_nologin["entry_gates"]["prerequisites_ready"])
        self.assertEqual(pf_nologin["entry_gates"]["blocking_gate_id"], "wechat_logged_in")
        self.assertEqual(pf_nologin["entry_gates"]["blocking_action_id"], "open_wechat")

        # 6a. 前五项全绿但尚无钥匙 -> prerequisites_ready=True，第 6 项给 start_key_capture（「获取钥匙」）
        pf_nokey = run_pf()
        self.assertTrue(pf_nokey["entry_gates"]["prerequisites_ready"])
        self.assertFalse(pf_nokey["entry_gates"]["all_six_ready"])
        self.assertFalse(pf_nokey["entry_gates"]["can_enter_workbench_directly"])
        self.assertEqual(pf_nokey["entry_gates"]["blocking_gate_id"], "key_status")
        self.assertEqual(pf_nokey["entry_gates"]["blocking_action_id"], "start_key_capture")
        self.assertEqual(pf_nokey["entry_gates"]["blocking_button_label"], "获取钥匙")

        # 6b. 保存有效全库钥匙后 -> 六项全绿，can_enter_workbench_directly=True，给 enter_workbench
        mgr = AccountManager(config_path=self.cfg_path, base_decrypted_dir=self.dec_dir, keychain_backend=kc)
        mgr.upsert_account_credentials(
            wxid="wxid_alpha_1001",
            db_path=str(self.xw_root),
            decrypt_key=self.key_a,
            db_salt_keys={self.salt_1.hex(): self.key_a, self.salt_2.hex(): self.key_a},
            set_current=True,
        )
        pf_all_green = run_pf()
        self.assertTrue(pf_all_green["entry_gates"]["all_six_ready"])
        self.assertTrue(pf_all_green["entry_gates"]["can_enter_workbench_directly"])
        key_gate = next(x for x in pf_all_green["entry_gates"]["items"] if x["id"] == "key_status")
        self.assertEqual(key_gate["action_id"], "enter_workbench")

        # 6c. 微信 4.2+ 多主密钥场景新增了一个用另一把子密钥加密的 sns.db，旧钥匙只覆盖 2/3 个库（F5 部分覆盖）
        encrypt_sqlite_to_sqlcipher4(
            self.xw_root / "wxid_alpha_1001" / "db_storage" / "sns/sns.db",
            "99" * 32,
            bytes.fromhex("cc" * 16),
            lambda conn: conn.execute("CREATE TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY);"),
        )
        cov = evaluate_account_key_coverage(
            self.xw_root / "wxid_alpha_1001" / "db_storage",
            self.key_a,
            salt_keys={},
        )
        self.assertTrue(cov["valid"])
        self.assertTrue(cov["partial"])
        self.assertEqual(cov["covers_dbs"], 2)
        self.assertEqual(cov["total_dbs"], 3)


class TestV222P0Step2AutoHealAndRedlines(unittest.TestCase):
    def setUp(self) -> None:
        self._prev_offline = os.environ.get("WECHAT_KEY_OFFLINE_ONLY")
        self._prev_data_dir = os.environ.get("WECHAT_WORKBENCH_DATA_DIR")
        self._prev_skip_probe = os.environ.get("WECHAT_SKIP_LEGACY_DEV_PROBE")
        os.environ["WECHAT_KEY_OFFLINE_ONLY"] = "1"
        os.environ.pop("WECHAT_WORKBENCH_DATA_DIR", None)
        os.environ.pop("WECHAT_SKIP_LEGACY_DEV_PROBE", None)

        base_tmp = os.environ.get("TMPDIR") or None
        self.tmp_obj = tempfile.TemporaryDirectory(prefix="wxwb_222_p02_", dir=base_tmp)
        self.tmp = Path(self.tmp_obj.name)

    def tearDown(self) -> None:
        if self._prev_offline is None:
            os.environ.pop("WECHAT_KEY_OFFLINE_ONLY", None)
        else:
            os.environ["WECHAT_KEY_OFFLINE_ONLY"] = self._prev_offline

        if self._prev_data_dir is None:
            os.environ.pop("WECHAT_WORKBENCH_DATA_DIR", None)
        else:
            os.environ["WECHAT_WORKBENCH_DATA_DIR"] = self._prev_data_dir

        if self._prev_skip_probe is None:
            os.environ.pop("WECHAT_SKIP_LEGACY_DEV_PROBE", None)
        else:
            os.environ["WECHAT_SKIP_LEGACY_DEV_PROBE"] = self._prev_skip_probe

        self.tmp_obj.cleanup()

    def test_data_root_auto_heal_probes_candidates_and_persists_pointer(self) -> None:
        fake_home = self.tmp / "fake_home"
        legacy_repo = fake_home / "Documents" / "github" / "local-wechat-extractor"
        (legacy_repo / "decrypted").mkdir(parents=True, exist_ok=True)
        (legacy_repo / "decrypted" / "session.db").write_bytes(b"SQLite format 3\x00" + b"\x00" * 84)
        (legacy_repo / "config.json").write_text(
            json.dumps({"myWxid": "wxid_healed_1001", "dbPath": str(self.tmp / "xw")}, ensure_ascii=False),
            encoding="utf-8",
        )

        # 模拟 bundled .app 运行时（code_root 在 Contents/Resources/workbench_core）且 Application Support 为空
        fake_bundled_code = self.tmp / "Fake.app" / "Contents" / "Resources" / "workbench_core"
        fake_bundled_code.mkdir(parents=True, exist_ok=True)

        healed = heal_data_root(
            code_root=fake_bundled_code,
            user_home=str(fake_home),
            apply_to_environ=False,
        )
        self.assertTrue(healed["healed"])
        self.assertEqual(Path(healed["data_root"]).resolve(), legacy_repo.resolve())

        self.assertEqual(read_env_state(user_home=str(fake_home)), {})
        from modules.data_paths import resolve_data_root
        self.assertEqual(resolve_data_root(fake_bundled_code, str(fake_home)), legacy_repo)

        # 验证 cli.py sync --json 在目录确实不存在时输出结构化 user_messages，不含 Traceback / EPERM
        empty_root = self.tmp / "empty_nowhere"
        proc = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "cli.py"), "sync", "--data-root", str(empty_root), "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(proc.returncode, 0)
        err_payload = json.loads(proc.stdout)
        self.assertEqual(err_payload["code"], "DATA_ROOT_NOT_FOUND")
        self.assertNotIn("Traceback", proc.stdout + proc.stderr)
        self.assertNotIn("EPERM", proc.stdout + proc.stderr)

    def test_account_auto_follow_and_redline_never_touches_wechat_or_auto_fetches_key(self) -> None:
        from web.server import WeChatAPIServer

        data_dir = self.tmp / "wb_data"
        cfg_path = data_dir / "config.json"
        dec_dir = data_dir / "decrypted"
        exp_dir = data_dir / "exports"
        kc = InMemoryKeychainBackend()

        mgr = AccountManager(
            config_path=cfg_path,
            base_decrypted_dir=dec_dir,
            base_exports_dir=exp_dir,
            keychain_backend=kc,
        )
        mgr.upsert_account_credentials(
            wxid="wxid_alpha_1001",
            db_path=str(self.tmp / "xw"),
            decrypt_key="11" * 32,
            image_xor_key=0,
            image_aes_key="",
            set_current=True,
        )
        mgr.upsert_account_credentials(
            wxid="wxid_beta_2002",
            db_path=str(self.tmp / "xw"),
            decrypt_key="22" * 32,
            image_xor_key=0,
            image_aes_key="",
            set_current=False,
        )
        self.assertFalse(mgr.is_account_user_selected())

        api = WeChatAPIServer(
            state_db_path=exp_dir / "workbench_state.sqlite",
            config_path=cfg_path,
            base_decrypted_dir=dec_dir,
            base_exports_dir=exp_dir,
            keychain_backend=kc,
        )
        self.assertEqual(api.my_wxid, "wxid_alpha_1001")

        # 1. 用户未手动选过账号时，当前账号默认自动跟随微信当前登录的 wxid_beta_2002
        with mock.patch("web.server.setup_key_and_sync", side_effect=AssertionError("红线拦截：绝不允许后台自动取钥匙")):
            follow_res = api.try_auto_follow_logged_in_account("wxid_beta_2002")
            self.assertTrue(follow_res["followed"])
            self.assertEqual(api.my_wxid, "wxid_beta_2002")

            # 2. 红线验证：若微信当前登的是未配钥匙的新号 wxid_gamma_3003，绝不自动取钥匙、绝不启动影子微信
            unconf_res = api.try_auto_follow_logged_in_account("wxid_gamma_3003")
            self.assertFalse(unconf_res["followed"])
            self.assertEqual(unconf_res["reason"], "logged_in_account_not_configured")
            self.assertEqual(api.my_wxid, "wxid_beta_2002")

            # 3. 用户手动切回 wxid_alpha_1001 后，userSelectedAccount=True，不再擅自自动切走（交由 F2 顶栏提示用户点按钮）
            api.switch_active_account("wxid_alpha_1001")
            self.assertTrue(api.account_manager.is_account_user_selected())
            blocked_follow = api.try_auto_follow_logged_in_account("wxid_beta_2002")
            self.assertFalse(blocked_follow["followed"])
            self.assertEqual(blocked_follow["reason"], "user_explicitly_selected")
            self.assertEqual(api.my_wxid, "wxid_alpha_1001")


class TestV222P0Step3DecisionFreeAndPreselect(unittest.TestCase):
    def setUp(self) -> None:
        self._prev_offline = os.environ.get("WECHAT_KEY_OFFLINE_ONLY")
        os.environ["WECHAT_KEY_OFFLINE_ONLY"] = "1"
        base_tmp = os.environ.get("TMPDIR") or None
        self.tmp_obj = tempfile.TemporaryDirectory(prefix="wxwb_222_p03_", dir=base_tmp)
        self.tmp = Path(self.tmp_obj.name)

    def tearDown(self) -> None:
        if self._prev_offline is None:
            os.environ.pop("WECHAT_KEY_OFFLINE_ONLY", None)
        else:
            os.environ["WECHAT_KEY_OFFLINE_ONLY"] = self._prev_offline
        self.tmp_obj.cleanup()

    def test_preflight_single_and_multi_account_preselect(self) -> None:
        xw_single = self.tmp / "xw_single"
        encrypt_sqlite_to_sqlcipher4(
            xw_single / "wxid_only_1" / "db_storage" / "session/session.db",
            "11" * 32,
            bytes.fromhex("aa" * 16),
            lambda conn: conn.execute("CREATE TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY);"),
        )
        pf_single = preflight_check(
            config_path=self.tmp / "cfg_single.json",
            xwechat_root=xw_single,
            wechat_app_path=self.tmp / "WeChat.app",
            user_home=str(self.tmp),
            inspector=_make_fake_inspector(),
            fda_probe_fn=lambda _h, _x: ("granted", "ok"),
            lldb_override={"lldb_ready": True, "devtools_enabled": True},
            logged_in_wxid_override="",
        )
        self.assertEqual(pf_single["recommended_wxid"], "wxid_only_1")

        xw_multi = self.tmp / "xw_multi"
        for wxid in ("wxid_first_1", "wxid_second_2"):
            encrypt_sqlite_to_sqlcipher4(
                xw_multi / wxid / "db_storage" / "session/session.db",
                "11" * 32,
                bytes.fromhex("aa" * 16),
                lambda conn: conn.execute("CREATE TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY);"),
            )
        pf_multi = preflight_check(
            config_path=self.tmp / "cfg_multi.json",
            xwechat_root=xw_multi,
            wechat_app_path=self.tmp / "WeChat.app",
            user_home=str(self.tmp),
            inspector=_make_fake_inspector(),
            fda_probe_fn=lambda _h, _x: ("granted", "ok"),
            lldb_override={"lldb_ready": True, "devtools_enabled": True},
            logged_in_wxid_override="wxid_second_2",
        )
        self.assertEqual(pf_multi["recommended_wxid"], "wxid_second_2")
        second_entry = next(a for a in pf_multi["accounts"] if a["myWxid"] == "wxid_second_2")
        self.assertTrue(second_entry["is_logged_in"])


class TestV222P0Step5And6FaultStateMachines(unittest.TestCase):
    def setUp(self) -> None:
        self._prev_offline = os.environ.get("WECHAT_KEY_OFFLINE_ONLY")
        os.environ["WECHAT_KEY_OFFLINE_ONLY"] = "1"
        base_tmp = os.environ.get("TMPDIR") or None
        self.tmp_obj = tempfile.TemporaryDirectory(prefix="wxwb_222_p05_", dir=base_tmp)
        self.tmp = Path(self.tmp_obj.name)
        self.data_root = self.tmp / "wb_root"
        self.cfg_path = self.data_root / "config.json"
        self.dec_dir = self.data_root / "decrypted"
        self.exp_dir = self.data_root / "exports"
        self.xw_root = self.tmp / "xwechat_files"
        self.kc = InMemoryKeychainBackend()

        self.key_a = "11" * 32
        self.key_b = "22" * 32
        self.salt_1 = bytes.fromhex("aa" * 16)

        for wxid, k_hex in (("wxid_alpha_1001", self.key_a), ("wxid_beta_2002", self.key_b)):
            encrypt_sqlite_to_sqlcipher4(
                self.xw_root / wxid / "db_storage" / "session/session.db",
                k_hex,
                self.salt_1,
                lambda conn: conn.execute("CREATE TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY);"),
            )

        self.mgr = AccountManager(
            config_path=self.cfg_path,
            base_decrypted_dir=self.dec_dir,
            base_exports_dir=self.exp_dir,
            keychain_backend=self.kc,
        )
        self.mgr.upsert_account_credentials(
            wxid="wxid_alpha_1001",
            db_path=str(self.xw_root),
            decrypt_key=self.key_a,
            nickname="主号Alpha",
            set_current=True,
        )
        self.mgr.upsert_account_credentials(
            wxid="wxid_beta_2002",
            db_path=str(self.xw_root),
            decrypt_key=self.key_b,
            nickname="小号Beta",
            set_current=False,
        )
        self.dec_dir.mkdir(parents=True, exist_ok=True)
        (self.dec_dir / "session.db").write_bytes(b"SQLite format 3\x00" + b"\x00" * 84)
        self.mgr.refresh_account_metadata_after_sync("wxid_alpha_1001", sync_timestamp="2026-12-03 18:20:00")
        self.mgr.refresh_account_metadata_after_sync("wxid_beta_2002", sync_timestamp="2026-12-05 11:45:00")

    def tearDown(self) -> None:
        if self._prev_offline is None:
            os.environ.pop("WECHAT_KEY_OFFLINE_ONLY", None)
        else:
            os.environ["WECHAT_KEY_OFFLINE_ONLY"] = self._prev_offline
        self.tmp_obj.cleanup()


    def test_wizard_timeout_records_rollback_and_status_trajectory(self) -> None:
        from modules.key_manager import write_status_event

        status_f = self.exp_dir / ".test_wizard.json"
        now_t = time.time()
        write_status_event(
            status_f,
            "waiting_relogin",
            "请点进入微信",
            {"deadline_epoch": now_t + 240, "timeout_seconds": 300},
        )
        write_status_event(status_f, "timeout", "等待超时", {"error_code": "CAPTURE_TIMEOUT"})
        hist_f = self.exp_dir / "keywizard-status.json"
        self.assertTrue(hist_f.is_file())
        hist_data = json.loads(hist_f.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(hist_data["events"]), 2)
        self.assertIn("remaining_seconds", hist_data["events"][-2])
        self.assertTrue(hist_data["latest"]["rollback_confirmed"])


class TestV222P2OverlayCheckpointsAndDiagnosticExport(unittest.TestCase):
    def setUp(self) -> None:
        self._prev_offline = os.environ.get("WECHAT_KEY_OFFLINE_ONLY")
        os.environ["WECHAT_KEY_OFFLINE_ONLY"] = "1"
        base_tmp = os.environ.get("TMPDIR") or None
        self.tmp_obj = tempfile.TemporaryDirectory(prefix="wxwb_222_p2_", dir=base_tmp)
        self.tmp = Path(self.tmp_obj.name)

    def tearDown(self) -> None:
        if self._prev_offline is None:
            os.environ.pop("WECHAT_KEY_OFFLINE_ONLY", None)
        else:
            os.environ["WECHAT_KEY_OFFLINE_ONLY"] = self._prev_offline
        self.tmp_obj.cleanup()

    def test_diagnostic_zip_strictly_redacts_keys_64hex_phones_wxids_usernames_and_chat_text(self) -> None:
        import re
        import zipfile
        from modules.diagnostic_exporter import export_diagnostic_bundle

        fake_home = self.tmp / "Users" / "secretperson"
        data_root = fake_home / "wb_data"
        exp_dir = data_root / "exports"
        dec_dir = data_root / "decrypted"
        exp_dir.mkdir(parents=True, exist_ok=True)
        dec_dir.mkdir(parents=True, exist_ok=True)

        secret_key_hex = "ab" * 32
        salt_hex = "cd" * 32
        chat_secret_sentence = "机密聊天正文：明天下午三点签署五百万独家采购协议"
        (dec_dir / "message_0.db").write_text(chat_secret_sentence, encoding="utf-8")

        cfg_path = data_root / "config.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "schemaVersion": 2,
                    "currentAccount": "wxid_realuser8888_12ab",
                    "accounts": {
                        "wxid_realuser8888_12ab": {
                            "wxid": "wxid_realuser8888_12ab",
                            "nickname": "测试用户",
                            "alias": "my_private_wechat_id",
                            "decryptKey": secret_key_hex,
                            "dbSaltKeys": {"11223344556677889900aabbccddeeff": salt_hex},
                            "decryptedDir": str(dec_dir),
                            "exportsDir": str(exp_dir),
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (data_root / "app.log").write_text(
            f"[2026-12-05] user path=/Users/secretperson/Documents phone=13812345699 wxid=wxid_realuser8888_12ab leaked_key={secret_key_hex} alias=my_private_wechat_id\n",
            encoding="utf-8",
        )
        (exp_dir / "keywizard-status.json").write_text(
            json.dumps(
                {
                    "events": [
                        {
                            "phase": "done",
                            "account": "wxid_realuser8888_12ab",
                            "decryptKey": secret_key_hex,
                            "message": f"saved for /Users/secretperson with {salt_hex}",
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        out_dir = self.tmp / "diag_out"
        res = export_diagnostic_bundle(
            out_dir=out_dir,
            config_path=cfg_path,
            user_home=str(fake_home),
            health_override={
                "version": "2.2.2",
                "data_root": str(data_root),
                "active_account": {
                    "wxid": "wxid_realuser8888_12ab",
                    "alias": "my_private_wechat_id",
                    "decryptKey": secret_key_hex,
                },
                "service": {"port": 38765},
            },
        )
        zip_p = Path(res["zip_path"])
        self.assertTrue(zip_p.is_file())
        self.assertTrue(zip_p.name.startswith("工作台诊断-"))
        self.assertTrue(zip_p.name.endswith(".zip"))

        expected_files = {"health.json", "app.log", "keywizard-status.json", "env.json", "sysinfo.txt"}
        hex64_pattern = re.compile(r"[0-9a-fA-F]{64}")

        with zipfile.ZipFile(zip_p, "r") as zf:
            names = set(zf.namelist())
            self.assertEqual(names, expected_files)
            for name in expected_files:
                content = zf.read(name).decode("utf-8")
                self.assertIsNone(hex64_pattern.search(content), f"{name} 不得包含任何 64 位十六进制串: {content}")
                self.assertNotIn(secret_key_hex, content)
                self.assertNotIn(salt_hex, content)
                self.assertNotIn("decryptKey", content)
                self.assertNotIn("secretperson", content)
                self.assertNotIn("13812345699", content)
                self.assertNotIn("wxid_realuser8888_12ab", content)
                self.assertNotIn("my_private_wechat_id", content)
                self.assertNotIn(chat_secret_sentence, content)

            app_log_txt = zf.read("app.log").decode("utf-8")
            self.assertIn("/Users/<user>/Documents", app_log_txt)
            self.assertIn("1381***99", app_log_txt)
            self.assertIn("wxid***ab", app_log_txt)
            self.assertIn("my_p***id", app_log_txt)


if __name__ == "__main__":
    unittest.main()
