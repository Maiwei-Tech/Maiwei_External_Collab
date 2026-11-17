"""Listing 工作台常量。

共享开发依据见仓库 PROJECT_DOCUMENTATION.md 及 docs/modules/ 对应模块文档；个人计划文件不作为团队依赖。
原 Node 项目:src/server.js(git history commit `06e35e6` 之前的 backend/listing_legacy/)
"""


SHOPS_TABLE = "amz_shop_list"           
SP_AUTH_TABLE = "sp_shop_auth"          
PRODUCTS_TABLE = "productList"          
LINGXING_LISTING_TABLE = "listing"      
FS_DATA_TABLE = "fs_data"               
FS_IMAGE_TABLE = "fs_image_uploads"     
FS_IMAGE_CACHE_TABLE = "fs_image_cache" 
LISTING_PRODUCT_MASTER_TABLE = "listing_product_master"     
LISTING_COPY_VERSIONS_TABLE = "listing_copy_versions"       
LISTING_ARTWORK_TASKS_TABLE = "listing_artwork_tasks"       
LISTING_ARTWORK_GROUPS_TABLE = "listing_artwork_groups"     
LISTING_ARTWORK_GROUP_MEMBERS_TABLE = "listing_artwork_group_members"
LISTING_PRODUCT_IMAGES_TABLE = "listing_product_images"     
LISTING_PRODUCT_EVENTS_TABLE = "listing_product_events"     


PT_LIST_CACHE_TABLE = "amazon_pt_list"        
PT_SCHEMA_CACHE_TABLE = "amazon_pt_schema"    
PT_REQUIRED_CACHE_TABLE = "amazon_pt_required"  



LISTING_RECORDS_TABLE = "amazon_listing_records"              
LISTING_SUBMISSION_EVENTS_TABLE = "amazon_listing_submission_events"  



ATTR_VALUE_STATS_TABLE = "amazon_attr_value_stats"   
ATTR_PT_STATS_TABLE = "amazon_attr_pt_stats"         


STORE_STATUS_ACTIVE = "正常"


DEFAULT_PAGE_SIZE = 30
MAX_PAGE_SIZE = 200
DEFAULT_PRODUCT_TYPE = "PRODUCT"
DEFAULT_WARRANTY_DESCRIPTION = "No warranty"
SKU_FIELD_NAME = "SKU"


def sets_num(value, default=1):
    """作图套数显示/合计值:保留三位，整数返 int，其余返 float。

    实际数量支持 0.25，精铺高级 A+ 折算可能为 0.375；读取不吸附改写数量。
    校验/写入用 artwork_dashboard.normalize_artwork_required_sets。
    """
    try:
        f = float(value if value not in (None, "") else default)
    except (TypeError, ValueError):
        f = float(default)
    f = round(f, 3)
    return int(f) if f == int(f) else f














PUHUO_SKU_PREFIX = "PH"


PUHUO_SKU_EXCEPTIONS = frozenset({
    "TJ26B20149", "TJ26B20149-1", "TJ26B20149-2",
    "TJ26B20014", "TJ26B20014-1",
    
    "TJ26B20001-1",
})

BIZ_LINE_PUHUO = "puhuo"     
BIZ_LINE_JINGPU = "jingpu"   

BIZ_LINE_LABELS = {
    BIZ_LINE_PUHUO: "铺货",
    BIZ_LINE_JINGPU: "精铺",
}


def is_puhuo_sku(sku) -> bool:
    """铺货 SKU：PH 前缀或经核对的精确例外，忽略大小写及首尾空白。"""
    normalized = str(sku or "").strip().upper()
    return normalized.startswith(PUHUO_SKU_PREFIX) or normalized in PUHUO_SKU_EXCEPTIONS


def biz_line_of(sku) -> str:
    """SKU → 业务线代码(puhuo / jingpu)。"""
    return BIZ_LINE_PUHUO if is_puhuo_sku(sku) else BIZ_LINE_JINGPU


def biz_line_label(sku) -> str:
    """SKU → 中文标签(铺货 / 精铺),直接给界面用。"""
    return BIZ_LINE_LABELS[biz_line_of(sku)]


def biz_line_of_skus(skus) -> str:
    """关联卡按完整成员判定，历史跨线组保留整组并显式标记。"""
    lines = {biz_line_of(sku) for sku in skus if str(sku or "").strip()}
    return "mixed" if len(lines) > 1 else next(iter(lines), BIZ_LINE_JINGPU)


def business_line_filter_sql(sku_expr: str, business_line: str = "") -> str:
    """只读筛选与 is_puhuo_sku 同源；sku_expr 仅接受调用侧固定列名。"""
    if not business_line:
        return "1=1"
    if business_line not in (BIZ_LINE_PUHUO, BIZ_LINE_JINGPU):
        raise ValueError("Unsupported artwork business line")
    normalized = f"UPPER(TRIM(COALESCE({sku_expr}, '')))"
    exceptions = ", ".join("'" + sku.replace("'", "''") + "'" for sku in sorted(PUHUO_SKU_EXCEPTIONS))
    if business_line == BIZ_LINE_PUHUO:
        return f"({normalized} LIKE '{PUHUO_SKU_PREFIX}%' OR {normalized} IN ({exceptions}))"
    return f"({normalized} NOT LIKE '{PUHUO_SKU_PREFIX}%' AND {normalized} NOT IN ({exceptions}))"
