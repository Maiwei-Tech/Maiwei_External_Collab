"""读取报价目录内的调价通知；涨幅只作说明，不作为绝对报价。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from product_lifecycle.services import logistics_config as cfg


def list_notices() -> dict:
    root = Path(cfg.QUOTE_DIR).resolve()
    if not root.is_dir():
        return {"notices": [], "errors": [{"name": "通知目录", "error": "报价目录不可用，请检查 LGI_QUOTE_DIR 挂载"}]}
    notices, errors = [], []
    for path in sorted(root.glob("*.notice.json")):
        try:
            
            resolved = path.resolve()
            if not resolved.is_relative_to(root):
                raise ValueError("通知文件超出报价目录")
            with resolved.open("rb") as stream:
                raw = stream.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError("通知超过 1MB，未截断，请拆分文件")
            data = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(data, dict):
                raise ValueError("通知必须是 JSON 对象")
            for key in ("name", "carrier", "source", "effective_date"):
                if not isinstance(data.get(key), str) or not data[key].strip():
                    raise ValueError(f"通知缺少 {key}")
            if "body" in data and not isinstance(data["body"], str):
                raise ValueError("通知 body 必须是文字")
            rules = data.get("rules")
            if not isinstance(rules, list) or not rules:
                raise ValueError("通知缺少完整调价条款")
            for rule in rules:
                if not isinstance(rule, dict) or any(
                    not isinstance(rule.get(key), str)
                    for key in ("product", "change", "status", "text")
                ):
                    raise ValueError("调价条款必须包含 product/change/status/text 文字")
            notices.append({
                "id": hashlib.sha256(path.name.encode("utf-8")).hexdigest()[:24],
                "version": hashlib.sha256(raw).hexdigest()[:24],
                **{key: data[key] for key in ("name", "carrier", "source", "effective_date", "rules")},
                "body": data.get("body", ""),
            })
        except (OSError, ValueError, UnicodeError) as exc:
            
            reason = str(exc) if isinstance(exc, ValueError) else "文件读取失败，请检查文件和权限"
            errors.append({"name": path.name, "error": reason})
    notices.sort(key=lambda item: (item["effective_date"], item["carrier"]), reverse=True)
    return {"notices": notices, "errors": errors}
