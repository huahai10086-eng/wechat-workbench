import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from modules.mcp_server import WeChatMCPServer
from tools.gen_api_doc import PROJECT_ROOT, _http_routes, build_manifest


@pytest.fixture(scope="module")
def manifest():
    return build_manifest()


def test_cli_generates_stable_files_from_source_only(tmp_path):
    source_root = tmp_path / "source"
    for filename in ("modules/mcp_server.py", "web/server.py", "modules/workbench_settings.py"):
        source_file = source_root / filename
        source_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PROJECT_ROOT / filename, source_file)
        with source_file.open("a", encoding="utf-8") as file:
            file.write('\nraise AssertionError("生成清单时运行了源码")\n')

    output_dir = tmp_path / "output"
    command = [
        sys.executable, str(PROJECT_ROOT / "tools/gen_api_doc.py"),
        "--source-root", str(source_root), "--output-dir", str(output_dir),
    ]
    subprocess.run(command, check=True, cwd=tmp_path)
    filenames = ("API.md", "api_manifest.json")
    first = {name: (output_dir / name).read_bytes() for name in filenames}
    subprocess.run(command, check=True, cwd=tmp_path)
    assert first == {name: (output_dir / name).read_bytes() for name in filenames}
    assert first == {name: (PROJECT_ROOT / "docs" / name).read_bytes() for name in filenames}
    assert str(tmp_path).encode() not in first["api_manifest.json"]


@pytest.mark.parametrize(
    ("mode", "read_only", "scope"),
    [("management", False, None), ("readonly", True, None), ("scoped_readonly", True, {"test@chatroom"})],
)
def test_inventory_matches_mcp_tools_list(manifest, mode, read_only, scope):
    # Listing tools only depends on the mode, so leave the runtime uninitialized.
    server = WeChatMCPServer.__new__(WeChatMCPServer)
    server.read_only = read_only
    server.allowed_session_ids = scope
    tools = {tool["name"]: tool for tool in server.get_tools_manifest()}
    documented = {tool["name"]: tool for tool in manifest["mcp_tools"] if mode in tool["modes"]}
    assert set(tools) == set(documented)

    for name, tool in tools.items():
        schema = tool["inputSchema"]
        required = schema.get("required", [])
        doc = documented[name]["modes"][mode]
        assert isinstance(doc["read_only"], bool)
        assert tool["annotations"]["readOnlyHint"] is doc["read_only"]
        assert doc["parameters"] == [
            {"name": key, **schema["properties"][key], "required": key in required}
            for key in sorted(schema["properties"])
        ]
        assert documented[name]["return_structure"]
        assert "_returns" not in tool


def test_read_only_flags_cover_local_side_effects(manifest):
    tools = {tool["name"]: tool for tool in manifest["mcp_tools"]}
    assert tools["wechat_get_word_cloud"]["read_only"] is True
    assert tools["wechat_get_image"]["read_only"] is False
    assert tools["wechat_get_moment_image"]["modes"]["readonly"]["read_only"] is True
    assert tools["wechat_get_moment_image"]["modes"]["management"]["read_only"] is False
    for name in ("wechat_sync_databases", "wechat_get_customer_crm", "wechat_get_group_intel"):
        assert tools[name]["read_only"] is False
        assert set(tools[name]["modes"]) == {"management"}


def test_http_inventory_distinguishes_methods_and_indirect_parameters(manifest):
    routes = {(route["method"], route["path"]): route["parameters"] for route in manifest["http_routes"]}
    assert len(routes) == len(manifest["http_routes"])
    assert not any(method in ("HEAD", "OPTIONS") for method, _ in routes)
    assert routes["GET", "/api/settings"] == []
    assert {"name": "themeMode", "in": "body"} in routes["POST", "/api/settings"]
    assert {"name": "include_marketing", "in": "query"} in routes["GET", "/api/analytics/overview"]
    assert routes["POST", "/api/decrypt"] == []
    assert routes["POST", "/api/sync"] == [{"name": "force", "in": "body"}]
    assert manifest == json.loads((Path(PROJECT_ROOT) / "docs/api_manifest.json").read_text(encoding="utf-8"))


def test_http_inventory_follows_dispatch_from_http_entrypoints(tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    (web / "server.py").write_text(
        '''
class WeChatRequestHandler:
    def do_GET(self):
        self._serve_request(self._get)

    def _serve_request(self, handler):
        handler()

    def _get(self):
        path, params = self._request_parts()
        if path == "/api/example":
            return params.get("query")

    def do_POST(self):
        return self._post()

    def _post(self):
        path, payload = self._request_parts()
        if path == "/api/example":
            return payload.get("name")

    def do_PATCH(self):
        path, payload = self._request_parts()
        if path == "/api/example":
            return payload.get("enabled")

    def _delete(self):
        path, _ = self._request_parts()
        if path == "/api/unregistered":
            return
''',
        encoding="utf-8",
    )

    assert _http_routes(tmp_path) == [
        {"method": "GET", "path": "/api/example", "parameters": [{"name": "query", "in": "query"}]},
        {"method": "PATCH", "path": "/api/example", "parameters": [{"name": "enabled", "in": "body"}]},
        {"method": "POST", "path": "/api/example", "parameters": [{"name": "name", "in": "body"}]},
    ]
