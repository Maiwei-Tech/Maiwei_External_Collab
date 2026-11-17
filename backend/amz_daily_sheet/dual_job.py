"""Run the two-workbook template through the normal daily sheet batch."""
from contextlib import nullcontext
import os
import shutil
import uuid

from .dual_database import fetch_database_data
from .dual_writer import PRODUCT_PATTERN, SALES_PATTERN, write_inventory, write_sales


def run_dual(db, conn, shop, *, engine, stat_date, began, run_id, write_back,
             folder_map, staging, local_dir, reservations, timings, record):
    from . import job as J

    name = shop.shop_name
    folder, _ = J.resolve_folder(shop.folder_override, shop.operator_name, folder_map)
    if not folder:
        return record(J.STATUS_FAILED, stage=J.STAGE_LOCATE, message="双表目录未配置")
    try:
        with J.measure(timings, "locate"):
            sources = [J.find_sheet_file(folder, name, pattern) for pattern in (PRODUCT_PATTERN, SALES_PATTERN)]
            outputs = [staging / f"{stat_date:%Y%m%d}_{source.name}" for source in sources]
            for source, output in zip(sources, outputs):
                if reservations is not None and (conflict := reservations.claim(source, output, name)):
                    raise ValueError(f"与 {conflict} 配置了同一原表或产出文件")
                if write_back and J._file_is_open(source):
                    return record(J.STATUS_SKIPPED, source=source, message=f"{source.name} 正在使用，已跳过双表")
            stamps = [source.stat() for source in sources]
    except (OSError, J.NasError, ValueError) as exc:
        return record(J.STATUS_FAILED, stage=J.STAGE_LOCATE, message=str(exc))

    try:
        with J.measure(timings, "collect"):
            with engine.connect() if engine is not None else nullcontext(conn) as business:
                data = fetch_database_data(business, name, stat_date)
        J.upsert_snapshot(db, stat_date=stat_date, shop_name=name, collected_at=began,
                          collected=dict(sales=data.sales, fba=data.inventory, grades={}, grade_snapshot_date=None))
    except Exception as exc:
        J.logger.warning("event=amz_daily_sheet.dual.collect_failed shop=%s error_type=%s",
                         name, type(exc).__name__)
        if isinstance(exc, ValueError):
            message = str(exc)
        else:
            message = f"数据库取数失败（{type(exc).__name__}）"
        J.upsert_snapshot(db, stat_date=stat_date, shop_name=name, collected_at=began, error=message)
        return record(J.STATUS_FAILED, stage=J.STAGE_COLLECT, message=message)

    counts = {"data_source": "database",
              "dual_workbooks": [{"source": str(s), "output": str(o), "wrote_back": False}
                                 for s, o in zip(sources, outputs)]}
    ready = []
    published = False
    try:
        with J.measure(timings, "source_copy"):
            copies = [J._copy_source(source, local_dir) for source in sources]
        result_dir = local_dir / "result"
        result_dir.mkdir()
        results = [result_dir / source.name for source in sources]
        with J.measure(timings, "rewrite"):
            counts.update(write_inventory(copies[0], results[0], data))
            counts.update(write_sales(copies[1], results[1], stat_date, data))
        with J.measure(timings, "publish"):
            for local, output in zip(results, outputs):
                J._publish_output(local, output)
        published = True
        if write_back:
            for index, (source, local, result) in enumerate(zip(sources, copies, results)):
                
                changed = (counts["changed_inventory_cells"] if index == 0 else counts["changed_sales_workbook"])
                if changed:
                    nonce = uuid.uuid4().hex
                    staged = source.with_name(f".portal-write-{run_id[:8]}-{nonce}.part")
                    ready.append((index, staged))
                    backup = staging / f"backup_{stat_date:%Y%m%d}_{began:%H%M%S}_{nonce[:8]}_{source.name}"
                    with J.measure(timings, "backup"):
                        shutil.copyfile(local, backup)
                    with J.measure(timings, "writeback"):
                        shutil.copyfile(result, staged)
            for source, original in zip(sources, stamps):
                _check_source(J, source, original)
            for index, staged in ready:
                source = sources[index]
                _check_source(J, source, stamps[index])
                J._assert_batch_lock()
                with J.measure(timings, "writeback"):
                    os.replace(staged, source)
                counts["dual_workbooks"][index]["wrote_back"] = True
    except J.BatchLockLost:
        raise
    except Exception as exc:
        written = [sources[i].name for i, _ in ready if counts["dual_workbooks"][i]["wrote_back"]]
        progress = f"已回写 {written[0]}，另一份待重跑" if written else "运营原表未回写"
        return record(J.STATUS_FAILED, stage=J.STAGE_WRITE, source=sources[1],
                      out=outputs[1] if published else None, message=f"{progress}。{exc}", counts=counts)
    finally:
        for _, staged in ready:
            try:
                staged.unlink(missing_ok=True)
            except OSError:
                J.logger.warning("event=amz_daily_sheet.dual.stage_cleanup_failed file=%s", staged)
    message = f"两份表已{'核对并回写' if write_back else '产出'}：产品明细表、每日销量统计汇报"
    if counts["ambiguous_fba"]:
        message += f"。{counts['ambiguous_fba']} 行库存来源有冲突或缺失，已保留原值"
    if counts["unmatched_sales_asins"]:
        message += f"。{counts['unmatched_sales_asins']} 个有销量的 ASIN 仅写入销量明细和分站明细"
    return record(J.STATUS_OK, source=sources[1], out=outputs[1], counts=counts, wrote=write_back, message=message)


def _check_source(job, source, stamp):
    current = source.stat()
    if (current.st_mtime_ns, current.st_size, current.st_ino) != (stamp.st_mtime_ns, stamp.st_size, stamp.st_ino):
        raise ValueError(f"{source.name} 在运行期间已被更改")
    if job._file_is_open(source):
        raise ValueError(f"{source.name} 正在使用")
