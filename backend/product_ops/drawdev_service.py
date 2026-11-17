"""product_ops 套图生成服务 —— 从 prompt_gen.service 的 draw-dev 两步流 fork 出的独立副本。

背景:自动出图(ops 审图台)与给人用的「商品图 AI 工作台」(prompt_gen)的套图逻辑要分家。
本文件是 ops 专属副本,后续可独立修改而不影响 prompt_gen 工作台。改这里只影响 ops 自动/手动跑图。

只 fork 了 ops 实际用到的两步流(prompts + images)及其持久化;工作台专属的单图重绘 /
regenerate / 文件代理(edit_draw_dev_image / apply_drawdev_image_replace / fetch_draw_dev_file 等)
没有复制 —— ops 不用。

当前仍与 prompt_gen 共享的"现有基础"(如需彻底分库可再单独拆):
- 上游 Draw 服务地址:config 的 prompt_gen.upstream_url
- 图片落盘:prompt_gen.storage
- 历史表:prompt_gen_drawdev_history(PromptGenDrawDevHistory)
"""
import json
import time
from typing import AsyncIterator, Optional, List, Dict, Any

import httpx

from config import config as _cfg
import database as _db
from prompt_gen import storage
from prompt_gen.models import PromptGenDrawDevHistory





DRAW_DEV_PROMPTS_TIMEOUT_S = 240.0


DRAW_DEV_IMAGES_TIMEOUT_S = 300.0


DRAW_DEV_DIMENSION_TIMEOUT_S = 240.0


class DrawDevUpstreamError(Exception):
    """上游 draw 同步端点(/dimension-image)错误;status 为上游 HTTP 码(<500 多为入参问题)。"""

    def __init__(self, status: int, error_type: str, message: str):
        super().__init__(message)
        self.status = status
        self.error_type = error_type
        self.message = message


def _upstream_base() -> str:
    """读 prompt_gen.upstream_url 配置;未配则报错。"""
    pg = _cfg.get("prompt_gen") or {}
    base = pg.get("upstream_url")
    if not base:
        raise RuntimeError(
            "prompt_gen.upstream_url 必须在 config.yaml 配置 "
            "(原代码兜底 192.0.2.1:8100 已删 — 环境敏感不该硬编码)"
        )
    return base.rstrip("/")


def _draw_dev_prompts_upstream_url() -> str:
    """套图直出 第一步(出 6 段 prompt)上游 URL。"""
    return _upstream_base() + "/api/v1/draw-dev/prompts"


def _draw_dev_images_upstream_url() -> str:
    """套图直出 第二步(出图)上游 URL。"""
    return _upstream_base() + "/api/v1/draw-dev/images"


def _draw_dev_regenerate_upstream_url() -> str:
    """风格重出 端点③(同步 JSON)上游 URL。"""
    return _upstream_base() + "/api/v1/draw-dev/regenerate"


def _draw_dev_dimension_image_upstream_url() -> str:
    """单张尺寸图 端点④(同步 JSON)上游 URL。"""
    return _upstream_base() + "/api/v1/draw-dev/dimension-image"


def _jsonline(obj: dict) -> bytes:
    """序列化成 NDJSON 一行(含换行符)。"""
    return (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")


def _input_slot(idx: int) -> str:
    return "primary" if idx == 0 else f"reference_{idx}"


def _normalize_input_images(
    *,
    image_b64: Optional[str] = None,
    image_filename: Optional[str] = None,
    input_images: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, str]]:
    """统一 draw-dev 的旧 image 单图入参与新 images 多图入参。"""
    imgs: List[Dict[str, str]] = []
    for idx, im in enumerate(input_images or []):
        if not isinstance(im, dict):
            continue
        b64 = im.get("base64") or ""
        filename = im.get("filename") or ""
        if b64 and filename:
            imgs.append({
                "base64": b64,
                "filename": filename,
                "slot": im.get("slot") or _input_slot(idx),
                "hint": str(im.get("hint") or "")[:500],
            })
    if not imgs and image_b64 and image_filename:
        imgs.append({
            "base64": image_b64,
            "filename": image_filename,
            "slot": "primary",
            "hint": "",
        })
    if not imgs:
        raise storage.StorageError("BAD_BASE64", "至少上传 1 张产品图")
    return imgs


def _draw_dev_single_image(im: Dict[str, str]) -> Dict[str, str]:
    """上游 product_image 保持旧单图形状,避免 prompt 侧被额外字段干扰。"""
    return {
        "base64": im.get("base64") or "",
        "filename": im.get("filename") or "",
    }


def _draw_dev_prompts_body(
    *,
    input_images: List[Dict[str, Any]],
    product_name: str,
    dimensions: str,
    competitor_url: Optional[str] = None,
    listing_copy: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """第一步只让上游看主图:参考图不参与视觉识别/提示词生成。"""
    product_images = _normalize_input_images(input_images=input_images)
    body: Dict[str, Any] = {
        "product_image": _draw_dev_single_image(product_images[0]),
        "product_name": product_name,
    }
    
    if dimensions:
        body["dimensions"] = dimensions
    if competitor_url:
        body["competitor_url"] = competitor_url
    
    if listing_copy:
        body["listing_copy"] = listing_copy
    return body


def _draw_dev_images_body(
    *,
    input_images: List[Dict[str, Any]],
    prompts: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """第二步把全部输入图 + 每图 hint 传给生图 API。"""
    product_images = _normalize_input_images(input_images=input_images)
    return {
        "product_image": _draw_dev_single_image(product_images[0]),
        "product_images": product_images,
        "prompts": prompts,
    }


def _draw_dev_dimension_image_body(
    *,
    input_images: List[Dict[str, Any]],
    product_name: str,
    dimensions: str,
    listing_copy: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """端点④ 请求体:主图走顶层 product_image;其余作纯角度参考图走 product_images[](不放主图)。

    与 /images 不同 —— 端点④ as-built 把主图定死在顶层 product_image,product_images 只放
    side/back/macro 等角度图(见 draw-dev-api.md §5.1)。
    """
    product_images = _normalize_input_images(input_images=input_images)
    body: Dict[str, Any] = {
        "product_image": _draw_dev_single_image(product_images[0]),
        "product_name": product_name,
        "dimensions": dimensions,
    }
    refs = product_images[1:]
    if refs:
        body["product_images"] = refs
    if listing_copy:
        body["listing_copy"] = listing_copy
    return body


async def generate_dimension_image(
    *,
    product_name: str,
    dimensions: str,
    input_images: List[Dict[str, Any]],
    listing_copy: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """端点④ 单张尺寸图(同步 JSON):一次往返出 1 张 dimension_chart 并下载回 base64。

    - 成功 → {"ok": True, "image_b64", "role", "prompt_en", "warnings", "batch_id"}
    - 上游产图失败(edit 用尽重试,仍 200 但 image.ok=false)→ {"ok": False, "warnings", ...}(调用方转 502)
    - 上游 4xx/5xx / 超时 / 不可达 → 抛 DrawDevUpstreamError(status 透传,调用方据此映射 HTTP 码)
    """
    body = _draw_dev_dimension_image_body(
        input_images=input_images,
        product_name=product_name,
        dimensions=dimensions,
        listing_copy=listing_copy,
    )
    try:
        async with httpx.AsyncClient(timeout=DRAW_DEV_DIMENSION_TIMEOUT_S) as client:
            resp = await client.post(
                _draw_dev_dimension_image_upstream_url(),
                json=body,
                headers={"Accept": "application/json"},
            )
            if resp.status_code >= 400:
                try:
                    eb = resp.json()
                except Exception:
                    eb = {}
                raise DrawDevUpstreamError(
                    resp.status_code,
                    eb.get("error_type") or "UPSTREAM_ERROR",
                    eb.get("message") or eb.get("detail") or f"上游返回 {resp.status_code}",
                )
            data = resp.json() or {}
            img = data.get("image") or {}
            if not data.get("ok") or not img.get("ok") or not img.get("url"):
                return {
                    "ok": False,
                    "warnings": data.get("warnings") or [],
                    "prompt_en": data.get("prompt_en"),
                    "batch_id": data.get("batch_id"),
                }
            url = img["url"]
            full = url if url.startswith(("http://", "https://")) else _upstream_base() + url
            ir = await client.get(full)
            ir.raise_for_status()
    except DrawDevUpstreamError:
        raise
    except httpx.TimeoutException as e:
        raise DrawDevUpstreamError(504, "UPSTREAM_TIMEOUT", f"上游出尺寸图超时: {e}") from e
    except httpx.HTTPStatusError as e:
        raise DrawDevUpstreamError(502, "UPSTREAM_ERROR", f"尺寸图下载失败: {e}") from e
    except httpx.RequestError as e:
        raise DrawDevUpstreamError(502, "UPSTREAM_UNREACHABLE", f"上游不可达: {e}") from e

    import base64 as _b64
    return {
        "ok": True,
        "image_b64": _b64.b64encode(ir.content).decode("ascii"),
        "role": img.get("role") or "dimension_chart",
        "prompt_en": data.get("prompt_en"),
        "warnings": data.get("warnings") or [],
        "batch_id": data.get("batch_id"),
    }


def _url_filename(url: str, fallback: str) -> str:
    tail = (url or "").split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]
    return tail or fallback








async def stream_draw_dev_prompts(
    *,
    product_name: str,
    dimensions: str,
    image_b64: Optional[str] = None,
    image_filename: Optional[str] = None,
    input_images: Optional[List[Dict[str, Any]]] = None,
    competitor_url: Optional[str] = None,
    listing_copy: Optional[Dict[str, Any]] = None,
) -> AsyncIterator[bytes]:
    """第一步:流式转发上游 /api/v1/draw-dev/prompts(纯透传,不落库)。

    产出 6 段独立角色 prompt + metadata + 竞品洞察;逐行原样透传(含上游 done),
    不聚合不持久化 —— 落库发生在第二步出图成功之后(见 stream_draw_dev_images)。
    事件序列:analysis_en → analysis_cn → competitor?(仅传 url)→ prompts → metadata_cn → done
    """
    product_images = _normalize_input_images(
        image_b64=image_b64,
        image_filename=image_filename,
        input_images=input_images,
    )
    body = _draw_dev_prompts_body(
        input_images=product_images,
        product_name=product_name,
        dimensions=dimensions,
        competitor_url=competitor_url,
        listing_copy=listing_copy,
    )

    try:
        async with httpx.AsyncClient(timeout=DRAW_DEV_PROMPTS_TIMEOUT_S) as client:
            async with client.stream(
                "POST",
                _draw_dev_prompts_upstream_url(),
                json=body,
                headers={
                    "Accept": "application/x-ndjson",
                    "Accept-Encoding": "identity",
                },
            ) as resp:
                if resp.status_code != 200:
                    body_bytes = await resp.aread()
                    try:
                        eb = json.loads(body_bytes.decode("utf-8", "replace"))
                        et = eb.get("error_type") or "UPSTREAM_ERROR"
                        msg = eb.get("message") or body_bytes.decode("utf-8", "replace")[:300]
                        hint = eb.get("user_hint")
                    except Exception:
                        et = "UPSTREAM_ERROR"
                        msg = body_bytes.decode("utf-8", "replace")[:300]
                        hint = None
                    err_ev: Dict[str, Any] = {
                        "type": "error",
                        "error_type": et,
                        "message": f"上游 {resp.status_code}: {msg}",
                    }
                    if hint:
                        err_ev["user_hint"] = hint
                    yield _jsonline(err_ev)
                    yield _jsonline({"type": "done"})
                    return

                async for line in resp.aiter_lines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                    except json.JSONDecodeError as e:
                        print(
                            f"[product_ops] draw-dev/prompts NDJSON 解析失败,跳过该行: {e}; "
                            f"line={line[:200]!r}"
                        )
                        continue
                    yield _jsonline(ev)

    except httpx.TimeoutException:
        yield _jsonline({
            "type": "error",
            "error_type": "UPSTREAM_TIMEOUT",
            "message": f"上游生成超时(>{int(DRAW_DEV_PROMPTS_TIMEOUT_S)}s)",
            "user_hint": "生成超时, 请稍后重试",
        })
        yield _jsonline({"type": "done"})
    except httpx.RequestError as e:
        yield _jsonline({
            "type": "error",
            "error_type": "UPSTREAM_UNREACHABLE",
            "message": f"上游不可达: {e}",
            "user_hint": "出图服务暂时不可达, 请稍后重试",
        })
        yield _jsonline({"type": "done"})


async def stream_draw_dev_images(
    *,
    image_b64: Optional[str] = None,
    image_filename: Optional[str] = None,
    input_images: Optional[List[Dict[str, Any]]] = None,
    prompts: List[Dict[str, Any]],
    context: Dict[str, Any],
    uploader_id: int,
    uploader_name: str,
    persist_result: bool = True,
    result_sink: Optional[Dict[str, Any]] = None,
) -> AsyncIterator[bytes]:
    """第二步:流式转发上游 /api/v1/draw-dev/images + 改写图 url + 出图成功落库。

    上游逐张 image 事件的 url 是 draw 后端的 /dl-file/...(浏览器够不着内网),
    这里改写成本服务的 /api/prompt-gen/draw-dev/file/... 即时代理路径再透传 →
    前端能渐进显示。上游 done 后:下载成功的图存盘 + 落 prompt_gen_drawdev_history
    + 补 persisted,再推自己的 done。

    收录规则:至少出 1 张图(ok_count>=1)才落库;0 张直接 done(error 已透传)。
    finally 兜底:用户中途关页(GeneratorExit)但已出图 → 同步补存。
    """
    product_images = _normalize_input_images(
        image_b64=image_b64,
        image_filename=image_filename,
        input_images=input_images,
    )
    upstream_body = _draw_dev_images_body(
        input_images=product_images,
        prompts=prompts,
    )

    t0 = time.monotonic()
    acc: Dict[str, Any] = {"batch_id": "", "images": [], "ok_count": 0}
    persisted = False
    if result_sink is not None:
        result_sink.update({
            "acc": acc,
            "prompts": prompts,
            "context": context,
            "input_images": product_images,
            "latency_ms": 0,
        })

    try:
        
        try:
            async with httpx.AsyncClient(timeout=DRAW_DEV_IMAGES_TIMEOUT_S) as client:
                async with client.stream(
                    "POST",
                    _draw_dev_images_upstream_url(),
                    json=upstream_body,
                    headers={
                        "Accept": "application/x-ndjson",
                        "Accept-Encoding": "identity",
                    },
                ) as resp:
                    if resp.status_code != 200:
                        body_bytes = await resp.aread()
                        try:
                            eb = json.loads(body_bytes.decode("utf-8", "replace"))
                            et = eb.get("error_type") or "UPSTREAM_ERROR"
                            msg = eb.get("message") or body_bytes.decode("utf-8", "replace")[:300]
                            hint = eb.get("user_hint")
                        except Exception:
                            et = "UPSTREAM_ERROR"
                            msg = body_bytes.decode("utf-8", "replace")[:300]
                            hint = None
                        err_ev: Dict[str, Any] = {
                            "type": "error",
                            "error_type": et,
                            "message": f"上游 {resp.status_code}: {msg}",
                        }
                        if hint:
                            err_ev["user_hint"] = hint
                        yield _jsonline(err_ev)
                        yield _jsonline({"type": "done"})
                        return

                    async for line in resp.aiter_lines():
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            ev = json.loads(line)
                        except json.JSONDecodeError as e:
                            print(
                                f"[product_ops] draw-dev/images NDJSON 解析失败,跳过该行: {e}; "
                                f"line={line[:200]!r}"
                            )
                            continue

                        ev_type = ev.get("type")
                        if ev_type == "start":
                            acc["batch_id"] = ev.get("batch_id") or ""
                            yield _jsonline(ev)
                        elif ev_type == "image":
                            role = ev.get("role") or ""
                            ok = bool(ev.get("ok"))
                            url = ev.get("url") or ""
                            acc["images"].append({
                                "role": role,
                                "ok": ok,
                                "url": url,  
                                "error": ev.get("error"),
                            })
                            if ok:
                                acc["ok_count"] += 1
                            
                            out_ev = dict(ev)
                            proxy_url = ""
                            if ok and "/dl-file/" in url:
                                tail = url.split("/dl-file/", 1)[-1]
                                proxy_url = f"/api/prompt-gen/draw-dev/file/{tail}"
                                out_ev["url"] = proxy_url
                            acc["images"][-1]["proxy_url"] = proxy_url
                            acc["images"][-1]["attempts"] = ev.get("attempts")
                            yield _jsonline(out_ev)
                        elif ev_type == "done":
                            
                            break
                        else:
                            
                            yield _jsonline(ev)

        except httpx.TimeoutException:
            yield _jsonline({
                "type": "error",
                "error_type": "UPSTREAM_TIMEOUT",
                "message": f"上游出图超时(>{int(DRAW_DEV_IMAGES_TIMEOUT_S)}s)",
                "user_hint": "出图超时, 请稍后重试",
            })
            yield _jsonline({"type": "done"})
            return
        except httpx.RequestError as e:
            yield _jsonline({
                "type": "error",
                "error_type": "UPSTREAM_UNREACHABLE",
                "message": f"上游不可达: {e}",
                "user_hint": "出图服务暂时不可达, 请稍后重试",
            })
            yield _jsonline({"type": "done"})
            return

        latency_ms = int((time.monotonic() - t0) * 1000)
        if result_sink is not None:
            result_sink["latency_ms"] = latency_ms

        
        if acc["ok_count"] < 1:
            yield _jsonline({"type": "done"})
            return

        if not persist_result:
            yield _jsonline({"type": "done"})
            return

        persisted_payload = _persist_drawdev_history(
            acc=acc,
            prompts=prompts,
            context=context,
            input_images=product_images,
            uploader_id=uploader_id,
            uploader_name=uploader_name,
            latency_ms=latency_ms,
        )
        if persisted_payload is not None:
            persisted = True
            yield _jsonline({"type": "persisted", "history": persisted_payload})
        else:
            yield _jsonline({"type": "warning", "message": "drawdev persist_failed: 见后端 log"})

        yield _jsonline({"type": "done"})

    finally:
        if result_sink is not None:
            result_sink["latency_ms"] = int((time.monotonic() - t0) * 1000)
        
        
        if persist_result and not persisted and acc["ok_count"] >= 1:
            try:
                latency_ms_final = int((time.monotonic() - t0) * 1000)
                payload_final = _persist_drawdev_history(
                    acc=acc,
                    prompts=prompts,
                    context=context,
                    input_images=product_images,
                    uploader_id=uploader_id,
                    uploader_name=uploader_name,
                    latency_ms=latency_ms_final,
                )
                if payload_final:
                    print(f"[product_ops] drawdev partial save on cancel/exit ok, id={payload_final.get('id')}")
                else:
                    print(f"[product_ops] drawdev partial save on cancel/exit FAILED (see _persist_drawdev_history log)")
            except Exception as e:
                print(f"[product_ops] drawdev partial save exception (swallowed): {e}")


def _delete_created_paths_best_effort(paths: List[str]) -> None:
    for path in paths:
        if not path:
            continue
        try:
            absolute = storage.absolute_path(path)
            if absolute.exists():
                absolute.unlink()
        except Exception:
            pass


def prepare_drawdev_history_values(
    *,
    acc: Dict[str, Any],
    prompts: List[Dict[str, Any]],
    context: Dict[str, Any],
    input_images: List[Dict[str, str]],
    uploader_id: int,
    uploader_name: str,
    latency_ms: int,
) -> tuple[Dict[str, Any], List[str]]:
    """准备本地图片和历史行字段，但不打开或提交数据库事务。"""
    created_paths: List[str] = []
    try:
        
        input_images_saved = acc.get("_input_images_saved")
        if input_images_saved is None:
            input_images_saved = []
            for idx, im in enumerate(input_images):
                rel_path, size, _raw = storage.save_image(
                    im.get("base64") or "",
                    im.get("filename") or f"input-{idx + 1}.png",
                )
                created_paths.append(rel_path)
                input_images_saved.append({
                    "slot": _input_slot(idx),
                    "filename": im.get("filename") or f"input-{idx + 1}.png",
                    "path": rel_path,
                    "size": size,
                    "hint": str(im.get("hint") or "")[:500],
                })
            acc["_input_images_saved"] = input_images_saved

        primary_input = input_images_saved[0]
        rel_path = primary_input["path"]
        size = int(primary_input.get("size") or 0)
        image_filename = primary_input.get("filename") or "input.png"

        
        images_saved = acc.get("_images_saved")
        if images_saved is None:
            images_saved = []
            base = _upstream_base()
            with httpx.Client(timeout=60.0) as client:
                for im in acc.get("images", []):
                    role = im.get("role") or ""
                    if not im.get("ok") or not im.get("url"):
                        images_saved.append({
                            "role": role, "ok": False, "path": "",
                            "filename": "", "size": 0,
                            "error": im.get("error") or "no_url",
                            "upstream_url": im.get("url") or "",
                            "proxy_url": im.get("proxy_url") or "",
                            "attempts": im.get("attempts"),
                            "upstream_filename": _url_filename(im.get("url") or "", ""),
                            "download_error": None,
                        })
                        continue
                    try:
                        upstream_url = im.get("url") or ""
                        download_url = (
                            upstream_url
                            if upstream_url.startswith(("http://", "https://"))
                            else base + upstream_url
                        )
                        r = client.get(download_url)
                        if r.status_code != 200 or not r.content:
                            raise RuntimeError(f"下载失败 status={r.status_code}")
                        img_rel, img_size = storage.save_raw_image(r.content, "png")
                        created_paths.append(img_rel)
                        images_saved.append({
                            "role": role, "ok": True, "path": img_rel,
                            "filename": f"{role}_0.png", "size": img_size, "error": None,
                            "upstream_url": upstream_url,
                            "proxy_url": im.get("proxy_url") or "",
                            "attempts": im.get("attempts"),
                            "upstream_filename": _url_filename(upstream_url, f"{role}_0.png"),
                            "download_error": None,
                        })
                    except Exception as e:
                        print(f"[product_ops] drawdev 下载/存图失败 role={role}: {e}")
                        images_saved.append({
                            "role": role, "ok": False, "path": "",
                            "filename": "", "size": 0,
                            "error": im.get("error") or str(e)[:200],
                            "upstream_url": im.get("url") or "",
                            "proxy_url": im.get("proxy_url") or "",
                            "attempts": im.get("attempts"),
                            "upstream_filename": _url_filename(im.get("url") or "", ""),
                            "download_error": str(e)[:200],
                        })
            acc["_images_saved"] = images_saved

        md = context.get("metadata")
        if not isinstance(md, dict):
            md = {}

        images_ok = sum(1 for x in images_saved if x.get("ok"))
        images_total = len(prompts)
        input_snapshot = {
            "product_name": context.get("product_name") or "",
            "dimensions": context.get("dimensions") or "",
            "competitor_url": context.get("competitor_url"),
            "images": input_images_saved,
        }
        
        if context.get("listing_copy"):
            input_snapshot["listing_copy"] = context.get("listing_copy")

        values = {
            "uploader_id": uploader_id,
            "uploader_name": uploader_name,
            "product_name": context.get("product_name") or "",
            "dimensions": context.get("dimensions") or "",
            "image_filename": image_filename,
            "image_path": rel_path,
            "image_size_bytes": size,
            "input_images_json": json.dumps(input_images_saved, ensure_ascii=False),
            "input_snapshot_json": json.dumps(input_snapshot, ensure_ascii=False),
            "analysis_cn": context.get("analysis_cn") or "",
            "analysis_en": context.get("analysis_en") or "",
            "metadata_json": json.dumps(md, ensure_ascii=False),
            "prompts_json": json.dumps(prompts, ensure_ascii=False),
            "images_json": json.dumps(images_saved, ensure_ascii=False),
            "batch_id": acc.get("batch_id") or "",
            "images_ok": images_ok,
            "images_total": images_total,
            "competitor_url": context.get("competitor_url"),
            "competitor_insights": context.get("competitor_insights") or "",
            "competitor_insights_cn": context.get("competitor_insights_cn") or "",
            "latency_ms": latency_ms,
        }
        return values, created_paths
    except Exception:
        _delete_created_paths_best_effort(created_paths)
        raise


def _persist_drawdev_history(
    *,
    acc: Dict[str, Any],
    prompts: List[Dict[str, Any]],
    context: Dict[str, Any],
    input_images: List[Dict[str, str]],
    uploader_id: int,
    uploader_name: str,
    latency_ms: int,
) -> Optional[dict]:
    """持久化不经过生成队列的 Product Ops draw-dev 调用。"""
    created_paths: List[str] = []
    try:
        values, created_paths = prepare_drawdev_history_values(
            acc=acc,
            prompts=prompts,
            context=context,
            input_images=input_images,
            uploader_id=uploader_id,
            uploader_name=uploader_name,
            latency_ms=latency_ms,
        )
        s = _db.SessionLocal()
        try:
            row = PromptGenDrawDevHistory(**values)
            s.add(row)
            s.commit()
            s.refresh(row)
            return row_to_drawdev_payload_serializable(row)
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()
    except Exception as e:
        _delete_created_paths_best_effort(created_paths)
        acc.pop("_input_images_saved", None)
        acc.pop("_images_saved", None)
        print(f"[product_ops] _persist_drawdev_history failed: {e}")
        return None


def row_to_drawdev_payload(row: PromptGenDrawDevHistory) -> dict:
    """ORM → 出参,解开 metadata_json / prompts_json / input_images_json / images_json。"""
    def _parse(s: str, fallback: str):
        try:
            return json.loads(s or fallback)
        except Exception:
            return json.loads(fallback)

    md = _parse(row.metadata_json, "{}")
    if not isinstance(md, dict):
        md = {}
    metadata = {
        "palette_hint": md.get("palette_hint") or "",
        "lighting_hint": md.get("lighting_hint") or "",
        "material_hint": md.get("material_hint") or "",
        "style_anchor": md.get("style_anchor") or "",
        "product_name_en": md.get("product_name_en") or "",
    }

    prompts_raw = _parse(row.prompts_json, "[]")
    prompts = [
        {"role": p.get("role", ""), "prompt_en": p.get("prompt_en", "")}
        for p in prompts_raw if isinstance(p, dict)
    ]

    input_images_raw = _parse(getattr(row, "input_images_json", "[]"), "[]")
    input_images = [
        {
            "slot": im.get("slot") or _input_slot(idx),
            "filename": im.get("filename") or "",
            "path": im.get("path") or "",
            "size": int(im.get("size") or 0),
            "hint": im.get("hint") or "",
        }
        for idx, im in enumerate(input_images_raw)
        if isinstance(im, dict)
    ]
    if not input_images:
        input_images = [{
            "slot": "primary",
            "filename": row.image_filename,
            "path": row.image_path,
            "size": int(row.image_size_bytes or 0),
            "hint": "",
        }]

    input_snapshot_raw = _parse(getattr(row, "input_snapshot_json", "{}"), "{}")
    if not isinstance(input_snapshot_raw, dict):
        input_snapshot_raw = {}
    snapshot_images_raw = input_snapshot_raw.get("images")
    if not isinstance(snapshot_images_raw, list) or not snapshot_images_raw:
        snapshot_images = input_images
    else:
        snapshot_images = [
            {
                "slot": im.get("slot") or _input_slot(idx),
                "filename": im.get("filename") or "",
                "path": im.get("path") or "",
                "size": int(im.get("size") or 0),
                "hint": im.get("hint") or "",
            }
            for idx, im in enumerate(snapshot_images_raw)
            if isinstance(im, dict)
        ] or input_images
    input_snapshot = {
        "product_name": input_snapshot_raw.get("product_name") or row.product_name,
        "dimensions": input_snapshot_raw.get("dimensions") or (row.dimensions or ""),
        "competitor_url": (
            input_snapshot_raw.get("competitor_url")
            if input_snapshot_raw.get("competitor_url") is not None
            else row.competitor_url
        ),
        "listing_copy": input_snapshot_raw.get("listing_copy"),
        "images": snapshot_images,
    }

    images_raw = _parse(row.images_json, "[]")
    images = [
        {
            "role": im.get("role", ""),
            "ok": bool(im.get("ok")),
            "filename": im.get("filename") or "",
            "size": int(im.get("size") or 0),
            "error": im.get("error"),
            "path": im.get("path") or "",
            "upstream_url": im.get("upstream_url") or "",
            "proxy_url": im.get("proxy_url") or "",
            "attempts": im.get("attempts"),
            "upstream_filename": im.get("upstream_filename") or "",
            "download_error": im.get("download_error"),
            
            "bed_url": im.get("bed_url") or "",
        }
        for im in images_raw if isinstance(im, dict)
    ]

    return {
        "id": row.id,
        "uploader_id": row.uploader_id,
        "uploader_name": row.uploader_name,
        "product_name": row.product_name,
        "dimensions": row.dimensions or "",
        "image_filename": row.image_filename,
        "image_size_bytes": row.image_size_bytes,
        "input_images": input_images,
        "input_snapshot": input_snapshot,
        "analysis_cn": row.analysis_cn,
        "analysis_en": row.analysis_en,
        "prompts": prompts,
        "images": images,
        "metadata": metadata,
        "competitor_url": row.competitor_url,
        "competitor_insights": row.competitor_insights,
        "competitor_insights_cn": row.competitor_insights_cn,
        "images_ok": row.images_ok,
        "images_total": row.images_total,
        "batch_id": row.batch_id or "",
        "latency_ms": row.latency_ms,
        "created_at": row.created_at,
    }


def row_to_drawdev_payload_serializable(row: PromptGenDrawDevHistory) -> dict:
    """row_to_drawdev_payload 的 JSON-safe 版 — datetime 转 ISO,供 NDJSON persisted 事件用。"""
    p = row_to_drawdev_payload(row)
    if hasattr(p.get("created_at"), "isoformat"):
        p["created_at"] = p["created_at"].isoformat()
    return p








async def regenerate_draw_dev(
    *,
    product_name: str,
    dimensions: str,
    analysis_en: str,
    metadata: Dict[str, Any],
    roles: List[str],
    hint: Optional[str] = None,
    listing_copy: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """调上游 /api/v1/draw-dev/regenerate(同步 JSON);返回 {prompts, metadata, metadata_cn, warnings}。

    复用上一轮 analysis_en(不重跑视觉)+ roles(复用同一套图位);失败抛 RuntimeError
    供上层转成流内 error 事件。timeout 用 prompts 同档(M3 ~1.5-2.5min)。
    """
    body: Dict[str, Any] = {
        "product_name": product_name,
        "analysis_en": analysis_en,
        "metadata": metadata,
    }
    if dimensions:
        body["dimensions"] = dimensions
    if roles:
        body["roles"] = roles
    if hint:
        body["hint"] = hint
    if listing_copy:
        body["listing_copy"] = listing_copy

    try:
        async with httpx.AsyncClient(timeout=DRAW_DEV_PROMPTS_TIMEOUT_S) as client:
            resp = await client.post(
                _draw_dev_regenerate_upstream_url(),
                json=body,
                headers={"Accept": "application/json"},
            )
    except httpx.TimeoutException:
        raise RuntimeError(f"风格重出超时(>{int(DRAW_DEV_PROMPTS_TIMEOUT_S)}s),请稍后重试")
    except httpx.RequestError as e:
        raise RuntimeError(f"出图服务暂时不可达: {e}")

    if resp.status_code != 200:
        try:
            eb = resp.json()
            et = eb.get("error_type") or "UPSTREAM_ERROR"
            msg = eb.get("message") or resp.text[:300]
            hintmsg = eb.get("user_hint")
        except Exception:
            et = "UPSTREAM_ERROR"
            msg = resp.text[:300]
            hintmsg = None
        raise RuntimeError(hintmsg or f"风格重出失败[{et}]: {msg}")

    data = resp.json()
    prompts = [
        {"role": p.get("role") or "", "prompt_en": p.get("prompt_en") or ""}
        for p in (data.get("prompts") or [])
        if isinstance(p, dict) and p.get("role") and p.get("prompt_en")
    ]
    if not prompts:
        raise RuntimeError("风格重出未返回可用提示词")
    return {
        "prompts": prompts,
        "metadata": data.get("metadata") or {},
        "metadata_cn": data.get("metadata_cn") or {},
        "warnings": data.get("warnings") or [],
    }
