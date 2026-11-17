"""管理员侧考试管理端点。"""
import os
import uuid
from datetime import datetime
from typing import Optional, List, Any
from pathlib import Path
from urllib.parse import quote
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Query
from fastapi.responses import Response, JSONResponse
from sqlalchemy.orm import Session, joinedload

from database import get_db
from auth.models import User, Department
from auth.dependencies import get_current_active_user
from auth.utils import is_admin
from utils.xlsx import make_template_xlsx, read_xlsx_to_dicts
from exam.models import (
    ExamQuestion, ExamAttempt, ExamAnswer, ExamGradeEvent, ExamSection, ExamPaper,
    ExamAssignment, ExamAssignmentBatch,
)
from exam.schemas import (
    AdminQuestionCreate, AdminQuestionUpdate, AdminGradeItem,
    ExamConfigOut, ExamConfigUpdate, ExamDrawRule,
    ExamSectionOut, ExamSectionCreate, ExamSectionUpdate, ExamSectionReorder,
    ExamSectionMergeRequest, ExamSectionMergeOut,
    PaperOut, PaperCreate, PaperUpdate,
    AssignmentBatchCreate, AssignmentBatchCreateOut, AssignmentBatchListItem,
    AssignmentBatchPreviewOut, AssignmentUnfinishedUser,
    AssignmentBatchDetailOut, AssignmentBatchMetrics, AssignmentRosterItem,
    AssignmentOptionsOut, AssignablePaperOption, EmployeeOption, DepartmentOption,
)
from exam import papers as papers_svc
from exam import section_merge
from exam import scoring
from exam import snapshots
from exam import assignments as assignments_svc
from exam import attempt_service

router = APIRouter(prefix="/api/exam-admin", tags=["面试考试管理"])

STATIC_EXAM_DIR = Path(__file__).resolve().parent.parent / "static" / "exam"


from portal.menu_access import require_menu

require_admin = require_menu("hr")


def _get_paper_or_404(
    db: Session, paper_id: int, *, for_update: bool = False
) -> ExamPaper:
    query = db.query(ExamPaper).filter(ExamPaper.id == paper_id)
    if for_update:
        
        
        query = query.populate_existing().with_for_update()
    paper = query.first()
    if not paper:
        raise HTTPException(404, "试卷不存在")
    return paper


def _question_in_use_conflict() -> HTTPException:
    return HTTPException(
        409,
        detail={
            "code": "question_in_use",
            "message": "该题已有历史答卷，不能物理删除，请改为停用。",
        },
    )


def _require_paper_section(db: Session, paper_id: int, section_key: str) -> ExamSection:
    section = db.query(ExamSection).filter(
        ExamSection.paper_id == paper_id,
        ExamSection.key == section_key,
    ).first()
    if not section:
        raise HTTPException(400, "分组不属于当前试卷")
    return section


def normalize_rubric_items(raw, score, *, required) -> list[dict]:
    items = []
    for item in raw or []:
        if not isinstance(item, dict):
            raise HTTPException(400, "评分点必须是对象")
        criterion = item.get("criterion")
        points = item.get("points")
        if not isinstance(criterion, str) or not criterion.strip():
            raise HTTPException(400, "每个评分点都要有内容和正分值")
        if isinstance(points, bool) or not isinstance(points, int) or points <= 0:
            raise HTTPException(400, "每个评分点都要有内容和正分值")
        items.append({
            "criterion": criterion.strip(),
            "points": points,
        })
    if required and not items:
        raise HTTPException(400, "主观题至少需要一个评分点")
    if items and sum(item["points"] for item in items) != score:
        raise HTTPException(400, "评分点分值之和必须等于题目分值")
    return items


def _safe_grade_event_detail(value):
    """Return audit metadata without candidate response payloads."""
    answer_fields = {"answer_key", "answer_keys", "answer_text", "answer_blanks", "your_answer"}
    if isinstance(value, dict):
        return {
            key: _safe_grade_event_detail(item)
            for key, item in value.items()
            if key not in answer_fields
        }
    if isinstance(value, list):
        return [_safe_grade_event_detail(item) for item in value]
    return value


def _paper_name_for_attempt(
    db: Session, attempt: ExamAttempt, paper_names: Optional[dict[int, str]] = None,
) -> str:
    snapshot = attempt.content_snapshot
    if snapshot is not None:
        paper = snapshot.get("paper") or {}
        return str(paper.get("name") or "")

    if paper_names is not None:
        return paper_names.get(attempt.paper_id, "")
    if attempt.paper_id is None:
        return ""
    paper = db.query(ExamPaper.name).filter(ExamPaper.id == attempt.paper_id).first()
    return paper[0] if paper else ""


def _normalize_per_section_count(
    db: Session, paper_id: int, value: dict[str, Any]
) -> dict[str, int]:
    section_keys = {
        key for (key,) in db.query(ExamSection.key)
        .filter(ExamSection.paper_id == paper_id)
        .all()
    }
    invalid_keys = set(value) - section_keys
    if invalid_keys:
        raise HTTPException(400, "抽题配置包含不属于当前试卷的分组")
    return {key: max(0, int(count)) for key, count in value.items()}


def _normalize_draw_rules(
    db: Session, paper_id: int, value: list[ExamDrawRule]
) -> list[dict[str, Any]]:
    """校验并规范化按分组/题型/分值的固定抽题规则。"""
    section_states = {
        key: active for key, active in db.query(ExamSection.key, ExamSection.active)
        .filter(ExamSection.paper_id == paper_id)
        .all()
    }
    valid_types = scoring.RULE_TYPES | scoring.AI_TYPES
    seen: set[tuple[str, str, int]] = set()
    rules: list[dict[str, Any]] = []
    for raw in value:
        data = raw.dict()
        section = data["section"].strip()
        qtype = data["type"].strip()
        score = int(data["score"])
        count = int(data["count"])
        if section not in section_states:
            raise HTTPException(400, "抽题规则包含不属于当前试卷的分组")
        if not section_states[section]:
            raise HTTPException(400, "抽题规则不能引用停用分组")
        if qtype not in valid_types:
            raise HTTPException(400, "抽题规则题型不支持")
        key = (section, qtype, score)
        if key in seen:
            raise HTTPException(400, "抽题规则不能重复相同的分组、题型和分值")
        seen.add(key)
        rule = {"section": section, "type": qtype, "score": score, "count": count}
        miss_raw = data.get("miss_score")
        if miss_raw is not None:
            if qtype != "multi_choice":
                raise HTTPException(400, "漏选得分仅多选题可设")
            miss_score = int(miss_raw)
            if not 0 < miss_score < score:
                raise HTTPException(400, "漏选得分必须大于 0 且小于该题满分")
            rule["miss_score"] = miss_score
        rules.append(rule)
    return rules




def _to_paper_out(db: Session, p: ExamPaper) -> PaperOut:
    return PaperOut(
        id=p.id, name=p.name, code=p.code,
        duration_minutes=p.duration_minutes, total_score=p.total_score,
        per_section_count=dict(p.per_section_count or {}),
        active=p.active, is_default=p.is_default, sort_order=p.sort_order,
        question_count=papers_svc.paper_question_count(db, p.id, active_only=False),
        attempt_count=papers_svc.paper_attempt_count(db, p.id),
        audience=p.audience, pass_score=p.pass_score, max_attempts=p.max_attempts,
        retake_interval_days=p.retake_interval_days, score_rule=p.score_rule,
        anti_cheat_level=p.anti_cheat_level,
    )


@router.get("/papers", response_model=List[PaperOut])
def list_papers(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    rows = db.query(ExamPaper).order_by(ExamPaper.sort_order, ExamPaper.id).all()
    return [_to_paper_out(db, p) for p in rows]


@router.post("/papers", response_model=PaperOut)
def create_paper(payload: PaperCreate, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    name = payload.name.strip()
    if not name:
        raise HTTPException(400, "卷名不能为空")
    first = db.query(ExamPaper).count() == 0
    max_row = db.query(ExamPaper).order_by(ExamPaper.sort_order.desc()).first()
    row = ExamPaper(
        name=name, code=papers_svc.gen_paper_code(),
        duration_minutes=40, total_score=100, per_section_count={},
        active=True, is_default=first,
        sort_order=(max_row.sort_order + 10) if max_row else 10,
    )
    db.add(row); db.commit(); db.refresh(row)
    return _to_paper_out(db, row)


@router.put("/papers/{pid}", response_model=PaperOut)
def update_paper(pid: int, payload: PaperUpdate, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    row = db.query(ExamPaper).filter(ExamPaper.id == pid).first()
    if not row:
        raise HTTPException(404, "试卷不存在")
    data = payload.dict(exclude_unset=True)
    if "name" in data and data["name"] is not None:
        nm = data["name"].strip()
        if not nm:
            raise HTTPException(400, "卷名不能为空")
        row.name = nm
    for f in ("duration_minutes", "total_score", "sort_order", "active"):
        if f in data and data[f] is not None:
            setattr(row, f, data[f])
    if row.draw_rules:
        row.total_score = sum(
            int(rule["score"]) * int(rule["count"])
            for rule in row.draw_rules
        )
    if "per_section_count" in data and data["per_section_count"] is not None:
        row.per_section_count = _normalize_per_section_count(db, row.id, data["per_section_count"])

    if "audience" in data and data["audience"] is not None:
        row.audience = data["audience"]
    if "pass_score" in data:  
        pass_score = data["pass_score"]
        if pass_score is not None and not (0 <= pass_score <= row.total_score):
            raise HTTPException(400, "及格分必须在 0 到试卷总分之间")
        row.pass_score = pass_score
    if "max_attempts" in data and data["max_attempts"] is not None:
        row.max_attempts = data["max_attempts"]
    if "retake_interval_days" in data and data["retake_interval_days"] is not None:
        row.retake_interval_days = data["retake_interval_days"]
    if "score_rule" in data and data["score_rule"] is not None:
        row.score_rule = data["score_rule"]
    if "anti_cheat_level" in data and data["anti_cheat_level"] is not None:
        row.anti_cheat_level = data["anti_cheat_level"]

    
    
    
    
    
    is_default_in = data.get("is_default")
    final_is_default = row.is_default if is_default_in is None else is_default_in
    if final_is_default and row.audience not in ("interview", "both"):
        raise HTTPException(400, "默认卷只能是面试卷或通用卷,请先把其它卷设为默认再改。")

    db.commit()
    if data.get("is_default") is True:
        papers_svc.set_default_paper(db, pid)  
    db.refresh(row)
    return _to_paper_out(db, row)


@router.delete("/papers/{pid}")
def delete_paper(pid: int, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    row = db.query(ExamPaper).filter(ExamPaper.id == pid).first()
    if not row:
        raise HTTPException(404, "试卷不存在")
    if row.is_default:
        raise HTTPException(400, "默认试卷不能删除,请先把其它卷设为默认再删。")
    
    
    nb = db.query(ExamAssignmentBatch).filter(ExamAssignmentBatch.paper_id == pid).count()
    if nb > 0:
        raise HTTPException(400, f"该试卷下还有 {nb} 个指派批次,指派记录需留存,不能删除;如需下线请改为停用。")
    nq = papers_svc.paper_question_count(db, pid, active_only=False)
    na = papers_svc.paper_attempt_count(db, pid)
    if nq > 0 or na > 0:
        raise HTTPException(400, f"该试卷下还有 {nq} 道题、{na} 条答题记录,请先清空后再删。")
    db.delete(row); db.commit()
    return {"success": True}


@router.post("/papers/{pid}/duplicate", response_model=PaperOut)
def duplicate_paper_endpoint(pid: int, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    try:
        new = papers_svc.duplicate_paper(db, pid)
    except LookupError:
        raise HTTPException(404, "试卷不存在")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return _to_paper_out(db, new)




@router.get("/questions")
def list_questions(
    paper_id: Optional[int] = None,
    section: Optional[str] = None,
    type: Optional[str] = None,
    active: Optional[bool] = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    q = db.query(ExamQuestion)
    if paper_id is not None: q = q.filter(ExamQuestion.paper_id == paper_id)
    if section: q = q.filter(ExamQuestion.section == section)
    if type: q = q.filter(ExamQuestion.type == type)
    if active is not None: q = q.filter(ExamQuestion.active == active)
    rows = q.order_by(ExamQuestion.section, ExamQuestion.section_no).all()
    return [
        {
            "id": r.id,
            "paper_id": r.paper_id,
            "section": r.section,
            "section_no": r.section_no,
            "type": r.type,
            "title": r.title,
            "options": r.options,
            "correct_key": r.correct_key,
            "correct_keys": r.correct_keys,
            "blanks": r.blanks,
            "reference_answer": r.reference_answer,
            "rubric_items": r.rubric_items,
            "title_image_url": r.title_image_url,
            "option_images": r.option_images,
            "score": r.score,
            "active": r.active,
        } for r in rows
    ]


@router.post("/questions")
def create_question(
    payload: AdminQuestionCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """新建题目。

    `section_no` 是 DB 内部排序字段, 用户在 UI 上看不到 (admin 列表行的题号是 view-side
    index+1)。client 不传时, server 自动算「最小可用号」填洞 — 删完 #1 后建新题, 新题
    占回 #1, 保持 DB section_no 紧凑。
    """
    _get_paper_or_404(db, payload.paper_id)
    _require_paper_section(db, payload.paper_id, payload.section)
    section_no = payload.section_no
    if section_no is None:
        
        used = {
            r[0] for r in db.query(ExamQuestion.section_no)
            .filter(ExamQuestion.paper_id == payload.paper_id,
                    ExamQuestion.section == payload.section).all()
        }
        section_no = 1
        while section_no in used:
            section_no += 1
    else:
        
        existing = db.query(ExamQuestion).filter(
            ExamQuestion.paper_id == payload.paper_id,
            ExamQuestion.section == payload.section,
            ExamQuestion.section_no == section_no,
        ).first()
        if existing:
            raise HTTPException(400, "该试卷下 section + section_no 已存在")

    data = payload.dict(exclude={"section_no"})   
    if data["type"] == "subjective":
        data["rubric_items"] = normalize_rubric_items(
            data.get("rubric_items"), data["score"], required=True
        )
    row = ExamQuestion(**data, section_no=section_no)
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"id": row.id}








_Q_IMPORT_HEADERS = [
    "分组", "题型", "题干", "选项A", "选项B", "选项C", "选项D", "正确答案", "参考答案", "分值",
]
_Q_REQUIRED_HEADERS = ["分组", "题型", "题干"]
_Q_OPTION_HEADERS = [("选项A", "A"), ("选项B", "B"), ("选项C", "C"), ("选项D", "D")]


def _normalize_q_type(raw: Any) -> Optional[str]:
    """题型归一:接受四种中文题型和 API 原值。"""
    t = str(raw or "").strip().lower()
    if t in {"单选题", "single_choice", "单选", "choice"}:
        return "single_choice"
    if t in {"多选题", "multi_choice", "多选"}:
        return "multi_choice"
    if t in {"填空题", "fill_blank", "填空"}:
        return "fill_blank"
    if t in {"主观题", "subjective", "简答题", "问答题"}:
        return "subjective"
    return None


def _parse_import_option_keys(raw: Any, valid_keys: set[str]) -> list[str]:
    """解析多选 A,C，兼容中文逗号和分号，保序去重。"""
    text = str(raw or "").strip().upper()
    parts = text.replace("，", ",").replace("；", ",").replace(";", ",").split(",")
    keys: list[str] = []
    for part in parts:
        key = part.strip()
        if key and key not in keys:
            keys.append(key)
    if len(keys) < 2 or any(key not in valid_keys for key in keys):
        raise ValueError(f"多选题正确答案须填至少 2 个已填选项({'/'.join(sorted(valid_keys))})")
    return keys


def _parse_import_blanks(raw: Any) -> list[str]:
    """解析填空参考答案，使用 | 分隔多个空。"""
    text = str(raw or "").strip()
    values = [item.strip() for item in text.split("|")]
    if not text or not values or any(not item for item in values):
        raise ValueError("填空题正确答案必填；多空请用 | 按顺序分隔")
    return values


@router.get("/questions/import-template")
def questions_import_template(
    paper_id: int = Query(...),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """下载题库批量导入 .xlsx 模板。

    - 分组列下拉 = 当前 active 分组 label(errorStyle=warning 允许自定义新分组名)
    - 题型下拉 = 单选/多选/填空/主观;答案字段按题型填写
    - 顶部说明行 + 红色必填列名(分组 / 题型 / 题干)
    """
    _get_paper_or_404(db, paper_id)
    section_labels = [
        lbl for (lbl,) in db.query(ExamSection.label)
        .filter(ExamSection.paper_id == paper_id, ExamSection.active == True)  # noqa: E712
        .order_by(ExamSection.sort_order, ExamSection.id)
        .all()
        if lbl and lbl.strip()
    ]
    
    seen: set = set()
    section_labels = [x for x in section_labels if not (x in seen or seen.add(x))]

    xlsx_bytes = make_template_xlsx(
        headers=_Q_IMPORT_HEADERS,
        sample_rows=[
            ["示例分组", "单选题", "1+1=?", "1", "2", "3", "4", "B", "", 4],
            ["示例分组", "多选题", "哪些是偶数?", "1", "2", "3", "4", "B,D", "", 4],
            ["示例分组", "填空题", "___ 在 ___", "", "", "", "", "迈为|深圳", "可接受简称", 4],
            ["示例分组", "主观题", "请简述你的职业规划", "", "", "", "", "", "围绕岗位能力；行动计划", 6],
        ],
        dropdowns={
            "分组": section_labels,
            "题型": ["单选题", "多选题", "填空题", "主观题"],
        },
        instruction=(
            "红色列名为必填项。题型填「单选题 / 多选题 / 填空题 / 主观题」。\n"
            "单选题:填 选项A–选项D(至少 2 个)+ 正确答案(填 A/B/C/D 之一,须对应已填选项);参考答案留空。\n"
            "多选题:填选项+正确答案(如 A,C；至少 2 项)。填空题:正确答案按空位用 | 分隔(如 答案一|答案二),参考答案可填 AI 补充要点。\n"
            "主观题:选项和正确答案留空，参考答案必须填写 AI 评分要点。\n"
            "分组:从下拉选已有分组,或直接填新分组名(不存在会自动创建)。分值留空默认 4 分。"
        ),
        required_headers=_Q_REQUIRED_HEADERS,
    )
    filename = "题库导入模板.xlsx"
    disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": disposition},
    )


@router.post("/questions/bulk-import")
async def questions_bulk_import(
    paper_id: int = Query(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """批量导入题目。**全部回滚**:任一行校验失败整批不入库(含按需新建的分组)。

    成功返回 `{ok:true, inserted:N}`;失败返回 HTTP 400 +
    `{ok:false, errors:[{row, field, value, error}], inserted:0}`。
    """
    if not db.query(ExamPaper).filter(ExamPaper.id == paper_id).first():
        raise HTTPException(404, "试卷不存在")

    content = await file.read()
    if not content:
        return JSONResponse(
            {"ok": False, "errors": [{"row": 0, "error": "文件为空"}], "inserted": 0},
            status_code=400,
        )

    rows, header_errors = read_xlsx_to_dicts(content, _Q_IMPORT_HEADERS)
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

    errors: list[dict[str, Any]] = []
    
    staged: list[tuple[int, str, dict[str, Any]]] = []

    
    for idx, row in enumerate(rows, start=2):  
        label = row.get("分组")
        qtype_raw = row.get("题型")
        title = row.get("题干")

        if not label or not str(label).strip():
            errors.append({"row": idx, "field": "分组", "value": label, "error": "分组必填"})
            continue
        label = str(label).strip()

        qtype = _normalize_q_type(qtype_raw)
        if qtype is None:
            errors.append({"row": idx, "field": "题型", "value": qtype_raw, "error": "题型须为单选题、多选题、填空题或主观题"})
            continue

        if not title or not str(title).strip():
            errors.append({"row": idx, "field": "题干", "value": title, "error": "题干必填"})
            continue
        title = str(title).strip()

        
        score_raw = row.get("分值")
        if score_raw is None or (isinstance(score_raw, str) and not score_raw.strip()):
            score = 4
        else:
            try:
                score = int(float(score_raw))
            except (TypeError, ValueError):
                errors.append({"row": idx, "field": "分值", "value": score_raw, "error": "分值须为数字"})
                continue
            if score <= 0:
                errors.append({"row": idx, "field": "分值", "value": score_raw, "error": "分值须为正数"})
                continue

        fields: dict[str, Any] = {
            "type": qtype, "title": title, "score": score, "active": True,
            "options": None, "correct_key": None, "correct_keys": None,
            "blanks": None, "reference_answer": None, "rubric_items": None,
        }

        if qtype in {"single_choice", "multi_choice"}:
            options = []
            for header, key in _Q_OPTION_HEADERS:
                v = row.get(header)
                if v is not None and str(v).strip():
                    options.append({"key": key, "text": str(v).strip()})
            if len(options) < 2:
                errors.append({"row": idx, "field": "选项A", "value": None, "error": "选择题至少要填 2 个选项(选项A、选项B)"})
                continue
            correct_raw = row.get("正确答案")
            valid_keys = {o["key"] for o in options}
            fields["options"] = options
            if qtype == "single_choice":
                correct = str(correct_raw or "").strip().upper()
                if not correct:
                    errors.append({"row": idx, "field": "正确答案", "value": correct_raw, "error": "单选题正确答案必填"})
                    continue
                if correct not in valid_keys:
                    errors.append({"row": idx, "field": "正确答案", "value": correct_raw,
                                   "error": f"正确答案须为已填选项之一({'/'.join(sorted(valid_keys))})"})
                    continue
                fields["correct_key"] = correct
            else:
                try:
                    fields["correct_keys"] = _parse_import_option_keys(correct_raw, valid_keys)
                except ValueError as exc:
                    errors.append({"row": idx, "field": "正确答案", "value": correct_raw, "error": str(exc)})
                    continue
        elif qtype == "fill_blank":
            try:
                fields["blanks"] = _parse_import_blanks(row.get("正确答案"))
            except ValueError as exc:
                errors.append({"row": idx, "field": "正确答案", "value": row.get("正确答案"), "error": str(exc)})
                continue
            ref = row.get("参考答案")
            fields["reference_answer"] = (str(ref).strip() or None) if ref else None
        else:  
            ref = str(row.get("参考答案") or "").strip()
            if not ref:
                errors.append({"row": idx, "field": "参考答案", "value": row.get("参考答案"), "error": "主观题评分要点必填"})
                continue
            fields["reference_answer"] = ref
            fields["rubric_items"] = normalize_rubric_items(
                [{"criterion": ref, "points": score}], score, required=True
            )

        staged.append((idx, label, fields))

    if errors:
        return JSONResponse({"ok": False, "errors": errors, "inserted": 0}, status_code=400)

    
    
    label_to_keys: dict[str, list[str]] = {}
    for sec in db.query(ExamSection).filter(ExamSection.paper_id == paper_id).all():
        lbl = (sec.label or "").strip()
        if lbl:
            label_to_keys.setdefault(lbl, []).append(sec.key)

    needed_labels = {label for (_, label, _) in staged}
    label_to_key: dict[str, str] = {}
    max_order_row = db.query(ExamSection).filter(
        ExamSection.paper_id == paper_id
    ).order_by(ExamSection.sort_order.desc()).first()
    next_order = (max_order_row.sort_order + 10) if max_order_row else 10
    try:
        for label in needed_labels:
            keys = label_to_keys.get(label, [])
            if len(keys) == 1:
                label_to_key[label] = keys[0]
            elif len(keys) >= 2:
                
                for (ridx, rlabel, _) in staged:
                    if rlabel == label:
                        errors.append({"row": ridx, "field": "分组", "value": label,
                                       "error": f"存在 {len(keys)} 个同名分组,无法确定归属,请在后台分组改名后重传"})
            else:
                
                key = f"s_{uuid.uuid4().hex[:8]}"
                if db.query(ExamSection).filter(ExamSection.key == key).first():
                    key = f"s_{uuid.uuid4().hex[:8]}"
                sec = ExamSection(
                    paper_id=paper_id,
                    key=key,
                    label=label,
                    sort_order=next_order,
                    active=True,
                )
                next_order += 10
                db.add(sec)
                db.flush()  
                label_to_key[label] = key

        if errors:
            db.rollback()
            return JSONResponse({"ok": False, "errors": errors, "inserted": 0}, status_code=400)

        
        used_no: dict[str, set] = {}
        for key in set(label_to_key.values()):
            used_no[key] = {
                r[0] for r in db.query(ExamQuestion.section_no)
                .filter(ExamQuestion.section == key, ExamQuestion.paper_id == paper_id).all()
            }

        def _next_no(key: str) -> int:
            s = used_no.setdefault(key, set())
            n = 1
            while n in s:
                n += 1
            s.add(n)
            return n

        new_questions = []
        for (_, label, fields) in staged:
            key = label_to_key[label]
            new_questions.append(ExamQuestion(paper_id=paper_id, section=key, section_no=_next_no(key), **fields))

        db.add_all(new_questions)
        db.commit()
        return {"ok": True, "inserted": len(new_questions)}
    except Exception as e:
        db.rollback()
        return JSONResponse(
            {"ok": False, "errors": [{"row": 0, "error": f"入库失败: {e}"}], "inserted": 0},
            status_code=400,
        )


@router.put("/questions/{qid}")
def update_question(
    qid: int,
    payload: AdminQuestionUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    row = db.query(ExamQuestion).filter(ExamQuestion.id == qid).first()
    if not row:
        raise HTTPException(404, "题目不存在")

    data = payload.dict(exclude_unset=True)

    resulting_type = data.get("type", row.type)
    resulting_score = data.get("score", row.score)
    needs_rubric_validation = (
        resulting_type == "subjective"
        or "rubric_items" in data
        or (row.type == "subjective" and ("score" in data or "type" in data))
    )
    if needs_rubric_validation:
        data["rubric_items"] = normalize_rubric_items(
            data.get("rubric_items", row.rubric_items),
            resulting_score,
            required=resulting_type == "subjective",
        )

    
    
    new_section = data.get("section")
    if new_section is not None and new_section != row.section:
        _require_paper_section(db, row.paper_id, new_section)
        used = {
            r[0] for r in db.query(ExamQuestion.section_no)
            .filter(
                ExamQuestion.paper_id == row.paper_id,
                ExamQuestion.section == new_section,
                ExamQuestion.id != qid,  
            )
            .all()
        }
        new_section_no = 1
        while new_section_no in used:
            new_section_no += 1
        row.section_no = new_section_no

    
    for field, val in data.items():
        setattr(row, field, val)
    try:
        db.flush()
        papers_svc.validate_paper_draw_rule_capacity(db, row.paper_id)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc))
    db.commit()
    return {"success": True}


@router.delete("/questions/{qid}")
def delete_question(
    qid: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    row = db.query(ExamQuestion).filter(ExamQuestion.id == qid).first()
    if not row:
        raise HTTPException(404, "题目不存在")
    if db.query(ExamAnswer).filter(ExamAnswer.question_id == qid).first():
        raise _question_in_use_conflict()
    for question_order, in db.query(ExamAttempt.question_order).all():
        if isinstance(question_order, list) and any(
            str(question_id) == str(qid) for question_id in question_order
        ):
            raise _question_in_use_conflict()
    paper_id = row.paper_id
    db.delete(row)
    try:
        db.flush()
        papers_svc.validate_paper_draw_rule_capacity(db, paper_id)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc))
    db.commit()
    return {"success": True}


@router.post("/questions/{qid}/upload-image")
async def upload_question_image(
    qid: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    row = db.query(ExamQuestion).filter(ExamQuestion.id == qid).first()
    if not row:
        raise HTTPException(404, "题目不存在")
    
    ext = (file.filename or "").rsplit(".", 1)[-1].lower()
    if ext not in {"png", "jpg", "jpeg", "gif", "webp"}:
        raise HTTPException(400, "仅支持 png/jpg/gif/webp")

    STATIC_EXAM_DIR.mkdir(parents=True, exist_ok=True)
    fname = f"q{qid}_{uuid.uuid4().hex[:8]}.{ext}"
    target = STATIC_EXAM_DIR / fname
    content = await file.read()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(400, "图片不超过 10MB")
    target.write_bytes(content)

    row.title_image_url = f"/static/exam/{fname}"
    db.commit()
    return {"url": row.title_image_url}


@router.delete("/questions/{qid}/image")
def delete_question_image(
    qid: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    row = db.query(ExamQuestion).filter(ExamQuestion.id == qid).first()
    if not row:
        raise HTTPException(404, "题目不存在")
    if row.title_image_url:
        
        try:
            path = Path(__file__).resolve().parent.parent / row.title_image_url.lstrip("/")
            if path.exists() and STATIC_EXAM_DIR in path.parents:
                path.unlink()
        except Exception:
            pass
        row.title_image_url = None
        db.commit()
    return {"success": True}






def _batch_or_404(db: Session, batch_id: int) -> ExamAssignmentBatch:
    batch = db.query(ExamAssignmentBatch).filter(ExamAssignmentBatch.id == batch_id).first()
    if not batch:
        raise HTTPException(404, "指派批次不存在")
    return batch


def _batch_metrics(db: Session, batch: ExamAssignmentBatch) -> AssignmentBatchMetrics:
    """批次看板聚合指标(设计 §6.7)—— 基于每个未取消个人指派的 attempts 现算,不读缓存状态。"""
    
    
    
    
    
    
    if batch.status == "canceled":
        return AssignmentBatchMetrics(
            applicable_count=0, started_count=0, submitted_count=0, graded_count=0,
            not_started_count=0, overdue_count=0,
        )
    rows = (
        db.query(ExamAssignment)
        .filter(ExamAssignment.batch_id == batch.id, ExamAssignment.canceled_at.is_(None))
        .all()
    )
    applicable = len(rows)
    pass_score = (batch.policy_snapshot or {}).get("pass_score")
    now = datetime.now()
    due_passed = batch.due_at is not None and now > batch.due_at

    started = submitted = graded = passed = failed = not_started = overdue = 0
    for a in rows:
        attempts = assignments_svc._attempts_for(db, a)
        if attempts:
            started += 1
        else:
            not_started += 1
        if any(x.status in ("submitted", "graded") for x in attempts):
            submitted += 1
        if any(x.status == "graded" for x in attempts):
            graded += 1
            if pass_score is not None:
                eff_score = assignments_svc.effective_score(db, a)
                if eff_score is not None:
                    if eff_score >= pass_score:
                        passed += 1
                    else:
                        failed += 1
        if due_passed and not assignments_svc._has_on_time_submission(attempts, batch.due_at):
            overdue += 1

    return AssignmentBatchMetrics(
        applicable_count=applicable,
        started_count=started,
        submitted_count=submitted,
        graded_count=graded,
        passed_count=passed if pass_score is not None else None,
        failed_count=failed if pass_score is not None else None,
        not_started_count=not_started,
        overdue_count=overdue,
        completion_rate=round(submitted / applicable, 4) if applicable else None,
        pass_rate=round(passed / graded, 4) if (pass_score is not None and graded) else None,
    )


def _target_summary(batch: ExamAssignmentBatch) -> str:
    """创建时选中的指派目标摘要(设计 §8.2 的「目标摘要」列)—— 纯展示,不参与任何资格判断。

    读的是建批次时冻结的 `target_snapshot`(显式员工 + 显式部门的 id/名字),
    **不是**展开后的应考名单,也不随部门成员后来的变动而变 —— 它回答的是
    「当初是按什么选的」,人数口径看 metrics.applicable_count。
    """
    snapshot = batch.target_snapshot or {}
    parts: List[str] = []
    for key, unit in (("departments", "个部门"), ("users", "人")):
        names = [
            (item.get("name") or "").strip() or f"#{item.get('id')}"
            for item in (snapshot.get(key) or [])
        ]
        if not names:
            continue
        parts.append(names[0] if len(names) == 1 else f"{names[0]} 等 {len(names)} {unit}")
    return " · ".join(parts)


def _to_batch_list_item(db: Session, batch: ExamAssignmentBatch, paper_name: str) -> AssignmentBatchListItem:
    return AssignmentBatchListItem(
        id=batch.id, paper_id=batch.paper_id, paper_name=paper_name,
        due_at=batch.due_at, status=batch.status, created_at=batch.created_at,
        assigned_by=batch.assigned_by, target_summary=_target_summary(batch),
        metrics=_batch_metrics(db, batch),
    )


@router.post("/assignment-batches", response_model=AssignmentBatchCreateOut)
def create_assignment_batch(
    payload: AssignmentBatchCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """创建指派批次 —— 展开/校验全部委托 assignments.create_batch;失败(空指派/受众不符/试卷停用)统一 400。"""
    paper = _get_paper_or_404(db, payload.paper_id, for_update=True)
    try:
        batch, applicable_count, overlap_deduped_count = assignments_svc.create_batch(
            db, paper=paper, user_ids=payload.user_ids, department_ids=payload.department_ids,
            due_at=payload.due_at, actor_id=current_user.id,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc))
    return AssignmentBatchCreateOut(
        id=batch.id, paper_id=batch.paper_id, due_at=batch.due_at, status=batch.status,
        applicable_count=applicable_count, overlap_deduped_count=overlap_deduped_count,
    )


@router.post("/assignment-batches/preview", response_model=AssignmentBatchPreviewOut)
def preview_assignment_batch(
    payload: AssignmentBatchCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """新建指派的只读预演 —— body 与创建一致,但**不写任何行**(设计 §8.2 提交前预览)。

    展开/去重/同卷未完成全部复用 assignments.preview_targets(与 create_batch 同一套
    校验与展开),前端因此不必自己展开部门,也不会编造人数。
    `due_at` 只是为了和创建同 body 才收下,不影响展开结果。

    错误契约与创建一致:卷不存在 404、受众不符/试卷停用 400。
    只有「展开为空」不同 —— 返回 applicable_count=0 而不是 400,
    让前端能把「0 人」和真正的错误分开。
    """
    paper = _get_paper_or_404(db, payload.paper_id)
    try:
        result = assignments_svc.preview_targets(
            db, paper=paper, user_ids=payload.user_ids,
            department_ids=payload.department_ids,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return AssignmentBatchPreviewOut(
        paper_id=paper.id, paper_name=paper.name,
        applicable_count=result["applicable_count"],
        overlap_deduped_count=result["overlap_deduped_count"],
        unfinished_same_paper_count=result["unfinished_same_paper_count"],
        unfinished_same_paper=[
            AssignmentUnfinishedUser(**item) for item in result["unfinished_same_paper"]
        ],
    )


@router.get("/assignment-batches", response_model=List[AssignmentBatchListItem])
def list_assignment_batches(
    paper_id: Optional[int] = None,
    status: Optional[str] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    q = db.query(ExamAssignmentBatch)
    if paper_id is not None:
        q = q.filter(ExamAssignmentBatch.paper_id == paper_id)
    if status:
        q = q.filter(ExamAssignmentBatch.status == status)
    if date_from is not None:
        q = q.filter(ExamAssignmentBatch.created_at >= date_from)
    if date_to is not None:
        q = q.filter(ExamAssignmentBatch.created_at <= date_to)
    rows = q.order_by(ExamAssignmentBatch.id.desc()).all()
    paper_names = {
        pid: name for pid, name in db.query(ExamPaper.id, ExamPaper.name)
        .filter(ExamPaper.id.in_({r.paper_id for r in rows})).all()
    } if rows else {}
    return [_to_batch_list_item(db, b, paper_names.get(b.paper_id, "")) for b in rows]


@router.get("/assignment-batches/{batch_id}", response_model=AssignmentBatchDetailOut)
def get_assignment_batch(
    batch_id: int,
    status: Optional[str] = None,
    department_id: Optional[int] = None,
    keyword: Optional[str] = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """批次详情 + 个人名单;每人状态直接来自 assignments.assignment_status(派生,不落库)。"""
    batch = _batch_or_404(db, batch_id)
    paper = db.query(ExamPaper).filter(ExamPaper.id == batch.paper_id).first()

    rows = (
        db.query(ExamAssignment)
        .filter(ExamAssignment.batch_id == batch.id)
        .order_by(ExamAssignment.id)
        .all()
    )
    user_ids = [a.user_id for a in rows]
    users = {u.id: u for u in db.query(User).filter(User.id.in_(user_ids)).all()} if user_ids else {}

    roster: List[AssignmentRosterItem] = []
    for a in rows:
        u = users.get(a.user_id)
        if department_id is not None and not (u and any(d.id == department_id for d in (u.departments or []))):
            continue
        if keyword and not (u and keyword in (u.full_name or "")):
            continue
        derived = assignments_svc.assignment_status(db, a)
        if status and derived["status"] != status:
            continue
        roster.append(AssignmentRosterItem(
            assignment_id=a.id, user_id=a.user_id, user_name=u.full_name if u else "",
            canceled=a.canceled_at is not None,
            status=derived["status"], can_start=derived["can_start"], can_resume=derived["can_resume"],
            blocked_reason=derived["blocked_reason"], next_attempt_at=derived["next_attempt_at"],
            attempts_used=derived["attempts_used"], attempts_remaining=derived["attempts_remaining"],
            effective_score=derived["effective_score"], passed=derived["passed"],
        ))

    return AssignmentBatchDetailOut(
        id=batch.id, paper_id=batch.paper_id, paper_name=paper.name if paper else "",
        due_at=batch.due_at, status=batch.status, created_at=batch.created_at,
        assigned_by=batch.assigned_by, target_summary=_target_summary(batch),
        metrics=_batch_metrics(db, batch), roster=roster,
    )


@router.post("/assignment-batches/{batch_id}/cancel", response_model=AssignmentBatchListItem)
def cancel_assignment_batch(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """整批取消 —— 禁止后续新开考,不影响已 in_progress 答卷续答(assignments.cancel_batch)。"""
    try:
        batch = assignments_svc.cancel_batch(db, batch_id, current_user.id)
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    paper = db.query(ExamPaper).filter(ExamPaper.id == batch.paper_id).first()
    return _to_batch_list_item(db, batch, paper.name if paper else "")


@router.post("/assignments/{assignment_id}/cancel")
def cancel_single_assignment(
    assignment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """取消某名员工的个人指派(assignments.cancel_assignment)。"""
    try:
        assignment = assignments_svc.cancel_assignment(db, assignment_id, current_user.id)
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    return {"success": True, "assignment_id": assignment.id, "canceled_at": assignment.canceled_at}


@router.get("/assignment-options", response_model=AssignmentOptionsOut)
def assignment_options(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """新建指派所需的可指派试卷 + 员工 + 部门选项,仅返回有效对象。"""
    papers = (
        db.query(ExamPaper)
        .filter(ExamPaper.audience.in_(("employee", "both")), ExamPaper.active.is_(True))
        .order_by(ExamPaper.sort_order, ExamPaper.id)
        .all()
    )
    employees = (
        db.query(User)
        .filter(User.is_active.is_(True))
        .order_by(User.full_name)
        .all()
    )
    departments = db.query(Department).order_by(Department.name).all()
    return AssignmentOptionsOut(
        papers=[AssignablePaperOption(id=p.id, name=p.name, audience=p.audience) for p in papers],
        employees=[EmployeeOption(id=u.id, full_name=u.full_name, username=u.username) for u in employees],
        departments=[DepartmentOption(id=d.id, name=d.name, parent_id=d.parent_id) for d in departments],
    )




def _settle_expired_attempt(db: Session, attempt: ExamAttempt) -> bool:
    """按来源选结算口径 —— 管理端不能拿面试口径去结算员工答卷。

    员工卷的权威截止是 `assignments.effective_deadline` = min(started_at + 时长, batch.due_at);
    面试口径只有 started_at + 时长,不知道 batch.due_at。两边 finalizer 都在
    status != in_progress 时早退,所以**谁先看谁就永久定死这条记录**:管理端先打开记录页,
    就会把 submitted_at 写成超过 due_at 的时刻、duration_seconds 灌水,
    连带 _has_on_time_submission 判 False、把按时完成的人算进 overdue_count。
    没有后台结算任务,且本页扫描所有 paper_id,admin 先看是常态而非边缘情况。
    """
    from exam.router import _finalize_attempt_if_expired
    if attempt.source == "employee" and attempt.assignment_id is not None:
        assignment = (
            db.query(ExamAssignment).filter(ExamAssignment.id == attempt.assignment_id).first()
        )
        if assignment is not None:
            return attempt_service.finalize_if_expired(db, assignment, attempt)
    return _finalize_attempt_if_expired(attempt, db)


@router.get("/attempts")
def list_attempts(
    paper_id: Optional[int] = None,
    status: Optional[str] = None,
    keyword: Optional[str] = None,
    source: Optional[str] = None,
    user_id: Optional[int] = None,
    assignment_id: Optional[int] = None,
    batch_id: Optional[int] = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    
    in_progress = db.query(ExamAttempt).filter(ExamAttempt.status == "in_progress").all()
    for a in in_progress:
        _settle_expired_attempt(db, a)

    q = db.query(ExamAttempt)
    if paper_id is not None: q = q.filter(ExamAttempt.paper_id == paper_id)
    if status: q = q.filter(ExamAttempt.status == status)
    if keyword:
        kw = f"%{keyword}%"
        q = q.filter((ExamAttempt.candidate_name.like(kw)) | (ExamAttempt.candidate_phone.like(kw)))
    if source: q = q.filter(ExamAttempt.source == source)
    if user_id is not None: q = q.filter(ExamAttempt.user_id == user_id)
    if assignment_id is not None: q = q.filter(ExamAttempt.assignment_id == assignment_id)
    if batch_id is not None:
        assignment_ids = [
            aid for (aid,) in db.query(ExamAssignment.id)
            .filter(ExamAssignment.batch_id == batch_id).all()
        ]
        q = q.filter(ExamAttempt.assignment_id.in_(assignment_ids))
    rows = q.order_by(ExamAttempt.id.desc()).limit(500).all()
    paper_ids = {
        row.paper_id
        for row in rows
        if row.content_snapshot is None and row.paper_id is not None
    }
    paper_names = {
        paper_id: name
        for paper_id, name in db.query(ExamPaper.id, ExamPaper.name).filter(ExamPaper.id.in_(paper_ids)).all()
    } if paper_ids else {}

    
    assignment_ids_present = {r.assignment_id for r in rows if r.assignment_id is not None}
    batch_by_assignment = {
        aid: bid for aid, bid in db.query(ExamAssignment.id, ExamAssignment.batch_id)
        .filter(ExamAssignment.id.in_(assignment_ids_present)).all()
    } if assignment_ids_present else {}
    user_ids_present = {r.user_id for r in rows if r.user_id is not None}
    users_by_id = {
        u.id: u for u in db.query(User).filter(User.id.in_(user_ids_present)).all()
    } if user_ids_present else {}

    from exam import grading
    result = []
    for r in rows:
        ai_pending_count, ai_failed_count = grading.ai_status_counts(db, r)
        user = users_by_id.get(r.user_id)
        result.append({
            "id": r.id,
            "paper_id": r.paper_id,
            "paper_name": _paper_name_for_attempt(db, r, paper_names),
            "candidate_name": r.candidate_name,
            "candidate_phone": r.candidate_phone,
            "started_at": r.started_at,
            "submitted_at": r.submitted_at,
            "duration_seconds": r.duration_seconds,
            "score_objective": r.score_objective,
            "score_subjective": r.score_subjective,
            "score_total": r.score_total,
            "status": r.status,
            "ai_pending_count": ai_pending_count,
            "ai_failed_count": ai_failed_count,
            "cheating_count": int(r.cheating_count or 0),
            "is_cheating": bool(r.is_cheating or False),
            "cheating_at": r.cheating_at,
            "source": r.source,
            "user_id": r.user_id,
            "user_username": user.username if user else None,
            "assignment_id": r.assignment_id,
            "batch_id": batch_by_assignment.get(r.assignment_id),
            "attempt_no": r.attempt_no,
        })
    return result


@router.get("/attempts/{aid}")
def attempt_detail(
    aid: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    attempt = db.query(ExamAttempt).filter(ExamAttempt.id == aid).first()
    if not attempt:
        raise HTTPException(404, "记录不存在")

    _settle_expired_attempt(db, attempt)

    qmap = snapshots.question_map_for_attempt(db, attempt)
    section_labels, section_order = snapshots.section_meta_for_attempt(db, attempt)
    option_orders = attempt.option_orders or {}
    grade_events = db.query(ExamGradeEvent).filter(
        ExamGradeEvent.attempt_id == attempt.id
    ).order_by(ExamGradeEvent.created_at.asc(), ExamGradeEvent.id.asc()).all()

    details = []
    from exam import grading
    from exam.scoring import INDEX_TO_KEY
    answer_map = grading.canonical_answer_map(attempt, qmap)
    for qid in attempt.question_order or []:
        q = qmap.get(qid)
        if not q: continue
        a = answer_map.get(qid)
        order = option_orders.get(str(qid)) or option_orders.get(qid) or []

        
        displayed_correct = None
        if q.correct_key and order and q.options:
            for new_idx, old_idx in enumerate(order):
                if old_idx < len(q.options) and q.options[old_idx].get("key") == q.correct_key:
                    displayed_correct = INDEX_TO_KEY.get(new_idx)
                    break
        
        correct_keys_displayed = None
        if q.type == "multi_choice" and q.correct_keys and order and q.options:
            correct_set = set(q.correct_keys)
            correct_keys_displayed = [
                INDEX_TO_KEY.get(new_idx)
                for new_idx, old_idx in enumerate(order)
                if old_idx < len(q.options) and q.options[old_idx].get("key") in correct_set
            ]
        
        display_opts = None
        if q.options and order:
            display_opts = []
            for new_idx, old_idx in enumerate(order):
                if old_idx < len(q.options):
                    o = q.options[old_idx]
                    display_opts.append({
                        "displayed_key": INDEX_TO_KEY.get(new_idx),
                        "real_key": o.get("key"),
                        "text": o.get("text"),
                    })
        detail = {
            "question_id": qid,
            "section": q.section,
            "section_no": q.section_no,
            "type": q.type,
            "title": q.title,
            "title_image_url": q.title_image_url,
            "score": int(round(grading.question_score_for_attempt(db, attempt, qid))),
            "options_displayed": display_opts,
            "correct_key_real": q.correct_key,
            "correct_key_displayed": displayed_correct,
            "correct_keys_displayed": correct_keys_displayed,
            "reference_answer": q.reference_answer,
            "rubric_items": q.rubric_items,
            "your_answer_key": a.answer_key if a else None,
            "your_answer_text": a.answer_text if a else None,
            "your_answer_keys": a.answer_keys if a else None,
            "your_answer_blanks": a.answer_blanks if a else None,
            "is_correct": a.is_correct if a else None,
            "rule_score": a.rule_score if a else None,
            "manual_score": a.manual_score if a else None,
            "reviewer_comment": a.reviewer_comment if a else None,
            "ai_score": a.ai_score if a else None,
            "ai_feedback": a.ai_feedback if a else None,
            "ai_detail": a.ai_detail if a else None,
            "ai_status": a.ai_status if a else None,
        }
        
        
        if q.type == "multi_choice":
            miss = grading.question_miss_score_for_attempt(db, attempt, qid)
            detail["miss_score"] = int(round(miss)) if miss is not None else None
        details.append(detail)

    return {
        "id": attempt.id,
        "paper_id": attempt.paper_id,
        "paper_name": _paper_name_for_attempt(db, attempt),
        "candidate_name": attempt.candidate_name,
        "candidate_phone": attempt.candidate_phone,
        "started_at": attempt.started_at,
        "submitted_at": attempt.submitted_at,
        "duration_seconds": attempt.duration_seconds,
        "score_objective": attempt.score_objective,
        "score_subjective": attempt.score_subjective,
        "score_total": attempt.score_total,
        "status": attempt.status,
        "ip": attempt.ip,
        "user_agent": attempt.user_agent,
        "cheating_count": int(attempt.cheating_count or 0),
        "is_cheating": bool(attempt.is_cheating or False),
        "cheating_at": attempt.cheating_at,
        "section_labels": section_labels,
        "section_order": section_order,
        "details": details,
        "grade_events": [
            {
                "id": event.id,
                "answer_id": event.answer_id,
                "question_id": event.question_id,
                "actor_id": event.actor_id,
                "source": event.source,
                "score": event.score,
                "comment": event.comment,
                "detail": _safe_grade_event_detail(event.detail),
                "created_at": event.created_at,
            }
            for event in grade_events
        ],
    }


@router.post("/attempts/{aid}/ai-grade", status_code=202)
def ai_grade_attempt(aid: int, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """将该卷所有可重试的 AI 题幂等地加入后台判分队列。"""
    attempt = db.query(ExamAttempt).filter(ExamAttempt.id == aid).first()
    if not attempt:
        raise HTTPException(404, "记录不存在")
    if attempt.status == "in_progress":
        raise HTTPException(400, "考生还没交卷")
    from exam import grading
    qmap = snapshots.question_map_for_attempt(db, attempt)
    queued = 0
    already_pending = 0
    for answer in grading.canonical_answer_map(attempt, qmap).values():
        question = qmap.get(answer.question_id)
        if not question or question.type not in scoring.AI_TYPES:
            continue
        if answer.manual_score is not None:
            continue
        if answer.ai_status == "pending":
            already_pending += 1
        elif answer.ai_status in ("failed", None):
            answer.ai_status = "pending"
            answer.ai_attempts = 0
            answer.ai_feedback = None
            queued += 1
    db.commit()
    return {"queued": queued, "already_pending": already_pending, "status": attempt.status}


@router.post("/attempts/{aid}/grade")
def grade_attempt(
    aid: int,
    payload: List[AdminGradeItem],
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """人工评分 —— AI 判分结果的可选覆盖(不再是唯一判分来源)。

    subjective/fill_blank 均可覆盖;manual_score 会被 clamp 到该题快照分值上限,
    随后统一走 grading.recompute_grading_state 汇总；scheduler 判分批次收尾也
    复用该汇总逻辑，避免人工/AI 两套加总逻辑打架。
    """
    from exam import grading, scoring

    attempt = db.query(ExamAttempt).filter(ExamAttempt.id == aid).first()
    if not attempt:
        raise HTTPException(404, "记录不存在")
    if attempt.status == "in_progress":
        raise HTTPException(400, "考生还没交卷,无法判分")

    qmap = snapshots.question_map_for_attempt(db, attempt)
    answer_map = grading.canonical_answer_map(attempt, qmap)

    for item in payload:
        q = qmap.get(item.question_id)
        if not q or q.type not in scoring.AI_TYPES:
            continue
        score = max(0, item.manual_score)
        cap = int(round(grading.question_score_for_attempt(db, attempt, q.id)))
        score = min(score, cap)
        a = answer_map.get(item.question_id)
        if not a:
            a = ExamAnswer(question_id=item.question_id)
            attempt.answers.append(a)
            answer_map[item.question_id] = a
        a.manual_score = score
        a.reviewer_comment = item.reviewer_comment
        grading.record_grade_event(
            db,
            a,
            source="manual",
            score=score,
            comment=item.reviewer_comment,
            detail={"question_score": cap},
            actor_id=current_user.id,
        )

    attempt.graded_by = current_user.id
    db.commit()

    grading.recompute_grading_state(db, attempt)
    db.commit()
    db.refresh(attempt)
    return {
        "success": True,
        "score_subjective": attempt.score_subjective,
        "score_total": attempt.score_total,
        "status": attempt.status,
    }


@router.delete("/attempts/{aid}")
def delete_attempt(
    aid: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    attempt = db.query(ExamAttempt).filter(ExamAttempt.id == aid).first()
    if not attempt:
        raise HTTPException(404, "记录不存在")
    db.delete(attempt)
    db.commit()
    return {"success": True}




def _build_config_out(db: Session, paper: ExamPaper) -> ExamConfigOut:
    psc = dict(paper.per_section_count or {})
    rules = list(paper.draw_rules or [])
    total_q = sum(int(rule.get("count") or 0) for rule in rules) if rules else sum(psc.values())
    spq = round(paper.total_score / total_q, 2) if total_q else 0.0
    pool: dict[str, int] = {}
    rows = db.query(ExamQuestion.section).filter(
        ExamQuestion.active == True,               # noqa: E712
        ExamQuestion.paper_id == paper.id,
    ).all()
    for (sec,) in rows:
        pool[sec] = pool.get(sec, 0) + 1
    return ExamConfigOut(
        duration_minutes=paper.duration_minutes, per_section_count=psc,
        total_score=paper.total_score, total_questions=total_q,
        score_per_question=spq, pool_by_section=pool, draw_rules=rules,
    )


@router.get("/config", response_model=ExamConfigOut)
def get_exam_config(paper_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    paper = db.query(ExamPaper).filter(ExamPaper.id == paper_id).first()
    if not paper:
        raise HTTPException(404, "试卷不存在")
    return _build_config_out(db, paper)


@router.put("/config", response_model=ExamConfigOut)
def update_exam_config(paper_id: int, payload: ExamConfigUpdate, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    paper = _get_paper_or_404(db, paper_id, for_update=True)
    if payload.duration_minutes is not None:
        paper.duration_minutes = payload.duration_minutes
    if payload.per_section_count is not None:
        paper.per_section_count = _normalize_per_section_count(db, paper.id, payload.per_section_count)
    if payload.draw_rules is not None:
        paper.draw_rules = _normalize_draw_rules(db, paper.id, payload.draw_rules)
    if payload.total_score is not None and not paper.draw_rules:
        paper.total_score = payload.total_score
    if paper.draw_rules:
        paper.total_score = sum(rule["score"] * rule["count"] for rule in paper.draw_rules)
    if paper.pass_score is not None and paper.pass_score > paper.total_score:
        paper.pass_score = paper.total_score
    if payload.draw_rules is not None:
        try:
            db.flush()
            papers_svc.validate_paper_draw_rule_capacity(db, paper.id)
        except ValueError as exc:
            db.rollback()
            raise HTTPException(400, str(exc))
    db.commit(); db.refresh(paper)
    return _build_config_out(db, paper)








def _section_question_counts(db: Session, paper_id: int) -> dict[str, tuple[int, int]]:
    """各 section key 下的 (active 题数, 全部题数)。"""
    out: dict[str, tuple[int, int]] = {}
    rows = db.query(ExamQuestion.section, ExamQuestion.active).filter(
        ExamQuestion.paper_id == paper_id,
    ).all()
    for sec, active in rows:
        active_count, total_count = out.get(sec, (0, 0))
        out[sec] = (active_count + int(bool(active)), total_count + 1)
    return out


def _to_section_out(
    row: ExamSection, counts: dict[str, tuple[int, int]]
) -> ExamSectionOut:
    active_count, total_count = counts.get(row.key, (0, 0))
    return ExamSectionOut(
        id=row.id,
        paper_id=row.paper_id,
        key=row.key,
        label=row.label,
        sort_order=row.sort_order,
        active=row.active,
        question_count=active_count,
        total_question_count=total_count,
    )


@router.post("/sections/merge", response_model=ExamSectionMergeOut)
def merge_sections_endpoint(
    payload: ExamSectionMergeRequest,
    paper_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    section_ids = list(dict.fromkeys(payload.section_ids))
    if len(section_ids) < 2:
        raise HTTPException(400, "请至少选择两个不同题组")
    label = payload.label.strip()
    if not label:
        raise HTTPException(400, "合并后的题组名称不能为空")

    
    paper = _get_paper_or_404(db, paper_id, for_update=True)
    sections = db.query(ExamSection).filter(
        ExamSection.paper_id == paper_id,
        ExamSection.id.in_(section_ids),
    ).all()
    if len(sections) != len(section_ids):
        raise HTTPException(404, "题组不存在或不属于当前试卷")
    try:
        result = section_merge.merge_sections(
            db,
            paper=paper,
            sections=sections,
            label=label,
        )
        db.refresh(result.section)
        counts = _section_question_counts(db, paper_id)
        out = ExamSectionMergeOut(
            section=_to_section_out(result.section, counts),
            moved_question_count=result.moved_question_count,
            merged_rule_count=result.merged_rule_count,
        )
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc
    except Exception:
        db.rollback()
        raise
    return out


@router.get("/sections", response_model=List[ExamSectionOut])
def list_sections(
    paper_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """题库分组列表 — 按 sort_order 升序,同序按 id。"""
    _get_paper_or_404(db, paper_id)
    rows = (
        db.query(ExamSection)
        .filter(ExamSection.paper_id == paper_id)
        .order_by(ExamSection.sort_order, ExamSection.id)
        .all()
    )
    counts = _section_question_counts(db, paper_id)
    return [_to_section_out(r, counts) for r in rows]


@router.post("/sections", response_model=ExamSectionOut)
def create_section(
    payload: ExamSectionCreate,
    paper_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """新建分组 — 后端自动生成 `s_<short uuid>` 作 key。"""
    _get_paper_or_404(db, paper_id)
    label = payload.label.strip()
    if not label:
        raise HTTPException(400, "分组名不能为空")
    
    
    key = f"s_{uuid.uuid4().hex[:8]}"
    if db.query(ExamSection).filter(ExamSection.key == key).first():
        key = f"s_{uuid.uuid4().hex[:8]}"  

    
    if payload.sort_order is None:
        max_order = db.query(ExamSection).filter(
            ExamSection.paper_id == paper_id
        ).order_by(ExamSection.sort_order.desc()).first()
        sort_order = (max_order.sort_order + 10) if max_order else 10
    else:
        sort_order = int(payload.sort_order)

    row = ExamSection(
        paper_id=paper_id,
        key=key,
        label=label,
        sort_order=sort_order,
        active=True,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _to_section_out(row, _section_question_counts(db, paper_id))


@router.put("/sections/{sid}", response_model=ExamSectionOut)
def update_section(
    sid: int,
    payload: ExamSectionUpdate,
    paper_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """改 label / sort_order / active。key 不可改 — 改了会把所有题目挂空。"""
    row = db.query(ExamSection).filter(
        ExamSection.id == sid,
        ExamSection.paper_id == paper_id,
    ).first()
    if not row:
        raise HTTPException(404, "分组不存在")
    data = payload.dict(exclude_unset=True)
    if "label" in data:
        label = (data["label"] or "").strip()
        if not label:
            raise HTTPException(400, "分组名不能为空")
        row.label = label
    if "sort_order" in data and data["sort_order"] is not None:
        row.sort_order = int(data["sort_order"])
    if "active" in data and data["active"] is not None:
        if not data["active"]:
            paper = _get_paper_or_404(db, paper_id)
            if any(rule.get("section") == row.key for rule in (paper.draw_rules or [])):
                raise HTTPException(400, "该分组仍被抽题规则引用，请先删除对应规则")
        row.active = bool(data["active"])
    db.commit()
    db.refresh(row)
    return _to_section_out(row, _section_question_counts(db, paper_id))


@router.delete("/sections/{sid}")
def delete_section(
    sid: int,
    paper_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """删分组 — 强约束:该分组下仍有任何题目(active or inactive)时拒绝。"""
    row = db.query(ExamSection).filter(
        ExamSection.id == sid,
        ExamSection.paper_id == paper_id,
    ).first()
    if not row:
        raise HTTPException(404, "分组不存在")
    used = db.query(ExamQuestion).filter(
        ExamQuestion.paper_id == paper_id,
        ExamQuestion.section == row.key,
    ).count()
    if used > 0:
        raise HTTPException(
            400,
            f"该分组下还有 {used} 道题目,请先把题目删除或迁移到其他分组后再删此分组。",
        )
    
    paper = _get_paper_or_404(db, paper_id)
    if any(rule.get("section") == row.key for rule in (paper.draw_rules or [])):
        raise HTTPException(400, "该分组仍被抽题规则引用，请先删除对应规则")
    if paper.per_section_count and row.key in paper.per_section_count:
        psc = dict(paper.per_section_count)
        psc.pop(row.key, None)
        paper.per_section_count = psc
    db.delete(row)
    db.commit()
    return {"success": True}


@router.post("/sections/reorder", response_model=List[ExamSectionOut])
def reorder_sections(
    payload: ExamSectionReorder,
    paper_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """按提交的 ids 顺序重写 sort_order(10/20/30/...)。"""
    if not payload.ids:
        raise HTTPException(400, "ids 不能为空")
    _get_paper_or_404(db, paper_id)
    rows = db.query(ExamSection).filter(
        ExamSection.paper_id == paper_id,
        ExamSection.id.in_(payload.ids),
    ).all()
    by_id = {r.id: r for r in rows}
    missing = [i for i in payload.ids if i not in by_id]
    if missing:
        raise HTTPException(400, f"分组不存在: {missing}")
    for idx, sid in enumerate(payload.ids):
        by_id[sid].sort_order = (idx + 1) * 10
    db.commit()
    all_rows = (
        db.query(ExamSection)
        .filter(ExamSection.paper_id == paper_id)
        .order_by(ExamSection.sort_order, ExamSection.id)
        .all()
    )
    counts = _section_question_counts(db, paper_id)
    return [_to_section_out(r, counts) for r in all_rows]
