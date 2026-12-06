import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cli


class SyncOutcomeTests(unittest.TestCase):
    def test_failed_sync_is_not_reported_as_latest(self):
        result = {"has_updates": False, "synced": [], "skipped": [],
                  "errors": [{"db": "message_0.db", "error": "Permission denied"}], "duration_ms": 1}
        output, errors = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as data_root, patch.object(cli, "SyncEngine") as factory, \
             contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            factory.return_value.sync.return_value = result
            with self.assertRaises(SystemExit) as caught:
                cli.cmd_sync(SimpleNamespace(force=False, data_root=data_root))
        self.assertEqual(caught.exception.code, 1)
        self.assertNotIn("全部数据库已是最新", output.getvalue())
        self.assertIn("message_0.db 同步失败", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
