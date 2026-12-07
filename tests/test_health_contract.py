import ast
import json
import os
import pwd
import socket
import sys
import threading
from contextlib import closing
from datetime import datetime
from pathlib import Path
from http.client import HTTPConnection

import pytest

from modules import health_service, key_manager
from modules.account_manager import AccountManager, InMemoryKeychainBackend
from modules.data_paths import DATA_POINTER_FILENAME, default_app_support_dir
from modules.health import collect_health
from modules.user_messages import KNOWN_ERROR_CODES, PRIVACY_FDA_URL, explain
from tests.test_multi_account_switch import encrypt_sqlite_to_sqlcipher4
from web import server

ALPHA = "wxid_alpha_1001"
BETA = "wxid_beta_2002"
DIMENSIONS = ("wechat", "key", "permissions", "service", "sync", "signing")
ACTION_KINDS = {
    "open_settings", "open_wechat", "switch_account", "repair_data_root",
    "get_key", "retry", "export_diagnostics", "none",
}


@pytest.fixture
def settings(tmp_path, monkeypatch):
    for name in (
        "WECHAT_CONFIG_PATH", "WECHAT_WORKBENCH_DATA_DIR", "WECHAT_DECRYPTED_DIR",
        "WECHAT_EXPORTS_DIR", "WECHAT_WORKBENCH_STATE_DB", "WECHAT_WORKBENCH_PORT",
        "WECHAT_SKIP_LEGACY_DEV_PROBE",
    ):
        monkeypatch.delenv(name, raising=False)
    home = tmp_path / "home"
    for name in ("HOME", "WECHAT_REAL_USER_HOME", "CFFIXED_USER_HOME"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setattr(server, "PROJECT_ROOT", tmp_path / "checkout")
    monkeypatch.setenv("WECHAT_KEY_OFFLINE_ONLY", "1")
    probe = tmp_path / "fda"
    probe.mkdir()
    monkeypatch.setenv("WECHAT_WORKBENCH_FDA_PROBE_PATH", str(probe))
    app = {"installed": True, "version": "4.2.0", "signature_valid": True}
    monkeypatch.setattr(health_service, "inspect_wechat_app", lambda: app)
    monkeypatch.setattr(health_service, "check_lldb_status",
                        lambda: {"lldb_ready": True, "devtools_enabled": True})
    support = default_app_support_dir()
    support.mkdir(parents=True)
    return probe, support / "env.json"


def shell_env(path, root, changed=False):
    path.write_text(json.dumps({
        "data_root": str(root), "port": 28765, "version": "2.2.3",
        "signing": {"team_id": "TEST", "cdhash": "abcd", "changed_since_last_run": changed},
        "written_at": datetime.now().astimezone().isoformat(),
    }))
    return path.read_bytes()


@pytest.fixture
def http(tmp_path, monkeypatch):
    instances = []

    def boot(root, backend=None):
        api = server.WeChatAPIServer(
            config_path=root / "config.json", keychain_backend=backend,
            state_db_path=tmp_path / "state.sqlite",
        )
        monkeypatch.setattr(server, "API_INSTANCE", api)
        listener = server.ThreadingHTTPServer(("127.0.0.1", 0), server.WeChatRequestHandler)
        thread = threading.Thread(target=listener.serve_forever, daemon=True)
        thread.start()
        instances.append((api, listener, thread))

        def request(path, method="GET", payload=None):
            with closing(HTTPConnection("127.0.0.1", listener.server_port, timeout=5)) as conn:
                headers = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{listener.server_port}"}
                body = payload if isinstance(payload, str) else json.dumps(payload or {})
                conn.request(method, path, body=body if method == "POST" else None, headers=headers)
                resp = conn.getresponse()
                text = resp.read().decode()
                assert not any(token in text for token in ("Traceback", "EPERM", "errno"))
                return resp.status, json.loads(text)

        return api, request

    yield boot
    for api, listener, thread in instances:
        listener.shutdown()
        listener.server_close()
        thread.join(timeout=3)
        if api._repair_sync_thread:
            api._repair_sync_thread.join(timeout=5)


@pytest.mark.parametrize("mode,changed,expected,code", [
    (0o700, False, "ok", ""),
    (0, False, "missing", "FDA_DENIED"),
    (0, True, "mismatch", "FDA_MISMATCH"),
])
def test_health_fda_contract_through_no_arg_and_http(tmp_path, settings, http, mode, changed, expected, code):
    probe, config = settings
    root = tmp_path / "configured-data"
    original = shell_env(config, root, changed)
    probe.chmod(mode)
    try:
        before = sorted(str(path.relative_to(tmp_path)) for path in tmp_path.rglob("*"))
        local = collect_health()
        after = sorted(str(path.relative_to(tmp_path)) for path in tmp_path.rglob("*"))
        assert before == after
        assert not root.exists()
        assert config.read_bytes() == original
        assert local["data_root"] == str(root)
        assert local["permissions"]["fda_state"] == expected

        _, request = http(root)
        status, health = request("/api/health")
        assert status == 200
        assert health["version"] == "2.2.3"
        for name in DIMENSIONS:
            dimension = health[name]
            assert dimension["state"] in {"ok", "warn", "error", "unknown"}
            assert datetime.fromisoformat(dimension["checked_at"]).utcoffset() is not None
            assert all(action["kind"] in ACTION_KINDS for action in dimension.get("actions", ()))
        assert datetime.fromisoformat(health["summary"]["updated_at"]).utcoffset() is not None
        permissions = health["permissions"]
        assert permissions["fda_state"] == expected
        assert permissions.get("code", "") == code
        if code:
            assert permissions["actions"][0]["kind"] == "open_settings"
        if changed:
            assert permissions["state"] == "error"
            assert health["signing"]["state"] == "warn"
            assert health["signing"]["title"] == "签名变化，需重新授权"
            assert "新版换了签名，系统把旧的授权作废了，原来的数据不受影响" in permissions["detail"]
            assert "先在列表里删掉旧的「微信数据工作台」，再把新的拖进去" in permissions["detail"]
            assert permissions["actions"][1:] == [{"kind": "none", "label": "稍后", "primary": False}]
            probe.chmod(0o700)
            _, restored = request("/api/health")
            assert restored["permissions"]["fda_state"] == "ok"
            assert restored["signing"]["state"] == "ok"
            assert restored["signing"]["changed_since_last_run"] is True
        assert config.read_bytes() == original
    finally:
        probe.chmod(0o700)


def configured_account(root, keychain, wxid, source):
    manager = AccountManager(config_path=root / "config.json", keychain_backend=keychain)
    key = "34" * 32
    salt = bytes.fromhex("ab" * 16)
    encrypt_sqlite_to_sqlcipher4(
        source / wxid / "db_storage" / "session" / "session.db", key, salt,
        lambda conn: conn.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY)"),
    )
    manager.upsert_account_credentials(wxid=wxid, db_path=str(source), decrypt_key=key)
    return manager


def test_missing_root_returns_contract_error_and_repair_syncs(tmp_path, settings, http):
    _, config = settings
    missing = tmp_path / "missing-root"
    original = shell_env(config, missing)
    keychain = InMemoryKeychainBackend()
    api, request = http(missing, keychain)
    assert request("/api/health")[1]["sync"]["code"] == "DATA_ROOT_NOT_FOUND"
    status, error = request("/api/sync", "POST")
    assert status == 404
    assert error["error"]["code"] == "DATA_ROOT_NOT_FOUND"
    status, _ = request("/api/repair/data_root", "POST")
    assert status == 404

    historical = config.parents[3] / "local-wechat-extractor"
    configured_account(historical, keychain, ALPHA, tmp_path / "xwechat_files")
    status, repaired = request("/api/repair/data_root", "POST")
    assert status == 200
    assert repaired == {"ok": True, "data_root": str(historical), "sync_started": True}
    api._repair_sync_thread.join(timeout=5)
    assert not api._repair_sync_thread.is_alive()
    health = request("/api/health")[1]
    assert health["data_root"] == str(historical)
    assert health["sync"]["state"] == "ok"
    assert health["key"]["covers_dbs"] == health["key"]["total_dbs"] == 1
    assert datetime.fromisoformat(health["sync"]["last_success_at"]).utcoffset() is not None
    assert health["summary"]["state"] == "ok"
    assert health["summary"]["title"].startswith("已就绪 · 数据更新 ")
    assert config.read_bytes() == original
    assert json.loads(config.with_name(DATA_POINTER_FILENAME).read_text())["data_root"] == str(historical)


def test_suite_blocks_real_user_data_access(tmp_path):
    real_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    live_support = real_home / "Library/Application Support/微信数据工作台"
    live_config = real_home / "Documents/github/local-wechat-extractor/config.json"
    for path in (live_support / "env.json", live_config):
        # Emit the audited operation without opening an actual user file.
        for flags in (os.O_RDONLY, os.O_WRONLY | os.O_CREAT):
            with pytest.raises(BaseException, match="pytest reached a live Workbench path"):
                sys.audit("open", str(path), None, flags)
    assert Path.home() != real_home
    assert Path.cwd().is_relative_to(Path.home().parent)
    assert default_app_support_dir().is_relative_to(Path.home())
    fixture = tmp_path / "env.json"
    fixture.write_text("{}")
    assert fixture.read_text() == "{}"


def test_manually_pinned_account_reports_f2_and_stays_selected(tmp_path, settings, http, monkeypatch):
    _, config = settings
    root, source = tmp_path / "data", tmp_path / "xwechat_files"
    shell_env(config, root)
    keychain = InMemoryKeychainBackend()
    manager = configured_account(root, keychain, ALPHA, source)
    configured_account(root, keychain, BETA, source)
    api, request = http(root, keychain)
    login = {"logged_in": True, "logged_in_wxid": BETA, "wxid": BETA, "logged_in_nickname": "小号"}
    monkeypatch.setattr(health_service, "detect_logged_in_wechat_account", lambda **_: login)
    monkeypatch.setattr(server, "detect_logged_in_wechat_account", lambda: login)
    assert api.try_auto_follow_logged_in_account()["followed"] or manager.resolve_account_record()["wxid"] == BETA
    status, _ = request("/api/accounts/switch", "POST", {"wxid": ALPHA})
    assert status == 200
    baseline = (root / "config.json").read_bytes()
    assert manager.load_state()["pinned"] is True
    assert not api.try_auto_follow_logged_in_account()["followed"]
    health = request("/api/health")[1]
    assert health["wechat"]["code"] == "ACCOUNT_MISMATCH"
    assert health["wechat"]["state"] == "warn"
    assert health["wechat"]["actions"][0]["kind"] == "switch_account"
    assert health["wechat"]["actions"][0]["wxid"] == BETA
    assert health["active_account"]["wxid"] == ALPHA
    assert (root / "config.json").read_bytes() == baseline
    assert request("/api/accounts/switch", "POST", {"wxid": BETA})[0] == 200
    assert request("/api/health")[1]["wechat"]["state"] == "ok"


def test_preflight_keeps_entry_gates_and_uses_signature_written_by_shell(tmp_path, settings, http, monkeypatch):
    probe, config = settings
    root = tmp_path / "preflight"
    shell_env(config, root, changed=True)
    probe.chmod(0)
    monkeypatch.setattr(key_manager, "inspect_wechat_app", lambda _: {"installed": False})
    # Inject read-only preflight probes and keep the actual permissions and entry gates.
    monkeypatch.setattr(server, "preflight_check", lambda **kw: key_manager.preflight_check(
        **kw, inspector=lambda _: {"installed": False}, xwechat_root=tmp_path / "xwechat_files",
        user_home=os.environ["WECHAT_REAL_USER_HOME"],
        hw_overrides={"macos_version": "15.0"},
        lldb_override={"lldb_ready": True, "devtools_enabled": False},
    ))
    try:
        _, request = http(root)
        status, preflight = request("/api/preflight")
    finally:
        probe.chmod(0o700)
    assert status == 200
    checks = {check["id"]: check for check in preflight["checks"]}
    assert list(checks) == ["fda", "devtools", "wechat_login", "key", "lldb", "signature"]
    assert all(check["action"]["kind"] in ACTION_KINDS for check in checks.values())
    assert checks["fda"]["code"] == "FDA_MISMATCH"
    assert checks["signature"]["code"] == "FDA_MISMATCH"
    assert checks["signature"]["state"] == "warn"
    assert preflight["entry_gates"]["items"]


def test_open_actions_allow_only_settings_and_official_wechat(tmp_path, settings, http, monkeypatch):
    api, request = http(tmp_path / "actions")
    calls = []
    monkeypatch.delenv("WECHAT_KEY_OFFLINE_ONLY")
    monkeypatch.setattr(server.subprocess, "run", lambda argv, **_: calls.append(argv))
    assert request("/api/actions/open", "POST", {"kind": "open_settings", "url": PRIVACY_FDA_URL}) == (200, {"ok": True})
    assert request("/api/actions/open", "POST", {"kind": "open_wechat", "url": ""}) == (200, {"ok": True})
    for url in ("file:///Applications/Other.app", "https://example.com", PRIVACY_FDA_URL + "&bad=1", ["unhashable"]):
        assert request("/api/actions/open", "POST", {"kind": "open_settings", "url": url})[0] == 400
    assert calls == [["/usr/bin/open", PRIVACY_FDA_URL], ["/usr/bin/open", "-a", "/Applications/WeChat.app"]]


def test_http_error_envelope_preserves_status_and_hides_exception(tmp_path, settings, http, monkeypatch):
    api, request = http(tmp_path / "error-fixture")

    def boom(**_):
        raise PermissionError("Traceback: EPERM errno=1")

    monkeypatch.setattr(api, "build_health_payload", boom)
    status, body = request("/api/health")
    assert status == 500 and body["error"]["code"] == "GENERAL_RETRYABLE"
    status, body = request("/api/agent/ask", "POST", {"question": "离线测试"})
    assert status == 403 and body["error"]["code"] == "AI_DISABLED"
    assert "默认关闭" in body["error"]["title"]
    for path, method, data, expected in (
        ("/api/missing", "GET", None, 404),
        ("/api/missing", "POST", "no JSON", 400),
        ("/api/health", "PUT", None, 501),
        ("/api/health", "OPTIONS", None, 405),
    ):
        status, body = request(path, method, data)
        assert status == expected
        assert set(body) == {"error"}
        assert body["error"]["code"] in KNOWN_ERROR_CODES
        assert body["error"]["title"]
    monkeypatch.setattr(api.auth_store, "is_request_unlocked", lambda _: False)
    status, body = request("/api/health")
    assert status == 423 and body["locked"] is True
    assert body["error"]["code"] == "APP_LOCKED"


def test_server_error_codes_are_registered():
    tree = ast.parse(Path(server.__file__).read_text())
    emitted = set(server.HTTP_ERROR_CODES.values()) | set(server.FDA_ERROR_CODES.values()) | {"GENERAL_RETRYABLE"}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        for key, value in zip(node.keys, node.values):
            if isinstance(key, ast.Constant) and key.value == "code" and isinstance(value, ast.Constant):
                emitted.add(value.value)
    assert emitted <= KNOWN_ERROR_CODES
    for code in emitted:
        assert explain(code)["code"] == code


def test_bind_server_skips_occupied_loopback_port():
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        port = occupied.getsockname()[1]
        with server.bind_server(port) as listener:
            assert listener.server_port in range(port + 1, port + 10)


def test_ai_without_key_gives_clear_guidance_not_generic_error(tmp_path, settings, http, monkeypatch):
    """朋友的电脑没有 AI 密钥：AI 问答不能报“出了点问题”，要说清去设置里填自己的接口，或让 Agent 走本机接口。"""
    from modules import ai_service

    monkeypatch.delenv("WECHAT_AI_RAW_TEST_KEY", raising=False)
    monkeypatch.delenv("WECHAT_AI_KEY", raising=False)
    monkeypatch.setattr(ai_service, "resolve_secret_ref", lambda _ref: "")
    monkeypatch.setattr(ai_service.urllib.request, "urlopen", lambda *a, **k: pytest.fail("不应发起任何外部 AI 请求"))

    api, request = http(tmp_path / "ai-no-key")
    api.state_store.update_settings({"aiEnabled": True})

    for path, payload in (
        ("/api/agent/ask", {"question": "最近谁找过我"}),
        ("/api/ai/test", {}),
    ):
        status, body = request(path, "POST", payload)
        text = json.dumps(body, ensure_ascii=False)
        assert status == 412, (path, status, body)
        assert body["error"]["code"] == "AI_NOT_CONFIGURED"
        assert body["error"]["title"] == "AI 问答需要在设置里填你自己的 AI 接口"
        assert "Workbuddy/Claude" in body["error"]["detail"] and "本机接口" in body["error"]["detail"]
        assert "出了点问题" not in text
        for raw in ("keychain", "RuntimeError", "AINotConfiguredError", "钥匙串", "sub2api"):
            assert raw not in text

    message = explain("AI_NOT_CONFIGURED")
    assert "AI_NOT_CONFIGURED" in KNOWN_ERROR_CODES
    assert message["level"] == "warn" and message["actions"] == []
