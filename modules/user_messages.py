#!/usr/bin/env python3
"""
统一错误码 → 人话文案与一步动作映射表 (user_messages)

规范约束（docs/故障态与引导规范.md 第六、七章）：
1. 唯一入口 `explain(code, ctx) -> {code, fault_id, level, title, detail, actions, why}`；
2. 句式：`发生了什么` + `现在点哪个`，主文案简短直白、安心无恐吓；
3. 严禁出现原始技术词（签名、lldb、SIP、影子副本、独立副本、临时副本、钥匙串、Keychain、解密、HMAC、
   TeamIdentifier、SQLCipher、cdhash、TCC、注入、破解、PBKDF2、csrutil）及禁用词（异常、错误码、
   失败原因：、请联系管理员、Traceback、EPERM、null、undefined）；
   F1 失配说明按规范第五节使用「新版换了签名」；
4. 按钮命名统一为「动词 + 对象」，禁止单独写「确定」，禁止把「重试」当唯一按钮。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

PRIVACY_FDA_URL = "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"
STORAGE_SETTINGS_URL = "x-apple.systempreferences:com.apple.settings.Storage"
SOFTWARE_UPDATE_URL = "x-apple.systempreferences:com.apple.Software-Update-Settings.extension"
WECHAT_DOWNLOAD_URL = "https://weixin.qq.com/"

# 标准错误码全集（新增错误码必须同步登记于此表）
KNOWN_ERROR_CODES = frozenset(
    {
        "FDA_DENIED",
        "FDA_MISMATCH",
        "FDA_TIMEOUT",
        "ACCOUNT_MISMATCH",
        "NO_WECHAT_LOGIN",
        "KEY_ABSENT",
        "KEY_PARTIAL",
        "SHADOW_ATTACH_FAILED",
        "SHADOW_TIMEOUT",
        "SHADOW_KEY_MISMATCH",
        "SIGNATURE_CHANGED",
        "DATA_ROOT_NOT_FOUND",
        "PORT_IN_USE",
        "DB_LOCKED",
        "NO_LLDB",
        "WECHAT_NOT_INSTALLED",
        "WECHAT_OUTDATED",
        "DISK_SPACE_LOW",
        "MACOS_OUTDATED",
        "APP_LOCKED",
        "AI_DISABLED",
        "AI_NOT_CONFIGURED",
        "GENERAL_RETRYABLE",
        "INVALID_ARGUMENT",
        "NOT_FOUND",
        "SCOPE_DENIED",
        "METHOD_NOT_ALLOWED",
        "SERVICE_UNAVAILABLE",
        "AUTH_FAILED",
        "REQUEST_TOO_LARGE",
        "UNSUPPORTED_MEDIA_TYPE",
        "SYNC_FAILED",
    }
)

_CODE_ALIASES: Dict[str, str] = {
    "PERMISSION_DENIED": "FDA_DENIED",
    "FDA_PERMISSION_STALE": "FDA_DENIED",
    "NO_ACCOUNT_DB": "NO_WECHAT_LOGIN",
    "CAPTURE_TIMEOUT": "SHADOW_TIMEOUT",
    "HMAC_MISMATCH": "SHADOW_KEY_MISMATCH",
    "SIGNATURE_TAMPERED": "SIGNATURE_CHANGED",
    "WXKEY_SETUP_FAILED": "SHADOW_ATTACH_FAILED",
    "SHADOW_PREPARE_TIMEOUT": "SHADOW_ATTACH_FAILED",
    "SETUP_42_FAILED": "SHADOW_ATTACH_FAILED",
}

_ACTION_KINDS = {
    "open_fda_settings": "open_settings",
    "open_storage_settings": "open_settings",
    "open_software_update": "open_settings",
    "install_clt": "open_settings",
    "open_wechat": "open_wechat",
    "switch_to_logged_in": "switch_account",
    "heal_data_root": "repair_data_root",
    "open_key_wizard": "get_key",
    "open_key_wizard_refetch": "get_key",
    "recheck": "retry",
    "retry_capture": "retry",
    "retry_sync_30s": "retry",
    "export_diagnostics": "export_diagnostics",
    "none": "none",
}


def contract_actions(actions: List[Dict[str, Any]], *, wxid: str = "") -> List[Dict[str, Any]]:
    result = []
    for action in actions:
        kind = _ACTION_KINDS.get(action["id"])
        if not kind:
            continue
        item = {"kind": kind, "label": action["label"], "primary": action["primary"]}
        if action.get("url"):
            item["url"] = action["url"]
        if wxid and kind in ("switch_account", "get_key"):
            item["wxid"] = wxid
        result.append(item)
    return result


def normalize_error_code(code: Optional[str]) -> str:
    raw = str(code or "").strip().upper()
    if not raw:
        return ""
    return _CODE_ALIASES.get(raw, raw)


def _action(
    action_id: str,
    label: str,
    primary: bool = False,
    url: str = "",
    consequence: str = "",
) -> Dict[str, Any]:
    item: Dict[str, Any] = {
        "id": action_id,
        "label": label,
        "primary": bool(primary),
    }
    if url:
        item["url"] = url
    if consequence:
        item["consequence"] = consequence
    return item


def explain(code: Optional[str], ctx: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """将内部错误码与上下文转换为面向普通用户的一句人话标题、安心说明与直达按钮。"""
    context = dict(ctx or {})
    norm = normalize_error_code(code)

    if norm == "FDA_MISMATCH":
        denied = explain("FDA_DENIED")
        return {
            **denied,
            "code": "FDA_MISMATCH",
            "detail": (
                "新版换了签名，系统把旧的授权作废了，原来的数据不受影响。"
                "先在列表里删掉旧的「微信数据工作台」，再把新的拖进去。"
            ),
            "actions": [denied["actions"][0], _action("none", "稍后")],
        }

    if norm == "FDA_DENIED":
        fda_status = str(context.get("fda_status") or "").strip().lower()
        is_first_time = fda_status == "unauthorized" and not bool(context.get("stale_after_upgrade"))
        if is_first_time:
            return {
                "code": "FDA_DENIED",
                "fault_id": "F1",
                "level": "error",
                "title": "尚未开启完全磁盘访问权限",
                "detail": "开启开关后即可只读查看本机聊天记录，原来的数据不受影响。",
                "actions": [
                    _action("open_fda_settings", "去开启完全磁盘访问", primary=True, url=PRIVACY_FDA_URL),
                    _action("dismiss", "稍后处理"),
                ],
                "why": [
                    "苹果系统默认保护微信数据文件夹，需要你本人打开开关放行。",
                    "本工具只读取本地记录，不会修改、上传或删除任何数据。",
                ],
            }
        return {
            "code": "FDA_DENIED",
            "fault_id": "F1",
            "level": "error",
            "title": "权限失效了，需要重新授权一次",
            "detail": "换新版本后旧授权失效了，重新打开开关即可，原来的数据不受影响。",
            "actions": [
                _action("open_fda_settings", "去开启完全磁盘访问", primary=True, url=PRIVACY_FDA_URL),
                _action("dismiss", "稍后处理"),
            ],
            "why": [
                "安装新版本后系统需要重新确认一次读取权限。",
                "若列表里已有旧的「微信数据工作台」，先点「−」删掉再拖入新版即可。",
            ],
        }

    if norm == "FDA_TIMEOUT":
        return {
            "code": "FDA_TIMEOUT",
            "fault_id": "F1",
            "level": "warn",
            "title": "还没检测到权限生效",
            "detail": "请确认已在系统设置里打开开关，点右侧按钮立即重新检测。",
            "actions": [
                _action("recheck", "重新检测权限", primary=True),
                _action("open_fda_settings", "打开完全磁盘访问设置", url=PRIVACY_FDA_URL),
                _action("export_diagnostics", "导出诊断包"),
            ],
            "why": [
                "如果列表里留着旧版「微信数据工作台」，需先点「−」删掉再拖新的进去。",
            ],
        }

    if norm == "ACCOUNT_MISMATCH":
        active_name = str(context.get("active_nickname") or "").strip()
        logged_name = str(context.get("logged_in_nickname") or "").strip()
        stop_label = str(context.get("active_stop_label") or "").strip()
        if active_name and logged_name:
            stop_clause = f"，数据停在{stop_label}" if stop_label else ""
            title = f"当前显示的是{active_name}{stop_clause}；微信现在登的是{logged_name}"
            detail = f"{active_name}在这台电脑上暂时不会有新消息，点右侧按钮可直接切到{logged_name}。"
            btn_label = f"切到{logged_name}"
        else:
            title = "微信现在登的是另一个账号"
            detail = "当前显示的账号暂时不会有新消息，点右侧按钮可直接查看当前登录号的数据。"
            btn_label = "看这个号的数据"
        return {
            "code": "ACCOUNT_MISMATCH",
            "fault_id": "F2",
            "level": "warn",
            "title": title,
            "detail": detail,
            "actions": [
                _action("switch_to_logged_in", btn_label, primary=True),
                _action("ack_mismatch", "知道了"),
            ],
            "why": [
                "微信同一时间只允许一个账号在本机写入，切换账号后另一个账号的数据会停更。",
            ],
        }

    if norm == "NO_WECHAT_LOGIN":
        return {
            "code": "NO_WECHAT_LOGIN",
            "fault_id": "F3",
            "level": "error" if not context.get("has_local_history") else "warn",
            "title": "没有检测到已登录的微信",
            "detail": "请先打开电脑微信并登录账号，登录完成后点右侧重新检测即可。",
            "actions": [
                _action("open_wechat", "打开微信", primary=True),
                _action("recheck", "我已经登好了，重新检测"),
            ],
            "why": [
                "只有电脑微信处于登录状态，新的聊天记录才会写入这台电脑。",
            ],
        }

    if norm == "KEY_ABSENT":
        acct_name = str(context.get("account_nickname") or "").strip()
        target_desc = f"「{acct_name}」" if acct_name else "你的微信号"
        return {
            "code": "KEY_ABSENT",
            "fault_id": "F4",
            "level": "error",
            "title": "还没有钥匙",
            "detail": f"连接一次{target_desc}就能在本地查看记录，全程不会修改官方微信。",
            "actions": [
                _action("open_key_wizard", "获取钥匙", primary=True),
                _action("recheck", "重新检测状态"),
            ],
            "why": [
                "钥匙只保存在你自己的电脑上，绝不上传，也不会改动你的微信数据。",
            ],
        }

    if norm == "KEY_PARTIAL":
        covers = context.get("covers_dbs")
        total = context.get("total_dbs")
        ratio_str = f" {covers}/{total} " if (covers is not None and total) else "部分"
        return {
            "code": "KEY_PARTIAL",
            "fault_id": "F5",
            "level": "warn",
            "title": f"钥匙只覆盖{ratio_str}个库" if ratio_str != "部分" else "钥匙只覆盖部分库",
            "detail": "部分聊天分页可能暂时为空，有空时点右侧按钮补取钥匙即可。",
            "actions": [
                _action(
                    "open_key_wizard_refetch",
                    "补取钥匙",
                    primary=True,
                    consequence="会打开临时微信登录窗口，请在你方便时操作",
                ),
                _action("snooze_partial", "先这样用"),
            ],
            "why": [
                "微信近期新生成的分片库需要重新确认一次连接才能完整读取。",
            ],
        }

    if norm == "SHADOW_ATTACH_FAILED":
        return {
            "code": "SHADOW_ATTACH_FAILED",
            "fault_id": "F9",
            "level": "error",
            "title": "临时微信没能被接管",
            "detail": "临时文件已清理，官方微信完好未动；请点右侧再试一次或导出诊断包。",
            "actions": [
                _action("retry_capture", "重新连接微信", primary=True),
                _action("export_diagnostics", "导出诊断"),
            ],
            "why": [
                "系统确认框可能尚未通过，或临时微信窗口启动过慢。",
            ],
        }

    if norm == "SHADOW_TIMEOUT":
        return {
            "code": "SHADOW_TIMEOUT",
            "fault_id": "F9",
            "level": "error",
            "title": "300 秒内没等到进入微信",
            "detail": "不是你的操作问题。临时文件已清理，官方微信已重新打开，原版未改动。",
            "actions": [
                _action("retry_capture", "再试一次连接", primary=True),
                _action("export_diagnostics", "导出诊断"),
                _action("show_reasons", "看可能的原因"),
            ],
            "why": [
                "弹出的临时微信窗口可能被其他窗口挡住了",
                "可能还没点临时微信里的绿色「进入微信」按钮",
                "手机微信上可能弹出了登录确认但尚未点击",
                "电脑微信刚刚升级过版本",
            ],
        }

    if norm == "SHADOW_KEY_MISMATCH":
        cand_count = context.get("candidate_count")
        prefix = f"抓到了 {int(cand_count)} 把候选，但" if cand_count else "抓到了钥匙，但"
        return {
            "code": "SHADOW_KEY_MISMATCH",
            "fault_id": "F9",
            "level": "error",
            "title": f"{prefix}打不开这个账号的库",
            "detail": "可能登录了另一个微信号。临时文件已清理，官方微信已重新打开，原版未改动。",
            "actions": [
                _action("show_reasons", "看可能的原因", primary=True),
                _action("retry_capture", "核对账号后再试"),
                _action("export_diagnostics", "导出诊断"),
            ],
            "why": [
                "临时微信窗口里登录的微信号与所选微信号不是同一个",
                "所选微信号在这台电脑上还没有本地聊天记录",
                "电脑微信刚升级过，建议先在官方微信正常收发一条消息后再试",
            ],
        }

    if norm == "SIGNATURE_CHANGED":
        has_backup = bool(context.get("has_official_backup"))
        actions: List[Dict[str, Any]] = []
        if has_backup:
            actions.append(_action("restore_official_wechat", "恢复官方正版微信", primary=True))
            actions.append(_action("open_wechat_download", "查看详情与官网下载", url=WECHAT_DOWNLOAD_URL))
        else:
            actions.append(_action("open_wechat_download", "前往官网重装正版微信", primary=True, url=WECHAT_DOWNLOAD_URL))
            actions.append(_action("recheck", "重装好了，重新检测"))
        return {
            "code": "SIGNATURE_CHANGED",
            "fault_id": "F1",
            "level": "error",
            "title": "检测到当前微信不是腾讯官方原版，已拦截",
            "detail": "为保护你的微信号安全已暂停操作，重装官方正版微信即可（聊天记录不会丢）。",
            "actions": actions,
            "why": [
                "电脑上的微信曾被其他第三方插件或工具改动过。",
                "重装官方微信不会影响电脑里已保存的本地聊天记录。",
            ],
        }

    if norm == "DATA_ROOT_NOT_FOUND":
        return {
            "code": "DATA_ROOT_NOT_FOUND",
            "fault_id": "F10",
            "level": "error",
            "title": "找不到你的数据位置",
            "detail": "同步没成功，点右侧按钮会自动找回你的本地记录目录（数据没有丢失）。",
            "actions": [
                _action("heal_data_root", "一键修复数据路径", primary=True),
                _action("export_diagnostics", "导出诊断"),
            ],
            "why": [
                "本地配置目录可能移动过，或外置存储盘尚未挂载就绪。",
            ],
        }

    if norm == "PORT_IN_USE":
        return {
            "code": "PORT_IN_USE",
            "fault_id": "",
            "level": "warn",
            "title": "端口被别的程序占了",
            "detail": "本地服务端口正忙，点击右侧可立即切换到空闲端口继续使用。",
            "actions": [
                _action("switch_port", "换一个端口", primary=True),
                _action("export_diagnostics", "导出诊断"),
            ],
            "why": [
                "电脑上另一个程序正好占用了同一本地端口。",
            ],
        }

    if norm == "DB_LOCKED":
        return {
            "code": "DB_LOCKED",
            "fault_id": "",
            "level": "warn",
            "title": "微信正在写数据，稍等再同步",
            "detail": "微信此刻正在保存新消息，等 30 秒再同步即可，数据完好无损。",
            "actions": [
                _action("retry_sync_30s", "30 秒后重试同步", primary=True),
                _action("dismiss", "稍后手动同步"),
            ],
            "why": [
                "微信高频写入消息瞬间文件正忙，稍等几秒即可正常读取。",
            ],
        }

    if norm == "NO_LLDB":
        return {
            "code": "NO_LLDB",
            "fault_id": "",
            "level": "error",
            "title": "还缺少一项苹果官方基础组件",
            "detail": "点右侧按钮安装苹果系统自带的辅助组件，装完会自动变绿继续。",
            "actions": [
                _action("install_clt", "安装苹果官方组件", primary=True, url=SOFTWARE_UPDATE_URL),
                _action("recheck", "装好了，重新检测"),
            ],
            "why": [
                "首次连接微信需要用到苹果系统自带的官方辅助工具。",
            ],
        }

    if norm == "WECHAT_NOT_INSTALLED":
        return {
            "code": "WECHAT_NOT_INSTALLED",
            "fault_id": "F3",
            "level": "error",
            "title": "还没有安装电脑版微信",
            "detail": "请先安装官方 Mac 版微信并扫码登录一次，再回来点重新检测。",
            "actions": [
                _action("open_wechat_download", "前往官网下载微信", primary=True, url=WECHAT_DOWNLOAD_URL),
                _action("recheck", "装好了，重新检测"),
            ],
            "why": [
                "本工具只读取电脑版微信保存在本地的聊天记录。",
            ],
        }

    if norm == "WECHAT_OUTDATED":
        return {
            "code": "WECHAT_OUTDATED",
            "fault_id": "",
            "level": "error",
            "title": "电脑微信版本过旧，需先更新",
            "detail": "请把电脑版微信更新到 4.0 及以上版本并登录一次，聊天记录不会丢失。",
            "actions": [
                _action("open_wechat_download", "前往官网更新微信", primary=True, url=WECHAT_DOWNLOAD_URL),
                _action("recheck", "更新好了，重新检测"),
            ],
            "why": [
                "新版工作台仅支持 Mac 微信 4.0 及以上的数据格式。",
            ],
        }

    if norm == "DISK_SPACE_LOW":
        req_human = str(context.get("required_human") or "").strip()
        hint = f"建议至少留出 {req_human} 可用空间，" if req_human else ""
        return {
            "code": "DISK_SPACE_LOW",
            "fault_id": "",
            "level": "error",
            "title": "电脑剩余空间不足",
            "detail": f"{hint}清空废纸篓或整理下载文件夹后再点重新检测即可。",
            "actions": [
                _action("open_storage_settings", "打开储存空间清理", primary=True, url=STORAGE_SETTINGS_URL),
                _action("recheck", "清理好了，重新检测"),
            ],
            "why": [
                "整理本地聊天记录需要留出少量安全余量空间。",
            ],
        }

    if norm == "MACOS_OUTDATED":
        return {
            "code": "MACOS_OUTDATED",
            "fault_id": "",
            "level": "error",
            "title": "电脑系统版本需要升级",
            "detail": "需要 macOS 11.0 或更高版本，请在系统设置中升级系统后再使用。",
            "actions": [
                _action("open_software_update", "打开软件更新", primary=True, url=SOFTWARE_UPDATE_URL),
                _action("recheck", "重新检测环境"),
            ],
            "why": [
                "当前 macOS 版本低于最低运行要求（macOS 11.0）。",
            ],
        }

    if norm == "AI_NOT_CONFIGURED":
        return {
            "code": "AI_NOT_CONFIGURED",
            "fault_id": "",
            "level": "warn",
            "title": "AI 问答需要在设置里填你自己的 AI 接口",
            "detail": "也可以用 Workbuddy/Claude 等 Agent 通过本机接口直接读取",
            "actions": [],
            "why": [
                "这台电脑上还没有可用的 AI 接口密钥，工作台不会替你调用任何外部 AI。",
            ],
        }

    titles = {
        "APP_LOCKED": "工作台已锁定，请先解锁",
        "AI_DISABLED": "AI 功能默认关闭",
        "INVALID_ARGUMENT": "请检查这一步填写的内容",
        "NOT_FOUND": "没有找到你要查看的内容",
        "SCOPE_DENIED": "请在微信数据工作台里完成这一步",
        "METHOD_NOT_ALLOWED": "请从工作台页面重试",
        "SERVICE_UNAVAILABLE": "本地服务暂未就绪，请重新检测",
        "AUTH_FAILED": "验证未通过，请重新解锁",
        "REQUEST_TOO_LARGE": "内容太多，请缩短后再试",
        "UNSUPPORTED_MEDIA_TYPE": "这一步暂不支持当前格式",
        "SYNC_FAILED": "这次同步没完成，可以导出诊断",
    }
    if norm in titles:
        actions = (
            [_action("export_diagnostics", "导出诊断", primary=True)]
            if norm == "SYNC_FAILED"
            else [_action("recheck", "重新检测状态", primary=True)]
            if norm == "SERVICE_UNAVAILABLE"
            else []
        )
        return {"code": norm, "fault_id": "", "level": "error", "title": titles[norm], "detail": "", "actions": actions, "why": []}

    return {
        "code": "GENERAL_RETRYABLE",
        "fault_id": "",
        "level": "warn",
        "title": "出了点问题，可以导出诊断发给我们",
        "detail": "你的微信和本地聊天记录完好未动，请点右侧按钮重新检测或导出诊断。",
        "actions": [
            _action("recheck", "重新检测状态", primary=True),
            _action("export_diagnostics", "导出诊断"),
        ],
        "why": [
            "可能是系统权限确认框尚未点击，或微信正在后台启动中。",
        ],
    }
