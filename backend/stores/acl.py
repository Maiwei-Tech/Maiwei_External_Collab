"""See the collaboration README for environment and data scope."""
from typing import List, Set
from sqlalchemy.orm import Session

from auth.models import User
from auth.utils import is_admin
from auth.dept_head import get_member_ids_under_user_as_head
from stores.models import Store, user_store_acl


def get_user_visible_store_ids(user: User, db: Session) -> List[int]:
    """返回当前用户**可见**的店铺 id 列表。

    判定顺序:
      1. admin → 全部 active 店铺
      2. 部门组长 → 本部门全员绑的店铺合集
      3. 普通员工 → 自己绑的 user_store_acl 店铺
    """
    base_q = db.query(Store.id).filter(Store.status == 'active')

    if is_admin(user):
        return [r[0] for r in base_q.all()]

    
    member_ids: Set[int] = get_member_ids_under_user_as_head(user, db)

    rows = (
        base_q
        .join(user_store_acl, Store.id == user_store_acl.c.store_id)
        .filter(user_store_acl.c.user_id.in_(member_ids))
        .all()
    )
    
    return sorted({r[0] for r in rows})


def get_user_visible_stores(user: User, db: Session):
    """同上,但返回完整 Store 对象。"""
    if is_admin(user):
        return (
            db.query(Store)
              .filter(Store.status == 'active')
              .order_by(Store.id)
              .all()
        )
    visible_ids = get_user_visible_store_ids(user, db)
    if not visible_ids:
        return []
    return (
        db.query(Store)
          .filter(Store.status == 'active', Store.id.in_(visible_ids))
          .order_by(Store.id)
          .all()
    )
