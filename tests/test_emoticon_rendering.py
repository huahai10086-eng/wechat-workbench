import ctypes
import hashlib
import http.client
import importlib.util
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.media_decoder import MediaDecoder
from modules.sync_engine import SyncEngine
from parser import WeChatParser

SERVER_PATH = PROJECT_ROOT / "web" / "server.py"
SPEC = importlib.util.spec_from_file_location("wechat_web_server_emoticon_test", SERVER_PATH)
web_server = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(web_server)

# Minimal valid 1x1 GIF89a bytes
MINI_GIF = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\xff\xff\xff\x00\x00\x00"
    b"!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
)


def _aes_cbc_encrypt_pkcs7(key: bytes, iv: bytes, plaintext: bytes) -> bytes:
    pad_len = 16 - (len(plaintext) % 16)
    padded = plaintext + bytes([pad_len] * pad_len)
    try:
        from cryptography.hazmat.backends import default_backend
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        enc = Cipher(algorithms.AES(key), modes.CBC(iv), backend=default_backend()).encryptor()
        return enc.update(padded) + enc.finalize()
    except ImportError:
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        out_buf = ctypes.create_string_buffer(len(padded) + 16)
        moved = ctypes.c_size_t(0)
        status = lib.CCCrypt(
            ctypes.c_uint32(0),  # kCCEncrypt
            ctypes.c_uint32(0),  # kCCAlgorithmAES
            ctypes.c_uint32(0),  # CBC no auto padding
            ctypes.c_char_p(key),
            ctypes.c_size_t(len(key)),
            ctypes.c_char_p(iv),
            ctypes.c_char_p(padded),
            ctypes.c_size_t(len(padded)),
            out_buf,
            ctypes.c_size_t(len(out_buf)),
            ctypes.byref(moved),
        )
        assert status == 0
        return out_buf.raw[: moved.value]


class EmoticonBackendTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.dec_dir = self.root / "decrypted"
        self.exp_dir = self.root / "exports"
        self.db_base = self.root / "xwechat_files"
        self.wxid_dir = "wxid_t_1234"
        self.acct_root = self.db_base / self.wxid_dir
        self.dec_dir.mkdir(parents=True)
        self.exp_dir.mkdir(parents=True)
        (self.acct_root / "msg" / "attach").mkdir(parents=True)
        self.cfg_path = self.root / "config.json"
        self.cfg_path.write_text(
            json.dumps({"dbPath": str(self.db_base), "myWxid": self.wxid_dir}),
            encoding="utf-8",
        )
        self._build_fixture()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _build_fixture(self):
        self.room_id = "room_88@chatroom"
        self.md5_local = hashlib.md5(MINI_GIF).hexdigest()
        self.md5_cdn_aes = "b" * 32
        self.md5_missing = "c" * 32
        self.aes_hex = "0123456789abcdef0123456789abcdef"
        self.aes_bytes = bytes.fromhex(self.aes_hex)

        # Write AES-128-CBC(iv=key) encrypted GIF into local WeChat Emoticon cache for md5_local
        emo_cache_dir = self.acct_root / "cache" / "2026-12" / "Emoticon" / self.md5_local[:2]
        emo_cache_dir.mkdir(parents=True, exist_ok=True)
        (emo_cache_dir / self.md5_local).write_bytes(
            _aes_cbc_encrypt_pkcs7(self.aes_bytes, self.aes_bytes, MINI_GIF)
        )

        # contact.db & session.db
        with sqlite3.connect(self.dec_dir / "contact.db") as conn:
            conn.executescript(
                """
                CREATE TABLE contact (
                    username TEXT, alias TEXT, remark TEXT, nick_name TEXT,
                    small_head_url TEXT, big_head_url TEXT,
                    local_type INTEGER, verify_flag INTEGER, description TEXT
                );
                INSERT INTO contact VALUES ('wxid_t', '', '', '我', '', '', 1, 0, '');
                INSERT INTO contact VALUES ('wxid_alice', '', '', 'Alice', '', '', 1, 0, '');
                INSERT INTO contact VALUES ('room_88@chatroom', '', '', '测试家长群', '', '', 2, 0, '');
                """
            )
        with sqlite3.connect(self.dec_dir / "session.db") as conn:
            conn.executescript(
                """
                CREATE TABLE SessionTable (
                    username TEXT, last_timestamp INTEGER, summary TEXT, unread_count INTEGER
                );
                INSERT INTO SessionTable VALUES ('room_88@chatroom', 1733300010, '[表情]', 0);
                """
            )

        # emoticon.db with caption + non-store entry
        with sqlite3.connect(self.dec_dir / "emoticon.db") as conn:
            conn.executescript(
                f"""
                CREATE TABLE kStoreEmoticonCaptionsTable (
                    package_id_ TEXT, md5_ TEXT, language_ TEXT, caption_ TEXT
                );
                CREATE TABLE kNonStoreEmoticonTable (
                    type INTEGER, md5 TEXT, caption TEXT, product_id TEXT, aes_key TEXT,
                    thumb_url TEXT, tp_url TEXT, auth_key TEXT, cdn_url TEXT,
                    extern_url TEXT, extern_md5 TEXT, encrypt_url TEXT,
                    designer_id TEXT, activity_id TEXT
                );
                INSERT INTO kStoreEmoticonCaptionsTable VALUES ('pkg1', '{self.md5_local}', 'zh_cn', '摸摸头');
                INSERT INTO kNonStoreEmoticonTable VALUES (
                    3, '{self.md5_cdn_aes}', '', '', '{self.aes_hex}',
                    '', '', '', '', '', '',
                    'https://vweixinf.tc.qq.com/110/20402/stodownload?m={self.md5_cdn_aes}',
                    '', ''
                );
                """
            )

        tbl = f"Msg_{hashlib.md5(self.room_id.encode()).hexdigest()}"
        # desc protobuf for default='星星眼'
        desc_b64 = "ChQKB2RlZmF1bHQSCeaYn+aYn+ecvA=="
        xml_local = (
            f'wxid_alice:\n<msg><emoji md5="{self.md5_local}" len="{len(MINI_GIF)}" '
            f'aeskey="{self.aes_hex}" width="240" height="240" /></msg>'
        )
        xml_cdn = (
            f'wxid_alice:\n<msg><emoji md5="{self.md5_cdn_aes}" len="{len(MINI_GIF)}" '
            f'desc="{desc_b64}" width="200" height="200" /></msg>'
        )
        xml_missing = f'wxid_alice:\n<msg><emoji md5="{self.md5_missing}" width="120" height="120" /></msg>'
        xml_quote_emoji = (
            "wxid_alice:\n<msg><appmsg><title>好可爱[捂脸]</title><type>57</type>"
            f"<refermsg><svrid>1002</svrid><displayname>Alice</displayname>"
            f'<content>&lt;msg&gt;&lt;emoji md5=&quot;{self.md5_cdn_aes}&quot; desc=&quot;{desc_b64}&quot;/&gt;&lt;/msg&gt;</content>'
            "</refermsg></appmsg></msg>"
        )

        with sqlite3.connect(self.dec_dir / "message_0.db") as conn:
            conn.executescript(
                f"""
                CREATE TABLE Name2Id (user_name TEXT);
                INSERT INTO Name2Id VALUES ('wxid_t');
                INSERT INTO Name2Id VALUES ('wxid_alice');
                INSERT INTO Name2Id VALUES ('{self.room_id}');
                CREATE TABLE {tbl} (
                    local_id INTEGER PRIMARY KEY,
                    server_id INTEGER,
                    local_type INTEGER,
                    sort_seq INTEGER,
                    real_sender_id INTEGER,
                    create_time INTEGER,
                    message_content BLOB,
                    compress_content BLOB,
                    packed_info_data BLOB
                );
                """
            )
            conn.executemany(
                f"INSERT INTO {tbl} VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL)",
                [
                    (1, 1001, 47, 1, 2, 1733300001, xml_local.encode("utf-8")),
                    (2, 1002, 47, 2, 2, 1733300002, xml_cdn.encode("utf-8")),
                    (3, 1003, 47, 3, 2, 1733300003, xml_missing.encode("utf-8")),
                    (4, 1004, 49, 4, 2, 1733300004, xml_quote_emoji.encode("utf-8")),
                ],
            )

    def test_sync_engine_tracks_emoticon_db(self):
        rel_names = [rel for rel, _ in SyncEngine.STATIC_AFTER_SHARDS]
        self.assertIn("emoticon/emoticon.db", rel_names)

    def test_parser_extracts_emoji_info_and_captions_without_leaking_keys(self):
        parser = WeChatParser(self.dec_dir, my_wxid=self.wxid_dir)
        msgs = parser.get_messages(self.room_id, limit=20)
        self.assertEqual(len(msgs), 4)

        m1, m2, m3, m4 = msgs
        self.assertEqual(m1["content"], "[表情：摸摸头]")
        self.assertEqual(m1["emoji_info"]["md5"], self.md5_local)
        self.assertEqual(m1["emoji_info"]["caption"], "摸摸头")
        self.assertIn("/api/emoticon?", m1["emoji_info"]["url"])
        self.assertNotIn("aes_key", m1["emoji_info"])
        self.assertNotIn("cdn_url", m1["emoji_info"])

        self.assertEqual(m2["content"], "[表情：星星眼]")
        self.assertEqual(m2["emoji_info"]["caption"], "星星眼")

        self.assertEqual(m3["content"], "[表情]")
        self.assertEqual(m3["emoji_info"]["md5"], self.md5_missing)

        # Quoted sticker renders clean caption instead of [分享卡片] or raw XML
        self.assertEqual(m4["quote_info"]["content"], "[表情：星星眼]")

    def test_media_decoder_local_aes_and_safe_cdn_and_ssrf_guard(self):
        decoder = MediaDecoder(
            decrypted_dir=self.dec_dir,
            exports_dir=self.exp_dir,
            config_path=self.cfg_path,
        )
        parser = WeChatParser(self.dec_dir, my_wxid=self.wxid_dir)

        # 1. Local cache AES-128-CBC(iv=key) decode
        meta1 = parser.get_emoji_transport_meta(self.room_id, 1, self.md5_local)
        res1 = decoder.get_or_decode_emoticon(self.md5_local, meta=meta1, allow_network=False)
        self.assertIsNotNone(res1)
        self.assertEqual(res1["mime"], "image/gif")
        self.assertEqual(Path(res1["path"]).read_bytes(), MINI_GIF)

        # 2. SSRF host allowlist blocks arbitrary hosts
        self.assertFalse(MediaDecoder._is_safe_wechat_emoticon_url("http://127.0.0.1:8080/evil.gif"))
        self.assertFalse(MediaDecoder._is_safe_wechat_emoticon_url("https://evil-tc.qq.com.attacker.org/a.gif"))
        self.assertTrue(MediaDecoder._is_safe_wechat_emoticon_url("https://vweixinf.tc.qq.com/110/20402/stodownload?m=1"))

        # 3. Whitelisted encrypt_url AES-128-CBC decode via mocked fetch
        enc_payload = _aes_cbc_encrypt_pkcs7(self.aes_bytes, self.aes_bytes, MINI_GIF)
        meta2 = parser.get_emoji_transport_meta(self.room_id, 2, self.md5_cdn_aes)
        with mock.patch.object(decoder, "_fetch_safe_emoticon_url", return_value=enc_payload) as m_fetch:
            res2 = decoder.get_or_decode_emoticon(self.md5_cdn_aes, meta=meta2)
            self.assertIsNotNone(res2)
            self.assertEqual(res2["mime"], "image/gif")
            self.assertEqual(Path(res2["path"]).read_bytes(), MINI_GIF)
            m_fetch.assert_called_once()

        # 4. Missing sticker returns None cleanly
        res3 = decoder.get_or_decode_emoticon(self.md5_missing, meta={}, allow_network=False)
        self.assertIsNone(res3)

    def test_http_api_emoticon_serves_decoded_gif_and_404_on_missing(self):
        class _StubAPI:
            pass

        api = _StubAPI()
        api.decrypted_dir = self.dec_dir
        api.exports_dir = self.exp_dir
        api.parser = WeChatParser(self.dec_dir, my_wxid=self.wxid_dir)
        api.media_decoder = MediaDecoder(
            decrypted_dir=self.dec_dir,
            exports_dir=self.exp_dir,
            config_path=self.cfg_path,
        )
        api.state_store = None
        api.auth_store = None

        old_api = web_server.API_INSTANCE
        web_server.API_INSTANCE = api
        httpd = web_server.ThreadingHTTPServer(("127.0.0.1", 0), web_server.WeChatRequestHandler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request(
                "GET",
                f"/api/emoticon?session={self.room_id}&local_id=1&md5={self.md5_local}",
            )
            resp = conn.getresponse()
            body = resp.read()
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.getheader("Content-Type"), "image/gif")
            self.assertEqual(body, MINI_GIF)

            conn.request(
                "GET",
                f"/api/emoticon?session={self.room_id}&local_id=3&md5={self.md5_missing}",
            )
            resp404 = conn.getresponse()
            resp404.read()
            self.assertEqual(resp404.status, 404)
            conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
            web_server.API_INSTANCE = old_api


if __name__ == "__main__":
    unittest.main()
