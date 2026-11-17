
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import io
import urllib.request
from typing import Any, Dict, List, Optional, Tuple


MIN_LONGEST_EDGE = 500          
MAX_LONGEST_EDGE = 10000        
MAX_ASPECT_RATIO = 1.5          


RECOMMEND_LONGEST_EDGE = 1000   
RECOMMEND_ASPECT_RATIO = 1.05   
CORNER_WHITE_FLOOR = 240        

_DOWNLOAD_TIMEOUT = 12
_DOWNLOAD_ATTEMPTS = 2
_MAX_BYTES = 30 * 1024 * 1024

_cache: Dict[str, Dict[str, Any]] = {}      


def evaluate(width: int, height: int, corners: Optional[List[Tuple[int, int, int]]] = None
             ) -> Tuple[List[str], List[str]]:
    """纯函数:给定尺寸和四角像素,返回 (拦截理由, 提醒)。

    单独拆出来是为了能脱网测试 —— 阈值这种东西一旦被人「顺手放宽」,
    只有测试能在 CI 里立刻报红。
    """
    errors: List[str] = []
    warnings: List[str] = []
    longest, shortest = max(width, height), min(width, height)
    ratio = (longest / shortest) if shortest else 999.0

    if longest < MIN_LONGEST_EDGE:
        errors.append(
            f"主图最长边只有 {longest}px,低于 Amazon 硬底线 {MIN_LONGEST_EDGE}px —— "
            f"这种图 Amazon 会直接判不合规并压制 listing(错误码 18320)"
        )
    if longest > MAX_LONGEST_EDGE:
        errors.append(
            f"主图最长边 {longest}px 超过 Amazon 上限 {MAX_LONGEST_EDGE}px —— 会被直接拒收,请压缩后再传"
        )
    if ratio > MAX_ASPECT_RATIO:
        errors.append(
            f"主图长宽比 {ratio:.2f}({width}×{height})超过 {MAX_ASPECT_RATIO},"
            f"属于条状图 —— 补白成方图后商品占画面比例过低,同样会被压制"
        )

    if MIN_LONGEST_EDGE <= longest < RECOMMEND_LONGEST_EDGE:
        warnings.append(f"主图最长边 {longest}px 不足 {RECOMMEND_LONGEST_EDGE}px,买家没有放大镜功能")
    if RECOMMEND_ASPECT_RATIO < ratio <= MAX_ASPECT_RATIO:
        warnings.append(f"主图长宽比 {ratio:.2f},建议做成近似方图")
    if corners:
        worst = min(min(c) for c in corners)
        if worst < CORNER_WHITE_FLOOR:
            warnings.append(
                f"主图四角最暗处 RGB {worst},看着不是纯白背景 —— "
                f"Amazon 要求主图纯白底(实测非纯白也常能过,故只提醒不拦)"
            )
    return errors, warnings


def inspect_url(url: str, *, timeout: int = _DOWNLOAD_TIMEOUT) -> Dict[str, Any]:
    """下载并量图。返回 {ok, width, height, corners, err}。不抛异常。

    ★ PIL 惰性导入:没装 Pillow 的环境(纯逻辑单测/精简部署)也能 import 本模块。
    """
    if url in _cache:
        return _cache[url]
    last = ""
    for _ in range(_DOWNLOAD_ATTEMPTS):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            raw = urllib.request.urlopen(req, timeout=timeout).read(_MAX_BYTES + 1)
            if len(raw) > _MAX_BYTES:
                last = f"图片超过 {_MAX_BYTES // 1024 // 1024}MB"
                break
            from PIL import Image                      # noqa: PLC0415
            im = Image.open(io.BytesIO(raw)).convert("RGB")
            w, h = im.size
            corners = [im.getpixel(p) for p in ((1, 1), (w - 2, 1), (1, h - 2), (w - 2, h - 2))]
            meta = {"ok": True, "width": w, "height": h, "corners": corners, "bytes": len(raw)}
            _cache[url] = meta
            return meta
        except ImportError:
            
            return {"ok": True, "width": 0, "height": 0, "corners": None, "no_pillow": True}
        except Exception as e:                          # noqa: BLE001
            last = f"{type(e).__name__}: {str(e)[:120]}"
    return {"ok": False, "err": last}


def main_image_url(prepared: Dict[str, Any]) -> str:
    v = (prepared or {}).get("main_product_image_locator") or []
    if isinstance(v, list) and v:
        return str((v[0] or {}).get("media_location") or "").strip()
    return ""


def check(prepared: Dict[str, Any], *, skip_main_image: bool = False,
          sku: str = "") -> Tuple[List[str], List[str]]:
    """See the collaboration README for environment and data scope."""
    url = main_image_url(prepared)
    if not url:
        return [], [
            ("按「先建链接·不带主图」提交:" if skip_main_image else
             f"SKU {sku or ''} 没有主图:") +
            "listing 能建成、ASIN 也会分配,但会被 Amazon 以 18320 压制、前台完全不可见,"
            "补合规主图后才转正"]

    meta = inspect_url(url)
    if not meta.get("ok"):
        return ([f"主图下载不下来({meta.get('err')}):{url[:120]} —— "
                 f"我们拉不到,Amazon 一样拉不到,提交上去就是压制。请换图或稍后重试。"], [])
    if meta.get("no_pillow") or not meta.get("width"):
        return [], ["服务端没装 Pillow,本次只验证了主图可达性,未做尺寸/底色检查"]
    return evaluate(meta["width"], meta["height"], meta.get("corners"))
