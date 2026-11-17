"""任务产物按内容归档，人工后续重做发票不会覆盖自动任务已发布文件。"""
from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

from fba_inbound.datadir import data_root, resolve_under
from fba_invoice.storage import InvoiceStorageError, _assert_ready

DIRECTORY = "fba-automation-artifacts"


def save(job_id, content, suffix):
    _assert_ready("自动服务产物")
    uuid.UUID(job_id)
    if suffix not in {".pdf", ".xlsx"}:
        raise InvoiceStorageError("自动产物类型不受支持")
    digest = hashlib.sha256(content).hexdigest()
    relative = Path(job_id) / (digest + suffix)
    target = data_root(DIRECTORY) / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    
    temporary = target.with_name("." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_bytes(content)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return relative.as_posix()


def resolve(relative):
    path = resolve_under(data_root(DIRECTORY), relative)
    if path is None or not path.is_file():
        raise InvoiceStorageError("自动任务归档文件不存在")
    return path
