"""Read exact destination Offers from LingXing; never pair products or update mirrors."""
from . import runtime as sc

LISTING = "/erp/sc/data/mws/listing"


def query(payload, cfg):
    wanted = list(dict.fromkeys(payload["skus"]))
    if not 1 <= len(wanted) <= 300:
        raise sc.StockProblem("链接核对须包含1–300个SKU")
    reader = sc.open_lingxing(cfg)
    try:
        sid = sc.store_sid(reader.sellers(), payload["store"])
        if not sid or not sid.isdigit() or int(sid) <= 0:
            raise sc.StockProblem("目标店铺在领星中未能唯一匹配，请核对店铺")
        found = {sku: set() for sku in wanted}
        for start in range(0, len(wanted), 10):
            group = wanted[start:start + 10]
            response = reader.call(LISTING, sid=sid, search_field="sku", search_value=group,
                                   exact_search=1, is_delete=0, offset=0, length=1000)
            records = response.get("data")
            total = response.get("total")
            if (not isinstance(records, list) or len(records) >= 1000 or
                    isinstance(total, int) and total > len(records)):
                raise sc.StockProblem("领星链接返回不完整，无法确认唯一映射，请稍后重试")
            for row in records:
                sku = str(row.get("local_sku") or "").strip()
                if sku not in group or str(row.get("sid")) != sid or str(row.get("is_delete")) != "0":
                    continue
                found[sku].add(tuple(str(row.get(key) or "").strip() for key in ("seller_sku", "asin", "fnsku")))
        items = []
        for sku in wanted:
            matches = found[sku]
            msku, asin, fnsku = next(iter(matches)) if len(matches) == 1 else ("", "", "")
            unique = len(matches) == 1 and bool(msku and asin)
            status = ("领星编码完整" if unique and fnsku else "领星链接缺少 FNSKU，可为本次计划补填" if unique
                      else "领星存在多个链接，请核对唯一映射" if len(matches) > 1 else "领星未找到完整配对链接，请先核对配对")
            items.append(dict(sku=sku, msku=msku, asin=asin, fnsku=fnsku,
                              manual_fnsku_allowed=unique and not fnsku, status=status))
        return {"items": items}
    finally:
        reader.close()
