"""Approval workflow runtime engine."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from approval import constants as C
from approval.assignees import resolve_assignees
from approval.conditions import evaluate_condition
from approval.models import ApprovalAuditLog, ApprovalInstance, ApprovalNodeRun, ApprovalTask


def _now():
    return datetime.now()


def _nodes(snapshot: dict) -> list[dict]:
    return (((snapshot or {}).get("flow_schema") or {}).get("nodes") or [])


def _node_map(snapshot: dict) -> dict[str, dict]:
    return {node.get("key"): node for node in _nodes(snapshot) if node.get("key")}


def _first_node(snapshot: dict) -> dict | None:
    nodes = _nodes(snapshot)
    return nodes[0] if nodes else None


def _audit(db, instance: ApprovalInstance, action: str, *, actor_uid: int | None = None,
           node_run: ApprovalNodeRun | None = None, task: ApprovalTask | None = None,
           message: str | None = None) -> None:
    db.add(ApprovalAuditLog(
        instance_id=instance.id,
        node_run_id=node_run.id if node_run else None,
        task_id=task.id if task else None,
        actor_uid=actor_uid,
        action=action,
        message=message,
    ))


def _set_current(instance: ApprovalInstance, node_run: ApprovalNodeRun | None) -> None:
    if node_run:
        instance.current_state = {"node_run_ids": [node_run.id], "node_keys": [node_run.node_key]}
    else:
        instance.current_state = {"node_run_ids": [], "node_keys": []}


def _create_run(db, instance: ApprovalInstance, node: dict, status: str, *, seq: int) -> ApprovalNodeRun:
    run = ApprovalNodeRun(
        instance=instance,
        node_key=node["key"],
        node_type=node["type"],
        node_name=node.get("name") or node["key"],
        status=status,
        strategy=node.get("strategy"),
        seq=seq,
        started_at=_now(),
    )
    if status in (C.NODE_DONE, C.NODE_SKIPPED):
        run.completed_at = _now()
    db.add(run)
    db.flush()
    return run


def _next_key_from_condition(node: dict, form_data: dict) -> str | None:
    default_next = None
    for branch in node.get("branches") or []:
        if branch.get("default"):
            default_next = branch.get("next")
            continue
        if evaluate_condition(branch.get("condition") or {}, form_data):
            return branch.get("next")
    return default_next


def _previous_handlers(instance: ApprovalInstance) -> list[int]:
    return [
        task.assignee_uid
        for task in (instance.tasks or [])
        if task.assignee_uid and task.action in ("approve", "submit")
    ]


def start_instance(db, template_version, initiator, form_data: dict, on_behalf_of_uid: int | None = None) -> ApprovalInstance:
    snapshot = template_version.snapshot or {}
    base = snapshot.get("base_config") or {}
    instance = ApprovalInstance(
        template_id=template_version.template_id,
        version_id=template_version.id,
        title=base.get("name") or "审批",
        summary="",
        status=C.INSTANCE_RUNNING,
        initiator_uid=initiator.id,
        on_behalf_of_uid=on_behalf_of_uid,
        form_data=form_data or {},
        version_snapshot=snapshot,
        current_state={},
    )
    db.add(instance)
    db.flush()
    instance.code = f"AP{datetime.now():%Y%m%d}{instance.id:05d}"

    first = _first_node(snapshot)
    if first and first.get("type") == C.NODE_SUBMIT:
        submit = _create_run(db, instance, first, C.NODE_DONE, seq=0)
        _audit(db, instance, "submit", actor_uid=initiator.id, node_run=submit)
        advance_instance(db, instance, first.get("next"))
    else:
        advance_instance(db, instance, first.get("key") if first else None)
    db.flush()
    return instance


def advance_instance(db, instance: ApprovalInstance, next_key: str | None) -> None:
    node_map = _node_map(instance.version_snapshot or {})
    visited: set[str] = set()
    seq = len(instance.node_runs or [])

    while next_key:
        if next_key in visited:
            raise ValueError(f"流程存在循环节点:{next_key}")
        visited.add(next_key)

        node = node_map.get(next_key)
        if not node:
            raise ValueError(f"流程节点不存在:{next_key}")

        node_type = node.get("type")
        if node_type == C.NODE_END:
            run = _create_run(db, instance, node, C.NODE_DONE, seq=seq)
            instance.status = C.INSTANCE_APPROVED
            instance.completed_at = _now()
            _set_current(instance, None)
            _audit(db, instance, "end", node_run=run)
            return

        if node_type == C.NODE_CONDITION:
            run = _create_run(db, instance, node, C.NODE_DONE, seq=seq)
            _audit(db, instance, "condition", node_run=run)
            seq += 1
            next_key = _next_key_from_condition(node, instance.form_data or {})
            continue

        if node_type == C.NODE_CC:
            run = _create_run(db, instance, node, C.NODE_DONE, seq=seq)
            assignees = resolve_assignees(
                node.get("assignee_rule") or {},
                db=db,
                initiator=_initiator(db, instance),
                form_data=instance.form_data or {},
                previous_handlers=_previous_handlers(instance),
            )
            for idx, uid in enumerate(assignees):
                db.add(ApprovalTask(
                    instance=instance,
                    node_run=run,
                    task_type=C.NODE_CC,
                    assignee_uid=uid,
                    status=C.TASK_CC,
                    seq=idx,
                    is_current=False,
                    action="cc",
                    acted_at=_now(),
                ))
            _audit(db, instance, "cc", node_run=run)
            seq += 1
            next_key = node.get("next")
            continue

        if node_type in (C.NODE_APPROVAL, C.NODE_HANDLER):
            run = _create_run(db, instance, node, C.NODE_RUNNING, seq=seq)
            assignees = resolve_assignees(
                node.get("assignee_rule") or {},
                db=db,
                initiator=_initiator(db, instance),
                form_data=instance.form_data or {},
                previous_handlers=_previous_handlers(instance),
            )
            if not assignees:
                run.status = C.NODE_SKIPPED
                run.completed_at = _now()
                _audit(db, instance, "skip_empty_assignee", node_run=run)
                seq += 1
                next_key = node.get("next")
                continue
            strategy = node.get("strategy") or C.STRATEGY_ANY
            run.strategy = strategy
            for idx, uid in enumerate(assignees):
                db.add(ApprovalTask(
                    instance=instance,
                    node_run=run,
                    task_type=node_type,
                    assignee_uid=uid,
                    status=C.TASK_PENDING,
                    seq=idx,
                    is_current=(strategy != C.STRATEGY_SEQUENCE or idx == 0),
                ))
            instance.status = C.INSTANCE_RUNNING
            _set_current(instance, run)
            _audit(db, instance, "node_start", node_run=run)
            db.flush()
            return

        run = _create_run(db, instance, node, C.NODE_SKIPPED, seq=seq)
        _audit(db, instance, "skip_unknown_node", node_run=run)
        seq += 1
        next_key = node.get("next")


def _initiator(db, instance: ApprovalInstance):
    from auth.models import User
    return db.get(User, instance.initiator_uid)


def _node_config(instance: ApprovalInstance, node_key: str) -> dict[str, Any]:
    return _node_map(instance.version_snapshot or {}).get(node_key) or {}


def _complete_node_if_ready(db, node_run: ApprovalNodeRun) -> bool:
    tasks = list(node_run.tasks or [])
    strategy = node_run.strategy or C.STRATEGY_ANY

    if strategy == C.STRATEGY_ANY:
        if any(task.status == C.TASK_DONE for task in tasks):
            for task in tasks:
                if task.status == C.TASK_PENDING:
                    task.status = C.TASK_WITHDRAWN
                    task.is_current = False
            node_run.status = C.NODE_DONE
            node_run.completed_at = _now()
            return True
        return False

    if strategy == C.STRATEGY_ALL:
        if tasks and all(task.status == C.TASK_DONE for task in tasks):
            node_run.status = C.NODE_DONE
            node_run.completed_at = _now()
            return True
        return False

    if strategy == C.STRATEGY_SEQUENCE:
        remaining = [task for task in sorted(tasks, key=lambda t: t.seq) if task.status == C.TASK_PENDING]
        if remaining:
            for task in tasks:
                task.is_current = False
            remaining[0].is_current = True
            return False
        node_run.status = C.NODE_DONE
        node_run.completed_at = _now()
        return True

    return False


def approve_task(db, task: ApprovalTask, *, actor_uid: int, opinion: str = "", attachments=None) -> None:
    if task.assignee_uid != actor_uid:
        raise PermissionError("当前用户不是该审批任务处理人")
    if task.status != C.TASK_PENDING or not task.is_current:
        raise ValueError("该审批任务当前不可处理")

    task.status = C.TASK_DONE
    task.action = "approve"
    task.opinion = (opinion or "").strip() or None
    task.attachments = attachments or None
    task.acted_at = _now()
    task.is_current = False

    node_run = task.node_run
    instance = task.instance
    _audit(db, instance, "approve", actor_uid=actor_uid, node_run=node_run, task=task)
    if _complete_node_if_ready(db, node_run):
        node = _node_config(instance, node_run.node_key)
        advance_instance(db, instance, node.get("next"))
    db.flush()


def reject_task(db, task: ApprovalTask, *, actor_uid: int, opinion: str = "", attachments=None,
                target_node_key: str | None = None) -> None:
    if task.assignee_uid != actor_uid:
        raise PermissionError("当前用户不是该审批任务处理人")
    if task.status != C.TASK_PENDING or not task.is_current:
        raise ValueError("该审批任务当前不可处理")
    task.status = C.TASK_DONE
    task.action = "reject"
    task.opinion = (opinion or "").strip() or None
    task.attachments = attachments or None
    task.acted_at = _now()
    task.is_current = False
    task.node_run.status = C.NODE_REJECTED
    task.node_run.completed_at = _now()
    task.instance.status = C.INSTANCE_REJECTED
    task.instance.completed_at = _now()
    _set_current(task.instance, None)
    _audit(db, task.instance, "reject", actor_uid=actor_uid, node_run=task.node_run, task=task,
           message=target_node_key or "")
    db.flush()


def transfer_task(db, task: ApprovalTask, *, actor_uid: int, target_uid: int, opinion: str = "") -> ApprovalTask:
    if task.assignee_uid != actor_uid:
        raise PermissionError("当前用户不是该审批任务处理人")
    if task.status != C.TASK_PENDING or not task.is_current:
        raise ValueError("该审批任务当前不可转交")
    task.status = C.TASK_TRANSFERRED
    task.action = "transfer"
    task.opinion = (opinion or "").strip() or None
    task.acted_at = _now()
    task.is_current = False
    new_task = ApprovalTask(
        instance_id=task.instance_id,
        node_run_id=task.node_run_id,
        task_type=task.task_type,
        assignee_uid=target_uid,
        status=C.TASK_PENDING,
        seq=task.seq,
        is_current=True,
    )
    db.add(new_task)
    _audit(db, task.instance, "transfer", actor_uid=actor_uid, node_run=task.node_run, task=task,
           message=str(target_uid))
    db.flush()
    return new_task


def add_sign_task(db, task: ApprovalTask, *, actor_uid: int, target_uids: list[int], mode: str) -> list[ApprovalTask]:
    if task.assignee_uid != actor_uid:
        raise PermissionError("当前用户不是该审批任务处理人")
    created: list[ApprovalTask] = []
    base_seq = max([t.seq for t in task.node_run.tasks] or [task.seq])
    for offset, uid in enumerate(dict.fromkeys(target_uids)):
        new_task = ApprovalTask(
            instance_id=task.instance_id,
            node_run_id=task.node_run_id,
            task_type=task.task_type,
            assignee_uid=uid,
            status=C.TASK_PENDING,
            seq=base_seq + offset + 1,
            is_current=(mode == "parallel"),
        )
        db.add(new_task)
        created.append(new_task)
    _audit(db, task.instance, "add_sign", actor_uid=actor_uid, node_run=task.node_run, task=task,
           message=f"{mode}:{','.join(str(uid) for uid in target_uids)}")
    db.flush()
    return created
