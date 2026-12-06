#!/usr/bin/env python3
"""
密钥管理与解密同步链路离线集成测试 (100% 离线，严禁触碰运行中的真实微信进程)

验证覆盖：
1. 合成标准 SQLCipher 4 (WCDB 4.x) 多页加密数据库，验证 manual / scan (mock 内存块) / cache (wx-cli & wcdb-key-tool) 三条路径写入 config.json 并触发 SyncEngine 解密还原 SQLite。
2. 核对 config.json 字段结构（decryptKey, myWxid, dbPath, imageXorKey, imageAesKey）、0600 权限与 .bak 原件备份。
3. 验证离线图片密钥推导（ilink config.ini -> imageAesKey, V2 *_t.dat -> imageXorKey）。
4. 验证官方微信签名护栏（拦截 ad-hoc 重签名篡改包）与 WECHAT_KEY_OFFLINE_ONLY=1 防呆锁。
5. 验证 CLI `key-check` / `key-setup` 输出与日志中零明文密钥泄露。
"""

import base64
import hashlib
import hmac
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

from decryptor import (
    HMAC_SIZE,
    IV_SIZE,
    KEY_SIZE,
    PAGE_SIZE,
    PBKDF2_ROUNDS,
    RESERVE_SIZE,
    SALT_SIZE,
    SQLITE_HEADER,
    WeChatDecryptor,
    _wal_checksum,
)
from modules.key_manager import (
    OFFICIAL_WECHAT_IDENTIFIER,
    OFFICIAL_WECHAT_TEAM_ID,
    WeChat42BundleStateMachine,
    default_backup_app_path,
    derive_image_keys_offline,
    inspect_wechat_app,
    preflight_check,
    prepare_temp_entitlements_plist,
    resolve_default_mode,
    restore_official_wechat_bundle,
    setup_key_and_sync,
)
from vendor.wcdb_key_tool import wcdb_key_tool_macos as wcdb_tool


def build_synthetic_encrypted_wcdb(dst_enc_db: Path, master_key_hex: str, salt: bytes, marker_text: str) -> str:
    """用真实 SQLCipher 4 算法将一个多页标准 SQLite 数据库加密为 WCDB 格式，返回派生的 enc_key_hex。"""
    assert len(salt) == SALT_SIZE
    plain_tmp = dst_enc_db.with_suffix(".plain_tmp")
    dst_enc_db.parent.mkdir(parents=True, exist_ok=True)
    if plain_tmp.exists():
        plain_tmp.unlink()

    conn = sqlite3.connect(str(plain_tmp))
    # 第一步：先落盘 1 个 4096B 空页，随后在 SQLite 文件头偏移 20 处写入 reserved_space = 80，
    # 这样后续 SQLite B-Tree 写入行记录时会自动预留每页末尾 80B 给 SQLCipher IV(16B)+HMAC(64B)。
    conn.execute("PRAGMA page_size = 4096;")
    conn.execute("PRAGMA user_version = 1;")
    conn.commit()
    conn.close()

    hdr_buf = bytearray(plain_tmp.read_bytes())
    hdr_buf[20] = RESERVE_SIZE
    struct.pack_into(">H", hdr_buf, 105, PAGE_SIZE - RESERVE_SIZE)
    plain_tmp.write_bytes(bytes(hdr_buf))

    conn = sqlite3.connect(str(plain_tmp))
    conn.execute("CREATE TABLE test_records (id INTEGER PRIMARY KEY, note TEXT, pad BLOB);")
    conn.execute("INSERT INTO test_records (note, pad) VALUES (?, ?);", (marker_text, b"A" * 2200))
    conn.execute("INSERT INTO test_records (note, pad) VALUES (?, ?);", ("second_row", b"B" * 2200))
    conn.commit()
    conn.close()

    raw_sqlite = bytearray(plain_tmp.read_bytes())
    plain_tmp.unlink()
    if len(raw_sqlite) % PAGE_SIZE != 0:
        raw_sqlite.extend(b"\x00" * (PAGE_SIZE - (len(raw_sqlite) % PAGE_SIZE)))

    key_bytes = bytes.fromhex(master_key_hex)
    enc_key = hashlib.pbkdf2_hmac("sha512", key_bytes, salt, PBKDF2_ROUNDS, dklen=KEY_SIZE)
    mac_salt = bytes(b ^ 0x3A for b in salt)
    mac_key = hashlib.pbkdf2_hmac("sha512", enc_key, mac_salt, 2, dklen=KEY_SIZE)

    total_pages = len(raw_sqlite) // PAGE_SIZE
    out_bytes = bytearray()
    backend = default_backend()

    for idx in range(total_pages):
        page_no = idx + 1
        page = bytes(raw_sqlite[idx * PAGE_SIZE : (idx + 1) * PAGE_SIZE])
        iv = hashlib.sha256(f"iv-{page_no}".encode()).digest()[:IV_SIZE]
        cipher = Cipher(algorithms.AES(enc_key), modes.CBC(iv), backend=backend)
        encryptor = cipher.encryptor()

        if page_no == 1:
            assert page.startswith(SQLITE_HEADER)
            plain_payload = page[SALT_SIZE : PAGE_SIZE - RESERVE_SIZE]
            enc_payload = encryptor.update(plain_payload) + encryptor.finalize()
            hm = hmac.new(mac_key, digestmod=hashlib.sha512)
            hm.update(enc_payload + iv)
            hm.update(page_no.to_bytes(4, "little"))
            out_bytes.extend(salt + enc_payload + iv + hm.digest())
        else:
            plain_payload = page[: PAGE_SIZE - RESERVE_SIZE]
            enc_payload = encryptor.update(plain_payload) + encryptor.finalize()
            hm = hmac.new(mac_key, digestmod=hashlib.sha512)
            hm.update(enc_payload + iv)
            hm.update(page_no.to_bytes(4, "little"))
            out_bytes.extend(enc_payload + iv + hm.digest())

    dst_enc_db.write_bytes(bytes(out_bytes))
    return enc_key.hex()


class TestKeyManagerOffline(unittest.TestCase):
    FAKE_MASTER_KEY = "a1b2" * 16
    FAKE_WXID_DIR = "wxid_u1_9f8e"
    FAKE_BASE_WXID = "wxid_u1"
    FAKE_UIN = "3881234567"
    FAKE_XOR_KEY = 0xAB

    def setUp(self):
        self._old_offline = os.environ.get("WECHAT_KEY_OFFLINE_ONLY")
        os.environ["WECHAT_KEY_OFFLINE_ONLY"] = "1"
        self.tmp_obj = tempfile.TemporaryDirectory(prefix="wx_key_mgr_test_")
        self.tmp = Path(self.tmp_obj.name)

        # 搭建模拟微信沙盒容器目录树
        self.docs_dir = self.tmp / "Containers/com.tencent.xinWeChat/Data/Documents"
        self.xwechat_root = self.docs_dir / "xwechat_files"
        self.acct_dir = self.xwechat_root / self.FAKE_WXID_DIR
        self.db_storage = self.acct_dir / "db_storage"

        self.salt_contact = bytes.fromhex("102030405060708090a0b0c0d0e0f001")
        self.salt_session = bytes.fromhex("fedcba98765432100123456789abcdef")

        self.enc_key_contact = build_synthetic_encrypted_wcdb(
            self.db_storage / "contact/contact.db",
            self.FAKE_MASTER_KEY,
            self.salt_contact,
            "contact_marker_offline_ok",
        )
        self.enc_key_session = build_synthetic_encrypted_wcdb(
            self.db_storage / "session/session.db",
            self.FAKE_MASTER_KEY,
            self.salt_session,
            "session_marker_offline_ok",
        )

        # 构造模拟 ilink/kvcomm/config.ini 与 V2 *_t.dat 图片样本
        ini_file = self.docs_dir / "app_data/radium/ilink/sub_9f8e/kvcomm/config.ini"
        ini_file.parent.mkdir(parents=True, exist_ok=True)
        b64_uin = base64.b64encode(self.FAKE_UIN.encode()).decode()
        ini_file.write_text(f"[config]\nlast_uin={b64_uin}\n", encoding="utf-8")

        attach_sample = self.acct_dir / "msg/attach/demo_session/2026-12/Img/sample_t.dat"
        attach_sample.parent.mkdir(parents=True, exist_ok=True)
        # V2 header + dummy body + XORed JPEG EOI (0xFF, 0xD9)
        v2_header = struct.pack("<6sLLx", b"\x07\x08V2\x08\x07", 16, 2)
        tail = bytes([0xFF ^ self.FAKE_XOR_KEY, 0xD9 ^ self.FAKE_XOR_KEY])
        attach_sample.write_bytes(v2_header + (b"\x11" * 32) + tail)

        self.config_path = self.tmp / "config.json"
        self.decrypted_dir = self.tmp / "decrypted"

    def tearDown(self):
        if self._old_offline is None:
            os.environ.pop("WECHAT_KEY_OFFLINE_ONLY", None)
        else:
            os.environ["WECHAT_KEY_OFFLINE_ONLY"] = self._old_offline
        self.tmp_obj.cleanup()

    def _assert_decrypted_sqlite_readable(self):
        for db_name, expected_note in (
            ("contact.db", "contact_marker_offline_ok"),
            ("session.db", "session_marker_offline_ok"),
        ):
            dec_file = self.decrypted_dir / db_name
            self.assertTrue(dec_file.is_file(), f"解密库不存在: {dec_file}")
            conn = sqlite3.connect(str(dec_file))
            rows = conn.execute("SELECT note FROM test_records ORDER BY id ASC").fetchall()
            conn.close()
            self.assertEqual(rows[0][0], expected_note)
            self.assertEqual(rows[1][0], "second_row")

    def test_offline_guard_blocks_live_process_access(self):
        with self.assertRaises(RuntimeError) as ctx1:
            wcdb_tool._task_for_pid(99999)
        self.assertIn("WECHAT_KEY_OFFLINE_ONLY", str(ctx1.exception))

        with self.assertRaises(RuntimeError) as ctx2:
            wcdb_tool.capture_passphrase_lldb(timeout=5)
        self.assertIn("WECHAT_KEY_OFFLINE_ONLY", str(ctx2.exception))

    def test_image_key_offline_derivation(self):
        res = derive_image_keys_offline(self.xwechat_root, self.FAKE_WXID_DIR)
        expected_aes = hashlib.md5(f"{self.FAKE_UIN}{self.FAKE_BASE_WXID}".encode()).hexdigest()[:16]
        self.assertTrue(res["imageAesDerived"])
        self.assertEqual(res["imageAesKey"], expected_aes)
        self.assertTrue(res["imageXorDerived"])
        self.assertEqual(res["imageXorKey"], self.FAKE_XOR_KEY)

    def test_manual_mode_writes_config_backups_and_syncs(self):
        # 预置旧配置验证 .bak 备份与自定义扩展键保留
        self.config_path.write_text(json.dumps({"customField": "keep_me"}), encoding="utf-8")

        result = setup_key_and_sync(
            mode="manual",
            config_path=self.config_path,
            decrypted_dir=self.decrypted_dir,
            xwechat_root=self.xwechat_root,
            manual_key_hex=self.FAKE_MASTER_KEY,
            user_home=str(self.tmp),
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["account"], self.FAKE_WXID_DIR)
        self.assertEqual(result["sync"]["synced_count"], 2)
        # 返回字典绝不含密钥原文
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn(self.FAKE_MASTER_KEY[:12], serialized)

        # 检查 config.json 格式与 0600 权限
        mode_bits = stat.S_IMODE(self.config_path.stat().st_mode)
        self.assertEqual(mode_bits, 0o600)
        bak_path = self.config_path.with_name("config.json.bak")
        self.assertTrue(bak_path.is_file())
        self.assertEqual(stat.S_IMODE(bak_path.stat().st_mode), 0o600)

        cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(cfg["decryptKey"], self.FAKE_MASTER_KEY)
        self.assertEqual(cfg["myWxid"], self.FAKE_WXID_DIR)
        self.assertEqual(cfg["dbPath"], str(self.xwechat_root))
        self.assertEqual(cfg["imageXorKey"], self.FAKE_XOR_KEY)
        self.assertEqual(len(cfg["imageAesKey"]), 16)
        self.assertEqual(cfg["customField"], "keep_me")

        self._assert_decrypted_sqlite_readable()

        # preflight_check 验证 config_ready=True 且不泄露密钥
        pf = preflight_check(
            config_path=self.config_path,
            xwechat_root=self.xwechat_root,
            user_home=str(self.tmp),
        )
        self.assertTrue(pf["config_ready"])
        self.assertNotIn(self.FAKE_MASTER_KEY[:12], json.dumps(pf, ensure_ascii=False))

    def test_scan_mode_with_synthetic_memory_chunks_and_salt_keys(self):
        # 构造模拟进程堆内存块：混入无关噪声、错误 key 以及两段真实 x'<enc_key><salt>'
        fake_noise = b"\x00random_heap_bytes_" + b"x'" + (b"f" * 96) + b"'_padding_"
        lit1 = f"x'{self.enc_key_contact}{self.salt_contact.hex()}'".encode("ascii")
        lit2 = f"x'{self.enc_key_session}{self.salt_session.hex()}'".encode("ascii")
        synthetic_chunks = [fake_noise + lit1 + b"\x00\x01\x02" + lit2 + b"_end"]

        result = setup_key_and_sync(
            mode="scan",
            config_path=self.config_path,
            decrypted_dir=self.decrypted_dir,
            xwechat_root=self.xwechat_root,
            user_home=str(self.tmp),
            memory_provider=lambda: synthetic_chunks,
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["source"], "mach_vm_readonly_scan")
        self.assertTrue(result["has_salt_key_map"])
        self.assertEqual(result["salt_key_count"], 2)
        self.assertEqual(result["sync"]["synced_count"], 2)

        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn(self.enc_key_contact[:12], serialized)
        self.assertNotIn(self.enc_key_session[:12], serialized)

        self._assert_decrypted_sqlite_readable()

    def test_cache_mode_imports_wx_cli_keys_toml(self):
        wx_cli_dir = self.tmp / ".wx-cli"
        wx_cli_dir.mkdir(parents=True, exist_ok=True)
        toml_content = f"""
[accounts."{self.FAKE_WXID_DIR}"]
account_id = "{self.FAKE_WXID_DIR}"
data_key = ""
wechat_version = "4.1.15"

[[accounts."{self.FAKE_WXID_DIR}".enc_keys]]
salt = "{self.salt_contact.hex()}"
enc_key = "{self.enc_key_contact}"

[[accounts."{self.FAKE_WXID_DIR}".enc_keys]]
salt = "{self.salt_session.hex()}"
enc_key = "{self.enc_key_session}"
"""
        (wx_cli_dir / "keys.toml").write_text(toml_content, encoding="utf-8")

        result = setup_key_and_sync(
            mode="cache",
            config_path=self.config_path,
            decrypted_dir=self.decrypted_dir,
            xwechat_root=self.xwechat_root,
            user_home=str(self.tmp),
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["source"], "cache:wx-cli")
        self.assertEqual(result["sync"]["synced_count"], 2)
        self._assert_decrypted_sqlite_readable()

    def test_lldb_hexdump_parser(self):
        raw_bytes = bytes.fromhex(self.FAKE_MASTER_KEY)
        line1 = "0x600001234000: " + " ".join(f"0x{b:02x}" for b in raw_bytes[:16])
        line2 = "0x600001234010: " + " ".join(f"0x{b:02x}" for b in raw_bytes[16:32])
        sample_out = f"(lldb) process attach\n{line1}\n{line2}\n(lldb) detach\n"
        parsed = wcdb_tool.parse_lldb_passphrase_output(sample_out)
        self.assertEqual(parsed, self.FAKE_MASTER_KEY)

    def test_tampered_adhoc_signature_is_blocked(self):
        # 创建一个临时假 App Bundle 并用 ad-hoc 签名，确认签名护栏准确识别并拒绝
        fake_app = self.tmp / "FakeWeChat.app"
        macos_dir = fake_app / "Contents/MacOS"
        macos_dir.mkdir(parents=True, exist_ok=True)
        plist_data = {
            "CFBundleIdentifier": "com.tencent.xinWeChat",
            "CFBundleExecutable": "FakeWeChat",
            "CFBundleShortVersionString": "4.1.15",
            "CFBundleVersion": "270115",
        }
        (fake_app / "Contents/Info.plist").write_bytes(plistlib.dumps(plist_data))
        sh_bin = macos_dir / "FakeWeChat"
        sh_bin.write_bytes(Path("/usr/bin/true").read_bytes())
        sh_bin.chmod(0o755)
        subprocess.run(
            ["/usr/bin/codesign", "--force", "--sign", "-", str(fake_app)],
            capture_output=True,
            check=True,
        )

        info = inspect_wechat_app(fake_app)
        self.assertTrue(info["signature_tampered"])
        self.assertFalse(info["signature_valid"])

        with self.assertRaises(PermissionError) as ctx:
            setup_key_and_sync(
                mode="scan",
                config_path=self.config_path,
                decrypted_dir=self.decrypted_dir,
                xwechat_root=self.xwechat_root,
                wechat_app_path=fake_app,
                user_home=str(self.tmp),
            )
        self.assertIn("签名已被篡改", str(ctx.exception))

    def test_cli_key_check_subprocess_json(self):
        env = dict(os.environ)
        env["WECHAT_KEY_OFFLINE_ONLY"] = "1"
        env["WECHAT_REAL_USER_HOME"] = str(self.tmp / "Containers/..").replace("/Containers/..", "")
        proc = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "cli.py"), "key-check", "--json"],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["status"], "ok")
        self.assertIn("wechat_app", payload)
        self.assertIn("sip", payload)
        self.assertIn("recommended_mode", payload)

    def test_version_routing_defaults_4_1_10_plus_to_wxkey(self):
        # 主线统一：4.1.10+ 与 4.2+ 一律默认免关 SIP 独立副本 wxkey（不再默认撞 lldb_42 / 关 SIP lldb）
        self.assertEqual(resolve_default_mode({"installed": True, "version": "4.1.15"}), "wxkey")
        self.assertEqual(resolve_default_mode({"installed": True, "version": "4.2.1"}), "wxkey")
        self.assertEqual(resolve_default_mode({"installed": True, "version": "4.1.10"}), "wxkey")
        self.assertEqual(resolve_default_mode({"installed": True, "version": "4.2.0"}), "wxkey")
        self.assertEqual(resolve_default_mode({"installed": True, "version": "4.3.0"}), "wxkey")
        # 未安装 / 未知版本也默认主线 wxkey
        self.assertEqual(resolve_default_mode({"installed": False, "version": ""}), "wxkey")
        self.assertEqual(resolve_default_mode({"installed": True, "version": ""}), "wxkey")
        # 仅 4.0.x ~ 4.1.9 旧版（密钥仍驻留内存）走 scan
        self.assertEqual(resolve_default_mode({"installed": True, "version": "4.1.9"}), "scan")
        self.assertEqual(resolve_default_mode({"installed": True, "version": "4.0.5"}), "scan")
        # lldb_42 / lldb 不再是任何版本的默认（降级为旧系统手动兜底）
        self.assertNotIn(
            resolve_default_mode({"installed": True, "version": "4.2.1"}), ("lldb_42", "lldb")
        )

    def test_lldb_fallback_4_1_15_writes_status_config_and_syncs(self):
        fake_app = self.tmp / "MockWeChat4115.app"
        (fake_app / "Contents").mkdir(parents=True, exist_ok=True)
        (fake_app / "Contents/Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": "com.tencent.xinWeChat",
            "CFBundleShortVersionString": "4.1.15",
            "CFBundleVersion": "270115",
        }))
        status_file = self.tmp / "wizard_status.json"

        result = setup_key_and_sync(
            mode="lldb",  # 4.1.15 关SIP兜底路线(auto 已改默认 wxkey,此处显式测兜底机制)
            config_path=self.config_path,
            decrypted_dir=self.decrypted_dir,
            xwechat_root=self.xwechat_root,
            wechat_app_path=fake_app,
            user_home=str(self.tmp),
            status_file=status_file,
            passphrase_provider=lambda: self.FAKE_MASTER_KEY,
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["requested_mode"], "lldb")
        self.assertEqual(result["effective_mode"], "lldb")
        self.assertEqual(result["source"], "lldb_commoncrypto_pbkdf2")
        self.assertEqual(result["sync"]["synced_count"], 2)

        # 验证状态文件权限 0600、最终状态 done 且零密钥泄露
        self.assertTrue(status_file.is_file())
        self.assertEqual(stat.S_IMODE(status_file.stat().st_mode), 0o600)
        st_raw = status_file.read_text(encoding="utf-8")
        self.assertNotIn(self.FAKE_MASTER_KEY[:10], st_raw)
        st_json = json.loads(st_raw)
        self.assertEqual(st_json["phase"], "done")
        self.assertEqual(st_json["synced_count"], 2)

        # 验证 config.json 0600 与 SyncEngine 解密结果可读
        self.assertEqual(stat.S_IMODE(self.config_path.stat().st_mode), 0o600)
        self._assert_decrypted_sqlite_readable()

    def test_lldb_timeout_records_clear_retry_status(self):
        fake_app = self.tmp / "MockWeChat4115.app"
        (fake_app / "Contents").mkdir(parents=True, exist_ok=True)
        (fake_app / "Contents/Info.plist").write_bytes(plistlib.dumps({
            "CFBundleShortVersionString": "4.1.15",
        }))
        status_file = self.tmp / "timeout_status.json"

        def _raise_timeout() -> str:
            raise wcdb_tool.CaptureTimeoutError("没抓到密钥，请在倒计时内到微信完成『退出登录 → 重新登录一次』后点击重试。")

        with self.assertRaises(wcdb_tool.CaptureTimeoutError):
            setup_key_and_sync(
                mode="lldb",
                config_path=self.config_path,
                decrypted_dir=self.decrypted_dir,
                xwechat_root=self.xwechat_root,
                wechat_app_path=fake_app,
                user_home=str(self.tmp),
                status_file=status_file,
                passphrase_provider=_raise_timeout,
            )

        self.assertTrue(status_file.is_file())
        st_json = json.loads(status_file.read_text(encoding="utf-8"))
        self.assertEqual(st_json["phase"], "timeout")
        self.assertEqual(st_json["error_code"], "CAPTURE_TIMEOUT")
        self.assertIn("倒计时", st_json["message"])

    def test_swift_wizard_state_machine_and_auth_builder_offline(self):
        # 1. 编译校验 AppleScript 系统授权脚本字节码合法（不弹窗，纯离线语法与编译检查）
        compiled_scpt = self.tmp / "auth_check.scpt"
        applescript_src = (
            "on run argv\n"
            "    set shCmd to item 1 of argv\n"
            "    return do shell script shCmd with administrator privileges\n"
            "end run\n"
        )
        subprocess.run(
            ["/usr/bin/osacompile", "-o", str(compiled_scpt), "-e", applescript_src],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertTrue(compiled_scpt.exists())

        # 2. 编译运行 Swift KeyWizardCore.swift 离线单元测试：验证版本分支、授权命令防注入、倒计时状态机与超时重试
        swift_test_main = self.tmp / "WizardCoreTests.swift"
        swift_test_main.write_text(
            """
import Foundation

func expect(_ cond: Bool, _ msg: String) {
    if !cond {
        fputs("SWIFT_TEST_FAIL: \\(msg)\\n", stderr)
        exit(1)
    }
}

@main
struct Runner {
    static func makePreflight(version: String, recMode: String? = nil) -> KeyPreflightResponse {
        return KeyPreflightResponse(
            status: "ok",
            config_exists: false,
            config_ready: false,
            config_detail: "unconfigured",
            configured_wxid: "",
            recommended_wxid: "wxid_demo_1234",
            recommended_mode: recMode,
            wechat_running: true,
            wechat_app: WeChatAppStatus(
                installed: true,
                path: "/Applications/WeChat.app",
                version: version,
                build: "270115",
                is_v4: true,
                is_4_1_10_plus: true,
                signature_valid: true,
                signature_tampered: false,
                signature_detail: "OK"
            ),
            sip: SipStatus(sip_disabled: true, detail: "disabled"),
            lldb: LldbStatus(lldb_ready: true, detail: "ready"),
            accounts: [],
            external_cache_available: false,
            external_cache_sources: []
        )
    }

    static func main() {
        // A. 版本分支：4.1.10+ 与 4.2+ 默认一律 wxkey，4.0~4.1.9 旧版保留 scan
        expect(KeyWizardStrategy.recommendedMode(for: makePreflight(version: "4.2.0")) == .wxkey, "4.2.0 must default to wxkey")
        expect(KeyWizardStrategy.recommendedMode(for: makePreflight(version: "4.2.1")) == .wxkey, "4.2.1 must default to wxkey")
        expect(KeyWizardStrategy.recommendedMode(for: makePreflight(version: "4.2.5")) == .wxkey, "4.2.5 must default to wxkey")
        expect(KeyWizardStrategy.recommendedMode(for: makePreflight(version: "4.1.15")) == .wxkey, "4.1.15 must default to wxkey")
        expect(KeyWizardStrategy.recommendedMode(for: makePreflight(version: "4.1.10")) == .wxkey, "4.1.10 must default to wxkey")
        expect(KeyWizardStrategy.recommendedMode(for: makePreflight(version: "4.1.5")) == .scan, "4.1.5 should use legacy scan")
        expect(KeyWizardStrategy.recommendedMode(for: makePreflight(version: "4.1.8")) == .scan, "4.1.8 should use legacy scan")

        let restoreCmd = KeyWizardStrategy.buildRestoreShellCommand(
            cliPath: "/mock/test user/repo's dir/cli.py",
            userHome: "/mock/test user"
        )
        expect(restoreCmd.contains("key-restore-wechat"), "restore command invokes key-restore-wechat")

        // B. 系统授权命令构造与防注入校验
        expect(KeyWizardStrategy.adminAuthorizationAppleScript.contains("with administrator privileges"), "must use native macOS admin prompt")
        expect(KeyWizardStrategy.sanitizeWxid("wxid_ok_12ab") == "wxid_ok_12ab", "valid wxid preserved")
        expect(KeyWizardStrategy.sanitizeWxid("bad; rm -rf /") == "", "malicious wxid stripped")
        let cmd = KeyWizardStrategy.buildPrivilegedShellCommand(
            cliPath: "/mock/test user/repo's dir/cli.py",
            mode: .lldb,
            wxid: "wxid_ok_12ab",
            userHome: "/mock/test user",
            statusFilePath: "/mock/test user/exports/st.json",
            timeoutSeconds: 180
        )
        expect(cmd.contains("--mode 'lldb'"), "command passes lldb mode")
        expect(cmd.contains("--status-file '/mock/test user/exports/st.json'"), "command passes status file")
        expect(KeyWizardStrategy.isUserCanceledAuthError("execution error: User canceled. (-128)"), "detects -128 cancel")

        // C. 向导状态机：正向流 (ready -> authorizing -> waitingRelogin 倒计时 -> syncing -> succeeded)
        let sm = KeyWizardStateMachine(initialMode: .lldb)
        sm.resetWithPreflight(makePreflight(version: "4.1.15"))
        expect(sm.stage == .ready(recommendedMode: .wxkey), "initial ready wxkey")

        sm.beginFlow(mode: .lldb, timeoutSeconds: 180)
        expect(sm.stage == .authorizing(mode: .lldb), "enters authorizing")
        expect(sm.stage.isBusy, "authorizing is busy")

        let t0: Double = 1_000_000.0
        sm.applyStatusEvent(WizardStatusFileEvent(
            phase: "waiting_relogin",
            message: "请退出重登",
            timestamp: t0,
            timeout_seconds: 180,
            deadline_epoch: t0 + 180.0,
            error_code: nil,
            account: nil,
            synced_count: nil
        ), nowEpoch: t0 + 5.0)
        expect(sm.stage == .waitingRelogin(remainingSeconds: 175, totalSeconds: 180), "countdown 175s")
        expect(KeyWizardStateMachine.formatCountdown(175) == "02:55", "formatted 02:55")

        sm.tickCountdown(nowEpoch: t0 + 60.0)
        expect(sm.stage == .waitingRelogin(remainingSeconds: 120, totalSeconds: 180), "countdown ticks to 120s")

        sm.applyStatusEvent(WizardStatusFileEvent(
            phase: "captured_syncing",
            message: "已抓到密钥，同步中",
            timestamp: t0 + 62.0,
            timeout_seconds: nil,
            deadline_epoch: nil,
            error_code: nil,
            account: nil,
            synced_count: nil
        ), nowEpoch: t0 + 62.0)
        expect(sm.stage == .syncing(message: "已抓到密钥，同步中"), "transitions to syncing")

        sm.finishProcess(
            exitCode: 0,
            response: KeySetupResponse(
                status: "ok",
                error_code: nil,
                error: nil,
                requested_mode: "lldb",
                effective_mode: "lldb",
                source: "lldb_commoncrypto_pbkdf2",
                account: "wxid_demo_1234",
                sync: SyncSummaryInfo(synced_count: 5, synced_files: ["contact.db"], duration_ms: 120.0)
            ),
            stderrText: ""
        )
        expect(sm.stage == .succeeded(account: "wxid_demo_1234", syncedCount: 5), "transitions to succeeded")
        expect(!sm.stage.isBusy, "succeeded is not busy")

        // D. 超时提示与重试迁移
        sm.beginFlow(mode: .lldb, timeoutSeconds: 180)
        sm.finishProcess(
            exitCode: 2,
            response: KeySetupResponse(
                status: "error",
                error_code: "CAPTURE_TIMEOUT",
                error: "没抓到密钥，请在倒计时内到微信完成『退出登录 → 重新登录一次』后点击重试。",
                requested_mode: "lldb",
                effective_mode: "lldb",
                source: nil,
                account: nil,
                sync: nil
            ),
            stderrText: ""
        )
        if case .timedOut(let m) = sm.stage {
            expect(m.contains("倒计时"), "timeout message mentions countdown")
        } else {
            expect(false, "expected timedOut stage")
        }

        // 点击重试应重新进入 authorizing(.lldb)
        sm.beginFlow(mode: .lldb, timeoutSeconds: 180)
        expect(sm.stage == .authorizing(mode: .lldb), "retry re-enters authorizing")

        // E. 取消系统密码授权框
        sm.finishProcess(exitCode: 1, response: nil, stderrText: "User canceled. (-128)")
        if case .failed(let fm, let canRetry) = sm.stage {
            expect(canRetry && fm.contains("取消"), "auth cancel allows retry with clear Chinese message")
        } else {
            expect(false, "expected failed stage on auth cancel")
        }

        // F. 微信 4.2+ 向导状态机完整迁移 (ready(.lldb42) -> authorizing -> preparingBundle42 -> waitingRelogin(is42Mode: true) -> restoringSignature42 -> syncing -> succeeded(restoredOfficialSig: true))
        let sm42 = KeyWizardStateMachine(initialMode: .lldb42)
        sm42.resetWithPreflight(makePreflight(version: "4.2.0"))
        expect(sm42.stage == .ready(recommendedMode: .wxkey), "initial ready wxkey")
        sm42.beginFlow(mode: .lldb42, timeoutSeconds: 180)
        expect(sm42.stage == .authorizing(mode: .lldb42), "4.2 enters authorizing")
        sm42.applyStatusEvent(WizardStatusFileEvent(phase: "temp_signing", message: "临时改签名约1分钟"), nowEpoch: t0)
        expect(sm42.stage == .preparingBundle42(message: "临时改签名约1分钟"), "4.2 enters preparingBundle42")
        sm42.applyStatusEvent(WizardStatusFileEvent(
            phase: "waiting_relogin",
            message: "请登录",
            timestamp: t0,
            timeout_seconds: 180,
            deadline_epoch: t0 + 180.0
        ), nowEpoch: t0 + 10.0)
        expect(sm42.stage == .waitingRelogin(remainingSeconds: 170, totalSeconds: 180, is42Mode: true), "4.2 waitingRelogin flag true")
        sm42.applyStatusEvent(WizardStatusFileEvent(phase: "restoring_signature", message: "秒还原官签"), nowEpoch: t0 + 20.0)
        expect(sm42.stage == .restoringSignature42(message: "秒还原官签"), "4.2 enters restoringSignature42")
        sm42.finishProcess(
            exitCode: 0,
            response: KeySetupResponse(
                status: "ok",
                requested_mode: "auto",
                effective_mode: "lldb_42",
                source: "lldb_42_temp_resign_restored",
                account: "wxid_demo_1234",
                official_signature_restored: true,
                sync: SyncSummaryInfo(synced_count: 8, synced_files: ["contact.db"], duration_ms: 88.0)
            ),
            stderrText: ""
        )
        expect(
            sm42.stage == .succeeded(account: "wxid_demo_1234", syncedCount: 8, restoredOfficialSig: true),
            "4.2 transitions to succeeded with restoredOfficialSig=true"
        )

        print("SWIFT_WIZARD_CORE_TESTS_OK")
    }
}
""",
            encoding="utf-8",
        )

        sdk_path = subprocess.check_output(["/usr/bin/xcrun", "--show-sdk-path"], text=True).strip()
        swiftc_path = subprocess.check_output(["/usr/bin/xcrun", "--find", "swiftc"], text=True).strip()
        swift_fe = Path(swiftc_path).parent / "swift-frontend"
        mc_dir = self.tmp / "swift_mc"
        mc_dir.mkdir(parents=True, exist_ok=True)
        obj_file = self.tmp / "wizard_tests.o"
        bin_file = self.tmp / "wizard_tests_bin"

        subprocess.run(
            [
                str(swift_fe),
                "-c",
                str(PROJECT_ROOT / "app/KeyWizardCore.swift"),
                str(swift_test_main),
                "-parse-as-library",
                "-whole-module-optimization",
                "-module-name",
                "WizardCoreTests",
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
        run_res = subprocess.run([str(bin_file)], capture_output=True, text=True, check=True)
        self.assertIn("SWIFT_WIZARD_CORE_TESTS_OK", run_res.stdout)

    def _compile_and_run_swift_core_test(self, test_name: str, test_src: str) -> str:
        """把 app/KeyWizardCore.swift 与给定测试 main 一起离线编译运行，返回 stdout。"""
        swift_test_main = self.tmp / f"{test_name}.swift"
        swift_test_main.write_text(test_src, encoding="utf-8")
        sdk_path = subprocess.check_output(["/usr/bin/xcrun", "--show-sdk-path"], text=True).strip()
        swiftc_path = subprocess.check_output(["/usr/bin/xcrun", "--find", "swiftc"], text=True).strip()
        swift_fe = Path(swiftc_path).parent / "swift-frontend"
        mc_dir = self.tmp / f"{test_name}_mc"
        mc_dir.mkdir(parents=True, exist_ok=True)
        obj_file = self.tmp / f"{test_name}.o"
        bin_file = self.tmp / f"{test_name}_bin"
        subprocess.run(
            [
                str(swift_fe), "-c",
                str(PROJECT_ROOT / "app/KeyWizardCore.swift"), str(swift_test_main),
                "-parse-as-library", "-whole-module-optimization",
                "-module-name", "SipGuideCoreTests",
                "-sdk", sdk_path, "-target", "arm64-apple-macos11.0",
                "-module-cache-path", str(mc_dir), "-o", str(obj_file),
            ],
            check=True,
        )
        subprocess.run(
            [
                "/usr/bin/clang", str(obj_file), "-isysroot", sdk_path,
                "-target", "arm64-apple-macos11.0",
                f"-L{sdk_path}/usr/lib/swift",
                f"-L{Path(swiftc_path).parent.parent}/lib/swift/macosx",
                "-Wl,-rpath,/usr/lib/swift", "-framework", "Foundation",
                "-o", str(bin_file),
            ],
            check=True,
        )
        return subprocess.run([str(bin_file)], capture_output=True, text=True, check=True).stdout

    def test_swift_sip_guide_state_machine_offline(self):
        """SIP 小白指引：未关→引导→检测(仍开)→再引导→检测(已关)→放行；只解析 csrutil 输出，不执行任何开关。"""
        src = """
import Foundation

func expect(_ cond: Bool, _ msg: String) {
    if !cond {
        fputs("SWIFT_TEST_FAIL: \\(msg)\\n", stderr)
        exit(1)
    }
}

@main
struct Runner {
    static func preflight(version: String, sipDisabled: Bool) -> KeyPreflightResponse {
        return KeyPreflightResponse(
            status: "ok", config_exists: false, config_ready: false, config_detail: "",
            configured_wxid: "", recommended_wxid: "", recommended_mode: nil,
            wechat_running: true,
            wechat_app: WeChatAppStatus(installed: true, path: "/Applications/WeChat.app", version: version,
                                        build: "1", signature_valid: true, signature_tampered: false,
                                        signature_detail: "ok"),
            sip: SipStatus(sip_disabled: sipDisabled, detail: ""),
            lldb: LldbStatus(lldb_ready: true, detail: ""),
            accounts: [], external_cache_available: false, external_cache_sources: []
        )
    }

    static func main() {
        // A. csrutil status 只读解析（与 python check_sip_status 口径一致）
        expect(SipGuideContent.parseCsrutilStatus("System Integrity Protection status: enabled.") == .enabled, "parse enabled")
        expect(SipGuideContent.parseCsrutilStatus("System Integrity Protection status: disabled.") == .disabled, "parse disabled")
        expect(SipGuideContent.parseCsrutilStatus(
            "System Integrity Protection status: enabled (Custom Configuration).\\n\\tDebugging Restrictions: disabled") == .disabled,
            "custom config with debugging restrictions disabled counts as disabled")
        expect(SipGuideContent.parseCsrutilStatus("") == .unknown, "empty output unknown")
        expect(SipGuideContent.parseCsrutilStatus("csrutil: command not found") == .unknown, "garbage unknown")
        expect(SipGuideContent.readOnlyStatusCommand == ["/usr/bin/csrutil", "status"], "only read-only status command")

        // B. 芯片识别
        expect(MacChipType.detect(unameMachine: "arm64") == .appleSilicon, "arm64 -> apple silicon")
        expect(MacChipType.detect(unameMachine: "x86_64") == .intel, "x86_64 -> intel")
        expect(MacChipType.detect(unameMachine: "x86_64", runningUnderRosetta: true) == .appleSilicon, "rosetta -> apple silicon")

        // C. 文案完整：两套步骤、每步都有“你会看到”、可逆说明与 csrutil enable
        let asSteps = SipGuideContent.steps(for: .appleSilicon)
        let intelSteps = SipGuideContent.steps(for: .intel)
        expect(asSteps.count == 6, "apple silicon has 6 steps")
        expect(intelSteps.count == 5, "intel has 5 steps")
        expect(asSteps.allSatisfy { !$0.youWillSee.isEmpty && !$0.detail.isEmpty }, "every AS step has youWillSee")
        expect(intelSteps.allSatisfy { !$0.youWillSee.isEmpty && !$0.detail.isEmpty }, "every intel step has youWillSee")
        expect(asSteps[1].youWillSee.contains("正在载入启动选项"), "AS power key step mentions loading options")
        expect(asSteps[2].title.contains("选项"), "AS options step")
        expect(asSteps[3].detail.contains("实用工具") && asSteps[3].detail.contains("终端"), "AS terminal step")
        expect(asSteps[4].detail.contains("csrutil disable") && asSteps[4].detail.contains("y"), "AS csrutil step")
        expect(asSteps[5].title.contains("重新启动"), "AS restart step")
        expect(intelSteps[0].detail.contains("Command") && intelSteps[0].detail.contains("R"), "intel Command+R")
        expect(SipGuideContent.intro.contains("不改微信") && SipGuideContent.intro.contains("不上传"), "intro promises")
        expect(SipGuideContent.reversibleNote.contains("csrutil enable"), "reversible note mentions enable")
        expect(SipGuideContent.reEnableSteps(for: .appleSilicon).joined().contains("csrutil enable"), "re-enable steps AS")
        expect(SipGuideContent.reEnableSteps(for: .intel).joined().contains("Command"), "re-enable steps intel")
        let plain = SipGuideContent.plainTextGuide(for: .appleSilicon)
        expect(plain.contains("第 6 步") && plain.contains("csrutil disable"), "plain text guide complete")

        // D. 何时拦截弹指引：4.1.x 免重签/旧版扫描且 SIP 开 -> 弹；4.2+/手动/缓存/SIP 已关 -> 不弹
        expect(KeyWizardStrategy.shouldShowSipGuide(mode: .lldb, preflight: preflight(version: "4.1.15", sipDisabled: false)), "lldb + SIP on -> guide")
        expect(KeyWizardStrategy.shouldShowSipGuide(mode: .scan, preflight: preflight(version: "4.0.5", sipDisabled: false)), "scan + SIP on -> guide")
        expect(!KeyWizardStrategy.shouldShowSipGuide(mode: .lldb, preflight: preflight(version: "4.1.15", sipDisabled: true)), "SIP off -> no guide")
        expect(!KeyWizardStrategy.shouldShowSipGuide(mode: .lldb42, preflight: preflight(version: "4.2.0", sipDisabled: false)), "4.2+ never needs SIP off")
        expect(!KeyWizardStrategy.shouldShowSipGuide(mode: .manual, preflight: preflight(version: "4.1.15", sipDisabled: false)), "manual paste no SIP")
        expect(!KeyWizardStrategy.shouldShowSipGuide(mode: .cache, preflight: preflight(version: "4.1.15", sipDisabled: false)), "cache no SIP")

        // E. 状态机：未关 -> 引导 -> 检测(仍开) -> 停留再引导 -> 检测(已关) -> 放行
        let sm = SipGuideStateMachine(chip: .appleSilicon)
        expect(sm.stage == .guiding(chip: .appleSilicon, lastCheckNote: nil), "starts guiding")
        expect(!sm.canProceedToKeyFetch, "cannot proceed before check")
        sm.selectChip(.intel)
        expect(sm.stage.chip == .intel, "user can switch to intel")
        sm.selectChip(.appleSilicon)
        expect(sm.beginCheck(), "begin check")
        expect(sm.isChecking && !sm.canProceedToKeyFetch, "checking blocks proceed")
        expect(!sm.beginCheck(), "no double check while running")
        sm.selectChip(.intel)
        expect(sm.stage.chip == .appleSilicon, "chip locked during check")
        sm.applyCheckResult(output: "System Integrity Protection status: enabled.", exitCode: 0)
        if case .guiding(let chip, let note) = sm.stage {
            expect(chip == .appleSilicon, "stays on same chip guide")
            expect(note?.contains("开启") == true, "explains still enabled and guides again")
        } else { expect(false, "still-enabled must return to guiding") }
        expect(!sm.canProceedToKeyFetch, "still enabled cannot proceed")

        sm.beginCheck()
        sm.applyCheckResult(output: "", exitCode: 1)
        if case .guiding(_, let note) = sm.stage {
            expect(note?.contains("没能确认") == true, "unknown output stays guiding")
        } else { expect(false, "unknown must return to guiding") }

        sm.beginCheck()
        sm.applyCheckLaunchFailure("找不到 csrutil")
        expect(!sm.canProceedToKeyFetch, "launch failure cannot proceed")

        sm.beginCheck()
        sm.applyCheckResult(output: "System Integrity Protection status: disabled.", exitCode: 0)
        expect(sm.stage == .confirmedDisabled(chip: .appleSilicon), "confirmed disabled")
        expect(sm.canProceedToKeyFetch, "disabled -> proceed allowed")
        expect(sm.checkAttempts == 4, "check attempts counted")

        // 迟到的结果（非 checking 状态）不应改动放行结论
        sm.applyCheckResult(output: "System Integrity Protection status: enabled.", exitCode: 0)
        expect(sm.canProceedToKeyFetch, "stale result ignored outside checking")

        // 再检测发现开启 -> 回到引导（例如用户已重开 SIP）
        sm.beginCheck()
        sm.applyCheckResult(output: "System Integrity Protection status: enabled.", exitCode: 0)
        expect(!sm.canProceedToKeyFetch, "re-check enabled revokes proceed")

        print("SWIFT_SIP_GUIDE_TESTS_OK")
    }
}
"""
        out = self._compile_and_run_swift_core_test("SipGuideCoreTests", src)
        self.assertIn("SWIFT_SIP_GUIDE_TESTS_OK", out)

    def _create_mock_official_app_42(self, app_path: Path) -> None:
        """在测试沙盒目录编译最小 arm64 测试 App，带模拟初始 entitlements（绝对不碰真实 /Applications/WeChat.app）。"""
        macos_dir = app_path / "Contents/MacOS"
        macos_dir.mkdir(parents=True, exist_ok=True)
        c_src = self.tmp / "mock_app_main.c"
        c_src.write_text("int main(void) { return 0; }\n", encoding="utf-8")
        bin_path = macos_dir / "MockWeChat"
        subprocess.run(
            ["/usr/bin/clang", "-target", "arm64-apple-macos11.0", str(c_src), "-o", str(bin_path)],
            check=True,
        )
        plist_data = {
            "CFBundleIdentifier": OFFICIAL_WECHAT_IDENTIFIER,
            "CFBundleExecutable": "MockWeChat",
            "CFBundleShortVersionString": "4.2.0",
            "CFBundleVersion": "280200",
        }
        (app_path / "Contents/Info.plist").write_bytes(plistlib.dumps(plist_data))
        orig_ent = self.tmp / "mock_orig_ent.plist"
        orig_ent.write_bytes(
            plistlib.dumps(
                {
                    "com.apple.application-identifier": f"{OFFICIAL_WECHAT_TEAM_ID}.{OFFICIAL_WECHAT_IDENTIFIER}",
                    "com.apple.developer.team-identifier": OFFICIAL_WECHAT_TEAM_ID,
                    "com.apple.security.app-sandbox": True,
                    "com.apple.security.network.client": True,
                }
            )
        )
        subprocess.run(
            ["/usr/bin/codesign", "--force", "--deep", "--sign", "-", "--entitlements", str(orig_ent), str(app_path)],
            capture_output=True,
            check=True,
        )

    @staticmethod
    def _read_bundle_entitlements(app_path: Path) -> dict:
        proc = subprocess.run(
            ["/usr/bin/codesign", "-d", "--entitlements", "-", "--xml", str(app_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        raw = proc.stdout or ""
        idx = raw.find("<?xml")
        if idx >= 0:
            return plistlib.loads(raw[idx:].encode("utf-8"))
        return {}

    def _sandbox_inspector(self, app_path: Path) -> dict:
        """基于内嵌 entitlements 状态模拟官方签名校验器：仅当保留初始 team-identifier 且未开启 get-task-allow 时视为官签。"""
        p = Path(app_path)
        info_plist = p / "Contents/Info.plist"
        if not p.exists() or not info_plist.exists():
            return {
                "installed": False,
                "path": str(p),
                "version": "",
                "build": "",
                "identifier": "",
                "team_identifier": "",
                "signature_valid": False,
                "signature_tampered": False,
                "signature_detail": "missing",
                "is_4_1_10_plus": False,
                "is_4_2_plus": False,
            }
        pl = plistlib.loads(info_plist.read_bytes())
        version = str(pl.get("CFBundleShortVersionString") or "4.2.0")
        ent = self._read_bundle_entitlements(p)
        is_official = (
            ent.get("com.apple.developer.team-identifier") == OFFICIAL_WECHAT_TEAM_ID
            and not ent.get("com.apple.security.get-task-allow", False)
        )
        return {
            "installed": True,
            "path": str(p),
            "version": version,
            "build": str(pl.get("CFBundleVersion") or ""),
            "identifier": OFFICIAL_WECHAT_IDENTIFIER,
            "team_identifier": OFFICIAL_WECHAT_TEAM_ID if is_official else "adhoc",
            "is_v4": True,
            "is_4_1_10_plus": True,
            "is_4_2_plus": True,
            "signature_valid": is_official,
            "signature_tampered": not is_official,
            "signature_detail": (
                f"腾讯官方原版签名完好 (TeamIdentifier={OFFICIAL_WECHAT_TEAM_ID})"
                if is_official
                else "检测到非官方临时签名 (adhoc)"
            ),
        }

    def test_salt_mapped_enc_key_merges_encrypted_wal_frames(self):
        plain_db = self.tmp / "wal_merge_src.sqlite"
        with sqlite3.connect(plain_db) as conn:
            conn.execute("PRAGMA page_size = 4096")
            conn.execute("CREATE TABLE seed_init (x INT)")
        hdr = bytearray(plain_db.read_bytes())
        hdr[20] = RESERVE_SIZE
        plain_db.write_bytes(hdr)
        with sqlite3.connect(plain_db) as conn:
            conn.execute("VACUUM")
            conn.execute("DROP TABLE seed_init")
            conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
            conn.execute("INSERT INTO notes VALUES (1, 'from_main')")
            conn.execute("INSERT INTO notes VALUES (2, 'before_wal')")
            conn.commit()
        raw_old = bytearray(plain_db.read_bytes())

        with sqlite3.connect(plain_db) as conn:
            conn.execute("UPDATE notes SET body = 'updated_via_wal' WHERE id = 2")
            conn.commit()
        raw_new = bytearray(plain_db.read_bytes())
        total_pages = len(raw_new) // PAGE_SIZE
        self.assertGreaterEqual(total_pages, 2)

        salt = bytes.fromhex("aabbccddeeff00112233445566778899")
        sub_enc_key = hashlib.pbkdf2_hmac("sha512", b"per-db-secret", salt, PBKDF2_ROUNDS, dklen=KEY_SIZE)
        mac_salt = bytes(b ^ 0x3A for b in salt)
        sub_mac_key = hashlib.pbkdf2_hmac("sha512", sub_enc_key, mac_salt, 2, dklen=KEY_SIZE)
        backend = default_backend()

        def _enc_pg(pg_bytes: bytes, pgno: int) -> bytes:
            iv = hashlib.md5(f"wal-iv-{pgno}-{pg_bytes[:24].hex()}".encode()).digest()
            enc = Cipher(algorithms.AES(sub_enc_key), modes.CBC(iv), backend=backend).encryptor()
            if pgno == 1:
                ct = enc.update(pg_bytes[SALT_SIZE : PAGE_SIZE - RESERVE_SIZE]) + enc.finalize()
                prefix = salt + ct + iv
                auth_data = prefix[SALT_SIZE:]
            else:
                ct = enc.update(pg_bytes[: PAGE_SIZE - RESERVE_SIZE]) + enc.finalize()
                prefix = ct + iv
                auth_data = prefix
            hm = hmac.new(sub_mac_key, digestmod=hashlib.sha512)
            hm.update(auth_data)
            hm.update(pgno.to_bytes(4, "little"))
            return prefix + hm.digest()

        enc_main = bytearray()
        for pn in range(1, (len(raw_old) // PAGE_SIZE) + 1):
            enc_main.extend(_enc_pg(bytes(raw_old[(pn - 1) * PAGE_SIZE : pn * PAGE_SIZE]), pn))

        wal_hdr = struct.pack(">IIIIII", 0x377F0682, 3007000, PAGE_SIZE, 1, 0x13572468, 0x24681357)
        ck0, ck1 = _wal_checksum(wal_hdr, "<")
        wal_buf = bytearray(wal_hdr + struct.pack(">II", ck0, ck1))
        enc_pg2 = _enc_pg(bytes(raw_new[PAGE_SIZE : 2 * PAGE_SIZE]), 2)
        fhdr = struct.pack(">IIII", 2, total_pages, 0x13572468, 0x24681357)
        ck0, ck1 = _wal_checksum(fhdr[:8] + enc_pg2, "<", (ck0, ck1))
        wal_buf.extend(fhdr + struct.pack(">II", ck0, ck1) + enc_pg2)

        src_db = self.tmp / "sub_wal.db"
        src_wal = self.tmp / "sub_wal.db-wal"
        dst_db = self.tmp / "sub_wal_out.db"
        src_db.write_bytes(bytes(enc_main))
        src_wal.write_bytes(bytes(wal_buf))

        # 主 key_hex 与 sub_enc_key 完全不同，必须走候选 0 salt_mapped_enc_key 并返回 4 元组带 mac_key 合并 WAL
        dec = WeChatDecryptor("00" * 31 + "01", salt_keys={salt.hex(): sub_enc_key.hex()})
        ok, mode, ret_enc = dec.verify_key(src_db)
        self.assertTrue(ok)
        self.assertEqual(mode, "salt_mapped_enc_key")
        self.assertEqual(ret_enc, sub_enc_key)
        self.assertTrue(dec.decrypt_file(src_db, dst_db))

        with sqlite3.connect(dst_db) as conn:
            rows = dict(conn.execute("SELECT id, body FROM notes").fetchall())
        self.assertEqual(rows, {1: "from_main", 2: "updated_via_wal"})

    def test_lldb_multi_passphrase_parser_and_42_offline_guard(self):
        k1 = "11" * 32
        k2 = "22" * 32
        z0 = "00" * 32

        def _fmt(hex_key: str, addr: int) -> str:
            b = bytes.fromhex(hex_key)
            l1 = f"0x{addr:012x}: " + " ".join(f"0x{x:02x}" for x in b[:16])
            l2 = f"0x{addr + 16:012x}: " + " ".join(f"0x{x:02x}" for x in b[16:32])
            return f"{l1}\n{l2}"

        sample = f"(lldb) attach\n{_fmt(k1, 0x60001000)}\n(lldb) continue\n{_fmt(z0, 0x60002000)}\n{_fmt(k2, 0x60003000)}\n{_fmt(k1, 0x60004000)}\n"
        self.assertEqual(wcdb_tool.parse_all_lldb_passphrases(sample), [k1, k2])

        with self.assertRaises(RuntimeError) as ctx1:
            wcdb_tool.capture_multi_passphrases_lldb_42(timeout=20)
        self.assertIn("WECHAT_KEY_OFFLINE_ONLY", str(ctx1.exception))

        with self.assertRaises(RuntimeError) as ctx2:
            restore_official_wechat_bundle(wechat_app_path=Path("/Applications/WeChat.app"))
        self.assertIn("WECHAT_KEY_OFFLINE_ONLY", str(ctx2.exception))

    def test_42_temp_resign_capture_and_immediate_restore_happy_path(self):
        mock_app = self.tmp / "MockWeChat42.app"
        self._create_mock_official_app_42(mock_app)
        backup_app = default_backup_app_path(mock_app)

        # 构造由第二个派生主密码加密的 sns.db，验证 4.2+ 多库密钥合并派生
        second_master = "b2" * 32
        salt_sns = bytes.fromhex("0102030405060708090a0b0c0d0e0f10")
        build_synthetic_encrypted_wcdb(
            self.db_storage / "sns/sns.db",
            second_master,
            salt_sns,
            "sns_42_multi_key_ok",
        )

        observed_during_capture: dict = {}
        kill_count = 0

        def _fake_killer() -> None:
            nonlocal kill_count
            kill_count += 1

        def _capture_mock_keys() -> list[str]:
            # 在临时重签窗口内，核验原有 app-sandbox 保留、get-task-allow=true 已生效、且二进制可正常执行
            ent_now = self._read_bundle_entitlements(mock_app)
            observed_during_capture["ent"] = ent_now
            observed_during_capture["backup_exists"] = backup_app.exists()
            observed_during_capture["backup_official"] = self._sandbox_inspector(backup_app)["signature_valid"]
            exec_res = subprocess.run([str(mock_app / "Contents/MacOS/MockWeChat")], check=False)
            observed_during_capture["exec_rc"] = exec_res.returncode
            return [self.FAKE_MASTER_KEY, second_master]

        status_file = self.tmp / "status_42_ok.json"
        history: list[str] = []
        result = setup_key_and_sync(
            mode="lldb_42",  # 4.2 临时重签兜底路线(auto 已改默认 wxkey,此处显式测兜底机制)
            config_path=self.config_path,
            decrypted_dir=self.decrypted_dir,
            xwechat_root=self.xwechat_root,
            wechat_app_path=mock_app,
            backup_app_path=backup_app,
            user_home=str(self.tmp),
            status_file=status_file,
            inspector=self._sandbox_inspector,
            process_killer=_fake_killer,
            passphrase_list_provider=_capture_mock_keys,
            state_history_out=history,
        )

        # 1. 验证临时重签窗口期间 entitlements 与备份状态
        self.assertTrue(observed_during_capture["ent"].get("com.apple.security.get-task-allow"))
        self.assertTrue(observed_during_capture["ent"].get("com.apple.security.app-sandbox"))
        self.assertNotIn("com.apple.developer.team-identifier", observed_during_capture["ent"])
        self.assertTrue(observed_during_capture["backup_exists"])
        self.assertTrue(observed_during_capture["backup_official"])
        self.assertEqual(observed_during_capture["exec_rc"], 0)

        # 2. 验证结束后已秒级还原官方备份并校验 TeamIdentifier=5A4RE8SF68
        self.assertEqual(
            history,
            [
                "idle",
                "verifying_official",
                "backing_up",
                "temp_resigning",
                "capturing_keys",
                "restoring_official",
                "restored_verified",
            ],
        )
        self.assertFalse(backup_app.exists())
        final_info = self._sandbox_inspector(mock_app)
        self.assertTrue(final_info["signature_valid"])
        self.assertEqual(final_info["team_identifier"], OFFICIAL_WECHAT_TEAM_ID)

        # 3. 验证全库密钥派生、config.json(0600) 落盘与三库解密可读
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["effective_mode"], "lldb_42")
        self.assertTrue(result["official_signature_restored"])
        self.assertEqual(result["salt_key_count"], 3)
        self.assertEqual(result["sync"]["synced_count"], 3)
        self._assert_decrypted_sqlite_readable()
        with sqlite3.connect(self.decrypted_dir / "sns.db") as conn:
            sns_note = conn.execute("SELECT note FROM test_records ORDER BY id ASC").fetchone()[0]
        self.assertEqual(sns_note, "sns_42_multi_key_ok")

    def test_42_rollback_on_every_failure_stage(self):
        mock_app = self.tmp / "MockWeChat42Rollback.app"
        self._create_mock_official_app_42(mock_app)
        backup_app = default_backup_app_path(mock_app)

        def _make_failing_runner(fail_keyword: str):
            def _runner(cmd: list[str]) -> subprocess.CompletedProcess:
                joined = " ".join(cmd)
                if fail_keyword == "export_ent" and "--entitlements" in joined and "-d" in cmd:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="mock export failure")
                if fail_keyword == "plistbuddy" and "PlistBuddy" in joined and ("Set" in joined or "Add" in joined):
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="mock plistbuddy failure")
                if fail_keyword == "codesign_sign" and "--sign" in cmd:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="mock codesign failure")
                if fail_keyword == "xattr" and "xattr" in joined:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="mock xattr failure")
                return subprocess.run(cmd, capture_output=True, text=True, check=False)

            return _runner

        for stage_tag in ("export_ent", "plistbuddy", "codesign_sign", "xattr"):
            hist: list[str] = []
            with self.assertRaises(RuntimeError, msg=f"stage {stage_tag} must raise"):
                setup_key_and_sync(
                    mode="lldb_42",
                    config_path=self.config_path,
                    decrypted_dir=self.decrypted_dir,
                    xwechat_root=self.xwechat_root,
                    wechat_app_path=mock_app,
                    backup_app_path=backup_app,
                    user_home=str(self.tmp),
                    inspector=self._sandbox_inspector,
                    cmd_runner=_make_failing_runner(stage_tag),
                    passphrase_list_provider=lambda: [self.FAKE_MASTER_KEY],
                    state_history_out=hist,
                )
            self.assertEqual(hist[-1], "restored_verified", f"stage {stage_tag} must rollback to restored_verified")
            self.assertFalse(backup_app.exists(), f"backup must be consumed on rollback ({stage_tag})")
            restored = self._sandbox_inspector(mock_app)
            self.assertTrue(restored["signature_valid"], f"official sig must be restored after {stage_tag}")
            self.assertEqual(restored["team_identifier"], OFFICIAL_WECHAT_TEAM_ID)

        # 阶段 5：LLDB 登录等待超时 -> 立即回滚官签 + 状态文件记录 official_signature_restored=True
        timeout_status = self.tmp / "status_42_timeout.json"
        hist_timeout: list[str] = []

        def _raise_42_timeout() -> list[str]:
            # 确认此时确实处于临时重签态
            self.assertFalse(self._sandbox_inspector(mock_app)["signature_valid"])
            raise wcdb_tool.CaptureTimeoutError("等待登录超时")

        with self.assertRaises(wcdb_tool.CaptureTimeoutError):
            setup_key_and_sync(
                mode="lldb_42",
                config_path=self.config_path,
                decrypted_dir=self.decrypted_dir,
                xwechat_root=self.xwechat_root,
                wechat_app_path=mock_app,
                backup_app_path=backup_app,
                user_home=str(self.tmp),
                status_file=timeout_status,
                inspector=self._sandbox_inspector,
                passphrase_list_provider=_raise_42_timeout,
                state_history_out=hist_timeout,
            )
        self.assertEqual(hist_timeout[-1], "restored_verified")
        self.assertTrue(self._sandbox_inspector(mock_app)["signature_valid"])
        st_payload = json.loads(timeout_status.read_text(encoding="utf-8"))
        self.assertEqual(st_payload["phase"], "timeout")
        self.assertTrue(st_payload["official_signature_restored"])

        # 阶段 6：捕获到的密码 HMAC 不匹配 -> 官签依然已恢复，config.json 未被写入
        hist_hmac: list[str] = []
        with self.assertRaises(RuntimeError):
            setup_key_and_sync(
                mode="lldb_42",
                config_path=self.config_path,
                decrypted_dir=self.decrypted_dir,
                xwechat_root=self.xwechat_root,
                wechat_app_path=mock_app,
                backup_app_path=backup_app,
                user_home=str(self.tmp),
                inspector=self._sandbox_inspector,
                passphrase_list_provider=lambda: ["ff" * 32],
                state_history_out=hist_hmac,
            )
        self.assertEqual(hist_hmac[-1], "restored_verified")
        self.assertTrue(self._sandbox_inspector(mock_app)["signature_valid"])
        self.assertFalse(self.config_path.exists())

    def test_42_stale_backup_auto_heals_on_preflight_and_next_run(self):
        mock_app = self.tmp / "MockWeChat42Heal.app"
        self._create_mock_official_app_42(mock_app)
        backup_app = default_backup_app_path(mock_app)

        # 模拟上次断电：先克隆完好官方备份，再把主包改成临时重签态残留
        subprocess.run(["/bin/cp", "-cR", str(mock_app), str(backup_app)], check=True)
        ent_tmp = self.tmp / "tamper_ent.plist"
        prepare_temp_entitlements_plist(mock_app, ent_tmp)
        subprocess.run(
            ["/usr/bin/codesign", "--force", "--deep", "--sign", "-", "--entitlements", str(ent_tmp), str(mock_app)],
            capture_output=True,
            check=True,
        )
        ent_tmp.unlink(missing_ok=True)
        self.assertFalse(self._sandbox_inspector(mock_app)["signature_valid"])
        self.assertTrue(self._sandbox_inspector(backup_app)["signature_valid"])

        # 1. preflight_check 识别 pending_official_backup=True 且不永久锁死向导
        pf = preflight_check(
            config_path=self.config_path,
            xwechat_root=self.xwechat_root,
            wechat_app_path=mock_app,
            backup_app_path=backup_app,
            user_home=str(self.tmp),
            inspector=self._sandbox_inspector,
        )
        self.assertTrue(pf["pending_official_backup"])
        self.assertFalse(pf["wechat_app"]["signature_tampered"])
        self.assertEqual(pf["recommended_mode"], "wxkey")  # 4.2 主线改为默认 wxkey

        # 2. 下次执行状态机首先触发 recovering_stale_backup 自愈，最终完成同步并保持官签
        hist: list[str] = []
        res = setup_key_and_sync(
            mode="lldb_42",
            config_path=self.config_path,
            decrypted_dir=self.decrypted_dir,
            xwechat_root=self.xwechat_root,
            wechat_app_path=mock_app,
            backup_app_path=backup_app,
            user_home=str(self.tmp),
            inspector=self._sandbox_inspector,
            passphrase_list_provider=lambda: [self.FAKE_MASTER_KEY],
            state_history_out=hist,
        )
        self.assertIn("recovering_stale_backup", hist)
        self.assertEqual(hist[-1], "restored_verified")
        self.assertEqual(res["status"], "ok")
        self.assertFalse(backup_app.exists())
        self.assertTrue(self._sandbox_inspector(mock_app)["signature_valid"])


if __name__ == "__main__":
    unittest.main()
