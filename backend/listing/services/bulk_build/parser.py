
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text

from . import schema as S


@dataclass
class Row:
    excel_row: int                       
    source_sku: str = ""
    shop: str = ""
    price: Optional[Decimal] = None
    msku: str = ""
    fulfillment: str = "FBA"
    
    package_length: Optional[Decimal] = None
    package_width: Optional[Decimal] = None
    package_height: Optional[Decimal] = None
    gross_weight: Optional[Decimal] = None
    variation_group: str = ""
    variation_theme: str = ""
    variation_value: str = ""
    variation_note: str = ""
    copy_title: str = ""
    copy_highlights: str = ""
    copy_bullets: str = ""
    copy_description: str = ""
    copy_keywords: str = ""
    note: str = ""
    
    shop_id: Optional[int] = None
    marketplace_id: str = ""
    site: str = ""
    currency: str = ""
    product_name: str = ""
    errors: List[str] = field(default_factory=list)
    warns: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


_THEME_SHAPE = re.compile(r"^[A-Z0-9]+(?:_[A-Z0-9]+)*(?:[/+][A-Z0-9]+(?:_[A-Z0-9]+)*)*$")


def _s(v: Any) -> str:
    return ("" if v is None else str(v)).strip()


def _dec(v: Any) -> Optional[Decimal]:
    """宽容地读数字:运营常常把「£8.99」「8.99 」「８.９９」填进来。"""
    t = _s(v)
    if not t:
        return None
    t = t.translate(str.maketrans("０１２３４５６７８９．", "0123456789."))
    t = re.sub(r"[^\d.\-]", "", t)
    if not t or t in (".", "-"):
        return None
    try:
        return Decimal(t)
    except (InvalidOperation, ValueError):
        return None


def parse_workbook(file_bytes: bytes) -> Tuple[List[Row], List[str]]:
    """返回 (行列表, 表级错误)。表级错误非空时行列表无意义。"""
    try:
        from openpyxl import load_workbook
    except ImportError:                                        
        return [], ["服务器缺少 openpyxl,无法解析 xlsx"]
    import io as _io

    try:
        wb = load_workbook(_io.BytesIO(file_bytes), data_only=True, read_only=True)
    except Exception as e:
        return [], [f"这个文件打不开,确认是 .xlsx 吗?({type(e).__name__})"]

    ws = wb["填写"] if "填写" in wb.sheetnames else wb[wb.sheetnames[0]]
    rows_iter = ws.iter_rows(values_only=True)
    try:
        header = next(rows_iter)
    except StopIteration:
        return [], ["表格是空的"]

    col_of: Dict[str, int] = {}
    for idx, cell in enumerate(header):
        key = S.resolve_header(cell)
        if key and key not in col_of:
            col_of[key] = idx

    missing = [S.BY_KEY[k].label for k in ("source_sku", "shop", "price") if k not in col_of]
    if missing:
        return [], [f"缺少必填列:{'、'.join(missing)} —— 请用门户下载的模板填写,不要自己新建表格"]

    def pick(tup, key) -> Any:
        i = col_of.get(key)
        return tup[i] if (i is not None and i < len(tup)) else None

    out: List[Row] = []
    for n, tup in enumerate(rows_iter, start=2):
        if not tup or all(_s(x) == "" for x in tup):
            continue
        r = Row(excel_row=n)
        r.source_sku = _s(pick(tup, "source_sku")).upper()
        r.shop = _s(pick(tup, "shop"))
        r.price = _dec(pick(tup, "price"))
        r.msku = _s(pick(tup, "msku"))
        r.fulfillment = (_s(pick(tup, "fulfillment")) or "FBA").upper()
        r.variation_group = _s(pick(tup, "variation_group")).upper()
        r.variation_theme = _s(pick(tup, "variation_theme")).upper().replace(" ", "_")
        r.variation_value = _s(pick(tup, "variation_value"))
        r.variation_note = _s(pick(tup, "variation_note"))
        for _k in ("copy_title", "copy_highlights", "copy_bullets",
                   "copy_description", "copy_keywords"):
            setattr(r, _k, _s(pick(tup, _k)))
        
        for _k in ("package_length", "package_width", "package_height", "gross_weight"):
            setattr(r, _k, _dec(pick(tup, _k)))
        r.note = _s(pick(tup, "note"))
        
        
        
        
        
        
        
        
        
        
        others = [_s(pick(tup, k)) for k in
                  ("shop", "price", "msku", "variation_group",
                   "variation_theme", "variation_value")]
        if not any(others) and _looks_like_prose(r.source_sku):
            continue
        out.append(r)
    return out, []


_SKU_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{1,49}$")


def _looks_like_prose(s: str) -> bool:
    """这一格看着是「说明文字」而不是 SKU 吗?只在整行其余为空时才会被问到。"""
    if not s:
        return False              
    if re.search(r"[一-鿿]", s):      
        return True
    return not _SKU_OK.match(s)               


def validate(engine, rows: List[Row]) -> List[Row]:
    """逐行校验 + 补齐店铺/站点/币种/品名。只读库,不发任何外部请求。"""
    if not rows:
        return rows

    
    
    
    
    try:
        from . import variation_note as _VN
        _assign, _vnotes = _VN.parse(rows)
        for r in rows:
            if r.excel_row in _assign:
                r.variation_group = _assign[r.excel_row]
        if _vnotes and rows:
            for _n in _vnotes:
                rows[0].warns.append(f"[变体备注] {_n}")
    except Exception as _e:                                       # noqa: BLE001
        if rows:
            rows[0].warns.append(f"[变体备注] 解析跳过:{type(_e).__name__}: {str(_e)[:80]}")

    shops = _load_shops(engine)
    skus = {r.source_sku for r in rows if r.source_sku}
    master = _load_master(engine, skus)
    built = _load_already_built(engine, skus)

    for r in rows:
        
        if not r.source_sku:
            r.errors.append("源SKU 不能为空")
        elif r.source_sku not in master:
            r.errors.append(f"源SKU「{r.source_sku}」在系统里找不到 —— 确认领星里存在且已同步过来")
        else:
            m = master[r.source_sku]
            r.product_name = m["product_name"] or ""
            if not (m["final_title"] or "").strip():
                r.warns.append("还没有文案,系统会先生成再建")
            if not m["has_image"]:
                
                
                
                
                
                
                
                
                r.warns.append(
                    "美工还没传图 —— 会照建。建出来先被 Amazon 以 18320 压制、前台暂不可见,"
                    "去卖家后台补一张合规主图即转正;跑完飞书会通知你有哪些要补。")

        
        if not r.shop:
            r.errors.append("店铺 不能为空")
        elif r.shop not in shops:
            r.errors.append(f"店铺「{r.shop}」不在已授权列表里 —— 没做 SP-API 授权的店建不了 listing")
        else:
            s = shops[r.shop]
            r.shop_id = s["shop_id"]
            r.marketplace_id = s["marketplace_id"]
            r.site = S.site_of(s["marketplace_id"])
            r.currency = S.currency_for(r.site)
            if not r.currency:
                r.errors.append(f"站点 {r.site or s['marketplace_id']} 还没配币种,先补 CURRENCY_BY_SITE")

        
        if r.price is None:
            r.errors.append("售价 不能为空,且必须是数字")
        elif r.price <= 0:
            r.errors.append(f"售价 {r.price} 必须大于 0")

        
        if r.fulfillment not in S.FULFILLMENT_CHOICES:
            r.errors.append(f"配送「{r.fulfillment}」不认识,只能填 FBA 或 FBM")

        
        
        
        if (r.copy_title or r.copy_highlights or r.copy_bullets
                or r.copy_description or r.copy_keywords):
            _tmax = 74 if r.copy_highlights.strip() else 75
            if len(r.copy_title) > _tmax:
                r.errors.append(
                    f"标题 {len(r.copy_title)} 字符超上限 {_tmax}"
                    + ("(填了商品亮点时 Amazon 把标题上限压到 74)"
                       if r.copy_highlights.strip() else "")
                    + " —— 请自己改短,系统不会替你截")
            if len(r.copy_highlights) > 125:
                r.errors.append(f"商品亮点 {len(r.copy_highlights)} 字符超上限 125")
            if r.copy_highlights.strip():
                try:
                    from listing.services.copy_audit import highlights_word_repeats as _hwr
                    _dup = _hwr(r.copy_highlights)
                    if _dup:
                        r.errors.append(
                            f"商品亮点里「{chr(12289).join(_dup)}」出现超过 2 次 —— "
                            f"Amazon 会**拒掉整次提交**(100470),请换个说法")
                except Exception:                                 # noqa: BLE001
                    pass
            if r.copy_keywords.strip():
                _b = len(r.copy_keywords.encode("utf-8"))
                if _b > 250:
                    r.errors.append(f"搜索关键词 {_b} 字节超上限 250"
                                    f"(中文/重音字母一个占多个字节)")
            if r.copy_bullets.strip():
                _bl = [x.strip() for x in r.copy_bullets.replace("|", chr(10)).splitlines()
                       if x.strip()]
                if len(_bl) > 5:
                    r.warns.append(f"五点填了 {len(_bl)} 条,Amazon 只收 5 条,多的会被丢掉")
                _long = [i + 1 for i, x in enumerate(_bl) if len(x) > 700]
                if _long:
                    r.errors.append(f"五点第 {_long} 条超过 700 字符")
            
            _dlen = len(r.copy_description.encode("utf-8"))
            if _dlen > 20000:
                r.warns.append(f"描述 {_dlen} 字节,超过 20000 字节,"
                               f"请按当前类目 schema 核验")

        
        
        
        
        for _k, _lbl, _unit in (("package_length", "包装长", "cm"),
                                ("package_width", "包装宽", "cm"),
                                ("package_height", "包装高", "cm"),
                                ("gross_weight", "毛重", "g")):
            _v = getattr(r, _k, None)
            if _v is not None and _v <= 0:
                r.errors.append(f"{_lbl}填的是 {_v},必须大于 0(单位 {_unit})"
                                f" —— 留空就是用领星的数据,别填 0")
        _packed = [k for k in ("package_length", "package_width", "package_height")
                   if getattr(r, k, None) is not None]
        if _packed and len(_packed) < 3:
            r.warns.append("包装长/宽/高只填了一部分,没填的那几项仍会用领星数据 —— "
                           "要覆盖就三项一起填")

        
        if r.variation_group:
            if not r.variation_theme:
                r.errors.append("填了变体族就必须填变体维度(如 COLOR / SIZE / COLOR_SIZE / "
                                "THEME / COLLECTION_NAME)")
            elif not _THEME_SHAPE.match(r.variation_theme.replace(" ", "_")):
                
                
                
                
                
                r.errors.append(f"变体维度「{r.variation_theme}」格式不对 —— 只能是字母数字和 "
                                f"_ / +,多维度用 / 分开(如 COLOR/SIZE)")
            if not r.variation_value:
                r.errors.append("填了变体族就必须填本行的维度值(如 Black / M)")
        elif r.variation_theme or r.variation_value:
            r.errors.append("填了变体维度或维度值,但没填变体族 —— 系统不知道它跟谁是一家")

        
        key = (r.source_sku, r.shop)
        if key in built:
            r.warns.append(f"这个 SKU 在 {r.shop} 疑似已建过(卖家SKU {built[key]})—— "
                           f"重复建会让同一商品出现两条 listing、库存分裂,建之前先确认")

    
    try:
        _human_gate_warns(engine, rows, _load_known_pt(engine, skus))
    except Exception as exc:                                       # noqa: BLE001
        print(f"[bulk-parser] 资格闸预警跳过:{exc}")

    _validate_groups(rows)
    _validate_duplicates(rows)
    return rows


def _validate_groups(rows: List[Row]) -> None:
    """See the collaboration README for environment and data scope."""
    groups: Dict[Tuple[str, str], List[Row]] = defaultdict(list)
    for r in rows:
        if r.variation_group and r.shop:
            groups[(r.shop, r.variation_group)].append(r)

    for (shop, g), members in groups.items():
        themes = {m.variation_theme for m in members if m.variation_theme}
        if len(themes) > 1:
            for m in members:
                m.errors.append(f"变体族「{g}」里出现了多个维度 {sorted(themes)},同族必须一致")
        if len(members) < 2:
            for m in members:
                m.warns.append(
                    f"变体族「{g}」只有 1 行 —— 会建成「1 个父体 + 1 个子体」的变体家族。"
                    f"Amazon 允许这样建,以后同族新品直接挂上来就行。"
                    f"★ 但如果你本来就想建多个子体,先检查是不是变体族名打错了:"
                    f"打错会让本该一家的几行各自建出独立父体,"
                    f"而**已经建出来的 listing 事后并不进同一个族**,只能换新父 SKU 重建。")
        seen: Dict[str, int] = {}
        for m in members:
            v = m.variation_value.strip().lower()
            if not v:
                continue
            if v in seen:
                m.errors.append(f"维度值「{m.variation_value}」在变体族「{g}」里和第 {seen[v]} 行重复")
            else:
                seen[v] = m.excel_row
        
        if len({m.shop for m in members}) > 1:
            for m in members:
                m.errors.append(f"变体族「{g}」跨了多个店铺 —— 父子必须在同一家店")


def _validate_duplicates(rows: List[Row]) -> None:
    """同一个 (源SKU, 店铺) 只能出现一次;运营指定的 MSKU 表内也不能撞。"""
    seen_pair: Dict[Tuple[str, str], int] = {}
    seen_msku: Dict[Tuple[str, str], int] = {}
    for r in rows:
        if r.source_sku and r.shop:
            k = (r.source_sku, r.shop)
            if k in seen_pair:
                r.errors.append(f"和第 {seen_pair[k]} 行重复(同一个源SKU 投同一家店)")
            else:
                seen_pair[k] = r.excel_row
        if r.msku and r.shop:
            k2 = (r.shop, r.msku.lower())
            if k2 in seen_msku:
                r.errors.append(f"MSKU「{r.msku}」和第 {seen_msku[k2]} 行重复")
            else:
                seen_msku[k2] = r.excel_row




def _load_shops(engine) -> Dict[str, Dict[str, Any]]:
    sql = """
        SELECT s.id AS shop_id, s.Shop_Name AS nm, s.marketplace_id
        FROM amz_shop_list s
        JOIN sp_shop_auth a
          ON a.name = s.Shop_Name AND a.marketplace_id = s.marketplace_id AND a.is_active = 1
    """
    with engine.connect() as c:
        return {r["nm"]: dict(r) for r in c.execute(text(sql)).mappings()}


def _load_master(engine, skus) -> Dict[str, Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    if not skus:
        return {}
    tup = tuple(skus)
    out: Dict[str, Dict[str, Any]] = {}
    with engine.connect() as c:
        for r in c.execute(text("""
            SELECT m.sku, m.product_name, m.is_combo, m.sku_list,
                   COALESCE(NULLIF(TRIM(cvm.title), ''), NULLIF(TRIM(m.final_title), ''),
                            NULLIF(TRIM(cv.title), '')) AS final_title
            FROM listing_product_master m
            LEFT JOIN listing_copy_versions cv
              ON cv.sku=m.sku AND cv.is_current=1 AND cv.source_type<>'manual'
            LEFT JOIN listing_copy_versions cvm
              ON cvm.sku=m.sku AND cvm.is_current=1 AND cvm.source_type='manual'
            WHERE m.sku IN :skus
        """), {"skus": tup}).mappings():
            d = dict(r)
            d["has_image"] = False
            out[d["sku"]] = d
        
        for r in c.execute(text("SELECT sku, final_title FROM fs_data WHERE sku IN :skus"),
                           {"skus": tup}).mappings():
            if (r["sku"] in out and (r["final_title"] or "").strip()
                    and not (out[r["sku"]].get("final_title") or "").strip()):
                out[r["sku"]]["final_title"] = r["final_title"]
        for r in c.execute(text("""
            SELECT sku, COUNT(*) AS n FROM listing_product_images
            WHERE sku IN :skus AND image_type = 'artwork' AND image_url LIKE 'http%%'
            GROUP BY sku
        """), {"skus": tup}).mappings():
            if r["sku"] in out:
                out[r["sku"]]["has_image"] = bool(r["n"])
    return out


def _load_known_pt(engine, skus) -> Dict[str, str]:
    """源SKU → 上次建它时用的类目(只查本地库,不碰网络,守住 parser 的契约)。

    校验阶段本来拿不到类目 —— PT 是跑批时从竞品 ASIN 现解析的。但**建过一次就知道了**,
    有这个就能提前查失败台账,把「这个类目在本站有资格类闸」告诉运营。
    """
    if not skus:
        return {}
    out: Dict[str, str] = {}
    try:
        with engine.connect() as c:
            for r in c.execute(text("""
                SELECT source_sku, product_type FROM listing_bulk_row
                WHERE source_sku IN :s AND product_type IS NOT NULL AND product_type <> ''
                ORDER BY id DESC
            """), {"s": tuple(skus)}).mappings():
                out.setdefault(r["source_sku"], r["product_type"])
    except Exception as exc:                                       # noqa: BLE001
        print(f"[bulk-parser] 已知类目查询跳过:{exc}")
    return out


def _human_gate_warns(engine, rows, known_pt: Dict[str, str]) -> None:
    """See the collaboration README for environment and data scope."""
    from . import learning as L
    cache: Dict[Tuple[str, str], list] = {}
    for r in rows:
        pt = known_pt.get(getattr(r, "source_sku", "") or "")
        mk = getattr(r, "marketplace_id", "") or ""
        if not (pt and mk):
            continue
        key = (mk, pt)
        if key not in cache:
            try:
                cache[key] = L.human_gates_for(engine, marketplace_id=mk, product_type=pt)
            except Exception:                                      # noqa: BLE001
                cache[key] = []
        for g in cache[key][:1]:
            r.warns.append(
                f"这个类目({pt})在本站被 {g['code']} 拦过 {g['fail_count']} 次 —— "
                f"属于**上架资格/审核**问题,跑批修不了,要先去卖家后台处理:"
                f"{str(g['sample_message'])[:70]}")


def _load_already_built(engine, skus) -> Dict[Tuple[str, str], str]:
    """See the collaboration README for environment and data scope."""
    if not skus:
        return {}
    out: Dict[Tuple[str, str], str] = {}
    try:
        with engine.connect() as c:
            rows = c.execute(text("""
                SELECT sku, shop_name FROM amazon_listing_records
                WHERE shop_name IS NOT NULL AND sku IS NOT NULL
            """)).mappings().all()
        upper = {s.upper(): s for s in skus}
        for r in rows:
            msku, shop = str(r["sku"] or ""), str(r["shop_name"] or "")
            mu = msku.upper()
            for su, orig in upper.items():
                if mu == su or su in mu:
                    out[(orig, shop)] = msku
                    break
    except Exception:
        
        return {}
    return out
