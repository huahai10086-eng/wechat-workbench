#!/usr/bin/env python3
"""
增量自动扫描与同步引擎 (SyncEngine)
负责监听、检测并毫秒级增量解密微信本地数据库，保持当前或指定账号的 decrypted/ 目录始终最新。
并发锁（进程内线程锁 + 跨进程 .sync.lock 文件锁）严格按账号隔离。
"""

import fcntl
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from decryptor import WeChatDecryptor
from modules.account_manager import (
    AccountManager,
    KeychainBackend,
    resolve_default_config_path,
)
from modules.shard_index import (
    BIZ_SHARD_RE,
    EXCLUDED_MESSAGE_DBS,
    MEDIA_SHARD_RE,
    MSG_SHARD_RE,
    build_or_update_msg_index,
    discover_shards_in_dir,
)


class SyncEngine:
    """微信本地数据库增量同步引擎（支持多账号隔离与账号级并发锁）"""

    _guard_lock = threading.Lock()
    _account_locks: Dict[str, threading.RLock] = {}

    # 固定单文件库（message_* / media_* / biz_message_* 分片通过 discover_tracked_databases 动态发现）
    STATIC_BEFORE_SHARDS = [
        ("contact/contact.db", "contact.db"),
        ("session/session.db", "session.db"),
    ]
    STATIC_AFTER_SHARDS = [
        ("message/message_resource.db", "message_resource.db"),
        ("hardlink/hardlink.db", "hardlink.db"),
        ("emoticon/emoticon.db", "emoticon.db"),
        ("favorite/favorite.db", "favorite.db"),
        ("sns/sns.db", "sns.db"),
    ]

    # 保留类属性兼容旧测试/外部引用；实例运行时调用 discover_tracked_databases() 动态枚举全部分片
    TRACKED_DATABASES = [
        ("contact/contact.db", "contact.db"),
        ("session/session.db", "session.db"),
        ("message/message_0.db", "message_0.db"),
        ("message/media_0.db", "media_0.db"),
        ("message/biz_message_0.db", "biz_message_0.db"),
        ("message/message_resource.db", "message_resource.db"),
        ("hardlink/hardlink.db", "hardlink.db"),
        ("emoticon/emoticon.db", "emoticon.db"),
        ("favorite/favorite.db", "favorite.db"),
        ("sns/sns.db", "sns.db"),
    ]

    @classmethod
    def get_process_account_lock(cls, lock_key: str) -> threading.RLock:
        key = str(lock_key or "__default__")
        with cls._guard_lock:
            lk = cls._account_locks.get(key)
            if lk is None:
                lk = threading.RLock()
                cls._account_locks[key] = lk
            return lk

    def __init__(
        self,
        config_path: Optional[Path] = None,
        decrypted_dir: Optional[Path] = None,
        account: Optional[str] = None,
        keychain_backend: Optional[KeychainBackend] = None,
    ):
        self.config_path = Path(config_path) if config_path is not None else resolve_default_config_path()
        if not self.config_path.exists():
            raise FileNotFoundError(f"配置文件不存在: {self.config_path}")

        self.account_manager = AccountManager(
            config_path=self.config_path,
            base_decrypted_dir=Path(decrypted_dir) if (decrypted_dir is not None and not account) else None,
            keychain_backend=keychain_backend,
            read_only=False,
        )
        self.account_manager.ensure_migrated()
        acct_rec = self.account_manager.resolve_account_record(account)

        self.my_wxid = str(acct_rec.get("wxid") or "").strip()
        db_base = str(acct_rec.get("dbPath") or "").strip()
        if not self.my_wxid or not db_base:
            raise ValueError("当前未配置有效的微信账号 (wxid / dbPath)")

        sec_info = self.account_manager.resolve_account_secret(self.my_wxid)
        secret_bundle = sec_info.get("secret") or {}
        decrypt_key = str(secret_bundle.get("decryptKey") or "").strip()
        if not decrypt_key:
            raise RuntimeError(f"账号 {self.my_wxid} 尚未保存可用的数据库密钥，请先获取密钥")

        self.key_storage = str(sec_info.get("key_storage") or "")
        self.key_warning = str(sec_info.get("warning") or "")
        self.config = {
            "myWxid": self.my_wxid,
            "dbPath": db_base,
        }

        self.db_root = Path(db_base).expanduser() / self.my_wxid / "db_storage"
        self.decrypted_dir = (
            Path(decrypted_dir)
            if decrypted_dir is not None
            else Path(acct_rec.get("decryptedDir") or (self.config_path.resolve().parent / "decrypted"))
        )
        self.decrypted_dir.mkdir(parents=True, exist_ok=True)
        self._lock_key = f"{self.my_wxid}:{self.decrypted_dir.resolve()}"
        self.decryptor = WeChatDecryptor(
            decrypt_key,
            salt_keys=secret_bundle.get("dbSaltKeys"),
        )

    def discover_tracked_databases(self) -> List[tuple]:
        """动态发现源目录中真实存在的 message_* / media_* / biz_message_* 分片与可选附属库。
        注意：文件不存在 ≠ 无权限（如小号从未收发语音时天然不存在 media_0.db，严禁伪造缺失项误导状态）。
        """
        msg_dir = self.db_root / "message"
        msg_dir_listable = False
        try:
            if msg_dir.is_dir():
                os.listdir(str(msg_dir))
                msg_dir_listable = True
        except OSError:
            msg_dir_listable = False

        if msg_dir_listable:
            msg_shards = discover_shards_in_dir(msg_dir, "message") or ["message_0.db"]
            media_shards = discover_shards_in_dir(msg_dir, "media")
            biz_shards = discover_shards_in_dir(msg_dir, "biz")
        else:
            msg_shards = discover_shards_in_dir(msg_dir, "message") or (
                discover_shards_in_dir(self.decrypted_dir, "message") or ["message_0.db"]
            )
            media_shards = discover_shards_in_dir(msg_dir, "media") or discover_shards_in_dir(
                self.decrypted_dir, "media"
            )
            biz_shards = discover_shards_in_dir(msg_dir, "biz") or discover_shards_in_dir(
                self.decrypted_dir, "biz"
            )

        tracked = list(self.STATIC_BEFORE_SHARDS)
        for name in msg_shards:
            if name not in EXCLUDED_MESSAGE_DBS and MSG_SHARD_RE.match(name):
                tracked.append((f"message/{name}", name))
        for name in media_shards:
            if MEDIA_SHARD_RE.match(name):
                tracked.append((f"message/{name}", name))
        for name in biz_shards:
            if BIZ_SHARD_RE.match(name):
                tracked.append((f"message/{name}", name))

        for rel_src, dst_name in self.STATIC_AFTER_SHARDS:
            src_cand = self.db_root / rel_src
            dst_cand = self.decrypted_dir / dst_name
            parent_dir = src_cand.parent
            try:
                if parent_dir.is_dir():
                    os.listdir(str(parent_dir))
                    # 父目录正常可读且源库与已解密副本均不存在：说明该账号尚未生成此可选库，不列入缺失
                    if not src_cand.exists() and not dst_cand.exists():
                        continue
            except PermissionError:
                pass
            except OSError:
                if not dst_cand.exists():
                    continue
            tracked.append((rel_src, dst_name))
        return tracked

    @staticmethod
    def _probe_file_readable(path: Path) -> Tuple[bool, bool]:
        """探测源文件是否存在且具备真实 open 读取权限（防止 macOS TCC 下 stat 成功但 open 报 EPERM 的假绿）。"""
        try:
            if not path.exists():
                return (False, False)
        except PermissionError:
            return (True, False)
        except OSError:
            return (False, False)
        try:
            with open(path, "rb") as fh:
                fh.read(1)
            return (True, True)
        except PermissionError:
            return (True, False)
        except OSError:
            return (True, False)

    @staticmethod
    def _source_pair_sig(src_file: Path, wal_file: Path) -> List[int]:
        try:
            st = src_file.stat()
            s_ns, s_sz = int(st.st_mtime_ns), int(st.st_size)
        except OSError:
            s_ns, s_sz = 0, 0
        try:
            if wal_file.exists():
                wst = wal_file.stat()
                w_ns, w_sz = int(wst.st_mtime_ns), int(wst.st_size)
            else:
                w_ns, w_sz = 0, 0
        except OSError:
            w_ns, w_sz = 0, 0
        return [s_ns, s_sz, w_ns, w_sz]

    @staticmethod
    def _dst_sig(dst_file: Path) -> List[int]:
        try:
            st = dst_file.stat()
            return [int(st.st_mtime_ns), int(st.st_size)]
        except OSError:
            return [0, 0]

    def _load_sync_source_state(self) -> Dict[str, Any]:
        state_file = self.decrypted_dir / ".sync_source_state.json"
        if not state_file.is_file():
            return {}
        try:
            obj = json.loads(state_file.read_text(encoding="utf-8"))
            files = obj.get("files")
            return files if isinstance(files, dict) else {}
        except Exception:
            return {}

    def _save_sync_source_state(self, files_map: Dict[str, Any]) -> None:
        try:
            self.decrypted_dir.mkdir(parents=True, exist_ok=True)
            state_file = self.decrypted_dir / ".sync_source_state.json"
            tmp_file = self.decrypted_dir / f".sync_source_state.{os.getpid()}.tmp"
            tmp_file.write_text(
                json.dumps({"schema": 1, "files": files_map}, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(tmp_file, state_file)
        except Exception:
            pass

    def _file_needs_incremental_sync(
        self,
        dst_name: str,
        src_file: Path,
        wal_file: Path,
        dst_file: Path,
        src_readable: bool,
        latest_src_mtime: float,
        dst_mtime: float,
        saved_state: Dict[str, Any],
    ) -> bool:
        if not src_readable:
            return False
        if not dst_file.exists():
            return True
        rec = saved_state.get(dst_name)
        if isinstance(rec, dict) and rec.get("dst") == self._dst_sig(dst_file):
            return self._source_pair_sig(src_file, wal_file) != rec.get("src")
        return latest_src_mtime > dst_mtime + 0.05

    def check_status(self) -> List[Dict[str, Any]]:
        """检查各数据库的更新状态、真实可读性与源库/WAL 精确签名对比"""
        status_list = []
        saved_state = self._load_sync_source_state()
        for rel_src, dst_name in self.discover_tracked_databases():
            src_file = self.db_root / rel_src
            wal_file = src_file.parent / f"{src_file.name}-wal"
            dst_file = self.decrypted_dir / dst_name

            src_stat_exists, src_readable = self._probe_file_readable(src_file)
            src_exists = bool(src_stat_exists and src_readable)
            src_permission_denied = bool(src_stat_exists and not src_readable)
            dst_exists = dst_file.exists()

            try:
                src_mtime = src_file.stat().st_mtime if src_stat_exists else 0
                src_size_mb = round(src_file.stat().st_size / (1024 * 1024), 2) if src_stat_exists else 0
            except OSError:
                src_mtime = 0
                src_size_mb = 0
            try:
                wal_mtime = wal_file.stat().st_mtime if wal_file.exists() else 0
            except OSError:
                wal_mtime = 0
            latest_src_mtime = max(src_mtime, wal_mtime)

            dst_mtime = dst_file.stat().st_mtime if dst_exists else 0
            needs_sync = self._file_needs_incremental_sync(
                dst_name=dst_name,
                src_file=src_file,
                wal_file=wal_file,
                dst_file=dst_file,
                src_readable=src_readable,
                latest_src_mtime=latest_src_mtime,
                dst_mtime=dst_mtime,
                saved_state=saved_state,
            )

            status_list.append({
                "db_name": dst_name,
                "src_rel": rel_src,
                "src_exists": src_exists,
                "src_stat_exists": src_stat_exists,
                "src_readable": src_readable,
                "src_permission_denied": src_permission_denied,
                "dst_exists": dst_exists,
                "src_size_mb": src_size_mb if src_exists else 0,
                "dst_size_mb": round(dst_file.stat().st_size / (1024 * 1024), 2) if dst_exists else 0,
                "src_mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(latest_src_mtime)) if latest_src_mtime else "-",
                "dst_mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(dst_mtime)) if dst_mtime else "-",
                "needs_sync": needs_sync,
            })
        return status_list

    def sync(self, force: bool = False) -> Dict[str, Any]:
        """
        执行增量同步。
        仅解密有新增内容（或 WAL 变动）的数据库。

        进程内用按账号隔离的线程锁、跨进程用对应账号 decrypted/.sync.lock 文件锁串行化，
        不同账号互不阻塞；同一账号并发调用在锁内重新比对 mtime，前一个已同步过的库会被直接跳过。
        """
        proc_lock = self.get_process_account_lock(self._lock_key)
        with proc_lock, AccountManager.get_account_lock(self.my_wxid):
            self.decrypted_dir.mkdir(parents=True, exist_ok=True)
            lock_path = self.decrypted_dir / ".sync.lock"
            with open(lock_path, "a") as lock_fh:
                fcntl.flock(lock_fh, fcntl.LOCK_EX)
                try:
                    return self._sync_locked(force)
                finally:
                    fcntl.flock(lock_fh, fcntl.LOCK_UN)

    def _sync_locked(self, force: bool = False) -> Dict[str, Any]:
        t0 = time.time()
        synced = []
        skipped = []
        errors = []

        # 先做目录级与源文件级真实读取校验，防止 TCC 拦截 open/listdir 时靠 stat mtime 跳过而返回假绿成功
        try:
            db_root_exists = self.db_root.exists()
        except PermissionError as perm_exc:
            raise PermissionError(
                "无法访问本机微信数据库目录（完全磁盘访问权限未开启或换新版本后授权失配："
                "因为换了新版本，要先在列表里删掉旧的“微信数据工作台”再把新的拖进去）"
            ) from perm_exc

        if db_root_exists:
            try:
                os.listdir(str(self.db_root))
            except PermissionError as perm_exc:
                raise PermissionError(
                    "无法读取本机微信数据库目录（完全磁盘访问权限未开启或换新版本后授权失配："
                    "因为换了新版本，要先在列表里删掉旧的“微信数据工作台”再把新的拖进去）"
                ) from perm_exc

        saved_state = self._load_sync_source_state()
        state_dirty = False

        for rel_src, dst_name in self.discover_tracked_databases():
            src_file = self.db_root / rel_src
            wal_file = src_file.parent / f"{src_file.name}-wal"
            dst_file = self.decrypted_dir / dst_name

            src_stat_exists, src_readable = self._probe_file_readable(src_file)
            if not src_stat_exists:
                continue
            if not src_readable:
                raise PermissionError(
                    f"无法读取微信数据库文件 {dst_name}（完全磁盘访问权限未开启或换新版本后授权失配："
                    "因为换了新版本，要先在列表里删掉旧的“微信数据工作台”再把新的拖进去）"
                )

            src_mtime = src_file.stat().st_mtime
            wal_mtime = wal_file.stat().st_mtime if wal_file.exists() else 0
            latest_src = max(src_mtime, wal_mtime)
            dst_mtime = dst_file.stat().st_mtime if dst_file.exists() else 0

            should_sync = force or self._file_needs_incremental_sync(
                dst_name=dst_name,
                src_file=src_file,
                wal_file=wal_file,
                dst_file=dst_file,
                src_readable=True,
                latest_src_mtime=latest_src,
                dst_mtime=dst_mtime,
                saved_state=saved_state,
            )
            if should_sync:
                try:
                    snap_src_sig = self._source_pair_sig(src_file, wal_file)
                    if not self.decryptor.decrypt_file(src_file, dst_file):
                        raise RuntimeError("源库不可用，未生成更新副本")
                    saved_state[dst_name] = {
                        "src": snap_src_sig,
                        "dst": self._dst_sig(dst_file),
                    }
                    state_dirty = True
                    synced.append(dst_name)
                except Exception as e:
                    errors.append({"db": dst_name, "error": str(e)})
            else:
                skipped.append(dst_name)

        if state_dirty:
            self._save_sync_source_state(saved_state)

        # 同步后在锁内增量刷新跨片统计与 FTS5 索引（无变更分片 0ms 跳过，原子替换不阻塞只读端）
        try:
            build_or_update_msg_index(self.decrypted_dir)
        except Exception as idx_err:
            # 索引为只读查询加速层，失败不阻断数据库解密主流程，查询端会自动回退分片直扫
            print(f"[!] 警告: 刷新跨片检索索引失败 ({idx_err})", file=sys.stderr)

        ts_str = time.strftime("%Y-%m-%d %H:%M:%S")
        if synced:
            try:
                self.account_manager.refresh_account_metadata_after_sync(self.my_wxid, sync_timestamp=ts_str)
            except Exception:
                pass

        duration = round((time.time() - t0) * 1000, 2)
        return {
            "account": self.my_wxid,
            "has_updates": len(synced) > 0,
            "synced": synced,
            "skipped": skipped,
            "errors": errors,
            "duration_ms": duration,
            "timestamp": ts_str,
        }


if __name__ == "__main__":
    engine = SyncEngine()
    res = engine.sync()
    print("Sync Result:", json.dumps(res, ensure_ascii=False, indent=2))
