"""Per-user local artifacts; UUID keys and authorization on every access."""
import json
import re
import shutil
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from fba_inbound.datadir import data_root, disk_ready

from procurement_clearance.service import LABELS, export_workbook


def root():
    return data_root("procurement-clearance")


def directory(uid, run_id):
    try:
        canonical = str(uuid.UUID(run_id))
    except ValueError:
        raise HTTPException(404, "转换记录不存在") from None
    return root() / str(int(uid)) / canonical


def save(uid, groups, issues, summary, run_id=None, inventory=None, prices=None, raw_snapshot=None, *, analysis_groups=None, source_files=None):
    if not disk_ready():
        raise HTTPException(503, "文件数据盘未就绪，请联系管理员")
    run_id = run_id or str(uuid.uuid4())
    path = directory(uid, run_id)
    path.mkdir(parents=True, exist_ok=False)
    files = []
    try:
        if inventory is not None:
            (path / "inventory.xlsx").write_bytes(inventory)
        if prices is not None:
            (path / "prices.xlsx").write_bytes(prices)
        for name, content in (source_files or {}).items():
            if not re.fullmatch(r'prices-[0-9a-f-]{36}\.xlsx', name): raise ValueError('Invalid captured price filename')
            (path / name).write_bytes(content)
        if raw_snapshot is not None:
            (path / "lingxing-snapshot.json").write_bytes(raw_snapshot)
        for key, sheets in groups.items():
            filename = f"{LABELS[key]}库存分析.xlsx"
            (path / f"{key}.xlsx").write_bytes(export_workbook(sheets))
            files.append({"key": key, "name": filename, "rows": sum(map(len, sheets.values())),
                          "sheets": [{"name": name, "rows": len(rows)} for name, rows in sheets.items()]})
        data = {"id": run_id, "createdAt": datetime.now(timezone.utc).isoformat(),
                "summary": summary, "files": files, "issues": issues, "groups": groups}
        if analysis_groups is not None:
            (path / "analysis.json").write_text(json.dumps(analysis_groups, ensure_ascii=False, default=str), encoding="utf-8")
        (path / "result.json").write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
    except Exception:
        shutil.rmtree(path)
        raise
    return data


def load(uid, run_id):
    from procurement_clearance import records
    if records.get(uid, run_id)["status"] != "succeeded":
        raise HTTPException(409, "转换尚未成功，请查看历史记录")
    path = directory(uid, run_id) / "result.json"
    if not path.is_file():
        raise HTTPException(404, "转换记录不存在或不属于当前账号")
    return json.loads(path.read_text(encoding="utf-8"))


def attachment(uid, run_id, key):
    """Fixed filenames only; return 404 instead of a streaming-time server error."""
    from procurement_clearance import records
    if key in {'source_prices_multi', 'source_prices_amazon'}:
        meta = records.get(uid, run_id)['summary'].get('priceFiles', {}).get(key.removeprefix('source_prices_'), {})
        name = meta.get('path', '')
        if not re.fullmatch(r'prices-[0-9a-f-]{36}\.xlsx', name):
            raise HTTPException(404, '本范围尚未上传均价文件')
        path = directory(uid, run_id) / name
        if not path.is_file(): raise HTTPException(404, '均价原文件缺失，请重新上传')
        return path
    if key in {"source_inventory", "source_prices", "source_return"}:
        from procurement_clearance import records
        data = records.get(uid, run_id)
        if key == "source_return":
            from procurement_clearance.disposal import return_directory
            meta = data["summary"].get("returnSupply")
            if not meta:
                raise HTTPException(404, "本批次未上传退供表")
            path = return_directory(uid, run_id) / (str(uuid.UUID(meta["id"])) + ".xlsx")
        else:
            filename = "inventory.xlsx" if key == "source_inventory" else "prices.xlsx"
            if key == "source_prices" and data["summary"].get("priceFile"):
                filename = data["summary"]["priceFile"]["path"]
                if not re.fullmatch(r"prices-[0-9a-f-]{36}\.xlsx", filename):
                    raise HTTPException(409, "单价文件索引无效")
            path = directory(uid, run_id) / filename
        if not path.is_file():
            raise HTTPException(404, "原始上传文件未保留或数据盘不可用")
        return path
    if key not in {*LABELS, "all"}:
        raise HTTPException(404, "文件不存在")
    path = directory(uid, run_id)
    for k in (LABELS if key == "all" else [key]):
        if not (path / f"{k}.xlsx").is_file():
            raise HTTPException(404, "文件已移除或数据盘不可用")
    if key == "all":
        import io
        import zipfile
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w", zipfile.ZIP_DEFLATED) as archive:
            for k, label in LABELS.items():
                archive.write(path / f"{k}.xlsx", f"{label}库存分析.xlsx")
        return content.getvalue()
    return path / f"{key}.xlsx"


def public_result(data):
    return {key: data[key] for key in ("id", "createdAt", "summary", "files")} | {"issuesCount": len(data["issues"])}


def validate_analysis(uid, run_id, key='all'):
    if key not in {*LABELS, 'all'}: raise HTTPException(404, '库存分析文件不存在')
    data = load(uid, run_id)
    if not (directory(uid, run_id) / 'analysis.json').exists() and data['summary'].get('filterRule') != 'total_stock_positive_v2':
        attachment(uid, run_id, 'source_inventory')
        attachment(uid, run_id, 'source_prices')
    return data


def analysis_export(uid, run_id, key='all'):
    """Download-only positive inventory. Never initialize reviews or assignments."""
    import io
    import zipfile
    from procurement_clearance import service, source
    data = validate_analysis(uid, run_id, key)
    directory_path = directory(uid, run_id)
    cached = directory_path / 'analysis.json'
    if cached.exists():
        groups = json.loads(cached.read_text(encoding='utf-8'))
    elif data['summary'].get('filterRule') == 'total_stock_positive_v2':
        groups = data['groups']
    else:
        rows, _, _ = service.read_inventory(attachment(uid, run_id, 'source_inventory').read_bytes())
        prices = service.read_prices(attachment(uid, run_id, 'source_prices').read_bytes())
        identities = source.resolve_identities({r['SKU'] for r in rows}, cached_only=True) if rows else {}
        groups, _ = service.convert(rows, prices, identities, {})
    
    quantity_fields = set(service.REQUIRED[3:]) | {'在仓库存', '在途库存', '总库存', '120天以上库存'}
    selected = groups if key == 'all' else {key: groups[key]}
    for sheets in selected.values():
        for rows in sheets.values():
            for row in rows:
                for field in quantity_fields:
                    if row.get(field) is not None: row[field] = service.number(row[field], field)
    from procurement_clearance import records
    if records.get(uid, run_id)['summary'].get('priceFile'):
        from procurement_clearance import pricing
        price_map = service.read_prices(attachment(uid, run_id, 'source_prices').read_bytes())
        for target, sheets in selected.items(): pricing.apply(sheets, price_map, target)
    if key != 'all': return export_workbook(selected[key])
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        for target, sheets in selected.items():
            archive.writestr(LABELS[target] + '库存分析（全部正库存）.xlsx', export_workbook(sheets))
    return output.getvalue()
