#!/usr/bin/env python3
"""
客户画像与沟通脉络库引擎 (CRMProfiler)
从微信本地数据库中聚合联系人画像、历史会话频次、商务里程碑与打款承诺。
"""

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Any, Optional

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from parser import WeChatParser
from modules.media_decoder import MediaDecoder


class CRMProfiler:
    """客户全景画像与商务沟通脉络分析器"""

    def __init__(
        self,
        decrypted_dir: Path = Path("decrypted"),
        exports_dir: Path = Path("exports"),
        parser: Optional[WeChatParser] = None,
    ):
        self.decrypted_dir = Path(decrypted_dir)
        self.exports_dir = Path(exports_dir)
        self.crm_dir = self.exports_dir / "crm"
        self.crm_dir.mkdir(parents=True, exist_ok=True)

        # 允许复用工作台已加载好的只读解析器，避免每次同步都重复加载一遍联系人/群元数据
        self.parser = parser if parser is not None else WeChatParser(self.decrypted_dir)
        self.media_decoder = MediaDecoder(self.decrypted_dir, self.exports_dir)

    def analyze_contact(self, contact_query: str) -> Optional[Dict[str, Any]]:
        target_username = None
        target_name = None

        for u, info in self.parser._contacts.items():
            name = self.parser.get_contact_display_name(u)
            if contact_query.lower() in name.lower() or contact_query.lower() in u.lower():
                target_username = u
                target_name = name
                break

        if not target_username:
            return None

        msgs = self.parser.get_messages(target_username)
        if not msgs:
            return None

        total_msgs = len(msgs)
        sent_by_me = sum(1 for m in msgs if (m.get("is_self") or m.get("is_sender") == 1))
        received = total_msgs - sent_by_me
        first_time = msgs[0].get("create_time", "")
        last_time = msgs[-1].get("create_time", "")

        # 语音转写
        for m in msgs:
            if m.get("type") == 34:
                svr_id = int(m.get("server_id") or m.get("svr_id") or 0)
                if svr_id:
                    v_res = self.media_decoder.decode_voice(svr_id, auto_transcribe=True)
                    if v_res and v_res.get("transcription"):
                        t_text = v_res['transcription']
                        m["content"] = "[语音转写] " + t_text

        contracts = []
        financials = []
        commitments = []
        meetings = []

        # 商业财务与价格报价模式匹配
        fin_keywords = ["打款", "支付", "转账", "总价", "首期", "阶段款", "退款", "定金", "押金", "报价", "价格", "费用", "收费", "预算", "发票", "税点", "工位", "入驻", "月租", "房租", "租金", "水电", "物业", "万", "元", "块"]
        fin_patterns = [
            re.compile(r'\d+(?:\.\d+)?\s*(?:元|块|万|k|K|/月|一个月|个月)'),
            re.compile(r'(?:价格|费用|收费|报价|预算|工位|月租|租金|押金|定金)[：:\s]*\d+'),
            re.compile(r'\d+\s*一个?月'),
        ]

        # 履约约定与行动承诺模式匹配
        commit_keywords = [
            "安排", "介绍", "发你", "发给", "发下", "稍后", "晚点", "马上", "尽快", "核实",
            "确认", "对接", "联系", "下周", "明天", "今天", "后天", "这周", "周一", "周二",
            "周三", "周四", "周五", "周六", "周日", "周末", "最迟", "落实", "推进", "跟进",
            "反馈", "处理", "约定", "答应", "承诺", "来看看", "来看下", "去看", "拜访", "碰一下", "聊一下"
        ]

        # 合同与协议
        contract_keywords = [".docx", ".pdf", ".xlsx", "合同", "协议", "盖章", "签字", "签署", "签约"]

        # 会议与面谈
        meeting_keywords = ["语音通话", "视频通话", "腾讯会议", "meeting.tencent.com", "zoom", "细聊", "面谈", "碰头", "线下", "到场", "到达"]

        for m in msgs:
            content = m.get("content", "")
            time_str = m.get("create_time", "")
            is_self = bool(m.get("is_self") or m.get("is_sender") == 1)
            sender_tag = "我" if is_self else target_name

            if any(k in content for k in contract_keywords):
                contracts.append({
                    "time": time_str,
                    "sender": sender_tag,
                    "snippet": content.strip()[:150]
                })

            if any(k in content for k in ["打款", "支付", "转账", "总价", "首期", "阶段款", "退款", "定金", "押金", "报价", "价格", "费用", "收费", "预算", "发票", "税点", "月租", "房租", "租金"]) or any(p.search(content) for p in fin_patterns):
                financials.append({
                    "time": time_str,
                    "sender": sender_tag,
                    "text": content.strip()
                })

            if any(k in content for k in commit_keywords):
                commitments.append({
                    "time": time_str,
                    "sender": sender_tag,
                    "text": content.strip()
                })

            if any(k in content for k in meeting_keywords):
                meetings.append({
                    "time": time_str,
                    "sender": sender_tag,
                    "detail": content.strip()
                })

        dossier = {
            "contact_name": target_name,
            "username": target_username,
            "stats": {
                "total_messages": total_msgs,
                "sent_by_me": sent_by_me,
                "received_from_client": received,
                "first_interaction": first_time,
                "last_interaction": last_time,
                "start_time": first_time,
                "last_time": last_time,
            },
            "contracts": contracts,
            "financials": financials,
            "commitments": commitments,
            "meetings": meetings,
            "raw_messages_count": len(msgs)
        }

        self.export_dossier_markdown(dossier)
        return dossier

    def export_dossier_markdown(self, dossier: Dict[str, Any]) -> Path:
        name = dossier["contact_name"]
        stats = dossier["stats"]
        u_name = dossier["username"]
        stat_total = stats["total_messages"]
        stat_sent = stats["sent_by_me"]
        stat_recv = stats["received_from_client"]
        stat_first = stats["first_interaction"]
        stat_last = stats["last_interaction"]
        ratio = round(stat_sent / max(1, stat_recv), 2)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        out_path = self.crm_dir / f"{name}-客户档案.md"

        lines = [
            f"# 客户深度商业档案：{name}",
            "",
            f"> 微信识别号: `{u_name}` | 数据生成时间: {now_str}",
            "",
            "---",
            "",
            "## 一、 沟通概况与互动热度",
            f"- **交互总条数**：{stat_total} 条",
            f"- **我方发送 / 对方回复**：{stat_sent} 条 / {stat_recv} 条 (互动比率: {ratio})",
            f"- **初次建联时间**：{stat_first}",
            f"- **最近沟通时间**：{stat_last}",
            "",
            "---",
            "",
            "## 二、 关键商务承诺与打款约定（重点关注）",
        ]

        if dossier["commitments"]:
            for c in dossier["commitments"]:
                lines.append(f"- **[{c['time']}] {c['sender']}**：")
                lines.append(f"  > {c['text']}")
        else:
            lines.append("*(暂无明确承诺条款)*")

        lines.extend([
            "",
            "---",
            "",
            "## 三、 合同与财务条款脉络",
        ])
        if dossier["financials"]:
            for f in dossier["financials"]:
                lines.append(f"- **[{f['time']}] {f['sender']}**：")
                lines.append(f"  > {f['text']}")
        else:
            lines.append("*(暂无财务条款记录)*")

        lines.extend([
            "",
            "---",
            "",
            "## 四、 历次重要会议与现场交付节点",
        ])
        if dossier["meetings"]:
            for m in dossier["meetings"]:
                lines.append(f"- **[{m['time']}] {m['sender']}**：{m['detail']}")
        else:
            lines.append("*(暂无会议记录)*")

        lines.extend([
            "",
            "---",
            "",
            "## 五、 合同文件版本更迭",
        ])
        if dossier["contracts"]:
            for c in dossier["contracts"]:
                lines.append(f"- **[{c['time']}] {c['sender']}**：{c['snippet']}")
        else:
            lines.append("*(未发送或接收合同文件)*")

        content = chr(10).join(lines)
        content = chr(10).join(lines)
        with open(out_path, "w", encoding="utf-8") as f_out:
            f_out.write(content)
        return out_path


if __name__ == "__main__":
    profiler = CRMProfiler()
    target_contact = sys.argv[1] if len(sys.argv) > 1 else "示例联系人"
    res = profiler.analyze_contact(target_contact)
    if res:
        print("Analyzed Contact:", res['contact_name'])
        print("Commitments found:", len(res["commitments"]))
        print("Dossier exported to:", f"exports/crm/{res['contact_name']}-客户档案.md")
    else:
        print("Contact not found")
