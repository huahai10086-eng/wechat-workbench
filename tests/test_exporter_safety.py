import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
import sys

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from exporter import WeChatExporter


class ExporterSafetyTests(unittest.TestCase):
    def test_html_escapes_untrusted_title_and_sender(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "history.html"
            WeChatExporter.export_html(
                "<img src=x onerror=alert(1)>",
                [{
                    "sender_name": "<script>alert(1)</script>",
                    "create_time": "2026-09-14 12:00:00",
                    "content": "normal text",
                    "is_self": False,
                }],
                target,
            )
            html = target.read_text(encoding="utf-8")
            self.assertNotIn("<script>alert(1)</script>", html)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
            self.assertNotIn("<img src=x onerror=alert(1)>", html)

    def test_csv_prefixes_formula_like_cells(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "history.csv"
            WeChatExporter.export_csv(
                [{"content": "@danger", "sender_name": "=sum(1,1)"}],
                target,
            )
            content = target.read_text(encoding="utf-8-sig")
            self.assertIn("'=sum(1,1)", content)
            self.assertIn("'@danger", content)


if __name__ == "__main__":
    unittest.main()
