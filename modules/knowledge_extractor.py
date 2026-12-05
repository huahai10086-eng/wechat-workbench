#!/usr/bin/env python3
"""
微信收藏夹与公众号知识提纯引擎 (KnowledgeExtractor)
负责解密并解析 favorite.db (我的收藏) 与 biz_message_0.db (公众号推文)，将高价值内容归档至长期知识库。
"""

import json
import sqlite3
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Any, Optional

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from parser import decompress_wechat_payload


class KnowledgeExtractor:
    """微信收藏与公众号离线知识沉淀提取器"""

    FAV_TYPES = {
        1: "文本便签",
        2: "图片资产",
        3: "语音片段",
        4: "视频文件",
        5: "网页/文章",
        6: "位置标记",
        7: "音乐",
        8: "文件附件",
        14: "聊天记录摘录",
        16: "结构化笔记",
        18: "小程序卡片",
    }

    def __init__(self, decrypted_dir: Path = Path("decrypted"), exports_dir: Path = Path("exports")):
        self.decrypted_dir = Path(decrypted_dir)
        self.exports_dir = Path(exports_dir)
        self.knowledge_dir = self.exports_dir / "knowledge"
        self.knowledge_dir.mkdir(parents=True, exist_ok=True)

    def extract_favorites(self) -> List[Dict[str, Any]]:
        fav_db = self.decrypted_dir / "favorite.db"
        if not fav_db.exists():
            return []

        conn = sqlite3.connect(str(fav_db))
        cursor = conn.cursor()
        query = "SELECT local_id, type, update_time, content, fromusr FROM fav_db_item ORDER BY update_time DESC"
        rows = cursor.execute(query).fetchall()
        conn.close()

        items = []
        for lid, ftype, ts, xml_str, from_usr in rows:
            dt_str = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S") if ts else ""
            type_name = self.FAV_TYPES.get(ftype, f"类型_{ftype}")

            title = ""
            desc = ""
            source = ""
            url = ""

            if xml_str:
                try:
                    root = ET.fromstring(xml_str)
                    title = root.findtext("title", "").strip()
                    desc = root.findtext("desc", "").strip()
                    src_elem = root.find("source")
                    if src_elem is not None:
                        source = src_elem.findtext("sourcename", "").strip() or src_elem.findtext("fromusr", "").strip()

                    # 检查 datalist
                    dlist = root.find("datalist")
                    if dlist is not None:
                        for ditem in dlist.findall("dataitem"):
                            if not title:
                                title = ditem.findtext("datatitle", "").strip()
                            if not desc:
                                desc = ditem.findtext("datadesc", "").strip()
                            if not url:
                                url = ditem.findtext("link", "").strip() or ditem.findtext("weburl", "").strip()
                except Exception:
                    desc = xml_str[:150]

            items.append({
                "id": lid,
                "type": ftype,
                "type_name": type_name,
                "time": dt_str,
                "title": title or "(无标题)",
                "desc": desc,
                "source": source or from_usr,
                "url": url,
            })

        self.export_favorites_markdown(items)
        return items

    def export_favorites_markdown(self, items: List[Dict[str, Any]]) -> Path:
        out_path = self.knowledge_dir / "微信收藏夹归档.md"
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        lines = [
            "# 微信收藏夹离线归档知识库",
            "",
            f"> 收藏条目总数: {len(items)} 条 | 提取时间: {now_str}",
            "",
            "---",
            "",
        ]

        # 按分类归纳
        by_type = {}
        for it in items:
            t = it["type_name"]
            by_type.setdefault(t, []).append(it)

        for t_name, t_items in by_type.items():
            lines.append(f"## 📂 {t_name} ({len(t_items)} 条)")
            lines.append("")
            for it in t_items:
                t_str, tit, desc_str = it["time"], it["title"], it["desc"]
                src_str = it["source"]
                url_str = it["url"]

                lines.append(f"### 📌 {tit}")
                lines.append(f"- **时间**：{t_str} | **来源**：{src_str}")
                if url_str:
                    lines.append(f"- **原链接**：[{url_str}]({url_str})")
                if desc_str and desc_str != tit:
                    lines.append(f"- **摘要/内容**：")
                    lines.append(f"  > {desc_str[:300]}")
                lines.append("")
            lines.append("---")
            lines.append("")

        content = chr(10).join(lines)
        with open(out_path, "w", encoding="utf-8") as f_out:
            f_out.write(content)
        return out_path


if __name__ == "__main__":
    extractor = KnowledgeExtractor()
    items = extractor.extract_favorites()
    print(f"Extracted {len(items)} favorite items to exports/knowledge/微信收藏夹归档.md")
