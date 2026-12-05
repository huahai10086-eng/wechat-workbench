#!/usr/bin/env python3
"""
微信聊天记录多格式导出引擎
支持导出为 Markdown、漂亮的可视化 HTML、JSON、TXT、Excel (.xlsx) 及 CSV。
"""

import csv
import html
import json
import os
import re
import zipfile
from pathlib import Path
from typing import List, Dict, Any
from xml.sax.saxutils import escape as xml_escape


class WeChatExporter:
    """微信聊天记录导出器"""

    @staticmethod
    def export_markdown(session_title: str, messages: List[Dict[str, Any]], output_path: Path) -> Path:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        last_time = messages[-1].get("create_time", "无") if messages else "无"
        lines = [
            f"# 微信聊天记录归档：{session_title}",
            "",
            f"- **会话对象**：{session_title}",
            f"- **消息总量**：{len(messages)} 条",
            f"- **导出时间**：{last_time}",
            "",
            "---",
            "",
        ]

        current_date = ""
        for m in messages:
            msg_dt = m.get("create_time", "")
            date_part = msg_dt.split(" ")[0] if " " in msg_dt else ""
            time_part = msg_dt.split(" ")[1] if " " in msg_dt else msg_dt

            if date_part and date_part != current_date:
                current_date = date_part
                lines.append(f"## 📅 {current_date}\n")

            sender = m.get("sender_name") or "未知发送人"
            tag = "（我）" if m.get("is_self") else ""
            content = m.get("content", "").replace("\n", "\n> ")
            lines.append(f"**[{time_part}] {sender}{tag}**：\n> {content}\n")

        with open(output_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        return output_path

    @staticmethod
    def export_json(session_title: str, messages: List[Dict[str, Any]], output_path: Path) -> Path:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "session_title": session_title,
            "total_messages": len(messages),
            "messages": messages,
        }
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return output_path

    @staticmethod
    def export_csv(messages: List[Dict[str, Any]], output_path: Path) -> Path:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        fields = ["create_time", "sender_name", "is_self", "type_name", "content", "local_id", "server_id"]

        def spreadsheet_safe(value: Any) -> str:
            text = "" if value is None else str(value)
            # Prevent Excel/Numbers from treating a chat message as a formula.
            if text.lstrip().startswith(("=", "+", "-", "@")):
                return "'" + text
            return text

        with open(output_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            for message in messages:
                writer.writerow({field: spreadsheet_safe(message.get(field, "")) for field in fields})
        return output_path

    @staticmethod
    def export_txt(session_title: str, messages: List[Dict[str, Any]], output_path: Path) -> Path:
        """导出为通用纯文本 TXT 格式"""
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            f"=== 微信聊天记录：{session_title} ===",
            f"消息总数：{len(messages)} 条",
            "=" * 48,
            "",
        ]
        current_date = ""
        for m in messages:
            msg_dt = str(m.get("create_time", "") or "")
            date_part = msg_dt.split(" ")[0] if " " in msg_dt else ""
            if date_part and date_part != current_date:
                current_date = date_part
                lines.append(f"--- {current_date} ---")
            sender = m.get("sender_name") or ("我" if m.get("is_self") else "对方")
            content = str(m.get("content", "") or "")
            if m.get("is_recalled") and m.get("recalled_original"):
                content = f"{content} [防撤回还原: {m['recalled_original']}]"
            lines.append(f"[{msg_dt}] {sender}: {content}")
        with open(output_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        return output_path

    @staticmethod
    def export_xlsx(session_title: str, messages: List[Dict[str, Any]], output_path: Path) -> Path:
        """零外部依赖生成标准 Office Open XML (.xlsx) 电子表格（带公式注入防护）"""
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        illegal_xml_re = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

        def safe_cell_text(value: Any) -> str:
            text = "" if value is None else str(value)
            text = illegal_xml_re.sub("", text)
            if text.lstrip().startswith(("=", "+", "-", "@")):
                text = "'" + text
            return xml_escape(text)

        headers = ["时间", "发送人", "是否本人", "消息类型", "消息内容", "本地ID", "服务端ID"]
        col_letters = ["A", "B", "C", "D", "E", "F", "G"]

        rows_xml = []
        # Header row
        header_cells = [
            f'<c r="{col_letters[idx]}1" s="1" t="inlineStr"><is><t xml:space="preserve">{safe_cell_text(h)}</t></is></c>'
            for idx, h in enumerate(headers)
        ]
        rows_xml.append(f'<row r="1">{"".join(header_cells)}</row>')

        for r_idx, m in enumerate(messages, start=2):
            vals = [
                m.get("create_time", ""),
                m.get("sender_name", ""),
                "是" if m.get("is_self") else "否",
                m.get("type_name", ""),
                m.get("content", ""),
                m.get("local_id", ""),
                m.get("server_id", ""),
            ]
            cells = [
                f'<c r="{col_letters[c_idx]}{r_idx}" t="inlineStr"><is><t xml:space="preserve">{safe_cell_text(val)}</t></is></c>'
                for c_idx, val in enumerate(vals)
            ]
            rows_xml.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

        sheet_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<cols>'
            '<col min="1" max="1" width="22" customWidth="1"/>'
            '<col min="2" max="2" width="18" customWidth="1"/>'
            '<col min="3" max="4" width="12" customWidth="1"/>'
            '<col min="5" max="5" width="64" customWidth="1"/>'
            '<col min="6" max="7" width="20" customWidth="1"/>'
            '</cols>'
            f'<sheetData>{"".join(rows_xml)}</sheetData>'
            '</worksheet>'
        )

        safe_sheet_name = illegal_xml_re.sub("", str(session_title or "聊天记录"))
        safe_sheet_name = re.sub(r"[:\\/?*\[\]]", "_", safe_sheet_name)[:31] or "聊天记录"

        workbook_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets><sheet name="{xml_escape(safe_sheet_name)}" sheetId="1" r:id="rId1"/></sheets>'
            '</workbook>'
        )
        styles_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="2">'
            '<font><sz val="11"/><name val="PingFang SC"/></font>'
            '<font><b/><sz val="11"/><name val="PingFang SC"/></font>'
            '</fonts>'
            '<fills count="2">'
            '<fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill>'
            '</fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="2">'
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
            '</cellXfs>'
            '</styleSheet>'
        )
        content_types_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '</Types>'
        )
        root_rels_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>'
        )
        wb_rels_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            '</Relationships>'
        )

        with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", content_types_xml)
            zf.writestr("_rels/.rels", root_rels_xml)
            zf.writestr("xl/workbook.xml", workbook_xml)
            zf.writestr("xl/_rels/workbook.xml.rels", wb_rels_xml)
            zf.writestr("xl/styles.xml", styles_xml)
            zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
        return output_path

    @staticmethod
    def export_html(session_title: str, messages: List[Dict[str, Any]], output_path: Path) -> Path:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        items_html = []
        safe_title = html.escape(str(session_title))
        for m in messages:
            is_self = m.get("is_self", False)
            side = "right" if is_self else "left"
            sender = m.get("sender_name") or "对方"
            time_str = m.get("create_time", "")
            content = m.get("content", "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")

            bubble_class = "bubble-self" if is_self else "bubble-other"
            avatar_char = html.escape((sender[0] if sender else "?").upper())
            safe_sender = html.escape(str(sender))
            safe_time = html.escape(str(time_str))

            item = f"""
            <div class="message-row {side}">
                <div class="avatar">{avatar_char}</div>
                <div class="msg-content-wrapper">
                    <div class="sender-info">{safe_sender} <span class="time">{safe_time}</span></div>
                    <div class="bubble {bubble_class}">{content}</div>
                </div>
            </div>
            """
            items_html.append(item)

        chat_body = "\n".join(items_html)

        html_document = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>聊天记录：{safe_title}</title>
    <style>
        :root {{
            --bg-color: #ededed;
            --chat-bg: #f5f5f5;
            --bubble-self: #95ec69;
            --bubble-other: #ffffff;
            --text-color: #191919;
            --time-color: #888888;
        }}
        body {{
            font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Segoe UI", Roboto, sans-serif;
            background-color: var(--bg-color);
            margin: 0;
            padding: 20px 10px;
            display: flex;
            justify-content: center;
        }}
        .container {{
            width: 100%;
            max-width: 800px;
            background: var(--chat-bg);
            border-radius: 12px;
            box-shadow: 0 4px 20px rgba(0,0,0,0.08);
            overflow: hidden;
            display: flex;
            flex-direction: column;
            min-height: 80vh;
        }}
        .header {{
            background: #ededed;
            padding: 16px 24px;
            border-bottom: 1px solid #dcdcdc;
            font-weight: 600;
            font-size: 18px;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }}
        .header .meta {{
            font-size: 13px;
            font-weight: normal;
            color: var(--time-color);
        }}
        .chat-flow {{
            padding: 24px 20px;
            flex: 1;
            display: flex;
            flex-direction: column;
            gap: 16px;
        }}
        .message-row {{
            display: flex;
            gap: 10px;
            max-width: 85%;
        }}
        .message-row.left {{
            align-self: flex-start;
        }}
        .message-row.right {{
            align-self: flex-end;
            flex-direction: row-reverse;
        }}
        .avatar {{
            width: 40px;
            height: 40px;
            border-radius: 6px;
            background: #cbd5e1;
            color: #334155;
            display: flex;
            align-items: center;
            justify-content: center;
            font-weight: bold;
            font-size: 16px;
            flex-shrink: 0;
        }}
        .message-row.right .avatar {{
            background: #2563eb;
            color: white;
        }}
        .msg-content-wrapper {{
            display: flex;
            flex-direction: column;
        }}
        .message-row.left .msg-content-wrapper {{
            align-items: flex-start;
        }}
        .message-row.right .msg-content-wrapper {{
            align-items: flex-end;
        }}
        .sender-info {{
            font-size: 12px;
            color: var(--time-color);
            margin-bottom: 4px;
        }}
        .sender-info .time {{
            margin-left: 6px;
        }}
        .bubble {{
            padding: 10px 14px;
            border-radius: 8px;
            font-size: 15px;
            line-height: 1.5;
            word-break: break-word;
            box-shadow: 0 1px 2px rgba(0,0,0,0.05);
            max-width: 100%;
        }}
        .bubble-self {{
            background-color: var(--bubble-self);
            color: var(--text-color);
            border-top-right-radius: 2px;
        }}
        .bubble-other {{
            background-color: var(--bubble-other);
            color: var(--text-color);
            border-top-left-radius: 2px;
        }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <div>{safe_title}</div>
            <div class="meta">共 {len(messages)} 条记录</div>
        </div>
        <div class="chat-flow">
            {chat_body}
        </div>
    </div>
</body>
</html>
"""
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(html_document)
        return output_path
