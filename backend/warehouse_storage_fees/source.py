"""Read-only Lingxing batches + movements; no stock mutations or production startup."""
from __future__ import annotations

import json
import math
import time
from collections import defaultdict
from datetime import date, datetime

from sqlalchemy import bindparam, text

from warehouse_storage_fees.calculator import batch_key, integer

DETAIL = "/erp/sc/routing/data/local_inventory/getBatchDetailList"
STATEMENT = "/erp/sc/routing/data/local_inventory/getBatchStatementList"
WAREHOUSES = "/erp/sc/data/local_inventory/warehouse"


class SourceError(RuntimeError):
    """Safe, actionable messages only. Never forward upstream response bodies / credentials."""


class Reader:
    def __init__(self, request=None, progress=lambda message: None, pause=time.sleep):
        if request is None:
            from purchase_warehouse.lingxing_openapi import _request
            request = _request
        self.request, self.progress, self.pause = request, progress, pause
        self.calls = 0

    def page(self, path, body):
        if self.calls >= 1400:
            raise SourceError("历史批次过多，超过单次查询上限；请缩小收费仓库范围后重试")
        if self.calls:
            self.pause(1.1)
        self.calls += 1
        self.progress(f"正在读取领星数据，已请求 {self.calls} 页")
        try:
            response = self.request(path, body)
            if response.get("code") not in (0, "0"):
                raise ValueError
            data, total = response["data"], integer(response["total"])
            if not isinstance(data, list) or any(not isinstance(r, dict) for r in data) or total < 0:
                raise ValueError
            return data, total
        except SourceError:
            raise
        except Exception:
            raise SourceError("领星数据读取失败或返回不完整；本次未生成费用，请稍后重试") from None

    def all(self, path, body, first=None):
        data, total = first or self.page(path, {**body, "offset": 0, "length": 400})
        rows = list(data)
        while len(rows) < total:
            page, new_total = self.page(path, {**body, "offset": len(rows), "length": 400})
            if not page or new_total != total:
                raise SourceError("分页期间源数据发生变化或缺页，请重新生成")
            rows.extend(page)
        if len(rows) != total:
            raise SourceError("领星分页总数不一致，请重新生成")
        return rows

    def warehouses(self):
        rows = self.all(WAREHOUSES, {"type": 1})
        return [{"id": integer(r["wid"]), "name": r["name"]} for r in rows
                if integer(r.get("type", 0)) == 1 and integer(r.get("is_delete", 0)) == 0]

    def current(self, warehouse_ids):
        rows = self.all(DETAIL, {"wids": ",".join(map(str, warehouse_ids)), "show_zero_stock": 0})
        return index_batches(rows, warehouse_ids)

    def collect(self, warehouse_ids, month: date, captured: date):
        current = self.current(warehouse_ids)
        events = self.all(STATEMENT, {"wid_list": ",".join(map(str, warehouse_ids)),
                          "time_filter_field": "operate_time", "start_date": month.isoformat(),
                          "end_date": captured.isoformat()})
        by_batch, missing = defaultdict(list), defaultdict(set)
        seen = set()
        for row in events:
            if str(row.get("wid")) not in set(map(str, warehouse_ids)):
                raise SourceError("领星返回了收费范围之外的仓库，已停止生成")
            
            if "balance_num" not in row and "balance_Num" in row:
                row["balance_num"] = row["balance_Num"]
            signature = json.dumps(row, sort_keys=True, ensure_ascii=False)
            if signature in seen:
                raise SourceError("流水出现完全重复记录，无法确认分页完整性，请重试")
            seen.add(signature)
            key = batch_key(row)
            by_batch[key].append(row)
            if key not in current:
                missing[str(row["wid"])].add(str(row["batch_no"]))
        batches = dict(current)
        for wid, numbers in missing.items():
            
            
            body = {"wids": wid, "show_zero_stock": 1}
            first = self.page(DETAIL, {**body, "offset": 0, "length": 400})
            if math.ceil(first[1] / 400) <= len(numbers):
                historical = self.all(DETAIL, body, first)
            else:
                found = index_batches(first[0], [wid])
                
                
                incomplete = {str(by_batch[key][0]["batch_no"]) for key in by_batch
                              if str(by_batch[key][0]["wid"]) == wid and key not in current and key not in found}
                historical = [r for r in first[0] if str(r["batch_no"]) in numbers - incomplete]
                for number in sorted(incomplete):
                    rows = self.all(DETAIL, {**body, "search_field": "batch_number", "search_value": number})
                    historical.extend(r for r in rows if str(r["batch_no"]) == number)
            for key, row in index_batches(historical, [wid]).items():
                if key in by_batch and key not in batches:
                    batches[key] = row
        if set(by_batch) - set(batches):
            raise SourceError("部分已出库批次缺少原始批次明细，未将其当作零费用；请核对领星记录")
        
        after = self.current(warehouse_ids)
        if fingerprint(after) != fingerprint(current):
            raise SourceError("取数期间库存发生变化，请在仓库作业结束后重新生成")
        return list(batches.values()), by_batch, self.calls


def index_batches(rows, warehouse_ids):
    allowed = set(map(str, warehouse_ids))
    result = {}
    for row in rows:
        if str(row.get("wid")) not in allowed:
            raise SourceError("领星批次不属于选择的本地仓")
        key = batch_key(row)
        if key in result:
            raise SourceError("批次明细存在重复身份，无法安全计费")
        result[key] = row
    return result


def fingerprint(rows):
    return {key: (integer(r["balance_num"]), r.get("purchase_in_time"), r.get("update_time"))
            for key, r in rows.items()}


def plan_context(batches):
    """PP purpose, never productList.is_combo or the purchaser's name. Read-only source DB."""
    plans = sorted({sn for b in batches for sn in (b.get("plan_sn") or []) if isinstance(sn, str) and sn})
    if not plans:
        return {}, {}
    from purchase_warehouse.source import get_source_engine
    found, children = {}, defaultdict(set)
    try:
        with get_source_engine().connect() as conn:
            for offset in range(0, len(plans), 300):
                params = {"sns": plans[offset:offset + 300]}
                rows = conn.execute(text("SELECT plan_sn, sku, is_combo, creator_real_name FROM erp_purchase_plans "
                                         "WHERE plan_sn IN :sns").bindparams(bindparam("sns", expanding=True)), params).mappings()
                for row in rows:
                    if row["plan_sn"] in found and found[row["plan_sn"]] != dict(row):
                        raise SourceError("采购计划快照存在歧义，无法自动归类")
                    found[row["plan_sn"]] = dict(row)
                rows = conn.execute(text("SELECT p.purchase_plan_sn, i.sku FROM process_plan p "
                                         "JOIN process_plan_item i ON i.ptp_id=p.ptp_id "
                                         "WHERE p.purchase_plan_sn IN :sns").bindparams(bindparam("sns", expanding=True)), params).mappings()
                for row in rows:
                    children[row["purchase_plan_sn"]].add(row["sku"])
        return found, children
    except Exception:
        
        return {}, {}


def classify(batch, plans, children, users_by_name):
    sns = batch.get("plan_sn") or []
    if not sns or any(sn not in plans for sn in sns):
        return {"source": "缺少完整采购计划来源", "product_kind": "unknown"}
    kinds, owners = set(), set()
    for sn in sns:
        plan = plans[sn]
        if str(plan["is_combo"]) == "0" and plan["sku"] == batch["sku"]:
            kinds.add("finished")
        elif str(plan["is_combo"]) == "1" and plan["sku"] == batch["sku"] and str(batch.get("type", "")).startswith("17"):
            kinds.add("finished")
        elif str(plan["is_combo"]) == "1" and batch["sku"] in children.get(sn, set()) and plan["sku"] != batch["sku"]:
            kinds.add("component")
        else:
            kinds.add("unknown")
        owners.add((plan.get("creator_real_name") or "").strip())
    owner = users_by_name.get(next(iter(owners))) if len(owners) == 1 else None
    return {"product_kind": next(iter(kinds)) if len(kinds) == 1 else "unknown",
            "owner_user_id": owner["id"] if owner else None, "owner_name": owner["name"] if owner else "",
            "source": "采购计划与加工子件清单"}
