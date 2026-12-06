#!/usr/bin/env python3
"""
唯一数据根目录解析、三处候选自动自愈与端口自愈模块 (data_root)

规范约束（docs/故障态与引导规范.md 第 0.1、F10、第九章）：
1. 唯一 `data_root` 解析入口（显式参数 / 环境变量 `WECHAT_WORKBENCH_DATA_DIR` -> `env.json` -> 历史候选 -> Application Support），
   供 `web/server.py`、`cli.py`、MCP 服务共用；
2. 数据目录找不到时，按候选目录自动探测（Application Support、`~/local-wechat-extractor`、
   `~/Documents/github/local-wechat-extractor`）并原子写回数据目录指针；
3. 只解析工作台数据目录，不启动微信或取钥匙。
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from modules.data_paths import (
    DATA_POINTER_FILENAME,
    ENV_STATE_FILENAME,
    _has_existing_workbench_data,
    default_app_support_dir,
    is_bundled_app_runtime,
    resolve_data_root,
    resolve_user_home,
    save_data_root_pointer,
)


def _iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def list_data_root_candidates(
    code_root: Optional[Path] = None,
    user_home: Optional[str] = None,
    current_data_root: Optional[Path] = None,
    extra_candidates: Optional[Iterable[Path]] = None,
) -> List[Path]:
    """按优先级列出本机可能存在工作台配置与已整理数据的候选根目录。"""
    home = resolve_user_home(user_home)
    app_support = default_app_support_dir(str(home))
    resolved_code = (
        Path(code_root).resolve()
        if code_root is not None
        else Path(__file__).resolve().parent.parent
    )

    raw_list: List[Path] = []
    if current_data_root is not None:
        raw_list.append(Path(current_data_root).expanduser())

    env_dir = os.environ.get("WECHAT_WORKBENCH_DATA_DIR", "").strip()
    if env_dir:
        raw_list.append(Path(env_dir).expanduser())

    for fname in (ENV_STATE_FILENAME, DATA_POINTER_FILENAME):
        st_file = app_support / fname
        if st_file.is_file():
            try:
                meta = json.loads(st_file.read_text(encoding="utf-8"))
                saved = str(meta.get("data_root") or "").strip()
                if saved:
                    raw_list.append(Path(saved).expanduser())
            except Exception:
                pass

    if extra_candidates:
        for extra in extra_candidates:
            raw_list.append(Path(extra).expanduser())

    # 标准三处候选：Application Support、~/local-wechat-extractor、~/Documents/github/local-wechat-extractor
    raw_list.append(app_support)
    if os.environ.get("WECHAT_SKIP_LEGACY_DEV_PROBE", "").strip() != "1":
        raw_list.append(home / "local-wechat-extractor")
        raw_list.append(home / "Documents" / "github" / "local-wechat-extractor")

    if not is_bundled_app_runtime(resolved_code):
        raw_list.append(resolved_code)

    deduped: List[Path] = []
    seen: set[str] = set()
    for p in raw_list:
        key = str(p.resolve(strict=False))
        if key not in seen:
            seen.add(key)
            deduped.append(p)
    return deduped


def resolve_unified_data_root(
    code_root: Optional[Path] = None,
    user_home: Optional[str] = None,
    explicit_data_root: Optional[str] = None,
) -> Path:
    """全模块唯一的 data_root 解析入口（server / cli / MCP 共用）。"""
    if explicit_data_root and str(explicit_data_root).strip():
        return Path(str(explicit_data_root).strip()).expanduser()
    return resolve_data_root(code_root=code_root, user_home=user_home)


def heal_data_root(
    code_root: Optional[Path] = None,
    user_home: Optional[str] = None,
    current_data_root: Optional[Path] = None,
    extra_candidates: Optional[Iterable[Path]] = None,
    apply_to_environ: bool = True,
) -> Dict[str, Any]:
    """找回可同步的配置目录，保留桌面壳写入的 env.json。"""
    home = resolve_user_home(user_home)
    app_support = default_app_support_dir(str(home))
    candidates = list_data_root_candidates(
        code_root=code_root,
        user_home=str(home),
        current_data_root=current_data_root,
        extra_candidates=extra_candidates,
    )

    for cand in candidates:
        if _has_existing_workbench_data(cand) and (cand / "config.json").is_file():
            save_data_root_pointer(app_support / DATA_POINTER_FILENAME, cand)
            if apply_to_environ:
                os.environ["WECHAT_WORKBENCH_DATA_DIR"] = str(cand)
            return {
                "healed": True,
                "data_root": str(cand),
                "config_path": str(cand / "config.json"),
                "checked_candidates": [str(c) for c in candidates],
                "checked_at": _iso_now(),
            }

    fallback = resolve_unified_data_root(code_root=code_root, user_home=str(home))
    return {
        "healed": False,
        "error_code": "DATA_ROOT_NOT_FOUND",
        "data_root": str(fallback),
        "config_path": str(fallback / "config.json"),
        "checked_candidates": [str(c) for c in candidates],
        "checked_at": _iso_now(),
    }
