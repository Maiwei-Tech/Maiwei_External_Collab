"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence

log = logging.getLogger(__name__)


_BATCH = 20

_SLEEP = 0.6

_MAX_SKUS = 200


@dataclass(frozen=True)
class CatalogIssue:
    msku: str
    asin: str
    name: str
    missing_dimensions: bool
    missing_weight: bool

    def to_json(self) -> Dict[str, Any]:
        what = []
        if self.missing_dimensions:
            what.append("包装尺寸")
        if self.missing_weight:
            what.append("包装重量")
        return {
            "msku": self.msku,
            "asin": self.asin,
            "name": self.name,
            "missingDimensions": self.missing_dimensions,
            "missingWeight": self.missing_weight,
            "what": " / ".join(what),
        }


def package_gaps(block: Any) -> tuple[bool, bool]:
    """(缺尺寸, 缺重量)。整个 package 块不存在时两样都算缺。"""
    if not isinstance(block, Mapping):
        return True, True
    missing_dim = not all(block.get(k) for k in ("length", "width", "height"))
    return missing_dim, not block.get("weight")


def read_package_catalog(
    *, refresh_token: str, marketplace_id: str, seller_id: str,
    region: Optional[str], identifiers: Sequence[str], identifier_type: str = "SKU",
) -> Dict[str, Any]:
    """人工入库与发货前检查共用的只读目录查询；每批最多 20 个标识。"""
    from listing.services.sp_api_client import sp_api_request

    if not 1 <= len(identifiers) <= _BATCH or identifier_type not in {"SKU", "ASIN"}:
        raise ValueError("invalid catalog batch")
    return sp_api_request(
        refresh_token=refresh_token, marketplace_id=marketplace_id, region=region,
        method="GET", path="/catalog/2022-04-01/items",
        query={
            "marketplaceIds": marketplace_id,
            "identifiers": ",".join(identifiers), "identifiersType": identifier_type,
            "sellerId": seller_id, "pageSize": _BATCH,
            "includedData": "dimensions,identifiers",
        },
    )


def _sku_of(item: Mapping[str, Any]) -> str:
    for block in item.get("identifiers") or []:
        for ident in block.get("identifiers") or []:
            if ident.get("identifierType") == "SKU" and ident.get("identifier"):
                return str(ident["identifier"])
    return ""


def check_package_dimensions(
    *,
    refresh_token: str,
    marketplace_id: str,
    seller_id: str,
    region: Optional[str],
    items: Sequence[Any],
    sleep=time.sleep,
    strict: bool = False,
) -> Dict[str, Any]:
    """按 MSKU 批量查目录,返回缺包装尺寸 / 重量的那些。

    `items` 是 `FbaPlan.items`(要 `.msku` 和 `.name`)。
    返回 `{"checked": bool, "issues": [...], "skipped": int, "note": str}`;
    `checked=False` 表示这次没查成(接口报错等),前端不要显示成「都没问题」。
    """
    by_msku = {}
    for item in items:
        msku = str(getattr(item, "msku", "") or "").strip()
        if msku and msku not in by_msku:
            by_msku[msku] = str(getattr(item, "name", "") or "")
    mskus = list(by_msku)
    skipped = 0 if strict else max(0, len(mskus) - _MAX_SKUS)
    if not strict:
        mskus = mskus[:_MAX_SKUS]
    if not mskus:
        return {"checked": True, "issues": [], "skipped": 0, "note": ""}

    seen: Dict[str, Mapping[str, Any]] = {}
    for start in range(0, len(mskus), _BATCH):
        chunk = mskus[start:start + _BATCH]
        try:
            res = read_package_catalog(
                refresh_token=refresh_token, marketplace_id=marketplace_id, region=region,
                seller_id=seller_id, identifiers=chunk,
            )
        except Exception as error:  # noqa: BLE001 —— 提醒功能,挂了不许挡住发货
            log.warning("FBA 建货件前查商品包装尺寸失败(跳过检查):%s", error)
            return {
                "checked": False, "issues": [], "skipped": 0,
                "note": "这次没查成商品资料,不影响提交;Amazon 那边若缺包装尺寸/重量会在规划时报错。",
            }
        for entry in res.get("items") or []:
            sku = _sku_of(entry)
            if sku:
                seen[sku] = entry
        if start + _BATCH < len(mskus):
            sleep(_SLEEP)

    unknown = [msku for msku in mskus if msku not in seen]
    issues: List[CatalogIssue] = []
    for msku in mskus:
        entry = seen.get(msku)
        if entry is None:
            continue  
        dims = next(
            (d for d in entry.get("dimensions") or [] if d.get("marketplaceId") == marketplace_id),
            {},
        )
        missing_dim, missing_weight = package_gaps(dims.get("package"))
        if missing_dim or missing_weight:
            issues.append(
                CatalogIssue(
                    msku=msku,
                    asin=str(entry.get("asin") or ""),
                    name=by_msku.get(msku, ""),
                    missing_dimensions=missing_dim,
                    missing_weight=missing_weight,
                )
            )

    if strict and unknown:
        
        return {"checked": False, "issues": [i.to_json() for i in issues], "skipped": len(unknown),
                "unknownMskus": unknown, "note": "Amazon 未返回部分商品数据，无法完成包装资料检查"}

    note = ""
    if skipped:
        note = f"SKU 太多,只查了前 {_MAX_SKUS} 个,剩下 {skipped} 个没查。"
    return {
        "checked": True,
        "issues": [i.to_json() for i in issues],
        "skipped": skipped,
        "note": note,
    }
