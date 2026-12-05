#!/usr/bin/env python3
"""
多账号切换、独立目录隔离与钥匙串安全管理全链路测试
（100% 合成 SQLCipher 4 加密测试库，零真实密钥，零接触本机真实微信与真实登录钥匙串）

覆盖：
1. 老单账号 config.json 自动迁移为“账号1”：保留原有 decrypted/ 与 .msg_index.sqlite 路径与 inode，不触发重同步；密钥自动迁入钥匙串并从 config.json 移除明文。
2. 双合成 SQLCipher 4 加密账号（主号 + 小号）：各自独立数据目录（解密副本、索引、导出缓存、状态库隔离）与账号级并发锁隔离。
3. 钥匙安全存取：macOS 钥匙串优先（service 名含 `local-wechat-extractor` + `wxid`，同时覆盖 Mock 后端与独立临时 `.keychain-db` 真实 `security -i` 往返）、钥匙串不可用时自动退回 0600 config.json 并返回风险提示、重新获取密钥、全程零明文泄露。
4. Web API (`/api/accounts`, `/api/accounts/switch`, `/api/accounts/key_setup`, `/api/accounts/delete`) 与各业务查询接口 (`/api/sessions`, `/api/messages`, `/api/moments`, `/api/analytics/overview`) 切换即生效且无跨号缓存串扰。
5. 只读 MCP 工具默认跟随当前账号，且全部支持可选 `account` 参数（按 wxid / 昵称 / “账号1” 路由）。
6. 删除账号强制二次确认：仅删除工作台自身副本与钥匙，绝不触碰微信原始加密数据库文件。
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import importlib.util
import json
import os
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Callable, Dict

from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from decryptor import (
    IV_SIZE,
    KEY_SIZE,
    PAGE_SIZE,
    PBKDF2_ROUNDS,
    RESERVE_SIZE,
    SALT_SIZE,
    SQLITE_HEADER,
)
from modules.account_manager import (
    AccountManager,
    InMemoryKeychainBackend,
    MacOSKeychainBackend,
    build_keychain_service_name,
)
from modules.key_manager import setup_key_and_sync
from modules.mcp_server import WeChatMCPServer
from modules.shard_index import build_or_update_msg_index
from modules.sync_engine import SyncEngine

SERVER_PATH = PROJECT_ROOT / "web" / "server.py"
SPEC = importlib.util.spec_from_file_location("wechat_web_server_multi_acct_test", SERVER_PATH)
web_server = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(web_server)


def encrypt_sqlite_to_sqlcipher4(
    dst_enc_db: Path,
    master_key_hex: str,
    salt: bytes,
    populate_fn: Callable[[sqlite3.Connection], None],
) -> bytes:
    """构建真实 SQLCipher 4 (WCDB 4.x) 多页加密数据库，返回原始加密字节供完整性比对。"""
    assert len(salt) == SALT_SIZE
    dst_enc_db.parent.mkdir(parents=True, exist_ok=True)
    plain_tmp = dst_enc_db.with_suffix(".plain_tmp")
    if plain_tmp.exists():
        plain_tmp.unlink()

    conn = sqlite3.connect(str(plain_tmp))
    conn.execute("PRAGMA page_size = 4096;")
    conn.execute("PRAGMA user_version = 1;")
    conn.commit()
    conn.close()

    hdr_buf = bytearray(plain_tmp.read_bytes())
    hdr_buf[20] = RESERVE_SIZE
    struct.pack_into(">H", hdr_buf, 105, PAGE_SIZE - RESERVE_SIZE)
    plain_tmp.write_bytes(bytes(hdr_buf))

    conn = sqlite3.connect(str(plain_tmp))
    try:
        populate_fn(conn)
        conn.commit()
    finally:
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
        iv = hashlib.sha256(f"{dst_enc_db.name}-iv-{page_no}".encode("utf-8")).digest()[:IV_SIZE]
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

    final_bytes = bytes(out_bytes)
    dst_enc_db.write_bytes(final_bytes)
    return final_bytes


def build_synthetic_account_xwechat(
    xwechat_root: Path,
    wxid_dir_name: str,
    base_wxid: str,
    self_nickname: str,
    self_avatar: str,
    peer_wxid: str,
    peer_remark: str,
    chat_message_text: str,
    moment_text: str,
    master_key_hex: str,
    seed_prefix: str,
) -> Dict[str, bytes]:
    """在模拟微信沙盒 xwechat_files 下为一个合成账号创建完整的 SQLCipher 4 加密分库。"""
    db_storage = xwechat_root / wxid_dir_name / "db_storage"
    hashes: Dict[str, bytes] = {}

    def _salt(tag: str) -> bytes:
        return hashlib.md5(f"{seed_prefix}:{tag}".encode("utf-8")).digest()

    def _pop_contact(conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE name2id (username TEXT);
            CREATE TABLE contact (
                username TEXT, alias TEXT, remark TEXT, nick_name TEXT,
                small_head_url TEXT, big_head_url TEXT,
                local_type INTEGER, verify_flag INTEGER, description TEXT
            );
            CREATE TABLE stranger (
                username TEXT, alias TEXT, remark TEXT, nick_name TEXT,
                small_head_url TEXT, big_head_url TEXT
            );
            """
        )
        conn.execute("INSERT INTO name2id VALUES (?)", (base_wxid,))
        conn.execute("INSERT INTO name2id VALUES (?)", (peer_wxid,))
        conn.execute(
            "INSERT INTO contact VALUES (?, '', '', ?, ?, ?, 1, 0, '')",
            (base_wxid, self_nickname, self_avatar, self_avatar),
        )
        conn.execute(
            "INSERT INTO contact VALUES (?, '', ?, ?, '', '', 1, 0, '')",
            (peer_wxid, peer_remark, peer_remark),
        )

    def _pop_session(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE SessionTable (
                username TEXT, unread_count INTEGER, summary TEXT,
                last_timestamp INTEGER, last_sender_display_name TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO SessionTable VALUES (?, 1, ?, 1764800100, '')",
            (peer_wxid, chat_message_text),
        )

    def _pop_message0(conn: sqlite3.Connection) -> None:
        tbl = "Msg_" + hashlib.md5(peer_wxid.encode("utf-8")).hexdigest()
        conn.execute("CREATE TABLE Name2Id (user_name TEXT)")
        conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (1, ?)", (base_wxid,))
        conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (2, ?)", (peer_wxid,))
        conn.execute(
            f"""
            CREATE TABLE {tbl} (
                local_id INTEGER PRIMARY KEY,
                server_id INTEGER,
                local_type INTEGER,
                real_sender_id INTEGER,
                create_time INTEGER,
                message_content BLOB,
                compress_content BLOB,
                packed_info_data BLOB
            )
            """
        )
        conn.execute(
            f"INSERT INTO {tbl} VALUES (1, 9001, 1, 2, 1764800050, ?, NULL, NULL)",
            (chat_message_text,),
        )
        conn.execute(
            f"INSERT INTO {tbl} VALUES (2, 9002, 1, 1, 1764800100, ?, NULL, NULL)",
            (f"本人回复:{seed_prefix}_OK",),
        )

    def _pop_sns(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE SnsTimeLine (
                tid INTEGER PRIMARY KEY,
                user_name TEXT,
                create_time INTEGER,
                content_type INTEGER,
                content BLOB
            )
            """
        )
        xml = (
            f"<TimelineObject><id>8800{seed_prefix}</id>"
            f"<username>{peer_wxid}</username>"
            f"<createTime>1764800200</createTime>"
            f"<contentDesc>{moment_text}</contentDesc>"
            f"<ContentObject><contentStyle>2</contentStyle></ContentObject>"
            f"</TimelineObject>"
        )
        conn.execute(
            "INSERT INTO SnsTimeLine VALUES (?, ?, 1764800200, 2, ?)",
            (88001 if seed_prefix == "acct1" else 88002, peer_wxid, xml.encode("utf-8")),
        )

    for rel_path, fn in (
        ("contact/contact.db", _pop_contact),
        ("session/session.db", _pop_session),
        ("message/message_0.db", _pop_message0),
        ("sns/sns.db", _pop_sns),
    ):
        raw_enc = encrypt_sqlite_to_sqlcipher4(
            db_storage / rel_path,
            master_key_hex,
            _salt(rel_path),
            fn,
        )
        hashes[rel_path] = hashlib.sha256(raw_enc).hexdigest()

    return hashes


class MultiAccountSwitchAndKeySecurityTests(unittest.TestCase):
    # 纯合成测试假密钥（绝非真实密钥）
    SYNTH_KEY_1 = "11" * 32
    SYNTH_KEY_2 = "ee" * 32
    SYNTH_KEY_2_NEW = "ab" * 32

    WXID_1 = "wxid_a1_1a2b"
    BASE_WXID_1 = "wxid_a1"
    WXID_2 = "wxid_b2_3c4d"
    BASE_WXID_2 = "wxid_b2"

    def setUp(self) -> None:
        self._old_offline = os.environ.get("WECHAT_KEY_OFFLINE_ONLY")
        os.environ["WECHAT_KEY_OFFLINE_ONLY"] = "1"
        self.tmp_obj = tempfile.TemporaryDirectory(prefix="wx_multi_acct_test_")
        self.root = Path(self.tmp_obj.name)

        self.xwechat_root = self.root / "Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files"
        self.cfg_path = self.root / "config.json"
        self.base_dec_dir = self.root / "decrypted"
        self.base_exp_dir = self.root / "exports"

        self.src_hashes_1 = build_synthetic_account_xwechat(
            self.xwechat_root,
            wxid_dir_name=self.WXID_1,
            base_wxid=self.BASE_WXID_1,
            self_nickname="主号阿尔法",
            self_avatar="https://avatar.invalid/alpha.png",
            peer_wxid="wxid_peer_a",
            peer_remark="阿尔法专属客户",
            chat_message_text="主号阿尔法独有的年度合同纪要A1",
            moment_text="主号阿尔法专属朋友圈动态M1",
            master_key_hex=self.SYNTH_KEY_1,
            seed_prefix="acct1",
        )
        self.src_hashes_2 = build_synthetic_account_xwechat(
            self.xwechat_root,
            wxid_dir_name=self.WXID_2,
            base_wxid=self.BASE_WXID_2,
            self_nickname="小号贝塔",
            self_avatar="https://avatar.invalid/beta.png",
            peer_wxid="wxid_peer_b",
            peer_remark="贝塔专属伙伴",
            chat_message_text="小号贝塔独有的项目排期确认B2",
            moment_text="小号贝塔专属朋友圈动态M2",
            master_key_hex=self.SYNTH_KEY_2,
            seed_prefix="acct2",
        )

        self.mock_keychain = InMemoryKeychainBackend()

    def tearDown(self) -> None:
        if self._old_offline is None:
            os.environ.pop("WECHAT_KEY_OFFLINE_ONLY", None)
        else:
            os.environ["WECHAT_KEY_OFFLINE_ONLY"] = self._old_offline
        self.tmp_obj.cleanup()

    def _prepare_legacy_single_account_state(self) -> Dict[str, tuple]:
        """模拟升级前状态：单账号 config.json + 已解密好的主号根目录副本与索引。"""
        from decryptor import WeChatDecryptor

        dec = WeChatDecryptor(self.SYNTH_KEY_1)
        dec.batch_decrypt(self.xwechat_root / self.WXID_1 / "db_storage", self.base_dec_dir)
        build_or_update_msg_index(self.base_dec_dir)

        legacy_cfg = {
            "decryptKey": self.SYNTH_KEY_1,
            "myWxid": self.WXID_1,
            "dbPath": str(self.xwechat_root),
            "imageXorKey": 0xDF,
            "imageAesKey": "1234567890abcdef",
        }
        self.cfg_path.write_text(json.dumps(legacy_cfg, indent=2), encoding="utf-8")
        os.chmod(self.cfg_path, 0o600)

        msg_st = (self.base_dec_dir / "message_0.db").stat()
        idx_st = (self.base_dec_dir / ".msg_index.sqlite").stat()
        return {
            "msg_sig": (msg_st.st_ino, msg_st.st_mtime_ns, msg_st.st_size),
            "idx_sig": (idx_st.st_ino, idx_st.st_mtime_ns, idx_st.st_size),
        }

    def test_legacy_migration_preserves_paths_no_resync_and_moves_key_to_keychain(self) -> None:
        before = self._prepare_legacy_single_account_state()

        mgr = AccountManager(
            config_path=self.cfg_path,
            base_decrypted_dir=self.base_dec_dir,
            base_exports_dir=self.base_exp_dir,
            keychain_backend=self.mock_keychain,
            read_only=False,
        )
        state = mgr.ensure_migrated()
        self.assertEqual(state["currentAccount"], self.WXID_1)

        # 1. 验证老配置自动迁移为“账号1”，且探测到昵称头像与既有路径
        pub = mgr.list_accounts_public()
        self.assertEqual(pub["count"], 1)
        acct1 = pub["accounts"][0]
        self.assertEqual(acct1["wxid"], self.WXID_1)
        self.assertEqual(acct1["label"], "账号1")
        self.assertEqual(acct1["nickname"], "主号阿尔法")
        self.assertEqual(acct1["avatar_url"], "https://avatar.invalid/alpha.png")
        self.assertEqual(Path(acct1["decrypted_dir"]), self.base_dec_dir)
        self.assertTrue(acct1["key_saved"])
        self.assertEqual(acct1["key_status_label"], "已保存")
        self.assertEqual(acct1["key_storage"], "keychain")

        # 2. 验证钥匙串 service 名带 local-wechat-extractor + wxid，且磁盘 config.json 已剥离明文密钥
        expected_svc = build_keychain_service_name(self.WXID_1)
        self.assertIn("local-wechat-extractor", expected_svc)
        self.assertIn(self.WXID_1, expected_svc)
        self.assertTrue(self.mock_keychain.has_raw_entry(self.WXID_1))

        disk_cfg_raw = self.cfg_path.read_text(encoding="utf-8")
        self.assertNotIn(self.SYNTH_KEY_1[:12], disk_cfg_raw)
        self.assertEqual(stat.S_IMODE(self.cfg_path.stat().st_mode), 0o600)

        # 3. 验证 SyncEngine 检查无需重同步，主号既有解密库与索引 inode/mtime 完全不变
        engine = SyncEngine(
            config_path=self.cfg_path,
            account=self.WXID_1,
            keychain_backend=self.mock_keychain,
        )
        statuses = engine.check_status()
        self.assertFalse(any(it["needs_sync"] for it in statuses if it["src_exists"]))
        sync_res = engine.sync(force=False)
        self.assertFalse(sync_res["has_updates"])

        msg_after = (self.base_dec_dir / "message_0.db").stat()
        idx_after = (self.base_dec_dir / ".msg_index.sqlite").stat()
        self.assertEqual(before["msg_sig"], (msg_after.st_ino, msg_after.st_mtime_ns, msg_after.st_size))
        self.assertEqual(before["idx_sig"], (idx_after.st_ino, idx_after.st_mtime_ns, idx_after.st_size))

    def test_legacy_migration_without_contact_db_defaults_nickname_to_account_1(self) -> None:
        legacy_cfg = {
            "decryptKey": self.SYNTH_KEY_1,
            "myWxid": self.WXID_1,
            "dbPath": str(self.xwechat_root),
        }
        self.cfg_path.write_text(json.dumps(legacy_cfg), encoding="utf-8")
        mgr = AccountManager(
            config_path=self.cfg_path,
            base_decrypted_dir=self.base_dec_dir,
            base_exports_dir=self.base_exp_dir,
            keychain_backend=self.mock_keychain,
        )
        mgr.ensure_migrated()
        acct = mgr.get_account_public(self.WXID_1)
        self.assertEqual(acct["label"], "账号1")
        self.assertEqual(acct["nickname"], "账号1")
        self.assertEqual(acct["display_name"], "账号1")

    def test_keychain_unavailable_falls_back_to_0600_config_with_warning(self) -> None:
        broken_kc = InMemoryKeychainBackend(available=True, fail_write=True, fail_read=True)
        res = setup_key_and_sync(
            mode="manual",
            config_path=self.cfg_path,
            decrypted_dir=self.base_dec_dir,
            target_wxid=self.WXID_1,
            xwechat_root=self.xwechat_root,
            manual_key_hex=self.SYNTH_KEY_1,
            user_home=str(self.root),
            keychain_backend=broken_kc,
        )
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["key_storage"], "config_0600")
        self.assertTrue(res["key_warning"])
        self.assertEqual(stat.S_IMODE(self.cfg_path.stat().st_mode), 0o600)

        mgr = AccountManager(
            config_path=self.cfg_path,
            base_decrypted_dir=self.base_dec_dir,
            base_exports_dir=self.base_exp_dir,
            keychain_backend=broken_kc,
        )
        acct_pub = mgr.get_account_public(self.WXID_1)
        self.assertTrue(acct_pub["key_saved"])
        self.assertEqual(acct_pub["key_storage"], "config_0600")
        self.assertIn("0600", acct_pub["key_warning"])
        # 公共接口绝不暴露密钥明文
        self.assertNotIn(self.SYNTH_KEY_1[:10], json.dumps(acct_pub, ensure_ascii=False))

    @unittest.skipUnless(sys.platform == "darwin" and os.path.exists("/usr/bin/security"), "macOS security CLI required")
    def test_real_macos_temp_keychain_roundtrip_and_delete(self) -> None:
        temp_kc_file = self.root / "isolated_test.keychain-db"
        subprocess.run(
            ["/usr/bin/security", "create-keychain", "-p", "unit_test_pw", str(temp_kc_file)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["/usr/bin/security", "unlock-keychain", "-p", "unit_test_pw", str(temp_kc_file)],
            check=True,
            capture_output=True,
        )
        real_kc = MacOSKeychainBackend(
            service_prefix="local-wechat-extractor-unittest",
            keychain_path=temp_kc_file,
        )
        try:
            self.assertIn("local-wechat-extractor", real_kc.service_name(self.WXID_1))
            self.assertIn(self.WXID_1, real_kc.service_name(self.WXID_1))

            ok, err = real_kc.set_secret(self.WXID_1, {"decryptKey": self.SYNTH_KEY_1})
            self.assertTrue(ok, err)
            loaded, r_err = real_kc.get_secret(self.WXID_1)
            self.assertIsNotNone(loaded, r_err)
            assert loaded is not None
            self.assertEqual(loaded["decryptKey"], self.SYNTH_KEY_1)

            del_ok, _ = real_kc.delete_secret(self.WXID_1)
            self.assertTrue(del_ok)
            after_del, _ = real_kc.get_secret(self.WXID_1)
            self.assertIsNone(after_del)
        finally:
            subprocess.run(
                ["/usr/bin/security", "delete-keychain", str(temp_kc_file)],
                check=False,
                capture_output=True,
            )

    def test_two_accounts_full_lifecycle_switch_isolation_mcp_and_safe_delete(self) -> None:
        # 1. 先初始化迁移主号（账号1）
        self._prepare_legacy_single_account_state()
        mgr = AccountManager(
            config_path=self.cfg_path,
            base_decrypted_dir=self.base_dec_dir,
            base_exports_dir=self.base_exp_dir,
            keychain_backend=self.mock_keychain,
        )
        mgr.ensure_migrated()

        # 2. 通过 setup_key_and_sync 添加第二个账号（小号贝塔）并解密同步到独立目录
        setup_res2 = setup_key_and_sync(
            mode="manual",
            config_path=self.cfg_path,
            decrypted_dir=self.base_dec_dir,
            target_wxid=self.WXID_2,
            xwechat_root=self.xwechat_root,
            manual_key_hex=self.SYNTH_KEY_2,
            user_home=str(self.root),
            keychain_backend=self.mock_keychain,
        )
        self.assertEqual(setup_res2["status"], "ok")
        self.assertEqual(setup_res2["account"], self.WXID_2)
        dec_dir_2 = Path(setup_res2["decrypted_dir"])
        self.assertNotEqual(dec_dir_2.resolve(), self.base_dec_dir.resolve())
        self.assertTrue((dec_dir_2 / "message_0.db").is_file())
        self.assertTrue((dec_dir_2 / ".msg_index.sqlite").is_file())

        # 验证两个账号并发锁相互独立，互不阻塞
        eng1 = SyncEngine(self.cfg_path, account=self.WXID_1, keychain_backend=self.mock_keychain)
        eng2 = SyncEngine(self.cfg_path, account=self.WXID_2, keychain_backend=self.mock_keychain)
        self.assertIsNot(
            SyncEngine.get_process_account_lock(eng1._lock_key),
            SyncEngine.get_process_account_lock(eng2._lock_key),
        )
        self.assertIsNot(
            AccountManager.get_account_lock(self.WXID_1),
            AccountManager.get_account_lock(self.WXID_2),
        )

        # 3. 启动 Web Server 验证切换、各接口隔离与零明文密钥泄露
        old_cfg, old_dec, old_exp, old_api = (
            web_server.CONFIG_PATH,
            web_server.DEC_DIR,
            web_server.EXPORTS_DIR,
            web_server.API_INSTANCE,
        )
        httpd = None
        server_thread = None
        try:
            web_server.CONFIG_PATH = self.cfg_path
            web_server.DEC_DIR = self.base_dec_dir
            web_server.EXPORTS_DIR = self.base_exp_dir
            web_server.API_INSTANCE = web_server.WeChatAPIServer(
                config_path=self.cfg_path,
                base_decrypted_dir=self.base_dec_dir,
                base_exports_dir=self.base_exp_dir,
                keychain_backend=self.mock_keychain,
            )
            httpd = web_server.ThreadingHTTPServer(("127.0.0.1", 0), web_server.WeChatRequestHandler)
            server_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            server_thread.start()
            port = httpd.server_port

            def _req(method: str, path: str, payload=None):
                headers = {"Origin": f"http://127.0.0.1:{port}"}
                body = None
                if payload is not None:
                    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    headers["Content-Type"] = "application/json"
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(method, path, body=body, headers=headers)
                resp = conn.getresponse()
                raw = resp.read().decode("utf-8")
                conn.close()
                return resp.status, json.loads(raw)

            # 添加账号2后，默认保持当前账号为账号1（不意外篡改正在浏览的主号）
            code, accts_resp = _req("GET", "/api/accounts")
            self.assertEqual(code, 200)
            self.assertEqual(accts_resp["current_account"], self.WXID_1)
            self.assertEqual(len(accts_resp["accounts"]), 2)
            raw_dump = json.dumps(accts_resp, ensure_ascii=False)
            self.assertNotIn(self.SYNTH_KEY_1[:10], raw_dump)
            self.assertNotIn(self.SYNTH_KEY_2[:10], raw_dump)

            # 一键切换到账号2（小号贝塔），检查会话、消息、朋友圈、统计均只含小号贝塔数据
            code, sw2 = _req("POST", "/api/accounts/switch", {"wxid": self.WXID_2})
            self.assertEqual(code, 200)
            self.assertEqual(sw2["current_account"], self.WXID_2)
            _, sess2 = _req("GET", "/api/sessions")
            self.assertEqual([s["display_name"] for s in sess2["sessions"]], ["贝塔专属伙伴"])
            _, mom2 = _req("GET", "/api/moments")
            self.assertEqual(mom2["moments"][0]["text"], "小号贝塔专属朋友圈动态M2")
            _, ov2 = _req("GET", "/api/analytics/overview")
            self.assertEqual(ov2["top_contacts"][0]["display_name"], "贝塔专属伙伴")

            # 模拟外部进程（如 CLI）直接修改磁盘 config.json 的 currentAccount，验证运行中 server 下一次请求全部接口单源自动对齐
            ext_mgr = AccountManager(
                config_path=self.cfg_path,
                base_decrypted_dir=self.base_dec_dir,
                base_exports_dir=self.base_exp_dir,
                keychain_backend=self.mock_keychain,
            )
            ext_mgr.switch_account(self.WXID_1)
            _, st_ext_1 = _req("GET", "/api/status")
            self.assertEqual(st_ext_1["current_account"], self.WXID_1)
            self.assertEqual(st_ext_1["account"], self.WXID_1)
            self.assertEqual(st_ext_1["account_wxid"], self.WXID_1)
            self.assertEqual(st_ext_1["account_name"], "主号阿尔法")
            self.assertEqual(st_ext_1["account_label"], "账号1")
            _, sess_after_ext = _req("GET", "/api/sessions")
            self.assertEqual([s["display_name"] for s in sess_after_ext["sessions"]], ["阿尔法专属客户"])

            # 外部再直接切到账号2（小号贝塔）：验证 status / sessions / messages / search 全部一致返回账号2数据，绝无半新半旧混搭
            ext_mgr.switch_account(self.WXID_2)
            _, st_ext_2 = _req("GET", "/api/status")
            self.assertEqual(st_ext_2["current_account"], self.WXID_2)
            self.assertEqual(st_ext_2["account"], self.WXID_2)
            self.assertEqual(st_ext_2["account_wxid"], self.WXID_2)
            self.assertEqual(st_ext_2["account_name"], "小号贝塔")
            self.assertEqual(st_ext_2["account_label"], "账号2")
            _, sess_ext_2 = _req("GET", "/api/sessions")
            self.assertEqual([s["display_name"] for s in sess_ext_2["sessions"]], ["贝塔专属伙伴"])
            beta_talker = sess_ext_2["sessions"][0]["username"]
            _, msgs_ext_2 = _req("GET", f"/api/messages?talker={beta_talker}")
            self.assertTrue(any("排期确认B2" in m["content"] for m in msgs_ext_2["messages"]))
            _, srch_ext_2 = _req("GET", "/api/messages/search?query=%E6%8E%92%E6%9C%9F%E7%A1%AE%E8%AE%A4")
            self.assertEqual(srch_ext_2["count"], 1)
            _, srch_ext_leak = _req("GET", "/api/messages/search?query=%E5%90%88%E5%90%8C%E7%BA%AA%E8%A6%81")
            self.assertEqual(srch_ext_leak["count"], 0)

            # 再显式切到账号2后用 API 一键切回账号1（主号阿尔法）
            _req("POST", "/api/accounts/switch", {"wxid": self.WXID_2})
            code, sw1 = _req("POST", "/api/accounts/switch", {"wxid": self.WXID_1})
            self.assertEqual(code, 200)
            self.assertEqual(sw1["current_account"], self.WXID_1)
            self.assertEqual([s["display_name"] for s in sw1["initial_sessions"]], ["阿尔法专属客户"])

            # 切回账号1后，会话、搜索、朋友圈、全局分析缓存立即隔离为主号数据（零串扰）
            _, search1 = _req("GET", "/api/messages/search?query=%E5%90%88%E5%90%8C%E7%BA%AA%E8%A6%81")
            self.assertEqual(search1["count"], 1)
            self.assertIn("年度合同纪要A1", search1["items"][0]["content"])
            _, mom1 = _req("GET", "/api/moments")
            self.assertEqual(mom1["moments"][0]["text"], "主号阿尔法专属朋友圈动态M1")
            _, ov1 = _req("GET", "/api/analytics/overview")
            self.assertEqual(ov1["top_contacts"][0]["display_name"], "阿尔法专属客户")

            # 4. 验证只读 MCP 工具：默认走当前账号（账号1），传可选 account 参数可精准查账号2
            mcp_ro = WeChatMCPServer(
                read_only=True,
                config_path=self.cfg_path,
                keychain_backend=self.mock_keychain,
            )
            for tool in mcp_ro.get_tools_manifest():
                self.assertIn("account", tool["inputSchema"]["properties"])

            default_sessions = mcp_ro.handle_tool_call("wechat_list_sessions", {"limit": 10})
            self.assertEqual([s["contact"] for s in default_sessions], ["阿尔法专属客户"])

            beta_sessions = mcp_ro.handle_tool_call(
                "wechat_list_sessions", {"limit": 10, "account": self.WXID_2}
            )
            self.assertEqual([s["contact"] for s in beta_sessions], ["贝塔专属伙伴"])

            beta_by_nick = mcp_ro.handle_tool_call(
                "wechat_search_messages", {"query": "排期确认B2", "account": "小号贝塔"}
            )
            self.assertEqual(beta_by_nick["total_matches"], 1)

            alpha_by_label = mcp_ro.handle_tool_call(
                "wechat_search_messages", {"query": "合同纪要A1", "account": "账号1"}
            )
            self.assertEqual(alpha_by_label["total_matches"], 1)

            # 5. 验证删除账号安全护栏：无二次确认必须拦截 (400)
            bad_code, _ = _req("POST", "/api/accounts/delete", {"wxid": self.WXID_2, "confirmed": False})
            self.assertEqual(bad_code, 400)
            mismatch_code, _ = _req(
                "POST",
                "/api/accounts/delete",
                {"wxid": self.WXID_2, "confirm_wxid": "wrong_wxid", "confirmed": True},
            )
            self.assertEqual(mismatch_code, 400)

            # 先切到账号2，再二次确认删除账号2，验证自动回切账号1、派生副本与钥匙清除、微信源库分毫不差
            _req("POST", "/api/accounts/switch", {"wxid": self.WXID_2})
            del_code, del_resp = _req(
                "POST",
                "/api/accounts/delete",
                {"wxid": self.WXID_2, "confirm_wxid": self.WXID_2, "confirmed": True},
            )
            self.assertEqual(del_code, 200)
            self.assertEqual(del_resp["current_account"], self.WXID_1)
            self.assertFalse(dec_dir_2.exists())
            self.assertFalse(self.mock_keychain.has_raw_entry(self.WXID_2))

            # 核对微信原始加密数据库 SHA-256 100% 完好未动
            for rel_p, expected_sha in self.src_hashes_2.items():
                src_f = self.xwechat_root / self.WXID_2 / "db_storage" / rel_p
                self.assertTrue(src_f.is_file())
                self.assertEqual(hashlib.sha256(src_f.read_bytes()).hexdigest(), expected_sha)

            # 主号（账号1）数据依然完好可读
            self.assertTrue((self.base_dec_dir / "message_0.db").is_file())
            _, after_sess = _req("GET", "/api/sessions")
            self.assertEqual([s["display_name"] for s in after_sess["sessions"]], ["阿尔法专属客户"])
        finally:
            if httpd is not None:
                httpd.shutdown()
                if server_thread is not None:
                    server_thread.join(timeout=3)
                httpd.server_close()
            web_server.CONFIG_PATH = old_cfg
            web_server.DEC_DIR = old_dec
            web_server.EXPORTS_DIR = old_exp
            web_server.API_INSTANCE = old_api


if __name__ == "__main__":
    unittest.main()
