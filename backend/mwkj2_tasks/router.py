from typing import Any, Dict, Optional
from xml.etree import ElementTree as ET

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth.dependencies import require_admin
from auth.models import User
from database import get_db
from mwkj2_go_live_decision_manifest import (
    build_decision_manifest_template,
    build_decision_manifest_from_reply,
    build_decision_manifest_from_shortcuts,
    build_decision_manifest_preview,
    validate_decision_manifest,
)
from mwkj2_go_live_signoff_packet import build_signoff_packet
from mwkj2_kpi_snapshot_explain import (
    build_kpi_snapshot_explain_packet,
    build_contract_profit_snapshot_explain,
    build_live_profit_snapshot_explain,
)
from mwkj2_windows_task_action_parser import (
    build_windows_task_action_parse_packet,
    parse_windows_task_xml,
)

from .registry import (
    RISK_LABELS,
    cutover_checklist,
    cutover_readiness_report,
    dry_run_cutover_context,
    list_registry,
    registry_summary,
)
from .prelaunch import build_prelaunch_readiness_report
from .service import (
    REHEARSAL_EXTERNAL_WRITES,
    list_executions,
    record_dry_run,
    record_rehearsal_execution,
    serialize_execution,
)
from .wrapper_plan import build_legacy_task_wrapper_plan, wrapper_implementation_readiness_report

router = APIRouter(prefix="/api/mwkj2-tasks", tags=["mwkj2-task-control"])


class DryRunRequest(BaseModel):
    task_name: str = Field(..., min_length=1, max_length=80)
    feature: Optional[str] = Field(None, max_length=120)
    source: str = Field("manual", max_length=20)
    meta: Dict[str, Any] = Field(default_factory=dict)


class RehearsalRequest(BaseModel):
    task_name: str = Field(..., min_length=1, max_length=80)
    feature: Optional[str] = Field(None, max_length=120)
    source: str = Field("manual", max_length=20)
    meta: Dict[str, Any] = Field(default_factory=dict)
    status: str = Field("success", max_length=20)
    exit_code: Optional[int] = None


class WindowsTaskActionParseRequest(BaseModel):
    taskXml: str = Field(..., min_length=1)


class DecisionManifestShortcutRequest(BaseModel):
    shortcut: Optional[str] = Field(None, min_length=1, max_length=20)
    reply: Optional[str] = Field(None, min_length=1, max_length=2000)
    approvedBy: Optional[str] = Field(None, max_length=120)
    approvedAt: Optional[str] = Field(None, max_length=80)
    kpiApprovedBy: Optional[str] = Field(None, max_length=120)
    kpiApprovedAt: Optional[str] = Field(None, max_length=80)
    taskApprovedBy: Optional[str] = Field(None, max_length=120)
    taskApprovedAt: Optional[str] = Field(None, max_length=80)
    retireReason: Optional[str] = Field(None, max_length=500)
    parserReport: Optional[Dict[str, Any]] = None
    taskXml: Optional[str] = None


@router.post("/dry-run")
def create_dry_run_execution(
    payload: DryRunRequest,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    cutover = dry_run_cutover_context(payload.task_name, payload.feature)
    row = record_dry_run(
        db,
        task_name=payload.task_name,
        user=current_user,
        feature=payload.feature,
        source=payload.source,
        meta={
            **payload.meta,
            "registryKnown": cutover["known"],
            "requiresUserDecision": cutover["requires_user_decision"],
            "risks": cutover["risks"],
        },
    )
    return {
        "ok": True,
        "dryRun": True,
        "execution": serialize_execution(row),
        "cutover": cutover,
        "detail": "Recorded only. No script, Feishu notification, Amazon Ads write, or NAS write was executed.",
    }


@router.post("/rehearsal")
def create_rehearsal_execution(
    payload: RehearsalRequest,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    cutover = dry_run_cutover_context(payload.task_name, payload.feature)
    try:
        row = record_rehearsal_execution(
            db,
            task_name=payload.task_name,
            user=current_user,
            feature=payload.feature,
            source=payload.source,
            meta={
                **payload.meta,
                "registryKnown": cutover["known"],
                "requiresUserDecision": cutover["requires_user_decision"],
                "risks": cutover["risks"],
            },
            status=payload.status,
            exit_code=payload.exit_code,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "ok": row.status == "success",
        "dryRun": False,
        "rehearsalOnly": True,
        "legacyRunnerStarted": False,
        "externalWrites": dict(REHEARSAL_EXTERNAL_WRITES),
        "execution": serialize_execution(row),
        "cutover": cutover,
        "detail": "Wrapper rehearsal audit only. No script, Feishu notification, Amazon Ads write, business DB write, or NAS write was executed.",
    }


@router.get("/executions")
def executions(
    task_name: Optional[str] = Query(None, min_length=1, max_length=80),
    days: Optional[int] = Query(None, ge=1, le=365),
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    rows = list_executions(db, task_name=task_name, days=days, limit=limit)
    return {
        "items": [serialize_execution(row) for row in rows],
        "limit": limit,
        "days": days,
        "task_name": task_name,
    }


@router.get("/registry")
def task_registry(
    source: Optional[str] = Query(None, min_length=1, max_length=40),
    risk: Optional[str] = Query(None, min_length=1, max_length=40),
    stage: Optional[str] = Query(None, min_length=1, max_length=40),
    q: Optional[str] = Query(None, min_length=1, max_length=120),
    current_user: User = Depends(require_admin),
):
    items = list_registry(source=source, risk=risk, stage=stage, q=q)
    all_items = list_registry()
    return {
        "items": items,
        "summary": registry_summary(items),
        "filters": {
            "applied": {"source": source, "risk": risk, "stage": stage, "q": q},
            "sources": sorted({item["source"] for item in all_items}),
            "stages": sorted({item["portal_stage"] for item in all_items}),
            "risks": RISK_LABELS,
        },
    }


@router.get("/readiness")
def task_cutover_readiness(current_user: User = Depends(require_admin)):
    report = cutover_readiness_report()
    report["wrapper_implementation"] = wrapper_implementation_readiness_report()
    return report


@router.get("/prelaunch-readiness")
def task_prelaunch_readiness(current_user: User = Depends(require_admin)):
    return build_prelaunch_readiness_report()


@router.get("/go-live-signoff-packet")
def task_go_live_signoff_packet(current_user: User = Depends(require_admin)):
    return build_signoff_packet(build_prelaunch_readiness_report())


@router.get("/kpi-snapshot/explain")
def task_kpi_snapshot_explain(
    live: bool = Query(False),
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    report = (
        build_live_profit_snapshot_explain(current_user, db)
        if live
        else build_contract_profit_snapshot_explain()
    )
    return build_kpi_snapshot_explain_packet(report, live=live)


@router.get("/go-live-decision-manifest/template")
def task_go_live_decision_manifest_template(current_user: User = Depends(require_admin)):
    return build_decision_manifest_template()


@router.post("/go-live-decision-manifest/validate")
def task_go_live_decision_manifest_validate(
    payload: Dict[str, Any],
    current_user: User = Depends(require_admin),
):
    return validate_decision_manifest(payload)


@router.post("/go-live-decision-manifest/preview")
def task_go_live_decision_manifest_preview(
    payload: Dict[str, Any],
    current_user: User = Depends(require_admin),
):
    return build_decision_manifest_preview(payload, build_prelaunch_readiness_report())


@router.post("/go-live-decision-manifest/from-shortcuts")
def task_go_live_decision_manifest_from_shortcuts(
    payload: DecisionManifestShortcutRequest,
    current_user: User = Depends(require_admin),
):
    if payload.reply is not None:
        try:
            return build_decision_manifest_from_reply(
                payload.reply,
                build_prelaunch_readiness_report(),
            )
        except ET.ParseError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid Windows Task XML: {exc}") from exc
    if payload.shortcut is None:
        raise HTTPException(status_code=400, detail="shortcut or reply is required")
    inputs: Dict[str, Any] = {
        "approvedBy": payload.approvedBy or "",
        "approvedAt": payload.approvedAt or "",
        "kpiApprovedBy": payload.kpiApprovedBy or "",
        "kpiApprovedAt": payload.kpiApprovedAt or "",
        "taskApprovedBy": payload.taskApprovedBy or "",
        "taskApprovedAt": payload.taskApprovedAt or "",
        "retireReason": payload.retireReason or "",
    }
    if payload.parserReport is not None:
        inputs["parserReport"] = payload.parserReport
    elif payload.taskXml is not None:
        inputs["taskXml"] = payload.taskXml
    try:
        return build_decision_manifest_from_shortcuts(
            payload.shortcut,
            inputs,
            build_prelaunch_readiness_report(),
        )
    except ET.ParseError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid Windows Task XML: {exc}") from exc


@router.post("/windows-task-action/parse")
def parse_windows_task_action(
    payload: WindowsTaskActionParseRequest,
    current_user: User = Depends(require_admin),
):
    try:
        parser_report = parse_windows_task_xml(payload.taskXml)
    except ET.ParseError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid Windows Task XML: {exc}") from exc

    return build_windows_task_action_parse_packet(parser_report)


@router.get("/cutover-checklist")
def get_cutover_checklist(
    task_name: str = Query(..., min_length=1, max_length=160),
    current_user: User = Depends(require_admin),
):
    return cutover_checklist(task_name)


@router.get("/wrapper-plan")
def get_wrapper_plan(
    task_name: str = Query(..., min_length=1, max_length=160),
    feature: Optional[str] = Query(None, min_length=1, max_length=120),
    current_user: User = Depends(require_admin),
):
    return build_legacy_task_wrapper_plan(task_name, feature=feature)
