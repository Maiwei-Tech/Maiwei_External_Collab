"""私有预览和工作副本；摘要随预览固定，不接受浏览器传回的任意修改清单。"""
import hashlib
import json
import os
from pathlib import Path
import re
import uuid

from .merge import Change, Plan, Snapshot, SyncError


def digest(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode()).hexdigest()


def snapshot(data):
    return Snapshot(**data)


def plan(data):
    return Plan(**{**data, "changes": [Change(**v) for v in data["changes"]]})


class Artifacts:
    def __init__(self, root):
        self.root = Path(root)

    def path(self, run_id, name):
        try:
            if str(uuid.UUID(run_id)) != run_id: raise ValueError()
        except (ValueError, TypeError, AttributeError):
            raise SyncError("同步任务标识无效") from None
        if name not in {"preview.json", "review.json", "input.xlsx", "output.xlsx", "output.empty.xlsx", "backup.xlsx"} and not re.fullmatch(r"review-(changes|holds|conflicts)-[0-9]{1,6}\.json", name):
            raise SyncError("同步文件类型无效")
        return self.root / "runs" / run_id / name

    def _save(self, run_id, name, data):
        target = self.path(run_id, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(".tmp")
        try:
            temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        return digest(data)

    def save(self, run_id, data):
        version = self._save(run_id, "preview.json", data)
        index = {"preview_digest": version, "categories": {}}
        for category in ("changes", "holds", "conflicts"):
            pages, chunk, total = [], [], 0
            for entry in data["entries"]:
                for row in entry["plan"][category]:
                    chunk.append({"country": entry["country"], **row})
                    total += 1
                    if len(chunk) == 100:
                        pages.append(self._save(run_id, f"review-{category}-{len(pages)}.json", chunk))
                        chunk = []
            if chunk: pages.append(self._save(run_id, f"review-{category}-{len(pages)}.json", chunk))
            index["categories"][category] = {"total": total, "pages": pages}
        self._save(run_id, "review.json", index)
        return version

    def review(self, run_id, expected, category, start, limit):
        if category not in {"changes", "holds", "conflicts"}: raise SyncError("差异分类无效")
        try:
            index = json.loads(self.path(run_id, "review.json").read_text(encoding="utf-8"))
            if index["preview_digest"] != expected: raise SyncError("差异索引已变化，请重新预览")
            entry = index["categories"][category]
            first, last = start // 100, (start + limit - 1) // 100
            rows = []
            for n in range(first, min(last + 1, len(entry["pages"]))):
                data = json.loads(self.path(run_id, f"review-{category}-{n}.json").read_text(encoding="utf-8"))
                if digest(data) != entry["pages"][n]: raise SyncError("差异分页指纹不一致")
                rows.extend(data)
            return rows[start % 100:start % 100 + limit], entry["total"]
        except (OSError, ValueError, KeyError, TypeError):
            raise SyncError("差异分页不可用，请重新预览") from None

    def load(self, run_id, expected=None):
        try:
            data = json.loads(self.path(run_id, "preview.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise SyncError("同步预览文件不可用，请重新预览") from None
        if expected and digest(data) != expected:
            raise SyncError("同步预览指纹不一致，请重新预览")
        return data
