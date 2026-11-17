"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

@dataclass
class LocalWrite:
    source: Path
    destination: Path
    options: dict[str, Any]


class FileReservations:
    """整批保留文件归属，阻止两家误配到同一个原表或同名产出。只在主线程使用。"""

    def __init__(self):
        self.owners = {}

    def remember(self, source: Path, output: Path, shop: str):
        
        for path in (source, output):
            self.owners.setdefault(("path", os.path.normcase(str(path.resolve()))), shop)

    def claim(self, source: Path, output: Path, shop: str):
        stamp = source.stat()
        keys = [("path", os.path.normcase(str(p.resolve()))) for p in (source, output)]
        if stamp.st_ino:
            keys.append(("inode", stamp.st_dev, stamp.st_ino))
        conflict = next((self.owners[k] for k in keys if k in self.owners and self.owners[k] != shop), None)
        if conflict:
            return conflict
        self.owners.update((k, shop) for k in keys)
        return None
