"""Legacy H/R/I archive layout, driven by durable ERP imports, never by a web worker."""
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
from io import BytesIO
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
from uuid import uuid4
from zoneinfo import ZoneInfo

from PIL import Image
from sqlalchemy import or_, text

from supply_chain.models import Asset, ImportBatch, Task
from supply_chain.registration_gateway import RegistrationError

LAYOUT = {"h": ("领星产品上传",), "r": ("产品图库", "领星产品图库"), "i": ("产品图库",)}
RETRYABLE = {"failed", "blocked", "conflict", "retry_wait"}
CN_TZ = ZoneInfo("Asia/Shanghai")


def image_names(sku, count):
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", sku) or sku.endswith(".")
            or sku.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *{f"{p}{n}" for p in ("COM", "LPT") for n in range(1, 10)}}):
        raise RegistrationError("SKU不能用作共享盘文件名，请核对", status="blocked")
    return [f"{sku}.png"] if count == 1 else [f"{sku}_{n + 1}.png" for n in range(count)]


def enqueue(batch, person):
    p = deepcopy(batch.archive or {})
    p.setdefault("day", batch.created_at.strftime("%Y%m%d"))
    p.setdefault("person", re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", person).strip().rstrip(".") or "未知人员")
    p["generation"] = p.get("generation", 0) + 1
    if batch.archive_status != "running":
        batch.archive_status = "queued"
        p.update(attempts=0, next_at=None, message="等待归档原表和SKU图片到原H/R/I共享目录")
    batch.archive = p


def public(batch):
    if not batch or batch.archive_status == "not_requested":
        return None
    p = batch.archive or {}
    day = p.get("day", "")
    return {"batch_id": batch.id, "status": batch.archive_status, "message": p.get("message", ""),
            "can_retry": batch.archive_status in RETRYABLE, "paths": {
                "workbook": f"H:\\领星产品上传\\{day}\\{p['workbook']}" if p.get("workbook") else "",
                "working_images": f"H:\\领星产品上传\\{day}",
                "daily_images": f"R:\\产品图库\\领星产品图库\\{day}",
                "shared_images": "I:\\产品图库",
            }}


def _unescape_mount(value):
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), value)


def _verified_mount(root, share, mountinfo):
    candidates = []
    for line in mountinfo.splitlines():
        left, sep, right = line.partition(" - ")
        if not sep:
            continue
        fields, fs = left.split(), right.split()
        if len(fields) < 5 or len(fs) < 2:
            continue
        mount = Path(_unescape_mount(fields[4]))
        if root.is_relative_to(mount):
            candidates.append((mount, fields, fs))
    if not candidates:
        return False
    
    mount, fields, fs = max(reversed(candidates), key=lambda entry: len(entry[0].parts))
    actual = PurePosixPath(_unescape_mount(fields[3])) / root.relative_to(mount).as_posix()
    return (fs[0] == "cifs" and _unescape_mount(fs[1]).rstrip("/").lower() == f"//192.0.2.1/{share}"
            and actual == PurePosixPath("/", *LAYOUT[share]))


def roots():
    result = {}
    for share, parts in LAYOUT.items():
        value = os.environ.get(f"SUPPLY_CHAIN_ARCHIVE_{share.upper()}_ROOT")
        if os.name == "nt":
            value = str(Path(fr"\\192.0.2.1\{share}", *parts))
        if not value:
            raise RegistrationError(f"未配置原{share.upper()}盘的Linux归档挂载路径", status="blocked")
        root = Path(value)
        if not root.is_absolute() or not root.is_dir():
            raise RegistrationError(f"原{share.upper()}盘归档目录不可用，未回落到本地目录")
        root = root.resolve()
        if os.name != "nt":
            
            mountinfo = Path("/proc/self/mountinfo").read_text()
            if not _verified_mount(root, share, mountinfo):
                raise RegistrationError(f"原{share.upper()}盘挂载来源不匹配，必须指向192.0.2.1原共享目录", status="blocked")
        result[share] = root
    return result


def _target(root, relative):
    if root.is_symlink():
        raise RegistrationError("归档根目录包含符号链接，未写入", status="conflict")
    path = root / relative
    if Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise RegistrationError("归档文件路径无效", status="blocked")
    for component in (path, *path.parents):
        if component == root:
            break
        if component.is_symlink():
            raise RegistrationError("归档路径包含符号链接，未写入", status="conflict")
    if not path.resolve().is_relative_to(root.resolve()):
        raise RegistrationError("归档路径越界，未写入", status="conflict")
    return path


def _daily_directories(directories, day, check):
    if not re.fullmatch(r"\d{8}", day):
        raise RegistrationError("归档日期无效", status="blocked")
    daily = {key: root / day if key != "i" else root for key, root in directories.items()}
    for key in ("h", "r"):
        check()
        _target(directories[key], day).mkdir(exist_ok=True)
        _target(directories[key], day)
    check()
    return daily


def run_daily_directory_job():
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return {"skipped": "role"}
    if os.environ.get("SUPPLY_CHAIN_REGISTRATION_DISABLED") == "1":
        return {"skipped": "disabled"}
    directories = roots()

    def check():
        if roots() != directories:
            raise RegistrationError("归档挂载发生变化，已停止创建日期目录", status="blocked")

    day = datetime.now(CN_TZ).strftime("%Y%m%d")
    daily = _daily_directories(directories, day, check)
    return {"date": day, "directories": [str(daily[k]) for k in ("h", "r")],
            "message": "当天H/R归档目录已就绪，已有文件保持不变"}


def register_daily_directory_job(*, startup=True, quiet=False):
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import JOB_ID_SUPPLY_CHAIN_ARCHIVE_DAILY, get_job_definition
    from scheduler_admin.service import register_managed_job
    scheduler = get_scheduler()
    if scheduler is not None:
        register_managed_job(scheduler, get_job_definition(JOB_ID_SUPPLY_CHAIN_ARCHIVE_DAILY),
                             run_daily_directory_job, startup=startup, quiet=quiet)


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _digest(path):
    if not path.exists():
        return None
    if not path.is_file():
        raise RegistrationError("归档目标不是文件，未覆盖", status="conflict")
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        return digest.hexdigest()


def _atomic_write(root, relative, data, before, check):
    check()
    target = _target(root, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    _target(root, relative)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".erp-archive-", suffix=".tmp", delete=False) as stream:
            temp = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        check()
        if _digest(_target(root, relative)) != before:
            raise RegistrationError("归档目标被其他进程修改，已停止覆盖", status="conflict")
        os.replace(temp, target)
        if _digest(target) != _hash(data):
            raise RegistrationError("共享盘写入后校验不一致，未标记归档成功")
    finally:
        if temp is not None and temp.exists():
            temp.unlink()


class LostArchiveClaim(RuntimeError):
    pass


def claim(sessions, *, batch_id=None):
    now = datetime.now()
    with sessions.begin() as db:
        query = db.query(ImportBatch).filter(or_(
            ImportBatch.archive_status == "queued",
            (ImportBatch.archive_status == "retry_wait") & (ImportBatch.archive["next_at"].as_string() <= now.isoformat()),
            (ImportBatch.archive_status == "running") & (ImportBatch.archive["lease_until"].as_string() < now.isoformat()),
        ))
        if batch_id is not None:
            query = query.filter(ImportBatch.id == batch_id)
        batch = query.order_by(ImportBatch.id).with_for_update(skip_locked=True).first()
        if batch is None:
            return None
        p = deepcopy(batch.archive)
        p.update(token=str(uuid4()), lease_until=(now + timedelta(minutes=20)).isoformat(), attempts=p.get("attempts", 0) + 1)
        batch.archive, batch.archive_status = p, "running"
        expected = {r["row_number"]: r.get("image_asset_ids", []) for r in batch.rows}
        tasks = [{"id": t.id, "sku": t.sku, "assets": expected.get(t.row_number, [])}
                 for t in db.query(Task).filter(Task.batch_id == batch.id, Task.workflow_version.in_((2, 3))).order_by(Task.id)]
        return {"id": batch.id, "token": p["token"], "generation": p["generation"], "p": deepcopy(p), "content": batch.content, "tasks": tasks}


def checkpoint(sessions, run, status="running", message=None):
    now = datetime.now()
    with sessions.begin() as db:
        batch = db.query(ImportBatch).filter_by(id=run["id"]).with_for_update().one()
        current = batch.archive
        if batch.archive_status != "running" or current.get("token") != run["token"] or current.get("lease_until", "") < now.isoformat():
            raise LostArchiveClaim()
        p = deepcopy(run["p"])
        p["generation"] = current["generation"]
        p["lease_until"] = (now + timedelta(minutes=20)).isoformat()
        if message is not None:
            p["message"] = message[:300]
        if status != "running":
            p["token"] = p["lease_until"] = None
            p["next_at"] = (now + timedelta(minutes=min(30, 2 ** p["attempts"]))).isoformat() if status == "retry_wait" else None
            if status == "completed" and p["generation"] != run["generation"]:
                status, p["attempts"] = "queued", 0
                p["message"] = "本轮归档完成，等待追加确认的SKU图片归档"
        batch.archive, batch.archive_status = p, status


def _png(data):
    with Image.open(BytesIO(data)) as image:
        if image.width * image.height > 40_000_000 or getattr(image, "n_frames", 1) != 1:
            raise RegistrationError("归档图片尺寸或帧数无效", status="blocked")
        if image.format == "PNG":
            image.verify()
            return data
        buffer = BytesIO()
        image.convert("RGBA").save(buffer, format="PNG")
        return buffer.getvalue()


def execute(sessions, run, *, resolve_roots=None):
    p = run["p"]
    directories = None

    def save():
        if directories is not None and resolve_roots is None and roots() != directories:
            raise RegistrationError("归档挂载发生变化，已停止写入", status="blocked")
        checkpoint(sessions, run)

    try:
        save()
        directories = (resolve_roots or roots)()
        day = p["day"]
        daily = _daily_directories(directories, day, save)
        written = p.setdefault("files", {})

        def write(key, name, data, *, backup=False):
            save()
            path = _target(daily[key], name)
            expected, old = _hash(data), _digest(path)
            identifier = f"{key}/{name}"
            if identifier in written and written[identifier] != expected:
                raise RegistrationError("同一批次同名归档内容改变，请核对", status="conflict")
            if identifier in written and old not in (None, expected):
                raise RegistrationError("已归档图片被后续修改，本次不覆盖，请核对", status="conflict")
            if old != expected:
                if old and not backup:
                    raise RegistrationError("原表归档文件名冲突，未覆盖", status="conflict")
                if old:
                    previous = path.read_bytes()
                    if _hash(previous) != old:
                        raise RegistrationError("待备份图片已改变，未覆盖", status="conflict")
                    relative = str(Path(".erp-archive", str(run["id"]), "backups", key, f"{old}-{name}"))
                    saved = _target(daily["h"], relative)
                    if _digest(saved) != old:
                        _atomic_write(daily["h"], relative, previous, _digest(saved), save)
                _atomic_write(daily[key], name, data, old, save)
            written[identifier] = expected
            save()

        if not p.get("workbook"):
            base = p["person"] + day
            name, n = base + ".xlsx", 2
            while _target(daily["h"], name).exists():
                name, n = f"{base} {n}.xlsx", n + 1
            p["workbook"] = name
            save()
        write("h", p["workbook"], run["content"])
        for task in run["tasks"]:
            with sessions() as db:
                records = db.query(Asset).filter_by(task_id=task["id"], batch_id=run["id"], kind="product").order_by(Asset.id).all()
                assets = [a.content for a in records]
            if not assets or {a.id for a in records} != set(task["assets"]):
                raise RegistrationError(f"{task['sku']}商品图片缺失，未完成归档", status="blocked")
            names = image_names(task["sku"], len(assets))
            for index, (name, data) in enumerate(zip(names, assets)):
                data = _png(data)
                for key in ("h", "r", "i"):
                    write(key, name, data, backup=True)
                
                if index == 0 and len(assets) > 1:
                    write("h", task["sku"] + ".png", data, backup=True)
        checkpoint(sessions, run, "completed", "原表和SKU图片已归档到原H/R/I共享目录，并完成内容校验")
    except LostArchiveClaim:
        return
    except Exception as exc:
        status = exc.status if isinstance(exc, RegistrationError) else "retry_wait"
        message = str(exc) if isinstance(exc, RegistrationError) else f"共享盘归档暂时失败（{type(exc).__name__}），已保留原件和进度"
        if status == "retry_wait" and p["attempts"] >= 3:
            status, message = "failed", message + "；请检查共享盘后重试"
        try:
            checkpoint(sessions, run, status, message)
        except LostArchiveClaim:
            pass


def process_one(sessions):
    run = claim(sessions)
    if run:
        execute(sessions, run)
    return int(run is not None)


def run_job():
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return {"skipped": "role"}
    if os.environ.get("SUPPLY_CHAIN_REGISTRATION_DISABLED") == "1":
        return {"skipped": "disabled"}
    from database import SessionLocal, engine
    with engine.connect() as lock:
        if abs((datetime.now() - lock.execute(text("SELECT CURRENT_TIMESTAMP")).scalar().replace(tzinfo=None)).total_seconds()) > 60:
            raise RuntimeError("archive worker clock differs from Portal database")
        
        if not lock.execute(text("SELECT pg_try_advisory_lock(71240916)")).scalar():
            return {"skipped": "busy"}
        try:
            return {"archived": process_one(SessionLocal)}
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(71240916)"))


def register_scheduled_job(*, startup=True, quiet=False):
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import JOB_ID_SUPPLY_CHAIN_ARCHIVE, get_job_definition
    from scheduler_admin.service import register_managed_job
    scheduler = get_scheduler()
    if scheduler is not None:
        register_managed_job(scheduler, get_job_definition(JOB_ID_SUPPLY_CHAIN_ARCHIVE), run_job,
                             startup=startup, quiet=quiet)
