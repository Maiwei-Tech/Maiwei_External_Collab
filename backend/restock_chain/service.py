"""补货链路服务层:从门户 PG 组装上下文、单品实时重算、摘要。不碰业务库。"""
from datetime import date

from sqlalchemy import func

from restock_chain import calc
from restock_chain.events import effective_join
from restock_chain.models import CalendarEvent, ChainResult, ProductEvent, PurchaseCycle, TransitParam, TransitStat

SITE_ALIAS = {"GB": "UK"}
SITES = {"UK", "DE", "AU", "FR", "IT", "ES"}


def site_of_store(store_name):
    suffix = str(store_name or "").rsplit("-", 1)[-1].strip().upper()
    suffix = SITE_ALIAS.get(suffix, suffix)
    return suffix if suffix in SITES else None


def transit_for_site(db, site):
    out = {p.channel: dict(days=p.days, samples=0, window="param")
           for p in db.query(TransitParam).filter_by(site=site)}
    latest = db.query(func.max(TransitStat.calc_date)).scalar()
    if latest:
        for s in db.query(TransitStat).filter_by(site=site, calc_date=latest):
            if s.p80 is not None:
                out[s.channel] = dict(days=s.p80, samples=s.samples, window=s.window)
            elif s.channel in out:
                out[s.channel] = dict(out[s.channel], samples=s.samples)
    return out


def load_stops(db):
    return [calc.Stop(e.kind, e.start_date, e.end_date)
            for e in db.query(CalendarEvent).filter(CalendarEvent.kind.in_(calc.STOP_KINDS))]


def offer_events(db, sid, asin, seller_sku, site, today):
    judged = {p.event_id: p for p in db.query(ProductEvent).filter_by(sid=sid, asin=asin, seller_sku=seller_sku)}
    out = []
    for e in (db.query(CalendarEvent).filter_by(kind="demand_peak", site=site)
              .filter(CalendarEvent.end_date >= today).order_by(CalendarEvent.start_date)):
        p = judged.get(e.id)
        auto = bool(p and p.auto_join)
        override = p.override_join if p else None
        out.append(dict(eventId=e.id, name=e.name, start=e.start_date.isoformat(), end=e.end_date.isoformat(),
                        dealLeadDays=e.deal_lead_days or 0, autoJoin=auto, basis=p.basis if p else "none",
                        override=override, overrideReason=p.override_reason if p else None,
                        overrideBy=p.override_by if p else None,
                        lyPeakWeek=p.ly_peak_week if p else None, lyBaseline=p.ly_baseline if p else None,
                        lyPeakUnits=p.ly_peak_units if p else None, join=effective_join(auto, override)))
    return out


def purchase_view(db, sku):
    row = db.get(PurchaseCycle, sku) if sku else None
    days, source = calc.effective_purchase_days(row and row.manual_days, row and row.adopted_days)
    suggestion = None
    if row and row.suggested_days is not None:
        suggestion = dict(days=row.suggested_days, level=row.suggested_level, samples=row.suggested_samples,
                          from_=row.suggested_from.isoformat() if row.suggested_from else None,
                          to=row.suggested_to.isoformat() if row.suggested_to else None)
    return dict(sku=sku, days=days, source=source, suggestion=suggestion,
                updatedBy=row.updated_by if row else None)


def chain_view(db, row, today):
    inputs = row.inputs_json or {}
    events = offer_events(db, row.sid, row.asin, row.seller_sku, row.site, today)
    purchase = purchase_view(db, row.local_sku)
    result = calc.compute_chain(
        today=today, stockout=calc.parse_day(inputs.get("stockout")),
        events=[dict(event_id=e["eventId"], name=e["name"], start=date.fromisoformat(e["start"]),
                     end=date.fromisoformat(e["end"]), deal_lead_days=e["dealLeadDays"],
                     ly_peak_units=e["lyPeakUnits"]) for e in events if e["join"]],
        transit=transit_for_site(db, row.site) if row.site else {}, purchase_days=purchase["days"],
        kind=inputs.get("kind") or "order", stops=load_stops(db), coverage_qty=inputs.get("coverageQty") or 0)
    return dict(result, purchase=purchase, events=events, site=row.site, store=row.store,
                snapshotDate=row.snapshot_date.isoformat(), sid=row.sid, asin=row.asin, sellerSku=row.seller_sku)


def summary(result):
    rec = result.get("recommended") or {}
    return dict(status=result["status"], action=result["action"], latest=rec.get("latest"),
                daysLeft=rec.get("daysLeft"), channel=rec.get("channel"), label=rec.get("label"),
                kind=result.get("kind"))


def task_columns(result):
    rec = result.get("recommended")
    if not rec or result["status"] not in ("ok", "missed"):
        return None, None, None
    kind = "missed" if result["status"] == "missed" else result["kind"]
    return date.fromisoformat(rec["latest"]), rec["channel"], kind
