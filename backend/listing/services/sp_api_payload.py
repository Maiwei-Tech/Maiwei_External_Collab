"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict, Optional


def generate_payload(draft: Dict[str, Any]) -> Dict[str, Any]:
    """从 listing draft 生成 SP-API putListingsItem payload(本地预览,不发请求)。

    原 Node:server.js `/api/listing-payload` handler
    """
    return {
        "productType": draft.get("productType", "PRODUCT"),
        "requirements": "LISTING",
        "attributes": draft.get("attributes", {}),
    }


def validate_listing(*, product_type: str, marketplace_id: str, sku: str, attributes: Dict[str, Any], mode: Optional[str] = "VALIDATION_PREVIEW") -> Dict[str, Any]:
    """SP-API validateListingsItem(VALIDATION_PREVIEW 不真写) / putListingsItem(PUBLISH 真写)。

    Phase 1: stub,SP-API 凭证未配,所有调用返回 dry-run 结果。
    """
    return {
        "status": "STUB_DRY_RUN",
        "mode": mode,
        "sku": sku,
        "issues": [],
        "note": "SP-API credentials not configured; this is a stub.",
    }
