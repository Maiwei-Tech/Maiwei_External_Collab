
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import os
import tempfile
import threading
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo
from typing import Any, Dict, Optional

from fastapi import (APIRouter, Body, Depends, File, HTTPException, Query,
                     Request, UploadFile)
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from auth.dependencies import get_current_active_user
from auth.models import User
from database import get_db
from portal.menu_access import require_menu, require_any_menu
from auth.utils import is_admin
from product_lifecycle.services import logistics_config as cfg
from product_lifecycle.services import logistics_geo as geo
from product_lifecycle.services import lifecycle_query as lq
from product_lifecycle.services import new_arrival as na
from product_lifecycle.services import new_arrival_store as nastore
from product_lifecycle.services import logistics_quotes as quotes
from product_lifecycle.services import logistics_stats as stats
from product_lifecycle.services import quote_store as qstore
from product_lifecycle.services.quote_weekly import period_quotes
from product_lifecycle.services import quote_documents as qdocs
from product_lifecycle.services import shipment_flow as flow
from product_lifecycle.services import logistics_candidates as cands
from product_lifecycle.services import logistics_modes as tmodes
from product_lifecycle.services import logistics_recommend as reco
from product_lifecycle.services import logistics_evidence as reco_evidence
from product_lifecycle.services import logistics_trial as trial
from product_lifecycle.services import logistics_verify as verify
from product_lifecycle.services import logistics_ai as ailog

router = APIRouter(prefix="/api/product-lifecycle", tags=["产品生命全周期"])

CACHE_TTL = int(os.environ.get("LGI_CACHE_TTL", "600"))
_cache: Dict[str, Any] = {"at": 0, "rows": None, "profiles": None,
                          "ov": None, "ov_at": 0}
_lock = threading.Lock()

_MENU = require_any_menu("product_lifecycle", "logistics_bi_view", "logistics_quote_manage")
_MANAGE_MENU = require_menu("product_lifecycle")
_QUOTE_MANAGE = require_any_menu("product_lifecycle", "logistics_quote_manage")

from product_lifecycle.quote_import_router import router as quote_import_router
router.include_router(quote_import_router)


def _engine():
    """复用门户已有的业务库(mwkj MySQL)连接,不自建连接池。"""
    from listing.db import get_db_engine
    return get_db_engine()


def _overrides():
    """See the collaboration README for environment and data scope."""
    with _lock:
        if _cache["ov"] is not None and (time.time() - _cache["ov_at"]) < CACHE_TTL:
            return _cache["ov"]
    m = {}
    try:
        from database import get_db
        gen = get_db()
        db = next(gen, None)
        try:
            m = verify.load_overrides(db)
        finally:
            gen.close()
    except Exception as e:                                    # noqa: BLE001
        print(f"[product_lifecycle] 取人工校验值失败(看板照常出,只是不含人工补的):{e}")
    with _lock:
        _cache.update({"ov": m, "ov_at": time.time()})
    return m


def _data(force: bool = False):
    """返回 (rows, profiles)。**已经把人工校验值合进去了。**

    ★ 合并不能改缓存里的原始行:apply_overrides 是原地改的,直接喂缓存对象会把
      「原始值」永久污染掉,下次就分不清哪些是库里本来有的、哪些是人工补的。
      所以有人工值时先浅拷贝一份再合,并且**重算 profiles** ——
      只合行不重算画像的话,时效/排名用的还是旧数字,等于白补。
    """
    with _lock:
        fresh = (not force) and _cache["rows"] is not None and \
            (time.time() - _cache["at"]) < CACHE_TTL
        raw_rows = _cache["rows"] if fresh else None
        raw_profiles = _cache["profiles"] if fresh else None
    if raw_rows is None:
        raw_rows = stats.load_rows(_engine())
        raw_profiles = stats.channel_profiles(raw_rows)
        with _lock:
            _cache.update({"at": time.time(), "rows": raw_rows,
                           "profiles": raw_profiles})
    ov = _overrides()
    if not ov:
        return raw_rows, raw_profiles
    rows = [dict(r) for r in raw_rows]
    verify.apply_overrides(rows, ov)
    return rows, stats.channel_profiles(rows)






@router.get("/lifecycle/coverage")
def lc_coverage(_=Depends(_MANAGE_MENU)):
    """十个锚点各覆盖多少 SKU。页面顶部显示,让人一眼知道哪些节点有数据。"""
    return lq.coverage(_engine())


@router.get("/lifecycle/node/{sku}/{kind}")
def lc_node(sku: str, kind: str, _=Depends(_MANAGE_MENU)):
    """一个节点的细节:里程碑 + 业务明细(采购单/发货单/上架店铺…)+ 操作与变更。"""
    d = lq.node_detail(_engine(), sku, kind)
    if not d:
        raise HTTPException(404, "节点不存在")
    return d


@router.get("/lifecycle/filters")
def lc_filters(_=Depends(_MANAGE_MENU)):
    """筛选条要的:阶段计数 + 开发人 + 排序选项。"""
    return lq.filters(_engine())


@router.get("/lifecycle/list")
def lc_list(stage: str = "", q: str = "", developer: str = "", sort: str = "developer",
            page: int = 1, page_size: int = Query(40, le=200), _=Depends(_MANAGE_MENU)):
    return lq.list_timelines(_engine(), stage=stage, search=q, developer=developer,
                             sort=sort, page=page, page_size=page_size)


@router.get("/lifecycle/timeline/{sku}")
def lc_timeline(sku: str, _=Depends(_MANAGE_MENU)):
    data = lq.get_timeline(_engine(), sku)
    if not data:
        
        raise HTTPException(404, f"{sku} 没有生命周期记录。要么 SKU 不存在,"
                                 f"要么夜里的 rebuild_lifecycle 还没跑到它")
    return data


@router.get("/lifecycle/activity/{sku}")
def lc_activity(sku: str, limit: int = Query(200, le=500), _=Depends(_MANAGE_MENU)):
    return lq.get_activity(_engine(), sku, limit=limit)


@router.get("/lifecycle/funnel")
def lc_funnel(_=Depends(_MANAGE_MENU)):
    return lq.funnel(_engine())


@router.get("/lifecycle/cycle-stats")
def lc_cycle_stats(_=Depends(_MANAGE_MENU)):
    return lq.cycle_stats(_engine())












@router.get("/new-arrivals/summary")
def na_summary(db: Session = Depends(get_db), _=Depends(_MANAGE_MENU)):
    """筛选条那颗按钮要的数:能发多少、没货多少、按滞留分档多少。"""
    plans = nastore.load_all(db)
    out = na.summary(_engine(), plans)
    out["planStats"] = nastore.stats(db)
    return out


@router.get("/new-arrivals")
def na_list(scope: str = "actionable", developer: str = "", operator: str = "",
            bucket: str = "", q: str = "", page: int = 1,
            page_size: int = Query(40, le=200),
            db: Session = Depends(get_db), _=Depends(_MANAGE_MENU)):
    """待发货清单。scope: actionable(有货,默认) / nostock / skipped / all。"""
    plans = nastore.load_all(db)
    return na.list_new_arrivals(_engine(), plans=plans, scope=scope,
                                developer=developer, operator=operator,
                                bucket=bucket, search=q, page=page,
                                page_size=page_size)


@router.get("/new-arrivals-shops")
def na_shops(_=Depends(_MANAGE_MENU)):
    """能选的发货店铺 —— 取「我们真的发过货的店」,不是店铺表全量。

    ★ 路径故意不写成 /new-arrivals/shops:那会被上面 /new-arrivals/{sku} 吃掉
      (FastAPI 按注册顺序匹配,shops 会当成一个 sku)。
    """
    return {"shops": na.ship_shops(_engine())}


@router.get("/new-arrivals/{sku}")
def na_detail(sku: str, db: Session = Depends(get_db), _=Depends(_MANAGE_MENU)):
    """单品的发货安排。不在候选集里 → 404(它不需要发货,不是出错)。"""
    d = na.detail_for(_engine(), sku, nastore.load_one(db, sku))
    if not d:
        raise HTTPException(404, f"{sku} 不在待发货清单里")
    return d


@router.post("/new-arrivals/{sku}/plan")
def na_save_plan(sku: str, payload: Dict[str, Any] = Body(...),
                 db: Session = Depends(get_db),
                 user: User = Depends(get_current_active_user),
                 _=Depends(_MANAGE_MENU)):
    """定发货店铺 / 改状态 / 写备注。

    ★ 只写**这次传了**的字段:没传的键保持原样。全字段覆盖的话,
      前端漏传 note 就会静默清掉别人写的备注。
    ★ 建议只在第一次落库时留痕(见 new_arrival_store.save),
      它要记的是「人做决定当时看到的建议」,不是现在的。
    """
    status = payload.get("status")
    if status is not None and status not in na.STATUS_LABELS:
        raise HTTPException(400, "status 只能是 %s" % "/".join(na.STATUS_LABELS))

    
    cur = na.detail_for(_engine(), sku)
    if not cur:
        raise HTTPException(404, f"{sku} 不在待发货清单里,不能给它定发货安排")
    sug = cur.get("suggestion") or {}

    try:
        row = nastore.save(
            db, sku,
            target_shop=payload.get("targetShop"),
            status=status,
            note=payload.get("note"),
            suggested_shop=sug.get("shop"),
            suggest_basis=sug.get("basis"),
            actor_uid=getattr(user, "id", None),
            actor_name=getattr(user, "full_name", "") or getattr(user, "username", ""),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return na.detail_for(_engine(), sku, row)






@router.get("/overview")
def overview(_=Depends(_MENU)):
    rows, profiles = _data()
    return {"overview": stats.overview(rows, profiles),
            "scenes": [{"key": k, "label": v} for k, v in cfg.SCENE_LABELS.items()],
            "cached_at": _cache["at"], "cache_ttl": CACHE_TTL}


@router.get("/channels")
def channels(scene: str = Query("balanced"), carrier: Optional[str] = None,
             country: Optional[str] = None, _=Depends(_MENU)):
    rows, profiles = _data()
    ps = stats.score_profiles([dict(p) for p in profiles], scene)
    for p in ps:
        p.update(geo.parse_channel(p["channel"]))
    if carrier:
        ps = [p for p in ps if p["carrier"] == carrier]
    if country:
        ps = [p for p in ps if p.get("country") == country]
    return {"scene": scene, "label": cfg.SCENE_LABELS.get(scene, scene),
            "weights": cfg.SCENE_WEIGHTS.get(scene),
            "min_sample": cfg.MIN_SAMPLE_FOR_RANK, "channels": ps}


@router.get("/channels/by-country")
def channels_by_country(scene: str = Query("balanced"),
                        carrier: Optional[str] = None, country: Optional[str] = None,
                        _=Depends(_MENU)):
    """按目的国分组的渠道榜:每个国家内部谁第一、谁第二。

    ★ 和 /channels 的区别不只是排版:组内**重新归一化**打分,名次会跟全局榜不一样。
      理由见 stats.rank_by_country ——「全公司哪条渠道最好」和「要发英国该选哪条」
      是两个问题,不能用同一份归一化回答。
    country 与总榜使用同一筛选口径,留空时展示全部国家。
    """
    _rows, profiles = _data()
    ps = stats.score_profiles([dict(p) for p in profiles], scene)
    for p in ps:
        p.update(geo.parse_channel(p["channel"]))
    if carrier:
        ps = [p for p in ps if p["carrier"] == carrier]
    if country:
        ps = [p for p in ps if p.get("country") == country]
    return {"scene": scene, "label": cfg.SCENE_LABELS.get(scene, scene),
            "weights": cfg.SCENE_WEIGHTS.get(scene),
            "min_sample": cfg.MIN_SAMPLE_FOR_RANK,
            "countries": stats.rank_by_country(ps, scene)}











def _external_auth(request: Request):
    """See the collaboration README for environment and data scope."""
    import hmac
    key = (os.environ.get("LOGISTICS_API_KEY") or "").strip()
    given = (request.headers.get("X-Api-Key") or "").strip()
    if given:
        if not key:
            raise HTTPException(503, "服务端没有配置 LOGISTICS_API_KEY,X-Api-Key 这条路没开")
        
        if not hmac.compare_digest(given, key):
            raise HTTPException(401, "X-Api-Key 不对")
        return {"via": "api_key"}

    
    
    
    
    ah = request.headers.get("Authorization") or ""
    if not ah.lower().startswith("bearer "):
        raise HTTPException(401, "需要门户登录态(Authorization: Bearer),或在请求头带 X-Api-Key")
    from portal.menu_access import require_menu_eager
    require_menu_eager("product_lifecycle")(ah.split(" ", 1)[1].strip())
    return {"via": "portal_session"}



_FLAGS_ALREADY_IN_CAVEATS = ("measured_shared", "cost_from_quote")


def _evidence_caveats(c: Dict[str, Any]) -> list:
    """See the collaboration README for environment and data scope."""
    return ["%s:%s" % (f["label"], f["detail"])
            for f in reco_evidence.evidence_flags(c)
            if f["code"] not in _FLAGS_ALREADY_IN_CAVEATS]


@router.get("/recommend/ai")
def recommend_ai(request: Request,
                 country: str = Query(..., description="目的国,取 /recommend/filters 的 countries"),
                 preference: str = Query("most_used", description="当前统一按 most_used 推荐;兼容旧偏好参数"),
                 transport: Optional[str] = Query(None, description="air/sea/land/rail,不传=不限"),
                 use_ai: bool = Query(True, alias="ai",
                                      description="兼容旧参数;当前票数推荐不调用 AI")):
    """当前统一按同国同运输方式的本年实际票数推荐,无人工配额或试跑覆盖。"""
    _external_auth(request)
    if preference not in reco.PREFERENCES:
        raise HTTPException(400, "preference 只能是:%s" % "、".join(reco.PREFERENCE_ORDER))
    
    return _recommend_ai_result(country=country, preference="most_used",
                                transport=transport, use_ai=False)


def _recommend_ai_result(*, country: str, preference: str,
                         transport: Optional[str], use_ai: bool):
    """See the collaboration README for environment and data scope."""
    if preference not in reco.PREFERENCES:
        raise HTTPException(400, "preference 只能是:%s" % "、".join(reco.PREFERENCE_ORDER))
    if transport and transport not in tmodes.TRANSPORT_LABELS:
        raise HTTPException(400, "transport 只能是:%s" % "、".join(tmodes.TRANSPORT_ORDER))

    history_first = preference == "most_used"
    pool = _candidates(history_first=True) if history_first else _candidates()
    
    
    
    
    
    
    
    
    country = (country or "").strip()
    valid = [c for c in ((r["country"] or "").strip()
                         for r in cands.countries_of(pool)) if c]
    if country not in valid and history_first:
        
        valid = [c for c in ((r["country"] or "").strip()
                             for r in cands.countries_of(_candidates())) if c]
    if country not in valid:
        raise HTTPException(400, "country 只能是:%s(取 /recommend/filters 的 countries)"
                                 % "、".join(valid))

    
    
    
    
    
    
    engine_req = reco.recommend(pool, preference=preference,
                                country=country, transport=transport)
    engine = engine_req
    top = engine.get("top")
    is_fallback, fallback_basis, fallback_note = False, "none", None
    no_result_basis = None
    blocked_from = engine_req          
    t_label = engine_req.get("transport_label") or "不限方式"

    def _no_result_cause(eng):
        """没有首推时的成因。★ 停发和硬门槛可以**同时**存在,不能用 elif 串起来 ——
        串起来的话 suspended 一非空就吃掉 excluded,于是「有 2 条渠道好好活着、
        只是没过急补的波动闸」被报成「全部已停发,请找货代确认复发时间」,
        而唯一真正可行动的那句「改用 preference=fast 再查一次」被整条吞掉。"""
        s, e = eng.get("suspended") or [], eng.get("excluded") or []
        if s and e:
            return "suspended_and_gate_excluded"
        if s:
            return "all_suspended"
        if e:
            return "gate_excluded"
        return None

    if not top and history_first:
        
        has_live_quotes = bool((engine_req.get("groups") or {}).get("quoted"))
        no_result_basis = ("no_shipment_history" if has_live_quotes
                           else _no_result_cause(engine_req) or "no_shipment_history")
    elif not top:
        g_req = engine_req.get("groups") or {}
        thin = g_req.get("thin") or []
        cause = _no_result_cause(engine_req)
        if thin:
            
            
            
            
            top = dict(thin[0], caveats=reco.caveats_for(thin[0], g_req,
                                                         is_engine_top=False))
            is_fallback, fallback_basis = True, "thin_only"
            fallback_note = (
                "%s · %s 下没有样本达标的渠道,只有 %d 条样本不足的(各不到 %d 票,"
                "不参与排名)。下面这条仅供知道有这条路,不是可以据以放量的结论。"
                % (country, t_label, len(thin), cfg.MIN_SAMPLE_FOR_RANK))
        elif cause:
            no_result_basis = cause
        elif transport:
            engine = reco.recommend(pool, preference=preference,
                                    country=country, transport=None)
            top = engine.get("top")
            g2 = engine.get("groups") or {}
            if not top and g2.get("thin"):
                top = dict(g2["thin"][0], caveats=reco.caveats_for(
                    g2["thin"][0], g2, is_engine_top=False))
            if top:
                is_fallback, fallback_basis = True, "relaxed_transport"
                fallback_note = (
                    "%s · %s 下没有任何渠道(不是停发,是我们和货代都没有这条线),"
                    "已放宽运输方式重算。下面这条是【%s】,**不是你请求的%s**。%s"
                    % (country, t_label, top.get("transport_label") or "?", t_label,
                       ("而且它只有 %d 票、样本不足,不参与排名 —— 两重降级叠在一起了。"
                        % (top.get("shipments") or 0)) if top.get("tier") == "thin" else ""))
            else:
                
                
                
                
                no_result_basis = _no_result_cause(engine) or "country_empty"
                blocked_from = engine
                engine = engine_req
        else:
            no_result_basis = "country_empty"

    groups = engine.get("groups") or {}
    
    
    
    
    
    
    
    
    
    top_src = (groups.get(top.get("tier")) or [None])[0] if top else None
    
    
    
    
    counts = dict(engine_req.get("counts") or {},
                  suspended=len(engine_req.get("suspended") or []),
                  excluded=len(engine_req.get("excluded") or []))
    base = {
        "query": {"country": country, "transport": transport,
                  "transport_label": engine_req.get("transport_label"),
                  "preference": preference,
                  "preference_label": engine_req.get("preference_label")},
        "counts": counts,
        "min_sample": cfg.MIN_SAMPLE_FOR_RANK,
        
        
        
        "no_result_basis": None,
        "reason": None,
        "blocked": [],
        "blocked_scope": None,      
        "blocked_counts": {"suspended": 0, "excluded": 0, "truncated": False},
        "disclaimer": ("当前按同国同运输方式的本年实际发货票数推荐,不是性价比最优结论;"
                       "没有人工配额、AI 改选或新渠道试跑。" if history_first else
                       "所有数字来自我们自己的发货记录与货代报价,由规则引擎计算;"
                       "AI 只做选择与解释,不参与任何计算。"
                       "evidence=quoted 表示这条渠道我们一票都没发过,时效是货代承诺值。"),
    }

    def _out(c, src=None):
        """把一条候选整理成对外形状。

        ★ src = 这条候选在 groups 里的**原行**。`c` 有时是副本(recommendation
          和 engine_top 都是 dict(row, caveats=...) 复制出来的),而
          bigger_sample_alt 靠**对象身份**排除自己 —— 传副本那道身份门就是空的。
          ⚠️ 老实说清楚:**今天传副本也不会出错**,自己够不着自己的 3 倍票数
          (门槛见 bigger_sample_alt)。传 src 是第二道门,防的是有人把那个倍数
          调低 —— 调到 1 倍时副本会把**自己**点名成自己的「更稳妥的备选」,
          而那句话读起来完全通顺。不传 src 就说明 c 本身就是原行。
        """
        src = c if src is None else src
        same = groups.get(c.get("tier")) or []
        
        
        
        
        
        alt = reco.bigger_sample_alt(src, groups)
        return {
            
            
            "key": cands.cand_key(c),
            "quote_id": c.get("quote_id"),
            "country": c.get("country"),
            "carrier": c.get("carrier"), "channel": c.get("channel"),
            "transport": c.get("transport"), "transport_label": c.get("transport_label"),
            "evidence": c.get("tier"),          
            "shipments": c.get("shipments"),
            "days_p50": c.get("days_p50"), "days_p90": c.get("days_p90"),
            "days_mean": c.get("days_mean"),
            
            
            
            
            
            
            "days_sd": c.get("days_sd_raw", c.get("days_sd")),
            "cost_per_kg": c.get("cost_per_kg"),
            "sign_coverage": c.get("sign_coverage"),
            "score": c.get("score"), "score_basis": c.get("score_basis"),
            
            
            
            "score_comparable": not history_first and len(same) >= 2,
            "confidence": c.get("confidence"),
            
            
            
            
            
            "measured_shared": bool(c.get("measured_shared")),
            "measured_shared_with": c.get("measured_shared_with"),
            "suspended": c.get("suspended"),
            "quote_date": c.get("quote_date"), "aging_text": c.get("aging_text"),
            "safer_alternative": (None if alt is None else {
                "key": cands.cand_key(alt),
                "quote_id": alt.get("quote_id"),
                "carrier": alt.get("carrier"), "channel": alt.get("channel"),
                "shipments": alt.get("shipments"), "score": alt.get("score"),
                "evidence": alt.get("tier"),
            }),
            
            
            
            
            
            
            
            "caveats": list(c.get("caveats") or []) or (
                reco.caveats_for(src, groups, is_engine_top=(src is top_src))
                if history_first else _evidence_caveats(c)),
        }

    if not top:
        
        
        
        
        n_susp = len(blocked_from.get("suspended") or [])
        n_excl = len(blocked_from.get("excluded") or [])
        same_scope = blocked_from is engine_req
        scope = t_label if same_scope else "全部运输方式"
        _rows = ((blocked_from.get("suspended") or [])
                 + (blocked_from.get("excluded") or []))
        blocked = [{"carrier": c.get("carrier"), "channel": c.get("channel"),
                    
                    "transport": c.get("transport"),
                    "transport_label": c.get("transport_label"),
                    "reason": c.get("excluded_reason") or "已停发"}
                   for c in _rows][:8]
        
        
        
        
        
        blocked_scope = "requested_transport" if same_scope else "all_transports"
        blocked_counts = {"suspended": n_susp, "excluded": n_excl,
                          "truncated": len(_rows) > len(blocked)}
        _gate = ("%s · %s 下 %d 条候选没通过「%s」的硬门槛(急补赌不起尾部,波动超标的"
                 "直接出局)—— 按这个口径无人合格,可以改用 preference=fast 再查一次。"
                 % (country, scope, n_excl, engine_req.get("preference_label")))
        _susp = ("%s · %s 下我们有 %d 条渠道,但**全部已停发** —— 停发的渠道一律不推。"
                 "这不是「没有这条路」,是这条路目前走不了,请找货代确认复发时间。"
                 % (country, scope, n_susp))
        reason = {
            "no_shipment_history": (
                "%s · %s 下没有今年至今可用的实际发货记录,无法推荐历史发货最多的渠道;"
                "不会自动更换运输方式,请确认目的国、运输方式或人工选择报价渠道"
                % (country, t_label)),
            "all_suspended": _susp,
            "gate_excluded": _gate,
            
            
            "suspended_and_gate_excluded":
                ("%s · %s 下 %d 条已停发、另 %d 条没通过「%s」的硬门槛,合起来没有可推的。"
                 "停发的要找货代问复发时间;被门槛挡的那几条是活的,改用 "
                 "preference=fast 再查一次就能出结果。"
                 % (country, scope, n_susp, n_excl, engine_req.get("preference_label"))),
        }.get(no_result_basis,
              "%s · %s 下没有任何渠道 —— 换个运输方式,或先让货代把这条线的报价补进来"
              % (country, t_label))
        return dict(base, ok=False, recommendation=None, alternatives=[],
                    is_fallback=False, fallback_basis="none", fallback_note=None,
                    no_result_basis=no_result_basis, reason=reason, blocked=blocked,
                    blocked_scope=blocked_scope, blocked_counts=blocked_counts,
                    engine_top=None,
                    ai={"available": False, "why": "没有候选渠道,不需要分析"})

    if history_first:
        ai = {"available": False, "why": "默认按实际发货票数推荐,不调用 AI 改选渠道"}
    elif not use_ai:
        ai = {"available": False, "why": "调用方传了 ai=false,已跳过 AI 分析"}
    elif fallback_basis == "relaxed_transport":
        
        
        
        ai = {"available": False,
              "why": "降级结果(已放宽运输方式)不做 AI 解释,以免模型为未被请求的运输方式背书"}
    else:
        
        
        
        
        ai = ailog.analyse(dict(engine, top=top), country=country,
                           transport=transport, preference=preference)

    allc = [c for t in ("measured", "quoted", "thin") for c in (groups.get(t) or [])]
    picked, picked_src = top, top_src
    pick_key = ai.get("pick_key") if ai.get("available") else None
    for c in (allc if pick_key else []):
        
        
        
        if cands.cand_key(c) != pick_key:
            continue
        picked_src = c
        
        
        
        
        
        picked = dict(c, caveats=reco.caveats_for(
            c, groups, is_engine_top=(c is top_src)))
        break

    
    if history_first:
        alts = sorted([c for t in ("measured", "thin") for c in groups.get(t, [])
                       if c is not picked_src and c.get("shipments", 0) > 0],
                      key=reco.shipment_order)[:4]
    else:
        alts = [c for c in (groups.get(picked.get("tier")) or []) if c is not picked_src][:4]
    
    
    
    
    
    
    
    
    
    
    trial_pick = None
    trial_note = None
    lane_key = "%s|%s" % (country, transport or "any")
    if (picked_src is top_src and engine_req.get("mode") != reco.RECO_MODE_MOST_USED
            and trial.should_trial(lane_key)):
        cand = trial.pick_candidate(groups, top_src or top)
        if cand is not None:
            trial_pick = cand
            trial_note = trial.trial_note(cand, top_src or top)
    if trial_pick is not None:
        engine_row = _out(picked, picked_src)
        
        trial_out = _out(dict(trial_pick,
                              caveats=([trial_note] if trial_note else [])
                              + reco.caveats_for(trial_pick, groups,
                                                 is_engine_top=False)),
                         trial_pick)
        return dict(base,
                    ok=True,
                    recommendation=trial_out,
                    alternatives=[_out(c) for c in
                                  (groups.get(trial_pick.get("tier")) or [])
                                  if c is not trial_pick][:4],
                    ai=ai,
                    engine_top=engine_row,
                    is_fallback=is_fallback,
                    fallback_basis=fallback_basis,
                    fallback_note=fallback_note)

    return dict(base,
                ok=True,
                
                
                recommendation=_out(picked, picked_src),
                
                
                alternatives=[_out(c) for c in alts],
                ai=ai,
                engine_top=None if picked_src is top_src else _out(top, top_src),
                is_fallback=is_fallback,
                fallback_basis=fallback_basis,
                fallback_note=fallback_note)


@router.get("/verify/summary")
def verify_summary(_=Depends(_MENU)):
    """校验页首屏:缺口有多大、扎在哪条渠道、哪些渠道被缺口掏空了、哪些根本补不了。"""
    rows, profiles = _data()
    ps = [dict(p) for p in profiles]
    for p in ps:
        p.update(geo.parse_channel(p["channel"]))
    return {
        "gap": verify.gap_report(rows),
        
        "starved": verify.starved_channels(ps, cfg.MIN_SAMPLE_FOR_RANK),
        
        "thin": verify.thin_evidence(ps),
        "min_sample": cfg.MIN_SAMPLE_FOR_RANK,
    }


@router.get("/verify/conflicts")
def verify_conflicts(_=Depends(_MENU)):
    """两类需要人看一眼的票:

    · conflicts —— 库里已有签收日期、而仓库报了另一个。**系统不替人选**,原值不动。
    · rejected  —— 补了签收日,但算出来的天数不合理(≤0 或 ≥200 天),
      所以它**进不了时效计算**。这个不摆出来的话,会出现「补了 100 票、
      签收登记率涨了、排名纹丝不动」这种查不出原因的现象。
    """
    rows, _p = _data()
    rep = verify.apply_overrides([dict(r) for r in rows], _overrides())
    return {"conflicts": rep["conflict_rows"], "count": rep["conflicts"],
            "rejected": rep["rejected_rows"], "rejected_count": rep["days_rejected"]}


@router.post("/verify/import")
async def verify_import(file: UploadFile = File(...),
                        db: Session = Depends(get_db),
                        user: User = Depends(get_current_active_user),
                        _=Depends(_MANAGE_MENU)):
    """仓库上传实际签收数据。表头认「单号 / 运单号 / tracking」+「签收时间 / delivered」。

    ★ 复用 tracking_import.parse_export 解析 —— 它认不出表头就报错退出、**不猜列**。
      猜错列会把「天数」当成「单号」写进库,那种脏数据比没有更难查。
    ★ 对不上 logistics_plan 的单号原样回报,不入库。大概率是贴错了批次;
      悄悄丢掉的话,上传的人以为补上了,而数字一动没动。
    """
    from product_lifecycle.services import tracking_import as timp

    name = os.path.basename(file.filename or "签收数据.xlsx")
    if not name.lower().endswith((".xlsx", ".xls", ".xlsm", ".csv", ".tsv", ".txt")):
        raise HTTPException(400, "只收 .xlsx / .xls / .xlsm / .csv / .tsv / .txt")
    data = await file.read()
    if not data:
        raise HTTPException(400, "文件是空的")

    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, name)
        with open(path, "wb") as fh:
            fh.write(data)
        try:
            parsed = await run_in_threadpool(timp.parse_export, path)
        except ValueError as e:
            raise HTTPException(400, str(e))
        res = await run_in_threadpool(
            verify.import_verified, db, _engine(), parsed["shipments"],
            source_file=name, user_id=getattr(user, "id", None),
            user_name=getattr(user, "full_name", "") or getattr(user, "username", ""))
    if res.get("error"):
        raise HTTPException(400, res["error"])
    db.commit()
    
    with _lock:
        _cache.update({"ov": None, "ov_at": 0, "at": 0})
    res["parsed"] = len(parsed["shipments"])
    res["skipped_not_tracking"] = parsed.get("skipped") or []
    return res


@router.get("/trend")
def trend(_=Depends(_MENU)):
    rows, _p = _data()
    return {"trend": stats.monthly_trend(rows)}


@router.get("/lanes")
def lanes(carrier: Optional[str] = None, _=Depends(_MENU)):
    rows, _p = _data()
    routes = [r for r in (geo.build_route(x) for x in rows) if r]
    if carrier:
        routes = [r for r in routes if r["carrier"] == carrier]
    return {"lanes": geo.lane_summary(routes), "unmapped": len(rows) - len(routes)}


@router.get("/shipments")
def shipments(carrier: Optional[str] = None, country: Optional[str] = None,
              status: Optional[str] = None, q: Optional[str] = None,
              limit: int = Query(300, le=2000), _=Depends(_MENU)):
    rows, _p = _data()
    routes = [r for r in (geo.build_route(x) for x in rows) if r]
    if carrier:
        routes = [r for r in routes if r["carrier"] == carrier]
    if country:
        routes = [r for r in routes if r["country"] == country]
    if status:
        routes = [r for r in routes if r["status"] == status]
    if q:
        k = q.strip().lower()
        routes = [r for r in routes if k in " ".join(
            str(r.get(f) or "") for f in
            ("tracking_no", "shipment_no", "shop", "carrier", "channel")).lower()]
    routes.sort(key=lambda r: (r["ship_date"] or ""), reverse=True)
    return {"total": len(routes), "shipments": routes[:limit]}


@router.get("/shipment/{sid}")
def shipment(sid: int, _=Depends(_MENU)):
    rows, _p = _data()
    row = next((r for r in rows if r["id"] == sid), None)
    if not row:
        raise HTTPException(404, "找不到这票货")
    route = geo.build_route(row)
    if not route:
        raise HTTPException(422, f"渠道「{row['channel']}」认不出目的国,画不了航线")
    
    
    from listing.db import get_db_engine
    from product_lifecycle.services import logistics_tracking as tk

    tracking_no = (row.get("tracking_no") or "").strip()
    engine = get_db_engine()
    hit = tk.load_cached(engine, [tracking_no]).get(tracking_no) if tracking_no else None
    events = (hit or {}).get("events") or []
    route["scan_events"] = events
    route["scan_carrier"] = (hit or {}).get("carrier")
    route["scan_status"] = (hit or {}).get("status")
    route["scan_delivered_at"] = (hit or {}).get("deliveredAt")
    if events:
        route["scan_source"] = (f"真实扫描节点 · {(hit or {}).get('carrier') or '承运商'} "
                                f"· 共 {len(events)} 个(Track123,更新于 {(hit or {}).get('queriedAt')})")
    elif not tk.is_configured():
        route["scan_source"] = "未配置 TRACK123_API_KEY —— 中间节点为按运输方式阶段占比推算,不是真实扫描点"
    else:
        route["scan_source"] = "这票货还没查到真实轨迹 —— 中间节点为按运输方式阶段占比推算,不是真实扫描点"
    return route


def _quotes_from_db(db) -> Optional[list]:
    """库里有报价就返回,表还没建/库读不到就返回 None(让调用方回落文件)。

    ★ 迁移 v047 还没在这套环境跑过时,查表会直接抛 —— 那不该让整个页面 500,
      回落到文件读即可。库里 0 条也当「还没导」处理,同样回落。
    """
    if db is None:
        return None
    try:
        rows = qstore.list_quotes(db)
    except Exception:                                             # noqa: BLE001
        return None
    return rows or None


@router.get("/quotes")
def quote_list(week_start: Optional[date] = None, summary: bool = False,
               search: str = Query("", max_length=200),
               db: Session = Depends(get_db), user=Depends(_MENU)):
    """See the collaboration README for environment and data scope."""
    if summary:
        from product_lifecycle.services.quote_browse import browse
        try:
            result = browse(db, week_start, today=datetime.now(ZoneInfo("Asia/Shanghai")).date(), query=search.strip())
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        except Exception as exc:
            
            
            raise HTTPException(503, "报价数据暂时不可用，请重试；不会改用未核对的原表价格") from exc
        from portal.router import get_user_visible_menu_keys
        result["can_manage_quotes"] = bool(user and not week_start and
            (is_admin(user) or "product_lifecycle" in get_user_visible_menu_keys(user, db)))
        return result
    try:
        rows = qstore.list_quotes(db, include_inactive=True) if db is not None else None
    except Exception:
        
        if week_start:
            raise HTTPException(503, "报价数据暂时不可用，请重试")
        rows = None
    if rows is not None and (rows or week_start):
        try:
            period = period_quotes(rows, week_start, today=datetime.now(ZoneInfo("Asia/Shanghai")).date())
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        rows = period["quotes"]
        from portal.router import get_user_visible_menu_keys
        can_manage = bool(user and (is_admin(user) or "product_lifecycle" in get_user_visible_menu_keys(user, db)))
        return {**period, "store": "db", "can_manage_quotes": can_manage and week_start is None,
                "image_quotes": sum(1 for r in rows if r["quote_is_image"]),
                "manual_quotes": sum(1 for r in rows if r.get("is_manual")),
                "quotes": rows,
                "source": (rows[0].get("source_file") or "") if rows else ""}

    if week_start:
        raise HTTPException(503, "历史报价记录不可用，不能用当前文件代替")
    rows = quotes.parse_channel_sheet()
    out = {"total": len(rows), "store": "file",
           "image_quotes": sum(1 for r in rows if r["quote_is_image"]),
           "manual_quotes": 0,
           "quotes": rows, "source": os.path.basename(cfg.CHANNEL_SHEET)}
    if not os.path.exists(cfg.CHANNEL_SHEET):
        out["error"] = (
            f"报价还没进库,回落读文件,而文件也不存在:{cfg.CHANNEL_SHEET}。"
            f"报价表是商业数据、不进仓库,所以发版不会带上它 —— "
            f"在本页点「导入报价表」上传一次即可(之后就走数据库,发版不再需要搬文件)。")
    return out


@router.get("/quotes/{quote_id}/detail")
def quote_detail(quote_id: int, version_id: Optional[int] = None,
                 db: Session = Depends(get_db), _=Depends(_MENU)):
    from product_lifecycle.services.quote_browse import detail
    row = detail(db, quote_id, version_id)
    if row is None:
        raise HTTPException(404, "这条报价或指定版本已不可用，请刷新报价后重试")
    return {"quote": row}


@router.post("/quotes/import")
async def quote_import(file: UploadFile = File(...),
                       carrier_scope: Optional[str] = Query(None, max_length=64),
                       db: Session = Depends(get_db),
                       user: User = Depends(get_current_active_user),
                       _=Depends(_MANAGE_MENU)):
    """上传《物流发货渠道》Excel,导进库。

    ★ 人工填的报价(quote_override)导入**永不覆盖** —— 全量 68 行里有 22 行
      Excel 侧压根没有数值(17 条截图 + 5 条 '/' 或空),靠人工补;
      重导一次就清零的话,页面只是「又变空了」,没人会发现。
    """
    name = os.path.basename(file.filename or "上传的报价表.xlsx")
    if not name.lower().endswith((".xlsx", ".xls", ".xlsm")):
        raise HTTPException(400, "只收 Excel(.xlsx/.xls/.xlsm)")
    data = await file.read()
    if not data:
        raise HTTPException(400, "文件是空的")

    
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, name)
        with open(path, "wb") as fh:
            fh.write(data)
        res = await run_in_threadpool(
            qstore.import_from_sheet, db, path, user_id=getattr(user, "id", None),
            carrier_scope=carrier_scope)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error") or "这个表没解析出报价行")
    db.commit()
    return res


@router.patch("/quotes/{quote_id}")
def quote_set_override(quote_id: int, payload: Dict[str, Any] = Body(...),
                       db: Session = Depends(get_db),
                       user: User = Depends(get_current_active_user),
                       _=Depends(_QUOTE_MANAGE)):
    """改一条报价的人工值。传空 = 撤销人工值,回落 Excel 原文。

    比价用的是**生效值**(人工值优先),所以图片报价填了数字之后就能进比价了。
    """
    res = qstore.set_override(db, quote_id, payload.get("quote"),
                              user_id=getattr(user, "id", None))
    if not res.get("ok"):
        raise HTTPException(404, res.get("error") or "改不了")
    db.commit()
    return res







def _quote_rows(db: Optional[Session] = None):
    """See the collaboration README for environment and data scope."""
    if db is not None:
        return qstore.list_quotes(db)
    from database import get_db as _get_db
    gen = _get_db()
    try:
        s = next(gen, None)
        return qstore.list_quotes(s) if s is not None else []
    finally:
        gen.close()


def _candidates(db: Optional[Session] = None, *, history_first: bool = False):
    """合并实发历史与渠道报价。两套数据的 channel 字段对不上,
    对齐用 (国家, 物流商, 运输方式) —— 详见 logistics_candidates 文件头。
    history_first 仅统计今年至今,保留各实际渠道票数,不将整条路线票数分配给报价。

    db 可以不传:不传就由 _quote_rows 开一个短会话(对外端点走这条)。
    """
    _rows, profiles = _data()
    if history_first:
        today = date.today()
        start, end = date(today.year, 1, 1).isoformat(), today.isoformat()
        profiles = stats.channel_profiles([r for r in _rows
                                           if r.get("ship_date") and start <= r["ship_date"] <= end])
    ps = [dict(p) for p in profiles]
    for p in ps:
        p.update(geo.parse_channel(p["channel"]))
    return cands.build(ps, _quote_rows(db), history_first=history_first)


@router.get("/recommend/filters")
def recommend_filters(request: Request):
    """表单选项:国家、每国真有的运输方式、当前启用的历史票数口径。

    ★ 运输方式**按国家给**,不是给死四个:澳洲/加拿大没有陆运和铁路,
      四个按钮都点亮、点进去空结果,是在让运营替我们试错。

    ★ 鉴权与 /recommend/ai 同一条(_external_auth:X-Api-Key 或门户 Bearer)。
      以前挂 _MENU,外部拿 X-Api-Key 在 oauth2_scheme 那一步就被拦掉、根本走不到,
      于是「国家列表别硬编码」这条要求和实现互相矛盾 —— 文档反对硬编码,
      而实现只允许硬编码。/recommend/ai 的 country 现在做枚举校验,
      400 文案指向的就是这里,这两条必须同批上线。

    ★ 和 /recommend/ai 一样**不挂 Depends(get_db)** —— 理由见 _quote_rows。
    """
    _external_auth(request)
    pool = _candidates()
    return {
        "countries": cands.countries_of(pool),
        "preferences": [{"key": k, "label": reco.PREFERENCES[k]["label"],
                         "why": reco.PREFERENCES[k]["why"],
                         "weights": reco.PREFERENCES[k]["weights"]}
                        for k in ("most_used",)],
        "transports": [{"key": k, "label": tmodes.TRANSPORT_LABELS[k]}
                       for k in tmodes.TRANSPORT_ORDER],
        "min_sample": cfg.MIN_SAMPLE_FOR_RANK,
        "total_channels": len(pool),
    }


@router.get("/recommend")
def recommend(country: Optional[str] = Query(None),
              preference: str = Query("most_used"),
              transport: Optional[str] = Query(None),
              db: Session = Depends(get_db), _=Depends(_MENU)):
    """See the collaboration README for environment and data scope."""
    if preference not in reco.PREFERENCES:
        raise HTTPException(400, "偏好只能是:%s" % "、".join(reco.PREFERENCE_ORDER))
    if transport and transport not in tmodes.TRANSPORT_LABELS:
        raise HTTPException(400, "运输方式只能是:%s" % "、".join(tmodes.TRANSPORT_ORDER))
    preference = "most_used"
    pool = _candidates(db, history_first=True)
    out = reco.recommend(pool, preference=preference,
                         country=country, transport=transport)
    out["min_sample"] = cfg.MIN_SAMPLE_FOR_RANK
    return out


@router.post("/channels")
def channel_create(payload: Dict[str, Any] = Body(...),
                   db: Session = Depends(get_db),
                   user: User = Depends(get_current_active_user),
                   _=Depends(_MANAGE_MENU)):
    """新增渠道。以前只能改 Excel 再重导,现在看板上直接加。"""
    res = qstore.create_quote(db, payload, user_id=getattr(user, "id", None))
    if not res.get("ok"):
        raise HTTPException(400, res.get("error") or "加不了")
    db.commit()
    return res


@router.put("/channels/{quote_id}")
def channel_update(quote_id: int, payload: Dict[str, Any] = Body(...),
                   db: Session = Depends(get_db),
                   user: User = Depends(get_current_active_user),
                   _=Depends(_MANAGE_MENU)):
    """改渠道信息。**只动 payload 里出现过的键** —— 没传的字段不碰。"""
    res = qstore.update_quote(db, quote_id, payload, user_id=getattr(user, "id", None))
    if not res.get("ok"):
        raise HTTPException(400 if "重名" in (res.get("error") or "") else 404,
                            res.get("error") or "改不了")
    db.commit()
    return res


@router.delete("/channels/{quote_id}")
def channel_delete(quote_id: int, db: Session = Depends(get_db),
                   user: User = Depends(get_current_active_user),
                   _=Depends(_MANAGE_MENU)):
    """下架渠道 —— 软删。物理删会连人工填的报价一起没(68 行里 22 行靠人工补)。"""
    res = qstore.delete_quote(db, quote_id, user_id=getattr(user, "id", None))
    if not res.get("ok"):
        raise HTTPException(404, res.get("error") or "删不了")
    db.commit()
    return res


@router.get("/quote-files")
def quote_files(_=Depends(_MENU)):
    return qdocs.list_files()


@router.get("/quote-notices")
def quote_notices(_=Depends(_MENU)):
    from product_lifecycle.services import quote_notices as qnotices
    return qnotices.list_notices()


def _quote_document_read(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from None
    except (FileNotFoundError, KeyError):
        raise HTTPException(404, "报价文件、工作表或图片不存在，请刷新资料列表") from None
    except Exception:
        
        raise HTTPException(422, "原始资料暂时无法解析，请下载原件核对") from None


@router.get("/quote-files/{file_id}/sheets")
def quote_document_sheets(file_id: str, _=Depends(_MENU)):
    path = _quote_document_read(qdocs.resolve_file, file_id)
    return _quote_document_read(qdocs.sheet_index, path)


@router.get("/quote-files/{file_id}/sheet")
def quote_document_page(file_id: str, sheet: str,
                        offset: int = Query(0, ge=0), limit: int = Query(60, ge=1, le=100),
                        query: str = Query("", max_length=200),
                        _=Depends(_MENU)):
    path = _quote_document_read(qdocs.resolve_file, file_id)
    return _quote_document_read(qdocs.read_page, path, sheet, offset, limit, query)


@router.get("/quote-files/{file_id}/images/{image_id}")
def quote_document_image(file_id: str, image_id: str, _=Depends(_MENU)):
    path = _quote_document_read(qdocs.resolve_file, file_id)
    content, mime = _quote_document_read(qdocs.image_bytes, path, image_id)
    return Response(content, media_type=mime,
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/quote-files/{file_id}/download")
def quote_document_download(file_id: str, _=Depends(_MENU)):
    path = _quote_document_read(qdocs.resolve_file, file_id)
    return FileResponse(path, filename=path.name,
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


_flow_cache: Dict[str, Any] = {}
_flow_lock = threading.Lock()


@router.get("/shipment-flow")
def shipment_flow(since: str = Query(flow.DATA_START, description="起始日期"),
                  until: Optional[str] = Query(None, description="截止日期"),
                  _=Depends(_MENU)):
    """See the collaboration README for environment and data scope."""
    key = f"{since}|{until or ''}"
    with _flow_lock:
        hit = _flow_cache.get(key)
        if hit and (time.time() - hit["at"]) < CACHE_TTL:
            return hit["data"]
    data = flow.flow_summary(_engine(), since=since or None, until=until or None)
    with _flow_lock:
        _flow_cache[key] = {"at": time.time(), "data": data}
    return data


def _guard(path: str):
    """只允许读报价表目录内的文件 —— 否则这就是一个任意文件读取漏洞。"""
    return _quote_document_read(qdocs.guarded_path, path)


@router.get("/quote-file/sheets")
def quote_sheets(path: str, _=Depends(_MENU)):
    checked = _guard(path)
    return {"sheets": [s["name"] for s in _quote_document_read(qdocs.sheet_index, checked)["sheets"]]}


@router.get("/quote-file/sheet")
def quote_sheet(path: str, sheet: str, _=Depends(_MENU)):
    checked = _guard(path)
    return quotes.read_sheet(str(checked), sheet)


@router.post("/refresh")
def refresh(_=Depends(_MENU)):
    rows, profiles = _data(force=True)
    return {"ok": True, "rows": len(rows), "channels": len(profiles)}
