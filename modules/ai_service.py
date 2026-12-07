#!/usr/bin/env python3
"""
微信数据工作台 AI 服务模块 (AIService)
通过用户自行配置的 OpenAI 兼容接口发起请求，密钥仅从环境变量引用或系统钥匙串按需在内存中读取。
红线保障：
1. 默认关闭，仅当设置页开启 aiEnabled（或点击连通性测试）时发起请求。
2. 绝不下载或加载任何本地大模型。
3. 绝不打印、记录或向前端回传明文 API Key。
"""

import json
import os
import re
import ssl
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_SUB2API_BASE = ""
DEFAULT_ROOT_BASE = ""
DEFAULT_MODEL = ""
DEFAULT_KEY_REF = ""


def _build_verified_ssl_context() -> ssl.SSLContext:
    """构建标准校验证书的 SSLContext，兼容 macOS CommandLineTools Python 3.9 LibreSSL。"""
    cafile: Optional[str] = None
    try:
        import certifi  # type: ignore

        certifi_path = certifi.where()
        if certifi_path and os.path.exists(certifi_path):
            cafile = certifi_path
    except Exception:
        pass

    if not cafile:
        for candidate in (
            "/opt/homebrew/etc/ca-certificates/cert.pem",
            "/opt/homebrew/etc/openssl@3/cert.pem",
            "/etc/ssl/cert.pem",
        ):
            if os.path.exists(candidate):
                cafile = candidate
                break

    ctx = ssl.create_default_context(cafile=cafile) if cafile else ssl.create_default_context()
    env_cafile = os.environ.get("SSL_CERT_FILE", "").strip()
    if env_cafile and os.path.exists(env_cafile) and env_cafile != cafile:
        try:
            ctx.load_verify_locations(cafile=env_cafile)
        except Exception:
            pass
    return ctx


def _load_dotenv_dict(dotenv_path: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not dotenv_path.is_file():
        return out
    try:
        for line in dotenv_path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def resolve_secret_ref(ref_or_env: str) -> str:
    """在内存中解析 env:环境变量名 或本机钥匙串服务名引用，绝不落盘或打印。"""
    val = (ref_or_env or "").strip()
    if not val:
        return ""
    if val.startswith("keychain:"):
        svc = val[len("keychain:"):].strip()
        if not svc:
            return ""
        try:
            proc = subprocess.run(
                ["/usr/bin/security", "find-generic-password", "-s", svc, "-w"],
                capture_output=True,
                text=True,
                timeout=4.0,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        except Exception:
            return ""
        return ""
    if val.startswith("env:"):
        env_name = val[len("env:"):].strip()
        return os.environ.get(env_name, "").strip()
    return ""


class AINotConfiguredError(RuntimeError):
    """本机没有可用的 AI 接口密钥（朋友的电脑通常没有）。前端按 AI_NOT_CONFIGURED 给出明确指引，不报“出了点问题”。"""

    error_code = "AI_NOT_CONFIGURED"


class AIService:
    """工作台 AI 能力引擎（群聊总结、沉默联系人见解、AI 问答 Agent、消息深度解析、AI 足迹）"""

    def __init__(self, project_root: Path):
        self.project_root = Path(project_root)

    def _resolve_config(self, settings: Dict[str, Any]) -> Tuple[str, str, str, str]:
        dotenv = _load_dotenv_dict(self.project_root / ".env")
        base_url = (
            str(settings.get("aiBaseUrl") or "").strip()
            or os.environ.get("WECHAT_AI_BASE_URL", "").strip()
            or dotenv.get("WECHAT_AI_BASE_URL", "")
            or DEFAULT_ROOT_BASE
        ).rstrip("/")
        sub2api_url = (
            os.environ.get("WECHAT_AI_SUB2API_URL", "").strip()
            or dotenv.get("WECHAT_AI_SUB2API_URL", "")
            or DEFAULT_SUB2API_BASE
        ).rstrip("/")
        model = (
            str(settings.get("aiModel") or "").strip()
            or os.environ.get("WECHAT_AI_MODEL", "").strip()
            or dotenv.get("WECHAT_AI_MODEL", "")
            or DEFAULT_MODEL
        )
        key_ref = (
            str(settings.get("aiKeyRef") or "").strip()
            or os.environ.get("WECHAT_AI_KEY", "").strip()
            or dotenv.get("WECHAT_AI_KEY", "")
            or DEFAULT_KEY_REF
        )
        api_key = resolve_secret_ref(key_ref)
        if not api_key:
            # Allow test override via WECHAT_AI_RAW_TEST_KEY only in unit tests
            api_key = os.environ.get("WECHAT_AI_RAW_TEST_KEY", "").strip()
        return base_url, sub2api_url, model, api_key

    def chat_completion(
        self,
        settings: Dict[str, Any],
        messages: List[Dict[str, str]],
        max_tokens: int = 1200,
        temperature: float = 0.3,
        bypass_enable_gate: bool = False,
    ) -> Dict[str, Any]:
        """调用用户配置的 OpenAI 兼容接口。"""
        if not bypass_enable_gate and not settings.get("aiEnabled", False):
            raise PermissionError("AI 功能当前默认关闭，请先在【设置 → AI 设置】中开启 AI 总开关")

        base_url, sub2api_url, model, api_key = self._resolve_config(settings)
        if not base_url or not model:
            raise AINotConfiguredError("请先在【设置 → AI 设置】中填写接口地址与模型名称")
        if not api_key:
            raise AINotConfiguredError("没有可用的 AI 接口密钥：请在【设置 → AI 设置】里填你自己的 AI 接口（如 env:OPENAI_API_KEY）")

        candidate_urls = [base_url]
        if DEFAULT_ROOT_BASE and base_url == DEFAULT_ROOT_BASE and sub2api_url and sub2api_url not in candidate_urls:
            candidate_urls.append(sub2api_url)

        body_bytes = json.dumps(
            {
                "model": model,
                "messages": messages,
                "max_tokens": max_tokens,
                "temperature": temperature,
            },
            ensure_ascii=False,
        ).encode("utf-8")

        last_error = ""
        t0 = time.time()
        ssl_ctx = _build_verified_ssl_context()
        for url in candidate_urls:
            endpoint = f"{url}/chat/completions"
            req = urllib.request.Request(
                endpoint,
                data=body_bytes,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "WeChatWorkbench/2.0",
                },
                method="POST",
            )
            try:
                open_kwargs: Dict[str, Any] = {"timeout": 45.0}
                if endpoint.startswith("https://"):
                    open_kwargs["context"] = ssl_ctx
                with urllib.request.urlopen(req, **open_kwargs) as resp:
                    resp_json = json.loads(resp.read().decode("utf-8"))
                    content = (
                        resp_json.get("choices", [{}])[0]
                        .get("message", {})
                        .get("content", "")
                        .strip()
                    )
                    return {
                        "content": content,
                        "model": resp_json.get("model") or model,
                        "endpoint": url,
                        "duration_ms": int((time.time() - t0) * 1000),
                    }
            except urllib.error.HTTPError as e:
                err_body = e.read().decode("utf-8", errors="ignore")[:240]
                last_error = f"HTTP {e.code} ({url}): {err_body}"
                if e.code == 401 and sub2api_url and url != sub2api_url and sub2api_url in candidate_urls:
                    continue
                break
            except Exception as e:
                last_error = f"{type(e).__name__} ({url}): {e}"
                if url != sub2api_url and sub2api_url in candidate_urls:
                    continue
                break

        raise RuntimeError(f"中转站模型调用失败: {last_error}")

    def test_connection(self, settings: Dict[str, Any]) -> Dict[str, Any]:
        res = self.chat_completion(
            settings,
            messages=[{"role": "user", "content": "请仅回复“连接正常”四个字"}],
            max_tokens=32,
            temperature=0.0,
            bypass_enable_gate=True,
        )
        return {
            "status": "ok",
            "reply": res["content"],
            "model": res["model"],
            "endpoint": res["endpoint"],
            "duration_ms": res["duration_ms"],
        }

    # ------------------------------------------------------------------
    # ① 群聊 AI 总结
    # ------------------------------------------------------------------
    def summarize_group(
        self,
        parser: Any,
        state_store: Any,
        settings: Dict[str, Any],
        group_username: str,
        hours: int = 24,
        limit: int = 200,
    ) -> Dict[str, Any]:
        group_name = parser.get_contact_display_name(group_username)
        msgs = parser.get_messages(group_username, limit=min(max(limit, 30), 400))
        cutoff = int(time.time()) - max(1, int(hours)) * 3600
        window_msgs = [m for m in msgs if int(m.get("timestamp") or 0) >= cutoff]
        used_window = f"最近 {hours} 小时"
        if len(window_msgs) < 5:
            window_msgs = msgs[-120:]
            used_window = f"最近 {len(window_msgs)} 条历史消息（近 {hours} 小时消息较少自动回溯）"

        valid_lines = []
        for m in window_msgs:
            if m.get("type") in (47, 10000, 10002):
                continue
            txt = (m.get("content") or "").strip()
            if not txt or txt in ("[图片]", "[动画表情]"):
                continue
            valid_lines.append(f"[{m.get('create_time', '')}] {m.get('sender_name', '成员')}: {txt[:300]}")

        if not valid_lines:
            raise ValueError(f"群聊「{group_name}」暂无可供总结的有效文本对话")

        transcript = "\n".join(valid_lines[-150:])
        prompt = (
            f"请对微信群「{group_name}」（范围：{used_window}，共 {len(valid_lines)} 条有效发言）做一份清晰、接地气的中文群聊总结。\n"
            "要求按以下 4 个小节输出 Markdown（不要编造原文没有的事实，引用重要观点时注明发言人与时间）：\n"
            "1. **核心讨论话题**（2-4 条）\n"
            "2. **关键结论与共识 / 分歧点**\n"
            "3. **高价值信息与资源**（提及的链接、文件、工具或商机；若无写“本时段无”）\n"
            "4. **待跟进事项**（@提醒、约定动作；若无写“本时段无”）\n\n"
            f"=== 群聊原始记录 ===\n{transcript}"
        )
        res = self.chat_completion(
            settings,
            messages=[
                {"role": "system", "content": "你是严谨务实的微信群聊纪要助手，只依据真实聊天记录提炼要点。"},
                {"role": "user", "content": prompt},
            ],
            max_tokens=1200,
        )
        record = state_store.add_insight(
            source_type="group_summary",
            session_username=group_username,
            display_name=group_name,
            title=f"群聊总结：{group_name}（{used_window}）",
            content=res["content"],
            meta={
                "window": used_window,
                "message_count": len(valid_lines),
                "model": res["model"],
                "endpoint": res["endpoint"],
                "duration_ms": res["duration_ms"],
            },
        )
        return record

    # ------------------------------------------------------------------
    # ③ AI 见解：沉默重要联系人扫描 + 破冰建议
    # ------------------------------------------------------------------
    def scan_silent_contacts(
        self,
        parser: Any,
        state_store: Any,
        settings: Dict[str, Any],
        silence_days: Optional[int] = None,
        generate_ai: bool = False,
        max_ai_count: int = 3,
    ) -> Dict[str, Any]:
        days_threshold = int(silence_days if silence_days is not None else settings.get("aiInsightSilenceDays", 14))
        days_threshold = max(1, days_threshold)
        whitelist = set(settings.get("aiInsightWhitelist") or [])
        excluded = set(settings.get("analyticsExcludedUsers") or [])

        now_ts = int(time.time())
        sessions = parser.list_sessions(limit=0, collapse_biz=False)
        candidates: List[Dict[str, Any]] = []

        for s in sessions:
            u = s["username"]
            if s["is_chatroom"] or u.startswith("gh_") or parser.get_biz_category(u):
                continue
            if (
                u in ("filehelper", "weixin", "notifymessage", "fmessage", "medianote", "floatbottle", "qqmail", "newsapp")
                or u.endswith("@hardcode")
                or u.endswith("@kefu.openim")
                or u.startswith("brand")
                or u in excluded
            ):
                continue
            if whitelist and u not in whitelist:
                continue
            ts = int(s.get("timestamp") or 0)
            if ts <= 0:
                continue
            silent_days = (now_ts - ts) // 86400
            if silent_days < days_threshold:
                continue
            msg_count = parser.get_message_count(u)
            # 重要联系人判定：在白名单内，或历史往来消息 >= 15 条
            if not whitelist and msg_count < 15:
                continue
            candidates.append({
                "username": u,
                "display_name": s["display_name"],
                "avatar_url": s.get("avatar_url", ""),
                "silence_days": int(silent_days),
                "last_time": s.get("last_time", ""),
                "last_summary": s.get("summary", ""),
                "total_messages": msg_count,
            })

        candidates.sort(key=lambda x: (x["username"] in whitelist, x["total_messages"], x["silence_days"]), reverse=True)
        top_candidates = candidates[:30]

        generated_insights = []
        if generate_ai and top_candidates:
            for cand in top_candidates[: max(1, min(max_ai_count, 5))]:
                recent_msgs = parser.get_messages(cand["username"], limit=12)
                ctx_lines = [
                    f"[{m.get('create_time','')}] {m.get('sender_name','')}: {(m.get('content') or '')[:160]}"
                    for m in recent_msgs
                    if (m.get("content") or "").strip()
                ]
                prompt = (
                    f"联系人「{cand['display_name']}」（历史共互动 {cand['total_messages']} 条消息）已沉默 {cand['silence_days']} 天未联系，"
                    f"上次联系时间为 {cand['last_time']}。\n"
                    "请结合以下双方最近几条真实对话上下文，给出：\n"
                    "1. **上次沟通停留点**（一句话概括上次聊到哪）\n"
                    "2. **是否值得跟进及原因**\n"
                    "3. **自然不生硬的微信问候/破冰草稿**（1-2 条可直接复制修改的人话短句，禁止群发腔）\n\n"
                    f"=== 最近对话 ===\n" + ("\n".join(ctx_lines) or cand["last_summary"])
                )
                res = self.chat_completion(
                    settings,
                    messages=[
                        {"role": "system", "content": "你是贴心克制的人脉维护顾问，建议真实自然、不说套话。"},
                        {"role": "user", "content": prompt},
                    ],
                    max_tokens=600,
                )
                rec = state_store.add_insight(
                    source_type="silence_reminder",
                    session_username=cand["username"],
                    display_name=cand["display_name"],
                    title=f"沉默提醒：{cand['display_name']}（已 {cand['silence_days']} 天未联系）",
                    content=res["content"],
                    meta={
                        "silence_days": cand["silence_days"],
                        "total_messages": cand["total_messages"],
                        "last_time": cand["last_time"],
                        "model": res["model"],
                    },
                )
                cand["ai_suggestion"] = res["content"]
                generated_insights.append(rec)

        return {
            "threshold_days": days_threshold,
            "total_silent_important": len(candidates),
            "contacts": top_candidates,
            "generated_insights": generated_insights,
        }

    # ------------------------------------------------------------------
    # 消息深度解析 -> 灵感信箱
    # ------------------------------------------------------------------
    def parse_message_deeply(
        self,
        parser: Any,
        state_store: Any,
        settings: Dict[str, Any],
        session_username: str,
        target_local_id: int,
    ) -> Dict[str, Any]:
        ctx_count = max(4, min(int(settings.get("aiContextCount", 10)), 40))
        msgs = parser.get_messages(session_username, limit=300)
        idx = next((i for i, m in enumerate(msgs) if int(m.get("local_id") or -1) == int(target_local_id)), -1)
        if idx < 0 and hasattr(parser, "get_message_raw"):
            raw_hit = parser.get_message_raw(session_username, local_id=target_local_id)
            if raw_hit and raw_hit.get("create_time"):
                hit_date = str(raw_hit["create_time"]).split(" ")[0]
                if hit_date:
                    msgs = parser.get_messages(session_username, limit=500, date_str=hit_date)
                    idx = next(
                        (i for i, m in enumerate(msgs) if int(m.get("local_id") or -1) == int(target_local_id)),
                        -1,
                    )
        if idx < 0:
            raise ValueError("未在会话历史记录中找到目标消息")

        half = ctx_count // 2
        start = max(0, idx - half)
        end = min(len(msgs), start + ctx_count + 1)
        start = max(0, end - ctx_count - 1)
        window = msgs[start:end]
        target_msg = msgs[idx]
        disp_name = parser.get_contact_display_name(session_username)

        ctx_text = "\n".join(
            f"{'👉 [目标消息] ' if m['local_id'] == target_msg['local_id'] else ''}[{m['create_time']}] {m['sender_name']}: {m['content']}"
            for m in window
        )
        prompt = (
            f"请围绕会话「{disp_name}」中标记为 👉 [目标消息] 的这句话做深度沟通解析：\n"
            f"目标消息：{target_msg['sender_name']} 说：“{target_msg['content']}”\n\n"
            "请简明输出：\n"
            "- **表层含义与核心诉求**\n"
            "- **情绪与潜台词判断**（客观克制，不过度脑补）\n"
            "- **建议回应策略与 2 条高得体度回复参考**\n\n"
            f"=== 前后对话上下文 ===\n{ctx_text}"
        )
        res = self.chat_completion(
            settings,
            messages=[
                {"role": "system", "content": "你是擅长商务与日常沟通洞察的分析助手，表达直接清晰。"},
                {"role": "user", "content": prompt},
            ],
            max_tokens=700,
        )
        return state_store.add_insight(
            source_type="message_parse",
            session_username=session_username,
            display_name=disp_name,
            title=f"消息深度解析：{target_msg['sender_name']}「{(target_msg['content'] or '')[:24]}」",
            content=res["content"],
            meta={
                "target_local_id": target_local_id,
                "target_text": target_msg["content"],
                "target_time": target_msg["create_time"],
                "context_count": len(window),
                "model": res["model"],
            },
        )

    # ------------------------------------------------------------------
    # ④ AI Agent：对选定会话 / 全部聊天记录提问
    # ------------------------------------------------------------------
    def ask_agent(
        self,
        parser: Any,
        state_store: Any,
        settings: Dict[str, Any],
        question: str,
        scope_talker: str = "",
        thread_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        q = str(question or "").strip()
        if not q:
            raise ValueError("请输入提问内容")

        scope_name = parser.get_contact_display_name(scope_talker) if scope_talker else "全部聊天记录"
        if not thread_id:
            thread_id = state_store.create_agent_thread(q[:36], scope_talker, scope_name)

        history_turns = state_store.get_agent_thread_messages(thread_id)[-6:]
        state_store.add_agent_message(thread_id, "user", q)

        citations: List[Dict[str, Any]] = []
        evidence_lines: List[str] = []

        if scope_talker:
            # 1. Keyword matches inside selected session + latest context
            kw_tokens = [t for t in re.findall(r"[\u4e00-\u9fa5]{2,8}|[a-zA-Z0-9]{2,20}", q) if t not in {"什么", "怎么", "哪些", "总结", "聊天", "记录", "我们", "对方", "请问"}]
            recent_msgs = parser.get_messages(scope_talker, limit=160)
            matched_msgs = []
            if kw_tokens:
                for tok in kw_tokens[:4]:
                    hits = parser.search_messages(tok, limit=25, allowed_session_usernames={scope_talker})
                    matched_msgs.extend(hits)
            seen_ids = set()
            for h in matched_msgs[:30]:
                lid = h.get("local_id")
                if lid in seen_ids:
                    continue
                seen_ids.add(lid)
                evidence_lines.append(f"[{h.get('create_time','')}] ({scope_name}) {h.get('content','')[:260]}")
                citations.append({
                    "session": scope_name,
                    "talker": scope_talker,
                    "time": h.get("create_time", ""),
                    "snippet": (h.get("content") or "")[:100],
                })
            for m in recent_msgs[-100:]:
                if m.get("local_id") in seen_ids:
                    continue
                txt = (m.get("content") or "").strip()
                if not txt or m.get("type") in (47,):
                    continue
                evidence_lines.append(f"[{m.get('create_time','')}] {m.get('sender_name','')}: {txt[:240]}")
        else:
            # Global search across active non-biz sessions (fast & high-signal)
            top_active = parser.list_sessions(limit=250, collapse_biz=False)
            allowed_active = {
                s["username"]
                for s in top_active
                if s.get("username") and not s.get("biz_type") and not str(s.get("username")).startswith("gh_")
            }
            search_terms: List[str] = []
            # 1) Prioritize explicitly quoted keywords first
            for quoted in re.findall(r"[“\"「『]([^”\"」』]{1,16})[”\"」』]", q):
                qt = quoted.strip()
                if qt and qt not in search_terms:
                    search_terms.append(qt)

            # 2) Strip common prompt filler phrases before tokenizing remaining text
            cleaned_q = re.sub(
                r"(请检索|检索|查找|搜索|本地|微信|聊天记录|记录中|记录里|关于|讨论|列出|总结|帮我|请问|一下|最近|哪些|什么|怎么|具体|来源|时间|核心|诉求|内容|话题)",
                " ",
                q,
            )
            for tok in re.findall(r"[a-zA-Z0-9]{2,20}|[\u4e00-\u9fa5]{2,6}", cleaned_q):
                t = tok.strip()
                if t and t not in search_terms:
                    search_terms.append(t)
                if len(t) >= 4 and re.fullmatch(r"[\u4e00-\u9fa5]+", t):
                    for sub in (t[:2], t[-2:]):
                        if sub not in search_terms:
                            search_terms.append(sub)

            seen_keys = set()
            for term in search_terms[:4]:
                hits = parser.search_messages(
                    term,
                    limit=20,
                    allowed_session_usernames=allowed_active if allowed_active else None,
                )
                for h in hits:
                    key = (h.get("session_username"), h.get("local_id"))
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    evidence_lines.append(
                        f"[{h.get('create_time','')}] 会话「{h.get('session_title','')}」: {(h.get('content') or '')[:260]}"
                    )
                    citations.append({
                        "session": h.get("session_title", ""),
                        "talker": h.get("session_username", ""),
                        "time": h.get("create_time", ""),
                        "snippet": (h.get("content") or "")[:100],
                    })
                    if len(evidence_lines) >= 50:
                        break
                if len(evidence_lines) >= 50:
                    break

            # Supplement with top 15 recent active sessions overview so broad questions ("最近谁找我了") work
            top_sessions = top_active[:15]
            sess_overview = "\n".join(
                f"- [{s.get('last_time','')}] {s.get('display_name','')}: {s.get('summary','')}"
                for s in top_sessions
            )
            evidence_lines.append(f"\n=== 最近活跃会话概览 ===\n{sess_overview}")

        evidence_blob = "\n".join(evidence_lines[:120]) if evidence_lines else "（未检索到匹配的本地消息记录）"
        llm_msgs = [
            {
                "role": "system",
                "content": (
                    "你是微信本地数据工作台的 AI 问答助手。请严格依据提供的本地微信真实记录回答问题；"
                    "给出结论时必须附上具体时间、会话名或发言人作为证据；如果提供的记录中没有相关信息，请如实说明未查到，严禁编造。"
                ),
            }
        ]
        for turn in history_turns:
            if turn["role"] in ("user", "assistant"):
                llm_msgs.append({"role": turn["role"], "content": turn["content"][:1200]})
        llm_msgs.append({
            "role": "user",
            "content": f"提问范围：{scope_name}\n用户问题：{q}\n\n=== 检索到的本地微信证据 ===\n{evidence_blob}",
        })

        res = self.chat_completion(settings, messages=llm_msgs, max_tokens=1400)
        assistant_msg = state_store.add_agent_message(thread_id, "assistant", res["content"], citations[:12])
        return {
            "thread_id": thread_id,
            "scope_name": scope_name,
            "answer": assistant_msg,
            "model": res["model"],
            "duration_ms": res["duration_ms"],
        }

    # ------------------------------------------------------------------
    # ⑥ AI 足迹总结
    # ------------------------------------------------------------------
    def summarize_footprint(
        self,
        footprint_data: Dict[str, Any],
        state_store: Any,
        settings: Dict[str, Any],
    ) -> Dict[str, Any]:
        timeline_lines = [
            f"- [{ev.get('start_time','')}] {ev.get('display_name','')}: 收 {ev.get('incoming_count',0)} 条 / 发 {ev.get('outgoing_count',0)} 条（持续 {ev.get('duration_min',1)} 分钟）"
            for ev in (footprint_data.get("timeline") or [])[:40]
        ]
        mention_lines = [
            f"- [{m.get('create_time','')}] 群「{m.get('group_name','')}」{m.get('sender_name','')}: {m.get('content','')[:120]}"
            for m in (footprint_data.get("mentions") or [])[:25]
        ]
        prompt = (
            f"请根据以下微信联络足迹数据（时间范围：{footprint_data.get('range_label', '近期')}）生成一份简明复盘：\n"
            f"- 收到消息联系人：{footprint_data.get('incoming_contacts', 0)} 人（已回复 {footprint_data.get('replied_contacts', 0)} 人，回复率 {footprint_data.get('reply_rate', 0)}%）\n"
            f"- 主动发出联系：{footprint_data.get('outgoing_contacts', 0)} 人\n"
            f"- 群聊被 @我 次数：{footprint_data.get('mention_count', 0)} 次\n\n"
            "=== 重点对话时间线 ===\n" + ("\n".join(timeline_lines) or "暂无") + "\n\n"
            "=== 群聊 @我 记录 ===\n" + ("\n".join(mention_lines) or "暂无") + "\n\n"
            "请输出：1. 沟通精力分布概览；2. 可能遗漏未回或需优先处理的 @我 / 私聊提醒；3. 一句话效率建议。"
        )
        res = self.chat_completion(
            settings,
            messages=[
                {"role": "system", "content": "你是精炼的个人时间与沟通复盘助手。"},
                {"role": "user", "content": prompt},
            ],
            max_tokens=800,
        )
        return state_store.add_insight(
            source_type="ai_footprint",
            title=f"AI 足迹复盘（{footprint_data.get('range_label', '近期')}）",
            content=res["content"],
            meta={
                "range_label": footprint_data.get("range_label", ""),
                "mention_count": footprint_data.get("mention_count", 0),
                "model": res["model"],
            },
        )
