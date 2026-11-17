"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

import requests
from sqlalchemy import text
from sqlalchemy.engine import Engine

from fba_inbound.feishu_comment import (
    WWW_BASE,
    FeishuCommentError,
    _check_feishu_ok,
    _tenant_token,
    post_comment,
)

TABLE = "fba_invoice_comment"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024
_TIMEOUT = 60

_NO_PROXY = {"http": None, "https": None}


def upload_xlsx(name: str, content: bytes) -> Dict[str, str]:
    """上传 .xlsx 给审批当附件,返回 `{code, url}`。url 12 小时过期,只够刚发出来时点开。

    与 `fba_inbound.feishu_comment.upload_attachment` 的唯一差别:files 传三元组显式带 MIME。
    """
    if len(content) > _MAX_ATTACHMENT_BYTES:
        raise FeishuCommentError("发票文件超过飞书 50MB 上限")
    token = _tenant_token()
    try:
        res = requests.post(
            f"{WWW_BASE}/file/upload",
            headers={"Authorization": f"Bearer {token}"},
            data={"name": name, "type": "attachment"},
            files={"content": (name, content, XLSX_MIME)},
            timeout=_TIMEOUT,
            proxies=_NO_PROXY,
        )
        res.raise_for_status()
        body = res.json()
    except (requests.RequestException, ValueError) as error:
        raise FeishuCommentError(f"上传发票附件失败：{error}") from None
    _check_feishu_ok(body, "上传发票附件")
    data = body.get("data") or {}
    
    return {"code": str(data.get("code") or ""), "url": str(data.get("url") or "").replace("\\u0026", "&")}


def build_invoice_comment_text(invoice: Mapping[str, Any], vendor_display: str, filename: str, *, automated: bool = False) -> str:
    """审批里会看到的那段话。

    ★ 与箱标评论分开写:箱标那条是给审批人看货件号和目的仓的,发票这条要说的是服务商、
      文件名,以及**有没有需要人工补的格子** —— 缺 HS 编码 / 缺图的行数直接摆出来,
      不然运营要打开表一行行找。
    """
    lines = [
        "服务商发票已生成",
        f"店铺：{invoice.get('shop_name')}",
        f"服务商：{vendor_display}",
        f"文件：{filename}",
    ]
    gaps = []
    if int(invoice.get("missing_hs") or 0):
        gaps.append(f"{invoice['missing_hs']} 行缺海关编码")
    if int(invoice.get("missing_images") or 0):
        gaps.append(f"{invoice['missing_images']} 行缺产品图")
    lines.append("需人工补填：" + "、".join(gaps) if gaps else "已按现有资料生成，请核对发票内容")
    lines.append("(请以运营核对修改后重新上传的版本为准)")
    return "\n".join(lines)


def existing(engine: Engine, instance_code: str, file_sha256: str) -> Optional[Dict[str, Any]]:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                f"SELECT id, invoice_run_id, comment_id, posted_at FROM {TABLE}"
                " WHERE instance_code = :ic AND file_sha256 = :sha"
            ),
            {"ic": instance_code, "sha": file_sha256},
        ).mappings().first()
    return dict(row) if row else None


def post_invoice_comment(
    engine: Engine,
    invoice: Mapping[str, Any],
    *,
    vendor_display: str,
    filename: str,
    content: bytes,
    expected_attempt: Optional[int] = None,
) -> Dict[str, Any]:
    """贴发票到审批。同一份内容已经贴过就直接返回,不重复发。

    在线恢复传 expected_attempt，在上传前后确认当前文件仍属于同一生成尝试。
    返回 `{posted, comment_id, note}`。`posted=False` 表示这次没有真的发出去。
    """
    from fba_automation.guard import assert_manual_allowed
    assert_manual_allowed(engine, invoice_id=invoice.get("id"), run_id=invoice.get("run_id"),
                          shop=invoice.get("shop_name"), fingerprint=invoice.get("plan_fingerprint"))
    instance_code = str(invoice.get("instance_code") or "")
    digest = str(invoice.get("file_sha256") or "")
    if not instance_code:
        raise FeishuCommentError("这条发票记录没有飞书审批实例号,无法发送评论")
    if not digest:
        raise FeishuCommentError("这条发票记录还没有文件指纹,发票可能还没生成完")

    def assert_expected():
        if expected_attempt is None:
            return
        with engine.connect() as conn:
            current = conn.execute(text(
                "SELECT status, attempt_count, file_sha256 FROM fba_invoice_run WHERE id=:id"),
                {"id": invoice.get("id")}).mappings().first()
        if (not current or current["status"] != "DONE" or current["attempt_count"] != expected_attempt
                or current["file_sha256"] != digest):
            raise FeishuCommentError("发票生成尝试已变更，停止发送旧版本审批评论")

    assert_expected()
    already = existing(engine, instance_code, digest)
    if already:
        return {
            "posted": False,
            "comment_id": already["comment_id"],
            "note": "这份发票已经贴到这张审批了,没有重复发送。",
        }

    from fba_automation.delivery import send
    from fba_automation.guard import assert_actor

    from fba_automation.guard import current_job
    body = build_invoice_comment_text(invoice, vendor_display, filename, automated=bool(current_job()))

    def submit(marker):
        assert_expected()
        uploaded = upload_xlsx(filename, content)
        assert_actor(engine)
        assert_expected()
        return post_comment(
            instance_code, body + ("\n" + marker if marker else ""),
            files=[{"url": uploaded["url"], "file_size": str(len(content)),
                    "title": filename, "type": "attachment"}],
        )

    comment_id, posted = send(engine, instance_code, "invoice", digest, submit)
    with engine.begin() as conn:
        conn.execute(
            text(
                f"INSERT INTO {TABLE} (invoice_run_id, instance_code, file_sha256, comment_id, comment_text, posted_at)"
                " VALUES (:rid, :ic, :sha, :cid, :body, NOW(6))"
                " ON DUPLICATE KEY UPDATE comment_id = VALUES(comment_id)"
            ),
            {"rid": invoice.get("id"), "ic": instance_code, "sha": digest, "cid": comment_id, "body": body[:2000]},
        )
    return {"posted": posted, "comment_id": comment_id, "note": "发票已贴到飞书审批。"}
