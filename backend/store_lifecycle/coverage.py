"""Evidence changes coverage, never the raw source cache. Changed rows invalidate it."""
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from .coverage_models import CoverageReview
from .operating_models import OperatingDaily
from .operating import AD_SCOPES, DOMAIN_METRICS, decimal, days, value

AD_DOMAINS = frozenset(AD_SCOPES.values())

FINGERPRINT_FIELDS = ('id', 'date', 'domain', 'metrics', 'currency', 'quality', 'error_code',
                      'source_version', 'source', 'scope', 'source_as_of', 'date_basis',
                      'timezone', 'timezone_status', 'attribution_window_days', 'maturity_status')


def digest(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':'), default=str).encode()).hexdigest()


def fingerprint(row):
    return digest({key: value(row, key) for key in FINGERPRINT_FIELDS})


def scope_rows(db, profile, domain, first, last):
    if first > last or (last-first).days >= 90:
        raise HTTPException(422, '每次核验1至90个已结束日期')
    return db.query(OperatingDaily).filter_by(profile_id=profile.id, domain=domain, is_current=True).filter(
        OperatingDaily.date.between(first, last)).order_by(OperatingDaily.date, OperatingDaily.id).all()


def review_dto(row):
    return {key: getattr(row, key) for key in ('id', 'domain', 'first', 'last', 'timezone', 'currency',
        'attribution_window_days', 'maturity_status', 'batch_reference', 'reason', 'evidence', 'reviewed_by', 'created_at')}


def preview(db, profile, domain, first, last):
    rows = scope_rows(db, profile, domain, first, last)
    fingerprints = {row.date.isoformat(): fingerprint(row) for row in rows}
    records = db.query(CoverageReview).filter_by(profile_id=profile.id, domain=domain).filter(
        CoverageReview.first <= last, CoverageReview.last >= first).order_by(CoverageReview.created_at.desc()).limit(20).all()
    return {'domain': domain, 'from': first, 'to': last, 'fingerprint': digest(fingerprints),
            'expected_days': (last-first).days+1, 'cached_days': len(fingerprints),
            'timezone': profile.timezone, 'currency': profile.currency,
            'days': [{'date': row.date, 'metrics': {k: row.metrics.get(k) for k in DOMAIN_METRICS[domain]},
                      'currency': row.currency, 'quality': row.quality, 'coverage_status': row.coverage_status,
                      'synced_at': row.synced_at, 'source': row.source} for row in rows],
            'reviews': [review_dto(r) for r in records],
            'notice': '必须依据逐店逐日已完成的报表或采集批次核对；有数据不等于完整，缺数不等于零。核验后数据变化会自动失效。'}


def verify(db, user, profile, body):
    try:
        zone = ZoneInfo(body.timezone)
    except (ValueError, ZoneInfoNotFoundError):
        raise HTTPException(422, '请选择实际报表日切使用的IANA时区') from None
    today = datetime.now(timezone.utc).astimezone(zone).date()
    if not body.confirmed or body.last >= today:
        raise HTTPException(422, '只能明确确认已结束日期的完整报表')
    rows = scope_rows(db, profile, body.domain, body.first, body.last)
    stamps = {row.date.isoformat(): fingerprint(row) for row in rows}
    if len(stamps) != (body.last-body.first).days+1 or len(rows) != len(stamps):
        raise HTTPException(409, '日期缓存缺失或冲突，请先刷新来源，再核对')
    if digest(stamps) != body.fingerprint:
        raise HTTPException(409, '来源已变化，请重新读取当前数据核对')
    zero_dates = {d.isoformat() for d in body.zero_dates}
    if len(zero_dates) != len(body.zero_dates) or not zero_dates <= stamps.keys():
        raise HTTPException(422, '确认零业务日必须属于当前核验日期且不重复')
    if body.domain in AD_DOMAINS and not body.attribution_window_days:
        raise HTTPException(422, '须确认真实广告归因天数，不能用14天回补窗口代替')
    if body.domain == 'sales' and body.attribution_window_days is not None:
        raise HTTPException(422, '销量日数据不设置广告归因窗口')
    if (body.domain in AD_DOMAINS and body.maturity_status == 'FINAL'
            and body.last >= today-timedelta(days=body.attribution_window_days)):
        raise HTTPException(422, '该日期仍在广告归因窗口内，只能标记暂定完整')
    for row in rows:
        if row.quality not in {'OK', 'MISSING'}:
            raise HTTPException(409, '来源失败或存在冲突时不能确认完整，请先修复并刷新')
        if row.currency and row.currency != body.currency:
            raise HTTPException(422, '核验币种必须与源记录一致')
        if row.timezone_status == 'VERIFIED' and row.timezone and row.timezone != body.timezone:
            raise HTTPException(422, '不能用核验覆盖已确认的来源日切时区')
        if (body.domain in AD_DOMAINS and row.attribution_window_days is not None
                and row.attribution_window_days != body.attribution_window_days):
            raise HTTPException(422, '核验归因天数必须与已知来源报表一致')
        numbers = [decimal(row.metrics.get(k)) for k in DOMAIN_METRICS[body.domain]]
        if row.date.isoformat() in zero_dates:
            if any(n is not None and n != 0 for n in numbers):
                raise HTTPException(422, '已有非零业务数据，不能确认该日零业务')
        elif row.quality != 'OK' or any(n is None for n in numbers):
            raise HTTPException(409, '存在缺失指标；只有有明确依据的零业务日才能补为零')
    if not body.evidence:
        raise HTTPException(422, '请附上已核对的日结报表或完整采集批次凭证')
    from .attachments import validate_attachments
    validate_attachments(db, user, body.evidence, 'profile', profile.id)
    review = CoverageReview(profile_id=profile.id, domain=body.domain, first=body.first, last=body.last,
                            fingerprints=stamps, zero_dates=sorted(zero_dates), timezone=body.timezone,
                            currency=body.currency, attribution_window_days=body.attribution_window_days,
                            maturity_status=body.maturity_status, batch_reference=body.batch_reference,
                            reason=body.reason, evidence=body.evidence, reviewed_by=user.id)
    db.add(review)
    db.flush()
    return review


def apply_reviews(db, rows, profile_id, first, last, allow_ads):
    """Return dictionaries, leaving ORM/source values untouched. Latest evidence wins."""
    if not rows:
        return rows
    domains = ['sales', *sorted(AD_DOMAINS)] if allow_ads else ['sales']
    reviews = db.query(CoverageReview).filter(CoverageReview.profile_id == profile_id,
        CoverageReview.domain.in_(domains), CoverageReview.first <= last, CoverageReview.last >= first
    ).order_by(CoverageReview.created_at.desc(), CoverageReview.id.desc()).limit(1000).all()
    latest = {}
    for review in reviews:
        for day in review.fingerprints:
            latest.setdefault((review.domain, day), review)
    result = []
    for row in rows:
        item = {column.name: getattr(row, column.name) for column in OperatingDaily.__table__.columns}
        review = latest.get((row.domain, row.date.isoformat()))
        if review and review.fingerprints.get(row.date.isoformat()) == fingerprint(row):
            metrics = dict(row.metrics)
            if row.date.isoformat() in review.zero_dates:
                metrics.update({key: 0 for key in DOMAIN_METRICS[row.domain]})
            item.update(metrics=metrics, quality='OK', coverage_status='VERIFIED', error_code=None,
                        timezone=review.timezone, timezone_status='VERIFIED', currency=review.currency,
                        attribution_window_days=review.attribution_window_days,
                        maturity_status=review.maturity_status, coverage_review_id=review.id)
        result.append(item)
    return result
