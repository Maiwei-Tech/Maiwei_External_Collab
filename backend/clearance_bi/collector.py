"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from config import config

from .models import ClearancePlatformWeekly

PLATFORMS: Tuple[str, ...] = ("emag", "temu", "shein")
PLATFORM_LABELS: Dict[str, str] = {"emag": "eMAG", "temu": "Temu", "shein": "SHEIN"}


LOCAL_WAREHOUSE: Dict[str, str] = {"shein": "Shein本地仓", "temu": "Temu本地仓", "emag": "EMAG仓"}


FILE_SHEIN_SALES = "shein每日销量.xlsx"
FILE_TEMU_SALES = "temu每日销量.xlsx"
FILE_EMAG_SALES = "emag销量.xlsx"
FILE_SHEIN_STOCK = "备货信息表（标黄为希音仓库存）.xlsx"
FILE_TEMU_STOCK = "temu平台库存.xlsx"
EMAG_STOCK_PREFIX = "update-offer-stock-"
_EMAG_STOCK_RE = re.compile(r"^update-offer-stock-(\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2})-.*\.xlsx$", re.IGNORECASE)


SHEIN_STOCK_COLUMNS: Tuple[str, ...] = ("在途", "待上架", "SHEIN仓库存")

DEFAULT_SOURCE_DIR = r"H:\TEMU和SHEIN\每日销量"



FILE_OP_TIMEOUT_SECONDS = 120





def _cfg() -> Dict[str, Any]:
    node = config.get("clearance_bi")
    return node if isinstance(node, dict) else {}


def resolve_source_dir() -> Path:
    """env > yaml > 默认。env 由 config.py 的 _env_override 注入到同一个 key,这里只读 config。"""
    raw = str(_cfg().get("source_dir") or "").strip() or DEFAULT_SOURCE_DIR
    return Path(raw)


def previous_week(today: date) -> Tuple[date, date]:
    """运行日的上一周,周一 ~ 周日闭区间。周一跑 → 上周一到上周日;周日跑 → 上上周一到上周六?
    不是:周日的 weekday()=6,减 6+7=13 天得到上上周一 —— 这是对的,因为「本周」还没过完,
    上一个**完整**周仍是上上周一起的那周。"""
    start = today - timedelta(days=today.weekday() + 7)
    return start, start + timedelta(days=6)





def to_int(value: Any) -> Optional[int]:
    """xlsx 里的数可能是 int / float / '123' / '' / None;'' 与 None 都当「没有」,不是 0。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(round(value))
    s = str(value).strip().replace(",", "")
    if not s:
        return None
    try:
        return int(round(float(s)))
    except ValueError:
        return None


def to_date(value: Any) -> Optional[date]:
    """See the collaboration README for environment and data scope."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip().replace("/", "-")[:10]
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _period_dates(value: Any) -> List[date]:
    """从 eMAG 的统计区间文本中提取日期,用于选择最新的有效数据行。"""
    if isinstance(value, (datetime, date)):
        parsed = to_date(value)
        return [parsed] if parsed else []
    text = str(value or "").replace("/", "-")
    dates: List[date] = []
    for year, month, day in re.findall(r"(\d{4})-(\d{1,2})-(\d{1,2})", text):
        try:
            dates.append(date(int(year), int(month), int(day)))
        except ValueError:
            continue
    return dates


def _load_rows(path: Path, sheet: Optional[str] = None) -> List[Tuple[Any, ...]]:
    """整表读成行列表(值,不带样式)。用普通模式而不是 read_only:eMAG 导出的 xlsx 没写
    dimension,read_only 模式下 max_row 是错的,迭代会提前停。这些文件最大 1.4MB,普通模式够用。"""
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True)
    try:
        ws = wb[sheet] if sheet else wb.worksheets[0]
        return [tuple(row) for row in ws.iter_rows(values_only=True)]
    finally:
        wb.close()


def _header_index(header: Sequence[Any], names: Iterable[str]) -> Dict[str, int]:
    """按表头文字找列号;同名列(备货信息表有两个「SKU」)取第一个。找不到的列抛 KeyError 说明缺哪列。"""
    cleaned = [str(h).strip() if h is not None else "" for h in header]
    out: Dict[str, int] = {}
    for name in names:
        if name not in cleaned:
            raise KeyError(f"表头里没有「{name}」列,实际表头:{[h for h in cleaned if h][:20]}")
        out[name] = cleaned.index(name)
    return out





@dataclass
class SalesResult:
    qty: int
    days: Optional[int]  
    note: str


@dataclass
class StockResult:
    qty: int
    note: str


def read_daily_sales(path: Path, week_start: date, week_end: date) -> SalesResult:
    """SHEIN / Temu 每日销量:列「日期」「销量」(Temu 多一列「子店铺」,不用)。区间内求和。"""
    rows = _load_rows(path)
    if not rows:
        raise ValueError(f"{path.name} 是空表")
    idx = _header_index(rows[0], ("日期", "销量"))
    total = 0
    days_seen = set()
    for row in rows[1:]:
        d = to_date(row[idx["日期"]] if idx["日期"] < len(row) else None)
        if d is None or d < week_start or d > week_end:
            continue
        qty = to_int(row[idx["销量"]] if idx["销量"] < len(row) else None)
        if qty is None:
            continue
        total += qty
        days_seen.add(d)
    missing = [week_start + timedelta(days=i) for i in range(7) if (week_start + timedelta(days=i)) not in days_seen]
    note = "7 天齐全" if not missing else "缺 " + "、".join(d.strftime("%m-%d") for d in missing)
    return SalesResult(qty=total, days=len(days_seen), note=note)


def read_emag_sales(path: Path) -> SalesResult:
    """读取 eMAG 统计日期最新的有效数据行;文件可能保留多周历史记录。"""
    rows = _load_rows(path)
    if len(rows) < 2:
        raise ValueError(f"{path.name} 没有数据行")
    idx = _header_index(rows[0], ("销量", "统计日期"))

    candidates: List[Tuple[date, int, int, Any]] = []
    for row_no, row in enumerate(rows[1:], start=1):
        raw_qty = row[idx["销量"]] if idx["销量"] < len(row) else None
        qty = to_int(raw_qty)
        if qty is None:
            continue
        period = row[idx["统计日期"]] if idx["统计日期"] < len(row) else None
        dates = _period_dates(period)
        
        period_end = dates[-1] if dates else date.min
        candidates.append((period_end, row_no, qty, period))

    if not candidates:
        first_row = rows[1]
        raw_qty = first_row[idx["销量"]] if idx["销量"] < len(first_row) else None
        raise ValueError(f"{path.name} 的「销量」不是数字:{raw_qty!r}")

    _, _, qty, period = max(candidates, key=lambda item: (item[0], item[1]))
    period_text = period.strftime("%Y-%m-%d") if isinstance(period, (date, datetime)) else str(period or "").strip()
    return SalesResult(qty=qty, days=None, note=f"文件统计区间 {period_text}" if period_text else "文件未写统计区间")


def read_shein_platform_stock(path: Path) -> StockResult:
    """备货信息表:第一个工作表,标黄三列「在途」「待上架」「SHEIN仓库存」全表求和。空格当 0。"""
    rows = _load_rows(path)
    if not rows:
        raise ValueError(f"{path.name} 是空表")
    idx = _header_index(rows[0], SHEIN_STOCK_COLUMNS)
    sums = {name: 0 for name in SHEIN_STOCK_COLUMNS}
    for row in rows[1:]:
        for name, col in idx.items():
            v = to_int(row[col] if col < len(row) else None)
            if v is not None:
                sums[name] += v
    total = sum(sums.values())
    detail = " + ".join(f"{name} {sums[name]}" for name in SHEIN_STOCK_COLUMNS)
    return StockResult(qty=total, note=f"{detail}(共 {len(rows) - 1} 行 SKU)")


def read_temu_platform_stock(path: Path) -> StockResult:
    """temu平台库存.xlsx:Sheet1「平台库存」「统计日期」一行一个总数,没有店铺 / SKU 维度。"""
    rows = _load_rows(path)
    if len(rows) < 2:
        raise ValueError(f"{path.name} 没有数据行")
    idx = _header_index(rows[0], ("平台库存", "统计日期"))
    row = rows[1]
    qty = to_int(row[idx["平台库存"]] if idx["平台库存"] < len(row) else None)
    if qty is None:
        raise ValueError(f"{path.name} 的「平台库存」不是数字:{row[idx['平台库存']]!r}")
    d = to_date(row[idx["统计日期"]] if idx["统计日期"] < len(row) else None)
    return StockResult(qty=qty, note=f"文件统计日期 {d.isoformat()}" if d else "文件未写统计日期")


def pick_latest_emag_stock_file(source_dir: Path) -> Path:
    """目录下(不递归)所有 update-offer-stock-*.xlsx,按文件名里的导出时间取最新;
    文件名不带时间戳的用修改时间兜底。不删旧文件。"""
    candidates: List[Tuple[str, float, Path]] = []
    for p in source_dir.iterdir():
        
        if not p.is_file() or not p.name.lower().startswith(EMAG_STOCK_PREFIX) or p.suffix.lower() != ".xlsx":
            continue
        m = _EMAG_STOCK_RE.match(p.name)
        stamp = m.group(1) if m else ""
        candidates.append((stamp, p.stat().st_mtime, p))
    if not candidates:
        raise FileNotFoundError(f"{source_dir} 下没有 {EMAG_STOCK_PREFIX}*.xlsx")
    candidates.sort(key=lambda t: (t[0], t[1]))
    return candidates[-1][2]


def read_emag_platform_stock(path: Path) -> StockResult:
    """eMAG 后台「更新报价库存」导出模板:工作表 Oferte,第 3 行是字段名(含 validation_name / stock),
    第 4、5 行是说明(Obligatoriu / Stoc nou 之类),第 6 行起才是 offer。
    业务方定的口径:读 stock(Stoc nou)列,不读 current_stock。
    数据行的判据:vendor_ext_id(ID oferta)是整数 —— 说明行的这一格是「Obligatoriu」「ID oferta」,天然排除。"""
    rows = _load_rows(path, sheet="Oferte")
    header_i = next(
        (i for i, r in enumerate(rows) if r and "validation_name" in [str(c).strip() for c in r if c is not None]),
        None,
    )
    if header_i is None:
        raise ValueError(f"{path.name} 的 Oferte 表里找不到字段名行(validation_name)")
    idx = _header_index(rows[header_i], ("stock", "vendor_ext_id"))
    total = 0
    offers = 0
    blanks = 0
    for row in rows[header_i + 1 :]:
        oid = to_int(row[idx["vendor_ext_id"]] if idx["vendor_ext_id"] < len(row) else None)
        if oid is None:
            continue
        offers += 1
        v = to_int(row[idx["stock"]] if idx["stock"] < len(row) else None)
        if v is None:
            blanks += 1
            continue
        total += v
    if offers == 0:
        raise ValueError(f"{path.name} 的 Oferte 表里没有 offer 行")
    note = f"{path.name} · {offers} 个 offer · stock(Stoc nou)列合计"
    if blanks:
        note += f" · {blanks} 个 offer 的 stock 为空按 0"
    return StockResult(qty=total, note=note)


def read_local_stock(engine, warehouse_name: str) -> StockResult:
    """业务库 cangku:按仓名合 product_valid_num(全是 varchar,要 CAST;空串当 0)。

    同仓同 SKU 多条记录相加，有货 SKU 数按相加后的可用量统计，不按库存行计数。

    ★ CAST 成 SIGNED 不是 UNSIGNED:仓库账减过头会出负数文本('-2'),MySQL 把负数转 UNSIGNED 是按补码
      回绕成 1.8e19,这个数写进门户库 int4 列时才炸,而且是在整批 commit 上炸,三个平台的行一起丢
      (listing/queries.py 对同一列也是 SIGNED 的写法)。
    """
    with engine.connect() as conn:
        exact = "COLLATE utf8mb4_0900_bin" if conn.dialect.name == "mysql" else "COLLATE BINARY"
        row = conn.execute(
            text(
                """
                SELECT
                  COALESCE(SUM(valid_qty), 0) AS valid_qty,
                  COALESCE(SUM(valid_qty > 0 AND sku IS NOT NULL AND TRIM(sku) <> ''), 0) AS sku_with_stock,
                  COALESCE(SUM(rows_total), 0) AS rows_total
                FROM (
                  SELECT sku __EXACT__ AS sku,
                    COALESCE(SUM(CAST(NULLIF(TRIM(product_valid_num), '') AS SIGNED)), 0) AS valid_qty,
                    COUNT(*) AS rows_total
                  FROM cangku
                  WHERE LOWER(cangku_name) = LOWER(:name)
                  GROUP BY sku __EXACT__
                ) AS stock_by_sku
                """.replace("__EXACT__", exact)
            ),
            {"name": warehouse_name},
        ).mappings().first()
    if not row or int(row["rows_total"] or 0) == 0:
        raise ValueError(f"cangku 表里没有仓名为「{warehouse_name}」的行")
    return StockResult(
        qty=int(row["valid_qty"] or 0),
        note=f"{warehouse_name} · {int(row['sku_with_stock'] or 0)} 个 SKU 有货 / 共 {int(row['rows_total'] or 0)} 行",
    )





@dataclass
class PlatformWeek:
    platform: str
    week_start: date
    week_end: date
    stat_date: date
    sales: Optional[SalesResult] = None
    platform_stock: Optional[StockResult] = None
    local_stock: Optional[StockResult] = None
    errors: List[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        got = [x is not None for x in (self.sales, self.platform_stock, self.local_stock)]
        if all(got):
            return "ok"
        if not any(got):
            return "failed"
        return "partial"

    def as_dict(self) -> Dict[str, Any]:
        return {
            "platform": self.platform,
            "week_start": self.week_start.isoformat(),
            "week_end": self.week_end.isoformat(),
            "sales_qty": self.sales.qty if self.sales else None,
            "platform_stock": self.platform_stock.qty if self.platform_stock else None,
            "local_stock": self.local_stock.qty if self.local_stock else None,
            "status": self.status,
            "error": "; ".join(self.errors) or None,
        }


def _err_text(exc: BaseException) -> str:
    """错误文案进 error 列给页面看:KeyError 的 str() 会带一层引号,取 args[0];过长截断。"""
    if isinstance(exc, KeyError) and exc.args:
        msg = str(exc.args[0])
    else:
        msg = str(exc) or type(exc).__name__
    return msg[:300]


def _call_with_timeout(fn, args: tuple, timeout: float):
    """在工作线程里跑 fn,超过 timeout 秒就放弃(线程留在那里自生自灭,主流程继续)。"""
    ex = ThreadPoolExecutor(max_workers=1, thread_name_prefix="clearance-bi-io")
    fut = ex.submit(fn, *args)
    try:
        return fut.result(timeout=timeout)
    except FuturesTimeout:
        raise TimeoutError(f"{timeout:g}s 内没有返回(NAS 无响应?)") from None
    finally:
        ex.shutdown(wait=False, cancel_futures=True)


def _try(errors: List[str], label: str, fn, *args, timeout: Optional[float] = None):
    try:
        if timeout:
            return _call_with_timeout(fn, args, timeout)
        return fn(*args)
    except Exception as exc:  # noqa: BLE001 —— 一项失败不拖累其它项,原因记下来
        errors.append(f"{label}:{_err_text(exc)}")
        return None


def collect_week(
    *,
    today: date,
    source_dir: Path,
    board_engine=None,
) -> List[PlatformWeek]:
    """采一周:三个平台各一行。board_engine 传 None 表示跳过本地仓(单测用)。"""
    week_start, week_end = previous_week(today)
    out: List[PlatformWeek] = []
    
    
    try:
        dir_ok = bool(_call_with_timeout(source_dir.is_dir, (), FILE_OP_TIMEOUT_SECONDS))
        dir_err = f"目录不存在:{source_dir}"
    except Exception as exc:  # noqa: BLE001
        dir_ok = False
        dir_err = f"目录不可读:{source_dir}({_err_text(exc)})"
    t = FILE_OP_TIMEOUT_SECONDS

    for platform in PLATFORMS:
        pw = PlatformWeek(platform=platform, week_start=week_start, week_end=week_end, stat_date=today)

        
        if not dir_ok:
            pw.errors.append(f"销量:{dir_err}")
        elif platform == "shein":
            pw.sales = _try(pw.errors, "销量", read_daily_sales, source_dir / FILE_SHEIN_SALES, week_start, week_end, timeout=t)
        elif platform == "temu":
            pw.sales = _try(pw.errors, "销量", read_daily_sales, source_dir / FILE_TEMU_SALES, week_start, week_end, timeout=t)
        else:
            pw.sales = _try(pw.errors, "销量", read_emag_sales, source_dir / FILE_EMAG_SALES, timeout=t)

        
        if not dir_ok:
            pw.errors.append(f"平台仓:{dir_err}")
        elif platform == "shein":
            pw.platform_stock = _try(pw.errors, "平台仓", read_shein_platform_stock, source_dir / FILE_SHEIN_STOCK, timeout=t)
        elif platform == "temu":
            pw.platform_stock = _try(pw.errors, "平台仓", read_temu_platform_stock, source_dir / FILE_TEMU_STOCK, timeout=t)
        else:
            latest = _try(pw.errors, "平台仓", pick_latest_emag_stock_file, source_dir, timeout=t)
            if latest is not None:
                pw.platform_stock = _try(pw.errors, "平台仓", read_emag_platform_stock, latest, timeout=t)

        
        if board_engine is not None:
            pw.local_stock = _try(pw.errors, "本地仓", read_local_stock, board_engine, LOCAL_WAREHOUSE[platform])
        else:
            pw.errors.append("本地仓:未连接业务库")

        out.append(pw)
    return out


def upsert_weeks(db: Session, weeks: Sequence[PlatformWeek], *, collected_at: Optional[datetime] = None) -> int:
    """按 (platform, week_start) 覆盖写。重跑不追加行;缺项照样写 NULL,让页面看得见「这周没采到」。"""
    now = collected_at or datetime.now()
    written = 0
    for pw in weeks:
        row = (
            db.query(ClearancePlatformWeekly)
            .filter(
                ClearancePlatformWeekly.platform == pw.platform,
                ClearancePlatformWeekly.week_start == pw.week_start,
            )
            .first()
        )
        if row is None:
            row = ClearancePlatformWeekly(platform=pw.platform, week_start=pw.week_start)
            db.add(row)
        row.week_end = pw.week_end
        row.sales_qty = pw.sales.qty if pw.sales else None
        row.sales_days = pw.sales.days if pw.sales else None
        row.sales_note = (pw.sales.note[:200] if pw.sales else None)
        row.platform_stock = pw.platform_stock.qty if pw.platform_stock else None
        row.platform_stock_note = (pw.platform_stock.note[:400] if pw.platform_stock else None)
        row.local_stock = pw.local_stock.qty if pw.local_stock else None
        row.local_stock_note = (pw.local_stock.note[:200] if pw.local_stock else None)
        row.stat_date = pw.stat_date
        row.collected_at = now
        row.status = pw.status
        row.error = ("; ".join(pw.errors)[:1000] or None)
        written += 1
    db.commit()
    return written


def run_weekly_snapshot_job(*, today: Optional[date] = None) -> Dict[str, Any]:
    """定时任务入口(portal-scheduler 每周一;管理页「执行」走同一个函数)。返回的 dict 进 scheduler_job_run_logs.details。"""
    import database as _db

    started = datetime.now()
    today = today or started.date()
    source_dir = resolve_source_dir()

    board_engine = None
    engine_error: Optional[str] = None
    try:
        
        from warehouse_bi_router import get_db_engine

        board_engine = get_db_engine()
    except Exception as exc:  # noqa: BLE001
        print(f"[clearance-bi] board_db engine failed: {exc!r}")
        
        engine_error = f"业务库连接失败:{type(exc).__name__}"

    weeks = collect_week(today=today, source_dir=source_dir, board_engine=board_engine)
    if engine_error:
        for pw in weeks:
            pw.errors = [e for e in pw.errors if not e.startswith("本地仓:")] + [f"本地仓:{engine_error}"]

    db = _db.SessionLocal()
    try:
        written = upsert_weeks(db, weeks, collected_at=started)
    finally:
        db.close()

    week_start, week_end = previous_week(today)
    stats = {
        "week_start": week_start.isoformat(),
        "week_end": week_end.isoformat(),
        "stat_date": today.isoformat(),
        "source_dir": str(source_dir),
        "rows_written": written,
        "rows": [pw.as_dict() for pw in weeks],
        "seconds": round((datetime.now() - started).total_seconds(), 1),
    }
    print(f"[clearance-bi] weekly snapshot: {stats}")
    if all(pw.status == "failed" for pw in weeks):
        
        detail = "; ".join(f"{pw.platform}: {'; '.join(pw.errors)}" for pw in weeks)
        raise RuntimeError(f"三个平台一项都没采到(周记录行已写入,全为空):{detail[:600]}")
    return stats


def register_scheduled_job(*, startup: bool = False, quiet: bool = False) -> None:
    try:
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_CLEARANCE_BI_WEEKLY_SNAPSHOT, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[clearance-bi] scheduler not started, skip registration")
            return
        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_CLEARANCE_BI_WEEKLY_SNAPSHOT),
            run_weekly_snapshot_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[clearance-bi] scheduler register failed (ignored): {exc}")
