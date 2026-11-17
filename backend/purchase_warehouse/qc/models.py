"""质检 —— SKU 级质检记录 + 周转板。

粒度说明(设计 §3.1):收货是**包裹级**、质检是 **SKU 级**、异常是 SKU×数量段级,
三种粒度各自成表 —— 不重蹈 purchase_warehouse_flow_nodes 那张 53 列宽表的覆辙。

⚠️ **不要抄 backend/purchase_warehouse/models.py**(裸 BigInteger 主键 + 裸 JSON,
   没有任何 with_variant,是约定 §一.3 点名要避开的反面教材)。本文件抄的是
   exception_center/models.py 的 _PK / _JSON 写法。

⚠️ **表名从第一天起就是正式名,没有 DEV_TABLE_PREFIX 开关。**
   receiving/models.py 里那个前缀是 045 的历史产物(它转正后已是 "");
   **复制那个文件时不要把前缀常量一起搬过来**。
   开发期建表见实施计划 Task Q1 Step 6 的一次性脚本;**改 schema 一律 DROP 重建** ——
   create(checkfirst=True) 的语义是「表已存在就什么都不做」,不补列、不报错。
"""
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Integer,
    Index,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

from database import Base



_PK = BigInteger().with_variant(Integer, "sqlite")


_JSON = JSON().with_variant(JSONB, "postgresql")










QC_WRITABLE_BOARD_STATUSES = ("装载中", "待组装")



























QC_STATUSES = ("待质检", "质检中", "待运营确认", "运营驳回", "质检完成", "挂起", "已终止")


QC_REVIEW_REQUIRED_MODES = ("manual",)






UNIT_KINDS = ("single", "combo")











PLAN_SOURCES = ("ptp", "missing_ptp", "none")








QC_WRITABLE_PACKAGE_STATUSES = ("质检中", "质检完成")


QC_PACKAGE_STATUS_PRECONDITION = {
    "质检中": ("已签收",),
    "质检完成": ("质检中",),
}


class WarehouseQcUnit(Base):
    """See the collaboration README for environment and data scope."""

    __tablename__ = "warehouse_qc_units"

    
    __table_args__ = (
        UniqueConstraint("plan_sn", "target_sku", "inspection_round",
                         name="uq_qc_unit_plan_target_round"),
    )

    id = Column(_PK, primary_key=True, autoincrement=True)
    inspection_round = Column(Integer, nullable=False, default=1, server_default="1")

    kind = Column(String(8), nullable=False, default="single", index=True)

    
    
    target_sku = Column(String(255), nullable=False, index=True)
    target_product_name = Column(String(500))

    
    plan_sn = Column(String(80), index=True)      
    
    
    
    
    plan_creator = Column(String(120))
    
    
    
    plan_purchaser = Column(String(120))
    
    
    
    
    
    
    product_developer = Column(String(120))

    
    
    
    
    
    
    
    plan_remark = Column(Text)

    
    
    
    is_new_product = Column(Boolean, nullable=False, default=False)
    review_user_id = Column(BigInteger)
    review_user_name = Column(String(120))
    review_at = Column(DateTime)
    review_reason = Column(Text)              

    
    
    
    
    
    
    
    
    
    
    
    
    
    
    review_offline_by_name = Column(String(120))   
    review_offline_note = Column(String(255))      

    
    review_msg_id = Column(BigInteger)
    
    
    
    
    
    
    
    
    
    
    
    review_card_json = Column(_JSON)
    ptp_sn = Column(String(64), index=True)       
    
    
    ptp_id = Column(BigInteger, index=True)

    
    
    combo_children_json = Column(_JSON, nullable=False, default=list)
    plan_source = Column(String(16), nullable=False, default="none")
    
    
    plan_sync_time = Column(DateTime)

    status = Column(String(16), nullable=False, default="待质检", index=True)
    board_no = Column(String(64), index=True)     
    
    
    
    board_loaded_at = Column(DateTime)
    board_loaded_by = Column(BigInteger)
    board_loaded_by_name = Column(String(120))
    
    
    board_unloaded_at = Column(DateTime)
    board_unloaded_by_name = Column(String(120))

    
    
    
    
    
    
    label_printed_at = Column(DateTime)          
    label_printed_by_name = Column(String(120))
    tag_printed_at = Column(DateTime)            
    tag_printed_by_name = Column(String(120))

    
    
    
    
    wid = Column(BigInteger, index=True)
    warehouse_name = Column(String(255))
    warehouse_mixed = Column(Boolean, nullable=False, default=False)

    
    sample_photos_json = Column(_JSON, nullable=False, default=list)   
    package_material = Column(String(128))       
    package_material_qty = Column(Integer)       
    package_method = Column(String(128))         
    package_spec = Column(String(128))           
    assembly_note = Column(Text)                 

    
    
    
    
    
    
    
    package_materials_json = Column(_JSON)   
    special_packings_json = Column(_JSON)    
    special_cases_json = Column(_JSON)       

    
    
    length_cm = Column(Numeric(10, 2))
    width_cm = Column(Numeric(10, 2))
    height_cm = Column(Numeric(10, 2))
    weight_g = Column(Numeric(12, 3))

    
    
    
    
    
    
    
    
    
    
    grade = Column(String(16))

    
    
    
    
    qc_user_id = Column(BigInteger, index=True)
    qc_user_name = Column(String(255))

    
    
    qc_started_by = Column(BigInteger, index=True)
    qc_started_by_name = Column(String(120))
    
    submitted_by_id = Column(BigInteger, index=True)
    submitted_by_name = Column(String(120))

    
    
    
    
    
    
    qc_started_at = Column(DateTime)
    qc_at = Column(DateTime)

    
    
    
    
    
    ptp_urged_at = Column(DateTime)
    ptp_urged_by = Column(BigInteger)
    ptp_urged_by_name = Column(String(120))
    ptp_urge_msg_id = Column(BigInteger)

    
    
    
    
    
    children_ready_at = Column(DateTime)

    
    lingxing_json = Column(_JSON)

    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )


class WarehouseQcItem(Base):
    """See the collaboration README for environment and data scope."""

    __tablename__ = "warehouse_qc_items"

    
    
    
    
    __table_args__ = (
        UniqueConstraint("package_id", "order_sn", "item_id", "quantity_segment",
                         name="uq_qc_item_pkg_order_item_segment"),
    )

    id = Column(_PK, primary_key=True, autoincrement=True)

    
    
    quantity_segment = Column(Integer, nullable=False, default=0, server_default="0")
    arrival_fact_id = Column(BigInteger, index=True)
    package_id = Column(BigInteger, index=True)          
    logistics_no = Column(String(128), index=True)

    
    
    unit_id = Column(BigInteger, index=True)

    
    order_sn = Column(String(64), index=True)
    item_id = Column(BigInteger, index=True)
    sku = Column(String(255), index=True)
    product_name = Column(String(500))
    supplier_name = Column(String(255))
    
    
    
    supplier_id = Column(BigInteger, index=True)
    
    
    plan_sn = Column(String(80), index=True)

    
    
    
    wid = Column(BigInteger, index=True)
    warehouse_name = Column(String(255))

    
    
    
    
    quantity_expected = Column(Integer, nullable=False, default=0)
    quantity_actual = Column(Integer)                               

    status = Column(String(16), nullable=False, default="待质检", index=True)

    
    
    
    
    
    
    

    
    
    
    
    
    
    
    picked_by = Column(BigInteger)
    picked_by_name = Column(String(120))
    picked_at = Column(DateTime, index=True)

    
    
    
    
    
    precheck_at = Column(DateTime)
    precheck_by = Column(BigInteger)
    precheck_by_name = Column(String(120))

    
    
    kid_label_printed_at = Column(DateTime)
    kid_label_printed_by_name = Column(String(120))

    
    qc_user_id = Column(BigInteger, index=True)
    qc_user_name = Column(String(255))
    qc_at = Column(DateTime)

    
    
    
    
    exception_choice = Column(String(8))

    
    exception_id = Column(BigInteger, index=True)
    
    exception_quantity = Column(Integer)

    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )


class WarehouseBoard(Base):
    """See the collaboration README for environment and data scope."""

    __tablename__ = "warehouse_boards"

    id = Column(_PK, primary_key=True, autoincrement=True)
    board_no = Column(String(64), nullable=False, unique=True, index=True)
    status = Column(String(16), nullable=False, default="装载中", index=True)

    closed_by = Column(BigInteger)          
    closed_by_name = Column(String(255))
    closed_at = Column(DateTime)

    
    
    
    reopened_at = Column(DateTime)
    reopened_by = Column(BigInteger)
    reopened_by_name = Column(String(120))

    
    
    sheet_printed_at = Column(DateTime)
    sheet_printed_by_name = Column(String(120))

    created_at = Column(DateTime, nullable=False, server_default=func.now())


class WarehouseQcUrgentFlag(Base):
    """人工加急标记 —— **一个包裹一行**(愿景 §2.1「客户催办加急」)。

    🔴 **为什么单独一张表,而不是在 warehouse_packages 上加列**:
       那张表归收货(045),是别人的模块且已经发版。加急是质检域的概念
       (「这批货要优先质检」),放自己家里,跨模块只读它的 received_at。

    🔴 **系统自动加急不落这张表** —— 收货满 N 小时未质检完就自动算加急,
       是从 `received_at` **实时算**出来的,没有状态可存。
       存了反而要维护「什么时候该取消」,而阈值一改历史标记就全错。
       这里只存**人工按下去的那一下**。

    取消也是一行(cancelled_at),不删行 —— 谁在什么时候催的、什么时候撤的,
    是追责依据。
    """

    __tablename__ = "warehouse_qc_urgent_flags"

    id = Column(_PK, primary_key=True, autoincrement=True)
    package_id = Column(BigInteger, nullable=False, index=True)
    
    logistics_no = Column(String(128), index=True)

    reason = Column(Text)                    
    marked_by = Column(BigInteger)
    marked_by_name = Column(String(120))
    marked_at = Column(DateTime, nullable=False, server_default=func.now())

    cancelled_by_name = Column(String(120))
    cancelled_at = Column(DateTime)          

    created_at = Column(DateTime, nullable=False, server_default=func.now())


class WarehouseQcUrgentRecipient(Base):
    """See the collaboration README for environment and data scope."""

    __tablename__ = "warehouse_qc_urgent_recipients"

    id = Column(_PK, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False, unique=True)
    name = Column(String(120), nullable=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())




PACK_GRADE_MIN = 1
PACK_GRADE_MAX = 10


class WarehouseSkuPackSpec(Base):
    """See the collaboration README for environment and data scope."""

    __tablename__ = "warehouse_sku_pack_specs"

    id = Column(_PK, primary_key=True, autoincrement=True)
    
    sku = Column(String(255), nullable=False, unique=True, index=True)
    product_name = Column(String(255))

    
    package_material = Column(String(128))       
    package_material_qty = Column(Integer)       
    package_method = Column(String(128))         
    package_spec = Column(String(128))           
    assembly_note = Column(Text)                 

    
    package_materials_json = Column(_JSON)
    special_packings_json = Column(_JSON)
    special_cases_json = Column(_JSON)

    updated_by = Column(BigInteger)
    updated_by_name = Column(String(120))
    
    updated_from_unit_id = Column(BigInteger)

    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(),
                        onupdate=func.now())


class WarehouseSkuPackGrade(Base):
    """See the collaboration README for environment and data scope."""

    __tablename__ = "warehouse_sku_pack_grades"

    id = Column(_PK, primary_key=True, autoincrement=True)
    
    sku = Column(String(255), nullable=False, unique=True, index=True)
    product_name = Column(String(255))

    grade = Column(Integer, nullable=False)          
    note = Column(Text)                              

    updated_by = Column(BigInteger)
    updated_by_name = Column(String(120))
    
    updated_from_unit_id = Column(BigInteger)

    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(),
                        onupdate=func.now())


class WarehousePackOption(Base):
    """See the collaboration README for environment and data scope."""

    __tablename__ = "warehouse_pack_options"

    id = Column(_PK, primary_key=True, autoincrement=True)
    kind = Column(String(32), nullable=False, index=True)
    
    category = Column(String(64))
    name = Column(String(255), nullable=False)
    
    unit_price = Column(Numeric(10, 4))
    sort_order = Column(Integer, nullable=False, default=0)
    active = Column(Boolean, nullable=False, default=True)

    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(),
                        onupdate=func.now())

    
    
    __table_args__ = (
        UniqueConstraint("kind", "name", name="uq_warehouse_pack_option_kind_name"),
    )


class WarehouseAssemblyExceptionReport(Base):
    """一次经质检核对的组装短缺；独立来源留痕，不重写已完成作业。"""

    __tablename__ = "warehouse_assembly_exception_reports"
    __table_args__ = (Index("ix_warehouse_assembly_report_scope", "unit_id", "assembly_round_id",
                            "child_sku", "order_sn", "item_id"),)

    id = Column(_PK, primary_key=True, autoincrement=True)
    request_id = Column(String(36), nullable=False, unique=True)
    payload_sha256 = Column(String(64), nullable=False)
    unit_id = Column(BigInteger, nullable=False, index=True)
    inspection_round = Column(Integer, nullable=False)
    assembly_round_id = Column(BigInteger, nullable=True, index=True)
    board_no = Column(String(64), nullable=True)
    child_sku = Column(String(255), nullable=False)
    order_sn = Column(String(80), nullable=False)
    item_id = Column(BigInteger, nullable=False)
    qc_item_id = Column(BigInteger)
    missing_quantity = Column(Integer, nullable=False)
    affected_sets = Column(Integer)
    exception_id = Column(BigInteger, nullable=False, unique=True)
    reported_by = Column(BigInteger, nullable=False)
    reported_by_name = Column(String(120), nullable=False)
    reported_at = Column(DateTime, nullable=False, default=func.now())
    payload_json = Column(_JSON, nullable=False)
    context_json = Column(_JSON, nullable=False)
    notification_created = Column(Boolean, nullable=False, default=False)


class WarehouseQcReviewEvent(Base):
    """See the collaboration README for environment and data scope."""

    __tablename__ = "warehouse_qc_review_events"

    id = Column(_PK, primary_key=True, autoincrement=True)
    unit_id = Column(BigInteger, nullable=False, index=True)
    target_sku = Column(String(255), index=True)
    target_product_name = Column(String(500))
    plan_sn = Column(String(80))
    
    plan_creator = Column(String(120), index=True)
    
    
    action = Column(String(20), nullable=False, index=True)
    
    via = Column(String(10), nullable=False, default="web")
    actor_user_id = Column(BigInteger)
    actor_name = Column(String(120))
    reason = Column(Text)                          
    offline_by_name = Column(String(120))          
    offline_note = Column(String(255))             
    sibling_of_unit_id = Column(BigInteger)        
    created_at = Column(DateTime, nullable=False, server_default=func.now(), index=True)
