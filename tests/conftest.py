"""Keep pytest and the subprocesses it starts away from live Workbench data."""

import fcntl
import os
import pwd
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest


class LiveTestDataAccess(BaseException):
    """A test tried to access a live data path, even if its code catches normal I/O errors."""


def _directory_for_fd(fd):
    if hasattr(fcntl, "F_GETPATH"):
        return Path(os.fsdecode(fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024).split(b"\0", 1)[0]))
    return Path(os.readlink(f"/proc/self/fd/{fd}"))


@pytest.hookimpl(trylast=True)
def pytest_configure(config):
    owner_home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    test_root = config._tmp_path_factory.mktemp("workbench-suite").resolve()
    home, data, tmp = (test_root / name for name in ("home", "data", "tmp"))
    for directory in (home, data, tmp):
        directory.mkdir()

    patch = pytest.MonkeyPatch()
    config.add_cleanup(patch.undo)
    # Older modules also resolve paths such as config.json relative to cwd.
    patch.chdir(data)
    for name in ("WECHAT_CONFIG_PATH", "WECHAT_DECRYPTED_DIR", "WECHAT_EXPORTS_DIR",
                 "WECHAT_WORKBENCH_STATE_DB", "WECHAT_KB_OUTPUT_DIR",
                 "WECHAT_WORKBENCH_FDA_PROBE_PATH", "SUDO_USER"):
        patch.delenv(name, raising=False)
    for name in ("HOME", "WECHAT_REAL_USER_HOME", "CFFIXED_USER_HOME"):
        patch.setenv(name, str(home))
    patch.setenv("TMPDIR", str(tmp))
    patch.setattr(tempfile, "tempdir", str(tmp))
    patch.setattr(sys, "dont_write_bytecode", True)
    patch.setenv("WECHAT_WORKBENCH_DATA_DIR", str(data))
    patch.setenv("WECHAT_SKIP_LEGACY_DEV_PROBE", "1")
    patch.setenv("WECHAT_KEY_OFFLINE_ONLY", "1")

    user_data = (
        owner_home / "Library/Application Support/微信数据工作台",
        owner_home / "Library/Containers/com.tencent.xinWeChat",
        owner_home / "Desktop",
        owner_home / ".wcdb-key-tool",
        owner_home / ".wx-cli",
        owner_home / ".hermes",
    )
    checkouts = (config.rootpath, owner_home / "Documents/github/local-wechat-extractor")
    repo_data = tuple(
        checkout / name
        for checkout in checkouts
        for name in ("config.json", "config.json.bak", ".config.json.lock", "decrypted", "exports", "accounts")
    )
    protected = tuple(path.resolve() for path in (*user_data, *repo_data))
    mutators = {
        "os.mkdir": ((0, 2),), "os.rmdir": ((0, 1),), "os.remove": ((0, 1),),
        "os.rename": ((0, 2), (1, 3)), "os.link": ((0, 2), (1, 3)), "os.symlink": ((1, 2),),
        "os.chmod": ((0, 2),), "os.chown": ((0, 3),), "os.utime": ((0, 3),),
        "os.truncate": ((0, None),),
    }
    enabled = True

    def guard(event, args):
        if not enabled:
            return
        if event == "open":
            paths = ((args[0], None),)
            write = bool(args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
        elif event in ("os.listdir", "os.scandir", "sqlite3.connect"):
            paths, write = ((args[0], None),), False
        elif event in mutators:
            paths = ((args[index], None if fd is None else args[fd]) for index, fd in mutators[event])
            write = True
        else:
            return
        for value, dir_fd in paths:
            if not isinstance(value, (str, bytes, os.PathLike)) or value == ":memory:":
                continue
            raw = os.fsdecode(value)
            if event == "sqlite3.connect" and raw.startswith("file:"):
                raw = unquote(urlsplit(raw).path)
            path = Path(raw)
            if not path.is_absolute() and dir_fd is not None and dir_fd >= 0:
                path = _directory_for_fd(dir_fd) / path
            path = path.absolute()
            resolved = path.resolve()
            if any(candidate.is_relative_to(root) for candidate in (path, resolved) for root in protected):
                raise LiveTestDataAccess(f"pytest reached a live Workbench path: {path}")
            if write and resolved.is_relative_to(owner_home) and not resolved.is_relative_to(test_root):
                raise LiveTestDataAccess(f"pytest tried to write to the real home: {path}")

    def disable():
        nonlocal enabled
        enabled = False

    sys.addaudithook(guard)
    config.add_cleanup(disable)
