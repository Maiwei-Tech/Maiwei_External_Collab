"""从审批库存代码提取的纯规则、计划表检查和结果格式；无任务和通知入口。"""
import re
from collections import defaultdict
from dataclasses import dataclass

from stock_check.core import stock_convert, stock_query
from stock_check.core.stock_lingxing import Lingxing
from stock_check.core.stock_plan import PlanFormatError, PlanWorkbook, locate
from stock_check.timing import timed

MARKER = '【库存查询】'
SHIPPER_HEADER = '发货人'
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_LISTED = 20
TARGETED_PLAN_SKUS = 300
AUTO = object()
DEFAULTS = {'soffice': 'soffice', 'shipper_wids': {'演示人员036': '13964'}, 'ph_prefix': 'PH', 'ph_wid': '15287', 'other_wid': '8905', 'warehouse_names': {'15287': '演示业务组07', '8905': '演示业务组08', '13964': '演示业务组09'}, 'detail': 'short'}

class StockProblem(Exception):
    """提交人能改的问题（没传计划表、表格认不出……）：评论里说明，不重试。"""


def _tag(text):
    """日志里的值只留一行、限长，防止表单内容把日志刷乱。"""
    return re.sub(r'\s+', ' ', str(text or '')).strip()[:200]


def _name(text):
    return ''.join(str(text or '').split())


def shipper_wid(shipper, cfg):
    """See the collaboration README for environment and data scope."""
    special = {_name(name): str(wid) for name, wid in (cfg.get('shipper_wids') or {}).items()}
    return special.get(_name(shipper))


def warehouse_for(sku, shipper, cfg):
    """See the collaboration README for environment and data scope."""
    special = shipper_wid(shipper, cfg)
    if special:
        return special
    prefix = str(cfg.get('ph_prefix') or 'PH').upper()
    return str(cfg['ph_wid'] if str(sku).strip().upper().startswith(prefix) else cfg['other_wid'])


def store_sid(sellers, store):
    """A3 店铺代号 → 领星店铺 sid（迈为的店铺名就是 DEMO-C798-AU 这种代号）。对不上或重名返回 None。"""
    code = _name(store).upper()
    if not code:
        return None
    hits = [shop for shop in sellers or [] if _name(shop.get('name')).upper() == code]
    return str(hits[0].get('sid')) if len(hits) == 1 else None


def shipper_of(text, last_col, rows=4):
    """计划表第 1~4 行里「发货人」表头下面那格（迈为模板是 B2 → B3）。"""
    for row in range(1, rows + 1):
        for col in range(1, last_col + 1):
            if _name(text(row, col)) == SHIPPER_HEADER:
                return str(text(row + 1, col) or '').strip()
    return ''


def _file_stem(title):
    name = str(title or '').replace('\\', '/').rsplit('/', 1)[-1]
    stem = name.rsplit('.', 1)[0] if '.' in name else name
    stem = ''.join('_' if ch in '<>:"/\\|?*' or ord(ch) < 32 else ch for ch in stem).strip(' .')
    return stem[:80] or '发货计划表'


def warehouse_label(groups, cfg):
    """See the collaboration README for environment and data scope."""
    names = cfg.get('warehouse_names') or {}
    labels = [names.get(str(wid)) or '仓库 %s' % wid for wid in groups]
    return '、'.join(dict.fromkeys(labels))


def _day(iso):
    """See the collaboration README for environment and data scope."""
    try:
        return '%d/%d' % (int(iso[5:7]), int(iso[8:10]))
    except (TypeError, ValueError):
        return ''


def breakdown_text(detail, transit, unit=''):
    """在途后面括号里的明细；没有明细（或在途为 0）返回空串。"""
    if detail is None or transit <= 0:
        return ''
    parts = []
    if detail.signed:
        day = _day(detail.signed_at)
        parts.append('已签收未入库 %d%s%s' % (detail.signed, unit, '，%s 签收' % day if day else ''))
    
    for label, value in (('已发货未签收', detail.shipping), ('已发货物流不明', detail.unknown),
                         ('已下单未发货', detail.not_shipped), ('未找到采购单', detail.other)):
        if value:
            parts.append('%s %d%s' % (label, value, unit))
    return '（%s）' % '；'.join(parts) if parts else ''


def item_line(item, plan, cfg=None):
    """可用不够的一行：SKU　计划发货　可用（被占用）　在途（明细）；采购未下单。组合品按套。"""
    unit = ' 套' if item.combo else ''
    line = '%s%s　计划发货 %d　可用 %d%s' % (item.sku, '（组合）' if item.combo else '', plan, item.available, unit)
    if item.locked and item.available < plan:
        line += '（另有 %d%s 被占用）' % (item.locked, unit)
    line += '　在途 %d%s' % (item.transit, unit)
    if not item.uneven:
        line += breakdown_text(item.breakdown, item.transit, unit)
    if item.breakdown is not None and item.breakdown.planned:
        line += '；采购未下单 %d%s' % (item.breakdown.planned, unit)
    return line


def part_lines(item):
    """组合品子件不齐时，逐个列子件（件数）。"""
    if not item.uneven:
        return []
    return ['　└ %s（每套 %d 个）　可用 %d　在途 %d%s' % (part.sku, part.per_set, part.available, part.transit,
                                                      breakdown_text(part.breakdown, part.transit))
            for part in item.parts]


def build_text(warehouses, rows, note=''):
    """评论正文：第一行是汇总，不够的才逐个列；审批编号、店铺、发货人审批单上都有，不重复写。

    ``rows``：[(sku, 计划, ItemStock)]，一个 SKU 一条（组合品的可用、在途是套数）。
    ``note`` 只在特殊情况写（比如店铺没对上）。
    """
    plan_total = sum(plan for _, plan, _ in rows)
    available_total = sum(item.available for _, _, item in rows)
    transit_total = sum(item.transit for _, _, item in rows)
    short = [(plan, item) for _, plan, item in rows if item.available < plan]
    parts = ['%s%s：%d 个 SKU，计划发货 %d，可用 %d，在途 %d' % (MARKER, warehouses, len(rows), plan_total,
                                                          available_total, transit_total)]
    if note:
        parts.append(note)
    if short:
        parts.append('可用不够的 %d 个：' % len(short))
        for plan, item in short[:MAX_LISTED]:
            parts.append(item_line(item, plan))
            parts += part_lines(item)
        if len(short) > MAX_LISTED:
            parts.append('……其余 %d 个见附件' % (len(short) - MAX_LISTED))
    else:
        parts.append('可用库存都够。')
    unknown = [item.sku for _, _, item in rows if not item.known]
    if unknown:
        parts.append('领星里查不到（按 0 算，请核对 SKU）：%s' % '、'.join(unknown[:MAX_LISTED]))
    return '\n'.join(parts)


@dataclass
class StockResult:
    serial_number: str
    store: str
    shipper: str
    sid: str          
    wids: dict        
    filename: str
    content: bytes
    text: str
    sku_count: int
    converted: bool
    traced: int = 0   
    note: str = ''    
    stock: dict = None     
    planned: dict = None   
    inventory_stores: dict = None  
    portal_items: list = None       
    processing_reservations: dict = None


def _broken_file_errors():
    """「文件坏了」这一类异常；别的异常照常往外抛，免得把程序 bug 当成表格问题评论给提交人。"""
    import zipfile

    import xlrd
    from openpyxl.utils.exceptions import InvalidFileException
    return (OSError, ValueError, KeyError, IndexError, zipfile.BadZipFile, xlrd.XLRDError, InvalidFileException)


@timed('workbook')
def load_plan(content, cfg):
    """计划表字节 → PlanWorkbook；.xls 先转。返回 (workbook, 是否转换过)。"""
    if stock_convert.is_xls(content):
        xlsx = stock_convert.xls_to_xlsx(content, cfg['soffice'])
        try:
            return PlanWorkbook(xlsx, prepare=lambda wb: stock_convert.restore_from_xls(wb, content)), True
        except _broken_file_errors():
            raise StockProblem('发货计划表打不开，文件可能已损坏。') from None
    if stock_convert.is_xlsx(content):
        try:
            return PlanWorkbook(content), False
        except _broken_file_errors():
            raise StockProblem('发货计划表打不开，文件可能已损坏。') from None
    raise StockProblem('发货计划表不是 Excel 文件（.xls 或 .xlsx）。')


def check_plan(content, title, cfg, lingxing_factory=None, data=AUTO, tracer_factory=AUTO, serial='',
               *, include_processing_reservations=False):
    """计划表字节 → 插好两列的表 + 评论正文；提交人能改的问题抛 StockProblem。

    网站迁入时保留审批的计算口径，审批继续使用自己的本地实现。
    ``data``（门户同步的采购单/组合品表）和 ``tracer_factory``（快递查询）默认用真的；传 None 就不识别组合品、
    不查在途明细（测试用假的）。
    """
    lingxing_factory = lingxing_factory or (lambda: open_lingxing(cfg))
    if data is AUTO:
        data = open_purchase_data(cfg) if (cfg.get('detail') or 'short') != 'none' else None
    if tracer_factory is AUTO:
        tracer_factory = (lambda: open_tracer(cfg)) if data is not None else None
    workbook, converted = load_plan(content, cfg)
    try:
        layout = locate(workbook.text, workbook.last_row, workbook.last_col)
    except PlanFormatError as exc:
        raise StockProblem('发货计划表格式认不出：%s。' % exc) from None
    skus = [sku for _, sku in layout.sku_rows]
    if not skus:
        raise StockProblem('发货计划表里没有 SKU。')

    from stock_check.core import stock_store_workbook as sw
    generated = sw.is_generated(workbook)
    shipper = shipper_of(workbook.text, workbook.last_col)
    planned_rows = workbook.plan_quantities(layout)
    planned = {}
    for row, sku in layout.sku_rows:   
        planned[sku] = planned.get(sku, 0) + planned_rows.get(row, 0)
    lingxing = lingxing_factory()
    tracer = None
    portal_items, processing_reservations = None, None
    try:
        tracer = tracer_factory() if tracer_factory else None
        sellers = lingxing.sellers()
        sid = store_sid(sellers, layout.store)
        inventory_stores = {sid: layout.store} if sid else {}
        if generated:
            names = sw.store_scope(workbook)
            sids = [store_sid(sellers, name) for name in names]
            if not names or any(value is None for value in sids) or data is None:
                raise StockProblem('生成的计划表需要匹配店铺及采购数据，请核对 A3 店铺和数据源。')
            sid = sids[0] if len(sids) == 1 else sids
            inventory_stores = dict(zip(sids, names))
        from stock_check.core.stock_store import InventorySnapshot
        requested = defaultdict(list)
        for sku in planned:
            requested[warehouse_for(sku, shipper, cfg)].append(sku)
        
        source = InventorySnapshot(lingxing, list(requested), requested=requested, data=data,
                                   prefer_grouped=len(planned) <= TARGETED_PLAN_SKUS,
                                   identify_combos=data is not None, allow_missing_products=not generated)
        items = stock_query.query(source, skus, wid_for=lambda sku: warehouse_for(sku, shipper, cfg),
                                  store_sid=sid, planned=planned, data=data, tracer=tracer,
                                  detail='transit' if generated else cfg.get('detail') or 'short',
                                  include_sources=True)
        if include_processing_reservations:
            from stock_check.core.stock_combo_supply import attach_combo_supply
            from stock_check.core.stock_engine import plan_reservations
            attach_combo_supply(items, lingxing, data,
                                store_sids=sid if isinstance(sid, list) else [sid] if sid else [],
                                store_names=inventory_stores,
                                warehouse_names=cfg.get('warehouse_names') or {})
            portal_items, processing_reservations = plan_reservations(
                items, planned, cfg, lingxing, data, sid, inventory_stores)
            from stock_check.core.stock_locks import attach_stock_locks
            attach_stock_locks(portal_items, lingxing,
                store_sids=sid if isinstance(sid, list) else [sid] if sid else [],
                inventory_rows=[row for rows in source.rows.values() for row in rows])
    finally:
        lingxing.close()
        if tracer is not None:
            tracer.close()
    if sid:
        note = ''   
    elif layout.store:
        note = '店铺 %s 在领星里没对上，只算了公共库存' % layout.store
    else:
        note = '表格 A3 没写店铺，只算了公共库存'

    try:
        workbook.write_inventory(layout, {row: items[sku].available for row, sku in layout.sku_rows},
                                 {row: ('待核对' if items[sku].combo_supply and
                                        items[sku].combo_supply['status'] != 'ready' else items[sku].transit)
                                  for row, sku in layout.sku_rows})
    except NotImplementedError as exc:
        raise StockProblem('发货计划表没法插列：%s。' % exc) from None

    if generated:
        from datetime import datetime, timedelta, timezone
        from stock_check.core.stock_engine import item_payload
        queried_at = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')
        payload = {sku: dict(item_payload(item, planned.get(sku, 0), cfg),
                              msku=workbook.text(row, 6), fnsku=workbook.text(row, 7),
                              name=workbook.text(row, 2))
                   for row, sku in layout.sku_rows for item in [items[sku]]}
        sw.refresh_query_columns(workbook, layout, payload, queried_at)

    groups = {}
    if any(item.combo_supply and item.combo_supply['status'] != 'ready' for item in items.values()):
        note = '；'.join(filter(None, (note, '部分组合采购归属待核，在途汇总仅含已确认数量。')))
    for sku, item in items.items():
        groups.setdefault(item.wid, []).append(sku)
    rows = [(sku, planned.get(sku, 0), item) for sku, item in items.items()]
    text = build_text(warehouse_label(groups, cfg), rows, note)
    filename = '%s_已查库存.xlsx' % '_'.join(part for part in (serial, _file_stem(title)) if part)
    return StockResult(serial, layout.store, shipper, sid, {wid: len(group) for wid, group in groups.items()},
                       filename, workbook.to_bytes(), text, len(rows), converted,
                       tracer.calls if tracer is not None else 0, note, items, planned, inventory_stores,
                       portal_items, processing_reservations)

def open_lingxing(cfg):
    return Lingxing(cfg['lingxing_app_id'], cfg['lingxing_app_secret'], cfg['socks_proxy'], cfg['expected_egress'])


def open_tracer(cfg):
    from stock_check.core.stock_trace import Tracer
    return Tracer(cfg['apispace_token'], cfg['cache_path'], cfg['trace_phone'],
                  mapping_path=cfg.get('carrier_map') or None)


_purchase_engine = None


def open_purchase_data(cfg):
    """显式连接采购 MySQL；不加载门户主库或审批 DB 模块。"""
    global _purchase_engine
    if _purchase_engine is None:
        from sqlalchemy import create_engine
        from sqlalchemy.engine import URL
        url = URL.create('mysql+pymysql', username=cfg['purchase_user'], password=cfg['purchase_password'],
                         host=cfg['purchase_host'], port=cfg['purchase_port'], database=cfg['purchase_database'])
        _purchase_engine = create_engine(url, pool_pre_ping=True, pool_size=2, max_overflow=0,
                                         pool_recycle=1800, connect_args={
                                             'charset': 'utf8mb4', 'connect_timeout': 10, 'read_timeout': 60,
                                             'init_command': 'SET SESSION TRANSACTION READ ONLY'})
    return stock_query.PurchaseData(_purchase_engine)


def close_purchase_data():
    global _purchase_engine
    if _purchase_engine is not None:
        _purchase_engine.dispose()
        _purchase_engine = None
