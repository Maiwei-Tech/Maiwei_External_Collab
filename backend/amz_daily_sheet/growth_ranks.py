"""只对翻倍 ASIN 补官方排名；限速、429 重试，认证失败不反复请求同店。"""
import asyncio
from datetime import datetime
from time import monotonic

from listing.services.sp_api_client import SpApiError
from restock_board.weekly_focus_rank import fetch_catalog_ranks

from .weekly_rules import CN_TZ


def unavailable(reason):
    return {"ranks": [], "asOf": None, "source": "amazon_catalog", "reason": reason}


async def enrich(result, auth, *, deadline=None):
    stopped = "当前店铺未匹配唯一有效 SP-API 授权" if not auth else ""
    last_request = 0.0
    for item in result["alerts"]:
        if deadline and datetime.now(CN_TZ) >= deadline:
            stopped = "本次排名取数窗口已结束"
        if stopped:
            item["ranking"] = unavailable(stopped)
            continue
        for attempt in range(3):
            await asyncio.sleep(max(0, 0.6 - (monotonic() - last_request)))
            if deadline and datetime.now(CN_TZ) >= deadline:
                stopped = "本次排名取数窗口已结束"
                item["ranking"] = unavailable(stopped)
                break
            last_request = monotonic()
            try:
                item["ranking"] = await asyncio.to_thread(fetch_catalog_ranks,
                    sid=str(result["route"]["sid"]), asin=item["asin"], auth=auth)
                break
            except SpApiError as exc:
                if exc.status_code == 429 and attempt < 2:
                    await asyncio.sleep(2 ** attempt)
                    continue
                if exc.status_code in (401, 403):
                    stopped = "Amazon 授权核验失败，待修复后重查排名"
                item["ranking"] = unavailable(stopped or "Amazon 排名查询暂不可用")
                break
            except RuntimeError:
                stopped = "Amazon 登录授权失败，待修复后重查排名"
                item["ranking"] = unavailable(stopped)
                break
            except Exception:
                item["ranking"] = unavailable("Amazon 排名查询暂不可用")
                break
    result["rank_missing_count"] = sum(
        not {"大类", "子类"} <= {rank["kind"] for rank in item.get("ranking", {}).get("ranks", [])}
        for item in result["alerts"])
    return result
