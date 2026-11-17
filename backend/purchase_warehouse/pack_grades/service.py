"""打包难度批量导入导出的业务逻辑。模块背景见 `__init__.py`。"""
from __future__ import annotations

from io import BytesIO
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session



_COLUMNS: List[Tuple[str, int]] = [
    ("SKU", 22),
    ("品名", 34),
    ("近 90 天发货次数", 16),
    ("打包难度(1-10)", 16),
    ("备注", 24),
]


_HEADER_ALIASES = {
    "sku": {"sku", "sku编码", "sku code", "sku_code"},
    "grade": {"打包难度(1-10)", "打包难度", "难度", "评级", "产品评级", "grade"},
    "note": {"备注", "note", "说明"},
}

MAX_IMPORT_ROWS = 20000


def _norm_header(v: Any) -> str:
    return str(v or "").strip().lower().replace(" ", "")


def _pick_columns(header_row) -> Dict[str, int]:
    """表头 → {字段: 列下标}。认不出 SKU 列就返回空,由调用方拒掉整份文件。"""
    found: Dict[str, int] = {}
    for idx, cell in enumerate(header_row):
        h = _norm_header(cell)
        if not h:
            continue
        for field, names in _HEADER_ALIASES.items():
            if field in found:
                continue
            if h in {_norm_header(n) for n in names}:
                found[field] = idx
    return found


def outbound_skus(limit: int = 20000, days: int = 90) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    from db_url import build_board_db_url
    from sqlalchemy import create_engine

    eng = create_engine(build_board_db_url(charset=True), pool_pre_ping=True)
    sql = text(
        "SELECT sku_code, MAX(product_name) AS product_name, COUNT(*) AS shipped "
        "  FROM sku_details "
        " WHERE sku_code <> '' "
        "   AND delivery_date >= DATE_SUB(CURDATE(), INTERVAL :days DAY) "
        " GROUP BY sku_code "
        " ORDER BY shipped DESC, sku_code "
        " LIMIT :lim"
    )
    with eng.connect() as c:
        rows = c.execute(sql, {"days": int(days), "lim": int(limit)}).mappings().all()
    return [dict(r) for r in rows]


def build_template_xlsx(db: Session, days: int = 90, limit: int = 20000) -> bytes:
    """导出一张待填表:出库在发的 SKU + 已有的评级(有就带出来,没有留空)。

    导出的**不是**「已有评级的那几行」—— 那只有个位数,拿到手没法用。
    要的是「该填哪些」,所以清单来自出库实际发过的货。
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter

    from purchase_warehouse.qc.models import WarehouseSkuPackGrade

    skus = outbound_skus(limit=limit, days=days)
    
    graded = {
        r.sku: r
        for r in db.query(WarehouseSkuPackGrade)
        .filter(WarehouseSkuPackGrade.sku.in_([s["sku_code"] for s in skus] or [""]))
        .all()
    } if skus else {}

    wb = Workbook()
    ws = wb.active
    ws.title = "打包难度"

    for i, (title, width) in enumerate(_COLUMNS, start=1):
        cell = ws.cell(row=1, column=i, value=title)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "A2"

    for r, s in enumerate(skus, start=2):
        g = graded.get(s["sku_code"])
        ws.cell(row=r, column=1, value=s["sku_code"])
        ws.cell(row=r, column=2, value=s.get("product_name") or "")
        ws.cell(row=r, column=3, value=int(s.get("shipped") or 0))
        ws.cell(row=r, column=4, value=g.grade if g else None)
        ws.cell(row=r, column=5, value=(g.note if g else "") or "")

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def import_xlsx(db: Session, blob: bytes, user) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from openpyxl import load_workbook

    from purchase_warehouse.qc import service as qc_service

    try:
        wb = load_workbook(BytesIO(blob), data_only=True, read_only=True)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"这个文件打不开,请确认是 .xlsx:{exc}")

    ws = wb.active
    rows = ws.iter_rows(values_only=True)
    try:
        header = next(rows)
    except StopIteration:
        raise ValueError("表是空的")

    cols = _pick_columns(header)
    if "sku" not in cols or "grade" not in cols:
        raise ValueError(
            "认不出表头 —— 至少要有「SKU」和「打包难度」两列。"
            "建议先导出模板,在上面填了再导回来"
        )

    ok = skipped = 0
    errors: List[str] = []
    for n, row in enumerate(rows, start=2):
        if n - 1 > MAX_IMPORT_ROWS:
            errors.append(f"只处理前 {MAX_IMPORT_ROWS} 行,后面的没读")
            break
        sku = str(row[cols["sku"]] or "").strip() if cols["sku"] < len(row) else ""
        raw = row[cols["grade"]] if cols["grade"] < len(row) else None
        if not sku:
            continue
        if raw is None or str(raw).strip() == "":
            skipped += 1                      
            continue
        note = ""
        if "note" in cols and cols["note"] < len(row):
            note = str(row[cols["note"]] or "").strip()
        try:
            qc_service.set_pack_grade(db, sku, raw, user, note=note)
            ok += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"第 {n} 行({sku}):{exc}")

    if ok:
        db.commit()
    return {
        "ok": ok,
        "skipped": skipped,
        "failed": len(errors),
        
        "errors": errors[:50],
    }


def list_grades(db: Session, keyword: Optional[str] = None,
                limit: int = 200) -> List[Dict[str, Any]]:
    """已填过的评级,给页面上看一眼用。"""
    from purchase_warehouse.qc.models import WarehouseSkuPackGrade

    q = db.query(WarehouseSkuPackGrade)
    if (keyword or "").strip():
        q = q.filter(WarehouseSkuPackGrade.sku.ilike(f"%{keyword.strip()}%"))
    rows = q.order_by(WarehouseSkuPackGrade.updated_at.desc()).limit(
        max(1, min(int(limit), 1000))
    ).all()
    return [
        {
            "sku": r.sku,
            "grade": r.grade,
            "note": r.note,
            "updated_by_name": r.updated_by_name,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        }
        for r in rows
    ]
