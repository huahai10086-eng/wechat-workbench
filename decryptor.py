#!/usr/bin/env python3
"""
WeChat 4.x WCDB / SQLCipher 4 离线数据库解密模块
支持主库与加密 WAL (-wal) 已提交事务帧一致性合并解密；
优先使用 cryptography 库，缺失时在 macOS 自动回退系统 CommonCrypto，零外部二进制依赖。
"""

import ctypes
import hashlib
import hmac
import os
import sqlite3
import struct
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Optional, List, Dict, Tuple, Any

# 仅在当前解释器缺少 cryptography 且为 Python 3.9 时补充用户目录 site-packages
try:
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    _HAS_CRYPTOGRAPHY = True
except ImportError:
    _HAS_CRYPTOGRAPHY = False
    if sys.version_info[:2] == (3, 9):
        _user_site39 = Path.home() / "Library/Python/3.9/lib/python/site-packages"
        if _user_site39.exists() and str(_user_site39) not in sys.path:
            sys.path.insert(0, str(_user_site39))
            try:
                from cryptography.hazmat.backends import default_backend
                from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
                _HAS_CRYPTOGRAPHY = True
            except ImportError:
                _HAS_CRYPTOGRAPHY = False

_LIBSYSTEM = None
if not _HAS_CRYPTOGRAPHY and sys.platform == "darwin":
    try:
        _LIBSYSTEM = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    except OSError:
        _LIBSYSTEM = None

PAGE_SIZE = 4096
KEY_SIZE = 32
SALT_SIZE = 16
IV_SIZE = 16
HMAC_SIZE = 64
RESERVE_SIZE = IV_SIZE + HMAC_SIZE
SQLITE_HEADER = b"SQLite format 3\x00"
PBKDF2_ROUNDS = 256000
LOCK_BYTE_OFFSET = 0x40000000
LOCK_BYTE_PAGE = LOCK_BYTE_OFFSET // PAGE_SIZE + 1
ZERO_PAGE = b"\x00" * PAGE_SIZE


def _aes_cbc_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    """AES-256-CBC / AES-128-CBC 无填充解密（cryptography 优先，macOS CommonCrypto 兜底）。"""
    if _HAS_CRYPTOGRAPHY:
        cipher = Cipher(algorithms.AES(key), modes.CBC(iv), backend=default_backend())
        dec = cipher.decryptor()
        return dec.update(data) + dec.finalize()
    if _LIBSYSTEM is not None:
        out_buf = ctypes.create_string_buffer(len(data) + 16)
        moved = ctypes.c_size_t(0)
        # kCCDecrypt=1, kCCAlgorithmAES=0, options=0 (CBC without PKCS7 padding)
        status = _LIBSYSTEM.CCCrypt(
            ctypes.c_uint32(1),
            ctypes.c_uint32(0),
            ctypes.c_uint32(0),
            ctypes.c_char_p(key),
            ctypes.c_size_t(len(key)),
            ctypes.c_char_p(iv),
            ctypes.c_char_p(data),
            ctypes.c_size_t(len(data)),
            out_buf,
            ctypes.c_size_t(len(out_buf)),
            ctypes.byref(moved),
        )
        if status == 0:
            return out_buf.raw[: moved.value]
    raise RuntimeError("当前 Python 环境缺少 cryptography 且无法调用系统 AES 组件")


def _wal_checksum(data: bytes, byteorder: str, state: Tuple[int, int] = (0, 0)) -> Tuple[int, int]:
    """SQLite 标准双 32 位滚动校验和（作用于 WAL 头与加密帧字节流）。"""
    s0, s1 = state
    for w0, w1 in struct.iter_unpack(byteorder + "II", data):
        s0 = (s0 + w0 + s1) & 0xFFFFFFFF
        s1 = (s1 + w1 + s0) & 0xFFFFFFFF
    return s0, s1


def merge_committed_wal_pages(
    main_bytes: bytes,
    wal_bytes: bytes,
    mac_key: Optional[bytes] = None,
    page_size: int = PAGE_SIZE,
) -> Tuple[bytes, int]:
    """
    只读合并 SQLite/SQLCipher WAL 中属于当前 checkpoint 代际、通过滚动校验和与逐页 HMAC 的已提交帧。
    返回 (合并后的密文主库字节流, 生效提交帧数)。若无有效提交帧，原样返回 (main_bytes, 0)。
    """
    if not wal_bytes or len(wal_bytes) < 32:
        return main_bytes, 0
    if len(main_bytes) < page_size or (len(main_bytes) % page_size) != 0:
        return main_bytes, 0

    magic, version, wal_psize = struct.unpack(">III", wal_bytes[:12])
    if magic not in (0x377F0682, 0x377F0683) or version != 3007000 or wal_psize != page_size:
        return main_bytes, 0

    byteorder = "<" if magic == 0x377F0682 else ">"
    cksum_state = _wal_checksum(wal_bytes[:24], byteorder)
    if cksum_state != struct.unpack(">II", wal_bytes[24:32]):
        return main_bytes, 0

    generation = wal_bytes[16:24]
    main_salt = main_bytes[:SALT_SIZE]
    frame_size = 24 + page_size

    pending: Dict[int, bytes] = {}
    committed: Dict[int, bytes] = {}
    committed_db_pages: Optional[int] = None
    applied_frames = 0
    scanned_frames = 0
    main_pages = len(main_bytes) // page_size

    for offset in range(32, len(wal_bytes) - frame_size + 1, frame_size):
        fheader = wal_bytes[offset : offset + 24]
        # 跳过上一次 checkpoint 重置后残留在 WAL 尾部的旧代际帧
        if fheader[8:16] != generation:
            break
        pgno, commit_size = struct.unpack(">II", fheader[:8])
        if pgno == 0 or pgno > 0xFFFFFFFE:
            break

        page = wal_bytes[offset + 24 : offset + frame_size]
        cksum_state = _wal_checksum(fheader[:8] + page, byteorder, cksum_state)
        if cksum_state != struct.unpack(">II", fheader[16:24]):
            break

        # 逐页 SQLCipher HMAC 验证（保证绝不把损坏或异构页混入主库）
        if mac_key is not None and not (pgno == LOCK_BYTE_PAGE and page == ZERO_PAGE):
            if pgno == 1:
                if page[:SALT_SIZE] != main_salt:
                    break
                auth_start = SALT_SIZE
            else:
                auth_start = 0
            calc = hmac.new(mac_key, digestmod=hashlib.sha512)
            calc.update(page[auth_start : page_size - RESERVE_SIZE + IV_SIZE])
            calc.update(pgno.to_bytes(4, "little"))
            if not hmac.compare_digest(page[page_size - HMAC_SIZE : page_size], calc.digest()):
                break

        scanned_frames += 1
        pending[pgno] = page
        if commit_size > 0:
            if commit_size > 0xFFFFFFFE:
                break
            committed.update(pending)
            pending.clear()
            committed = {k: v for k, v in committed.items() if k <= commit_size}
            committed_db_pages = commit_size
            applied_frames = scanned_frames
            main_pages = min(main_pages, commit_size)

    if committed_db_pages is None or not committed:
        return main_bytes, 0

    implicit_lock = 1 if (main_pages < LOCK_BYTE_PAGE <= committed_db_pages and LOCK_BYTE_PAGE not in committed) else 0
    if committed_db_pages > main_pages + len(committed) + implicit_lock:
        return main_bytes, 0

    out = bytearray(committed_db_pages * page_size)
    for pg in range(1, committed_db_pages + 1):
        start_idx = (pg - 1) * page_size
        end_idx = pg * page_size
        if pg in committed:
            out[start_idx:end_idx] = committed[pg]
        elif pg <= len(main_bytes) // page_size:
            out[start_idx:end_idx] = main_bytes[start_idx:end_idx]
        elif pg == LOCK_BYTE_PAGE:
            out[start_idx:end_idx] = ZERO_PAGE
        else:
            return main_bytes, 0

    return bytes(out), applied_frames


class WeChatDecryptor:
    """微信 4.x WCDB 离线解密器"""

    def __init__(self, key_hex: str, salt_keys: Optional[Dict[str, str]] = None):
        raw_hex = key_hex.strip().lower()
        if len(raw_hex) != 64 or not all(c in "0123456789abcdef" for c in raw_hex):
            raise ValueError(f"密钥格式无效，必须为 64 位十六进制字符串 (32 字节)，当前长度: {len(raw_hex)}")
        self.key_bytes = bytes.fromhex(raw_hex)
        self.salt_keys: Dict[str, bytes] = {}
        if isinstance(salt_keys, dict):
            for s_hex, k_hex in salt_keys.items():
                s_clean = str(s_hex or "").strip().lower()
                k_clean = str(k_hex or "").strip().lower()
                if (
                    len(s_clean) == 32
                    and len(k_clean) == 64
                    and all(c in "0123456789abcdef" for c in s_clean)
                    and all(c in "0123456789abcdef" for c in k_clean)
                ):
                    self.salt_keys[s_clean] = bytes.fromhex(k_clean)

    def _verify_page1_bytes(self, page1: bytes) -> Tuple[bool, str, Optional[bytes], Optional[bytes]]:
        if len(page1) < PAGE_SIZE:
            return False, "file_too_small_or_missing", None, None

        salt = page1[:SALT_SIZE]
        mac_salt = bytes(b ^ 0x3A for b in salt)
        stored_hmac = page1[PAGE_SIZE - HMAC_SIZE : PAGE_SIZE]

        # 候选 0: 按数据库 salt 精确匹配的预派生 enc_key（兼容只读内存扫描与分库密钥模式，同时返回 mac_key 供加密 WAL 校验合并）
        mapped_enc = self.salt_keys.get(salt.hex())
        if mapped_enc is not None:
            mapped_mac_key = hashlib.pbkdf2_hmac("sha512", mapped_enc, mac_salt, 2, dklen=KEY_SIZE)
            mac0 = hmac.new(mapped_mac_key, digestmod=hashlib.sha512)
            mac0.update(page1[SALT_SIZE : PAGE_SIZE - RESERVE_SIZE + IV_SIZE])
            mac0.update((1).to_bytes(4, "little"))
            if hmac.compare_digest(stored_hmac, mac0.digest()):
                return True, "salt_mapped_enc_key", mapped_enc, mapped_mac_key

        # 候选 1: SQLCipher 4 标准模式（通过 PBKDF2 派生 enc_key 和 mac_key）
        derived_enc_key = hashlib.pbkdf2_hmac("sha512", self.key_bytes, salt, PBKDF2_ROUNDS, dklen=KEY_SIZE)
        derived_mac_key = hashlib.pbkdf2_hmac("sha512", derived_enc_key, mac_salt, 2, dklen=KEY_SIZE)

        mac1 = hmac.new(derived_mac_key, digestmod=hashlib.sha512)
        mac1.update(page1[SALT_SIZE : PAGE_SIZE - RESERVE_SIZE + IV_SIZE])
        mac1.update((1).to_bytes(4, "little"))
        if hmac.compare_digest(stored_hmac, mac1.digest()):
            return True, "sqlcipher_passphrase", derived_enc_key, derived_mac_key

        # 候选 2: 原始 enc_key 模式（直接以 key 作为 AES 密钥）
        raw_mac_key = hashlib.pbkdf2_hmac("sha512", self.key_bytes, mac_salt, 2, dklen=KEY_SIZE)
        mac2 = hmac.new(raw_mac_key, digestmod=hashlib.sha512)
        mac2.update(page1[SALT_SIZE : PAGE_SIZE - RESERVE_SIZE + IV_SIZE])
        mac2.update((1).to_bytes(4, "little"))
        if hmac.compare_digest(stored_hmac, mac2.digest()):
            return True, "raw_enc_key", self.key_bytes, raw_mac_key

        return False, "hmac_mismatch", None, None

    def verify_key(self, db_path: Path) -> Tuple[bool, str, Optional[bytes]]:
        """
        验证密钥对目标数据库是否有效。
        返回 (is_valid, mode, derived_enc_key)
        """
        db_path = Path(db_path)
        if not db_path.exists() or db_path.stat().st_size < PAGE_SIZE:
            return False, "file_too_small_or_missing", None

        with open(db_path, "rb") as f:
            page1 = f.read(PAGE_SIZE)

        ok, mode, enc_key, _mac_key = self._verify_page1_bytes(page1)
        return ok, mode, enc_key

    @staticmethod
    def _stat_sig(path: Path) -> Optional[Tuple[int, int, int]]:
        try:
            st = path.stat()
            return (st.st_size, st.st_mtime_ns, st.st_ino)
        except OSError:
            return None

    @classmethod
    def _read_consistent_pair(cls, src_path: Path, attempts: int = 3) -> Tuple[bytes, bytes]:
        """只读读取同一时点一致的 (db_bytes, wal_bytes) 快照，绝不修改微信源目录。"""
        wal_path = src_path.parent / f"{src_path.name}-wal"
        last_main = b""
        last_wal = b""
        for _ in range(max(1, attempts)):
            before = (cls._stat_sig(src_path), cls._stat_sig(wal_path))
            if before[0] is None:
                raise FileNotFoundError(f"源数据库不存在: {src_path}")
            last_main = src_path.read_bytes()
            try:
                last_wal = wal_path.read_bytes() if wal_path.exists() else b""
            except OSError:
                last_wal = b""
            after = (cls._stat_sig(src_path), cls._stat_sig(wal_path))
            if before == after:
                return last_main, last_wal
            time.sleep(0.01)
        # 若高频写入导致多次 stat 变化，退回单文件安全主库视图以避免跨代际撕裂
        return last_main, b""

    def decrypt_file(self, src_path: Path, dst_path: Path) -> bool:
        """
        解密单个数据库文件（自动合并同名 -wal 中已提交的新页面）为标准 SQLite 3 格式。
        """
        src_path = Path(src_path)
        dst_path = Path(dst_path)

        if not src_path.exists():
            raise FileNotFoundError(f"源数据库不存在: {src_path}")

        file_size = src_path.stat().st_size
        if file_size < PAGE_SIZE:
            return False

        main_bytes, wal_bytes = self._read_consistent_pair(src_path)
        if len(main_bytes) < PAGE_SIZE:
            return False

        # 若源文件本身已是明文 SQLite（极端情况），只读复制即可
        if main_bytes[:16] == SQLITE_HEADER:
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            # 临时文件名必须每次调用唯一：同一进程内多线程（定时同步 + 前端心跳同步）并发解密同一库时，
            # 共用 pid 命名会互相截断同一个临时文件，曾导致 message_0.db 被替换成 0 字节
            tmp_dst = dst_path.parent / f".{dst_path.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp_decrypted"
            tmp_dst.write_bytes(main_bytes)
            os.replace(tmp_dst, dst_path)
            return True

        is_valid, mode, enc_key, mac_key = self._verify_page1_bytes(main_bytes[:PAGE_SIZE])
        if not is_valid or not enc_key:
            raise RuntimeError(f"数据库 {src_path.name} 密钥校验失败 ({mode})")

        merged_bytes, _wal_frames = merge_committed_wal_pages(main_bytes, wal_bytes, mac_key=mac_key)
        total_pages = len(merged_bytes) // PAGE_SIZE
        if total_pages <= 0:
            return False

        dst_path.parent.mkdir(parents=True, exist_ok=True)
        # 临时文件名每次调用唯一（同上），避免并发解密互相截断
        tmp_dst = dst_path.parent / f".{dst_path.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp_decrypted"

        try:
            with open(tmp_dst, "wb") as f_out:
                # 第一页处理：还原标准 SQLite 3 头，并将 WAL 读写版本标志 (偏移 18..19 = plain1[2..3])
                # 归一为 0x01/0x01，使离线合并后的独立明文库在只读目录或外置盘上打开时不创建/依赖 -shm/-wal。
                page1 = merged_bytes[:PAGE_SIZE]
                iv1 = page1[PAGE_SIZE - RESERVE_SIZE : PAGE_SIZE - RESERVE_SIZE + IV_SIZE]
                payload1 = page1[SALT_SIZE : PAGE_SIZE - RESERVE_SIZE]
                plain1 = bytearray(_aes_cbc_decrypt(enc_key, iv1, payload1))
                if len(plain1) >= 4 and plain1[2] == 2 and plain1[3] == 2:
                    plain1[2] = 1
                    plain1[3] = 1
                f_out.write(SQLITE_HEADER + bytes(plain1) + (b"\x00" * RESERVE_SIZE))

                # 后续页面按块缓冲解密
                chunk_pages = 256
                for start_page in range(1, total_pages, chunk_pages):
                    end_page = min(total_pages, start_page + chunk_pages)
                    out_chunk = bytearray()
                    for pn in range(start_page, end_page):
                        page = merged_bytes[pn * PAGE_SIZE : (pn + 1) * PAGE_SIZE]
                        if (pn + 1) == LOCK_BYTE_PAGE and page == ZERO_PAGE:
                            out_chunk.extend(ZERO_PAGE)
                            continue
                        iv = page[PAGE_SIZE - RESERVE_SIZE : PAGE_SIZE - RESERVE_SIZE + IV_SIZE]
                        payload = page[: PAGE_SIZE - RESERVE_SIZE]
                        plain = _aes_cbc_decrypt(enc_key, iv, payload)
                        out_chunk.extend(plain)
                        out_chunk.extend(b"\x00" * RESERVE_SIZE)
                    f_out.write(out_chunk)

            # 使用 immutable=1 校验表目录可读且不在目标目录残留 -wal/-shm
            conn = sqlite3.connect(f"{tmp_dst.resolve().as_uri()}?immutable=1", uri=True)
            try:
                conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
            finally:
                conn.close()

            os.replace(tmp_dst, dst_path)
        except BaseException:
            if tmp_dst.exists():
                tmp_dst.unlink(missing_ok=True)
            raise

        return True

    def batch_decrypt(self, db_storage_dir: Path, output_dir: Path, targets: Optional[List[str]] = None) -> Dict[str, bool]:
        """
        批量解密指定的或所有核心数据库。
        """
        db_storage_dir = Path(db_storage_dir)
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        if targets is None:
            from modules.shard_index import discover_shards_in_dir

            msg_dir = db_storage_dir / "message"
            msg_shards = discover_shards_in_dir(msg_dir, "message") or ["message_0.db"]
            media_shards = discover_shards_in_dir(msg_dir, "media") or ["media_0.db"]
            biz_shards = discover_shards_in_dir(msg_dir, "biz") or ["biz_message_0.db"]
            targets = [
                "contact/contact.db",
                "session/session.db",
                *[f"message/{n}" for n in msg_shards],
                *[f"message/{n}" for n in media_shards],
                *[f"message/{n}" for n in biz_shards],
                "message/message_resource.db",
                "hardlink/hardlink.db",
                "emoticon/emoticon.db",
                "favorite/favorite.db",
                "sns/sns.db",
            ]

        results = {}
        for rel in targets:
            src = db_storage_dir / rel
            dst = output_dir / Path(rel).name
            if not src.exists():
                results[rel] = False
                continue
            try:
                t0 = time.time()
                ok = self.decrypt_file(src, dst)
                cost = time.time() - t0
                size_mb = src.stat().st_size / (1024 * 1024)
                print(f"[+] 解密成功: {rel:30} -> {dst.name:25} ({size_mb:6.1f} MB, 耗时 {cost:.2f}s)")
                results[rel] = ok
            except Exception as e:
                print(f"[-] 解密失败: {rel} ({e})")
                results[rel] = False

        return results
