"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence

import requests
from sqlalchemy import text
from sqlalchemy.engine import Engine

from config import config

from .approval import Approval, resolve_approval, store_matches
from .label_archive import FbaLabelError, resolve_label_path

log = logging.getLogger(__name__)

OPEN_BASE = "https://open.feishu.cn/open-apis"
WWW_BASE = "https://www.feishu.cn/approval/openapi/v2"
TABLE = "fba_feishu_comment"


_NO_PROXY = {"http": None, "https": None}
_TIMEOUT = 30


_MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024


TRANSPORT_LABELS = {"AIR": "空运", "TRUCK": "卡航", "SEA": "海运"}

_token_cache: Dict[str, Any] = {"token": "", "exp_at": 0.0}
_token_lock = threading.Lock()


class FeishuCommentError(RuntimeError):
    """审批写请求是否可能已被接收，供自动服务决定是否可以重试。"""

    def __init__(self, message: str, *, unknown: bool = False) -> None:
        super().__init__(message)
        self.unknown = unknown




_SCOPE_DENIED_CODE = 99991672

_SCOPE_HINT = (
    "门户的飞书应用还没有开通「审批」相关权限,发不了审批评论。\n"
    "需要在飞书开放平台给这个应用申请并开通以下任一权限:\n"
    "  · approval:approval:readonly(读审批)\n"
    "  · approval:instance.comment(发审批评论)\n"
    "开通后需要重新发布应用版本才会生效。这一步只能由飞书管理员操作。"
)


def _check_feishu_ok(body: Mapping[str, Any], what: str) -> None:
    """统一处理飞书返回的错误码,权限不足时换成能照做的话。"""
    code = body.get("code")
    if code in (0, "0"):
        return
    if code == _SCOPE_DENIED_CODE or str(code) == str(_SCOPE_DENIED_CODE):
        raise FeishuCommentError(_SCOPE_HINT)
    raise FeishuCommentError(f"{what}失败：{body.get('msg') or body}")


def _feishu_cfg() -> Dict[str, Any]:
    """读 FBA 专用飞书应用的凭证。三个值都从 env 注入(见 config.py 的 feishu_fba 段)。"""
    cfg = config.get("feishu_fba") or {}
    app_id = (cfg.get("app_id") or "").strip()
    app_secret = (cfg.get("app_secret") or "").strip()
    open_id = (cfg.get("bot_open_id") or "").strip()
    missing = [
        name
        for name, value in (
            ("FEISHU_APP_ID_FBA", app_id),
            ("FEISHU_APP_SECRET_FBA", app_secret),
            ("FEISHU_BOT_OPEN_ID_FBA", open_id),
        )
        if not value
    ]
    if missing:
        raise FeishuCommentError(
            "FBA 专用飞书应用未配置,发不了审批评论。缺:" + "、".join(missing) + "。"
            "这三个值在 backend/.env.local 里配(该文件不入库)。"
        )
    return {"app_id": app_id, "app_secret": app_secret, "bot_open_id": open_id}


def bot_open_id() -> str:
    return _feishu_cfg()["bot_open_id"]


def _tenant_token() -> str:
    """tenant_access_token,2h TTL,提前 5 分钟刷。

    ★ 用**主** `feishu` 应用,不是 `listing.feishu` —— 审批相关的权限在主应用上。
    """
    now = time.time()
    if _token_cache["token"] and _token_cache["exp_at"] - now > 60:
        return _token_cache["token"]
    with _token_lock:
        if _token_cache["token"] and _token_cache["exp_at"] - time.time() > 60:
            return _token_cache["token"]
        cfg = _feishu_cfg()
        try:
            res = requests.post(
                f"{OPEN_BASE}/auth/v3/tenant_access_token/internal",
                json={"app_id": cfg["app_id"], "app_secret": cfg["app_secret"]},
                timeout=_TIMEOUT,
                proxies=_NO_PROXY,
            )
            res.raise_for_status()
            data = res.json()
        except (requests.RequestException, ValueError) as error:
            raise FeishuCommentError(f"获取飞书访问令牌失败：{error}") from None
        if data.get("code") != 0:
            raise FeishuCommentError(f"获取飞书访问令牌失败：{data.get('msg') or data}")
        _token_cache["token"] = data["tenant_access_token"]
        _token_cache["exp_at"] = time.time() + int(data.get("expire", 7200)) - 300
        return _token_cache["token"]


def upload_attachment(name: str, content: bytes) -> Dict[str, str]:
    """上传附件给审批用。返回 `{code, url}`。

    ★ 返回的 url **12 小时后过期**,只够这条评论刚发出来时点开。
    """
    if len(content) > _MAX_ATTACHMENT_BYTES:
        raise FeishuCommentError("附件超过飞书 50MB 上限")
    token = _tenant_token()
    try:
        res = requests.post(
            f"{WWW_BASE}/file/upload",
            headers={"Authorization": f"Bearer {token}"},
            data={"name": name, "type": "attachment"},
            files={"content": (name, content)},
            timeout=_TIMEOUT,
            proxies=_NO_PROXY,
        )
        res.raise_for_status()
        body = res.json()
    except (requests.RequestException, ValueError) as error:
        raise FeishuCommentError(f"上传审批附件失败：{error}") from None
    _check_feishu_ok(body, "上传审批附件")
    data = body.get("data") or {}
    
    url = str(data.get("url") or "").replace("\\u0026", "&")
    return {"code": str(data.get("code") or ""), "url": url}


def post_comment(
    instance_code: str,
    text_body: str,
    *,
    author_open_id: Optional[str] = None,
    files: Sequence[Mapping[str, Any]] = (),
) -> str:
    """在审批实例下加一条评论,返回 comment_id。

    ★ 飞书没有「纯应用身份」的评论作者:这个接口必须带一个 user_id。
      传机器人自己的 open_id,评论就显示成应用的名字和头像 —— 这正是要的效果。
    """
    token = _tenant_token()
    author = author_open_id or bot_open_id()
    
    payload: Dict[str, Any] = {"text": text_body}
    if files:
        payload["files"] = [dict(item) for item in files]
    try:
        res = requests.post(
            f"{OPEN_BASE}/approval/v4/instances/{instance_code}/comments",
            headers={"Authorization": f"Bearer {token}"},
            params={"user_id_type": "open_id", "user_id": author},
            json={"content": json.dumps(payload, ensure_ascii=False)},
            timeout=_TIMEOUT,
            proxies=_NO_PROXY,
        )
        res.raise_for_status()
        body = res.json()
    except (requests.RequestException, ValueError) as error:
        response = getattr(error, "response", None)
        status = getattr(response, "status_code", None)
        unknown = not (status is not None and 400 <= status < 500)
        raise FeishuCommentError(
            "发送审批评论响应不明，请先核实" if unknown else "飞书拒绝发送审批评论",
            unknown=unknown,
        ) from None
    _check_feishu_ok(body, "发送审批评论")
    comment_id = ((body.get("data") or {}).get("comment_id")) or ""
    if not isinstance(comment_id, str) or not comment_id:
        raise FeishuCommentError("飞书返回的评论缺少 comment_id，需要核实", unknown=True)
    return comment_id


def build_comment_text(run: Mapping[str, Any]) -> str:
    """审批里会看到的那段话。

    ★ 刻意**不放入仓计划号**:那个号对看审批的人没有意义,他们要的是货件号和目的仓。
    """
    shipments = "、".join(run.get("shipment_confirmation_ids") or []) or "—"
    warehouses = "、".join(run.get("destination_warehouse_ids") or []) or "—"
    kind = run.get("transport_kind") or ""
    transport = TRANSPORT_LABELS.get(kind, kind or "—")
    return (
        "FBA 货件已创建\n"
        f"店铺：{run.get('shop_name')}\n"
        f"货件号：{shipments}\n"
        f"仓库：{warehouses}\n"
        f"{run.get('total_actual_quantity')} 件 / {run.get('box_count')} 箱 / {transport}"
    )


def attachment_name(run: Mapping[str, Any]) -> str:
    """按货件号命名,几个附件才分得开。"""
    shipments = run.get("shipment_confirmation_ids") or []
    stem = shipments[0] if shipments else run.get("shop_name") or "FBA"
    return f"{stem}_箱标.pdf"


def _existing_comment(
    engine: Engine, instance_code: str, digest: str
) -> Optional[Dict[str, Any]]:
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    f"SELECT id, run_id, serial_number, instance_code, comment_id,"
                    f" pdf_sha256, attached, comment_text, posted_at FROM {TABLE}"
                    " WHERE instance_code = :ic AND pdf_sha256 = :d"
                ),
                {"ic": instance_code, "d": digest},
            )
            .mappings()
            .first()
        )
    return dict(row) if row else None


def _read_label(run: Mapping[str, Any]) -> bytes:
    files = run.get("label_files") or []
    if not files:
        raise FbaLabelError(
            "这票货没有保存下来的箱标文件,无法发送。可以到 Seller Central 直接打印。"
        )
    return resolve_label_path(files[0]).read_bytes()


def preview_label_comment(
    engine: Engine, run: Mapping[str, Any], serial_number: str, username: str,
    *, as_admin: bool = False,
) -> Dict[str, Any]:
    """看看会发什么,不真发。校验归属、状态和附件都在这一步做完。

    ★ `as_admin=True` 只跳过「这张审批是不是你发起的」,其余校验(实例号、货件状态、
      附件在不在、有没有贴过)一条不少 —— 见 approval.py 顶部关于旁路边界的说明。
    """
    approval = resolve_approval(engine, serial_number, username, as_admin=as_admin)
    if not approval.instance_code:
        raise FeishuCommentError(
            f"审批 {approval.serial_number} 没有记录 instance_code,无法定位到飞书实例。"
        )
    if run.get("status") != "COMPLETED":
        raise FeishuCommentError(
            f"这票货当前状态是 {run.get('status')},只有创建成功的货件才能发送箱标。"
        )
    pdf = _read_label(run)
    digest = hashlib.sha256(pdf).hexdigest()
    existing = _existing_comment(engine, approval.instance_code, digest)
    return {
        "approval": approval,
        "instanceCode": approval.instance_code,
        "text": build_comment_text(run),
        "attachmentName": attachment_name(run),
        "pdfBytes": len(pdf),
        "pdfSha256": digest,
        "alreadyPosted": existing is not None,
        "postedAt": existing["posted_at"] if existing else None,
        "commentId": existing["comment_id"] if existing else None,
        "storeMatches": store_matches(approval, str(run.get("shop_name") or "")),
        "approvalIsLive": approval.is_live,
    }


def post_label_comment(
    engine: Engine,
    run: Mapping[str, Any],
    serial_number: str,
    username: str,
    *,
    allow_finished: bool = False,
    as_admin: bool = False,
    existing_only: bool = False,
) -> Dict[str, Any]:
    """把箱标贴到审批里。已经贴过同一份就直接返回上一次的,不重发。"""
    from fba_automation.guard import assert_manual_allowed
    assert_manual_allowed(engine, run_id=run.get("id"))
    info = preview_label_comment(engine, run, serial_number, username, as_admin=as_admin)
    approval: Approval = info["approval"]

    if not info["approvalIsLive"] and not allow_finished:
        raise FeishuCommentError(
            f"审批 {approval.serial_number} 当前状态是 {approval.status or '未知'}，"
            "不是进行中。确认要发到已结束的审批，请勾选“仍然发送”。"
        )
    if info["alreadyPosted"]:
        
        return {**info, "posted": False, "note": "这份箱标已经发过了,没有重复发送。"}
    if existing_only:
        raise FeishuCommentError("当前货件的箱标还未发到这张审批，请先发送箱标。")

    from fba_automation.delivery import send
    from fba_automation.guard import assert_actor

    pdf = _read_label(run)

    def submit(marker):
        uploaded = upload_attachment(info["attachmentName"], pdf)
        assert_actor(engine)
        body = info["text"] + ("\n" + marker if marker else "")
        return post_comment(
            approval.instance_code, body,
            files=[{"url": uploaded["url"], "file_size": str(len(pdf)),
                    "title": info["attachmentName"], "type": "attachment"}],
        )

    comment_id, posted = send(engine, approval.instance_code, "label", info["pdfSha256"], submit)

    with engine.begin() as conn:
        conn.execute(
            text(
                f"INSERT INTO {TABLE}"
                " (run_id, serial_number, instance_code, comment_id, pdf_sha256,"
                "  attached, comment_text, posted_at)"
                " VALUES (:rid, :sn, :ic, :cid, :d, 1, :txt, NOW(6))"
                " ON DUPLICATE KEY UPDATE comment_id = VALUES(comment_id)"
            ),
            {
                "rid": run["id"],
                "sn": approval.serial_number,
                "ic": approval.instance_code,
                "cid": comment_id,
                "d": info["pdfSha256"],
                "txt": info["text"][:2000],
            },
        )
    return {**info, "posted": posted, "commentId": comment_id,
            "note": "箱标已发到飞书审批。"}


def list_comments_for_run(engine: Engine, run_id: int, *, current_run: Optional[Mapping[str, Any]] = None) -> List[Dict[str, Any]]:
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    f"SELECT serial_number, instance_code, comment_id, posted_at, pdf_sha256"
                    f" FROM {TABLE} WHERE run_id = :rid ORDER BY posted_at DESC"
                ),
                {"rid": run_id},
            )
            .mappings()
            .all()
        )
    if current_run is not None:
        rows = [r for r in rows if r["serial_number"] == current_run.get("serial_number")]
        files = current_run.get("label_files") or []
        if not rows or not files:
            return []
        try:
            with resolve_label_path(files[0]).open("rb") as pdf:
                digest = hashlib.file_digest(pdf, "sha256").hexdigest()
        except (FbaLabelError, OSError):
            return []
        rows = [r for r in rows if r["pdf_sha256"] == digest]
    return [
        {
            "serialNumber": r["serial_number"],
            "commentId": r["comment_id"],
            "postedAt": r["posted_at"].isoformat(sep=" ", timespec="seconds"),
        }
        for r in rows
    ]
