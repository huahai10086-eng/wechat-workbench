#!/usr/bin/env python3
"""
微信本地数据自主提取与商业智能中枢 CLI
集成了增量自动同步、富媒体解析、客户 CRM 脉络分析、群情报提炼、知识库归档与本地 MCP 服务。
"""

import argparse
import json
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
_BUNDLED_LIB = BASE_DIR / "lib"
if _BUNDLED_LIB.is_dir() and str(_BUNDLED_LIB) not in sys.path:
    sys.path.insert(0, str(_BUNDLED_LIB))

from decryptor import WeChatDecryptor
from parser import WeChatParser
from exporter import WeChatExporter
from modules.account_manager import (
    AccountManager,
    resolve_default_config_path,
    resolve_default_decrypted_dir,
    resolve_default_exports_dir,
)
from modules.sync_engine import SyncEngine
from modules.crm_profiler import CRMProfiler
from modules.group_intel import GroupIntel
from modules.knowledge_extractor import KnowledgeExtractor
from modules.key_manager import preflight_check, probe_fda_state, restore_official_wechat_bundle, setup_key_and_sync
from modules.data_root import heal_data_root, resolve_unified_data_root
from modules.diagnostic_exporter import export_diagnostic_bundle
from modules.health_service import FDA_ERROR_CODES, build_health_object
from modules.user_messages import explain
from vendor.wcdb_key_tool.wcdb_key_tool_macos import CaptureTimeoutError
from modules.mcp_server import WeChatMCPServer

CONFIG_FILE = resolve_default_config_path()
DECRYPTED_DIR = resolve_default_decrypted_dir()
EXPORTS_DIR = resolve_default_exports_dir()


def _resolve_cli_account(account: str = "", require_key: bool = False):
    if not CONFIG_FILE.exists():
        print("[-] 配置文件不存在: " + str(CONFIG_FILE))
        print("    请先运行 key-setup 或在 config.json 中配置微信账号")
        sys.exit(1)
    mgr = AccountManager(
        config_path=CONFIG_FILE,
        base_decrypted_dir=DECRYPTED_DIR,
        base_exports_dir=EXPORTS_DIR,
        read_only=False,
    )
    mgr.ensure_migrated()
    try:
        rec = mgr.resolve_account_record(account or None)
    except KeyError as exc:
        print(f"[-] {exc}", file=sys.stderr)
        sys.exit(1)
    wxid = str(rec.get("wxid") or "").strip()
    sec_info = mgr.resolve_account_secret(wxid) if wxid else {"secret": None, "key_saved": False, "key_storage": "missing", "warning": ""}
    if require_key and not (sec_info.get("secret") or {}).get("decryptKey"):
        print(f"[-] 账号 {wxid or '(未配置)'} 尚未保存数据库密钥，请先执行 key-setup 获取密钥", file=sys.stderr)
        sys.exit(1)
    return mgr, rec, sec_info


def load_config(account: str = "") -> dict:
    _mgr, rec, sec_info = _resolve_cli_account(account=account, require_key=False)
    sec = sec_info.get("secret") or {}
    return {
        "myWxid": rec.get("wxid", ""),
        "dbPath": rec.get("dbPath", ""),
        "decryptedDir": rec.get("decryptedDir", str(DECRYPTED_DIR)),
        "exportsDir": rec.get("exportsDir", str(EXPORTS_DIR)),
        "decryptKey": sec.get("decryptKey", ""),
        "dbSaltKeys": sec.get("dbSaltKeys"),
        "keySaved": bool(sec_info.get("key_saved")),
        "keyStorage": sec_info.get("key_storage", "missing"),
        "keyWarning": sec_info.get("warning", ""),
    }


def ensure_decrypted(account: str = "") -> tuple[Path, Path, dict]:
    cfg = load_config(account=account)
    dec_dir = Path(cfg["decryptedDir"])
    exp_dir = Path(cfg["exportsDir"])
    if not (dec_dir / "contact.db").exists() or not (dec_dir / "session.db").exists():
        print("[*] 检测到尚未解密，自动执行增量同步...")
        engine = SyncEngine(CONFIG_FILE, decrypted_dir=dec_dir, account=cfg.get("myWxid") or None)
        engine.sync()
    return dec_dir, exp_dir, cfg


def cmd_status(args):
    acct_arg = getattr(args, "account", "") or ""
    cfg = load_config(account=acct_arg)
    dec_dir = Path(cfg["decryptedDir"])
    db_path = Path(cfg.get("dbPath", "")) / cfg.get("myWxid", "") / "db_storage"
    print("=" * 65)
    print("微信本地数据提取工具状态 (Local WeChat Extractor)")
    print("=" * 65)
    my_wxid = cfg.get("myWxid")
    print("微信号标识 (wxid):   " + str(my_wxid))
    print("数据库根路径:         " + str(db_path))
    print("本地解密目录:         " + str(dec_dir))
    storage_desc = "macOS 钥匙串" if cfg.get("keyStorage") == "keychain" else ("0600 本地配置回退" if cfg.get("keySaved") else "未保存")
    print(f"解密密钥状态:         {'已保存' if cfg.get('keySaved') else '未保存'}（{storage_desc}，不显示任何密钥片段）")
    if cfg.get("keyWarning"):
        print(f"安全提示:             {cfg['keyWarning']}")

    engine = SyncEngine(CONFIG_FILE, decrypted_dir=dec_dir, account=my_wxid or None)
    items = engine.check_status()
    print("\n数据库同步与变动感知状态:")
    header = "{:<20} | {:<8} | {:<8} | {:<8} | {}".format("数据库名", "源大小", "解密大小", "是否需同步", "源更新时间")
    print(header)
    print("-" * 65)
    for it in items:
        need_str = "【需更新】" if it["needs_sync"] else "已最新"
        src_s = "{:.1f}MB".format(it["src_size_mb"])
        dst_s = "{:.1f}MB".format(it["dst_size_mb"])
        row = "{:<20} | {:<8} | {:<8} | {:<8} | {}".format(it["db_name"], src_s, dst_s, need_str, it["src_mtime"])
        print(row)
    print("=" * 65)


def cmd_sync(args):
    acct_arg = getattr(args, "account", "") or ""
    explicit_root = getattr(args, "data_root", "") or ""
    as_json = bool(getattr(args, "json", False))

    if explicit_root:
        target_cfg = resolve_unified_data_root(explicit_data_root=explicit_root) / "config.json"
    else:
        target_cfg = resolve_default_config_path()

    if not target_cfg.exists() and not explicit_root:
        healed = heal_data_root()
        if healed.get("healed"):
            target_cfg = Path(healed["config_path"])

    def _emit_sync_error(code: str) -> None:
        info = explain(code)
        if as_json:
            print(
                json.dumps(
                    {
                        "status": "error",
                        **info,
                    },
                    ensure_ascii=False,
                )
            )
        else:
            print(f"[-] {info['title']}", file=sys.stderr)
        raise SystemExit(1)

    try:
        engine = SyncEngine(target_cfg, account=acct_arg or None)
        if not engine.db_root.is_dir():
            raise FileNotFoundError(engine.db_root)
        res = engine.sync(force=args.force)
    except FileNotFoundError:
        _emit_sync_error("DATA_ROOT_NOT_FOUND")
    except PermissionError:
        _emit_sync_error(FDA_ERROR_CODES.get(probe_fda_state(), "FDA_DENIED"))
    except (RuntimeError, ValueError, KeyError) as exc:
        msg = str(exc)
        if "密钥" in msg or "钥匙" in msg:
            _emit_sync_error("KEY_ABSENT")
        _emit_sync_error("SYNC_FAILED")

    if as_json:
        print(json.dumps({"status": "ok" if not res["errors"] else "partial", "result": res}, ensure_ascii=False))
        if res["errors"]:
            raise SystemExit(1)
        return

    print(f"[*] 同步执行完毕 (账号: {res.get('account', '')}, 耗时: {res['duration_ms']} ms)")
    if res["has_updates"]:
        print("    已增量更新: " + ", ".join(res["synced"]))
    elif not res["errors"]:
        print("    全部数据库已是最新，无变动。")
    if res["skipped"]:
        print("    跳过未变动: " + ", ".join(res["skipped"]))
    if res["errors"]:
        for error in res["errors"]:
            print(f"[-] {error['db']} 同步失败: {error['error']}", file=sys.stderr)
        raise SystemExit(1)


def cmd_decrypt(args):
    _mgr, rec, sec_info = _resolve_cli_account(account=getattr(args, "account", "") or "", require_key=True)
    sec = sec_info.get("secret") or {}
    dec_dir = Path(rec.get("decryptedDir") or DECRYPTED_DIR)
    decryptor = WeChatDecryptor(sec["decryptKey"], salt_keys=sec.get("dbSaltKeys"))
    db_storage_dir = Path(rec["dbPath"]) / rec["wxid"] / "db_storage"
    print("[*] 开始全量解密数据库...")
    res = decryptor.batch_decrypt(db_storage_dir, dec_dir)
    success_count = sum(1 for v in res.values() if v)
    print("[*] 全量解密完成: 成功 " + str(success_count) + " / " + str(len(res)))


def cmd_sessions(args):
    dec_dir, _exp_dir, cfg = ensure_decrypted(account=getattr(args, "account", "") or "")
    parser = WeChatParser(dec_dir, my_wxid=cfg.get("myWxid", ""))
    sessions = parser.list_sessions(limit=args.limit)

    keyword = (args.filter or "").strip().lower()
    if keyword:
        sessions = [s for s in sessions if keyword in s["display_name"].lower() or keyword in s["username"].lower() or keyword in s["summary"].lower()]

    print("=" * 90)
    print("最近活跃会话 (共 " + str(len(sessions)) + " 个):")
    print("=" * 90)
    print("序号   | 会话名称/对象              | 最近时间            | 最后消息摘要")
    print("-" * 90)
    for idx, s in enumerate(sessions, 1):
        name = s["display_name"]
        t = s["last_time"]
        summary = s["summary"].replace("\n", " ")
        if len(summary) > 40:
            summary = summary[:37] + "..."
        row = "{:<5} | {:<24} | {:<19} | {}".format(idx, name[:24], t, summary)
        print(row)
    print("=" * 90)


def cmd_search(args):
    dec_dir, _exp_dir, cfg = ensure_decrypted(account=getattr(args, "account", "") or "")
    parser = WeChatParser(dec_dir, my_wxid=cfg.get("myWxid", ""))
    print("[*] 全文检索关键词: \"" + args.query + "\" ...")
    results = parser.search_messages(args.query, limit=args.limit)
    print("[*] 找到 " + str(len(results)) + " 条匹配消息:")
    for idx, r in enumerate(results, 1):
        session = r.get("session_title", "未知会话")
        t = r.get("create_time", "")
        c = r.get("content", "").replace("\n", " ")
        print("  " + str(idx) + ". [" + t + "] [" + session + "] " + c)


def cmd_export(args):
    dec_dir, exp_dir, cfg = ensure_decrypted(account=getattr(args, "account", "") or "")
    parser = WeChatParser(dec_dir, my_wxid=cfg.get("myWxid", ""))

    target_user = None
    target_name = None
    for u, info in parser._contacts.items():
        dn = parser.get_contact_display_name(u)
        if args.session.lower() in dn.lower() or args.session.lower() in u.lower():
            target_user = u
            target_name = dn
            break

    if not target_user:
        print("[-] 未找到名称或 ID 包含 \"" + args.session + "\" 的联系人或群。")
        sys.exit(1)

    print("[*] 匹配到会话: " + str(target_name) + " (" + str(target_user) + ")")
    msgs = parser.get_messages(target_user, limit=args.limit)
    print("[*] 读取到 " + str(len(msgs)) + " 条消息。")

    out_fmt = args.format.lower()
    safe_name = "".join(c for c in str(target_name) if c not in "\\\\/:*?\"<>|\x00").strip(" .") or "export"
    out_file = exp_dir / (safe_name + "." + out_fmt)

    if out_fmt == "html":
        WeChatExporter.export_html(target_name, msgs, out_file)
    elif out_fmt == "json":
        WeChatExporter.export_json(target_name, msgs, out_file)
    elif out_fmt == "csv":
        WeChatExporter.export_csv(msgs, out_file)
    elif out_fmt == "txt":
        WeChatExporter.export_txt(target_name, msgs, out_file)
    elif out_fmt == "xlsx":
        WeChatExporter.export_xlsx(target_name, msgs, out_file)
    else:
        WeChatExporter.export_markdown(target_name, msgs, out_file)

    print("[+] 导出成功: " + str(out_file))


def cmd_crm(args):
    dec_dir, exp_dir, _cfg = ensure_decrypted()
    profiler = CRMProfiler(dec_dir, exp_dir)
    print("[*] 正在为 \"" + args.contact + "\" 构建商业画像档案...")
    dossier = profiler.analyze_contact(args.contact)
    if not dossier:
        print("[-] 未找到匹配的联系人: " + args.contact)
        sys.exit(1)
    name = dossier["contact_name"]
    print("[+] 客户商业画像生成完毕: " + name)
    print("    - 总沟通消息: " + str(dossier['stats']['total_messages']) + " 条")
    print("    - 关键承诺条款: " + str(len(dossier['commitments'])) + " 条")
    print("    - 涉及财务/合同: " + str(len(dossier['financials'])) + " 条")
    print("    - 会议/现场节点: " + str(len(dossier['meetings'])) + " 条")
    print("[+] 档案文件: " + str(exp_dir / "crm" / (name + "-客户档案.md")))


def cmd_intel(args):
    dec_dir, exp_dir, _cfg = ensure_decrypted()
    intel = GroupIntel(dec_dir, exp_dir)
    print("[*] 正在提炼群 \"" + args.group + "\" 的商业与技术情报 (扫描上限: " + str(args.limit) + ")...")
    report = intel.analyze_group(args.group, limit=args.limit)
    if not report:
        print("[-] 未找到匹配的群聊: " + args.group)
        sys.exit(1)
    name = report["group_name"]
    print("[+] 群情报报告提炼完成: " + name)
    print("    - 原始消息: " + str(report['total_raw']) + " 条 -> 降噪有效: " + str(report['effective_count']) + " 条")
    print("    - 提炼商机与痛点: " + str(len(report['opportunities'])) + " 条")
    print("    - 提炼技术前沿动态: " + str(len(report['tech_trends'])) + " 条")
    print("    - 提炼踩坑与答疑: " + str(len(report['issues_bugs'])) + " 条")
    safe_name = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in name)
    print("[+] 简报文件: " + str(exp_dir / "intel" / (safe_name + "-群情报简报.md")))


def cmd_knowledge(args):
    dec_dir, exp_dir, _cfg = ensure_decrypted()
    extractor = KnowledgeExtractor(dec_dir, exp_dir)
    print("[*] 正在提取微信收藏夹内容...")
    items = extractor.extract_favorites()
    print("[+] 成功归档 " + str(len(items)) + " 条收藏条目至: " + str(exp_dir / "knowledge" / "微信收藏夹归档.md"))


def cmd_mcp(args):
    ensure_decrypted()
    server = WeChatMCPServer()
    server.run_stdio()


def cmd_key_check(args):
    res = preflight_check(config_path=CONFIG_FILE)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    print("=" * 72)
    print("微信数据工作台 · 环境与权限检查（只读取你自己电脑上的聊天记录，不会修改或上传任何数据）")
    print("=" * 72)
    env_rep = res.get("environment") or {}
    print("\n【一、软硬件环境预检】")
    for item in env_rep.get("items", []):
        print(f"  {item['badge']} {item['title']}：{item['summary']}")
        if item.get("remedy"):
            print(f"     👉 怎么办：{item['remedy']}")

    perm_rep = res.get("permissions") or {}
    print("\n【二、macOS 权限准备状态】")
    for item in perm_rep.get("items", []):
        req_tag = "必选" if item.get("required") else "按需"
        print(f"  {item['badge']} {item['title']}（{req_tag}）：{item['summary']}")
        if item.get("remedy"):
            print(f"     👉 怎么办：{item['remedy']}")
            if item.get("settings_url"):
                print(f"     🔗 设置深链：{item['settings_url']}")
    if perm_rep.get("omitted_note"):
        print(f"  ℹ️  {perm_rep['omitted_note']}")

    print("\n【三、微信账号连接状态】")
    print(f"  • 已识别微信号：{len(res['accounts'])} 个")
    print(f"  • 当前连接状态：{res['config_detail']}")
    if res["external_cache_available"]:
        print("  • 历史连接记录：检测到本机已有记录，可一键完成连接")
    print("=" * 72)


def cmd_key_setup(args):
    import contextlib

    manual_key = ""
    if args.mode == "manual":
        if args.key_stdin:
            manual_key = sys.stdin.read().strip()
        else:
            manual_key = os.environ.get("WECHAT_MANUAL_KEY_HEX", "").strip()

    status_file_path = Path(args.status_file) if args.status_file else None

    try:
        if args.json:
            with contextlib.redirect_stdout(sys.stderr):
                result = setup_key_and_sync(
                    mode=args.mode,
                    config_path=CONFIG_FILE,
                    decrypted_dir=DECRYPTED_DIR,
                    target_wxid=args.wxid or "",
                    manual_key_hex=manual_key,
                    run_sync=not args.no_sync,
                    lldb_timeout=args.timeout,
                    status_file=status_file_path,
                )
            print(json.dumps(result, ensure_ascii=False))
            return

        result = setup_key_and_sync(
            mode=args.mode,
            config_path=CONFIG_FILE,
            decrypted_dir=DECRYPTED_DIR,
            target_wxid=args.wxid or "",
            manual_key_hex=manual_key,
            run_sync=not args.no_sync,
            lldb_timeout=args.timeout,
            status_file=status_file_path,
        )
        print("[+] 密钥配置已更新并写入 config.json（权限 0600，密钥内容已隐藏）")
        print(f"    绑定微信号目录: {result['account']}")
        print(f"    密钥来源模式:   {result['source']}")
        if result.get("sync"):
            s = result["sync"]
            print(f"[+] 数据库同步解密完成: 成功 {s['synced_count']} 个库，耗时 {s['duration_ms']} ms")
            if s.get("errors"):
                for err in s["errors"]:
                    print(f"[-] 同步警告 ({err['db']}): {err['error']}", file=sys.stderr)
    except CaptureTimeoutError as exc:
        if args.json:
            print(json.dumps({"status": "error", "error_code": "CAPTURE_TIMEOUT", "error": str(exc)}, ensure_ascii=False))
            sys.exit(2)
        print(f"[-] 等待重登超时: {exc}", file=sys.stderr)
        sys.exit(2)
    except PermissionError as exc:
        if args.json:
            print(json.dumps({"status": "error", "error_code": "PERMISSION_DENIED", "error": str(exc)}, ensure_ascii=False))
            sys.exit(1)
        print(f"[-] 权限或前置条件不足: {exc}", file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        if args.json:
            print(json.dumps({"status": "error", "error_code": "SETUP_FAILED", "error": str(exc)}, ensure_ascii=False))
            sys.exit(1)
        print(f"[-] 密钥获取或同步失败: {exc}", file=sys.stderr)
        sys.exit(1)


def cmd_key_restore_wechat(args):
    try:
        res = restore_official_wechat_bundle()
        if args.json:
            print(json.dumps({"status": "ok", **res}, ensure_ascii=False))
        else:
            print(f"[+] 微信官方正版签名已还原并校验通过: {res.get('detail', '')}")
    except Exception as exc:
        if args.json:
            print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False))
            sys.exit(1)
        print(f"[-] 还原官方微信签名失败: {exc}", file=sys.stderr)
        sys.exit(1)


def cmd_health(args):
    explicit_root = getattr(args, "data_root", "") or ""
    target_cfg = (
        resolve_unified_data_root(explicit_data_root=explicit_root) / "config.json"
        if explicit_root
        else resolve_default_config_path()
    )
    port_arg = getattr(args, "port", 0) or None
    health = build_health_object(
        config_path=target_cfg,
        service_port=port_arg,
    )
    if getattr(args, "json", False):
        print(json.dumps(health, ensure_ascii=False, indent=2))
        return
    summary = health["summary"]
    print(f"[{summary['state'].upper()}] {summary['title']}")
    for name in ("wechat", "key", "permissions", "service", "sync", "signing"):
        dim = health[name]
        print(f"  - [{dim['state']}] {dim['title']} ({dim['checked_at']})")


def cmd_switch_account(args):
    target_wxid = str(getattr(args, "wxid", "") or "").strip()
    as_json = bool(getattr(args, "json", False))
    explicit_root = getattr(args, "data_root", "") or ""
    target_cfg = (
        resolve_unified_data_root(explicit_data_root=explicit_root) / "config.json"
        if explicit_root
        else resolve_default_config_path()
    )
    try:
        mgr = AccountManager(
            config_path=target_cfg,
            base_decrypted_dir=target_cfg.parent / "decrypted",
            base_exports_dir=target_cfg.parent / "exports",
            read_only=False,
        )
        switched = mgr.switch_account(target_wxid, manual=True)
        if as_json:
            print(json.dumps({"status": "ok", "account": switched}, ensure_ascii=False))
        else:
            print(f"[+] 已切换当前查看账号为: {switched.get('display_name', target_wxid)}")
    except Exception as exc:
        info = explain("ACCOUNT_MISMATCH", {})
        if as_json:
            print(json.dumps({"status": "error", "code": "SWITCH_FAILED", "error": str(exc), **info}, ensure_ascii=False))
        else:
            print(f"[-] 切换账号未成功：{exc}", file=sys.stderr)
        raise SystemExit(1)


def cmd_heal_data_root(args):
    res = heal_data_root()
    if getattr(args, "json", False):
        print(json.dumps({"status": "ok" if res.get("healed") else "not_found", **res}, ensure_ascii=False))
    else:
        if res.get("healed"):
            print(f"[+] 数据路径已自动找回: {res.get('data_root')}")
        else:
            print("[-] 未找到可恢复的历史数据目录", file=sys.stderr)
            raise SystemExit(1)


def cmd_export_diagnostics(args):
    out_dir_raw = str(getattr(args, "out_dir", "") or "").strip()
    explicit_root = str(getattr(args, "data_root", "") or "").strip()
    target_cfg = (
        resolve_unified_data_root(explicit_data_root=explicit_root) / "config.json"
        if explicit_root
        else resolve_default_config_path()
    )
    out_dir_path = Path(out_dir_raw).expanduser() if out_dir_raw else None
    res = export_diagnostic_bundle(
        out_dir=out_dir_path,
        config_path=target_cfg,
    )
    if getattr(args, "json", False):
        print(json.dumps(res, ensure_ascii=False))
    else:
        print(f"[+] 已导出脱敏诊断包（不含钥匙与聊天正文）: {res['zip_path']}")


def main():
    parser = argparse.ArgumentParser(description="微信本地数据自主提取与商业智能中枢 (Local WeChat Extractor)")
    subparsers = parser.add_subparsers(dest="command", help="子命令")

    subparsers.add_parser("status", help="检查数据库及增量变动感知状态")

    p_sync = subparsers.add_parser("sync", help="执行毫秒级增量同步")
    p_sync.add_argument("--force", action="store_true", help="强制重新解密全部数据库")
    p_sync.add_argument("--account", type=str, default="", help="指定同步账号 wxid 或标签")
    p_sync.add_argument("--data-root", type=str, default="", help="显式指定数据根目录")
    p_sync.add_argument("--json", action="store_true", help="输出标准 JSON 格式")

    subparsers.add_parser("decrypt", help="全量重新解密全部数据库")

    p_sess = subparsers.add_parser("sessions", help="列出最近活跃会话")
    p_sess.add_argument("--limit", type=int, default=20, help="显示数量上限 (默认 20)")
    p_sess.add_argument("--filter", type=str, default="", help="过滤名称关键词")

    p_search = subparsers.add_parser("search", help="全文关键词搜索")
    p_search.add_argument("query", type=str, help="搜索词")
    p_search.add_argument("--limit", type=int, default=20, help="最多返回条数")

    p_exp = subparsers.add_parser("export", help="导出聊天记录")
    p_exp.add_argument("session", type=str, help="会话对象昵称、备注或 wxid")
    p_exp.add_argument("--format", choices=["html", "md", "json", "csv", "txt", "xlsx"], default="html", help="导出格式")
    p_exp.add_argument("--limit", type=int, default=0, help="导出条数上限 (0 为全量)")

    p_crm = subparsers.add_parser("crm", help="生成重点商业客户 360° 全景画像档案")
    p_crm.add_argument("contact", type=str, help="联系人备注或昵称")

    p_intel = subparsers.add_parser("intel", help="提炼群聊商业情报与商机日报")
    p_intel.add_argument("group", type=str, help="群聊名称")
    p_intel.add_argument("--limit", type=int, default=500, help="扫描消息条数 (默认 500)")

    subparsers.add_parser("knowledge", help="归档微信收藏夹知识库")

    subparsers.add_parser("mcp", help="启动本地 Model Context Protocol (MCP) stdio 服务")

    p_kchk = subparsers.add_parser("key-check", help="检查本机微信环境与数据库密钥就绪状态（纯只读）")
    p_kchk.add_argument("--json", action="store_true", help="输出标准 JSON 格式")

    p_kset = subparsers.add_parser("key-setup", help="获取或导入本机微信数据库密钥并自动触发同步解密")
    p_kset.add_argument(
        "--mode",
        choices=["auto", "wxkey", "wxkey_41", "wxkey_42", "lldb_42", "lldb", "scan", "cache", "manual"],
        default="auto",
        help="获取模式: auto=按微信版本默认路由, wxkey=免关SIP影子副本自动选路(4.1.10+走wxkey_41/4.2+走wxkey_42,不改原版微信), wxkey_41/wxkey_42=指定档位, lldb_42=4.2+临时重签秒还原, lldb=4.1.10+重登捕获, scan=旧版扫描, cache=导入缓存, manual=手动输入",
    )
    p_kset.add_argument("--wxid", type=str, default="", help="指定目标微信账号目录名 (默认自动选择最近活跃账号)")
    p_kset.add_argument("--key-stdin", action="store_true", help="在 manual 模式下从标准输入读取 64 位十六进制密钥")
    p_kset.add_argument("--no-sync", action="store_true", help="仅写入 config.json，跳过自动同步解密")
    p_kset.add_argument("--timeout", type=int, default=300, help="lldb 登录捕获等待超时秒数 (默认 300)")
    p_kset.add_argument("--status-file", type=str, default="", help="实时向导阶段状态 JSON 输出文件路径")
    p_kset.add_argument("--json", action="store_true", help="输出标准 JSON 格式结果")

    p_kres = subparsers.add_parser("key-restore-wechat", help="从官方备份立即还原 WeChat.app 正版签名并校验 TeamIdentifier=5A4RE8SF68")
    p_kres.add_argument("--json", action="store_true", help="输出标准 JSON 格式结果")

    p_hlth = subparsers.add_parser("health", help="输出统一健康状态对象与顶部状态条（纯只读）")
    p_hlth.add_argument("--data-root", type=str, default="", help="显式指定数据根目录")
    p_hlth.add_argument("--port", type=int, default=0, help="当前桌面端服务端口")
    p_hlth.add_argument("--json", action="store_true", help="输出标准 JSON 格式")

    p_sw = subparsers.add_parser("switch-account", help="切换工作台当前查看的微信账号（不触碰微信客户端）")
    p_sw.add_argument("--wxid", type=str, required=True, help="目标账号 wxid 或名称")
    p_sw.add_argument("--data-root", type=str, default="", help="显式指定数据根目录")
    p_sw.add_argument("--json", action="store_true", help="输出标准 JSON 格式")

    p_heal = subparsers.add_parser("heal-data-root", help="按三处候选自动找回数据根目录并保存路径")
    p_heal.add_argument("--json", action="store_true", help="输出标准 JSON 格式")

    p_diag = subparsers.add_parser("export-diagnostics", help="一键导出脱敏排障诊断包（不含钥匙与聊天正文）")
    p_diag.add_argument("--out-dir", type=str, default="", help="指定诊断压缩包输出目录（默认桌面）")
    p_diag.add_argument("--data-root", type=str, default="", help="显式指定数据根目录")
    p_diag.add_argument("--json", action="store_true", help="输出标准 JSON 格式")

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(1)

    cmd_map = {
        "status": cmd_status,
        "sync": cmd_sync,
        "decrypt": cmd_decrypt,
        "sessions": cmd_sessions,
        "search": cmd_search,
        "export": cmd_export,
        "crm": cmd_crm,
        "intel": cmd_intel,
        "knowledge": cmd_knowledge,
        "mcp": cmd_mcp,
        "key-check": cmd_key_check,
        "key-setup": cmd_key_setup,
        "key-restore-wechat": cmd_key_restore_wechat,
        "health": cmd_health,
        "switch-account": cmd_switch_account,
        "heal-data-root": cmd_heal_data_root,
        "export-diagnostics": cmd_export_diagnostics,
    }

    cmd_map[args.command](args)


if __name__ == "__main__":
    main()
