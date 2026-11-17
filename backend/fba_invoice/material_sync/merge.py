"""逐 SKU、逐字段三方比较；删除与首轮空白不猜测。"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
from typing import Any


FIELDS = ("erp_name", "name_en", "name_cn", "material", "hs_code", "sale_url", "unit_price",
          "unit_weight", "unit", "purchase_price", "image")
LABELS = dict(zip(FIELDS, ("领星中文名称", "英文品名", "中文品名", "材质", "海关编码", "销售链接",
                          "申报单价", "单件重量", "单位", "采购单价", "图片")))
NUMERIC = {"unit_price", "unit_weight", "purchase_price"}


class SyncError(RuntimeError):
    pass


class UnknownWrite(SyncError):
    """已经尝试外部写入，无法确定是否完成。"""


def value(name: str, raw: Any) -> Any:
    """数值比较不受 3 / 3.0 / '3.00' 影响；HS/SKU 保留前导零。"""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if isinstance(raw, bool):
        raise SyncError(f"{LABELS.get(name, name)}不能是布尔值")
    if isinstance(raw, (list, dict)):
        if isinstance(raw, list):
            raw = "".join(str(v.get("link") or v.get("text") or "") if isinstance(v, dict)
                          else str(v) for v in raw)
        else:
            raw = str(raw.get("link") or raw.get("text") or "")
    if str(raw).strip() in {"#N/A", "#REF!", "#VALUE!", "#DIV/0!", "#NAME?", "#NUM!"}:
        raise SyncError(f"{LABELS.get(name, name)}是公式错误")
    if name in NUMERIC:
        try:
            number = Decimal(str(raw).strip())
        except InvalidOperation:
            raise SyncError(f"{LABELS[name]}不是有效数字") from None
        if not number.is_finite():
            raise SyncError(f"{LABELS[name]}不是有限数字")
        rendered = float(number)
        if not math.isfinite(rendered) or Decimal(str(rendered)) != number:
            raise SyncError(f"{LABELS[name]}超出表格可保真的数值范围")
        return format(number.normalize(), "f")
    if name == "hs_code" and isinstance(raw, (int, float)):
        number = Decimal(str(raw))
        if number.is_finite() and number == number.to_integral_value():
            return str(int(number))
    return str(raw).strip() or None


@dataclass
class Snapshot:
    rows: dict[str, dict]
    version: str
    positions: dict[str, int] = field(default_factory=dict)
    errors: list[dict] = field(default_factory=list)
    duplicates: list[dict] = field(default_factory=list)
    columns: dict[str, int] = field(default_factory=dict)
    exists: bool = True
    last_row: int = 1


@dataclass(frozen=True)
class Change:
    side: str
    sku: str
    field: str
    before: Any
    after: Any
    reason: str


@dataclass
class Plan:
    local_version: str
    online_version: str
    changes: list[Change] = field(default_factory=list)
    holds: list[dict] = field(default_factory=list)
    conflicts: list[dict] = field(default_factory=list)
    baseline: dict[str, dict] = field(default_factory=dict)

    def json(self):
        return asdict(self)

    @property
    def digest(self):
        return hashlib.sha256(json.dumps(self.json(), sort_keys=True, ensure_ascii=False,
                                         separators=(",", ":")).encode()).hexdigest()


def compare(local: Snapshot, online: Snapshot, baseline: dict[str, dict], *,
            fill_initial_blanks: bool = False) -> Plan:
    plan = Plan(local.version, online.version)
    blocked = {(side, e["sku"], e["field"]) for side, snap in (("local", local), ("online", online))
               for e in snap.errors if "sku" in e and "field" in e}
    plan.holds.extend({"kind": "source_error", "side": side, **e}
                      for side, snap in (("local", local), ("online", online)) for e in snap.errors)
    plan.holds.extend({"kind": "duplicate_sku", "side": side, **e}
                      for side, snap in (("local", local), ("online", online)) for e in snap.duplicates)

    for sku in sorted(set(local.rows) | set(online.rows) | set(baseline)):
        left, right, old = local.rows.get(sku), online.rows.get(sku), baseline.get(sku)
        if left is None or right is None:
            if old is not None:
                plan.holds.append({"kind": "row_deleted", "sku": sku,
                                   "side": "both" if left is right is None else
                                   ("local" if left is None else "online")})
                continue
            present, side = (right, "local") if left is None else (left, "online")
            if present is not None:
                safe = {f: present.get(f) for f in FIELDS
                        if not any((s, sku, f) in blocked for s in ("local", "online"))}
                plan.changes.append(Change(side, sku, "__row__", None, safe, "new_sku"))
                plan.baseline[sku] = safe
            continue

        merged = {}
        for name in FIELDS:
            if any((s, sku, name) in blocked for s in ("local", "online")):
                continue
            a, b = left.get(name), right.get(name)
            established = old is not None and name in old
            previous = old.get(name) if established else None
            if established and previous is not None and (a is None or b is None):
                plan.holds.append({"kind": "field_deleted", "sku": sku, "field": name,
                                   "local": a, "online": b, "baseline": previous,
                                   "side": "both" if a is b is None else
                                   ("local" if a is None else "online")})
                continue
            if a == b:
                merged[name] = a
                continue
            if not established:
                if a is None or b is None:
                    if not fill_initial_blanks:
                        plan.holds.append({"kind": "initial_blank", "sku": sku, "field": name,
                                           "local": a, "online": b})
                        continue
                    chosen, side = (b, "local") if a is None else (a, "online")
                    reason = "initial_fill"
                else:
                    chosen, side, reason = b, "local", "initial_online_priority"
            else:
                local_changed, online_changed = a != previous, b != previous
                if local_changed and not online_changed:
                    chosen, side, reason = a, "online", "local_changed"
                else:
                    chosen, side, reason = b, "local", "online_changed"
                    if local_changed and online_changed:
                        reason = "conflict_online_priority"
                        plan.conflicts.append({"sku": sku, "field": name, "local": a,
                                               "online": b, "baseline": previous})
            plan.changes.append(Change(side, sku, name, a if side == "local" else b, chosen, reason))
            merged[name] = chosen
        if merged:
            plan.baseline[sku] = merged
    return plan


def verified_baseline(plan: Plan, local: Snapshot, online: Snapshot) -> dict[str, dict]:
    """只有两侧实际回读一致的字段才能推进基线；空白待核不被误盖章。"""
    verified = {}
    for sku, fields in plan.baseline.items():
        if sku not in local.rows or sku not in online.rows:
            raise SyncError(f"{sku} 尚未在两侧回读确认")
        for name, expected in fields.items():
            if local.rows[sku].get(name) != expected or online.rows[sku].get(name) != expected:
                raise SyncError(f"{sku} 的{LABELS[name]}写后核验不一致")
        verified[sku] = fields
    return verified
