import hashlib
import http.client
import importlib.util
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from exporter import WeChatExporter
from modules.analytics_engine import AnalyticsEngine
from modules.resource_manager import ResourceManager
from modules.workbench_settings import WorkbenchStateStore
from parser import WeChatParser

SERVER_PATH = PROJECT_ROOT / "web" / "server.py"
SPEC = importlib.util.spec_from_file_location("wechat_web_server_feature_test", SERVER_PATH)
web_server = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(web_server)


class WorkbenchFeatureTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.dec_dir = self.root / "decrypted"
        self.exp_dir = self.root / "exports"
        self.dec_dir.mkdir()
        self.exp_dir.mkdir()
        self.my_wxid_dir_name = "wxid_me_01ab"
        self.my_wxid_clean = "wxid_me"
        self._build_realistic_fixture()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _build_realistic_fixture(self):
        # 1. contact.db with friends, unnamed chatroom + chatroom_member, subscription & service biz_info
        with sqlite3.connect(self.dec_dir / "contact.db") as conn:
            conn.executescript(
                """
                CREATE TABLE name2id (username TEXT);
                CREATE TABLE contact (
                    username TEXT, alias TEXT, remark TEXT, nick_name TEXT,
                    small_head_url TEXT, big_head_url TEXT,
                    local_type INTEGER, verify_flag INTEGER, description TEXT
                );
                CREATE TABLE stranger (
                    username TEXT, remark TEXT, nick_name TEXT,
                    small_head_url TEXT, big_head_url TEXT
                );
                CREATE TABLE biz_info (
                    username TEXT, type INTEGER, brand_icon_url TEXT
                );
                CREATE TABLE chatroom_member (
                    room_id INTEGER, member_id INTEGER
                );
                CREATE TABLE chat_room (
                    id INTEGER PRIMARY KEY, username TEXT, owner TEXT, ext_buffer BLOB
                );
                """
            )
            users = [
                self.my_wxid_clean,          # rowid 1
                "wxid_zhou",                  # rowid 2
                "wxid_chen",           # rowid 3
                "room_56@chatroom",      # rowid 4 (unnamed group)
                "gh_sub_xinhua",             # rowid 5 (subscription)
                "gh_srv_apple",              # rowid 6 (service)
            ]
            for u in users:
                conn.execute("INSERT INTO name2id (username) VALUES (?)", (u,))

            conn.executemany(
                "INSERT INTO contact VALUES (?, ?, ?, ?, '', '', ?, 0, '')",
                [
                    (self.my_wxid_clean, "wt_self", "", "林晓", 1),
                    ("wxid_zhou", "xin_id", "周明", "鑫", 1),
                    ("wxid_chen", "lhl_id", "", "陈楠", 1),
                    ("room_56@chatroom", "", "", "", 2),  # Unnamed group!
                    ("gh_sub_xinhua", "xinhuashe", "", "新华社", 1),
                    ("gh_srv_apple", "apple_srv", "", "Apple 授权服务商", 1),
                    ("wxid_b_al", "alias_demo_8", "", "\x7f\x7f\x7f\x7f", 1),
                    ("wxid_b_rn", "", "", "\ufff4\xa0\ufff4", 1),
                    ("wxid_b_wx", "", "", "\U000e0000\u3164", 1),
                ],
            )
            # Protobuf ext_buffer entry: field 1 -> { field 1: "wxid_b_rn", field 2: "群内阿哲" }
            u_bytes = b"wxid_b_rn"
            rn_bytes = "群内阿哲".encode("utf-8")
            sub_msg = b"\x0a" + bytes([len(u_bytes)]) + u_bytes + b"\x12" + bytes([len(rn_bytes)]) + rn_bytes
            ext_buf = b"\x0a" + bytes([len(sub_msg)]) + sub_msg
            conn.execute(
                "INSERT INTO chat_room (username, owner, ext_buffer) VALUES (?, ?, ?)",
                ("room_56@chatroom", "wxid_zhou", ext_buf),
            )
            conn.executemany(
                "INSERT INTO biz_info VALUES (?, ?, '')",
                [
                    ("gh_sub_xinhua", 0),  # 0 = 订阅号
                    ("gh_srv_apple", 1),   # 1 = 服务号
                ],
            )
            conn.executemany(
                "INSERT INTO chatroom_member VALUES (?, ?)",
                [
                    (4, 2),  # 周明
                    (4, 1),  # 林晓 (本人，应自动剔除)
                    (4, 3),  # 陈楠
                ],
            )

        base_ts = int(time.time()) - 7200
        # 2. session.db
        with sqlite3.connect(self.dec_dir / "session.db") as conn:
            conn.executescript(
                """
                CREATE TABLE SessionTable (
                    username TEXT, unread_count INTEGER, summary TEXT,
                    last_timestamp INTEGER, last_sender_display_name TEXT
                );
                """
            )
            conn.executemany(
                "INSERT INTO SessionTable VALUES (?, ?, ?, ?, '')",
                [
                    ("wxid_zhou", 0, "明天确认合同", base_ts + 500),
                    ("brandservicesessionholder", 1, "寄修服务已送达", base_ts + 400),
                    ("gh_srv_apple", 2, "寄修服务已送达", base_ts + 400),
                    ("room_56@chatroom", 0, "群里聊方案", base_ts + 300),
                    ("brandsessionholder", 1, "新华社: 今日要闻", base_ts + 200),
                    ("gh_sub_xinhua", 3, "今日要闻", base_ts + 200),
                ],
            )

        # 3. message_0.db with normal messages, @mention, recalled messages (quoted + unquoted + snapshotted), file
        friend_table = "Msg_" + hashlib.md5(b"wxid_zhou").hexdigest()
        room_table = "Msg_" + hashlib.md5(b"room_56@chatroom").hexdigest()
        with sqlite3.connect(self.dec_dir / "message_0.db") as conn:
            conn.execute("CREATE TABLE Name2Id (user_name TEXT)")
            conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (1, ?)", (self.my_wxid_clean,))
            conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (2, 'wxid_zhou')")
            conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (3, 'wxid_chen')")

            schema = """
                local_id INTEGER, server_id INTEGER, local_type INTEGER,
                real_sender_id INTEGER, create_time INTEGER,
                message_content BLOB, compress_content BLOB, packed_info_data BLOB
            """
            conn.execute(f"CREATE TABLE {friend_table} ({schema})")
            conn.executemany(
                f"INSERT INTO {friend_table} VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)",
                [
                    (1, 1001, 1, 2, base_ts + 100, "第一句合作问候"),
                    (2, 1002, 1, 1, base_ts + 120, "=SUM(1,2) 公式测试与确认报价"),
                    # Recalled message 1003 whose original was quoted by local_id=4!
                    (
                        3,
                        1003,
                        10000,
                        2,
                        base_ts + 150,
                        '<?xml version="1.0"?><sysmsg type="revokemsg"><revokemsg><content>"周明" 撤回了一条消息</content></revokemsg></sysmsg>',
                    ),
                    (
                        4,
                        1004,
                        49,
                        1,
                        base_ts + 160,
                        '<msg><appmsg><title>收到</title><type>57</type><refermsg><svrid>1003</svrid><displayname>周明</displayname><content>撤回前的底价是8800元</content></refermsg></appmsg></msg>',
                    ),
                    # Recalled message 1005 with NO quote (overwritten)
                    (
                        5,
                        1005,
                        10000,
                        2,
                        base_ts + 180,
                        '<?xml version="1.0"?><sysmsg type="revokemsg"><revokemsg><content>"周明" 撤回了一条消息</content></revokemsg></sysmsg>',
                    ),
                    # Recalled message 1006 that will be rescued from local snapshot
                    (
                        6,
                        1006,
                        10000,
                        2,
                        base_ts + 190,
                        '<?xml version="1.0"?><sysmsg type="revokemsg"><revokemsg><content>"周明" 撤回了一条消息</content></revokemsg></sysmsg>',
                    ),
                ],
            )

            conn.execute(f"CREATE TABLE {room_table} ({schema})")
            conn.executemany(
                f"INSERT INTO {room_table} VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)",
                [
                    (1, 2001, 1, 2, base_ts + 250, "wxid_zhou:\n@林晓 请看一下群方案"),
                    (
                        2,
                        2002,
                        25769803825,
                        3,
                        base_ts + 300,
                        'wxid_chen:\n<?xml version="1.0"?><msg><appmsg><title>合作方案.pdf</title><type>6</type><appattach><totallen>2048</totallen><fileext>pdf</fileext></appattach></appmsg></msg>',
                    ),
                ],
            )

    def test_unnamed_chatroom_and_biz_folding(self):
        parser = WeChatParser(self.dec_dir, self.my_wxid_dir_name, read_only=True)
        # Requirement 3: unnamed chatroom displays member names without self
        self.assertEqual(parser.get_contact_display_name("room_56@chatroom"), "周明、陈楠")

        # Requirement 2: folded subscription & service entries in chronological order
        collapsed = parser.list_sessions(limit=20, collapse_biz=True)
        names = [s["display_name"] for s in collapsed]
        self.assertEqual(names, ["周明", "服务号", "周明、陈楠", "订阅号消息"])

        sub_children = parser.list_sessions(limit=20, collapse_biz=True, biz_folder="subscription")
        self.assertEqual([c["display_name"] for c in sub_children], ["新华社"])

        srv_children = parser.list_sessions(limit=20, collapse_biz=True, biz_folder="service")
        self.assertEqual([c["display_name"] for c in srv_children], ["Apple 授权服务商"])

        # Default collapse_biz=False preserves legacy MCP behavior
        legacy = parser.list_sessions(limit=20, collapse_biz=False)
        legacy_users = [s["username"] for s in legacy]
        self.assertNotIn("brandsessionholder", legacy_users)
        self.assertIn("gh_sub_xinhua", legacy_users)

    def test_readonly_anti_recall_quote_snapshot_and_honest_overwritten(self):
        parser = WeChatParser(self.dec_dir, self.my_wxid_dir_name, read_only=True)
        store = WorkbenchStateStore(self.root / "state.sqlite")
        store.save_message_snapshots(
            "wxid_zhou",
            [{"server_id": "1006", "local_id": 6, "sender_name": "周明", "content": "快照保存的撤回前原文", "create_time": "2026-12-04 00:00:00"}],
        )
        snaps = store.get_session_snapshots("wxid_zhou")
        msgs = parser.get_messages("wxid_zhou", limit=20, snapshot_lookup=snaps)
        by_srv = {m["server_id"]: m for m in msgs}

        # 1003 rescued from quote (<refermsg>)
        self.assertTrue(by_srv["1003"]["is_recalled"])
        self.assertIn("撤回前的底价是8800元", by_srv["1003"]["recalled_original"])
        self.assertEqual(by_srv["1003"]["recall_source"], "quote")

        # 1005 unquoted & unsnapshotted -> honestly marked overwritten
        self.assertTrue(by_srv["1005"]["is_recalled"])
        self.assertEqual(by_srv["1005"]["recalled_original"], "")
        self.assertEqual(by_srv["1005"]["recall_source"], "overwritten")

        # 1006 rescued from local pre-recall snapshot
        self.assertTrue(by_srv["1006"]["is_recalled"])
        self.assertIn("快照保存的撤回前原文", by_srv["1006"]["recalled_original"])
        self.assertEqual(by_srv["1006"]["recall_source"], "snapshot")

    def test_txt_and_xlsx_exports_and_backup_snapshot(self):
        parser = WeChatParser(self.dec_dir, self.my_wxid_dir_name, read_only=True)
        msgs = parser.get_messages("wxid_zhou", limit=20)

        txt_path = self.exp_dir / "out.txt"
        xlsx_path = self.exp_dir / "out.xlsx"
        WeChatExporter.export_txt("周明", msgs, txt_path)
        WeChatExporter.export_xlsx("周明", msgs, xlsx_path)

        self.assertIn("第一句合作问候", txt_path.read_text(encoding="utf-8"))
        self.assertTrue(zipfile.is_zipfile(xlsx_path))
        with zipfile.ZipFile(xlsx_path, "r") as zf:
            sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
            # Formula injection must be neutralized with leading apostrophe
            self.assertIn("'=SUM(1,2)", sheet_xml)

        store = WorkbenchStateStore(self.root / "state_bk.sqlite")
        rm = ResourceManager(self.dec_dir, self.exp_dir, parser)
        bk = rm.create_database_backup(store)
        self.assertEqual(bk["db_count"], 3)
        self.assertTrue((self.exp_dir / "backups" / bk["file_name"]).is_file())

    def test_web_api_app_lock_ai_default_off_and_analytics_endpoints(self):
        old_dec = web_server.DEC_DIR
        old_exp = web_server.EXPORTS_DIR
        old_cfg = web_server.CONFIG_PATH
        old_api = web_server.API_INSTANCE

        cfg_file = self.root / "config.json"
        cfg_file.write_text(json.dumps({"myWxid": self.my_wxid_dir_name, "dbPath": str(self.root)}), encoding="utf-8")

        web_server.DEC_DIR = self.dec_dir
        web_server.EXPORTS_DIR = self.exp_dir
        web_server.CONFIG_PATH = cfg_file
        web_server.API_INSTANCE = web_server.WeChatAPIServer(state_db_path=self.root / "api_state.sqlite")

        httpd = web_server.ThreadingHTTPServer(("127.0.0.1", 0), web_server.WeChatRequestHandler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        port = httpd.server_port
        origin_hdr = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}

        def req(method, path, body=None, extra_headers=None):
            hdrs = dict(origin_hdr if method == "POST" else {})
            if extra_headers:
                hdrs.update(extra_headers)
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
            conn.request(method, path, body=payload, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            status = resp.status
            conn.close()
            return status, json.loads(raw.decode("utf-8"))

        try:
            # 1. AI defaults to OFF and blocks /api/agent/ask with 403
            st, settings_resp = req("GET", "/api/settings")
            self.assertEqual(st, 200)
            self.assertFalse(settings_resp["settings"]["aiEnabled"])

            st, ask_resp = req("POST", "/api/agent/ask", {"question": "测试提问"})
            self.assertEqual(st, 403)
            self.assertEqual(ask_resp["error"]["code"], "AI_DISABLED")
            self.assertIn("默认关闭", ask_resp["error"]["title"])

            # 2. Rejects plaintext API key in settings
            st, bad_key = req("POST", "/api/settings", {"aiKeyRef": "raw_plaintext_forbidden"})
            self.assertEqual(st, 400)

            # 3. Analytics, Dual Report, Footprint (@mention), Contacts, Resources
            st, ov = req("GET", "/api/analytics/overview")
            self.assertEqual(st, 200)
            self.assertGreaterEqual(ov["total_messages"], 8)

            st, fp = req("GET", "/api/footprint?days=365")
            self.assertEqual(st, 200)
            self.assertEqual(fp["mention_count"], 1)

            st, dr = req("GET", "/api/dual_report?talker=wxid_zhou")
            self.assertEqual(st, 200)
            self.assertEqual(dr["display_name"], "周明")

            st, res_files = req("GET", "/api/resources?kind=file")
            self.assertEqual(st, 200)
            self.assertEqual(res_files["items"][0]["title"], "合作方案.pdf")

            # 4. App Lock lifecycle: set password -> lock -> 423 -> unlock -> 200
            st, pwd_res = req("POST", "/api/auth/set_password", {"password": "2468", "enable_lock": True})
            self.assertEqual(st, 200)
            tok = pwd_res["token"]

            st, _ = req("POST", "/api/auth/lock", {}, {"X-Workbench-Token": tok})
            self.assertEqual(st, 200)

            st, locked_res = req("GET", "/api/sessions")
            self.assertEqual(st, 423)
            self.assertTrue(locked_res["locked"])

            st, bad_unlock = req("POST", "/api/auth/unlock", {"password": "0000"})
            self.assertEqual(st, 401)

            st, ok_unlock = req("POST", "/api/auth/unlock", {"password": "2468"})
            self.assertEqual(st, 200)
            new_tok = ok_unlock["token"]

            st, sess_ok = req("GET", "/api/sessions", extra_headers={"X-Workbench-Token": new_tok})
            self.assertEqual(st, 200)
            self.assertGreaterEqual(sess_ok["total"], 4)

            # 5. Calendar daily counts, full-text message search, and structured quote/file fields
            st, cal_res = req(
                "GET", "/api/messages/calendar?talker=wxid_zhou", extra_headers={"X-Workbench-Token": new_tok}
            )
            self.assertEqual(st, 200)
            self.assertGreaterEqual(cal_res["total_messages"], 6)
            self.assertGreaterEqual(cal_res["total_days"], 1)

            st, search_res = req(
                "GET",
                "/api/messages/search?query=%E6%96%B9%E6%A1%88",
                extra_headers={"X-Workbench-Token": new_tok},
            )
            self.assertEqual(st, 200)
            self.assertGreaterEqual(search_res["count"], 1)

            st, msgs_xin = req(
                "GET", "/api/messages?talker=wxid_zhou", extra_headers={"X-Workbench-Token": new_tok}
            )
            self.assertEqual(st, 200)
            by_lid = {m["local_id"]: m for m in msgs_xin["messages"]}
            self.assertEqual(by_lid[4]["quote_info"]["svr_id"], "1003")
            self.assertEqual(by_lid[4]["quote_info"]["content"], "撤回前的底价是8800元")

            st, msgs_room = req(
                "GET",
                "/api/messages?talker=room_56%40chatroom",
                extra_headers={"X-Workbench-Token": new_tok},
            )
            self.assertEqual(st, 200)
            room_by_lid = {m["local_id"]: m for m in msgs_room["messages"]}
            self.assertEqual(room_by_lid[2]["file_info"]["title"], "合作方案.pdf")
            self.assertEqual(room_by_lid[2]["file_info"]["ext"], "pdf")
        finally:
            httpd.shutdown()
            thread.join(timeout=3)
            httpd.server_close()
            web_server.DEC_DIR = old_dec
            web_server.EXPORTS_DIR = old_exp
            web_server.CONFIG_PATH = old_cfg
            web_server.API_INSTANCE = old_api

    def test_invisible_nickname_fallback_chain_never_returns_blank(self):
        parser = WeChatParser(self.dec_dir, my_wxid=self.my_wxid_dir_name)
        # 1. Control chars \x7f\x7f\x7f\x7f with alias -> falls back to alias
        self.assertEqual(parser.get_contact_display_name("wxid_b_al"), "alias_demo_8")
        # 2. Unassigned \ufff4 with group nickname in chat_room.ext_buffer -> falls back to group nickname
        self.assertEqual(parser.get_contact_display_name("wxid_b_rn"), "群内阿哲")
        self.assertEqual(
            parser.get_contact_display_name("wxid_b_rn", room_username="room_56@chatroom"),
            "群内阿哲",
        )
        # 3. Tag/blank filler \U000e0000\u3164 with no alias or group nick -> falls back to wxid
        self.assertEqual(parser.get_contact_display_name("wxid_b_wx"), "wxid_b_wx")
        # 4. Empty input never returns empty string
        self.assertTrue(bool(parser.get_contact_display_name("").strip()))


if __name__ == "__main__":
    unittest.main()
