"""Freeze existing artwork contributions only when new revision work is requested."""
from __future__ import annotations

from typing import Dict, Optional, Sequence

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection

from listing.constants import (
    LISTING_ARTWORK_GROUP_MEMBERS_TABLE,
    LISTING_ARTWORK_GROUPS_TABLE,
    LISTING_ARTWORK_TASKS_TABLE,
    LISTING_PRODUCT_MASTER_TABLE,
)


def capture_revision_baselines(
    conn: Connection, skus: Sequence[str], *,
    physical_limits: Optional[Dict[str, float]] = None,
) -> int:
    """Snapshot completed requested SKUs and active peers in the caller's transaction.

    Call before changing requirements, image evidence, or revision counters.
    Existing snapshots (including zero) and all other source metadata are kept;
    audited values still take precedence in contribution queries. Unfinished
    peers without historical completion evidence remain unfrozen.
    """
    values = list(dict.fromkeys(str(sku).strip() for sku in skus if str(sku or "").strip()))
    if not values:
        return 0
    from listing.services.artwork_dashboard import _artwork_set_contribution_sql
    from listing.services.artwork_groups import capture_revision_physical_baselines

    capture_revision_physical_baselines(conn, values, physical_limits=physical_limits)

    dialect = getattr(conn, "dialect", None)
    lock_clause = "FOR UPDATE" if dialect is not None and dialect.name == "mysql" else ""
    query = text(
        f"""
        SELECT t.sku, {_artwork_set_contribution_sql()} AS base_sets
        FROM {LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        WHERE (t.sku IN :skus OR t.sku IN (
            SELECT peers.sku
            FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} peers
            JOIN {LISTING_ARTWORK_GROUPS_TABLE} g ON g.id = peers.group_id
            JOIN {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} requested ON requested.group_id = g.id
            WHERE g.status = 'active' AND requested.sku IN :skus
        ))
          AND JSON_EXTRACT(t.source_json, '$.revision_base_sets') IS NULL
          AND (
              COALESCE(t.image_uploaded_at, t.completed_at, m.image_uploaded_at) IS NOT NULL
              OR EXISTS (
                  SELECT 1 FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} done_member
                  JOIN {LISTING_ARTWORK_GROUPS_TABLE} done_group ON done_group.id = done_member.group_id
                  WHERE done_member.sku = t.sku
                    AND done_group.status = 'active' AND done_group.task_status = 'done'
              )
          )
        ORDER BY t.sku
        {lock_clause}
        """
    ).bindparams(bindparam("skus", expanding=True))
    
    rows = conn.execute(query, {"skus": values}).mappings().all()
    update = text(
        f"""
        UPDATE {LISTING_ARTWORK_TASKS_TABLE}
        SET source_json = JSON_SET(COALESCE(source_json, JSON_OBJECT()),
                                   '$.revision_base_sets', :base_sets)
        WHERE sku = :sku AND JSON_EXTRACT(source_json, '$.revision_base_sets') IS NULL
        """
    )
    updated = 0
    for row in rows:
        updated += conn.execute(update, {"sku": row["sku"], "base_sets": float(row["base_sets"])}).rowcount
    return updated
