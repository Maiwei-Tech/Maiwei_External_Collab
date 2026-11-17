"""销量表无记录日，向领星按本站 SID/日期核实零销量，不将查询失败当作零。"""
from datetime import datetime
from math import isfinite
from time import monotonic, sleep

from purchase_warehouse.lingxing_openapi import _request, is_configured

from .weekly_rules import CN_TZ

ENDPOINT = "/erp/sc/data/sales_report/asinDailyLists"


def verify_empty_days(sid, days, *, deadline=None):
    checks, last_request = {}, 0.0
    stopped = "领星销量接口未配置" if not is_configured() else ""
    for day in sorted(days):
        if not stopped:
            sleep(max(0, 1.1 - (monotonic() - last_request)))
            if deadline and datetime.now(CN_TZ) >= deadline:
                stopped = "本次销量核验窗口已结束"
        if stopped:
            checks[day] = {"status": "unverified", "reason": stopped}
            continue
        try:
            last_request = monotonic()
            response = _request(ENDPOINT, {
                "sid": int(sid), "event_date": day, "asin_type": 1, "type": 2,
                "offset": 0, "length": 1000,
            })
            rows, total = response.get("data"), response.get("total")
            if (response.get("code") not in (0, "0", 200)
                    or not isinstance(rows, list) or type(total) is not int
                    or total < len(rows)):
                raise ValueError("invalid sales response")
            units = []
            for row in rows:
                if str(row["sid"]) != str(sid) or row["r_date"] != day:
                    raise ValueError("sales scope mismatch")
                value = float(row["map_value"])
                if not isfinite(value) or value < 0:
                    raise ValueError("invalid sales units")
                units.append(value)
            if any(units):
                status = "not_synced"
            elif len(rows) == total:
                status = "zero"
            else:
                raise ValueError("incomplete sales response")
            checks[day] = {"status": status, "source": ENDPOINT,
                           "request_id": response.get("request_id"),
                           "checked_at": response.get("response_time")}
        except Exception:
            
            stopped = "领星销量查询未成功核实"
            checks[day] = {"status": "unverified", "reason": stopped}
    return checks
