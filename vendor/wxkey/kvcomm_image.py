#!/usr/bin/env python3
"""
wxkey 本地磁盘 kvcomm 图片解码密钥离线推导组件

参考实现: r266-tech/wxkey (MIT License, cmd/wxkey/imgkey.go)
纯离线读取本机 kvcomm 目录下的 key_<uin>_*.statistic 文件名与本地 *_t.dat 缩略图样本第 1 个加密块，
通过原生 arm64 wxkey_crypto_helper (或 CommonCrypto/cryptography 回退) 验证 AES-128-ECB 魔数，
全程不读取任何运行中进程内存。
"""
from __future__ import annotations

import hashlib
import os
import re
import struct
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HELPER_BIN = Path(__file__).resolve().parent / "wxkey_crypto_helper"


def is_wechat_v4_dat(data: bytes) -> bool:
    if len(data) < 31:
        return False
    return (
        data[0] == 0x07
        and data[1] == 0x08
        and data[2] == 0x56
        and data[3] in (0x31, 0x32)
        and data[4] == 0x08
        and data[5] == 0x07
        and struct.unpack_from("<I", data, 6)[0] > 0
    )


def derive_xor_key_from_v4_dat(data: bytes) -> Optional[int]:
    if not is_wechat_v4_dat(data) or len(data) < 17:
        return None
    xor_size = struct.unpack_from("<I", data, 10)[0]
    if xor_size < 2:
        return None
    file_data = data[15:]
    if len(file_data) < xor_size:
        return None
    tail = file_data[-xor_size:]
    k0 = tail[-2] ^ 0xFF
    k1 = tail[-1] ^ 0xD9
    return int(k0) if k0 == k1 else None


def find_v4_dat_sample(account_root: Path) -> Optional[Tuple[Path, bytes, Optional[int]]]:
    """在账号目录下查找一个可用于校验图片密钥的 V4 .dat 样本（优先 *_t.dat 缩略图）。"""
    search_root = account_root / "msg" / "attach"
    if not search_root.is_dir():
        search_root = account_root

    fallback: Optional[Tuple[Path, bytes, Optional[int]]] = None
    checked = 0
    for dirpath, _dirnames, filenames in os.walk(search_root):
        for fn in sorted(filenames):
            low = fn.lower()
            if not low.endswith(".dat"):
                continue
            checked += 1
            if checked > 120:
                return fallback
            fp = Path(dirpath) / fn
            try:
                raw = fp.read_bytes()
            except OSError:
                continue
            if not is_wechat_v4_dat(raw) or len(raw) < 31:
                continue
            enc16 = raw[15:31]
            xor_k = derive_xor_key_from_v4_dat(raw)
            if low.endswith("_t.dat"):
                return (fp, enc16, xor_k)
            if fallback is None:
                fallback = (fp, enc16, xor_k)
    return fallback


def collect_kvcomm_codes(xwechat_root: Path, user_home: Optional[Path] = None) -> List[int]:
    """扫描容器内各候选 kvcomm 目录收集 key_<uin>_* 中的 uint32 uin 编码。"""
    docs_root = Path(xwechat_root).parent
    container_root = docs_root.parent
    candidates: List[Path] = [
        docs_root / "app_data/net/kvcomm",
        docs_root / "xwechat/net/kvcomm",
        docs_root / "app_data/ilink/kvcomm",
        docs_root / "app_data/roam/ilink/kvcomm",
        container_root / "Library/Application Support/com.tencent.xinWeChat/xwechat/net/kvcomm",
        container_root / "Library/Application Support/com.tencent.xinWeChat/net/kvcomm",
    ]
    radium_ilink = docs_root / "app_data/radium/ilink"
    if radium_ilink.is_dir():
        for sub in sorted(radium_ilink.iterdir()):
            kv = sub / "kvcomm"
            if kv.is_dir():
                candidates.append(kv)
    if user_home is not None:
        h_docs = Path(user_home) / "Library/Containers/com.tencent.xinWeChat/Data/Documents"
        candidates.extend([
            h_docs / "app_data/net/kvcomm",
            h_docs / "app_data/ilink/kvcomm",
        ])

    codes: set[int] = set()
    seen_dirs: set[str] = set()
    for d in candidates:
        key_d = os.path.normpath(str(d))
        if key_d in seen_dirs or not d.is_dir():
            continue
        seen_dirs.add(key_d)
        try:
            names = [e.name for e in d.iterdir()]
        except OSError:
            continue
        for name in names:
            m = re.match(r"^key_(\d+)_", name)
            if not m:
                continue
            try:
                val = int(m.group(1), 10)
            except ValueError:
                continue
            if 0 < val <= 0xFFFFFFFF:
                codes.add(val)
    return sorted(codes)


def candidate_wxids_for_account(account_dir_name: str) -> List[str]:
    raw = str(account_dir_name or "").strip()
    if not raw:
        return []
    out = [raw]
    if raw.startswith("wxid_"):
        rest = raw[len("wxid_") :]
        head = rest.split("_", 1)[0]
        if head:
            norm = f"wxid_{head}"
            if norm not in out:
                out.append(norm)
    elif "_" in raw:
        prefix, suffix = raw.rsplit("_", 1)
        if len(suffix) == 4 and all(c in "0123456789abcdefABCDEF" for c in suffix):
            if prefix and prefix not in out:
                out.append(prefix)
    return out


def _verify_aes16_candidates(candidates: List[str], enc16: bytes) -> Optional[str]:
    if not candidates or len(enc16) != 16:
        return None
    if HELPER_BIN.is_file() and os.access(HELPER_BIN, os.X_OK):
        enc_hex = enc16.hex()
        stdin_payload = "".join(f"{c}\t{enc_hex}\n" for c in candidates if len(c) >= 16)
        proc = subprocess.run(
            [str(HELPER_BIN), "verify-img-aes"],
            input=stdin_payload,
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        if proc.returncode == 0:
            hit = (proc.stdout or "").strip()
            if len(hit) == 16:
                return hit

    # Python 回退校验（兼容未预编译 helper 的极端环境，优先 cryptography，缺失则用系统 CommonCrypto）
    try:
        from cryptography.hazmat.backends import default_backend
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        for cand in candidates:
            if len(cand) < 16:
                continue
            dec = Cipher(algorithms.AES(cand[:16].encode("ascii")), modes.ECB(), backend=default_backend()).decryptor()
            plain = dec.update(enc16) + dec.finalize()
            if plain.startswith(b"\xff\xd8\xff") or plain.startswith(b"\x89PNG") or plain.startswith(b"wxgf"):
                return cand[:16]
        return None
    except ImportError:
        pass
    except Exception:
        return None

    if sys.platform == "darwin":
        try:
            import ctypes

            libsys = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
            out_buf = ctypes.create_string_buffer(32)
            moved = ctypes.c_size_t(0)
            for cand in candidates:
                if len(cand) < 16:
                    continue
                key_b = cand[:16].encode("ascii")
                # kCCDecrypt=1, kCCAlgorithmAES=0, kCCOptionECBMode=2
                st = libsys.CCCrypt(
                    ctypes.c_uint32(1),
                    ctypes.c_uint32(0),
                    ctypes.c_uint32(2),
                    ctypes.c_char_p(key_b),
                    ctypes.c_size_t(16),
                    None,
                    ctypes.c_char_p(enc16),
                    ctypes.c_size_t(16),
                    out_buf,
                    ctypes.c_size_t(32),
                    ctypes.byref(moved),
                )
                if st == 0 and moved.value >= 4:
                    plain = out_buf.raw[: moved.value]
                    if plain.startswith(b"\xff\xd8\xff") or plain.startswith(b"\x89PNG") or plain.startswith(b"wxgf"):
                        return cand[:16]
        except Exception:
            pass
    return None


def derive_image_keys_via_kvcomm(
    xwechat_root: Path,
    account_dir_name: str,
    user_home: Optional[Path] = None,
) -> Dict[str, Any]:
    """按 wxkey 的 kvcomm 磁盘推导算法提取并验证 imageAesKey 与 imageXorKey。"""
    acct_root = Path(xwechat_root) / account_dir_name
    sample = find_v4_dat_sample(acct_root)
    if sample is None:
        return {"imageAesKey": None, "imageXorKey": None}

    _sample_path, enc16, sample_xor = sample
    codes = collect_kvcomm_codes(xwechat_root, user_home=user_home)
    wxids = candidate_wxids_for_account(account_dir_name)
    if not codes or not wxids:
        return {"imageAesKey": None, "imageXorKey": sample_xor}

    cand_to_code: Dict[str, int] = {}
    ordered_cands: List[str] = []
    for wx in wxids:
        for code in codes:
            k16 = hashlib.md5(f"{code}{wx}".encode("utf-8")).hexdigest()[:16]
            if k16 not in cand_to_code:
                cand_to_code[k16] = code
                ordered_cands.append(k16)

    matched_aes = _verify_aes16_candidates(ordered_cands, enc16)
    if matched_aes:
        matched_code = cand_to_code[matched_aes]
        xor_val = sample_xor if sample_xor is not None else int(matched_code & 0xFF)
        return {"imageAesKey": matched_aes, "imageXorKey": xor_val, "matchedUin": int(matched_code)}

    return {"imageAesKey": None, "imageXorKey": sample_xor, "matchedUin": None}
