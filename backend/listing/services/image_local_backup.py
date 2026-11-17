"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from config import config


_BED_HOST_SUFFIXES = ("imgdb.cn", "imgdb.cc", "imgdd.cc", "imgos.cn", "superbed.cc")

_I_PATH_RE = re.compile(r"^/i/([A-Za-z0-9][A-Za-z0-9._-]*)$")


def is_bed_host(hostname: Optional[str]) -> bool:
    host = (hostname or "").lower().strip()
    return bool(host) and any(host == s or host.endswith("." + s) for s in _BED_HOST_SUFFIXES)


def backup_root() -> Optional[Path]:
    """本地 backup 根目录(指向含 `i/` 或 `files/i/` 的目录)。空 = 关闭兜底。

    优先 env IMG_LOCAL_BACKUP_ROOT,其次 config.listing.image_local_backup_root。
    """
    raw = str(
        os.environ.get("IMG_LOCAL_BACKUP_ROOT")
        or ((config.get("listing") or {}).get("image_local_backup_root") or "")
    ).strip()
    if not raw:
        return None
    try:
        p = Path(raw)
        return p if p.exists() else None
    except Exception:
        return None


def resolve_local_backup_file(cdn_url: str) -> Optional[Path]:
    """图床 URL → 本地 backup 文件路径(存在才返回);任何不匹配/未配置 → None。"""
    root = backup_root()
    if not root:
        return None
    try:
        parsed = urlparse(cdn_url)
    except Exception:
        return None
    if not is_bed_host(parsed.hostname):
        return None
    m = _I_PATH_RE.match(parsed.path or "")
    if not m:
        return None
    name = m.group(1)  
    
    for candidate in (root / "i" / name, root / "files" / "i" / name):
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None
