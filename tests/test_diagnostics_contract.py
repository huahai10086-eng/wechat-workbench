import json
import re
import stat
import zipfile
from pathlib import Path

from modules import diagnostic_exporter, key_manager
from tests.test_health_contract import http, settings  # pytest fixtures


def test_diagnostic_endpoint_safely_exports_the_current_snapshot(tmp_path, settings, http, monkeypatch):
    _, env_path = settings
    root = tmp_path / "fixture-data"
    exports = root / "exports"
    exports.mkdir(parents=True)
    wxid = "wxid_personal_workbench_91"
    phone = "13812345699"
    secret = "ae" * 65
    message = "这句私聊正文必须从诊断包中省略"
    (root / "config.json").write_text(json.dumps({
        "schemaVersion": 2, "currentAccount": wxid, "accounts": {
            wxid: {"wxid": wxid, "alias": "custom_wechat_88", "decryptKey": secret},
        },
    }))
    (root / "app.log").write_text(
        "\n".join(["INFO 2026-12-05"] * 2001) +
        f"\nWARNING /Users/example/Documents {wxid} {phone} custom_wechat_88 {secret} {message}\n",
    )
    (exports / "keywizard-status.json").write_text(json.dumps({
        "events": [{"phase": "timeout", "message": message, "decryptKey": secret,
                    "error_code": "SHADOW_TIMEOUT", "rollback_confirmed": True}],
    }))
    env_path.write_text(json.dumps({"data_root": str(root), "arbitrary": message}))
    dec_dir = root / "decrypted"
    dec_dir.mkdir()
    (dec_dir / "message_0.db").write_text(message)

    monkeypatch.setattr(diagnostic_exporter, "inspect_wechat_app", lambda: {})
    monkeypatch.setattr(diagnostic_exporter, "check_sip_status", lambda: {})
    monkeypatch.setattr(diagnostic_exporter, "check_lldb_status", lambda: {})
    monkeypatch.setattr(key_manager, "_sysctl_str", lambda name: {"hw.model": "Mac16,1"}.get(name, ""))
    monkeypatch.setattr(diagnostic_exporter, "inspect_hardware_and_os", lambda: key_manager.inspect_hardware_and_os(
        uname_machine="arm64", brand_string="Apple M4", running_under_rosetta=False,
        has_arm64_hw=True, macos_version="15.0",
    ))
    api, request = http(root)
    monkeypatch.setattr(api, "build_health_payload", lambda **_: {
        "data_root": str(root), "version": "2.2.3", "service": {"port": 45765},
        "active_account": {"wxid": wxid, "alias": "custom_wechat_88", "phone": int(phone)},
    })

    status, payload = request("/api/diagnostics/export", "POST", {"out_dir": str(tmp_path / "ignored")})
    assert status == 200 and set(payload) == {"ok", "path"} and payload["ok"] is True
    path = Path(payload["path"])
    assert path.parent == env_path.parents[3] / "Desktop"
    assert re.fullmatch(r"工作台诊断-\d{8}-\d{4}\.zip", path.name)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with zipfile.ZipFile(path) as archive:
        assert set(archive.namelist()) == {"health.json", "app.log", "env.json", "keywizard-status.json", "sysinfo.txt"}
        for name in archive.namelist():
            content = archive.read(name).decode()
            assert re.search(r"[0-9a-fA-F]{64}", content) is None
            for private in (wxid, phone, "custom_wechat_88", "decryptKey", message, "/Users/example"):
                assert private not in content
        health = json.loads(archive.read("health.json"))
        assert health["active_account"] == {"wxid": "wxid***91", "alias": "cust***88", "phone": "1381***99"}
        log = archive.read("app.log").decode()
        assert len(log.splitlines()) == 2000
        assert "/Users/<user>/Documents" in log
        assert "wxid***91" in log and "1381***99" in log
        assert json.loads(archive.read("keywizard-status.json"))["events"][0]["phase"] == "timeout"
        sysinfo = archive.read("sysinfo.txt").decode().splitlines()
        assert "Hardware Model: Mac16,1" in sysinfo
        assert "Architecture: arm64 (arm64=True)" in sysinfo

    _, second = request("/api/diagnostics/export", "POST")
    assert Path(second["path"]) != path and path.exists()
