"""See the collaboration README for environment and data scope."""
import random
from datetime import datetime
from typing import Any, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session, selectinload
from sqlalchemy import func as sa_func

from database import get_db
from auth.models import User
from auth.dependencies import get_current_active_user, require_admin
from utils.xlsx import make_template_xlsx, read_xlsx_to_dicts
from todo.constants import LIST_COLORS_8
from todo.access import require_manual_todo
from todo.models import Todo, TodoList, Subtask
from todo.notifications import build_todo_notifications
from todo.schemas import (
    TodoCreate, TodoUpdate, TodoOut, TodoNotification, Status,
    TodoListCreate, TodoListUpdate, TodoListOut,
    SubtaskCreate, SubtaskUpdate, SubtaskOut,
)

router = APIRouter(prefix="/api/todos", tags=["待办"])




def _own_todo(todo_id: int, user: User, db: Session) -> Todo:
    todo = db.query(Todo).filter(Todo.id == todo_id, Todo.user_id == user.id).first()
    if not todo:
        raise HTTPException(404, "Todo 不存在")
    require_manual_todo(todo)
    return todo


def _own_list(list_id: int, user: User, db: Session) -> TodoList:
    lst = db.query(TodoList).filter(TodoList.id == list_id, TodoList.user_id == user.id).first()
    if not lst:
        raise HTTPException(404, "清单不存在")
    return lst


def _own_subtask(subtask_id: int, user: User, db: Session) -> Subtask:
    """通过 parent todo 鉴权 — 子任务自己没 user_id 字段。"""
    sub = (
        db.query(Subtask)
        .join(Todo, Subtask.todo_id == Todo.id)
        .filter(Subtask.id == subtask_id, Todo.user_id == user.id)
        .first()
    )
    if not sub:
        raise HTTPException(404, "子任务不存在")
    require_manual_todo(sub.todo)
    return sub




@router.get("", response_model=List[TodoOut])
def list_todos(
    status: Optional[Status] = Query(None, description="按状态过滤"),
    list_id: Optional[int] = Query(None, description="按清单过滤; -1 = 未分类(list_id IS NULL)"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    q = (
        db.query(Todo)
        .options(selectinload(Todo.subtasks), selectinload(Todo.attachments), selectinload(Todo.dispatch))
        .filter(Todo.user_id == user.id)
    )
    if status:
        q = q.filter(Todo.status == status)
    if list_id is not None:
        if list_id == -1:
            q = q.filter(Todo.list_id.is_(None))
        else:
            q = q.filter(Todo.list_id == list_id)
    
    q = q.order_by(
        Todo.status.asc(),
        Todo.due_at.is_(None).asc(),
        Todo.due_at.asc(),
        Todo.id.desc(),
    )
    return q.all()


@router.get("/pending-count", response_model=dict[str, int])
def pending_count(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    count = db.query(sa_func.count(Todo.id)).filter(
        Todo.user_id == user.id, Todo.status == 'pending').scalar()
    return {"count": count or 0}


@router.post("", response_model=TodoOut)
def create_todo(
    payload: TodoCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    
    if payload.list_id is not None:
        _own_list(payload.list_id, user, db)
    todo = Todo(user_id=user.id, **payload.model_dump(exclude={'attachment_ids'}))
    db.add(todo)
    db.flush()
    from todo.attachments import bind
    try:
        bind(db, todo, payload.attachment_ids, f'user:{user.id}')
    except HTTPException:
        db.rollback()
        raise
    db.commit()
    db.refresh(todo)
    return todo


@router.put("/{todo_id}", response_model=TodoOut)
def update_todo(
    todo_id: int,
    payload: TodoUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    todo = _own_todo(todo_id, user, db)
    data = payload.model_dump(exclude_unset=True)
    
    if 'list_id' in data and data['list_id'] is not None:
        _own_list(data['list_id'], user, db)
    for k, v in data.items():
        setattr(todo, k, v)
    
    if 'status' in data:
        todo.completed_at = datetime.utcnow() if data['status'] == 'done' else None
    db.commit()
    db.refresh(todo)
    return todo


@router.delete("/{todo_id}")
def delete_todo(
    todo_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    todo = _own_todo(todo_id, user, db)
    db.delete(todo)
    db.commit()
    return {"success": True}


@router.post("/{todo_id}/complete", response_model=TodoOut)
def complete_todo(
    todo_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    todo = _own_todo(todo_id, user, db)
    todo.status = 'done'
    todo.completed_at = datetime.utcnow()
    db.commit()
    db.refresh(todo)
    return todo


@router.post("/{todo_id}/uncomplete", response_model=TodoOut)
def uncomplete_todo(
    todo_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    todo = _own_todo(todo_id, user, db)
    todo.status = 'pending'
    todo.completed_at = None
    db.commit()
    db.refresh(todo)
    return todo





_TODO_BULK_HEADERS = ["分类名称", "标题", "描述", "到期时间"]


def _parse_due_at_string(v: Any) -> Optional[datetime]:
    """See the collaboration README for environment and data scope."""
    if not isinstance(v, str):
        return None
    s = v.strip().replace("/", "-")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


@router.get("/import-template")
def todo_import_template(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """下载 todo 批量导入 .xlsx 模板。

    - 分类名称列下拉 = 当前用户已有 TodoList.name(动态拉);允许自定义(自动建新分类)
    - 到期时间列设为 Excel 日期单元格(`yyyy-mm-dd hh:mm`),用户可用 Excel 日期选择器
    """
    list_names = [
        n for (n,) in (
            db.query(TodoList.name)
            .filter(TodoList.user_id == user.id)
            .order_by(TodoList.sort_order, TodoList.id)
            .all()
        )
    ]

    xlsx_bytes = make_template_xlsx(
        headers=_TODO_BULK_HEADERS,
        sample_rows=[],
        dropdowns={"分类名称": list_names} if list_names else None,
        date_columns=["到期时间"],
        instruction=(
            "红色列名为必填项。分类名称可从下拉选(你现有的分类)或自定义新名(自动建分类)。"
            "到期时间直接输入日期文本,如「2026-08-22 09:00」或「2026-08-22」"
            "(留空表示无截止;点击单元格会看到格式提示)。"
        ),
        required_headers=["标题"],
    )
    filename = "todo 批量模板.xlsx"
    disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": disposition},
    )


@router.post("/bulk-import")
async def todo_bulk_import(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """批量导入 todo(只能给自己)。**全部回滚**:任一行校验失败整批不入库。

    分类名称行为:
    - 留空 → list_id=NULL(未分类)
    - 已有 → 复用
    - 不存在 → 自动建 + 随机 8 色 swatch(LIST_COLORS_8)

    校验失败返回 HTTP 400 + `{ok:false, errors:[{row, field, value, error}], inserted:0}`。
    成功返回 `{ok:true, inserted:N}`(N = todo 条数,不含自动建的 list)。
    """
    content = await file.read()
    if not content:
        return JSONResponse(
            {"ok": False, "errors": [{"row": 0, "error": "文件为空"}], "inserted": 0},
            status_code=400,
        )

    rows, header_errors = read_xlsx_to_dicts(content, _TODO_BULK_HEADERS)
    if header_errors:
        return JSONResponse(
            {"ok": False, "errors": [{"row": 1, "error": e} for e in header_errors], "inserted": 0},
            status_code=400,
        )
    if not rows:
        return JSONResponse(
            {"ok": False, "errors": [{"row": 0, "error": "模板没有数据行(只有表头)"}], "inserted": 0},
            status_code=400,
        )

    
    existing_lists: dict[str, int] = {
        lst.name: lst.id
        for lst in db.query(TodoList).filter(TodoList.user_id == user.id).all()
    }

    errors: list[dict[str, Any]] = []
    parsed: list[dict[str, Any]] = []  
    pending_new_list_names: dict[str, None] = {}  

    for idx, row in enumerate(rows, start=2):
        list_name = row.get("分类名称")
        title = row.get("标题")
        description = row.get("描述")
        due_at = row.get("到期时间")

        
        if not title:
            errors.append({"row": idx, "field": "标题", "value": None, "error": "标题必填"})
            continue
        if not isinstance(title, str):
            errors.append({"row": idx, "field": "标题", "value": str(title), "error": "标题必须是文本"})
            continue

        
        if due_at is not None and not isinstance(due_at, datetime):
            parsed = _parse_due_at_string(due_at)
            if parsed is None:
                errors.append({
                    "row": idx, "field": "到期时间", "value": str(due_at),
                    "error": "到期时间格式无法识别,请用「2026-08-22 09:00」或「2026-08-22」",
                })
                continue
            due_at = parsed

        
        list_key: Optional[str] = None
        if list_name and isinstance(list_name, str):
            list_key = list_name.strip() or None
        if list_key and list_key not in existing_lists:
            pending_new_list_names[list_key] = None

        parsed.append({
            "list_key": list_key,
            "title": title.strip(),
            "description": (description.strip() if isinstance(description, str) and description else None),
            "due_at": due_at,
        })

    if errors:
        return JSONResponse(
            {"ok": False, "errors": errors, "inserted": 0},
            status_code=400,
        )

    
    name_to_list_id: dict[str, int] = dict(existing_lists)
    if pending_new_list_names:
        new_lists = [
            TodoList(
                user_id=user.id,
                name=nm,
                color=random.choice(LIST_COLORS_8),
                sort_order=0,
            )
            for nm in pending_new_list_names
        ]
        db.add_all(new_lists)
        db.flush()  
        for lst in new_lists:
            name_to_list_id[lst.name] = lst.id

    new_todos = [
        Todo(
            user_id=user.id,
            list_id=name_to_list_id.get(p["list_key"]) if p["list_key"] else None,
            title=p["title"],
            description=p["description"],
            due_at=p["due_at"],
            priority="normal",
            status="pending",
        )
        for p in parsed
    ]
    db.add_all(new_todos)
    db.commit()

    return {"ok": True, "inserted": len(new_todos)}




@router.get("/notifications", response_model=List[TodoNotification])
def get_notifications(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """逾期 + 1 小时内到期的 pending todo,给铃当用。按 due_at 升序。"""
    return build_todo_notifications(db, user)




@router.get("/lists", response_model=List[TodoListOut])
def list_todo_lists(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """返回当前用户所有清单,附带 active(pending)任务数,用于侧栏徽章。

    首次进来时(用户 0 list)自动 seed 一个名为「我的」的默认分类
    (color=brand-600 #024EBA)。零侵入注册流 — 进 todo 页就建好。
    """
    rows = (
        db.query(TodoList)
          .filter(TodoList.user_id == user.id)
          .order_by(TodoList.sort_order.asc(), TodoList.id.asc())
          .all()
    )
    
    if not rows:
        default_list = TodoList(
            user_id=user.id,
            name="我的",
            color="#024EBA",
            sort_order=10,
        )
        db.add(default_list)
        db.commit()
        db.refresh(default_list)
        rows = [default_list]

    
    counts = dict(
        db.query(Todo.list_id, sa_func.count(Todo.id))
          .filter(Todo.user_id == user.id, Todo.status == 'pending', Todo.list_id.isnot(None))
          .group_by(Todo.list_id)
          .all()
    )
    out = []
    for lst in rows:
        out.append(TodoListOut(
            id=lst.id,
            name=lst.name,
            icon=lst.icon,
            color=lst.color,
            sort_order=lst.sort_order,
            task_count=counts.get(lst.id, 0),
        ))
    return out


@router.post("/lists", response_model=TodoListOut)
def create_todo_list(
    payload: TodoListCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    
    max_order = (
        db.query(sa_func.coalesce(sa_func.max(TodoList.sort_order), 0))
          .filter(TodoList.user_id == user.id)
          .scalar()
    )
    lst = TodoList(
        user_id=user.id,
        name=payload.name,
        icon=payload.icon,
        color=payload.color,
        sort_order=(max_order or 0) + 10,
    )
    db.add(lst)
    db.commit()
    db.refresh(lst)
    return TodoListOut(
        id=lst.id,
        name=lst.name,
        icon=lst.icon,
        color=lst.color,
        sort_order=lst.sort_order,
        task_count=0,
    )


@router.put("/lists/{list_id}", response_model=TodoListOut)
def update_todo_list(
    list_id: int,
    payload: TodoListUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    lst = _own_list(list_id, user, db)
    data = payload.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(lst, k, v)
    db.commit()
    db.refresh(lst)
    
    task_count = (
        db.query(sa_func.count(Todo.id))
          .filter(Todo.user_id == user.id, Todo.list_id == lst.id, Todo.status == 'pending')
          .scalar()
    )
    return TodoListOut(
        id=lst.id,
        name=lst.name,
        icon=lst.icon,
        color=lst.color,
        sort_order=lst.sort_order,
        task_count=task_count or 0,
    )


@router.delete("/lists/{list_id}")
def delete_todo_list(
    list_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """删清单 — 下属 todo 的 list_id 由 FK ON DELETE SET NULL 自动置 NULL。"""
    lst = _own_list(list_id, user, db)
    db.delete(lst)
    db.commit()
    return {"success": True}




@router.post("/{todo_id}/subtasks", response_model=SubtaskOut)
def create_subtask(
    todo_id: int,
    payload: SubtaskCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    todo = _own_todo(todo_id, user, db)
    
    max_order = (
        db.query(sa_func.coalesce(sa_func.max(Subtask.sort_order), 0))
          .filter(Subtask.todo_id == todo.id)
          .scalar()
    )
    sub = Subtask(
        todo_id=todo.id,
        title=payload.title,
        completed=False,
        sort_order=(max_order or 0) + 10,
    )
    db.add(sub)
    db.commit()
    db.refresh(sub)
    return sub


@router.put("/subtasks/{subtask_id}", response_model=SubtaskOut)
def update_subtask(
    subtask_id: int,
    payload: SubtaskUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    sub = _own_subtask(subtask_id, user, db)
    data = payload.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(sub, k, v)
    db.commit()
    db.refresh(sub)
    return sub


@router.delete("/subtasks/{subtask_id}")
def delete_subtask(
    subtask_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    sub = _own_subtask(subtask_id, user, db)
    db.delete(sub)
    db.commit()
    return {"success": True}




class DailyDigestRunRequest(BaseModel):
    dry_run: bool = False  
    target_user_id: Optional[int] = None  


@router.get("/daily-digest/status")
def get_daily_digest_status(
    _: User = Depends(require_admin),
):
    """检查 backend 进程内 scheduler 健康状态 — 用于诊断"为什么 8:30 cron 没触发"。

    - `running=true` + jobs 非空 → scheduler 正常,下次会按 next_run_time 触发
    - `running=false` 或 jobs 空 → scheduler 没启 / 启动时挂了
    - 排查后端 stdout 找 `scheduler 启动失败` 的 print 看具体异常
    """
    from datetime import datetime
    from scheduler import get_scheduler
    sch = get_scheduler()
    if sch is None:
        return {
            "scheduler_initialized": False,
            "running": False,
            "now": datetime.now().isoformat(),
            "jobs": [],
            "hint": "scheduler 模块的 _scheduler 单例为 None — init_scheduler() 没成功跑过,或 backend 进程在我加 scheduler 之前启的。请重启 backend。",
        }
    return {
        "scheduler_initialized": True,
        "running": sch.running,
        "now": datetime.now().isoformat(),
        "jobs": [
            {
                "id": j.id,
                "name": j.name,
                "next_run_time": j.next_run_time.isoformat() if j.next_run_time else None,
                "trigger": str(j.trigger),
            }
            for j in sch.get_jobs()
        ],
    }


@router.post("/daily-digest/run")
def post_daily_digest_run(
    payload: DailyDigestRunRequest,
    _: User = Depends(require_admin),
):
    """手动触发 todo 每日推送(平时由 scheduler 每天 8:30 CST 自动跑)。

    - `dry_run=true`:不真发,返回每用户的 payload(看 post 富文本渲染)
    - `target_user_id=<id>`:只跑单用户,不应用"空 todo 跳过"规则(看空状态渲染)
    - 都不传:**全员触发**(谨慎使用!员工会立刻收到推送)

    ACL:admin only — 全员推送是管理操作。
    """
    from todo.daily_digest import run_daily_push_sync
    results = run_daily_push_sync(payload.dry_run, payload.target_user_id)
    summary = {
        "total": len(results),
        "sent": sum(1 for r in results if r.get('sent')),
        "skipped_no_due": sum(1 for r in results if r.get('skipped_reason') == 'no_due_today'),
        "skipped_no_feishu_uid": sum(1 for r in results if r.get('skipped_reason') == 'no_feishu_uid'),
        "errors": sum(1 for r in results if r.get('error')),
        "dry_run": payload.dry_run,
        "target_user_id": payload.target_user_id,
    }
    return {"summary": summary, "results": results}
