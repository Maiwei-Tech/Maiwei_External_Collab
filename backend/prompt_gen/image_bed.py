"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import time
from typing import Any, Optional

from prompt_gen import storage
from prompt_gen.models import (
    PromptGenDrawDevHistory,
    PromptGenHistory,
    PromptGenImageBedMap,
    PromptGenMegaHistory,
)






































_SWEEP_COOLDOWN_SECONDS = 30 * 60
_sweep_cooldown_until = 0.0


def upload_bytes(
    filename: str,
    data: bytes,
    mime: str = "image/png",
    *,
    timeout: Optional[float] = None,
) -> Optional[str]:
    """唯一对外上传入口:把字节传到图床,返回公网直链或 None(失败/未配 token)。

    惰性复用 listing 的兼容上传函数，实际固定走 COS/CDN；失败由现役
    sweep 的退避/冷却处理，不在本请求降级旧图床。
    """
    try:
        from listing.services.artwork_upload import _upload_to_superbed
    except Exception as exc:  
        print(f"[image_bed] 上传器导入失败: {exc}")
        return None
    return _upload_to_superbed(
        filename or "image.png",
        data,
        mime or "image/png",
        timeout=timeout,
    )


def is_bed_url(url: str) -> bool:
    """是否图床域名(委托 listing.services.image_cdn.is_image_bed_url)。"""
    if not url:
        return False
    try:
        from listing.services.image_cdn import is_image_bed_url
    except Exception:
        return False
    return is_image_bed_url(url)


def sweep_drawdev_images_to_bed(
    db,
    *,
    max_uploads: int,
    max_attempts: int = 5,
    max_consecutive_failures: int = 3,
    log=print,
) -> dict:
    """See the collaboration README for environment and data scope."""
    global _sweep_cooldown_until

    scanned = 0
    uploaded = 0
    failed = 0
    skipped_missing = 0
    backlog = 0
    burned_out = 0
    consecutive_failures = 0

    cooldown_active = time.monotonic() < _sweep_cooldown_until
    stopped_early = cooldown_active

    rows = (
        db.query(PromptGenDrawDevHistory)
        .order_by(PromptGenDrawDevHistory.id.desc())
        .all()
    )

    
    
    
    
    
    
    prev_expire_on_commit = db.expire_on_commit
    db.expire_on_commit = False
    try:
        for row in rows:
            try:
                entries = json.loads(row.images_json or "[]")
            except Exception:
                continue
            if not isinstance(entries, list):
                continue

            changed = False
            row_updates: dict[str, dict] = {}  
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                scanned += 1

                path = entry.get("path")
                if not (entry.get("ok") and path and not entry.get("bed_url")):
                    continue
                attempts = int(entry.get("bed_attempts", 0) or 0)
                if attempts >= max_attempts:
                    burned_out += 1
                    continue
                backlog += 1

                
                if stopped_early or uploaded + failed >= max_uploads:
                    continue

                try:
                    abs_path = storage.absolute_path(path)
                except Exception:
                    abs_path = None
                if abs_path is None or not abs_path.exists():
                    
                    skipped_missing += 1
                    continue

                try:
                    data = abs_path.read_bytes()
                except Exception as exc:
                    skipped_missing += 1
                    log(f"[image_bed] 读本地图失败(跳过) path={path}: {exc}")
                    continue

                role = entry.get("role") or ""
                filename = entry.get("filename") or f"{role or 'image'}.png"
                url = upload_bytes(filename, data, "image/png")

                if url and is_bed_url(url):
                    entry["bed_url"] = url
                    changed = True
                    uploaded += 1
                    consecutive_failures = 0
                    row_updates[role] = {"bed_url": url}
                    log(f"[image_bed] #{uploaded} OK row={row.id} role={role} -> {url}")
                else:
                    entry["bed_attempts"] = attempts + 1
                    entry["bed_error"] = "上传失败或未返回有效图床 URL"
                    changed = True
                    failed += 1
                    consecutive_failures += 1
                    row_updates[role] = {
                        "bed_attempts": attempts + 1,
                        "bed_error": "上传失败或未返回有效图床 URL",
                    }
                    log(f"[image_bed] FAIL row={row.id} role={role}(已传 {uploaded} 张,失败 {failed} 张)")
                    if consecutive_failures >= max_consecutive_failures:
                        stopped_early = True
                        _sweep_cooldown_until = time.monotonic() + _SWEEP_COOLDOWN_SECONDS
                        log(
                            f"[image_bed] 连续失败 {consecutive_failures} 次,疑似图床 token 失效/"
                            f"端点变更/网络受阻,本轮停止上传(已传 {uploaded} 张,已失败 {failed} 张),"
                            f"进入 {_SWEEP_COOLDOWN_SECONDS // 60} 分钟冷却期,不再继续消耗 bed_attempts"
                        )

            if changed:
                
                
                
                
                
                
                try:
                    db.refresh(row)
                    try:
                        latest_entries = json.loads(row.images_json or "[]")
                    except Exception:
                        latest_entries = None
                    if not isinstance(latest_entries, list):
                        
                        latest_entries = entries
                    latest_by_role = {
                        e.get("role"): e for e in latest_entries if isinstance(e, dict)
                    }
                    for role_key, fields in row_updates.items():
                        target = latest_by_role.get(role_key)
                        if target is not None:
                            target.update(fields)
                        
                    row.images_json = json.dumps(latest_entries, ensure_ascii=False)
                    db.commit()
                except Exception as exc:
                    db.rollback()
                    log(f"[image_bed] commit 失败 row_id={row.id}: {exc}")
    finally:
        db.expire_on_commit = prev_expire_on_commit

    result = {
        "scanned": scanned,
        "uploaded": uploaded,
        "failed": failed,
        "skipped_missing": skipped_missing,
        "backlog": backlog,
        "burned_out": burned_out,
        "stopped_early": stopped_early,
        "consecutive_failures": consecutive_failures,
        "cooldown_active": cooldown_active,
    }
    log(
        f"[image_bed] sweep done: uploaded={uploaded} failed={failed} "
        f"skipped_missing={skipped_missing} backlog={backlog} burned_out={burned_out} "
        f"stopped_early={stopped_early} cooldown_active={cooldown_active}"
    )
    return result


def _collect_input_image_paths(db) -> set[str]:
    """See the collaboration README for environment and data scope."""
    paths: set[str] = set()

    for (path,) in db.query(PromptGenHistory.image_path).all():
        if path:
            paths.add(path)

    for (path,) in db.query(PromptGenMegaHistory.image_path).all():
        if path:
            paths.add(path)

    for image_path, input_images_json in db.query(
        PromptGenDrawDevHistory.image_path,
        PromptGenDrawDevHistory.input_images_json,
    ).all():
        if image_path:
            paths.add(image_path)
        try:
            entries = json.loads(input_images_json or "[]")
        except Exception:
            entries = []
        if isinstance(entries, list):
            for entry in entries:
                if isinstance(entry, dict):
                    p = entry.get("path")
                    if p:
                        paths.add(p)

    return paths


def sweep_input_images_to_bed(
    db,
    *,
    max_uploads: int,
    max_attempts: int = 5,
    max_consecutive_failures: int = 3,
    log=print,
) -> dict:
    """See the collaboration README for environment and data scope."""
    
    uploaded = 0
    failed = 0
    skipped_missing = 0
    backlog = 0
    burned_out = 0
    consecutive_failures = 0

    cooldown_active = time.monotonic() < _sweep_cooldown_until
    stopped_early = cooldown_active

    paths = _collect_input_image_paths(db)
    scanned = len(paths)

    ledger_by_path = {row.local_path: row for row in db.query(PromptGenImageBedMap).all()}

    
    
    
    prev_expire_on_commit = db.expire_on_commit
    db.expire_on_commit = False
    try:
        for path in sorted(paths):
            ledger = ledger_by_path.get(path)
            if ledger is not None and ledger.bed_url:
                continue
            attempts = int(ledger.attempts or 0) if ledger is not None else 0
            if attempts >= max_attempts:
                burned_out += 1
                continue
            backlog += 1

            
            if stopped_early or uploaded + failed >= max_uploads:
                continue

            try:
                abs_path = storage.absolute_path(path)
            except Exception:
                abs_path = None
            if abs_path is None or not abs_path.exists():
                
                skipped_missing += 1
                continue

            try:
                data = abs_path.read_bytes()
            except Exception as exc:
                skipped_missing += 1
                log(f"[image_bed] 读本地输入图失败(跳过) path={path}: {exc}")
                continue

            filename = path.rsplit("/", 1)[-1] or "image.png"
            mime = storage.content_type_of(path)
            url = upload_bytes(filename, data, mime)

            if ledger is None:
                ledger = PromptGenImageBedMap(local_path=path, attempts=0)
                db.add(ledger)
                ledger_by_path[path] = ledger

            if url and is_bed_url(url):
                ledger.bed_url = url
                ledger.last_error = None
                ledger.size_bytes = len(data)
                uploaded += 1
                consecutive_failures = 0
                log(f"[image_bed] 输入图 #{uploaded} OK path={path} -> {url}")
            else:
                ledger.attempts = attempts + 1
                ledger.last_error = "上传失败或未返回有效图床 URL"
                ledger.size_bytes = len(data)
                failed += 1
                consecutive_failures += 1
                log(f"[image_bed] 输入图 FAIL path={path}(已传 {uploaded} 张,失败 {failed} 张)")
                if consecutive_failures >= max_consecutive_failures:
                    
                    
                    
                    
                    
                    
                    
                    
                    stopped_early = True
                    log(
                        f"[image_bed] 输入图连续失败 {consecutive_failures} 次,本轮停止上传"
                        f"(已传 {uploaded} 张,已失败 {failed} 张);不写共用冷却期,"
                        f"出图 sweep 不受影响"
                    )

            try:
                db.commit()
            except Exception as exc:
                db.rollback()
                log(f"[image_bed] 输入图台账 commit 失败 path={path}: {exc}")
    finally:
        db.expire_on_commit = prev_expire_on_commit

    result = {
        "scanned": scanned,
        "uploaded": uploaded,
        "failed": failed,
        "skipped_missing": skipped_missing,
        "backlog": backlog,
        "burned_out": burned_out,
        "stopped_early": stopped_early,
        "consecutive_failures": consecutive_failures,
        "cooldown_active": cooldown_active,
    }
    log(
        f"[image_bed] 输入图 sweep done: uploaded={uploaded} failed={failed} "
        f"skipped_missing={skipped_missing} backlog={backlog} burned_out={burned_out} "
        f"stopped_early={stopped_early} cooldown_active={cooldown_active}"
    )
    return result


if __name__ == "__main__":
    
    
    
    import argparse

    import database as _db
    from config import config as _cfg
    from db_url import build_main_db_url

    parser = argparse.ArgumentParser(description="回填 AI 出图到图床镜像")
    parser.add_argument("--max", type=int, default=100000, help="最多上传张数(默认 100000)")
    parser.add_argument("--max-attempts", type=int, default=5, help="单条目失败上限(默认 5)")
    args = parser.parse_args()

    _db.init_db(build_main_db_url(_cfg["database"], charset=False))
    session = _db.SessionLocal()

    def _log(msg):
        print(msg, flush=True)  

    print(f"[image_bed] backfill 开始 (max={args.max}),逐张打印进度…", flush=True)
    try:
        stats = sweep_drawdev_images_to_bed(
            session, max_uploads=args.max, max_attempts=args.max_attempts, log=_log
        )
        print(f"[image_bed] backfill done: {stats}", flush=True)
    finally:
        session.close()
