"""Shared cache and optimistic SKU confirmations. No runtime DDL or queue workers."""
from datetime import datetime, timedelta
from collections import OrderedDict
import copy
import threading
import time

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from listing.supplier_fact_models import SupplierFact, SupplierOffer
from listing.services import ali1688, supplier_facts as sf

CACHE_TTL = timedelta(hours=24)
_offer_locks = [threading.Lock() for _ in range(16)]
_requests = threading.BoundedSemaphore(2)
_failures = OrderedDict()


class Conflict(ValueError):
    pass


def cached_offer(db, oid, *, refresh=False):
    
    with _offer_locks[int(oid) % len(_offer_locks)]:
        row = db.get(SupplierOffer, oid, populate_existing=True)
        if row and not refresh and row.fetched_at > datetime.now() - CACHE_TTL:
            return row.detail, row.fetched_at
        failure = _failures.get(oid)
        if failure and failure[0] > time.monotonic():
            raise ali1688.DetailError(failure[1])
        try:
            with _requests:
                detail = ali1688.fetch_detail(oid)
        except ali1688.DetailError as exc:
            _failures[oid] = (time.monotonic() + 30, str(exc))
            if len(_failures) > 128:
                _failures.popitem(last=False)
            raise
        _failures.pop(oid, None)
        now = datetime.now()
        if row:
            row.detail, row.fetched_at = detail, now
        else:
            try:
                with db.begin_nested():
                    row = SupplierOffer(offer_id=oid, detail=detail, fetched_at=now)
                    db.add(row)
                    db.flush()
            except IntegrityError:
                row = db.get(SupplierOffer, oid, populate_existing=True)
                row.detail, row.fetched_at = detail, now
        db.commit()
        return detail, now


def bundle(db, context, *, fetch=False, refresh=False, bindings=None, confirmed=None):
    doc = db.get(SupplierFact, context["sku"], populate_existing=True)
    revision = doc.revision if doc else 0
    snapshot = copy.deepcopy(doc.snapshot) if doc else {}
    fresh = bool(doc and doc.source_fingerprint == context["fingerprint"])
    saved_bindings = copy.deepcopy(doc.bindings) if fresh else []
    confirmations = copy.deepcopy(doc.confirmed) if fresh else {}
    if confirmed is not None:
        confirmations = confirmed
    chosen = bindings if bindings is not None else saved_bindings
    facts = copy.deepcopy(context["internal"])
    offers, errors, selected, changed_binding = [], [], [], False
    if doc and not fresh:
        errors.append("采购链接或备注已变化，原规格与确认参数需重新核对")
    for url in context["links"] if len(context["links"]) <= 8 else []:
        oid = sf.ali1688.offer_id(url)
        try:
            if fetch:
                detail, when = cached_offer(db, oid, refresh=refresh)
            else:
                cache = db.get(SupplierOffer, oid)
                if not cache or cache.fetched_at <= datetime.now() - CACHE_TTL:
                    errors.append("采购商品资料尚未获取或已过期，请获取最新资料")
                    continue
                detail, when = cache.detail, cache.fetched_at
        except ali1688.DetailError as exc:
            errors.append(str(exc))
            continue
        selected_here = [b for b in chosen if b["offerId"] == oid]
        if not selected_here and bindings is None and not saved_bindings:
            selected_here = [dict(b, offerId=oid) for b in sf.match_variants(detail, context["notes"])]
        candidates = sf.variants(detail)
        valid = {(v["skuId"], v["specId"]) for v in candidates}
        if any((b["skuId"], b["specId"]) not in valid for b in selected_here):
            if bindings is not None:
                raise Conflict("供应商规格已变化，请重新获取并选择")
            changed_binding = True
            selected_here = []
            errors.append("供应商规格已变化，请重新选择；原确认参数需重新核对")
        if fresh and bindings is None and saved_bindings:
            old_offer = next((o for o in snapshot.get("offers", []) if o["offerId"] == oid), {})
            old_labels = {v["skuId"]: v["label"] for v in old_offer.get("variants", [])}
            new_labels = {v["skuId"]: v["label"] for v in candidates}
            if any(old_labels.get(b["skuId"]) != new_labels.get(b["skuId"]) for b in selected_here):
                changed_binding = True
                selected_here = []
                errors.append("供应商已修改所选规格说明，原确认参数需重新核对")
        offers.append(dict(offerId=oid, url=url, title=detail.get("subject") or "",
            fetchedAt=when.isoformat(), variants=[{k: v[k] for k in ("skuId", "specId", "label")} for v in candidates],
            images=sf.safe_images(detail.get("description")), selected=selected_here))
        selected.extend(selected_here)
        if not selected_here:
            errors.append("采购备注未能唯一匹配供应商规格，请选择实际采购规格")
        
        
        found = sf.selected_facts(detail, selected_here)
        for key, value in found.items():
            value.update(offerId=oid, sourceUrl=url, fetchedAt=when.isoformat())
            
            if key in facts and facts[key]["source"] == "internal":
                if sf.positive(facts[key]["value"]) != sf.positive(value["value"]):
                    facts[key].setdefault("alternatives", []).append(value)
                continue
            if context["isCombo"] and key in sf.PACK_FIELDS:
                continue
            sf.merge_fact(facts, key, value)
    if len(context["links"]) > 8:
        errors.append("采购链接超过 8 个，请先核对主供应商链接")
    if not context["links"]:
        errors.append("未找到主供应商的标准 1688 采购链接")
    
    if len(context["links"]) > 1:
        facts = {k: v for k, v in facts.items() if k not in sf.PACK_FIELDS or v["source"] == "internal"}
    if changed_binding and confirmed is None:
        confirmations = {}
    for key, entry in confirmations.items():
        old = facts.get(key)
        facts[key] = sf.fact(entry["value"], "user_confirmed", entry.get("note") or "运营已核对",
                             confirmedBy=entry.get("by"), confirmedAt=entry.get("at"))
        if old and old["value"] != entry["value"]:
            facts[key]["alternatives"] = [old]
    return dict(sku=context["sku"], sourceFingerprint=context["fingerprint"], revision=revision,
        notes=context["notes"], links=context["links"], offers=offers, bindings=selected, facts=facts,
        confirmed=confirmations, errors=list(dict.fromkeys(errors)), labels=sf.FIELD_LABELS,
        configured=ali1688.configured(), stale=bool(doc and not fresh) or changed_binding)


def save(db, context, revision, bindings, confirmed, actor):
    allowed = {ali1688.offer_id(url) for url in context["links"]}
    if len(bindings) != len({(b["offerId"], b["skuId"]) for b in bindings}):
        raise ValueError("供应商规格不能重复")
    if any(b["offerId"] not in allowed for b in bindings):
        raise ValueError("所选规格不属于该 SKU 的采购链接")
    values = sf.validate_confirmed(confirmed)
    old = db.get(SupplierFact, context["sku"], populate_existing=True)
    prior = old.confirmed if old and old.source_fingerprint == context["fingerprint"] else {}
    now = datetime.now()
    confirmations = {k: prior[k] if k in prior and prior[k]["value"] == v else
        dict(value=v, by=actor, at=now.isoformat(), note="运营核对供应商资料后确认") for k, v in values.items()}
    result = bundle(db, context, bindings=bindings, confirmed=confirmations)
    if bindings and {(b["offerId"], b["skuId"]) for b in result["bindings"]} != {(b["offerId"], b["skuId"]) for b in bindings}:
        raise Conflict("采购商品资料已过期，请重新获取后保存规格")
    fields = dict(source_fingerprint=context["fingerprint"], revision=revision + 1,
        bindings=bindings, confirmed=confirmations, snapshot=result, updated_by=actor, updated_at=now)
    if revision:
        changed = db.execute(update(SupplierFact).where(SupplierFact.sku == context["sku"],
                  SupplierFact.revision == revision).values(**fields)).rowcount
        if changed != 1:
            db.rollback()
            raise Conflict("资料已被其他人修改，请刷新后重新核对")
    else:
        try:
            with db.begin_nested():
                db.add(SupplierFact(sku=context["sku"], **fields))
                db.flush()
        except IntegrityError:
            db.rollback()
            raise Conflict("资料已被其他人修改，请刷新后重新核对") from None
    db.commit()
    result["revision"] = revision + 1
    return result


def for_bulk(engine, prod):
    """Called inside the existing row worker, not from app startup or a new scheduler."""
    if not ali1688.configured():
        return prod
    from database import SessionLocal
    context = sf.load_context(engine, prod["sku"])
    with SessionLocal() as db:
        result = bundle(db, context, fetch=True)
    
    prod["supplier_facts"] = {k: result[k] for k in ("sku", "sourceFingerprint", "bindings", "facts", "errors")}
    for key, column in sf.PACK_FIELDS.items():
        f = result["facts"].get(key) or {}
        if (f.get("source") == "user_confirmed" or not sf.positive(prod.get(column))) and f.get("status") == "available":
            prod[column] = sf.positive(f.get("value"))
    return prod
