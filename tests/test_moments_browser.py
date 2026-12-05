import hashlib
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.moments_browser import MomentsBrowser


class FakeParser:
    def get_contact_display_name(self, username):
        return {"wxid_author": "测试作者"}.get(username, username)

    def get_contact_avatar(self, username):
        return ""


class MomentsBrowserTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.decrypted = self.root / "decrypted"
        self.decrypted.mkdir()
        self.wxid_dir = self.root / "wxid"
        (self.wxid_dir / "cache" / "202609" / "Sns" / "Img").mkdir(parents=True)
        self._create_fixture()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _xml(self, post_id, media_id, text, ts):
        return f"""<TimelineObject>
  <id>{post_id}</id>
  <username>wxid_author</username>
  <createTime>{ts}</createTime>
  <contentDesc>{text}</contentDesc>
  <ContentObject>
    <type>2</type>
    <title></title>
    <MediaList><media><type>2</type><id>{media_id}</id>
      <url md5="">https://example.invalid/{media_id}.jpg</url>
      <thumb>https://example.invalid/{media_id}-thumb.jpg</thumb>
    </media></MediaList>
  </ContentObject>
</TimelineObject>"""

    def _create_fixture(self):
        with sqlite3.connect(self.decrypted / "sns.db") as conn:
            conn.execute(
                "CREATE TABLE SnsTimeLine (tid TEXT, user_name TEXT, content TEXT)"
            )
            rows = [
                ("tid-1", "wxid_author", self._xml("post-1", "media-1", "第一条业务线索", 1728000001)),
                ("tid-2", "wxid_author", self._xml("post-2", "media-2", "第二条普通记录", 1728000002)),
                ("tid-3", "wxid_author", self._xml("post-3", "media-3", "第三条业务线索", 1728000003)),
            ]
            conn.executemany("INSERT INTO SnsTimeLine VALUES (?, ?, ?)", rows)

        key = hashlib.md5(b"post-1_media-1_2").hexdigest()
        image_root = self.wxid_dir / "cache" / "202609" / "Sns" / "Img"
        (image_root / key[:2]).mkdir(parents=True)
        # The browser only needs a deterministic cache hit; the HTTP endpoint
        # performs the separate image-integrity check before serving bytes.
        (image_root / key[:2] / key[2:]).write_bytes(b"cached-image")

    def test_pagination_filters_before_offset_and_resolves_local_media(self):
        browser = MomentsBrowser(self.decrypted, FakeParser(), self.wxid_dir)
        first = browser.get_moments_page(limit=1, offset=0)
        second = browser.get_moments_page(limit=1, offset=1)
        self.assertEqual(first["total"], 3)
        self.assertEqual(first["moments"][0]["id"], "post-3")
        self.assertEqual(second["moments"][0]["id"], "post-2")
        self.assertTrue(first["has_more"])
        self.assertEqual(first["parse_errors"], 0)

        filtered = browser.get_moments_page(limit=10, query="业务线索")
        self.assertEqual(filtered["total"], 2)
        self.assertEqual(filtered["moments"][0]["id"], "post-3")

        all_rows = browser.get_moments_page(limit=10)
        cached = next(item for item in all_rows["moments"] if item["id"] == "post-1")
        self.assertTrue(cached["media"][0]["local_url"].startswith("/api/moment_media?"))
        self.assertNotIn(str(self.wxid_dir), cached["media"][0]["local_url"])

    def test_sns_source_connection_is_read_only(self):
        browser = MomentsBrowser(self.decrypted, FakeParser(), self.wxid_dir)
        conn = browser._open_sns_db()
        self.assertIsNotNone(conn)
        self.assertEqual(conn.execute("PRAGMA query_only").fetchone()[0], 1)
        with self.assertRaises(sqlite3.OperationalError):
            conn.execute("CREATE TABLE must_not_exist (id INTEGER)")
        conn.close()

    def test_pagination_uses_publication_time_not_sqlite_rowid(self):
        # A later sync can append an older post.  It must not jump to the top
        # merely because its rowid is newest.
        with sqlite3.connect(self.decrypted / "sns.db") as conn:
            conn.execute(
                "INSERT INTO SnsTimeLine VALUES (?, ?, ?)",
                ("tid-old-appended", "wxid_author", self._xml("post-old", "media-old", "补导入的旧记录", 1727999000)),
            )

        browser = MomentsBrowser(self.decrypted, FakeParser(), self.wxid_dir)
        first = browser.get_moments_page(limit=1, offset=0)
        last = browser.get_moments_page(limit=1, offset=3)
        self.assertEqual(first["moments"][0]["id"], "post-3")
        self.assertEqual(last["moments"][0]["id"], "post-old")

    def test_media_exposes_full_and_thumbnail_proxy_targets(self):
        browser = MomentsBrowser(self.decrypted, FakeParser(), self.wxid_dir)
        page = browser.get_moments_page(limit=10)
        media = page["moments"][0]["media"][0]
        self.assertIn("variant=full", media["remote_url"])
        self.assertIn("variant=thumb", media["remote_thumb_url"])
        self.assertNotEqual(media["remote_url"], media["remote_thumb_url"])


if __name__ == "__main__":
    unittest.main()
