#!/usr/bin/env python3
"""
群情报与商业线索提炼引擎 (GroupIntel)
自动监听并扫描微信群聊增量消息，过滤闲聊噪音，提炼高价值商机、技术动态、用户痛点与待办。
"""

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Any, Optional

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from parser import WeChatParser


class GroupIntel:
    """群聊商业与技术情报提炼分析器"""

    # 过滤闲聊与水群关键词
    NOISE_PATTERNS = [
        r"^[哈呵嘻嘿]{2,}$",
        r"^\[.*表情.*\]$",
        r"^\+1+$",
        r"^(好的|收到|ok|OK|好的收到|谢谢|感谢|点赞)$",
        r"^\[动画表情\]$",
        r"^\[微信红包\]",
    ]

    def __init__(
        self,
        decrypted_dir: Path = Path("decrypted"),
        exports_dir: Path = Path("exports"),
        parser: Optional[WeChatParser] = None,
    ):
        self.decrypted_dir = Path(decrypted_dir)
        self.exports_dir = Path(exports_dir)
        self.intel_dir = self.exports_dir / "intel"
        self.intel_dir.mkdir(parents=True, exist_ok=True)
        # 允许复用工作台已加载好的只读解析器，避免每次同步都重复加载一遍联系人/群元数据
        self.parser = parser if parser is not None else WeChatParser(self.decrypted_dir)

    def is_noise(self, text: str) -> bool:
        t = text.strip()
        if not t or len(t) <= 1:
            return True
        for p in self.NOISE_PATTERNS:
            if re.match(p, t):
                return True
        return False

    def analyze_group(self, group_query: str, limit: int = 500) -> Optional[Dict[str, Any]]:
        target_username = None
        target_name = None

        for u, info in self.parser._contacts.items():
            name = self.parser.get_contact_display_name(u)
            if group_query.lower() in name.lower() or group_query.lower() in u.lower():
                target_username = u
                target_name = name
                break

        if not target_username:
            return None

        msgs = self.parser.get_messages(target_username, limit=limit)
        if not msgs:
            return None

        # 过滤噪音
        valid_msgs = [m for m in msgs if not self.is_noise(m.get("content", ""))]

        # 5 类情报桶
        opportunities = []  # 商机、找人、需求、合作
        tech_trends = []    # 工具、AI、产品、模型、技术打法
        issues_bugs = []    # 踩坑、问题、报错、异常
        shared_assets = []  # 链接、长文、干货分享
        action_items = []   # @所有人、作业、待办、排期

        kw_opp = ["找人", "需求", "合作", "收费", "报价", "有做", "求推荐", "有没有", "买", "卖", "招募", "代做"]
        kw_tech = ["模型", "AI", "Token", "Prompt", "生成", "API", "效果", "工具", "算法", "Cursor", "Claude", "GPT", "DeepSeek", "开源"]
        kw_issues = ["报错", "失败", "问题", "坑", "BUG", "bug", "打不开", "无法", "异常", "为什么不行"]
        kw_action = ["@所有人", "提醒", "作业", "截止", "请大家", "通知", "注意", "待办"]

        for m in valid_msgs:
            c = m.get("content", "")
            time_str = m.get("create_time", "")
            sender = m.get("sender_name", "未知")

            # 资产卡片
            if "mp.weixin.qq.com" in c or "http" in c or "[链接]" in c or "[文件]" in c:
                shared_assets.append({"time": time_str, "sender": sender, "text": c})

            # 商机
            if any(k in c for k in kw_opp):
                opportunities.append({"time": time_str, "sender": sender, "text": c})

            # 技术趋势
            if any(k in c for k in kw_tech):
                tech_trends.append({"time": time_str, "sender": sender, "text": c})

            # 踩坑问题
            if any(k in c for k in kw_issues):
                issues_bugs.append({"time": time_str, "sender": sender, "text": c})

            # 待办行动
            if any(k in c for k in kw_action):
                action_items.append({"time": time_str, "sender": sender, "text": c})

        report = {
            "group_name": target_name,
            "group_id": target_username,
            "total_raw": len(msgs),
            "effective_count": len(valid_msgs),
            "noise_filtered": len(msgs) - len(valid_msgs),
            "opportunities": opportunities,
            "tech_trends": tech_trends,
            "issues_bugs": issues_bugs,
            "shared_assets": shared_assets,
            "action_items": action_items,
        }

        self.export_report_markdown(report)
        return report

    def export_report_markdown(self, report: Dict[str, Any]) -> Path:
        name = report.get('group_name', '未命名群')
        now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        safe_name = ''.join(c if c.isalnum() or c in ('-', '_') else '_' for c in name)
        out_path = self.intel_dir / f'{safe_name}-群情报简报.md'

        gid = report.get('group_id', '')
        tot_raw = report.get('total_raw', 0)
        eff_cnt = report.get('effective_count', 0)
        noi_cnt = report.get('noise_filtered', 0)
        noise_pct = round(noi_cnt / max(1, tot_raw) * 100, 1)

        lines = [
            f'# 群情报与商机提炼报告：{name}',
            '',
            f'> 监控群 ID:  | 生成时间: {now_str}',
            '',
            '---',
            '',
            '## 📊 本期扫描概况',
            f'- **原始消息总量**：{tot_raw} 条',
            f'- **有效情报消息**：{eff_cnt} 条',
            f'- **降噪过滤消息**：{noi_cnt} 条 (降噪比: {noise_pct}%)',
            '',
            '---',
            '',
            '## 💡 1. 商机线索与需求痛点',
        ]
        if report.get('opportunities'):
            for item in report['opportunities'][:15]:
                t, s, txt = item['time'], item['sender'], item['text']
                lines.append(f'- **[{t}] {s}**：{txt}')
        else:
            lines.append('*(本期暂无明显商机/交易意向)*')

        lines.extend([
            '',
            '---',
            '',
            '## 🚀 2. 行业前沿、AI与技术探讨',
        ])
        if report.get('tech_trends'):
            for item in report['tech_trends'][:15]:
                t, s, txt = item['time'], item['sender'], item['text']
                lines.append(f'- **[{t}] {s}**：{txt}')
        else:
            lines.append('*(本期暂无深度技术动态)*')

        lines.extend([
            '',
            '---',
            '',
            '## ⚠️ 3. 踩坑问题与故障答疑',
        ])
        if report.get('issues_bugs'):
            for item in report['issues_bugs'][:15]:
                t, s, txt = item['time'], item['sender'], item['text']
                lines.append(f'- **[{t}] {s}**：{txt}')
        else:
            lines.append('*(本期暂无集中报错/踩坑反馈)*')

        lines.extend([
            '',
            '---',
            '',
            '## 🔗 4. 精华资源与链接资产',
        ])
        if report.get('shared_assets'):
            for item in report['shared_assets'][:10]:
                t, s, txt = item['time'], item['sender'], item['text']
                lines.append(f'- **[{t}] {s}**：{txt}')
        else:
            lines.append('*(本期未分享外部链接/文件)*')

        lines.extend([
            '',
            '---',
            '',
            '## 📌 5. 公告通知与待办行动',
        ])
        if report.get('action_items'):
            for item in report['action_items'][:10]:
                t, s, txt = item['time'], item['sender'], item['text']
                lines.append(f'- **[{t}] {s}**：{txt}')
        else:
            lines.append('*(无紧急待办事项)*')

        content = chr(10).join(lines)
        with open(out_path, 'w', encoding='utf-8') as f_out:
            f_out.write(content)
        return out_path


if __name__ == "__main__":
    intel = GroupIntel()
    target_group = sys.argv[1] if len(sys.argv) > 1 else "示例交流群"
    res = intel.analyze_group(target_group)
    if res:
        print("Analyzed Group:", res["group_name"])
        print(f"Effective messages: {res['effective_count']} / {res['total_raw']}")
        print("Opportunities:", len(res["opportunities"]))
        print("Tech Trends:", len(res["tech_trends"]))
        print("Report exported to exports/intel/")
    else:
        print("Group not found")
