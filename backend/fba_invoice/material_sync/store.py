"""短事务、数据库租约和逐项回执。网络/Excel 工作不占事务。"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import re
import uuid
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from ..params import DEPARTMENTS
from .countries import normalize_country
from .merge import SyncError
from .models import SyncSettings, SyncRun, SyncBaseline, SyncReceipt


SETTINGS, RUNS, BASELINES, RECEIPTS = (m.__table__ for m in (SyncSettings, SyncRun, SyncBaseline, SyncReceipt))
DEFAULTS = {"enabled": False, "hour": 23, "minute": 30, "groups": []}


def now():
    return datetime.now(timezone.utc)


def validate_settings(data):
    if not isinstance(data, dict) or set(data) != set(DEFAULTS):
        raise SyncError("同步配置字段无效")
    if not isinstance(data["enabled"], bool):
        raise SyncError("同步启停值无效")
    for name, limit in (("hour", 23), ("minute", 59)):
        if isinstance(data[name], bool) or not isinstance(data[name], int) or not 0 <= data[name] <= limit:
            raise SyncError("同步时间无效")
    groups, seen = [], set()
    if not isinstance(data["groups"], list) or len(data["groups"]) > len(DEPARTMENTS):
        raise SyncError("同步小组配置无效")
    for group in data["groups"]:
        if not isinstance(group, dict) or set(group) != {"department", "countries", "enabled"}:
            raise SyncError("同步小组字段无效")
        department = group["department"]
        if department not in DEPARTMENTS or department in seen or not isinstance(group["enabled"], bool):
            raise SyncError("同步小组无效或重复")
        seen.add(department)
        raw = group["countries"]
        if not isinstance(raw, list) or not 1 <= len(raw) <= 30:
            raise SyncError("每组需配置1至30个国家")
        countries = []
        for country in raw:
            if not isinstance(country, str) or not re.fullmatch(r"[\w\u4e00-\u9fff -]{1,40}", country):
                raise SyncError("国家名称无效，不允许路径和控制字符")
            normalized = normalize_country(country)
            if not normalized: raise SyncError("国家名称不能为空")
            if normalized in countries:
                raise SyncError("国家重复")
            countries.append(normalized)
        groups.append({"department": department, "enabled": group["enabled"], "countries": countries})
    return {**data, "groups": groups}


class Store:
    def __init__(self, engine):
        self.engine = engine

    def settings(self):
        with self.engine.connect() as conn:
            row = conn.execute(select(SETTINGS).where(SETTINGS.c.id == 1)).mappings().first()
        return {"version": row["version"], "data": row["data"]} if row else {"version": 0, "data": deepcopy(DEFAULTS)}

    def save_settings(self, data, version, actor):
        data = validate_settings(data)
        try:
            with self.engine.begin() as conn:
                if version == 0:
                    conn.execute(insert(SETTINGS).values(id=1, version=1, data=data,
                                 updated_by=actor, updated_at=now(), fence=0))
                elif conn.execute(update(SETTINGS).where(SETTINGS.c.id == 1,
                        SETTINGS.c.version == version).values(data=data, version=version + 1,
                        updated_by=actor, updated_at=now())).rowcount != 1:
                    raise SyncError("同步配置已变化，请刷新后保存")
        except IntegrityError:
            raise SyncError("同步配置已被创建，请刷新") from None
        return self.settings()

    def enqueue(self, department, actor, *, kind="preview", scheduled_day=None, fill_initial_blanks=False):
        settings = self.settings()
        if settings["version"] == 0:
            raise SyncError("请先保存同步小组和国家配置")
        group = next((g for g in settings["data"]["groups"] if g["department"] == department and g["enabled"]), None)
        if not group:
            raise SyncError("小组未启用同步")
        run_id = str(uuid.uuid4())
        try:
            with self.engine.begin() as conn:
                if scheduled_day and conn.execute(select(RUNS.c.id).where(
                        RUNS.c.department == department, RUNS.c.scheduled_day == scheduled_day)).first():
                    return None
                conn.execute(insert(RUNS).values(id=run_id, department=department, actor=actor,
                             kind=kind, status="QUEUED", settings_version=settings["version"],
                             summary={"fill_initial_blanks": fill_initial_blanks}, created_at=now(), updated_at=now(), scheduled_day=scheduled_day))
        except IntegrityError:
            if scheduled_day: return None
            raise
        return run_id

    def queue_apply(self, run_id, digest, actor):
        with self.engine.begin() as conn:
            row = conn.execute(select(RUNS).where(RUNS.c.id == run_id).with_for_update()).mappings().first()
            if not row or row["status"] != "PREVIEW" or row["summary"].get("digest") != digest:
                raise SyncError("预览已变化或已经执行，请重新预览")
            changed = conn.execute(update(RUNS).where(RUNS.c.id == run_id, RUNS.c.status == "PREVIEW").values(
                status="APPLY_QUEUED", actor=actor, updated_at=now())).rowcount
            if changed != 1: raise SyncError("预览已经入队，请刷新")

    def queue_bootstrap(self, run_id, digest, actor, not_before, *, fill_initial_blanks=False):
        new_id = str(uuid.uuid4())
        try:
            with self.engine.begin() as conn:
                setting = conn.execute(select(SETTINGS).where(SETTINGS.c.id == 1).with_for_update()).mappings().first()
                run = conn.execute(select(RUNS).where(RUNS.c.id == run_id).with_for_update()).mappings().first()
                if (not run or run["status"] != "PREVIEW" or run["summary"].get("digest") != digest
                        or not run["summary"].get("initial")):
                    raise SyncError("需要尚未执行的首轮预览，请重新预览")
                if not setting or setting["version"] != run["settings_version"] or not setting["data"]["enabled"]:
                    raise SyncError("请先开启夜间同步并保存，再生成首轮预览")
                conn.execute(insert(RUNS).values(id=new_id, department=run["department"], actor=actor,
                    kind="bootstrap", status="QUEUED", settings_version=run["settings_version"],
                    source_version=run["source_version"], summary={"not_before": not_before.isoformat(),
                    "approved_preview": run_id, "approved_digest": digest, "fill_initial_blanks": fill_initial_blanks},
                    scheduled_day=not_before.astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat(),
                    created_at=now(), updated_at=now()))
                if conn.execute(update(RUNS).where(RUNS.c.id == run_id, RUNS.c.status == "PREVIEW").values(
                        status="SCHEDULED", updated_at=now())).rowcount != 1:
                    raise SyncError("预览已经入队，请刷新")
        except IntegrityError:
            raise SyncError("该小组在目标日期已有任务，请查看已有记录") from None
        return new_id

    def interrupt_previous(self):
        
        with self.engine.begin() as conn:
            conn.execute(update(RUNS).where(RUNS.c.status == "RUNNING").values(
                status="INTERRUPTED", error="上次执行已中断，请重新预览核实已写入内容", updated_at=now()))

    def run(self, run_id):
        with self.engine.connect() as conn:
            row = conn.execute(select(RUNS).where(RUNS.c.id == run_id)).mappings().first()
        if not row:
            raise SyncError("找不到同步任务")
        return dict(row)

    def list_runs(self, *, limit=30):
        with self.engine.connect() as conn:
            return [dict(r) for r in conn.execute(select(RUNS).order_by(RUNS.c.created_at.desc()).limit(limit)).mappings()]

    def acquire(self, owner, seconds=180):
        with self.engine.begin() as conn:
            db_now = conn.execute(select(func.current_timestamp())).scalar_one()
            if isinstance(db_now, str): db_now = datetime.fromisoformat(db_now)
            if db_now.tzinfo is None: db_now = db_now.replace(tzinfo=timezone.utc)
            changed = conn.execute(update(SETTINGS).where(SETTINGS.c.id == 1, or_(
                SETTINGS.c.lease_owner.is_(None), SETTINGS.c.lease_until < db_now)).values(
                    lease_owner=owner, lease_until=db_now + timedelta(seconds=seconds),
                    fence=SETTINGS.c.fence + 1)).rowcount
            if changed != 1:
                raise SyncError("另一趟同步正在执行，请稍后重试")
            return conn.execute(select(SETTINGS.c.fence).where(SETTINGS.c.id == 1)).scalar_one()

    def guard(self, owner, fence, settings_version, *, seconds=180):
        with self.engine.begin() as conn:
            db_now = conn.execute(select(func.current_timestamp())).scalar_one()
            if isinstance(db_now, str): db_now = datetime.fromisoformat(db_now)
            if db_now.tzinfo is None: db_now = db_now.replace(tzinfo=timezone.utc)
            changed = conn.execute(update(SETTINGS).where(SETTINGS.c.id == 1,
                SETTINGS.c.lease_owner == owner, SETTINGS.c.fence == fence,
                SETTINGS.c.lease_until >= db_now, SETTINGS.c.version == settings_version).values(
                    lease_until=db_now + timedelta(seconds=seconds))).rowcount
            if changed != 1:
                raise SyncError("同步租约或配置已变化，停止写入")

    def release(self, owner, fence):
        with self.engine.begin() as conn:
            conn.execute(update(SETTINGS).where(SETTINGS.c.id == 1,
                SETTINGS.c.lease_owner == owner, SETTINGS.c.fence == fence).values(lease_owner=None, lease_until=None))

    def update_run(self, run_id, *, expected_fence=None, **values):
        with self.engine.begin() as conn:
            query = update(RUNS).where(RUNS.c.id == run_id)
            if expected_fence is not None: query = query.where(RUNS.c.fence == expected_fence)
            if conn.execute(query.values(updated_at=now(), **values)).rowcount != 1:
                raise SyncError("旧执行者不得修改当前任务")

    def baseline(self, scope):
        with self.engine.connect() as conn:
            records = conn.execute(select(BASELINES).where(BASELINES.c.scope == scope)).mappings().all()
            receipts = conn.execute(select(RECEIPTS).where(RECEIPTS.c.scope == scope)).mappings().all()
        values = {r["sku"]: deepcopy(r["data"]["values"]) for r in records if r["sku"]}
        fences = {r["sku"]: r["data"].get("fences", {}) for r in records}
        
        for receipt in receipts:
            if receipt["state"] != "CONFIRMED": continue
            sku, name = receipt["sku"], receipt["field"]
            if name == "__sheet__": continue
            if name == "__row__":
                for field, raw in receipt["after_value"].items():
                    if receipt["fence"] > fences.get(sku, {}).get(field, -1):
                        values.setdefault(sku, {})[field] = raw
            elif receipt["fence"] > fences.get(sku, {}).get(name, -1):
                values.setdefault(sku, {})[name] = receipt["after_value"]
        return values, bool(records), [dict(r) for r in receipts if r["state"] == "UNKNOWN"]

    def receipt(self, scope, change, run_id, fence, state):
        key = and_(RECEIPTS.c.scope == scope, RECEIPTS.c.sku == change.sku, RECEIPTS.c.field == change.field)
        values = dict(side=change.side, state=state, before_value=change.before,
                      after_value=change.after, run_id=run_id, fence=fence, updated_at=now())
        with self.engine.begin() as conn:
            gate = conn.execute(select(SETTINGS.c.id).where(SETTINGS.c.id == 1,
                SETTINGS.c.fence == fence, SETTINGS.c.lease_owner.isnot(None),
                SETTINGS.c.lease_until >= func.current_timestamp()).with_for_update()).first()
            if not gate: raise SyncError("租约已失效，不能写回执")
            row = conn.execute(select(RECEIPTS.c.fence).where(key)).first()
            if row and row.fence > fence: raise SyncError("旧执行者不得修改新回执")
            if row: conn.execute(update(RECEIPTS).where(key).values(**values))
            else: conn.execute(insert(RECEIPTS).values(scope=scope, sku=change.sku, field=change.field, **values))

    def commit_baseline(self, scope, values, run_id, owner, fence, settings_version):
        with self.engine.begin() as conn:
            gate = conn.execute(select(SETTINGS.c.id).where(SETTINGS.c.id == 1,
                SETTINGS.c.lease_owner == owner, SETTINGS.c.fence == fence,
                SETTINGS.c.version == settings_version,
                SETTINGS.c.lease_until >= func.current_timestamp()).with_for_update()).first()
            if not gate: raise SyncError("租约已失效，不能推进基线")
            for sku, fields in {"": {}, **values}.items():
                key = and_(BASELINES.c.scope == scope, BASELINES.c.sku == sku)
                row = conn.execute(select(BASELINES.c.data).where(key)).first()
                data = deepcopy(row.data) if row else {"values": {}, "fences": {}}
                data["values"].update(fields)
                data["fences"].update({name: fence for name in fields})
                payload = dict(data=data, run_id=run_id, updated_at=now())
                if row: conn.execute(update(BASELINES).where(key).values(**payload))
                else: conn.execute(insert(BASELINES).values(scope=scope, sku=sku, **payload))

    def next_queued(self):
        with self.engine.connect() as conn:
            due = RUNS.c.summary["not_before"].as_string()
            return conn.execute(select(RUNS.c.id).where(RUNS.c.status.in_(("QUEUED", "APPLY_QUEUED")),
                                or_(due.is_(None), due <= now().isoformat()))
                                .order_by(RUNS.c.created_at).limit(1)).scalar()

    def has_running(self):
        with self.engine.connect() as conn:
            return conn.execute(select(RUNS.c.id).where(RUNS.c.status == "RUNNING").limit(1)).first() is not None
