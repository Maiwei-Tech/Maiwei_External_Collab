"""把已生成的 Excel 私发给店铺运营。使用雅典娜应用身份。"""
from __future__ import annotations

import io
import json
import zlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import text

from config import config
from company_calendar.models import CompanyCalendarDay
from company_calendar.rules import is_workday
from feishu.client import get_client, _build_client

from .models import AmzDailySheetSettings



MAX_IM_BYTES = 25 * 1024 * 1024


def send_enabled(db, *, today: date | None = None) -> bool:
    
    settings = db.query(AmzDailySheetSettings.send_to_feishu,
                        AmzDailySheetSettings.send_on_rest_days).filter(
        AmzDailySheetSettings.id == 1).first()
    if settings is None:
        return False
    if settings.send_to_feishu:
        return True
    if not settings.send_on_rest_days:
        return False
    
    today = today or datetime.now(timezone(timedelta(hours=8))).date()
    day_type = db.query(CompanyCalendarDay.day_type).filter(
        CompanyCalendarDay.day == today).scalar()
    overrides = {today: day_type} if day_type is not None else {}
    return not is_workday(today, overrides)


def resolve_recipient(conn, shop_name: str, *, test_recipient_name: str = "") -> tuple[str, str]:
    """业务库当前 Merchandising → 有效飞书用户 ID；不拿组长或同名猜收件人。"""
    test_name = test_recipient_name.strip()
    if test_name:
        operator = test_name
    else:
        names = conn.execute(
            text("SELECT Merchandising FROM amz_shop_list WHERE Shop_Name = :shop"),
            {"shop": shop_name},
        ).scalars().all()
        operators = {str(name).strip() for name in names if str(name or "").strip()}
        if len(operators) != 1:
            raise ValueError(f"{shop_name} 查不到唯一的运营姓名")
        operator = operators.pop()
    uids = {
        str(uid).strip() for uid in conn.execute(
            text("SELECT `用户 ID` FROM user_ids "
                 "WHERE `姓名` = :name AND `账号状态` = '正常'"),
            {"name": operator},
        ).scalars()
        if uid and str(uid).strip()
    }
    if len(uids) != 1:
        raise ValueError(f"运营「{operator}」没有唯一的有效飞书账号")
    return operator, uids.pop()


def _check(response, action: str):
    if getattr(response, "code", None) != 0:
        raise RuntimeError(f"飞书{action}失败: {getattr(response, 'msg', '')} "
                           f"(code={getattr(response, 'code', '?')})")
    
    return getattr(response, "data", None)


def _send_message(client, uid: str, kind: str, content: dict, *, message_uuid=None) -> None:
    from lark_oapi.api.im.v1 import CreateMessageRequest, CreateMessageRequestBody

    body = (CreateMessageRequestBody.builder()
            .receive_id(uid).msg_type(kind)
            .content(json.dumps(content, ensure_ascii=False)))
    if message_uuid:
        body = body.uuid(message_uuid)
    body = body.build()
    request = (CreateMessageRequest.builder().receive_id_type("user_id")
               .request_body(body).build())
    _check(client.im.v1.message.create(request), "私信")


def _send_small(client, uid: str, path: Path, *, message_uuid=None) -> None:
    from lark_oapi.api.im.v1 import CreateFileRequest, CreateFileRequestBody

    with path.open("rb") as file:
        body = (CreateFileRequestBody.builder().file_type("stream")
                .file_name(path.name).file(file).build())
        key = _check(client.im.v1.file.create(
            CreateFileRequest.builder().request_body(body).build()
        ), "附件上传").file_key
    if not key:
        raise RuntimeError("飞书附件上传未返回 file_key")
    _send_message(client, uid, "file", {"file_key": key}, message_uuid=message_uuid)


def _send_large(client, uid: str, path: Path, size: int, *, message_uuid=None) -> None:
    from lark_oapi.api.drive.v1 import (
        BaseMember, BatchQueryMetaRequest, CreatePermissionMemberRequest,
        FileUploadInfo, MetaRequest, RequestDoc, UploadFinishFileRequest,
        UploadFinishFileRequestBody, UploadPartFileRequest, UploadPartFileRequestBody,
        UploadPrepareFileRequest,
    )

    folder = str((config.get("amz_daily_sheet") or {}).get("feishu_drive_folder_token") or "").strip()
    if not folder:
        raise RuntimeError("大文件发送需要先配置 amz_daily_sheet.feishu_drive_folder_token")

    info = (FileUploadInfo.builder().file_name(path.name).parent_type("explorer")
            .parent_node(folder).size(size).build())
    prep = _check(client.drive.v1.file.upload_prepare(
        UploadPrepareFileRequest.builder().request_body(info).build()
    ), "分片预上传")
    upload_id, block_size, block_num = prep.upload_id, prep.block_size, prep.block_num
    if not upload_id or not block_size or block_num != (size + block_size - 1) // block_size:
        raise RuntimeError("飞书返回了无效的分片策略")

    with path.open("rb") as file:
        for seq in range(block_num):
            chunk = file.read(block_size)
            if not chunk:
                raise RuntimeError("分片上传时文件提前结束")
            body = (UploadPartFileRequestBody.builder().upload_id(upload_id)
                    .seq(seq).size(len(chunk))
                    .checksum(str(zlib.adler32(chunk) & 0xFFFFFFFF))
                    .file(io.BytesIO(chunk)).build())
            _check(client.drive.v1.file.upload_part(
                UploadPartFileRequest.builder().request_body(body).build()
            ), f"第 {seq + 1} 片上传")

    finish = (UploadFinishFileRequestBody.builder().upload_id(upload_id)
              .block_num(block_num).build())
    token = _check(client.drive.v1.file.upload_finish(
        UploadFinishFileRequest.builder().request_body(finish).build()
    ), "分片完成").file_token
    if not token:
        raise RuntimeError("飞书分片完成未返回 file_token")

    member = (BaseMember.builder().member_type("userid").member_id(uid)
              .perm("view").build())
    _check(client.drive.v1.permission_member.create(
        CreatePermissionMemberRequest.builder().token(token).type("file")
        .need_notification(False).request_body(member).build()
    ), "文件授权")

    meta = (MetaRequest.builder()
            .request_docs([RequestDoc.builder().doc_token(token).doc_type("file").build()])
            .with_url(True).build())
    metas = _check(client.drive.v1.meta.batch_query(
        BatchQueryMetaRequest.builder().request_body(meta).build()
    ), "获取文件链接").metas or []
    url = next((row.url for row in metas if row.doc_token == token and row.url), None)
    if not url:
        raise RuntimeError("飞书已上传文件，但没有返回可分享的链接")
    _send_message(client, uid, "text", {"text": f"每日单量表：{path.name}\n{url}"}, message_uuid=message_uuid)


def send_file_to_recipient(recipient: tuple[str, str], path: Path, *, message_uuid: str) -> str:
    """队列已关闭业务连接，只向确认过的个人发送；单次 HTTP 请求设超时。"""
    operator, uid = recipient
    client = _build_client(timeout=60)  
    size = path.stat().st_size
    if size <= MAX_IM_BYTES:
        _send_small(client, uid, path, message_uuid=message_uuid)
    else:
        _send_large(client, uid, path, size, message_uuid=message_uuid)
    return operator


def send_generated_file(
    conn, shop_name: str, path: Path, *, test_recipient_name: str = ""
) -> str:
    """返回实际收件人姓名；上传/授权/发送任一步失败则抛错给跑批记录。"""
    operator, uid = resolve_recipient(conn, shop_name, test_recipient_name=test_recipient_name)
    size = path.stat().st_size
    client = get_client()  
    if size <= MAX_IM_BYTES:
        _send_small(client, uid, path)
    else:
        _send_large(client, uid, path, size)
    return operator
