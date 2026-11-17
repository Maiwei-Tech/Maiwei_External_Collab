
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional

import requests


DEFAULT_BASE = "http://192.0.2.1:7778"
ENDPOINT = "/v1/competitors/keywords:batch"

MAX_URLS_PER_CALL = 50          

TIMEOUT_S = 150
CHUNK = 25                      

_ASIN_RE = re.compile(r"/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})", re.I)
_HOST_RE = re.compile(r"amazon\.(?:com\.au|com\.mx|com\.br|co\.uk|co\.jp|com|de|fr|ca|it|es|ae|sa)",
                      re.I)


def _base() -> str:
    """允许用 config / 环境变量覆盖,免得换机器要改代码。"""
    try:
        from config import config
        v = ((config.get("listing") or {}).get("sif_keywords") or {}).get("base_url")
        if v:
            return str(v).rstrip("/")
    except Exception:
        pass
    import os
    return (os.environ.get("SIF_KEYWORDS_BASE") or DEFAULT_BASE).rstrip("/")


def is_supported_url(url: str) -> bool:
    """链接必须是支持站点的 Amazon 商品链接,否则服务会回 INVALID_URL 白跑一次。"""
    u = (url or "").strip()
    return bool(u.startswith("http") and _HOST_RE.search(u) and _ASIN_RE.search(u))


def extract_asin(url: str) -> str:
    m = _ASIN_RE.search(url or "")
    return m.group(1).upper() if m else ""


def fetch_keywords(urls: Iterable[str], *, timeout: Optional[float] = None) -> Dict[str, dict]:
    """批量取词。返回 {url: result}。

    result 形如 {"keywords": [...], "keywords_text": "...", "status": "success"|"error",
                 "error_code": "NO_DATA"|..., "asin": "...", "country": "UK"}

    ★ 任何异常都不往外抛。这个函数在建 listing 的链路里,取不到词只该降级
      (回落到模型自推),绝不能把整条建品流程带崩。
    """
    out: Dict[str, dict] = {}
    
    uniq: List[str] = []
    seen = set()
    for u in urls:
        s = (u or "").strip()
        if not s or s in seen:
            continue
        seen.add(s)
        if not is_supported_url(s):
            out[s] = {"keywords": [], "keywords_text": "", "status": "error",
                      "error_code": "INVALID_URL", "asin": "", "country": ""}
            continue
        uniq.append(s)

    base = _base()
    for i in range(0, len(uniq), CHUNK):
        batch = uniq[i:i + CHUNK]
        try:
            r = requests.post(base + ENDPOINT, json={"urls": batch},
                              timeout=timeout or TIMEOUT_S)
            if r.status_code != 200:
                
                for u in batch:
                    out[u] = {"keywords": [], "keywords_text": "", "status": "error",
                              "error_code": f"HTTP_{r.status_code}", "asin": extract_asin(u),
                              "country": ""}
                continue
            body = r.json() or {}
            results = body.get("results") or []
            
            
            if len(results) == len(batch):
                pairs = zip(batch, results)
            else:
                by_url = {str(x.get("url") or ""): x for x in results}
                pairs = ((u, by_url.get(u) or {}) for u in batch)
            for u, it in pairs:
                out[u] = {
                    "keywords": list(it.get("keywords") or []),
                    "keywords_text": str(it.get("keywords_text") or ""),
                    "status": str(it.get("status") or "error"),
                    "error_code": str(((it.get("error") or {}) or {}).get("code") or ""),
                    "asin": str(it.get("asin") or "") or extract_asin(u),
                    "country": str(it.get("country") or ""),
                    "truncated": bool(it.get("truncated_by_char_limit")),
                }
        except Exception as e:                                   # noqa: BLE001
            for u in batch:
                out[u] = {"keywords": [], "keywords_text": "", "status": "error",
                          "error_code": f"{type(e).__name__}", "asin": extract_asin(u),
                          "country": ""}
    return out


def keywords_for_url(url: str, *, timeout: Optional[float] = None) -> List[str]:
    """单条便捷入口。拿不到就返回空 list,调用方据此决定要不要回落。"""
    return (fetch_keywords([url], timeout=timeout).get((url or "").strip())
            or {}).get("keywords") or []


def summarize(results: Dict[str, dict]) -> dict:
    """给日志/看板用的统计。★ NO_DATA 单独一栏,不并进 failed —— 它是常态不是故障,
    并进去会让失败率虚高到 50%,值班的人以为服务坏了。"""
    got = no_data = failed = 0
    for v in results.values():
        if v.get("status") == "success" and v.get("keywords"):
            got += 1
        elif v.get("error_code") == "NO_DATA" or v.get("status") == "success":
            no_data += 1
        else:
            failed += 1
    return {"total": len(results), "got": got, "no_data": no_data, "failed": failed}
