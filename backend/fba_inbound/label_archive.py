"""把 Amazon 的箱标 PDF 下回来、验一遍、存到本地磁盘。

移植自 `D:\\amz_hijacker` 的 `app/services/fba_label_archive.py`(只读参考),改成同步。

★ 存在本地磁盘,但**不放在 `/static` 树下**。
  门户的 `/static` 是无鉴权的 StaticFiles 挂载(main.py:507),知道路径就能下载。
  箱标 PDF 上印着货件号、目的仓、发货地址和 FNSKU 条码,放进去等于对全网公开,
  也和「登录用户只能看到自己的记录」直接矛盾。
  所以落在 `PORTAL_DATA` 下的独立目录,再由带登录+归属校验的端点用 FileResponse 吐出去。

★ 写之前检查数据盘哨兵。
  174 上 `backend/static` 是指向 `/srv/portal-data/static` 的软链。数据盘没挂时写入会
  **静默落到根盘**,等盘挂上之后这些文件被永久遮蔽 —— 而箱标是已经花过钱的货件的凭据,
  丢了只能去 Seller Central 重打。所以盘没挂就直接失败,不静默写。

★ 为什么要验页数和纸张。
  Amazon 偶尔会返回和箱数对不上的 PDF。运营是照着这份 PDF 贴箱子的,页数不对就会贴错箱,
  到仓库才发现。宁可在这里失败。
"""
from __future__ import annotations

from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

import requests

from .datadir import data_root, disk_ready, resolve_under, safe_name, sentinel_path


_A4_WIDTH_PT = 595.28
_A4_HEIGHT_PT = 841.89
_A4_TOLERANCE_PT = 8

_DOWNLOAD_TIMEOUT = 60

_MAX_LABEL_BYTES = 50 * 1024 * 1024


class FbaLabelError(RuntimeError):
    """Amazon 给的标签文件不安全或版式不对。消息直接给运营看。"""


def label_root() -> Path:
    """箱标落盘的根目录:`<数据盘>/fba-labels`。根目录推导在 `datadir.data_root`(发票、发货计划原件同款)。"""
    return data_root("fba-labels")


def _sentinel_path() -> Optional[Path]:
    """数据盘挂载哨兵。逻辑在 `datadir.sentinel_path`,与 main.py 的 `_hz_sentinel_path()` 保持一致。"""
    return sentinel_path()


def _assert_disk_ready() -> None:
    if disk_ready():
        
        return
    raise FbaLabelError(
        "数据盘没有挂载,箱标无法安全保存。现在写下去的文件会在数据盘挂上后消失。"
        "请联系运维确认数据盘状态后重试(货件已经创建成功,"
        "箱标可以稍后重新下载,也可以到 Seller Central 直接打印)。"
    )


def _safe(value: str) -> str:
    return safe_name(value)


def verify_a4_one_label_per_page(content: bytes, expected_pages: int) -> None:
    """页数必须等于箱数,且每页是 A4。

    ★ 页数对不上就是贴错箱,到仓库才发现。这里失败比那便宜得多。
    """
    import pdfplumber  

    try:
        with pdfplumber.open(BytesIO(content)) as document:
            if len(document.pages) != expected_pages:
                raise FbaLabelError(
                    f"标签PDF共{len(document.pages)}页，但货件有{expected_pages}箱"
                )
            for number, page in enumerate(document.pages, start=1):
                width, height = sorted((float(page.width), float(page.height)))
                if (
                    abs(width - _A4_WIDTH_PT) > _A4_TOLERANCE_PT
                    or abs(height - _A4_HEIGHT_PT) > _A4_TOLERANCE_PT
                ):
                    raise FbaLabelError(f"标签PDF第{number}页不是A4纸张")
    except FbaLabelError:
        raise
    except Exception:
        raise FbaLabelError("Amazon返回的标签文件不是有效PDF") from None


def save_labels(
    label_downloads: Sequence[Tuple[str, str, str, int]],
    *,
    run_id: int,
    verify: Optional[Callable[[bytes, int], None]] = None,
    today: Optional[Callable[[], date]] = None,
) -> List[str]:
    """下载并归档箱标,返回相对 `label_root()` 的路径列表(存进 `label_files`)。

    Args:
        label_downloads: `(confirmation_id, warehouse, download_url, box_count)` 四元组。

    ★ 存相对路径而不是绝对路径:数据盘的挂载点在开发机和 174 上不一样,
      存绝对路径换台机器就全指不到了。
    """
    check = verify or verify_a4_one_label_per_page
    day = (today or date.today)()
    _assert_disk_ready()

    root = label_root()
    saved: List[str] = []
    for confirmation_id, warehouse, url, box_count in label_downloads:
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise FbaLabelError("Amazon标签下载地址必须是有效的HTTPS地址")
        try:
            response = requests.get(url, timeout=_DOWNLOAD_TIMEOUT)
            response.raise_for_status()
        except requests.RequestException:
            raise FbaLabelError("下载Amazon箱子标签失败") from None
        content = response.content
        if len(content) > _MAX_LABEL_BYTES:
            raise FbaLabelError("Amazon返回的标签文件异常大,已拒绝保存")
        check(content, box_count)

        
        
        rel_dir = Path(day.isoformat()) / f"run{run_id}"
        folder = root / rel_dir
        folder.mkdir(parents=True, exist_ok=True)
        filename = f"{_safe(confirmation_id)}_{_safe(warehouse)}_A4每页1个标签.pdf"
        (folder / filename).write_bytes(content)
        saved.append(str(rel_dir / filename).replace("\\", "/"))
    return saved


def resolve_label_path(relative: str) -> Path:
    """把 `label_files` 里的相对路径还原成磁盘路径,并挡住路径穿越。

    ★ 这个值最终来自库里的一行,而端点会拿用户传的下标去取它。
      不做这道校验,一个被篡改的 `../../` 就能读到磁盘上任意文件。
    """
    candidate = resolve_under(label_root(), relative)
    if candidate is None:
        raise FbaLabelError("箱标文件路径不合法")
    if not candidate.is_file():
        raise FbaLabelError("箱标文件不存在,可能已被清理。请到 Seller Central 重新打印。")
    return candidate
