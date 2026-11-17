"""按站点获取两个完整7天报表；不从滚动30天汇总推算周流量。"""
import math
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from pydantic import SecretStr
from sqlalchemy import func

from amz_returns.lwa import LwaAuthorizationError, LwaTemporaryError, LwaTokenClient
from amz_returns.reports_client import ReportsClient
from amz_returns.transport import SpApiRequestError, SpApiTransport
from .weekly_models import WeeklyListingTraffic

REPORT_TYPE = "GET_SALES_AND_TRAFFIC_REPORT"
OPTIONS = {"dateGranularity": "DAY", "asinGranularity": "CHILD"}


class IncompleteReport(ValueError):
    pass


def parse_report(body, start, marketplace_id):
    """日期为 Amazon 站点报表日历标签，end 为周日（含当天）。"""
    end = start + timedelta(days=6)
    if not isinstance(body, dict):
        raise ValueError("周流量报表格式错误")
    spec = body.get("reportSpecification") or {}
    if (spec.get("reportType") != REPORT_TYPE or spec.get("reportOptions") != OPTIONS
            or spec.get("marketplaceIds") != [marketplace_id]
            or str(spec.get("dataStartTime", ""))[:10] != start.isoformat()
            or str(spec.get("dataEndTime", ""))[:10] != end.isoformat()):
        raise ValueError("周流量报表的站点、日期或聚合粒度不一致")
    expected = {(start + timedelta(days=i)).isoformat() for i in range(7)}
    dates = [x.get("date") for x in body.get("salesAndTrafficByDate", [])]
    if len(dates) != 7 or set(dates) != expected:
        raise IncompleteReport("周报日期未齐，缺失：" + "、".join(sorted(expected - set(dates)))
                               if expected - set(dates) else "周报日期重复或超出指定周")
    rows = body.get("salesAndTrafficByAsin")
    if not isinstance(rows, list):
        raise ValueError("周流量报表缺少子ASIN明细")
    metrics, seen = {}, set()
    for row in rows:
        asin = row.get("childAsin")
        if not isinstance(asin, str) or not asin:
            raise ValueError("周流量子ASIN缺失")
        if asin in seen:
            
            
            metrics.pop(asin, None)
            continue
        seen.add(asin)
        units = (row.get("salesByAsin") or {}).get("unitsOrdered")
        sessions = (row.get("trafficByAsin") or {}).get("sessions")
        if any(isinstance(x, bool) or not isinstance(x, (int, float)) or
               not math.isfinite(x) or x < 0 for x in (units, sessions)):
            raise ValueError("周流量指标缺失或无效")
        metrics[asin] = {"units": units, "sessions": sessions}
    return metrics


class TrafficGateway:
    def __init__(self, http):
        from config import config
        cfg = (config.get("listing") or {}).get("sp_api") or {}
        settings = SimpleNamespace(sp_api_client_id=cfg.get("client_id", ""),
                                   sp_api_client_secret=SecretStr(cfg.get("client_secret", "")))
        self.http = http
        self.lwa = LwaTokenClient(settings, http, time.monotonic)
        self.transport = SpApiTransport(http, max_attempts=1)
        self.reports = ReportsClient(self.transport, http)
        self.configured = bool(settings.sp_api_client_id and settings.sp_api_client_secret.get_secret_value()
                               and not settings.sp_api_client_id.startswith("REPLACE_ME")
                               and not settings.sp_api_client_secret.get_secret_value().startswith("REPLACE_ME"))

    def common(self, auth):
        market = auth["marketplace_id"]
        endpoint = ("https://sellingpartnerapi-na.amazon.com" if market in ("ATVPDKIKX0DER", "A2EUQ1WTGCTBG2")
                    else "https://sellingpartnerapi-fe.amazon.com" if market in ("A39IBJ37TRP1C6", "A1VC38T7YXB528")
                    else "https://sellingpartnerapi-eu.amazon.com")
        key = auth["seller_id"] + ":" + market
        async def token():
            return await self.lwa.get_access_token(key, auth["refresh_token"])
        return {"endpoint": endpoint, "token_provider": token, "invalidate_token": lambda: self.lwa.invalidate(key)}

    async def authorize(self, auth):
        if not self.configured:
            raise LwaAuthorizationError("Amazon LWA应用未配置")
        await self.common(auth)["token_provider"]()

    async def create(self, auth, start):
        response = await self.transport.request("POST", **self.common(auth), path="/reports/2021-06-30/reports",
            operation="createReport", json={"reportType": REPORT_TYPE, "marketplaceIds": [auth["marketplace_id"]],
            "reportOptions": OPTIONS, "dataStartTime": start.isoformat() + "T00:00:00Z",
            "dataEndTime": (start + timedelta(days=6)).isoformat() + "T23:59:59Z"})
        value = response.json().get("reportId")
        if not isinstance(value, str) or not value:
            raise ValueError("Amazon报表创建结果未确认")
        return value

    async def recover(self, auth, row):
        params = {"reportTypes": REPORT_TYPE, "pageSize": 100,
                  "createdSince": (row.requested_at.replace(tzinfo=UTC) - timedelta(seconds=5)).isoformat()}
        end = row.week_start + timedelta(days=6)
        matches = set()
        for _ in range(5):
            response = await self.transport.request("GET", **self.common(auth), path="/reports/2021-06-30/reports",
                                                    operation="getReports", params=params)
            body = response.json()
            matches.update(r["reportId"] for r in body.get("reports", [])
                           if str(r.get("dataStartTime", ""))[:10] == row.week_start.isoformat()
                           and str(r.get("dataEndTime", ""))[:10] == end.isoformat()
                           and r.get("marketplaceIds") == [auth["marketplace_id"]] and r.get("reportId"))
            token = body.get("nextToken")
            if not token:
                return next(iter(matches)) if len(matches) == 1 else None
            params = {"nextToken": token}
        return None  

    async def report(self, auth, report_id):
        return await self.reports.get_report(**self.common(auth), report_id=report_id)

    async def download(self, auth, document_id):
        return await self.reports.download_document(**self.common(auth), document_id=document_id, document_format="json")


async def advance(db, row, auth, gateway, now):
    """每次只走一个有界步骤；先持久化创建意图，未知创建只 GET 对账。"""
    if row.seller_id != auth["seller_id"] or row.marketplace_id != auth["marketplace_id"]:
        row.status, row.problem = "blocked", "店铺授权主体发生变化，缓存禁止混用"
        db.commit()
        return
    if row.status in ("complete", "blocked") or row.next_attempt_at > now:
        return
    row.updated_at = now
    creating_post = False
    try:
        if row.status == "new":
            latest = db.query(func.max(WeeklyListingTraffic.requested_at)).filter(
                WeeklyListingTraffic.seller_id == row.seller_id).scalar()
            if latest and now < latest + timedelta(seconds=100):
                row.next_attempt_at = latest + timedelta(seconds=100)
                db.commit()
                return
            await gateway.authorize(auth)
            row.status, row.requested_at = "creating", now
            db.commit()
            creating_post = True
            row.report_id = await gateway.create(auth, row.week_start)
            row.status, row.problem = "requested", None
        elif row.status == "creating":
            recovered = await gateway.recover(auth, row)
            if recovered:
                row.report_id, row.status = recovered, "requested"
            else:
                row.problem = "报表创建结果未确认，系统仅对账、不重复创建"
        elif row.status == "requested":
            report = await gateway.report(auth, row.report_id)
            state = report.get("processingStatus")
            if state == "DONE" and report.get("reportDocumentId"):
                body = await gateway.download(auth, report["reportDocumentId"])
                try:
                    row.metrics = parse_report(body, row.week_start, row.marketplace_id)
                except IncompleteReport as exc:
                    
                    row.problem = f"{exc}；报表{row.report_id}"[:200]
                    row.status, row.report_id = "new", None
                    row.next_attempt_at = now + timedelta(hours=3)
                    db.commit()
                    return
                row.status, row.problem = "complete", None
            elif state in ("FATAL", "CANCELLED"):
                row.status, row.problem = "blocked", "Amazon周流量报表未成功生成"
            elif state not in ("IN_QUEUE", "IN_PROGRESS"):
                row.status, row.problem = "blocked", "Amazon周流量报表状态异常"
        row.next_attempt_at = now + timedelta(seconds=120)
    except SpApiRequestError as exc:
        if exc.status_code == 429:
            if creating_post:
                row.status = "new"  
            row.problem = "Amazon限流，稍后重试"
        elif exc.status_code in (400, 401, 403):
            row.status, row.problem = "blocked", "Amazon报表权限、授权或参数不可用"
        else:
            row.problem = "Amazon报表暂不可确认，稍后重试读取或对账"
        row.next_attempt_at = now + timedelta(minutes=5)
    except LwaAuthorizationError as exc:
        row.status = row.status if isinstance(exc, LwaTemporaryError) else "blocked"
        row.problem = "Amazon授权暂不可用" if isinstance(exc, LwaTemporaryError) else "Amazon授权无效"
        row.next_attempt_at = now + timedelta(minutes=5)
    except Exception:
        
        row.problem = "周流量获取未确认，稍后重试读取或对账"
        row.next_attempt_at = now + timedelta(minutes=5)
    db.commit()


def comparable(rows, members):
    """泛欧必须所有关联站点、两个同长窗口均完整，再求和。缺ASIN不补零。"""
    if not rows or any(old is None or new is None for old, new in rows):
        return {}
    result = {}
    for asin in members:
        if all(asin in old and asin in new for old, new in rows):
            result[asin] = tuple({key: sum(pair[i][asin][key] for pair in rows)
                                  for key in ("units", "sessions")} for i in (0, 1))
    return result


def missing_traffic(rows, shops, members, start):
    """逐ASIN记录缺失站点/周；缺失或重复隔离的明细均不能推断为零。"""
    gaps = []
    for asin in members:
        periods = []
        for shop, pair in zip(shops, rows):
            for first, metrics in zip((start - timedelta(days=7), start), pair):
                if metrics is None or asin not in metrics:
                    periods.append({"shop": shop, "week_start": str(first),
                        "reason": "该周完整报表尚未取得" if metrics is None else
                        "报表中没有可唯一匹配的有效ASIN访客明细（未返回或重复明细已隔离）"})
        if periods:
            gaps.append({"asin": asin, "periods": periods})
    return gaps
