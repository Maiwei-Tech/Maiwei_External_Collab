"""Frozen creation attempts in the existing Portal batch ledger, without ERP writes."""
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json
import logging

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from .tracking_models import CREATION_RECORD_SID as RECORD_SID, ShippingTrackBatch as Batch
from .tracking_store import _now


UNAVAILABLE = "制作记录暂不可用，本次仍可预览和下载，但未完成留档；请保留文件并联系管理员。"
log = logging.getLogger(__name__)


def ready(db):
    schema = inspect(db.get_bind())
    return schema.has_table(Batch.__tablename__) and {"creation_record", "draft_file"}.issubset(
        column["name"] for column in schema.get_columns(Batch.__tablename__))


def serialize(batch, *, detail=False):
    record = batch.creation_record
    items = batch.items
    result = {
        "id": batch.id, "owner_id": batch.owner_id, "creator_name": record["creator_name"],
        "source": record["source"], "operator": batch.operator, "plan_date": batch.plan_date.isoformat(),
        "created_at": batch.created_at.isoformat(), "updated_at": batch.updated_at.isoformat(),
        "status": record["status"], "error_message": record.get("error_message", ""),
        "quantity": sum(item["quantity"] for item in items),
        "sku_count": len({item["sku"] for item in items if item.get("sku")}), "item_count": len(items),
        "ticket_count": len(record.get("tickets", [])), "filename": record.get("filename", ""),
        "can_download": record["status"] == "completed", "preview_only": record["request"].get("preview_only", False),
        "requested_skus": record["request"].get("skus") or sorted({
            target["local_sku"] for target in record["request"].get("targets", [])}),
    }
    for plural, field in (("shops", "shop"), ("warehouses", "warehouse"), ("channels", "channel")):
        result[plural] = sorted({item[field] for item in items if item.get(field)})
    if detail:
        result.update(items=items, tickets=record.get("tickets", []), stage=record["stage"])
    return result


class Attempt:
    def __init__(self, db, user, payload, source, stage):
        self.db, self.batch, self.id, self.warning, self.replay = db, None, None, None, False
        self.stage, self.status = stage, None
        if payload.record_key is None:
            return  
        try:
            if not ready(db):
                self.warning = UNAVAILABLE
                return
            request = payload.model_dump(mode="json", exclude={"record_key"})
            fingerprint = sha256(json.dumps({"source": source, "request": request}, ensure_ascii=False,
                                           sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            key = str(payload.record_key)
            existing = db.query(Batch).filter(Batch.request_key == key).with_for_update().first()
            if existing is not None:
                if existing.owner_id != user.id or existing.sid != RECORD_SID:
                    raise HTTPException(404, "制作记录不存在或不在你的可见范围内")
                if existing.request_hash != fingerprint:
                    raise HTTPException(409, "制作请求内容已变化，请重新预览分票")
                self.batch, self.id = existing, existing.id
                self.status = existing.creation_record["status"]
                if self.status == "completed" or (self.status == "prepared" and stage == "preview"):
                    self.replay = True
                    return
                if self.status == "processing":
                    raise HTTPException(409, "本次制作尚未完成，请查看制作记录；如已中断，请重新预览")
                self._save(status="processing", stage=stage, error_message="")
                return
            now = _now()
            record = {"source": source, "stage": stage, "status": "processing", "request": request,
                      "creator_name": getattr(user, "full_name", None) or getattr(user, "username", None) or str(user.id),
                      "error_message": "", "tickets": []}
            
            
            items = [dict(choice, sku="", product_name="") for choice in request["selections"]]
            self.batch = Batch(name="发货计划制作", owner_id=user.id, operator=payload.operator,
                               sid=RECORD_SID, shop="", plan_date=payload.plan_date, request_key=key,
                               request_hash=fingerprint, items=items, creation_record=record,
                               created_at=now, updated_at=now, version=1,
                               audit=[{"action": "creation_started", "actor_id": user.id, "at": now.isoformat()}])
            db.add(self.batch)
            db.commit()
            self.id, self.status = self.batch.id, "processing"
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "制作请求正在处理，请查看制作记录或稍后重试") from None
        except SQLAlchemyError:
            self._unavailable()

    def _unavailable(self):
        self.db.rollback()
        self.batch, self.warning = None, UNAVAILABLE
        log.warning("shipping creation history storage unavailable", exc_info=True)

    def _save(self, **changes):
        if self.batch is None:
            return
        try:
            self.batch.creation_record = {**self.batch.creation_record, **changes}
            self.batch.updated_at = _now()
            self.db.commit()
            self.status = changes.get("status", self.status)
        except SQLAlchemyError:
            self._unavailable()

    @property
    def tickets(self):
        return deepcopy(self.batch.creation_record["tickets"])

    @property
    def file(self):
        return self.batch.draft_file

    @property
    def filename(self):
        return self.batch.creation_record["filename"]

    def complete(self, tickets, *, file=None, filename=""):
        if self.batch is None or self.replay:
            return
        self.capture(tickets)
        if file is not None:
            self.batch.draft_file = file
        self._save(status="completed" if file is not None else "prepared",
                   filename=filename, error_message="")

    def capture(self, tickets):
        if self.batch is None or self.replay:
            return
        
        frozen = jsonable_encoder(tickets)
        self.batch.items = [item for ticket in frozen for item in ticket["items"]]
        self.batch.creation_record = {**self.batch.creation_record, "tickets": frozen}

    def capture_selection(self, candidates, payload):
        if self.batch is None or self.replay:
            return
        indexed = {item["key"]: item for item in candidates}
        self.batch.items = [jsonable_encoder({"key": choice.key, "sku": "", "product_name": "", **indexed.get(choice.key, {}),
            "quantity": choice.quantity, "product_group": choice.product_group,
            "channel": choice.channel or payload.channel})
            for choice in payload.selections]

    def response_fields(self):
        return {"record_id": self.id, "record_status": self.status, "record_warning": self.warning}

    def headers(self):
        headers = {}
        if self.id is not None:
            headers["X-Shipping-Record-Id"] = str(self.id)
        if self.warning:
            headers["X-Shipping-Record-Warning"] = "unavailable"
        return headers


@contextmanager
def attempt(db, user, payload, source, stage):
    current = Attempt(db, user, payload, source, stage)
    try:
        yield current
    except Exception as error:
        
        
        message = error.detail if isinstance(error, HTTPException) and isinstance(error.detail, str) else "制作未完成，请重新预览后重试"
        if not current.replay:
            current._save(status="failed", error_message=message[:1000])
        if isinstance(error, HTTPException):
            error.headers = {**(error.headers or {}), **current.headers()}
        raise
