"""Create and backfill experimental unified listing tables.

This is a one-off bootstrap script for the Listing business database. It only
creates/writes the new `listing_*` tables and reads legacy `productList`,
`fs_data`, and `fs_image_uploads`.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable

from sqlalchemy import bindparam, text

from listing.db import get_db_engine, get_listing_db_config


NEW_TABLES = (
    "listing_product_events",
    "listing_product_images",
    "listing_artwork_group_members",
    "listing_artwork_groups",
    "listing_artwork_tasks",
    "listing_copy_versions",
    "listing_product_master",
)


def _valid_json_or_none(value: Any) -> Any:
    if value in (None, ""):
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value))
    except Exception:
        return None


def _iter_urls(value: Any) -> Iterable[str]:
    parsed = _valid_json_or_none(value)
    if parsed is None:
        parsed = value

    def visit(item: Any) -> Iterable[str]:
        if item in (None, ""):
            return
        if isinstance(item, str):
            s = item.strip()
            if s.startswith(("http://", "https://", "/api/", "/static/")):
                yield s
            elif "\n" in s:
                for part in s.splitlines():
                    yield from visit(part)
            return
        if isinstance(item, list):
            for sub in item:
                yield from visit(sub)
            return
        if isinstance(item, dict):
            for key in ("url", "tmp_url", "file_url", "imgbed_url", "source_url"):
                if item.get(key):
                    yield from visit(item.get(key))
                    return
            token = str(item.get("file_token") or "").strip()
            if token:
                yield f"https://open.feishu.cn/open-apis/drive/v1/medias/{token}/download"

    seen: set[str] = set()
    for url in visit(parsed):
        if url not in seen:
            seen.add(url)
            yield url


def _provider(url: str) -> str:
    u = (url or "").lower()
    if "imgdd." in u:
        return "imgdd"
    if "imgdb." in u:
        return "imgdb"
    if "superbed" in u:
        return "superbed"
    if "open.feishu.cn" in u:
        return "feishu"
    if "alicdn" in u or "lingxing" in u:
        return "lingxing"
    if u.startswith(("/api/", "/static/")):
        return "local"
    return "external"


def _hash_url(url: str) -> str:
    return hashlib.md5((url or "").encode("utf-8")).hexdigest()


def _safe_drop_empty_tables(conn) -> None:
    for table in NEW_TABLES:
        exists = conn.execute(
            text(
                """
                SELECT COUNT(*)
                FROM information_schema.TABLES
                WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table
                """
            ),
            {"table": table},
        ).scalar()
        if not exists:
            continue
        count = conn.execute(text(f"SELECT COUNT(*) FROM `{table}`")).scalar() or 0
        if int(count) > 0:
            raise RuntimeError(f"{table} already has {count} rows; refuse to drop")
        conn.execute(text(f"DROP TABLE `{table}`"))


DDL = [
    """
CREATE TABLE IF NOT EXISTS listing_product_master (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  sku VARCHAR(160) NOT NULL COMMENT 'SKU，统一产品生命周期主键',
  spu VARCHAR(160) NULL COMMENT 'SPU',
  lingxing_product_id BIGINT NULL COMMENT '领星或原 productList 产品ID',
  sku_identifier VARCHAR(255) NULL COMMENT 'SKU识别码',
  category_id INT NULL COMMENT '类目ID',
  category_name VARCHAR(255) NULL COMMENT '类目名称',
  brand_id INT NULL COMMENT '品牌ID',
  brand_name VARCHAR(255) NULL COMMENT '品牌名称',
  product_name VARCHAR(500) NULL COMMENT '中文品名/产品名称',
  main_image_url TEXT NULL COMMENT '商品主图URL，优先来自领星/productList',
  developer VARCHAR(160) NULL COMMENT '开发人/运营负责人',
  developer_uid VARCHAR(100) NULL COMMENT '开发人员工ID',
  purchaser VARCHAR(160) NULL COMMENT '采购员',
  purchaser_uid VARCHAR(100) NULL COMMENT '采购员ID',
  supplier_name VARCHAR(255) NULL COMMENT '供应商名称',
  supplier_quote_json JSON NULL COMMENT '供应商报价原始JSON',
  purchase_cost DECIMAL(18,4) NULL COMMENT '采购成本，优先取运营数据，否则取领星成本',
  cg_price DECIMAL(18,4) NULL COMMENT '领星采购成本(CNY)',
  package_length VARCHAR(255) NULL COMMENT '包装长(cm)',
  package_width VARCHAR(255) NULL COMMENT '包装宽(cm)',
  package_height VARCHAR(255) NULL COMMENT '包装高(cm)',
  gross_weight VARCHAR(255) NULL COMMENT '毛重(g)',
  open_status TINYINT NULL COMMENT '产品是否启用',
  product_status TINYINT NULL COMMENT '产品状态数字',
  product_status_text VARCHAR(80) NULL COMMENT '产品状态文本',
  is_combo TINYINT NULL COMMENT '是否组合产品',
  listing_status VARCHAR(40) NOT NULL DEFAULT 'draft' COMMENT 'Listing流程状态：draft/copy_ready/submitted等',
  artwork_status VARCHAR(40) NOT NULL DEFAULT 'unconfirmed' COMMENT '作图流程状态：unconfirmed/unassigned/assigned/done/not_required',
  designer VARCHAR(160) NULL COMMENT '当前美工负责人',
  artwork_required TINYINT NULL COMMENT '运营确认是否需要作图：1需要，0不需要，NULL未确认',
  artwork_required_sets DECIMAL(12,3) NULL COMMENT '运营确认需要几套图',
  image_completed_sets DECIMAL(12,3) NULL COMMENT '美工已提交套数',
  image_uploaded_at DATETIME NULL COMMENT '美工图片上传时间',
  final_title TEXT NULL COMMENT '当前最终标题',
  final_item_highlights TEXT NULL COMMENT '当前商品亮点/Amazon Highlights',
  final_bullets MEDIUMTEXT NULL COMMENT '当前最终五点',
  final_description MEDIUMTEXT NULL COMMENT '当前最终描述',
  search_terms TEXT NULL COMMENT '当前搜索词/Search Terms',
  competitor_asin VARCHAR(160) NULL COMMENT '竞品ASIN',
  competitor_category VARCHAR(255) NULL COMMENT '竞品类目',
  fs_record_id VARCHAR(80) NULL COMMENT '原飞书多维表 record_id，仅兼容历史数据',
  source_json JSON NULL COMMENT '来源追踪JSON，记录 productList/fs_data 等原始ID',
  source_product_update_time INT NULL COMMENT '原 productList.update_time 秒级时间戳',
  source_synced_at DATETIME NULL COMMENT '源数据同步时间',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_listing_product_master_sku (sku),
  KEY idx_lpm_developer (developer),
  KEY idx_lpm_designer (designer),
  KEY idx_lpm_artwork_status (artwork_status),
  KEY idx_lpm_listing_status (listing_status),
  KEY idx_lpm_lingxing_product_id (lingxing_product_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='统一产品主档表：一行一个SKU，汇总领星基础资料、Listing当前文案和作图当前状态'
""",
    """
CREATE TABLE IF NOT EXISTS listing_copy_versions (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  sku VARCHAR(160) NOT NULL COMMENT 'SKU',
  version_no INT NOT NULL DEFAULT 1 COMMENT '版本号，同一SKU下递增',
  source_type VARCHAR(40) NOT NULL COMMENT '来源类型：fs_data/ai/manual/import/system',
  source_record_id VARCHAR(160) NOT NULL COMMENT '来源记录ID，飞书历史用record_id，无则用SKU',
  is_current TINYINT NOT NULL DEFAULT 1 COMMENT '是否当前有效版本',
  copy_status VARCHAR(160) NULL COMMENT '文案状态',
  title TEXT NULL COMMENT '标题',
  item_highlights TEXT NULL COMMENT '商品亮点/Amazon Highlights',
  bullets MEDIUMTEXT NULL COMMENT '五点描述',
  description MEDIUMTEXT NULL COMMENT '产品描述',
  keywords TEXT NULL COMMENT '关键词/Search Terms',
  google_copy MEDIUMTEXT NULL COMMENT '谷歌生成文案',
  ai_title TEXT NULL COMMENT 'AI辅助标题',
  safe_copy MEDIUMTEXT NULL COMMENT '安全修正版文案',
  competitor_title TEXT NULL COMMENT '竞品标题',
  competitor_bullets MEDIUMTEXT NULL COMMENT '竞品五点',
  competitor_description MEDIUMTEXT NULL COMMENT '竞品描述',
  competitor_asin VARCHAR(160) NULL COMMENT '竞品ASIN',
  competitor_category VARCHAR(255) NULL COMMENT '竞品类目',
  raw_json JSON NULL COMMENT '原始来源JSON或AI响应JSON',
  created_by VARCHAR(160) NULL COMMENT '创建人/生成人',
  source_updated_at DATETIME NULL COMMENT '来源更新时间',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_lcv_source (sku, source_type, source_record_id),
  KEY idx_lcv_sku_current (sku, is_current),
  KEY idx_lcv_source_type (source_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='Listing文案版本表：保存飞书历史、AI生成、人工修改等文案版本'
""",
    """
CREATE TABLE IF NOT EXISTS listing_artwork_tasks (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  sku VARCHAR(160) NOT NULL COMMENT 'SKU',
  task_status VARCHAR(40) NOT NULL DEFAULT 'unconfirmed' COMMENT '任务状态：unconfirmed/unassigned/assigned/done/not_required',
  developer VARCHAR(160) NULL COMMENT '开发人/运营负责人',
  designer VARCHAR(160) NULL COMMENT '美工负责人',
  artwork_required TINYINT NULL COMMENT '是否需要作图：1需要，0不需要，NULL未确认',
  required_sets DECIMAL(12,3) NULL COMMENT '运营确认需要套数',
  completed_sets DECIMAL(12,3) NULL COMMENT '美工已提交套数',
  credited_sets DECIMAL(12,3) NOT NULL DEFAULT 0 COMMENT '已转记到重传当天的加套数',
  image_uploaded_at DATETIME NULL COMMENT '图片上传时间',
  assigned_at DATETIME NULL COMMENT '分配时间，历史数据无精确值时为空',
  confirmed_at DATETIME NULL COMMENT '运营确认作图时间',
  completed_at DATETIME NULL COMMENT '作图完成时间',
  source_record_id VARCHAR(160) NULL COMMENT '来源记录ID，兼容历史飞书record_id',
  note TEXT NULL COMMENT '任务备注(系统状态机用:autoqueue哨兵/确认/退回原因,勿放用户内容)',
  artwork_note TEXT NULL COMMENT '作图备注(运营给美工的作图说明,美工视角展示)',
  image_language VARCHAR(32) NULL COMMENT '图片语言(运营指定,美工卡徽章展示;空=未指定,按默认英语)',
  source_json JSON NULL COMMENT '来源追踪JSON',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_lat_sku (sku),
  KEY idx_lat_status (task_status),
  KEY idx_lat_designer (designer),
  KEY idx_lat_developer (developer),
  KEY idx_lat_uploaded (image_uploaded_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='作图任务表：保存运营确认、分配美工、美工提交套数和完成状态'
""",
    """
CREATE TABLE IF NOT EXISTS listing_artwork_groups (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '作图关联组ID',
  group_type VARCHAR(20) NOT NULL COMMENT '关联类型:combo/variant',
  required_sets DECIMAL(12,3) NOT NULL DEFAULT 1 COMMENT '运营确认套数',
  designer VARCHAR(160) NULL COMMENT '主管分配的美工',
  developer VARCHAR(160) NULL COMMENT '创建关联时的开发人',
  task_status VARCHAR(40) NOT NULL DEFAULT 'unassigned' COMMENT 'unassigned/assigned/done',
  completed_sets DECIMAL(12,3) NOT NULL DEFAULT 0 COMMENT '美工提交套数',
  image_json JSON NULL COMMENT '该关联组独立完成图URL',
  note TEXT NULL COMMENT '运营作图备注',
  status VARCHAR(20) NOT NULL DEFAULT 'active' COMMENT 'active/deleted',
  assigned_at DATETIME NULL,
  completed_at DATETIME NULL,
  created_by VARCHAR(160) NULL,
  updated_by VARCHAR(160) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_lag_status (status, task_status),
  KEY idx_lag_designer (designer)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='运营手动作图关联组'
""",
    """
CREATE TABLE IF NOT EXISTS listing_artwork_group_members (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  group_id BIGINT UNSIGNED NOT NULL,
  sku VARCHAR(160) NOT NULL,
  sort_order INT NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_lagm_group_sku (group_id, sku),
  KEY idx_lagm_sku (sku),
  CONSTRAINT fk_lagm_group FOREIGN KEY (group_id)
    REFERENCES listing_artwork_groups(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='作图关联组成员'
""",
    """
CREATE TABLE IF NOT EXISTS listing_product_images (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  sku VARCHAR(160) NOT NULL COMMENT 'SKU',
  image_type VARCHAR(40) NOT NULL COMMENT '图片类型：main/artwork/content/keyword/other',
  image_url_hash CHAR(32) NOT NULL COMMENT '图片URL的MD5，用于去重',
  image_url TEXT NOT NULL COMMENT '最终展示或提交使用的图片URL',
  source_url TEXT NULL COMMENT '来源图片URL，可能是飞书/领星/本地/图床',
  provider VARCHAR(40) NULL COMMENT '图片来源服务：lingxing/superbed/imgdd/feishu/local等',
  file_token VARCHAR(120) NULL COMMENT '飞书文件token，历史兼容',
  image_md5 VARCHAR(64) NULL COMMENT '图片内容MD5',
  file_name VARCHAR(255) NULL COMMENT '文件名',
  file_size INT UNSIGNED NULL COMMENT '文件大小',
  content_type VARCHAR(100) NULL COMMENT 'MIME类型',
  status VARCHAR(40) NULL COMMENT '上传/转换状态',
  sort_order INT NOT NULL DEFAULT 0 COMMENT '排序号',
  is_primary TINYINT NOT NULL DEFAULT 0 COMMENT '是否主图',
  source_table VARCHAR(80) NULL COMMENT '来源表名',
  source_id VARCHAR(160) NULL COMMENT '来源表主键或记录ID',
  uploaded_by VARCHAR(160) NULL COMMENT '上传人/美工',
  uploaded_at DATETIME NULL COMMENT '上传时间',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_lpi_sku_type_hash (sku, image_type, image_url_hash),
  KEY idx_lpi_sku (sku),
  KEY idx_lpi_type (image_type),
  KEY idx_lpi_provider (provider),
  KEY idx_lpi_uploaded (uploaded_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='产品图片表：保存主图、美工完成图、关键词截图和图床映射，一图一行'
""",
    """
CREATE TABLE IF NOT EXISTS listing_product_events (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  sku VARCHAR(160) NOT NULL COMMENT 'SKU（组级操作可为空串，用 group_id 定位）',
  group_id BIGINT NULL COMMENT '关联组ID（组级操作对象，2026-07-01 操作日志加）',
  event_type VARCHAR(60) NOT NULL COMMENT '事件类型：LINGXING_IMPORT/FS_DATA_SYNC/ARTWORK_UPLOAD/AI_GENERATE/ASSIGN/SUBMIT等',
  source_key VARCHAR(220) NOT NULL COMMENT '来源唯一键，用于幂等导入',
  actor VARCHAR(160) NULL COMMENT '操作人/来源系统',
  actor_uid VARCHAR(64) NULL COMMENT '操作人uid（current_user.id；来源系统写的行为为 NULL，2026-07-01 加）',
  event_title VARCHAR(255) NULL COMMENT '事件标题',
  event_detail JSON NULL COMMENT '事件详情JSON',
  occurred_at DATETIME NULL COMMENT '事件发生时间',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_lpe_source_key (source_key),
  KEY idx_lpe_sku_time (sku, occurred_at),
  KEY idx_lpe_type_time (event_type, occurred_at),
  KEY idx_lpe_group_time (group_id, occurred_at),
  -- 「今日新上传」判定(queries.NEW_TODAY_EXPR)的相关子查询按 sku+event_type+created_at 过滤;
  -- 此复合索引让它变成覆盖索引(Using index),命中率 100%(2026-06-29 补)。
  KEY idx_lpe_sku_event_date (sku, event_type, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='产品生命周期事件表：记录领星导入、飞书同步、AI生成、作图分配、图片上传、提交等流水'
""",
    
    
    """
CREATE TABLE IF NOT EXISTS listing_trademark_blocklist (
  id INT AUTO_INCREMENT PRIMARY KEY,
  word VARCHAR(191) NOT NULL,
  note VARCHAR(255) NULL,
  added_by VARCHAR(100) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_word (word)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='第三方商标黑名单：运营动态补充被投诉商标；运行时只读，建表在此显式初始化'
""",
]


def create_tables(engine) -> None:
    with engine.begin() as conn:
        _safe_drop_empty_tables(conn)
        for ddl in DDL:
            conn.execute(text(ddl))
        ensure_schema_columns(conn)
        ensure_indexes(conn)


def _column_exists(conn, table_name: str, column_name: str) -> bool:
    return bool(conn.execute(
        text("""
            SELECT COUNT(*)
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = :table_name
              AND COLUMN_NAME = :column_name
        """),
        {"table_name": table_name, "column_name": column_name},
    ).scalar())


def ensure_schema_columns(conn) -> None:
    
    
    
    if not _column_exists(conn, "listing_artwork_tasks", "image_language"):
        
        
        
        _add_lang = (
            "ALTER TABLE listing_artwork_tasks "
            "ADD COLUMN image_language VARCHAR(32) NULL "
            "COMMENT '图片语言(运营指定,美工卡徽章展示;空=未指定,按默认英语)' "
            "AFTER artwork_note"
        )
        try:
            conn.execute(text(_add_lang + ", ALGORITHM=INSTANT"))
        except Exception:  # noqa: BLE001 —— 老版本不支持 INSTANT,退回默认算法
            conn.execute(text(_add_lang))
    if not _column_exists(conn, "listing_artwork_tasks", "credited_sets"):
        conn.execute(text(
            "ALTER TABLE listing_artwork_tasks "
            "ADD COLUMN credited_sets DECIMAL(12,3) NOT NULL DEFAULT 0 "
            "COMMENT '已转记到重传当天的加套数' AFTER completed_sets"
        ))
    if not _column_exists(conn, "listing_copy_versions", "item_highlights"):
        conn.execute(text(
            "ALTER TABLE listing_copy_versions "
            "ADD COLUMN item_highlights TEXT NULL COMMENT '商品亮点/Amazon Highlights' "
            "AFTER title"
        ))
    if not _column_exists(conn, "listing_product_master", "final_item_highlights"):
        conn.execute(text(
            "ALTER TABLE listing_product_master "
            "ADD COLUMN final_item_highlights TEXT NULL COMMENT '当前商品亮点/Amazon Highlights' "
            "AFTER final_title"
        ))
    
    if not _column_exists(conn, "listing_product_events", "group_id"):
        conn.execute(text(
            "ALTER TABLE listing_product_events "
            "ADD COLUMN group_id BIGINT NULL COMMENT '关联组ID(组级操作对象)' AFTER sku"
        ))
    if not _column_exists(conn, "listing_product_events", "actor_uid"):
        conn.execute(text(
            "ALTER TABLE listing_product_events "
            "ADD COLUMN actor_uid VARCHAR(64) NULL COMMENT '操作人uid(current_user.id)' AFTER actor"
        ))


def _index_exists(conn, table_name: str, index_name: str) -> bool:
    return bool(conn.execute(
        text("""
            SELECT COUNT(*)
            FROM information_schema.STATISTICS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = :table_name
              AND INDEX_NAME = :index_name
        """),
        {"table_name": table_name, "index_name": index_name},
    ).scalar())


def ensure_indexes(conn) -> None:
    """CREATE TABLE IF NOT EXISTS 不会给「既有表」补建表体里新增的 KEY,
    故对存量库按需补建(幂等)。新增索引时请同时加到上面 DDL 表体 + 这里。"""
    if not _index_exists(conn, "listing_product_events", "idx_lpe_sku_event_date"):
        
        conn.execute(text(
            "ALTER TABLE listing_product_events "
            "ADD INDEX idx_lpe_sku_event_date (sku, event_type, created_at), "
            "ALGORITHM=INPLACE, LOCK=NONE"
        ))
    if not _index_exists(conn, "listing_product_events", "idx_lpe_group_time"):
        
        conn.execute(text(
            "ALTER TABLE listing_product_events "
            "ADD INDEX idx_lpe_group_time (group_id, occurred_at), "
            "ALGORITHM=INPLACE, LOCK=NONE"
        ))


def backfill_master_copy_tasks_events(engine) -> None:
    artwork_done_expr = """
        (
          (f.content_images_bed IS NOT NULL AND TRIM(f.content_images_bed) NOT IN ('', '[]', 'null', 'NULL'))
          OR (f.content_images IS NOT NULL AND TRIM(f.content_images) NOT IN ('', '[]', 'null', 'NULL'))
          OR f.image_status IN ('已发送', '已完成')
        )
    """
    with engine.begin() as conn:
        conn.execute(text(f"""
            INSERT INTO listing_product_master (
              sku, spu, lingxing_product_id, sku_identifier, category_id, category_name,
              brand_id, brand_name, product_name, main_image_url, developer, developer_uid,
              purchaser, purchaser_uid, supplier_name, supplier_quote_json,
              purchase_cost, cg_price, package_length, package_width, package_height, gross_weight,
              open_status, product_status, product_status_text, is_combo, listing_status,
              artwork_status, designer, artwork_required, artwork_required_sets, image_completed_sets,
              image_uploaded_at, final_title, final_bullets, final_description, search_terms,
              competitor_asin, competitor_category, fs_record_id, source_json,
              source_product_update_time, source_synced_at
            )
            SELECT
              p.sku, p.spu, p.id, p.sku_identifier, p.cid, p.category_name,
              p.bid, p.brand_name, COALESCE(NULLIF(f.product_name, ''), p.product_name),
              p.pic_url,
              COALESCE(NULLIF(f.developer, ''), p.product_developer),
              p.product_developer_uid,
              p.cg_opt_username, p.cg_opt_uid,
              COALESCE(NULLIF(f.supplier_name, ''), p.supplier_name),
              p.supplier_quote,
              CASE
                WHEN f.purchase_cost REGEXP '^-?[0-9]+(\\\\.[0-9]+)?$' THEN CAST(f.purchase_cost AS DECIMAL(18,4))
                ELSE p.cg_price
              END,
              p.cg_price,
              p.cg_package_length, p.cg_package_width, p.cg_package_height, p.cg_product_gross_weight,
              p.open_status, p.status, p.status_text, p.is_combo,
              CASE
                WHEN COALESCE(NULLIF(f.final_title, ''), NULLIF(f.final_bullets, ''), NULLIF(f.final_description, '')) IS NOT NULL
                  THEN 'copy_ready'
                ELSE 'draft'
              END,
              CASE
                WHEN {artwork_done_expr} THEN 'done'
                WHEN f.artwork_required = 0 THEN 'not_required'
                WHEN f.artwork_required = 1 AND (f.designer IS NULL OR TRIM(f.designer) = '') THEN 'unassigned'
                WHEN f.artwork_required = 1 AND TRIM(f.designer) <> '' THEN 'assigned'
                ELSE 'unconfirmed'
              END,
              f.designer, f.artwork_required, f.artwork_required_sets, f.image_completed_sets,
              f.image_uploaded_at, f.final_title, f.final_bullets, f.final_description,
              COALESCE(f.search_terms, f.final_keywords),
              f.competitor_asin, f.competitor_category, f.record_id,
              JSON_OBJECT('productList_id', p.id, 'fs_data_id', f.id, 'fs_record_id', f.record_id),
              p.update_time, f.synced_at
            FROM productList p
            JOIN (
              SELECT sku, MAX(id) AS max_id
              FROM productList
              WHERE sku IS NOT NULL AND TRIM(sku) <> ''
              GROUP BY sku
            ) pick ON pick.max_id = p.id
            LEFT JOIN fs_data f
              ON CONVERT(TRIM(f.sku) USING utf8mb4) COLLATE utf8mb4_unicode_ci
               = CONVERT(TRIM(p.sku) USING utf8mb4) COLLATE utf8mb4_unicode_ci
            ON DUPLICATE KEY UPDATE
              spu = VALUES(spu),
              lingxing_product_id = VALUES(lingxing_product_id),
              product_name = VALUES(product_name),
              main_image_url = VALUES(main_image_url),
              developer = IF(JSON_EXTRACT(source_json, '$.artwork_deadline_transfer') IS NOT NULL,
                             developer, VALUES(developer)),
              designer = VALUES(designer),
              supplier_name = VALUES(supplier_name),
              purchase_cost = VALUES(purchase_cost),
              cg_price = VALUES(cg_price),
              listing_status = VALUES(listing_status),
              artwork_status = VALUES(artwork_status),
              artwork_required = VALUES(artwork_required),
              artwork_required_sets = VALUES(artwork_required_sets),
              image_completed_sets = VALUES(image_completed_sets),
              image_uploaded_at = VALUES(image_uploaded_at),
              final_title = VALUES(final_title),
              final_bullets = VALUES(final_bullets),
              final_description = VALUES(final_description),
              search_terms = VALUES(search_terms),
              source_json = JSON_MERGE_PATCH(COALESCE(source_json, JSON_OBJECT()), VALUES(source_json)),
              source_synced_at = VALUES(source_synced_at)
        """))

        conn.execute(text("""
            INSERT INTO listing_copy_versions (
              sku, version_no, source_type, source_record_id, is_current, copy_status,
              title, bullets, description, keywords, google_copy, ai_title, safe_copy,
              competitor_title, competitor_bullets, competitor_description,
              competitor_asin, competitor_category, raw_json, created_by, source_updated_at
            )
            SELECT
              sku, 1, 'fs_data', COALESCE(record_id, sku), 1, copy_status,
              final_title, final_bullets, final_description, COALESCE(search_terms, final_keywords),
              google_copy, ai_title, safe_copy,
              competitor_title, competitor_bullets, competitor_description,
              competitor_asin, competitor_category,
              JSON_OBJECT('fs_data_id', id, 'record_id', record_id, 'upload_shop', upload_shop, 'asin', asin),
              developer, COALESCE(updated_at, synced_at, image_uploaded_at)
            FROM fs_data
            WHERE sku IS NOT NULL AND TRIM(sku) <> ''
            ON DUPLICATE KEY UPDATE
              is_current = VALUES(is_current),
              copy_status = VALUES(copy_status),
              title = VALUES(title),
              bullets = VALUES(bullets),
              description = VALUES(description),
              keywords = VALUES(keywords),
              google_copy = VALUES(google_copy),
              ai_title = VALUES(ai_title),
              safe_copy = VALUES(safe_copy),
              competitor_title = VALUES(competitor_title),
              competitor_bullets = VALUES(competitor_bullets),
              competitor_description = VALUES(competitor_description),
              competitor_asin = VALUES(competitor_asin),
              competitor_category = VALUES(competitor_category),
              raw_json = VALUES(raw_json),
              source_updated_at = VALUES(source_updated_at)
        """))

        conn.execute(text(f"""
            INSERT INTO listing_artwork_tasks (
              sku, task_status, developer, designer, artwork_required, required_sets,
              completed_sets, image_uploaded_at, assigned_at, confirmed_at, completed_at,
              source_record_id, note, source_json
            )
            SELECT
              sku,
              CASE
                WHEN {artwork_done_expr} THEN 'done'
                WHEN artwork_required = 0 THEN 'not_required'
                WHEN artwork_required = 1 AND (designer IS NULL OR TRIM(designer) = '') THEN 'unassigned'
                WHEN artwork_required = 1 AND TRIM(designer) <> '' THEN 'assigned'
                ELSE 'unconfirmed'
              END,
              developer, designer, artwork_required, artwork_required_sets,
              image_completed_sets, image_uploaded_at,
              NULL,
              artwork_required_updated_at,
              CASE WHEN {artwork_done_expr} THEN image_uploaded_at ELSE NULL END,
              record_id,
              image_status,
              JSON_OBJECT('fs_data_id', id, 'record_id', record_id, 'image_status', image_status)
            FROM fs_data f
            WHERE sku IS NOT NULL AND TRIM(sku) <> ''
            ON DUPLICATE KEY UPDATE
              task_status = VALUES(task_status),
              developer = VALUES(developer),
              designer = VALUES(designer),
              artwork_required = VALUES(artwork_required),
              required_sets = VALUES(required_sets),
              completed_sets = VALUES(completed_sets),
              image_uploaded_at = VALUES(image_uploaded_at),
              confirmed_at = VALUES(confirmed_at),
              completed_at = VALUES(completed_at),
              source_record_id = VALUES(source_record_id),
              note = VALUES(note),
              source_json = VALUES(source_json)
        """))

        conn.execute(text("""
            INSERT INTO listing_product_events (
              sku, event_type, source_key, actor, event_title, event_detail, occurred_at
            )
            SELECT
              p.sku, 'LINGXING_IMPORT', CONCAT('productList:', p.id),
              COALESCE(p.product_developer, 'lingxing'),
              '领星产品资料导入',
              JSON_OBJECT('productList_id', p.id, 'product_name', p.product_name, 'status_text', p.status_text),
              COALESCE(p.updated_at, p.created_at)
            FROM productList p
            JOIN (
              SELECT sku, MAX(id) AS max_id
              FROM productList
              WHERE sku IS NOT NULL AND TRIM(sku) <> ''
              GROUP BY sku
            ) pick ON pick.max_id = p.id
            ON DUPLICATE KEY UPDATE
              actor = VALUES(actor),
              event_detail = VALUES(event_detail),
              occurred_at = VALUES(occurred_at)
        """))

        conn.execute(text("""
            INSERT INTO listing_product_events (
              sku, event_type, source_key, actor, event_title, event_detail, occurred_at
            )
            SELECT
              sku, 'FS_DATA_SYNC', CONCAT('fs_data:', id),
              COALESCE(developer, 'fs_data'),
              '运营/Listing数据同步',
              JSON_OBJECT('record_id', record_id, 'copy_status', copy_status, 'designer', designer, 'image_status', image_status),
              COALESCE(updated_at, synced_at, image_uploaded_at, feishu_created_at)
            FROM fs_data
            WHERE sku IS NOT NULL AND TRIM(sku) <> ''
            ON DUPLICATE KEY UPDATE
              actor = VALUES(actor),
              event_detail = VALUES(event_detail),
              occurred_at = VALUES(occurred_at)
        """))

        conn.execute(text("""
            INSERT INTO listing_product_events (
              sku, event_type, source_key, actor, event_title, event_detail, occurred_at
            )
            SELECT
              sku, 'ARTWORK_UPLOAD', CONCAT('fs_image_uploads:', id),
              'artwork_upload',
              '美工图片/图床映射导入',
              JSON_OBJECT('file_token', file_token, 'imgbed_url', imgbed_url, 'status', status, 'image_md5', image_md5),
              uploaded_at
            FROM fs_image_uploads
            WHERE sku IS NOT NULL AND TRIM(sku) <> ''
            ON DUPLICATE KEY UPDATE
              event_detail = VALUES(event_detail),
              occurred_at = VALUES(occurred_at)
        """))


IMAGE_INSERT = text("""
    INSERT INTO listing_product_images (
      sku, image_type, image_url_hash, image_url, source_url, provider, file_token,
      image_md5, file_name, file_size, content_type, status, sort_order, is_primary,
      source_table, source_id, uploaded_by, uploaded_at
    )
    VALUES (
      :sku, :image_type, :image_url_hash, :image_url, :source_url, :provider, :file_token,
      :image_md5, :file_name, :file_size, :content_type, :status, :sort_order, :is_primary,
      :source_table, :source_id, :uploaded_by, :uploaded_at
    )
    ON DUPLICATE KEY UPDATE
      source_url = VALUES(source_url),
      provider = VALUES(provider),
      file_token = COALESCE(VALUES(file_token), file_token),
      image_md5 = COALESCE(VALUES(image_md5), image_md5),
      file_name = COALESCE(VALUES(file_name), file_name),
      file_size = COALESCE(VALUES(file_size), file_size),
      content_type = COALESCE(VALUES(content_type), content_type),
      status = COALESCE(VALUES(status), status),
      source_table = VALUES(source_table),
      source_id = VALUES(source_id),
      uploaded_by = COALESCE(VALUES(uploaded_by), uploaded_by),
      uploaded_at = COALESCE(VALUES(uploaded_at), uploaded_at)
""")


def _flush_images(conn, rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    conn.execute(IMAGE_INSERT, rows)
    count = len(rows)
    rows.clear()
    return count


def backfill_images(engine, batch_size: int = 1000) -> int:
    inserted = 0
    with engine.begin() as conn:
        batch: list[dict[str, Any]] = []

        main_rows = conn.execute(text("""
            SELECT p.id, p.sku, p.pic_url
            FROM productList p
            JOIN (
              SELECT sku, MAX(id) AS max_id
              FROM productList
              WHERE sku IS NOT NULL AND TRIM(sku) <> ''
              GROUP BY sku
            ) pick ON pick.max_id = p.id
            WHERE p.pic_url IS NOT NULL AND TRIM(p.pic_url) <> ''
        """)).mappings()
        for r in main_rows:
            url = str(r["pic_url"]).strip()
            batch.append({
                "sku": r["sku"],
                "image_type": "main",
                "image_url_hash": _hash_url(url),
                "image_url": url,
                "source_url": url,
                "provider": _provider(url),
                "file_token": None,
                "image_md5": None,
                "file_name": None,
                "file_size": None,
                "content_type": None,
                "status": "success",
                "sort_order": 0,
                "is_primary": 1,
                "source_table": "productList",
                "source_id": str(r["id"]),
                "uploaded_by": None,
                "uploaded_at": None,
            })
            if len(batch) >= batch_size:
                inserted += _flush_images(conn, batch)

        fs_rows = conn.execute(text("""
            SELECT id, sku, record_id, designer, main_images, content_images,
                   content_images_bed, keyword_screenshot, keyword_screenshot2,
                   image_uploaded_at
            FROM fs_data
            WHERE sku IS NOT NULL AND TRIM(sku) <> ''
        """)).mappings()
        for r in fs_rows:
            sources = [
                ("main", r.get("main_images"), 1),
                ("artwork", r.get("content_images_bed"), 0),
                ("content", r.get("content_images"), 0),
                ("keyword", r.get("keyword_screenshot"), 0),
                ("keyword", r.get("keyword_screenshot2"), 0),
            ]
            for image_type, raw, is_primary in sources:
                for order, url in enumerate(_iter_urls(raw)):
                    batch.append({
                        "sku": r["sku"],
                        "image_type": image_type,
                        "image_url_hash": _hash_url(url),
                        "image_url": url,
                        "source_url": url,
                        "provider": _provider(url),
                        "file_token": None,
                        "image_md5": None,
                        "file_name": None,
                        "file_size": None,
                        "content_type": None,
                        "status": "success",
                        "sort_order": order,
                        "is_primary": is_primary,
                        "source_table": "fs_data",
                        "source_id": str(r["id"]),
                        "uploaded_by": r.get("designer"),
                        "uploaded_at": r.get("image_uploaded_at"),
                    })
                    if len(batch) >= batch_size:
                        inserted += _flush_images(conn, batch)

        upload_rows = conn.execute(text("""
            SELECT id, sku, file_token, source_url, imgbed_url, status, error_msg,
                   file_name, file_size, content_type, image_md5, uploaded_at
            FROM fs_image_uploads
            WHERE sku IS NOT NULL AND TRIM(sku) <> ''
              AND COALESCE(NULLIF(imgbed_url, ''), NULLIF(source_url, '')) IS NOT NULL
        """)).mappings()
        for r in upload_rows:
            url = str(r.get("imgbed_url") or r.get("source_url") or "").strip()
            if not url:
                continue
            batch.append({
                "sku": r["sku"],
                "image_type": "artwork",
                "image_url_hash": _hash_url(url),
                "image_url": url,
                "source_url": r.get("source_url"),
                "provider": _provider(url),
                "file_token": r.get("file_token"),
                "image_md5": r.get("image_md5"),
                "file_name": r.get("file_name"),
                "file_size": r.get("file_size"),
                "content_type": r.get("content_type"),
                "status": r.get("status"),
                "sort_order": 0,
                "is_primary": 0,
                "source_table": "fs_image_uploads",
                "source_id": str(r["id"]),
                "uploaded_by": None,
                "uploaded_at": r.get("uploaded_at"),
            })
            if len(batch) >= batch_size:
                inserted += _flush_images(conn, batch)

        inserted += _flush_images(conn, batch)
    return inserted


def print_summary(engine) -> None:
    with engine.connect() as conn:
        print("target:", {k: get_listing_db_config().get(k) for k in ("host", "port", "database", "username")})
        for table in reversed(NEW_TABLES):
            count = conn.execute(text(f"SELECT COUNT(*) FROM `{table}`")).scalar()
            print(f"{table}: {count}")
        comments_sql = text("""
            SELECT TABLE_NAME, TABLE_COMMENT
            FROM information_schema.TABLES
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME IN :tables
            ORDER BY TABLE_NAME
        """).bindparams(bindparam("tables", expanding=True))
        comments = conn.execute(comments_sql, {"tables": tuple(reversed(NEW_TABLES))}).mappings().all()
        print("comments:", json.dumps([dict(r) for r in comments], ensure_ascii=True))
        samples = conn.execute(text("""
            SELECT sku, product_name, developer, designer, listing_status, artwork_status,
                   LEFT(final_title, 80) AS title
            FROM listing_product_master
            WHERE final_title IS NOT NULL OR designer IS NOT NULL
            ORDER BY updated_at DESC
            LIMIT 5
        """)).mappings().all()
        print("sample_master:", json.dumps([dict(r) for r in samples], ensure_ascii=False, default=str))


def main() -> None:
    engine = get_db_engine()
    create_tables(engine)
    backfill_master_copy_tasks_events(engine)
    image_rows = backfill_images(engine)
    print(f"image rows processed: {image_rows}")
    print_summary(engine)


if __name__ == "__main__":
    main()
