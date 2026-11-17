"""备货跟踪独立菜单与试点范围；只读业务名单，不自动授权。"""
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import false, text
from sqlalchemy.exc import SQLAlchemyError

from auth.utils import is_admin
from config import config
from portal.menu_access import require_menu
from restock_board.supply_tracking_models import RestockTrackTask

permission = require_menu("restock_tracking")


def pilot_sids():
    return {str(s) for s in config.get("restock_tracking", {}).get("pilot_sids", [])}


@dataclass(frozen=True)
class TrackScope:
    admin: bool
    user_id: int
    sids: frozenset = frozenset()
    operators: tuple | None = ()
    writable_sids: frozenset = frozenset()
    readonly: bool = False
    
    owner_ids: frozenset | None = None

    def query(self, query):
        if self.admin:
            return query
        query = query.filter(RestockTrackTask.sid.in_(self.sids)) if self.sids else query.filter(false())
        if self.operators is not None:
            query = query.filter(RestockTrackTask.owner_name.in_(self.operators))
        if not self.readonly:
            owner_ids = self.owner_ids if self.owner_ids is not None else frozenset({self.user_id})
            query = query.filter(RestockTrackTask.owner_user_id.in_(owner_ids))
        return query

    def can_write(self, task):
        return self.admin or (not self.readonly and task.sid in self.writable_sids
                              and task.owner_user_id == self.user_id
                              and (self.owner_ids is None or self.user_id in self.owner_ids))


def resolve_scope(user, db):
    if is_admin(user):
        return TrackScope(True, user.id)
    pilots = pilot_sids()
    readonly = user.id in config.get("restock_tracking", {}).get("read_only_user_ids", [])
    if not pilots:
        return TrackScope(False, user.id, readonly=readonly)
    from mwkj2_api import inventory_router as inv
    from auth.dept_head import get_member_ids_under_user_as_head
    from restock_board.weekly_focus_api import canonical_owners
    try:
        with inv._get_engine().connect() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            visible = inv._resolve_sid_filter(user, db, conn)
            names = inv._resolve_restock_operator_scope(user, db)
            shops = conn.execute(text("""SELECT sid, Merchandising FROM amz_shop_list
                WHERE Store_status IS NULL OR Store_status <> '授权异常'""")).mappings().all()
    except SQLAlchemyError as exc:
        raise HTTPException(503, "店铺权限暂时无法核验，请稍后重试") from exc
    sids = pilots & {str(s["sid"]) for s in shops}
    sids &= {str(s) for s in visible or []}
    owners = canonical_owners(db, {s["Merchandising"] for s in shops if s["Merchandising"]} | set(names or ()))
    owner_ids = None if readonly else frozenset(
        owners[name] for name in names or () if name in owners
    ) & get_member_ids_under_user_as_head(user, db)
    writable = {str(s["sid"]) for s in shops if owners.get(s["Merchandising"]) == user.id} & sids
    operators = None if readonly else tuple(name for name in names or () if owners.get(name) in owner_ids)
    return TrackScope(False, user.id, frozenset(sids), operators,
                      frozenset(writable), readonly, owner_ids)
