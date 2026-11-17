"""产品运营终端主队列的纯业务规则。

数据库层只需要提供当前授权范围内的轻量候选行与每个经营身份的最新动作；
本模块负责保守合并、状态派生、稳定排序和分页。保持纯函数，便于与前端旧规则
做逐项对账，也避免为了分页先 enrich 全量产品。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from fnmatch import translate as wildcard_regex
from math import ceil, inf, isfinite
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple


OPS_QUEUE_SORT_VERSION = "work_priority_grade_review_v2"
OPS_QUEUE_STATES = ("pending", "review", "tracking", "blocked", "quiet")
OPS_QUEUE_FILTER_STATES = ("all", "pending", "review", "tracking", "blocked")
OPS_QUEUE_REVIEW_DAYS = 14
OPS_NEW_PRODUCT_ACTION_DAYS = 30


def search_match_summary(rows, terms):
    """Count search terms once across the full filtered result, before pagination."""
    unique = {}
    for term in terms:
        term = str(term).strip()
        if term:
            unique.setdefault(term.casefold(), term)
    
    wildcard = {'%': '*', '_': '?', '*': '[*]', '?': '[?]', '[': '[[]', ']': '[]]'}
    patterns = {key: re.compile(wildcard_regex('*' + ''.join(wildcard.get(char, char) for char in key) + '*'))
                for key in unique}
    remaining = set(unique)
    for row in rows:
        for member in (row, *(row.get('panEuMembers') or [])):
            values = [str(member.get(field) or '').casefold() for field in
                      ('asin', 'sellerSku', 'sku', 'localSku', 'name', 'englishName')]
            remaining.difference_update(key for key in tuple(remaining)
                                        if any(patterns[key].match(value) for value in values))
        if not remaining:
            break
    return dict(terms=list(unique.values()), inputCount=len(unique), matchedCount=len(unique) - len(remaining),
                unmatchedTerms=[value for key, value in unique.items() if key in remaining], resultCount=len(rows))

OPS_DIAGNOSIS_ACTIONS = ("强制清仓", "止损清仓", "优化广告", "观察", "加码")
PAN_EU_FIELDS = (
    "displayShop", "panEu", "panEuMembers", "panEuSalesComplete",
    "fba", "reserved", "fbaInboundWorking", "fbaInboundShipped", "fbaInboundReceiving",
    "inventoryEvidence", "s7", "s14", "s30", "s90", "rate", "rateSource", "rateWindow",
    "salesSource", "stockDays",
)


def _normalized_text(value: Any) -> str:
    return str(value or "").strip().casefold()


def _normalized_asin(value: Any) -> str:
    return str(value or "").strip().upper()


def shipping_stock_key(row: Dict[str, Any]) -> Tuple[str, ...]:
    return tuple(_normalized_text(row.get(key)) for key in (
        "sid", "shop", "operator", "asin", "sellerSku", "localSku"))


def has_execution_restock_suggestion(row: Dict[str, Any], *, execution_views=None) -> bool:
    """Formal procurement or dispatch; optionally reuse this row's computed views."""
    if '_executionQueue' in row:
        compact = row['_executionQueue']
        return compact['hasRestockSuggestion'] and all(
            _normalized_text(row.get(key))
            and _normalized_text(compact['identity'].get(key)) == _normalized_text(row.get(key))
            for key in ('shop', 'asin', 'sellerSku', 'localSku'))
    advice = row.get("executionAdvice") or {}
    if (row.get("executionAdviceStatus") != "available"
            or advice.get("version") != "restock-execution-v1"):
        return False
    identity = advice.get("identity") or {}
    if any(not _normalized_text(row.get(key))
           or _normalized_text(identity.get(key)) != _normalized_text(row.get(key))
           for key in ("shop", "asin", "sellerSku", "localSku")):
        return False

    def positive_channels(channels):
        values = [(channels or {}).get(key) for key in ("air", "kahang", "sea", "total")]
        return (all(isinstance(value, (int, float)) and not isinstance(value, bool)
                    and isfinite(value) and value >= 0 and value == int(value) for value in values)
                and sum(values[:3]) == values[3] and values[3] > 0)

    procurement = advice.get("procurement") or {}
    from restock_board.supply_filters import matches_execution_view
    return bool(
        (procurement.get("status") in {
            "review_purchase", "verify_supply_before_purchase", "wait_consolidation"}
         and positive_channels(procurement.get("formalChannels")))
        or (execution_views['dispatch'] if execution_views is not None
            else matches_execution_view(row, "dispatch")))


def compact_execution_fields(row, match):
    """Retain validated classification scalars, never the source model tree."""
    from restock_board.supply_filters import execution_view_summary

    candidate = dict(row, **match)
    candidate.pop('_executionQueue', None)
    summary = execution_view_summary(candidate)
    advice = match.get('executionAdvice') or {}
    identity = advice.get('identity') or {}
    inventory = advice.get('inventory') or {}
    return dict(match, executionAdvice=None, _executionQueue=dict(
        views=summary['views'],
        hasRestockSuggestion=has_execution_restock_suggestion(dict(candidate, **{
            key: identity.get(key) for key in ('shop', 'asin', 'sellerSku', 'localSku')}),
            execution_views=summary['views']),
        identity={key: identity.get(key)
                  for key in ('shop', 'asin', 'sellerSku', 'localSku')},
        hasAllocation=summary['hasAllocation'],
        scope=advice.get('source', {}).get('scope', 'puhuo'),
        inventory={key: inventory.get(key) for key in ('immediateSellable', 'immediateCoverageDays')},
        localTotal=advice.get('shipping', {}).get('localChannels', {}).get('total')))


def _to_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _to_float(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _merge_key(row: Dict[str, Any]) -> Optional[Tuple[str, str, str, str]]:
    key = (
        _normalized_text(row.get("shop")),
        _normalized_asin(row.get("asin")),
        _normalized_text(row.get("sellerSku")),
        _normalized_text(row.get("localSku")),
    )
    return key if all(key) else None


def _pan_eu_candidate_key(row):
    key = _merge_key(row)
    sid = _normalized_text(row.get("sid"))
    return (sid, *key) if sid and key else None


def _matches_personal_offer_keys(row, keys):
    if keys is None:
        return True
    from restock_board.personal_tags import offer_key
    return any(offer_key(member.get("sid"), member.get("asin"), member.get("sellerSku")) in keys
               for member in [row, *(row.get("panEuMembers", []) if row.get("panEu") else [])])


def _group_by_merge_key(
    rows: Iterable[Dict[str, Any]],
) -> Dict[Tuple[str, str, str, str], List[Dict[str, Any]]]:
    groups: Dict[Tuple[str, str, str, str], List[Dict[str, Any]]] = {}
    for row in rows:
        key = _merge_key(row)
        if key is not None:
            groups.setdefault(key, []).append(row)
    return groups


def diagnosis_totals(
    diagnosis_rows: Iterable[Dict[str, Any]],
    *,
    sid_filter: Optional[Iterable[Any]],
    operator_names: Optional[Iterable[str]],
    shop: Optional[str],
    operator: Optional[str],
    team_shops: Optional[Iterable[str]],
) -> Dict[str, int]:
    """See the collaboration README for environment and data scope."""
    sids = None if sid_filter is None else {_normalized_text(v) for v in sid_filter}
    names = None if operator_names is None else {_normalized_text(v) for v in operator_names}
    shop_value = _normalized_text(shop)
    operator_value = _normalized_text(operator)
    shops = None if team_shops is None else {_normalized_text(v) for v in team_shops}
    totals = {key: 0 for key in OPS_DIAGNOSIS_ACTIONS}
    for row in diagnosis_rows or []:
        action = _normalized_text(row.get("action"))
        row_shop = _normalized_text(row.get("shop"))
        row_operator = _normalized_text(row.get("operator"))
        if action not in totals:
            continue
        if sids is not None and _normalized_text(row.get("sid")) not in sids:
            continue
        if names is not None and row_operator not in names:
            continue
        if shop_value and shop_value != "all" and row_shop != shop_value:
            continue
        if operator_value and operator_value != "all" and row_operator != operator_value:
            continue
        if shops is not None and row_shop not in shops:
            continue
        totals[action] += 1
    return totals


def _diagnosis_key(row: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    key = (
        _normalized_text(row.get("sid")),
        _normalized_asin(row.get("asin")),
        _normalized_text(row.get("sku") or row.get("localSku")),
    )
    return key if all(key) else None


def _has_safe_write_target(row: Dict[str, Any]) -> bool:
    """写入必须同时具备来源 ID、完整经营身份和唯一 SID。"""
    return bool(
        row.get("canSave")
        and _to_int(row.get("restockId")) > 0
        and _merge_key(row) is not None
        and _normalized_text(row.get("sid"))
        and _normalized_text(row.get("operator"))
    )


def merge_ops_queue_candidates(
    restock_rows: List[Dict[str, Any]],
    grade_rows: List[Dict[str, Any]],
    restock_support_rows: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """复刻前端现行的保守合并，不在单页内判断唯一性。

    只有 shop + ASIN + Seller SKU + local SKU 都完整、两侧各唯一且 SID
    不冲突时，等级行才继承 restock 写入目标。其余行宁可分开显示。
    ``restock_rows`` controls visible standalone rows. ``restock_support_rows`` may
    include hidden rows used only to resolve a unique writable target for a visible
    grade candidate.
    """

    grade_groups = _group_by_merge_key(grade_rows)
    restock_groups = _group_by_merge_key(
        restock_rows if restock_support_rows is None else restock_support_rows
    )
    consumed_restock_ids = set()
    merged: List[Dict[str, Any]] = []

    for grade_row in grade_rows:
        key = _merge_key(grade_row)
        grade_candidates = grade_groups.get(key, []) if key is not None else []
        restock_candidates = restock_groups.get(key, []) if key is not None else []
        restock_row = restock_candidates[0] if restock_candidates else None
        grade_sid = _normalized_text(grade_row.get("sid"))
        restock_sid = _normalized_text(
            restock_row.get("sid") if restock_row else None
        )
        sid_compatible = not grade_sid or not restock_sid or grade_sid == restock_sid

        if (
            len(grade_candidates) == 1
            and len(restock_candidates) == 1
            and restock_row is not None
            and sid_compatible
        ):
            item = {
                **grade_row,
                **restock_row,
                "kind": "merged",
                "sourceId": _to_int(grade_row.get("sourceId")),
                "restockId": _to_int(restock_row.get("restockId")),
                "gradeSnapshotId": _to_int(grade_row.get("gradeSnapshotId")),
                "sid": restock_row.get("sid") or grade_row.get("sid") or "",
                "grade": grade_row.get("grade") or "",
                "shelfTime": (
                    restock_row.get("shelfTime")
                    or grade_row.get("shelfTime")
                    or ""
                ),
                "canSave": _has_safe_write_target(restock_row),
            }
            merged.append(item)
            consumed_restock_ids.add(_to_int(restock_row.get("sourceId")))
        else:
            missing = [label for field, label in (
                ("sid", "店铺SID"), ("shop", "店铺"), ("asin", "ASIN"),
                ("sellerSku", "Seller SKU"), ("localSku", "本地SKU"),
                ("operator", "运营归属")) if not _normalized_text(grade_row.get(field))]
            reason = ("identity_missing" if missing else
                      "identity_conflict" if len(grade_candidates) > 1 or len(restock_candidates) > 1 or not sid_compatible else
                      "recommendation_missing")
            merged.append({**grade_row, "kind": "grade", "canSave": False,
                           "blockingReason": reason, "missingIdentityFields": missing})

    for restock_row in restock_rows:
        if _to_int(restock_row.get("sourceId")) not in consumed_restock_ids:
            merged.append({**restock_row, "kind": "restock"})

    return merged


def _action_exact_key(
    shop: Any,
    operator: Any,
    asin: Any,
    seller_sku: Any,
    local_sku: Any,
) -> Tuple[str, str, str, str, str]:
    return (
        _normalized_text(shop),
        _normalized_text(operator),
        _normalized_asin(asin),
        _normalized_text(seller_sku),
        _normalized_text(local_sku),
    )


def _action_product_key(
    shop: Any,
    asin: Any,
    seller_sku: Any,
    local_sku: Any,
) -> Tuple[str, str, str, str]:
    return (
        _normalized_text(shop),
        _normalized_asin(asin),
        _normalized_text(seller_sku),
        _normalized_text(local_sku),
    )


def _is_later_action(
    candidate: Dict[str, Any], current: Optional[Dict[str, Any]]
) -> bool:
    if current is None:
        return True
    candidate_time = str(candidate.get("createdAt") or "")
    current_time = str(current.get("createdAt") or "")
    return candidate_time > current_time or (
        candidate_time == current_time
        and _to_int(candidate.get("id")) > _to_int(current.get("id"))
    )


def _latest_action_indexes(
    logs: Iterable[Dict[str, Any]],
) -> Tuple[
    Dict[Tuple[str, str, str, str, str], Dict[str, Any]],
    Dict[Tuple[str, str, str, str], Dict[str, Any]],
]:
    exact: Dict[Tuple[str, str, str, str, str], Dict[str, Any]] = {}
    without_operator: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    for log in logs:
        if not (
            _normalized_text(log.get("shop"))
            and _normalized_asin(log.get("asin"))
            and _normalized_text(log.get("sellerSku"))
            and _normalized_text(log.get("localSku"))
        ):
            continue
        if _normalized_text(log.get("operator")):
            key = _action_exact_key(
                log.get("shop"),
                log.get("operator"),
                log.get("asin"),
                log.get("sellerSku"),
                log.get("localSku"),
            )
            if _is_later_action(log, exact.get(key)):
                exact[key] = log
        else:
            key = _action_product_key(
                log.get("shop"),
                log.get("asin"),
                log.get("sellerSku"),
                log.get("localSku"),
            )
            if _is_later_action(log, without_operator.get(key)):
                without_operator[key] = log
    return exact, without_operator


def _latest_action_for_item(
    row: Dict[str, Any],
    exact: Dict[Tuple[str, str, str, str, str], Dict[str, Any]],
    without_operator: Dict[Tuple[str, str, str, str], Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    if not (
        _normalized_text(row.get("shop"))
        and _normalized_asin(row.get("asin"))
        and _normalized_text(row.get("sellerSku"))
        and _normalized_text(row.get("localSku"))
    ):
        return None
    exact_log = exact.get(
        _action_exact_key(
            row.get("shop"),
            row.get("operator"),
            row.get("asin"),
            row.get("sellerSku"),
            row.get("localSku"),
        )
    )
    fallback_log = without_operator.get(
        _action_product_key(
            row.get("shop"),
            row.get("asin"),
            row.get("sellerSku"),
            row.get("localSku"),
        )
    )
    if exact_log is None:
        return fallback_log
    if fallback_log is None:
        return exact_log
    return fallback_log if _is_later_action(fallback_log, exact_log) else exact_log


def _parse_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text_value = str(value or "").strip()
    if not text_value:
        return None
    try:
        return date.fromisoformat(text_value[:10])
    except ValueError:
        return None


def _review_date(log: Optional[Dict[str, Any]]) -> Optional[date]:
    if not log:
        return None
    explicit = _parse_date(log.get("nextDate"))
    if explicit is not None:
        return explicit
    created = _parse_date(log.get("createdAt"))
    return created + timedelta(days=OPS_QUEUE_REVIEW_DAYS) if created else None


def _is_new_product(row: Dict[str, Any], as_of_date: date) -> bool:
    shelf_date = _parse_date(row.get("shelfTime"))
    if shelf_date is None:
        return False
    listing_days = (as_of_date - shelf_date).days + 1
    return 1 <= listing_days <= OPS_NEW_PRODUCT_ACTION_DAYS


def _needs_decision(row: Dict[str, Any], as_of_date: date) -> bool:
    grade = str(row.get("grade") or "").strip().upper()
    suggested = _to_float(row.get("inputSuggestTotal")) or 0.0
    return (
        suggested > 0
        or grade.endswith(("C", "D"))
        or _is_new_product(row, as_of_date)
    )


def _grade_change_state(row: Dict[str, Any], log: Dict[str, Any]) -> Optional[str]:
    """Compare the current grade with the saved decision baseline, not another offer."""
    before = str(log.get("grade") or "").strip().upper()
    after = str(row.get("grade") or "").strip().upper()
    ranks = {grade: rank for rank, grade in enumerate(("S", "A", "B", "C", "D"))}
    old_rank = ranks.get(before.removeprefix("新"))
    new_rank = ranks.get(after.removeprefix("新"))
    if old_rank is None or new_rank is None or before == after:
        return None
    return "pending" if new_rank > old_rank else "review"


def _queue_state(
    row: Dict[str, Any], log: Optional[Dict[str, Any]], as_of_date: date
) -> Tuple[str, Optional[date]]:
    if not row.get("canSave"):
        return "blocked", _review_date(log)
    if log is None:
        return ("pending" if _needs_decision(row, as_of_date) else "quiet"), None
    due = _review_date(log)
    changed_state = _grade_change_state(row, log)
    if changed_state:
        return changed_state, due
    if due is not None and due <= as_of_date:
        return "review", due
    return "tracking", due


def _sort_key(row: Dict[str, Any]) -> Tuple[Any, ...]:
    priority = {
        "pending": 0,
        "review": 1,
        "tracking": 2,
        "blocked": 3,
        "quiet": 4,
    }
    stock_days = _to_float(row.get("stockDays"))
    suggested = _to_float(row.get("inputSuggestTotal")) or 0.0
    return (
        priority.get(str(row.get("queueState")), 99),
        stock_days if stock_days is not None else inf,
        -suggested,
        _normalized_text(row.get("shop")),
        _normalized_text(row.get("sid")),
        _normalized_asin(row.get("asin")),
        _normalized_text(row.get("sellerSku")),
        _normalized_text(row.get("localSku")),
        str(row.get("kind") or ""),
        _to_int(row.get("sourceId")),
    )


def _cluster_variants(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """把同一父 ASIN 的变体排到一起,组内保持原优先级。

    组的位置由**组内最紧急成员**决定(输入已按 _sort_key 排好,组首次出现即最优),
    所以聚拢不会把紧急品往后压 —— 只是把它的兄弟一起带上来,让运营一次判断整组
    (变体通常同批采购、同批发货)。

    组键带上 queueState:聚拢只在同一状态段内发生,不会把 quiet 的变体拉进
    pending 段,状态分段语义与 stateCounts 都不受影响。
    父 ASIN 未知(单品/listing 无记录)时组键退回自身身份 = 单元素组,行为不变。
    """
    order: Dict[Tuple[str, str, str], int] = {}
    groups: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
    for index, row in enumerate(rows):
        parent = _normalized_asin(row.get("variantParent"))
        group_key = (
            str(row.get("queueState") or ""),
            _normalized_text(row.get("sid")) or _normalized_text(row.get("shop")),
            parent
            or "#%s|%s"
            % (
                _normalized_asin(row.get("asin")),
                _normalized_text(row.get("sellerSku")),
            ),
        )
        if group_key not in groups:
            groups[group_key] = []
            order[group_key] = index
        groups[group_key].append(row)
    return [
        row
        for group_key in sorted(groups, key=lambda k: order[k])
        for row in groups[group_key]
    ]


def build_ops_queue_page(
    *,
    restock_rows: List[Dict[str, Any]],
    grade_rows: List[Dict[str, Any]],
    restock_support_rows: Optional[List[Dict[str, Any]]] = None,
    latest_action_logs: List[Dict[str, Any]],
    state: str,
    page: int,
    size: int,
    as_of_date: Optional[date] = None,
    personal_offer_keys=None,
    weekly_offer_deadlines=None,
    weekly_offer_priorities=None,
    listing_rows=None,
    include_state_pages=False,
    include_weekly_execution=False,
    diagnosis_rows=None,
    diagnosis_action="all",
    restock_suggestion="all",
    execution_view="all",
    shipping_stock_loader=None,
    search_terms=(),
) -> Dict[str, Any]:
    """返回精确状态计数和当前页的轻量候选描述。"""

    normalized_state = str(state or "all").strip().lower()
    if normalized_state not in OPS_QUEUE_FILTER_STATES:
        raise ValueError(f"unsupported queue state: {state}")
    normalized_diagnosis_action = str(diagnosis_action or "all").strip()
    if normalized_diagnosis_action != "all" and normalized_diagnosis_action not in OPS_DIAGNOSIS_ACTIONS:
        raise ValueError(f"unsupported diagnosis action: {diagnosis_action}")
    if restock_suggestion not in ("all", "yes", "no", "purchase", "shipping_stock"):
        raise ValueError("unsupported restock suggestion filter")
    from restock_board.execution_advice import VIEWS, matches_execution_view
    if execution_view not in VIEWS:
        raise ValueError("unsupported execution view")
    safe_page = max(1, _to_int(page))
    safe_size = min(100, max(1, _to_int(size)))
    today = as_of_date or date.today()
    exact_logs, fallback_logs = _latest_action_indexes(latest_action_logs)

    filtered: List[Dict[str, Any]] = []
    counts = {key: 0 for key in OPS_QUEUE_STATES}
    pending_breakdown = {key: 0 for key in ("promotion", "stopLoss", "supply", "other")}
    diagnosis_counts = {key: 0 for key in OPS_DIAGNOSIS_ACTIONS}
    weekly_execution_items: List[Dict[str, Any]] = []
    active_pending_items: List[Dict[str, Any]] = []
    current_week = (today - timedelta(days=today.weekday())).isoformat()
    diagnosis_by_key = {}
    for row in diagnosis_rows or []:
        action = str(row.get("action") or "").strip()
        key = _diagnosis_key(row)
        if key is not None and action in OPS_DIAGNOSIS_ACTIONS:
            diagnosis_by_key[key] = action
    candidates = merge_ops_queue_candidates(
        restock_rows,
        grade_rows,
        restock_support_rows,
    )
    
    
    pools = {key: row for row in listing_rows or [] if row.get("panEu")
             and (key := _pan_eu_candidate_key(row)) is not None}
    members = {key: primary for primary, row in pools.items()
               for member in row.get("panEuMembers", [])
               if (key := _pan_eu_candidate_key(member)) is not None}
    grouped_candidates = []
    for candidate in candidates:
        key = _pan_eu_candidate_key(candidate)
        if key in members and members[key] != key:
            continue
        if key in pools:
            candidate.update({field: pools[key][field] for field in PAN_EU_FIELDS if field in pools[key]})
        grouped_candidates.append(candidate)
    candidates = grouped_candidates
    from restock_board.personal_tags import offer_key
    seen = {offer_key(r.get("sid"), r.get("asin"), r.get("sellerSku")) for r in candidates}
    for row in listing_rows or []:
        key = offer_key(row.get("sid"), row.get("asin"), row.get("sellerSku"))
        if key not in seen:
            candidates.append(dict(row))
            seen.add(key)
    stock_by_offer = {}
    if restock_suggestion == "shipping_stock" and shipping_stock_loader is not None:
        stock_candidates = [row for row in candidates if has_execution_restock_suggestion(row)
                            and matches_execution_view(row, execution_view)
                            and _matches_personal_offer_keys(row, personal_offer_keys)]
        if stock_candidates:
            stock_by_offer = shipping_stock_loader(stock_candidates)
    for candidate in candidates:
        latest_log = _latest_action_for_item(candidate, exact_logs, fallback_logs)
        from restock_board.execution_problems import recorded_clearance
        stop = recorded_clearance(candidate, latest_log, today)
        if stop:
            candidate['executionStop'] = stop
        from restock_board.restock_remark import apply_restock_remark, remark_from_log
        apply_restock_remark(candidate, (latest_log or {}).get('restockRemark')
                             or remark_from_log(latest_log))
        if not matches_execution_view(candidate, execution_view):
            continue
        
        if not _matches_personal_offer_keys(candidate, personal_offer_keys):
            continue
        suggested_quantity = _to_float(candidate.get("inputSuggestTotal"))
        has_suggestion = suggested_quantity is not None and suggested_quantity > 0
        if restock_suggestion == "shipping_stock":
            stock = stock_by_offer.get(shipping_stock_key(candidate), {})
            stock_quantity = stock.get("currentShippingStockQuantity")
            if not (has_execution_restock_suggestion(candidate)
                    and stock.get("currentShippingStockStatus") == "available"
                    and isinstance(stock_quantity, (int, float)) and not isinstance(stock_quantity, bool)
                    and isfinite(stock_quantity) and stock_quantity > 0):
                continue
            candidate.update(stock)
        elif restock_suggestion == "purchase":
            if '_executionQueue' in candidate:
                if not matches_execution_view(candidate, 'purchase'):
                    continue
            else:
                procurement = (candidate.get("executionAdvice") or {}).get("procurement", {})
                quantity = (procurement.get("formalChannels") or {}).get("total")
                if not (procurement.get("status") in {
                        "review_purchase", "verify_supply_before_purchase", "wait_consolidation"}
                        and isinstance(quantity, (int, float)) and not isinstance(quantity, bool)
                        and isfinite(quantity) and quantity > 0):
                    continue
        elif restock_suggestion != "all" and (
                suggested_quantity is None or suggested_quantity < 0
                or has_suggestion != (restock_suggestion == "yes")):
            continue
        remark_stopped = (candidate.get("restockRemark") or {}).get("choice") == "no"
        diagnosis = diagnosis_by_key.get(_diagnosis_key(candidate))
        if remark_stopped and diagnosis == "加码":
            diagnosis = None
        candidate["diagnosisAction"] = diagnosis
        if diagnosis:
            diagnosis_counts[diagnosis] += 1
        if normalized_diagnosis_action != "all" and diagnosis != normalized_diagnosis_action:
            continue
        candidate["canSave"] = _has_safe_write_target(candidate)
        queue_state, due = _queue_state(candidate, latest_log, today)
        grade_changed = bool(candidate["canSave"] and latest_log
                             and _grade_change_state(candidate, latest_log))
        from restock_board.personal_tags import offer_key
        focus_key = (candidate.get("operator"), *offer_key(candidate.get("sid"),
            candidate.get("asin"), candidate.get("sellerSku")))
        candidate["weeklyPriority"] = (weekly_offer_priorities or {}).get(focus_key)
        priority = candidate["weeklyPriority"] or {}
        selected = _parse_date(priority.get("selectedOn"))
        last_recorded = _parse_date((latest_log or {}).get("createdAt"))
        if (not grade_changed and priority.get("kind") == "promotion" and queue_state == "review"
                and selected is not None and last_recorded is not None
                and last_recorded < selected):
            
            
            queue_state = "pending"
        if weekly_offer_deadlines is not None and queue_state in {"pending", "quiet"}:
            from restock_board.personal_tags import offer_key
            weekly_due = weekly_offer_deadlines.get((
                candidate.get("operator"), *offer_key(candidate.get("sid"),
                    candidate.get("asin"), candidate.get("sellerSku"))))
            if weekly_due is not None:
                queue_state = "review" if today > weekly_due else "pending"
                due = weekly_due
            elif queue_state == "pending":
                
                
                
                
                queue_state = "review" if grade_changed else "quiet"
        if remark_stopped and queue_state != "blocked":
            
            queue_state, due = "quiet", None
        if include_weekly_execution and (priority or queue_state == "pending"):
            completed = bool(
                selected is not None
                and last_recorded is not None
                and last_recorded >= selected
            )
            current_pending = queue_state == "pending"
            execution_item = {
                "sid": str(candidate.get("sid") or ""),
                "asin": str(candidate.get("asin") or ""),
                "sellerSku": str(candidate.get("sellerSku") or ""),
                "localSku": str(candidate.get("localSku") or ""),
                "name": str(candidate.get("name") or candidate.get("localSku") or candidate.get("asin") or ""),
                "shop": str(candidate.get("shop") or ""),
                "operator": str(candidate.get("operator") or ""),
                "kind": str(priority.get("kind") or "other"),
                "action": str(priority.get("action") or ""),
                "weekStart": str(priority.get("weekStart") or "") or None,
                "dueOn": str((weekly_offer_deadlines or {}).get(focus_key) or "") or None,
                "completedOn": last_recorded.isoformat() if completed else None,
                "processed": completed,
                "currentPending": current_pending,
                "status": (
                    "reopened" if completed and current_pending
                    else "remaining" if current_pending
                    else "completed" if completed
                    else "other"
                ),
            }
            if priority.get("weekStart") == current_week:
                weekly_execution_items.append(execution_item)
            if current_pending:
                active_pending_items.append(execution_item)
        candidate["queueState"] = queue_state
        candidate["latestActionLog"] = latest_log
        candidate["reviewDate"] = due.isoformat() if due else None
        counts[queue_state] += 1
        if queue_state == "pending":
            category = {"promotion": "promotion", "ads": "stopLoss", "supply": "supply"}.get(
                None if grade_changed else priority.get("kind"), "other")
            pending_breakdown[category] += 1
        in_pool = weekly_offer_deadlines is not None and normalized_state == "blocked" and queue_state == "quiet"
        if include_state_pages or normalized_state == "all" or queue_state == normalized_state or in_pool:
            filtered.append(candidate)

    counts["all"] = sum(counts[key] for key in OPS_QUEUE_STATES)
    if weekly_offer_deadlines is not None:
        
        
        counts["blocked"] += counts["quiet"]
    def paginate(selected_state, requested_page):
        selected = [row for row in filtered if selected_state == "all"
                    or row["queueState"] == selected_state
                    or (weekly_offer_deadlines is not None and selected_state == "blocked"
                        and row["queueState"] == "quiet")]
        selected.sort(key=_sort_key)
        selected = _cluster_variants(selected)
        total = len(selected)
        total_pages = max(1, ceil(total / safe_size))
        current_page = min(requested_page, total_pages)
        start = (current_page - 1) * safe_size
        payload = {
            "items": selected[start:start + safe_size],
            "stateCounts": counts,
            "pendingBreakdown": pending_breakdown,
            "diagnosisCounts": diagnosis_counts,
            "pagination": {
                "page": current_page, "size": safe_size, "total": total,
                "totalPages": total_pages, "hasPrevious": current_page > 1,
                "hasNext": current_page < total_pages,
            },
            "searchSummary": search_match_summary(selected, search_terms) if search_terms else None,
            "asOfDate": today.isoformat(),
            "sortVersion": OPS_QUEUE_SORT_VERSION,
        }
        if include_weekly_execution:
            ordered = sorted(weekly_execution_items, key=lambda item: (
                not item["currentPending"],
                not item["processed"],
                item["operator"],
                item["localSku"] or item["asin"],
            ))
            completed = sum(bool(item["processed"]) for item in ordered)
            remaining = len(active_pending_items)
            reopened = sum(
                bool(item["processed"] and item["currentPending"])
                for item in ordered
            )
            payload["weeklyExecution"] = {
                "weekStart": current_week,
                "total": len(ordered),
                "completed": completed,
                "remaining": remaining,
                "reopened": reopened,
                "items": ordered,
                "currentWeekItems": ordered,
                "pendingItems": sorted(active_pending_items, key=lambda item: (
                    item["operator"], item["localSku"] or item["asin"]
                )),
            }
        return payload

    result = paginate(normalized_state, safe_page)
    if include_state_pages:
        result["statePages"] = {state: paginate(state, 1)
                                for state in ("pending", "review", "tracking", "blocked", "all")}
    return result
