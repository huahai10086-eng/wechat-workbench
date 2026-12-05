#!/usr/bin/env python3
"""微信朋友圈（Moments）读取、分页与本机媒体缓存解析。

`sns.db` 是本机解密副本，浏览器只应读取它；朋友圈图片优先从微信本机
`cache/*/Sns/Img` 缓存解析，找不到时才把原始 CDN 地址交给前端作为兜底。
原始微信库和缓存文件都不会被本模块修改。
"""

from __future__ import annotations

import datetime
import base64
import copy
import hashlib
import html
import os
import re
import sqlite3
import ssl
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple


# 进程级缓存：server 每次同步都会重建 MomentsBrowser，实例属性缓存会被丢掉，所以放在模块级。
_SNS_ROOTS_CACHE: Dict[str, Tuple[float, Tuple[Path, ...]]] = {}
_SNS_ROOTS_TTL = 60.0
# sns.db(+wal) 签名 -> 已解析的轻量列表（不含本地缓存探测/代理链接），按发布时间倒序
_TIMELINE_CACHE: Dict[str, Tuple[Tuple[Any, ...], List[Dict[str, Any]]]] = {}
_TIMELINE_LOCK = threading.Lock()
# sns.db 路径 -> {(tid|user, 内容摘要): 解析结果}，库更新时增量复用
_ROW_CACHE: Dict[str, Dict[Tuple[str, str], Optional[Dict[str, Any]]]] = {}


class MomentsBrowser:
    """微信朋友圈浏览器（只读）。"""

    def __init__(
        self,
        decrypted_dir: Path,
        parser=None,
        wxid_dir: Optional[Path] = None,
        exports_dir: Optional[Path] = None,
    ):
        self.decrypted_dir = Path(decrypted_dir)
        self.parser = parser
        self.sns_db_path = self.decrypted_dir / "sns.db"
        self.wxid_dir = Path(wxid_dir) if wxid_dir else None
        self.last_stats: Dict[str, int] = {}
        # Remote CDN responses are derived media, kept outside the WeChat
        # container so the source account remains read-only.
        eff_exports = Path(exports_dir) if exports_dir is not None else (self.decrypted_dir.parent / "exports")
        self.remote_cache_dir = eff_exports / "moments_remote"

    @staticmethod
    def _text(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="ignore")
        return str(value)

    @staticmethod
    def _tag(element: Optional[ET.Element]) -> str:
        if element is None or not isinstance(element.tag, str):
            return ""
        return element.tag.rsplit("}", 1)[-1].strip().lower()

    @classmethod
    def _direct_text(cls, element: Optional[ET.Element], *names: str) -> str:
        if element is None:
            return ""
        wanted = {str(name).strip().lower() for name in names if str(name).strip()}
        for child in list(element):
            if cls._tag(child) not in wanted:
                continue
            value = html.unescape(cls._text(child.text)).strip()
            if value:
                return value
        return ""

    @staticmethod
    def _int(value: Any, default: int = 0) -> int:
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            return default

    def _open_sns_db(self) -> Optional[sqlite3.Connection]:
        if not self.sns_db_path.exists():
            return None
        try:
            # mode=ro + query_only keeps the source copy safe even if the
            # desktop service is accidentally handed a write-shaped request.
            conn = sqlite3.connect(
                self.sns_db_path.resolve().as_uri() + "?mode=ro",
                uri=True,
            )
            conn.text_factory = bytes
            conn.execute("PRAGMA query_only = ON")
            return conn
        except (OSError, sqlite3.Error):
            return None

    def _sns_image_roots(self) -> Iterable[Path]:
        if not self.wxid_dir:
            return ()
        # 月份目录很少变化：按账号目录缓存 60 秒，避免列表/单图请求每次都 listdir 微信缓存目录。
        cache_key = str(self.wxid_dir)
        now = time.monotonic()
        hit = _SNS_ROOTS_CACHE.get(cache_key)
        if hit is not None and now - hit[0] < _SNS_ROOTS_TTL:
            return hit[1]
        cache_root = self.wxid_dir / "cache"
        try:
            roots = tuple(
                month / "Sns" / "Img"
                for month in cache_root.iterdir()
                if month.is_dir() and (month / "Sns" / "Img").is_dir()
            )
        except OSError:
            return ()
        _SNS_ROOTS_CACHE[cache_key] = (now, roots)
        return roots

    @staticmethod
    def _normalize_hex32(value: Any) -> str:
        raw = "".join(c for c in str(value or "").lower() if c in "0123456789abcdef")
        return raw[:32] if len(raw) >= 32 else ""

    def _build_local_cache_keys(
        self,
        post_id: Any,
        media_id: Any,
        post_type: Any = 1,
        media_type: Any = 2,
        md5: Any = "",
        alternate_post_id: Any = "",
        prefer_hd: bool = True,
    ) -> List[Tuple[str, str]]:
        """Return ordered (cache_hex32, kind_tag) candidates for `Sns/Img`.

        Real WeChat 4.x local `Sns/Img` caches store:
        - `md5(f"{post_id}_{media_id}_2")` -> full-size HD image (e.g. 1440×1920)
        - `md5(f"{post_id}_{media_id}_1")` -> 9-grid feed thumbnail (~200×267)
        - `md5(f"{post_id}_{media_id}_6")` -> square crop thumbnail (~240×240)
        Putting `post_type` (`1`) ahead of `media_type` (`2`) previously forced
        92%+ of Moments images to return the 200px blurry thumbnail even when
        the 1440×1920 HD original was already cached locally under `_2`.
        """
        post_ids: List[str] = []
        for value in (post_id, alternate_post_id):
            value_text = self._text(value).strip()
            if value_text and value_text not in post_ids:
                post_ids.append(value_text)
        media = self._text(media_id).strip()

        ordered_kinds: List[str] = []
        if prefer_hd:
            seed_kinds = ("2", self._text(media_type).strip(), "0", "1", "6", self._text(post_type).strip())
        else:
            seed_kinds = ("1", "6", self._text(post_type).strip(), "2", self._text(media_type).strip(), "0")
        for kind in seed_kinds:
            if kind and kind not in ordered_kinds:
                ordered_kinds.append(kind)

        out: List[Tuple[str, str]] = []
        seen: set[str] = set()
        if media:
            for post in post_ids:
                for media_kind in ordered_kinds:
                    digest = hashlib.md5(f"{post}_{media}_{media_kind}".encode()).hexdigest()
                    if digest not in seen:
                        seen.add(digest)
                        out.append((digest, media_kind))
        md5_key = self._normalize_hex32(md5)
        if md5_key and md5_key not in seen:
            seen.add(md5_key)
            out.append((md5_key, "md5"))
        return out

    def resolve_cached_media_path(
        self,
        post_id: Any,
        media_id: Any,
        post_type: Any = 1,
        media_type: Any = 2,
        md5: Any = "",
        alternate_post_id: Any = "",
        prefer_hd: bool = True,
    ) -> Optional[Path]:
        """Resolve deterministic paths inside the user's SNS cache, preferring HD `_2`."""
        roots = tuple(self._sns_image_roots())
        if not roots:
            return None

        keys = self._build_local_cache_keys(
            post_id,
            media_id,
            post_type=post_type,
            media_type=media_type,
            md5=md5,
            alternate_post_id=alternate_post_id,
            prefer_hd=prefer_hd,
        )
        for key, _kind in keys:
            for root in roots:
                candidate = root / key[:2] / key[2:]
                try:
                    if candidate.is_file():
                        return candidate
                except OSError:
                    continue
        return None

    def _local_cache_availability(
        self,
        post_id: Any,
        media_id: Any,
        post_type: Any = 1,
        media_type: Any = 2,
        md5: Any = "",
        alternate_post_id: Any = "",
    ) -> Tuple[bool, bool]:
        """Fast stat-only check returning (has_local_hd, has_local_thumb)."""
        roots = tuple(self._sns_image_roots())
        if not roots:
            return False, False
        keys = self._build_local_cache_keys(
            post_id,
            media_id,
            post_type=post_type,
            media_type=media_type,
            md5=md5,
            alternate_post_id=alternate_post_id,
            prefer_hd=True,
        )
        has_hd = False
        has_thumb = False
        for key, kind in keys:
            for root in roots:
                candidate = root / key[:2] / key[2:]
                try:
                    if candidate.is_file():
                        if kind in ("2", "md5", "0"):
                            has_hd = True
                        else:
                            has_thumb = True
                except OSError:
                    continue
        return has_hd, has_thumb

    def resolve_best_local_media(
        self,
        post_id: Any,
        media_id: Any,
        post_type: Any = 1,
        media_type: Any = 2,
        md5: Any = "",
        alternate_post_id: Any = "",
        prefer_hd: bool = True,
        media_decoder: Any = None,
    ) -> Optional[Dict[str, Any]]:
        """Inspect and decode all local SNS cache variants (`_2`, `_1`, `_6`, `md5`).

        Returns `{payload, mime, width, height, kind, path, is_hd}` for the best
        valid image (largest pixel area when `prefer_hd=True`, or fast thumbnail
        when `prefer_hd=False`).
        """
        roots = tuple(self._sns_image_roots())
        if not roots:
            return None
        keys = self._build_local_cache_keys(
            post_id,
            media_id,
            post_type=post_type,
            media_type=media_type,
            md5=md5,
            alternate_post_id=alternate_post_id,
            prefer_hd=prefer_hd,
        )
        decoded_candidates: List[Dict[str, Any]] = []
        seen_paths: set[Path] = set()
        for key, kind in keys:
            for root in roots:
                cand = root / key[:2] / key[2:]
                try:
                    if cand in seen_paths or not cand.is_file():
                        continue
                    seen_paths.add(cand)
                    raw = cand.read_bytes()
                except OSError:
                    continue
                if not raw:
                    continue
                img_bytes: Optional[bytes] = None
                mime = self._image_mime(raw)
                if mime:
                    w, h = self._image_dimensions(raw)
                    if w > 0 and h > 0:
                        img_bytes = raw
                if img_bytes is None and media_decoder is not None and hasattr(media_decoder, "decrypt_raw_dat"):
                    try:
                        dec = media_decoder.decrypt_raw_dat(raw)
                    except Exception:
                        dec = None
                    if dec:
                        cand_bytes, _ext = dec
                        cand_mime = self._image_mime(cand_bytes)
                        w, h = self._image_dimensions(cand_bytes)
                        if cand_mime and w > 0 and h > 0:
                            img_bytes = cand_bytes
                            mime = cand_mime
                if img_bytes is None:
                    continue
                w, h = self._image_dimensions(img_bytes)
                if w <= 0 or h <= 0:
                    continue
                decoded_candidates.append({
                    "payload": img_bytes,
                    "mime": mime or "image/jpeg",
                    "width": w,
                    "height": h,
                    "kind": kind,
                    "path": cand,
                    "is_hd": bool(kind == "2" or max(w, h) > 480),
                })
                # Fast-path: if caller asked for thumb and we already decoded a valid thumb, no need to decode full HD.
                if not prefer_hd and kind in ("1", "6") and max(w, h) >= 120:
                    return decoded_candidates[-1]
                # Fast-path: if caller asked for HD and `_2` already decoded at >480px, return immediately.
                if prefer_hd and kind == "2" and max(w, h) > 480:
                    return decoded_candidates[-1]

        if not decoded_candidates:
            return None
        if prefer_hd:
            return max(
                decoded_candidates,
                key=lambda it: (it["width"] * it["height"], max(it["width"], it["height"]), 1 if it["kind"] == "2" else 0),
            )
        thumbs = [it for it in decoded_candidates if max(it["width"], it["height"]) <= 640]
        if thumbs:
            return max(thumbs, key=lambda it: it["width"] * it["height"])
        return min(decoded_candidates, key=lambda it: it["width"] * it["height"])

    @staticmethod
    def _is_allowed_cdn_host(host: str) -> bool:
        host = str(host or "").strip().lower().rstrip(".")
        return (
            host.endswith(".qpic.cn")
            or host.endswith(".qlogo.cn")
            or host.endswith(".tc.qq.com")
            or host.endswith(".video.qq.com")
        )

    @classmethod
    def _fix_cdn_image_url(cls, url: Any, token: Any = "", keep_thumbnail: bool = False) -> str:
        """Normalize a WeChat CDN URL and attach the current anti-hotlink token."""
        raw = html.unescape(cls._text(url)).strip()
        if not raw:
            return ""
        try:
            parsed = urllib.parse.urlsplit(raw)
            host = str(parsed.hostname or "").strip().lower()
            if parsed.scheme.lower() not in {"http", "https"} or not cls._is_allowed_cdn_host(host):
                return ""
            # `*.tc.qq.com` / `*.video.qq.com` (`stodownload` / `snsvideodownload`) use pre-signed queries;
            # mutating `token`/`idx` invalidates their signature (HTTP 400).
            if host.endswith(".tc.qq.com") or host.endswith(".video.qq.com"):
                return urllib.parse.urlunsplit(("https", parsed.netloc, parsed.path, parsed.query, ""))
            path = parsed.path
            if not keep_thumbnail:
                path = re.sub(r"/(?:96|150|180|200|480)(?=/|$)", "/0", path)
            query = [
                (key, value)
                for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
                if key.lower() not in {"token", "idx"}
            ]
            token_text = cls._text(token).strip()
            if token_text:
                query.extend([("token", token_text), ("idx", "1")])
            return urllib.parse.urlunsplit(("https", parsed.netloc, path, urllib.parse.urlencode(query), ""))
        except Exception:
            return ""

    @staticmethod
    def _image_mime(data: bytes) -> str:
        if data.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if data.startswith((b"GIF87a", b"GIF89a")):
            return "image/gif"
        if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return "image/webp"
        if len(data) > 26 and data.startswith(b"BM"):
            return "image/bmp"
        return ""

    @classmethod
    def _convert_special_container(cls, data: bytes) -> Tuple[bytes, str]:
        """Convert `wxgf` / `HEIC` / `AVIF` Moments CDN payloads to PNG/JPEG when needed."""
        if not data or len(data) < 12:
            return b"", ""
        is_wxgf = data.startswith(b"wxgf")
        is_heif = len(data) > 16 and data[4:8] == b"ftyp" and any(
            t in data[8:32].lower() for t in (b"heic", b"heix", b"hevc", b"mif1", b"msf1", b"avif", b"avis")
        )
        if not (is_wxgf or is_heif):
            return b"", ""
        try:
            from modules.media_decoder import MediaDecoder
            converted = MediaDecoder._classify_or_convert_image(data)
            if converted and converted[1] != "wxgf":
                c_bytes, _ext = converted
                c_mime = cls._image_mime(c_bytes)
                if c_mime:
                    return c_bytes, c_mime
        except Exception:
            pass
        return b"", ""

    @staticmethod
    def _build_ssl_context() -> ssl.SSLContext:
        """Load macOS `/etc/ssl/cert.pem` so Xcode/system Python 3.9 verifies Tencent CDN TLS."""
        mac_ca = Path("/etc/ssl/cert.pem")
        if mac_ca.is_file():
            try:
                return ssl.create_default_context(cafile=str(mac_ca))
            except Exception:
                pass
        try:
            import certifi
            return ssl.create_default_context(cafile=certifi.where())
        except Exception:
            return ssl.create_default_context()

    @staticmethod
    def _image_dimensions(data: bytes) -> tuple[int, int]:
        try:
            from PIL import Image
            import io

            with Image.open(io.BytesIO(data)) as image:
                image.load()
                return int(image.width), int(image.height)
        except Exception:
            return 0, 0

    @staticmethod
    def _remote_cache_extension(mime: str) -> str:
        return {
            "image/jpeg": ".jpg",
            "image/png": ".png",
            "image/gif": ".gif",
            "image/webp": ".webp",
        }.get(str(mime or "").lower(), ".bin")

    @staticmethod
    def _external_keystream_script() -> Optional[Path]:
        env_path = os.environ.get("WECHAT_WASM_KEYSTREAM_SCRIPT", "").strip()
        if not env_path:
            return None
        candidate = Path(env_path).expanduser()
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            pass
        return None

    @staticmethod
    def _wx_isaac64_keystream(seed: int, length: int) -> bytes:
        """Pure-Python WxIsaac64 keystream generator for WeChat Moments CDN images.

        WeChat encrypts Moments CDN payloads with ISAAC-64 seeded at randrsl[0],
        emitting each 256-word block in reverse word order as big-endian uint64.
        """
        if length <= 0:
            return b""
        mask64 = 0xFFFFFFFFFFFFFFFF
        randrsl = [0] * 256
        mm = [0] * 256
        randrsl[0] = int(seed) & mask64

        a = b = c = d = e = f = g = h = 0x9E3779B97F4A7C13

        def _mix(a, b, c, d, e, f, g, h):
            a = (a - e) & mask64
            f ^= h >> 9
            h = (h + a) & mask64
            b = (b - f) & mask64
            g ^= (a << 9) & mask64
            a = (a + b) & mask64
            c = (c - g) & mask64
            h ^= b >> 23
            b = (b + c) & mask64
            d = (d - h) & mask64
            a ^= (c << 15) & mask64
            c = (c + d) & mask64
            e = (e - a) & mask64
            b ^= d >> 14
            d = (d + e) & mask64
            f = (f - b) & mask64
            c ^= (e << 20) & mask64
            e = (e + f) & mask64
            g = (g - c) & mask64
            d ^= f >> 17
            f = (f + g) & mask64
            h = (h - d) & mask64
            e ^= (g << 14) & mask64
            g = (g + h) & mask64
            return a, b, c, d, e, f, g, h

        for _ in range(4):
            a, b, c, d, e, f, g, h = _mix(a, b, c, d, e, f, g, h)

        for i in range(0, 256, 8):
            a = (a + randrsl[i]) & mask64
            b = (b + randrsl[i + 1]) & mask64
            c = (c + randrsl[i + 2]) & mask64
            d = (d + randrsl[i + 3]) & mask64
            e = (e + randrsl[i + 4]) & mask64
            f = (f + randrsl[i + 5]) & mask64
            g = (g + randrsl[i + 6]) & mask64
            h = (h + randrsl[i + 7]) & mask64
            a, b, c, d, e, f, g, h = _mix(a, b, c, d, e, f, g, h)
            mm[i : i + 8] = [a, b, c, d, e, f, g, h]

        for i in range(0, 256, 8):
            a = (a + mm[i]) & mask64
            b = (b + mm[i + 1]) & mask64
            c = (c + mm[i + 2]) & mask64
            d = (d + mm[i + 3]) & mask64
            e = (e + mm[i + 4]) & mask64
            f = (f + mm[i + 5]) & mask64
            g = (g + mm[i + 6]) & mask64
            h = (h + mm[i + 7]) & mask64
            a, b, c, d, e, f, g, h = _mix(a, b, c, d, e, f, g, h)
            mm[i : i + 8] = [a, b, c, d, e, f, g, h]

        aa = bb = cc = 0
        out = bytearray()
        pack_block = struct.Struct(">256Q").pack

        while len(out) < length:
            cc = (cc + 1) & mask64
            bb = (bb + cc) & mask64
            for i in range(256):
                x = mm[i]
                r = i & 3
                if r == 0:
                    aa = (~(aa ^ ((aa << 21) & mask64))) & mask64
                elif r == 1:
                    aa = (aa ^ (aa >> 5)) & mask64
                elif r == 2:
                    aa = (aa ^ ((aa << 12) & mask64)) & mask64
                else:
                    aa = (aa ^ (aa >> 33)) & mask64
                aa = (aa + mm[(i + 128) & 255]) & mask64
                y = (mm[(x >> 3) & 255] + aa + bb) & mask64
                mm[i] = y
                bb = (mm[(y >> 11) & 255] + x) & mask64
                randrsl[i] = bb
            out.extend(pack_block(*reversed(randrsl)))

        return bytes(out[:length])

    @classmethod
    def _decrypt_cdn_payload(cls, payload: bytes, key: Any) -> tuple[bytes, str]:
        """Decrypt the full-file WxIsaac64 XOR used by Moments images."""
        raw = bytes(payload or b"")
        mime = cls._image_mime(raw)
        if mime:
            return raw, mime
        conv_raw, conv_mime = cls._convert_special_container(raw)
        if conv_mime:
            return conv_raw, conv_mime
        key_text = cls._text(key).strip()
        if not raw or not key_text:
            return b"", ""

        # Prefer built-in pure-Python WxIsaac64 (no external Node/WASM needed).
        try:
            seed = int(key_text, 0)
            keystream = cls._wx_isaac64_keystream(seed, len(raw))
            if len(keystream) >= len(raw):
                decoded = bytes(a ^ b for a, b in zip(raw, keystream))
                decoded_mime = cls._image_mime(decoded)
                if decoded_mime:
                    return decoded, decoded_mime
                conv_dec, conv_dec_mime = cls._convert_special_container(decoded)
                if conv_dec_mime:
                    return conv_dec, conv_dec_mime
        except ValueError:
            pass

        script = cls._external_keystream_script()
        if script is None:
            return b"", ""
        try:
            result = subprocess.run(
                ["node", str(script), key_text, str(len(raw))],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=30,
                check=False,
            )
            if result.returncode != 0 or not result.stdout.strip():
                return b"", ""
            keystream = base64.b64decode(result.stdout.strip(), validate=False)
            if len(keystream) < len(raw):
                return b"", ""
            decoded = bytes(value ^ keystream[index] for index, value in enumerate(raw))
            decoded_mime = cls._image_mime(decoded)
            if decoded_mime:
                return decoded, decoded_mime
            return cls._convert_special_container(decoded)
        except (OSError, ValueError, subprocess.SubprocessError, base64.binascii.Error):
            return b"", ""

    @classmethod
    def _download_cdn_bytes(cls, target_url: str, timeout: int = 15) -> Optional[bytes]:
        """Download allow-listed WeChat CDN bytes using direct TLS first, then system proxy."""
        parsed = urllib.parse.urlsplit(target_url)
        host = str(parsed.hostname or "")
        if not cls._is_allowed_cdn_host(host):
            return None

        ssl_ctx = cls._build_ssl_context()
        # Domestic Tencent CDN (`*.qpic.cn`) often fails or stalls behind overseas HTTP_PROXY;
        # try direct connection with system CA bundle first, then fall back to default proxy.
        openers = [
            urllib.request.build_opener(
                urllib.request.ProxyHandler({}),
                urllib.request.HTTPSHandler(context=ssl_ctx),
            ),
            urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl_ctx)),
        ]
        urls_to_try = [target_url]
        if (host.endswith(".tc.qq.com") or host.endswith(".video.qq.com")) and target_url.startswith("https://"):
            urls_to_try.append("http://" + target_url[len("https://") :])

        headers = {
            "User-Agent": "MicroMessenger Client",
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": "https://weixin.qq.com/",
        }
        for candidate_url in urls_to_try:
            for opener in openers:
                try:
                    req = urllib.request.Request(candidate_url, headers=headers)
                    with opener.open(req, timeout=timeout) as response:
                        if int(getattr(response, "status", 200) or 200) not in {200, 206}:
                            continue
                        content_length = int(response.headers.get("Content-Length") or 0)
                        if content_length > 25 * 1024 * 1024:
                            return None
                        chunks: List[bytes] = []
                        total = 0
                        while True:
                            chunk = response.read(64 * 1024)
                            if not chunk:
                                break
                            total += len(chunk)
                            if total > 25 * 1024 * 1024:
                                return None
                            chunks.append(chunk)
                        if chunks:
                            return b"".join(chunks)
                except (OSError, ValueError, urllib.error.URLError):
                    continue
        return None

    def fetch_remote_image(
        self,
        url: Any,
        token: Any = "",
        key: Any = "",
        keep_thumbnail: bool = False,
        write_cache: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """Fetch, decrypt and validate one Moments CDN image on demand.

        This is intentionally per-image and on-demand: opening the workbench
        never bulk-downloads the user's whole history. Only allow-listed
        Tencent CDN hosts are accepted, and invalid/encrypted bytes are never
        written to the derived cache.
        """
        fixed_url = self._fix_cdn_image_url(url, token, keep_thumbnail=keep_thumbnail)
        if not fixed_url:
            return None
        cache_key = hashlib.md5(f"{fixed_url}|{self._text(key).strip()}".encode("utf-8")).hexdigest()
        if write_cache:
            self.remote_cache_dir.mkdir(parents=True, exist_ok=True)
        if self.remote_cache_dir.exists():
            for ext in (".jpg", ".png", ".gif", ".webp", ".bmp"):
                cached = self.remote_cache_dir / f"{cache_key}{ext}"
                try:
                    if cached.is_file():
                        data = cached.read_bytes()
                        mime = self._image_mime(data)
                        width, height = self._image_dimensions(data)
                        if mime and width and height:
                            return {
                                "payload": data,
                                "mime": mime,
                                "width": width,
                                "height": height,
                                "source": "remote-cache",
                                "path": cached,
                            }
                except OSError:
                    continue

        raw = self._download_cdn_bytes(fixed_url, timeout=15)
        if not raw:
            return None

        decoded, mime = self._decrypt_cdn_payload(raw, key)
        width, height = self._image_dimensions(decoded)
        if not mime or not width or not height:
            return None
        cache_path = None
        if write_cache:
            ext = self._remote_cache_extension(mime)
            cache_path = self.remote_cache_dir / f"{cache_key}{ext}"
            try:
                tmp_path = self.remote_cache_dir / f".{cache_key}.{os.getpid()}.tmp"
                tmp_path.write_bytes(decoded)
                os.replace(tmp_path, cache_path)
            except OSError:
                cache_path = None
        return {
            "payload": decoded,
            "mime": mime,
            "width": width,
            "height": height,
            "source": "remote",
            "path": cache_path,
        }

    def _parse_media(
        self,
        content_obj: Optional[ET.Element],
        post_id: str,
        post_type: int,
        alternate_post_id: str = "",
        resolve_urls: bool = True,
    ) -> List[Dict[str, Any]]:
        if content_obj is None:
            return []

        media_nodes: List[ET.Element] = []
        seen: set[int] = set()
        for node in content_obj.iter():
            if self._tag(node) != "media" or id(node) in seen:
                continue
            seen.add(id(node))
            media_nodes.append(node)

        finder_feed = next((node for node in content_obj.iter() if self._tag(node) == "finderfeed"), None)
        finder_object_id = self._direct_text(finder_feed, "objectid") if finder_feed is not None else ""

        results: List[Dict[str, Any]] = []
        for idx, node in enumerate(media_nodes):
            media_type = (
                self._direct_text(node, "type", "mediatype")
                or self._text(node.attrib.get("type") or node.attrib.get("mediaType"))
                or "2"
            )
            is_video = media_type == "6" or (finder_feed is not None and media_type == "4")
            url_el = next(
                (child for child in list(node) if self._tag(child) in {"url", "urlv", "fullurl", "fullsizeurl"}),
                None,
            )
            thumb_el = next(
                (
                    child
                    for child in list(node)
                    if self._tag(child) in {"thumb", "thumbv", "thumburl", "lowbandurl"}
                ),
                None,
            )
            cover_el = next(
                (child for child in list(node) if self._tag(child) in {"fullcoverurl", "coverurl"}),
                None,
            )
            url = html.unescape(self._text(url_el.text)).strip() if url_el is not None else ""
            thumb = html.unescape(self._text(thumb_el.text)).strip() if thumb_el is not None else ""
            cover = html.unescape(self._text(cover_el.text)).strip() if cover_el is not None else ""
            media_id = (
                self._direct_text(node, "id", "media_id", "mediaid")
                or self._text(node.attrib.get("id")).strip()
                or (f"{finder_object_id}_{idx}" if finder_object_id else f"{post_id}_{idx}")
            )
            url_attrs = dict(url_el.attrib) if url_el is not None else {}
            thumb_attrs = dict(thumb_el.attrib) if thumb_el is not None else {}
            cover_attrs = dict(cover_el.attrib) if cover_el is not None else {}
            md5 = self._text(
                url_attrs.get("md5") or thumb_attrs.get("md5") or cover_attrs.get("md5") or node.attrib.get("md5")
            ).strip()
            url_token = self._text(url_attrs.get("token") or node.attrib.get("token")).strip()
            thumb_token = self._text(
                thumb_attrs.get("token") or cover_attrs.get("token") or node.attrib.get("token")
            ).strip()
            url_key = self._text(url_attrs.get("key") or node.attrib.get("key")).strip()
            thumb_key = self._text(
                thumb_attrs.get("key") or cover_attrs.get("key") or node.attrib.get("key")
            ).strip()
            token = url_token or thumb_token
            key = url_key or thumb_key
            if not url and not thumb and not cover:
                continue

            # For video items (`media_type=6` or `finderFeed mediaType=4`), `<url>` is an MP4 stream;
            # `/api/moment_media` renders cover images, so point image proxies at `cover`/`thumb`.
            full_img_src = (cover or thumb) if is_video else (url or cover or thumb)
            thumb_img_src = (thumb or cover) if is_video else (thumb or cover or url)
            full_img_token = thumb_token if is_video else (url_token or token)
            full_img_key = thumb_key if is_video else (url_key or key)

            ctx = {
                "post_id": post_id,
                "media_id": media_id,
                "post_type": post_type,
                "media_type": media_type,
                "md5": md5,
                "tid": alternate_post_id,
                "full_img_src": full_img_src,
                "thumb_img_src": thumb_img_src,
                "full_img_token": full_img_token or token,
                "full_img_key": full_img_key or key,
                "thumb_token": thumb_token or token,
                "thumb_key": thumb_key or key,
            }

            size_el = next((child for child in list(node) if self._tag(child) == "size"), None)
            width = self._direct_text(node, "width") or (size_el.attrib.get("width", "") if size_el is not None else "")
            height = self._direct_text(node, "height") or (size_el.attrib.get("height", "") if size_el is not None else "")
            if "." in width:
                width = width.split(".", 1)[0]
            if "." in height:
                height = height.split(".", 1)[0]
            results.append(
                {
                    "type": "video" if is_video else "image",
                    "media_type": media_type,
                    "media_id": media_id,
                    "url": url or cover or thumb,
                    "thumb": thumb or cover or url,
                    "token": token,
                    "key": key,
                    "md5": md5,
                    "width": self._int(width),
                    "height": self._int(height),
                    "_ctx": ctx,
                }
            )
        if resolve_urls:
            for entry in results:
                self._resolve_media_urls(entry)
        return results

    def _resolve_media_urls(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        """补全单个媒体的本地缓存探测与代理链接（stat 级，只读）。

        列表接口只对当前页调用；未翻到的朋友圈不再逐条探测微信缓存目录。
        """
        ctx = entry.pop("_ctx", None)
        if not ctx:
            return entry
        has_local_hd, has_local_thumb = self._local_cache_availability(
            ctx["post_id"],
            ctx["media_id"],
            post_type=ctx["post_type"],
            media_type=ctx["media_type"],
            md5=ctx["md5"],
            alternate_post_id=ctx["tid"],
        )
        remote_full_valid = bool(
            self._fix_cdn_image_url(ctx["full_img_src"], ctx["full_img_token"], keep_thumbnail=False)
        )
        base_local_params = {
            "post_id": ctx["post_id"],
            "media_id": ctx["media_id"],
            "post_type": ctx["post_type"],
            "media_type": ctx["media_type"],
            "md5": ctx["md5"],
            "tid": ctx["tid"],
        }
        local_url = ""
        local_thumb_url = ""
        if has_local_hd or (has_local_thumb and not remote_full_valid):
            # Do not return the absolute cache path to the browser.
            # Only expose `local_url` directly when local HD (`_2`) exists
            # or no valid CDN full URL exists; otherwise leave `local_url`
            # empty so `m.local_url || m.remote_url` opens full CDN HD on click!
            local_url = "/api/moment_media?" + urllib.parse.urlencode(base_local_params)
        if has_local_thumb or has_local_hd:
            local_thumb_url = "/api/moment_media?" + urllib.parse.urlencode(
                {**base_local_params, "variant": "thumb"}
            )

        def _proxy_url(source_url: str, source_token: str, source_key: str, keep_thumb: bool) -> str:
            if not source_url:
                return ""
            return "/api/moment_media?" + urllib.parse.urlencode(
                {
                    **base_local_params,
                    "url": source_url,
                    "token": source_token,
                    "key": source_key,
                    "variant": "thumb" if keep_thumb else "full",
                }
            )

        remote_url = _proxy_url(ctx["full_img_src"], ctx["full_img_token"], ctx["full_img_key"], False)
        remote_thumb_url = _proxy_url(ctx["thumb_img_src"], ctx["thumb_token"], ctx["thumb_key"], True)
        entry.update(
            {
                "local_url": local_url,
                "local_thumb_url": local_thumb_url,
                "remote_url": remote_url,
                "remote_thumb_url": remote_thumb_url,
                "thumb_url": local_thumb_url or remote_thumb_url or local_url or remote_url,
                "full_url": local_url or remote_url or local_thumb_url,
                "has_local_hd": has_local_hd,
                "has_local_thumb": has_local_thumb,
            }
        )
        return entry

    def _parse_row(
        self, tid: Any, username: Any, content: Any, resolve_urls: bool = True
    ) -> Optional[Dict[str, Any]]:
        text_blob = self._text(content)
        if not text_blob:
            return None
        start = text_blob.find("<")
        if start > 0:
            text_blob = text_blob[start:]
        try:
            root = ET.fromstring(text_blob)
        except ET.ParseError:
            self.last_stats["parse_errors"] = self.last_stats.get("parse_errors", 0) + 1
            return None

        timeline = next((node for node in root.iter() if self._tag(node) == "timelineobject"), root)
        fallback_username = self._text(username).strip()
        author = self._direct_text(timeline, "username", "user_name") or fallback_username
        post_id = self._direct_text(timeline, "id") or self._text(tid)
        ts = self._int(self._direct_text(timeline, "createtime", "create_time"))
        if ts > 10**12:
            ts //= 1000
        content_text = self._direct_text(timeline, "contentdesc", "content_desc")
        location = ""
        location_node = next((node for node in timeline.iter() if self._tag(node) == "location"), None)
        if location_node is not None:
            city = self._direct_text(location_node, "city") or self._text(location_node.attrib.get("city"))
            poi = self._direct_text(location_node, "poiname", "poi", "label") or self._text(location_node.attrib.get("poiName"))
            location = " · ".join(x.strip() for x in (city, poi) if x and x.strip())

        content_obj = next((node for node in timeline.iter() if self._tag(node) == "contentobject"), None)
        post_type = self._int(self._direct_text(content_obj, "type"), 1)
        shared_title = self._direct_text(content_obj, "title", "linktitle", "name", "description")
        if not shared_title and content_obj is not None:
            ff = next((node for node in content_obj.iter() if self._tag(node) == "finderfeed"), None)
            if ff is not None:
                ff_nick = self._direct_text(ff, "nickname")
                ff_desc = self._direct_text(ff, "desc")
                shared_title = " · ".join(x for x in (f"视频号：{ff_nick}" if ff_nick else "", ff_desc[:80]) if x)
        shared_url = self._direct_text(content_obj, "contenturl", "linkurl", "url", "jumpurl")
        media = self._parse_media(
            content_obj, post_id, post_type, alternate_post_id=self._text(tid), resolve_urls=resolve_urls
        )

        author_name = self.parser.get_contact_display_name(author) if self.parser else author
        avatar_url = self.parser.get_contact_avatar(author) if self.parser else ""
        return {
            "id": post_id,
            "tid": self._text(tid),
            "username": author,
            "author_name": author_name,
            "avatar_url": avatar_url,
            "create_time": datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S") if ts else "",
            "timestamp": ts,
            "text": content_text.strip(),
            "location": location,
            "shared_title": shared_title.strip(),
            "shared_url": html.unescape(shared_url).strip(),
            "post_type": post_type,
            "media": media,
            "media_count": len(media),
        }

    def _inspect_feed_freshness(
        self,
        conn: sqlite3.Connection,
        latest_timeline_ts: int,
        username_filter: str = "",
    ) -> Dict[str, Any]:
        """Compare `SnsTopItem_1` (live silent feed push index) against `SnsTimeLine` (XML body).

        WeChat Desktop silently receives Moments push notifications into
        `SnsTopItem_1` in real time, whereas full XML bodies in `SnsTimeLine`
        are only downloaded when the user opens/scrolls the Moments window.
        """
        info: Dict[str, Any] = {
            "latest_timeline_time": (
                datetime.datetime.fromtimestamp(latest_timeline_ts).strftime("%Y-%m-%d %H:%M:%S")
                if latest_timeline_ts > 0
                else ""
            ),
            "latest_feed_notify_time": "",
            "unloaded_newer_count": 0,
            "unloaded_7d_count": 0,
            "unloaded_preview": [],
            "freshness_note": "",
        }
        try:
            has_top = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='SnsTopItem_1'"
            ).fetchone()
            if not has_top:
                return info

            seven_days_ago = int(time.time()) - 7 * 86400
            params: List[Any] = [seven_days_ago]
            user_clause = ""
            if username_filter:
                user_clause = " AND t.username = ?"
                params.append(username_filter)

            rows = conn.execute(
                f"""
                SELECT DISTINCT t.tid, t.username, t.create_time, t.is_read
                FROM SnsTopItem_1 t
                WHERE t.create_time >= ?{user_clause}
                  AND NOT EXISTS (SELECT 1 FROM SnsTimeLine s WHERE s.tid = t.tid)
                ORDER BY t.create_time DESC
                """,
                params,
            ).fetchall()

            max_row = conn.execute("SELECT MAX(create_time) FROM SnsTopItem_1").fetchone()
            max_top_ts = int(max_row[0] or 0) if max_row else 0
            if max_top_ts > 0:
                info["latest_feed_notify_time"] = datetime.datetime.fromtimestamp(max_top_ts).strftime(
                    "%Y-%m-%d %H:%M:%S"
                )

            seen_tids: set[str] = set()
            newer_cnt = 0
            total_7d = 0
            preview: List[Dict[str, Any]] = []
            for tid, uname, cts, is_read in rows:
                tid_s = self._text(tid).strip()
                if not tid_s or tid_s in seen_tids:
                    continue
                seen_tids.add(tid_s)
                ts_val = int(cts or 0)
                total_7d += 1
                if ts_val > latest_timeline_ts:
                    newer_cnt += 1
                if len(preview) < 5:
                    u_str = self._text(uname).strip()
                    disp = self.parser.get_contact_display_name(u_str) if (self.parser and u_str) else u_str
                    preview.append({
                        "tid": tid_s,
                        "username": u_str,
                        "author_name": disp,
                        "create_time": datetime.datetime.fromtimestamp(ts_val).strftime("%Y-%m-%d %H:%M:%S") if ts_val else "",
                        "timestamp": ts_val,
                        "is_read": bool(is_read),
                    })

            info["unloaded_newer_count"] = newer_cnt
            info["unloaded_7d_count"] = total_7d
            info["unloaded_preview"] = preview
            if newer_cnt > 0:
                info["freshness_note"] = (
                    f"微信已收到 {newer_cnt} 条更新的朋友圈红点通知（最新 {info['latest_feed_notify_time']}），"
                    "因微信桌面端仅在点开「朋友圈」窗口滚动时才下载正文与大图，打开微信朋友圈刷一下即可同步。"
                )
        except sqlite3.Error:
            pass
        return info

    def _sns_signature(self) -> Tuple[Any, ...]:
        sig: List[Any] = [str(self.sns_db_path.resolve())]
        for path in (self.sns_db_path, self.sns_db_path.parent / f"{self.sns_db_path.name}-wal"):
            try:
                st = path.stat()
                sig.extend((st.st_mtime_ns, st.st_size))
            except OSError:
                sig.extend((0, 0))
        return tuple(sig)

    def _load_timeline(self, conn: sqlite3.Connection) -> List[Dict[str, Any]]:
        """解析整张 SnsTimeLine 为轻量列表（文字/作者/媒体原始引用），按发布时间倒序。

        结果按 sns.db(+wal) 的 mtime/size 签名做进程级缓存：库没变时翻页、切页、搜索都直接复用，
        同步写入新朋友圈后签名变化自动重新解析。
        """
        signature = self._sns_signature()
        cache_key = signature[0]
        hit = _TIMELINE_CACHE.get(cache_key)
        if hit is not None and hit[0] == signature:
            return hit[1]
        with _TIMELINE_LOCK:
            hit = _TIMELINE_CACHE.get(cache_key)
            if hit is not None and hit[0] == signature:
                return hit[1]
            parsed: List[Tuple[Dict[str, Any], int]] = []
            order = 0
            # 行级缓存：sns.db 变化时只解析新增/改动过的行（按 tid + 内容摘要命中），其余直接复用。
            prev_rows = _ROW_CACHE.get(cache_key, {})
            next_rows: Dict[Tuple[str, str], Optional[Dict[str, Any]]] = {}
            for tid, row_username, content in conn.execute(
                "SELECT tid, user_name, content FROM SnsTimeLine ORDER BY rowid DESC"
            ):
                self.last_stats["rows"] = self.last_stats.get("rows", 0) + 1
                raw = content if isinstance(content, (bytes, bytearray)) else self._text(content).encode("utf-8", "ignore")
                row_key = (
                    f"{self._text(tid)}|{self._text(row_username)}",
                    hashlib.blake2b(bytes(raw), digest_size=16).hexdigest(),
                )
                if row_key in prev_rows:
                    item = prev_rows[row_key]
                else:
                    item = self._parse_row(tid, row_username, content, resolve_urls=False)
                next_rows[row_key] = item
                if item is None:
                    continue
                parsed.append((item, order))
                order += 1
            _ROW_CACHE[cache_key] = next_rows
            # SQLite rowid reflects insertion/sync order, not publication time.
            # Sort after parsing so newly synced posts are not buried below older
            # rows simply because the client inserted them out of order.
            parsed.sort(key=lambda pair: (int(pair[0].get("timestamp") or 0), -pair[1]), reverse=True)
            timeline = [item for item, _order in parsed]
            _TIMELINE_CACHE[cache_key] = (signature, timeline)
            return timeline

    def get_moments_page(
        self,
        limit: int = 50,
        offset: int = 0,
        username: str = "",
        query: str = "",
    ) -> Dict[str, Any]:
        """Return a correctly filtered page and total count.

        Filtering happens before offset. This avoids the old `limit * 3`
        heuristic silently dropping matches and makes “加载更早” reliable.
        """
        self.last_stats = {"rows": 0, "returned": 0, "parse_errors": 0}
        try:
            page_limit = max(1, min(int(limit), 100))
        except (TypeError, ValueError):
            page_limit = 50
        try:
            page_offset = max(0, int(offset))
        except (TypeError, ValueError):
            page_offset = 0

        conn = self._open_sns_db()
        if conn is None:
            return {"moments": [], "total": 0, "offset": page_offset, "limit": page_limit, "has_more": False}

        username_key = str(username or "").strip()
        query_key = str(query or "").strip().casefold()
        freshness: Dict[str, Any] = {}
        try:
            timeline = self._load_timeline(conn)
            filtered: List[Dict[str, Any]] = []
            max_timeline_ts = 0
            for item in timeline:
                if username_key and item.get("username") != username_key:
                    continue
                item_ts = int(item.get("timestamp") or 0)
                if item_ts > max_timeline_ts:
                    max_timeline_ts = item_ts
                if query_key:
                    haystack = " ".join(
                        str(item.get(key) or "")
                        for key in ("text", "author_name", "username", "shared_title", "location")
                    ).casefold()
                    if query_key not in haystack:
                        continue
                filtered.append(item)
            freshness = self._inspect_feed_freshness(conn, max_timeline_ts, username_filter=username_key)
        except sqlite3.Error:
            filtered = []
        finally:
            conn.close()

        total = len(filtered)
        # 只给当前页补本地缓存探测与代理链接；深拷贝避免改到进程级缓存。
        results = []
        for item in filtered[page_offset : page_offset + page_limit]:
            page_item = copy.deepcopy(item)
            for entry in page_item.get("media") or []:
                self._resolve_media_urls(entry)
            results.append(page_item)

        self.last_stats["returned"] = len(results)
        return {
            "moments": results,
            "total": total,
            "offset": page_offset,
            "limit": page_limit,
            "has_more": page_offset + len(results) < total,
            "parse_errors": self.last_stats.get("parse_errors", 0),
            "freshness": freshness,
        }

    def get_moment_by_id(self, post_id: str) -> Optional[Dict[str, Any]]:
        """Look up a single moment by its post id or sqlite tid (read-only)."""
        needle = str(post_id or "").strip()
        if not needle:
            return None
        conn = self._open_sns_db()
        if conn is None:
            return None
        try:
            # Fast path: match by tid directly
            row = conn.execute(
                "SELECT tid, user_name, content FROM SnsTimeLine WHERE CAST(tid AS TEXT) = ? LIMIT 1",
                (needle,),
            ).fetchone()
            if row is not None:
                parsed = self._parse_row(row[0], row[1], row[2])
                if parsed is not None:
                    return parsed
            # Fallback: scan for timelineobject <id> match
            rows = conn.execute("SELECT tid, user_name, content FROM SnsTimeLine ORDER BY rowid DESC")
            for tid, row_username, content in rows:
                parsed = self._parse_row(tid, row_username, content, resolve_urls=False)
                if parsed is None:
                    continue
                if parsed.get("id") == needle or parsed.get("tid") == needle:
                    for entry in parsed.get("media") or []:
                        self._resolve_media_urls(entry)
                    return parsed
        except sqlite3.Error:
            return None
        finally:
            conn.close()
        return None

    def get_moments(
        self,
        limit: int = 50,
        offset: int = 0,
        username: str = "",
        query: str = "",
    ) -> List[Dict[str, Any]]:
        """Backward-compatible list API used by scripts and older callers."""
        return self.get_moments_page(limit, offset, username, query)["moments"]


if __name__ == "__main__":
    browser = MomentsBrowser(Path("decrypted"))
    page = browser.get_moments_page(limit=5)
    print(f"Found {page['total']} moments; showing {len(page['moments'])}")
