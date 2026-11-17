"""建表(幂等)。裸 SQL —— 业务库是 MySQL,没有 declarative Base 可用。

范式抄 erp_purchase_plans/sync.py:247 的 ensure_schema + amz_inventory/restock_alert.py
的进程级 _ensured 标志(避免每次调用都打 DDL)。
"""
from __future__ import annotations

import threading
from typing import Any

from sqlalchemy import text

TABLE_CELL = "weekly_forecast_cell"
TABLE_UNIT = "weekly_forecast_unit"


KIND_PERSON = "person"        
KIND_TEAM = "team"            
KIND_WAREHOUSE = "warehouse"  
KIND_SHOP = "shop"            
KINDS = (KIND_PERSON, KIND_TEAM, KIND_WAREHOUSE, KIND_SHOP)

_CREATE_UNIT = f"""
CREATE TABLE IF NOT EXISTS {TABLE_UNIT} (
  id            INT NOT NULL AUTO_INCREMENT,
  platform      VARCHAR(64)  NOT NULL              COMMENT '平台:亚马逊/多平台/演示业务组01/澳洲铺货/演示业务组03…',
  group_name    VARCHAR(64)  NOT NULL              COMMENT '组名:可能是组(演示人员005)、人(演示人员008)、平台+仓型(SHEIN（本地）)',
  match_kind    VARCHAR(16)  NOT NULL              COMMENT '归属口径 person/team/warehouse/shop',
  match_target  VARCHAR(128) NOT NULL              COMMENT '实际去 caigoudan 匹配的值(可与 group_name 不同,如 演示人员009→演示人员010)',
  owner_uid     INT          DEFAULT NULL          COMMENT '填报人门户 uid;NULL=还没绑定到人(admin 可代填)',
  owner_name    VARCHAR(64)  DEFAULT NULL          COMMENT '填报人姓名快照(users 表在另一个库,不能建外键)',
  sort_order    INT          NOT NULL DEFAULT 100  COMMENT '页面显示顺序',
  active        TINYINT      NOT NULL DEFAULT 1    COMMENT '1=在用 0=停用(停用后不再要求填报,历史数据保留)',
  note          VARCHAR(255) DEFAULT NULL          COMMENT '备注,如「该员工暂无采购单」',
  created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_wf_unit (platform, group_name),
  KEY idx_wf_unit_owner (owner_uid),
  KEY idx_wf_unit_active (active)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='周度预估填报单元(谁负责填哪一行)'
"""



_CREATE_CELL = f"""
CREATE TABLE IF NOT EXISTS {TABLE_CELL} (
  id                INT NOT NULL AUTO_INCREMENT,
  week_start        DATE         NOT NULL          COMMENT '★该周周一(唯一标准,服务端生成,前端不可手填)',
  platform          VARCHAR(64)  NOT NULL          COMMENT '冗余自 unit,便于直接查询/导出',
  group_name        VARCHAR(64)  NOT NULL,
  unit_id           INT          DEFAULT NULL      COMMENT '对应 weekly_forecast_unit.id',
  forecast_amount   DECIMAL(14,2) DEFAULT NULL     COMMENT '采购金额预估(元)',
  forecast_purchase_qty INT      DEFAULT NULL      COMMENT '采购数量预估',
  forecast_ship_qty INT          DEFAULT NULL      COMMENT '发货数量预估',
  actual_amount     DECIMAL(14,2) DEFAULT NULL     COMMENT '采购金额实际(定时从 caigoudan 回算,人工不填)',
  actual_purchase_qty INT        DEFAULT NULL      COMMENT '采购数量实际(同上)',
  actual_ship_qty   INT          DEFAULT NULL      COMMENT '发货数量实际(暂无数据源,预留)',
  actual_synced_at  DATETIME     DEFAULT NULL      COMMENT '实际值最后回算时间',
  reporter_uid      INT          DEFAULT NULL      COMMENT '最后填报人 uid',
  reporter_name     VARCHAR(64)  DEFAULT NULL      COMMENT '最后填报人姓名快照',
  submitted_at      DATETIME     DEFAULT NULL      COMMENT '最后一次人工填报时间(判「谁没交」用)',
  note              VARCHAR(255) DEFAULT NULL,
  created_at        DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at        DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_wf_cell (week_start, platform, group_name),
  KEY idx_wf_cell_week (week_start),
  KEY idx_wf_cell_unit (unit_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='周度预估填报(一行 = 一个单元在某一周的预估与实际)'
"""



_ADD_COLUMNS = [
    (TABLE_UNIT, "warehouse", (
        "ALTER TABLE {t} ADD COLUMN warehouse VARCHAR(64) DEFAULT NULL "
        "COMMENT '该单元对应的仓库(caigoudan.ware_house_name);NULL=不按仓库收窄'"
    )),
    (TABLE_UNIT, "auto_actual", (
        "ALTER TABLE {t} ADD COLUMN auto_actual TINYINT NOT NULL DEFAULT 1 "
        "COMMENT '1=实际值自动回算 0=只能人工填(归因不唯一的单元,如 A83 与 演示业务组05/演示人员017 同人同仓)'"
    )),
    
    
    
    
    (TABLE_UNIT, "count_in_total", (
        "ALTER TABLE {t} ADD COLUMN count_in_total TINYINT NOT NULL DEFAULT 1 "
        "COMMENT '0=只展示不计入总额(合计行 / 与别的单元同一份活的镜像行)'"
    )),
]

_ensured = False
_lock = threading.Lock()


def _has_column(conn, table: str, column: str) -> bool:
    n = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND COLUMN_NAME = :c"
    ), {"t": table, "c": column}).scalar()
    return bool(n)


def ensure_schema(engine: Any, *, force: bool = False) -> None:
    """幂等建表 + 增量补列。进程内只真跑一次(force=True 可绕过,给测试用)。"""
    global _ensured
    if _ensured and not force:
        return
    with _lock:
        if _ensured and not force:
            return
        with engine.begin() as conn:
            conn.execute(text(_CREATE_UNIT))
            conn.execute(text(_CREATE_CELL))
            for table, column, ddl in _ADD_COLUMNS:
                if not _has_column(conn, table, column):
                    conn.execute(text(ddl.format(t=table)))
        _ensured = True
