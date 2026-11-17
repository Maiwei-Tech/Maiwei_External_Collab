"""Opt-in bridge from the existing DrawDev job worker to Draw vNext.

The portal keeps its current durable job, progress-event, history, and UI
contracts.  This module only speaks the isolated vNext HTTP contract and
normalizes its snapshots for the existing worker.  The feature is disabled by
default; callers must explicitly enable it in ``prompt_gen`` configuration.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from config import config as _cfg
from prompt_gen.job_progress import bounded_drawdev_progress_preview

PLANNING_TERMINAL_STATUSES = frozenset({"READY_TO_GENERATE", "WAITING_USER", "FAILED", "CANCELLED"})
GENERATION_TERMINAL_STATUSES = frozenset(
    {
        "READY_FOR_REVIEW",
        "PARTIAL_READY",
        "WAITING_USER",
        "FAILED",
        "CANCELLED",
        "DELIVERED",
    }
)


class VNextBridgeError(RuntimeError):
    """A safe, user-presentable vNext workflow failure.

    ``transient`` marks failures worth retrying (timeouts, connection errors,
    upstream 5xx while vNext restarts) as opposed to a definite answer.
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 502,
        transient: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.transient = transient


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def vnext_bridge_enabled() -> bool:
    return _as_bool((_cfg.get("prompt_gen") or {}).get("vnext_enabled", False))


def vnext_base_url() -> str:
    raw = str((_cfg.get("prompt_gen") or {}).get("vnext_upstream_url") or "").strip()
    parsed = urlsplit(raw)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise RuntimeError("prompt_gen.vnext_upstream_url 必须是无凭证、无路径的 http(s) 服务地址")
    return raw.rstrip("/")


def _path_part(value: str) -> str:
    return quote(value, safe="")


def _safe_count(value: object) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _bounded_progress(value: object) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    stage = str(value.get("stage") or "")[:80]
    message = str(value.get("message") or "")[:240]
    if not stage or not message:
        return None
    total = min(_safe_count(value.get("total")), 10_000)
    current = min(_safe_count(value.get("current")), total or 10_000)
    normalized: dict[str, Any] = {
        "stage": stage,
        "current": current,
        "total": total,
        "message": message,
        "updated_at": str(value.get("updated_at") or "")[:80],
    }
    preview = bounded_drawdev_progress_preview(value.get("preview"))
    if preview is not None:
        normalized["preview"] = preview
    return normalized


def vnext_progress(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    """Project one vNext snapshot into a compact, truthful UI progress state."""

    project = snapshot.get("project")
    tasks = snapshot.get("tasks")
    assets = snapshot.get("assets")
    if not isinstance(project, dict) or not isinstance(tasks, list):
        return None
    task_rows = [item for item in tasks if isinstance(item, dict)]
    asset_rows = [item for item in assets if isinstance(item, dict)] if isinstance(assets, list) else []
    project_status = str(project.get("status") or "")

    planning = [item for item in task_rows if item.get("task_type") == "plan_project"]
    if project_status == "PLANNING" or any(
        str(item.get("status") or "") in {"QUEUED", "RUNNING"} for item in planning
    ):
        active = next(
            (
                item
                for item in reversed(planning)
                if str(item.get("status") or "") in {"RUNNING", "QUEUED"}
            ),
            planning[-1] if planning else None,
        )
        result = active.get("result") if isinstance(active, dict) else None
        progress = result.get("progress") if isinstance(result, dict) else None
        normalized = _bounded_progress(progress)
        if normalized is not None:
            attempt = _safe_count((active or {}).get("attempt"))
            if attempt > 1:
                normalized["message"] = f"第 {attempt} 次尝试 · {normalized['message']}"
            return normalized
        source_total = max(1, len(snapshot.get("sources") or []))
        return {
            "stage": "planning.waiting",
            "current": 0,
            "total": source_total,
            "message": "正在等待素材分析开始",
            "updated_at": str((active or {}).get("updated_at") or ""),
        }

    generation_types = {"generate_asset", "repair_asset"}
    generation = [item for item in task_rows if item.get("task_type") in generation_types]
    if not generation and project_status not in {"RUNNING", "PARTIAL_READY", "READY_FOR_REVIEW"}:
        return None
    total = max(
        _safe_count(project.get("target_image_count")),
        len(asset_rows),
        len({str(item.get("asset_id") or "") for item in generation if item.get("asset_id")}),
    )
    generated = sum(1 for item in asset_rows if item.get("current_version_id"))
    active_generation = [
        item for item in generation if str(item.get("status") or "") in {"QUEUED", "RUNNING"}
    ]
    if active_generation:
        repairs = [item for item in active_generation if item.get("task_type") == "repair_asset"]
        if repairs:
            return {
                "stage": "generation.repairing", "current": 0, "total": 0,
                "message": f"正在修正 {len(repairs)} 张图片，完成后更新预览",
                "updated_at": max((str(item.get("updated_at") or "") for item in repairs), default=""),
            }
        running = sum(1 for item in active_generation if item.get("status") == "RUNNING")
        suffix = f"，{running} 张处理中" if running else ""
        return {
            "stage": "generation.generating",
            "current": generated,
            "total": total,
            "message": f"正在生成图片 {generated}/{total}{suffix}",
            "updated_at": max(
                (str(item.get("updated_at") or "") for item in active_generation),
                default="",
            ),
        }

    reviews = [item for item in task_rows if item.get("task_type") == "inspect_asset"]
    active_reviews = [
        item for item in reviews if str(item.get("status") or "") in {"QUEUED", "RUNNING"}
    ]
    reviewed_assets = {
        str(item.get("asset_id") or "")
        for item in reviews
        if item.get("asset_id") and str(item.get("status") or "") in {"SUCCEEDED", "FAILED"}
    }
    if active_reviews:
        return {
            "stage": "generation.reviewing",
            "current": len(reviewed_assets),
            "total": total,
            "message": f"正在质检图片 {len(reviewed_assets)}/{total}",
            "updated_at": max(
                (str(item.get("updated_at") or "") for item in active_reviews),
                default="",
            ),
        }

    suite_reviews = [item for item in task_rows if item.get("task_type") == "inspect_suite"]
    if any(str(item.get("status") or "") in {"QUEUED", "RUNNING"} for item in suite_reviews):
        return {
            "stage": "generation.reviewing_suite",
            "current": generated,
            "total": total,
            "message": "正在复核整套图片的一致性",
            "updated_at": max(
                (str(item.get("updated_at") or "") for item in suite_reviews),
                default="",
            ),
        }
    return {
        "stage": "generation.completed",
        "current": generated,
        "total": total,
        "message": f"图片生成与质检完成 {generated}/{total}",
        "updated_at": str(project.get("updated_at") or ""),
    }


def vnext_failure_message(
    snapshot: dict[str, Any],
    *,
    phase: str,
) -> str | None:
    """Turn stable vNext error codes into actionable workstation copy."""

    task_types = (
        {"plan_project"}
        if phase == "planning"
        else {"generate_asset", "repair_asset", "inspect_asset", "inspect_suite"}
    )
    failed = next(
        (
            task
            for task in reversed(snapshot.get("tasks") or [])
            if isinstance(task, dict)
            and str(task.get("task_type") or "") in task_types
            and str(task.get("status") or "") == "FAILED"
        ),
        None,
    )
    if failed is None:
        return None
    code = str(failed.get("error_code") or "")
    attempt = max(1, _safe_count(failed.get("attempt")))
    if code == "MODEL_UNAVAILABLE":
        if phase == "generation":
            return "图片生成服务未完成本次任务，请稍后重新发起。"
        return f"AI 方案服务连续 {attempt} 次未完成返回，已停止任务。请稍后重新发起。"
    if code == "PLAN_INVALID":
        return "AI 返回的套图方案未通过规则校验，已停止出图。请重新发起。"
    if code in {"INPUT_INVALID", "REFERENCE_MISSING"}:
        return "商品资料或参考图不满足规划要求，请检查资料后重新发起。"
    if phase == "generation" and code == "GENERATION_FAILED":
        return "图片生成服务未完成本次任务，请稍后重新发起。"
    
    
    
    if code == "REVIEW_FAILED":
        return "图片质检服务未完成本次任务，图片已生成但未通过复核，请稍后重新发起。"
    if code == "SUITE_REVIEW_FAILED":
        return "整套一致性复核未完成，单张图片已生成，请稍后重新发起。"
    return None


@dataclass(frozen=True)
class VNextSourceContract:
    asset_type: str
    responsibilities: tuple[str, ...]


def source_contract(index: int, image: dict[str, Any]) -> VNextSourceContract:
    """Map the current workstation's slot/hint fields to vNext source duties.

    The first image remains the authoritative product identity source.  Extra
    images default to another product angle unless the operator's existing
    hint clearly marks a dimension, usage, or style-only reference.
    """

    if index == 0:
        return VNextSourceContract("product", ("product_identity",))

    clue = " ".join([str(image.get("slot") or ""), str(image.get("hint") or "")]).lower()
    if any(
        token in clue for token in ("dimension", "measurement", "measure", "尺寸", "测量", "标尺")
    ):
        return VNextSourceContract("dimension", ("measurement_only",))
    if any(token in clue for token in ("usage", "lifestyle", "in-use", "使用", "场景", "佩戴")):
        return VNextSourceContract("usage", ("usage_only",))
    if any(
        token in clue
        for token in ("style", "competitor", "palette", "风格", "竞品", "配色", "构图参考")
    ):
        return VNextSourceContract("style", ("style_only",))
    return VNextSourceContract("product", ("product_identity",))


def _clean_line(value: object, *, limit: int = 4000) -> str:
    return " ".join(str(value or "").split())[:limit]


def _asset_current_version(asset: dict[str, Any]) -> dict[str, Any] | None:
    current_id = asset.get("current_version_id")
    if not current_id:
        return None
    return next(
        (
            version
            for version in (asset.get("versions") or [])
            if isinstance(version, dict) and version.get("version_id") == current_id
        ),
        None,
    )


def workstation_prompts(snapshot: dict[str, Any]) -> list[dict[str, str]]:
    """Project a vNext plan/current version into the existing prompt cards."""

    assets = sorted(
        (asset for asset in (snapshot.get("assets") or []) if isinstance(asset, dict)),
        key=lambda asset: int(asset.get("display_order") or 0),
    )
    prompts: list[dict[str, str]] = []
    for asset in assets:
        version = _asset_current_version(asset)
        prompt = _clean_line((version or {}).get("prompt"))
        if not prompt:
            question = _clean_line(asset.get("buyer_question"), limit=1000)
            composition = _clean_line(asset.get("composition"), limit=2500)
            prompt = "\n".join(part for part in (question, composition) if part)
        prompts.append(
            {
                "role": _clean_line(asset.get("asset_id"), limit=64),
                "prompt_en": prompt or _clean_line(asset.get("title"), limit=4000),
            }
        )
    return [item for item in prompts if item["role"] and item["prompt_en"]]


def workstation_metadata(snapshot: dict[str, Any]) -> dict[str, str]:
    plan = snapshot.get("plan") if isinstance(snapshot.get("plan"), dict) else {}
    visual = plan.get("visual_system") if isinstance(plan.get("visual_system"), dict) else {}
    project = snapshot.get("project") if isinstance(snapshot.get("project"), dict) else {}

    def pick(*keys: str) -> str:
        for key in keys:
            value = _clean_line(visual.get(key), limit=500)
            if value:
                return value
        return ""

    return {
        "palette_hint": pick("palette_hint", "palette", "color_palette"),
        "lighting_hint": pick("lighting_hint", "lighting"),
        "material_hint": pick("material_hint", "material"),
        "style_anchor": pick("style_anchor", "direction", "style"),
        "product_name_en": _clean_line(project.get("product_name"), limit=500),
    }


def latest_user_question(snapshot: dict[str, Any]) -> str:
    for task in reversed(snapshot.get("tasks") or []):
        if not isinstance(task, dict):
            continue
        result = task.get("result")
        decision = result.get("decision") if isinstance(result, dict) else None
        question = decision.get("user_question") if isinstance(decision, dict) else None
        if question:
            return _clean_line(question, limit=1000)
    return ""


ACTIVE_TASK_STATUSES = frozenset({"QUEUED", "RUNNING"})


def has_active_tasks(snapshot: dict[str, Any]) -> bool:
    """True while the run still has queued or running tasks.

    vNext raises PARTIAL_READY as soon as one asset fails, not when the run
    ends, so a terminal status alone does not mean the work is over.
    """

    rows = snapshot.get("tasks")
    if not isinstance(rows, list):
        return False
    return any(
        isinstance(item, dict)
        and str(item.get("status") or "").strip().upper() in ACTIVE_TASK_STATUSES
        for item in rows
    )


ACCEPTED_ASSET_STATUSES = frozenset({"PASSED", "APPROVED"})


def unresolved_assets(snapshot: dict[str, Any]) -> list[str]:
    """Asset ids vNext has not accepted, such as NEEDS_INPUT after review.

    Saving an image file says nothing about whether vNext accepted that card.
    The portal must not describe a run as fully successful while blocking
    defects remain, so the caller reports these as a partial outcome.
    """

    rows = snapshot.get("assets")
    if not isinstance(rows, list):
        return []
    pending: list[str] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or "").strip().upper()
        if status and status not in ACCEPTED_ASSET_STATUSES:
            pending.append(str(item.get("asset_id") or ""))
    return [item for item in pending if item]


def current_versions(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """Return ordered image descriptors for every adopted current version."""

    result: list[dict[str, Any]] = []
    assets = sorted(
        (asset for asset in (snapshot.get("assets") or []) if isinstance(asset, dict)),
        key=lambda asset: int(asset.get("display_order") or 0),
    )
    for asset in assets:
        version = _asset_current_version(asset)
        if not version:
            continue
        result.append(
            {
                "asset_id": str(asset.get("asset_id") or ""),
                "asset_status": str(asset.get("status") or ""),
                "version_id": str(version.get("version_id") or ""),
                "version_number": int(version.get("version_number") or 0),
            }
        )
    return [item for item in result if item["asset_id"] and item["version_id"]]


class VNextClient:
    def __init__(
        self,
        *,
        base_url: str | None = None,
        timeout_seconds: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url or vnext_base_url()).rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout_seconds),
            transport=transport,
            headers={"Accept": "application/json"},
        )

    async def __aenter__(self) -> VNextClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    async def _json(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            response = await self._client.request(method, path, json=body)
        except httpx.TimeoutException as exc:
            raise VNextBridgeError(
                "vNext 响应超时，请稍后重新发起。", transient=True
            ) from exc
        except httpx.RequestError as exc:
            raise VNextBridgeError(
                "vNext 测试服务不可达，请确认 8200 服务状态。", transient=True
            ) from exc
        if response.status_code >= 400:
            try:
                payload = response.json()
            except Exception:
                payload = {}
            message = _clean_line(payload.get("message"), limit=300)
            if response.status_code >= 500:
                message = ""
            raise VNextBridgeError(
                message or f"vNext 请求失败（HTTP {response.status_code}）",
                status_code=409 if response.status_code == 409 else 502,
                transient=response.status_code >= 500,
            )
        try:
            payload = response.json()
        except Exception as exc:
            raise VNextBridgeError("vNext 返回了无法解析的响应。") from exc
        if not isinstance(payload, dict):
            raise VNextBridgeError("vNext 返回格式不正确。")
        return payload

    async def create_project(
        self,
        *,
        job_id: int,
        product_name: str,
        dimensions: str,
        competitor_url: str | None,
    ) -> str:
        payload = await self._json(
            "POST",
            "/api/vnext/projects",
            body={
                "product_name": product_name,
                "marketplace": "US",
                "language": "en-US",
                "target_delivery": "listing",
                "target_image_count": 9,
                "dimensions": dimensions or None,
                "competitor_url": competitor_url or None,
                "idempotency_key": f"portal-job-{job_id}-project",
            },
        )
        project_id = str(payload.get("project_id") or "")
        if not project_id:
            raise VNextBridgeError("vNext 未返回项目编号。")
        return project_id

    async def upload_sources(
        self,
        project_id: str,
        *,
        job_id: int,
        images: Iterable[dict[str, Any]],
    ) -> None:
        for index, image in enumerate(images):
            contract = source_contract(index, image)
            await self._json(
                "POST",
                f"/api/vnext/projects/{_path_part(project_id)}/sources",
                body={
                    "filename": str(image.get("filename") or f"source-{index + 1}.png"),
                    "base64": str(image.get("base64") or ""),
                    "asset_type": contract.asset_type,
                    "responsibilities": list(contract.responsibilities),
                    "sku_scope": None,
                    "idempotency_key": f"portal-job-{job_id}-source-{index + 1}",
                },
            )

    async def start_planning(self, project_id: str, *, job_id: int) -> None:
        await self._json(
            "POST",
            f"/api/vnext/projects/{_path_part(project_id)}/runs/plan",
            body={"idempotency_key": f"portal-job-{job_id}-plan"},
        )

    async def start_generation(
        self,
        project_id: str,
        *,
        job_id: int,
        plan_version: int,
    ) -> None:
        await self._json(
            "POST",
            f"/api/vnext/projects/{_path_part(project_id)}/runs/generate",
            body={
                "plan_version": plan_version,
                "selected_asset_ids": [],
                "idempotency_key": f"portal-job-{job_id}-generate",
                "reason": "initial_generation",
            },
        )

    async def snapshot(self, project_id: str) -> dict[str, Any]:
        return await self._json("GET", f"/api/vnext/projects/{_path_part(project_id)}")

    async def submit_feedback(
        self, project_id: str, *, asset_id: str, message: str, request_key: str
    ) -> dict[str, Any]:
        return await self._json(
            "POST",
            f"/api/vnext/projects/{_path_part(project_id)}/messages",
            body={
                "message": message,
                "selected_asset_ids": [asset_id],
                "idempotency_key": request_key,
            },
        )

    async def decide_review(
        self,
        project_id: str,
        *,
        asset_id: str,
        version_id: str,
        decision: str,
        reason: str,
        request_key: str,
    ) -> dict[str, Any]:
        return await self._json(
            "POST",
            f"/api/vnext/projects/{_path_part(project_id)}/assets/"
            f"{_path_part(asset_id)}/versions/{_path_part(version_id)}/review-decision",
            body={
                "decision": decision,
                "reason": reason,
                "idempotency_key": request_key,
            },
        )

    async def package_delivery(self, project_id: str) -> dict[str, Any]:
        return await self._json(
            "POST", f"/api/vnext/projects/{_path_part(project_id)}/delivery"
        )

    async def delivery_zip(self, project_id: str) -> bytes:
        path = f"/api/vnext/projects/{_path_part(project_id)}/delivery/zip"
        try:
            response = await self._client.get(path, headers={"Accept": "application/zip"})
        except httpx.RequestError as exc:
            raise VNextBridgeError("正式交付包读取失败，请重试。") from exc
        if response.status_code != 200 or not response.content.startswith(b"PK\x03\x04"):
            raise VNextBridgeError("正式交付包不可读取，请重试。")
        return response.content

    async def wait_for_status(
        self,
        project_id: str,
        terminal_statuses: frozenset[str],
        *,
        timeout_seconds: float,
        poll_seconds: float = 1.0,
        on_snapshot: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        max_unreachable_seconds: float = 180.0,
        unreachable_retry_seconds: float = 5.0,
    ) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_seconds
        unreachable_since: float | None = None
        while True:
            try:
                snapshot = await self.snapshot(project_id)
            except VNextBridgeError as exc:
                
                
                if not exc.transient:
                    raise
                now = loop.time()
                if unreachable_since is None:
                    unreachable_since = now
                if now - unreachable_since >= max_unreachable_seconds or now >= deadline:
                    raise VNextBridgeError(
                        "vNext 持续无法访问，已停止等待。请稍后重新发起。"
                    ) from exc
                await asyncio.sleep(unreachable_retry_seconds)
                continue
            unreachable_since = None
            if on_snapshot is not None:
                await on_snapshot(snapshot)
            project = snapshot.get("project")
            status = str(project.get("status") or "") if isinstance(project, dict) else ""
            if status in terminal_statuses and not has_active_tasks(snapshot):
                return snapshot
            if loop.time() >= deadline:
                raise VNextBridgeError("vNext 执行超时，请稍后重新发起。")
            await asyncio.sleep(poll_seconds)

    async def version_image(
        self,
        project_id: str,
        asset_id: str,
        version_id: str,
    ) -> bytes:
        path = (
            f"/api/vnext/projects/{_path_part(project_id)}/assets/"
            f"{_path_part(asset_id)}/versions/{_path_part(version_id)}/image"
        )
        try:
            response = await self._client.get(path, headers={"Accept": "image/png"})
        except httpx.TimeoutException as exc:
            raise VNextBridgeError("vNext 图片读取超时。") from exc
        except httpx.RequestError as exc:
            raise VNextBridgeError("vNext 图片读取失败。") from exc
        content_type = response.headers.get("content-type", "").lower()
        if response.status_code != 200 or not response.content or "image/" not in content_type:
            raise VNextBridgeError("vNext 图片产物不可读取。")
        return response.content
