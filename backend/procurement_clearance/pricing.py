"""Optional intake prices, required before approval; never replace submitted materials."""
import copy
import hashlib
import uuid
from sqlalchemy import select
from procurement_clearance import records, service, storage, workflow as w
from procurement_clearance.models import ClearanceConversion as Conversion, ClearanceReview as Review


def apply(sheets, prices, key):
    missing = 0
    for rows in sheets.values():
        for row in rows:
            row["单价"] = service.price_for(prices, key, row['SKU'], row.get('isChild', False))
            row['issues'] = [issue for issue in row.get('issues', []) if not issue.startswith('缺少均价')]
            if row['单价'] is None:
                row['issues'].append('缺少均价，单价及金额留空')
            service.round_row_money(row, json_values=True)
            missing += row["单价"] is None
    return missing


def ensure_ready(uid, run_id):
    with records.SessionLocal() as db:
        run = records.own(db, uid, run_id)
        if not run.prices_name or not run.prices_sha256 or run.prices_sha256 == hashlib.sha256(b"").hexdigest():
            w.fail("请先上传必填的SKU均价表，再提交审批")
        rows = db.query(Review).filter_by(conversion_id=run_id, owner_id=uid).all()
        if run.summary.get('priceScopesRequired'):
            required = {'multi' if r.file_key == 'multi' else 'amazon' for r in rows
                        if any(r.payload.get('sheets', {}).values())}
            missing_scopes = required - set(run.summary.get('priceFiles', {}))
            if missing_scopes:
                w.fail('请上传对应仓库的均价文件：' + '、'.join('多平台' if s == 'multi' else '亚马逊' for s in sorted(missing_scopes)))
        missing = sum(r.get("单价") is None for review in rows for rs in review.payload.get("sheets", {}).values() for r in rs)
        if missing: w.fail(f"仍有{missing}条处理明细缺少单价，请补齐后再提交审批")


def upload(uid, run_id, name, content, scope=None):
    from procurement_clearance import scoped_prices
    prices, stats = scoped_prices.read(content, scope) if scope else (service.read_prices(content), {})
    
    w.initialize(uid, run_id)
    from procurement_clearance.disposal import finalize
    regenerate = False
    without_return = False
    folder = storage.directory(uid, run_id)
    target = folder / ("prices-" + str(uuid.uuid4()) + ".xlsx")
    original = folder / ("prices-" + str(uuid.uuid4()) + ".xlsx") if scope else None
    try:
        with records.SessionLocal() as db:
            run = db.execute(select(Conversion).where(Conversion.id == run_id, Conversion.user_id == uid).with_for_update()).scalar_one_or_none()
            if not run: w.fail("记录不存在或不属于当前账号", 404)
            if run.status == "processing": w.fail("文件正在处理中，请完成后再上传单价")
            if any(s.get("instanceCode") or s.get("status") in {"uploading", "sending", "unknown"} for s in run.summary.get("approvals", {}).values()):
                w.fail("已发起审批或结果待核实，不能替换单价表")
            if run.status != "succeeded": w.fail("请先完成库存取数，再上传单价表")
            reviews = db.execute(select(Review).where(Review.conversion_id == run_id, Review.owner_id == uid).order_by(Review.file_key).with_for_update()).scalars().all()
            summary = copy.deepcopy(run.summary)
            if summary.get('priceScopesRequired') and not scope:
                w.fail('此批次使用双文件均价，请分别上传多平台或亚马逊文件')
            if scope:
                
                
                existing = service.read_prices((folder / summary['priceFile']['path']).read_bytes()) if summary.get('priceFiles') else {}
                existing.update(prices)
                prices = existing
                summary['priceScopesRequired'] = True
            missing = 0
            for review in reviews:
                payload = copy.deepcopy(review.payload)
                missing += apply(payload["sheets"], prices, review.file_key)
                w.audit(payload, uid, (('上传多平台' if scope == 'multi' else '上传亚马逊') if scope else '上传SKU') + "均价表，重算金额；运营方案及填写人保留")
                w.touch(review, payload)
            if summary.get("journeyStep") == 4:
                regenerate = True
                previous = summary.pop("disposal")
                without_return = previous.get("withoutReturn", False)
                summary.setdefault("disposalHistory", []).append(previous)
                if summary.get("approvals"): summary.setdefault("approvalHistory", []).append(summary.pop("approvals"))
                summary["journeyStep"] = 3
                for review in reviews: review.status = "assigned"
            if summary.get("priceFile"): summary.setdefault("priceHistory", []).append(summary["priceFile"])
            folder.mkdir(parents=True, exist_ok=True)
            if scope:
                original.write_bytes(content)
                old = summary.setdefault('priceFiles', {}).get(scope)
                if old: summary.setdefault('priceSourceHistory', []).append({'scope': scope, **old})
                summary['priceFiles'][scope] = {'name': name.replace('\\', '/').split('/')[-1][:255],
                    'path': original.name, 'sha256': hashlib.sha256(content).hexdigest(),
                    'uploadedAt': records.now().isoformat(), 'sheets': stats, 'batchOnly': True}
                content = scoped_prices.export(prices)
                name = '分仓均价索引.xlsx'
            target.write_bytes(content)
            summary["priceFile"] = {"name": name.replace("\\", "/").split("/")[-1][:255], "path": target.name,
                                    "sha256": hashlib.sha256(content).hexdigest(), "uploadedAt": records.now().isoformat()}
            summary["missingPriceRows"] = missing
            run.prices_name, run.prices_sha256 = summary["priceFile"]["name"], summary["priceFile"]["sha256"]
            run.summary = summary
            db.commit()
    except Exception:
        target.unlink(missing_ok=True)
        if original: original.unlink(missing_ok=True)
        raise
    if regenerate: return finalize(uid, run_id, without_return)
    return records.get(uid, run_id)
