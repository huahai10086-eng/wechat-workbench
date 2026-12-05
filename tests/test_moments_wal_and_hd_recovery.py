import hashlib
import hmac
import http.client
import importlib.util
import io
import json
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from decryptor import (
    HMAC_SIZE,
    IV_SIZE,
    PAGE_SIZE,
    PBKDF2_ROUNDS,
    RESERVE_SIZE,
    SALT_SIZE,
    WeChatDecryptor,
    _wal_checksum,
)
from modules.media_decoder import MediaDecoder
from modules.moments_browser import MomentsBrowser
from parser import WeChatParser

SERVER_PATH = PROJECT_ROOT / "web" / "server.py"
SPEC = importlib.util.spec_from_file_location("wechat_web_server_hd_test", SERVER_PATH)
web_server = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(web_server)


def _jpeg_bytes(width: int, height: int, color=(60, 120, 180)) -> bytes:
    img = Image.new("RGB", (width, height), color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _encrypt_v2_dat(plain: bytes, aes_key: bytes, xor_key: int) -> bytes:
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    aes_size = min(1024, max(16, (len(plain) // 2 // 16) * 16))
    pad_len = 16 - (aes_size % 16)
    padded = plain[:aes_size] + bytes([pad_len]) * pad_len
    enc = Cipher(algorithms.AES(aes_key), modes.ECB(), backend=default_backend()).encryptor()
    aes_cipher = enc.update(padded) + enc.finalize()

    rem = plain[aes_size:]
    xor_size = min(128, len(rem))
    raw_mid = rem[: len(rem) - xor_size]
    xor_tail = bytes(b ^ xor_key for b in rem[len(rem) - xor_size :])
    header = struct.pack("<6sLLB", b"\x07\x08V2\x08\x07", aes_size, xor_size, 0)
    return header + aes_cipher + raw_mid + xor_tail


def _encrypt_sqlcipher_page(plain_page: bytes, pgno: int, salt: bytes, enc_key: bytes, mac_key: bytes) -> bytes:
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    assert len(plain_page) == PAGE_SIZE
    iv = hashlib.md5(f"iv-{pgno}-{plain_page[:32].hex()}".encode()).digest()
    enc = Cipher(algorithms.AES(enc_key), modes.CBC(iv), backend=default_backend()).encryptor()
    if pgno == 1:
        body = plain_page[16 : PAGE_SIZE - RESERVE_SIZE]
        ct = enc.update(body) + enc.finalize()
        prefix = salt + ct + iv
        auth_slice = prefix[SALT_SIZE:]
    else:
        body = plain_page[: PAGE_SIZE - RESERVE_SIZE]
        ct = enc.update(body) + enc.finalize()
        prefix = ct + iv
        auth_slice = prefix

    mac = hmac.new(mac_key, digestmod=hashlib.sha512)
    mac.update(auth_slice)
    mac.update(pgno.to_bytes(4, "little"))
    return prefix + mac.digest()


class EncryptedWalAndMomentsHdTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_decryptor_merges_committed_encrypted_wal_and_ignores_stale_generation(self):
        # Create a real multi-page SQLite DB with reserve_bytes=80 honored by SQLite B-tree via VACUUM.
        plain_db = self.root / "plain.sqlite"
        with sqlite3.connect(plain_db) as conn:
            conn.execute("PRAGMA page_size = 4096")
            conn.execute("CREATE TABLE seed_init (x INT)")
        hdr_init = bytearray(plain_db.read_bytes())
        hdr_init[20] = RESERVE_SIZE
        plain_db.write_bytes(hdr_init)
        with sqlite3.connect(plain_db) as conn:
            conn.execute("VACUUM")
            conn.execute("DROP TABLE seed_init")
            conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, val TEXT)")
            conn.execute("INSERT INTO items VALUES (1, 'old_main_value')")
            conn.execute("INSERT INTO items VALUES (2, 'baseline')")
            conn.commit()
        raw_old = bytearray(plain_db.read_bytes())
        self.assertEqual(raw_old[20], RESERVE_SIZE)

        with sqlite3.connect(plain_db) as conn:
            conn.execute("UPDATE items SET val = 'updated_in_wal' WHERE id = 2")
            conn.commit()
        raw_new = bytearray(plain_db.read_bytes())
        self.assertEqual(raw_new[20], RESERVE_SIZE)

        total_pages = len(raw_new) // PAGE_SIZE
        self.assertGreaterEqual(total_pages, 2)

        key_hex = "ab" * 32
        key_bytes = bytes.fromhex(key_hex)
        salt = b"0123456789abcdef"
        mac_salt = bytes(b ^ 0x3A for b in salt)
        enc_key = hashlib.pbkdf2_hmac("sha512", key_bytes, salt, PBKDF2_ROUNDS, dklen=32)
        mac_key = hashlib.pbkdf2_hmac("sha512", enc_key, mac_salt, 2, dklen=32)

        # Encrypt stale main DB (has 'baseline')
        enc_main = bytearray()
        for pn in range(1, (len(raw_old) // PAGE_SIZE) + 1):
            pg = bytes(raw_old[(pn - 1) * PAGE_SIZE : pn * PAGE_SIZE])
            assert pg[PAGE_SIZE - RESERVE_SIZE :] == b"\x00" * RESERVE_SIZE
            enc_main.extend(_encrypt_sqlcipher_page(pg, pn, salt, enc_key, mac_key))

        # Build WAL with committed page 2 from raw_new + trailing stale-generation frame that must be ignored
        wal_magic = 0x377F0682
        salt1, salt2 = 0x11223344, 0x55667788
        wal_hdr_prefix = struct.pack(">IIIIII", wal_magic, 3007000, PAGE_SIZE, 1, salt1, salt2)
        ck0, ck1 = _wal_checksum(wal_hdr_prefix, "<")
        wal_buf = bytearray(wal_hdr_prefix + struct.pack(">II", ck0, ck1))

        enc_page2_new = _encrypt_sqlcipher_page(
            bytes(raw_new[PAGE_SIZE : 2 * PAGE_SIZE]), 2, salt, enc_key, mac_key
        )
        fhdr_prefix = struct.pack(">IIII", 2, total_pages, salt1, salt2)
        ck0, ck1 = _wal_checksum(fhdr_prefix[:8] + enc_page2_new, "<", (ck0, ck1))
        wal_buf.extend(fhdr_prefix + struct.pack(">II", ck0, ck1) + enc_page2_new)

        # Append a stale generation frame reverting page 2 to old value (must NOT be replayed)
        enc_page2_old = _encrypt_sqlcipher_page(
            bytes(raw_old[PAGE_SIZE : 2 * PAGE_SIZE]), 2, salt, enc_key, mac_key
        )
        stale_hdr = struct.pack(">IIIIII", 2, total_pages, salt1 - 1, salt2, 0, 0)
        wal_buf.extend(stale_hdr + enc_page2_old)

        src_enc = self.root / "sns.db"
        src_wal = self.root / "sns.db-wal"
        dst_dec = self.root / "decrypted_sns.db"
        src_enc.write_bytes(enc_main)
        src_wal.write_bytes(wal_buf)

        decryptor = WeChatDecryptor(key_hex)
        self.assertTrue(decryptor.decrypt_file(src_enc, dst_dec))

        with sqlite3.connect(dst_dec) as conn:
            val = conn.execute("SELECT val FROM items WHERE id = 2").fetchone()[0]
            self.assertEqual(val, "updated_in_wal")

    def test_moments_prefers_local_kind2_hd_over_kind1_thumbnail_and_reports_freshness(self):
        dec_dir = self.root / "decrypted"
        wxid_dir = self.root / "wxid"
        img_root = wxid_dir / "cache" / "2026-12" / "Sns" / "Img"
        dec_dir.mkdir(parents=True)
        img_root.mkdir(parents=True)

        post_id = "15069199999999999999"
        media_id = "15069188888888888888"
        xml = f"""<TimelineObject>
          <id>{post_id}</id>
          <username>wxid_friend</username>
          <createTime>1764840000</createTime>
          <contentDesc>测试高清大图与缩略图优先级</contentDesc>
          <ContentObject>
            <type>1</type>
            <MediaList>
              <media>
                <type>2</type>
                <id>{media_id}</id>
                <url token="tok1" key="12345">http://shmmsns.qpic.cn/mmsns/testpath/150</url>
                <thumb token="tok2" key="12345">http://shmmsns.qpic.cn/mmsns/testpath/150</thumb>
              </media>
            </MediaList>
          </ContentObject>
        </TimelineObject>"""

        now_ts = int(time.time())
        with sqlite3.connect(dec_dir / "sns.db") as conn:
            conn.execute("CREATE TABLE SnsTimeLine (tid INTEGER, user_name TEXT, content TEXT)")
            conn.execute("INSERT INTO SnsTimeLine VALUES (?, ?, ?)", (-3377001, "wxid_friend", xml))
            conn.execute(
                "CREATE TABLE SnsTopItem_1 (tid INTEGER, username TEXT, summary TEXT, create_time INTEGER, last_read_time INTEGER, is_read INTEGER)"
            )
            conn.execute(
                "INSERT INTO SnsTopItem_1 VALUES (?, ?, '', ?, 0, 0)",
                (-3377000, "wxid_new_f", now_ts),
            )

        decoder = MediaDecoder(dec_dir, self.root / "exports", self.root / "missing.json", read_only=True)
        thumb_v2 = _encrypt_v2_dat(_jpeg_bytes(200, 267, (30, 40, 50)), decoder.aes_key, decoder.xor_key)
        hd_v2 = _encrypt_v2_dat(_jpeg_bytes(1440, 1920, (200, 100, 50)), decoder.aes_key, decoder.xor_key)

        k1 = hashlib.md5(f"{post_id}_{media_id}_1".encode()).hexdigest()
        k2 = hashlib.md5(f"{post_id}_{media_id}_2".encode()).hexdigest()
        for k, payload in ((k1, thumb_v2), (k2, hd_v2)):
            (img_root / k[:2]).mkdir(parents=True, exist_ok=True)
            (img_root / k[:2] / k[2:]).write_bytes(payload)

        browser = MomentsBrowser(dec_dir, parser=None, wxid_dir=wxid_dir)
        page = browser.get_moments_page(limit=10)
        self.assertEqual(page["freshness"]["unloaded_newer_count"], 1)
        self.assertIn("红点通知", page["freshness"]["freshness_note"])

        med = page["moments"][0]["media"][0]
        self.assertTrue(med["has_local_hd"])
        self.assertTrue(med["local_url"].startswith("/api/moment_media?"))

        best_hd = browser.resolve_best_local_media(
            post_id, media_id, post_type=1, media_type=2, prefer_hd=True, media_decoder=decoder
        )
        self.assertIsNotNone(best_hd)
        self.assertEqual((best_hd["width"], best_hd["height"]), (1440, 1920))

        best_thumb = browser.resolve_best_local_media(
            post_id, media_id, post_type=1, media_type=2, prefer_hd=False, media_decoder=decoder
        )
        self.assertIsNotNone(best_thumb)
        self.assertEqual((best_thumb["width"], best_thumb["height"]), (200, 267))

    def test_moments_thumb_only_cache_triggers_cdn_hd_upgrade_on_full_variant(self):
        dec_dir = self.root / "decrypted"
        wxid_dir = self.root / "wxid"
        img_root = wxid_dir / "cache" / "2026-12" / "Sns" / "Img"
        dec_dir.mkdir(parents=True)
        img_root.mkdir(parents=True)

        post_id = "15069200000000000001"
        media_id = "15069200000000000002"
        xml = f"""<TimelineObject>
          <id>{post_id}</id>
          <username>wxid_friend</username>
          <createTime>1764840100</createTime>
          <contentDesc>仅本地缩略图时点击升级为CDN原图</contentDesc>
          <ContentObject>
            <type>1</type>
            <MediaList>
              <media>
                <type>2</type>
                <id>{media_id}</id>
                <url token="tok_hd" key="98765">http://shmmsns.qpic.cn/mmsns/cdn_only_hd/150</url>
                <thumb token="tok_th" key="98765">http://shmmsns.qpic.cn/mmsns/cdn_only_hd/150</thumb>
              </media>
            </MediaList>
          </ContentObject>
        </TimelineObject>"""
        with sqlite3.connect(dec_dir / "sns.db") as conn:
            conn.execute("CREATE TABLE SnsTimeLine (tid INTEGER, user_name TEXT, content TEXT)")
            conn.execute("INSERT INTO SnsTimeLine VALUES (?, ?, ?)", (-3377002, "wxid_friend", xml))

        decoder = MediaDecoder(dec_dir, self.root / "exports", self.root / "missing.json")
        # Only `_1` (200×267 thumbnail) exists on disk; `_2` is absent!
        k1 = hashlib.md5(f"{post_id}_{media_id}_1".encode()).hexdigest()
        (img_root / k1[:2]).mkdir(parents=True, exist_ok=True)
        (img_root / k1[:2] / k1[2:]).write_bytes(
            _encrypt_v2_dat(_jpeg_bytes(200, 267, (20, 30, 40)), decoder.aes_key, decoder.xor_key)
        )

        browser = MomentsBrowser(dec_dir, parser=None, wxid_dir=wxid_dir)
        med = browser.get_moments_page(limit=5)["moments"][0]["media"][0]
        # `local_url` is intentionally empty so `m.local_url || m.remote_url` opens `remote_url` (`variant=full`)!
        self.assertEqual(med["local_url"], "")
        self.assertTrue(med["local_thumb_url"].endswith("variant=thumb"))

        # Verify `*.tc.qq.com` pre-signed query is never mutated with `idx=1`
        tc_url = "http://wxapp.tc.qq.com/251/20302/stodownload?encfilekey=abc&token=sig123"
        self.assertEqual(
            browser._fix_cdn_image_url(tc_url, token="other"),
            "https://wxapp.tc.qq.com/251/20302/stodownload?encfilekey=abc&token=sig123",
        )

        # Serve via real HTTP handler and verify `variant=thumb` uses local `_1` (zero CDN call),
        # while `variant=full` upgrades via CDN WxIsaac64 to 1440×1080!
        hd_plain = _jpeg_bytes(1440, 1080, (220, 160, 80))
        ks = browser._wx_isaac64_keystream(98765, len(hd_plain))
        encrypted_cdn_payload = bytes(a ^ b for a, b in zip(hd_plain, ks))

        class DummyAPI:
            my_wxid = "wxid_self"
            sync_engine = None
            parser = None
            media_decoder = decoder
            moments_browser = browser

        old_api = web_server.API_INSTANCE
        web_server.API_INSTANCE = DummyAPI()
        httpd = web_server.ThreadingHTTPServer(("127.0.0.1", 0), web_server.WeChatRequestHandler)
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            with patch.object(MomentsBrowser, "_download_cdn_bytes", return_value=encrypted_cdn_payload) as dl_mock:
                c = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=5)
                c.request("GET", med["remote_thumb_url"])
                r_th = c.getresponse()
                b_th = r_th.read()
                c.close()
                self.assertEqual(r_th.status, 200)
                self.assertEqual(dl_mock.call_count, 0)
                with Image.open(io.BytesIO(b_th)) as im:
                    self.assertEqual(im.size, (200, 267))

                c2 = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=5)
                c2.request("GET", med["remote_url"])
                r_hd = c2.getresponse()
                b_hd = r_hd.read()
                c2.close()
                self.assertEqual(r_hd.status, 200)
                self.assertEqual(dl_mock.call_count, 1)
                with Image.open(io.BytesIO(b_hd)) as im:
                    self.assertEqual(im.size, (1440, 1080))
        finally:
            httpd.shutdown()
            t.join(timeout=3)
            httpd.server_close()
            web_server.API_INSTANCE = old_api

    def test_chat_image_hardlink_db_upgrades_group_thumbnail_and_parser_unpacks_merged_forward(self):
        dec_dir = self.root / "decrypted"
        attach_dir = self.root / "account" / "msg" / "attach"
        exports_dir = self.root / "exports"
        dec_dir.mkdir(parents=True)
        attach_dir.mkdir(parents=True)

        room_b = "room_99@chatroom"
        room_a_md5 = hashlib.md5(b"room_11@chatroom").hexdigest()
        room_b_md5 = hashlib.md5(room_b.encode()).hexdigest()

        packed_b = "aaaa1111aaaa1111aaaa1111aaaa1111"
        packed_a = "bbbb2222bbbb2222bbbb2222bbbb2222"
        xml_content_md5 = "cccc3333cccc3333cccc3333cccc3333"

        decoder = MediaDecoder(dec_dir, exports_dir, self.root / "missing.json")
        decoder.attach_dir = attach_dir

        # Room B only has a 180×104 `_t.dat` thumbnail
        b_img_dir = attach_dir / room_b_md5 / "2026-12" / "Img"
        b_img_dir.mkdir(parents=True)
        (b_img_dir / f"{packed_b}_t.dat").write_bytes(
            _encrypt_v2_dat(_jpeg_bytes(180, 104, (10, 20, 30)), decoder.aes_key, decoder.xor_key)
        )

        # Room A has the 1920×1080 `_h.dat` HD original, indexed in hardlink.db under xml_content_md5!
        a_img_dir = attach_dir / room_a_md5 / "2026-11" / "Img"
        a_img_dir.mkdir(parents=True)
        (a_img_dir / f"{packed_a}_h.dat").write_bytes(
            _encrypt_v2_dat(_jpeg_bytes(1920, 1080, (120, 180, 240)), decoder.aes_key, decoder.xor_key)
        )

        with sqlite3.connect(dec_dir / "hardlink.db") as conn:
            conn.execute("CREATE TABLE dir2id (username TEXT)")
            conn.execute("INSERT INTO dir2id (rowid, username) VALUES (1, ?)", (room_a_md5,))
            conn.execute("INSERT INTO dir2id (rowid, username) VALUES (2, '2026-11')")
            conn.execute(
                "CREATE TABLE image_hardlink_info_v4 (md5_hash INT, md5 TEXT, type INT, file_name TEXT, file_size INT, modify_time INT, dir1 INT, dir2 INT, extra_buffer BLOB)"
            )
            conn.execute(
                "INSERT INTO image_hardlink_info_v4 VALUES (0, ?, 2, ?, 200000, 1, 1, 2, X'')",
                (xml_content_md5, f"{packed_a}_h.dat"),
            )

        tname = f"Msg_{room_b_md5}"
        forwarded_xml = (
            '<msg><appmsg><title>群聊的聊天记录</title><des>摘要</des><type>19</type>'
            '<recorditem>&lt;recordinfo&gt;&lt;datalist&gt;'
            '&lt;dataitem&gt;&lt;datatype&gt;1&lt;/datatype&gt;&lt;sourcename&gt;张三&lt;/sourcename&gt;'
            '&lt;datadesc&gt;折叠聊天记录里的关键线索&lt;/datadesc&gt;&lt;/dataitem&gt;'
            '&lt;/datalist&gt;&lt;/recordinfo&gt;</recorditem></appmsg></msg>'
        )
        with sqlite3.connect(dec_dir / "message_0.db") as conn:
            conn.execute("CREATE TABLE Name2Id (user_name TEXT)")
            conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (1, 'wxid_self')")
            conn.execute(
                f"CREATE TABLE {tname} (local_id INT, server_id INT, local_type INT, real_sender_id INT, create_time INT, message_content BLOB, compress_content BLOB, packed_info_data BLOB)"
            )
            conn.execute(
                f"INSERT INTO {tname} VALUES (1, 9001, 3, 1, 1764840000, ?, NULL, ?)",
                (f'<msg><img md5="{xml_content_md5}" /></msg>', packed_b.encode("ascii")),
            )
            # WeChat 4.x bitpacked merged forward type: (19 << 32) | 49 = 81604378673
            conn.execute(
                f"INSERT INTO {tname} VALUES (2, 9002, 81604378673, 1, 1764840010, ?, NULL, NULL)",
                (forwarded_xml,),
            )

        # Even when called WITHOUT explicit content_md5, MediaDecoder rescues 1920×1080 HD via message_0.db + hardlink.db!
        info = decoder.get_or_decrypt_image_info(room_b, packed_b)
        self.assertIsNotNone(info)
        self.assertEqual(info["quality"], "hd")
        self.assertEqual((info["width"], info["height"]), (1920, 1080))

        parser = WeChatParser(dec_dir, "wxid_self", read_only=True)
        msgs = parser.get_messages(room_b, limit=10)
        self.assertEqual(msgs[0]["content_md5"], xml_content_md5)
        self.assertIn(f"content_md5={xml_content_md5}", msgs[0]["img_url"])
        self.assertEqual(msgs[1]["type_name"], "卡片/附件")
        self.assertIn("[聊天记录] 群聊的聊天记录", msgs[1]["content"])
        self.assertIn("张三: 折叠聊天记录里的关键线索", msgs[1]["content"])

    def test_finder_feed_video_cover_and_missing_media_id(self):
        dec_dir = self.root / "decrypted"
        dec_dir.mkdir(parents=True)
        xml = """<TimelineObject>
          <id>15061307668988244722</id>
          <username>wxid_author</username>
          <createTime>1764840200</createTime>
          <contentDesc>视频号分享测试</contentDesc>
          <ContentObject>
            <type>28</type>
            <mediaList/>
            <finderFeed>
              <objectId>15061303540450400334</objectId>
              <nickname>测试博主</nickname>
              <desc>一段视频号简介</desc>
              <mediaList>
                <media>
                  <mediaType>4</mediaType>
                  <url>http://wxapp.tc.qq.com/251/20302/stodownload?encfilekey=mp4stream&amp;ftype=8</url>
                  <thumbUrl>https://wxapp.tc.qq.com/251/20304/stodownload?encfilekey=coverimg&amp;token=sig</thumbUrl>
                  <coverUrl>https://wxapp.tc.qq.com/251/20304/stodownload?encfilekey=coverimg&amp;token=sig</coverUrl>
                  <width>1080.0</width>
                  <height>1920.0</height>
                </media>
              </mediaList>
            </finderFeed>
          </ContentObject>
        </TimelineObject>"""
        with sqlite3.connect(dec_dir / "sns.db") as conn:
            conn.execute("CREATE TABLE SnsTimeLine (tid INTEGER, user_name TEXT, content TEXT)")
            conn.execute("INSERT INTO SnsTimeLine VALUES (?, ?, ?)", (-3385436, "wxid_author", xml))

        browser = MomentsBrowser(dec_dir, parser=None, wxid_dir=self.root / "wxid")
        moment = browser.get_moments_page(limit=5)["moments"][0]
        self.assertIn("视频号：测试博主", moment["shared_title"])
        med = moment["media"][0]
        self.assertEqual(med["type"], "video")
        self.assertEqual(med["media_id"], "15061303540450400334_0")
        self.assertIn("20304%2Fstodownload", med["remote_url"])
        self.assertNotIn("20302%2Fstodownload", med["remote_url"])
        self.assertEqual((med["width"], med["height"]), (1080, 1920))


if __name__ == "__main__":
    unittest.main()
