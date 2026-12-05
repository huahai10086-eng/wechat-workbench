#!/usr/bin/env python3
"""
虚构演示数据生成器 (demo_data)
在临时目录中构造纯虚构的微信可读 SQLite 数据库（会话、通讯录、单聊/群聊消息、朋友圈、收藏夹），
供 `python3 web/server.py --demo` 及自动化冒烟测试在零真实数据环境下体验完整界面功能。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path
from typing import Dict

try:
    import zstandard as _zstd
except ImportError:
    _zstd = None

try:
    from compression import zstd as _stdlib_zstd  # type: ignore[import-not-found]
except ImportError:
    _stdlib_zstd = None


def _compress_payload(text: str) -> bytes:
    raw = text.encode("utf-8")
    if _zstd is not None:
        return _zstd.ZstdCompressor().compress(raw)
    if _stdlib_zstd is not None:
        return _stdlib_zstd.compress(raw)
    return raw


def _msg_table(username: str) -> str:
    return "Msg_" + hashlib.md5(username.encode("utf-8")).hexdigest()


def build_demo_databases(decrypted_dir: Path, owner_wxid: str = "wxid_demo") -> None:
    """在 decrypted_dir 下生成一套纯虚构的可读 SQLite 演示库。"""
    decrypted_dir = Path(decrypted_dir)
    decrypted_dir.mkdir(parents=True, exist_ok=True)

    contacts = [
        (owner_wxid, "demo_me", "", "我", 1),
        ("wxid_lin", "lin_xiao", "林晓", "林晓", 1),
        ("wxid_zhou", "zhou_ming", "周明", "阿明", 1),
        ("wxid_chen", "chen_nan", "陈楠", "楠哥", 1),
        ("room_101@chatroom", "", "", "周末观星交流群", 2),
        ("gh_sci_daily", "sci_daily", "", "每日天文科普", 1),
    ]

    with sqlite3.connect(decrypted_dir / "contact.db") as conn:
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
            CREATE TABLE biz_info (username TEXT, type INTEGER, brand_icon_url TEXT);
            CREATE TABLE chatroom_member (room_id INTEGER, member_id INTEGER);
            CREATE TABLE chat_room (id INTEGER PRIMARY KEY, username TEXT, owner TEXT, ext_buffer BLOB);
            """
        )
        for u, *_ in contacts:
            conn.execute("INSERT INTO name2id (username) VALUES (?)", (u,))
        conn.executemany(
            "INSERT INTO contact VALUES (?, ?, ?, ?, '', '', ?, 0, '本地演示样本账号')",
            contacts,
        )
        conn.execute("INSERT INTO biz_info VALUES ('gh_sci_daily', 0, '')")
        conn.executemany(
            "INSERT INTO chatroom_member VALUES (?, ?)",
            [(5, 1), (5, 2), (5, 3), (5, 4)],
        )
        conn.execute(
            "INSERT INTO chat_room (username, owner, ext_buffer) VALUES ('room_101@chatroom', 'wxid_lin', X'')"
        )

    base_ts = 1764810000  # 2025-12-04 附近固定时间戳，保证可复现
    with sqlite3.connect(decrypted_dir / "session.db") as conn:
        conn.execute(
            """
            CREATE TABLE SessionTable (
                username TEXT, unread_count INTEGER, summary TEXT,
                last_timestamp INTEGER, last_sender_display_name TEXT
            )
            """
        )
        conn.executemany(
            "INSERT INTO SessionTable VALUES (?, ?, ?, ?, ?)",
            [
                ("wxid_lin", 0, "周六带上双筒望远镜去山顶看流星雨", base_ts + 900, "林晓"),
                ("room_101@chatroom", 2, "陈楠: 营地集合时间定在周六傍晚五点", base_ts + 720, "陈楠"),
                ("wxid_zhou", 0, "观测记录表格已经核对完毕", base_ts + 500, "周明"),
                ("brandsessionholder", 1, "每日天文科普: 十二月星空观测指南", base_ts + 300, ""),
                ("gh_sci_daily", 1, "十二月星空观测指南", base_ts + 300, ""),
            ],
        )

    msg_schema = """
        local_id INTEGER PRIMARY KEY, server_id INTEGER, local_type INTEGER,
        real_sender_id INTEGER, create_time INTEGER,
        message_content BLOB, compress_content BLOB, packed_info_data BLOB
    """
    with sqlite3.connect(decrypted_dir / "message_0.db") as conn:
        conn.execute("CREATE TABLE Name2Id (user_name TEXT)")
        for rowid, (u, *_) in enumerate(contacts, start=1):
            conn.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (?, ?)", (rowid, u))

        t_lin = _msg_table("wxid_lin")
        conn.execute(f"CREATE TABLE {t_lin} ({msg_schema})")
        conn.executemany(
            f"INSERT INTO {t_lin} VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
            [
                (1, 5001, 1, 2, base_ts + 100, "周五前把山顶观测点路线图发你确认", None),
                (2, 5002, 1, 1, base_ts + 220, "收到，我已经备好三脚架和红光手电[微笑]", None),
                (3, 5003, 1, 2, base_ts + 900, None, _compress_payload("周六带上双筒望远镜去山顶看流星雨")),
            ],
        )

        t_zhou = _msg_table("wxid_zhou")
        conn.execute(f"CREATE TABLE {t_zhou} ({msg_schema})")
        conn.executemany(
            f"INSERT INTO {t_zhou} VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)",
            [
                (1, 6001, 1, 3, base_ts + 320, "上次拍的猎户座星云照片整理好了",),
                (2, 6002, 1, 1, base_ts + 500, "观测记录表格已经核对完毕",),
            ],
        )

        t_room = _msg_table("room_101@chatroom")
        conn.execute(f"CREATE TABLE {t_room} ({msg_schema})")
        conn.executemany(
            f"INSERT INTO {t_room} VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)",
            [
                (1, 7001, 1, 2, base_ts + 600, "wxid_lin:\n@我 大家记得多带一件防风外套"),
                (2, 7002, 1, 4, base_ts + 720, "wxid_chen:\n营地集合时间定在周六傍晚五点，预算AA每人120元"),
            ],
        )

    with sqlite3.connect(decrypted_dir / "sns.db") as conn:
        conn.execute("CREATE TABLE SnsTimeLine (tid TEXT, user_name TEXT, content TEXT)")
        conn.executemany(
            "INSERT INTO SnsTimeLine VALUES (?, ?, ?)",
            [
                (
                    "demo-post-1",
                    "wxid_lin",
                    f"<TimelineObject><id>demo-post-1</id><username>wxid_lin</username>"
                    f"<createTime>{base_ts + 800}</createTime>"
                    f"<contentDesc>今晚山顶晴空万里，木星伴月非常清晰。</contentDesc>"
                    f"<ContentObject><type>1</type><title></title><MediaList></MediaList></ContentObject>"
                    f"</TimelineObject>",
                ),
                (
                    "demo-post-2",
                    "wxid_zhou",
                    f"<TimelineObject><id>demo-post-2</id><username>wxid_zhou</username>"
                    f"<createTime>{base_ts + 400}</createTime>"
                    f"<contentDesc>整理完本年度的观星笔记与器材清单。</contentDesc>"
                    f"<ContentObject><type>1</type><title></title><MediaList></MediaList></ContentObject>"
                    f"</TimelineObject>",
                ),
            ],
        )

    with sqlite3.connect(decrypted_dir / "favorite.db") as conn:
        conn.execute(
            "CREATE TABLE fav_db_item (local_id INTEGER PRIMARY KEY, type INTEGER, update_time INTEGER, content TEXT, fromusr TEXT)"
        )
        conn.execute(
            "INSERT INTO fav_db_item VALUES (1, 1, ?, '<favitem><title>冬季观星装备核对清单</title><desc>双筒望远镜、赤道仪、备用电池、保暖水壶</desc></favitem>', 'wxid_lin')",
            (base_ts + 850,),
        )


def create_demo_workspace(root_dir: Path) -> Dict[str, Path]:
    """在指定临时根目录创建包含 config.json、decrypted/、exports/ 的完整演示工作区。"""
    root = Path(root_dir)
    dec_dir = root / "decrypted"
    exp_dir = root / "exports"
    exp_dir.mkdir(parents=True, exist_ok=True)
    build_demo_databases(dec_dir, owner_wxid="wxid_demo")

    cfg_path = root / "config.json"
    cfg_payload = {
        "schemaVersion": 2,
        "currentAccount": "wxid_demo",
        "myWxid": "wxid_demo",
        "accounts": {
            "wxid_demo": {
                "wxid": "wxid_demo",
                "label": "演示账号",
                "nickname": "观星爱好者（演示）",
                "decryptedDir": str(dec_dir),
                "exportsDir": str(exp_dir),
                "isLegacyRoot": True,
            }
        },
    }
    cfg_path.write_text(json.dumps(cfg_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(cfg_path, 0o600)
    return {
        "root": root,
        "config_path": cfg_path,
        "decrypted_dir": dec_dir,
        "exports_dir": exp_dir,
    }
