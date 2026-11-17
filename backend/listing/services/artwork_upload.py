"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import hashlib
import json
import random
import re
import time
import zlib
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import requests
from sqlalchemy import bindparam, text

from config import config
from listing.constants import (
    FS_IMAGE_TABLE,
    LISTING_ARTWORK_TASKS_TABLE,
    LISTING_PRODUCT_EVENTS_TABLE,
    LISTING_PRODUCT_IMAGES_TABLE,
    LISTING_PRODUCT_MASTER_TABLE,
    PRODUCTS_TABLE,
)


IMAGE_BED_HOST_SUFFIXES = ("superbed.cc", "imgdb.cc", "imgdb.cn", "imgdd.cc", "imgos.cn")





_NO_PROXY = {"http": None, "https": None}
_RETRYABLE_EXC = (
    requests.exceptions.SSLError,
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
)


def _request_with_retry(method: str, url: str, *, what: str, attempts: int = 4, **kwargs):
    """requests.request + 直连 + 瞬时错误重试(1.5^n + 抖动,默认 4 次 ≈ 最长 8s)。"""
    kwargs.setdefault("proxies", _NO_PROXY)
    last_exc: Optional[Exception] = None
    for i in range(attempts):
        try:
            return requests.request(method, url, **kwargs)
        except _RETRYABLE_EXC as e:
            last_exc = e
            if i < attempts - 1:
                wait = (1.5 ** i) + random.uniform(0, 0.5)
                print(f"[net-retry] {what} attempt {i + 1}/{attempts}: {e.__class__.__name__}; retry in {wait:.1f}s")
                time.sleep(wait)
    raise last_exc  # type: ignore[misc]


def _safe_filename(name: str) -> str:
    """清理文件名 — 跟 Node safeFileName 一致(去 \\ / : * ? " < > | + 限长 200)。"""
    cleaned = re.sub(r"[\\/:*?\"<>|]", "_", name or "image").strip()
    return cleaned[:200] or "image"


def _artwork_filename_sort_key(item: Dict[str, Any]) -> tuple:
    name = str(item.get("filename") or "")
    stem = Path(name).stem.strip()
    if stem.isdigit():
        return (0, int(stem), name.lower())
    return (1, 0, name.lower())


def _sort_artwork_files(files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(list(files or []), key=_artwork_filename_sort_key)


def _timestamp_prefix() -> str:
    return datetime.utcnow().strftime("%Y%m%d-%H%M%S")


def _md5_hex(buf: bytes) -> str:
    return hashlib.md5(buf).hexdigest()


def _adler32_checksum(buf: bytes) -> str:
    return str(zlib.adler32(buf) & 0xFFFFFFFF)


def _ensure_upload_root() -> Path:
    cfg = (config.get("listing") or {}).get("artwork") or {}
    root = Path(cfg.get("upload_root") or "./artwork_uploads")
    if not root.is_absolute():
        
        from pathlib import Path as _P
        root = _P(__file__).resolve().parent.parent.parent / root
    root.mkdir(parents=True, exist_ok=True)
    return root


def _max_file_bytes() -> int:
    cfg = (config.get("listing") or {}).get("artwork") or {}
    return int(cfg.get("max_file_bytes") or 200 * 1024 * 1024)


def _is_image_bed_url(url: str) -> bool:
    from listing.services.image_cos import is_cos_url
    if is_cos_url(url):
        return True
    try:
        host = urlparse(url or "").hostname or ""
    except Exception:
        return False
    host = host.lower().strip()
    return any(host == suffix or host.endswith(f".{suffix}") for suffix in IMAGE_BED_HOST_SUFFIXES)


def _save_local(root: Path, sku: str, filename: str, buf: bytes) -> str:
    """本地落盘,返回路径。"""
    safe_sku = _safe_filename(sku or "_misc")
    dir_path = root / safe_sku
    dir_path.mkdir(parents=True, exist_ok=True)
    import uuid
    fname = f"{_timestamp_prefix()}_{uuid.uuid4().hex}_{_safe_filename(filename)}"
    fpath = dir_path / fname
    fpath.write_bytes(buf)
    return str(fpath.resolve())




FEISHU_API_BASE = "https://open.feishu.cn/open-apis"
FEISHU_LARGE_THRESHOLD = 20 * 1024 * 1024  

from listing.services.feishu_listing import _get_tenant_access_token

_credited_sets_ensured = False


def ensure_credited_sets_column(engine: Any) -> None:
    """See the collaboration README for environment and data scope."""
    global _credited_sets_ensured
    if _credited_sets_ensured or engine is None:
        return
    with engine.begin() as conn:
        exists = conn.execute(text(
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND COLUMN_NAME = 'credited_sets'"
        ), {"t": LISTING_ARTWORK_TASKS_TABLE}).scalar()
        if not exists:
            conn.execute(text(
                f"ALTER TABLE {LISTING_ARTWORK_TASKS_TABLE} "
                "ADD COLUMN credited_sets DECIMAL(12,3) NOT NULL DEFAULT 0"
            ))
    _credited_sets_ensured = True


def _feishu_app_token() -> str:
    cfg = (config.get("listing") or {}).get("feishu") or {}
    t = cfg.get("app_token")
    if not t:
        raise RuntimeError("listing.feishu.app_token 未配置")
    return t


def _feishu_table_id() -> str:
    cfg = (config.get("listing") or {}).get("feishu") or {}
    t = cfg.get("table_id")
    if not t:
        raise RuntimeError("listing.feishu.table_id 未配置")
    return t


def _upload_small_to_feishu_drive(token: str, filename: str, buf: bytes, mime: str, parent_node: str) -> str:
    """< 20MB:upload_all 一次上传,返回 file_token。"""
    files = {"file": (filename, buf, mime)}
    data = {
        "file_name": filename,
        "parent_type": "bitable_image",
        "parent_node": parent_node,
        "size": str(len(buf)),
        "checksum": _adler32_checksum(buf),
    }
    res = _request_with_retry(
        "POST", f"{FEISHU_API_BASE}/drive/v1/medias/upload_all",
        what="feishu/drive-upload-all",
        headers={"Authorization": f"Bearer {token}"},
        files=files,
        data=data,
        timeout=120,
    )
    body = res.json()
    if body.get("code") != 0:
        raise RuntimeError(f"Feishu upload_all failed: {body}")
    return body["data"]["file_token"]


def _upload_large_to_feishu_drive(token: str, filename: str, buf: bytes, mime: str, parent_node: str) -> str:
    """≥ 20MB:upload_prepare → upload_part × N → upload_finish,返回 file_token。"""
    
    prep_res = _request_with_retry(
        "POST", f"{FEISHU_API_BASE}/drive/v1/medias/upload_prepare",
        what="feishu/drive-upload-prepare",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
        json={
            "file_name": filename,
            "parent_type": "bitable_image",
            "parent_node": parent_node,
            "size": len(buf),
        },
        timeout=30,
    )
    prep_body = prep_res.json()
    if prep_body.get("code") != 0:
        raise RuntimeError(f"Feishu upload_prepare failed: {prep_body}")
    upload_id = prep_body["data"]["upload_id"]
    block_size = int(prep_body["data"]["block_size"])
    block_num = int(prep_body["data"]["block_num"])

    
    for i in range(block_num):
        start = i * block_size
        end = min(start + block_size, len(buf))
        chunk = buf[start:end]
        files = {"file": (f"{filename}.part{i}", chunk, mime)}
        data = {"upload_id": upload_id, "seq": str(i), "size": str(len(chunk))}
        part_res = _request_with_retry(
            "POST", f"{FEISHU_API_BASE}/drive/v1/medias/upload_part",
            what=f"feishu/drive-upload-part-{i}",
            headers={"Authorization": f"Bearer {token}"},
            files=files,
            data=data,
            timeout=120,
        )
        part_body = part_res.json()
        if part_body.get("code") != 0:
            raise RuntimeError(f"Feishu upload_part seq={i} failed: {part_body}")

    
    fin_res = _request_with_retry(
        "POST", f"{FEISHU_API_BASE}/drive/v1/medias/upload_finish",
        what="feishu/drive-upload-finish",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
        json={"upload_id": upload_id, "block_num": block_num},
        timeout=30,
    )
    fin_body = fin_res.json()
    if fin_body.get("code") != 0:
        raise RuntimeError(f"Feishu upload_finish failed: {fin_body}")
    return fin_body["data"]["file_token"]


def _upload_to_feishu_drive(token: str, filename: str, buf: bytes, mime: str) -> str:
    """上传到飞书 drive,返回 file_token(自动选 small/large)。"""
    parent = _feishu_app_token()
    if len(buf) <= FEISHU_LARGE_THRESHOLD:
        return _upload_small_to_feishu_drive(token, filename, buf, mime, parent)
    return _upload_large_to_feishu_drive(token, filename, buf, mime, parent)


def _update_bitable_record(token: str, record_id: str, fields: Dict[str, Any]) -> None:
    """更新飞书 bitable record 的字段。"""
    app = _feishu_app_token()
    tid = _feishu_table_id()
    res = _request_with_retry(
        "PUT", f"{FEISHU_API_BASE}/bitable/v1/apps/{app}/tables/{tid}/records/{record_id}",
        what="feishu/bitable-update",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
        json={"fields": fields},
        timeout=30,
    )
    body = res.json()
    if body.get("code") != 0:
        raise RuntimeError(f"Bitable update failed: {body}")


def _get_bitable_record(token: str, record_id: str) -> Optional[Dict[str, Any]]:
    """读飞书 bitable record(用于取 raw_fields)"""
    app = _feishu_app_token()
    tid = _feishu_table_id()
    try:
        res = _request_with_retry(
            "GET", f"{FEISHU_API_BASE}/bitable/v1/apps/{app}/tables/{tid}/records/{record_id}",
            what="feishu/bitable-get",
            headers={"Authorization": f"Bearer {token}"},
            timeout=30,
        )
        body = res.json()
        if body.get("code") != 0:
            return None
        return (body.get("data") or {}).get("record")
    except Exception:
        return None


def _extract_developer_open_id(raw_fields: Dict[str, Any]) -> Optional[str]:
    """从 raw_fields 「开发人字段」(Person 类型,飞书 user_id list)中提取首个 open_id"""
    if not isinstance(raw_fields, dict):
        return None
    f = raw_fields.get("开发人字段")
    if not f:
        return None
    lst = f if isinstance(f, list) else (f.get("value") if isinstance(f, dict) else None)
    if not isinstance(lst, list):
        return None
    for item in lst:
        if not isinstance(item, dict):
            continue
        v = item.get("open_id") or item.get("id") or item.get("user_id")
        if v:
            return v
    return None


def _upload_image_to_im(token: str, filename: str, buf: bytes, mime: str) -> Optional[str]:
    """上传一张图到飞书 IM,返回 image_key。失败返 None。"""
    try:
        res = _request_with_retry(
            "POST", f"{FEISHU_API_BASE}/im/v1/images",
            what="feishu/im-image",
            headers={"Authorization": f"Bearer {token}"},
            files={"image": (_safe_filename(filename), buf, mime or "image/png")},
            data={"image_type": "message"},
            timeout=60,
        )
        body = res.json()
        if body.get("code") == 0:
            return (body.get("data") or {}).get("image_key")
        print(f"[artwork-im] upload image failed: {body}")
    except Exception as e:
        print(f"[artwork-im] upload image exception: {e}")
    return None


def _send_im_card(
    token: str,
    receive_id: str,
    card: Dict[str, Any],
    *,
    receive_id_type: str = "open_id",
) -> Optional[str]:
    """发飞书交互卡片;返 message_id 或 None。"""
    try:
        res = _request_with_retry(
            "POST", f"{FEISHU_API_BASE}/im/v1/messages",
            what="feishu/im-card",
            params={"receive_id_type": receive_id_type},
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
            json={
                "receive_id": receive_id,
                "msg_type": "interactive",
                "content": json.dumps(card, ensure_ascii=False),
            },
            timeout=30,
        )
        body = res.json()
        if body.get("code") == 0:
            return (body.get("data") or {}).get("message_id")
        print(f"[artwork-im] send card failed: {body}")
    except Exception as e:
        print(f"[artwork-im] send card exception: {e}")
    return None


def _upload_file_to_im(token: str, filename: str, buf: bytes) -> Optional[str]:
    """上传一个文件(zip 等)到飞书 IM,返回 file_key。失败返 None。file_type=stream 收任意二进制。"""
    try:
        res = _request_with_retry(
            "POST", f"{FEISHU_API_BASE}/im/v1/files",
            what="feishu/im-file",
            headers={"Authorization": f"Bearer {token}"},
            files={"file": (_safe_filename(filename), buf, "application/zip")},
            data={"file_type": "stream", "file_name": _safe_filename(filename)},
            timeout=120,
        )
        body = res.json()
        if body.get("code") == 0:
            return (body.get("data") or {}).get("file_key")
        print(f"[artwork-im] upload file failed: {body}")
    except Exception as e:  # noqa: BLE001
        print(f"[artwork-im] upload file exception: {e}")
    return None


def _send_im_file(token: str, receive_id: str, file_key: str, *, receive_id_type: str = "user_id") -> Optional[str]:
    """发飞书文件消息(msg_type=file);返 message_id 或 None。"""
    try:
        res = _request_with_retry(
            "POST", f"{FEISHU_API_BASE}/im/v1/messages",
            what="feishu/im-file-msg",
            params={"receive_id_type": receive_id_type},
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
            json={"receive_id": receive_id, "msg_type": "file", "content": json.dumps({"file_key": file_key})},
            timeout=30,
        )
        body = res.json()
        if body.get("code") == 0:
            return (body.get("data") or {}).get("message_id")
        print(f"[artwork-im] send file failed: {body}")
    except Exception as e:  # noqa: BLE001
        print(f"[artwork-im] send file exception: {e}")
    return None


def _build_artwork_zip(sku: str, product_name: str, files: List[Dict[str, Any]]) -> Optional[tuple]:
    """把本次上传的整套美工图打成 zip(内存 buffer 直接打,免重下)。返回 (zip文件名, zip字节) 或 None。"""
    import io as _io
    import zipfile as _zip
    valid = [(f.get("filename") or "", f.get("buf") or b"") for f in (files or []) if f.get("buf")]
    if not valid:
        return None
    out = _io.BytesIO()
    with _zip.ZipFile(out, "w", _zip.ZIP_DEFLATED) as zf:
        for idx, (fn, data) in enumerate(valid, 1):
            ext = "." + fn.rsplit(".", 1)[-1][:5] if "." in fn else ".jpg"
            zf.writestr(f"{idx:02d}{ext}", data)
    base = f"{sku}__{(product_name or '').strip()}".strip("_") or sku
    return _safe_filename(base) + ".zip", out.getvalue()


def _send_artwork_zip_to_operator(
    receive_id: str, sku: str, product_name: str, files: List[Dict[str, Any]],
    *, receive_id_type: str = "user_id",
) -> bool:
    """See the collaboration README for environment and data scope."""
    try:
        built = _build_artwork_zip(sku, product_name, files)
        if not built:
            return False
        zip_name, zip_bytes = built
        token = _get_tenant_access_token()
        file_key = _upload_file_to_im(token, zip_name, zip_bytes)
        if not file_key:
            return False
        return bool(_send_im_file(token, receive_id, file_key, receive_id_type=receive_id_type))
    except Exception as e:  # noqa: BLE001
        print(f"[artwork-im] send artwork zip failed: {e}")
        return False


def _positive_int_or_none(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if 1 <= n <= 99 else None


def _sets_int_or_none(value: Any) -> Optional[int]:
    """See the collaboration README for environment and data scope."""
    if value is None or value == "":
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if 0 <= n <= 99 else None


def _sets_value_or_none(value: Any) -> Optional[float]:
    """美工提交套数:0-99,步进 0.25。

    0 = 不计套(小修);0.25 可用于简单变体。
    非法值(负数/超界/非 0.25 倍数)返 None,由调用方回落默认。
    """
    if value is None or value == "":
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    if isinstance(value, bool) or not (0 <= n <= 99):
        return None
    if n * 4 != int(n * 4):
        return None
    return n


def _fetch_upload_context(engine: Any, sku: str, *, connection: Any = None) -> Optional[Dict[str, Any]]:
    if engine is None:
        return None
    from listing.services.artwork_groups import _member_revision_completed_sets_sql
    sql = text(f"""
        SELECT
            m.sku,
            t.source_json AS artwork_source_json,
            COALESCE(t.source_record_id, m.fs_record_id, CONCAT('db:', m.sku)) AS record_id,
            m.product_name,
            COALESCE(t.developer, m.developer) AS developer,
            COALESCE(t.designer, m.designer) AS designer,
            COALESCE(t.artwork_required, m.artwork_required) AS artwork_required,
            COALESCE(t.required_sets, m.artwork_required_sets) AS artwork_required_sets,
            CASE WHEN COALESCE(t.task_status, m.artwork_status) = 'revision_pending'
                 THEN {_member_revision_completed_sets_sql()}
                 ELSE COALESCE(t.completed_sets, m.image_completed_sets, 0)
            END AS image_completed_sets,
            COALESCE(t.task_status, m.artwork_status) AS task_status,
            COALESCE(t.image_uploaded_at, m.image_uploaded_at, t.completed_at) AS image_uploaded_at
        FROM {LISTING_PRODUCT_MASTER_TABLE} m
        LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON t.sku = m.sku
        WHERE m.sku = :sku
        LIMIT 1
    """)
    with (nullcontext(connection) if connection is not None else engine.connect()) as conn:
        row = conn.execute(sql, {"sku": sku}).mappings().first()
        if row:
            return dict(row)
        fallback_sql = text(f"""
            SELECT
                t.sku,
                t.source_json AS artwork_source_json,
                COALESCE(t.source_record_id, CONCAT('artwork_task:', t.sku)) AS record_id,
                COALESCE(p.product_name, '') AS product_name,
                COALESCE(t.developer, p.product_developer) AS developer,
                t.designer,
                t.artwork_required,
                t.required_sets AS artwork_required_sets,
                CASE WHEN t.task_status = 'revision_pending'
                     THEN {_member_revision_completed_sets_sql(master_alias=None)}
                     ELSE COALESCE(t.completed_sets, 0)
                END AS image_completed_sets,
                t.task_status, COALESCE(t.image_uploaded_at, t.completed_at) AS image_uploaded_at
            FROM {LISTING_ARTWORK_TASKS_TABLE} t
            LEFT JOIN {PRODUCTS_TABLE} p ON p.sku = t.sku COLLATE utf8mb4_0900_ai_ci
            WHERE t.sku = :sku
            LIMIT 1
        """)
        row = conn.execute(fallback_sql, {"sku": sku}).mappings().first()
    return dict(row) if row else None


def _retry_baseline(engine: Any, sku: str, group_id: Optional[int], *, connection: Any = None) -> str:
    """Freeze task/assignment and latest delivery, so deferred uploads cannot replace newer work."""
    with (nullcontext(connection) if connection is not None else engine.connect()) as conn:
        group = None
        members = []
        if group_id is not None:
            group = conn.execute(text(
                "SELECT * FROM listing_artwork_groups WHERE id=:id"
            ), {"id": group_id}).mappings().first()
            if group is not None:
                group = dict(group)
            members = [dict(row) for row in conn.execute(text(
                "SELECT sku, sort_order FROM listing_artwork_group_members "
                "WHERE group_id=:id ORDER BY sort_order, sku"
            ), {"id": group_id}).mappings()]
        affected_skus = sorted({sku, *(str(row["sku"]) for row in members)})

        def rows(statement):
            return [dict(row) for row in conn.execute(
                text(statement).bindparams(bindparam("skus", expanding=True)),
                {"skus": affected_skus},
            ).mappings()]

        
        
        contexts = [{"sku": affected_sku,
                     "context": _fetch_upload_context(engine, affected_sku, connection=conn)}
                    for affected_sku in affected_skus]
        images = rows(
            f"SELECT id, sku, image_url, sort_order FROM {LISTING_PRODUCT_IMAGES_TABLE} "
            "WHERE sku IN :skus AND image_type='artwork' ORDER BY sku, sort_order, id"
        )
        last_uploads = rows(
            f"SELECT sku, MAX(id) AS last_upload FROM {LISTING_PRODUCT_EVENTS_TABLE} "
            "WHERE sku IN :skus AND event_type='ARTWORK_UPLOAD' GROUP BY sku ORDER BY sku"
        )
        snapshot = json.dumps({"contexts": contexts, "last_uploads": last_uploads, "group": group,
                               "members": members, "images": images},
                              ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(snapshot.encode("utf-8")).hexdigest()


def _retry_completed(engine: Any, batch_id: str) -> bool:
    with engine.connect() as conn:
        return conn.execute(text(
            f"SELECT id FROM {LISTING_PRODUCT_EVENTS_TABLE} WHERE source_key=:key"
        ), {"key": "artwork_cache:" + batch_id}).scalar() is not None


class CachedUploadConflict(ValueError):
    pass


def _record_artist_submitted_sets(
    engine: Any,
    sku: str,
    submitted_sets: Optional[float],
    *,
    mark_uploaded: bool = False,
    connection: Any = None,
) -> None:
    """把美工提交套数写回统一任务表/主表。

    mark_uploaded 只在实际图片上传成功后置 true,避免未上传成功也被统计为已出图。
    """
    if engine is None or submitted_sets is None:
        return
    with (nullcontext(connection) if connection is not None else engine.begin()) as conn:
        if mark_uploaded:
            
            
            
            
            conn.execute(
                text(
                    f"""
                    UPDATE {LISTING_PRODUCT_MASTER_TABLE}
                    SET image_completed_sets = :sets,
                        image_uploaded_at = COALESCE(image_uploaded_at, NOW()),
                        artwork_status = CASE WHEN artwork_status = 'revision_pending'
                            AND COALESCE(artwork_required_sets, 0) > :sets
                            THEN 'revision_pending' ELSE 'done' END,
                        updated_at = NOW()
                    WHERE sku = :sku
                    """
                ),
                {"sets": submitted_sets, "sku": sku},
            )
            conn.execute(
                text(
                    f"""
                    UPDATE {LISTING_ARTWORK_TASKS_TABLE}
                    SET completed_sets = :sets,
                        revised_at = CASE WHEN image_uploaded_at IS NOT NULL THEN NOW() ELSE revised_at END,
                        image_uploaded_at = COALESCE(image_uploaded_at, NOW()),
                        completed_at = COALESCE(completed_at, NOW()),
                        task_status = CASE WHEN task_status = 'revision_pending'
                            AND COALESCE(required_sets, 0) > :sets
                            THEN 'revision_pending' ELSE 'done' END,
                        updated_at = NOW()
                    WHERE sku = :sku
                    """
                ),
                {"sets": submitted_sets, "sku": sku},
            )
        else:
            conn.execute(
                text(
                    f"UPDATE {LISTING_PRODUCT_MASTER_TABLE} "
                    f"SET image_completed_sets = :sets, updated_at = NOW() WHERE sku = :sku"
                ),
                {"sets": submitted_sets, "sku": sku},
            )
            conn.execute(
                text(
                    f"UPDATE {LISTING_ARTWORK_TASKS_TABLE} "
                    f"SET completed_sets = :sets, updated_at = NOW() WHERE sku = :sku"
                ),
                {"sets": submitted_sets, "sku": sku},
            )
    try:
        from listing.services.artwork_dashboard import clear_artwork_caches
        clear_artwork_caches()
    except ImportError:
        pass


def _build_artwork_card(
    *, sku: str, product_name: str, designer: str,
    image_count: int, thumb_image_keys: List[str], bitable_url: str
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    elements: List[Dict[str, Any]] = [
        {
            "tag": "div",
            "fields": [
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**SKU**\n{sku}"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**美工**\n{designer or '未填'}"}},
                {"is_short": False, "text": {"tag": "lark_md", "content": f"**品名**\n{product_name or '-'}"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**张数**\n{image_count} 张"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**上传时间**\n{time.strftime('%Y-%m-%d %H:%M:%S')}"}},
            ],
        }
    ]
    if thumb_image_keys:
        elements.append({"tag": "hr"})
        for k in thumb_image_keys:
            elements.append({
                "tag": "img", "img_key": k,
                "alt": {"tag": "plain_text", "content": "preview"},
                "mode": "fit_horizontal", "preview": True,
            })
    elements.append({"tag": "hr"})
    elements.append({
        "tag": "action",
        "actions": [{
            "tag": "button",
            "text": {"tag": "plain_text", "content": "🔗 在飞书表里查看"},
            "url": bitable_url, "type": "primary",
        }],
    })
    if image_count > len(thumb_image_keys):
        elements.append({
            "tag": "note",
            "elements": [{"tag": "plain_text", "content": f"共 {image_count} 张图,详见飞书表「图片内容」字段"}],
        })
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": f"🎨 美工新图已上传 - {sku}"},
            "template": "blue",
        },
        "elements": elements,
    }


def _build_bitable_record_url(record_id: str) -> str:
    """https://<workspace>.feishu.cn/base/<app_token>?table=<tid>&view=<vid>&record=<rid>"""
    app = _feishu_app_token()
    cfg = (config.get("listing") or {}).get("feishu") or {}
    workspace = cfg.get("workspace") or "ocn8fa9lymm6"
    tid = _feishu_table_id()
    vid = cfg.get("view_id") or ""
    base = f"https://{workspace}.feishu.cn/base/{app}"
    qs = f"table={tid}"
    if vid:
        qs += f"&view={vid}"
    qs += f"&record={record_id}"
    return f"{base}?{qs}"


def _fetch_record_id_for_sku(engine, sku: str) -> Optional[str]:
    """从统一表查 sku 对应的历史 record_id(仅兼容旧飞书写入路径)。"""
    sql = f"""
        SELECT COALESCE(t.source_record_id, m.fs_record_id) AS record_id
        FROM {LISTING_PRODUCT_MASTER_TABLE} m
        LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON t.sku = m.sku
        WHERE m.sku = :sku
          AND COALESCE(t.source_record_id, m.fs_record_id) IS NOT NULL
        LIMIT 1
    """
    with engine.connect() as conn:
        row = conn.execute(text(sql), {"sku": sku}).first()
    return row[0] if row else None


def _upload_to_superbed(
    filename: str, buf: bytes, mime_type: str, *, timeout: Optional[float | tuple[float, float]] = None, attempts: int = 4
) -> Optional[str]:
    """Legacy signature; COS publishes once, with the caller's request timeout."""
    from listing.services import image_cos
    try:
        return image_cos.upload_bytes(buf, timeout=timeout)
    except image_cos.CosImageError as exc:
        code = re.match(r"[A-Z_]+", str(exc))
        print(f"[product-images] COS upload unavailable: {code[0] if code else type(exc).__name__}")
        return None


def upload_image_to_bed(filename: str, mime_type: str, buf: bytes) -> Optional[str]:
    """先保留本地原图，再传图床，返回公网 URL(不落业务库、不绑 SKU)。

    给工作台图片区「本地上传」用:亚马逊只吃公网图,本地文件先换成图床 URL 再填进槽位,
    真正的保存仍在提交时进行。上传失败或返回的不是图床域名则返回 None。"""
    if not buf:
        return None
    from local_image_store import save_public_image, remember_source
    try:
        local = save_public_image(buf, max_bytes=_max_file_bytes())
    except (OSError, ValueError):
        return None
    url = _upload_to_superbed(filename or "image.jpg", buf, mime_type or "application/octet-stream")
    if url and _is_image_bed_url(url):
        remember_source(url, local["path"], md5=_md5_hex(buf))
        return url
    return None


def _upload_batch_to_superbed(
    file_items: List[Dict[str, Any]], *, timeout: Optional[float | tuple[float, float]] = None
) -> Dict[int, str]:
    """Bounded COS uploads; retain input indexes and independent partial receipts."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    if not file_items:
        return {}
    with ThreadPoolExecutor(max_workers=min(2, len(file_items))) as pool:
        pending = {pool.submit(_upload_to_superbed,
            str(item.get("filename") or "image"), item.get("buf") or b"",
            str(item.get("mime_type") or "application/octet-stream"), timeout=timeout): index
            for index, item in enumerate(file_items)}
        result = {}
        for future in as_completed(pending):
            url = future.result()
            if url and _is_image_bed_url(url):
                result[pending[future]] = url
    return result


def replace_main_image(
    engine: Any, sku: str, filename: str, mime_type: str, buf: bytes,
    *, uploaded_by: Optional[str] = None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    sku_norm = str(sku or "").strip()
    if not sku_norm:
        return {"ok": False, "error": "sku 为空"}
    if not buf:
        return {"ok": False, "error": "空文件"}
    from local_image_store import save_public_image, remember_source
    try:
        local = save_public_image(buf, max_bytes=_max_file_bytes())
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    url = _upload_to_superbed(filename or "main.jpg", buf, mime_type or "application/octet-stream")
    if not url or not _is_image_bed_url(url):
        return {"ok": False, "error": "图床上传失败(请重试或换图)"}
    remember_source(url, local["path"], md5=_md5_hex(buf))
    from listing.services.image_cos import is_cos_url
    provider = "cos" if is_cos_url(url) else ("imgdd" if "imgdd.cc" in url.lower() else "superbed")
    url_hash = hashlib.md5(url.encode("utf-8")).hexdigest()
    params = {
        "sku": sku_norm, "hash": url_hash, "url": url, "source": str(local["path"]), "provider": provider,
        "md5": _md5_hex(buf), "file_name": (filename or "main.jpg")[:200],
        "file_size": len(buf), "content_type": mime_type, "uploaded_by": uploaded_by,
    }
    with engine.begin() as conn:
        
        conn.execute(
            text(f"DELETE FROM {LISTING_PRODUCT_IMAGES_TABLE} WHERE sku = :sku AND image_type = 'main'"),
            {"sku": sku_norm},
        )
        conn.execute(
            text(
                f"""
                INSERT INTO {LISTING_PRODUCT_IMAGES_TABLE} (
                    sku, image_type, image_url_hash, image_url, source_url, provider,
                    image_md5, file_name, file_size, content_type, status,
                    sort_order, is_primary, source_table, source_id, uploaded_by, uploaded_at
                )
                VALUES (
                    :sku, 'main', :hash, :url, :source, :provider,
                    :md5, :file_name, :file_size, :content_type, 'success',
                    0, 1, 'product_main_upload', :hash, :uploaded_by, NOW()
                )
                """
            ),
            params,
        )
        
        conn.execute(
            text(f"UPDATE {LISTING_PRODUCT_MASTER_TABLE} SET main_image_url = :url, updated_at = NOW() WHERE sku = :sku"),
            {"url": url, "sku": sku_norm},
        )
        conn.execute(
            text(
                f"""
                INSERT INTO {LISTING_PRODUCT_EVENTS_TABLE} (
                    sku, event_type, source_key, actor, event_title, event_detail, occurred_at
                )
                VALUES (
                    :sku, 'MAIN_IMAGE_REPLACED', CONCAT('main_image:', :sku, ':', UUID()),
                    COALESCE(:actor, 'system'), '运营替换产品主图',
                    JSON_OBJECT('url', :url, 'source', 'product_main_upload'), NOW()
                )
                """
            ),
            {"sku": sku_norm, "url": url, "actor": uploaded_by},
        )
    try:
        from listing.services.artwork_dashboard import clear_artwork_caches
        clear_artwork_caches()
    except Exception:
        pass
    return {"ok": True, "sku": sku_norm, "url": url}


def set_main_image_by_url(
    engine: Any, sku: str, url: str, *, uploaded_by: Optional[str] = None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    sku_norm = str(sku or "").strip()
    url = str(url or "").strip()
    if not sku_norm:
        return {"ok": False, "error": "sku 为空"}
    if not re.match(r"^https?://", url, re.I):
        return {"ok": False, "error": "请填公网图片 URL(http/https)"}
    from listing.services.image_cos import is_cos_url
    provider = "cos" if is_cos_url(url) else ("imgdd" if "imgdd.cc" in url.lower() else ("superbed" if "superbed" in url.lower() else "external"))
    url_hash = hashlib.md5(url.encode("utf-8")).hexdigest()
    with engine.begin() as conn:
        conn.execute(
            text(f"DELETE FROM {LISTING_PRODUCT_IMAGES_TABLE} WHERE sku = :sku AND image_type = 'main'"),
            {"sku": sku_norm},
        )
        conn.execute(
            text(
                f"""
                INSERT INTO {LISTING_PRODUCT_IMAGES_TABLE} (
                    sku, image_type, image_url_hash, image_url, source_url, provider,
                    file_name, content_type, status,
                    sort_order, is_primary, source_table, source_id, uploaded_by, uploaded_at
                )
                VALUES (
                    :sku, 'main', :hash, :url, :url, :provider,
                    'main-by-url', 'image/*', 'success',
                    0, 1, 'product_main_url', :hash, :uploaded_by, NOW()
                )
                """
            ),
            {"sku": sku_norm, "hash": url_hash, "url": url, "provider": provider, "uploaded_by": uploaded_by},
        )
        conn.execute(
            text(f"UPDATE {LISTING_PRODUCT_MASTER_TABLE} SET main_image_url = :url, updated_at = NOW() WHERE sku = :sku"),
            {"url": url, "sku": sku_norm},
        )
        conn.execute(
            text(
                f"""
                INSERT INTO {LISTING_PRODUCT_EVENTS_TABLE} (
                    sku, event_type, source_key, actor, event_title, event_detail, occurred_at
                )
                VALUES (
                    :sku, 'MAIN_IMAGE_REPLACED', CONCAT('main_image:', :sku, ':', UUID()),
                    COALESCE(:actor, 'system'), '运营用URL替换产品主图',
                    JSON_OBJECT('url', :url, 'source', 'product_main_url'), NOW()
                )
                """
            ),
            {"sku": sku_norm, "url": url, "actor": uploaded_by},
        )
    try:
        from listing.services.artwork_dashboard import clear_artwork_caches
        clear_artwork_caches()
    except Exception:
        pass
    return {"ok": True, "sku": sku_norm, "url": url}


def add_note_ref_images(
    engine: Any, sku: str, files: List[Dict[str, Any]],
    *, uploaded_by: Optional[str] = None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    sku_norm = str(sku or "").strip()
    if not sku_norm:
        return {"ok": False, "error": "sku 为空"}
    urls: List[str] = []
    errors: List[str] = []
    from local_image_store import save_public_image, remember_source
    local_files = {}
    for i, f in enumerate(files or []):
        try:
            local_files[i] = save_public_image(f.get("buf") or b"", max_bytes=_max_file_bytes())
        except (OSError, ValueError) as exc:
            errors.append(f"{f.get('filename') or 'image'}: {exc}")
    
    _valid = [(i, f) for i, f in enumerate(files or []) if i in local_files]
    _batch = _upload_batch_to_superbed([f for _, f in _valid])
    _pre = {orig: _batch[pos] for pos, (orig, _f) in enumerate(_valid) if pos in _batch}
    for _idx, f in enumerate(files or []):
        buf = f.get("buf") or b""
        if _idx not in local_files:
            continue
        url = _pre.get(_idx)
        if not url or not _is_image_bed_url(url):
            errors.append(f"{f.get('filename') or 'image'}: 图床上传失败")
            continue
        urls.append(url)
        remember_source(url, local_files[_idx]["path"], md5=_md5_hex(buf))
        from listing.services.image_cos import is_cos_url
        provider = "cos" if is_cos_url(url) else ("imgdd" if "imgdd.cc" in url.lower() else "superbed")
        url_hash = hashlib.md5(url.encode("utf-8")).hexdigest()
        with engine.begin() as conn:
            base = conn.execute(
                text(f"SELECT COALESCE(MAX(sort_order), -1) + 1 FROM {LISTING_PRODUCT_IMAGES_TABLE} "
                     "WHERE sku = :sku AND image_type = 'note_ref'"),
                {"sku": sku_norm},
            ).scalar() or 0
            conn.execute(
                text(
                    f"""
                    INSERT INTO {LISTING_PRODUCT_IMAGES_TABLE} (
                        sku, image_type, image_url_hash, image_url, source_url, provider,
                        image_md5, file_name, file_size, content_type, status,
                        sort_order, is_primary, source_table, source_id, uploaded_by, uploaded_at
                    )
                    VALUES (
                        :sku, 'note_ref', :hash, :url, :source, :provider,
                        :md5, :file_name, :file_size, :content_type, 'success',
                        :sort_order, 0, 'artwork_note_ref', :hash, :uploaded_by, NOW()
                    )
                    ON DUPLICATE KEY UPDATE status = 'success', source_url = VALUES(source_url), uploaded_at = NOW()
                    """
                ),
                {
                    "sku": sku_norm, "hash": url_hash, "url": url,
                    "source": str(local_files[_idx]["path"]), "provider": provider,
                    "md5": _md5_hex(buf), "file_name": (f.get("filename") or "ref.jpg")[:200],
                    "file_size": len(buf), "content_type": f.get("mime_type"),
                    "sort_order": int(base), "uploaded_by": uploaded_by,
                },
            )
    if urls:
        with engine.begin() as conn:
            conn.execute(
                text(
                    f"""
                    INSERT INTO {LISTING_PRODUCT_EVENTS_TABLE} (
                        sku, event_type, source_key, actor, event_title, event_detail, occurred_at
                    )
                    VALUES (
                        :sku, 'ARTWORK_NOTE_IMAGE', CONCAT('note_ref:', :sku, ':', UUID()),
                        COALESCE(:actor, 'system'), '运营上传作图备注参考图',
                        JSON_OBJECT('count', :cnt, 'urls', :urls), NOW()
                    )
                    """
                ),
                {"sku": sku_norm, "actor": uploaded_by,
                 "cnt": len(urls), "urls": json.dumps(urls, ensure_ascii=False)},
            )
        try:
            from listing.services.artwork_dashboard import clear_artwork_caches
            clear_artwork_caches()
        except Exception:
            pass
    return {"ok": bool(urls), "sku": sku_norm, "urls": urls, "errors": errors}


def delete_note_ref_image(
    engine: Any, sku: str, url: str, *, operator: Optional[str] = None,
) -> Dict[str, Any]:
    """删除一张作图备注参考图(只删 note_ref 行,绝不涉及 main/artwork 图)。"""
    sku_norm = str(sku or "").strip()
    url_norm = str(url or "").strip()
    if not sku_norm or not url_norm:
        return {"ok": False, "error": "sku/url 为空"}
    with engine.begin() as conn:
        r = conn.execute(
            text(f"DELETE FROM {LISTING_PRODUCT_IMAGES_TABLE} "
                 "WHERE sku = :sku AND image_type = 'note_ref' AND image_url = :url"),
            {"sku": sku_norm, "url": url_norm},
        )
    if r.rowcount:
        try:
            from listing.services.artwork_dashboard import clear_artwork_caches
            clear_artwork_caches()
        except Exception:
            pass
    return {"ok": True, "deleted": int(r.rowcount or 0)}


def delete_artwork_images(
    engine: Any,
    *,
    urls: List[str],
    sku: Optional[str] = None,
    group_id: Optional[int] = None,
    operator: Optional[str] = None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    url_set = [str(u).strip() for u in (urls or []) if str(u).strip()]
    if not url_set:
        return {"ok": False, "error": "未提供要删除的图片"}
    sku_norm = str(sku or "").strip()
    gid = int(group_id) if group_id else None

    with engine.begin() as conn:
        
        target_skus: List[str] = []
        if gid:
            target_skus = [
                r[0] for r in conn.execute(
                    text("SELECT sku FROM listing_artwork_group_members WHERE group_id=:g"),
                    {"g": gid},
                ).all()
            ]
        if sku_norm and sku_norm not in target_skus:
            target_skus.append(sku_norm)
        if not target_skus:
            return {"ok": False, "error": "找不到目标 SKU / 组"}

        del_params = {"skus": target_skus, "urls": url_set}
        in_clause = (
            "sku IN :skus AND image_type='artwork' AND image_url IN :urls"
        )
        
        snapshot = [
            dict(r) for r in conn.execute(
                text(f"SELECT id, sku, image_url, uploaded_by FROM "
                     f"{LISTING_PRODUCT_IMAGES_TABLE} WHERE {in_clause}")
                .bindparams(bindparam("skus", expanding=True), bindparam("urls", expanding=True)),
                del_params,
            ).mappings().all()
        ]
        
        deleted = conn.execute(
            text(f"DELETE FROM {LISTING_PRODUCT_IMAGES_TABLE} WHERE {in_clause}")
            .bindparams(bindparam("skus", expanding=True), bindparam("urls", expanding=True)),
            del_params,
        ).rowcount
        
        json_removed = 0
        if gid:
            cur = conn.execute(
                text("SELECT image_json FROM listing_artwork_groups WHERE id=:g"), {"g": gid},
            ).scalar()
            if cur:
                try:
                    arr = json.loads(cur) if isinstance(cur, str) else list(cur)
                except Exception:
                    arr = []
                kept = [u for u in arr if str(u).strip() not in url_set]
                json_removed = len(arr) - len(kept)
                if json_removed:
                    conn.execute(
                        text("UPDATE listing_artwork_groups SET image_json=:j, "
                             "updated_by=:op, updated_at=CURRENT_TIMESTAMP WHERE id=:g"),
                        {"j": json.dumps(kept, ensure_ascii=False),
                         "op": (operator or None), "g": gid},
                    )
    try:
        from listing.services.artwork_dashboard import clear_artwork_caches
        clear_artwork_caches()
    except Exception:
        pass
    return {
        "ok": True,
        "deleted": int(deleted or 0),
        "jsonRemoved": int(json_removed),
        "targetSkus": target_skus,
        "snapshot": snapshot,
    }


def _record_superbed_image_mappings(engine: Any, sku: str, items: List[Dict[str, Any]]) -> None:
    rows = []
    for item in items:
        file_token = str(item.get("feishu_file_token") or "").strip()
        superbed_url = str(item.get("superbed_url") or "").strip()
        if not file_token or not superbed_url:
            continue
        rows.append({
            "file_token": file_token,
            "sku": sku,
            "image_kind": "artwork_content",
            "source_url": f"https://open.feishu.cn/open-apis/drive/v1/medias/{file_token}/download",
            "imgbed_url": superbed_url,
            "status": "success",
            "error_msg": None,
            "file_name": item.get("filename"),
            "file_size": item.get("size"),
            "content_type": None,
            "image_md5": item.get("md5"),
        })
    if not rows:
        return
    sql = text(f"""
        INSERT INTO {FS_IMAGE_TABLE}
            (file_token, sku, image_kind, source_url, imgbed_url, status, error_msg,
             file_name, file_size, content_type, image_md5, attempt_count, uploaded_at)
        VALUES
            (:file_token, :sku, :image_kind, :source_url, :imgbed_url, :status, :error_msg,
             :file_name, :file_size, :content_type, :image_md5, 1, NOW())
        ON DUPLICATE KEY UPDATE
            sku = COALESCE(VALUES(sku), sku),
            image_kind = COALESCE(VALUES(image_kind), image_kind),
            source_url = VALUES(source_url),
            imgbed_url = VALUES(imgbed_url),
            status = VALUES(status),
            error_msg = VALUES(error_msg),
            file_name = COALESCE(VALUES(file_name), file_name),
            file_size = COALESCE(VALUES(file_size), file_size),
            content_type = COALESCE(VALUES(content_type), content_type),
            image_md5 = COALESCE(VALUES(image_md5), image_md5),
            attempt_count = attempt_count + 1,
            uploaded_at = NOW()
    """)
    with engine.begin() as conn:
        conn.execute(sql, rows)


def _record_content_images_bed(
    engine: Any,
    sku: str,
    items: List[Dict[str, Any]],
    success_count: int,
    *,
    uploaded_by: Optional[str] = None,
    submitted_sets: Optional[Any] = None,
    connection: Any = None,
) -> bool:
    rows: List[Dict[str, Any]] = []
    for idx, item in enumerate(items):
        if item.get("error") or not item.get("local_path"):
            continue
        url = str(item.get("superbed_url") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        from local_image_store import is_local_product_url
        if not (_is_image_bed_url(url) or is_local_product_url(url)):
            continue
        from listing.services.image_cos import is_cos_url
        provider = "local" if is_local_product_url(url) else ("cos" if is_cos_url(url) else "superbed")
        if "imgdd.cc" in url.lower():
            provider = "imgdd"
        rows.append({
            "sku": sku,
            "image_url_hash": hashlib.md5(url.encode("utf-8")).hexdigest(),
            "image_url": url,
            "source_url": item.get("local_path"),
            "provider": provider,
            "file_token": item.get("feishu_file_token"),
            "image_md5": item.get("md5"),
            "file_name": item.get("filename"),
            "file_size": item.get("size"),
            "content_type": item.get("mime_type"),
            "sort_order": idx + 1,
            "uploaded_by": uploaded_by,
        })
    if not rows or len(rows) != success_count:
        return False

    with (nullcontext(connection) if connection is not None else engine.begin()) as conn:
        conn.execute(
            text(
                f"DELETE FROM {LISTING_PRODUCT_IMAGES_TABLE} "
                f"WHERE sku = :sku AND image_type = 'artwork'"
            ),
            {"sku": sku},
        )
        conn.execute(
            text(
                f"""
                INSERT INTO {LISTING_PRODUCT_IMAGES_TABLE} (
                    sku, image_type, image_url_hash, image_url, source_url, provider,
                    file_token, image_md5, file_name, file_size, content_type, status,
                    sort_order, is_primary, source_table, source_id, uploaded_by, uploaded_at
                )
                VALUES (
                    :sku, 'artwork', :image_url_hash, :image_url, :source_url, :provider,
                    :file_token, :image_md5, :file_name, :file_size, :content_type, 'success',
                    :sort_order, 0, 'artwork_upload', :image_url_hash, :uploaded_by, NOW()
                )
                ON DUPLICATE KEY UPDATE
                    image_url = VALUES(image_url),
                    source_url = VALUES(source_url),
                    provider = VALUES(provider),
                    file_token = VALUES(file_token),
                    image_md5 = VALUES(image_md5),
                    file_name = VALUES(file_name),
                    file_size = VALUES(file_size),
                    content_type = VALUES(content_type),
                    status = 'success',
                    sort_order = VALUES(sort_order),
                    uploaded_by = VALUES(uploaded_by),
                    uploaded_at = NOW(),
                    updated_at = NOW()
                """
            ),
            rows,
        )
        conn.execute(
            text(
                f"""
                INSERT INTO {LISTING_PRODUCT_EVENTS_TABLE} (
                    sku, event_type, source_key, actor, event_title, event_detail, occurred_at
                )
                VALUES (
                    :sku, 'ARTWORK_UPLOAD', CONCAT('artwork_upload:', :sku, ':', UUID()),
                    COALESCE(:actor, 'system'), 'Artwork images uploaded',
                    JSON_OBJECT('image_count', :image_count, 'source', 'artwork_upload',
                                'submitted_sets', :submitted_sets),
                    NOW()
                )
                """
            ),
            
            
            
            
            
            
            
            {"sku": sku, "image_count": len(rows), "actor": uploaded_by,
             "submitted_sets": (None if submitted_sets is None
                                else float(submitted_sets))},
        )
    return True


def _lock_active_upload_group(conn, group_id, sku, expected_skus=None):
    """A transfer started before unlink/edit may not complete the old group."""
    lock = " FOR UPDATE" if conn.dialect.name == "mysql" else ""
    active = conn.execute(text(
        "SELECT id FROM listing_artwork_groups WHERE id=:id AND status='active'" + lock
    ), {"id": group_id}).first()
    members = {str(row[0]) for row in conn.execute(text(
        "SELECT sku FROM listing_artwork_group_members WHERE group_id=:id ORDER BY sku" + lock
    ), {"id": group_id}).all()}
    if active is None or sku not in members or (expected_skus is not None and members != set(expected_skus)):
        raise ValueError("上传期间作图关联已解除或成员已变更，请刷新后重新上传")


def _record_upload_completion(
    engine: Any, *, sku: str, items: List[Dict[str, Any]], success_count: int,
    completed_sets: float, revision_delta: Optional[float], accounting_at: datetime,
    designer: str, operator: str, group_id: Optional[int], revision_note: str,
    check_correction: bool = False, expected_correction_key: Optional[str] = None,
    retry_batch: Optional[Dict[str, Any]] = None,
    expected_workload: Optional[Dict[str, Any]] = None,
    expected_group_skus: Optional[List[str]] = None,
    manager_controlled: bool = False,
    expected_estimate: Optional[Dict[str, Any]] = None,
    expected_baseline: Optional[str] = None,
    review_submission_key: Optional[str] = None,
) -> Optional[bool]:
    """Commit images, physical counts and revision credits in one business transaction."""
    from listing.services import artwork_groups
    from listing.services.artwork_revision_credits import add_credit
    from listing.services.artwork_workload import workload_from_source

    with engine.begin() as conn:
        if group_id is not None:
            _lock_active_upload_group(conn, group_id, sku, expected_group_skus)
        if manager_controlled:
            lock = " FOR UPDATE" if conn.dialect.name == "mysql" else ""
            conn.execute(text("SELECT sku FROM listing_artwork_tasks WHERE sku=:sku" + lock),
                         {"sku": sku}).first()
            current = _fetch_upload_context(engine, sku, connection=conn) or {}
            source = current.get("artwork_source_json") or {}
            source = json.loads(source) if isinstance(source, str) else source
            current_sets = current.get("artwork_required_sets")
            if group_id is not None:
                current_sets = conn.execute(text(
                    "SELECT required_sets FROM listing_artwork_groups WHERE id=:id" + lock),
                    {"id": group_id}).scalar_one()
            expected = expected_estimate or {}
            if (source.get("artwork_estimate") != expected.get("marker")
                    or _sets_value_or_none(current_sets) != expected.get("sets")
                    or (expected_baseline and
                        _retry_baseline(engine, sku, group_id, connection=conn) != expected_baseline)):
                raise ValueError("上传期间预估套数、任务或图片已变化，请刷新后重新上传")
        if retry_batch is not None:
            lock = " FOR UPDATE" if conn.dialect.name == "mysql" else ""
            affected_skus = {sku}
            if group_id is not None:
                conn.execute(text("SELECT id FROM listing_artwork_groups WHERE id=:id" + lock), {"id": group_id}).first()
                affected_skus.update(str(row[0]) for row in conn.execute(text(
                    "SELECT sku FROM listing_artwork_group_members "
                    "WHERE group_id=:id ORDER BY sort_order, sku" + lock
                ), {"id": group_id}).all())
            
            
            
            for table in (LISTING_ARTWORK_TASKS_TABLE, LISTING_PRODUCT_MASTER_TABLE):
                conn.execute(text(
                    f"SELECT sku FROM {table} WHERE sku IN :skus ORDER BY sku" + lock
                ).bindparams(bindparam("skus", expanding=True)), {"skus": sorted(affected_skus)}).all()
            conn.execute(text(
                f"SELECT id FROM {LISTING_PRODUCT_IMAGES_TABLE} "
                "WHERE sku IN :skus AND image_type='artwork' ORDER BY sku, id" + lock
            ).bindparams(bindparam("skus", expanding=True)), {"skus": sorted(affected_skus)}).all()
            event_key = "artwork_cache:" + retry_batch["cache_batch_id"]
            if conn.execute(text(f"SELECT id FROM {LISTING_PRODUCT_EVENTS_TABLE} WHERE source_key=:key"),
                            {"key": event_key}).scalar() is not None:
                return False
            if _retry_baseline(engine, sku, group_id, connection=conn) != retry_batch["metadata"]["baseline"]:
                raise CachedUploadConflict("任务或图片已更新，旧缓存暂停补传，请人工核对")
            
            conn.execute(text(
                f"INSERT INTO {LISTING_PRODUCT_EVENTS_TABLE} "
                "(sku,event_type,source_key,actor,event_title,event_detail,occurred_at) "
                "VALUES (:sku,'ARTWORK_CACHE_COMPLETED',:key,:actor,:title,:detail,:at)"
            ), {"sku": sku, "key": event_key, "actor": operator,
                "title": "美工缓存补传完成", "detail": json.dumps({"cache_batch_id": retry_batch["cache_batch_id"]}),
                "at": accounting_at})
            if retry_batch["metadata"].get("capture_revision_baseline"):
                from listing.services.artwork_revision_baseline import capture_revision_baselines
                capture_revision_baselines(conn, [sku])
        if check_correction:
            
            lock = " FOR UPDATE" if conn.dialect.name == "mysql" else ""
            raw = conn.execute(text("SELECT source_json FROM listing_artwork_tasks WHERE sku=:sku" + lock),
                               {"sku": sku}).scalar_one_or_none()
            data = json.loads(raw) if isinstance(raw, str) else (raw or {})
            if data.get("report_correction_key") != expected_correction_key:
                raise ValueError("上传期间报数已纠正，请刷新后重新上传")
            if workload_from_source(data) != expected_workload:
                raise ValueError("上传期间作图类型已变更，请刷新后重新上传")
        if not _record_content_images_bed(
            engine, sku, items, success_count, uploaded_by=operator,
            submitted_sets=completed_sets, connection=conn,
        ):
            raise ValueError("图片外链未完整保存，未登记本次套数")
        if group_id is None:
            _record_artist_submitted_sets(
                engine, sku, completed_sets, mark_uploaded=True, connection=conn)
        else:
            artwork_groups.update_group_completion(
                engine, group_id, completed_sets=completed_sets,
                images=[item["superbed_url"] for item in items
                        if item.get("superbed_url") and not item.get("error")],
                operator=operator, revision_delta=revision_delta,
                accounting_at=accounting_at, connection=conn,
            )
        if revision_delta is not None and revision_delta > 0:
            add_credit(
                engine, sku=sku, designer=designer, sets=revision_delta,
                credited_at=accounting_at, note=(revision_note or "加套/重传")[:255],
                operator=operator, connection=conn,
            )
            if group_id is None:
                conn.execute(text(
                    f"UPDATE {LISTING_ARTWORK_TASKS_TABLE} "
                    "SET credited_sets = COALESCE(credited_sets, 0) + :inc WHERE sku = :sku"
                ), {"inc": revision_delta, "sku": sku})
        if group_id is None:
            if not manager_controlled:
                _mark_family_done_siblings(
                    engine, sku, count_sets=completed_sets > 0, connection=conn)
            artwork_groups.sync_group_completion_for_skus(
                engine, [sku], operator=operator or "system-sync",
                revision_delta=revision_delta, connection=conn,
            )
        if manager_controlled and review_submission_key:
            
            
            conn.execute(text(
                f"INSERT INTO {LISTING_PRODUCT_EVENTS_TABLE} "
                "(sku,event_type,source_key,actor,event_title,event_detail,occurred_at) "
                "VALUES (:sku,'ARTWORK_DELIVERY_COMMITTED',:key,:actor,:title,:detail,:at)"
            ), {"sku": sku, "key": "artwork_delivery:" + review_submission_key,
                "actor": operator, "title": "图片交付已保存，上传成功即完成",
                "detail": json.dumps({"submissionKey": review_submission_key}), "at": accounting_at})
    try:
        from listing.services.artwork_dashboard import clear_artwork_caches, clear_artwork_quota_cache
        clear_artwork_caches()
        clear_artwork_quota_cache()
    except Exception as exc:
        print(f"[artwork] completion cache invalidation failed: {exc}")


def _record_content_images_from_tokens(engine: Any, sku: str, file_tokens: List[str]) -> bool:
    
    
    return False


def _mark_family_done_siblings(
    engine: Any, sku: str, *, count_sets: bool = True, connection: Any = None,
) -> int:
    """See the collaboration README for environment and data scope."""
    root = re.sub(r"-\d+$", "", (sku or "").strip())
    if not root:
        return 0
    params = {
        "root": root,
        "like": f"{root}-%",
        "rx": f"^{re.escape(root)}-[0-9]+$",
        "up": (sku or "").strip(),
    }
    sets_expr = (
        "GREATEST(COALESCE(completed_sets, 0), COALESCE(required_sets, 1))"
        if count_sets
        
        
        else "COALESCE(completed_sets, 0)"
    )
    from sqlalchemy import text as _text
    with (nullcontext(connection) if connection is not None else engine.begin()) as conn:
        res = conn.execute(_text(f"""
            UPDATE {LISTING_ARTWORK_TASKS_TABLE}
            SET task_status = 'done',
                image_uploaded_at = COALESCE(image_uploaded_at, NOW()),
                completed_at = COALESCE(completed_at, NOW()),
                completed_sets = {sets_expr},
                note = CONCAT(COALESCE(note, ''), ';组合产品随 ', :up, ' 上传整组完成'),
                updated_at = NOW()
            WHERE (sku = :root OR (sku LIKE :like AND sku REGEXP :rx))
              AND sku <> :up
              AND image_uploaded_at IS NULL AND completed_at IS NULL
              AND COALESCE(task_status, '') NOT IN ('done', 'revision_pending', 'not_required', '无需作图')
        """), params)
        marked = res.rowcount or 0
        if marked:
            conn.execute(_text(f"""
                UPDATE {LISTING_PRODUCT_MASTER_TABLE} m
                JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON t.sku = m.sku
                SET m.artwork_status = 'done',
                    m.image_completed_sets = GREATEST(COALESCE(m.image_completed_sets, 0), COALESCE(t.completed_sets, 1)),
                    m.image_uploaded_at = COALESCE(m.image_uploaded_at, t.image_uploaded_at)
                WHERE (m.sku = :root OR (m.sku LIKE :like AND m.sku REGEXP :rx))
                  AND m.sku <> :up
                  AND t.task_status = 'done'
            """), params)
    return marked


def process_upload(
    sku: str,
    files: List[Dict[str, Any]],
    *,
    write_feishu: bool = False,
    engine: Any = None,
    designer: Optional[str] = None,
    image_completed_sets: Any = None,
    detail_base_url: str = "",
    revision: Any = False,
    revision_note: str = "",
    group_id: Optional[int] = None,
    operator: Optional[str] = None,
    operator_user_id: Optional[int] = None,
    retry_batch: Optional[Dict[str, Any]] = None,
    retry_checkpoint: Any = None,
    manager_controlled: bool = False,
    local_delivery: bool = False,
) -> Dict[str, Any]:
    """处理一批美工上传文件。完整流程:

    现役交图与缓存恢复显式传 local_delivery=True：整批原图通过校验并保存至
    持久哈希路径后登记交付；业务提交后仅入队Superbed后台镜像，不等待外部上传。
    False保留旧内部调用兼容路径。审核、计套与事务幂等规则由原交付流程维护。

    1. 本地备份
    2. Superbed CDN 镜像
    3. 飞书 drive 上传(每张图拿 file_token)
    4. 更新飞书表 record「图片内容」字段(attachment 数组) + 「图片上传时间」(ms)

    Args:
        sku: 关联的 SKU(必填)
        files: [{filename, mime_type, buf: bytes}, ...]
        write_feishu: True → 拿 record_id + 上传 drive + 更新 bitable;False → 只做本地 + Superbed(P1.D Step 1 模式)
        engine: 用来查 record_id 的 mwkj DB engine(write_feishu=True 时必传)

    Returns:
        {ok, uploaded, total, feishu_updated, record_id?, items: [...]}
    """
    if not sku or not str(sku).strip():
        return {"ok": False, "error": "sku is required"}
    if not files:
        return {"ok": False, "error": "no files uploaded"}

    sku = sku.strip()
    if retry_batch is not None:
        manager_controlled = bool(retry_batch.get("metadata", {}).get("manager_controlled", False))
    if retry_batch is not None and _retry_completed(engine, retry_batch["cache_batch_id"]):
        if manager_controlled and retry_batch.get("review_submission_key"):
            from listing.services.artwork_delivery_review import recover_delivery
            return recover_delivery(engine, retry_batch["review_submission_key"],
                                    detail_base_url=detail_base_url)
        result = {"ok": True, "already_completed": True, "uploaded": len(files), "items": []}
        if local_delivery:
            from listing.services.artwork_image_mirror import recover_committed_delivery
            result.update(recover_committed_delivery(engine, sku))
        return result
    if retry_batch is not None and retry_batch.get("review_submission_key"):
        
        
        from listing.services.sets_review_send import cancel_prepared_review
        cancel_prepared_review(submission_key=retry_batch["review_submission_key"])
        retry_batch.pop("review_submission_key")
        retry_checkpoint(retry_batch)
    
    
    baseline = None
    if retry_batch is not None:
        baseline = retry_batch.get("metadata", {}).get("baseline")
        if not baseline or _retry_baseline(engine, sku, group_id) != baseline:
            return {"ok": False, "retry_conflict": True, "error": "任务或图片已更新，旧缓存暂停补传，请人工核对"}
    elif engine is not None and (operator_user_id is not None or manager_controlled):
        baseline = _retry_baseline(engine, sku, group_id)
    
    
    operator = (str(operator).strip() if operator else "") or None
    event_actor = operator or (str(designer).strip() if designer else None) or None
    files = list(files) if retry_batch is not None else _sort_artwork_files(files)
    upload_context: Dict[str, Any] = {}
    try:
        upload_context = _fetch_upload_context(engine, sku) or {}
    except Exception as exc:
        print(f"[artwork] fetch upload context failed: {exc}")
    if engine is not None and not upload_context:
        return {"ok": False, "error": f"SKU {sku} 不在统一产品表 listing_product_master 中"}
    group_context = None
    if group_id is not None:
        from listing.services import artwork_groups
        group_context = artwork_groups.get_group(engine, group_id)
        if sku not in group_context["skus"]:
            return {"ok": False, "error": "SKU 不属于本次上传的作图组"}
        upload_context["image_completed_sets"] = group_context["completedSets"]
        upload_context["artwork_required_sets"] = float(group_context["requiredSets"]) if manager_controlled else max(
            float(group_context["requiredSets"]),
            float(group_context["completedSets"]) + float(group_context.get("pendingSets") or 0),
        )
        if group_context.get("isRevisionPending"):
            upload_context["task_status"] = "revision_pending"
    from listing.services.artwork_workload import workload_from_source, public_workload, performance_sets
    workload = workload_from_source(upload_context.get("artwork_source_json"))
    if (retry_batch is not None and "workload_snapshot" in retry_batch.get("metadata", {})
            and retry_batch["metadata"]["workload_snapshot"] != workload):
        return {"ok": False, "retry_conflict": True, "error": "作图类型或倍率已变更，旧缓存暂停补传，请人工核对"}
    designer = (str(designer or upload_context.get("designer") or "").strip() or None)
    required_sets = _sets_value_or_none(upload_context.get("artwork_required_sets"))
    estimate_source = upload_context.get("artwork_source_json") or {}
    if isinstance(estimate_source, str):
        estimate_source = json.loads(estimate_source)
    estimate = estimate_source.get("artwork_estimate") or {}
    estimated_zero = bool(estimate.get("version") and estimate.get("pending") is False)
    if manager_controlled and (required_sets is None or required_sets < 0
                               or (required_sets == 0 and not estimated_zero)):
        return {"ok": False, "error": "请美工主管先填写预估套数，再上传图片"}
    required_sets = required_sets if manager_controlled else required_sets or 1
    is_revision = (str(revision).strip().lower() in {"1", "true", "yes", "y"}
                   or upload_context.get("task_status") == "revision_pending")
    
    prev_completed = float(upload_context.get("image_completed_sets") or 0)
    if manager_controlled:
        
        
        if image_completed_sets is not None:
            return {"ok": False, "error": "套数由美工主管维护，上传图片不接受填报套数"}
        if prev_completed and prev_completed != float(required_sets):
            return {"ok": False, "error": "历史完成套数与主管预估不一致，请美工主管核对后再上传"}
        is_revision = prev_completed > 0
        submitted_sets = 0.0 if is_revision else float(required_sets)
        completed_sets = float(required_sets)
    else:
        submitted_sets = _sets_value_or_none(image_completed_sets)
        if submitted_sets is None:
            submitted_sets = 0.0 if is_revision else float(required_sets)
    if is_revision and not manager_controlled:
        
        
        
        completed_sets = round(prev_completed + submitted_sets, 3)
    elif not manager_controlled:
        completed_sets = submitted_sets
    revision_note = str(revision_note or "").strip()[:500]

    capture_baseline = not manager_controlled and is_revision and engine is not None and (
        submitted_sets > 0 or group_id is not None
        or upload_context.get("task_status") == "revision_pending"
    )
    if local_delivery:
        root = None  
    elif retry_batch is not None:
        from listing.services.artwork_upload_cache import cache_root
        root = cache_root()
    else:
        root = _ensure_upload_root()
    max_bytes = _max_file_bytes()
    items: List[Dict[str, Any]] = []

    
    
    for _fidx, f in enumerate(files):
        name = f.get("filename") or "image"
        buf = f.get("buf") or b""
        size = len(buf)
        item: Dict[str, Any] = {"filename": name, "size": size,
                                "mime_type": f.get("mime_type") or "application/octet-stream"}
        items.append(item)
        if size == 0:
            item["error"] = "empty file"
            continue
        if size > max_bytes:
            item["error"] = f"file size {size} > limit {max_bytes}"
            continue
        item["md5"] = _md5_hex(buf)
        try:
            if local_delivery:
                from io import BytesIO
                from PIL import Image
                from local_image_store import save_public_image, absolute_public_url
                saved = save_public_image(buf, max_bytes=max_bytes)
                with Image.open(BytesIO(buf)) as image:
                    image.load()
                item["local_path"] = str(saved["path"])
                
                
                item["superbed_url"] = absolute_public_url(saved["url"])
                item["mime_type"] = saved["mime"]
            else:
                
                item["local_path"] = (str((root / retry_batch["files"][_fidx]["cache_file"]).resolve())
                                      if retry_batch is not None else _save_local(root, sku, name, buf))
        except Exception as e:
            item["error"] = f"local save failed: {e}"

    if local_delivery and any(item.get("error") for item in items):
        return {"ok": False, "invalid": True, "uploaded": 0, "items": items,
                "error": "本批图片未全部保存或图片无效，尚未交付，请检查后重试"}

    
    record_id: Optional[str] = None
    feishu_token: Optional[str] = None
    record_id_error: Optional[str] = None
    feishu_required = write_feishu
    if write_feishu:
        if engine is None:
            record_id_error = "engine 未传,跳过飞书写入"
            write_feishu = False
        else:
            try:
                record_id = _fetch_record_id_for_sku(engine, sku)
                if not record_id:
                    record_id_error = f"SKU {sku} 在统一产品表没有历史 record_id,跳过飞书写入"
                    write_feishu = False
                else:
                    feishu_token = _get_tenant_access_token()
            except Exception as e:
                record_id_error = f"获取飞书 token 失败: {e}"
                write_feishu = False

    file_tokens: List[str] = []  

    
    _bed_cfg = (config.get("listing") or {}).get("cos") or {}
    try:
        _batch_size = max(1, int(_bed_cfg.get("batch_size") or 10))
    except (TypeError, ValueError):
        _batch_size = 10
    _batch_cap_bytes = 30 * 1024 * 1024
    prefetched_urls: Dict[int, str] = {}
    if retry_batch is not None:
        prefetched_urls = {i: row["superbed_url"] for i, row in enumerate(retry_batch["files"])
                           if _is_image_bed_url(str(row.get("superbed_url") or ""))}
    _pend: List[tuple] = []  
    _pend_bytes = 0
    _single_attempted: set[int] = set()

    def _flush_bed_batch() -> None:
        nonlocal _pend_bytes
        if not _pend:
            return
        
        
        _single_attempted.update(index for index, _file in _pend)
        got = _upload_batch_to_superbed([pf for _, pf in _pend])
        for pos, (orig_idx, _pf) in enumerate(_pend):
            u = got.get(pos)
            if u:
                prefetched_urls[orig_idx] = u
        _pend.clear()
        _pend_bytes = 0

    for _i, _f in enumerate(files):
        if local_delivery or _i in prefetched_urls or items[_i].get("error"):
            continue
        _b = _f.get("buf") or b""
        if _pend and (len(_pend) >= _batch_size or _pend_bytes + len(_b) > _batch_cap_bytes):
            _flush_bed_batch()
        _pend.append((_i, _f))
        _pend_bytes += len(_b)
    _flush_bed_batch()

    for _fidx, f in enumerate(files):
        item = items[_fidx]
        if item.get("error"):
            continue
        name = item["filename"]
        mime = item["mime_type"]
        buf = f.get("buf") or b""

        
        item["superbed_url"] = item.get("superbed_url") if local_delivery else prefetched_urls.get(_fidx)
        if not local_delivery and not item["superbed_url"] and _fidx not in _single_attempted:
            item["superbed_url"] = _upload_to_superbed(name, buf, mime)
        if not local_delivery and not _is_image_bed_url(str(item.get("superbed_url") or "")):
            item["error"] = "图床国际版上传失败或未返回有效 URL"
            item["image_bed_pending"] = True
            continue
        if retry_batch is not None:
            retry_batch["files"][_fidx]["superbed_url"] = item["superbed_url"]
            retry_checkpoint(retry_batch)

        from local_image_store import remember_source
        remember_source(item["superbed_url"], item["local_path"], md5=item["md5"])

        
        if write_feishu and feishu_token:
            try:
                ft = _upload_to_feishu_drive(feishu_token, name, buf, mime)
                item["feishu_file_token"] = ft
                file_tokens.append(ft)
            except Exception as e:
                item["feishu_error"] = str(e)
                print(f"[artwork] feishu upload failed for {name}: {e}")

    if any(item.get("image_bed_pending") for item in items):
        if any(item.get("error") and not item.get("image_bed_pending") for item in items):
            return {"ok": False, "uploaded": 0, "items": items,
                    "retry_conflict": retry_batch is not None,
                    "error": "本批存在无效或未能保存的图片，未提交自动补传，请修正后重新上传"}
        if retry_batch is not None:
            return {"ok": False, "pending_upload": True, "uploaded": 0,
                    "error": "图床暂不可用，缓存已保留，稍后自动补传", "items": items}
        try:
            from listing.services.artwork_upload_cache import save_pending_upload, cache_root
            cached = save_pending_upload(sku=sku, files=files, items=items, metadata={
                "designer": designer, "operator": event_actor, "operator_user_id": operator_user_id,
                "image_completed_sets": None if manager_controlled else submitted_sets,
                "manager_controlled": manager_controlled, "revision": is_revision,
                "revision_note": revision_note, "group_id": group_id, "detail_base_url": detail_base_url,
                "baseline": baseline, "capture_revision_baseline": bool(capture_baseline),
                "workload_snapshot": workload,
            })
            return {"ok": False, "pending_upload": True, "uploaded": 0, "error": None,
                    "items": items, **cached, "cache_location_label": str(cache_root()),
                    "image_completed_sets": prev_completed, "artwork_required_sets": required_sets,
                    "artwork_workload": public_workload(upload_context.get("artwork_source_json")),
                    "performance_completed_sets": performance_sets(prev_completed, workload),
                    "performance_required_sets": performance_sets(required_sets, workload)}
        except Exception as exc:
            print(f"[artwork-cache] save failed: {type(exc).__name__}")
            return {"ok": False, "uploaded": 0, "items": items,
                    "error": "图床上传失败，且备用图片缓存未能完整保存，请保留原文件并稍后重试"}

    if retry_batch is not None and any(item.get("error") for item in items):
        return {"ok": False, "error": "缓存图片处理未完成，未登记套数", "items": items}
    success_count = sum(1 for it in items if it.get("local_path") and "error" not in it)
    if success_count and capture_baseline and retry_batch is None:
        from listing.services.artwork_revision_baseline import capture_revision_baselines
        with engine.begin() as conn:
            capture_revision_baselines(conn, [sku])

    feishu_updated = False
    feishu_update_error: Optional[str] = None
    content_images_updated = False
    content_images_bed_updated = False
    sets_recorded = False
    accounting_error = None
    accounting_at = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)
    submission_key = (f"{retry_batch['cache_batch_id']}:{uuid4().hex[:16]}"
                      if retry_batch is not None else uuid4().hex)
    review_request = None
    recipient = {"name": "", "user_id": "", "portal_user_id": None}
    if engine is not None and success_count > 0 and not manager_controlled:
        try:
            from listing.services.sets_review_send import resolve_supervisor_recipient
            source = upload_context.get("artwork_source_json") or {}
            if isinstance(source, str):
                source = json.loads(source)
            recipient = resolve_supervisor_recipient(
                preferred_uid=(source.get("artwork_estimate") or {}).get("operatorUid"))
        except Exception as exc:
            print(f"[sets-review] supervisor lookup failed: {type(exc).__name__}")
    if engine is not None and success_count > 0 and (submitted_sets > 0 or manager_controlled):
        from listing.services.sets_review_send import prepare_review
        review_workload = workload
        if manager_controlled:
            from listing.services.artwork_workload import make_workload
            review_workload = {**(workload or make_workload(sku, "standard")),
                               "quantityOwner": "artwork_manager", "deliveryReady": False}
            from listing.services.artwork_delivery_notice import snapshot_requesters
            review_workload["deliveryNotice"] = snapshot_requesters(
                engine, sku=sku, source_json=upload_context.get("artwork_source_json"),
                group=group_context, uploaded_at=accounting_at, submission_key=submission_key,
            )
            if is_revision:
                from listing.services.artwork_revised_work import revision_metadata
                review_workload["revision"] = revision_metadata(
                    submission_key=submission_key, uploaded_at=accounting_at, sku=sku,
                    designer=designer or "", designer_uid=(operator_user_id if event_actor == designer else None),
                    group=group_context,
                    first_completed_at=(group_context or {}).get("completedAt") or upload_context.get("image_uploaded_at"),
                    note=revision_note, developer=upload_context.get("developer") or "",
                )
                review_workload["revision"]["imageUrls"] = [
                    item["superbed_url"] for item in items
                    if item.get("superbed_url") and not item.get("error")
                ]
        review_request = dict(
            sku=sku, product_name=str(upload_context.get("product_name") or ""),
            designer=designer or "", claimed_sets=float(completed_sets),
            accounting_sets=float(submitted_sets), accounting_at=accounting_at,
            submission_key=submission_key, required_sets=float(required_sets),
            image_count=success_count, operator_user_id=recipient["user_id"],
            operator_name=recipient["name"], recipient_uid=recipient["portal_user_id"], group_id=group_id,
            workload_snapshot=review_workload,
        )
        try:
            if retry_batch is not None:
                retry_batch["review_submission_key"] = submission_key
                retry_checkpoint(retry_batch)
            prepared = prepare_review(**review_request)
            if not prepared.get("ok"):
                raise RuntimeError(prepared.get("error") or "confirmation not saved")
        except Exception as exc:
            print(f"[sets-review] confirmation preparation failed: {exc}")
            return {"ok": False, "error": "交付记录暂时无法登记，本次未增加完成套数，请稍后重试",
                    "uploaded": success_count, "total": len(items), "items": items,
                    "image_completed_sets": prev_completed}

    
    if write_feishu and feishu_token and record_id and file_tokens and len(file_tokens) == success_count:
        try:
            _update_bitable_record(
                feishu_token, record_id,
                {
                    "图片内容": [{"file_token": ft} for ft in file_tokens],
                    "图片上传时间": int(time.time() * 1000),
                }
            )
            feishu_updated = True
        except Exception as e:
            feishu_update_error = str(e)
            print(f"[artwork] bitable update failed: {e}")
    elif feishu_required and success_count > 0:
        errors = [str(it.get("feishu_error")) for it in items if it.get("feishu_error")]
        if file_tokens and len(file_tokens) != success_count:
            errors.insert(0, f"飞书图片上传不完整: {len(file_tokens)}/{success_count} 张拿到 file_token")
        feishu_update_error = "; ".join(errors[:3]) or record_id_error or "飞书图片上传失败,未拿到 file_token"

    if engine is not None and success_count > 0:
        try:
            _record_superbed_image_mappings(engine, sku, items)
        except Exception as exc:
            print(f"[artwork] record superbed image mappings failed: {exc}")
        if feishu_updated:
            try:
                content_images_updated = _record_content_images_from_tokens(engine, sku, file_tokens)
            except Exception as exc:
                print(f"[artwork] record content_images failed: {exc}")
        try:
            committed = _record_upload_completion(
                engine, sku=sku, items=items, success_count=success_count,
                completed_sets=completed_sets,
                revision_delta=submitted_sets if is_revision else None,
                accounting_at=accounting_at, designer=designer or "",
                operator=event_actor or "", group_id=group_id, revision_note=revision_note,
                check_correction=True,
                expected_correction_key=(json.loads(upload_context["artwork_source_json"])
                    if isinstance(upload_context.get("artwork_source_json"), str)
                    else (upload_context.get("artwork_source_json") or {})).get("report_correction_key"),
                retry_batch=retry_batch,
                expected_workload=workload,
                expected_group_skus=group_context["skus"] if group_context else None,
                manager_controlled=manager_controlled,
                expected_estimate={"sets": float(required_sets), "marker": (
                    json.loads(upload_context["artwork_source_json"])
                    if isinstance(upload_context.get("artwork_source_json"), str)
                    else (upload_context.get("artwork_source_json") or {})).get("artwork_estimate")},
                expected_baseline=baseline if manager_controlled else None,
                review_submission_key=submission_key if manager_controlled else None,
            )
            if committed is False:
                if review_request is not None:
                    from listing.services.sets_review_send import cancel_prepared_review
                    cancel_prepared_review(submission_key=submission_key)
                result = {"ok": True, "already_completed": True, "uploaded": success_count, "items": items}
                if local_delivery:
                    from listing.services.artwork_image_mirror import recover_committed_delivery
                    result.update(recover_committed_delivery(engine, sku))
                return result
            content_images_bed_updated = True
            sets_recorded = True
        except Exception as exc:
            accounting_error = "本次图片与套数登记失败，已回滚新增记录，请稍后重试"
            if isinstance(exc, CachedUploadConflict):
                accounting_error = str(exc)
            print(f"[artwork] completion transaction failed: {exc}")
        
        
        if is_revision and sets_recorded:
            try:
                detail_json = json.dumps({
                    "designer": str(designer or "").strip(),
                    "operator": operator,
                    "note": revision_note,
                    "uploadedImages": success_count,
                    "imageUrls": [item["superbed_url"] for item in items
                                  if item.get("superbed_url") and not item.get("error")],
                    "prevSets": prev_completed,
                    "addedSets": submitted_sets,
                    "newSets": completed_sets,
                    "submissionKey": submission_key if manager_controlled else None,
                }, ensure_ascii=False)
                with engine.begin() as conn:
                    conn.execute(text(f"""
                        INSERT INTO {LISTING_PRODUCT_EVENTS_TABLE}
                          (sku, event_type, source_key, actor, event_title, event_detail, occurred_at)
                        VALUES (:sku, 'ARTWORK_REVISION', :sk, :actor, :title, CAST(:detail AS JSON), NOW())
                    """), {
                        "sku": sku,
                        "sk": f"artwork_revision:{sku}:{int(time.time() * 1000)}",
                        "actor": event_actor,
                        "title": f"修图 {success_count} 张,+{submitted_sets:g} 套(共 {completed_sets:g} 套)",
                        "detail": detail_json,
                    })
            except Exception as exc:
                print(f"[artwork] revision log failed: {exc}")

    
    
    notified_open_id: Optional[str] = None
    im_error: Optional[str] = None
    if sets_recorded:
        try:
            from listing.services.artwork_p0 import snapshot_on_complete
            source = upload_context.get("artwork_source_json") or {}
            if isinstance(source, str):
                source = json.loads(source)
            requester = source.get("artwork_requester") or {}
            snapshot_on_complete(engine, sku=sku, designer_name=designer or "",
                                 operator_name=requester.get("name") or "")
        except Exception as exc:
            print(f"[artwork-p0] snapshot call failed: {type(exc).__name__}")

    mirror_result = {"mirror_pending": False, "mirror_warning": None}
    if local_delivery and sets_recorded:
        from listing.services.artwork_image_mirror import enqueue_delivery
        mirror_result = enqueue_delivery(items)

    
    
    
    
    review_warning = None
    pending_delivery = False
    if review_request is not None and not sets_recorded:
        try:
            from listing.services.sets_review_send import cancel_prepared_review
            cancel_prepared_review(submission_key=submission_key)
        except Exception as exc:
            review_warning = "套数登记失败，待确认挂账撤销失败，请联系负责人核对"
            print(f"[sets-review] prepared confirmation cancellation failed: {exc}")
    if review_request is not None and sets_recorded:
        if manager_controlled:
            try:
                from listing.services.artwork_delivery_review import finalize_delivery
                review_request = finalize_delivery(submission_key, review_request)
            except Exception as exc:
                pending_delivery = True
                accounting_error = "图片已保存，交付记录待系统恢复，请勿重复上传；稍后刷新查看"
                print(f"[sets-review] delivery finalization pending: {type(exc).__name__}")
    if review_request is not None and sets_recorded and not pending_delivery:
        if manager_controlled:
            from listing.services.artwork_delivery_notice import notification_warning
            requester_warning = notification_warning(engine, submission_key=submission_key)
            review_warning = "；".join(filter(None, [review_warning, requester_warning])) or None

    return {
        "ok": success_count > 0 and not pending_delivery and (sets_recorded if engine is not None else True),
        "local_delivery": local_delivery,
        **mirror_result,
        "pending_delivery": pending_delivery,
        "review_submission_key": submission_key if pending_delivery else None,
        "error": accounting_error,
        "retry_conflict": bool(accounting_error and "旧缓存暂停补传" in accounting_error),
        "uploaded": success_count,
        "total": len(items),
        "feishu_updated": feishu_updated,
        "feishu_record_id": record_id,
        "feishu_update_error": feishu_update_error,
        "skipped_feishu_reason": record_id_error,
        "content_images_updated": content_images_updated,
        "content_images_bed_updated": content_images_bed_updated,
        "notified_open_id": notified_open_id,
        "im_error": im_error,
        "notification_warning": review_warning,
        "set_mismatch": completed_sets != required_sets,
        "image_completed_sets": completed_sets if sets_recorded or engine is None else prev_completed,
        "artwork_required_sets": required_sets,
        "artwork_image_sets": required_sets,
        "artwork_workload": public_workload(upload_context.get("artwork_source_json")),
        "performance_completed_sets": performance_sets(
            completed_sets if sets_recorded or engine is None else prev_completed, workload),
        "performance_required_sets": performance_sets(required_sets, workload),
        "items": items,
    }
