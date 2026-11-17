"""内核底层判定 —— 从 app.js 逐字移植,行为必须与 JS 版一致。

★ 这里每个函数都有 `tests/test_builder_parity.py` 的跨语言对拍守着:同一份 JSON
输入,Node 跑 app.js 里的原函数、Python 跑这里的版本,输出必须逐字段相等。
改动任何一个都要先跑对拍,否则就是在制造前后端漂移 —— 那正是下沉要消灭的东西。

移植时几个 JS 语义坑(照抄容易错的):
  · hasValue(0) === true、hasValue(false) === true —— 数值 0 与布尔 false 都算「有值」。
    Python 里直接 `if v:` 会把它们判成空,必须显式判类型。
  · 对象带 value / media_location / quantity 时**递归看那个键**,不看整个对象。
  · 其余对象:只要有一个「非结构键」有值就算有值;结构键 =
    marketplace_id / language_tag / currency / unit(它们自己不构成内容)。
  · 字符串按 trim 后判空,纯空格算空。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional


_STRUCTURAL_KEYS = frozenset({"marketplace_id", "language_tag", "currency", "unit"})


_NUMERIC_KEY_EXCLUDE = frozenset({"currency", "marketplace_id", "language_tag", "unit"})


def has_value(v: Any) -> bool:
    """对齐 app.js `hasValue`。

    ★ 顺序不能调:先 None,再字符串,再数组,再对象,最后兜底 True。
    JS 里 `typeof null === "object"`,靠第一步挡掉;Python 没这问题但保持同序,
    读代码时能和 JS 版逐行对上。
    """
    if v is None:
        return False
    if isinstance(v, str):
        return v.strip() != ""
    if isinstance(v, (list, tuple)):
        return len(v) > 0 and any(has_value(x) for x in v)
    if isinstance(v, dict):
        if "value" in v:
            return has_value(v["value"])
        if "media_location" in v:
            return has_value(v["media_location"])
        if "quantity" in v:
            return has_value(v["quantity"])
        return any(has_value(val) for key, val in v.items() if key not in _STRUCTURAL_KEYS)
    
    return True


def find_numeric_key(items_props: Optional[Dict[str, Any]],
                     exclude_keys: Optional[List[str]] = None) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    if not items_props:
        return None
    exclude = set(_NUMERIC_KEY_EXCLUDE) | set(exclude_keys or [])
    for key in items_props.keys():
        if key in exclude:
            continue
        node = items_props.get(key) or {}
        if isinstance(node, dict) and node.get("type") in ("number", "integer"):
            return key
    return None


def prune_empty_values(value: Any) -> Any:
    """对齐 app.js `pruneEmptyValues`:递归剥掉空值。

    注意它**不是**深拷贝语义的纯函数 —— JS 版对数组/对象都新建容器返回,标量原样返回;
    这里保持同样行为(返回新容器,不原地改)。
    """
    if isinstance(value, (list, tuple)):
        return [x for x in (prune_empty_values(v) for v in value) if has_value(x)]
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        for key, val in value.items():
            cleaned = prune_empty_values(val)
            if has_value(cleaned):
                out[key] = cleaned
        return out
    return value




_META_KEYS = frozenset({"marketplace_id", "language_tag", "id"})


def drop_unit_only_measurements(out: Dict[str, Any],
                                all_props: Optional[Dict[str, Any]]) -> List[str]:
    """See the collaboration README for environment and data scope."""
    dropped: List[str] = []
    for attr in list(out.keys()):
        arr = out.get(attr)
        if not isinstance(arr, list):
            continue
        items_props = ((all_props or {}).get(attr) or {}).get("items", {}).get("properties")
        if not items_props:
            continue
        num_key = find_numeric_key(items_props) if items_props.get("unit") else None
        for item in arr:
            if not isinstance(item, dict):
                continue
            
            for sub_key, sub_schema in items_props.items():
                sub_props = (sub_schema or {}).get("properties") or {}
                if not sub_props.get("value") or not sub_props.get("unit"):
                    continue
                sub = item.get(sub_key)
                if not isinstance(sub, dict):
                    continue
                if has_value(sub.get("value")):
                    continue          
                del item[sub_key]
                dropped.append(f"{attr}.{sub_key}")
            
            if num_key and has_value(item.get("unit")) and not has_value(item.get(num_key)):
                item.pop("unit", None)
                item.pop(num_key, None)
                dropped.append(f"{attr}.{num_key}")
        
        kept = []
        for item in arr:
            if not isinstance(item, dict):
                if has_value(item):
                    kept.append(item)
                continue
            if any(k not in _META_KEYS and has_value(v) for k, v in item.items()):
                kept.append(item)
        if len(kept) != len(arr):
            out[attr] = kept
        if not out.get(attr):
            out.pop(attr, None)
            dropped.append(f"{attr}(整项空)")
    return dropped
