"""log_viewer.metrics — 端点延迟指标(进程内,可观测性最小集)。

RequestLogMiddleware 每请求喂一条 (method, path, status, 耗时ms);这里按归一化路由
(/api/todos/123 → /api/todos/:id,折叠 id 段避免 cardinality 爆炸)累积最近 N 条耗时
样本,算 p50/p95/p99/max/avg + 错误率。admin 经 GET /api/admin/logs/metrics 读快照。

多 worker 下每进程各持一份(各看各的),对「抓慢端点 / 看趋势」足够;线程安全(同步
端点跑在线程池里并发喂)。纯内存、无持久化,重启清零。
"""
import re
import threading
from collections import OrderedDict, deque

_MAX_SAMPLES = 500  



_MAX_ROUTES = 2000

_lock = threading.Lock()
_samples: "OrderedDict[str, deque]" = OrderedDict()
_meta: dict = {}

_NUM_SEG = re.compile(r"^\d+$")
_HEX_SEG = re.compile(r"^[0-9a-fA-F]{8,}$")  


def _normalize(path: str) -> str:
    """把路径里的 id 段折叠成 :id,控制路由基数。"""
    out = []
    for seg in path.split("/"):
        if _NUM_SEG.match(seg) or _HEX_SEG.match(seg.replace("-", "")):
            out.append(":id")
        else:
            out.append(seg)
    return "/".join(out) or "/"


def record(method: str, path: str, status: int, dur_ms: float) -> None:
    """中间件每请求调一次。绝不抛(失败静默),不影响请求处理。"""
    try:
        key = f"{method} {_normalize(path)}"
        with _lock:
            samples = _samples.get(key)
            if samples is None:
                samples = _samples[key] = deque(maxlen=_MAX_SAMPLES)
                _meta[key] = {"total": 0, "errors": 0}
                while len(_samples) > _MAX_ROUTES:
                    oldest, _ = _samples.popitem(last=False)
                    _meta.pop(oldest, None)
            else:
                _samples.move_to_end(key)
            samples.append(float(dur_ms))
            m = _meta[key]
            m["total"] += 1
            if status >= 500:
                m["errors"] += 1
    except Exception:
        pass


def _percentile(sorted_vals, q):
    if not sorted_vals:
        return 0.0
    n = len(sorted_vals)
    idx = min(n - 1, int(round((q / 100.0) * (n - 1))))
    return sorted_vals[idx]


def snapshot(limit=100):
    """返回按 p95 降序的端点指标列表(每路由一行)。"""
    with _lock:
        items = [(k, list(v), dict(_meta[k])) for k, v in _samples.items()]
    rows = []
    for key, vals, meta in items:
        if not vals:
            continue
        sv = sorted(vals)
        rows.append({
            "route": key,
            "samples": len(sv),
            "total": meta["total"],
            "errors": meta["errors"],
            "avg_ms": round(sum(sv) / len(sv), 1),
            "p50_ms": round(_percentile(sv, 50), 1),
            "p95_ms": round(_percentile(sv, 95), 1),
            "p99_ms": round(_percentile(sv, 99), 1),
            "max_ms": round(sv[-1], 1),
        })
    rows.sort(key=lambda r: r["p95_ms"], reverse=True)
    return rows[:limit]
