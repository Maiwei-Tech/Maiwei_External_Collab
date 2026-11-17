"""暂不开放；只能随代码发布恢复，管理员和历史 ACL 均不能绕过。"""

from fastapi import HTTPException

ENABLED = False
MENU_KEYS = frozenset({"warehouse_storage_fees", "warehouse_storage_fees_manage"})


def require_enabled():
    if not ENABLED:
        raise HTTPException(404, "Not Found")
