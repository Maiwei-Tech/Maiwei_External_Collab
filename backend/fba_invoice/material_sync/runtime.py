"""同一工作簿统一预览、合并、备份发布；业务 I/O 均在数据库事务之外。"""
from __future__ import annotations

from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path
from threading import Event, Thread
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from zipfile import ZipFile

from ..online_source import OnlineSourceError
from . import files, xlsx
from .artifacts import Artifacts, digest, plan as restore_plan, snapshot
from .blobs import Blobs
from .merge import Change, FIELDS, Plan, SyncError, compare, verified_baseline
from .online import Online, UnknownWrite, country_matches


log = logging.getLogger(__name__)


class Lease:
    def __init__(self, store, owner, fence, version):
        self.store, self.owner, self.fence, self.version = store, owner, fence, version
        self.stopped, self.error = Event(), None
        self.last_checked = 0

    def guard(self, *, force=False):
        if self.error: raise SyncError("同步租约已失效，停止当前执行")
        if force or time.monotonic() - self.last_checked > 10:
            self.store.guard(self.owner, self.fence, self.version)
            self.last_checked = time.monotonic()

    def _heartbeat(self):
        while not self.stopped.wait(30):
            try: self.guard(force=True)
            except Exception as error:
                self.error = error
                return

    def __enter__(self):
        self.guard(force=True)
        self.thread = Thread(target=self._heartbeat, name="invoice-material-sync-lease", daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stopped.set()
        self.thread.join(timeout=5)


def local_sheet(path, country):
    if not path.is_file(): return country
    with ZipFile(path) as zf:
        matches = [name for name in xlsx.sheet_parts(zf) if country_matches(name, country)]
    if len(matches) > 1: raise SyncError(f"本地存在多个{country}页，请先明确资料页")
    return matches[0] if matches else country


def scope_for(department, country, binding):
    return digest({"department": department, "country": country,
                   "token": binding["spreadsheet_token"], "sheet": binding["sheet_id"]})


def applied(change, current):
    if change.field == "__sheet__": return current.exists
    row = current.rows.get(change.sku)
    if row is None: return False
    fields = change.after if change.field == "__row__" else {change.field: change.after}
    return all(row.get(name) == raw for name, raw in fields.items()
               if change.field != "__row__" or raw is not None)


class Runtime:
    def __init__(self, store, source_root, data_root, load_sources, *,
                 online_factory=Online, writable=False, readiness=lambda: None):
        self.store, self.source_root = store, Path(source_root)
        self.artifacts, self.blobs = Artifacts(data_root), Blobs(Path(data_root) / "original-images")
        self.load_sources, self.online_factory, self.writable = load_sources, online_factory, writable
        self.readiness = readiness

    def queue_apply(self, run_id, expected_digest, actor):
        if not self.writable: raise SyncError("同步写入总闸未开启，当前仅可预览")
        self.artifacts.load(run_id, expected_digest)
        self.store.queue_apply(run_id, expected_digest, actor)

    def queue_bootstrap(self, run_id, expected_digest, actor):
        if not self.writable: raise SyncError("同步写入总闸未开启，当前仅可预览")
        approved = self.artifacts.load(run_id, expected_digest)
        setting = self.store.settings()["data"]
        stamp = datetime.now(ZoneInfo("Asia/Shanghai"))
        target = stamp.replace(hour=setting["hour"], minute=setting["minute"], second=0, microsecond=0)
        if target <= stamp: target += timedelta(days=1)
        return self.store.queue_bootstrap(run_id, expected_digest, actor, target.astimezone(timezone.utc),
                                          fill_initial_blanks=approved.get("fill_initial_blanks", False))

    def _binding(self, sources, department, country):
        entry = sources["data"]["departments"].get(department) or {}
        bindings = [b for name, b in (entry.get("countries") or {}).items() if country_matches(name, country)]
        if len(bindings) != 1:
            raise SyncError(f"{department}的{country}尚未唯一绑定，请先在资料来源配置中绑定")
        return bindings[0]

    def _online(self, binding, country, lease):
        return self.online_factory(binding["spreadsheet_token"], binding["url"], country,
                                   binding["sheet_id"], self.blobs,
                                   writable=self.writable, guard=lambda: lease.guard(force=True))

    def _unknown(self, scope, local, online, run_id, lease):
        _, _, unknown = self.store.baseline(scope)
        unresolved = []
        for item in unknown:
            change = Change(item["side"], item["sku"], item["field"], item["before_value"], item["after_value"], "recovery")
            if applied(change, local if change.side == "local" else online):
                self.store.receipt(scope, change, run_id, lease.fence, "CONFIRMED")
            else:
                unresolved.append(change)
        return unresolved

    def preview(self, run, lease, *, fill_initial_blanks=False):
        self.readiness()
        sources = self.load_sources()
        if run["kind"] == "bootstrap" and sources["version"] != run["source_version"]:
            raise SyncError("已安排的首轮同步资料绑定已变化，请重新预览安排")
        settings = self.store.settings()
        if settings["version"] != run["settings_version"]: raise SyncError("同步配置已变化，请重新预览")
        group = next((g for g in settings["data"]["groups"] if g["department"] == run["department"] and g["enabled"]), None)
        if not group: raise SyncError("当前小组已停用")
        source = files.source_file(self.source_root, run["department"])
        working = self.artifacts.path(run["id"], "input.xlsx")
        local_version = files.stage(source, working)
        entries = []
        for country in group["countries"]:
            lease.guard()
            binding = self._binding(sources, run["department"], country)
            scope = scope_for(run["department"], country, binding)
            title = local_sheet(working, country)
            local = xlsx.read(working, title, self.blobs)
            online = self._online(binding, country, lease)
            try: remote = online.read()
            finally: online.close()
            unknown = self._unknown(scope, local, remote, run["id"], lease)
            baseline, initialized, _ = self.store.baseline(scope)
            plan = compare(local, remote, baseline, fill_initial_blanks=fill_initial_blanks)
            
            if initialized and (not local.exists or not remote.exists):
                plan = Plan(local.version, remote.version, holds=[{"kind": "sheet_deleted", "side": "local" if not local.exists else "online"}])
            elif not initialized and not local.exists and remote.exists and not remote.rows:
                plan.changes.append(Change("local", "", "__sheet__", None, title, "new_country"))
            for change in unknown:
                plan.holds.append({"kind": "unknown_write", "sku": change.sku, "field": change.field, "side": change.side,
                                   "after": change.after, "local": local.rows.get(change.sku) if change.field == "__row__" else local.rows.get(change.sku, {}).get(change.field),
                                   "online": remote.rows.get(change.sku) if change.field == "__row__" else remote.rows.get(change.sku, {}).get(change.field)})
                plan.changes = [c for c in plan.changes if not (c.sku == change.sku and (change.field == "__row__" or c.field in {change.field, "__row__"}))]
                if change.field == "__row__": plan.baseline.pop(change.sku, None)
                else: plan.baseline.get(change.sku, {}).pop(change.field, None)
            safe = []
            for change in plan.changes:
                if change.field == "__sheet__":
                    safe.append(change)
                    continue
                target = local if change.side == "local" else remote
                mapping = target.columns if target.exists else {name: i for i, name in enumerate(("image", "sku", *FIELDS[:8]))}
                fields = change.after if change.field == "__row__" else {change.field: change.after}
                missing = [name for name, raw in fields.items() if raw is not None and name not in mapping]
                if missing:
                    plan.holds.append({"kind": "missing_column", "sku": change.sku, "side": change.side, "fields": missing})
                    if change.field == "__row__": plan.baseline.pop(change.sku, None)
                    else: plan.baseline.get(change.sku, {}).pop(change.field, None)
                else: safe.append(change)
            plan.changes = safe
            entries.append({"country": country, "local_sheet": title, "binding": binding, "scope": scope,
                            "initialized": initialized, "baseline_digest": digest(baseline),
                            "local": asdict(local), "online": asdict(remote), "plan": plan.json()})
        lease.guard(force=True)
        if self.load_sources()["version"] != sources["version"]: raise SyncError("资料绑定已变化，请重新预览")
        data = {"department": run["department"], "settings_version": settings["version"],
                "source_version": sources["version"], "local_version": local_version,
                "fill_initial_blanks": fill_initial_blanks, "entries": entries}
        summary = {"digest": self.artifacts.save(run["id"], data),
                   "changes": sum(len(e["plan"]["changes"]) for e in entries),
                   "holds": sum(len(e["plan"]["holds"]) for e in entries),
                   "conflicts": sum(len(e["plan"]["conflicts"]) for e in entries),
                   "initial": any(not e["initialized"] for e in entries), "countries": group["countries"]}
        if run["kind"] == "bootstrap":
            summary.update({key: run["summary"][key] for key in ("not_before", "approved_preview", "approved_digest") if key in run["summary"]})
        self.store.update_run(run["id"], expected_fence=lease.fence, status="PREVIEW",
                              source_version=sources["version"], summary=summary)
        return summary

    def _versions(self, data, lease):
        self.readiness()
        lease.guard(force=True)
        if self.load_sources()["version"] != data["source_version"]:
            raise SyncError("资料绑定已变化，请重新预览")

    def apply(self, run, lease):
        if not self.writable: raise SyncError("同步写入总闸未开启，当前仅可预览")
        data = self.artifacts.load(run["id"], run["summary"]["digest"])
        self._versions(data, lease)
        source = files.source_file(self.source_root, run["department"])
        if (xlsx.fingerprint(source) if source.is_file() else "missing") != data["local_version"]:
            raise SyncError("本地原表已变化，请重新预览")
        working = self.artifacts.path(run["id"], "input.xlsx")
        if (xlsx.fingerprint(working) if working.is_file() else "missing") != data["local_version"]:
            raise SyncError("工作副本指纹不一致，请重新预览")
        output = self.artifacts.path(run["id"], "output.xlsx")
        local_changes, snapshots = {}, {}
        with ExitStack() as stack:
            for entry in data["entries"]:
                baseline, _, unknown = self.store.baseline(entry["scope"])
                if unknown or digest(baseline) != entry["baseline_digest"]:
                    
                    expected_unknown = [h for h in entry["plan"]["holds"] if h["kind"] == "unknown_write"]
                    if digest(baseline) != entry["baseline_digest"] or len(unknown) != len(expected_unknown):
                        raise SyncError("同步基线或回执已变化，请重新预览")
                online = self._online(entry["binding"], entry["country"], lease)
                stack.callback(online.close)
                remote = online.read()
                expected = snapshot(entry["online"])
                if remote != expected: raise SyncError("在线资料已变化，请重新预览")
                plan = restore_plan(entry["plan"])
                local_changes[entry["local_sheet"]] = (snapshot(entry["local"]), [c for c in plan.changes if c.side == "local"])
                snapshots[entry["country"]] = [online, remote, plan]
            has_local = any(changes for _, changes in local_changes.values())
            if has_local:
                xlsx.write(working, output, {name: item for name, item in local_changes.items() if item[1]}, self.blobs)
                for entry in data["entries"]:
                    candidate = xlsx.read(output, entry["local_sheet"], self.blobs)
                    if any(not applied(change, candidate) for change in local_changes[entry["local_sheet"]][1]):
                        raise SyncError("本地成品未通过逐项回读，停止写入")
            for entry in data["entries"]:
                online, remote, plan = snapshots[entry["country"]]
                for change in (c for c in plan.changes if c.side == "online"):
                    self._versions(data, lease)
                    self.store.receipt(entry["scope"], change, run["id"], lease.fence, "UNKNOWN")
                    remote = online.apply(change, remote)
                    self.store.receipt(entry["scope"], change, run["id"], lease.fence, "CONFIRMED")
                    
                    for other in data["entries"]:
                        if other is entry or other["binding"]["spreadsheet_token"] != entry["binding"]["spreadsheet_token"]: continue
                        client, previous, _ = snapshots[other["country"]]
                        refreshed = client.read()
                        if refreshed.version != remote.version or asdict(refreshed) | {"version": previous.version} != asdict(previous):
                            raise SyncError("同工作簿其他国家资料发生变化，请重新预览")
                        snapshots[other["country"]][1] = refreshed
                snapshots[entry["country"]][1] = remote
            if has_local:
                
                for online, remote, _ in snapshots.values():
                    if online.read() != remote: raise SyncError("在线资料在同步期间变化，请重新预览")
                self._versions(data, lease)
                for entry in data["entries"]:
                    for change in local_changes[entry["local_sheet"]][1]:
                        self.store.receipt(entry["scope"], change, run["id"], lease.fence, "UNKNOWN")
                try:
                    files.publish(source, output, data["local_version"], self.artifacts.path(run["id"], "backup.xlsx"),
                                  lambda: self._versions(data, lease))
                except files.NotPublished:
                    for entry in data["entries"]:
                        for change in local_changes[entry["local_sheet"]][1]:
                            self.store.receipt(entry["scope"], change, run["id"], lease.fence, "NOT_APPLIED")
                    raise
            for entry in data["entries"]:
                local = xlsx.read(source, entry["local_sheet"], self.blobs)
                online, expected, plan = snapshots[entry["country"]]
                remote = online.read()
                if remote != expected: raise SyncError("写后在线版本变化，请重新预览核实")
                for change in local_changes[entry["local_sheet"]][1]:
                    if not applied(change, local): raise UnknownWrite("本地发布结果未回读确认")
                    self.store.receipt(entry["scope"], change, run["id"], lease.fence, "CONFIRMED")
                values = verified_baseline(plan, local, remote)
                self._versions(data, lease)
                if local.exists and remote.exists:
                    self.store.commit_baseline(entry["scope"], values, run["id"], lease.owner, lease.fence, lease.version)
        self.store.update_run(run["id"], expected_fence=lease.fence,
                              status="DONE_WITH_HOLDS" if run["summary"]["holds"] else "DONE", error=None)
        for name in ("input.xlsx", "output.xlsx", "output.empty.xlsx"):
            try: self.artifacts.path(run["id"], name).unlink(missing_ok=True)
            except OSError: log.warning("event=invoice.material_sync.temporary_retained run=%s", run["id"])

    def execute(self, run_id, owner, fence):
        run = self.store.run(run_id)
        applying = run["status"] == "APPLY_QUEUED"
        self.store.update_run(run_id, status="RUNNING", fence=fence, error=None)
        try:
            with Lease(self.store, owner, fence, run["settings_version"]) as lease:
                if applying:
                    self.apply(run, lease)
                else:
                    summary = self.preview(run, lease, fill_initial_blanks=bool(run["summary"].get("fill_initial_blanks")))
                    if self.writable and (run["kind"] == "bootstrap" or run["kind"] == "scheduled" and not summary["initial"]):
                        current = self.store.run(run_id)
                        self.store.update_run(run_id, expected_fence=fence, status="RUNNING")
                        self.apply(current, lease)
        except Exception as error:
            log.error("event=invoice.material_sync.failed run=%s error_type=%s", run_id, type(error).__name__)
            message = str(error) if isinstance(error, (SyncError, OnlineSourceError)) else "同步读取或执行失败，请重新预览；已写入回执和备份保留"
            self.store.update_run(run_id, expected_fence=fence, status="UNKNOWN" if isinstance(error, UnknownWrite) else "FAILED", error=message[:500])

    def work_one(self):
        owner = str(uuid.uuid4())
        fence = self.store.acquire(owner)
        try:
            self.store.interrupt_previous()
            run_id = self.store.next_queued()
            if run_id: self.execute(run_id, owner, fence)
            return run_id
        finally:
            self.store.release(owner, fence)
