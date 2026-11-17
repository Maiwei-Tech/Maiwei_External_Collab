
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import hashlib
import os
from datetime import datetime
from typing import Any, Dict, List, Optional




TRIAL_QUOTA = int(os.environ.get("LGI_TRIAL_QUOTA", "20"))


TRIAL_WINDOW = os.environ.get("LGI_TRIAL_WINDOW", "hour")



TRIAL_MARK = "【新渠道试跑】"


MAX_SAMPLES = 20        
MIN_SIGN_COVERAGE = 60.0  
ADVANTAGE = 0.85        


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def advantages_over(cand: Dict[str, Any], top: Dict[str, Any]) -> List[str]:
    """See the collaboration README for environment and data scope."""
    out: List[str] = []
    tc, cc = _num(top.get("cost_per_kg")), _num(cand.get("cost_per_kg"))
    if tc and cc and cc <= tc * ADVANTAGE:
        out.append("成本 %.2f 元/kg,比首推的 %.2f 便宜 %.0f%%"
                   % (cc, tc, (1 - cc / tc) * 100))
    ts, cs = _num(top.get("days_p50")), _num(cand.get("days_p50"))
    if ts and cs and cs <= ts * ADVANTAGE:
        out.append("时效中位 %.0f 天,比首推的 %.0f 天快 %.0f%%"
                   % (cs, ts, (1 - cs / ts) * 100))
    return out


def is_eligible(cand: Dict[str, Any], top: Dict[str, Any]) -> bool:
    """够不够格当试跑候选。"""
    if not cand or not top or cand is top:
        return False
    if cand.get("suspended"):
        return False
    ns = cand.get("days_samples")
    if ns is None or int(ns) >= MAX_SAMPLES:
        return False          
    sc = _num(cand.get("sign_coverage"))
    if sc is None or sc < MIN_SIGN_COVERAGE:
        return False          
    return bool(advantages_over(cand, top))


def pick_candidate(groups: Dict[str, List[Dict[str, Any]]],
                   top: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """从所有档里挑一条最值得试的。挑不出就 None。

    ★ **跨档挑**:值得试的往往正好在 thin 档(那就是它没证据的表现)。
      这不违反「三档不混排」—— 那条规矩管的是**排序**,
      而这里不参与排序,是另开一个位置。
    优先级:优势维度多的 > 时效样本多的(同样有潜力时,选证据稍多那条)。
    """
    pool = [c for grp in ("measured", "thin", "quoted") for c in (groups.get(grp) or [])]
    ok = [c for c in pool if is_eligible(c, top)]
    if not ok:
        return None
    ok.sort(key=lambda c: (-len(advantages_over(c, top)),
                           -int(c.get("days_samples") or 0)))
    return ok[0]


def window_id(now: Optional[datetime] = None,
              window: Optional[str] = None) -> str:
    """当前所在的轮换窗口标识。`day` 精确到日,其余(含默认)精确到小时。"""
    now = now or datetime.now()
    w = str(window if window is not None else TRIAL_WINDOW).strip().lower()
    return now.strftime("%Y-%m-%d") if w == "day" else now.strftime("%Y-%m-%dT%H")


def should_trial(lane: str, quota: Optional[int] = None,
                 now: Optional[datetime] = None,
                 window: Optional[str] = None) -> bool:
    """这个窗口轮不轮到试跑 —— 按 `(线路, 时间窗)` 哈希取模,不用随机数。

    ★ 不用 `random`:同一个窗口里查两次必须得到同一个答案,否则运营会看到
      「刷一次换一条」,既没法复核也不会信任它。哈希是无状态的,
      多进程 / 重启 / 蓝绿两个实例都会得出同一个结论,计数器做不到这点。
    ★ `lane` 为空 → 一律 False。全线路共用一个轴等于所有线路同时试跑。
    """
    q = TRIAL_QUOTA if quota is None else quota
    
    
    key = str(lane or "").strip()
    if q <= 0 or not key:
        return False
    h = hashlib.sha256(("%s@%s" % (key, window_id(now, window)))
                       .encode("utf-8")).hexdigest()
    return int(h[:8], 16) % q == 0


def trial_note(cand: Dict[str, Any], top: Dict[str, Any],
               quota: Optional[int] = None) -> str:
    """给运营看的说明。**这是试跑单唯一的披露出口**,进 caveats[0]。

    ★ 必须以 TRIAL_MARK 开头:契约里没有 is_trial 布尔,调用方要程序化
      识别试跑单只能认这个前缀。改字面量等于把他们的判断悄悄弄失效。
    """
    q = TRIAL_QUOTA if quota is None else quota
    adv = ";".join(advantages_over(cand, top))
    ns = cand.get("days_samples")
    return ("%s这一条**不是「最优选择」**。按 1/%d 的配额,这次查询被抽中,"
            "用来给证据不足但可能更好的渠道积累数据。"
            "选它的理由:%s。"
            "但它只有 %s 票、%s 个时效样本 —— 上面那些数字随时可能被下一票推翻。"
            "引擎按现有证据的首推是 %s / %s,已放在 engine_top 里;"
            "不想冒这个险就用那条。"
            % (TRIAL_MARK, q, adv or "(无)", cand.get("shipments"), ns,
               top.get("carrier"),
               str(top.get("channel") or "").replace("\n", " ")))
