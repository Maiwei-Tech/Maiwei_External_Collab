"""Read-only arrival exception annotations, kept outside stock/plan calculations."""
from datetime import datetime, timezone
import logging
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, Field

from . import arrival_compensation_source as source

log = logging.getLogger(__name__)
SyncStatus = Literal["ready", "stale", "never", "unavailable"]


class ArrivalCompensationIdentity(BaseModel):
    sid: str
    asin: str
    seller_sku: str
    local_sku: str | None
    shop: str | None
    operator: str | None


class ArrivalCompensationSource(BaseModel):
    name: str | None = "签收来货异常镜像"
    checkedAt: str | None = None


class ExceptionSourceState(BaseModel):
    source_id: int
    source_name: str
    status: SyncStatus
    synced_at: str | None
    revision: int


class ExceptionSync(BaseModel):
    status: SyncStatus
    synced_at: str | None
    revision: int
    sources: list[ExceptionSourceState]


class PurchaseEvidence(BaseModel):
    status: Literal["complete", "pending", "unavailable"]
    signedPurchaseOrders: list[str] = Field(default_factory=list)
    syncedAt: str | None = None
    note: str


class ArrivalExceptionRecord(BaseModel):
    source_id: int
    source_name: str
    source_row: int
    sku: str
    combo_sku: str
    purchase_order: str
    bad_quantity: int | None
    quantity_status: str
    quantity_scope: str
    merged_bad_quantity: int | None
    quantity_range: str
    detail: str
    handling_result: str
    handling_date: str
    replenishment: str
    source_url: str
    kind: Literal["matched", "needs_review"]
    scope: Literal["product", "component", "reference"]


class SourceSummary(BaseModel):
    source_id: int
    source_name: str
    registeredBadQuantity: int | None
    numericRowCount: int
    reviewRowCount: int


class ArrivalCompensationReport(BaseModel):
    status: SyncStatus
    identity: ArrivalCompensationIdentity
    source: ArrivalCompensationSource
    exceptionSync: ExceptionSync
    purchaseEvidence: PurchaseEvidence
    matchStatus: Literal["matched", "none", "pending"]
    adjustmentQuantity: None = None
    includedInAvailable: Literal[False] = False
    records: list[ArrivalExceptionRecord] | None
    sourceSummaries: list[SourceSummary]
    note: str = "来货异常仅作标注，不扣减库存、签收量或采购／发货计划数量；不同来源与子件数量分别核对"


def safe_link(value, source_id, source_row):
    """Only the documented HTTPS sheet URLs can leave this endpoint."""
    if not isinstance(value, str) or any(ord(char) < 32 or ord(char) == 127 for char in value) or "\\" in value or "#" in value:
        return ""
    try:
        url = urlsplit(value)
        _, token, sheet = source.SOURCES[source_id]
        query = parse_qs(url.query, keep_blank_values=True)
        return value if (url.scheme == "https" and url.hostname == "ocn8fa9lymm6.feishu.cn"
            and not url.username and not url.password and url.port is None
            and not url.fragment and url.path == f"/sheets/{token}"
            and set(query) == {"sheet", "range"} and query.get("sheet") == [sheet]
            and query.get("range") == [f"A{source_row}:V{source_row}"]) else ""
    except (ValueError, KeyError):
        return ""


def sync_summary(states):
    usable = [row for row in states if row["status"] in {"ready", "stale"} and row["synced_at"]]
    status = "ready" if all(row["status"] == "ready" for row in states) else (
        "stale" if usable else "never" if all(row["status"] == "never" for row in states) else "unavailable")
    return {"status": status, "synced_at": min((row["synced_at"] for row in usable), default=None),
            "revision": sum(row["revision"] for row in states), "sources": states}


def annotate_records(records, scope, signed):
    parent = scope["sku"]
    skus = {parent} | {row["sku"] for row in scope["rows"]}
    all_orders = set().union(*signed.values()) if signed else set()
    found = {}
    for raw in records:
        sku, po = str(raw.get("sku") or "").strip(), str(raw.get("purchase_order") or "").strip().upper()
        if sku in skus:
            if po and po not in signed.get(sku, set()):
                continue
            kind, record_scope = "matched" if po else "needs_review", "product" if sku == parent else "component"
        elif scope["combo"] and raw.get("combo_sku") == parent and (not po or po in all_orders) and sku:
            kind, record_scope = "needs_review", "reference"
        else:
            continue
        record = dict(raw, source_name=source.SOURCES[raw["source_id"]][0], kind=kind, scope=record_scope)
        record["source_url"] = safe_link(record["source_url"], record["source_id"], record["source_row"])
        if (record["quantity_scope"] != "row" or record["quantity_status"] != "present"
                or type(record["bad_quantity"]) is not int or record["bad_quantity"] < 0):
            if record["quantity_scope"] == "row" and record["quantity_status"] == "present":
                record["quantity_status"] = "invalid"
            record["bad_quantity"] = None
        found[(record["source_id"], record["source_row"])] = record
    return sorted(found.values(), key=lambda row: (row["source_id"], row["source_row"]))


def build_report(offer, operator, scope, signed, evidence, states, rows):
    sync = sync_summary(states)
    records = annotate_records(rows, scope, signed)
    summaries = []
    for source_id, (name, _, _) in source.SOURCES.items():
        own = [row for row in records if row["source_id"] == source_id and row["scope"] == "product"]
        numeric = [row for row in own if row["kind"] == "matched" and row["quantity_scope"] == "row"
                   and row["quantity_status"] == "present" and row["bad_quantity"] is not None]
        review = sum(row["kind"] != "matched" or row["quantity_scope"] != "row" or row["quantity_status"] != "present"
                     for row in records if row["source_id"] == source_id)
        summaries.append(dict(source_id=source_id, source_name=name,
            registeredBadQuantity=sum(row["bad_quantity"] for row in numeric) if numeric else None,
            numericRowCount=len(numeric), reviewRowCount=review))
    complete = sync["status"] == "ready" and evidence["status"] == "complete"
    match = "matched" if any(row["kind"] == "matched" for row in records) else "none" if complete and not records else "pending"
    return ArrivalCompensationReport(status=sync["status"],
        identity=ArrivalCompensationIdentity(sid=str(offer["sid"]), asin=offer["asin"],
            seller_sku=offer["seller_sku"], local_sku=offer.get("local_sku"), shop=offer.get("shop_name"), operator=operator),
        source=ArrivalCompensationSource(checkedAt=sync["synced_at"]), exceptionSync=sync,
        purchaseEvidence=evidence, matchStatus=match,
        records=records if any(row["status"] in {"ready", "stale"} for row in states) else None,
        sourceSummaries=summaries)


def arrival_compensation(conn, db, user, offer, operator, *, now=None):
    """Caller has checked login, menu, store and unique active Offer first."""
    now = now or datetime.now(timezone.utc)
    empty = {"sku": str(offer.get("local_sku") or ""), "combo": False, "rows": []}
    scope, signed = empty, {}
    evidence = {"status": "unavailable", "signedPurchaseOrders": [], "note": "采购或签收证据暂不可核对，本次不关联PO异常"}
    try:
        if not empty["sku"]:
            raise ValueError("MissingLocalSku")
        scope = source.load_purchase_scope(conn, db, user, offer, now)
        keys, facts = source.load_trace_facts(db, user.id, scope["logistics"])
        signed, evidence = source.purchase_evidence(scope, keys, facts, now)
    except Exception as error:
        log.warning("event=arrival_exception.purchase_unavailable error_type=%s", type(error).__name__)
        scope = empty
    try:
        if not empty["sku"]:
            raise ValueError("MissingLocalSku")
        orders = set().union(*signed.values()) if signed else set()
        skus = {scope["sku"]} | {row["sku"] for row in scope["rows"]}
        states, records = source.read_mirror(skus, scope["sku"], orders, scope["combo"], now)
    except Exception as error:
        log.warning("event=arrival_exception.mirror_unavailable error_type=%s", type(error).__name__)
        states = [{"source_id": key, "source_name": value[0], "status": "unavailable", "synced_at": None, "revision": 0}
                  for key, value in source.SOURCES.items()]
        records = []
    return build_report(offer, operator, scope, signed, evidence, states, records)
