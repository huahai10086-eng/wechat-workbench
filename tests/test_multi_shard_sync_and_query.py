#!/usr/bin/env python3
"""
多分片动态发现、跨片会话合并/去重/独立 Name2Id、FTS5 增量索引与 Web/MCP 聚合回归测试。
"""

import hashlib
import http.client
import importlib.util
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from decryptor import PAGE_SIZE, PBKDF2_ROUNDS, RESERVE_SIZE
from modules.analytics_engine import AnalyticsEngine
from modules.mcp_server import WeChatMCPServer
from modules.resource_manager import ResourceManager
from modules.shard_index import (
    INDEX_FILENAME,
    build_or_update_msg_index,
    decode_shard_local_id,
    discover_shards_in_dir,
    encode_shard_local_id,
)
from modules.sync_engine import SyncEngine
from parser import WeChatParser
from tests.test_moments_wal_and_hd_recovery import _encrypt_sqlcipher_page

SERVER_PATH = PROJECT_ROOT / "web" / "server.py"
SPEC = importlib.util.spec_from_file_location("wechat_web_server_multishard_test", SERVER_PATH)
web_server = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(web_server)


def _write_encrypted_sqlite(target_path: Path, setup_fn, key_hex: str = "ab" * 32) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    plain = target_path.parent / f".plain_{target_path.name}"
    try:
        with sqlite3.connect(plain) as conn:
            conn.execute("PRAGMA page_size = 4096")
            conn.execute("CREATE TABLE _seed (x INT)")
        raw = bytearray(plain.read_bytes())
        raw[20] = RESERVE_SIZE
        plain.write_bytes(raw)
        with sqlite3.connect(plain) as conn:
            conn.execute("VACUUM")
            conn.execute("DROP TABLE _seed")
            setup_fn(conn)
            conn.commit()
        raw_bytes = plain.read_bytes()
    finally:
        plain.unlink(missing_ok=True)

    salt = hashlib.md5(target_path.name.encode("utf-8")).digest()
    mac_salt = bytes(b ^ 0x3A for b in salt)
    enc_key = hashlib.pbkdf2_hmac("sha512", bytes.fromhex(key_hex), salt, PBKDF2_ROUNDS, dklen=32)
    mac_key = hashlib.pbkdf2_hmac("sha512", enc_key, mac_salt, 2, dklen=32)
    enc = bytearray()
    for pn in range(1, len(raw_bytes) // PAGE_SIZE + 1):
        page = raw_bytes[(pn - 1) * PAGE_SIZE : pn * PAGE_SIZE]
        enc.extend(_encrypt_sqlcipher_page(page, pn, salt, enc_key, mac_key))
    target_path.write_bytes(bytes(enc))


class MultiShardSyncAndQueryTests(unittest.TestCase):
    my_wxid_dir = "wxid_own_88aa"
    my_wxid = "wxid_own"
    peer = "wxid_peer1"
    archived_room = "room_98@chatroom"
    biz_old = "gh_old_journal"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_base = self.root / "xwechat_files"
        self.db_storage = self.db_base / self.my_wxid_dir / "db_storage"
        self.dec_dir = self.root / "decrypted"
        self.exp_dir = self.root / "exports"
        self.dec_dir.mkdir()
        self.exp_dir.mkdir()
        self.key_hex = "ab" * 32
        self.cfg_path = self.root / "config.json"
        self.cfg_path.write_text(
            json.dumps(
                {
                    "decryptKey": self.key_hex,
                    "dbPath": str(self.db_base),
                    "myWxid": self.my_wxid_dir,
                }
            ),
            encoding="utf-8",
        )
        self._build_encrypted_multi_shard_tree()

    def tearDown(self):
        self.tmp.cleanup()

    def _msg_schema(self) -> str:
        return """
            local_id INTEGER PRIMARY KEY,
            server_id INTEGER,
            local_type INTEGER,
            real_sender_id INTEGER,
            create_time INTEGER,
            message_content BLOB,
            compress_content BLOB,
            packed_info_data BLOB
        """

    def _build_encrypted_multi_shard_tree(self):
        peer_tbl = "Msg_" + hashlib.md5(self.peer.encode()).hexdigest()
        room_tbl = "Msg_" + hashlib.md5(self.archived_room.encode()).hexdigest()
        biz_tbl = "Msg_" + hashlib.md5(self.biz_old.encode()).hexdigest()

        # contact.db
        def _setup_contact(conn: sqlite3.Connection):
            conn.executescript(
                """
                CREATE TABLE name2id (username TEXT);
                CREATE TABLE contact (
                    username TEXT, alias TEXT, remark TEXT, nick_name TEXT,
                    small_head_url TEXT, big_head_url TEXT,
                    local_type INTEGER, verify_flag INTEGER, description TEXT
                );
                CREATE TABLE biz_info (username TEXT, type INTEGER, brand_icon_url TEXT);
                """
            )
            for u in (self.my_wxid, self.peer, self.archived_room, self.biz_old):
                conn.execute("INSERT INTO name2id VALUES (?)", (u,))
            conn.executemany(
                "INSERT INTO contact VALUES (?, '', ?, ?, '', '', 1, 0, '')",
                [
                    (self.my_wxid, "", "我本人"),
                    (self.peer, "123宝宝", "L"),
                    (self.archived_room, "", "2022老项目群"),
                    (self.biz_old, "", "历史周刊"),
                ],
            )
            conn.execute("INSERT INTO biz_info VALUES (?, 0, '')", (self.biz_old,))

        _write_encrypted_sqlite(self.db_storage / "contact" / "contact.db", _setup_contact, self.key_hex)

        # session.db (intentionally omits archived_room to verify historical session recovery!)
        def _setup_session(conn: sqlite3.Connection):
            conn.execute(
                """
                CREATE TABLE SessionTable (
                    username TEXT, unread_count INTEGER, summary TEXT,
                    last_timestamp INTEGER, last_sender_display_name TEXT
                )
                """
            )
            ts_2026_08 = int(datetime(2026, 8, 10, 12, 0, 0).timestamp())
            conn.execute(
                "INSERT INTO SessionTable VALUES (?, 0, '2026最新消息', ?, '')",
                (self.peer, ts_2026_08),
            )

        _write_encrypted_sqlite(self.db_storage / "session" / "session.db", _setup_session, self.key_hex)

        # message_0.db (2026-05+): rowid=1 is self, rowid=2 is peer
        def _setup_msg0(conn: sqlite3.Connection):
            conn.execute("CREATE TABLE Name2Id (user_name TEXT)")
            conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (1, ?)", (self.my_wxid,))
            conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (2, ?)", (self.peer,))
            conn.execute(f"CREATE TABLE {peer_tbl} ({self._msg_schema()})")
            ts_dup = int(datetime(2026, 5, 11, 7, 0, 0).timestamp())
            ts_aug = int(datetime(2026, 8, 10, 12, 0, 0).timestamp())
            conn.executemany(
                f"INSERT INTO {peer_tbl} VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)",
                [
                    # server_id=5000 duplicated across message_0 and message_1 (newer shard should win)
                    (1, 5000, 1, 2, ts_dup, "分片边界消息-新片版本"),
                    (2, 5001, 1, 1, ts_aug, "2026年八月的新对话"),
                    (3, 0, 10000, 2, ts_aug + 5, "拍一拍系统提示A"),
                ],
            )

        _write_encrypted_sqlite(self.db_storage / "message" / "message_0.db", _setup_msg0, self.key_hex)

        # message_1.db (2025-12): rowid=1 is PEER (NOT self!), rowid=2 is SELF!
        # Also reuses local_id 1, 2, 3!
        def _setup_msg1(conn: sqlite3.Connection):
            conn.execute("CREATE TABLE Name2Id (user_name TEXT)")
            conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (1, ?)", (self.peer,))
            conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (2, ?)", (self.my_wxid,))
            conn.execute(f"CREATE TABLE {peer_tbl} ({self._msg_schema()})")
            ts_dec1 = int(datetime(2025, 12, 15, 20, 30, 0).timestamp())
            ts_dup = int(datetime(2026, 5, 11, 7, 0, 0).timestamp())
            conn.executemany(
                f"INSERT INTO {peer_tbl} VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)",
                [
                    (1, 4001, 1, 1, ts_dec1, "2025年十二月来自123宝宝的问候"),
                    (2, 4002, 1, 2, ts_dec1 + 60, "2025年十二月我的回复"),
                    (3, 0, 10000, 1, ts_dec1 + 90, "拍一拍系统提示B"),
                    (4, 5000, 1, 1, ts_dup, "分片边界消息-旧片重复版本"),
                ],
            )

        _write_encrypted_sqlite(self.db_storage / "message" / "message_1.db", _setup_msg1, self.key_hex)

        # message_5.db (2021-11): oldest shard with exclusive keyword & archived room missing from SessionTable
        def _setup_msg5(conn: sqlite3.Connection):
            conn.execute("CREATE TABLE Name2Id (user_name TEXT)")
            conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (1, ?)", (self.archived_room,))
            conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (2, ?)", (self.peer,))
            conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (3, ?)", (self.my_wxid,))
            conn.execute(f"CREATE TABLE {room_tbl} ({self._msg_schema()})")
            ts_2021 = int(datetime(2021, 11, 6, 9, 15, 0).timestamp())
            conn.execute(
                f"INSERT INTO {room_tbl} VALUES (1, 1001, 1, 2, ?, ?, NULL, NULL)",
                (ts_2021, f"{self.peer}:\n远古二零二一独家暗号麒麟阁"),
            )

        _write_encrypted_sqlite(self.db_storage / "message" / "message_5.db", _setup_msg5, self.key_hex)

        # message_fts.db (must be EXCLUDED by SyncEngine and discover_shards_in_dir!)
        (self.db_storage / "message" / "message_fts.db").write_bytes(b"NOT_TRACKED_FTS_INDEX" * 300)

        # message_resource.db (must be synced separately, NOT treated as a Msg_* shard!)
        def _setup_msg_res(conn: sqlite3.Connection):
            conn.execute("CREATE TABLE MessageResourceInfo (resource_id INT)")
            conn.execute("INSERT INTO MessageResourceInfo VALUES (42)")

        _write_encrypted_sqlite(self.db_storage / "message" / "message_resource.db", _setup_msg_res, self.key_hex)

        # media_0.db + media_1.db
        for idx in (0, 1):
            def _setup_media(conn: sqlite3.Connection, i=idx):
                conn.execute("CREATE TABLE VoiceInfo (svr_id INT, voice_data BLOB, create_time INT)")
                conn.execute("INSERT INTO VoiceInfo VALUES (?, ?, 1700000000)", (9000 + i, b"SILK"))

            _write_encrypted_sqlite(self.db_storage / "message" / f"media_{idx}.db", _setup_media, self.key_hex)

        # biz_message_0.db + biz_message_1.db
        def _setup_biz0(conn: sqlite3.Connection):
            conn.execute("CREATE TABLE Name2Id (user_name TEXT)")

        def _setup_biz1(conn: sqlite3.Connection):
            conn.execute("CREATE TABLE Name2Id (user_name TEXT)")
            conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (1, ?)", (self.biz_old,))
            conn.execute(f"CREATE TABLE {biz_tbl} ({self._msg_schema()})")
            conn.execute(
                f"INSERT INTO {biz_tbl} VALUES (1, 8001, 1, 1, 1660000000, '老分片公众号专栏文章', NULL, NULL)"
            )

        _write_encrypted_sqlite(self.db_storage / "message" / "biz_message_0.db", _setup_biz0, self.key_hex)
        _write_encrypted_sqlite(self.db_storage / "message" / "biz_message_1.db", _setup_biz1, self.key_hex)

    def test_sync_engine_discovers_all_shards_excludes_fts_and_builds_index(self):
        engine = SyncEngine(config_path=self.cfg_path, decrypted_dir=self.dec_dir)
        status = engine.check_status()
        tracked_names = [it["db_name"] for it in status]
        self.assertIn("message_0.db", tracked_names)
        self.assertIn("message_1.db", tracked_names)
        self.assertIn("message_5.db", tracked_names)
        self.assertIn("media_0.db", tracked_names)
        self.assertIn("media_1.db", tracked_names)
        self.assertIn("biz_message_0.db", tracked_names)
        self.assertIn("biz_message_1.db", tracked_names)
        self.assertIn("message_resource.db", tracked_names)
        self.assertNotIn("message_fts.db", tracked_names)

        res = engine.sync()
        self.assertEqual(res["errors"], [])
        self.assertTrue(res["has_updates"])
        self.assertFalse((self.dec_dir / "message_fts.db").exists())
        self.assertTrue((self.dec_dir / "message_5.db").is_file())
        self.assertTrue((self.dec_dir / "message_resource.db").is_file())
        self.assertTrue((self.dec_dir / INDEX_FILENAME).is_file())

        # discover_shards_in_dir on decrypted_dir must exclude message_resource.db & .msg_index.sqlite
        self.assertEqual(
            discover_shards_in_dir(self.dec_dir, "message"),
            ["message_0.db", "message_1.db", "message_5.db"],
        )

        # Second sync with no source modifications skips all DBs and index rebuild
        res2 = engine.sync()
        self.assertFalse(res2["has_updates"])
        self.assertEqual(res2["synced"], [])
        idx_noop = build_or_update_msg_index(self.dec_dir)
        self.assertEqual(idx_noop["updated_shards"], [])

    def test_cross_shard_merge_dedup_per_shard_name2id_pagination_and_search(self):
        engine = SyncEngine(config_path=self.cfg_path, decrypted_dir=self.dec_dir)
        engine.sync()

        parser = WeChatParser(self.dec_dir, my_wxid=self.my_wxid_dir, read_only=True)

        # 1. Deduplicated count for 123宝宝: 3 rows in msg0 + 4 rows in msg1 - 1 duplicate server_id=5000 = 6!
        # Both server_id=0 system tips are preserved (not collapsed into one).
        self.assertEqual(parser.get_message_count(self.peer), 6)

        all_peer_msgs = parser.get_messages(self.peer, limit=0)
        self.assertEqual(len(all_peer_msgs), 6)
        # Chronological ascending order across message_1 -> message_0
        self.assertEqual(
            [m["content"] for m in all_peer_msgs],
            [
                "2025年十二月来自123宝宝的问候",
                "2025年十二月我的回复",
                "拍一拍系统提示B",
                "分片边界消息-新片版本",
                "2026年八月的新对话",
                "拍一拍系统提示A",
            ],
        )

        # Verify per-shard Name2Id: in message_1.db rowid=1 is peer (is_self=False), rowid=2 is self (is_self=True)!
        self.assertFalse(all_peer_msgs[0]["is_self"])
        self.assertEqual(all_peer_msgs[0]["sender_name"], "123宝宝")
        self.assertTrue(all_peer_msgs[1]["is_self"])
        self.assertEqual(all_peer_msgs[1]["sender_name"], "我")

        # Verify local_id uniqueness across shards (msg0 keeps 1..3, msg1 encodes 100_000_001..)
        lids = [m["local_id"] for m in all_peer_msgs]
        self.assertEqual(len(lids), len(set(lids)))
        self.assertEqual(encode_shard_local_id("message_0.db", 2), 2)
        self.assertEqual(decode_shard_local_id(all_peer_msgs[0]["local_id"]), (1, 1))

        # Pagination crossing shard boundary: latest 2 (offset=0), middle 2 (offset=2), oldest 2 (offset=4)
        p0 = parser.get_messages(self.peer, limit=2, offset=0)
        p1 = parser.get_messages(self.peer, limit=2, offset=2)
        p2 = parser.get_messages(self.peer, limit=2, offset=4)
        self.assertEqual([m["content"] for m in p2 + p1 + p0], [m["content"] for m in all_peer_msgs])

        # Calendar & date jump into 2025-12
        cal = parser.get_message_calendar(self.peer)
        self.assertEqual(cal["first_date"], "2025-12-15")
        self.assertEqual(cal["dates"]["2025-12-15"], 3)
        dec_msgs = parser.get_messages(self.peer, date_str="2025-12-15")
        self.assertEqual(len(dec_msgs), 3)

        # Historical archived chatroom in message_5.db recovered in list_sessions
        sessions = parser.list_sessions(limit=20)
        sess_users = [s["username"] for s in sessions]
        self.assertIn(self.archived_room, sess_users)

        # Full-text search hits 2021-11 message_5.db keyword AND biz_message_1.db keyword (both >=3 and 2-char)
        hits_2021 = parser.search_messages("麒麟阁", limit=10)
        self.assertEqual(len(hits_2021), 1)
        self.assertEqual(hits_2021[0]["session_username"], self.archived_room)
        self.assertTrue(hits_2021[0]["create_time"].startswith("2021-11-06"))

        hits_2char = parser.search_messages("麒麟", limit=10)
        self.assertEqual(len(hits_2char), 1)

        hits_biz = parser.search_messages("专栏文章", limit=10)
        self.assertEqual(len(hits_biz), 1)
        self.assertEqual(hits_biz[0]["session_username"], self.biz_old)

        # get_message_raw works on historical shard via encoded local_id and server_id
        raw_by_lid = parser.get_message_raw(self.archived_room, local_id=hits_2021[0]["local_id"])
        self.assertIsNotNone(raw_by_lid)
        self.assertIn("麒麟阁", raw_by_lid["visible_content"])

        # MCP summary & Analytics overview reflect all shards and earliest 2021-11
        mcp = WeChatMCPServer(read_only=True, decrypted_dir=self.dec_dir, config_path=self.cfg_path)
        summary = mcp.handle_tool_call("wechat_get_data_summary", {})
        self.assertEqual(summary["totals"]["message_shards"], 3)
        self.assertTrue(summary["totals"]["first_message_time"].startswith("2021-11-06"))

        analytics = AnalyticsEngine(self.dec_dir, parser)
        ov = analytics.get_global_overview()
        self.assertTrue(ov["earliest_time"].startswith("2021-11-06"))
        years = analytics.get_available_years()
        self.assertEqual(years[0], 2026)
        self.assertEqual(years[-1], 2021)

        # Web API /api/messages/search?fast=1 finds message_5.db keyword
        old_dec, old_exp, old_cfg, old_api = (
            web_server.DEC_DIR,
            web_server.EXPORTS_DIR,
            web_server.CONFIG_PATH,
            web_server.API_INSTANCE,
        )
        web_server.DEC_DIR = self.dec_dir
        web_server.EXPORTS_DIR = self.exp_dir
        web_server.CONFIG_PATH = self.cfg_path
        web_server.API_INSTANCE = web_server.WeChatAPIServer(state_db_path=self.root / "state.sqlite")
        httpd = web_server.ThreadingHTTPServer(("127.0.0.1", 0), web_server.WeChatRequestHandler)
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=5)
            conn.request("GET", "/api/messages/search?query=%E9%BA%92%E9%BA%9F%E9%98%81&fast=1&limit=12")
            resp = conn.getresponse()
            payload = json.loads(resp.read().decode("utf-8"))
            conn.close()
            self.assertEqual(resp.status, 200)
            self.assertEqual(payload["count"], 1)
            self.assertIn("麒麟阁", payload["items"][0]["content"])
        finally:
            httpd.shutdown()
            th.join(timeout=3)
            httpd.server_close()
            web_server.DEC_DIR = old_dec
            web_server.EXPORTS_DIR = old_exp
            web_server.CONFIG_PATH = old_cfg
            web_server.API_INSTANCE = old_api


if __name__ == "__main__":
    unittest.main()
