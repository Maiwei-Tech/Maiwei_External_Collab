"""把 fs_data.content_images(飞书图)全量回填为图床外链,写入 content_images_bed。
开发命令中的 python 代表当前成员已核实的后端解释器；先选择对应虚拟环境，不沿用他人的本机路径。

设计要点:
- 幂等 + 可断点续跑:默认只处理「还没转好」的行(content_images_bed 为空或仍含飞书 URL),
  中途崩了重跑即从断点继续。
- 并发:每行的图并行上传图床(默认 6 路),把 ~3s/张 的串行压成 ~3 小时全量。
- 熔断:连续失败超过阈值(默认 40)就停,避免图床配额耗尽后空跑 2 万次。
- 不丢图:单张转换失败时保留原飞书 URL,该行标记为未完成,下次重跑会重试。

用法(后台进程):
    python -m listing.services.image_backfill
可选: --all(全部重转) / --workers N / --max-images N
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy import text

from listing.constants import FS_DATA_TABLE
from listing.services import image_cdn


def _candidate_where(only_missing: bool) -> str:
    where = (
        "content_images IS NOT NULL "
        "AND TRIM(content_images) NOT IN ('', '[]', 'null', 'NULL')"
    )
    if only_missing:
        
        where += (
            " AND (content_images_bed IS NULL "
            "OR TRIM(content_images_bed) IN ('', '[]', 'null', 'NULL') "
            "OR content_images_bed LIKE '%open.feishu.cn%' "
            "OR (CASE "
            "WHEN JSON_VALID(content_images) = 1 AND JSON_VALID(content_images_bed) = 1 "
            "THEN JSON_LENGTH(content_images) <> JSON_LENGTH(content_images_bed) "
            "ELSE 0 END))"
        )
    return where


def _convert_one(engine: Any, url: str, sku: Optional[str]) -> Tuple[str, bool]:
    """返回 (最终URL, 是否已是图床外链)。失败保留原 URL。"""
    if image_cdn._is_image_bed_url(url):
        return url, True
    bed = image_cdn.feishu_url_to_image_bed(
        engine, url, sku=sku, image_kind="content_images", prefer_local=True
    )
    if bed and image_cdn._is_image_bed_url(bed):
        return bed, True
    return url, False


def _write_bed(engine: Any, row: Dict[str, Any], bed_urls: List[str]) -> None:
    payload = json.dumps(bed_urls, ensure_ascii=False)
    rid, sku = row.get("record_id"), row.get("sku")
    if rid:
        sql, key = f"UPDATE {FS_DATA_TABLE} SET content_images_bed=:v WHERE record_id=:k", rid
    elif sku:
        sql, key = f"UPDATE {FS_DATA_TABLE} SET content_images_bed=:v WHERE sku=:k", sku
    else:
        sql, key = f"UPDATE {FS_DATA_TABLE} SET content_images_bed=:v WHERE id=:k", row.get("id")
    with engine.begin() as conn:
        conn.execute(text(sql), {"v": payload, "k": key})


def run_content_images_bed_backfill(
    engine: Any,
    *,
    only_missing: bool = True,
    workers: int = 6,
    row_limit: Optional[int] = None,
    max_images: Optional[int] = None,
    max_consecutive_failures: int = 40,
    log: Callable[[str], None] = print,
) -> Dict[str, Any]:
    """全量/增量回填 content_images_bed。返回统计 dict。"""
    image_cdn.ensure_content_images_bed_column(engine)

    where = _candidate_where(only_missing)
    sql = (
        f"SELECT id, sku, record_id, content_images "
        f"FROM {FS_DATA_TABLE} WHERE {where} ORDER BY id"
    )
    if row_limit:
        sql += f" LIMIT {int(row_limit)}"
    with engine.connect() as conn:
        rows = conn.execute(text(sql)).mappings().all()

    total_rows = len(rows)
    stats = {
        "total_rows": total_rows, "rows_done": 0, "rows_full_ok": 0,
        "rows_partial": 0, "imgs_converted": 0, "imgs_failed": 0, "stopped_early": False,
    }
    log(f"[backfill] 待处理行: {total_rows}  only_missing={only_missing}  workers={workers}")
    if not total_rows:
        return stats

    consecutive_failures = 0
    started = time.monotonic()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for idx, r in enumerate(rows, start=1):
            row = dict(r)
            sku = row.get("sku")
            urls = image_cdn.collect_image_urls(row.get("content_images"))
            if not urls:
                stats["rows_done"] += 1
                continue

            results = list(pool.map(lambda u: _convert_one(engine, u, sku), urls))
            bed_urls = [u for (u, _ok) in results]
            failed = sum(1 for (_u, ok) in results if not ok)
            conv = len(bed_urls) - failed  
            stats["imgs_converted"] += conv
            stats["imgs_failed"] += failed

            _write_bed(engine, row, bed_urls)

            stats["rows_done"] += 1
            if failed == 0:
                stats["rows_full_ok"] += 1
                consecutive_failures = 0
            else:
                stats["rows_partial"] += 1
                consecutive_failures += failed

            if idx % 25 == 0 or idx == total_rows:
                elapsed = time.monotonic() - started
                rate = idx / max(1e-6, elapsed)
                eta = (total_rows - idx) / max(1e-6, rate)
                log(
                    f"[backfill] {idx}/{total_rows} 行  转换 {stats['imgs_converted']}  "
                    f"失败 {stats['imgs_failed']}  {rate*60:.0f} 行/min  ETA {eta/60:.0f}min"
                )

            if consecutive_failures >= max_consecutive_failures:
                stats["stopped_early"] = True
                log(
                    f"[backfill] 连续失败 {consecutive_failures} 张,疑似图床配额/限流,提前停止"
                    f"(已处理 {idx}/{total_rows} 行)。修复后重跑即从断点继续。"
                )
                break
            if max_images is not None and (stats["imgs_converted"] + stats["imgs_failed"]) >= max_images:
                stats["stopped_early"] = True
                log(f"[backfill] 达到 max_images={max_images},本轮停止。")
                break

    log(f"[backfill] 完成: {stats}")
    return stats


if __name__ == "__main__":
    import sys

    sys.path.insert(0, r"C:\Users\Administrator\Documents\mwkj\1_Internal_Web\backend")
    from listing.db import get_db_engine

    args = sys.argv[1:]
    only_missing = "--all" not in args
    workers = int(args[args.index("--workers") + 1]) if "--workers" in args else 6
    max_images = int(args[args.index("--max-images") + 1]) if "--max-images" in args else None

    run_content_images_bed_backfill(
        get_db_engine(),
        only_missing=only_missing,
        workers=workers,
        max_images=max_images,
    )
