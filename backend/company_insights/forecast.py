"""Conservative, rolling-origin evaluated shop-unit baselines; no new dependency."""
from __future__ import annotations

from datetime import date, timedelta
from math import ceil
from statistics import mean


def _predict(values: list[float], horizon: int, method: str) -> list[float]:
    if method == "weekday":
        return [mean(values[-28 + offset::7]) for offset in range(7)] * (horizon // 7) + [
            mean(values[-28 + offset::7]) for offset in range(horizon % 7)]
    return [mean(values[-28:])] * horizon


def forecast_units(points: list[dict], as_of: date, horizon: int = 28) -> dict:
    by_day = {str(item["day"])[:10]: item.get("units") for item in points}
    days = [as_of - timedelta(days=83 - index) for index in range(84)]
    raw = [by_day.get(day.isoformat()) for day in days]
    present = sum(value is not None for value in raw)
    if present != 84 or any(float(value) < 0 for value in raw if value is not None):
        return {"available": False, "reason": "需连续84天有效店铺销量；缺失日不补零，负销量需核实。",
                "observedDays": present, "requiredDays": 84, "points": []}
    values = [float(value) for value in raw]
    
    origins = (28, 35, 42, 49)
    errors = {}
    for method in ("weekday", "mean28"):
        residuals = []
        scale = 0.0
        for origin in origins:
            actual = values[origin:origin + horizon]
            predicted = _predict(values[:origin], horizon, method)
            residuals.extend(a - p for a, p in zip(actual, predicted))
            scale += sum(abs(value) for value in actual)
        errors[method] = {"mae": mean(abs(value) for value in residuals),
                          "wape": sum(abs(value) for value in residuals) / scale if scale else None,
                          "residuals": residuals}
    method = min(errors, key=lambda key: errors[key]["mae"])
    residuals = sorted(abs(value) for value in errors[method]["residuals"])
    radius = residuals[min(len(residuals) - 1, ceil(len(residuals) * .9) - 1)]
    future = _predict(values, horizon, method)
    return {"available": True, "method": method,
            "methodLabel": {"weekday": "近四周同星期均值", "mean28": "近28天均值"}[method],
            "horizon": horizon, "observedDays": present, "predictedUnits": round(sum(future), 1),
            "backtestWape": errors[method]["wape"], "backtestMae": round(errors[method]["mae"], 2),
            "backtestWindows": len(origins), "intervalLabel": "历史误差90%分位参考带（非校准概率区间）",
            "note": "条件基线：沿用近期价格、广告及供货条件；未校正断货，不代表无约束需求。节日仅作提示。",
            "points": [{"day": (as_of + timedelta(days=index + 1)).isoformat(),
                        "units": round(value, 2), "lower": round(max(0, value - radius), 2),
                        "upper": round(value + radius, 2)} for index, value in enumerate(future)]}
