"""门户管理员维护资料绑定；运维仅管理总开关和雅典娜凭据。"""
from __future__ import annotations

import os
from urllib.parse import urlsplit

from sqlalchemy import insert, inspect, select, update
from sqlalchemy.exc import IntegrityError

from fba_automation.jobs import db_now
from fba_inbound.db_retry import retry_deadlock
from . import params
from .online_source import AthenaReader, OnlineSourceError, SheetBinding, _token
from .online_tables import metadata, settings


def enabled():
    return os.environ.get("FBA_INVOICE_ONLINE_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}


def require_schema(engine):
    inspector = inspect(engine)
    if any(not inspector.has_table(t.name) for t in metadata.tables.values()):
        raise OnlineSourceError("在线资料业务表未迁移，请由运维执行 fba_invoice.online_migrate")


def default_data():
    return {"departments": {}, "vat": None, "warehouse": None}


def load(engine, *, check_schema=True):
    if check_schema:
        require_schema(engine)
    with engine.connect() as conn:
        row = conn.execute(select(settings.c.version, settings.c.data).where(settings.c.id == 1)).mappings().first()
    return {"version": row["version"] if row else 0, "data": row["data"] if row else default_data(),
            "enabled": enabled()}


def validate(data):
    if not isinstance(data, dict) or set(data) - {"departments", "vat", "warehouse"}:
        raise OnlineSourceError("资料配置格式无效")
    departments = data.get("departments") or {}
    if not isinstance(departments, dict) or set(departments) - set(params.DEPARTMENTS):
        raise OnlineSourceError("资料绑定包含未识别的部门")
    cleaned = default_data()
    for department, entry in departments.items():
        if not isinstance(entry, dict) or entry.get("source") not in {"nas", "feishu"}:
            raise OnlineSourceError("部门资料来源必须选择 NAS 或飞书")
        countries = entry.get("countries") or {}
        if not isinstance(countries, dict) or len(countries) > 50:
            raise OnlineSourceError("国家工作表配置无效")
        country_map = {}
        for country, value in countries.items():
            if not isinstance(country, str) or not country.strip() or len(country) > 50:
                raise OnlineSourceError("国家名称无效")
            try:
                binding = SheetBinding(**value)
            except (TypeError, ValueError):
                raise OnlineSourceError("国家资料绑定无效") from None
            if not binding.url:
                raise OnlineSourceError("请提供资料表的完整在线链接")
            normalized = params.normalize_country(country)
            if normalized in country_map:
                raise OnlineSourceError(f"{department}有重复的国家绑定：{normalized}")
            country_map[normalized] = {
                "spreadsheet_token": binding.spreadsheet_token, "sheet_id": binding.sheet_id, "url": binding.url,
            }
        if entry["source"] == "feishu" and not country_map:
            raise OnlineSourceError(f"{department}选择飞书来源时必须绑定国家工作表")
        cleaned["departments"][department] = {"source": entry["source"], "countries": country_map}
    for name in ("vat", "warehouse"):
        if data.get(name):
            try:
                b = SheetBinding(**data[name])
            except (TypeError, ValueError):
                raise OnlineSourceError("辅助资料绑定无效") from None
            if not b.url:
                raise OnlineSourceError("请提供辅助资料表的在线链接")
            cleaned[name] = {"spreadsheet_token": b.spreadsheet_token, "sheet_id": b.sheet_id, "url": b.url}
    return cleaned


@retry_deadlock
def save(engine, data, version, actor):
    cleaned = validate(data)
    require_schema(engine)
    try:
        with engine.begin() as conn:
            row = conn.execute(select(settings).where(settings.c.id == 1).with_for_update()).mappings().first()
            current = row["version"] if row else 0
            if version != current:
                raise OnlineSourceError("资料配置已被其他管理员修改，请刷新后再保存")
            values = dict(version=current + 1, data=cleaned, updated_by=actor, updated_at=db_now(conn))
            if row:
                conn.execute(update(settings).where(settings.c.id == 1, settings.c.version == version).values(**values))
            else:
                conn.execute(insert(settings).values(id=1, **values))
    except IntegrityError:
        raise OnlineSourceError("资料配置已被其他管理员创建，请刷新后再保存") from None
    return load(engine)


def discover(folder_url):
    parsed = urlsplit(folder_url)
    pieces = parsed.path.strip("/").split("/")
    if (parsed.scheme != "https" or parsed.username or parsed.password or parsed.port
            or not (parsed.hostname or "").endswith(".feishu.cn") or len(pieces) != 3
            or pieces[:2] != ["drive", "folder"]):
        raise OnlineSourceError("请输入飞书云空间文件夹链接")
    folder_token = _token(pieces[2])
    reader = AthenaReader()
    files = []
    try:
        page = None
        for _ in range(10):
            query = {"folder_token": folder_token, "page_size": 200}
            if page:
                query["page_token"] = page
            data = reader.get("drive/v1/files", query).get("data") or {}
            files.extend(data.get("files") or [])
            if not data.get("has_more"):
                break
            page = data.get("next_page_token")
        else:
            raise OnlineSourceError("文件夹文件过多，请选择专用资料文件夹")
        found = default_data()
        seen = set()
        for file in files:
            title = file.get("name", "")
            department = title.removesuffix("海关编码汇总表") if title.endswith("海关编码汇总表") else None
            key = department if department in params.DEPARTMENTS else ({"VAT": "vat", "仓库地址汇总": "warehouse"}.get(title))
            if not key or file.get("type") != "sheet":
                continue
            if key in seen:
                raise OnlineSourceError(f"文件夹中有多份同名的{title}，请先明确保留哪份绑定")
            seen.add(key)
            token = _token(file["token"])
            sheets = (reader.get(f"sheets/v3/spreadsheets/{token}/sheets/query").get("data") or {}).get("sheets") or []
            if key in {"vat", "warehouse"}:
                sheet = next((s for s in sheets if s["title"] == ("VAT" if key == "vat" else "Amazon仓库地址清单")), None)
                if not sheet:
                    raise OnlineSourceError(f"{title}未找到约定的主工作表，请管理员核对")
                found[key] = {"spreadsheet_token": token, "sheet_id": sheet["sheet_id"], "url": file["url"]}
            else:
                found["departments"][key] = {"source": "nas", "countries": {
                    s["title"]: {"spreadsheet_token": token, "sheet_id": s["sheet_id"], "url": file["url"]}
                    for s in sheets if s.get("resource_type") == "sheet"
                }}
        return found
    finally:
        reader.close()
