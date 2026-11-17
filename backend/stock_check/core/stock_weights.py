"""从同步产品库读取主 SKU 的毛重与采购包装尺寸，不临时调用领星。"""
import logging
import math

from stock_check.core import runtime as sc
from sqlalchemy.exc import SQLAlchemyError
from stock_check.timing import observe

MAX_WEIGHT_SKUS = 100
logger = logging.getLogger(__name__)


def parse_skus(body):
    if not isinstance(body, dict) or not isinstance(body.get("skus"), list):
        raise sc.StockProblem("请提供要查询毛重的 SKU 列表。")
    values = body["skus"]
    if not values or len(values) > MAX_WEIGHT_SKUS:
        raise sc.StockProblem("一次请查 1 至 %d 个 SKU 的毛重。" % MAX_WEIGHT_SKUS)
    wanted = []
    for value in values:
        if not isinstance(value, str) or not value.strip():
            raise sc.StockProblem("毛重查询的 SKU 不能为空。")
        sku = value.strip()
        if len(sku) > 64:
            raise sc.StockProblem("毛重查询的 SKU 最多 64 个字符。")
        if sku not in wanted:
            wanted.append(sku)
    return wanted


def positive_number(value):
    """领星数值兼容字符串；缺失、非有限数和非正数均不作真实 0。"""
    if isinstance(value, bool):
        return None
    try:
        weight = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(weight) or weight <= 0:
        return None
    rounded = round(weight, 3)
    return rounded if rounded > 0 else None


def gross_weight_g(product):
    """领星单品毛重单位为克，不依赖尺寸是否齐全。"""
    return positive_number(product.get("cg_product_gross_weight")) if isinstance(product, dict) else None


def run_weights(body, cfg, data_factory=None):
    """最多 100 个 SKU；按最新产品行读取，缺项保持未知，不查子件推算。"""
    wanted = parse_skus(body)
    factory = data_factory or (lambda: sc.open_purchase_data(cfg))
    failed = False
    products = {}
    try:
        with observe('product_measurements', 'database', requested_skus=len(wanted)) as metric:
            rows = factory()._rows('''
                SELECT sku, cg_product_gross_weight, cg_package_length,
                       cg_package_width, cg_package_height
                FROM productList WHERE sku IN :skus ORDER BY id DESC''', skus=wanted)
            metric['rows'] = len(rows)
            for row in rows:
                sku = str(row.get('sku') or '')
                if sku in wanted:
                    products.setdefault(sku, row)
    except SQLAlchemyError as exc:
        failed = True
        logger.warning("stock.weights.failed error_type=%s", type(exc).__name__)
    items = []
    counts = {"ok": 0, "missing": 0, "error": 0}
    for sku in wanted:
        product = {} if failed else products.get(sku) or {}
        weight = gross_weight_g(product)
        status = "error" if failed else "ok" if weight is not None else "missing"
        dimensions = {key + "_cm": positive_number(product.get("cg_package_" + key))
                      for key in ("length", "width", "height")}
        items.append({"sku": sku, "weight_g": weight, "status": status, **dimensions})
        counts[status] += 1
    return {"ok": True, "items": items, "counts": counts}
