"""从同一请求的归档或同一审批的附件取回当时提交的打包表。"""
from __future__ import annotations

import hashlib
import json
from datetime import timedelta, timezone
from pathlib import Path
import re
from urllib.parse import urlsplit

import requests
from sqlalchemy import text

from fba_invoice import storage
from . import live_feishu
from .errors import AutomationError

MAX_UPLOAD = 10 * 1024 * 1024


def matches(content, detail):
    expected = detail.get("fileSha256")
    return 0 < len(content) <= MAX_UPLOAD and (
        not expected or hashlib.sha256(content).hexdigest() == expected
    )


def _archive(event):
    detail = event["detail"]
    request_id = detail["requestId"]
    relative = detail.get("planFile")
    if not relative:
        
        folder = storage.plan_root() / event["created_at"].date().isoformat() / request_id
        candidates = [p for p in folder.glob("*/*") if re.fullmatch(r"[0-9a-f]{32}", p.parent.name)]
        if len(candidates) != 1:
            return None
        relative = candidates[0].relative_to(storage.plan_root()).as_posix()
        if candidates[0].name != storage.plan_filename(detail["filename"], Path(relative).parent):
            return None
    parts = Path(relative).parts
    if len(parts) != 4 or parts[1] != request_id:
        return None
    try:
        with storage.resolve_plan(relative).open("rb") as stream:
            content = stream.read(MAX_UPLOAD + 1)
    except (storage.InvoiceStorageError, FileNotFoundError):
        return None
    return (content, relative) if matches(content, detail) else None


def _attachment(data, filename, submitted_by):
    files = {}
    for entry in (data.get("timeline") or []) + (data.get("comment_list") or []):
        if submitted_by is not None:
            
            timestamp = str(entry.get("create_time") or "")
            if not timestamp.isdigit() or int(timestamp) > submitted_by:
                continue
        for file in entry.get("files") or []:
            if file.get("title") != filename:
                continue
            url = file.get("url") or ""
            parsed = urlsplit(url)
            if not (parsed.scheme == "https" and
                    re.fullmatch(r"lf[0-9]+-approval-sign\.feishucdn\.com", parsed.netloc) and
                    parsed.path.startswith("/lark-approval-attachment/attachment/")):
                raise AutomationError("ORIGINAL_REQUIRED", "审批中的同名附件无法安全下载，请补选当时的原 Excel。")
            files[parsed.path] = file
    if len(files) > 1:
        raise AutomationError("ORIGINAL_REQUIRED", "审批里有多份同名附件，请补选当时的原 Excel。")
    return next(iter(files.values()), None)


def _download(file, detail):
    if not file:
        return None
    try:
        with requests.get(file["url"], timeout=(5, 15), stream=True, allow_redirects=False) as response:
            if response.status_code in {401, 403, 404, 410}:
                return None  
            if response.status_code != 200:
                raise AutomationError("ATTACHMENT_UNAVAILABLE", "飞书暂时无法提供原附件，请稍后再点重新提交。")
            content = bytearray()
            for block in response.iter_content(64 * 1024):
                content.extend(block)
                if len(content) > MAX_UPLOAD:
                    break
    except requests.RequestException:
        raise AutomationError("ATTACHMENT_UNAVAILABLE", "读取飞书原附件时连接中断，请稍后再点重新提交。") from None
    expected_size = str(file.get("file_size") or "")
    if not matches(content, detail) or (expected_size.isdigit() and int(expected_size) != len(content)):
        raise AutomationError("ORIGINAL_REQUIRED", "审批附件与当时提交的原 Excel 不一致，请补选原文件。")
    return bytes(content)


def recover(engine, event):
    detail = event["detail"]
    archived = _archive(event)
    if archived:
        return archived
    with engine.connect() as conn:
        approval = conn.execute(text(
            "SELECT instance_code, raw_data FROM shipping_process WHERE serial_number=:serial"
        ), {"serial": detail["serialNumber"]}).mappings().first()
    if approval:
        raw = approval["raw_data"] or {}
        raw = json.loads(raw) if isinstance(raw, str) else raw
        filename = detail["filename"]
        submitted_by = None
        if not detail.get("fileSha256"):
            stamp = event["created_at"].replace(tzinfo=timezone(timedelta(hours=8)))
            submitted_by = int(stamp.timestamp() * 1000)
        saved = _attachment(raw.get("data") or {}, filename, submitted_by)
        content = _download(saved, detail)
        if content is None and approval["instance_code"]:
            fresh = _attachment(live_feishu.assert_live(approval["instance_code"]), filename, submitted_by)
            if saved and fresh and urlsplit(saved["url"]).path != urlsplit(fresh["url"]).path:
                raise AutomationError("ORIGINAL_REQUIRED", "审批中的同名附件已更换，请补选当时的原 Excel。")
            content = _download(fresh, detail)
        if content is not None:
            return content, None
    raise AutomationError("ORIGINAL_REQUIRED", "未能找回这次提交的原 Excel，请补选原文件。审批号已保留。")
