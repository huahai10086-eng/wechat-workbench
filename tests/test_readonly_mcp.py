import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.mcp_server import WeChatMCPServer
from parser import WeChatParser


class ReadOnlyMCPTests(unittest.TestCase):
    username = "wxid_peer_ro"

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.decrypted_dir = Path(self.temp_dir.name) / "decrypted"
        self.decrypted_dir.mkdir()
        self._create_fixture()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _create_fixture(self):
        contact_path = self.decrypted_dir / "contact.db"
        with sqlite3.connect(contact_path) as conn:
            conn.executescript(
                """
                CREATE TABLE name2id (username TEXT);
                CREATE TABLE contact (
                    username TEXT, alias TEXT, remark TEXT, nick_name TEXT,
                    small_head_url TEXT, big_head_url TEXT
                );
                """
            )
            conn.execute("INSERT INTO name2id (username) VALUES (?)", (self.username,))
            conn.execute(
                "INSERT INTO contact VALUES (?, '', '测试联系人', '测试昵称', '', '')",
                (self.username,),
            )

        session_path = self.decrypted_dir / "session.db"
        with sqlite3.connect(session_path) as conn:
            conn.executescript(
                """
                CREATE TABLE SessionTable (
                    username TEXT, unread_count INTEGER, summary TEXT,
                    last_timestamp INTEGER, last_sender_display_name TEXT
                );
                """
            )
            conn.execute(
                "INSERT INTO SessionTable VALUES (?, 0, '第二条测试消息', 1728000001, '')",
                (self.username,),
            )

        message_path = self.decrypted_dir / "message_0.db"
        table_name = "Msg_" + hashlib.md5(self.username.encode()).hexdigest()
        with sqlite3.connect(message_path) as conn:
            conn.execute("CREATE TABLE Name2Id (user_name TEXT)")
            conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (1, 'wxid_self')")
            conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (2, ?)", (self.username,))
            conn.execute(
                f"""
                CREATE TABLE {table_name} (
                    local_id INTEGER, server_id INTEGER, local_type INTEGER,
                    real_sender_id INTEGER, create_time INTEGER,
                    message_content BLOB, compress_content BLOB, packed_info_data BLOB
                )
                """
            )
            conn.execute(
                f"INSERT INTO {table_name} VALUES (1, 1, 1, 1, 1728000000, '第一条测试消息', NULL, NULL)"
            )
            conn.execute(
                f"INSERT INTO {table_name} VALUES (2, 2, 1, 2, 1728000001, '第二条测试消息', NULL, NULL)"
            )

        biz_username = "gh_test_service"
        biz_table_name = "Msg_" + hashlib.md5(biz_username.encode()).hexdigest()
        biz_path = self.decrypted_dir / "biz_message_0.db"
        with sqlite3.connect(biz_path) as conn:
            conn.execute("CREATE TABLE Name2Id (user_name TEXT)")
            conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (1, ?)", (biz_username,))
            conn.execute(
                f"""
                CREATE TABLE {biz_table_name} (
                    local_id INTEGER, server_id INTEGER, local_type INTEGER,
                    real_sender_id INTEGER, create_time INTEGER,
                    message_content BLOB, compress_content BLOB, packed_info_data BLOB
                )
                """
            )
            conn.execute(
                f"INSERT INTO {biz_table_name} VALUES (1, 11, 1, 1, 1728000002, '公众号里的独立记录', NULL, NULL)"
            )

    def test_read_only_parser_rejects_writes(self):
        parser = WeChatParser(self.decrypted_dir, read_only=True)
        conn = parser._open_db("session.db")
        self.assertIsNotNone(conn)
        self.assertEqual(conn.execute("PRAGMA query_only").fetchone()[0], 1)
        with self.assertRaises(sqlite3.OperationalError):
            conn.execute("CREATE TABLE must_not_exist (id INTEGER)")
        conn.close()

    def test_read_only_server_exposes_only_query_tools(self):
        server = WeChatMCPServer(read_only=True, decrypted_dir=self.decrypted_dir)
        tool_names = {tool["name"] for tool in server.get_tools_manifest()}
        self.assertEqual(
            tool_names,
            {
                "wechat_search_messages",
                "wechat_get_chat_history",
                "wechat_list_sessions",
                "wechat_get_data_summary",
                "wechat_list_chat_images",
                "wechat_get_image",
                "wechat_get_message_raw",
                "wechat_list_moments",
                "wechat_get_moment_image",
                "wechat_list_favorites",
                "wechat_health",
            },
        )

        history = server.handle_tool_call(
            "wechat_get_chat_history", {"contact_name": "测试联系人", "limit": 5}
        )
        self.assertEqual(history["contact"], "测试联系人")
        self.assertEqual(history["count"], 2)
        self.assertEqual(history["messages"][-1]["content"], "第二条测试消息")
        self.assertTrue(history["messages"][-1]["time_bj"])

        search = server.handle_tool_call(
            "wechat_search_messages", {"query": "第二条", "limit": 5}
        )
        self.assertEqual(search["total_matches"], 1)
        self.assertEqual(search["results"][0]["contact"], "测试联系人")
        self.assertNotIn("session_username", search["results"][0])

        sessions = server.handle_tool_call("wechat_list_sessions", {"limit": 5})
        self.assertEqual(sessions[0]["contact"], "测试联系人")
        self.assertNotIn("username", sessions[0])

        for write_tool in ("wechat_sync_databases", "wechat_get_customer_crm", "wechat_get_group_intel"):
            blocked = server.handle_tool_call(write_tool, {"contact_name": "测试联系人", "group_name": "测试"})
            self.assertEqual(set(blocked), {"error"})
            self.assertEqual(set(blocked["error"]), {"code", "title"})
            self.assertEqual(blocked["error"]["code"], "TOOL_NOT_AVAILABLE")
            self.assertTrue(blocked["error"]["title"])
            self.assertNotIn("Traceback", str(blocked))

    def test_all_record_summary_is_aggregate_only(self):
        server = WeChatMCPServer(read_only=True, decrypted_dir=self.decrypted_dir)
        summary = server.handle_tool_call("wechat_get_data_summary", {})
        self.assertEqual(summary["status"], "ok")
        self.assertEqual(summary["sessions"]["visible"], 1)
        self.assertEqual(summary["sessions"]["active"], 1)
        self.assertEqual(summary["message_stores"]["message_0.db"]["messages"], 2)
        self.assertEqual(summary["message_stores"]["biz_message_0.db"]["messages"], 1)
        self.assertNotIn("测试联系人", str(summary))

    def test_read_only_server_does_not_create_missing_directories(self):
        missing_dir = Path(self.temp_dir.name) / "missing-decrypted"
        server = WeChatMCPServer(read_only=True, decrypted_dir=missing_dir)
        self.assertFalse(missing_dir.exists())
        self.assertEqual(server.parser.list_sessions(), [])

    def test_search_includes_public_account_database(self):
        parser = WeChatParser(self.decrypted_dir, read_only=True)
        matches = parser.search_messages("公众号里的独立记录", limit=5)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["session_username"], "gh_test_service")

    def test_search_uses_visible_text_not_transport_xml(self):
        table = "Msg_" + hashlib.md5(self.username.encode()).hexdigest()
        image = '<msg><img aeskey="transport-only-secret" cdnthumburl="hidden-marker"/></msg>'
        card = '<msg><appmsg><title>可见文章标题</title><des>完整业务说明</des><url>hidden-marker</url></appmsg></msg>'
        with sqlite3.connect(self.decrypted_dir / "message_0.db") as conn:
            for number, kind, body in [(3, 3, image), (4, 49, card)]:
                conn.execute(f"INSERT INTO {table} VALUES (?, ?, ?, 2, ?, ?, NULL, NULL)",
                             (number, number, kind, 1728000000 + number, body))
        parser = WeChatParser(self.decrypted_dir, read_only=True)
        self.assertEqual(parser.search_messages("hidden-marker"), [])
        self.assertEqual(parser.search_messages("transport-only-secret"), [])
        match = parser.search_messages("可见文章标题")[0]
        history = parser.get_messages(self.username, limit=1)[0]
        self.assertEqual(match["content"], history["content"])
        self.assertEqual(match["content"], "[可见文章标题] 完整业务说明")

    def test_search_preserves_complete_long_text_and_page_order(self):
        table = "Msg_" + hashlib.md5(self.username.encode()).hexdigest()
        long_text = "全文查询标记\n" + "正文不能截断。" * 1000
        with sqlite3.connect(self.decrypted_dir / "message_0.db") as conn:
            for number in (3, 4):
                conn.execute(f"INSERT INTO {table} VALUES (?, ?, 1, 2, ?, ?, NULL, NULL)",
                             (number, number, 1728000000 + number, long_text))
        parser = WeChatParser(self.decrypted_dir, read_only=True)
        first = parser.search_messages("全文查询标记", limit=1)
        second = parser.search_messages("全文查询标记", limit=1, offset=1)
        self.assertEqual(first[0]["local_id"], 4)
        self.assertEqual(second[0]["local_id"], 3)
        self.assertEqual(first[0]["content"], long_text)

    def test_search_formats_timestamps_only_for_returned_page(self):
        parser = WeChatParser(self.decrypted_dir, read_only=True)
        with patch("parser.datetime", wraps=datetime) as clock:
            self.assertEqual(parser.search_messages("未命中的关键词"), [])
            clock.fromtimestamp.assert_not_called()

            page = parser.search_messages("测试消息", limit=1, offset=1)
            clock.fromtimestamp.assert_called_once_with(1728000000)
        self.assertEqual(page[0]["local_id"], 1)
        self.assertEqual(
            page[0]["create_time"],
            datetime.fromtimestamp(1728000000).strftime("%Y-%m-%d %H:%M:%S"),
        )

    def test_card_keeps_destination_link_without_transport_fields(self):
        table = "Msg_" + hashlib.md5(self.username.encode()).hexdigest()
        body = '<msg><appmsg><title>实操文章</title><des>文章摘要</des><url>https://mp.weixin.qq.com/s?__biz=example&amp;mid=123</url><thumburl>https://cdn.example/hidden-preview</thumburl></appmsg></msg>'
        with sqlite3.connect(self.decrypted_dir / "message_0.db") as conn:
            conn.execute(f"INSERT INTO {table} VALUES (3, 3, 49, 2, 1728000003, ?, NULL, NULL)", (body,))
        server = WeChatMCPServer(read_only=True, decrypted_dir=self.decrypted_dir)
        history = server.handle_tool_call("wechat_get_chat_history", {"contact_name": "测试联系人", "limit": 1})
        self.assertEqual(history["messages"][0]["content"], "[实操文章] 文章摘要\nhttps://mp.weixin.qq.com/s?__biz=example&mid=123")
        search = server.handle_tool_call("wechat_search_messages", {"query": "mid=123"})
        self.assertEqual(search["results"][0]["content"], history["messages"][0]["content"])
        self.assertEqual(server.handle_tool_call("wechat_search_messages", {"query": "hidden-preview"})["results"], [])

    def test_group_search_drops_storage_sender_prefix(self):
        username = "fixture@chatroom"
        table = "Msg_" + hashlib.md5(username.encode()).hexdigest()
        with sqlite3.connect(self.decrypted_dir / "message_0.db") as conn:
            conn.execute("INSERT INTO Name2Id (user_name) VALUES (?)", (username,))
            conn.execute(f"CREATE TABLE {table} (local_id, server_id, local_type, real_sender_id, create_time, message_content, compress_content, packed_info_data)")
            conn.execute(f"INSERT INTO {table} VALUES (1, 1, 1, 2, 1728000005, ?, NULL, NULL)",
                         ("wxid_sender1:\n群里真正的业务内容",))
        parser = WeChatParser(self.decrypted_dir, read_only=True)
        self.assertEqual(parser.search_messages("sender1"), [])
        self.assertEqual(parser.search_messages("真正的业务")[0]["content"], "群里真正的业务内容")

    def test_system_template_is_visible_text_without_internal_ids(self):
        table = "Msg_" + hashlib.md5(self.username.encode()).hexdigest()
        body = '<sysmsg><sysmsgtemplate><content_template><template>"$username$"邀请"$names$"加入了群聊</template><link_list><link name="username"><memberlist><member><username>wxid_meta1</username><nickname>邀请人</nickname></member></memberlist></link><link name="names"><memberlist><member><nickname>新群友</nickname></member></memberlist></link></link_list></content_template></sysmsgtemplate></sysmsg>'
        with sqlite3.connect(self.decrypted_dir / "message_0.db") as conn:
            conn.execute(f"INSERT INTO {table} VALUES (3, 3, 10000, 2, 1728000003, ?, NULL, NULL)", (body,))
        parser = WeChatParser(self.decrypted_dir, read_only=True)
        self.assertEqual(parser.search_messages("meta1"), [])
        self.assertEqual(parser.search_messages("新群友")[0]["content"], '"邀请人"邀请"新群友"加入了群聊')

    def test_history_resolves_public_account_without_contact_row(self):
        server = WeChatMCPServer(read_only=True, decrypted_dir=self.decrypted_dir)
        history = server.handle_tool_call(
            "wechat_get_chat_history", {"contact_name": "gh_test_service", "limit": 5}
        )
        self.assertEqual(history["count"], 1)
        self.assertEqual(history["messages"][0]["content"], "公众号里的独立记录")

    def test_limit_zero_means_full_history_for_intentional_exports(self):
        parser = WeChatParser(self.decrypted_dir, read_only=True)
        messages = parser.get_messages(self.username, limit=0)
        self.assertEqual([message["content"] for message in messages], ["第一条测试消息", "第二条测试消息"])

    def test_stdio_responds_to_mcp_ping(self):
        proc = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "modules" / "mcp_readonly_server.py")],
            input=(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n").encode(),
            cwd=PROJECT_ROOT,
            capture_output=True,
            timeout=10,
            check=True,
        )
        self.assertEqual(json.loads(proc.stdout.decode().splitlines()[0]), {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {},
        })

    def test_chat_images_and_native_mcp_image_block_are_readonly(self):
        import base64
        import io
        from PIL import Image

        img_md5 = "a" * 32
        table = "Msg_" + hashlib.md5(self.username.encode()).hexdigest()
        with sqlite3.connect(self.decrypted_dir / "message_0.db") as conn:
            conn.execute(
                f"INSERT INTO {table} VALUES (3, 1003, 3, 2, 1728000010, ?, NULL, NULL)",
                (f'<msg><img md5="{img_md5}"/></msg>',),
            )

        # Create a 3.x XOR-encrypted .dat image under a synthetic wxid_dir
        wxid_dir = Path(self.temp_dir.name) / "wxid_fixture"
        session_md5 = hashlib.md5(self.username.encode()).hexdigest()
        img_dir = wxid_dir / "msg" / "attach" / session_md5 / "2026-11" / "Img"
        img_dir.mkdir(parents=True)
        buf = io.BytesIO()
        Image.new("RGB", (64, 48), color=(12, 120, 200)).save(buf, format="PNG")
        png_bytes = buf.getvalue()
        xor_key = 0xDF
        (img_dir / f"{img_md5}_h.dat").write_bytes(bytes(b ^ xor_key for b in png_bytes))

        server = WeChatMCPServer(read_only=True, decrypted_dir=self.decrypted_dir, wxid_dir=wxid_dir)
        history = server.handle_tool_call("wechat_get_chat_history", {"contact_name": "测试联系人", "limit": 5})
        self.assertEqual(history["messages"][-1]["img_md5"], img_md5)

        listed = server.handle_tool_call("wechat_list_chat_images", {"contact_name": "测试联系人"})
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["images"][0]["img_md5"], img_md5)

        res = server.handle_tool_call("wechat_get_image", {"md5": img_md5, "contact_name": "测试联系人"})
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["width"], 64)
        self.assertEqual(res["height"], 48)
        self.assertIn("_mcp_image", res)
        content_blocks = server._format_mcp_content(res)
        self.assertEqual(len(content_blocks), 2)
        self.assertEqual(content_blocks[0]["type"], "text")
        self.assertEqual(content_blocks[1]["type"], "image")
        self.assertEqual(content_blocks[1]["mimeType"], "image/png")
        self.assertEqual(base64.b64decode(content_blocks[1]["data"]), png_bytes)
        # Read-only mode must not create exports/ directory
        self.assertFalse((Path(self.temp_dir.name) / "exports").exists())

    def test_message_raw_extracts_card_xml_and_weapp_fields(self):
        table = "Msg_" + hashlib.md5(self.username.encode()).hexdigest()
        xml_body = (
            "<msg><appmsg><title>直播回放</title><des>企业微信直播</des>"
            "<url>https://example.com/live?livingid=abc123</url>"
            "<weappinfo><pagepath>pages/live/index?id=42</pagepath><appid>wx123456</appid></weappinfo>"
            "</appmsg></msg>"
        )
        with sqlite3.connect(self.decrypted_dir / "message_0.db") as conn:
            conn.execute(
                f"INSERT INTO {table} VALUES (9, 9009, 49, 2, 1728000020, ?, NULL, NULL)",
                (xml_body,),
            )
        server = WeChatMCPServer(read_only=True, decrypted_dir=self.decrypted_dir)
        raw = server.handle_tool_call(
            "wechat_get_message_raw",
            {"contact_name": "测试联系人", "server_id": "9009"},
        )
        self.assertEqual(raw["extracted"]["title"], "直播回放")
        self.assertEqual(raw["extracted"]["weapp_path"], "pages/live/index?id=42")
        self.assertIn("livingid=abc123", raw["raw_content"])

    def test_moments_and_favorites_readonly_tools(self):
        import io
        from PIL import Image
        from modules.moments_browser import MomentsBrowser

        post_id = "1450000000000000001"
        media_id = "1450000000000000002"
        sns_xml = (
            f"<TimelineObject><id>{post_id}</id><username>{self.username}</username>"
            "<createTime>1728000100</createTime><contentDesc>今天发一条带图朋友圈</contentDesc>"
            "<ContentObject><type>1</type><mediaList><media>"
            f"<id>{media_id}</id><type>2</type>"
            '<url md5="deadbeefdeadbeefdeadbeefdeadbeef">https://shmmsns.qpic.cn/mmsns/test/0</url>'
            "</media></mediaList></ContentObject></TimelineObject>"
        )
        with sqlite3.connect(self.decrypted_dir / "sns.db") as conn:
            conn.execute("CREATE TABLE SnsTimeLine (tid TEXT, user_name TEXT, content TEXT)")
            conn.execute("INSERT INTO SnsTimeLine VALUES (?, ?, ?)", (post_id, self.username, sns_xml))

        wxid_dir = Path(self.temp_dir.name) / "wxid_sns"
        cache_key = hashlib.md5(f"{post_id}_{media_id}_1".encode()).hexdigest()
        cache_file = wxid_dir / "cache" / "2026-11" / "Sns" / "Img" / cache_key[:2] / cache_key[2:]
        cache_file.parent.mkdir(parents=True)
        buf = io.BytesIO()
        Image.new("RGB", (40, 30), color=(220, 40, 60)).save(buf, format="PNG")
        png_bytes = buf.getvalue()
        cache_file.write_bytes(png_bytes)

        # Verify pure-Python WxIsaac64 round-trip decryption
        ks = MomentsBrowser._wx_isaac64_keystream(1234567890, len(png_bytes))
        encrypted = bytes(a ^ b for a, b in zip(png_bytes, ks))
        dec, mime = MomentsBrowser._decrypt_cdn_payload(encrypted, "1234567890")
        self.assertEqual(mime, "image/png")
        self.assertEqual(dec, png_bytes)

        with sqlite3.connect(self.decrypted_dir / "favorite.db") as conn:
            conn.execute(
                "CREATE TABLE fav_db_item (local_id INTEGER, type INTEGER, update_time INTEGER, content TEXT, fromusr TEXT)"
            )
            conn.execute(
                "INSERT INTO fav_db_item VALUES (1, 5, 1728000200, ?, ?)",
                ("<favitem><title>收藏文章</title><desc>摘要</desc></favitem>", self.username),
            )

        server = WeChatMCPServer(read_only=True, decrypted_dir=self.decrypted_dir, wxid_dir=wxid_dir)
        moments = server.handle_tool_call("wechat_list_moments", {"query": "带图朋友圈"})
        self.assertEqual(moments["total"], 1)
        self.assertEqual(moments["moments"][0]["media_count"], 1)

        mimg = server.handle_tool_call(
            "wechat_get_moment_image",
            {"post_id": post_id, "media_index": 0, "allow_remote": False},
        )
        self.assertEqual(mimg["status"], "ok")
        self.assertEqual(mimg["width"], 40)
        self.assertEqual(mimg["_mcp_image"]["mimeType"], "image/png")

        favs = server.handle_tool_call("wechat_list_favorites", {"query": "收藏文章"})
        self.assertEqual(favs["total"], 1)
        self.assertEqual(favs["items"][0]["title"], "收藏文章")
        self.assertFalse((Path(self.temp_dir.name) / "exports").exists())

    def test_scoped_readonly_blocks_moments_favorites_and_unverified_images(self):
        server = WeChatMCPServer(
            read_only=True,
            decrypted_dir=self.decrypted_dir,
            allowed_session_ids={self.username},
        )
        tool_names = {t["name"] for t in server.get_tools_manifest()}
        self.assertNotIn("wechat_list_moments", tool_names)
        self.assertNotIn("wechat_get_moment_image", tool_names)
        self.assertNotIn("wechat_list_favorites", tool_names)
        self.assertIn("error", server.handle_tool_call("wechat_list_moments", {}))
        self.assertIn("error", server.handle_tool_call("wechat_get_image", {"md5": "b" * 32}))
        self.assertIn(
            "error",
            server.handle_tool_call("wechat_get_image", {"md5": "b" * 32, "contact_name": "测试联系人"}),
        )


if __name__ == "__main__":
    unittest.main()
