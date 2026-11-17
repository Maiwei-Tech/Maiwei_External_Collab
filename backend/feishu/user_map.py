"""See the collaboration README for environment and data scope."""
from threading import Lock
from typing import Optional, Dict

from sqlalchemy import text

from auth.users import _normalize_phone


_map: Optional[Dict[str, str]] = None
_lock = Lock()


def _build_engine():
    """See the collaboration README for environment and data scope."""
    from sqlalchemy import create_engine
    from db_url import build_board_db_url
    return create_engine(build_board_db_url(charset=True), pool_pre_ping=True, pool_recycle=3600)


def load_phone_to_feishu_uid() -> Dict[str, str]:
    """从 mwkj.user_ids 拉全员,返回 {normalized_phone: feishu_user_id}。

    - 只取 `账号状态='正常'` 的员工
    - 手机用 `_normalize_phone` 一致化(去 +86 留 11 位)
    - 同一手机多条记录时,后写覆盖前写(理论上业务库已唯一)
    """
    eng = _build_engine()
    with eng.connect() as conn:
        rows = conn.execute(text(
            "SELECT `用户 ID` AS feishu_uid, `联系手机` AS phone "
            "FROM user_ids WHERE `账号状态` = '正常'"
        )).mappings().all()

    out: Dict[str, str] = {}
    for r in rows:
        phone = _normalize_phone(r.get('phone') or '')
        feishu_uid = (r.get('feishu_uid') or '').strip()
        if phone and feishu_uid:
            out[phone] = feishu_uid
    return out


def get_feishu_uid(phone: str) -> Optional[str]:
    """按 BI User.username (已 normalize) 查飞书 user_id。线程安全。

    懒加载:第一次访问时触发 SELECT;后续直接查 dict。
    """
    global _map
    if _map is not None:
        return _map.get(phone)
    with _lock:
        if _map is None:
            _map = load_phone_to_feishu_uid()
    return _map.get(phone)


def get_phone_by_feishu_uid(uid: str) -> Optional[str]:
    """反查:飞书 user_id → BI User.username(手机号)。和 `get_feishu_uid` 共用同一份懒加载 dict。

    全员几百条,线性扫一遍就够;只在管理员替运营建单这种低频场景用。
    """
    global _map
    if not uid:
        return None
    if _map is None:
        with _lock:
            if _map is None:
                _map = load_phone_to_feishu_uid()
    for phone, mapped in _map.items():
        if mapped == uid:
            return phone
    return None


def reset_user_map() -> None:
    """强制下次访问时重新 SELECT 业务库。"""
    global _map
    with _lock:
        _map = None


def map_size() -> int:
    """当前 dict 条目数 — 给运维 / 健康检查用。0 表示懒加载未触发或业务库为空。"""
    return len(_map) if _map is not None else 0
