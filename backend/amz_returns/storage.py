"""Atomic, private report snapshots, outside public static files."""
import hashlib
import json
import re
import uuid
from pathlib import Path

class Storage:
    def __init__(self, root):
        self.root = Path(root)

    def path(self, job_id, name):
        if not re.fullmatch(r"[a-f0-9]{32}", job_id):
            raise ValueError("无效任务编号")
        if name in (".", "..") or not re.fullmatch(r"[a-z0-9_.-]+", name):
            raise ValueError("无效报告文件名")
        folder = self.root / job_id
        folder.mkdir(parents=True, exist_ok=True)
        return folder / name

    def write(self, job_id, name, value):
        target = self.path(job_id, name)
        data = json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
        digest = hashlib.sha256(data).hexdigest()
        target = target.with_name(target.stem + "-" + digest + target.suffix)
        temporary = target.with_name(target.name + "." + uuid.uuid4().hex + ".tmp")
        temporary.write_bytes(data)
        temporary.replace(target)
        return digest

    def read(self, job_id, name, digest=None):
        target = self.path(job_id, name)
        if digest:
            target = target.with_name(target.stem + "-" + digest + target.suffix)
        data = target.read_bytes()
        if digest and hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("报告文件校验失败")
        return json.loads(data)
