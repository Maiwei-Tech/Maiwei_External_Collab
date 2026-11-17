"""产品经营 BI：动作跟踪、人员等级、品类专长与站点优势。"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from statistics import median
from typing import Any, Iterable, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth.models import User
from database import get_db
from mwkj2_api.inventory_router import (
    PH_REPORTING_GROUPS,
    PUHUO_GRADE_SNAPSHOT_TABLE,
    RESTOCK_STAGE_ACTION_LOG_TABLE,
    _get_engine,
    _resolve_restock_operator_scope,
    _resolve_sid_filter,
    connect_with_retry,
    restock_suggestions_queue,
)
from perf_cache import cached_endpoint
from portal.menu_access import require_any_menu
from restock_board.weekly_focus import week_start


router = APIRouter(prefix="/api/product-ops-bi", tags=["产品经营 BI"])


ACTION_ORDER = ("强制清仓", "止损清仓", "优化广告", "观察", "加码")
GRADE_ORDER = ("S", "A", "B", "C", "D", "未知")


def _group_weekly_execution(
    execution: dict[str, Any] | None,
    relations: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    source = execution or {}
    operator_teams: dict[str, set[str]] = defaultdict(set)
    for relation in relations:
        operator = _text(relation.get("operator") or relation.get("operator_name"))
        team = _text(relation.get("team") or relation.get("team_name"))
        if operator and team:
            operator_teams[operator].add(team)
    def identity(item: dict[str, Any]) -> tuple[str, str, str, str]:
        return (
            _text(item.get("sid")),
            _text(item.get("asin")).upper(),
            _text(item.get("sellerSku")).casefold(),
            _text(item.get("localSku")).casefold(),
        )

    def attach_team(item: dict[str, Any]) -> tuple[str, str]:
        operator = _text(item.get("operator")) or "未分配"
        teams = operator_teams.get(operator, set())
        team = next(iter(teams)) if len(teams) == 1 else "未分组"
        item["team"] = team
        return operator, team

    grouped: dict[str, dict[str, Any]] = {}

    def group_for(item: dict[str, Any]) -> dict[str, Any]:
        operator, team = attach_team(item)
        group = grouped.setdefault(team, {
            "team": team,
            "total": 0,
            "completed": 0,
            "remaining": 0,
            "reopened": 0,
            "completionRate": None,
            "operators": set(),
            "items": {},
        })
        group["operators"].add(operator)
        return group

    current_items = [
        dict(item)
        for item in (source.get("currentWeekItems") or source.get("items") or [])
    ]
    pending_items = [dict(item) for item in source.get("pendingItems") or []]
    current_by_key = {identity(item): item for item in current_items}
    for item in current_items:
        group = group_for(item)
        group["total"] += 1
        group["completed"] += int(bool(item.get("processed")))
        group["items"][identity(item)] = item
    for pending in pending_items:
        current = current_by_key.get(identity(pending))
        if current:
            pending = {**current, **pending}
        pending["currentPending"] = True
        pending["status"] = "reopened" if pending.get("processed") else "remaining"
        group = group_for(pending)
        group["remaining"] += 1
        group["reopened"] += int(pending["status"] == "reopened")
        group["items"][identity(pending)] = pending
    groups = []
    for group in grouped.values():
        group["completionRate"] = _safe_rate(group["completed"], group["total"])
        group["operators"] = sorted(group["operators"])
        group["items"] = sorted(group["items"].values(), key=lambda item: (
            not bool(item.get("currentPending")),
            item.get("operator") or "",
            item.get("localSku") or item.get("asin") or "",
        ))
        groups.append(group)
    groups.sort(key=lambda group: (-group["remaining"], group["team"]))
    total = sum(group["total"] for group in groups)
    completed = sum(group["completed"] for group in groups)
    remaining = sum(group["remaining"] for group in groups)
    reopened = sum(group["reopened"] for group in groups)
    return {
        "weekStart": source.get("weekStart"),
        "total": total,
        "completed": completed,
        "remaining": remaining,
        "reopened": reopened,
        "completionRate": _safe_rate(completed, total),
        "groups": groups,
    }


@router.get("/workflow")
def product_ops_workflow(
    operator: str = Query("all"),
    team: str = Query("all"),
    current_user: User = Depends(require_any_menu("amz_product_ops_bi", "amz")),
    db: Session = Depends(get_db),
):
    """Reuse the product-operations queue's exact state calculation.

    This endpoint is separate from the main BI response because queue state resolution
    is substantially heavier than the daily snapshot aggregation.
    """
    queue = restock_suggestions_queue(
        shop="all",
        operator=operator,
        team=team,
        grade="all",
        search=None,
        state="all",
        page=1,
        size=1,
        compact=True,
        include_state_pages=False,
        include_weekly_execution=True,
        tag=None,
        diagnosis_action="all",
        current_user=current_user,
        db=db,
    )
    return {
        "asOf": queue.get("resultMeta", {}).get("asOfDate"),
        "stateCounts": queue.get("stateCounts", {}),
        "pendingBreakdown": queue.get("pendingBreakdown", {}),
        "weeklyFocus": _group_weekly_execution(
            queue.get("weeklyExecution"),
            queue.get("filterOptions", {}).get("relations", []),
        ),
    }


def _text(value: Any) -> str:
    return str(value or "").strip()


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _integer(value: Any) -> int:
    return int(round(_number(value)))


def _grade(value: Any) -> str:
    grade = _text(value).upper()
    if grade.startswith("新"):
        grade = grade[1:]
    return grade if grade in GRADE_ORDER[:-1] else "未知"


def _rank_number(value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value) if value > 0 else None
    match = re.search(r"\d[\d,]*", _text(value))
    if not match:
        return None
    number = int(match.group(0).replace(",", ""))
    return number if number > 0 else None


def _offer_key(row: dict[str, Any]) -> tuple[str, str, str]:
    return (_text(row.get("sid")), _text(row.get("asin")).upper(), _text(row.get("local_sku") or row.get("sku")).casefold())


def _listing_key(row: dict[str, Any]) -> tuple[str, str]:
    return (_text(row.get("sid")), _text(row.get("asin")).upper())


def _select_best_diagnosis_rows(
    current_rows: Iterable[dict[str, Any]],
    candidates: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Use the newest recent snapshot with the best current-listing coverage.

    Product diagnosis snapshots are upserted by ordinary filtered page requests. A
    new date can therefore exist while it contains only one shop or operator. The
    BI must not expose that partial date as a complete company snapshot.
    """
    current = [dict(row) for row in current_rows]
    if not current:
        return []
    offer_keys = {_offer_key(row) for row in current}
    listing_keys = {_listing_key(row) for row in current}
    by_date: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for raw in candidates:
        row = dict(raw)
        if row.get("snapshot_date") is not None:
            by_date[row["snapshot_date"]].append(row)
    if not by_date:
        return []

    def score(item: tuple[Any, list[dict[str, Any]]]) -> tuple[int, str]:
        snapshot_date, rows = item
        matched = sum(
            1
            for row in rows
            if _offer_key(row) in offer_keys or _listing_key(row) in listing_keys
        )
        return matched, str(snapshot_date)

    return max(by_date.items(), key=score)[1]


def _safe_rate(part: int, total: int) -> Optional[float]:
    return round(part / total, 4) if total else None


def _average_rate(items: Iterable[Optional[float]]) -> Optional[float]:
    values = [value for value in items if value is not None]
    return round(sum(values) / len(values), 4) if values else None


def _median_rate(items: Iterable[Optional[float]]) -> Optional[float]:
    values = [value for value in items if value is not None]
    return round(median(values), 4) if values else None


def _top_product(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "sid": _text(row.get("sid")),
        "shop": _text(row.get("shop")),
        "operator": _text(row.get("operator")),
        "asin": _text(row.get("asin")),
        "sellerSku": _text(row.get("seller_sku")),
        "localSku": _text(row.get("local_sku")),
        "name": _text(row.get("product_name")) or _text(row.get("local_sku")),
        "imageUrl": _text(row.get("image_url")),
        "grade": _grade(row.get("grade")),
        "category": _text(row.get("category")) or "未分类",
        "sales30": _integer(row.get("sales_30d")),
        "fbaAvailable": _integer(row.get("fba_available")),
        "bigRank": _rank_number(row.get("big_rank")),
        "bigCategory": _text(row.get("big_category")),
        "smallRank": _rank_number(row.get("small_rank")),
        "smallCategory": _text(row.get("small_category")),
    }


def build_overview(
    rows: list[dict[str, Any]],
    diagnosis_rows: list[dict[str, Any]],
    latest_logs: Iterable[dict[str, Any]],
    weekly_rows: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    """Aggregate already ACL-scoped facts. No database access or hidden weighting."""
    log_keys = {_offer_key(dict(row)) for row in latest_logs}
    weekly = [dict(row) for row in weekly_rows]
    weekly_done_keys = {
        _listing_key(row) for row in weekly if row.get("completed_on") is not None
    }
    weekly_by_operator: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "completed": 0, "overdue": 0})
    today = date.today()
    for item in weekly:
        operator = _text(item.get("operator")) or "未分配"
        weekly_by_operator[operator]["total"] += 1
        if item.get("completed_on") is not None:
            weekly_by_operator[operator]["completed"] += 1
        elif item.get("due_on") and item["due_on"] < today:
            weekly_by_operator[operator]["overdue"] += 1

    by_offer = {_offer_key(row): row for row in rows}
    by_listing = {_listing_key(row): row for row in rows}
    actions: dict[str, dict[str, Any]] = {
        action: {"action": action, "total": 0, "tracked": 0, "inventory": 0, "trackedInventory": 0}
        for action in ACTION_ORDER
    }
    clearance_product_keys: set[tuple[str, str, str]] = set()
    for diag in diagnosis_rows:
        action = _text(diag.get("action"))
        if action not in actions:
            continue
        product = by_offer.get(_offer_key(diag)) or by_listing.get(_listing_key(diag))
        if product is None:
            continue
        if action == "止损清仓":
            clearance_product_keys.add(_offer_key(product))
        inventory = _integer((product or {}).get("fba_available", diag.get("fulfillable")))
        tracked = _offer_key(diag) in log_keys or _listing_key(diag) in weekly_done_keys
        item = actions[action]
        item["total"] += 1
        item["inventory"] += inventory
        if tracked:
            item["tracked"] += 1
            item["trackedInventory"] += inventory
    for item in actions.values():
        item["pending"] = item["total"] - item["tracked"]
        item["trackedRate"] = _safe_rate(item["tracked"], item["total"])

    operator_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    team_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    site_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        operator_groups[_text(row.get("operator")) or "未分配"].append(row)
        team_groups[_text(row.get("team")) or "未分组"].append(row)
        site_groups[(_text(row.get("site")) or "未知站点", _text(row.get("country")))].append(row)

    operator_rows = []
    category_leaders = []
    for operator, products in operator_groups.items():
        grade_counts = {grade: 0 for grade in GRADE_ORDER}
        shop_sites = sorted({
            (
                _text(row.get("shop")),
                _text(row.get("site")) or "未知站点",
                _text(row.get("country")),
            )
            for row in products
            if _text(row.get("shop"))
        })
        categories: dict[str, dict[str, Any]] = defaultdict(lambda: {"products": 0, "highGrade": 0, "sales30": 0})
        for row in products:
            grade = _grade(row.get("grade"))
            grade_counts[grade] += 1
            category = _text(row.get("category")) or "未分类"
            categories[category]["products"] += 1
            categories[category]["highGrade"] += int(grade in ("S", "A"))
            categories[category]["sales30"] += _integer(row.get("sales_30d"))
        strengths = [
            {"category": category, **facts}
            for category, facts in categories.items()
        ]
        strengths.sort(key=lambda x: (-x["highGrade"], -x["sales30"], -x["products"], x["category"]))
        ranked_products = [_top_product(row) for row in products if _rank_number(row.get("big_rank")) or _rank_number(row.get("small_rank"))]
        ranked_products.sort(key=lambda x: (x["smallRank"] is None, x["smallRank"] or 10**12, x["bigRank"] or 10**12))
        focus = weekly_by_operator[operator]
        clearance_products = [
            row for row in products
            if _offer_key(row) in clearance_product_keys
        ]
        inventory = sum(_integer(row.get("fba_available")) for row in products)
        clearance_inventory = sum(
            _integer(row.get("fba_available")) for row in clearance_products
        )
        aged_over_90 = sum(_integer(row.get("aged_over_90")) for row in products)
        operator_rows.append({
            "operator": operator,
            "shopSites": [
                {"shop": shop, "site": site, "country": country}
                for shop, site, country in shop_sites
            ],
            "total": len(products),
            "grades": grade_counts,
            "highGrade": grade_counts["S"] + grade_counts["A"],
            "highGradeRate": _safe_rate(grade_counts["S"] + grade_counts["A"], len(products)),
            "sales30": sum(_integer(row.get("sales_30d")) for row in products),
            "weeklyTotal": focus["total"],
            "weeklyCompleted": focus["completed"],
            "weeklyOverdue": focus["overdue"],
            "weeklyRate": _safe_rate(focus["completed"], focus["total"]),
            "clearanceProducts": len(clearance_products),
            "clearanceSkuRate": _safe_rate(len(clearance_products), len(products)),
            "inventory": inventory,
            "clearanceInventory": clearance_inventory,
            "clearanceInventoryRate": _safe_rate(clearance_inventory, inventory),
            "agedOver90": aged_over_90,
            "agedOver90Rate": _safe_rate(aged_over_90, inventory),
            "strengths": strengths[:3],
            "topProducts": ranked_products[:5],
        })
        if strengths:
            category_leaders.append({"operator": operator, **strengths[0]})
    operator_rows.sort(key=lambda x: (-x["highGrade"], -(x["highGradeRate"] or 0), -x["sales30"], x["operator"]))
    for rank, row in enumerate(operator_rows, 1):
        row["rank"] = rank
    category_leaders.sort(key=lambda x: (-x["highGrade"], -x["sales30"], -x["products"], x["operator"]))

    team_rows = []
    for team, products in team_groups.items():
        clearance_products = [
            row for row in products
            if _offer_key(row) in clearance_product_keys
        ]
        inventory = sum(_integer(row.get("fba_available")) for row in products)
        clearance_inventory = sum(
            _integer(row.get("fba_available")) for row in clearance_products
        )
        aged_over_90 = sum(_integer(row.get("aged_over_90")) for row in products)
        team_rows.append({
            "team": team,
            "operators": len({
                _text(row.get("operator")) or "未分配" for row in products
            }),
            "total": len(products),
            "clearanceProducts": len(clearance_products),
            "clearanceSkuRate": _safe_rate(len(clearance_products), len(products)),
            "inventory": inventory,
            "clearanceInventory": clearance_inventory,
            "clearanceInventoryRate": _safe_rate(clearance_inventory, inventory),
            "agedOver90": aged_over_90,
            "agedOver90Rate": _safe_rate(aged_over_90, inventory),
        })
    team_rows.sort(key=lambda row: (-row["total"], row["team"]))

    site_rows = []
    for (site, country), products in site_groups.items():
        top = [_top_product(row) for row in products if _rank_number(row.get("big_rank")) or _rank_number(row.get("small_rank"))]
        top.sort(key=lambda x: (x["smallRank"] is None, x["smallRank"] or 10**12, x["bigRank"] or 10**12))
        high_grade = sum(1 for row in products if _grade(row.get("grade")) in ("S", "A"))
        site_rows.append({
            "site": site,
            "country": country,
            "total": len(products),
            "highGrade": high_grade,
            "highGradeRate": _safe_rate(high_grade, len(products)),
            "sales30": sum(_integer(row.get("sales_30d")) for row in products),
            "rankedProducts": len(top),
            "topProducts": top[:8],
        })
    site_rows.sort(key=lambda x: (-x["highGrade"], -x["sales30"], x["site"]))

    focus_total = sum(item["total"] for item in weekly_by_operator.values())
    focus_completed = sum(item["completed"] for item in weekly_by_operator.values())
    clearance = actions["止损清仓"]
    total_inventory = sum(row["inventory"] for row in operator_rows)
    clearance_inventory = sum(row["clearanceInventory"] for row in operator_rows)
    aged_over_90 = sum(row["agedOver90"] for row in operator_rows)
    aged_operator_rates = [
        row["agedOver90Rate"]
        for row in operator_rows
        if row["agedOver90Rate"] is not None
    ]
    positive_aged_operator_rates = [rate for rate in aged_operator_rates if rate > 0]
    benchmarks = {
        "clearanceSku": {
            "numerator": clearance["total"],
            "denominator": len(rows),
            "overallRate": _safe_rate(clearance["total"], len(rows)),
            "operatorAverageRate": _average_rate(row["clearanceSkuRate"] for row in operator_rows),
            "operatorMedianRate": _median_rate(row["clearanceSkuRate"] for row in operator_rows),
        },
        "clearanceInventory": {
            "numerator": clearance_inventory,
            "denominator": total_inventory,
            "overallRate": _safe_rate(clearance_inventory, total_inventory),
            "operatorAverageRate": _average_rate(row["clearanceInventoryRate"] for row in operator_rows),
            "operatorMedianRate": _median_rate(row["clearanceInventoryRate"] for row in operator_rows),
        },
        "agedOver90": {
            "numerator": aged_over_90,
            "denominator": total_inventory,
            "overallRate": _safe_rate(aged_over_90, total_inventory),
            "operatorAverageRate": _average_rate(aged_operator_rates),
            "operatorMedianRate": _median_rate(aged_operator_rates),
            "nonZeroOperatorMedianRate": _median_rate(positive_aged_operator_rates),
            "positiveOperatorCount": len(positive_aged_operator_rates),
            "validOperatorCount": len(aged_operator_rates),
        },
    }
    return {
        "kpis": {
            "products": len(rows),
            "operators": len(operator_groups),
            "highGradeProducts": sum(1 for row in rows if _grade(row.get("grade")) in ("S", "A")),
            "weeklyTotal": focus_total,
            "weeklyCompleted": focus_completed,
            "weeklyRate": _safe_rate(focus_completed, focus_total),
            "clearanceProducts": clearance["total"],
            "clearanceTracked": clearance["tracked"],
            "clearanceInventory": clearance["inventory"],
            "clearanceTrackedInventory": clearance["trackedInventory"],
        },
        "actions": [actions[action] for action in ACTION_ORDER],
        "benchmarks": benchmarks,
        "teams": team_rows,
        "operators": operator_rows,
        "categoryLeaders": category_leaders,
        "sites": site_rows,
    }


def _company_benchmark_payload(as_of: Any, overview: dict[str, Any]) -> dict[str, Any]:
    """Return the company comparison without leaking operator or product rows."""
    return {
        "asOf": str(as_of) if as_of is not None else None,
        "benchmarks": overview.get("benchmarks", {}),
    }


def _company_offer_key(row: dict[str, Any]) -> tuple[str, str, str, str]:
    """Match the same offer identity as the case-insensitive MySQL joins."""
    return tuple(
        _text(row.get(field)).strip().casefold()
        for field in ("sid", "asin", "seller_sku", "local_sku")
    )


def _load_company_benchmark_rows(conn) -> list[dict[str, Any]]:
    """Load active PH offers and their aged inventory without a cross-table GROUP BY."""
    latest_snapshot = conn.execute(text(
        f"SELECT MAX(snapshot_date) FROM {PUHUO_GRADE_SNAPSHOT_TABLE}"
    )).scalar()
    if latest_snapshot is None:
        return []

    params: dict[str, Any] = {
        "company_snapshot_date": latest_snapshot,
        **{f"company_team{index}": team for index, team in enumerate(PH_REPORTING_GROUPS)},
    }
    team_marks = ",".join(f":company_team{index}" for index in range(len(PH_REPORTING_GROUPS)))
    rows = [dict(row) for row in conn.execute(text(f"""
        SELECT pg.snapshot_date, pg.sid, pg.shop_name AS shop,
               pg.marketing_team AS team, pg.merchandising AS operator,
               pg.asin, pg.seller_sku, pg.local_sku,
               pg.grade, pg.fba_available, pg.sales_30d_units AS sales_30d
        FROM {PUHUO_GRADE_SNAPSHOT_TABLE} pg
        JOIN listing l
          ON l.sid=pg.sid AND l.asin=pg.asin
         AND l.seller_sku=pg.seller_sku AND l.local_sku=pg.local_sku
         AND l.status='1' AND IFNULL(l.is_delete,0)=0
        WHERE pg.snapshot_date=:company_snapshot_date
          AND pg.marketing_team IN ({team_marks})
    """), params).mappings().all()]

    sids = sorted({_text(row.get("sid")).strip() for row in rows if _text(row.get("sid")).strip()})
    aged_by_offer: dict[tuple[str, str, str, str], int] = {}
    if sids:
        sid_params = {f"company_sid{index}": sid for index, sid in enumerate(sids)}
        sid_marks = ",".join(f":company_sid{index}" for index in range(len(sids)))
        aged_rows = conn.execute(text(f"""
            SELECT sid, ASIN AS asin, MSKU AS seller_sku, SKU AS local_sku,
                   SUM(COALESCE(Inventory_Age_91_180_Days,0) +
                       COALESCE(Inventory_Age_181_270_Days,0) +
                       COALESCE(Inventory_Age_271_330_Days,0) +
                       COALESCE(Inventory_Age_331_365_Days,0) +
                       COALESCE(Inventory_Age_Over_365_Days,0)) AS aged_over_90
            FROM fba
            WHERE sid IN ({sid_marks})
            GROUP BY sid, ASIN, MSKU, SKU
        """), sid_params).mappings().all()
        aged_by_offer = {
            _company_offer_key(dict(row)): int(row.get("aged_over_90") or 0)
            for row in aged_rows
        }

    for row in rows:
        row["aged_over_90"] = aged_by_offer.get(_company_offer_key(row), 0)
    return rows


@router.get("/company-benchmarks")
@cached_endpoint(ttl=600, max_entries=64)
def product_ops_company_benchmarks(
    current_user: User = Depends(require_any_menu("amz_product_ops_bi", "amz")),
    db: Session = Depends(get_db),
):
    """Anonymous PH-company risk comparison, independent of the caller's store scope."""
    del current_user  
    try:
        connection = connect_with_retry(_get_engine())
    except (SQLAlchemyError, RuntimeError, OSError) as exc:
        raise HTTPException(503, "公司库存风险数据源暂不可用") from exc

    with connection as conn:
        try:
            rows = _load_company_benchmark_rows(conn)
        except SQLAlchemyError as exc:
            raise HTTPException(503, "公司库存风险数据暂不可用") from exc

    diagnosis_rows: list[dict[str, Any]] = []
    try:
        recent_diag_dates = db.execute(text("""
            SELECT snapshot_date
            FROM ph_diag_daily_snapshot
            GROUP BY snapshot_date
            ORDER BY snapshot_date DESC
            LIMIT 5
        """)).scalars().all()
        if recent_diag_dates:
            diag_params = {
                f"diag_date{index}": snapshot_date
                for index, snapshot_date in enumerate(recent_diag_dates)
            }
            diag_marks = ",".join(f":diag_date{index}" for index in range(len(recent_diag_dates)))
            visible_sids = {_text(row.get("sid")) for row in rows}
            candidates = [dict(row) for row in db.execute(text(f"""
                SELECT snapshot_date, sid, asin, sku, action, fulfillable
                FROM ph_diag_daily_snapshot
                WHERE snapshot_date IN ({diag_marks})
            """), diag_params).mappings().all()
                if _text(row.get("sid")) in visible_sids]
            diagnosis_rows = _select_best_diagnosis_rows(rows, candidates)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(503, "公司库存风险诊断数据暂不可用") from exc

    overview = build_overview(rows, diagnosis_rows, [], [])
    return _company_benchmark_payload(
        rows[0].get("snapshot_date") if rows else None,
        overview,
    )


@router.get("/overview")
def product_ops_overview(
    operator: str = Query("all"),
    team: str = Query("all"),
    site: str = Query("all"),
    current_user: User = Depends(require_any_menu("amz_product_ops_bi", "amz")),
    db: Session = Depends(get_db),
):
    try:
        connection = connect_with_retry(_get_engine())
    except (SQLAlchemyError, RuntimeError, OSError) as exc:
        raise HTTPException(503, "产品经营 BI 数据源暂不可用") from exc

    with connection as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        operator_scope = _resolve_restock_operator_scope(current_user, db)
        if sid_filter == [] or operator_scope == []:
            return {
                "asOf": None,
                "filters": {"operators": [], "teams": [], "sites": []},
                **build_overview([], [], [], []),
            }

        params: dict[str, Any] = {}
        where = [f"pg.snapshot_date=(SELECT MAX(snapshot_date) FROM {PUHUO_GRADE_SNAPSHOT_TABLE})"]
        if sid_filter is not None:
            marks = []
            for index, value in enumerate(sid_filter):
                params[f"sid{index}"] = str(value)
                marks.append(f":sid{index}")
            where.append(f"CAST(pg.sid AS CHAR) IN ({','.join(marks)})")
        if operator_scope is not None:
            marks = []
            for index, value in enumerate(operator_scope):
                params[f"scopeop{index}"] = value
                marks.append(f":scopeop{index}")
            where.append(f"pg.merchandising IN ({','.join(marks)})")

        rows = [dict(row) for row in conn.execute(text(f"""
            SELECT pg.snapshot_date, pg.sid, pg.shop_name AS shop,
                   pg.marketing_team AS team, pg.merchandising AS operator,
                   pg.asin, pg.seller_sku, pg.local_sku,
                   COALESCE(NULLIF(pg.local_name,''), NULLIF(pg.item_name,''), pg.local_sku) AS product_name,
                   pg.grade, pg.fba_available, pg.sales_30d_units AS sales_30d,
                   pg.sales_90d_per_day, pg.gross_margin_pct,
                   COALESCE(fi.aged_over_90, 0) AS aged_over_90,
                   COALESCE(
                       NULLIF(NULLIF(TRIM(l.seller_category_new),''),'未分类'),
                       NULLIF(NULLIF(TRIM(l.seller_category),''),'未分类'),
                       NULLIF(pl.category_name,''),
                       '未分类'
                   ) AS category,
                   CASE
                     WHEN pg.shop_name LIKE '%-%'
                     THEN UPPER(SUBSTRING_INDEX(pg.shop_name, '-', -1))
                     ELSE COALESCE(NULLIF(s.Site_abbreviation,''), '未知站点')
                   END AS site,
                   s.Country_name_where_the_mall_is_located AS country,
                   l.small_image_url AS image_url,
                   COALESCE(NULLIF(l.big_category_rank,''), NULLIF(l.seller_rank,'')) AS big_rank,
                   COALESCE(NULLIF(l.seller_category_new,''), NULLIF(l.seller_category,'')) AS big_category,
                   COALESCE(NULLIF(l.small_category_rank,''), NULLIF(l.small_rank,'')) AS small_rank,
                   l.small_category_name AS small_category
            FROM {PUHUO_GRADE_SNAPSHOT_TABLE} pg
            JOIN amz_shop_list s ON s.sid=pg.sid
            LEFT JOIN (
                SELECT sku, MAX(category_name) AS category_name
                FROM productList GROUP BY sku
            ) pl ON pl.sku=pg.local_sku
            JOIN listing l
              ON l.sid=pg.sid AND l.asin=pg.asin
             AND l.seller_sku=pg.seller_sku AND l.local_sku=pg.local_sku
             AND l.status='1' AND IFNULL(l.is_delete,0)=0
            LEFT JOIN (
                SELECT sid, ASIN, MSKU, SKU,
                       SUM(COALESCE(Inventory_Age_91_180_Days,0) +
                           COALESCE(Inventory_Age_181_270_Days,0) +
                           COALESCE(Inventory_Age_271_330_Days,0) +
                           COALESCE(Inventory_Age_331_365_Days,0) +
                           COALESCE(Inventory_Age_Over_365_Days,0)) AS aged_over_90
                FROM fba
                GROUP BY sid, ASIN, MSKU, SKU
            ) fi ON fi.sid=pg.sid AND fi.ASIN=pg.asin
                AND fi.MSKU=pg.seller_sku AND fi.SKU=pg.local_sku
            WHERE {' AND '.join(where)}
        """), params).mappings().all()]

        filter_values = {
            "operators": sorted({_text(row.get("operator")) for row in rows if _text(row.get("operator"))}),
            "teams": sorted({_text(row.get("team")) for row in rows if _text(row.get("team"))}),
            "sites": sorted({_text(row.get("site")) for row in rows if _text(row.get("site"))}),
        }
        filtered = [row for row in rows if
                    (operator == "all" or _text(row.get("operator")) == operator) and
                    (team == "all" or _text(row.get("team")) == team) and
                    (site == "all" or _text(row.get("site")) == site)]
        weekly_scope_rows = [row for row in rows if
                            (operator == "all" or _text(row.get("operator")) == operator) and
                            (team == "all" or _text(row.get("team")) == team)]
        visible_sids = {_text(row.get("sid")) for row in filtered}
        visible_ops = {_text(row.get("operator")) for row in filtered}
        weekly_visible_sids = {_text(row.get("sid")) for row in weekly_scope_rows}
        weekly_visible_ops = {_text(row.get("operator")) for row in weekly_scope_rows}

        log_rows: list[dict[str, Any]] = []
        if filtered or weekly_scope_rows:
            try:
                latest_logs = [dict(row) for row in conn.execute(text(f"""
                    SELECT ranked.sid, ranked.asin, ranked.local_sku, ranked.created_at
                    FROM (
                        SELECT s.sid, l.asin, l.local_sku, l.created_at,
                               ROW_NUMBER() OVER (
                                   PARTITION BY l.shop_name, l.asin, l.local_sku
                                   ORDER BY l.created_at DESC, l.id DESC
                               ) AS rn
                        FROM {RESTOCK_STAGE_ACTION_LOG_TABLE} l
                        JOIN amz_shop_list s ON s.Shop_Name COLLATE utf8mb4_general_ci=l.shop_name
                    ) ranked WHERE ranked.rn=1
                """)).mappings().all()]
                log_rows = [row for row in latest_logs if _text(row.get("sid")) in visible_sids]
            except SQLAlchemyError:
                log_rows = []

    diagnosis_rows: list[dict[str, Any]] = []
    weekly_rows: list[dict[str, Any]] = []
    try:
        recent_diag_dates = db.execute(text("""
            SELECT snapshot_date
            FROM ph_diag_daily_snapshot
            GROUP BY snapshot_date
            ORDER BY snapshot_date DESC
            LIMIT 5
        """)).scalars().all()
        if recent_diag_dates:
            diag_params = {
                f"diag_date{index}": snapshot_date
                for index, snapshot_date in enumerate(recent_diag_dates)
            }
            diag_marks = ",".join(f":diag_date{index}" for index in range(len(recent_diag_dates)))
            candidates = [dict(row) for row in db.execute(text(f"""
                SELECT snapshot_date, sid, asin, sku, action, fulfillable
                FROM ph_diag_daily_snapshot
                WHERE snapshot_date IN ({diag_marks})
            """), diag_params).mappings().all()
                if _text(row.get("sid")) in visible_sids]
            diagnosis_rows = _select_best_diagnosis_rows(filtered, candidates)
        current_week = week_start(date.today())
        weekly_rows = [dict(row) for row in db.execute(text("""
                SELECT i.week_start, i.selected_on, i.sid, i.listing_asin AS asin,
                       i.due_on, i.completed_on, i.evidence,
                       COALESCE(NULLIF(u.full_name,''), u.username) AS operator
                FROM ops_weekly_focus_items i
                JOIN users u ON u.id=i.owner_user_id
                WHERE i.week_start=:week_start
            """), {"week_start": current_week}).mappings().all()
            if _text(row.get("sid")) in weekly_visible_sids
            and _text(row.get("operator")) in weekly_visible_ops]
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(503, "产品经营跟踪数据暂不可用") from exc

    result = build_overview(filtered, diagnosis_rows, log_rows, weekly_rows)
    return {
        "asOf": str(filtered[0].get("snapshot_date")) if filtered else None,
        "filters": filter_values,
        **result,
    }
