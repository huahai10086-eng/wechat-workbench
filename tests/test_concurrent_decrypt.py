"""并发解密回归：同一进程多线程同时解密同一个库时，目标库不能被替换成 0 字节或残缺文件。"""
import hashlib
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from decryptor import PAGE_SIZE, PBKDF2_ROUNDS, RESERVE_SIZE, WeChatDecryptor  # noqa: E402
from tests.test_moments_wal_and_hd_recovery import _encrypt_sqlcipher_page  # noqa: E402


class ConcurrentDecryptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _build_encrypted_db(self, rows: int = 4000) -> tuple:
        plain = self.root / "plain.sqlite"
        with sqlite3.connect(plain) as conn:
            conn.execute("PRAGMA page_size = 4096")
            conn.execute("CREATE TABLE seed (x INT)")
        raw = bytearray(plain.read_bytes())
        raw[20] = RESERVE_SIZE
        plain.write_bytes(raw)
        with sqlite3.connect(plain) as conn:
            conn.execute("VACUUM")
            conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, val TEXT)")
            conn.executemany("INSERT INTO items VALUES (?, ?)", [(i, f"value-{i}-" + "x" * 80) for i in range(rows)])
            conn.commit()
        raw = plain.read_bytes()
        key_hex = "cd" * 32
        salt = b"fedcba9876543210"
        mac_salt = bytes(b ^ 0x3A for b in salt)
        enc_key = hashlib.pbkdf2_hmac("sha512", bytes.fromhex(key_hex), salt, PBKDF2_ROUNDS, dklen=32)
        mac_key = hashlib.pbkdf2_hmac("sha512", enc_key, mac_salt, 2, dklen=32)
        enc = bytearray()
        for pn in range(1, len(raw) // PAGE_SIZE + 1):
            enc.extend(_encrypt_sqlcipher_page(raw[(pn - 1) * PAGE_SIZE : pn * PAGE_SIZE], pn, salt, enc_key, mac_key))
        src = self.root / "message_0.db"
        src.write_bytes(enc)
        return src, key_hex, rows

    def test_parallel_decrypt_same_target_never_leaves_truncated_db(self):
        src, key_hex, rows = self._build_encrypted_db()
        dst = self.root / "out" / "message_0.db"
        decryptor = WeChatDecryptor(key_hex)
        errors = []

        def worker():
            try:
                for _ in range(3):
                    decryptor.decrypt_file(src, dst)
            except Exception as exc:  # pragma: no cover - surfaced via assertion below
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertGreater(dst.stat().st_size, PAGE_SIZE)
        with sqlite3.connect(f"{dst.resolve().as_uri()}?immutable=1", uri=True) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM items").fetchone()[0], rows)
        leftovers = [p.name for p in dst.parent.iterdir() if p.name.endswith(".tmp_decrypted")]
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
