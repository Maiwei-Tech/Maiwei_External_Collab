"""Server-only Sonic ERP v1 adapter. No playback or account-management routes."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

import anyio
import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from jukebox import service
from jukebox.models import JukeboxRequest, utcnow


class Song(BaseModel):
    id: str
    source: Literal["qq", "netease", "library"]
    title: str
    artist: str
    album: str
    duration: float = Field(ge=0)
    playable: bool
    cover: str | None = None

    @field_validator("cover")
    @classmethod
    def public_cover(cls, value):
        if not value:
            return None
        try:
            url = urlsplit(value)
            host = url.hostname or ""
            if (url.scheme == "https" and not url.username and not url.password
                    and url.port in (None, 443)
                    and (host == "y.gtimg.cn" or host.endswith(".music.126.net"))):
                return value
        except ValueError:
            pass
        return None


class Owner(BaseModel):
    id: str
    name: str


class Entry(BaseModel):
    id: str
    song: Song
    requestedBy: Owner
    addedAt: float
    status: Literal["queued", "playing", "paused", "played", "skipped", "failed"]
    startedAt: float | None = None
    endedAt: float | None = None
    origin: Literal["fallback"] | None = None


class Playback(BaseModel):
    state: Literal["idle", "loading", "waiting", "playing", "paused", "error"]
    position: float
    duration: float


class Queue(BaseModel):
    revision: int
    roomName: str
    enabled: bool
    current: Entry | None
    items: list[Entry] = Field(max_length=100)
    history: list[Entry] = Field(max_length=50)
    playback: Playback
    queueMode: Literal["legacy", "one-seat"] = "legacy"


Revision = Annotated[int, Field(strict=True, ge=0, le=9007199254740991)]
EntryId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,160}$")]
SongId = Annotated[str, Field(pattern=r"^(qq:[A-Za-z0-9]{5,64}|netease:[1-9][0-9]{0,19})$")]


class LyricLine(BaseModel):
    time: float | None = Field(ge=0, le=86400, allow_inf_nan=False, strict=True)
    text: str = Field(max_length=2048, strict=True)
    translation: str | None = Field(default=None, max_length=2048, strict=True)


class Lyrics(BaseModel):
    songId: SongId
    source: Literal["qq", "netease", "library"]
    status: Literal["available", "unavailable"]
    synced: bool = Field(strict=True)
    lines: list[LyricLine] = Field(max_length=2000)


class UnchangedQueue(BaseModel):
    unchanged: Literal[True]
    revision: Revision
    playback: Playback
    queueMode: Literal["one-seat"]


class PersonalList(BaseModel):
    revision: Revision
    joined: bool = Field(strict=True)
    maxItems: Literal[10]
    seatEntryId: EntryId | None
    
    items: list[Entry] = Field(max_length=101)


class FallbackList(BaseModel):
    revision: Revision
    enabled: bool = Field(strict=True)
    maxItems: Literal[100]
    songs: list[Song] = Field(max_length=100)


class RevisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expectedRevision: Revision


class OrderBody(RevisionBody):
    entryIds: list[EntryId] = Field(max_length=101)

    @field_validator("entryIds")
    @classmethod
    def unique_ids(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("点歌顺序不能包含重复条目")
        return value


class EnrollmentBody(RevisionBody):
    joined: bool = Field(strict=True)


class FallbackBody(RevisionBody):
    enabled: bool = Field(strict=True)
    songIds: list[SongId] = Field(max_length=100)

    @field_validator("songIds")
    @classmethod
    def unique_ids(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("兜底歌单不能包含重复歌曲")
        return value


class Receipt(BaseModel):
    request: Entry
    replayed: bool
    idempotencyExpiresAt: float


class RequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    songId: str = Field(pattern=r"^(qq:[A-Za-z0-9]{5,64}|netease:[1-9][0-9]{0,19})$")
    requestKey: UUID


class Source(BaseModel):
    id: Literal["qq", "netease"]
    name: str
    connected: bool


class Sources(BaseModel):
    sources: list[Source] = Field(max_length=2)


class Songs(BaseModel):
    songs: list[Song] = Field(max_length=100)


@dataclass(frozen=True)
class Settings:
    base: str
    token: str = field(repr=False)


def enabled() -> bool:
    return bool(os.getenv("SONIC_API_BASE") or os.getenv("SONIC_API_TOKEN_FILE"))


def settings() -> Settings:
    base = os.getenv("SONIC_API_BASE", "").strip().rstrip("/")
    try:
        url = urlsplit(base)
        if (url.scheme not in {"http", "https"} or not url.hostname
                or url.username or url.password or url.query or url.fragment
                or url.path != "/api/erp/v1" or re.search(r"[\x00-\x20\x7f]", base)
                or (url.scheme == "http" and url.port != 18788)):
            raise ValueError()
        with Path(os.environ["SONIC_API_TOKEN_FILE"]).open(encoding="utf-8") as handle:
            token = handle.read(4097).strip()
        if not re.fullmatch(r"[\x21-\x7e]{32,512}", token):
            raise ValueError()
    except (OSError, KeyError, ValueError):
        raise HTTPException(503, "点歌服务配置不完整，请检查 SONIC_API_BASE 和服务端令牌文件") from None
    return Settings(base, token)


ERRORS = {
    "ROOM_DISABLED": "点歌台尚未开启，请联系音乐管理员",
    "VISITOR_LIMIT": "你已有 5 首待播歌曲，请等待播放后再点歌",
    "QUEUE_FULL": "待播队列已满，请稍后再试",
    "DUPLICATE_SONG": "不能连续点播同一首歌",
    "IDEMPOTENCY_CONFLICT": "本次请求编号已用于其他内容，请核对原点歌记录",
    "ENTRY_FORBIDDEN": "只能撤回自己点的待播歌曲",
    "ENTRY_NOT_FOUND": "歌曲已不在待播队列，请刷新查看",
    "CURRENT_ENTRY": "歌曲已开始播放，不能撤回",
    "TOO_MANY_REQUESTS": "点歌请求过于频繁，请稍后再试",
    "QQ_LOGIN_EXPIRED": "QQ 音乐登录已失效，请联系音乐管理员重新连接",
    "LIST_FULL": "我的点歌列表已达到 10 首，请删除或等待播放后再添加",
    "LIST_DUPLICATE": "这首歌已在你的点歌列表中",
    "LIST_CHANGED": "你的列表已发生变化，请刷新核对后重新操作",
    "INVALID_ORDER": "歌曲顺序无效或列表已变化，请刷新后重新排序",
    "SEAT_ACTION_REQUIRED": "请在我的点歌列表中换歌，或选择不点了退出排队",
    "FALLBACK_CHANGED": "兜底歌单已被更新，请刷新核对后重新操作",
    "FALLBACK_FULL": "兜底歌单最多保存 100 首歌曲",
    "FALLBACK_PREPARATION_TIMEOUT": "歌曲准备超时，本次未更新兜底歌单，请稍后重试",
    "ADMIN_REQUIRED": "只有管理员可以管理兜底歌单",
}


DEFINITE_REJECTIONS = {"ROOM_DISABLED", "VISITOR_LIMIT", "QUEUE_FULL", "DUPLICATE_SONG", "LIST_FULL", "LIST_DUPLICATE"}


class UpstreamError(HTTPException):
    def __init__(self, status, code, headers=None):
        super().__init__(status, ERRORS.get(code, "音乐服务暂时不可用，请联系管理员或稍后重试"), headers=headers)
        self.code = code


async def call(method: str, path: str, *, params=None, body=None, key=None):
    cfg = settings()
    headers = {"Authorization": "Bearer " + cfg.token, "Accept": "application/json"}
    if key:
        headers["Idempotency-Key"] = key
    try:
        with anyio.fail_after(20):
            
            client = service.shared_client()
            async with client.stream(method, cfg.base + path, headers=headers, params=params,
                                     json=body, timeout=15) as response:
                if 300 <= response.status_code < 400:
                    raise HTTPException(502, "点歌接口返回跳转，已停止转发，请检查服务地址")
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > 2 * 1024 * 1024:
                        raise HTTPException(502, "点歌接口响应超出大小限制")
                try:
                    data = json.loads(raw)
                    if not isinstance(data, dict):
                        raise ValueError()
                except (ValueError, UnicodeDecodeError):
                    raise HTTPException(502, "点歌接口返回格式异常，请稍后重试") from None
                if not 200 <= response.status_code < 300:
                    error = data.get("error")
                    code = error.get("code") if isinstance(error, dict) else None
                    code = code if isinstance(code, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", code) else "REMOTE_ERROR"
                    status = response.status_code
                    if status not in {400, 403, 404, 409, 422, 429} or code not in ERRORS:
                        status = 503 if status == 503 else 502
                    retry = response.headers.get("retry-after", "")
                    out = {"Retry-After": retry} if re.fullmatch(r"\d{1,6}", retry) else None
                    raise UpstreamError(status, code, headers=out)
                return data
    except (httpx.HTTPError, TimeoutError):
        raise HTTPException(502, "音乐服务连接超时或不可用；点歌结果可能尚未返回，重试将沿用原请求编号") from None


def validated(model, data):
    try:
        return model.model_validate(data).model_dump(mode="json")
    except ValidationError:
        raise HTTPException(502, "点歌接口返回格式异常，请稍后重试") from None


async def health():
    data = await call("GET", "/health")
    if data.get("status") != "ready" or data.get("apiVersion") != "v1":
        raise HTTPException(503, "音乐服务尚未就绪，请稍后重试")


async def lyrics(song_id: str):
    data = validated(Lyrics, await call("GET", "/lyrics", params={"songId": song_id}))
    times = [line["time"] for line in data["lines"]]
    if (data["songId"] != song_id or data["source"] != song_id.split(":", 1)[0]
            or (data["status"] == "unavailable" and (data["lines"] or data["synced"]))
            or (data["synced"] and (not times or any(time is None for time in times)
                                   or times != sorted(times)))):
        raise HTTPException(502, "歌词返回内容与当前歌曲不匹配，请稍后重试")
    
    if data["status"] == "unavailable":
        data["message"] = "这首歌暂无歌词，可能是纯音乐或来源尚未提供。"
    return data


async def queue(user_id: int, *, admin=False, after_revision=None):
    raw = await call("GET", "/queue", params={"afterRevision": after_revision} if after_revision is not None else None)
    if raw.get("unchanged") is True:
        data = validated(UnchangedQueue, raw)
        if admin or after_revision is None or data["revision"] != after_revision:
            raise HTTPException(502, "点歌接口返回了不匹配的队列版本，请刷新重试")
        return data
    data = validated(Queue, raw)
    for item in [data["current"], *data["items"], *data["history"]]:
        if not item:
            continue
        mine = item["requestedBy"]["id"] == f"erp:{user_id}"
        item["requestedByName"] = "匿名访客"
        item["requestedByType"] = ("fallback" if item["origin"] == "fallback" else
                                   "employee" if item["requestedBy"]["id"].startswith("erp:") else "guest")
        item["mine"] = mine
        item["canCancel"] = data["queueMode"] != "one-seat" and mine and item["status"] == "queued" and item in data["items"]
        if not admin:
            item.pop("requestedBy")
    if not admin:
        data["history"] = [item for item in data["history"] if item["mine"]]
    else:
        data["historyLimit"] = 50
    return data


async def personal_list(identity, *, method="POST", path="/personal-list/read", body=None):
    owner = employee(identity)
    data = validated(PersonalList, await call(method, path, body={**(body or {}), "employee": owner}))
    if any(item["requestedBy"]["id"] != f"erp:{owner['id']}" or item["origin"]
           for item in data["items"]):
        raise HTTPException(502, "个人列表返回的身份不匹配，已停止显示，请联系管理员核对")
    for item in data["items"]:
        item.pop("requestedBy")
        item["requestedByName"] = "匿名访客"
        item["requestedByType"] = "employee"
        item["mine"] = True
        item["canCancel"] = item["status"] == "queued"
    return data


async def fallback_list(identity, *, body=None):
    owner = {**employee(identity), "isAdmin": True}
    return validated(FallbackList, await call("PUT" if body is not None else "POST",
                     "/fallback" if body is not None else "/fallback/read",
                     body={**(body or {}), "employee": owner}))


def employee(identity):
    user_id, name = identity
    name = name.strip()
    if not name or len(name.encode("utf-16-le")) // 2 > 60 or re.search(r"[\x00-\x1f\x7f]", name):
        raise HTTPException(422, "员工姓名需为 1 至 60 字且不含控制字符，请联系管理员核对账号资料")
    return {"id": str(user_id), "name": name}


def prepare_request(db: Session, identity, body: RequestBody):
    owner = employee(identity)
    user_id, _ = identity
    key = str(body.requestKey)
    try:
        def find():
            return db.query(JukeboxRequest).filter_by(user_id=user_id, request_key=key).with_for_update().first()

        order = find()
        if order is None:
            order = JukeboxRequest(user_id=user_id, request_key=key, employee_name=owner["name"], song_id=body.songId)
            db.add(order)
            try:
                db.flush()
            except IntegrityError:
                db.rollback()
                order = find()
                if order is None:
                    raise
        if order.song_id != body.songId:
            raise HTTPException(409, ERRORS["IDEMPOTENCY_CONFLICT"])
        if order.rejected_code:
            raise HTTPException(409, "上次点歌已明确被拒绝，本次未重新入队；可再次点歌发起新请求", headers={"X-Jukebox-Reset-Key": "1"})
        if order.receipt:
            return order.id, {**order.receipt, "replayed": True}, None
        
        if utcnow() - order.created_at >= timedelta(days=6):
            raise HTTPException(409, "原点歌请求已超出安全重试期限，请先由管理员核对结果，不会自动重新入队")
        payload = {"songId": order.song_id, "employee": {"id": str(user_id), "name": order.employee_name}}
        order_id = order.id
        order.attempt_count += 1
        db.commit()
        return order_id, None, payload
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "点歌记录无法保存，请联系管理员检查发布迁移与数据库；本次未向音箱服务发送点歌") from None
    finally:
        db.close()


def save_receipt(db: Session, order_id, receipt):
    try:
        db.query(JukeboxRequest).filter_by(id=order_id).update({"receipt": receipt})
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "点歌已受理但回执保存失败，请使用原请求编号重试确认") from None
    finally:
        db.close()


def record_rejection(db: Session, order_id, code):
    try:
        
        changed = db.query(JukeboxRequest).filter(
            JukeboxRequest.id == order_id, JukeboxRequest.attempt_count == 1,
            JukeboxRequest.receipt.is_(None),
        ).update({"rejected_code": code})
        db.commit()
        return changed == 1
    except SQLAlchemyError:
        db.rollback()
        return False
    finally:
        db.close()
