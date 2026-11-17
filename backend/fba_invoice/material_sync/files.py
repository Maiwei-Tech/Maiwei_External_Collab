"""NAS 原件发布边界；副本、备份和已校验成品分别保存。"""
from __future__ import annotations

import os
import logging
from pathlib import Path
import shutil
import uuid

from .merge import SyncError, UnknownWrite
from .xlsx import fingerprint

log = logging.getLogger(__name__)


def source_file(root: Path, department: str) -> Path:
    from ..params import DEPARTMENTS
    if department not in DEPARTMENTS:
        raise SyncError("发货部门无效")
    parent = Path(root).resolve()
    filename = department + "海关编码汇总表.xlsx"
    path = (parent / filename).resolve()
    if path.parent != parent or path.name != filename:
        raise SyncError("本地资料路径超出允许目录")
    return path


def stage(source: Path, working: Path):
    working.parent.mkdir(parents=True, exist_ok=True)
    if not source.exists():
        return "missing"
    before = source.stat()
    shutil.copyfile(source, working)
    after = source.stat()
    if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
        working.unlink(missing_ok=True)
        raise SyncError("复制期间原表发生变化，请稍后重试")
    return fingerprint(working)


class NotPublished(SyncError):
    """已明确停止在替换原件之前，可以重新预览。"""


def publish(source: Path, output: Path, expected: str, backup: Path, guard=lambda: None):
    try:
        return _publish(source, output, expected, backup, guard)
    except UnknownWrite:
        raise
    except (SyncError, OSError) as error:
        message = str(error) if isinstance(error, SyncError) else "原表替换前文件准备失败，产出保留，可重新预览"
        raise NotPublished(message) from None


def _publish(source, output, expected, backup, guard):
    from amz_daily_sheet.job import _file_is_open
    guard()
    if source.exists():
        if expected == "missing" or fingerprint(source) != expected:
            raise SyncError("原表已有新修改，停止回写")
        if _file_is_open(source):
            raise SyncError("原表正在使用，保留产出等待重试")
        backup.parent.mkdir(parents=True, exist_ok=True)
        if not backup.exists():
            shutil.copyfile(source, backup)
            if fingerprint(backup) != expected:
                raise SyncError("原件备份未通过校验")
    elif expected != "missing":
        raise SyncError("原表已消失，不能重新创建覆盖删除意图")
    if not source.parent.is_dir():
        raise SyncError("NAS 目录不可用，不能在未挂载路径建立替代目录")
    temporary = source.with_name(".material-sync-" + uuid.uuid4().hex + ".part")
    try:
        shutil.copyfile(output, temporary)
        if fingerprint(temporary) != fingerprint(output):
            raise SyncError("NAS 暂存文件校验失败")
        guard()
        if source.exists():
            if expected == "missing" or fingerprint(source) != expected or _file_is_open(source):
                raise SyncError("发布前原表发生变化或被占用")
        elif expected != "missing":
            raise SyncError("发布前原表已消失")
        try: os.replace(temporary, source)
        except OSError: raise UnknownWrite("NAS 原件替换结果未知，请先回读核实") from None
    finally:
        try: temporary.unlink(missing_ok=True)
        except OSError: log.warning("event=invoice.material_sync.nas_temporary_retained name=%s", temporary.name)
