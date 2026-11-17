"""Download only attachment URLs issued in a verified Feishu approval response."""
from email.message import Message
from hashlib import sha256
import json
from pathlib import PurePosixPath
import re
from time import monotonic
from urllib.parse import unquote, urlsplit

import requests

from .attachments import MAX_BYTES, MIMES

MAX_TOTAL = 30 * 1024 * 1024


def _references(data):
    form = data.get("form", [])
    if isinstance(form, str):
        form = json.loads(form)
    result = []

    def walk(fields):
        for field in fields if isinstance(fields, list) else []:
            if not isinstance(field, dict):
                continue
            kind, values = field.get("type"), field.get("value") or []
            if kind == "fieldList":
                for row in values if isinstance(values, list) else []:
                    walk(row)
            elif kind in {"image", "attachmentV2"}:
                result.extend(values if isinstance(values, list) else [values])

    walk(form)
    for section in ("timeline", "comment_list"):
        for entry in data.get(section) or []:
            if isinstance(entry, dict):
                result.extend(entry.get("files") or [])
    return result


def _location(reference):
    info = reference if isinstance(reference, dict) else {"url": reference}
    url = info.get("url")
    parsed = urlsplit(url) if isinstance(url, str) else None
    
    if (parsed is None or parsed.scheme != "https" or parsed.username or parsed.password
            or not re.fullmatch(r"lf[0-9]+-approval-sign\.feishucdn\.com", parsed.netloc)
            or not parsed.path.startswith("/lark-approval-attachment/attachment/")):
        raise ValueError("UNSUPPORTED_ATTACHMENT_REFERENCE")
    key = sha256(parsed.path.encode()).hexdigest()
    return url, info.get("name") or info.get("title"), key, parsed.path


def _download(url, name, path):
    with requests.get(url, stream=True, timeout=(5, 15), allow_redirects=False) as response:
        if response.status_code != 200:
            raise ValueError("ATTACHMENT_DOWNLOAD_FAILED")
        content = bytearray()
        for block in response.iter_content(64 * 1024):
            content.extend(block)
            if len(content) > MAX_BYTES:
                raise ValueError("ATTACHMENT_TOO_LARGE")
        if not content:
            raise ValueError("EMPTY_ATTACHMENT")
        if not name:
            disposition = Message()
            disposition["Content-Disposition"] = response.headers.get("Content-Disposition", "")
            name = disposition.get_filename() or unquote(PurePosixPath(path).name)
            if not PurePosixPath(name).suffix:
                extensions = {"image/png": ".png", "image/jpeg": ".jpg", "application/pdf": ".pdf",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx"}
                name += extensions.get(response.headers.get("Content-Type", "").split(";")[0], "")
        if not isinstance(name, str) or any(ord(character) < 32 or ord(character) == 127 for character in name):
            raise ValueError("INVALID_ATTACHMENT_NAME")
        filename = PurePosixPath(name.replace("\\", "/")).name
        if not filename or filename in {".", ".."} or len(filename) > 255:
            raise ValueError("INVALID_ATTACHMENT_NAME")
        
        
        mime = MIMES.get(PurePosixPath(filename).suffix.lower(), "application/octet-stream")
        return {"name": filename, "mime": mime, "data": bytes(content)}


def collect_files(data, existing):
    """Bound one poll; partial success is saved so later polls continue from the next file."""
    saved = {item.get("source_key") for item in existing or []}
    downloaded, seen, total = [], set(), 0
    deadline = monotonic() + 25
    error = None
    try:
        references = _references(data)
    except (ValueError, TypeError):
        return [], "原单附件字段暂无法识别，后台将继续重试"
    for reference in references:
        try:
            url, name, key, path = _location(reference)
            if key in saved or key in seen:
                continue
            seen.add(key)
            if len(downloaded) >= 3 or monotonic() >= deadline:
                return downloaded, "其余附件等待后台继续保存"
            item = _download(url, name, path)
            total += len(item["data"])
            if total > MAX_TOTAL:
                raise ValueError("ATTACHMENT_BATCH_TOO_LARGE")
            downloaded.append({**item, "source_key": key})
        except (ValueError, TypeError, requests.RequestException):
            error = "部分附件尚未保存成功，后台将继续重试"
    return downloaded, error
