"""发票与发货计划原件的落盘 —— 复用 `fba_inbound.datadir` 那套根目录 / 哨兵 / 防穿越。

★ 和箱标一样**不放 `/static`**:那个挂载不需要登录,而发票上印着收货地址、货值和 VAT 号。
  落在 `PORTAL_DATA` 下的独立目录,由带登录 + 归属校验的端点吐出去。
★ 写之前查数据盘哨兵:174 上 `backend/static` 是指向数据盘的软链,盘没挂时写入会**静默落到根盘**,
  等盘挂上就被永久遮蔽。发票丢了还能重做,但运营会以为做过了 —— 不如当场失败。
★ 库里存**相对路径**:数据盘挂载点在开发机和 174 上不一样,存绝对路径换台机器就全指不到。
"""
from __future__ import annotations

import hashlib
import re
import uuid
from datetime import date
from pathlib import Path
from typing import Optional, Tuple

from fba_inbound.datadir import data_root, disk_ready, resolve_under, safe_name

INVOICE_DIR = "fba-invoices"
PLAN_DIR = "fba-plans"
IMAGE_CACHE_DIR = "fba-invoice-images"


class InvoiceStorageError(RuntimeError):
    """盘没挂 / 路径不合法 / 文件不见了。消息直接给运营看。"""


def invoice_root() -> Path:
    return data_root(INVOICE_DIR)


def plan_root() -> Path:
    return data_root(PLAN_DIR)


def image_cache_root() -> Path:
    return data_root(IMAGE_CACHE_DIR)


def _assert_ready(what: str) -> None:
    if disk_ready():
        return
    raise InvoiceStorageError(
        f"数据盘没有挂载,{what}无法安全保存。现在写下去的文件会在数据盘挂上后消失。"
        "请联系运维确认数据盘状态后重试。"
    )


def _stored_plan_name(filename: str) -> str:
    """See the collaboration README for environment and data scope."""
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", Path(filename).stem).strip(" .")
    while len(stem.encode("utf-8")) > 200:
        stem = stem[:-1]
    suffix = Path(filename).suffix.lower() or ".xls"
    return f"{stem or 'plan'}{suffix}"


def plan_filename(filename: str, rel_dir: Path) -> str:
    name = Path(_stored_plan_name(filename))
    
    budget = 255 - len(rel_dir.as_posix()) - 1 - len(name.suffix)
    return name.stem[:budget] + name.suffix


def save_plan(content: bytes, filename: str, *, key: str, today: Optional[date] = None) -> str:
    """把上传的发货计划表原件存下来,返回相对 `plan_root()` 的路径。

    ★ 为什么要留原件:FBA 确认之后库里没有 `FbaPlan`(`fba_shipment_run` 只存店铺 / 箱数那几个汇总值),
      做发票要重新解析;而且发票要用的 N3 渠道原文、B3 发货人这些格子解析器根本没暴露。
    """
    _assert_ready("发货计划表")
    day = (today or date.today()).isoformat()
    
    rel_dir = Path(day) / safe_name(key) / uuid.uuid4().hex
    folder = plan_root() / rel_dir
    folder.mkdir(parents=True, exist_ok=True)
    name = plan_filename(filename, rel_dir)
    (folder / name).write_bytes(content)
    return str(rel_dir / name).replace("\\", "/")


def save_invoice(content: bytes, filename: str, *, invoice_id: int, today: Optional[date] = None) -> Tuple[str, str]:
    """存一份发票,返回 `(相对路径, sha256)`。

    ★ 按内容哈希独占目录，旧执行者不能覆盖后续尝试的文件；库里发布哪份由 attempt 围栏决定。
    ★ 文件名保留中文原样(运营要按它认单),只替换路径分隔符，过长时按数据库/文件系统上限截尾。
    """
    _assert_ready("发票")
    day = (today or date.today()).isoformat()
    digest = hashlib.sha256(content).hexdigest()
    rel_dir = Path(day) / f"inv{invoice_id}" / digest
    folder = invoice_root() / rel_dir
    folder.mkdir(parents=True, exist_ok=True)
    name = filename.replace("/", "-").replace("\\", "-").strip() or f"invoice{invoice_id}.xlsx"
    suffix = Path(name).suffix
    
    budget = 255 - len(rel_dir.as_posix()) - 1 - len(suffix)
    stem = Path(name).stem[:budget]
    while len((stem + suffix).encode("utf-8")) > 255:
        stem = stem[:-1]
    target = folder / (stem + suffix)
    temporary = folder / ("." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_bytes(content)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return (rel_dir / target.name).as_posix(), digest


def resolve_invoice(relative: str) -> Path:
    """把库里的相对路径还原成磁盘路径,挡住 `../` 穿越。"""
    path = resolve_under(invoice_root(), relative)
    if path is None:
        raise InvoiceStorageError("发票文件路径不合法")
    if not path.is_file():
        raise InvoiceStorageError("发票文件不存在,可能已被清理。可以点重试重新生成。")
    return path


def resolve_plan(relative: str) -> Path:
    path = resolve_under(plan_root(), relative)
    if path is None:
        raise InvoiceStorageError("发货计划表路径不合法")
    if not path.is_file():
        raise InvoiceStorageError("找不到当初上传的发货计划表,请重新上传后再生成发票。")
    return path
