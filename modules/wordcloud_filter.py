#!/usr/bin/env python3
"""
微信词云与高频词统计降噪引擎 (WordCloudFilter)
提供：
1. 可热加载的独立黑名单配置（config/wordcloud_blacklist.json）
2. 公众号/订阅号/服务号、官方系统号、企微单向营销机器人的会话级识别
3. 系统提示（加好友/打招呼/入群/企微接替）、撤回通知、纯文本及 XML 引用壳剥离
4. 单条消息广告/外链/小程序卡片/口令特征整条拦截
5. 微信内置 [表情] 与群 @提及 清洗、分词与黑名单过滤
"""

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BLACKLIST_CONFIG_PATH = PROJECT_ROOT / "config" / "wordcloud_blacklist.json"

WORDCLOUD_SCOPE_NOTE_REAL = (
    "仅统计真人群聊与真人私聊的纯文本消息；已默认排除公众号/服务号、机器人/系统号、"
    "外链与小程序卡片、优惠券/红包等营销消息，以及系统提示、撤回与引用壳。"
)
WORDCLOUD_SCOPE_NOTE_ALL = (
    "当前包含公众号/服务号推送、营销会话及带链接文本（仍自动排除系统提示、撤回通知与引用壳）。"
)

# 正则预编译：高性能扫描几十万条记录
_URL_OR_MINIPROG_RE = re.compile(
    r"(?:https?://|mp://|#小程序://|weixin://)\S+",
    re.IGNORECASE,
)
_TAO_KOULING_RE = re.compile(
    r"(?:[￥$€£₴¢][0-9A-Za-z]{6,18}[￥$€£₴¢]|/[0-9A-Za-z]{8,16}/|🧧|\d+(?:\.\d+)?\s*亓|亓无门槛)",
)
# 独立英文 bot / robot 单词匹配（避免误伤 abbottsun 等正常英文名）
_BOT_WORD_RE = re.compile(r"(?:^|[_\-\s\d])(?:bot|robot)(?:$|[_\-\s\d])", re.IGNORECASE)
# 微信旧版/桌面端纯文本引用壳：「张三：原文」\n- - - - - - - - - - - - - - -\n真实回复
_PLAIN_QUOTE_SHELL_RE = re.compile(r"^[\s\S]*?\n(?:- ){5,}-*\r?\n")
# _visible_message_text 生成的引用后缀：「回复正文」 ↳ 引用 @某人：“被引用内容”
_PARSED_QUOTE_SUFFIX_RE = re.compile(r"\s*↳\s*引用\s*@[\s\S]*$")
# 群聊 @提及：@昵称 + 四分之一空格(\u2005)或普通空白
_AT_MENTION_RE = re.compile(r"[@＠][^\s@＠\u2005\n]{1,24}(?:[\u2005\s]+|$)")
# 半角方括号标签：[捂脸]、[图片] 等
_BRACKET_TAG_RE = re.compile(r"\[([^\[\]\n]{1,10})\]")
# 分词正则：2~4 字中文词或 3~16 位纯英文字母词
_TOKEN_EXTRACT_RE = re.compile(r"[\u4e00-\u9fa5]{2,4}|[a-zA-Z]{3,16}")
# 常见合法无元音技术缩写白名单（避免被随机短链码过滤器误伤）
_VALID_CONSONANT_TECH_WORDS = {
    "llm", "llms", "mcp", "sql", "crm", "pdf", "ppt", "pptx", "csv", "tsv",
    "png", "jpg", "svg", "gif", "sdk", "cli", "ssh", "ssl", "tls", "tcp",
    "udp", "dns", "cdn", "vpc", "vps", "gpu", "cpu", "npu", "ram", "ssd",
    "hdd", "usb", "ios", "osx", "wsl", "zsh", "vim", "git", "npm", "npx",
    "pnpm", "tsx", "jsx", "css", "scss", "xml", "yml", "jwt", "ocr", "tts",
    "asr", "rag", "agent", "kpis", "kpi", "roi", "gmv", "sku", "skus", "spu",
    "pop", "b2b", "b2c", "dtc", "erp", "wms", "oms", "tms", "pdd", "kfc", "wmf",
}
_VOWELS = set("aeiouy")

_CONFIG_CACHE: Optional[Tuple[int, Dict[str, Any]]] = None


def load_wordcloud_filter_config(config_path: Optional[Path] = None) -> Dict[str, Any]:
    """按文件 mtime_ns 热加载词云黑名单与规则配置。"""
    global _CONFIG_CACHE
    target = Path(config_path) if config_path else BLACKLIST_CONFIG_PATH
    mtime_ns = 0
    try:
        mtime_ns = target.stat().st_mtime_ns
    except OSError:
        pass

    if config_path is None and _CONFIG_CACHE is not None and _CONFIG_CACHE[0] == mtime_ns:
        return _CONFIG_CACHE[1]

    raw: Dict[str, Any] = {}
    if target.is_file():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except Exception:
            raw = {}

    stopwords = {str(w).strip().lower() for w in raw.get("stopwords", []) if str(w).strip()}
    emoji_words = {str(w).strip().lower() for w in raw.get("wechat_emoji_words", []) if str(w).strip()}
    ad_words = {str(w).strip().lower() for w in raw.get("ad_blacklist_words", []) if str(w).strip()}
    bot_users = {str(u).strip() for u in raw.get("bot_system_usernames", []) if str(u).strip()}

    parsed = {
        "path": str(target),
        "stopwords": stopwords,
        "emoji_words": emoji_words,
        "ad_blacklist_words": ad_words,
        "bot_system_usernames": bot_users,
        "bot_name_keywords": [str(x).strip() for x in raw.get("bot_name_keywords", []) if str(x).strip()],
        "openim_marketing_name_keywords": [
            str(x).strip() for x in raw.get("openim_marketing_name_keywords", []) if str(x).strip()
        ],
        "marketing_group_keywords": [
            str(x).strip() for x in raw.get("marketing_group_keywords", []) if str(x).strip()
        ],
        "ad_strong_patterns": [
            str(x).strip().lower() for x in raw.get("ad_strong_patterns", []) if str(x).strip()
        ],
        "ad_weak_keywords": [
            str(x).strip().lower() for x in raw.get("ad_weak_keywords", []) if str(x).strip()
        ],
        "system_notice_patterns": [
            str(x).strip() for x in raw.get("system_notice_patterns", []) if str(x).strip()
        ],
    }
    if config_path is None:
        _CONFIG_CACHE = (mtime_ns, parsed)
    return parsed


def is_official_or_biz_account(username: str, parser: Any) -> bool:
    """判断是否为公众号、订阅号、服务号或微信官方认证号。"""
    if not username or username.endswith("@chatroom"):
        return False
    if username.startswith("gh_"):
        return True
    if parser is not None:
        if username in getattr(parser, "_self_wxids", set()):
            return False
        if hasattr(parser, "get_biz_category") and parser.get_biz_category(username):
            return True
        if username in getattr(parser, "_all_biz_users", set()):
            return True
        c_info = getattr(parser, "_contacts", {}).get(username, {})
        if int(c_info.get("verify_flag") or 0) != 0:
            return True
    return False


def is_bot_or_system_account(
    username: str,
    display_name: str = "",
    parser: Any = None,
    sent_count: Optional[int] = None,
    total_count: Optional[int] = None,
    cfg: Optional[Dict[str, Any]] = None,
) -> bool:
    """判断是否为微信内置系统号、文件传输助手、官方机器人或企微单向营销助手。"""
    if not username or username.endswith("@chatroom"):
        return False
    if parser is not None and username in getattr(parser, "_self_wxids", set()):
        return False

    conf = cfg or load_wordcloud_filter_config()
    if username in conf["bot_system_usernames"]:
        return True
    if username.endswith(("@weclaw", "@qy_u", "@app", "@kefu.openim")):
        return True

    disp = display_name or (parser.get_contact_display_name(username) if parser else "") or ""
    for kw in conf["bot_name_keywords"]:
        if kw in disp:
            return True
    if _BOT_WORD_RE.search(disp) or _BOT_WORD_RE.search(username):
        # 仅对非 wxid_ 随机串误命中的情况判断：wxid_ 随机 ID 可能含 bot 子串但不会带下划线词边界
        if _BOT_WORD_RE.search(disp) or not username.startswith("wxid_"):
            return True

    # 企业微信外部联系人 (@openim)：区分真人商务往来 vs 单向推券/福利官机器人
    if username.endswith("@openim"):
        for kw in conf["openim_marketing_name_keywords"]:
            if kw in disp:
                if sent_count is None or sent_count == 0:
                    return True
        if sent_count is not None and total_count is not None:
            if sent_count == 0 and total_count >= 10:
                return True

    return False


def is_marketing_group(
    username: str,
    display_name: str = "",
    sent_count: Optional[int] = None,
    total_count: Optional[int] = None,
    cfg: Optional[Dict[str, Any]] = None,
) -> bool:
    """判断群聊是否为明显的外卖/秒杀/返利/福利发单群或零互动广播群（用于真实词云选样排除）。"""
    if not username or not username.endswith("@chatroom"):
        return False
    conf = cfg or load_wordcloud_filter_config()
    disp = display_name or ""
    for kw in conf["marketing_group_keywords"]:
        if kw in disp:
            return True
    if "外卖" in disp and any(k in disp for k in ("打车", "酒店", "红包", "神券", "特价", "福利")):
        return True
    # 几百上千条刷屏但本人从未发过任何一句话的纯广播/通知群，不纳入个人真实互动词云
    if sent_count is not None and total_count is not None:
        if sent_count == 0 and total_count >= 200:
            return True
    return False


def strip_quote_and_system_shells(text: str, cfg: Optional[Dict[str, Any]] = None) -> str:
    """
    剥离引用壳与系统提示：
    - 移除桌面/旧版纯文本引用前缀（『「某人：...」\\n- - - - - -\\n』）
    - 移除解析后的『↳ 引用 @某人：“...”』尾巴，仅保留本人新回复的文本
    - 若整条属于系统提示（加好友、打招呼、入群、撤回、企微接替），返回空串
    """
    if not text:
        return ""
    s = text.strip()
    if not s:
        return ""

    # XML 原始系统消息或卡片壳
    s_lstrip = s.lstrip()
    if s_lstrip.startswith(("<?xml", "<sysmsg", "<msg", "<appmsg")):
        return ""
    if "<revokemsg" in s or "<sysmsg" in s:
        return ""

    # 剥离纯文本引用壳
    if "- - - - -" in s:
        s = _PLAIN_QUOTE_SHELL_RE.sub("", s).strip()

    # 剥离 _visible_message_text 拼接的引用后缀
    if "↳ 引用" in s:
        s = _PARSED_QUOTE_SUFFIX_RE.sub("", s).strip()
        if s.startswith("「") and s.endswith("」") and len(s) >= 2:
            s = s[1:-1].strip()
        if s == "回复":
            return ""

    if not s:
        return ""

    conf = cfg or load_wordcloud_filter_config()
    for pat in conf["system_notice_patterns"]:
        if pat in s:
            # 系统入群/撤回/打招呼提示通常较短或具有固定句式
            if len(s) <= 160 or pat in ("由于工作变更，", "当前微信版本不支持展示该内容", "以上是打招呼的内容"):
                return ""

    # 群系统邀请提示如："张三"邀请"李四"加入了群聊
    if s.startswith('"') and ('"邀请"' in s or '"通过扫描"' in s):
        return ""

    return s


def is_marketing_or_ad_message(text: str, cfg: Optional[Dict[str, Any]] = None) -> bool:
    """对单条文本消息做广告/外链/领券/红包营销特征识别（整条像广告则直接跳过）。"""
    if not text:
        return False
    s = text.strip()
    if not s:
        return False

    # 1. 外链 http(s)://、美团闪购短链 mp://、微信文本小程序 #小程序://
    if _URL_OR_MINIPROG_RE.search(s):
        return True

    # 2. 淘口令、红包 emoji 🧧、羊毛党“23亓/亓无门槛”特征
    if _TAO_KOULING_RE.search(s):
        return True

    conf = cfg or load_wordcloud_filter_config()
    low = s.lower()

    # 3. 强营销词/域名模式（命中任一即判定为营销/红包/领券消息）
    for pat in conf["ad_strong_patterns"]:
        if pat in low:
            return True

    # 4. 弱营销词组合（单条同时命中 >= 2 个弱营销词，或带步骤符号 + 营销词）
    weak_hits = sum(1 for kw in conf["ad_weak_keywords"] if kw in low)
    if weak_hits >= 2:
        return True
    if weak_hits >= 1 and any(sym in s for sym in ("👉", "💥", "🔥", "📢", "╭══", "══╮", "【先", "【再")):
        return True

    return False


def clean_message_for_wordcloud(
    raw_text: str,
    ltype: int = 1,
    include_marketing: bool = False,
    cfg: Optional[Dict[str, Any]] = None,
) -> str:
    """
    将单条消息清洗为可供词云分词的净文本；若应排除则返回空字符串 ""。
    - 默认模式 (include_marketing=False)：仅接受 local_type == 1 真人纯文本，剔除系统提示、引用壳及广告消息。
    - 包含营销模式 (include_marketing=True)：允许文本及公众号/卡片可见文本，仍剔除系统撤回与引用壳。
    """
    if ltype in (3, 34, 43, 47, 48, 50, 10000, 10002):
        return ""
    if not include_marketing and ltype != 1:
        return ""

    conf = cfg or load_wordcloud_filter_config()
    s = strip_quote_and_system_shells(raw_text, cfg=conf)
    if not s:
        return ""

    if not include_marketing:
        if "<appmsg" in s or "<msg>" in s:
            return ""
        if is_marketing_or_ad_message(s, cfg=conf):
            return ""

    # 移除群内 @昵称 提及，避免高频被 @ 的联系人姓名污染热词
    s = _AT_MENTION_RE.sub(" ", s)

    # 移除微信内置小黄脸表情 [捂脸] 及常见占位标签 [图片]/[小程序]
    emoji_set = conf["emoji_words"]
    stop_set = conf["stopwords"]

    def _replace_bracket(match: re.Match) -> str:
        inner = match.group(1).strip().lower()
        if inner in emoji_set or inner in stop_set or inner in ("小程序", "链接", "微信红包", "转账", "位置"):
            return " "
        return match.group(0)

    s = _BRACKET_TAG_RE.sub(_replace_bracket, s)
    # 清理残余链接（主要针对 include_marketing=True 模式下保留正文词但去掉 URL 乱码）
    s = _URL_OR_MINIPROG_RE.sub(" ", s)
    return s.strip()


def build_effective_stopwords(
    extra_exclude: Optional[Iterable[str]] = None,
    include_marketing: bool = False,
    cfg: Optional[Dict[str, Any]] = None,
) -> Set[str]:
    """合并基础停用词、微信表情词、可选广告黑名单词及用户自定义排除词。"""
    conf = cfg or load_wordcloud_filter_config()
    sw: Set[str] = set(conf["stopwords"]) | set(conf["emoji_words"])
    if not include_marketing:
        sw |= set(conf["ad_blacklist_words"])
    for w in (extra_exclude or ()):
        s = str(w or "").strip().lower()
        if s:
            sw.add(s)
    return sw


def is_duplicate_template_message(
    cleaned_text: str,
    seen_counts: Dict[str, int],
) -> bool:
    """
    同会话复读/模板刷屏去重：
    - 长度 >= 8 的长文本在同一会话中重复出现（如群公告复读、抽奖通知、转发长文案、接龙表头）仅计第 1 次；
    - 短口令文本（如“已三连”“已投”）在同一会话重复超过 2 次后不再重复刷词频。
    """
    norm = re.sub(r"\s+", " ", cleaned_text).strip().lower()
    if not norm:
        return True
    cnt = seen_counts.get(norm, 0) + 1
    seen_counts[norm] = cnt
    if len(norm) >= 8:
        return cnt > 1
    return cnt > 2


def tokenize_for_wordcloud(
    text: str,
    stopwords: Set[str],
    include_marketing: bool = False,
    dedup_per_message: bool = True,
) -> List[str]:
    """
    对已清洗净文本提取中文/英文热词并过滤黑名单与短链随机辅音串。
    默认 dedup_per_message=True（单条消息内同一词最多计 1 次），防止单条长文/粘贴 Prompt 刷屏霸榜。
    """
    if not text:
        return []
    tokens = _TOKEN_EXTRACT_RE.findall(text)
    out: List[str] = []
    seen_in_msg: Set[str] = set()
    for tok in tokens:
        tl = tok.lower()
        if len(tl) < 2 or tl in stopwords:
            continue
        # 过滤短链/口令残留的无元音随机字母串（保留已知技术缩写如 mcp/llm/sql/crm/pop）
        if tl.isascii() and tl not in _VALID_CONSONANT_TECH_WORDS:
            if not any(ch in _VOWELS for ch in tl):
                continue
        if dedup_per_message:
            if tl in seen_in_msg:
                continue
            seen_in_msg.add(tl)
        out.append(tl)
    return out
