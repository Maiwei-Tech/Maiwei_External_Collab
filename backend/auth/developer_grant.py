"""按「开发人」单点授权产品数据范围 —— `ProductDeveloperGrant` 的业务读取层。

运营工作台(菜单 key `listing`)里,一个人能看到哪些产品完全由**开发人姓名**决定。
原先只有两条放宽通路,粒度都太粗:

1. 部门组长(`Department.head_user_ids`)—— 一给就是全组。而且「设成组长」在别处
   还有一堆副作用:美工工作台能以组员身份查看、开发人下拉列出全组姓名、
   BI / 发货 / 仓库看板的 scope 也跟着扩(`scope.py` 走 `visible_dept_ids`)。
   要的只是「看某一个人的品」时,这是明显的超授权。
2. `_PRODUCTS_FULL_SCOPE_USERS` 白名单 —— 一给就是全公司。

真实诉求通常是「A 休假 / 转岗 / 手上品交接,把他名下的产品交给 B 代管」,只涉及一个人。
本模块提供第三条通路:一行授权 = 一个 grantee 多看一个开发人的产品,给了能收回,
有 `granted_by` 可追。

用法(唯一入口,别再直接调 `get_member_full_names_under_user_as_head` 做产品 ACL):

    from auth.developer_grant import product_developer_scope_names
    allowed = set(product_developer_scope_names(current_user, db))

★ 只影响**产品(开发人)**维度，包括运营作图关联的产品所有权校验。
  美工工作台按 designer 判定的视角 (`_resolve_artwork_view_designer` /
  `/artwork-designers`) 不走这里；关联组/任务已派给本人的例外也仍按 designer 判断。
  开发人授权不扩大美工归属范围。
"""
from typing import List, Optional

from sqlalchemy.orm import Session

from auth.dept_head import get_member_full_names_under_user_as_head
from auth.models import ProductDeveloperGrant, User


def get_granted_developer_names_by_user_id(user_id: Optional[int], db: Session) -> List[str]:
    """按 user_id 查被单独授权可见的开发人姓名(给只有 user_info dict 的调用点用)。"""
    if not user_id:
        return []
    rows = db.query(ProductDeveloperGrant.developer_name).filter(
        ProductDeveloperGrant.grantee_user_id == user_id
    ).all()
    return sorted({(r[0] or "").strip() for r in rows} - {""})


def get_granted_developer_names(user: User, db: Session) -> List[str]:
    """user 被单独授权可见的开发人姓名列表(不含他自己)。无授权返回 []。"""
    return get_granted_developer_names_by_user_id(getattr(user, "id", None) if user else None, db)


def product_developer_scope_names(user: User, db: Session) -> List[str]:
    """产品数据范围的**完整**开发人姓名集合 = 组长可见组员 ∪ 单点授权。自己排第一。

    非组长、无授权时返回 `[自己的 full_name]`(full_name 空则 `[]`)—— 与
    `get_member_full_names_under_user_as_head` 的旧行为逐字一致,所以替换调用点零回归。

    授权表查不动(表还没建 / 库抖)时**降级成只按组长算**,不放大范围:
    权限判定失败要往严的一边倒,不能因为一次查询异常就把人挡在外面之外还顺手放开。
    """
    names = list(get_member_full_names_under_user_as_head(user, db))
    try:
        granted = get_granted_developer_names(user, db)
    except Exception:  # noqa: BLE001 授权表不可用 → 退回组长口径(不扩不缩)
        return names
    if not granted:
        return names
    seen = set(names)
    return names + [n for n in granted if n not in seen]
