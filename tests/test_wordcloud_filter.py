#!/usr/bin/env python3
"""
词云去广告与真实聊天口径专项回归测试：
1. 默认排除公众号/服务号(gh_*、biz_info、biz_message、verify_flag!=0)、机器人/系统号(filehelper、weixin、单向@openim领券助手、福利群)
2. 不误伤有真实双向往来的 @openim 商务联系人与工业机器人行业好友
3. 单条营销广告(外链 http、mp://、#小程序://、dpurl.cn、mp.weixin.qq.com、红包/紅包/优惠券/满减/23亓/卡片 type=49)整条不计入词频
4. 系统提示(“你已添加了”“以上是打招呼的内容”、入群邀请、企微工作变更)、撤回、纯文本及 XML 引用壳、@提及与小黄脸[表情]清洗
5. 独立黑名单文件 config/wordcloud_blacklist.json 热加载及 Web API / MCP 的 include_marketing 开关切换
"""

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
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.analytics_engine import AnalyticsEngine
from modules.mcp_server import WeChatMCPServer
from modules.wordcloud_filter import (
    BLACKLIST_CONFIG_PATH,
    clean_message_for_wordcloud,
    load_wordcloud_filter_config,
)
from parser import WeChatParser

SERVER_PATH = PROJECT_ROOT / "web" / "server.py"
SPEC = importlib.util.spec_from_file_location("wechat_web_server_wc_test", SERVER_PATH)
web_server = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(web_server)


class WordCloudFilterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.dec_dir = self.root / "decrypted"
        self.exp_dir = self.root / "exports"
        self.dec_dir.mkdir()
        self.exp_dir.mkdir()
        self.my_wxid = "wxid_owner"
        self._build_fixture()

    def tearDown(self):
        self.tmp.cleanup()

    def _build_fixture(self):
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
                CREATE TABLE chatroom_member (room_id INTEGER, member_id INTEGER);
                CREATE TABLE chat_room (id INTEGER PRIMARY KEY, username TEXT, owner TEXT, ext_buffer BLOB);
                """
            )
            users = [
                self.my_wxid,                       # 1
                "wxid_fr1",                         # 2 真人好友
                "wxid_ind1",                        # 3 工业机器人行业客户（名字带“机器人”但系真人好友）
                "25984980001@openim",               # 4 单向领券机器人 (sent=0)
                "25984980002@openim",               # 5 双向沟通的企微真实客户 (sent>0)
                "filehelper",                       # 6 文件传输助手
                "weixin",                           # 7 微信团队 (vflag=56)
                "gh_meituan_coupon",                # 8 公众号 (gh_*, vflag=24)
                "room_01@chatroom",                 # 9 真人项目群
                "room_02@chatroom",                 # 10 美团外卖秒杀福利群
            ]
            for u in users:
                conn.execute("INSERT INTO name2id (username) VALUES (?)", (u,))

            conn.executemany(
                "INSERT INTO contact VALUES (?, '', ?, ?, '', '', ?, ?, '')",
                [
                    (self.my_wxid, "", "我", 1, 0),
                    ("wxid_fr1", "老张", "张总", 1, 0),
                    ("wxid_ind1", "李工_工业机器人&运控", "李工", 1, 0),
                    ("25984980001@openim", "", "闪购外卖领券助手²¹", 5, 0),
                    ("25984980002@openim", "企微林楠", "林楠", 5, 0),
                    ("filehelper", "", "文件传输助手", 1, 0),
                    ("weixin", "", "微信团队", 1, 56),
                    ("gh_meituan_coupon", "", "美团神券制造机", 1, 24),
                    ("room_01@chatroom", "", "AI创业实战群", 2, 0),
                    ("room_02@chatroom", "", "美团本地吃喝特价秒杀福利群", 2, 0),
                ],
            )
            conn.execute("INSERT INTO biz_info VALUES ('gh_meituan_coupon', 1, '')")

        now_ts = int(time.time()) - 3600
        with sqlite3.connect(self.dec_dir / "session.db") as conn:
            conn.execute(
                """
                CREATE TABLE SessionTable (
                    username TEXT, unread_count INTEGER, summary TEXT,
                    last_timestamp INTEGER, last_sender_display_name TEXT
                )
                """
            )
            conn.executemany(
                "INSERT INTO SessionTable VALUES (?, 0, '摘要', ?, '')",
                [(u, now_ts + idx) for idx, u in enumerate(["wxid_fr1", "room_01@chatroom", "room_02@chatroom"])],
            )

        schema = """
            local_id INTEGER PRIMARY KEY, server_id INTEGER, local_type INTEGER,
            real_sender_id INTEGER, create_time INTEGER,
            message_content BLOB, compress_content BLOB, packed_info_data BLOB
        """

        def tbl(u: str) -> str:
            return "Msg_" + hashlib.md5(u.encode()).hexdigest()

        with sqlite3.connect(self.dec_dir / "message_0.db") as conn:
            conn.execute("CREATE TABLE Name2Id (user_name TEXT)")
            for idx, u in enumerate(
                [
                    self.my_wxid,
                    "wxid_fr1",
                    "wxid_ind1",
                    "25984980001@openim",
                    "25984980002@openim",
                    "filehelper",
                    "weixin",
                    "gh_meituan_coupon",
                ],
                start=1,
            ):
                conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (?, ?)", (idx, u))

            # 1) 真人好友私聊：含正常对话 + 打招呼系统提示 + 撤回 + 外链广告 + 引用壳 + 小黄脸表情
            conn.execute(f"CREATE TABLE {tbl('wxid_fr1')} ({schema})")
            conn.executemany(
                f"INSERT INTO {tbl('wxid_fr1')} VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)",
                [
                    (1, 101, 1, 2, now_ts + 1, "以上是打招呼的内容"),
                    (2, 102, 1, 2, now_ts + 2, "你已添加了老张，现在可以开始聊天了。"),
                    (3, 103, 1, 2, now_ts + 3, "[捂脸][庆祝] 咱们今天把架构评审和产品交付敲定"),
                    (4, 104, 1, 1, now_ts + 4, "「老张：之前发来的旧报价单」\n- - - - - - - - - - - - - - -\n架构评审没问题，下午推进产品交付"),
                    (5, 105, 1, 2, now_ts + 5, "先领美团外卖大紅包 #小程序://美团丨外卖团购特价美食酒店电影/1/zZueHxZan 满减叠加23亓"),
                    (6, 106, 1, 2, now_ts + 6, "👉 http://dpurl.cn/sO44adRz 点击领取无门槛优惠券提现"),
                    (7, 107, 49, 2, now_ts + 7, "<msg><appmsg><title>双11超级红包补贴</title><des>美团优惠券立减</des><url>https://mp.weixin.qq.com/s/123</url></appmsg></msg>"),
                    (8, 108, 10000, 2, now_ts + 8, '<?xml version="1.0"?><sysmsg type="revokemsg"><revokemsg><content>"老张" 撤回了一条消息</content></revokemsg></sysmsg>'),
                ],
            )

            # 2) 工业机器人行业真人客户（双向沟通，名字含“机器人”不应误判为 bot）
            conn.execute(f"CREATE TABLE {tbl('wxid_ind1')} ({schema})")
            conn.executemany(
                f"INSERT INTO {tbl('wxid_ind1')} VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)",
                [
                    (1, 201, 1, 3, now_ts + 10, "伺服电机驱动方案确认了"),
                    (2, 202, 1, 1, now_ts + 11, "伺服电机参数已核对完毕"),
                ],
            )

            # 3) @openim 单向领券机器人 (sent=0，狂发 15 条红包广告)
            conn.execute(f"CREATE TABLE {tbl('25984980001@openim')} ({schema})")
            for i in range(1, 16):
                conn.execute(
                    f"INSERT INTO {tbl('25984980001@openim')} VALUES (?, ?, 1, 4, ?, ?, NULL, NULL)",
                    (i, 300 + i, now_ts + 20 + i, "淘宝闪购叠加紅包 mp://uTR0SJgDhnyQnWb 暴击霸王餐优惠券"),
                )

            # 4) @openim 双向企微客户 (sent > 0，包含一条企微工作变更提示 + 真实业务沟通)
            conn.execute(f"CREATE TABLE {tbl('25984980002@openim')} ({schema})")
            conn.executemany(
                f"INSERT INTO {tbl('25984980002@openim')} VALUES (?, ?, 1, ?, ?, ?, NULL, NULL)",
                [
                    (1, 401, 5, now_ts + 40, "由于工作变更，张昕@某机构将在24小时后添加为你的企业微信联系人，接替 群成员 继续为你提供服务。"),
                    (2, 402, 5, now_ts + 41, "年度框架合同已经盖章寄出"),
                    (3, 403, 1, now_ts + 42, "收到，年度框架合同我下午查收"),
                ],
            )

            # 5) filehelper & weixin 系统号
            conn.execute(f"CREATE TABLE {tbl('filehelper')} ({schema})")
            conn.execute(
                f"INSERT INTO {tbl('filehelper')} VALUES (1, 501, 1, 1, ?, '临时备忘密码测试词条文件传输', NULL, NULL)",
                (now_ts + 50,),
            )
            conn.execute(f"CREATE TABLE {tbl('weixin')} ({schema})")
            conn.execute(
                f"INSERT INTO {tbl('weixin')} VALUES (1, 502, 1, 7, ?, '微信登录安全提醒官方通知', NULL, NULL)",
                (now_ts + 51,),
            )

            # 6) 真人项目群：含真实讨论 + @成员提及 + 入群系统提示 + 引用消息
            conn.execute(f"CREATE TABLE {tbl('room_01@chatroom')} ({schema})")
            conn.executemany(
                f"INSERT INTO {tbl('room_01@chatroom')} VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)",
                [
                    (1, 601, 1, 2, now_ts + 60, 'wxid_fr1:\n"陈楠"邀请"苏晴"加入了群聊'),
                    (2, 602, 1, 2, now_ts + 61, "wxid_fr1:\n@陈楠\u2005知识库检索模块今天上线验证"),
                    (3, 603, 1, 1, now_ts + 62, f"{self.my_wxid}:\n知识库检索模块性能提升明显"),
                    (4, 604, 49, 2, now_ts + 63, "wxid_fr1:\n<msg><appmsg><title>同意</title><type>57</type><refermsg><svrid>602</svrid><displayname>陈楠</displayname><content>之前提的红包补贴方案</content></refermsg></appmsg></msg>"),
                ],
            )

            # 7) 美团秒杀福利群（纯营销刷屏）
            conn.execute(f"CREATE TABLE {tbl('room_02@chatroom')} ({schema})")
            for i in range(1, 12):
                conn.execute(
                    f"INSERT INTO {tbl('room_02@chatroom')} VALUES (?, ?, 1, 2, ?, ?, NULL, NULL)",
                    (i, 700 + i, now_ts + 70 + i, "wxid_fr1:\n美团外卖神券秒杀 领券立减 http://dpurl.cn/abc"),
                )

        with sqlite3.connect(self.dec_dir / "biz_message_0.db") as conn:
            conn.execute("CREATE TABLE Name2Id (user_name TEXT)")
            conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (1, 'gh_meituan_coupon')")
            conn.execute(f"CREATE TABLE {tbl('gh_meituan_coupon')} ({schema})")
            for i in range(1, 8):
                conn.execute(
                    f"INSERT INTO {tbl('gh_meituan_coupon')} VALUES (?, ?, 1, 1, ?, '公众号专享神券推送早报精选', NULL, NULL)",
                    (i, 800 + i, now_ts + 90 + i),
                )

    def test_blacklist_file_exists_and_loads_cleanly(self):
        self.assertTrue(BLACKLIST_CONFIG_PATH.is_file())
        cfg = load_wordcloud_filter_config()
        for expected in ("美团", "红包", "紅包", "优惠券"):
            self.assertIn(expected.lower(), cfg["ad_blacklist_words"])

    def test_default_real_chat_excludes_biz_bots_ads_shells_and_keeps_real_words(self):
        parser = WeChatParser(self.dec_dir, self.my_wxid, read_only=True)
        engine = AnalyticsEngine(self.dec_dir, parser)

        ov_real = engine.get_global_overview(include_marketing=False)
        self.assertEqual(ov_real["word_cloud_mode"], "real_chat")
        self.assertIn("仅统计真人群聊与真人私聊", ov_real["word_cloud_scope_note"])

        words_real = {item["word"]: item["count"] for item in ov_real["word_cloud"]}
        # 真人聊天高频词（私聊+工业机器人真客户+双向企微客户+真人群聊）正常保留
        self.assertTrue(
            any("架构评审" in w or "产品交付" in w for w in words_real),
            f"Expected real chat words in {words_real}",
        )
        self.assertTrue(any("伺服电机" in w for w in words_real))
        self.assertTrue(any("框架合同" in w or "年度框架" in w for w in words_real))
        self.assertTrue(any("知识库检" in w or "检索模块" in w for w in words_real))

        # 公众号、领券机器人、filehelper、weixin、广告词、小黄脸表情、引用壳、系统提示、@提及人名 全部被干净排除
        forbidden = [
            "陈楠", "苏晴", "美团", "红包", "紅包", "大紅包", "优惠券", "淘宝闪购", "霸王餐",
            "满减", "提现", "打招呼", "开始聊天", "撤回了", "捂脸", "庆祝",
            "文件传输", "备忘密码", "安全提醒", "专享神券", "早报精选", "旧报价单",
            "zzuehxzan", "utr",
        ]
        for bad in forbidden:
            for w in words_real:
                self.assertNotIn(bad.lower(), w.lower(), f"Noise word '{w}' leaked into real word cloud")

        # 私聊互动排行榜默认也不混入单向领券机器人、filehelper、weixin、公众号
        top_priv_users = {c["username"] for c in ov_real["top_contacts"]}
        self.assertIn("wxid_fr1", top_priv_users)
        self.assertIn("wxid_ind1", top_priv_users)
        self.assertIn("25984980002@openim", top_priv_users)
        self.assertNotIn("25984980001@openim", top_priv_users)
        self.assertNotIn("filehelper", top_priv_users)
        self.assertNotIn("weixin", top_priv_users)
        self.assertNotIn("gh_meituan_coupon", top_priv_users)

        # 切换到 include_marketing=True（包含公众号/营销）时，公众号与营销词可按需放出
        ov_mkt = engine.get_global_overview(include_marketing=True)
        self.assertEqual(ov_mkt["word_cloud_mode"], "include_marketing")
        words_mkt = {item["word"] for item in ov_mkt["word_cloud"]}
        self.assertTrue(
            any(("早报精选" in w or "淘宝闪购" in w or "优惠券" in w) for w in words_mkt),
            f"Expected marketing/public-account words when include_marketing=True, got {words_mkt}",
        )
        # 即便开启包含营销，撤回与打招呼等系统壳依然不会混入
        self.assertFalse(any("打招呼" in w or "撤回了" in w for w in words_mkt))

    def test_quote_shell_and_single_message_filter_unit_cases(self):
        # 纯文本引用壳只保留分割线后的新回复
        quoted = "「陈楠：美团红包优惠券旧内容」\n- - - - - - - - - - - - - - -\n明天讨论技术方案"
        cleaned = clean_message_for_wordcloud(quoted, ltype=1, include_marketing=False)
        self.assertEqual(cleaned, "明天讨论技术方案")

        # 外链与小程序卡片整条拦截
        self.assertEqual(
            clean_message_for_wordcloud("来看看 https://mp.weixin.qq.com/s/abcdef 干货", ltype=1, include_marketing=False),
            "",
        )
        self.assertEqual(
            clean_message_for_wordcloud("#小程序://美团丨外卖/1/abc 先领券再下单", ltype=1, include_marketing=False),
            "",
        )

    def test_web_api_and_mcp_support_include_marketing_toggle(self):
        old_dec = web_server.DEC_DIR
        old_exp = web_server.EXPORTS_DIR
        old_cfg = web_server.CONFIG_PATH
        old_api = web_server.API_INSTANCE

        cfg_file = self.root / "config.json"
        cfg_file.write_text(json.dumps({"myWxid": self.my_wxid, "dbPath": str(self.root)}), encoding="utf-8")

        web_server.DEC_DIR = self.dec_dir
        web_server.EXPORTS_DIR = self.exp_dir
        web_server.CONFIG_PATH = cfg_file
        web_server.API_INSTANCE = web_server.WeChatAPIServer(state_db_path=self.root / "state.sqlite")

        httpd = web_server.ThreadingHTTPServer(("127.0.0.1", 0), web_server.WeChatRequestHandler)
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        port = httpd.server_port

        def get_json(path: str):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", path)
            resp = conn.getresponse()
            body = json.loads(resp.read().decode("utf-8"))
            conn.close()
            return resp.status, body

        try:
            st, ov0 = get_json("/api/analytics/overview")
            self.assertEqual(st, 200)
            self.assertEqual(ov0["word_cloud_mode"], "real_chat")
            self.assertTrue(ov0["word_cloud_scope_note"])

            st, ov1 = get_json("/api/analytics/overview?include_marketing=1")
            self.assertEqual(st, 200)
            self.assertEqual(ov1["word_cloud_mode"], "include_marketing")

            st, grp0 = get_json("/api/analytics/group?talker=room_02%40chatroom")
            self.assertEqual(st, 200)
            self.assertEqual(grp0["word_cloud"], [])

            st, grp1 = get_json("/api/analytics/group?talker=room_02%40chatroom&include_marketing=1")
            self.assertEqual(st, 200)
            self.assertTrue(len(grp1["word_cloud"]) > 0)

            # Management MCP tool check
            mcp = WeChatMCPServer(read_only=False, decrypted_dir=self.dec_dir, config_path=cfg_file)
            mcp_real = mcp.handle_tool_call("wechat_get_word_cloud", {"include_marketing": False})
            self.assertEqual(mcp_real["status"], "ok")
            self.assertEqual(mcp_real["word_cloud_mode"], "real_chat")
        finally:
            httpd.shutdown()
            t.join(timeout=3)
            httpd.server_close()
            web_server.DEC_DIR = old_dec
            web_server.EXPORTS_DIR = old_exp
            web_server.CONFIG_PATH = old_cfg
            web_server.API_INSTANCE = old_api


if __name__ == "__main__":
    unittest.main()
