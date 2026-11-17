"""See the collaboration README for environment and data scope."""
import base64
import json
import logging
import re
import threading
import time
from datetime import datetime
from typing import AsyncIterator, Optional, Tuple, List, Dict, Any
from urllib.parse import unquote, urlsplit

import httpx
from starlette.concurrency import run_in_threadpool

from config import config as _cfg




import database as _db
from prompt_gen import storage
from prompt_gen.models import (
    PromptGenDrawDevHistory,
    PromptGenHistory,
    PromptGenJob,
    PromptGenMegaHistory,
)
from prompt_gen.schemas import HistoryRow, Angle, ImagePromptResult




UPSTREAM_TIMEOUT_S = 240.0


DRAW_DEV_IMAGES_TIMEOUT_S = 300.0


DRAW_DEV_EDIT_TIMEOUT_S = 300.0
logger = logging.getLogger("prompt_gen.drawdev_persist")


class UpstreamError(Exception):
    def __init__(
        self,
        error_type: str,
        message: str,
        status: int = 502,
        user_hint: Optional[str] = None,
    ):
        self.error_type = error_type
        self.message = message
        self.status = status
        self.user_hint = user_hint  
        super().__init__(message)


def _upstream_base() -> str:
    """See the collaboration README for environment and data scope."""
    pg = _cfg.get("prompt_gen") or {}
    base = pg.get("upstream_url")
    if not base:
        raise RuntimeError(
            "prompt_gen.upstream_url 必须在 config.yaml 配置 "
            "(原代码兜底 192.0.2.1:8100 已删 — 环境敏感不该硬编码)"
        )
    return base.rstrip("/")


def _upstream_url() -> str:
    return _upstream_base() + "/api/v1/analyze"


def _regenerate_upstream_url() -> str:
    """单角度刷新上游 URL — 共用同一个 prompt_gen.upstream_url 配置."""
    return _upstream_base() + "/api/v1/image-prompt/regenerate"


def _analyze_dev_upstream_url() -> str:
    """整图 mega prompt 上游 URL — 共用同一个 prompt_gen.upstream_url 配置."""
    return _upstream_base() + "/api/v1/analyze-dev"


def _analyze_dev_regenerate_upstream_url() -> str:
    """整图 mega prompt 重生成上游 URL — 共用同一个 prompt_gen.upstream_url 配置."""
    return _upstream_base() + "/api/v1/analyze-dev/regenerate"


def _draw_dev_prompts_upstream_url() -> str:
    """套图直出 第一步(出 6 段 prompt)上游 URL — 共用 prompt_gen.upstream_url 配置."""
    return _upstream_base() + "/api/v1/draw-dev/prompts"


def _draw_dev_images_upstream_url() -> str:
    """套图直出 第二步(出 N 张图)上游 URL — 共用 prompt_gen.upstream_url 配置."""
    return _upstream_base() + "/api/v1/draw-dev/images"


def _progress_image_download_url(upstream_url: str) -> str:
    """Accept only the configured draw origin's expected /dl-file path."""
    base = urlsplit(_upstream_base())
    source = str(upstream_url or "")
    if any(ord(character) < 32 or ord(character) == 127 for character in source):
        raise ValueError("invalid progress image source")
    candidate = urlsplit(source)
    if base.scheme not in {"http", "https"} or not base.hostname:
        raise ValueError("invalid progress image source")

    if candidate.scheme or candidate.netloc:
        if candidate.scheme not in {"http", "https"} or not candidate.hostname:
            raise ValueError("invalid progress image source")
        try:
            base_port = base.port or (443 if base.scheme == "https" else 80)
            candidate_port = candidate.port or (443 if candidate.scheme == "https" else 80)
        except ValueError as exc:
            raise ValueError("invalid progress image source") from exc
        if (
            candidate.scheme.lower() != base.scheme.lower()
            or candidate.hostname.lower() != base.hostname.lower()
            or candidate_port != base_port
            or candidate.username is not None
            or candidate.password is not None
        ):
            raise ValueError("invalid progress image source")
    else:
        if not source.startswith("/"):
            raise ValueError("invalid progress image source")

    if candidate.query or candidate.fragment:
        raise ValueError("invalid progress image source")
    decoded_path = unquote(candidate.path)
    if (
        unquote(decoded_path) != decoded_path
        or any(ord(character) < 32 or ord(character) == 127 for character in decoded_path)
    ):
        raise ValueError("invalid progress image source")
    match = re.fullmatch(
        r"/dl-file/([A-Za-z0-9._-]{1,64})/"
        r"([A-Za-z0-9._-]{1,128}\.(?:png|jpg|jpeg|webp))",
        decoded_path,
    )
    if match is None or match.group(1) in {".", ".."}:
        raise ValueError("invalid progress image source")
    return f"{base.scheme}://{base.netloc}{decoded_path}"


def persist_drawdev_progress_image(event: Dict[str, Any]) -> Dict[str, Any]:
    role = str(event.get("role") or "")[:128]
    try:
        attempts = min(max(0, int(event.get("attempts") or 0)), 1_000_000)
    except (TypeError, ValueError, OverflowError):
        attempts = 0
    if not event.get("ok") or not event.get("url"):
        return {
            "type": "image",
            "role": role,
            "ok": False,
            "path": "",
            "filename": "",
            "size": 0,
            "attempts": attempts,
            "error": "图片生成失败",
        }

    download_url = _progress_image_download_url(str(event.get("url") or ""))
    raw = bytearray()
    with httpx.Client(timeout=60.0, follow_redirects=False) as client:
        with client.stream(
            "GET",
            download_url,
            headers={"Accept-Encoding": "identity"},
        ) as response:
            if response.status_code != 200:
                raise RuntimeError("progress image download failed")
            content_length = response.headers.get("Content-Length")
            try:
                declared_size = int(content_length) if content_length is not None else None
            except (TypeError, ValueError):
                declared_size = None
            if declared_size is not None and declared_size > storage.MAX_BYTES:
                raise storage.StorageError("TOO_LARGE", "progress image exceeds size limit")
            for chunk in response.iter_bytes(chunk_size=64 * 1024):
                if not chunk:
                    continue
                if len(raw) + len(chunk) > storage.MAX_BYTES:
                    raise storage.StorageError("TOO_LARGE", "progress image exceeds size limit")
                raw.extend(chunk)
    if not raw:
        raise storage.StorageError("BAD_BASE64", "progress image is empty")
    rel_path, size = storage.save_raw_image(bytes(raw), "png")
    return {
        "type": "image",
        "role": role,
        "ok": True,
        "path": rel_path,
        "filename": f"{role}_0.png",
        "size": size,
        "attempts": attempts,
        "error": "",
    }


def _draw_dev_regenerate_upstream_url() -> str:
    """套图直出 重出(改锚点复用同一套,仅 composer)上游 URL — 共用配置."""
    return _upstream_base() + "/api/v1/draw-dev/regenerate"


def _image_edit_upstream_url() -> str:
    """单图重绘(蒙版 inpainting)上游 URL — 共用 prompt_gen.upstream_url 配置."""
    return _upstream_base() + "/api/v1/image/edit"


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


def _input_slot(idx: int) -> str:
    return "primary" if idx == 0 else f"reference_{idx}"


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
) -> Dict[str, Any]:
    """第一步只让上游看主图:参考图不参与视觉识别/提示词生成。"""
    product_images = _normalize_input_images(input_images=input_images)
    body: Dict[str, Any] = {
        "product_image": _draw_dev_single_image(product_images[0]),
        "product_name": product_name,
        "dimensions": dimensions,
    }
    if competitor_url:
        body["competitor_url"] = competitor_url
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


def _url_filename(url: str, fallback: str) -> str:
    tail = (url or "").split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]
    return tail or fallback


async def stream_analyze_dev(
    *,
    product_name: str,
    dimensions: str,
    image_b64: str,
    image_filename: str,
    uploader_id: int,
    uploader_name: str,
    competitor_url: Optional[str] = None,
) -> AsyncIterator[bytes]:
    """流式转发上游 /api/v1/analyze-dev + 成功落库(整套出图历史)。

    跟 stream_analyze 同范式:边透传边聚合,上游 done 前若出了 megaprompt_en 就
    存图 + 落 prompt_gen_mega_history + 补 persisted 事件,再推自己的 done。

    收录规则:
      - 仅成功(有 megaprompt_en)才落库 + 存图;PROMPT_ERROR / ANALYZE_ERROR 等
        失败不收录(无可用产物)— error 事件已透传,直接 done。
      - 存图只在成功时做(失败/重试不产生孤儿图)。
      - finally 兜底:用户中途关页(GeneratorExit)但已聚合到 megaprompt_en → 同步补存。

    上游事件序列(见 draw analyze-dev-api 文档 §3):
      analysis_en → analysis_cn → competitor?(仅传 url 时)→ megaprompt →
      megaprompt_cn → done;失败时上游插 error 再 done(HTTP 仍 200)。
    预处理失败(4xx)发生在开流前,读 body 翻成单个 error 事件 + done。
    """
    body: Dict[str, Any] = {
        "product_image": {
            "base64": image_b64,
            "filename": image_filename,
        },
        "product_name": product_name,
        "dimensions": dimensions,
    }
    if competitor_url:
        body["competitor_url"] = competitor_url

    t0 = time.monotonic()
    accumulated: Dict[str, Any] = {
        "analysis_cn": "",
        "analysis_en": "",
        "megaprompt_en": "",
        "megaprompt_cn": "",
        "metadata": {},
        "competitor_insights": "",
        "competitor_insights_cn": "",
        "had_error": False,
    }
    persisted = False

    try:
        
        try:
            async with httpx.AsyncClient(timeout=UPSTREAM_TIMEOUT_S) as client:
                async with client.stream(
                    "POST",
                    _analyze_dev_upstream_url(),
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
                                f"[prompt_gen] analyze-dev NDJSON 解析失败,跳过该行: {e}; "
                                f"line_len={len(line)}"
                            )
                            continue

                        ev_type = ev.get("type")
                        if ev_type == "analysis_en":
                            accumulated["analysis_en"] = ev.get("text") or ""
                        elif ev_type == "analysis_cn":
                            accumulated["analysis_cn"] = ev.get("text") or ""
                        elif ev_type == "megaprompt":
                            accumulated["megaprompt_en"] = ev.get("megaprompt_en") or ""
                            md = ev.get("metadata")
                            if isinstance(md, dict):
                                accumulated["metadata"] = md
                            accumulated["competitor_insights"] = ev.get("competitor_insights") or ""
                        elif ev_type == "megaprompt_cn":
                            accumulated["megaprompt_cn"] = ev.get("megaprompt_cn") or ""
                            accumulated["competitor_insights_cn"] = ev.get("competitor_insights_cn") or ""
                        elif ev_type == "error":
                            accumulated["had_error"] = True
                        elif ev_type == "done":
                            break

                        yield _jsonline(ev)

        except httpx.TimeoutException:
            yield _jsonline({
                "type": "error",
                "error_type": "UPSTREAM_TIMEOUT",
                "message": f"上游生成超时(>{int(UPSTREAM_TIMEOUT_S)}s)",
                "user_hint": "生成超时, 请稍后重试",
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

        
        if accumulated["had_error"] or not accumulated["megaprompt_en"]:
            yield _jsonline({"type": "done"})
            return

        persisted_payload = _persist_mega_history(
            accumulated=accumulated,
            uploader_id=uploader_id,
            uploader_name=uploader_name,
            product_name=product_name,
            dimensions=dimensions,
            image_b64=image_b64,
            image_filename=image_filename,
            competitor_url=competitor_url,
            latency_ms=latency_ms,
        )

        if persisted_payload is not None:
            persisted = True
            yield _jsonline({"type": "persisted", "history": persisted_payload})
        else:
            
            yield _jsonline({
                "type": "warning",
                "message": "mega persist_failed: 见后端 log",
            })

        yield _jsonline({"type": "done"})

    finally:
        
        
        
        if not persisted and accumulated.get("megaprompt_en"):
            try:
                latency_ms_final = int((time.monotonic() - t0) * 1000)
                payload_final = _persist_mega_history(
                    accumulated=accumulated,
                    uploader_id=uploader_id,
                    uploader_name=uploader_name,
                    product_name=product_name,
                    dimensions=dimensions,
                    image_b64=image_b64,
                    image_filename=image_filename,
                    competitor_url=competitor_url,
                    latency_ms=latency_ms_final,
                )
                if payload_final:
                    print(f"[prompt_gen] mega partial save on cancel/exit ok, id={payload_final.get('id')}")
                else:
                    print(f"[prompt_gen] mega partial save on cancel/exit FAILED (see _persist_mega_history log)")
            except Exception as e:
                print(f"[prompt_gen] mega partial save exception (swallowed): {e}")


def _persist_mega_history(
    *,
    accumulated: Dict[str, Any],
    uploader_id: int,
    uploader_name: str,
    product_name: str,
    dimensions: str,
    image_b64: str,
    image_filename: str,
    competitor_url: Optional[str],
    latency_ms: int,
) -> Optional[dict]:
    """同步落库 prompt_gen_mega_history(只在成功生成时调)。成功返回 serializable payload, 失败 None.

    存图也在这里做 —— 整套出图只在成功时存图,避免 PROMPT_ERROR/重试产生孤儿图。
    用 accumulated 缓存 _rel_path/_size:正常路径与 finally 兜底若都跑,也只存一次图。
    """
    try:
        rel_path = accumulated.get("_rel_path")
        size = accumulated.get("_size", 0)
        if not rel_path:
            rel_path, size, _raw = storage.save_image(image_b64, image_filename)
            accumulated["_rel_path"] = rel_path
            accumulated["_size"] = size

        md = accumulated.get("metadata")
        if not isinstance(md, dict):
            md = {}

        s = _db.SessionLocal()
        try:
            row = PromptGenMegaHistory(
                uploader_id=uploader_id,
                uploader_name=uploader_name,
                product_name=product_name,
                dimensions=dimensions or "",
                image_filename=image_filename,
                image_path=rel_path,
                image_size_bytes=size,
                analysis_cn=accumulated.get("analysis_cn") or "",
                analysis_en=accumulated.get("analysis_en") or "",
                megaprompt_en=accumulated.get("megaprompt_en") or "",
                megaprompt_cn=accumulated.get("megaprompt_cn") or "",
                metadata_json=json.dumps(md, ensure_ascii=False),
                competitor_url=competitor_url,
                competitor_insights=accumulated.get("competitor_insights") or "",
                competitor_insights_cn=accumulated.get("competitor_insights_cn") or "",
                latency_ms=latency_ms,
            )
            s.add(row)
            s.commit()
            s.refresh(row)
            
            return row_to_mega_payload_serializable(row)
        finally:
            s.close()
    except Exception as e:
        print(f"[prompt_gen] _persist_mega_history failed: {e}")
        return None


def row_to_mega_payload(row: PromptGenMegaHistory) -> dict:
    """ORM → 出参,把 metadata_json parse 回 5 字段对象。"""
    try:
        md = json.loads(row.metadata_json or "{}")
        if not isinstance(md, dict):
            md = {}
    except Exception:
        md = {}
    metadata = {
        "palette_hint": md.get("palette_hint") or "",
        "lighting_hint": md.get("lighting_hint") or "",
        "material_hint": md.get("material_hint") or "",
        "style_anchor": md.get("style_anchor") or "",
        "product_name_en": md.get("product_name_en") or "",
    }
    return {
        "id": row.id,
        "uploader_id": row.uploader_id,
        "uploader_name": row.uploader_name,
        "product_name": row.product_name,
        "dimensions": row.dimensions or "",
        "image_filename": row.image_filename,
        "image_size_bytes": row.image_size_bytes,
        "analysis_cn": row.analysis_cn,
        "analysis_en": row.analysis_en,
        "megaprompt_en": row.megaprompt_en,
        "megaprompt_cn": row.megaprompt_cn,
        "metadata": metadata,
        "competitor_url": row.competitor_url,
        "competitor_insights": row.competitor_insights,
        "competitor_insights_cn": row.competitor_insights_cn,
        "latency_ms": row.latency_ms,
        "created_at": row.created_at,
    }


def row_to_mega_payload_serializable(row: PromptGenMegaHistory) -> dict:
    """row_to_mega_payload 的 JSON-safe 版 — datetime 转 ISO,供 NDJSON persisted 事件用。"""
    p = row_to_mega_payload(row)
    if hasattr(p.get("created_at"), "isoformat"):
        p["created_at"] = p["created_at"].isoformat()
    return p








async def stream_draw_dev_prompts(
    *,
    product_name: str,
    dimensions: str,
    image_b64: Optional[str] = None,
    image_filename: Optional[str] = None,
    input_images: Optional[List[Dict[str, Any]]] = None,
    competitor_url: Optional[str] = None,
) -> AsyncIterator[bytes]:
    """第一步:流式转发上游 /api/v1/draw-dev/prompts(纯透传,不落库)。

    产出 6 段独立角色 prompt + metadata + 竞品洞察;逐行原样透传(含上游 done),
    不聚合不持久化 —— 落库发生在第二步出图成功之后(见 stream_draw_dev_images)。
    事件序列(见 draw draw-dev-api 文档 §2.2):
      analysis_en → analysis_cn → competitor?(仅传 url)→ prompts → metadata_cn → done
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
    )

    try:
        async with httpx.AsyncClient(timeout=UPSTREAM_TIMEOUT_S) as client:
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
                            f"[prompt_gen] draw-dev/prompts NDJSON 解析失败,跳过该行: {e}; "
                            f"line_len={len(line)}"
                        )
                        continue
                    yield _jsonline(ev)

    except httpx.TimeoutException:
        yield _jsonline({
            "type": "error",
            "error_type": "UPSTREAM_TIMEOUT",
            "message": f"上游生成超时(>{int(UPSTREAM_TIMEOUT_S)}s)",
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
    rewrite_urls: bool = True,
    result_sink: Optional[Dict[str, Any]] = None,
) -> AsyncIterator[bytes]:
    """第二步:流式转发上游 /api/v1/draw-dev/images + 改写图 url + 出图成功落库。

    上游逐张 image 事件的 url 是 draw 后端的 /dl-file/...(浏览器够不着内网),
    这里改写成本服务的 /api/prompt-gen/draw-dev/file/... 即时代理路径再透传 →
    前端能渐进显示。上游 done 后:下载成功的图存盘 + 落 prompt_gen_drawdev_history
    + 补 persisted,再推自己的 done。

    收录规则:至少出 1 张图(ok_count>=1)才落库;0 张直接 done(error 已透传)。
    finally 兜底:用户中途关页(GeneratorExit)但已出图 → 同步补存。

    上游事件序列(见 draw draw-dev-api 文档 §3.2):
      start → N×image(完成即发,顺序非固定)→ done;某张失败走 image.ok=false 不影响其余。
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
                                f"[prompt_gen] draw-dev/images NDJSON 解析失败,跳过该行: {e}; "
                                f"line_len={len(line)}"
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
                            if rewrite_urls and ok and "/dl-file/" in url:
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

        
        
        persisted_payload = await run_in_threadpool(
            _persist_drawdev_history,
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
            latency_ms_final = int((time.monotonic() - t0) * 1000)

            def _bg_partial_save():
                try:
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
                        print(f"[prompt_gen] drawdev partial save on cancel/exit ok, id={payload_final.get('id')}")
                    else:
                        print(f"[prompt_gen] drawdev partial save on cancel/exit FAILED (see _persist_drawdev_history log)")
                except Exception as e:
                    print(f"[prompt_gen] drawdev partial save exception (swallowed): {e}")

            threading.Thread(target=_bg_partial_save, daemon=True).start()


def _persist_drawdev_history(
    *,
    acc: Dict[str, Any],
    prompts: List[Dict[str, Any]],
    context: Dict[str, Any],
    input_images: List[Dict[str, str]],
    uploader_id: int,
    uploader_name: str,
    latency_ms: int,
    source_job_id: Optional[int] = None,
    expected_lease_owner: Optional[str] = None,
) -> Optional[dict]:
    """同步落库 prompt_gen_drawdev_history(只在出≥1 张图时调)。成功返回 serializable payload, 失败 None.

    存输入图 + 逐张下载上游产出图存盘 + 插行。用 acc 缓存 _rel_path / _images_saved,
    正常路径与 finally 兜底都跑时也只存一次图。
    """
    try:
        if source_job_id is not None and not _drawdev_job_owned(
            int(source_job_id),
            expected_lease_owner or "",
        ):
            logger.warning(
                "event=history.persist.rejected job_id=%s reason=stale_owner",
                source_job_id,
            )
            return None

        
        input_images_saved = acc.get("_input_images_saved")
        if input_images_saved is None:
            input_images_saved = []
            for idx, im in enumerate(input_images):
                rel_path, size, _raw = storage.save_image(
                    im.get("base64") or "",
                    im.get("filename") or f"input-{idx + 1}.png",
                )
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
                        print(f"[prompt_gen] drawdev 下载/存图失败 role={role}: {e}")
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
        if source_job_id is not None and images_ok < 1:
            logger.warning(
                "event=history.persist.rejected job_id=%s reason=no_saved_images images_total=%s",
                source_job_id,
                images_total,
            )
            return None
        input_snapshot = {
            "product_name": context.get("product_name") or "",
            "dimensions": context.get("dimensions") or "",
            "competitor_url": context.get("competitor_url"),
            "images": input_images_saved,
        }
        workflow = str(context.get("workflow") or "")[:64]
        vnext_project_id = str(context.get("vnext_project_id") or "")[:160]
        if workflow:
            input_snapshot["workflow"] = workflow
        if vnext_project_id:
            input_snapshot["vnext_project_id"] = vnext_project_id

        s = _db.SessionLocal()
        try:
            source_job = None
            if source_job_id is not None:
                source_job_query = s.query(PromptGenJob).filter(
                    PromptGenJob.id == int(source_job_id)
                )
                bind = s.get_bind()
                if bind is not None and bind.dialect.name != "sqlite":
                    source_job_query = source_job_query.with_for_update()
                source_job = source_job_query.first()
                now = datetime.now()
                if (
                    source_job is None
                    or source_job.status != "running"
                    or source_job.lease_owner != (expected_lease_owner or "")
                    or (
                        source_job.deadline_at is not None
                        and source_job.deadline_at <= now
                    )
                ):
                    s.rollback()
                    logger.warning(
                        "event=history.persist.rejected job_id=%s reason=fence_check",
                        source_job_id,
                    )
                    return None

            row = PromptGenDrawDevHistory(
                source_job_id=source_job_id,
                uploader_id=uploader_id,
                uploader_name=uploader_name,
                product_name=context.get("product_name") or "",
                dimensions=context.get("dimensions") or "",
                image_filename=image_filename,
                image_path=rel_path,
                image_size_bytes=size,
                input_images_json=json.dumps(input_images_saved, ensure_ascii=False),
                input_snapshot_json=json.dumps(input_snapshot, ensure_ascii=False),
                analysis_cn=context.get("analysis_cn") or "",
                analysis_en=context.get("analysis_en") or "",
                metadata_json=json.dumps(md, ensure_ascii=False),
                prompts_json=json.dumps(prompts, ensure_ascii=False),
                images_json=json.dumps(images_saved, ensure_ascii=False),
                batch_id=acc.get("batch_id") or "",
                images_ok=images_ok,
                images_total=images_total,
                competitor_url=context.get("competitor_url"),
                competitor_insights=context.get("competitor_insights") or "",
                competitor_insights_cn=context.get("competitor_insights_cn") or "",
                latency_ms=latency_ms,
            )
            s.add(row)
            s.flush()
            execution_ms = 0
            if source_job is not None:
                now = datetime.now()
                if (
                    source_job.deadline_at is not None
                    and source_job.deadline_at <= now
                ):
                    s.rollback()
                    logger.warning(
                        "event=history.persist.rejected job_id=%s reason=deadline_before_commit",
                        source_job_id,
                    )
                    return None
                if source_job.started_at is not None:
                    execution_ms = max(
                        0,
                        int((now - source_job.started_at).total_seconds() * 1000),
                    )
                source_job.status = "succeeded"
                source_job.phase = "completed"
                unresolved = acc.get("_vnext_unresolved_assets") or []
                source_job.outcome = (
                    "partial"
                    if images_ok < images_total or unresolved
                    else "full"
                )
                source_job.images_ok = images_ok
                source_job.images_total = images_total
                source_job.result_history_id = int(row.id)
                source_job.error_message = ""
                source_job.payload_json = "{}"
                source_job.finished_at = now
                source_job.lease_owner = ""
                source_job.lease_expires_at = None
                source_job.notification_read_at = None
            s.commit()
            s.refresh(row)
            if source_job is not None:
                logger.info(
                    "event=history.persist.committed job_id=%s history_id=%s outcome=%s "
                    "images_ok=%s images_total=%s generation_ms=%s execution_ms=%s",
                    source_job_id,
                    row.id,
                    source_job.outcome,
                    images_ok,
                    images_total,
                    latency_ms,
                    execution_ms,
                )
            return row_to_drawdev_payload_serializable(row)
        finally:
            s.close()
    except Exception as e:
        print(f"[prompt_gen] _persist_drawdev_history failed: {e}")
        return None


def _drawdev_job_owned(source_job_id: int, expected_lease_owner: str) -> bool:
    """Cheap preflight; the final row lock below is the authoritative fence."""
    s = _db.SessionLocal()
    try:
        row = s.query(PromptGenJob).filter(PromptGenJob.id == source_job_id).first()
        return bool(
            row is not None
            and row.status == "running"
            and row.lease_owner == expected_lease_owner
            and (row.deadline_at is None or row.deadline_at > datetime.now())
        )
    finally:
        s.close()


def persist_drawdev_full_job_result(
    *,
    source_job_id: int,
    expected_lease_owner: str,
    acc: Dict[str, Any],
    prompts: List[Dict[str, Any]],
    context: Dict[str, Any],
    input_images: List[Dict[str, str]],
    uploader_id: int,
    uploader_name: str,
    latency_ms: int,
) -> Optional[dict]:
    """Persist history and finalize its full job in one fenced transaction."""
    return _persist_drawdev_history(
        acc=acc,
        prompts=prompts,
        context=context,
        input_images=input_images,
        uploader_id=uploader_id,
        uploader_name=uploader_name,
        latency_ms=latency_ms,
        source_job_id=source_job_id,
        expected_lease_owner=expected_lease_owner,
    )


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
        "workflow": str(input_snapshot_raw.get("workflow") or "")[:64],
        "vnext_project_id": str(
            input_snapshot_raw.get("vnext_project_id") or ""
        )[:160],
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


async def fetch_draw_dev_file(batch: str, filename: str) -> Tuple[int, bytes]:
    """即时代理:从 draw 后端拉 /dl-file/<batch>/<filename> 的图字节,返回 (status_code, content)。

    出图过程中前端拿改写后的 /api/prompt-gen/draw-dev/file/... 来源,经此函数回源。
    httpx.RequestError 由 router 兜成 502;调用方需自行校验 batch/filename 防穿越。
    """
    url = _upstream_base() + f"/dl-file/{batch}/{filename}"
    async with httpx.AsyncClient(timeout=60.0) as client:
        r = await client.get(url)
        return r.status_code, r.content


async def edit_draw_dev_image(
    *,
    image_b64: str,
    image_filename: str,
    prompt: str,
    mask_b64: Optional[str] = None,
    mask_filename: Optional[str] = None,
    size: Optional[str] = None,
    quality: Optional[str] = None,
) -> dict:
    """同步代理上游 /api/v1/image/edit(蒙版 inpainting,~30-90s),返回 {ok, image_b64, ...}。

    跟 regenerate_* 同范式:不流式、不碰 DB(落库由 router 用 apply_drawdev_image_replace 单做)。
    上游错误抛 UpstreamError(router 透传 error_type 给前端)。
    """
    body: Dict[str, Any] = {
        "image": {"base64": image_b64, "filename": image_filename},
        "prompt": prompt,
        "size": size or "1024x1024",
        "quality": quality or "high",
    }
    if mask_b64:
        body["mask"] = {"base64": mask_b64, "filename": mask_filename or "mask.png"}

    try:
        async with httpx.AsyncClient(timeout=DRAW_DEV_EDIT_TIMEOUT_S) as client:
            resp = await client.post(
                _image_edit_upstream_url(),
                json=body,
                headers={"Accept": "application/json"},
            )
            if resp.status_code == 200:
                return resp.json()
            try:
                eb = resp.json()
            except Exception:
                eb = {"error_type": "UPSTREAM_ERROR", "message": resp.text[:200]}
            raise UpstreamError(
                error_type=eb.get("error_type", "UPSTREAM_ERROR"),
                message=eb.get("message", "上游返回非 200"),
                status=resp.status_code,
                user_hint=eb.get("user_hint"),
            )
    except httpx.TimeoutException:
        
        raise UpstreamError(
            error_type="UPSTREAM_TIMEOUT",
            message=f"上游重绘超时(>{int(DRAW_DEV_EDIT_TIMEOUT_S)}s)",
            status=504,
            user_hint="重绘超时,请重试(可缩小蒙版范围或简化提示词)",
        )
    except httpx.RequestError as e:
        raise UpstreamError(
            error_type="UPSTREAM_UNREACHABLE",
            message=f"上游不可达: {e}",
            status=502,
            user_hint="出图服务暂时不可达,请稍后重试",
        )


def apply_drawdev_image_replace(
    db,
    row: PromptGenDrawDevHistory,
    role: str,
    image_b64: str,
    prompt: Optional[str] = None,
) -> Optional[dict]:
    """把编辑后的图覆盖存回该历史行某角色 —— 存新图 + 改 images_json(+可选 prompts_json),删旧图。

    用 router 传进来的 get_db session(跟 delete / apply_mega_regen 一致)。返回刷新后的 payload。
    """
    try:
        raw = base64.b64decode(image_b64, validate=True)
    except Exception as e:
        print(f"[prompt_gen] drawdev edit b64 decode failed: {e}")
        return None
    try:
        new_rel, new_size = storage.save_raw_image(raw, "png")
    except Exception as e:
        print(f"[prompt_gen] drawdev edit save failed: {e}")
        return None

    try:
        images = json.loads(row.images_json or "[]")
        if not isinstance(images, list):
            images = []
    except Exception:
        images = []

    old_path = None
    hit = False
    for im in images:
        if isinstance(im, dict) and im.get("role") == role:
            old_path = im.get("path")
            im["ok"] = True
            im["path"] = new_rel
            im["filename"] = f"{role}_0.png"
            im["size"] = new_size
            im["error"] = None
            hit = True
            break
    if not hit:
        images.append({
            "role": role, "ok": True, "path": new_rel,
            "filename": f"{role}_0.png", "size": new_size, "error": None,
        })
    row.images_json = json.dumps(images, ensure_ascii=False)
    row.images_ok = sum(1 for im in images if isinstance(im, dict) and im.get("ok"))

    
    if prompt:
        try:
            prompts = json.loads(row.prompts_json or "[]")
            if isinstance(prompts, list):
                phit = False
                for p in prompts:
                    if isinstance(p, dict) and p.get("role") == role:
                        p["prompt_en"] = prompt
                        phit = True
                        break
                if not phit:
                    prompts.append({"role": role, "prompt_en": prompt})
                row.prompts_json = json.dumps(prompts, ensure_ascii=False)
        except Exception:
            pass

    db.commit()
    db.refresh(row)

    
    if old_path and old_path != new_rel:
        try:
            ap = storage.absolute_path(old_path)
            if ap.exists():
                ap.unlink()
        except Exception as e:
            print(f"[prompt_gen] drawdev edit old img unlink failed (忽略): {e}")

    return row_to_drawdev_payload(row)


async def regenerate_prompt(payload: dict) -> dict:
    """同步转发到上游 /api/v1/image-prompt/regenerate, 返回 JSON。

    跟 stream_analyze 共用同一个 httpx 模式 / timeout 配置, 但:
      - 不流式(上游本身就是同步 JSON, ~3-5s)
      - 不持久化(瞬态刷新, 不写 prompt_gen_history)
      - 不依赖 Session(整个函数不碰 DB)
    上游错误透传给前端, 保留 error_type 让前端走分支提示。
    """
    async with httpx.AsyncClient(timeout=UPSTREAM_TIMEOUT_S) as client:
        resp = await client.post(
            _regenerate_upstream_url(),
            json=payload,
            headers={"Accept": "application/json"},
        )
        if resp.status_code == 200:
            return resp.json()
        
        
        try:
            err_body = resp.json()
        except Exception:
            err_body = {"error_type": "UPSTREAM_ERROR", "message": resp.text[:200]}
        
        raise UpstreamError(
            error_type=err_body.get("error_type", "UPSTREAM_ERROR"),
            message=err_body.get("message", "上游返回非 200"),
            status=resp.status_code,
        )


async def regenerate_mega_prompt(payload: dict) -> dict:
    """同步转发到上游 /api/v1/analyze-dev/regenerate, 返回 JSON。

    跟 regenerate_prompt 同范式(同 httpx / timeout, 不流式, 不碰 DB), 但走 mega
    端点:编辑 5 个风格旋钮 + hint, 只重跑 composer 重写整段 mega prompt(~40-60s)。
    上游错误透传给 router(保留 error_type 让前端走分支提示)。
    """
    async with httpx.AsyncClient(timeout=UPSTREAM_TIMEOUT_S) as client:
        resp = await client.post(
            _analyze_dev_regenerate_upstream_url(),
            json=payload,
            headers={"Accept": "application/json"},
        )
        if resp.status_code == 200:
            return resp.json()
        try:
            err_body = resp.json()
        except Exception:
            err_body = {"error_type": "UPSTREAM_ERROR", "message": resp.text[:200]}
        raise UpstreamError(
            error_type=err_body.get("error_type", "UPSTREAM_ERROR"),
            message=err_body.get("message", "上游返回非 200"),
            status=resp.status_code,
        )


async def regenerate_draw_dev_prompts(payload: dict) -> dict:
    """同步转发上游 /api/v1/draw-dev/regenerate, 返回 JSON(套图直出 重出, 仅 composer)。

    跟 regenerate_mega_prompt 同范式(同 httpx / timeout, 不流式, 不碰 DB), 但走 draw-dev:
    改 5 风格锚点 + hint + roles(复用同一套), 只重跑 composer 重写整组角色 prompt(M3, ~1.5-2.5min)。
    上游错误透传给 router(保留 error_type 让前端走分支提示)。
    """
    async with httpx.AsyncClient(timeout=UPSTREAM_TIMEOUT_S) as client:
        resp = await client.post(
            _draw_dev_regenerate_upstream_url(),
            json=payload,
            headers={"Accept": "application/json"},
        )
        if resp.status_code == 200:
            return resp.json()
        try:
            err_body = resp.json()
        except Exception:
            err_body = {"error_type": "UPSTREAM_ERROR", "message": resp.text[:200]}
        raise UpstreamError(
            error_type=err_body.get("error_type", "UPSTREAM_ERROR"),
            message=err_body.get("message", "上游返回非 200"),
            status=resp.status_code,
        )


def apply_mega_regen(
    db,
    row: PromptGenMegaHistory,
    *,
    megaprompt_en: str,
    megaprompt_cn: str,
    metadata: dict,
) -> dict:
    """重生成成功后覆盖写回已存在的 mega-history 行 —— 仅 megaprompt_en/cn + metadata_json。

    competitor_insights* / analysis_* / 图片等一概不动 → 自动保留;updated_at 由
    onupdate=func.now() 自动跳。用 router 传进来的 get_db session(跟 delete 路由一致)。
    返回刷新后的 payload(供 response_model 序列化)。
    """
    if not isinstance(metadata, dict):
        metadata = {}
    row.megaprompt_en = megaprompt_en
    row.megaprompt_cn = megaprompt_cn
    row.metadata_json = json.dumps(metadata, ensure_ascii=False)
    db.commit()
    db.refresh(row)
    return row_to_mega_payload(row)


def row_to_payload(row: PromptGenHistory) -> dict:
    """ORM → 出参,展开 JSON 列,补 is_legacy 标记。"""
    def _parse_json_list(s: str) -> list:
        try:
            v = json.loads(s or "[]")
            return v if isinstance(v, list) else []
        except Exception:
            return []

    angles_raw = _parse_json_list(row.angles_json)
    prompts_raw = _parse_json_list(row.prompts_json)
    warnings = _parse_json_list(row.warnings_json)
    warnings = [w for w in warnings if isinstance(w, str)]

    
    is_legacy = (
        not angles_raw and not prompts_raw and bool(row.nano_banana_prompt)
    )

    return {
        "id": row.id,
        "uploader_id": row.uploader_id,
        "uploader_name": row.uploader_name,
        "product_name": row.product_name,
        "image_filename": row.image_filename,
        "image_size_bytes": row.image_size_bytes,
        "analysis_cn": row.analysis_cn,
        "analysis_en": row.analysis_en,
        "angles": angles_raw,
        "prompts": prompts_raw,
        "nano_banana_prompt": row.nano_banana_prompt,
        "is_legacy": is_legacy,
        "warnings": warnings,
        "latency_ms": row.latency_ms,
        "created_at": row.created_at,
    }


def _jsonline(obj: dict) -> bytes:
    """序列化成 NDJSON 一行(含换行符)。"""
    return (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")


def _persist_history(
    *,
    accumulated: Dict[str, Any],
    uploader_id: int,
    uploader_name: str,
    product_name: str,
    image_filename: str,
    rel_path: str,
    size: int,
    latency_ms: int,
    extra_warnings: Optional[List[str]] = None,
) -> Optional[dict]:
    """同步落库 prompt_gen_history. 成功返回 serializable payload, 失败返 None.

    抽出来是为了让正常路径(yield persisted)和兜底路径(finally 内 GeneratorExit
    on cancel, 不能 yield)共用同一段 DB 写入代码.

    设计:同步函数, 在 async generator 内调几毫秒即返, 不需要 async DB driver.
    """
    try:
        s = _db.SessionLocal()  
        try:
            warnings = list(accumulated.get("warnings") or [])
            if extra_warnings:
                warnings.extend(extra_warnings)
            row = PromptGenHistory(
                uploader_id=uploader_id,
                uploader_name=uploader_name,
                product_name=product_name,
                image_filename=image_filename,
                image_path=rel_path,
                image_size_bytes=size,
                analysis_cn=accumulated.get("analysis_cn") or "",
                analysis_en=accumulated.get("analysis_en") or "",
                angles_json=json.dumps(accumulated.get("angles") or [], ensure_ascii=False),
                prompts_json=json.dumps(accumulated.get("prompts") or [], ensure_ascii=False),
                nano_banana_prompt="",  
                warnings_json=json.dumps(warnings, ensure_ascii=False),
                latency_ms=latency_ms,
            )
            s.add(row)
            s.commit()
            s.refresh(row)
            
            return row_to_payload_serializable(row)
        finally:
            s.close()
    except Exception as e:
        print(f"[prompt_gen] _persist_history failed: {e}")
        return None


async def stream_analyze(
    *,
    product_name: str,
    image_b64: str,
    image_filename: str,
    uploader_id: int,
    uploader_name: str,
) -> AsyncIterator[bytes]:
    """
    主入口 — async generator,产出 NDJSON 行字节给 StreamingResponse。

    透传上游全部事件,流结束后落库 + 补推 persisted 事件再推 done。

    ── 6.5.1 修复 ──
    本函数不再接 User 对象 / Session — 由 router.py 的 authenticate_eager
    短 session 验完 user 后传入 uploader_id / uploader_name 标量。落库段在
    本函数内部用 SessionLocal() 临时开短 session(毫秒级),不再持有整个流期。
    """
    
    try:
        rel_path, size, _raw = storage.save_image(image_b64, image_filename)
    except storage.StorageError as e:
        
        
        
        
        yield _jsonline({
            "type": "error",
            "error_type": e.error_type,
            "message": e.message,
        })
        yield _jsonline({"type": "done"})
        return

    
    t0 = time.monotonic()

    accumulated: Dict[str, Any] = {
        "analysis_cn": "",
        "analysis_en": "",
        "angles": [],
        "prompts": [],
        "warnings": [],
        "had_error": False,
    }

    
    
    
    persisted = False

    try:
        
        try:
            async with httpx.AsyncClient(timeout=UPSTREAM_TIMEOUT_S) as client:
                async with client.stream(
                    "POST",
                    _upstream_url(),
                    json={
                        "product_image": {
                            "base64": image_b64,
                            "filename": image_filename,
                        },
                        "product_name": product_name,
                    },
                    headers={
                        "Accept": "application/x-ndjson",
                        
                        
                        "Accept-Encoding": "identity",
                    },
                ) as resp:
                    if resp.status_code != 200:
                        
                        body_bytes = await resp.aread()
                        try:
                            body = json.loads(body_bytes.decode("utf-8", "replace"))
                            et = body.get("error_type") or "UPSTREAM_ERROR"
                            msg = body.get("message") or body_bytes.decode("utf-8", "replace")[:300]
                        except Exception:
                            et = "UPSTREAM_ERROR"
                            msg = body_bytes.decode("utf-8", "replace")[:300]
                        yield _jsonline({
                            "type": "error",
                            "error_type": et,
                            "message": f"上游 {resp.status_code}: {msg}",
                        })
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
                                f"[prompt_gen] NDJSON 解析失败,跳过该行: {e}; "
                                f"line_len={len(line)}"
                            )
                            continue

                        ev_type = ev.get("type")

                        
                        if ev_type == "analysis_cn":
                            accumulated["analysis_cn"] = ev.get("text") or ""
                        elif ev_type == "analysis_en":
                            accumulated["analysis_en"] = ev.get("text") or ""
                        elif ev_type == "angle_plan":
                            raw_angles = ev.get("angles") or []
                            accumulated["angles"] = [
                                {
                                    "key": a.get("key", ""),
                                    "label": a.get("label", ""),
                                    "label_cn": a.get("label_cn", ""),
                                    "description": a.get("description", ""),
                                    "description_cn": a.get("description_cn", ""),
                                    "rationale": a.get("rationale", ""),
                                    "source": a.get("source", "canonical"),
                                }
                                for a in raw_angles
                                if isinstance(a, dict) and a.get("key")
                            ]
                        elif ev_type == "image_prompt":
                            accumulated["prompts"].append({
                                "key": ev.get("key", ""),
                                "ok": bool(ev.get("ok", True)),
                                "prompt": ev.get("prompt") or "",
                                "prompt_cn": ev.get("prompt_cn") or "",
                                "error": ev.get("error"),
                            })
                        elif ev_type == "warning":
                            msg = ev.get("message") or ""
                            if msg:
                                accumulated["warnings"].append(msg)
                        elif ev_type == "error":
                            accumulated["had_error"] = True
                        elif ev_type == "done":
                            
                            break

                        
                        yield _jsonline(ev)

        except httpx.TimeoutException:
            yield _jsonline({
                "type": "error",
                "error_type": "UPSTREAM_TIMEOUT",
                "message": f"上游分析超时(>{int(UPSTREAM_TIMEOUT_S)}s)",
            })
            yield _jsonline({"type": "done"})
            return
        except httpx.RequestError as e:
            yield _jsonline({
                "type": "error",
                "error_type": "UPSTREAM_UNREACHABLE",
                "message": f"上游不可达: {e}",
            })
            yield _jsonline({"type": "done"})
            return

        latency_ms = int((time.monotonic() - t0) * 1000)

        
        if accumulated["had_error"] or not accumulated["analysis_cn"]:
            
            yield _jsonline({"type": "done"})
            return

        
        persisted_payload = _persist_history(
            accumulated=accumulated,
            uploader_id=uploader_id,
            uploader_name=uploader_name,
            product_name=product_name,
            image_filename=image_filename,
            rel_path=rel_path,
            size=size,
            latency_ms=latency_ms,
        )

        if persisted_payload is not None:
            persisted = True
            
            yield _jsonline({
                "type": "persisted",
                "history": persisted_payload,
            })
        else:
            
            yield _jsonline({
                "type": "warning",
                "message": "persist_failed: 见后端 log",
            })

        
        yield _jsonline({"type": "done"})

    finally:
        
        
        
        
        
        if not persisted and accumulated.get("analysis_cn"):
            try:
                latency_ms_final = int((time.monotonic() - t0) * 1000)
                payload_final = _persist_history(
                    accumulated=accumulated,
                    uploader_id=uploader_id,
                    uploader_name=uploader_name,
                    product_name=product_name,
                    image_filename=image_filename,
                    rel_path=rel_path,
                    size=size,
                    latency_ms=latency_ms_final,
                    extra_warnings=["partial_save_on_cancel: 用户提前关闭页面, 服务端兜底保存"],
                )
                if payload_final:
                    print(f"[prompt_gen] partial save on cancel/exit ok, id={payload_final.get('id')}")
                else:
                    print(f"[prompt_gen] partial save on cancel/exit FAILED (see _persist_history log)")
            except Exception as e:
                
                print(f"[prompt_gen] partial save exception (swallowed): {e}")


def row_to_payload_serializable(row: PromptGenHistory) -> dict:
    """row_to_payload 的 JSON-safe 版 — datetime 转 ISO string,供 NDJSON 序列化。"""
    p = row_to_payload(row)
    
    if isinstance(p.get("created_at"), object) and hasattr(p["created_at"], "isoformat"):
        p["created_at"] = p["created_at"].isoformat()
    return p
