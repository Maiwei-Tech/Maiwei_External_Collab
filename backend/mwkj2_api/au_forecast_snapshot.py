"""Read and combine precomputed AU forecast snapshots without model runtime."""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Sequence


def decode_snapshot_payload(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8")
    payload = json.loads(str(value or "{}"))
    if not isinstance(payload, dict) or not isinstance(payload.get("series"), list):
        raise ValueError("invalid AU forecast snapshot payload")
    return payload


def _sum_optional(values: Sequence[Any]) -> float | None:
    numbers = [float(value) for value in values if value is not None]
    return round(sum(numbers), 2) if numbers else None


def _wape(actual: Sequence[float], predicted: Sequence[float]) -> float | None:
    denominator = sum(abs(value) for value in actual)
    if denominator <= 0:
        return None
    return sum(abs(a - p) for a, p in zip(actual, predicted)) / denominator * 100


def _grade(sales_wape: float | None, profit_wape: float | None) -> str:
    available = [value for value in (sales_wape, profit_wape) if value is not None]
    if not available:
        return "D"
    score = max(available)
    return "A" if score <= 10 else "B" if score <= 20 else "C" if score <= 35 else "D"


def aggregate_snapshot_payloads(payloads: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    items = list(payloads)
    if not items:
        raise ValueError("no AU forecast snapshots available")
    if len(items) == 1:
        return items[0]

    dates = sorted({row.get("date") for item in items for row in item.get("series", []) if row.get("date")})
    by_payload = [{row.get("date"): row for row in item.get("series", [])} for item in items]
    series: List[Dict[str, Any]] = []
    fields = (
        "sales_actual", "sales_backtest", "profit_actual", "profit_backtest",
        "sales_forecast", "sales_lower", "sales_upper",
        "profit_forecast", "profit_lower", "profit_upper",
    )
    for day in dates:
        rows = [mapping.get(day, {}) for mapping in by_payload]
        phase = "forecast" if any(row.get("phase") == "forecast" for row in rows) else "actual"
        merged: Dict[str, Any] = {"date": day, "phase": phase}
        for field in fields:
            merged[field] = _sum_optional([row.get(field) for row in rows])
        series.append(merged)

    actual_rows = [row for row in series if row["phase"] == "actual"]
    forecast_rows = [row for row in series if row["phase"] == "forecast"]
    sales_actual_bt, sales_pred_bt, profit_actual_bt, profit_pred_bt = [], [], [], []
    for row in actual_rows:
        if row.get("sales_backtest") is not None:
            sales_actual_bt.append(float(row.get("sales_actual") or 0))
            sales_pred_bt.append(float(row["sales_backtest"]))
        if row.get("profit_backtest") is not None:
            profit_actual_bt.append(float(row.get("profit_actual") or 0))
            profit_pred_bt.append(float(row["profit_backtest"]))
    sales_wape = _wape(sales_actual_bt, sales_pred_bt)
    profit_wape = _wape(profit_actual_bt, profit_pred_bt)
    actual_sales = sum(float(row.get("sales_actual") or 0) for row in actual_rows)
    actual_profit = sum(float(row.get("profit_actual") or 0) for row in actual_rows)
    forecast_sales = sum(float(row.get("sales_forecast") or 0) for row in forecast_rows)
    forecast_profit = sum(float(row.get("profit_forecast") or 0) for row in forecast_rows)

    def change(current: float, previous: float) -> float | None:
        return round((current - previous) / abs(previous) * 100, 1) if previous else None

    first = items[0]
    return {
        "as_of_date": max(item.get("as_of_date", "") for item in items),
        "actual_start_date": min(item.get("actual_start_date", "9999-12-31") for item in items),
        "forecast_start_date": min(item.get("forecast_start_date", "9999-12-31") for item in items),
        "forecast_end_date": max(item.get("forecast_end_date", "") for item in items),
        "model": {
            "name": "precomputed_shop_ensemble",
            "training_days": first.get("model", {}).get("training_days"),
            "backtest_days": first.get("model", {}).get("backtest_days"),
            "interval_level": first.get("model", {}).get("interval_level", 80),
            "sales_model": "ShopEnsemble",
            "profit_model": "ShopEnsemble",
            "snapshot_members": len(items),
        },
        "quality": {
            "grade": _grade(sales_wape, profit_wape),
            "sales_wape": round(sales_wape, 1) if sales_wape is not None else None,
            "profit_wape": round(profit_wape, 1) if profit_wape is not None else None,
        },
        "summary": {
            "actual_sales": round(actual_sales, 2),
            "forecast_sales": round(forecast_sales, 2),
            "forecast_daily_sales": round(forecast_sales / len(forecast_rows), 1) if forecast_rows else 0,
            "sales_change_pct": change(forecast_sales, actual_sales),
            "actual_profit_cny": round(actual_profit, 2),
            "forecast_profit_cny": round(forecast_profit, 2),
            "profit_change_pct": change(forecast_profit, actual_profit),
        },
        "series": series,
    }
