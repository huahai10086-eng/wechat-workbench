import io
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from modules import mcp_server


RAW_ERROR = "Traceback: EPERM [errno 1] /Users/private/wechat"


@pytest.fixture
def server(tmp_path):
    return mcp_server.WeChatMCPServer(read_only=True, decrypted_dir=tmp_path / "db")


def test_tool_errors_use_explanation_and_never_return_raw_exception(server, monkeypatch):
    explain = Mock(return_value={"title": "你可以重新开启完全磁盘访问", "detail": "说明", "actions": []})
    monkeypatch.setattr(mcp_server, "_explain", explain)
    monkeypatch.setattr(server, "_resolve_or_create_runtime", Mock(side_effect=PermissionError(RAW_ERROR)))

    result = server.handle_tool_call("wechat_list_sessions", {})

    explain.assert_called_once_with("FDA_DENIED", {})
    assert result == {"error": {"code": "FDA_DENIED", "title": "你可以重新开启完全磁盘访问"}}
    assert RAW_ERROR not in str(result)


def test_stdio_returns_error_content_and_keeps_serving(server, monkeypatch, capsys):
    monkeypatch.setattr(mcp_server, "_explain", None)
    monkeypatch.setattr(server.parser, "list_sessions", Mock(side_effect=RuntimeError(RAW_ERROR)))
    requests = [
        {"id": 1, "method": "tools/call", "params": {"name": "wechat_list_sessions"}},
        {"id": 2, "method": "tools/call", "params": {"name": "wechat_list_sessions", "arguments": [RAW_ERROR]}},
        {"id": 3, "method": "ping"},
    ]
    monkeypatch.setattr(mcp_server.sys, "stdin", io.StringIO("\n".join(map(json.dumps, requests))))
    server.run_stdio()

    output = capsys.readouterr().out
    first, second, third = map(json.loads, output.splitlines())
    for response, code in [(first, "GENERAL_RETRYABLE"), (second, "INVALID_ARGUMENT")]:
        assert response["result"]["isError"] is True
        error = json.loads(response["result"]["content"][0]["text"])
        assert error == {"error": {"code": code, "title": mcp_server._FALLBACK_ERROR_TITLE}}
    assert all(fragment not in output for fragment in ("Traceback", "EPERM", "errno", "/Users/private"))
    assert third == {"jsonrpc": "2.0", "id": 3, "result": {}}


def test_partial_sync_keeps_successful_files_and_replaces_raw_errors(server, monkeypatch):
    parser = Mock()
    sync = Mock(return_value={
        "has_updates": True,
        "synced": ["message_0.db"],
        "errors": [{"db": "message_1.db", "error": RAW_ERROR}],
    })
    monkeypatch.setattr(mcp_server, "_explain", None)
    monkeypatch.setattr(server, "read_only", False)
    monkeypatch.setattr(server, "_resolve_or_create_runtime", Mock(return_value=SimpleNamespace(
        parser=parser, sync_engine=SimpleNamespace(sync=sync),
    )))

    result = server.handle_tool_call("wechat_sync_databases", {})

    parser._ensure_fresh_metadata.assert_called_once()
    assert result["synced"] == ["message_0.db"]
    assert result["errors"] == [{
        "db": "message_1.db",
        "error": {"code": "GENERAL_RETRYABLE", "title": mcp_server._FALLBACK_ERROR_TITLE},
    }]
