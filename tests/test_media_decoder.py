import hashlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.media_decoder import MediaDecoder


class MediaDecoderQualityTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.attach = self.root / "attach"
        self.exports = self.root / "exports"
        self.decoder = MediaDecoder(self.root / "decrypted", self.exports, self.root / "missing-config.json")
        self.decoder.attach_dir = self.attach

    def tearDown(self):
        self.temp_dir.cleanup()

    @staticmethod
    def _jpeg(width, height, color):
        image = Image.new("RGB", (width, height), color)
        buf = io.BytesIO()
        image.save(buf, format="JPEG", quality=90)
        return buf.getvalue()

    def test_stale_large_thumbnail_does_not_mask_hd_attach_variant(self):
        session = "wxid_hd1"
        md5 = "0123456789abcdef0123456789abcdef"
        session_dir = self.attach / hashlib.md5(session.encode()).hexdigest() / "2026-09" / "Img"
        session_dir.mkdir(parents=True)

        # A thumbnail can be larger than the old 15 KB shortcut threshold.
        thumb = self._jpeg(180, 120, (40, 80, 120))
        self.decoder.media_export_dir.mkdir(parents=True, exist_ok=True)
        (self.decoder.media_export_dir / f"{md5}.jpg").write_bytes(thumb)

        hd = self._jpeg(1200, 800, (180, 120, 40))
        encrypted = bytes(byte ^ self.decoder.xor_key for byte in hd)
        (session_dir / f"{md5}_h.dat").write_bytes(encrypted)

        info = self.decoder.get_or_decrypt_image_info(session, md5)
        self.assertIsNotNone(info)
        self.assertEqual(info["quality"], "hd")
        self.assertEqual((info["width"], info["height"]), (1200, 800))
        self.assertEqual(info["variant"], "hd")
        with Image.open(info["path"]) as image:
            self.assertEqual(image.size, (1200, 800))

    def test_thumbnail_is_reported_as_thumbnail(self):
        session = "wxid_th1"
        md5 = "fedcba9876543210fedcba9876543210"
        session_dir = self.attach / hashlib.md5(session.encode()).hexdigest() / "2026-09" / "Img"
        session_dir.mkdir(parents=True)
        thumb = self._jpeg(180, 120, (20, 30, 40))
        encrypted = bytes(byte ^ self.decoder.xor_key for byte in thumb)
        (session_dir / f"{md5}_t.dat").write_bytes(encrypted)

        info = self.decoder.get_or_decrypt_image_info(session, md5)
        self.assertIsNotNone(info)
        self.assertEqual(info["quality"], "thumbnail")
        self.assertEqual(info["variant"], "thumbnail")
        self.assertEqual((info["width"], info["height"]), (180, 120))

    def test_bubble_cache_is_used_when_attach_only_has_thumbnail(self):
        session = "wxid_bb1"
        md5 = "abcdef0123456789abcdef0123456789"
        account_dir = self.root / "account"
        self.decoder.attach_dir = account_dir / "msg" / "attach"
        session_dir = self.decoder.attach_dir / hashlib.md5(session.encode()).hexdigest() / "2026-09" / "Img"
        session_dir.mkdir(parents=True)

        thumb = self._jpeg(180, 120, (20, 30, 40))
        (session_dir / f"{md5}_t.dat").write_bytes(bytes(byte ^ self.decoder.xor_key for byte in thumb))

        bubble_dir = account_dir / "cache" / "2026-09" / "Message" / hashlib.md5(session.encode()).hexdigest() / "Bubble"
        bubble_dir.mkdir(parents=True)
        bubble = self._jpeg(500, 261, (80, 90, 100))
        (bubble_dir / f"{md5}_b.dat").write_bytes(bytes(byte ^ self.decoder.xor_key for byte in bubble))

        info = self.decoder.get_or_decrypt_image_info(session, md5)
        self.assertIsNotNone(info)
        self.assertEqual(info["variant"], "bubble")
        self.assertEqual(info["quality"], "standard")
        self.assertEqual((info["width"], info["height"]), (500, 261))
        self.assertEqual(info["source"], "local-cache")

    def test_wxgf_is_converted_with_local_ffmpeg(self):
        png = self._jpeg(1200, 800, (120, 80, 40))
        completed = SimpleNamespace(returncode=0, stdout=png, stderr=b"")
        with patch.object(self.decoder, "_ffmpeg_path", return_value="ffmpeg"), patch(
            "modules.media_decoder.subprocess.run", return_value=completed
        ) as run:
            converted = self.decoder._wxgf_to_image_bytes(b"wxgf" + b"x" * 32)

        self.assertEqual(converted, png)
        self.assertEqual(run.call_args.kwargs["input"], b"x" * 32)


if __name__ == "__main__":
    unittest.main()
