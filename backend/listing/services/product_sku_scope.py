"""Explicit workbench SKU grants, bound to the verified active account."""
from functools import lru_cache
import json
import logging
from pathlib import Path


@lru_cache(maxsize=1)
def _grant_policy():
    path = Path(__file__).resolve().parents[1] / "data" / "product_sku_grants.json"
    try:
        policy = json.loads(path.read_text(encoding="utf-8"))
        if (isinstance(policy, dict) and isinstance(policy.get("skus"), list)
                and all(isinstance(sku, str) and sku.strip() for sku in policy["skus"])):
            return policy
        return {}
    except (OSError, ValueError):
        logging.getLogger(__name__).exception("product_sku_grants.unavailable")
        return {}


def granted_product_skus(user) -> tuple[str, ...]:
    if not user or not getattr(user, "is_active", False):
        return ()
    policy = _grant_policy()
    if (getattr(user, "id", None) != policy.get("user_id")
            or (getattr(user, "full_name", "") or "").strip() != policy.get("user_name")
            or policy.get("access") != "workbench_edit"):
        return ()
    return tuple(sorted({str(sku).strip().upper() for sku in policy.get("skus", []) if str(sku).strip()}))


def can_use_granted_product(user, sku: str) -> bool:
    return str(sku or "").strip().upper() in granted_product_skus(user)
