#!/usr/bin/env python3
"""
微信多媒体资产解密与语音转写引擎 (MediaDecoder)
负责将微信的语音消息 (SILK v3) 转换为标准 WAV 音频，并通过本地 Whisper ASR 转写为文字；
支持解密微信 4.x / 3.x 本地加密图片 (.dat) 文件并生成预览。
"""

import ctypes
import os
import re
import sys
import json
import struct
import sqlite3
import hashlib
import io
import tempfile
import shutil
import subprocess
import threading
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Optional, Dict, Any, Tuple, List

# 仅在当前解释器为 Python 3.9 时补充用户目录 site-packages，避免跨大版本混入二进制扩展
if sys.version_info[:2] == (3, 9):
    user_site = Path.home() / "Library/Python/3.9/lib/python/site-packages"
    if user_site.exists() and str(user_site) not in sys.path:
        sys.path.insert(0, str(user_site))
_lib_dir = Path(__file__).resolve().parent.parent / "lib"
if _lib_dir.exists() and str(_lib_dir) not in sys.path:
    sys.path.insert(0, str(_lib_dir))

try:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.backends import default_backend
except ImportError:
    Cipher = None

_LIBSYSTEM = None
if Cipher is None and sys.platform == "darwin":
    try:
        _LIBSYSTEM = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    except OSError:
        _LIBSYSTEM = None

try:
    import pilk
except ImportError:
    pilk = None

try:
    import whisper
    _whisper_model = None
except ImportError:
    whisper = None
    _whisper_model = None

try:
    from PIL import Image
except ImportError:
    Image = None


def is_valid_image(data: bytes) -> bool:
    """严格校验图片数据流是否完整无损坏（防撕裂、截断与乱码）"""
    if not data or len(data) < 16:
        return False
    if Image is None:
        return True
    try:
        import io
        img = Image.open(io.BytesIO(data))
        img.load()
        return True
    except Exception:
        return False


class MediaDecoder:
    """微信富媒体资产解码引擎"""

    DEFAULT_XOR_KEY = 0xDF  # 实测验证的微信 4.x 图片 XOR 密钥
    DEFAULT_AES_KEY = b"3416b444121d6acb"  # 微信 4.x 图片 AES-128-ECB 密钥
    V1_AES_KEY = b"cfcd208495d565ef"  # 微信 4.x V1 固定 AES-128-ECB 密钥

    def __init__(
        self,
        decrypted_dir: Path = Path("decrypted"),
        exports_dir: Path = Path("exports"),
        config_path: Optional[Path] = Path("config.json"),
        read_only: bool = False,
        account: Optional[str] = None,
        keychain_backend: Any = None,
    ):
        self.decrypted_dir = Path(decrypted_dir)
        self.exports_dir = Path(exports_dir)
        self.media_export_dir = self.exports_dir / "media"
        self.read_only = bool(read_only)
        if not self.read_only:
            self.media_export_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = Path(config_path) if config_path is not None else None
        self._requested_account = str(account or "").strip() or None
        self._keychain_backend = keychain_backend

        self._voice_cache: Dict[int, Dict[str, Any]] = {}
        # A hash can occur in more than one session or month.  Keep every
        # candidate instead of silently overwriting all but the last one; the
        # resolver below chooses the best valid pixel dimensions.
        self._image_index: Dict[str, List[Path]] = {}
        self._indexed = False
        self._hardlink_index: Dict[str, List[Path]] = {}
        self._hardlink_loaded_mtime: float = -1.0
        self._kvcomm_candidates: Optional[List[Tuple[bytes, int]]] = None
        self._emoticon_locks_guard = threading.Lock()
        self._emoticon_locks: Dict[str, threading.Lock] = {}

        self.attach_dir: Optional[Path] = None
        self.db_base_dir: str = ""
        self.my_wxid: str = ""
        self.xor_key = self.DEFAULT_XOR_KEY
        self.aes_key = self.DEFAULT_AES_KEY
        self._load_config()

    def _load_config(self):
        """通过 AccountManager 或 config.json 读取当前/指定账号的附件目录与图片密钥"""
        if self.config_path is not None and self.config_path.exists():
            try:
                from modules.account_manager import AccountManager

                mgr = AccountManager(
                    config_path=self.config_path,
                    keychain_backend=self._keychain_backend,
                    read_only=True,
                )
                rec = mgr.resolve_account_record(self._requested_account)
                my_wxid = str(rec.get("wxid") or "").strip()
                db_base = str(rec.get("dbPath") or "").strip()
                if db_base:
                    self.db_base_dir = db_base
                if my_wxid:
                    self.my_wxid = my_wxid
                if db_base and my_wxid:
                    p = Path(db_base).expanduser() / my_wxid / "msg" / "attach"
                    if p.exists():
                        self.attach_dir = p

                sec_res = mgr.resolve_account_secret(my_wxid) if my_wxid else {"secret": None}
                sec = sec_res.get("secret") or {}
                xor_val = sec.get("imageXorKey", rec.get("imageXorKey"))
                if xor_val is not None:
                    self.xor_key = int(xor_val)
                aes_val = str(sec.get("imageAesKey") or rec.get("imageAesKey") or "").strip()
                if aes_val:
                    self.aes_key = aes_val[:16].encode()
            except Exception:
                try:
                    with open(self.config_path, "r", encoding="utf-8") as f:
                        cfg = json.load(f)
                    db_base = cfg.get("dbPath", "")
                    my_wxid = cfg.get("myWxid", "")
                    if db_base:
                        self.db_base_dir = str(db_base).strip()
                    if my_wxid:
                        self.my_wxid = str(my_wxid).strip()
                    if db_base and my_wxid:
                        p = Path(db_base) / my_wxid / "msg" / "attach"
                        if p.exists():
                            self.attach_dir = p
                    if "imageXorKey" in cfg:
                        self.xor_key = int(cfg["imageXorKey"])
                    if "imageAesKey" in cfg:
                        k = str(cfg["imageAesKey"]).strip()
                        if k:
                            self.aes_key = k[:16].encode()
                except Exception:
                    pass

        if not self.attach_dir:
            candidates = list(Path.home().glob("Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/*/msg/attach"))
            if candidates:
                self.attach_dir = candidates[0]
                if not self.my_wxid:
                    self.my_wxid = candidates[0].parent.parent.name

    def _get_whisper(self, model_name: str = "base"):
        global _whisper_model
        if _whisper_model is None and whisper is not None:
            try:
                _whisper_model = whisper.load_model(model_name)
            except Exception as e:
                print(f"[!] 警告: 加载 Whisper 模型失败 ({e})", file=sys.stderr)
        return _whisper_model

    def decode_voice(self, svr_id: int, auto_transcribe: bool = True) -> Optional[Dict[str, Any]]:
        """
        根据消息的 server_id (svr_id) 从 media_0.db 中读取并解码语音。
        返回包含 wav 文件路径和转写文本的字典。
        """
        if svr_id in self._voice_cache:
            return self._voice_cache[svr_id]

        from modules.shard_index import discover_shards_in_dir

        media_shards = discover_shards_in_dir(self.decrypted_dir, "media")
        if not media_shards or pilk is None:
            return None

        row = None
        for db_name in media_shards:
            media_db = self.decrypted_dir / db_name
            if not media_db.is_file():
                continue
            conn = sqlite3.connect(media_db.resolve().as_uri() + "?mode=ro", uri=True)
            try:
                conn.execute("PRAGMA query_only = ON")
                row = conn.execute(
                    "SELECT voice_data, create_time FROM VoiceInfo WHERE svr_id = ?", (svr_id,)
                ).fetchone()
                if row and row[0]:
                    break
            except sqlite3.Error:
                row = None
            finally:
                conn.close()

        if not row or not row[0]:
            return None

        voice_raw = row[0]
        create_ts = row[1]

        # 剥离可能存在的 0x02 引导字节
        silk_bytes = voice_raw[1:] if voice_raw.startswith(b"\x02#!SILK_V3") else voice_raw

        wav_filename = f"voice_{svr_id}.wav"
        wav_path = self.media_export_dir / wav_filename

        if not wav_path.exists():
            with tempfile.NamedTemporaryFile(suffix=".silk", delete=False) as f_silk:
                f_silk.write(silk_bytes)
                tmp_silk = f_silk.name
            try:
                pilk.silk_to_wav(tmp_silk, str(wav_path), rate=24000)
            except Exception as e:
                print(f"[!] SILK 转码失败 (svr_id={svr_id}): {e}", file=sys.stderr)
                return None
            finally:
                if os.path.exists(tmp_silk):
                    os.unlink(tmp_silk)

        text = ""
        if auto_transcribe:
            model = self._get_whisper("base")
            if model:
                try:
                    res = model.transcribe(str(wav_path), language="zh", fp16=False)
                    text = res.get("text", "").strip()
                except Exception as e:
                    print(f"[!] Whisper 转写失败 (svr_id={svr_id}): {e}", file=sys.stderr)

        result = {
            "svr_id": svr_id,
            "create_time": create_ts,
            "wav_path": str(wav_path),
            "wav_filename": wav_filename,
            "size_bytes": wav_path.stat().st_size if wav_path.exists() else 0,
            "transcription": text,
        }
        self._voice_cache[svr_id] = result
        return result

    @staticmethod
    def _aes_ecb_decrypt(aes_key: bytes, data: bytes) -> Optional[bytes]:
        if not aes_key or not data or (len(data) % 16) != 0:
            return None
        if Cipher is not None:
            cipher = Cipher(algorithms.AES(aes_key), modes.ECB(), backend=default_backend())
            decryptor = cipher.decryptor()
            return decryptor.update(data) + decryptor.finalize()
        if _LIBSYSTEM is not None:
            out_buf = ctypes.create_string_buffer(len(data) + 16)
            moved = ctypes.c_size_t(0)
            # kCCDecrypt=1, kCCAlgorithmAES=0, kCCOptionECBMode=2 (no PKCS7 auto-strip)
            status = _LIBSYSTEM.CCCrypt(
                ctypes.c_uint32(1),
                ctypes.c_uint32(0),
                ctypes.c_uint32(2),
                ctypes.c_char_p(aes_key),
                ctypes.c_size_t(len(aes_key)),
                None,
                ctypes.c_char_p(data),
                ctypes.c_size_t(len(data)),
                out_buf,
                ctypes.c_size_t(len(out_buf)),
                ctypes.byref(moved),
            )
            if status == 0:
                return out_buf.raw[: moved.value]
        return None

    def _get_kvcomm_key_pairs(self) -> List[Tuple[bytes, int]]:
        """只读扫描本机 kvcomm 目录推导候选 V2 图片密钥，防止微信更新/切换轮换后配置失效。"""
        if self._kvcomm_candidates is not None:
            return self._kvcomm_candidates
        pairs: List[Tuple[bytes, int]] = []
        raw_acct = self.my_wxid.strip()
        if not raw_acct and self.attach_dir:
            try:
                raw_acct = self.attach_dir.parent.parent.name.strip()
            except Exception:
                raw_acct = ""
        names: List[str] = []
        if raw_acct:
            stripped = re.sub(r"_[0-9a-fA-F]{4}$", "", raw_acct)
            if stripped and stripped not in names:
                names.append(stripped)
            if raw_acct.startswith("wxid_") and raw_acct.count("_") > 1:
                base_wx = "_".join(raw_acct.split("_", 2)[:2])
                if base_wx and base_wx not in names:
                    names.append(base_wx)
            if raw_acct not in names:
                names.append(raw_acct)

        kv_dirs: List[Path] = []
        if self.attach_dir and "xwechat_files" in self.attach_dir.parts:
            idx = self.attach_dir.parts.index("xwechat_files")
            docs = Path(*self.attach_dir.parts[:idx])
            kv_dirs.extend([docs / "app_data/net/kvcomm", docs / "xwechat/net/kvcomm"])
            if idx > 1:
                cont = Path(*self.attach_dir.parts[: idx - 1])
                kv_dirs.append(cont / "Library/Application Support/com.tencent.xinWeChat/xwechat/net/kvcomm")
        kv_dirs.append(Path.home() / "Library/Containers/com.tencent.xinWeChat/Data/Documents/app_data/net/kvcomm")

        codes: set[int] = set()
        for kd in kv_dirs:
            try:
                if not kd.is_symlink() and kd.is_dir():
                    for entry in kd.iterdir():
                        m = re.fullmatch(r"key_(\d+)(?:_.*)?", entry.name)
                        if m:
                            codes.add(int(m.group(1)))
            except OSError:
                continue

        seen: set[Tuple[bytes, int]] = set()
        for code in sorted(codes, key=lambda c: (c == 0, c)):
            xk = code & 0xFF
            for nm in names:
                ak = hashlib.md5(f"{code}{nm}".encode("utf-8")).hexdigest()[:16].encode("ascii")
                if (ak, xk) not in seen:
                    seen.add((ak, xk))
                    pairs.append((ak, xk))
        self._kvcomm_candidates = pairs
        return pairs

    @classmethod
    def _classify_or_convert_image(cls, raw_img: bytes) -> Optional[Tuple[bytes, str]]:
        if not raw_img or len(raw_img) < 8:
            return None
        if raw_img.startswith(b"\xff\xd8\xff"):
            return raw_img, "jpg"
        if raw_img.startswith(b"\x89PNG"):
            return raw_img, "png"
        if raw_img.startswith(b"GIF8"):
            return raw_img, "gif"
        if len(raw_img) >= 12 and raw_img[:4] == b"RIFF" and raw_img[8:12] == b"WEBP":
            return raw_img, "webp"
        if raw_img.startswith(b"BM") and len(raw_img) > 26:
            return raw_img, "bmp"
        if raw_img.startswith(b"wxgf"):
            converted = cls._wxgf_to_image_bytes(raw_img)
            if converted:
                sub = cls._classify_or_convert_image(converted)
                if sub:
                    return sub
            return raw_img, "wxgf"
        if len(raw_img) > 16 and raw_img[4:8] == b"ftyp":
            brand = raw_img[8:32].lower()
            if any(tag in brand for tag in (b"heic", b"heix", b"hevc", b"mif1", b"msf1", b"avif", b"avis")):
                converted = cls._heif_to_image_bytes(raw_img)
                if converted:
                    sub = cls._classify_or_convert_image(converted)
                    if sub:
                        return sub
        return None

    def decrypt_raw_dat(self, data: bytes) -> Optional[Tuple[bytes, str]]:
        """
        解密微信 .dat 字节流。
        自动识别 WeChat 4.x V2 / V1 复合加密格式 (AES-128-ECB + XOR) 及 3.x 纯 XOR 格式。
        返回 (解密后的二进制数据, 后缀名 如 'jpg' / 'png')。
        """
        if not data or len(data) < 16:
            return None

        # 1. 微信 4.x V2 / V1 复合加密格式
        if data.startswith((b"\x07\x08V2\x08\x07", b"\x07\x08V1\x08\x07")):
            try:
                is_v1 = data.startswith(b"\x07\x08V1\x08\x07")
                header, rest = data[:0xF], data[0xF:]
                _signature, aes_size, xor_size = struct.unpack("<6sLLx", header)
                cipher_aes_size = aes_size + (16 - (aes_size % 16))
                if cipher_aes_size > len(rest) - xor_size:
                    return None
                aes_data = rest[:cipher_aes_size]

                key_trials: List[Tuple[bytes, int]] = []
                if is_v1:
                    key_trials.append((self.V1_AES_KEY, self.xor_key))
                key_trials.append((self.aes_key, self.xor_key))
                for cand_pair in self._get_kvcomm_key_pairs():
                    if cand_pair not in key_trials:
                        key_trials.append(cand_pair)

                for cand_aes, cand_xor in key_trials:
                    decrypted_aes = self._aes_ecb_decrypt(cand_aes, aes_data)
                    if not decrypted_aes:
                        continue
                    pad_len = decrypted_aes[-1]
                    if not (0 < pad_len <= 16 and all(b == pad_len for b in decrypted_aes[-pad_len:])):
                        continue
                    unpadded = decrypted_aes[:-pad_len]
                    if xor_size > 0:
                        raw_data = rest[cipher_aes_size : len(rest) - xor_size]
                        xor_data = rest[len(rest) - xor_size :]
                        xored_data = bytes(b ^ cand_xor for b in xor_data)
                    else:
                        raw_data = rest[cipher_aes_size:]
                        xored_data = b""

                    final_image = unpadded + raw_data + xored_data
                    classified = self._classify_or_convert_image(final_image)
                    if classified is not None:
                        return classified
                return None
            except Exception as e:
                print(f"[!] V1/V2 解密异常: {e}", file=sys.stderr)
                return None

        # 2. 明文标准图片（部分缓存直接为明文）
        direct = self._classify_or_convert_image(data)
        if direct is not None and direct[1] != "wxgf":
            return direct

        # 3. 微信 3.x 经典纯 XOR 格式
        xor_key = self.xor_key
        first_b = data[0]
        if (first_b ^ 0xFF) == (data[1] ^ 0xD8):
            xor_key = first_b ^ 0xFF
        elif (first_b ^ 0x89) == (data[1] ^ 0x50):
            xor_key = first_b ^ 0x89

        decrypted = bytes(b ^ xor_key for b in data)
        classified = self._classify_or_convert_image(decrypted)
        if classified is not None:
            return classified

        return decrypted, "jpg"

    @classmethod
    def _heif_to_image_bytes(cls, data: bytes) -> Optional[bytes]:
        """将 HEIC/AVIF 容器在本地转换为 PNG（优先使用 macOS 原生 sips，兜底 ffmpeg）。"""
        if not data or len(data) > 64 * 1024 * 1024:
            return None
        sips = shutil.which("sips") or ("/usr/bin/sips" if Path("/usr/bin/sips").is_file() else None)
        if sips:
            try:
                with tempfile.TemporaryDirectory(prefix="wx_heif_") as td:
                    src = Path(td) / "in.heic"
                    dst = Path(td) / "out.png"
                    src.write_bytes(data)
                    res = subprocess.run(
                        [sips, "-s", "format", "png", str(src), "--out", str(dst)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=15,
                        check=False,
                    )
                    if res.returncode == 0 and dst.is_file():
                        out = dst.read_bytes()
                        if cls._inspect_image_bytes(out):
                            return out
            except (OSError, subprocess.SubprocessError):
                pass
        ffmpeg = cls._ffmpeg_path()
        if ffmpeg:
            try:
                completed = subprocess.run(
                    [
                        ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                        "-i", "pipe:0", "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "pipe:1",
                    ],
                    input=data,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=20,
                    check=False,
                )
                out = completed.stdout or b""
                if completed.returncode == 0 and cls._inspect_image_bytes(out):
                    return out
            except (OSError, subprocess.SubprocessError):
                pass
        return None

    @staticmethod
    def _ffmpeg_path() -> Optional[str]:
        """Resolve a local ffmpeg binary without assuming a package manager."""
        configured = str(os.environ.get("WECHAT_FFMPEG_PATH", "")).strip()
        if configured and Path(configured).is_file():
            return configured
        found = shutil.which("ffmpeg")
        if found:
            return found
        for candidate in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
            if Path(candidate).is_file():
                return candidate
        return None

    @classmethod
    def _wxgf_to_image_bytes(cls, data: bytes) -> Optional[bytes]:
        """Convert a WeChat `wxgf` HEVC still image to a normal PNG.

        `wxgf` is not a normal image format: after the four-byte magic it is
        an Annex-B HEVC still-picture stream.  ffmpeg can decode that stream
        directly on macOS/Linux.  This helper is deliberately bounded and
        one-shot so opening an image never starts a bulk media conversion.
        """
        if not data or not data.startswith(b"wxgf"):
            return None
        ffmpeg = cls._ffmpeg_path()
        if not ffmpeg:
            return None
        payload = data[4:]
        if len(payload) < 16 or len(payload) > 64 * 1024 * 1024:
            return None
        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-f",
            "hevc",
            "-i",
            "pipe:0",
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "pipe:1",
        ]
        try:
            completed = subprocess.run(
                command,
                input=payload,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=20,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        output = completed.stdout or b""
        if completed.returncode != 0 or not output:
            return None
        # Do not trust ffmpeg's exit code alone; ensure the output is a real
        # decodable image before handing it to the quality selector.
        return output if cls._inspect_image_bytes(output) else None

    def _build_image_index(self):
        """建立全量 attach 目录的 MD5 文件路径快速反向索引"""
        if self._indexed or not self.attach_dir or not self.attach_dir.exists():
            return
        try:
            for session_dir in os.scandir(self.attach_dir):
                if not session_dir.is_dir():
                    continue
                for ym_dir in os.scandir(session_dir.path):
                    if not ym_dir.is_dir():
                        continue
                    img_dir = os.path.join(ym_dir.path, "Img")
                    if os.path.isdir(img_dir):
                        for f in os.scandir(img_dir):
                            if f.name.endswith(".dat"):
                                stem = f.name[:-4].lower()
                                self._image_index.setdefault(stem, []).append(Path(f.path))
            self._indexed = True
        except Exception as e:
            print(f"[!] 构建图片索引异常: {e}", file=sys.stderr)

    @staticmethod
    def _inspect_image_bytes(data: bytes) -> Optional[Tuple[int, int, str]]:
        """Validate an image and return (width, height, format)."""
        if not data or Image is None:
            return None
        try:
            with Image.open(io.BytesIO(data)) as image:
                image.load()
                width, height = image.size
                image_format = str(image.format or "").lower()
            if width <= 0 or height <= 0:
                return None
            return width, height, image_format
        except Exception:
            return None

    @staticmethod
    def _image_variant(path: Path) -> Tuple[str, int]:
        """Return a human-readable source variant and tie-break rank."""
        name = path.name.lower()
        if name.endswith("_h.dat"):
            return "hd", 3
        if name.endswith("_b.dat"):
            # `cache/.../Message/<session>/Bubble/*_b.dat` is a local medium
            # fallback.  It is better than a 180px thumbnail but is not the
            # original, so it must never win a same-size tie over `_h.dat` or
            # a standard attach image.
            return "bubble", 1
        if name.endswith("_t.dat"):
            return "thumbnail", 1
        if name.endswith(".dat"):
            return "standard", 2
        return "cache", 0

    @staticmethod
    def _quality_label(variant: str, width: int, height: int) -> str:
        # `_t.dat` is an explicit WeChat thumbnail marker.  A cached file with
        # the same small dimensions is treated the same way so the UI never
        # calls a 180×120 asset “高清原图”.
        if variant == "thumbnail" or max(width, height) <= 320:
            return "thumbnail"
        if max(width, height) >= 1000 or width * height >= 1_000_000:
            return "hd"
        return "standard"

    def _ensure_hardlink_index(self) -> None:
        """只读加载 decrypted/hardlink.db，把跨群/转发复用的内容 MD5 映射到物理 .dat 原图路径。"""
        hl_db = self.decrypted_dir / "hardlink.db"
        if not self.attach_dir or not self.attach_dir.exists() or not hl_db.is_file():
            return
        try:
            mt = hl_db.stat().st_mtime
        except OSError:
            return
        if self._hardlink_loaded_mtime == mt and self._hardlink_index:
            return
        index: Dict[str, List[Path]] = {}
        try:
            conn = sqlite3.connect(hl_db.resolve().as_uri() + "?mode=ro", uri=True)
            conn.execute("PRAGMA query_only = ON")
            try:
                dir_map = {
                    int(rid): str(uname or "")
                    for rid, uname in conn.execute("SELECT rowid, username FROM dir2id").fetchall()
                }
                rows = conn.execute(
                    "SELECT md5, file_name, dir1, dir2 FROM image_hardlink_info_v4"
                ).fetchall()
                attach_resolved = self.attach_dir.resolve()
                for md5_val, fname, d1, d2 in rows:
                    m_key = str(md5_val or "").strip().lower()
                    f_str = str(fname or "").strip()
                    if len(m_key) != 32 or not f_str or "/" in f_str or "\\" in f_str:
                        continue
                    s1 = dir_map.get(int(d1 or 0), "")
                    s2 = dir_map.get(int(d2 or 0), "")
                    for a, b in ((s1, s2), (s2, s1)):
                        if not a or not b:
                            continue
                        cand = self.attach_dir / a / b / "Img" / f_str
                        try:
                            if not cand.is_symlink() and cand.is_file():
                                cand.resolve().relative_to(attach_resolved)
                                index.setdefault(m_key, []).append(cand)
                                break
                        except (OSError, ValueError):
                            continue
            finally:
                conn.close()
            self._hardlink_index = index
            self._hardlink_loaded_mtime = mt
        except Exception:
            pass

    def _lookup_message_related_md5s(self, session_username: str, img_md5: str) -> List[str]:
        """当主附件哈希仅命中缩略图或缺失时，跨全部消息分片只读反查同会话消息 XML 中的原始 md5 以联动 hardlink.db。"""
        if not session_username or not img_md5:
            return []
        from modules.shard_index import discover_shards_in_dir
        from parser import decompress_wechat_payload

        shards = discover_shards_in_dir(self.decrypted_dir, "message")
        if not shards:
            return []
        tname = "Msg_" + hashlib.md5(session_username.encode()).hexdigest()
        qt = '"' + tname.replace('"', '""') + '"'
        extra: List[str] = []
        needle_b = img_md5.encode("ascii")

        for db_name in shards:
            msg_db = self.decrypted_dir / db_name
            if not msg_db.is_file():
                continue
            try:
                conn = sqlite3.connect(msg_db.resolve().as_uri() + "?mode=ro", uri=True)
                conn.execute("PRAGMA query_only = ON")
                try:
                    exists = conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tname,)
                    ).fetchone()
                    if not exists:
                        continue
                    rows = conn.execute(
                        f"SELECT message_content, compress_content, packed_info_data FROM {qt} WHERE local_type = 3 ORDER BY create_time DESC LIMIT 400"
                    ).fetchall()
                    for mc, cc, packed in rows:
                        p_bytes = packed if isinstance(packed, bytes) else b""
                        if needle_b not in p_bytes.lower():
                            raw_check = decompress_wechat_payload(mc) or decompress_wechat_payload(cc) or ""
                            if img_md5 not in raw_check.lower():
                                continue
                            raw_txt = raw_check
                        else:
                            raw_txt = decompress_wechat_payload(mc) or decompress_wechat_payload(cc) or ""
                        for h in re.findall(rb"[a-fA-F0-9]{32}", p_bytes):
                            hs = h.decode("ascii").lower()
                            if hs != img_md5 and hs not in extra:
                                extra.append(hs)
                        for m in re.findall(r'md5="([a-fA-F0-9]{32})"', raw_txt):
                            ms = m.lower()
                            if ms != img_md5 and ms not in extra:
                                extra.append(ms)
                        if extra:
                            break
                finally:
                    conn.close()
                if extra:
                    break
            except Exception:
                continue
        return extra

    def _resolve_best_image_bytes(
        self,
        session_username: str,
        img_md5: str,
        prefer_hd: bool = True,
        allow_cleanup: bool = True,
        content_md5: str = "",
    ) -> Optional[Tuple[Path, bytes, int, int, str, int]]:
        """Resolve the highest-resolution valid local image in memory."""
        if not img_md5:
            return None
        img_md5 = img_md5.lower().strip()
        content_md5 = str(content_md5 or "").lower().strip()

        # 1. Inspect existing derived exports, but do not trust file size as a
        # proxy for image quality.
        image_candidates: List[Tuple[Path, bytes, int, int, str, int]] = []
        if self.media_export_dir.exists():
            for ext in ("png", "jpg", "jpeg", "gif", "webp"):
                cf = self.media_export_dir / f"{img_md5}.{ext}"
                if cf.exists() and cf.stat().st_size > 0:
                    try:
                        raw = cf.read_bytes()
                        inspected = self._inspect_image_bytes(raw)
                        if inspected:
                            width, height, _fmt = inspected
                            variant, rank = self._image_variant(cf)
                            image_candidates.append((cf, raw, width, height, variant, rank))
                        elif allow_cleanup and not self.read_only:
                            # 主动剔除损坏的残留缓存
                            cf.unlink(missing_ok=True)
                    except Exception:
                        pass

        # 2. 优先在当前会话的 attach 子目录下定位。
        candidates: List[Path] = []
        if self.attach_dir and self.attach_dir.exists() and session_username:
            session_md5 = hashlib.md5(session_username.encode()).hexdigest()
            session_path = self.attach_dir / session_md5
            if session_path.exists():
                for p in session_path.glob(f"*/Img/{img_md5}*.dat"):
                    candidates.append(p)

            # The desktop client also keeps a medium-sized bubble image in a
            # month-partitioned cache.  It is a useful local fallback when an
            # attach original was evicted, and the targeted path avoids a
            # recursive scan of the very large cache tree.
            account_dir = self.attach_dir.parent.parent
            cache_root = account_dir / "cache"
            if cache_root.is_dir():
                try:
                    for month_dir in cache_root.iterdir():
                        bubble_dir = month_dir / "Message" / session_md5 / "Bubble"
                        if not bubble_dir.is_dir():
                            continue
                        candidates.extend(bubble_dir.glob(f"{img_md5}*.dat"))
                except OSError:
                    pass

        # 3. 若会话目录下未直接找到，利用快速索引查找；即使找到会话
        # 候选，也补入全局同 hash 的文件以便质量比较。
        if not candidates or not self._indexed:
            if not self._indexed:
                self._build_image_index()
        for suffix in ("_h", "", "_t"):
            key = f"{img_md5}{suffix}"
            candidates.extend(self._image_index.get(key, []))

        # 3b. 联动 hardlink.db 查找跨会话/转发去重的原图或高清图。
        self._ensure_hardlink_index()
        if self._hardlink_index:
            candidates.extend(self._hardlink_index.get(img_md5, []))
            if content_md5 and len(content_md5) == 32:
                candidates.extend(self._hardlink_index.get(content_md5, []))
                for suffix in ("_h", "", "_t"):
                    candidates.extend(self._image_index.get(f"{content_md5}{suffix}", []))

        def _evaluate_paths(paths_to_check: List[Path]) -> None:
            deduped = list(dict.fromkeys(paths_to_check))
            deduped.sort(key=lambda p: -self._image_variant(p)[1])
            seen_paths = {item[0] for item in image_candidates}
            for c in deduped:
                if c in seen_paths or not c.exists():
                    continue
                seen_paths.add(c)
                try:
                    res = self.decrypt_raw_dat(c.read_bytes())
                except Exception:
                    continue
                if not res:
                    continue
                d_bytes, ext = res
                if ext in ("jpg", "jpeg", "png", "gif", "webp", "bmp"):
                    inspected = self._inspect_image_bytes(d_bytes)
                    if inspected:
                        width, height, _fmt = inspected
                        variant, rank = self._image_variant(c)
                        image_candidates.append((c, d_bytes, width, height, variant, rank))

        _evaluate_paths(candidates)

        # 3c. 若当前仅拿到缩略图（<=320px）或完全未命中，且调用方未显式传 content_md5，
        # 自动从同会话消息记录反查 XML md5 并在 hardlink.db / 全局索引二次救援。
        best_edge_so_far = max((max(it[2], it[3]) for it in image_candidates), default=0)
        if best_edge_so_far <= 320 and not content_md5 and session_username and self._hardlink_index:
            extra_hashes = self._lookup_message_related_md5s(session_username, img_md5)
            rescue_paths: List[Path] = []
            for eh in extra_hashes:
                rescue_paths.extend(self._hardlink_index.get(eh, []))
                for suffix in ("_h", "", "_t"):
                    rescue_paths.extend(self._image_index.get(f"{eh}{suffix}", []))
            if rescue_paths:
                _evaluate_paths(rescue_paths)

        if not image_candidates:
            return None

        # Prefer pixel area, then the longest edge, then source rank.  This
        # handles cases where WeChat's standard `.dat` is actually larger than
        # `_h.dat`, while retaining `_h` as the deterministic tie-breaker.
        return max(
            image_candidates,
            key=lambda item: (item[2] * item[3], max(item[2], item[3]), item[5], len(item[1])),
        )

    @staticmethod
    def _detect_mime_and_ext(image_bytes: bytes) -> Tuple[str, str]:
        if image_bytes.startswith(b"\x89PNG"):
            return "image/png", "png"
        if image_bytes.startswith(b"GIF8"):
            return "image/gif", "gif"
        if image_bytes.startswith(b"RIFF") and image_bytes[8:12] == b"WEBP":
            return "image/webp", "webp"
        if image_bytes.startswith(b"BM"):
            return "image/bmp", "bmp"
        return "image/jpeg", "jpg"

    def decrypt_image_bytes(
        self,
        session_username: str,
        img_md5: str,
        prefer_hd: bool = True,
        content_md5: str = "",
    ) -> Optional[Dict[str, Any]]:
        """Read-only in-memory image decryption; never creates or writes files."""
        resolved = self._resolve_best_image_bytes(
            session_username,
            img_md5,
            prefer_hd=prefer_hd,
            allow_cleanup=False,
            content_md5=content_md5,
        )
        if resolved is None:
            return None
        _best_path, best_bytes, width, height, variant, _rank = resolved
        mime, ext = self._detect_mime_and_ext(best_bytes)
        quality = self._quality_label(variant, width, height)
        return {
            "payload": best_bytes,
            "mime": mime,
            "ext": ext,
            "width": width,
            "height": height,
            "variant": variant,
            "quality": quality,
            "source": "local-cache" if variant in ("cache", "bubble") else "wechat-attach",
            "bytes": len(best_bytes),
        }

    def get_or_decrypt_image_info(
        self,
        session_username: str,
        img_md5: str,
        prefer_hd: bool = True,
        content_md5: str = "",
    ) -> Optional[Dict[str, Any]]:
        """Resolve the highest *valid* local image and expose its provenance.

        The old implementation returned the first valid export whose file was
        larger than 15 KB.  A WeChat thumbnail can easily exceed that size, so
        a stale thumbnail export could permanently mask a later `_h.dat`
        original.  We now inspect all local variants and compare dimensions.
        """
        resolved = self._resolve_best_image_bytes(
            session_username,
            img_md5,
            prefer_hd=prefer_hd,
            allow_cleanup=not self.read_only,
            content_md5=content_md5,
        )
        if resolved is None:
            return None
        best_path, best_bytes, width, height, variant, _rank = resolved

        if best_path.parent != self.media_export_dir:
            if self.read_only:
                out_path = best_path
            else:
                _mime, best_ext = self._detect_mime_and_ext(best_bytes)
                out_path = self.media_export_dir / f"{img_md5.lower().strip()}.{best_ext}"
                try:
                    self.media_export_dir.mkdir(parents=True, exist_ok=True)
                    out_path.write_bytes(best_bytes)
                except OSError:
                    return None
        else:
            out_path = best_path

        quality = self._quality_label(variant, width, height)
        return {
            "path": out_path,
            "width": width,
            "height": height,
            "variant": variant,
            "quality": quality,
            "source": "local-cache" if variant in ("cache", "bubble") else "wechat-attach",
            "bytes": len(best_bytes),
        }

    def get_or_decrypt_image(
        self,
        session_username: str,
        img_md5: str,
        prefer_hd: bool = True,
        content_md5: str = "",
    ) -> Optional[Path]:
        """Backward-compatible path-only image resolver."""
        info = self.get_or_decrypt_image_info(
            session_username, img_md5, prefer_hd=prefer_hd, content_md5=content_md5
        )
        return info.get("path") if info else None

    def decrypt_dat_image(self, dat_path: Path, output_filename: Optional[str] = None) -> Optional[Path]:
        """兼容旧接口"""
        dat_path = Path(dat_path)
        if not dat_path.exists():
            return None
        res = self.decrypt_raw_dat(dat_path.read_bytes())
        if not res:
            return None
        dec_bytes, ext = res
        out_name = output_filename or f"{dat_path.stem}.{ext}"
        out_path = self.media_export_dir / out_name
        out_path.write_bytes(dec_bytes)
        return out_path

    # ------------------------------------------------------------------
    # 自定义表情包 / GIF 动图 (local_type == 47) 解码与缓存
    # ------------------------------------------------------------------

    _ALLOWED_EMOTICON_HOST_SUFFIXES = (
        ".tc.qq.com",
        ".weixin.qq.com",
        ".qpic.cn",
        ".gtimg.com",
    )

    @classmethod
    def _is_safe_wechat_emoticon_url(cls, raw_url: str) -> bool:
        u = str(raw_url or "").strip()
        if not u:
            return False
        try:
            parsed = urllib.parse.urlsplit(u)
        except Exception:
            return False
        if parsed.scheme.lower() not in ("http", "https"):
            return False
        if parsed.username or parsed.password:
            return False
        host = (parsed.hostname or "").lower().rstrip(".")
        if not host:
            return False
        return any(
            host == sfx.lstrip(".") or host.endswith(sfx)
            for sfx in cls._ALLOWED_EMOTICON_HOST_SUFFIXES
        )

    @staticmethod
    def _aes_cbc_decrypt_raw(aes_key: bytes, iv: bytes, data: bytes) -> Optional[bytes]:
        if not aes_key or not iv or len(iv) != 16 or not data:
            return None
        n = (len(data) // 16) * 16
        if n <= 0:
            return None
        body = data[:n]
        if Cipher is not None:
            cipher = Cipher(algorithms.AES(aes_key), modes.CBC(iv), backend=default_backend())
            dec = cipher.decryptor()
            return dec.update(body) + dec.finalize()
        if _LIBSYSTEM is not None:
            out_buf = ctypes.create_string_buffer(len(body) + 16)
            moved = ctypes.c_size_t(0)
            status = _LIBSYSTEM.CCCrypt(
                ctypes.c_uint32(1),
                ctypes.c_uint32(0),
                ctypes.c_uint32(0),
                ctypes.c_char_p(aes_key),
                ctypes.c_size_t(len(aes_key)),
                ctypes.c_char_p(iv),
                ctypes.c_char_p(body),
                ctypes.c_size_t(len(body)),
                out_buf,
                ctypes.c_size_t(len(out_buf)),
                ctypes.byref(moved),
            )
            if status == 0:
                return out_buf.raw[: moved.value]
        return None

    @classmethod
    def _try_decode_emoticon_bytes(
        cls,
        raw: bytes,
        aes_key_hex: str = "",
        expected_len: int = 0,
    ) -> Optional[Tuple[bytes, str]]:
        if not raw or len(raw) < 16:
            return None
        direct = cls._classify_or_convert_image(raw)
        if direct is not None and direct[1] != "wxgf":
            return direct

        clean_hex = str(aes_key_hex or "").strip()
        if len(clean_hex) == 32 and all(c in "0123456789abcdefABCDEF" for c in clean_hex):
            key = bytes.fromhex(clean_hex)
            n = (len(raw) // 16) * 16
            candidates: List[Optional[bytes]] = []
            if n > 0:
                cbc_key = cls._aes_cbc_decrypt_raw(key, key, raw[:n])
                if cbc_key:
                    candidates.append(cbc_key + raw[n:])
                cbc_zero = cls._aes_cbc_decrypt_raw(key, b"\x00" * 16, raw[:n])
                if cbc_zero:
                    candidates.append(cbc_zero + raw[n:])
                ecb_full = cls._aes_ecb_decrypt(key, raw[:n])
                if ecb_full:
                    candidates.append(ecb_full + raw[n:])
            for cand in candidates:
                if not cand:
                    continue
                trimmed_variants = [cand]
                pad = cand[-1]
                if 1 <= pad <= 16 and all(b == pad for b in cand[-pad:]):
                    trimmed_variants.insert(0, cand[:-pad])
                if expected_len and 16 <= expected_len <= len(cand):
                    trimmed_variants.insert(0, cand[:expected_len])
                for tv in trimmed_variants:
                    classified = cls._classify_or_convert_image(tv)
                    if classified is not None and classified[1] != "wxgf":
                        return classified
        return None

    def _lookup_emoticon_db(self, md5: str) -> Dict[str, Any]:
        emo_db = self.decrypted_dir / "emoticon.db"
        if not emo_db.is_file():
            return {}
        conn = sqlite3.connect(emo_db.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            conn.execute("PRAGMA query_only = ON")
            row = conn.execute(
                """
                SELECT caption, aes_key, cdn_url, encrypt_url, thumb_url
                FROM kNonStoreEmoticonTable
                WHERE lower(md5) = ?
                LIMIT 1
                """,
                (md5,),
            ).fetchone()
            if row:
                return {
                    "caption": str(row[0] or "").strip(),
                    "aes_key": str(row[1] or "").strip(),
                    "cdn_url": str(row[2] or "").strip(),
                    "encrypt_url": str(row[3] or "").strip(),
                    "thumb_url": str(row[4] or "").strip(),
                }
        except sqlite3.Error:
            pass
        finally:
            conn.close()
        return {}

    def _iter_local_emoticon_cache_files(self, md5: str) -> List[Path]:
        acct_roots: List[Path] = []
        if self.attach_dir is not None:
            try:
                acct_roots.append(self.attach_dir.parent.parent)
            except Exception:
                pass
        if self.db_base_dir and self.my_wxid:
            p = Path(self.db_base_dir).expanduser() / self.my_wxid
            if p not in acct_roots:
                acct_roots.append(p)

        sub = md5[:2]
        candidates: List[Path] = []
        for root in acct_roots:
            if not root.is_dir():
                continue
            try:
                for month_dir in sorted((root / "cache").glob("*"), reverse=True):
                    emo_dir = month_dir / "Emoticon" / sub
                    if emo_dir.is_dir():
                        for fp in sorted(emo_dir.glob(f"{md5}*")):
                            if fp.is_file():
                                candidates.append(fp)
            except OSError:
                pass
            thumb_dir = root / "business" / "emoticon" / "ThumbStore" / sub
            if thumb_dir.is_dir():
                try:
                    for fp in sorted(thumb_dir.glob(f"{md5}*")):
                        if fp.is_file() and not fp.name.endswith(".icon"):
                            candidates.append(fp)
                except OSError:
                    pass
        return candidates

    def _fetch_safe_emoticon_url(self, raw_url: str, max_bytes: int = 8 * 1024 * 1024) -> Optional[bytes]:
        url = str(raw_url or "").replace("&amp;", "&").strip()
        if not self._is_safe_wechat_emoticon_url(url):
            return None

        outer_cls = self.__class__

        class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                resolved = urllib.parse.urljoin(req.full_url, newurl)
                if not outer_cls._is_safe_wechat_emoticon_url(resolved):
                    raise urllib.error.URLError("Blocked redirect to non-whitelisted host")
                return super().redirect_request(req, fp, code, msg, headers, resolved)

        opener = urllib.request.build_opener(_SafeRedirectHandler)
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"},
        )
        try:
            with opener.open(req, timeout=6) as resp:
                chunks: List[bytes] = []
                total = 0
                while True:
                    blk = resp.read(65536)
                    if not blk:
                        break
                    total += len(blk)
                    if total > max_bytes:
                        return None
                    chunks.append(blk)
                return b"".join(chunks)
        except Exception:
            return None

    @staticmethod
    def _mime_for_ext(ext: str) -> str:
        e = ext.lower().lstrip(".")
        if e == "gif":
            return "image/gif"
        if e == "png":
            return "image/png"
        if e == "webp":
            return "image/webp"
        if e == "bmp":
            return "image/bmp"
        return "image/jpeg"

    def _get_emoticon_lock(self, md5: str) -> threading.Lock:
        with self._emoticon_locks_guard:
            lk = self._emoticon_locks.get(md5)
            if lk is None:
                lk = threading.Lock()
                self._emoticon_locks[md5] = lk
            return lk

    def get_or_decode_emoticon(
        self,
        md5: str,
        meta: Optional[Dict[str, Any]] = None,
        allow_network: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """解析、解密或按白名单拉取微信表情包 (type=47)，落盘缓存到 exports/media/emoticon_<md5>.<ext>。"""
        clean_md5 = str(md5 or "").lower().strip()
        if len(clean_md5) != 32 or any(c not in "0123456789abcdef" for c in clean_md5):
            return None

        with self._get_emoticon_lock(clean_md5):
            for ext in ("gif", "png", "webp", "jpg", "bmp"):
                cached = self.media_export_dir / f"emoticon_{clean_md5}.{ext}"
                try:
                    if cached.is_file() and cached.stat().st_size > 16:
                        return {
                            "path": cached,
                            "mime": self._mime_for_ext(ext),
                            "data": None,
                        }
                except OSError:
                    continue

            merged: Dict[str, Any] = {}
            db_meta = self._lookup_emoticon_db(clean_md5)
            if db_meta:
                merged.update(db_meta)
            if meta:
                for k, v in meta.items():
                    if v and (not merged.get(k)):
                        merged[k] = v

            aes_key = str(merged.get("aes_key") or "").strip()
            try:
                expected_len = int(merged.get("expected_len") or 0)
            except (TypeError, ValueError):
                expected_len = 0

            decoded: Optional[Tuple[bytes, str]] = None

            # 1. 优先尝试本机微信缓存目录解码
            for local_fp in self._iter_local_emoticon_cache_files(clean_md5):
                try:
                    raw_local = local_fp.read_bytes()
                except OSError:
                    continue
                decoded = self._try_decode_emoticon_bytes(raw_local, aes_key, expected_len)
                if decoded is not None:
                    break

            # 2. 若本机缓存未命中或为专有容器，走微信官方表情 CDN 白名单下载并解密缓存
            if decoded is None and allow_network:
                for field in ("cdn_url", "encrypt_url", "thumb_url"):
                    u = str(merged.get(field) or "").strip()
                    if not u:
                        continue
                    body = self._fetch_safe_emoticon_url(u)
                    if not body:
                        continue
                    decoded = self._try_decode_emoticon_bytes(
                        body,
                        aes_key,
                        expected_len if field != "thumb_url" else 0,
                    )
                    if decoded is not None:
                        break

            if decoded is None:
                return None

            img_bytes, ext = decoded
            mime = self._mime_for_ext(ext)
            if self.read_only:
                return {"path": None, "mime": mime, "data": img_bytes}

            try:
                self.media_export_dir.mkdir(parents=True, exist_ok=True)
                out_path = self.media_export_dir / f"emoticon_{clean_md5}.{ext}"
                tmp_path = self.media_export_dir / f".tmp_emoticon_{clean_md5}_{uuid.uuid4().hex[:8]}"
                try:
                    tmp_path.write_bytes(img_bytes)
                    os.replace(tmp_path, out_path)
                finally:
                    if tmp_path.exists():
                        tmp_path.unlink(missing_ok=True)
                return {"path": out_path, "mime": mime, "data": None}
            except OSError:
                return {"path": None, "mime": mime, "data": img_bytes}
