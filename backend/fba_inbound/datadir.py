"""数据盘目录助手 —— 从 `label_archive` 抽出来的公共三件套。

给箱标(`fba-labels`)、发货计划原件(`fba-plans`)、发票(`fba-invoices`)共用。

★ 行为与 `label_archive` 原实现逐字一致:根目录优先 `PORTAL_DATA`(174 上 deploy.sh 用的
  就是这个名字),没有就沿 `backend/static` 软链反查数据盘,再没有退到 `backend/<子目录>/`。
  数据盘哨兵 `.mounted` 的判定逻辑与 `main.py` 的 `_hz_sentinel_path()` 保持一致。
★ 这里**不抛业务异常**,只回答「根在哪 / 盘挂没挂 / 这条相对路径是否越界」。
  用什么异常类、给运营看什么文案,由各调用方自己定 —— 箱标是 `FbaLabelError`,
  发票另有一套,文案也不一样(箱标要提醒「货件已经建了」,发票没这回事)。
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional

_BACKEND = Path(__file__).resolve().parents[1]


def data_root(subdir: str) -> Path:
    """`<数据盘>/<subdir>`。开发机没有数据盘时是 `backend/<subdir>/`,都不在 `/static` 树下。"""
    data_dir = (os.environ.get("PORTAL_DATA") or "").strip()
    if data_dir:
        return Path(data_dir) / subdir
    static_link = _BACKEND / "static"
    try:
        if static_link.is_symlink():
            
            return static_link.resolve().parent / subdir
    except OSError:
        pass
    return _BACKEND / subdir


def sentinel_path() -> Optional[Path]:
    """数据盘挂载哨兵。None = 开发机,没有数据盘的概念。"""
    explicit = (os.environ.get("PORTAL_DATA_SENTINEL") or "").strip()
    if explicit:
        return None if explicit.lower() in ("0", "off", "false", "no") else Path(explicit)
    data_dir = (os.environ.get("PORTAL_DATA") or "").strip()
    if data_dir:
        return None if data_dir.lower() in ("0", "off", "false", "no") else Path(data_dir) / ".mounted"
    try:
        static_link = _BACKEND / "static"
        if static_link.is_symlink():
            return static_link.resolve().parent / ".mounted"
    except OSError:
        return None
    return None


def disk_ready() -> bool:
    """盘挂着没有。开发机(无哨兵)恒为 True。"""
    sentinel = sentinel_path()
    return sentinel is None or sentinel.exists()


def safe_name(value: str) -> str:
    """把任意字符串压成能当文件名的 ASCII 片段。"""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return cleaned or "unknown"


def resolve_under(root: Path, relative: str) -> Optional[Path]:
    """把库里存的相对路径还原成磁盘路径;越出 `root` 就返回 None。

    ★ 相对路径来自库里的一行,而端点会拿用户传的下标去取它。不做这道校验,
      一个被篡改的 `../../` 就能读到磁盘上任意文件。这里只判越界,不判文件是否存在。
    """
    base = root.resolve()
    candidate = (base / relative).resolve()
    if candidate != base and base not in candidate.parents:
        return None
    return candidate
