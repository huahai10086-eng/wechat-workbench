#!/usr/bin/env python3
"""
微信数据工作台全库资源浏览、数据库只读快照备份与本地语音模型状态检查模块 (ResourceManager)
红线保障：
1. 对微信容器目录与 decrypted/*.db 严格只读（?mode=ro + PRAGMA query_only=ON），严禁任何修改或删除。
2. 视频、文件资源均通过安全白名单校验路径，拒绝符号链接逃逸和目录穿越。
3. 语音模型管理只检查本机已有 ~/.cache/whisper 缓存，绝不自动联网拉取任何新大模型。
"""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from parser import WeChatParser, decompress_wechat_payload
from modules.shard_index import encode_shard_local_id


class ResourceManager:
    """管理图片/视频/文件资源索引、SQLite 快照备份及模型缓存盘点"""

    def __init__(
        self,
        decrypted_dir: Path,
        exports_dir: Path,
        parser: WeChatParser,
        wxid_dir: Optional[Path] = None,
    ):
        self.decrypted_dir = Path(decrypted_dir)
        self.exports_dir = Path(exports_dir)
        self.parser = parser
        self.wxid_dir = Path(wxid_dir) if wxid_dir else None
        self._video_index: Dict[str, Dict[str, Path]] = {}
        self._file_index: Dict[str, List[Tuple[str, Path, int]]] = {}
        self._fs_indexed_at: float = 0.0

    def _open_ro(self, db_name: str) -> Optional[sqlite3.Connection]:
        p = self.decrypted_dir / db_name
        if not p.exists():
            return None
        conn = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
        conn.execute("PRAGMA query_only = ON")
        return conn

    def _ensure_fs_index(self) -> None:
        if (time.time() - self._fs_indexed_at < 60.0) and (self._video_index or self._file_index):
            return
        self._video_index.clear()
        self._file_index.clear()
        if not self.wxid_dir or not self.wxid_dir.is_dir():
            self._fs_indexed_at = time.time()
            return

        msg_root = self.wxid_dir / "msg"
        video_root = msg_root / "video"
        if video_root.is_dir():
            try:
                for mdir in os.scandir(video_root):
                    if not mdir.is_dir():
                        continue
                    for f in os.scandir(mdir.path):
                        if not f.is_file():
                            continue
                        nl = f.name.lower()
                        m32 = re.match(r"^([a-f0-9]{32})", nl)
                        if not m32:
                            continue
                        md5 = m32.group(1)
                        slot = self._video_index.setdefault(md5, {})
                        fpath = Path(f.path)
                        if nl.endswith(".mp4"):
                            if "mp4" not in slot or not nl.endswith("_raw.mp4"):
                                slot["mp4"] = fpath
                        elif nl.endswith(".jpg") or nl.endswith(".jpeg") or nl.endswith(".png"):
                            if "thumb" not in slot or nl.endswith("_thumb.jpg"):
                                slot["thumb"] = fpath
            except OSError:
                pass

        file_root = msg_root / "file"
        if file_root.is_dir():
            try:
                for mdir in os.scandir(file_root):
                    if not mdir.is_dir():
                        continue
                    month_name = mdir.name
                    for f in os.scandir(mdir.path):
                        if not f.is_file():
                            continue
                        try:
                            sz = f.stat().st_size
                        except OSError:
                            sz = 0
                        self._file_index.setdefault(f.name, []).append((month_name, Path(f.path), sz))
            except OSError:
                pass

        self._fs_indexed_at = time.time()

    def enrich_messages(self, messages: List[Dict[str, Any]]) -> None:
        """为聊天消息流补充本地视频封面/播放链接与文件附件下载链接（严格只读）"""
        if not messages:
            return
        needs_index = any(m.get("video_meta") or m.get("file_meta") for m in messages)
        if not needs_index:
            return
        self._ensure_fs_index()
        from urllib.parse import quote

        for m in messages:
            vmeta = m.get("video_meta")
            if isinstance(vmeta, dict) and vmeta.get("md5"):
                vmd5 = str(vmeta["md5"]).lower()
                slot = self._video_index.get(vmd5, {})
                mp4_path = slot.get("mp4")
                thumb_path = slot.get("thumb")
                sz = 0
                if mp4_path:
                    try:
                        sz = mp4_path.stat().st_size
                    except OSError:
                        sz = 0
                m["video_info"] = {
                    "md5": vmd5,
                    "duration_sec": vmeta.get("duration_sec", 0),
                    "has_video": bool(mp4_path),
                    "has_thumb": bool(thumb_path),
                    "size_bytes": sz,
                    "thumb_url": f"/api/resource_thumb?md5={vmd5}" if thumb_path else "",
                    "video_url": f"/api/resource_video?md5={vmd5}" if mp4_path else "",
                }

            fmeta = m.get("file_meta")
            if isinstance(fmeta, dict) and fmeta.get("title"):
                fname = str(fmeta["title"])
                disk_name = str(fmeta.get("disk_name") or "")
                fsize = int(fmeta.get("size_bytes") or 0)
                matched_month = ""
                matched_name = ""
                for cand in ([disk_name, fname] if disk_name else [fname]):
                    if cand and cand in self._file_index:
                        matched_month, _p, disk_sz = self._file_index[cand][-1]
                        matched_name = cand
                        if not fsize:
                            fsize = disk_sz
                        break
                dl_url = (
                    f"/api/resource_file?month={quote(matched_month)}&name={quote(matched_name)}"
                    if (matched_month and matched_name)
                    else ""
                )
                m["file_info"] = {
                    "title": fname,
                    "ext": str(fmeta.get("ext") or "").lower(),
                    "size_bytes": fsize,
                    "has_local_file": bool(dl_url),
                    "download_url": dl_url,
                }

    # ------------------------------------------------------------------
    # ⑦ 资源浏览（图片 / 视频 / 文件）
    # ------------------------------------------------------------------
    def list_resources(
        self,
        kind: str = "image",
        talker: str = "",
        query: str = "",
        limit: int = 60,
        offset: int = 0,
    ) -> Dict[str, Any]:
        limit = max(1, min(int(limit or 60), 200))
        offset = max(0, int(offset or 0))
        needle = str(query or "").strip().casefold()
        self._ensure_fs_index()

        self.parser._ensure_fresh_metadata()
        shards = self.parser.list_message_shards()
        if not shards:
            return {"status": "ok", "kind": kind, "total": 0, "items": [], "has_more": False}

        if kind == "image":
            type_sql = "local_type = 3"
        elif kind == "video":
            type_sql = "local_type = 43"
        elif kind == "file":
            type_sql = "(local_type & 4294967295) = 49"
        else:
            type_sql = "(local_type IN (3, 43) OR (local_type & 4294967295) = 49)"

        if talker:
            session_users = [talker]
        else:
            # Scan active sessions in recent order (up to 120 sessions for snappy UI response)
            session_users = [
                s["username"]
                for s in self.parser.list_sessions(limit=120, collapse_biz=False)
                if not s["username"].startswith("gh_")
            ]

        collected: List[Dict[str, Any]] = []
        per_user_cap = 500 if talker else (150 if needle else 60)

        open_conns: Dict[str, sqlite3.Connection] = {}
        try:
            for u in session_users:
                tname, u_shards, is_biz = self.parser._resolve_session_shards(u)
                if not u_shards:
                    continue
                qt = '"' + tname.replace('"', '""') + '"'
                is_room = u.endswith("@chatroom")
                sess_title = self.parser.get_contact_display_name(u)
                user_items_cnt = 0
                seen_svr: set[str] = set()

                for db_name in u_shards:
                    if user_items_cnt >= per_user_cap:
                        break
                    if db_name not in open_conns:
                        c_obj = self._open_ro(db_name)
                        if c_obj:
                            open_conns[db_name] = c_obj
                    conn = open_conns.get(db_name)
                    if not conn:
                        continue
                    try:
                        rows = conn.execute(
                            f"""
                            SELECT local_id, server_id, local_type, real_sender_id, create_time,
                                   message_content, compress_content, packed_info_data
                            FROM {qt}
                            WHERE {type_sql}
                            ORDER BY create_time DESC
                            LIMIT ?
                            """,
                            (per_user_cap - user_items_cnt,),
                        ).fetchall()
                    except sqlite3.Error:
                        continue

                    for raw_lid, srv_id, ltype, sid, ts, mc, cc, packed in rows:
                        srv_s = str(srv_id) if (srv_id is not None and str(srv_id) not in ("", "0")) else ""
                        if srv_s:
                            if srv_s in seen_svr:
                                continue
                            seen_svr.add(srv_s)

                        raw = decompress_wechat_payload(mc) or decompress_wechat_payload(cc)
                        prefix, body = self.parser._strip_group_prefix(raw, is_room)
                        _su, sender_name, is_self = self.parser._resolve_sender_for_shard(
                            db_name, is_biz, u, is_room, sess_title, sid, prefix
                        )
                        dt_str = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S") if ts else ""
                        lid = encode_shard_local_id(db_name, raw_lid)

                        if ltype == 3:
                            img_md5 = ""
                            content_md5 = ""
                            m = re.search(r'md5="([a-fA-F0-9]{32})"', body or "")
                            if m:
                                content_md5 = m.group(1).lower()
                            if packed and isinstance(packed, bytes):
                                hashes = re.findall(rb"[a-fA-F0-9]{32}", packed)
                                if hashes:
                                    img_md5 = hashes[0].decode().lower()
                            if not img_md5:
                                img_md5 = content_md5
                            if not img_md5:
                                continue
                            if needle and needle not in f"{sess_title} {sender_name} {img_md5}".casefold():
                                continue
                            extra_q = f"&content_md5={content_md5}" if (content_md5 and content_md5 != img_md5) else ""
                            collected.append({
                                "kind": "image",
                                "session_username": u,
                                "session_title": sess_title,
                                "sender_name": sender_name,
                                "is_self": is_self,
                                "local_id": lid,
                                "timestamp": ts or 0,
                                "create_time": dt_str,
                                "md5": img_md5,
                                "content_md5": content_md5,
                                "preview_url": f"/api/image?session={u}&md5={img_md5}{extra_q}&v=2",
                                "title": f"图片_{img_md5[:8]}",
                            })
                            user_items_cnt += 1

                        elif ltype == 43:
                            vid_md5 = ""
                            if packed and isinstance(packed, bytes):
                                hashes = re.findall(rb"[a-fA-F0-9]{32}", packed)
                                if hashes:
                                    vid_md5 = hashes[0].decode().lower()
                            if not vid_md5:
                                m = re.search(r'md5="([a-fA-F0-9]{32})"', body or "")
                                if m:
                                    vid_md5 = m.group(1).lower()
                            if not vid_md5:
                                continue
                            vslot = self._video_index.get(vid_md5, {})
                            mp4_path = vslot.get("mp4")
                            thumb_path = vslot.get("thumb")
                            sz = mp4_path.stat().st_size if mp4_path and mp4_path.exists() else 0
                            if needle and needle not in f"{sess_title} {sender_name} {vid_md5}".casefold():
                                continue
                            collected.append({
                                "kind": "video",
                                "session_username": u,
                                "session_title": sess_title,
                                "sender_name": sender_name,
                                "is_self": is_self,
                                "local_id": lid,
                                "timestamp": ts or 0,
                                "create_time": dt_str,
                                "md5": vid_md5,
                                "has_video": bool(mp4_path),
                                "has_thumb": bool(thumb_path),
                                "size_bytes": sz,
                                "thumb_url": f"/api/resource_thumb?md5={vid_md5}" if thumb_path else "",
                                "video_url": f"/api/resource_video?md5={vid_md5}" if mp4_path else "",
                                "title": f"视频_{vid_md5[:8]}.mp4",
                            })
                            user_items_cnt += 1

                        else:
                            # File attachment check (<type>6</type>)
                            if "<type>6</type>" not in (body or ""):
                                continue
                            fname = ""
                            fext = ""
                            fsize = 0
                            try:
                                xml_start = body.find("<")
                                if xml_start >= 0:
                                    root = ET.fromstring(body[xml_start:])
                                    appmsg = root.find("appmsg") if root.find("appmsg") is not None else root
                                    fname = (appmsg.findtext("title") or "").strip()
                                    fext = (appmsg.findtext(".//fileext") or "").strip().lower()
                                    fsize = int(appmsg.findtext(".//totallen") or 0)
                            except Exception:
                                m_t = re.search(r"<title>(.*?)</title>", body or "", re.S)
                                if m_t:
                                    fname = m_t.group(1).replace("<![CDATA[", "").replace("]]>", "").strip()

                            if not fname:
                                continue

                            # Packed info often stores the deduplicated filename on disk e.g. 明日达icon.png(4).zip
                            disk_name = ""
                            if packed and isinstance(packed, bytes):
                                try:
                                    dec_p = packed.decode("utf-8", errors="ignore")
                                    m_fn = re.findall(r"[\w\u4e00-\u9fa5\(\)\-\.\s·：_]+\.[a-zA-Z0-9]{1,8}", dec_p)
                                    if m_fn:
                                        disk_name = m_fn[-1].strip()
                                except Exception:
                                    pass

                            matched_month = ""
                            matched_name = ""
                            for cand_name in ([disk_name, fname] if disk_name else [fname]):
                                if cand_name and cand_name in self._file_index:
                                    matched_month, matched_path, disk_sz = self._file_index[cand_name][-1]
                                    matched_name = cand_name
                                    if not fsize:
                                        fsize = disk_sz
                                    break

                            if needle and needle not in f"{fname} {sess_title} {sender_name} {fext}".casefold():
                                continue

                            dl_url = ""
                            if matched_month and matched_name:
                                from urllib.parse import quote
                                dl_url = f"/api/resource_file?month={quote(matched_month)}&name={quote(matched_name)}"

                            collected.append({
                                "kind": "file",
                                "session_username": u,
                                "session_title": sess_title,
                                "sender_name": sender_name,
                                "is_self": is_self,
                                "local_id": lid,
                                "timestamp": ts or 0,
                                "create_time": dt_str,
                                "title": fname,
                                "file_ext": fext or (Path(fname).suffix.lstrip(".").lower()),
                                "size_bytes": fsize,
                                "has_local_file": bool(dl_url),
                                "download_url": dl_url,
                            })
                            user_items_cnt += 1
        finally:
            for c_obj in open_conns.values():
                c_obj.close()

        collected.sort(key=lambda x: x["timestamp"], reverse=True)
        total = len(collected)
        page = collected[offset : offset + limit]
        return {
            "status": "ok",
            "kind": kind,
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": offset + len(page) < total,
            "items": page,
        }

    def resolve_video_thumb(self, md5: str) -> Optional[Path]:
        self._ensure_fs_index()
        slot = self._video_index.get((md5 or "").lower().strip(), {})
        p = slot.get("thumb")
        if p and p.is_file() and self.wxid_dir:
            try:
                p.resolve().relative_to((self.wxid_dir / "msg" / "video").resolve())
                return p
            except ValueError:
                return None
        return None

    def resolve_video_mp4(self, md5: str) -> Optional[Path]:
        self._ensure_fs_index()
        slot = self._video_index.get((md5 or "").lower().strip(), {})
        p = slot.get("mp4")
        if p and p.is_file() and self.wxid_dir:
            try:
                p.resolve().relative_to((self.wxid_dir / "msg" / "video").resolve())
                return p
            except ValueError:
                return None
        return None

    def resolve_chat_file(self, month: str, name: str) -> Optional[Path]:
        if not self.wxid_dir or not month or not name:
            return None
        if "/" in month or "\\" in month or ".." in month or "/" in name or "\\" in name or ".." in name:
            return None
        root = (self.wxid_dir / "msg" / "file").resolve()
        candidate = (root / month / name).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            return None
        if candidate.is_symlink() or not candidate.is_file():
            return None
        return candidate

    # ------------------------------------------------------------------
    # ⑪ 数据库备份（Snapshots 一致性只读备份）
    # ------------------------------------------------------------------
    def create_database_backup(self, state_store: Any) -> Dict[str, Any]:
        backup_dir = self.exports_dir / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)

        ts_label = datetime.now().strftime("%Y%m%d_%H%M%S")
        zip_name = f"wechat_db_snapshot_{ts_label}.zip"
        zip_path = backup_dir / zip_name

        db_files = sorted(p for p in self.decrypted_dir.glob("*.db") if p.is_file())
        if not db_files:
            raise RuntimeError("decrypted 目录中未找到可备份的 SQLite 数据库")

        db_details = []
        total_tables = 0
        total_rows = 0

        with tempfile.TemporaryDirectory(prefix=".staging_", dir=str(backup_dir)) as staging_str:
            staging = Path(staging_str)
            for src_path in db_files:
                dst_path = staging / src_path.name
                src_conn = sqlite3.connect(src_path.resolve().as_uri() + "?mode=ro", uri=True)
                dst_conn = sqlite3.connect(str(dst_path))
                tables: List[str] = []
                db_rows = 0
                try:
                    src_conn.backup(dst_conn, pages=2000, sleep=0.005)
                    try:
                        dst_conn.execute("PRAGMA journal_mode=DELETE;")
                    except sqlite3.Error:
                        pass
                    tables = [
                        r[0]
                        for r in dst_conn.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                        ).fetchall()
                    ]
                    for idx in range(0, len(tables), 150):
                        chunk_tables = tables[idx : idx + 150]
                        expr = " + ".join(
                            f'(SELECT COUNT(*) FROM "' + str(t).replace('"', '""') + '")'
                            for t in chunk_tables
                        )
                        try:
                            cnt = dst_conn.execute(f"SELECT {expr}").fetchone()[0]
                            db_rows += int(cnt or 0)
                        except sqlite3.Error:
                            for t in chunk_tables:
                                qt = '"' + str(t).replace('"', '""') + '"'
                                try:
                                    c1 = dst_conn.execute(f"SELECT COUNT(*) FROM {qt}").fetchone()[0]
                                    db_rows += int(c1 or 0)
                                except sqlite3.Error:
                                    continue
                finally:
                    dst_conn.close()
                    src_conn.close()

                total_tables += len(tables)
                total_rows += db_rows
                db_details.append({
                    "name": src_path.name,
                    "tables": len(tables),
                    "rows": db_rows,
                    "size_bytes": dst_path.stat().st_size,
                })

            manifest = {
                "backup_name": f"Snapshot {ts_label}",
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "account": self.parser.my_wxid,
                "db_count": len(db_details),
                "table_count": total_tables,
                "row_count": total_rows,
                "databases": db_details,
            }
            (staging / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )

            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
                zf.write(staging / "manifest.json", arcname="manifest.json")
                for d in db_details:
                    zf.write(staging / d["name"], arcname=d["name"])

        h = hashlib.sha256()
        with zip_path.open("rb") as fh:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                h.update(chunk)

        rec_info = {
            "backup_name": f"微信解密库快照 {ts_label}",
            "file_name": zip_name,
            "size_bytes": zip_path.stat().st_size,
            "db_count": len(db_details),
            "table_count": total_tables,
            "row_count": total_rows,
            "sha256": h.hexdigest(),
            "databases": db_details,
        }
        if state_store:
            return state_store.record_backup(rec_info)
        return rec_info

    # ------------------------------------------------------------------
    # 本地语音转写模型缓存状态（只读检查，绝不下载模型）
    # ------------------------------------------------------------------
    @staticmethod
    def get_voice_model_status() -> Dict[str, Any]:
        whisper_dir = Path.home() / ".cache" / "whisper"
        models = []
        for mname in ("tiny", "base", "small", "medium"):
            pt_file = whisper_dir / f"{mname}.pt"
            exists = pt_file.exists()
            sz = pt_file.stat().st_size if exists else 0
            models.append({
                "name": mname,
                "cached": exists,
                "size_mb": round(sz / (1024 * 1024), 1) if sz else 0,
            })
        return {
            "whisper_cache_dir_exists": whisper_dir.exists(),
            "models": models,
            "ffmpeg_available": bool(shutil.which("ffmpeg") or Path("/opt/homebrew/bin/ffmpeg").is_file()),
        }
