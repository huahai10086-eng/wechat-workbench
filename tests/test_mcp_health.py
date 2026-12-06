import json
from datetime import datetime
from unittest.mock import Mock

import pytest

from modules import mcp_server


DIMENSIONS = {"service", "wechat", "active_account", "key", "permissions", "sync"}


@pytest.fixture
def server():
    server = mcp_server.WeChatMCPServer.__new__(mcp_server.WeChatMCPServer)
    server.read_only = True
    server.allowed_session_ids = None
    return server


def test_health_uses_status_provider_and_returns_redacted_contract(server, monkeypatch):
    secret = "9a" * 32
    checked_at = "2026-12-05T13:00:00+00:00"
    wxid = "wxid_FakeAccount"
    nickname = "合成测试账号"
    phone = "13800000000"
    collect = Mock(return_value={
        "version": "2.2.2",
        "data_root": "/Users/private/example",
        "service": {"state": "ok", "checked_at": checked_at, "port": 28766, "pid": 42},
        "wechat": {
            "state": "ok", "checked_at": checked_at,
            "logged_in_wxid": wxid,
            "logged_in_nickname": nickname,
            "accounts_on_disk": [{"wxid": wxid, "nickname": nickname, "alias": phone, "decryptKey": secret}],
        },
        "active_account": {"state": "ok", "wxid": wxid, "nickname": nickname},
        "key": {"state": "ok", "covers_dbs": 8, "total_dbs": 8, "decryptKey": secret},
        "permissions": {"state": "ok", "full_disk_access": True, "developer_tools": False, "fda_state": "ok"},
        "sync": {"state": "warn", "last_error": {"code": "DB_LOCKED", "title": "Traceback: EPERM"}},
        "summary": {"state": "warn", "title": f"检测到 {wxid} {secret}", "updated_at": checked_at},
        "extra_data": {"private": secret},
    })
    monkeypatch.setattr(mcp_server, "_collect_health", collect)
    monkeypatch.setattr(mcp_server, "_explain", None)

    health = server.handle_tool_call("wechat_health", {})

    collect.assert_called_once_with()
    assert set(health) == DIMENSIONS | {"version", "data_root", "summary"}
    assert health["service"] == {"state": "ok", "checked_at": checked_at, "port": 28766, "pid": 42}
    assert health["key"]["covers_dbs"] == 8
    assert health["permissions"]["fda_state"] == "ok"
    assert health["sync"]["last_error"]["code"] == "DB_LOCKED"
    assert health["data_root"] == "/Users/<user>/example"
    for dimension in DIMENSIONS:
        assert datetime.fromisoformat(health[dimension]["checked_at"]).utcoffset() is not None
    encoded = json.dumps(health, ensure_ascii=False)
    for value in (wxid, nickname, phone, secret, "decryptKey", "Traceback", "EPERM", "private"):
        assert value not in encoded


def test_health_fallback_is_unknown_when_a_line_is_unavailable(server, monkeypatch):
    monkeypatch.setattr(mcp_server, "_collect_health", None)

    health = server.handle_tool_call("wechat_health", {})

    assert set(health) == DIMENSIONS | {"version", "data_root", "summary"}
    assert health["summary"]["state"] == "unknown"
    assert health["summary"]["title"] == "检测中"
    assert all(health[dimension]["state"] == "unknown" for dimension in DIMENSIONS)
    tools = {tool["name"]: tool for tool in server.get_tools_manifest()}
    assert tools["wechat_health"]["annotations"]["readOnlyHint"] is True
    schema = tools["wechat_health"]["inputSchema"]
    assert schema["properties"]["account"]["default"] == ""
    assert "account" not in schema.get("required", [])


def test_health_compares_requested_account_without_selecting_or_disclosing_it(server, monkeypatch):
    collect = Mock(return_value={"active_account": {"wxid": "wxid_Current", "nickname": "测试账号"}})
    monkeypatch.setattr(mcp_server, "_collect_health", collect)

    for requested, matches in [(" WXID_CURRENT ", True), ("测试账号", True), ("wxid_Other", False)]:
        health = server.handle_tool_call("wechat_health", {"account": requested})
        assert health["requested_account"] == {"matches_active": matches}
        assert requested.strip().casefold() not in json.dumps(health, ensure_ascii=False).casefold()
    assert all(call.args == () and call.kwargs == {} for call in collect.call_args_list)
    assert "requested_account" not in server.handle_tool_call("wechat_health", {"account": ""})


def test_health_hides_unmapped_sync_error(server, monkeypatch):
    monkeypatch.setattr(mcp_server, "_collect_health", Mock(return_value={"sync": {"last_error": "EPERM"}}))

    health = server.handle_tool_call("wechat_health", {})

    assert health["sync"]["last_error"]["code"] == "GENERAL_RETRYABLE"
    assert "EPERM" not in str(health)


def test_scoped_server_cannot_read_account_health(server, monkeypatch):
    collect = Mock()
    monkeypatch.setattr(mcp_server, "_collect_health", collect)
    server.allowed_session_ids = {"test@chatroom"}

    assert "wechat_health" not in {tool["name"] for tool in server.get_tools_manifest()}
    assert server.handle_tool_call("wechat_health", {})["error"]["code"] == "SCOPE_DENIED"
    collect.assert_not_called()
