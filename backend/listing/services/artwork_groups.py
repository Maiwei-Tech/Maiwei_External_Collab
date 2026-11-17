"""Manual artwork associations created by operations.

A SKU can belong to only one active artwork association. Re-submitting an
association that overlaps existing SKUs updates the existing group instead of
creating another card for supervisors/designers.
"""
from __future__ import annotations

from contextlib import nullcontext
import json
import math
import re
import threading
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import bindparam, inspect, text
from sqlalchemy.engine import Connection, Engine

from listing.constants import (
    LISTING_ARTWORK_GROUP_MEMBERS_TABLE,
    LISTING_ARTWORK_GROUPS_TABLE,
    LISTING_ARTWORK_TASKS_TABLE,
    LISTING_PRODUCT_IMAGES_TABLE,
    LISTING_PRODUCT_MASTER_TABLE,
    biz_line_of,
    biz_line_of_skus,
    sets_num,
)
from listing.services import artwork_workload as workload
from local_image_store import is_local_product_url


def _unix_to_local_iso(v: Any) -> Optional[str]:
    """unix 秒 → 本地时区 ISO。组卡的「创建时间」用成员 SKU 领星 create_time 对齐
    主路径(router 的 sku_create_time),而非建组记录的 created_at。"""
    if v in (None, "", 0):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    if n > 10 ** 12:
        n = n / 1000
    from datetime import datetime
    try:
        return datetime.fromtimestamp(n).isoformat()
    except Exception:
        return None


GROUP_TYPES = {"combo", "variant", "variant_shared"}
GROUP_LABELS = {"combo": "组合产品", "variant": "变体", "variant_shared": "变体共用套图"}


def reopen_requested_groups(conn, skus: Sequence[str]) -> int:
    """Reopen cancelled, untouched groups only after every member requests artwork."""
    values = _normalize_skus(skus)
    if not values:
        return 0
    result = conn.execute(text("""
        UPDATE listing_artwork_groups AS g
        SET task_status = 'unassigned', updated_at = CURRENT_TIMESTAMP,
            updated_by = 'system:request-resubmitted'
        WHERE g.status = 'active' AND g.task_status = 'not_required'
          AND TRIM(COALESCE(g.designer, '')) IN ('', '未分配', '待分配')
          AND g.assigned_at IS NULL AND g.completed_at IS NULL
          AND COALESCE(g.completed_sets, 0) = 0
          AND TRIM(COALESCE(g.image_json, '')) IN ('', '[]', 'null')
          AND g.id IN (SELECT group_id FROM listing_artwork_group_members WHERE sku IN :skus)
          AND NOT EXISTS (
            SELECT 1 FROM listing_artwork_group_members gm
            LEFT JOIN listing_product_master m ON m.sku = gm.sku
            LEFT JOIN listing_artwork_tasks t ON t.sku = gm.sku
            WHERE gm.group_id = g.id AND (
                m.sku IS NULL OR t.sku IS NULL
                OR COALESCE(t.artwork_required, m.artwork_required, 0) <> 1
                OR COALESCE(t.task_status, m.artwork_status, '') <> 'unassigned'
                OR TRIM(COALESCE(t.designer, '')) NOT IN ('', '未分配', '待分配')
                OR TRIM(COALESCE(m.designer, '')) NOT IN ('', '未分配', '待分配')
                OR t.assigned_at IS NOT NULL OR t.image_uploaded_at IS NOT NULL
                OR t.completed_at IS NOT NULL OR m.image_uploaded_at IS NOT NULL
                OR COALESCE(t.completed_sets, 0) <> 0 OR COALESCE(m.image_completed_sets, 0) <> 0
                OR COALESCE(t.credited_sets, 0) <> 0 OR t.audited_sets IS NOT NULL
                OR JSON_EXTRACT(t.source_json, '$.revision_base_sets') IS NOT NULL
                OR JSON_EXTRACT(t.source_json, '$.revision_physical_base_sets') IS NOT NULL
                OR EXISTS (SELECT 1 FROM listing_product_images pi
                           WHERE pi.sku = gm.sku AND pi.image_type = 'artwork'
                             AND COALESCE(pi.status, 'success') = 'success'
                             AND TRIM(COALESCE(pi.image_url, '')) <> '')
            )
          )
    """).bindparams(bindparam("skus", expanding=True)), {"skus": values})
    return result.rowcount or 0



ARTWORK_DONE_STATUS_SQL = "('done','completed','已完成','已发送')"
IMAGE_BED_URL_RE = re.compile(
    r"^https?://([^/]+\.)?(superbed\.cc|imgdb\.cc|imgdb\.cn|imgdd\.cc|imgos\.cn)(/|$)",
    re.IGNORECASE,
)
_ensure_lock = threading.Lock()
_ensured_engines: set[str] = set()


def ensure_tables(engine: Engine) -> None:
    engine_key = f"{engine.url}:{id(engine)}"
    if engine_key in _ensured_engines:
        return
    with _ensure_lock:
        if engine_key in _ensured_engines:
            return
        _create_tables(engine)
        _ensured_engines.add(engine_key)


def _create_tables(engine: Engine) -> None:
    dialect = engine.dialect.name
    if dialect == "sqlite":
        group_sql = """
        CREATE TABLE IF NOT EXISTS listing_artwork_groups (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          group_type VARCHAR(20) NOT NULL,
          required_sets INTEGER NOT NULL DEFAULT 1,
          designer VARCHAR(160),
          developer VARCHAR(160),
          task_status VARCHAR(40) NOT NULL DEFAULT 'unassigned',
          completed_sets REAL NOT NULL DEFAULT 0,
          image_json TEXT,
          note TEXT,
          status VARCHAR(20) NOT NULL DEFAULT 'active',
          assigned_at DATETIME,
          completed_at DATETIME,
          created_by VARCHAR(160),
          updated_by VARCHAR(160),
          created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
        member_sql = """
        CREATE TABLE IF NOT EXISTS listing_artwork_group_members (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          group_id INTEGER NOT NULL,
          sku VARCHAR(160) NOT NULL,
          sort_order INTEGER NOT NULL DEFAULT 0,
          created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          UNIQUE(group_id, sku)
        )
        """
    else:
        group_sql = """
        CREATE TABLE IF NOT EXISTS listing_artwork_groups (
          id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
          group_type VARCHAR(20) NOT NULL COMMENT 'combo/variant',
          required_sets DECIMAL(12,3) NOT NULL DEFAULT 1,
          designer VARCHAR(160) NULL,
          developer VARCHAR(160) NULL,
          task_status VARCHAR(40) NOT NULL DEFAULT 'unassigned',
          completed_sets DECIMAL(12,3) NOT NULL DEFAULT 0,
          image_json JSON NULL,
          note TEXT NULL,
          status VARCHAR(20) NOT NULL DEFAULT 'active',
          assigned_at DATETIME NULL,
          completed_at DATETIME NULL,
          created_by VARCHAR(160) NULL,
          updated_by VARCHAR(160) NULL,
          created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
          PRIMARY KEY (id),
          KEY idx_lag_status (status, task_status),
          KEY idx_lag_designer (designer)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
        """
        member_sql = """
        CREATE TABLE IF NOT EXISTS listing_artwork_group_members (
          id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
          group_id BIGINT UNSIGNED NOT NULL,
          sku VARCHAR(160) NOT NULL,
          sort_order INT NOT NULL DEFAULT 0,
          created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY (id),
          UNIQUE KEY uk_lagm_group_sku (group_id, sku),
          KEY idx_lagm_sku (sku),
          CONSTRAINT fk_lagm_group FOREIGN KEY (group_id)
            REFERENCES listing_artwork_groups(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
        """
    with engine.begin() as conn:
        conn.execute(text(group_sql))
        conn.execute(text(member_sql))


def _normalize_skus(skus: Iterable[Any]) -> List[str]:
    seen: set[str] = set()
    values: List[str] = []
    for raw in skus or []:
        sku = str(raw or "").strip()
        if sku and sku not in seen:
            seen.add(sku)
            values.append(sku)
    return values


def _validate(group_type: str, required_sets: Any, skus: Sequence[str], *,
              allow_unestimated: bool = False) -> tuple[str, int]:
    kind = str(group_type or "").strip().lower()
    if kind not in GROUP_TYPES:
        raise ValueError("groupType 必须是 combo、variant 或 variant_shared")
    try:
        sets = float(required_sets)
    except (TypeError, ValueError) as exc:
        raise ValueError("requiredSets 必须是 0.25–99(可填 0.25 的倍数)") from exc
    if (isinstance(required_sets, bool) or not math.isfinite(sets)
            or not (0.25 <= sets <= 99 or (allow_unestimated and sets == 0))
            or sets * 4 != int(sets * 4)):
        raise ValueError("requiredSets 必须是 0.25–99(可填 0.25 的倍数)")
    sets = int(sets) if sets == int(sets) else sets
    if len(skus) < 2:
        raise ValueError("一个关联至少需要 2 个 SKU")
    if len(skus) > 100:
        raise ValueError("一个关联最多允许 100 个 SKU")
    return kind, sets


def _decode_images(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(item) for item in value if str(item or "").strip()]
    if not value:
        return []
    try:
        parsed = json.loads(str(value))
    except (TypeError, ValueError):
        return []
    return [str(item) for item in parsed] if isinstance(parsed, list) else []


def _merge_image_urls(*groups: Iterable[Any]) -> List[str]:
    seen: set[str] = set()
    result: List[str] = []
    for group in groups:
        for raw in group or []:
            url = str(raw or "").strip()
            if not url or url in seen:
                continue
            seen.add(url)
            result.append(url)
    return result


def _is_image_bed_url(value: Any) -> bool:
    url = str(value or "").strip()
    from listing.services.image_cos import is_cos_url
    return bool(IMAGE_BED_URL_RE.search(url)) or is_local_product_url(url) or is_cos_url(url)


def _fetch_group_member_artwork_images(conn, group_ids: Sequence[int]) -> Dict[int, List[str]]:
    ids = [int(item) for item in group_ids or [] if item]
    if not ids:
        return {}
    if not inspect(conn).has_table(LISTING_PRODUCT_IMAGES_TABLE):
        return {}
    sql = text(
        f"""
        SELECT gm.group_id, pi.image_url
        FROM listing_artwork_group_members gm
        JOIN {LISTING_PRODUCT_IMAGES_TABLE} pi ON pi.sku = gm.sku
        WHERE gm.group_id IN :group_ids
          AND pi.image_type = 'artwork'
          AND COALESCE(pi.status, 'success') = 'success'
          AND pi.image_url IS NOT NULL
          AND LENGTH(TRIM(pi.image_url)) > 0
        ORDER BY gm.group_id, gm.sort_order, pi.sort_order, pi.file_name, pi.id
        """
    ).bindparams(bindparam("group_ids", expanding=True))
    grouped: Dict[int, List[str]] = {}
    for row in conn.execute(sql, {"group_ids": ids}).mappings().all():
        url = str(row.get("image_url") or "").strip()
        if not _is_image_bed_url(url):
            continue
        grouped.setdefault(int(row["group_id"]), []).append(url)
    return {group_id: _merge_image_urls(urls) for group_id, urls in grouped.items()}


def _member_revision_completed_sets_sql(task_alias: str = "t", master_alias: Optional[str] = "m") -> str:
    """Physical completion for revisions, including untouched merged-upload members."""
    own = f"COALESCE({task_alias}.completed_sets, "
    if master_alias:
        own += f"{master_alias}.image_completed_sets, "
    own += "0)"
    return (
        f"CASE WHEN {own} > 0 THEN {own} "
        f"WHEN JSON_EXTRACT({task_alias}.source_json, '$.revision_physical_base_sets') IS NOT NULL "
        f"THEN CAST(JSON_EXTRACT({task_alias}.source_json, '$.revision_physical_base_sets') AS DECIMAL(12,3)) "
        f"ELSE COALESCE((SELECT MAX(g_phys.completed_sets) "
        f"FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gm_phys "
        f"JOIN {LISTING_ARTWORK_GROUPS_TABLE} g_phys ON g_phys.id = gm_phys.group_id "
        f"WHERE gm_phys.sku = {task_alias}.sku AND g_phys.status = 'active' "
        f"AND (g_phys.task_status = 'done' OR g_phys.completed_at IS NOT NULL)), {own}) END"
    )


def capture_revision_physical_baselines(
    conn, skus: Sequence[str], *, physical_limits: Optional[Dict[str, float]] = None,
) -> int:
    """Freeze zero-count peers' physical base, optionally capped by known per-SKU demand."""
    values = _normalize_skus(skus)
    if not values:
        return 0
    dialect = getattr(conn, "dialect", None)
    lock = "FOR UPDATE" if dialect is not None and dialect.name == "mysql" else ""
    query = text(f"""
        SELECT t.sku, {_member_revision_completed_sets_sql()} AS completed_sets
        FROM {LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        WHERE COALESCE(t.completed_sets, m.image_completed_sets, 0) = 0
          AND JSON_EXTRACT(t.source_json, '$.revision_physical_base_sets') IS NULL
          AND t.sku IN (
              SELECT peers.sku FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} peers
              JOIN {LISTING_ARTWORK_GROUPS_TABLE} g ON g.id = peers.group_id
              JOIN {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} requested ON requested.group_id = g.id
              WHERE g.status = 'active' AND requested.sku IN :skus
                AND (g.task_status = 'done' OR g.completed_at IS NOT NULL)
          )
        ORDER BY t.sku {lock}
    """).bindparams(bindparam("skus", expanding=True))
    rows = conn.execute(query, {"skus": values}).mappings().all()
    updated = 0
    for row in rows:
        completed_sets = float(row["completed_sets"] or 0)
        if completed_sets <= 0:
            continue
        independent_json = ""
        if physical_limits is not None and row["sku"] in physical_limits:
            completed_sets = min(completed_sets, physical_limits[row["sku"]])
            independent_json = ", '$.revision_physical_base_independent', 1"
        updated += conn.execute(text(f"""
            UPDATE {LISTING_ARTWORK_TASKS_TABLE}
            SET source_json = JSON_SET(COALESCE(source_json, JSON_OBJECT()),
                                       '$.revision_physical_base_sets', :sets{independent_json})
            WHERE sku = :sku AND JSON_EXTRACT(source_json, '$.revision_physical_base_sets') IS NULL
        """), {"sku": row["sku"], "sets": completed_sets}).rowcount
    return updated


def _fetch_member_revision_completed_sets(conn, skus: Sequence[str]) -> Dict[str, float]:
    has_master = inspect(conn).has_table(LISTING_PRODUCT_MASTER_TABLE)
    source = f"{LISTING_ARTWORK_TASKS_TABLE} t"
    if has_master:
        source += f" LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku"
    completed = _member_revision_completed_sets_sql(master_alias="m" if has_master else None)
    sql = text(f"SELECT t.sku, {completed} AS sets FROM {source} WHERE t.sku IN :sk").bindparams(
        bindparam("sk", expanding=True),
    )
    return {str(row["sku"]): float(row["sets"]) for row in conn.execute(sql, {"sk": list(skus)}).mappings()}


def _fetch_member_revision_pending_sets(conn, skus: Sequence[str]) -> Dict[str, float]:
    """Only explicit reopened demand vetoes historical completion evidence."""
    values = _normalize_skus(skus)
    if not values or not inspect(conn).has_table(LISTING_ARTWORK_TASKS_TABLE):
        return {}
    if inspect(conn).has_table(LISTING_PRODUCT_MASTER_TABLE):
        source = (
            f"{LISTING_ARTWORK_TASKS_TABLE} t LEFT JOIN "
            f"{LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku"
        )
        status = "COALESCE(t.task_status, m.artwork_status, '')"
        required = "COALESCE(t.required_sets, m.artwork_required_sets, 0)"
        completed = "COALESCE(t.completed_sets, m.image_completed_sets, 0)"
    else:
        source = f"{LISTING_ARTWORK_TASKS_TABLE} t"
        status = "t.task_status"
        required = "COALESCE(t.required_sets, 0)"
        completed = "COALESCE(t.completed_sets, 0)"
    sql = text(
        f"SELECT t.sku, {required} AS required_sets, {completed} AS completed_sets "
        f"FROM {source} WHERE t.sku IN :sk AND {status} = 'revision_pending'"
    ).bindparams(bindparam("sk", expanding=True))
    rows = conn.execute(sql, {"sk": values}).mappings().all()
    zero_members = [str(row["sku"]) for row in rows if float(row["completed_sets"]) == 0]
    physical = {}
    if zero_members and inspect(conn).has_table(LISTING_ARTWORK_GROUPS_TABLE):
        physical = _fetch_member_revision_completed_sets(conn, zero_members)
    return {
        str(row["sku"]): max(0.0, float(row["required_sets"]) - physical.get(
            str(row["sku"]), float(row["completed_sets"]),
        ))
        for row in rows
    }


def _fetch_member_done_skus(conn, skus: Sequence[str]) -> set[str]:
    """成员 SKU 的真实出图完成集合,口径与 queries._artwork_done_state_expr 对齐。

    组卡的「已出图」不能只看 listing_artwork_groups.task_status —— 按单 SKU
    上传(分开传图 / 组创建前已画好)只回写了 listing_artwork_tasks + 图片表,
    组行 task_status 仍停在 assigned。这里按成员的真实证据判定:
    任务/主表有 image_uploaded_at/completed_at/done 状态,或 listing_product_images
    有图床 artwork 图。
    """
    values = _normalize_skus(skus)
    if not values:
        return set()
    done: set[str] = set()
    has_tasks = inspect(conn).has_table(LISTING_ARTWORK_TASKS_TABLE)
    has_master = inspect(conn).has_table(LISTING_PRODUCT_MASTER_TABLE)
    if has_tasks and has_master:
        task_sql = text(
            f"""
            SELECT t.sku
            FROM {LISTING_ARTWORK_TASKS_TABLE} t
            LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
            WHERE t.sku IN :sk
              AND (
                COALESCE(t.image_uploaded_at, m.image_uploaded_at) IS NOT NULL
                OR t.completed_at IS NOT NULL
                OR COALESCE(t.task_status, m.artwork_status) IN {ARTWORK_DONE_STATUS_SQL}
              )
            """
        ).bindparams(bindparam("sk", expanding=True))
        for row in conn.execute(task_sql, {"sk": values}):
            done.add(str(row[0]))
    elif has_tasks:
        task_sql = text(
            f"""
            SELECT t.sku
            FROM {LISTING_ARTWORK_TASKS_TABLE} t
            WHERE t.sku IN :sk
              AND (
                t.image_uploaded_at IS NOT NULL
                OR t.completed_at IS NOT NULL
                OR t.task_status IN {ARTWORK_DONE_STATUS_SQL}
              )
            """
        ).bindparams(bindparam("sk", expanding=True))
        for row in conn.execute(task_sql, {"sk": values}):
            done.add(str(row[0]))
    elif has_master:
        master_sql = text(
            f"""
            SELECT m.sku
            FROM {LISTING_PRODUCT_MASTER_TABLE} m
            WHERE m.sku IN :sk
              AND (
                m.image_uploaded_at IS NOT NULL
                OR m.artwork_status IN {ARTWORK_DONE_STATUS_SQL}
              )
            """
        ).bindparams(bindparam("sk", expanding=True))
        for row in conn.execute(master_sql, {"sk": values}):
            done.add(str(row[0]))
    remaining = [sku for sku in values if sku not in done]
    if remaining and inspect(conn).has_table(LISTING_PRODUCT_IMAGES_TABLE):
        img_sql = text(
            f"""
            SELECT DISTINCT sku, image_url
            FROM {LISTING_PRODUCT_IMAGES_TABLE}
            WHERE sku IN :sk AND image_type = 'artwork'
              AND COALESCE(status, 'success') = 'success'
              AND image_url IS NOT NULL AND LENGTH(TRIM(image_url)) > 0
            """
        ).bindparams(bindparam("sk", expanding=True))
        for row in conn.execute(img_sql, {"sk": remaining}).mappings().all():
            if _is_image_bed_url(row.get("image_url")):
                done.add(str(row.get("sku")))
    return done.difference(_fetch_member_revision_pending_sets(conn, values))


def _fetch_member_required_sets(conn, skus: Sequence[str]) -> Dict[str, float]:
    """See the collaboration README for environment and data scope."""
    values = _normalize_skus(skus)
    if not values:
        return {}
    sql = text(
        f"""
        SELECT m.sku AS sku,
               COALESCE(t.required_sets, m.artwork_required_sets) AS sets
        FROM {LISTING_PRODUCT_MASTER_TABLE} m
        LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON t.sku = m.sku
        WHERE m.sku IN :sk
        """
    ).bindparams(bindparam("sk", expanding=True))
    out: Dict[str, float] = {}
    for row in conn.execute(sql, {"sk": values}).mappings().all():
        if row["sets"] is None:
            continue                    
        try:
            out[str(row["sku"])] = float(row["sets"])
        except (TypeError, ValueError):
            continue
    return out


def _fetch_member_completed_sets(conn, skus: Sequence[str]) -> Dict[str, float]:
    """See the collaboration README for environment and data scope."""
    values = _normalize_skus(skus)
    if not values:
        return {}
    sql = text(
        f"""
        SELECT t.sku AS sku,
               COALESCE(t.completed_sets, m.image_completed_sets, 0) AS sets
        FROM {LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        WHERE t.sku IN :sk
        """
    ).bindparams(bindparam("sk", expanding=True))
    out: Dict[str, float] = {}
    for row in conn.execute(sql, {"sk": values}).mappings().all():
        try:
            out[str(row["sku"])] = float(row["sets"] or 0)
        except (TypeError, ValueError):
            out[str(row["sku"])] = 0.0
    return out


def group_done_from_members(group_row: Dict[str, Any], member_skus: Sequence[str], done_skus: set[str]) -> bool:
    """组「已出图」判定:组行已 done,或全部成员都有真实完成证据(用户口径:全员完成才算)。"""
    if group_row.get("isRevisionPending"):
        return False
    if str(group_row.get("task_status") or group_row.get("taskStatus") or "") == "done":
        return True
    members = [str(sku) for sku in (member_skus or []) if str(sku or "").strip()]
    return bool(members) and all(sku in done_skus for sku in members)


def _mark_groups_done_if_complete(conn, group_ids: Sequence[int], *, operator: str = "system-sync") -> int:
    """对给定关联组:若全部成员已完成且组行尚未 done,则回写组行为 done(幂等)。"""
    ids = [int(g) for g in group_ids or [] if int(g or 0) > 0]
    if not ids:
        return 0
    members_by_group = _members_for_group_ids(conn, ids)
    all_member_skus = sorted({sku for skus in members_by_group.values() for sku in skus})
    if not all_member_skus:
        return 0
    done_skus = _fetch_member_done_skus(conn, all_member_skus)
    member_images = _fetch_group_member_artwork_images(conn, ids)
    updated = 0
    for gid in ids:
        members = members_by_group.get(gid) or []
        if not members or not all(sku in done_skus for sku in members):
            continue
        images = member_images.get(gid) or []
        conn.execute(
            text(
                """
                UPDATE listing_artwork_groups
                SET task_status = 'done',
                    completed_at = COALESCE(completed_at, CURRENT_TIMESTAMP),
                    completed_sets = CASE WHEN completed_sets > 0 THEN completed_sets ELSE required_sets END,
                    image_json = CASE WHEN :has_img THEN :image_json ELSE image_json END,
                    updated_by = :operator, updated_at = CURRENT_TIMESTAMP
                WHERE id = :gid AND status = 'active' AND task_status <> 'done'
                """
            ),
            {
                "has_img": bool(images),
                "image_json": json.dumps(images, ensure_ascii=False),
                "operator": (operator or "").strip() or None,
                "gid": gid,
            },
        )
        updated += 1
    return updated


def sync_group_completion_for_skus(
    engine: Engine, skus: Sequence[str], *, operator: str = "system-sync",
    revision_delta: Optional[float] = None,
    connection: Optional[Connection] = None,
) -> int:
    """Sync member completion, optionally adding one standalone revision increment.

    Pass revision_delta once per successful standalone revision upload, after
    capturing its pre-upload baselines. Initial uploads omit it. The increment
    applies once per affected active group, regardless of its stored done status.
    A supplied connection owns the transaction and must have tables initialized.
    """
    values = _normalize_skus(skus)
    if not values:
        return 0
    delta = max(0.0, float(revision_delta or 0))
    if connection is None:
        ensure_tables(engine)
    with nullcontext(connection) if connection is not None else engine.begin() as conn:
        group_rows = _active_group_rows_for_skus(conn, values)
        incremented = 0
        if delta > 0 and group_rows:
            affected_ids = sorted({int(row["id"]) for row in group_rows})
            incremented = conn.execute(text("""
                UPDATE listing_artwork_groups
                SET completed_sets = COALESCE(completed_sets, 0) + :delta,
                    updated_by = :operator, updated_at = CURRENT_TIMESTAMP
                WHERE id IN :ids AND status = 'active'
            """).bindparams(bindparam("ids", expanding=True)), {
                "ids": affected_ids, "delta": delta, "operator": (operator or "").strip() or None,
            }).rowcount
        ids = [int(r["id"]) for r in group_rows if str(r.get("task_status") or "") != "done"]
        completed = _mark_groups_done_if_complete(conn, ids, operator=operator)
        return incremented if delta > 0 else completed


def backfill_group_completion(engine: Engine, *, operator: str = "backfill", dry_run: bool = False) -> Dict[str, Any]:
    """一次性回填:把所有「成员全部完成、组行却非 done」的活跃组修正为 done。

    dry_run=True 只统计将被修正的组,不写库。
    """
    ensure_tables(engine)
    with engine.begin() as conn:
        rows = conn.execute(
            text(
                "SELECT id FROM listing_artwork_groups "
                "WHERE status = 'active' AND task_status <> 'done' ORDER BY id"
            )
        ).all()
        ids = [int(r[0]) for r in rows]
        if not ids:
            return {"candidates": 0, "updated": 0, "groupIds": []}
        members_by_group = _members_for_group_ids(conn, ids)
        all_member_skus = sorted({sku for skus in members_by_group.values() for sku in skus})
        done_skus = _fetch_member_done_skus(conn, all_member_skus)
        complete_ids = [
            gid for gid in ids
            if (members_by_group.get(gid) or [])
            and all(sku in done_skus for sku in members_by_group[gid])
        ]
        if dry_run:
            return {"candidates": len(ids), "updated": 0, "wouldUpdate": len(complete_ids), "groupIds": complete_ids}
        updated = _mark_groups_done_if_complete(conn, complete_ids, operator=operator)
        return {"candidates": len(ids), "updated": updated, "groupIds": complete_ids}


def _parse_json_field(value: Any) -> Any:
    if value is None or value == "":
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value))
    except (TypeError, ValueError):
        return None


def _clean_url(value: Any) -> Optional[str]:
    text_value = str(value or "").strip()
    if not text_value:
        return None
    lower_value = text_value.lower()
    if lower_value.startswith(("http://", "https://")):
        return text_value
    if re.match(
        r"^(detail\.1688\.com|itemcdn\.tmall\.com|cbu\d*\.alicdn\.com|www\.amazon\.|amazon\.)(/|$)",
        lower_value,
    ):
        return "https://" + text_value.lstrip("/")
    return None


def _unique_links(items: Iterable[Dict[str, Any]]) -> List[Dict[str, str]]:
    result: List[Dict[str, str]] = []
    seen: set[str] = set()
    for item in items or []:
        url = _clean_url(item.get("url"))
        if not url or url in seen:
            continue
        seen.add(url)
        result.append({"label": str(item.get("label") or "链接"), "url": url})
    return result


def _primary_supplier_from_quote(supplier_quote: Any, fallback_name: Any = "") -> Dict[str, Any]:
    quotes = _parse_json_field(supplier_quote)
    if isinstance(quotes, dict):
        for key in ("data", "items", "list", "records", "supplier_quotes", "supplierQuotes"):
            nested = quotes.get(key)
            if isinstance(nested, list):
                quotes = nested
                break
        else:
            quotes = [quotes]
    if not isinstance(quotes, list):
        quotes = []
    quotes = [q for q in quotes if isinstance(q, dict)]
    if quotes:
        primary = next(
            (
                q for q in quotes
                if str(q.get("is_primary") or q.get("isPrimary") or q.get("primary") or "").lower()
                in {"1", "true", "yes"}
            ),
            quotes[0],
        )
        urls: List[Any] = []
        for key in (
            "supplier_product_url",
            "supplierProductUrl",
            "supplier_product_urls",
            "supplierProductUrls",
            "product_url",
            "productUrl",
            "productUrls",
            "offer_url",
            "offerUrl",
            "detail_url",
            "detailUrl",
            "url",
            "link",
            "links",
        ):
            raw_urls = primary.get(key)
            if isinstance(raw_urls, list):
                urls.extend(raw_urls)
            elif raw_urls:
                urls.append(raw_urls)
        return {
            "supplierName": (
                primary.get("supplier_name")
                or primary.get("supplierName")
                or primary.get("company_name")
                or primary.get("companyName")
                or primary.get("name")
                or str(fallback_name or "").strip()
            ),
            "productUrls": [_clean_url(url) for url in urls if _clean_url(url)],
            "remark": (
                primary.get("remark")
                or primary.get("quote_remark")
                or primary.get("quoteRemark")
                or primary.get("purchase_remark")
                or primary.get("purchaseRemark")
                or primary.get("note")
                or ""
            ),
        }
    if str(fallback_name or "").strip():
        return {"supplierName": str(fallback_name).strip(), "productUrls": [], "remark": ""}
    return {}


def _first_text(*values: Any) -> Optional[str]:
    for value in values:
        if value is None:
            continue
        text_value = str(value).strip()
        if text_value:
            return text_value
    return None


def _material_names_mismatch(fs_name: Any, auth_name: Any) -> bool:
    """飞书原始品名 vs 领星/master 品名 疑似错位(复用 queries 的判定,局部 import 避免循环)。"""
    from listing.queries import product_names_mismatch
    return product_names_mismatch(fs_name, auth_name)


def _product_artwork_brief(product: Dict[str, Any], *, group_note: Any = None) -> Dict[str, Any]:
    supplier = _primary_supplier_from_quote(
        product.get("supplier_quote"),
        product.get("supplier_name"),
    )
    supplier_links: List[Dict[str, Any]] = [
        {"label": "采购链接", "url": product.get("purchase_url")},
        {"label": "供应商链接", "url": product.get("supplier_url1")},
    ]
    for index, url in enumerate(supplier.get("productUrls") or [], start=1):
        supplier_links.append({"label": f"供应商商品链接 {index}", "url": url})
    amazon_links = [
        {"label": "亚马逊竞品 1", "url": product.get("amazon_ref1")},
        {"label": "亚马逊竞品 2", "url": product.get("amazon_ref2")},
        {"label": "亚马逊竞品 3", "url": product.get("amazon_ref3")},
    ]
    return {
        "supplierName": supplier.get("supplierName") or product.get("supplier_name"),
        "supplierLinks": _unique_links(supplier_links),
        "amazonLinks": _unique_links(amazon_links),
        "competitorAsin": _first_text(product.get("competitor_asin")),
        
        
        "purchaseNotes": _first_text(
            product.get("purchase_remark"),
            product.get("purchase_notes"),
            supplier.get("remark"),
        ),
        "artworkNote": _first_text(group_note),
        
        "materialMismatch": _material_names_mismatch(
            product.get("fs_raw_product_name"), product.get("product_name")),
    }


def _merge_briefs(members: Sequence[Dict[str, Any]], *, group_note: Any = None) -> Dict[str, Any]:
    supplier_links: List[Dict[str, Any]] = []
    amazon_links: List[Dict[str, Any]] = []
    notes: List[str] = []
    seen_notes: set[str] = set()
    supplier_name = None
    competitor_asin = None
    for member in members:
        supplier_name = supplier_name or member.get("supplierName")
        competitor_asin = competitor_asin or member.get("competitorAsin")
        supplier_links.extend(member.get("supplierLinks") or [])
        amazon_links.extend(member.get("amazonLinks") or [])
        note = _first_text(member.get("purchaseNotes"))
        if note and note not in seen_notes:
            seen_notes.add(note)
            notes.append(note)
    return {
        "supplierName": supplier_name,
        "supplierLinks": _unique_links(supplier_links),
        "amazonLinks": _unique_links(amazon_links),
        "competitorAsin": competitor_asin,
        "purchaseNotes": "\n".join(notes) if notes else None,
        "artworkNote": _first_text(group_note),
        "materialMismatch": any(bool(m.get("materialMismatch")) for m in members),
    }


def _group_dict(row: Dict[str, Any], members: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "groupId": int(row["id"]),
        "groupType": row.get("group_type"),
        "groupLabel": GROUP_LABELS.get(row.get("group_type"), row.get("group_type") or ""),
        "requiredSets": sets_num(row.get("required_sets"), default=0),
        "artworkWorkload": group_workload_from_members(members, row.get("required_sets")),
        "designer": row.get("designer"),
        "developer": row.get("developer"),
        "taskStatus": row.get("task_status") or "unassigned",
        "completedSets": float(row.get("completed_sets") or 0),
        "images": _decode_images(row.get("image_json")),
        "note": row.get("note"),
        "status": row.get("status") or "active",
        "assignedAt": str(row.get("assigned_at") or "") or None,
        "completedAt": str(row.get("completed_at") or "") or None,
        "createdAt": str(row.get("created_at") or "") or None,
        "updatedAt": str(row.get("updated_at") or "") or None,
        "members": members,
        "skus": [item["sku"] for item in members],
        "skuCount": len(members),
    }


def group_workload_from_members(members, actual_sets=None, *, strict=False):
    """A group has one rate; member quantities never determine its stored total."""
    snapshots = [member.get("artworkWorkload") for member in members]
    if not any(snapshots):
        return None
    fields = ("version", "deliverableType", "businessLine", "factor")
    first = next(snapshot for snapshot in snapshots if snapshot)
    consistent = all(snapshot and all(snapshot.get(key) == first.get(key) for key in fields)
                     for snapshot in snapshots)
    consistent = consistent and all(
        not member.get("sku") or snapshot.get("businessLine") == biz_line_of(member["sku"])
        for member, snapshot in zip(members, snapshots))
    if not consistent:
        if strict:
            raise ValueError("关联组必须使用同一业务线和作图类型，请先统一所有成员")
        return None
    return workload.public_workload({"artwork_workload": {key: first.get(key) for key in fields}}, actual_sets)


def _fetch_member_workloads(conn, skus):
    values = _normalize_skus(skus)
    inspector = inspect(conn)
    if not values or not inspector.has_table(LISTING_ARTWORK_TASKS_TABLE):
        return {}
    if "source_json" not in {column["name"] for column in inspector.get_columns(LISTING_ARTWORK_TASKS_TABLE)}:
        return {}
    rows = conn.execute(text(
        f"SELECT sku, source_json FROM {LISTING_ARTWORK_TASKS_TABLE} WHERE sku IN :skus"
    ).bindparams(bindparam("skus", expanding=True)), {"skus": values}).mappings()
    return {row["sku"]: workload.workload_from_source(row["source_json"]) for row in rows}


def _active_group_rows_for_skus(conn, skus: Sequence[str]) -> List[Dict[str, Any]]:
    values = _normalize_skus(skus)
    if not values:
        return []
    sql = text(
        """
        SELECT g.*, x.overlap_count
        FROM listing_artwork_groups g
        JOIN (
            SELECT group_id, COUNT(*) AS overlap_count
            FROM listing_artwork_group_members
            WHERE sku IN :skus
            GROUP BY group_id
        ) x ON x.group_id = g.id
        WHERE g.status = 'active'
        ORDER BY x.overlap_count DESC, g.id ASC
        """
    ).bindparams(bindparam("skus", expanding=True))
    return [dict(row) for row in conn.execute(sql, {"skus": values}).mappings().all()]


def _members_for_group_ids(conn, group_ids: Sequence[int]) -> Dict[int, List[str]]:
    ids = [int(item) for item in group_ids if int(item or 0) > 0]
    if not ids:
        return {}
    sql = text(
        """
        SELECT group_id, sku
        FROM listing_artwork_group_members
        WHERE group_id IN :group_ids
        ORDER BY group_id, sort_order, id
        """
    ).bindparams(bindparam("group_ids", expanding=True))
    rows = conn.execute(sql, {"group_ids": ids}).mappings().all()
    result: Dict[int, List[str]] = {group_id: [] for group_id in ids}
    for row in rows:
        result.setdefault(int(row["group_id"]), []).append(str(row["sku"]))
    return result


def _replace_group_members(conn, group_id: int, members: Sequence[str]) -> None:
    conn.execute(
        text("DELETE FROM listing_artwork_group_members WHERE group_id = :group_id"),
        {"group_id": int(group_id)},
    )
    if not members:
        return
    conn.execute(
        text(
            """
            INSERT INTO listing_artwork_group_members (group_id, sku, sort_order)
            VALUES (:group_id, :sku, :sort_order)
            """
        ),
        [
            {"group_id": int(group_id), "sku": sku, "sort_order": index}
            for index, sku in enumerate(members)
        ],
    )


def _mark_group_deleted(conn, group_id: int, operator: str = "") -> None:
    conn.execute(
        text(
            """
            UPDATE listing_artwork_groups
            SET status = 'deleted', updated_by = :operator,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = :group_id
            """
        ),
        {"operator": operator.strip() or None, "group_id": int(group_id)},
    )


def _enforce_exclusive_membership(
    conn,
    *,
    target_group_id: int,
    members: Sequence[str],
    operator: str = "",
) -> None:
    target = set(_normalize_skus(members))
    if not target:
        return
    overlaps = [
        row for row in _active_group_rows_for_skus(conn, list(target))
        if int(row["id"]) != int(target_group_id)
    ]
    if not overlaps:
        return
    members_by_group = _members_for_group_ids(conn, [int(row["id"]) for row in overlaps])
    for row in overlaps:
        group_id = int(row["id"])
        remaining = [sku for sku in members_by_group.get(group_id, []) if sku not in target]
        if len(remaining) >= 2:
            _replace_group_members(conn, group_id, remaining)
            conn.execute(
                text(
                    """
                    UPDATE listing_artwork_groups
                    SET updated_by = :operator, updated_at = CURRENT_TIMESTAMP
                    WHERE id = :group_id
                    """
                ),
                {"operator": operator.strip() or None, "group_id": group_id},
            )
        else:
            _mark_group_deleted(conn, group_id, operator=operator)


def list_groups(
    engine: Engine,
    *,
    skus: Optional[Sequence[str]] = None,
    designer: str = "",
    include_deleted: bool = False,
    connection: Optional[Connection] = None,
) -> List[Dict[str, Any]]:
    if connection is None:
        ensure_tables(engine)
    conds = ["1=1"]
    params: Dict[str, Any] = {}
    if not include_deleted:
        conds.append("g.status = 'active'")
    if designer:
        conds.append("g.designer = :designer")
        params["designer"] = designer.strip()
    values = _normalize_skus(skus or [])
    if values:
        conds.append(
            "EXISTS (SELECT 1 FROM listing_artwork_group_members mx "
            "WHERE mx.group_id = g.id AND mx.sku IN :filter_skus)"
        )
        params["filter_skus"] = values
    sql = text(
        f"""
        SELECT g.*
        FROM listing_artwork_groups g
        WHERE {' AND '.join(conds)}
        ORDER BY g.id ASC
        """
    )
    if values:
        sql = sql.bindparams(bindparam("filter_skus", expanding=True))
    with nullcontext(connection) if connection is not None else engine.connect() as conn:
        rows = [dict(row) for row in conn.execute(sql, params).mappings().all()]
        if not rows:
            return []
        ids = [int(row["id"]) for row in rows]
        member_sql = text(
            """
            SELECT group_id, sku, sort_order
            FROM listing_artwork_group_members
            WHERE group_id IN :group_ids
            ORDER BY group_id, sort_order, id
            """
        ).bindparams(bindparam("group_ids", expanding=True))
        member_rows = conn.execute(member_sql, {"group_ids": ids}).mappings().all()
        member_skus = [m["sku"] for m in member_rows]
        pending_sets = _fetch_member_revision_pending_sets(conn, member_skus)
        required_sets = (_fetch_member_required_sets(conn, member_skus)
                         if inspect(conn).has_table(LISTING_PRODUCT_MASTER_TABLE)
                         and inspect(conn).has_table(LISTING_ARTWORK_TASKS_TABLE) else {})
        workloads = _fetch_member_workloads(conn, member_skus)
    members_by_group: Dict[int, List[Dict[str, Any]]] = {group_id: [] for group_id in ids}
    pending_group_ids = {int(row["id"]) for row in rows if not row.get("required_sets")}
    for member in member_rows:
        default_sets = 0 if int(member["group_id"]) in pending_group_ids else 1
        members_by_group[int(member["group_id"])].append(
            {
                "sku": member["sku"],
                "sortOrder": int(member.get("sort_order") or 0),
                "requiredSets": required_sets.get(member["sku"], default_sets),
                "artworkWorkload": workload.public_workload(
                    {"artwork_workload": workloads.get(member["sku"])}, required_sets.get(member["sku"], default_sets)),
                "isRevisionPending": member["sku"] in pending_sets,
                "pendingSets": pending_sets.get(member["sku"], 0.0),
            }
        )
    groups = [_group_dict(row, members_by_group[int(row["id"])]) for row in rows]
    for group in groups:
        group["isRevisionPending"] = any(m["isRevisionPending"] for m in group["members"])
        group["pendingSets"] = sum(m["pendingSets"] for m in group["members"])
    return groups


def get_group(
    engine: Engine, group_id: int, *, include_deleted: bool = False,
    connection: Optional[Connection] = None,
) -> Dict[str, Any]:
    groups = list_groups(engine, include_deleted=include_deleted, connection=connection)
    for group in groups:
        if group["id"] == int(group_id):
            return group
    raise LookupError(f"作图关联组 {group_id} 不存在")


def find_active_group_for_sku(engine: Engine, sku: str) -> Optional[Dict[str, Any]]:
    """该 SKU 所属的活跃组(get_group 形态);无则 None。"""
    clean = str(sku or "").strip()
    if not clean:
        return None
    with engine.connect() as conn:
        rows = _active_group_rows_for_skus(conn, [clean])
    if not rows:
        return None
    return get_group(engine, int(rows[0]["id"]))


_INVALID_DESIGNER_NAMES = {"未分配", "待分配", "不做", "先不做", "无"}


def _infer_member_designer(conn, members: Sequence[str]) -> Optional[str]:
    """成员一致归属:取成员当前美工(task 优先,fallback master),恰好一个非占位 designer 时返回,否则 None。"""
    vals = _normalize_skus(members)
    if not vals:
        return None
    has_tasks = inspect(conn).has_table(LISTING_ARTWORK_TASKS_TABLE)
    has_master = inspect(conn).has_table(LISTING_PRODUCT_MASTER_TABLE)
    if not has_tasks and not has_master:
        return None
    if has_tasks and has_master:
        sql = f"""
            SELECT DISTINCT d FROM (
              SELECT COALESCE(NULLIF(TRIM(t.designer), ''), NULLIF(TRIM(m.designer), '')) AS d
              FROM {LISTING_PRODUCT_MASTER_TABLE} m
              LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON t.sku = m.sku
              WHERE m.sku IN :skus
              UNION
              SELECT NULLIF(TRIM(t.designer), '') AS d
              FROM {LISTING_ARTWORK_TASKS_TABLE} t WHERE t.sku IN :skus
            ) x WHERE d IS NOT NULL
            """
    elif has_tasks:
        sql = f"""
            SELECT DISTINCT NULLIF(TRIM(t.designer), '') AS d
            FROM {LISTING_ARTWORK_TASKS_TABLE} t
            WHERE t.sku IN :skus
            """
    else:
        sql = f"""
            SELECT DISTINCT NULLIF(TRIM(m.designer), '') AS d
            FROM {LISTING_PRODUCT_MASTER_TABLE} m
            WHERE m.sku IN :skus
            """
    rows = conn.execute(
        text(sql).bindparams(bindparam("skus", expanding=True)),
        {"skus": vals},
    ).all()
    designers = {
        str(r[0]).strip() for r in rows
        if r[0] and str(r[0]).strip() and str(r[0]).strip() not in _INVALID_DESIGNER_NAMES
    }
    return designers.pop() if len(designers) == 1 else None


def _inherit_group_designer(conn, group_id: int, members: Sequence[str]) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    cur = conn.execute(
        text("SELECT designer FROM listing_artwork_groups WHERE id = :id AND status = 'active'"),
        {"id": int(group_id)},
    ).scalar()
    if str(cur or "").strip():
        return None  
    inferred = _infer_member_designer(conn, members)
    if not inferred:
        return None  
    conn.execute(
        text(
            """
            UPDATE listing_artwork_groups
            SET designer = :d,
                task_status = CASE WHEN task_status = 'done' THEN task_status ELSE 'assigned' END,
                assigned_at = COALESCE(assigned_at, CURRENT_TIMESTAMP),
                updated_at = CURRENT_TIMESTAMP
            WHERE id = :id AND status = 'active'
            """
        ),
        {"d": inferred, "id": int(group_id)},
    )
    _sync_member_designers(conn, int(group_id), inferred)
    return inferred


def backfill_group_designers(engine: Engine, *, operator: str = "backfill", dry_run: bool = False) -> Dict[str, Any]:
    """存量回填:活跃、未 done、无归属、但成员归属一致的关联组 → 继承该美工(修复"关联后产品在美工端消失")。"""
    ensure_tables(engine)
    with engine.begin() as conn:
        rows = conn.execute(
            text(
                "SELECT id FROM listing_artwork_groups "
                "WHERE status = 'active' AND task_status <> 'done' "
                "AND (designer IS NULL OR TRIM(designer) = '') ORDER BY id"
            )
        ).all()
        ids = [int(r[0]) for r in rows]
        members_by_group = _members_for_group_ids(conn, ids) if ids else {}
        fixed: List[Dict[str, Any]] = []
        for gid in ids:
            mem = members_by_group.get(gid) or []
            if not mem:
                continue
            if dry_run:
                d = _infer_member_designer(conn, mem)
            else:
                d = _inherit_group_designer(conn, gid, mem)
            if d:
                fixed.append({"groupId": gid, "designer": d, "members": mem})
    return {"candidates": len(ids), "fixedCount": len(fixed), "fixed": fixed}


def _sync_member_designers(conn, group_id: int, designer: str) -> int:
    """把组 designer 回写到成员 SKU 的 task.designer(仅填空,不覆盖已独立分派的成员)。
    合并传图只写组行 designer、成员 task.designer 为空 → 看板/我的产出按 t.designer 统计会漏掉这些套数;
    回写后看板/我的产出/quota 一致计入。不会与 quota 合并传图加性重复:quota 的 NOT EXISTS 判据
    会因成员已有有效 designer 而跳过组级补加,改走 tasks 计数,总数不变。"""
    gd = str(designer or "").strip()
    if not gd or int(group_id or 0) <= 0:
        return 0
    if not inspect(conn).has_table(LISTING_ARTWORK_TASKS_TABLE):
        return 0
    rows = conn.execute(
        text("SELECT sku FROM listing_artwork_group_members WHERE group_id = :gid"),
        {"gid": int(group_id)},
    ).all()
    skus = [str(r[0]) for r in rows if r and r[0]]
    if not skus:
        return 0
    res = conn.execute(
        text(
            f"UPDATE {LISTING_ARTWORK_TASKS_TABLE} SET designer = :gd, updated_at = NOW() "
            f"WHERE sku IN :skus AND (designer IS NULL OR TRIM(designer) = '')"
        ).bindparams(bindparam("skus", expanding=True)),
        {"gd": gd, "skus": skus},
    )
    
    
    
    
    
    
    
    
    
    
    conn.execute(
        text(
            f"UPDATE {LISTING_ARTWORK_TASKS_TABLE} t "
            f"JOIN {LISTING_ARTWORK_GROUPS_TABLE} g ON g.id = :gid "
            f"SET t.assigned_at = COALESCE(t.assigned_at, g.assigned_at, NOW()) "
            f"WHERE t.sku IN :skus AND t.assigned_at IS NULL"
        ).bindparams(bindparam("skus", expanding=True)),
        {"gid": int(group_id), "skus": skus},
    )
    return res.rowcount or 0


def backfill_member_designers(engine: Engine, *, dry_run: bool = False) -> Dict[str, Any]:
    """存量回填:活跃且有 designer 的关联组,把组 designer 写到成员空 designer 的 task 上
    (修复合并传图完成不计入美工今日/本月套数)。"""
    ensure_tables(engine)
    with engine.begin() as conn:
        groups = conn.execute(
            text("SELECT id, designer FROM listing_artwork_groups "
                 "WHERE status='active' AND TRIM(COALESCE(designer,'')) <> ''")
        ).all()
        total = 0
        touched = 0
        for gid, gd in groups:
            if dry_run:
                continue
            n = _sync_member_designers(conn, int(gid), str(gd))
            total += n
            if n:
                touched += 1
    return {"groups": len(groups), "groupsTouched": touched, "membersFilled": total}


def create_group(
    engine: Engine,
    *,
    group_type: str,
    required_sets: Any,
    skus: Sequence[str],
    operator: str = "",
    developer: str = "",
    note: str = "",
    connection: Optional[Connection] = None,
    allow_unestimated: bool = False,
) -> Dict[str, Any]:
    if connection is None:
        ensure_tables(engine)
    members = _normalize_skus(skus)
    kind, sets = _validate(group_type, required_sets, members, allow_unestimated=allow_unestimated)
    with nullcontext(connection) if connection is not None else engine.begin() as conn:
        overlaps = _active_group_rows_for_skus(conn, members)
        operator_value = operator.strip() or None
        developer_value = developer.strip() or None
        note_value = note.strip() or None
        if overlaps:
            group_id = int(overlaps[0]["id"])
            conn.execute(
                text(
                    """
                    UPDATE listing_artwork_groups
                    SET group_type = :kind,
                        required_sets = :sets,
                        developer = CASE
                            WHEN :developer IS NULL THEN developer ELSE :developer
                        END,
                        note = :note,
                        updated_by = :operator,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = :group_id AND status = 'active'
                    """
                ),
                {
                    "kind": kind,
                    "sets": sets,
                    "developer": developer_value,
                    "note": note_value,
                    "operator": operator_value,
                    "group_id": group_id,
                },
            )
            _replace_group_members(conn, group_id, members)
            _enforce_exclusive_membership(
                conn,
                target_group_id=group_id,
                members=members,
                operator=operator,
            )
        else:
            result = conn.execute(
                text(
                    """
                    INSERT INTO listing_artwork_groups
                      (group_type, required_sets, developer, note, created_by, updated_by)
                    VALUES (:kind, :sets, :developer, :note, :operator, :operator)
                    """
                ),
                {
                    "kind": kind,
                    "sets": sets,
                    "developer": developer_value,
                    "note": note_value,
                    "operator": operator_value,
                },
            )
            group_id = int(result.lastrowid)
            _replace_group_members(conn, group_id, members)
        _inherit_group_designer(conn, group_id, members)
        _mark_groups_done_if_complete(conn, [group_id], operator=operator)
    return get_group(engine, group_id, connection=connection)


def update_group(
    engine: Engine,
    group_id: int,
    *,
    group_type: str,
    required_sets: Any,
    skus: Sequence[str],
    operator: str = "",
    note: str = "",
    connection: Optional[Connection] = None,
    allow_unestimated: bool = False,
) -> Dict[str, Any]:
    current = get_group(engine, group_id, connection=connection)
    members = _normalize_skus(skus)
    kind, sets = _validate(group_type, required_sets, members, allow_unestimated=allow_unestimated)
    with nullcontext(connection) if connection is not None else engine.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE listing_artwork_groups
                SET group_type = :kind, required_sets = :sets, note = :note,
                    updated_by = :operator, updated_at = CURRENT_TIMESTAMP
                WHERE id = :group_id AND status = 'active'
                """
            ),
            {
                "kind": kind,
                "sets": sets,
                "note": note.strip() or None,
                "operator": operator.strip() or None,
                "group_id": int(group_id),
            },
        )
        _replace_group_members(conn, int(group_id), members)
        _enforce_exclusive_membership(
            conn,
            target_group_id=int(group_id),
            members=members,
            operator=operator,
        )
        _inherit_group_designer(conn, int(group_id), members)
        _mark_groups_done_if_complete(conn, [int(group_id)], operator=operator)
    return get_group(engine, int(current["id"]), connection=connection)


def delete_group(engine: Engine, group_id: int, *, operator: str = "") -> Dict[str, Any]:
    current = get_group(engine, group_id)
    with engine.begin() as conn:
        _mark_group_deleted(conn, int(group_id), operator=operator)
    return {**current, "status": "deleted"}


def grouped_skus(engine: Engine, skus: Optional[Sequence[str]] = None) -> set[str]:
    """Suppress member cards when an assigned group replaces them; keep mixed groups intact."""
    return {
        member["sku"]
        for group in list_groups(engine, skus=skus)
        if ((group.get("designer") or "").strip()
            and group["designer"].strip() not in _INVALID_DESIGNER_NAMES)
        or biz_line_of_skus(member["sku"] for member in group["members"]) == "mixed"
        for member in group["members"]
    }


def build_assignment_tasks(
    engine: Engine, rows: Sequence[Dict[str, Any]], *,
    context_rows: Optional[Sequence[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    row_by_sku: Dict[str, Dict[str, Any]] = {}
    for row in rows or []:
        sku = str(row.get("sku") or "").strip()
        if not sku:
            continue
        current = row_by_sku.get(sku)
        candidate = dict(row)
        if current is None:
            row_by_sku[sku] = candidate
            continue
        current_score = sum(1 for key in ("productName", "productImage", "mainImage", "supplierName") if current.get(key))
        candidate_score = sum(1 for key in ("productName", "productImage", "mainImage", "supplierName") if candidate.get(key))
        if candidate_score > current_score:
            row_by_sku[sku] = candidate
    deduped_rows = list(row_by_sku.values())
    if not deduped_rows:
        return []
    
    details_by_sku = {str(row.get("sku") or "").strip(): row for row in (context_rows or [])}
    details_by_sku.update(row_by_sku)
    groups = list_groups(engine, skus=list(row_by_sku))
    tasks: List[Dict[str, Any]] = []
    claimed: set[str] = set()
    for group in groups:
        group_skus = [
            str(sku or "").strip()
            for sku in (group.get("skus") or [])
            if str(sku or "").strip()
        ]
        if any(sku in claimed for sku in group_skus):
            continue
        claimed.update(group_skus)
        if group.get("taskStatus") != "unassigned":
            continue
        members: List[Dict[str, Any]] = []
        for member in group["members"]:
            sku = member["sku"]
            row = dict(details_by_sku.get(sku) or {"sku": sku})
            row["artworkRequiredSets"] = group["requiredSets"]
            row["artworkImageSets"] = group["requiredSets"]
            row["artworkWorkload"] = member.get("artworkWorkload")
            members.append(row)
        if not members:
            continue
        
        combo_parents = {
            member["sku"] for member in members
            if "-" not in member["sku"]
            and (member.get("isCombo") or group["groupType"] == "combo")
        }
        display_members = [
            member for member in members
            if re.sub(r"-[0-9]+$", "", member["sku"]) not in combo_parents
            or member["sku"] in combo_parents
        ]
        first = display_members[0]
        released = max((member for member in members if member.get("releaseReason")),
                       key=lambda member: str(member.get("releasedAt") or ""), default={})
        tasks.append(
            {
                **first,
                **{key: released[key] for key in ("releaseReason", "releasedBy", "releasedAt") if key in released},
                "taskId": f"group:{group['id']}",
                "groupId": group["id"],
                "taskType": group["groupType"],
                "taskLabel": group["groupLabel"],
                "groupNote": group.get("note"),
                "skus": group["skus"],
                "skuCount": len(group["skus"]),
                "members": members,
                "displayMembers": display_members,
                "artworkRequiredSets": group["requiredSets"],
                "artworkImageSets": group["requiredSets"],
                "artworkWorkload": group.get("artworkWorkload"),
                "designer": group.get("designer"),
                "taskStatus": group.get("taskStatus"),
            }
        )
    for row in deduped_rows:
        sku = str(row.get("sku") or "").strip()
        if not sku or sku in claimed:
            continue
        tasks.append(
            {
                **dict(row),
                "taskId": f"single:{sku}",
                "taskType": "single",
                "taskLabel": "",
                "skus": [sku],
                "skuCount": 1,
                "members": [dict(row)],
            }
        )
    return tasks


def assign_group(
    engine: Engine,
    group_id: int,
    *,
    designer: str,
    operator: str = "",
    require_unassigned: bool = False,
    business_line: Optional[str] = None,
    expected_skus: Optional[List[str]] = None,
    sets: Optional[float] = None,
    member_sets: Optional[Dict[str, float]] = None,
    operator_uid: Optional[int] = None,
) -> Dict[str, Any]:
    group = get_group(engine, group_id)
    target = str(designer or "").strip()
    if not target:
        raise ValueError("designer 不能为空")
    with engine.begin() as conn:
        if require_unassigned:
            from listing.services.artwork_dispatch import require_unassigned as check_unassigned
            check_unassigned(conn, group_id=group_id, business_line=business_line,
                             expected_skus=expected_skus)
        if sets is not None:
            from listing.services.artwork_manager_estimate import set_assignment_estimate
            estimate = set_assignment_estimate(
                conn, group_id=group_id, sets=sets, member_sets=member_sets,
                operator=operator, operator_uid=operator_uid,
            )
            group = {**group, "requiredSets": estimate["sets"]}
        conn.execute(
            text(
                """
                UPDATE listing_artwork_groups
                SET designer = :designer, task_status = 'assigned',
                    assigned_at = CURRENT_TIMESTAMP, updated_by = :operator,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = :group_id AND status = 'active'
                """
            ),
            {
                "designer": target,
                "operator": operator.strip() or None,
                "group_id": int(group_id),
            },
        )
        
        _sync_member_designers(conn, int(group_id), target)
    return {**group, "designer": target, "taskStatus": "assigned"}


def update_group_completion(
    engine: Engine,
    group_id: int,
    *,
    completed_sets: float,
    images: Optional[Sequence[str]] = None,
    operator: str = "",
    revision_delta: Optional[float] = None,
    accounting_at: Optional[str] = None,
    connection: Optional[Connection] = None,
) -> Dict[str, Any]:
    """Store a group cumulative total; revision_delta settles only reopened demand.

    The caller uses group.completedSets as the revision base and records the
    revision credit separately. Allocated member increments are credited here
    too, so they do not inflate that member's original completion contribution.
    A supplied connection is reused for all reads/writes without committing it.
    """
    group = get_group(engine, group_id, connection=connection)
    completed = max(0.0, float(completed_sets or 0))
    merged_images = _merge_image_urls(group.get("images") or [], images or [])
    image_json = json.dumps(merged_images, ensure_ascii=False)
    with nullcontext(connection) if connection is not None else engine.begin() as conn:
        if revision_delta is not None or group.get("isRevisionPending"):
            from listing.services.artwork_revision_baseline import capture_revision_baselines
            capture_revision_baselines(conn, group["skus"])
        pending_sets = _fetch_member_revision_pending_sets(conn, group["skus"])
        if revision_delta is not None and merged_images and pending_sets:
            remaining = max(0.0, float(revision_delta))
            has_master = inspect(conn).has_table(LISTING_PRODUCT_MASTER_TABLE)
            member_bases = _fetch_member_revision_completed_sets(conn, list(pending_sets))
            for member in sorted(group["members"], key=lambda m: (m["sortOrder"], m["sku"])):
                sku = member["sku"]
                if sku not in pending_sets:
                    continue
                deficit = pending_sets[sku]
                increment = min(remaining, deficit)
                if not increment and deficit > 0:
                    continue
                member_status = "done" if increment >= deficit else "revision_pending"
                params = {
                    "sku": sku, "base": member_bases[sku], "inc": increment,
                    "status": member_status, "at": accounting_at,
                }
                
                conn.execute(text(
                    f"UPDATE {LISTING_ARTWORK_TASKS_TABLE} "
                    "SET completed_sets = :base + :inc, "
                    "credited_sets = COALESCE(credited_sets, 0) + :inc, "
                    "task_status = :status, updated_at = COALESCE(:at, CURRENT_TIMESTAMP) "
                    "WHERE sku = :sku"
                ), params)
                if has_master:
                    conn.execute(text(
                        f"UPDATE {LISTING_PRODUCT_MASTER_TABLE} "
                        f"SET image_completed_sets = (SELECT completed_sets FROM {LISTING_ARTWORK_TASKS_TABLE} "
                        "WHERE sku = :sku), artwork_status = :status, "
                        "updated_at = COALESCE(:at, CURRENT_TIMESTAMP) WHERE sku = :sku"
                    ), params)
                remaining = round(remaining - increment, 10)
            pending_sets = _fetch_member_revision_pending_sets(conn, group["skus"])
        status = "revision_pending" if pending_sets else ("done" if merged_images else "assigned")
        conn.execute(
            text(
                """
                UPDATE listing_artwork_groups
                SET completed_sets = :completed_sets, image_json = :image_json,
                    task_status = :task_status,
                    completed_at = CASE WHEN :task_status = 'done'
                                        THEN COALESCE(completed_at, :accounting_at, CURRENT_TIMESTAMP)
                                        ELSE completed_at END,
                    updated_by = :operator, updated_at = CURRENT_TIMESTAMP
                WHERE id = :group_id AND status = 'active'
                """
            ),
            {
                "completed_sets": completed,
                "image_json": image_json,
                "task_status": status,
                "operator": operator.strip() or None,
                "group_id": int(group_id),
                "accounting_at": accounting_at,
            },
        )
        
        _sync_member_designers(conn, int(group_id), group.get("designer"))
        
        
        
        
        if status == "done":
            _stamp_member_upload_times(
                conn, int(group_id), completed_at=group.get("completedAt") or accounting_at,
            )
    return get_group(engine, group_id, connection=connection)


def _stamp_member_upload_times(conn, group_id: int, *, completed_at: Optional[str] = None) -> int:
    """See the collaboration README for environment and data scope."""
    if int(group_id or 0) <= 0:
        return 0
    if not inspect(conn).has_table(LISTING_ARTWORK_TASKS_TABLE):
        return 0
    res = conn.execute(
        text(
            f"""
            UPDATE {LISTING_ARTWORK_TASKS_TABLE}
            SET image_uploaded_at = COALESCE(:completed_at, CURRENT_TIMESTAMP),
                updated_at = CURRENT_TIMESTAMP
            WHERE sku IN (SELECT sku FROM listing_artwork_group_members
                          WHERE group_id = :gid)
              AND image_uploaded_at IS NULL
              AND completed_at IS NULL
              AND NOT EXISTS (SELECT 1 FROM {LISTING_PRODUCT_MASTER_TABLE} pm_stamp
                              WHERE pm_stamp.sku = {LISTING_ARTWORK_TASKS_TABLE}.sku
                                AND pm_stamp.image_uploaded_at IS NOT NULL)
            """
        ),
        {"gid": int(group_id), "completed_at": completed_at},
    )
    return res.rowcount or 0


def build_designer_items(
    engine: Engine,
    *,
    designer: str,
    search: str = "",
) -> List[Dict[str, Any]]:
    groups = list_groups(engine, designer=designer)
    all_skus = _normalize_skus(
        sku for group in groups for sku in group["skus"]
    )
    product_by_sku: Dict[str, Dict[str, Any]] = {}
    member_artwork_by_group: Dict[int, List[str]] = {}
    db_inspector = inspect(engine)
    if all_skus and db_inspector.has_table("listing_product_master"):
        has_product_list = db_inspector.has_table("productList")
        has_fs_data = db_inspector.has_table("fs_data")
        product_list_cols = {
            col["name"] for col in db_inspector.get_columns("productList")
        } if has_product_list else set()
        supplier_quote_expr = "NULLIF(CAST(m.supplier_quote_json AS CHAR), '')"
        supplier_name_expr = "NULLIF(m.supplier_name, '')"
        purchase_remark_expr = "NULL"
        create_time_select = "NULL"
        joins = ""
        if has_product_list:
            
            
            
            joins += (
                "\n            LEFT JOIN productList p ON p.sku = m.sku"
                "\n             AND p.id = (SELECT MAX(p_dedup.id)"
                " FROM productList p_dedup WHERE p_dedup.sku = m.sku)"
            )
            if "create_time" in product_list_cols:
                create_time_select = "p.create_time"
            supplier_quote_expr = "COALESCE(NULLIF(CAST(m.supplier_quote_json AS CHAR), ''), NULLIF(CAST(p.supplier_quote AS CHAR), ''))"
            supplier_name_expr = "COALESCE(NULLIF(m.supplier_name, ''), NULLIF(p.supplier_name, ''))"
            purchase_remark_expr = "p.purchase_remark"
        fs_join_condition = "f.sku = m.sku"
        if engine.dialect.name != "sqlite":
            fs_join_condition = "f.sku = m.sku COLLATE utf8mb4_general_ci"
        fs_cols = {
            "purchase_notes": "NULL",
            "purchase_url": "NULL",
            "supplier_url1": "NULL",
            "amazon_ref1": "NULL",
            "amazon_ref2": "NULL",
            "amazon_ref3": "NULL",
            "competitor_asin": "m.competitor_asin",
            "fs_raw_product_name": "NULL",  
        }
        if has_fs_data:
            joins += f"\n            LEFT JOIN fs_data f ON {fs_join_condition}"
            fs_cols.update(
                {
                    "purchase_notes": "f.purchase_notes",
                    "purchase_url": "f.purchase_url",
                    "supplier_url1": "f.supplier_url1",
                    "amazon_ref1": "f.amazon_ref1",
                    "amazon_ref2": "f.amazon_ref2",
                    "amazon_ref3": "f.amazon_ref3",
                    "competitor_asin": "COALESCE(m.competitor_asin, f.competitor_asin)",
                    "fs_raw_product_name": "f.product_name",
                }
            )
        sql = text(
            f"""
            SELECT m.sku, m.product_name, m.main_image_url, m.developer,
                   {supplier_name_expr} AS supplier_name,
                   {supplier_quote_expr} AS supplier_quote,
                   {purchase_remark_expr} AS purchase_remark,
                   {fs_cols["fs_raw_product_name"]} AS fs_raw_product_name,
                   {fs_cols["purchase_notes"]} AS purchase_notes,
                   {fs_cols["purchase_url"]} AS purchase_url,
                   {fs_cols["supplier_url1"]} AS supplier_url1,
                   {fs_cols["amazon_ref1"]} AS amazon_ref1,
                   {fs_cols["amazon_ref2"]} AS amazon_ref2,
                   {fs_cols["amazon_ref3"]} AS amazon_ref3,
                   {fs_cols["competitor_asin"]} AS competitor_asin,
                   {create_time_select} AS sku_create_time,
                   m.fs_record_id
            FROM listing_product_master m
            {joins}
            WHERE m.sku IN :skus
            """
        ).bindparams(bindparam("skus", expanding=True))
        with engine.connect() as conn:
            product_by_sku = {
                row["sku"]: dict(row)
                for row in conn.execute(sql, {"skus": all_skus}).mappings().all()
            }
    if groups and db_inspector.has_table(LISTING_PRODUCT_IMAGES_TABLE):
        with engine.connect() as conn:
            member_artwork_by_group = _fetch_group_member_artwork_images(
                conn,
                [group["id"] for group in groups],
            )
    member_done_skus: set[str] = set()
    member_completed_sets: Dict[str, float] = {}
    member_required_sets: Dict[str, float] = {}
    if all_skus and db_inspector.has_table(LISTING_ARTWORK_TASKS_TABLE):
        with engine.connect() as conn:
            member_done_skus = _fetch_member_done_skus(conn, all_skus)
            member_completed_sets = _fetch_member_completed_sets(conn, all_skus)
            member_required_sets = _fetch_member_required_sets(conn, all_skus)
            pending_skus = [
                m["sku"] for group in groups for m in group["members"] if m["isRevisionPending"]
            ]
            if pending_skus:
                member_completed_sets.update(_fetch_member_revision_completed_sets(conn, pending_skus))
    needle = search.strip().lower()
    items: List[Dict[str, Any]] = []
    for group in groups:
        group_done = group_done_from_members(group, group["skus"], member_done_skus)
        pending_members = {
            m["sku"]: m["pendingSets"] for m in group["members"] if m["isRevisionPending"]
        }
        
        
        
        
        
        
        
        
        
        _member_count = max(1, len(group["skus"]))
        _is_variant = str(group.get("groupType") or "").lower() == "variant"
        
        _fallback_sets = group["requiredSets"]
        _member_default = 0 if not _fallback_sets else (1 if _is_variant else _fallback_sets)
        workloads_by_sku = {member["sku"]: member.get("artworkWorkload") for member in group["members"]}
        members = []
        member_create_times = []
        for sku in group["skus"]:
            product = product_by_sku.get(sku, {})
            ct = product.get("sku_create_time")
            if ct not in (None, "", 0):
                member_create_times.append(ct)
            brief = _product_artwork_brief(product, group_note=group.get("note"))
            members.append({
                "sku": sku,
                "productName": product.get("product_name") or "",
                "developer": product.get("developer"),
                "mainImage": product.get("main_image_url"),
                **brief,
                "requiredSets": sets_num(
                    member_required_sets.get(sku, _member_default) if _is_variant or sku in pending_members
                    else _fallback_sets),
                "isDone": sku not in pending_members and (sku in member_done_skus or group_done),
                "isRevisionPending": sku in pending_members,
                "pendingSets": pending_members.get(sku, 0.0),
                "completedSets": member_completed_sets.get(sku, 0.0),
                "artworkWorkload": workload.public_workload(
                    {"artwork_workload": workloads_by_sku.get(sku)},
                    member_required_sets.get(sku, _member_default)
                    if _is_variant or sku in pending_members else _fallback_sets),
            })
        
        if group["isRevisionPending"]:
            _group_total_sets = max(
                _fallback_sets, (group.get("completedSets") or 0) + group["pendingSets"],
            )
        else:
            _group_total_sets = _fallback_sets
        if needle and not any(
            needle in str(value or "").lower()
            for member in members
            for value in (member["sku"], member["productName"], member.get("developer"))
        ):
            continue
        first = members[0]
        group_brief = _merge_briefs(members, group_note=group.get("note"))
        images = _merge_image_urls(
            group.get("images") or [],
            member_artwork_by_group.get(int(group["id"])) or [],
        )
        items.append({
            "sku": first["sku"],
            "designer": group.get("designer"),
            "developer": first.get("developer"),
            "productName": first.get("productName") or group["groupLabel"],
            "mainImage": first.get("mainImage"),
            "fallbackImage": first.get("mainImage"),
            "artworkImages": images,
            "supplierName": group_brief.get("supplierName"),
            "supplierLinks": group_brief.get("supplierLinks") or [],
            "amazonLinks": group_brief.get("amazonLinks") or [],
            "competitorAsin": group_brief.get("competitorAsin"),
            "purchaseNotes": group_brief.get("purchaseNotes"),
            "materialMismatch": bool(group_brief.get("materialMismatch")),
            "artworkNote": group_brief.get("artworkNote"),
            "assignedAt": group.get("assignedAt"),
            
            "createdAt": (
                _unix_to_local_iso(min(int(c) for c in member_create_times))
                if member_create_times else group.get("createdAt")
            ),
            "imageStatus": "已完成" if group_done else "待出图",
            "copyStatus": None,
            "imageUploadedAt": group.get("completedAt"),
            "imageCompletedSets": group.get("completedSets") or 0,
            "artworkRequiredSets": _group_total_sets,
            "artworkImageSets": _group_total_sets,
            "artworkWorkload": workload.public_workload(
                {"artwork_workload": group.get("artworkWorkload")}, _group_total_sets),
            "recordId": f"group:{group['id']}",
            "isDone": group_done,
            "isRevisionPending": group["isRevisionPending"],
            "pendingSets": group["pendingSets"],
            "doneReason": (
                "关联组图片已上传" if group_done and group["taskStatus"] == "done"
                else ("成员图片均已上传" if group_done else "")
            ),
            "familySkuCount": len(members),
            "familyMembers": members,
            "isComboFamily": group["groupType"] == "combo",
            "groupId": group["id"],
            "taskId": f"group:{group['id']}",
            "taskType": group["groupType"],
            "taskLabel": group["groupLabel"],
        })
    return items
