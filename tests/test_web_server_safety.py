import http.client
import io
import importlib.util
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from PIL import Image


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SERVER_PATH = PROJECT_ROOT / "web" / "server.py"
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

SPEC = importlib.util.spec_from_file_location("wechat_web_server", SERVER_PATH)
web_server = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(web_server)


class FakeSyncEngine:
    def check_status(self):
        return []

    def sync(self, force=False):
        return {
            "has_updates": True,
            "synced": ["session.db", "message_0.db"],
            "skipped": ["contact.db"],
            "errors": [],
            "duration_ms": 12.5,
            "timestamp": "2026-09-14 12:00:00",
        }


class FakeParser:
    def get_messages(self, talker, limit=500, offset=0, date_str=None):
        return [
            {
                "create_time": "2026-09-14 12:00:00",
                "sender_name": "测试联系人",
                "is_self": False,
                "type_name": "文本",
                "content": "=FORMULA()",
                "local_id": 1,
                "server_id": "1",
            }
        ]

    def get_contact_display_name(self, talker):
        return "测试联系人"


class FakeMomentsBrowser:
    def __init__(self, media_path):
        self.media_path = media_path

    def get_moments_page(self, limit=50, offset=0, username="", query=""):
        return {
            "moments": [{
                "id": "post-1",
                "media": [{"local_url": "/api/moment_media?post_id=post-1&media_id=media-1"}],
            }],
            "total": 1,
            "offset": offset,
            "limit": limit,
            "has_more": False,
            "parse_errors": 0,
        }

    def resolve_cached_media_path(self, post_id, media_id, post_type=1, media_type=2, md5=""):
        return self.media_path if post_id == "post-1" and media_id == "media-1" else None


class FakeMediaDecoder:
    def decrypt_raw_dat(self, raw):
        return None


class FakeAPI:
    def __init__(self, media_path=None):
        self.my_wxid = "wxid_test"
        self.sync_engine = FakeSyncEngine()
        self.parser = FakeParser()
        self.media_decoder = FakeMediaDecoder()
        self.moments_browser = FakeMomentsBrowser(media_path) if media_path else None

    def refresh_parser(self):
        return None


class WebServerSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_root = Path(self.temp_dir.name)
        self.old_kb_dir = web_server.KB_EXPORTS_DIR
        self.old_exports_dir = web_server.EXPORTS_DIR
        self.old_api = web_server.API_INSTANCE
        web_server.KB_EXPORTS_DIR = self.temp_root / "knowledge"
        web_server.EXPORTS_DIR = self.temp_root / "exports"
        image_path = self.temp_root / "cached.jpg"
        image = Image.new("RGB", (1, 1), (24, 64, 128))
        image.save(image_path, format="JPEG")
        web_server.API_INSTANCE = FakeAPI(image_path)

        self.httpd = web_server.ThreadingHTTPServer(("127.0.0.1", 0), web_server.WeChatRequestHandler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.httpd.server_port

    def tearDown(self):
        self.httpd.shutdown()
        self.thread.join(timeout=3)
        self.httpd.server_close()
        web_server.KB_EXPORTS_DIR = self.old_kb_dir
        web_server.EXPORTS_DIR = self.old_exports_dir
        web_server.API_INSTANCE = self.old_api
        self.temp_dir.cleanup()

    def request(self, method, path, payload=None, headers=None):
        request_headers = dict(headers or {})
        body = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        conn.request(method, path, body=body, headers=request_headers)
        response = conn.getresponse()
        raw = response.read()
        result = (response.status, dict(response.getheaders()), raw)
        conn.close()
        return result

    def local_post_headers(self):
        return {"Origin": f"http://127.0.0.1:{self.port}"}

    def test_only_explicit_static_files_are_served(self):
        status, headers, _ = self.request("GET", "/static/app.js")
        self.assertEqual(status, 200)
        self.assertNotIn("Access-Control-Allow-Origin", headers)

        for path in (
            "/README.md",
            "/config.json",
            "/static/../../README.md",
            "/static/%2e%2e/%2e%2e/README.md",
            "/media/../../README.md",
        ):
            with self.subTest(path=path):
                status, _, _ = self.request("GET", path)
                self.assertEqual(status, 404)

    def test_safe_resolver_rejects_a_symlink_escape(self):
        allowed = self.temp_root / "allowed"
        allowed.mkdir()
        outside = self.temp_root / "outside.txt"
        outside.write_text("not public", encoding="utf-8")
        (allowed / "escaped.txt").symlink_to(outside)
        self.assertIsNone(web_server.resolve_allowed_file(allowed, "escaped.txt"))

    def test_cross_origin_mutation_and_options_are_rejected(self):
        status, headers, _ = self.request(
            "POST",
            "/api/save_to_kb",
            {"title": "不应写入", "content": "x", "type": "crm"},
            {"Origin": "https://example.invalid"},
        )
        self.assertEqual(status, 403)
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        self.assertFalse(web_server.KB_EXPORTS_DIR.exists())

        status, _, _ = self.request(
            "POST",
            "/api/save_to_kb",
            {"title": "不应写入", "content": "x", "type": "crm"},
        )
        self.assertEqual(status, 403)
        self.assertFalse(web_server.KB_EXPORTS_DIR.exists())

        status, headers, _ = self.request("OPTIONS", "/api/status")
        self.assertEqual(status, 405)
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_knowledge_drafts_never_overwrite_an_existing_file(self):
        web_server.KB_EXPORTS_DIR.mkdir(parents=True)
        original = web_server.KB_EXPORTS_DIR / "客户档案.md"
        original.write_text("保留原稿", encoding="utf-8")

        status, _, raw = self.request(
            "POST",
            "/api/save_to_kb",
            {"title": "客户档案", "content": "新草稿", "type": "crm"},
            self.local_post_headers(),
        )
        self.assertEqual(status, 200)
        result = json.loads(raw)
        self.assertEqual(result["file_name"], "客户档案 (1).md")
        self.assertEqual(original.read_text(encoding="utf-8"), "保留原稿")
        self.assertEqual((web_server.KB_EXPORTS_DIR / result["file_name"]).read_text(encoding="utf-8"), "新草稿")

    def test_export_rejects_path_like_format_and_csv_is_safe(self):
        status, _, _ = self.request(
            "POST",
            "/api/export",
            {"talker": "wxid_test", "format": "../../config.json"},
            self.local_post_headers(),
        )
        self.assertEqual(status, 400)
        self.assertFalse(web_server.EXPORTS_DIR.exists())

        status, _, raw = self.request(
            "POST",
            "/api/export",
            {"talker": "wxid_test", "format": "csv"},
            self.local_post_headers(),
        )
        self.assertEqual(status, 200)
        exported = web_server.EXPORTS_DIR / json.loads(raw)["file_name"]
        self.assertTrue(exported.exists())
        self.assertIn("'=FORMULA()", exported.read_text(encoding="utf-8-sig"))

    def test_sync_reports_actual_file_names_not_dictionary_keys(self):
        status, _, raw = self.request(
            "POST", "/api/sync", {}, self.local_post_headers()
        )
        self.assertEqual(status, 200)
        result = json.loads(raw)["result"]
        self.assertEqual(result["synced_count"], 2)
        self.assertEqual(result["files"], ["session.db", "message_0.db"])

    def test_moments_paging_and_local_media_endpoint(self):
        status, _, raw = self.request("GET", "/api/moments?limit=1&offset=0")
        self.assertEqual(status, 200)
        page = json.loads(raw)
        self.assertEqual(page["total"], 1)
        self.assertEqual(page["moments"][0]["media"][0]["local_url"].split("?")[0], "/api/moment_media")

        status, headers, raw = self.request(
            "GET", "/api/moment_media?post_id=post-1&media_id=media-1"
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "image/jpeg")
        self.assertTrue(raw.startswith(b"\xff\xd8"))

        status, _, _ = self.request(
            "GET", "/api/moment_media?post_id=not-cached&media_id=media-1"
        )
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
