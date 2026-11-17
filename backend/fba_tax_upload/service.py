from __future__ import annotations

import logging
import os
import re
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pypdfium2 as pdfium
from fastapi import HTTPException, UploadFile
from sqlalchemy.exc import SQLAlchemyError

from config import config
from fba_tax_upload.models import FbaTaxUpload

logger = logging.getLogger(__name__)

TOOL_ROUTE = "/fba-tax-upload/index"
DESTINATION = "R:\\FBA税金单"
DIRECTORY_NAME = "FBA税金单"
MAX_FILES = 100
MAX_FILE_BYTES = 20 * 1024 * 1024


class UploadError(Exception):
    pass


class UploadUncertainError(UploadError):
    pass


def validate_pdf(filename: str, content: bytes) -> None:
    
    reserved = {"CON", "PRN", "AUX", "NUL"}
    reserved.update(f"{prefix}{i}" for prefix in ("COM", "LPT") for i in range(1, 10))
    if (
        not filename
        or filename != filename.strip()
        or any(c in filename for c in '/\\:<>"|?*')
        or any(ord(c) < 32 or ord(c) == 127 for c in filename)
        or len(filename.encode("utf-8")) > 255
        or not filename.lower().endswith(".pdf")
        or filename.split(".")[0].upper() in reserved
    ):
        raise UploadError("仅支持 PDF，文件名不能包含路径、特殊字符或首尾空格。")
    if len(content) > MAX_FILE_BYTES:
        raise UploadError("文件超过 20 MB，请压缩后上传。")
    if not content:
        raise UploadError("文件为空，请重新选择。")
    if not content.startswith(b"%PDF-"):
        raise UploadError("文件内容不是有效 PDF，不能只修改扩展名。")
    try:
        with pdfium.PdfDocument(content) as document:
            if len(document) < 1:
                raise UploadError("PDF 没有页面。")
    except pdfium.PdfiumError:
        raise UploadError("PDF 损坏或需要密码，请上传可直接打开的 PDF。") from None


def _mount_field(value: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), value)


def mounted_device(mount_root: Path, expected_share: str) -> tuple[int, int]:
    """要求真实 CIFS 挂载，autofs 占位和同路径的本地目录都不算。"""
    try:
        lines = Path("/proc/self/mountinfo").read_text(encoding="utf-8").splitlines()
        for line in reversed(lines):
            before, after = line.split(" - ", 1)
            fields, filesystem = before.split(), after.split()
            if _mount_field(fields[4]) != mount_root.as_posix():
                continue
            if filesystem[0] != "cifs" or _mount_field(filesystem[1]).casefold() != expected_share.casefold():
                break
            return tuple(map(int, fields[2].split(":")))
    except (OSError, ValueError, IndexError):
        pass
    raise UploadError("NAS R 共享未正确挂载，请联系管理员检查后重试。")


@contextmanager
def target_directory():
    settings = config.get("fba_tax_upload", {})
    root = Path(settings.get("mount_root", "/mnt/nas-r"))
    share = settings.get("share", "//192.0.2.1/r")
    if not root.is_absolute() or not hasattr(os, "O_DIRECTORY"):
        raise UploadError("上传服务需要 Linux NAS 挂载，请联系管理员检查配置。")
    
    if not (root / DIRECTORY_NAME).is_dir():
        raise UploadError("NAS 目标目录不可访问，请联系管理员检查挂载及目录权限。")
    device = mounted_device(root, share)
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        stat = os.fstat(root_fd)
        if (os.major(stat.st_dev), os.minor(stat.st_dev)) != device:
            raise UploadError("NAS 挂载已变化，请检查后重试。")
        directory_fd = os.open(
            DIRECTORY_NAME, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd
        )
        try:
            
            if os.fstat(directory_fd).st_dev != stat.st_dev:
                raise UploadError("NAS 目标目录挂载不一致，请联系管理员检查。")
            yield directory_fd
        finally:
            os.close(directory_fd)
    finally:
        os.close(root_fd)


def write_pdf(filename: str, content: bytes) -> None:
    with target_directory() as directory_fd:
        try:
            fd = os.open(
                filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o660, dir_fd=directory_fd,
            )
        except FileExistsError:
            raise UploadError("NAS 中已有同名文件，未覆盖；请核对文件或改名后上传。") from None
        try:
            with os.fdopen(fd, "wb") as destination:
                destination.write(content)
                destination.flush()
                os.fsync(destination.fileno())
        except Exception:
            
            try:
                os.unlink(filename, dir_fd=directory_fd)
            except OSError:
                logger.exception("event=fba_tax_upload.cleanup_failed filename=%r", filename)
                raise UploadUncertainError("写入失败且残留文件未清理，请联系管理员核查，不要直接重试。") from None
            raise


def _commit(db) -> None:
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        logger.exception("event=fba_tax_upload.audit_failed")
        raise HTTPException(503, "上传记录暂不可用，请核查上传记录与 NAS 文件后再重试。") from None


def save_upload(db, user, upload: UploadFile) -> FbaTaxUpload:
    filename = upload.filename or ""
    row = FbaTaxUpload(
        user_id=user.id, uploader=(user.full_name or user.username)[:100],
        filename="".join(c if ord(c) >= 32 and ord(c) != 127 else "�" for c in filename)[:255],
        size_bytes=0, status="saving", message="正在校验并保存",
    )
    db.add(row)
    _commit(db)  
    try:
        content = upload.file.read(MAX_FILE_BYTES + 1)
        row.size_bytes = len(content)
        validate_pdf(filename, content)
        write_pdf(filename, content)
        row.status, row.message = "success", "已保存到 " + DESTINATION
    except UploadUncertainError as error:
        row.status, row.message = "saving", str(error)
    except UploadError as error:
        row.status, row.message = "failed", str(error)
    except OSError:
        logger.exception("event=fba_tax_upload.storage_failed user_id=%s filename=%r", user.id, filename)
        row.status, row.message = "failed", "NAS 写入失败，请检查连接、目录写权限和剩余空间后重试。"
    finally:
        upload.file.close()
    row.finished_at = datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    _commit(db)
    try:
        db.refresh(row)
    except SQLAlchemyError:
        db.rollback()
        logger.exception("event=fba_tax_upload.audit_read_failed")
        raise HTTPException(503, "记录读取失败，请核查上传记录与 NAS 文件后再重试。") from None
    return row